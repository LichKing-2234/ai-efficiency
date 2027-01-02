package handler

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/directorydepartment"
	"github.com/ai-efficiency/backend/ent/relationshipoperation"
	"github.com/ai-efficiency/backend/ent/relationshipoperationmapping"
	"github.com/ai-efficiency/backend/ent/relaygroupmapping"
	"github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/relayplanning"
	"github.com/ai-efficiency/backend/internal/testdb"
	"github.com/gin-gonic/gin"
	"github.com/google/uuid"
)

type firstJoinFixtureProvider struct {
	*representativeAccountFixtureProvider
	subscriptions []relay.UserSubscription
	reads         atomic.Int64
	unavailableAt atomic.Int64
	afterRead     func()
}

func (p *firstJoinFixtureProvider) ReadUserSubscriptionsForFirstJoin(context.Context, int64) ([]relay.UserSubscription, error) {
	call := p.reads.Add(1)
	if p.afterRead != nil {
		p.afterRead()
	}
	if call == p.unavailableAt.Load() {
		return nil, errors.New("fixture subscription response lost")
	}
	return p.subscriptions, nil
}

func TestRepresentativeFirstJoin(t *testing.T) {
	ctx := context.Background()
	db := testdb.Open(t)
	provider := db.RelayProvider.Create().SetName("provider-alpha").SetDisplayName("Provider Alpha").
		SetBaseURL("https://relay.example.com").SetAdminAPIKey("test-admin-key").SaveX(ctx)
	source, run := createRelayPlanningHandlerDirectory(t, ctx, db, "dept-alpha")
	dept := db.DirectoryDepartment.Query().Where(directorydepartment.ExternalIDEQ("dept-alpha")).OnlyX(ctx)
	createGroup := func(deptID, name string, groupID int64) int {
		return db.RelayGroupMapping.Create().SetProviderID(provider.ID).SetPlatform("openai").
			SetDepartmentExternalID(deptID).SetDepartmentName(name).SetGroupIds([]int64{groupID}).SaveX(ctx).ID
	}
	beta := db.DirectoryDepartment.Create().SetSourceID(source.ID).SetLastSeenRunID(run.ID).
		SetExternalID("dept-beta").SetName("Beta").SetPath("beta").SaveX(ctx)
	alphaRep := createRelayPlanningDirectoryUser(t, ctx, db, source, run, "dept-alpha", "alice", "alice@example.com", 10)
	betaRep := createRelayPlanningDirectoryUser(t, ctx, db, source, run, "dept-beta", "bob", "bob@example.org", 20)
	member := createRelayPlanningDirectoryUser(t, ctx, db, source, run, "dept-alpha", "carol", "carol@example.com", 30)
	canJoin := func(departmentID int, directoryUser string) {
		db.DirectoryDepartment.UpdateOneID(departmentID).
			SetMetadata(map[string]any{"representative_external_ids": []string{directoryUser}}).SaveX(ctx)
	}
	canJoin(dept.ID, "member-alice")
	canJoin(beta.ID, "member-bob")
	alphaMapping := createGroup("dept-alpha", "Alpha", 11)
	betaMapping := createGroup("dept-beta", "Beta", 12)
	otherMapping := db.RelayGroupMapping.Create().SetProviderID(provider.ID + 100).SetPlatform("anthropic").
		SetDepartmentExternalID("other").SetGroupIds([]int64{50}).SaveX(ctx)
	remoteUsers := map[int64]*relay.User{30: {ID: 30, Username: "carol", Email: "carol@example.com", Status: "active"}}
	now := time.Now()
	active := func(id, group int64) relay.UserSubscription {
		return relay.UserSubscription{ID: id, UserID: 30, GroupID: group, Status: "active",
			StartsAt: now.Add(-time.Hour), ExpiresAt: now.Add(time.Hour)}
	}
	upstream := &firstJoinFixtureProvider{representativeAccountFixtureProvider: &representativeAccountFixtureProvider{
		relayPlanningSearchProvider: &relayPlanningSearchProvider{
			groups: []relay.Group{
				{ID: 11, Name: "Group Alpha", Platform: "openai", Status: "active", SubscriptionType: "subscription"},
				{ID: 12, Name: "Group Beta", Platform: "openai", Status: "active", SubscriptionType: "subscription"},
			},
			users: remoteUsers,
		},
	}, subscriptions: []relay.UserSubscription{active(1, 11), active(2, 12), active(3, 90)}}
	service := relayplanning.NewService(db, relayPlanningResolverFunc(func(context.Context, int) (relay.Provider, error) {
		return upstream, nil
	}), nil).WithRepresentativeFirstJoin(true, "test-first-join-shared-secret")
	alpha := relayplanning.RepresentativeAccountPoolRequest{ActorID: alphaRep.ID, ProviderID: provider.ID, GroupID: 11}
	betaReq := relayplanning.RepresentativeAccountPoolRequest{ActorID: betaRep.ID, ProviderID: provider.ID, GroupID: 12}
	lookup := func(req relayplanning.RepresentativeAccountPoolRequest) relayplanning.FirstJoinPreview {
		t.Helper()
		preview, err := service.PreviewFirstJoin(ctx, req, "CAROL@example.com")
		if err != nil {
			t.Fatal(err)
		}
		return preview
	}
	outside := alpha
	outside.GroupID = betaReq.GroupID
	if _, err := service.PreviewFirstJoin(ctx, outside, "carol@example.com"); !errors.Is(err, relayplanning.ErrRepresentativeAccountScope) {
		t.Fatalf("expected other group rejection, got %v", err)
	}
	outside = alpha
	outside.ActorID = member.ID
	if _, err := service.PreviewFirstJoin(ctx, outside, "carol@example.com"); !errors.Is(err, relayplanning.ErrRepresentativeAccountScope) {
		t.Fatalf("expected ordinary user rejection, got %v", err)
	}
	localID := strconv.Itoa(member.ID)
	db.RelayGroupMapping.UpdateOneID(otherMapping.ID).SetMemberAssignments(map[string]int64{localID: 50}).SaveX(ctx)
	if _, err := service.PreviewFirstJoin(ctx, alpha, "carol@example.com"); !errors.Is(err, relayplanning.ErrFirstJoinAssigned) {
		t.Fatalf("expected alternate provider/platform to block first assignment, got %v", err)
	}
	db.RelayGroupMapping.UpdateOneID(otherMapping.ID).SetMemberAssignments(map[string]int64{}).SaveX(ctx)

	remoteUsers[30].Email = "different@example.com"
	if _, err := service.PreviewFirstJoin(ctx, alpha, "carol@example.com"); !errors.Is(err, relayplanning.ErrFirstJoinUnavailable) {
		t.Fatalf("expected identity mismatch to block first assignment, got %v", err)
	}
	remoteUsers[30].Email = "carol@example.com"
	original := upstream.subscriptions
	upstream.subscriptions = original[1:]
	if review := lookup(alpha); review.Subscription != "missing" || review.Fingerprint != "" {
		t.Fatalf("a missing subscription must have no executable review: %#v", review)
	}
	upstream.subscriptions = []relay.UserSubscription{{ID: 1, UserID: 30, GroupID: 11, Status: "expired", ExpiresAt: now.Add(-time.Hour)}}
	if review := lookup(alpha); review.Subscription != "inactive" || review.Fingerprint != "" {
		t.Fatalf("an expired subscription must have no executable review: %#v", review)
	}
	upstream.subscriptions = original
	alphaPreview, betaPreview := lookup(alpha), lookup(betaReq)

	router := gin.New()
	routes := router.Group("/fixture", func(c *gin.Context) {
		c.Set(auth.ContextKeyUser, &auth.UserContext{UserID: alphaRep.ID, Role: "user"})
	})
	registerRepresentativeFirstJoinRoutes(routes, service)
	confirm := func(groupID int64, userID int, proof, key string) string {
		t.Helper()
		request := httptest.NewRequest(http.MethodPost,
			fmt.Sprintf("/fixture/groups/%d/plan/first-join/confirm?provider_id=%d", groupID, provider.ID),
			strings.NewReader(fmt.Sprintf(`{"user_id":%d,"fingerprint":%q,"operation_key":%q}`, userID, proof, key)))
		request.Header.Set("Content-Type", "application/json")
		response := httptest.NewRecorder()
		router.ServeHTTP(response, request)
		if response.Code != http.StatusNotFound {
			t.Fatalf("unavailable confirmation returned HTTP %d: %s", response.Code, response.Body.String())
		}
		return response.Body.String()
	}
	db.RelayGroupMapping.UpdateOneID(otherMapping.ID).SetMemberAssignments(map[string]int64{localID: 50}).SaveX(ctx)
	guessedKey := uuid.NewString()
	unavailable := confirm(alpha.GroupID, 99999, "unreviewed", guessedKey)
	if confirm(alpha.GroupID, member.ID, "unreviewed", guessedKey) != unavailable ||
		confirm(alpha.GroupID, member.ID+1, alphaPreview.Fingerprint, alphaPreview.OperationKey) != unavailable ||
		confirm(betaReq.GroupID, member.ID, alphaPreview.Fingerprint, alphaPreview.OperationKey) != unavailable ||
		confirm(alpha.GroupID, member.ID, alphaPreview.Fingerprint, guessedKey) != unavailable ||
		db.RelationshipOperation.Query().CountX(ctx) != 0 {
		t.Fatal("scope or proof mismatch revealed an employee or created durable state")
	}
	db.RelayGroupMapping.UpdateOneID(otherMapping.ID).SetMemberAssignments(map[string]int64{}).SaveX(ctx)

	db.DirectoryDepartment.UpdateOneID(dept.ID).SetMetadata(map[string]any{}).SaveX(ctx)
	if _, err := service.ConfirmFirstJoin(ctx, alpha, member.ID, alphaPreview.Fingerprint, alphaPreview.OperationKey); !errors.Is(err, relayplanning.ErrRepresentativeAccountScope) {
		t.Fatalf("expected revoked authority to block confirmation, got %v", err)
	}
	if confirm(alpha.GroupID, member.ID, alphaPreview.Fingerprint, alphaPreview.OperationKey) != unavailable ||
		db.RelationshipOperation.Query().CountX(ctx) != 0 {
		t.Fatal("revocation exposed the original intent or created a decision")
	}
	canJoin(dept.ID, "member-alice")

	// The confirmed Relay read happens before the pending actor/employee row
	// locks. Commit a real metadata update while that lock is unavailable.
	locked, err := db.Tx(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer locked.Rollback()
	if err := locked.Client().LockRelayMembers(ctx, member.ID); err != nil {
		t.Fatal(err)
	}
	read := make(chan struct{}, 1)
	upstream.afterRead = func() {
		select {
		case read <- struct{}{}:
		default:
		}
	}
	confirmed := make(chan error, 1)
	go func() {
		_, err := service.ConfirmFirstJoin(ctx, alpha, member.ID, alphaPreview.Fingerprint, alphaPreview.OperationKey)
		confirmed <- err
	}()
	select {
	case <-read:
	case <-time.After(5 * time.Second):
		t.Fatal("confirmation did not read the Relay subscription")
	}
	db.DirectoryDepartment.UpdateOneID(dept.ID).SetMetadata(map[string]any{}).SaveX(ctx)
	if err := locked.Commit(); err != nil {
		t.Fatal(err)
	}
	select {
	case err := <-confirmed:
		if !errors.Is(err, relayplanning.ErrRepresentativeAccountScope) {
			t.Fatalf("already committed revocation must reject admission: %v", err)
		}
	case <-time.After(5 * time.Second):
		t.Fatal("confirmation did not finish after releasing the lock")
	}
	upstream.afterRead = nil
	if db.RelationshipOperation.Query().CountX(ctx) != 0 {
		t.Fatal("revoked representative acquired durable ownership")
	}
	canJoin(dept.ID, "member-alice")

	// Revoke after admission and before the save transaction verifies authority.
	revokeAt := upstream.reads.Load() + 2
	upstream.afterRead = func() {
		if upstream.reads.Load() == revokeAt {
			db.DirectoryDepartment.UpdateOneID(dept.ID).SetMetadata(map[string]any{}).SaveX(ctx)
		}
	}
	rejected, err := service.ConfirmFirstJoin(ctx, alpha, member.ID, alphaPreview.Fingerprint, alphaPreview.OperationKey)
	if rejected != nil || !errors.Is(err, relayplanning.ErrRepresentativeAccountScope) {
		t.Fatalf("after revocation the original receipt must be unavailable: %#v, %v", rejected, err)
	}
	upstream.afterRead = nil
	if db.RelationshipOperationMapping.Query().Where(relationshipoperationmapping.ActiveEQ(true)).ExistX(ctx) ||
		db.RelayGroupMapping.GetX(ctx, alphaMapping).MemberAssignments[localID] != 0 {
		t.Fatal("rejected claim affected ownership or the roster")
	}
	canJoin(dept.ID, "member-alice")
	rejected, err = service.FirstJoinReceipt(ctx, alpha, alphaPreview.OperationKey)
	if err != nil || rejected.Status != "rejected" {
		t.Fatalf("reauthorized actor must see the original rejection: %#v, %v", rejected, err)
	}

	// Finish the preview before arming the failure on Confirm's post-admission read.
	alphaPreview = lookup(alpha)
	key := alphaPreview.OperationKey
	afterAdmissionRead := upstream.reads.Load() + 2
	upstream.unavailableAt.Store(afterAdmissionRead)
	result, err := service.ConfirmFirstJoin(ctx, alpha, member.ID, alphaPreview.Fingerprint, key)
	if err != nil || result == nil || result.Status != "pending" || result.OperationKey != key ||
		upstream.reads.Load() != afterAdmissionRead {
		t.Fatalf("lost readback must leave a durable pending result, got %#v, %v", result, err)
	}
	admittedKey := fmt.Sprintf("representative-first-join:%d:%d:%d:%s", alpha.ActorID, alpha.ProviderID, alpha.GroupID, key)
	pending := db.RelationshipOperation.Query().Where(relationshipoperation.OperationKeyEQ(admittedKey)).OnlyX(ctx)
	if pending.Lifecycle != relationshipoperation.LifecycleInterrupted ||
		!db.RelationshipOperationMapping.Query().Where(relationshipoperationmapping.OperationIDEQ(pending.ID),
			relationshipoperationmapping.MappingIDEQ(alphaMapping), relationshipoperationmapping.ActiveEQ(true)).ExistX(ctx) {
		t.Fatalf("post-admission failure did not preserve interrupted ownership: %+v", pending)
	}
	if got := db.RelayGroupMapping.GetX(ctx, alphaMapping).MemberAssignments[localID]; got != 0 {
		t.Fatalf("pending admission changed the roster: %d", got)
	}
	if _, err := service.ConfirmFirstJoin(ctx, betaReq, member.ID, betaPreview.Fingerprint, betaPreview.OperationKey); !errors.Is(err, relayplanning.ErrFirstJoinAssigned) {
		t.Fatalf("other direct representative could claim a pending employee: %v", err)
	}
	result, err = service.ConfirmFirstJoin(ctx, alpha, member.ID, alphaPreview.Fingerprint, key)
	if err != nil || result.Status != "completed" {
		t.Fatalf("reconciliation of the original operation did not complete: %#v, %v", result, err)
	}
	result, err = service.ConfirmFirstJoin(ctx, alpha, member.ID, alphaPreview.Fingerprint, key)
	if err != nil || result.Status != "completed" {
		t.Fatalf("response replay did not return stored completion: %#v, %v", result, err)
	}
	if db.RelationshipOperation.GetX(ctx, pending.ID).Lifecycle != relationshipoperation.LifecycleApplied ||
		db.RelationshipOperation.Query().Where(relationshipoperation.OperationKeyEQ(admittedKey)).CountX(ctx) != 1 ||
		db.RelationshipOperationMapping.Query().Where(relationshipoperationmapping.OperationIDEQ(pending.ID),
			relationshipoperationmapping.ActiveEQ(true)).ExistX(ctx) {
		t.Fatal("same-key recovery did not settle the original operation and release ownership")
	}
	saved := db.RelayGroupMapping.GetX(ctx, alphaMapping)
	sourceGroup, exists := saved.MemberSources[localID]
	if saved.MemberAssignments[localID] != 11 || !exists || sourceGroup != 0 ||
		db.RelayGroupMapping.GetX(ctx, betaMapping).MemberAssignments[localID] != 0 || len(upstream.events) != 0 {
		t.Fatalf("unexpected persisted assignment, source or Relay writes: %v, %v, %v", saved.MemberAssignments, saved.MemberSources, upstream.events)
	}

	// Release the synthetic employee for a second pair of competing requests.
	db.RelayGroupMapping.UpdateOneID(alphaMapping).SetMemberAssignments(map[string]int64{}).
		SetMemberSources(map[string]int64{}).AddBaselineRevision(1).SaveX(ctx)
	alphaPreview, betaPreview = lookup(alpha), lookup(betaReq)

	type outcome struct {
		result *relayplanning.FirstJoinResult
		err    error
	}
	// A Relay read failure cannot establish a refusal for this original key.
	denialPreview := lookup(alpha)
	unread := alphaPreview.OperationKey
	beforeAdmissionRead := upstream.reads.Load() + 1
	upstream.unavailableAt.Store(beforeAdmissionRead)
	operationsBefore := db.RelationshipOperation.Query().CountX(ctx)
	ownersBefore := db.RelationshipOperationMapping.Query().CountX(ctx)
	if result, err := service.ConfirmFirstJoin(ctx, alpha, member.ID, alphaPreview.Fingerprint, unread); result != nil ||
		!errors.Is(err, relayplanning.ErrFirstJoinReadUnknown) || upstream.reads.Load() != beforeAdmissionRead {
		t.Fatalf("failed read settled an operation: %#v, %v", result, err)
	}
	if _, err := service.FirstJoinReceipt(ctx, alpha, unread); !ent.IsNotFound(err) {
		t.Fatalf("a failed read must leave no terminal receipt: %v", err)
	}
	if db.RelationshipOperation.Query().CountX(ctx) != operationsBefore ||
		db.RelationshipOperationMapping.Query().CountX(ctx) != ownersBefore ||
		db.RelayGroupMapping.GetX(ctx, alphaMapping).MemberAssignments[localID] != 0 || len(upstream.events) != 0 {
		t.Fatal("pre-admission read failure affected operations, ownership, roster or Relay")
	}

	// A positive receipt that has been inserted but not committed isn't
	// visible to a read. The competing refusal must wait for the unique key.
	contested := alphaPreview.OperationKey
	storedKey := fmt.Sprintf("representative-first-join:%d:%d:%d:%s", alpha.ActorID, alpha.ProviderID, alpha.GroupID, contested)
	uncommitted, err := db.Tx(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer uncommitted.Rollback()
	op := uncommitted.RelationshipOperation.Create().SetOperationKey(storedKey).SetProviderID(alpha.ProviderID).
		SetPlatform("openai").SetInitiatedByUserID(alpha.ActorID).SetLifecycle("applied").
		SetBaselineSnapshot(map[string]any{}).SetBaselineFingerprint("fixture-baseline").
		SetTargetSnapshot(map[string]any{"representative_first_join": map[string]any{"UserID": member.ID}}).
		SetTargetFingerprint(alphaPreview.Fingerprint).SetSupportedDirections([]string{}).SaveX(ctx)
	uncommitted.RelationshipOperationStep.Create().SetOperationID(op.ID).SetStepKey("representative:first-join").
		SetAction("representative_first_join").SetRelationshipType("managed_member").SetDirection("target").
		SetLocalUserID(member.ID).SetReviewedResourceIds([]int64{}).SetExpectedResult(map[string]any{}).
		SetResumeSupported(false).SetRestoreSupported(false).SaveX(ctx)

	allSubscriptions := upstream.subscriptions
	upstream.subscriptions = nil
	for _, sub := range allSubscriptions {
		if sub.GroupID != alpha.GroupID {
			upstream.subscriptions = append(upstream.subscriptions, sub)
		}
	}
	denialInsert := make(chan struct{}, 1)
	db.RelationshipOperation.Use(func(next ent.Mutator) ent.Mutator {
		return ent.MutateFunc(func(ctx context.Context, mutation ent.Mutation) (ent.Value, error) {
			if m, ok := mutation.(*ent.RelationshipOperationMutation); ok && m.Op() == ent.OpCreate {
				if key, _ := m.OperationKey(); key == storedKey {
					denialInsert <- struct{}{}
				}
			}
			return next.Mutate(ctx, mutation)
		})
	})
	contender := make(chan outcome, 1)
	go func() {
		result, err := service.ConfirmFirstJoin(ctx, alpha, member.ID, alphaPreview.Fingerprint, contested)
		contender <- outcome{result, err}
	}()
	select {
	case <-denialInsert:
	case got := <-contender:
		t.Fatalf("no visible receipt must not settle the request: %#v, %v", got.result, got.err)
	case <-time.After(5 * time.Second):
		t.Fatal("refusal did not reach durable key arbitration")
	}
	if _, err := service.FirstJoinReceipt(ctx, alpha, contested); !ent.IsNotFound(err) {
		t.Fatalf("uncommitted result was returned as terminal: %v", err)
	}
	if err := uncommitted.Commit(); err != nil {
		t.Fatal(err)
	}
	select {
	case got := <-contender:
		if got.err != nil || got.result == nil || got.result.Status != "completed" {
			t.Fatalf("the committed original must win arbitration: %#v, %v", got.result, got.err)
		}
	case <-time.After(5 * time.Second):
		t.Fatal("refusal did not read the committed original")
	}
	denied := denialPreview.OperationKey
	if _, err := service.ConfirmFirstJoin(ctx, alpha, member.ID, denialPreview.Fingerprint, denied); !errors.Is(err, relayplanning.ErrFirstJoinNotAdmitted) {
		t.Fatalf("uncontested refusal must establish a durable result: %v", err)
	}
	upstream.subscriptions = allSubscriptions
	if result, err := service.ConfirmFirstJoin(ctx, alpha, member.ID, denialPreview.Fingerprint, denied); err != nil || result == nil || result.Status != "not_admitted" {
		t.Fatalf("a durable refusal cannot be admitted by a later same-key request: %#v, %v", result, err)
	}

	alphaPreview, betaPreview = lookup(alpha), lookup(betaReq)
	start := make(chan struct{})
	race := make(chan outcome, 2)
	compete := func(target relayplanning.RepresentativeAccountPoolRequest, preview relayplanning.FirstJoinPreview) {
		<-start
		result, err := service.ConfirmFirstJoin(ctx, target, member.ID, preview.Fingerprint, preview.OperationKey)
		race <- outcome{result, err}
	}
	go compete(alpha, alphaPreview)
	go compete(betaReq, betaPreview)
	close(start)
	winners := 0
	for range 2 {
		got := <-race
		if got.err == nil && got.result != nil && got.result.Status == "completed" {
			winners++
		} else if !errors.Is(got.err, relayplanning.ErrFirstJoinAssigned) {
			t.Fatalf("unexpected competing confirmation result: %#v, %v", got.result, got.err)
		}
	}
	gotAlpha := db.RelayGroupMapping.GetX(ctx, alphaMapping).MemberAssignments[localID]
	gotBeta := db.RelayGroupMapping.GetX(ctx, betaMapping).MemberAssignments[localID]
	if winners != 1 || (gotAlpha > 0) == (gotBeta > 0) || len(upstream.events) != 0 {
		t.Fatalf("competing mappings have a single winner and zero Relay writes: %d, %d, %d; %v", winners, gotAlpha, gotBeta, upstream.events)
	}

	t.Run("receipt uses the same snapshot as authorization", func(t *testing.T) {
		db.RelayGroupMapping.Update().Where(relaygroupmapping.IDIn(alphaMapping, betaMapping)).
			SetMemberAssignments(map[string]int64{}).SetMemberSources(map[string]int64{}).AddBaselineRevision(1).SaveX(ctx)
		admin := db.User.Create().SetUsername("admin").SetEmail("admin@example.com").SetAuthSource("ldap").SetRole("admin").SaveX(ctx)
		review := lookup(alpha)
		upstream.unavailableAt.Store(upstream.reads.Load() + 2)
		initialReceipt, err := service.ConfirmFirstJoin(ctx, alpha, member.ID, review.Fingerprint, review.OperationKey)
		if err != nil || initialReceipt == nil || initialReceipt.Status != "pending" {
			t.Fatalf("fixture must have a pending admitted operation: %#v, %v", initialReceipt, err)
		}
		operationKey := fmt.Sprintf("representative-first-join:%d:%d:%d:%s", alpha.ActorID, alpha.ProviderID, alpha.GroupID, review.OperationKey)
		operation := db.RelationshipOperation.Query().Where(relationshipoperation.OperationKeyEQ(operationKey)).OnlyX(ctx)

		type receiptReadKey struct{}
		readStarted, resumeRead := make(chan struct{}), make(chan struct{})
		readErr := errors.New("fixture receipt read failed")
		db.RelationshipOperation.Intercept(ent.InterceptFunc(func(next ent.Querier) ent.Querier {
			return ent.QuerierFunc(func(ctx context.Context, query ent.Query) (ent.Value, error) {
				switch ctx.Value(receiptReadKey{}) {
				case "fail":
					return nil, readErr
				case "pause":
					close(readStarted)
					select {
					case <-resumeRead:
					case <-ctx.Done():
						return nil, ctx.Err()
					}
				}
				return next.Query(ctx, query)
			})
		}))
		failing := context.WithValue(ctx, receiptReadKey{}, "fail")
		if result, err := service.FirstJoinReceipt(failing, alpha, review.OperationKey); result != nil || !errors.Is(err, readErr) {
			t.Fatalf("a failed receipt read must not declare a result: %#v, %v", result, err)
		}

		paused, cancel := context.WithTimeout(context.WithValue(ctx, receiptReadKey{}, "pause"), 10*time.Second)
		defer cancel()
		receipt := make(chan outcome, 1)
		go func() {
			result, err := service.FirstJoinReceipt(paused, alpha, review.OperationKey)
			receipt <- outcome{result, err}
		}()
		select {
		case <-readStarted:
		case <-paused.Done():
			t.Fatal("receipt did not reach the operation query after authorizing the representative")
		}

		// Revocation commits before the administrator settles the operation.
		db.DirectoryDepartment.UpdateOneID(dept.ID).SetMetadata(map[string]any{}).SaveX(ctx)
		if err := service.CancelReadOnlyFirstJoin(ctx, operation.ID, admin.ID); err != nil {
			t.Fatal(err)
		}
		close(resumeRead)
		select {
		case got := <-receipt:
			if got.err != nil || got.result == nil || got.result.Status != "pending" || got.result.OperationKey != review.OperationKey {
				t.Fatalf("receipt crossed the authorization snapshot: %#v, %v", got.result, got.err)
			}
		case <-paused.Done():
			t.Fatal("paused receipt did not finish")
		}

		if result, err := service.FirstJoinReceipt(ctx, alpha, review.OperationKey); result != nil || !errors.Is(err, relayplanning.ErrRepresentativeAccountScope) {
			t.Fatalf("revoked representative received a new receipt: %#v, %v", result, err)
		}
		settled, err := service.GetRelationshipOperation(ctx, operation.ID)
		if err != nil || settled == nil || settled.Lifecycle != string(relationshipoperation.LifecycleRestored) ||
			db.RelationshipOperationMapping.Query().Where(relationshipoperationmapping.OperationIDEQ(operation.ID),
				relationshipoperationmapping.ActiveEQ(true)).ExistX(ctx) ||
			db.RelayGroupMapping.GetX(ctx, alphaMapping).MemberAssignments[localID] != 0 || len(upstream.events) != 0 {
			t.Fatalf("administrator did not settle the pending operation without roster or Relay writes: %#v, %v", settled, err)
		}
		canJoin(dept.ID, "member-alice")
		if result, err := service.FirstJoinReceipt(ctx, alpha, review.OperationKey); err != nil || result == nil || result.Status != "rejected" {
			t.Fatalf("reauthorized representative could not read the settled receipt: %#v, %v", result, err)
		}
	})
}
