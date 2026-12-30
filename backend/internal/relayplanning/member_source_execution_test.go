package relayplanning

import (
	"context"
	"errors"
	"fmt"
	"sort"
	"strings"
	"testing"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/relationshipoperation"
	"github.com/ai-efficiency/backend/ent/relationshipoperationstep"
	entuser "github.com/ai-efficiency/backend/ent/user"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/testdb"
)

// memberSourceFixture reproduces the production shape of item 79: a Mapping
// whose migration source is Group 20, an already-managed member (dave) whose
// recorded source is 20 although Relay no longer lists that subscription, and
// a candidate (carol) who is subscribed to both the source Group 20 and the
// Target Group 102 with her API Key still bound to Group 20.
type memberSourceFixture struct {
	service  *Service
	client   *ent.Client
	provider *replanRetryProvider
	mapping  *ent.RelayGroupMapping
	alice    *ent.User
	dave     *ent.User
	carol    *ent.User
}

func newMemberSourceFixture(t *testing.T) *memberSourceFixture {
	t.Helper()
	return seedMemberSourceFixture(t, testdb.Open(t))
}

func seedMemberSourceFixture(t *testing.T, client *ent.Client) *memberSourceFixture {
	t.Helper()
	ctx := context.Background()
	providerRow := client.RelayProvider.Create().SetName("relay-member-source-test").SetDisplayName("Relay Member Source Test").SetBaseURL("https://relay.example.com").SetAdminAPIKey("test-admin-key").SetRelayType("sub2api").SaveX(ctx)
	departmentID := "dept-sources"
	source, run := createRelayPlanningDirectorySnapshot(t, ctx, client, departmentID)
	newUser := func(name, email string, relayID int) *ent.User {
		user := client.User.Create().SetUsername(name).SetEmail(email).SetAuthSource(entuser.AuthSourceLdap).SetRelayUserID(relayID).SaveX(ctx)
		member := client.DirectoryMember.Create().SetSourceID(source.ID).SetExternalID("member-" + name).SetEmailNormalized(user.Email).SetDisplayName(user.Username).SetDepartmentExternalID(departmentID).SetMatchedUserID(user.ID).SetLastSeenRunID(run.ID).SaveX(ctx)
		client.DirectoryMemberDepartment.Create().SetSourceID(source.ID).SetDirectoryMemberID(member.ID).SetMemberExternalID(member.ExternalID).SetMemberEmailNormalized(member.EmailNormalized).SetDepartmentExternalID(departmentID).SetLastSeenRunID(run.ID).SaveX(ctx)
		return user
	}
	alice := newUser("alice", "alice@example.com", 1002)
	dave := newUser("dave", "dave@example.org", 1005)
	carol := newUser("carol", "carol@example.net", 1004)
	provider := &replanRetryProvider{
		groups: []relay.Group{
			{ID: 10, Name: "Template", Platform: "openai"},
			{ID: 20, Name: "Source", Platform: "openai"},
			{ID: 101, Name: "Target A", Platform: "openai"},
			{ID: 102, Name: "Target B", Platform: "openai"},
		},
		relayUsers: map[int64]relay.User{
			1002: {ID: 1002, Username: "alice", Email: "alice@example.com"},
			1004: {ID: 1004, Username: "carol", Email: "carol@example.net"},
			1005: {ID: 1005, Username: "dave", Email: "dave@example.org"},
		},
		subscriptions: []relay.UserSubscription{
			{UserID: 1002, GroupID: 101, Status: "active"},
			{UserID: 1005, GroupID: 101, Status: "active"},
			{UserID: 1004, GroupID: 20, Status: "active"},
			{UserID: 1004, GroupID: 102, Status: "active"},
		},
		keys: []relay.APIKey{{ID: 5001, UserID: 1004, GroupID: 20, Status: "active"}},
	}
	service := NewService(client, relayPlanningProviderResolver(func(context.Context, int) (relay.Provider, error) { return provider, nil }), nil)
	mapping := client.RelayGroupMapping.Create().SetProviderID(providerRow.ID).SetDepartmentExternalID(departmentID).SetDepartmentName("Department Sources").SetPlatform("openai").SetTemplateGroupID(10).SetTemplateGroupName("Template").SetSourceGroupID(20).SetSourceGroupName("Source").SetGroupIds([]int64{101, 102}).
		SetMemberAssignments(map[string]int64{fmt.Sprint(alice.ID): 101, fmt.Sprint(dave.ID): 101}).
		SetMemberSources(map[string]int64{fmt.Sprint(dave.ID): 20}).
		SetOperationState(map[string]map[string]string{
			"member:" + fmt.Sprint(alice.ID): {"subscription": "succeeded", "source_removal": "succeeded", "target_group_id": "101"},
			"member:" + fmt.Sprint(dave.ID):  {"subscription": "succeeded", "source_removal": "succeeded", "target_group_id": "101"},
		}).SetStatus("active").SetWeeklyCostTarget(2500).SaveX(ctx)
	return &memberSourceFixture{service: service, client: client, provider: provider, mapping: mapping, alice: alice, dave: dave, carol: carol}
}

func (f *memberSourceFixture) request(carolSource int64) ExecuteRequest {
	return ExecuteRequest{PreviewRequest: PreviewRequest{
		SelectedUserIDs: []int{f.alice.ID, f.dave.ID, f.carol.ID},
		Assignments: []Assignment{
			{Index: 0, UserIDs: []int{f.alice.ID, f.dave.ID}},
			{Index: 1, UserIDs: []int{f.carol.ID}},
		},
		MemberSources: map[string]int64{fmt.Sprint(f.carol.ID): carolSource},
	}}
}

func (f *memberSourceFixture) preview(t *testing.T, req ExecuteRequest) *Plan {
	t.Helper()
	plan, err := f.service.Replan(context.Background(), f.mapping.ID, req.SelectedUserIDs, req.Assignments, req.MemberSources, req.RemovedUserIDs, req.MemberActions, req.AdoptRelayUserIDs)
	if err != nil {
		t.Fatalf("Replan() error = %v", err)
	}
	return plan
}

func (f *memberSourceFixture) execute(t *testing.T, key string, req ExecuteRequest) (*ExecutionResult, error) {
	t.Helper()
	plan := f.preview(t, req)
	req.OperationKey = key
	req.ExpectedRelationshipFingerprint = plan.RelationshipFingerprint
	return f.service.ExecuteReplan(context.Background(), f.mapping.ID, req)
}

func (f *memberSourceFixture) stepKeys(t *testing.T) []string {
	t.Helper()
	steps := f.client.RelationshipOperationStep.Query().AllX(context.Background())
	keys := make([]string, 0, len(steps))
	for _, step := range steps {
		keys = append(keys, step.StepKey)
	}
	sort.Strings(keys)
	return keys
}

func (f *memberSourceFixture) carolSubscriptions() string {
	f.provider.mu.Lock()
	defer f.provider.mu.Unlock()
	groups := []string{}
	for _, subscription := range f.provider.subscriptions {
		if subscription.UserID == 1004 {
			groups = append(groups, fmt.Sprint(subscription.GroupID))
		}
	}
	sort.Strings(groups)
	return strings.Join(groups, ",")
}

func TestExecuteReplanJoinOnlyKeepsSourceSubscriptionAndAPIKey(t *testing.T) {
	f := newMemberSourceFixture(t)
	ctx := context.Background()
	req := f.request(0)
	plan := f.preview(t, req)
	for _, target := range plan.TargetSummaries {
		if len(target.Subscriptions) > 0 || len(target.APIKeys) > 0 {
			t.Fatalf("join-only preview lists Relay writes: target %d subscriptions %+v keys %+v", target.Index, target.Subscriptions, target.APIKeys)
		}
	}
	result, err := f.execute(t, "join-only-op", req)
	if err != nil {
		t.Fatalf("ExecuteReplan() error = %v", err)
	}
	if got := f.carolSubscriptions(); got != "102,20" {
		t.Fatalf("carol subscriptions after join-only = %s, want 102,20 (source subscription must stay)", got)
	}
	f.provider.mu.Lock()
	bound, assignments := append([]string(nil), f.provider.bound...), f.provider.assignmentCalls
	f.provider.mu.Unlock()
	if len(bound) != 0 || assignments != 0 {
		t.Fatalf("join-only wrote to Relay: key moves %v, subscription assignments %d", bound, assignments)
	}
	if got := f.provider.keys[0].GroupID; got != 20 {
		t.Fatalf("API Key 5001 group = %d, want 20", got)
	}
	var carolResult *MemberResult
	for index := range result.Members {
		if result.Members[index].UserID == f.carol.ID {
			carolResult = &result.Members[index]
		}
	}
	if carolResult == nil || carolResult.SourceRemoval == "succeeded" || len(carolResult.APIKeys) != 0 {
		t.Fatalf("carol result = %+v, want no source removal and no key move", carolResult)
	}
	want := fmt.Sprintf("target:1:member:%d:add", f.carol.ID)
	if got := strings.Join(f.stepKeys(t), ","); got != want {
		t.Fatalf("durable steps = %s, want only %s", got, want)
	}
	if operation := f.client.RelationshipOperation.Query().OnlyX(ctx); operation.Lifecycle != relationshipoperation.LifecycleApplied {
		t.Fatalf("operation lifecycle = %q, want applied", operation.Lifecycle)
	}
}

func TestExecuteReplanExplicitMigrationRecordsSubscriptionAndKeySteps(t *testing.T) {
	f := newMemberSourceFixture(t)
	ctx := context.Background()
	req := f.request(20)
	if _, err := f.execute(t, "migrate-op", req); err != nil {
		t.Fatalf("ExecuteReplan() error = %v", err)
	}
	if got := f.carolSubscriptions(); got != "102" {
		t.Fatalf("carol subscriptions after reviewed migration = %s, want 102", got)
	}
	if got := f.provider.keys[0].GroupID; got != 102 {
		t.Fatalf("API Key 5001 group = %d, want 102", got)
	}
	keys := strings.Join(f.stepKeys(t), ",")
	for _, want := range []string{
		fmt.Sprintf("target:1:member:%d:move", f.carol.ID),
		"target:1:subscription:1004:remove:20",
		"target:1:api-keys:1004:20:102",
	} {
		if !strings.Contains(keys, want) {
			t.Fatalf("durable steps = %s, missing %s", keys, want)
		}
	}
	steps := f.client.RelationshipOperationStep.Query().Where(relationshipoperationstep.StepKeyHasPrefix("target:1:")).AllX(ctx)
	for _, step := range steps {
		if step.Lifecycle != relationshipoperationstep.LifecycleReadbackVerified {
			t.Fatalf("step %s lifecycle = %s, want readback_verified", step.StepKey, step.Lifecycle)
		}
	}
}

func TestExecuteReplanKeepsRecordedSourcesOfUnrelatedMembers(t *testing.T) {
	f := newMemberSourceFixture(t)
	ctx := context.Background()
	if _, err := f.execute(t, "join-only-sources-op", f.request(0)); err != nil {
		t.Fatalf("ExecuteReplan() error = %v", err)
	}
	mapping := f.client.RelayGroupMapping.GetX(ctx, f.mapping.ID)
	if got := mapping.MemberSources[fmt.Sprint(f.dave.ID)]; got != 20 {
		t.Fatalf("dave member source = %d (all %v), want the recorded 20 untouched", got, mapping.MemberSources)
	}
	if got := mapping.MemberAssignments[fmt.Sprint(f.carol.ID)]; got != 102 {
		t.Fatalf("carol assignment = %d, want 102", got)
	}
	if _, recorded := mapping.MemberSources[fmt.Sprint(f.carol.ID)]; recorded {
		t.Fatalf("join-only member must not record a migration source: %v", mapping.MemberSources)
	}
}

func TestExecuteReplanRejectsExecutionThatDiffersFromReviewedEffectsBeforeAnyWrite(t *testing.T) {
	f := newMemberSourceFixture(t)
	ctx := context.Background()
	// The user reviewed a join-only preview, then the request carries a reviewed
	// migration for the same member.
	reviewed := f.preview(t, f.request(0))
	req := f.request(20)
	executed := f.preview(t, req)
	req.OperationKey = "differs-op"
	req.ExpectedRelationshipFingerprint = executed.RelationshipFingerprint
	req.ExpectedEffectsFingerprint = reviewed.EffectsFingerprint
	if reviewed.EffectsFingerprint == "" || reviewed.EffectsFingerprint == executed.EffectsFingerprint {
		t.Fatalf("effects fingerprints must differ between join-only and migration: %q vs %q", reviewed.EffectsFingerprint, executed.EffectsFingerprint)
	}
	_, err := f.service.ExecuteReplan(ctx, f.mapping.ID, req)
	var stale *StalePlanError
	if !errors.As(err, &stale) || stale.RefreshedPlan == nil || stale.RefreshedPlan.EffectsFingerprint != executed.EffectsFingerprint {
		t.Fatalf("ExecuteReplan() error = %v, want StalePlanError with the refreshed plan", err)
	}
	f.provider.mu.Lock()
	writes := len(f.provider.bound) + f.provider.assignmentCalls
	f.provider.mu.Unlock()
	if writes != 0 || f.carolSubscriptions() != "102,20" {
		t.Fatalf("Relay changed before rejection: writes=%d subscriptions=%s", writes, f.carolSubscriptions())
	}
	if count := f.client.RelationshipOperation.Query().CountX(ctx); count != 0 {
		t.Fatalf("Relationship Operations = %d, want none for a rejected execution", count)
	}
	// The matching reviewed effect set executes.
	req.ExpectedEffectsFingerprint = executed.EffectsFingerprint
	if _, err := f.service.ExecuteReplan(ctx, f.mapping.ID, req); err != nil {
		t.Fatalf("ExecuteReplan() with matching effects error = %v", err)
	}
}

func TestExecuteReplanRecordedWritesMatchPlannedEffects(t *testing.T) {
	for _, source := range []int64{0, 20} {
		f := newMemberSourceFixture(t)
		plan := f.preview(t, f.request(source))
		planned := 0
		for _, target := range plan.TargetSummaries {
			planned += len(target.Subscriptions) + len(target.APIKeys)
		}
		if _, err := f.execute(t, fmt.Sprintf("writes-%d", source), f.request(source)); err != nil {
			t.Fatalf("source %d: ExecuteReplan() error = %v", source, err)
		}
		recorded := f.client.RelationshipOperationStep.Query().Where(relationshipoperationstep.RelationshipTypeIn("subscription", "api_keys")).CountX(context.Background())
		if recorded != planned {
			t.Fatalf("source %d: recorded subscription/key steps = %d, planned = %d", source, recorded, planned)
		}
		f.provider.mu.Lock()
		writes := len(f.provider.bound)
		f.provider.mu.Unlock()
		if (source == 0) != (writes == 0) {
			t.Fatalf("source %d: key moves = %d", source, writes)
		}
	}
}

func TestReviewedSourceIsBoundEvenForLegacyClient(t *testing.T) {
	f := newMemberSourceFixture(t)
	reviewed := f.preview(t, f.request(0))
	req := f.request(20)
	req.OperationKey = "legacy-stale-intent"
	req.ExpectedRelationshipFingerprint = reviewed.RelationshipFingerprint
	_, err := f.service.ExecuteReplan(context.Background(), f.mapping.ID, req)
	var stale *StalePlanError
	if !errors.As(err, &stale) || len(f.stepKeys(t)) != 0 || len(f.provider.bound) > 0 || f.carolSubscriptions() != "102,20" {
		t.Fatalf("changed intent was not rejected before writes: err=%v steps=%v keys=%v", err, f.stepKeys(t), f.provider.bound)
	}
}

func TestReviewedSourceHandlesAbsentTargetSubscription(t *testing.T) {
	for _, source := range []int64{0, 20} {
		f := newMemberSourceFixture(t)
		f.provider.subscriptions = f.provider.subscriptions[:3]
		req := f.request(source)
		if _, err := f.execute(t, "add-to-new-target", req); err != nil {
			t.Fatal(err)
		}
		wantSubs, wantKey := "102,20", int64(20)
		if source != 0 {
			wantSubs, wantKey = "102", 102
		}
		steps := strings.Join(f.stepKeys(t), ",")
		if got := f.carolSubscriptions(); got != wantSubs || f.provider.keys[0].GroupID != wantKey || f.provider.assignmentCalls != 1 || !strings.Contains(steps, "subscription:1004:add:102") || (source > 0) != strings.Contains(steps, "subscription:1004:remove:20") {
			t.Fatalf("source %d subscriptions=%s assignments=%d key group=%d steps=%s", source, got, f.provider.assignmentCalls, f.provider.keys[0].GroupID, steps)
		}
	}
}

func TestReviewedSourceKeepsProvenanceAcrossTargetMoves(t *testing.T) {
	f := newMemberSourceFixture(t)
	req := f.request(0)
	req.Assignments[0].UserIDs = []int{f.alice.ID}
	req.Assignments[1].UserIDs = []int{f.dave.ID, f.carol.ID}
	// A retained member with no recorded source also holds the default subscription.
	f.provider.subscriptions = append(f.provider.subscriptions, relay.UserSubscription{UserID: 1002, GroupID: 20, Status: "active"})
	if _, err := f.execute(t, "move-between-targets", req); err != nil {
		t.Fatal(err)
	}
	row := f.client.RelayGroupMapping.GetX(context.Background(), f.mapping.ID)
	if len(row.MemberSources) != 1 || row.MemberSources[fmt.Sprint(f.dave.ID)] != 20 {
		t.Fatalf("member sources changed: %v", row.MemberSources)
	}
}

func TestReviewedSourceRestoreLeavesPreexistingTargetKeysAlone(t *testing.T) {
	ctx := context.Background()
	f := newMemberSourceFixture(t)
	f.provider.keys = append(f.provider.keys, relay.APIKey{ID: 5002, UserID: 1004, GroupID: 102, Status: "active"})
	f.provider.bindFailures = 1
	if _, err := f.execute(t, "interrupted-move", f.request(20)); err != nil {
		t.Fatal(err)
	}
	op := f.client.RelationshipOperation.Query().OnlyX(ctx)
	if op.Lifecycle != relationshipoperation.LifecycleInterrupted {
		t.Fatalf("operation not interrupted: %v", op.Lifecycle)
	}
	p := &recoveryProvider{replanRetryProvider: f.provider, groups: f.provider.groups}
	run := NewService(f.client, relayPlanningProviderResolver(func(context.Context, int) (relay.Provider, error) { return p, nil }), nil)
	if _, err := run.Recover(ctx, RecoveryRequest{OperationID: op.ID, Direction: RecoveryRestore, InitiatedByUserID: f.alice.ID}); err != nil {
		t.Fatal(err)
	}
	if f.provider.keys[1].GroupID != 102 {
		t.Fatalf("Restore moved a preexisting target Key: %+v", f.provider.bound)
	}
}

func TestReviewedSourceResumeTransfersOnlyReviewedMember(t *testing.T) {
	ctx := context.Background()
	f := newMemberSourceFixture(t)
	alice, carol := fmt.Sprint(f.alice.ID), fmt.Sprint(f.carol.ID)
	source := f.client.RelayGroupMapping.Create().SetProviderID(f.mapping.ProviderID).SetDepartmentExternalID("other").SetDepartmentName("Other").SetPlatform("openai").SetGroupIds([]int64{20}).SetMemberAssignments(map[string]int64{alice: 20, carol: 20}).SetMemberSources(map[string]int64{alice: 10, carol: 10}).SaveX(ctx)
	f.provider.subscriptions = append(f.provider.subscriptions, relay.UserSubscription{UserID: 1002, GroupID: 20, Status: "active"})
	req := f.request(0)
	req.MemberActions = map[string]MemberAction{carol: {Mode: "move_here", FromMappingID: source.ID}}
	f.provider.bindFailures = 1
	if _, err := f.execute(t, "interrupted-cross", req); err != nil {
		t.Fatal(err)
	}
	op := f.client.RelationshipOperation.Query().OnlyX(ctx)
	p := &recoveryProvider{replanRetryProvider: f.provider, groups: f.provider.groups}
	run := NewService(f.client, relayPlanningProviderResolver(func(context.Context, int) (relay.Provider, error) { return p, nil }), nil)
	if _, err := run.Recover(ctx, RecoveryRequest{OperationID: op.ID, Direction: RecoveryResume, InitiatedByUserID: f.alice.ID}); err != nil {
		t.Fatal(err)
	}
	old := f.client.RelayGroupMapping.GetX(ctx, source.ID)
	dst := f.client.RelayGroupMapping.GetX(ctx, f.mapping.ID)
	if old.MemberAssignments[alice] != 20 || old.MemberSources[alice] != 10 || old.MemberAssignments[carol] != 0 || dst.MemberSources[carol] != 10 || dst.MemberSources[fmt.Sprint(f.dave.ID)] != 20 {
		t.Fatalf("unexpected peer transfer: source assignments=%v source provenance=%v destination provenance=%v", old.MemberAssignments, old.MemberSources, dst.MemberSources)
	}
}

func TestReviewedSourceRejectsOmittedManagedMember(t *testing.T) {
	f := newMemberSourceFixture(t)
	req := f.request(0)
	req.Assignments[0].UserIDs = []int{f.alice.ID}
	_, err := f.execute(t, "omitted-user", req)
	if err == nil || len(f.stepKeys(t)) != 0 {
		t.Fatalf("implicit removal was not rejected before writes: %v", err)
	}
}

func TestReviewedSourceRejectsRecoveryAfterExternalKeyMove(t *testing.T) {
	ctx := context.Background()
	f := newMemberSourceFixture(t)
	f.provider.subscriptions = f.provider.subscriptions[:3]
	f.provider.bindFailures = 1
	if _, err := f.execute(t, "failure-before-external-move", f.request(20)); err != nil {
		t.Fatal(err)
	}
	op := f.client.RelationshipOperation.Query().OnlyX(ctx)
	f.provider.keys[0].GroupID = 101
	p := &recoveryProvider{replanRetryProvider: f.provider, groups: f.provider.groups}
	run := NewService(f.client, relayPlanningProviderResolver(func(context.Context, int) (relay.Provider, error) { return p, nil }), nil)
	_, err := run.Recover(ctx, RecoveryRequest{OperationID: op.ID, Direction: RecoveryResume, InitiatedByUserID: f.alice.ID})
	var blocked *ExternalRecoveryBlockerError
	if !errors.As(err, &blocked) || f.provider.keys[0].GroupID != 101 || f.carolSubscriptions() != "102,20" {
		t.Fatalf("third-party move overwritten: err=%v keys=%v subscriptions=%v", err, f.provider.bound, f.carolSubscriptions())
	}
}

func initialSourceRequest(t *testing.T) (*memberSourceFixture, PreviewRequest) {
	t.Helper()
	f := newMemberSourceFixture(t)
	key := fmt.Sprint(f.carol.ID)
	f.mapping.Update().SetDepartmentExternalID("other").SetMemberAssignments(map[string]int64{key: 102}).SaveX(context.Background())
	return f, PreviewRequest{ProviderID: f.mapping.ProviderID, Platform: "openai", DepartmentID: "dept-sources", TemplateGroupID: 10, SourceGroupID: 20, WeeklyCostTarget: 2500, GroupCount: 1, SelectedUserIDs: []int{f.carol.ID}, Assignments: []Assignment{{Index: 0, UserIDs: []int{f.carol.ID}}}, MemberSources: map[string]int64{key: 20}}
}

func TestInitialPlanRejectsMoveHereBeforeAnyWrite(t *testing.T) {
	ctx := context.Background()
	f, req := initialSourceRequest(t)
	key := fmt.Sprint(f.carol.ID)
	req.MemberActions = map[string]MemberAction{key: {Mode: "move_here", FromMappingID: f.mapping.ID}}
	if _, err := f.service.Preview(ctx, req); err == nil || !strings.Contains(err.Error(), "move_here") {
		t.Errorf("expected unsupported move_here in initial preview, got %v", err)
	}
	_, err := f.service.Execute(ctx, ExecuteRequest{PreviewRequest: req, OperationKey: "initial-transfer", ExpectedRelationshipFingerprint: "old-client"})
	if err == nil || f.client.RelationshipOperation.Query().CountX(ctx) > 0 || len(f.provider.bound) != 0 || f.carolSubscriptions() != "102,20" {
		t.Fatalf("unsafe initial transfer: %v, steps=%v", err, f.stepKeys(t))
	}
}

func TestInitialPlanAdditionalOverridesPositiveSourceWithoutAffectingOrdinaryMigration(t *testing.T) {
	ctx := context.Background()
	f, req := initialSourceRequest(t)
	key := fmt.Sprint(f.carol.ID)
	req.MemberActions = map[string]MemberAction{key: {Mode: "add_additionally", FromMappingID: f.mapping.ID}}
	plan, err := f.service.Preview(ctx, req)
	if err != nil {
		t.Fatal(err)
	}
	candidate := candidateByUserID(plan.Candidates, f.carol.ID)
	if candidate.SourceGroupID != 0 || candidate.Disposition != "target_only" || len(plan.TargetSummaries[0].Subscriptions) != 1 || len(plan.TargetSummaries[0].APIKeys) != 0 {
		t.Errorf("additional still eligible for migration: source=%d disposition=%s summary=%+v", candidate.SourceGroupID, candidate.Disposition, plan.TargetSummaries[0])
	}
	// A removed search result may leave a stale action in older clients.
	req.MemberActions = map[string]MemberAction{fmt.Sprint(f.alice.ID): {Mode: "move_here", FromMappingID: f.mapping.ID}}
	ordinary, err := f.service.Preview(ctx, req)
	if err != nil {
		t.Fatal(err)
	}
	if candidateByUserID(ordinary.Candidates, f.carol.ID).SourceGroupID != 20 || len(ordinary.TargetSummaries[0].APIKeys) != 1 || len(ordinary.TargetSummaries[0].Subscriptions) != 2 {
		t.Fatalf("ordinary migration lost reviewed Source: %+v", ordinary.TargetSummaries[0])
	}
}
