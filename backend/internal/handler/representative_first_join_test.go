package handler

import (
	"context"
	"errors"
	"strconv"
	"sync/atomic"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/ent/directorydepartment"
	"github.com/ai-efficiency/backend/ent/relationshipoperationmapping"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/relayplanning"
	"github.com/ai-efficiency/backend/internal/testdb"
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
	}), nil).WithRepresentativeFirstJoin(true)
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

	db.DirectoryDepartment.UpdateOneID(dept.ID).SetMetadata(map[string]any{}).SaveX(ctx)
	if _, err := service.ConfirmFirstJoin(ctx, alpha, member.ID, alphaPreview.Fingerprint, uuid.NewString()); !errors.Is(err, relayplanning.ErrRepresentativeAccountScope) {
		t.Fatalf("expected revoked authority to block confirmation, got %v", err)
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
		_, err := service.ConfirmFirstJoin(ctx, alpha, member.ID, alphaPreview.Fingerprint, uuid.NewString())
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
	rejected, err := service.ConfirmFirstJoin(ctx, alpha, member.ID, alphaPreview.Fingerprint, uuid.NewString())
	if err != nil || rejected.Status != "rejected" {
		t.Fatalf("revocation before save must settle as rejected: %#v, %v", rejected, err)
	}
	upstream.afterRead = nil
	if db.RelationshipOperationMapping.Query().Where(relationshipoperationmapping.ActiveEQ(true)).ExistX(ctx) ||
		db.RelayGroupMapping.GetX(ctx, alphaMapping).MemberAssignments[localID] != 0 {
		t.Fatal("rejected claim affected ownership or the roster")
	}
	canJoin(dept.ID, "member-alice")

	// Lose the second read (after persisting the admission) for the winner.
	upstream.unavailableAt.Store(upstream.reads.Load() + 2)
	key := uuid.NewString()
	result, err := service.ConfirmFirstJoin(ctx, alpha, member.ID, alphaPreview.Fingerprint, key)
	if err != nil || result.Status != "pending" {
		t.Fatalf("lost readback must leave a durable pending result, got %#v, %v", result, err)
	}
	if got := db.RelayGroupMapping.GetX(ctx, alphaMapping).MemberAssignments[localID]; got != 0 {
		t.Fatalf("pending admission changed the roster: %d", got)
	}
	if _, err := service.ConfirmFirstJoin(ctx, betaReq, member.ID, betaPreview.Fingerprint, uuid.NewString()); !errors.Is(err, relayplanning.ErrFirstJoinAssigned) {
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
	start := make(chan struct{})
	race := make(chan outcome, 2)
	compete := func(target relayplanning.RepresentativeAccountPoolRequest, preview relayplanning.FirstJoinPreview) {
		<-start
		result, err := service.ConfirmFirstJoin(ctx, target, member.ID, preview.Fingerprint, uuid.NewString())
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
}
