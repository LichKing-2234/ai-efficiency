package relayplanning

import (
	"context"
	"errors"
	"fmt"
	"reflect"
	"strings"
	"testing"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/relationshipoperation"
	"github.com/ai-efficiency/backend/ent/relationshipoperationattempt"
	"github.com/ai-efficiency/backend/ent/relationshipoperationmapping"
	"github.com/ai-efficiency/backend/ent/relationshipoperationstep"
	entuser "github.com/ai-efficiency/backend/ent/user"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/testdb"
)

func TestStructuralLegacyAmbiguityRequiresExactMemberIdentityAndFrozenResources(t *testing.T) {
	valid := map[string]map[string]string{
		"operation": {"status": "needs_retry", "intent_hash": "v1:reviewed"},
		"member:1":  {"subscription": "failed", "step_identity": "v1:step", "reviewed_api_key_ids": ""},
	}
	if reason := structuralLegacyAmbiguity(valid); reason != "" {
		t.Fatalf("valid explicit empty Key set reason = %q", reason)
	}
	tests := []struct {
		name, want string
		state      map[string]map[string]string
	}{
		{name: "missing intent", want: "missing_intent_identity", state: map[string]map[string]string{"operation": {"status": "needs_retry"}}},
		{name: "missing step", want: "missing_step_identity", state: map[string]map[string]string{"operation": {"intent_hash": "v1:x"}, "member:1": {"subscription": "failed", "reviewed_api_key_ids": ""}}},
		{name: "missing Key set", want: "missing_reviewed_resource_set", state: map[string]map[string]string{"operation": {"intent_hash": "v1:x"}, "member:1": {"subscription": "failed", "step_identity": "v1:y"}}},
		{name: "malformed member", want: "malformed_member_identity", state: map[string]map[string]string{"operation": {"intent_hash": "v1:x"}, "member:alice": {"subscription": "failed", "step_identity": "v1:y", "reviewed_api_key_ids": ""}}},
		{name: "unsupported effect", want: "unsupported_legacy_effect", state: map[string]map[string]string{"operation": {"intent_hash": "v1:x"}, "group:0": {"status": "failed"}}},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			if got := structuralLegacyAmbiguity(tt.state); got != tt.want {
				t.Fatalf("reason = %q, want %q", got, tt.want)
			}
		})
	}
}

func TestLegacyMigrationDryRunAndApplyAreFailClosedAndRelayReadOnly(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	service, provider, actor, exactMapping := createLegacyMigrationFixture(t, ctx, client)
	ambiguous := client.RelayGroupMapping.Create().SetProviderID(exactMapping.ProviderID).SetDepartmentExternalID("dept-ambiguous").SetDepartmentName("Ambiguous").SetPlatform("openai").SetTemplateGroupID(10).SetGroupIds([]int64{301}).SetStatus("needs_retry").SetOperationState(map[string]map[string]string{"operation": {"status": "needs_retry"}, "member:999": {"subscription": "failed"}}).SaveX(ctx)
	aligned := client.RelayGroupMapping.Create().SetProviderID(exactMapping.ProviderID).SetDepartmentExternalID("dept-aligned").SetDepartmentName("Aligned").SetPlatform("openai").SetTemplateGroupID(10).SetGroupIds([]int64{201}).SetStatus("active").SaveX(ctx)

	dry, err := service.AuditLegacyOperations(ctx)
	if err != nil {
		t.Fatalf("AuditLegacyOperations() error = %v", err)
	}
	if dry.Apply || dry.Counts[string(LegacyAligned)] != 1 || dry.Counts[string(LegacyReconstructibleCandidate)] != 1 || dry.Counts[string(LegacyBlockedManualReview)] != 1 {
		t.Fatalf("dry-run report = %+v", dry)
	}
	if count := client.RelationshipOperation.Query().CountX(ctx); count != 0 {
		t.Fatalf("dry-run created %d Operations", count)
	}
	legacyBefore := client.RelayGroupMapping.GetX(ctx, exactMapping.ID).OperationState

	report, err := service.MigrateLegacyOperations(ctx, LegacyMigrationRequest{Apply: true, InitiatedByUserID: actor.ID})
	if err != nil {
		t.Fatalf("MigrateLegacyOperations() error = %v", err)
	}
	if report.Counts[string(LegacyMigratedResumeOnly)] != 1 || report.Counts[string(LegacyBlockedManualReview)] != 1 || report.Counts[string(LegacyAligned)] != 1 {
		t.Fatalf("apply report = %+v", report)
	}
	if provider.assignmentCalls != 0 || len(provider.bound) != 0 {
		t.Fatalf("legacy migration wrote Relay: assignments=%d bindings=%v", provider.assignmentCalls, provider.bound)
	}
	if got := client.RelayGroupMapping.GetX(ctx, aligned.ID); got.BaselineRevision != 1 {
		t.Fatalf("aligned baseline revision = %d, want 1", got.BaselineRevision)
	}
	if client.RelationshipOperationMapping.Query().Where(relationshipoperationmapping.MappingIDEQ(aligned.ID)).ExistX(ctx) {
		t.Fatal("aligned Mapping received synthetic Operation history")
	}
	if got := client.RelayGroupMapping.GetX(ctx, exactMapping.ID); !reflect.DeepEqual(got.OperationState, legacyBefore) {
		t.Fatalf("legacy evidence changed: before=%v after=%v", legacyBefore, got.OperationState)
	}
	exactOwner := client.RelationshipOperationMapping.Query().Where(relationshipoperationmapping.MappingIDEQ(exactMapping.ID), relationshipoperationmapping.ActiveEQ(true)).OnlyX(ctx)
	exactOperation := client.RelationshipOperation.GetX(ctx, exactOwner.OperationID)
	if exactOperation.Lifecycle != relationshipoperation.LifecycleInterrupted || !reflect.DeepEqual(exactOperation.SupportedDirections, []string{"resume"}) {
		t.Fatalf("exact Operation = lifecycle:%q directions:%v", exactOperation.Lifecycle, exactOperation.SupportedDirections)
	}
	steps := client.RelationshipOperationStep.Query().Where(relationshipoperationstep.OperationIDEQ(exactOperation.ID)).AllX(ctx)
	if len(steps) == 0 {
		t.Fatal("exact migration created no immutable steps")
	}
	for _, step := range steps {
		if !step.ResumeSupported || step.RestoreSupported {
			t.Fatalf("migrated step %q directions = resume:%t restore:%t", step.StepKey, step.ResumeSupported, step.RestoreSupported)
		}
		if step.RelationshipType == "api_keys" && fmt.Sprint(step.ReviewedResourceIds) != "[501]" {
			t.Fatalf("migrated reviewed Key IDs = %v, want [501]", step.ReviewedResourceIds)
		}
	}
	blockedOwner := client.RelationshipOperationMapping.Query().Where(relationshipoperationmapping.MappingIDEQ(ambiguous.ID), relationshipoperationmapping.ActiveEQ(true)).OnlyX(ctx)
	blocked := client.RelationshipOperation.GetX(ctx, blockedOwner.OperationID)
	if blocked.Lifecycle != relationshipoperation.LifecycleBlockedExternal || blocked.ExternalBlocker["relationship"] != "missing_intent_identity" || len(blocked.SupportedDirections) != 0 {
		t.Fatalf("ambiguous Operation = lifecycle:%q blocker:%v directions:%v", blocked.Lifecycle, blocked.ExternalBlocker, blocked.SupportedDirections)
	}
	hold := client.RelationshipOperationStep.Query().Where(relationshipoperationstep.OperationIDEQ(blocked.ID)).OnlyX(ctx)
	if hold.LocalUserID == nil || *hold.LocalUserID != 999 || hold.ReviewedResourceIds == nil || len(hold.ReviewedResourceIds) != 0 ||
		hold.Lifecycle != relationshipoperationstep.LifecycleBlockedExternal {
		t.Fatalf("invalid blocked legacy evidence: %+v", hold)
	}
	if got := client.RelayGroupMapping.GetX(ctx, ambiguous.ID).OperationState; !reflect.DeepEqual(got, ambiguous.OperationState) {
		t.Fatalf("blocked legacy evidence changed: %v", got)
	}
	again, err := service.MigrateLegacyOperations(ctx, LegacyMigrationRequest{Apply: true, InitiatedByUserID: actor.ID})
	if err != nil || again.Counts[string(LegacyAlreadyOwned)] != 2 || again.Counts[string(LegacyAligned)] != 1 ||
		client.RelationshipOperation.Query().CountX(ctx) != 2 || provider.assignmentCalls != 0 || len(provider.bound) != 0 {
		t.Fatalf("migration retry must preserve ownership and continue without Relay writes: %+v, %v", again, err)
	}
}

func TestFirstJoinAcceptsOnlyMatchingFinishedLegacyRemovalEvidence(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	member := client.User.Create().SetUsername("alice").SetEmail("alice@example.com").SetAuthSource("ldap").SetRelayUserID(41).SaveX(ctx)
	newMember := client.User.Create().SetUsername("bob").SetEmail("bob@example.com").SetAuthSource("ldap").SetRelayUserID(42).SaveX(ctx)
	providerConfig := client.RelayProvider.Create().SetName("settled-legacy-test").SetDisplayName("Legacy Test").
		SetBaseURL("https://relay.example.com").SetAdminAPIKey("test-admin-key").SaveX(ctx)
	createRelayPlanningDirectorySnapshot(t, ctx, client, "dept-alpha")
	memberKey := fmt.Sprintf("member:%d", member.ID)
	state := map[string]map[string]string{
		"operation": {"intent_hash": "v1:original-intent"},
		memberKey:   {"action": "remove", "subscription": "failed", "step_identity": "v1:original-step", "target_group_id": "10", "source_group_id": "20"},
	}
	mapping := client.RelayGroupMapping.Create().SetProviderID(providerConfig.ID).SetPlatform("openai").SetDepartmentExternalID("dept-alpha").
		SetGroupIds([]int64{10}).SetOperationState(state).SaveX(ctx)
	check := func(want error) {
		t.Helper()
		if err := checkFirstJoinMember(ctx, client, member.ID); !errors.Is(err, want) {
			t.Fatalf("eligibility = %v, want %v", err, want)
		}
	}
	check(ErrFirstJoinAssigned)
	retrySources, _, err := memberSourcesWithRemovalRetries(state, nil, []int{member.ID})
	if err != nil || retrySources[fmt.Sprint(member.ID)] != 20 || !operationStateNeedsRetry(state, memberKey) {
		t.Fatalf("an unsettled removal must keep its original recovery path: %v, %v", retrySources, err)
	}

	baseline := map[string]any{"mappings": []Mapping{mappingFromEnt(client.RelayGroupMapping.GetX(ctx, mapping.ID))}}
	plan := &Plan{MappingID: mapping.ID, ProviderID: providerConfig.ID, Platform: "openai", DepartmentID: "dept-alpha",
		TemplateGroupID: 20, SourceGroupID: 20, WeeklyCostTarget: 100, GroupCount: 1,
		Assignments: []Assignment{{TargetGroupID: 10}}}
	op := client.RelationshipOperation.Create().SetOperationKey(fmt.Sprintf("legacy-migration:%d:original", mapping.ID)).
		SetProviderID(providerConfig.ID).SetPlatform("openai").SetBaselineSnapshot(baseline).SetTargetSnapshot(jsonObject(plan)).
		SetBaselineFingerprint("original-baseline").SetTargetFingerprint("original-target").
		SetSupportedDirections([]string{"resume"}).SetInitiatedByUserID(member.ID).
		SetLifecycle(relationshipoperation.LifecycleInterrupted).SaveX(ctx)
	client.RelationshipOperationMapping.Create().SetOperationID(op.ID).SetMappingID(mapping.ID).SetRole("primary").
		SetBaselineRevision(1).SetBaselineSnapshot(map[string]any{}).SaveX(ctx)
	attempt := client.RelationshipOperationAttempt.Create().SetOperationID(op.ID).SetAttemptNumber(1).
		SetDirection(relationshipoperationattempt.DirectionResume).SetStatus(relationshipoperationattempt.StatusRunning).
		SetInitiatedByUserID(member.ID).SaveX(ctx)
	step := client.RelationshipOperationStep.Create().SetOperationID(op.ID).SetStepKey(fmt.Sprintf("legacy:member:%d:intent", member.ID)).
		SetLocalUserID(member.ID).SetRelayUserID(41).SetTargetGroupID(10).SetAction("remove").SetRelationshipType("managed_member").SetDirection("target").
		SetExpectedResult(map[string]any{}).SetReviewedResourceIds([]int64{}).SetResumeSupported(true).SetRestoreSupported(false).SaveX(ctx)
	check(ErrFirstJoinAssigned)
	step.Update().SetLifecycle(relationshipoperationstep.LifecycleReadbackVerified).
		SetLatestVerifiedEffect(map[string]any{"direction": "resume", "local_user_id": member.ID, "action": "remove",
			"relay_user_id": 41, "source_group_id": 0, "target_group_id": 10}).SaveX(ctx)
	check(ErrFirstJoinAssigned)
	client.RelationshipOperationStep.Create().SetOperationID(op.ID).SetStepKey(fmt.Sprintf("legacy:member:%d:subscription:target", member.ID)).
		SetLocalUserID(member.ID).SetRelayUserID(41).SetTargetGroupID(10).SetAction("remove").SetRelationshipType("subscription").
		SetDirection("target").SetExpectedResult(map[string]any{"target_active": false}).SetReviewedResourceIds([]int64{}).
		SetResumeSupported(true).SetRestoreSupported(false).SetLifecycle(relationshipoperationstep.LifecycleReadbackVerified).
		SetLatestVerifiedEffect(map[string]any{"relay_user_id": 41, "group_id": 10, "active": false}).SaveX(ctx)
	if err := NewService(client, nil, nil).promoteRecoveryTarget(ctx, op, attempt.ID); err != nil {
		t.Fatalf("promote recovered local baseline with verified removal: %v", err)
	}
	check(nil)

	current := client.RelayGroupMapping.GetX(ctx, mapping.ID)
	got := current.OperationState
	if got["operation"]["intent_hash"] != "" || got["operation"]["key"] != op.OperationKey ||
		got[memberKey]["settled_legacy_operation"] != op.OperationKey || current.Status != "active" ||
		client.RelationshipOperationMapping.Query().Where(relationshipoperationmapping.OperationIDEQ(op.ID), relationshipoperationmapping.ActiveEQ(true)).ExistX(ctx) {
		t.Fatalf("promotion did not settle the original marker and release ownership: %v", got)
	}
	for k, v := range state[memberKey] {
		if got[memberKey][k] != v {
			t.Fatalf("promotion lost original member evidence %q: %v", k, got)
		}
	}
	// Alice later acquires a new subscription in the same Relay group. Replan
	// may add Bob but cannot replay the settled removal of Alice.
	relayFixture := &replanRetryProvider{
		groups: []relay.Group{{ID: 10, Name: "Group Alpha", Platform: "openai"}, {ID: 20, Name: "Template", Platform: "openai"}},
		relayUsers: map[int64]relay.User{
			41: {ID: 41, Username: member.Username, Email: member.Email},
			42: {ID: 42, Username: newMember.Username, Email: newMember.Email},
		},
		subscriptions: []relay.UserSubscription{{ID: 501, UserID: 41, GroupID: 10, Status: "active"},
			{ID: 502, UserID: 42, GroupID: 20, Status: "active"}},
	}
	service := NewService(client, relayPlanningProviderResolver(func(context.Context, int) (relay.Provider, error) {
		return relayFixture, nil
	}), nil)
	review := ReplanPreviewRequest{
		RemovedUserIDs: []int{member.ID}, SelectedUserIDs: []int{newMember.ID},
		Assignments:   []Assignment{{Index: 0, TargetGroupID: 10, UserIDs: []int{newMember.ID}}},
		MemberSources: map[string]int64{fmt.Sprint(newMember.ID): 0, fmt.Sprint(member.ID): 0},
	}
	if _, err := service.PreviewReplan(ctx, mapping.ID, review); err == nil ||
		!strings.Contains(err.Error(), "is not managed by this mapping") {
		t.Fatalf("preview accepted a settled removal: %v", err)
	}
	review.RemovedUserIDs = nil
	delete(review.MemberSources, fmt.Sprint(member.ID))
	approved, err := service.PreviewReplan(ctx, mapping.ID, review)
	if err != nil {
		t.Fatal(err)
	}
	req := ExecuteRequest{OperationKey: "normal-after-legacy-settlement", ExpectedRelationshipFingerprint: approved.RelationshipFingerprint,
		PreviewRequest: PreviewRequest{SelectedUserIDs: review.SelectedUserIDs, Assignments: review.Assignments, MemberSources: review.MemberSources,
			RemovedUserIDs: []int{member.ID}}}
	req.MemberSources[fmt.Sprint(member.ID)] = 0
	if _, err := service.ExecuteReplan(ctx, mapping.ID, req); err == nil ||
		!strings.Contains(err.Error(), "is not managed by this mapping") {
		t.Fatalf("confirmation accepted a settled removal: %v", err)
	}
	if client.RelationshipOperation.Query().CountX(ctx) != 1 || relayFixture.assignmentCalls != 0 ||
		len(relayFixture.subscriptions) != 2 || len(relayFixture.bound) != 0 {
		t.Fatal("stale removal caused durable or Relay effects")
	}
	req.RemovedUserIDs = nil
	delete(req.MemberSources, fmt.Sprint(member.ID))
	if _, err := service.ExecuteReplan(ctx, mapping.ID, req); err != nil {
		t.Fatalf("normal Replan after a settled removal failed: %v", err)
	}
	got = client.RelayGroupMapping.GetX(ctx, mapping.ID).OperationState
	if relayFixture.assignmentCalls != 1 || len(relayFixture.subscriptions) != 3 ||
		client.RelayGroupMapping.GetX(ctx, mapping.ID).MemberAssignments[fmt.Sprint(newMember.ID)] != 10 {
		t.Fatal("only the approved normal addition should have been executed")
	}
	for k, v := range state[memberKey] {
		if got[memberKey][k] != v {
			t.Fatalf("normal Replan lost original member evidence %q: %v", k, got)
		}
	}
	// A later mapping operation leaves the per-member settlement intact.
	later := mergeOperationState(got, map[string]map[string]string{"operation": {"key": "another-operation", "status": "succeeded"}})
	mapping.Update().SetOperationState(later).SaveX(ctx)
	check(nil)
	later[memberKey]["step_identity"] = "v1:later-step"
	mapping.Update().SetOperationState(later).SaveX(ctx)
	check(ErrFirstJoinAssigned)
}

func createLegacyMigrationFixture(t *testing.T, ctx context.Context, client *ent.Client) (*Service, *replanRetryProvider, *ent.User, *ent.RelayGroupMapping) {
	t.Helper()
	providerRow := client.RelayProvider.Create().SetName("legacy-migration-test").SetDisplayName("Legacy Migration Test").SetBaseURL("https://relay.example.com").SetAdminAPIKey("test-admin-key").SaveX(ctx)
	source, run := createRelayPlanningDirectorySnapshot(t, ctx, client, "dept-alpha")
	actor := client.User.Create().SetUsername("alice").SetEmail("alice@example.com").SetAuthSource(entuser.AuthSourceLdap).SetRelayUserID(1001).SaveX(ctx)
	member := client.DirectoryMember.Create().SetSourceID(source.ID).SetExternalID("member-alice").SetEmailNormalized(actor.Email).SetDisplayName(actor.Username).SetDepartmentExternalID("dept-alpha").SetMatchedUserID(actor.ID).SetLastSeenRunID(run.ID).SaveX(ctx)
	client.DirectoryMemberDepartment.Create().SetSourceID(source.ID).SetDirectoryMemberID(member.ID).SetMemberExternalID(member.ExternalID).SetMemberEmailNormalized(member.EmailNormalized).SetDepartmentExternalID("dept-alpha").SetLastSeenRunID(run.ID).SaveX(ctx)
	provider := &replanRetryProvider{
		groups:        []relay.Group{{ID: 10, Name: "Template", Platform: "openai"}, {ID: 20, Name: "Source", Platform: "openai"}, {ID: 101, Name: "Target A", Platform: "openai"}, {ID: 102, Name: "Target B", Platform: "openai"}},
		subscriptions: []relay.UserSubscription{{UserID: 1001, GroupID: 20, Status: "active"}, {UserID: 1001, GroupID: 101, Status: "active"}, {UserID: 1001, GroupID: 102, Status: "active"}},
		keys:          []relay.APIKey{{ID: 501, UserID: 1001, GroupID: 102, Status: "active"}},
	}
	service := NewService(client, relayPlanningProviderResolver(func(context.Context, int) (relay.Provider, error) { return provider, nil }), nil)
	mapping := client.RelayGroupMapping.Create().SetProviderID(providerRow.ID).SetDepartmentExternalID("dept-alpha").SetDepartmentName("Department Alpha").SetPlatform("openai").SetTemplateGroupID(10).SetTemplateGroupName("Template").SetSourceGroupID(20).SetSourceGroupName("Source").SetGroupIds([]int64{101, 102}).SetMemberAssignments(map[string]int64{fmt.Sprint(actor.ID): 101}).SetMemberSources(map[string]int64{fmt.Sprint(actor.ID): 20}).SetStatus("active").SetWeeklyCostTarget(2500).SaveX(ctx)
	base := mappingFromEnt(mapping)
	plan := &Plan{ProviderID: providerRow.ID, DepartmentID: "dept-alpha", DepartmentName: "Department Alpha", Platform: "openai", TemplateGroupID: 10, SourceGroupID: 20, MappingID: mapping.ID, Candidates: []Candidate{{UserID: actor.ID, RelayUserID: 1001, relationshipAPIKeys: []relationshipAPIKeyFact{{ID: 501, GroupID: 101}}}}, Assignments: []Assignment{{Index: 0, TargetGroupID: 101, TargetGroupName: "Target A"}, {Index: 1, TargetGroupID: 102, TargetGroupName: "Target B", UserIDs: []int{actor.ID}}}}
	req := ExecuteRequest{PreviewRequest: PreviewRequest{Assignments: plan.Assignments}}
	intentHash, intents, err := buildLegacyReplanIntent(&base, plan, req)
	if err != nil {
		t.Fatalf("build legacy fixture intent: %v", err)
	}
	intent := intents[actor.ID]
	state := map[string]map[string]string{
		"operation":                      {"status": "needs_retry", "intent_hash": intentHash, "key": "legacy-op"},
		"member:" + fmt.Sprint(actor.ID): {"from_group_id": "101", "target_group_id": "102", "reviewed_api_key_ids": "501", "step_identity": legacyMemberStepIdentity(intent), "subscription": "succeeded", "source_removal": "failed", "api_keys": "501:succeeded", "error": "synthetic source removal failure"},
	}
	mapping = client.RelayGroupMapping.UpdateOneID(mapping.ID).SetMemberAssignments(map[string]int64{fmt.Sprint(actor.ID): 102}).SetOperationState(state).SetStatus("needs_retry").SaveX(ctx)
	return service, provider, actor, mapping
}
