package relayplanning

import (
	"context"
	"fmt"
	"strings"
	"testing"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/relationshipoperation"
	"github.com/ai-efficiency/backend/ent/relationshipoperationattempt"
	"github.com/ai-efficiency/backend/ent/relationshipoperationmapping"
	"github.com/ai-efficiency/backend/ent/relationshipoperationstep"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/testdb"
)

type recoveryProvider struct {
	*replanRetryProvider
	groups   []relay.Group
	accounts []relay.Account
	// accountWrites counts SetAccountGroupRelationship calls.
	accountWrites int
}

type cancelDuringSubscriptionRecoveryProvider struct {
	*recoveryProvider
	cancel context.CancelFunc
}

func (p *cancelDuringSubscriptionRecoveryProvider) ListUserSubscriptions(context.Context, int64) ([]relay.UserSubscription, error) {
	p.cancel()
	return nil, context.Canceled
}

func TestRecoverPersistsFailedStepAfterRelayContextCancellation(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	client := testdb.Open(t)
	_, base, _, operation := createRecoveryFixture(t, context.Background(), client, false)
	provider := &cancelDuringSubscriptionRecoveryProvider{recoveryProvider: base, cancel: cancel}
	service := NewService(client, relayPlanningProviderResolver(func(context.Context, int) (relay.Provider, error) {
		return provider, nil
	}), nil)

	if _, err := service.Recover(ctx, RecoveryRequest{OperationID: operation.ID, Direction: RecoveryResume, InitiatedByUserID: 1}); err == nil {
		t.Fatal("Recover() unexpectedly succeeded after Relay context cancellation")
	}
	steps := client.RelationshipOperationStep.Query().Where(relationshipoperationstep.OperationIDEQ(operation.ID)).AllX(context.Background())
	var subscriptionStep *ent.RelationshipOperationStep
	for _, step := range steps {
		if step.RelationshipType == "subscription" && step.Action == "add" {
			subscriptionStep = step
			break
		}
	}
	if subscriptionStep == nil || subscriptionStep.Lifecycle != relationshipoperationstep.LifecycleFailed {
		t.Fatalf("subscription step lifecycle = %v, want failed", subscriptionStep)
	}
	if got := client.RelationshipOperation.GetX(context.Background(), operation.ID).Lifecycle; got != relationshipoperation.LifecycleInterrupted {
		t.Fatalf("operation lifecycle = %q, want interrupted", got)
	}
}

func TestBuildDurableStepPlansFreezesReviewedAPIKeysAndResumeOnlyCreation(t *testing.T) {
	plan := &Plan{
		Assignments: []Assignment{{Index: 0, TargetGroupName: "Reviewed Target"}},
		TargetSummaries: []TargetChangeSummary{{
			Index:   0,
			APIKeys: []APIKeyChange{{RelayUserID: 42, FromGroupID: 101, ToGroupID: 102, Count: 2}},
		}},
		relationshipSnapshot: relationshipSnapshot{Users: []relationshipUserFact{{RelayUserID: 42, APIKeys: []relationshipAPIKeyFact{{ID: 502, GroupID: 102}, {ID: 999, GroupID: 777}, {ID: 501, GroupID: 101}}}}},
	}
	steps := buildDurableStepPlans(plan)
	if len(steps) != 2 {
		t.Fatalf("steps = %+v, want create and API Key move", steps)
	}
	var createStep, keyStep *durableStepPlan
	for index := range steps {
		if steps[index].Action == "create" {
			createStep = &steps[index]
		}
		if steps[index].RelationshipType == "api_keys" {
			keyStep = &steps[index]
		}
	}
	if createStep == nil || !createStep.ResumeSupported || createStep.RestoreSupported {
		t.Fatalf("create step = %+v, want Resume only", createStep)
	}
	if keyStep == nil || fmt.Sprint(keyStep.ReviewedResourceIDs) != "[501 502]" {
		got := "<missing>"
		if keyStep != nil {
			got = fmt.Sprint(keyStep.ReviewedResourceIDs)
		}
		t.Fatalf("reviewed API Key IDs = %s, want frozen sorted [501 502]", got)
	}
}

func (p *recoveryProvider) AssignSubscriptionForUser(_ context.Context, userID, groupID int64, validityDays int) error {
	p.mu.Lock()
	defer p.mu.Unlock()
	p.assignmentCalls++
	p.assignmentValidityDays = append(p.assignmentValidityDays, validityDays)
	for _, item := range p.subscriptions {
		if item.UserID == userID && item.GroupID == groupID && item.Status == "active" {
			return nil
		}
	}
	p.subscriptions = append(p.subscriptions, relay.UserSubscription{UserID: userID, GroupID: groupID, Status: "active"})
	return nil
}

func (p *recoveryProvider) GetGroup(_ context.Context, groupID int64) (*relay.Group, error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	for _, group := range p.groups {
		if group.ID == groupID {
			copy := group
			return &copy, nil
		}
	}
	return nil, fmt.Errorf("group not found")
}

func (p *recoveryProvider) RenameGroup(_ context.Context, groupID int64, name string) (*relay.Group, error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	for index := range p.groups {
		if p.groups[index].ID == groupID {
			p.groups[index].Name = name
			copy := p.groups[index]
			return &copy, nil
		}
	}
	return nil, fmt.Errorf("group not found")
}

func (p *recoveryProvider) ListAccountsForPlatform(_ context.Context, platform string) ([]relay.Account, error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	items := []relay.Account{}
	for _, account := range p.accounts {
		if account.Platform == platform {
			items = append(items, account)
		}
	}
	return items, nil
}

func (p *recoveryProvider) SetAccountGroupRelationship(_ context.Context, accountID, groupID int64, _ []relay.AccountGroupRelationship, desiredPriority *int) error {
	p.mu.Lock()
	defer p.mu.Unlock()
	p.accountWrites++
	for index := range p.accounts {
		if p.accounts[index].ID != accountID {
			continue
		}
		relationships := p.accounts[index].GroupRelationships[:0]
		for _, relationship := range p.accounts[index].GroupRelationships {
			if relationship.GroupID != groupID {
				relationships = append(relationships, relationship)
			}
		}
		if desiredPriority != nil {
			relationships = append(relationships, relay.AccountGroupRelationship{GroupID: groupID, Priority: *desiredPriority})
		}
		p.accounts[index].GroupRelationships = relationships
		return nil
	}
	return fmt.Errorf("account not found")
}

func TestRecoverRestoreConvergesReviewedRelationshipsWithoutChangingBaseline(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	service, provider, mapping, operation := createRecoveryFixture(t, ctx, client, true)

	result, err := service.Recover(ctx, RecoveryRequest{OperationID: operation.ID, Direction: RecoveryRestore, InitiatedByUserID: 1})
	if err != nil {
		t.Fatalf("Recover(restore) error = %v", err)
	}
	if result.Lifecycle != string(relationshipoperation.LifecycleRestored) {
		t.Fatalf("restore lifecycle = %q, want restored", result.Lifecycle)
	}
	assertRecoveryRelationships(t, provider, 101, true)
	assertRecoveryGroupAndAccount(t, provider, "Baseline Target", 1)
	unchanged := client.RelayGroupMapping.GetX(ctx, mapping.ID)
	if unchanged.BaselineRevision != 1 || unchanged.MemberAssignments["1"] != 101 {
		t.Fatalf("Restore changed baseline: revision=%d assignments=%v", unchanged.BaselineRevision, unchanged.MemberAssignments)
	}
	assertRecoveryTerminalState(t, ctx, client, operation.ID, relationshipoperation.LifecycleRestored, relationshipoperationattempt.DirectionRestore)
}

func TestRecoverResumePromotesTargetOnlyAfterVerifiedReadback(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	service, provider, mapping, operation := createRecoveryFixture(t, ctx, client, false)

	result, err := service.Recover(ctx, RecoveryRequest{OperationID: operation.ID, Direction: RecoveryResume, InitiatedByUserID: 1})
	if err != nil {
		t.Fatalf("Recover(resume) error = %v", err)
	}
	if result.Lifecycle != string(relationshipoperation.LifecycleApplied) {
		t.Fatalf("resume lifecycle = %q, want applied", result.Lifecycle)
	}
	assertRecoveryRelationships(t, provider, 102, false)
	assertRecoveryGroupAndAccount(t, provider, "Reviewed Target", 2)
	promoted := client.RelayGroupMapping.GetX(ctx, mapping.ID)
	if promoted.BaselineRevision != 2 || promoted.MemberAssignments["1"] != 102 || promoted.MemberSources["1"] != 101 {
		t.Fatalf("Resume baseline = revision:%d assignments:%v sources:%v", promoted.BaselineRevision, promoted.MemberAssignments, promoted.MemberSources)
	}
	assertRecoveryTerminalState(t, ctx, client, operation.ID, relationshipoperation.LifecycleApplied, relationshipoperationattempt.DirectionResume)
}

func TestRecoverResumePromotesVerifiedCreatedTargetGroupID(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	service, _, mapping, operation, aliceID, bobID := createCreatedTargetRecoveryFixture(t, ctx, client)

	result, err := service.Recover(ctx, RecoveryRequest{OperationID: operation.ID, Direction: RecoveryResume, InitiatedByUserID: 1})
	if err != nil {
		t.Fatalf("Recover(resume) error = %v", err)
	}
	if result.Lifecycle != string(relationshipoperation.LifecycleApplied) {
		t.Fatalf("resume lifecycle = %q, want applied", result.Lifecycle)
	}
	promoted := client.RelayGroupMapping.GetX(ctx, mapping.ID)
	if fmt.Sprint(promoted.GroupIds) != "[101 102]" {
		t.Fatalf("promoted Group IDs = %v, want the verified created Group 102 instead of 0", promoted.GroupIds)
	}
	if promoted.MemberAssignments[fmt.Sprint(aliceID)] != 101 || promoted.MemberAssignments[fmt.Sprint(bobID)] != 102 {
		t.Fatalf("promoted member assignments = %v, want retained %d in 101 and created-target member %d in 102", promoted.MemberAssignments, aliceID, bobID)
	}
	if promoted.MemberSources[fmt.Sprint(bobID)] != 101 {
		t.Fatalf("promoted member sources = %v, want created-target member %d sourced from 101", promoted.MemberSources, bobID)
	}
	if desired := promoted.DesiredAccounts["102"]; len(desired) != 1 || desired[0]["account_id"] != 12 {
		t.Fatalf("promoted desired accounts for Group 102 = %v, want Account 12", desired)
	}
	if promoted.BaselineRevision != 2 {
		t.Fatalf("promoted baseline revision = %d, want 2", promoted.BaselineRevision)
	}
	assertRecoveryTerminalState(t, ctx, client, operation.ID, relationshipoperation.LifecycleApplied, relationshipoperationattempt.DirectionResume)
}

func TestPromoteRecoveryTargetRefusesUnverifiedCreatedTargetGroupID(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	service, _, mapping, operation, _, _ := createCreatedTargetRecoveryFixture(t, ctx, client)
	client.RelationshipOperationStep.Update().Where(relationshipoperationstep.OperationIDEQ(operation.ID), relationshipoperationstep.StepKeyEQ("target:1:create")).ClearLatestVerifiedEffect().SaveX(ctx)
	attempt := client.RelationshipOperationAttempt.Query().Where(relationshipoperationattempt.OperationIDEQ(operation.ID)).OnlyX(ctx)

	err := service.promoteRecoveryTarget(ctx, operation, attempt.ID)
	if err == nil || !strings.Contains(err.Error(), "no verified created Group") {
		t.Fatalf("promoteRecoveryTarget() error = %v, want refusal to promote an unverified created target", err)
	}
	unchanged := client.RelayGroupMapping.GetX(ctx, mapping.ID)
	if fmt.Sprint(unchanged.GroupIds) != "[101]" || unchanged.BaselineRevision != 1 {
		t.Fatalf("unverified created target changed the Mapping: ids=%v revision=%d", unchanged.GroupIds, unchanged.BaselineRevision)
	}
}

func TestRecoverBlocksOnMissingReviewedAPIKeyWithoutAnotherWrite(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	service, provider, mapping, operation := createRecoveryFixture(t, ctx, client, false)
	provider.keys = provider.keys[1:]

	_, err := service.Recover(ctx, RecoveryRequest{OperationID: operation.ID, Direction: RecoveryResume, InitiatedByUserID: 1})
	blocker, ok := err.(*ExternalRecoveryBlockerError)
	if !ok || blocker.ResourceType != "api_key" || blocker.ResourceID != 501 {
		t.Fatalf("Recover missing Key error = %#v, want exact API Key blocker", err)
	}
	blocked := client.RelationshipOperation.GetX(ctx, operation.ID)
	if blocked.Lifecycle != relationshipoperation.LifecycleBlockedExternal || blocked.ExternalBlocker["resource_type"] != "api_key" {
		t.Fatalf("blocked Operation = lifecycle:%q blocker:%v", blocked.Lifecycle, blocked.ExternalBlocker)
	}
	unchanged := client.RelayGroupMapping.GetX(ctx, mapping.ID)
	if unchanged.BaselineRevision != 1 || unchanged.MemberAssignments["1"] != 101 {
		t.Fatalf("external blocker changed baseline: revision=%d assignments=%v", unchanged.BaselineRevision, unchanged.MemberAssignments)
	}
	if provider.assignmentCalls != 0 || len(provider.bound) != 0 {
		t.Fatalf("external blocker allowed writes: assignments=%d bindings=%v", provider.assignmentCalls, provider.bound)
	}
}

func TestRecoverRejectsMismatchedStepEvidenceBeforeTerminalCompletion(t *testing.T) {
	tests := []struct {
		name             string
		relationshipType string
		action           string
		effect           map[string]any
	}{
		{name: "mapping-level API Key evidence", relationshipType: "api_keys", action: "move", effect: map[string]any{"mapping_id": 1, "status": "applied"}},
		{name: "Account evidence missing priority", relationshipType: "account_group", action: "update", effect: map[string]any{"account_id": 11, "group_id": 102}},
		{name: "subscription removal evidence missing false active", relationshipType: "subscription", action: "remove", effect: map[string]any{"relay_user_id": 42, "group_id": 101}},
		{name: "Managed Mapping Member evidence missing source", relationshipType: "managed_member", action: "move", effect: map[string]any{"direction": "resume", "action": "move", "local_user_id": 1, "relay_user_id": 42, "target_group_id": 102}},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			ctx := context.Background()
			client := testdb.Open(t)
			service, _, mapping, operation := createRecoveryFixture(t, ctx, client, false)
			corrupted := false
			client.Use(func(next ent.Mutator) ent.Mutator {
				return ent.MutateFunc(func(ctx context.Context, mutation ent.Mutation) (ent.Value, error) {
					value, err := next.Mutate(ctx, mutation)
					step, ok := mutation.(*ent.RelationshipOperationStepMutation)
					if err != nil || !ok || corrupted {
						return value, err
					}
					lifecycle, lifecycleChanged := step.Lifecycle()
					stepID, hasID := step.ID()
					if !lifecycleChanged || lifecycle != relationshipoperationstep.LifecycleReadbackVerified || !hasID {
						return value, nil
					}
					persisted, loadErr := client.RelationshipOperationStep.Get(ctx, stepID)
					if loadErr != nil {
						return nil, loadErr
					}
					if persisted.RelationshipType != tt.relationshipType || persisted.Action != tt.action {
						return value, nil
					}
					corrupted = true
					if _, corruptErr := client.RelationshipOperationStep.UpdateOneID(stepID).SetLatestVerifiedEffect(tt.effect).Save(ctx); corruptErr != nil {
						return nil, corruptErr
					}
					return value, nil
				})
			})

			_, err := service.Recover(ctx, RecoveryRequest{OperationID: operation.ID, Direction: RecoveryResume, InitiatedByUserID: 1})
			if err == nil || !corrupted {
				t.Fatalf("Recover() error = %v, corrupted=%v, want mismatched evidence rejection", err, corrupted)
			}
			unchanged := client.RelayGroupMapping.GetX(ctx, mapping.ID)
			owner := client.RelationshipOperationMapping.Query().Where(relationshipoperationmapping.OperationIDEQ(operation.ID)).OnlyX(ctx)
			failed := client.RelationshipOperation.GetX(ctx, operation.ID)
			if unchanged.BaselineRevision != 1 || unchanged.MemberAssignments["1"] != 101 || !owner.Active || failed.Lifecycle != relationshipoperation.LifecycleInterrupted {
				t.Fatalf("failed terminal state = revision:%d assignments:%v owner_active:%v lifecycle:%q", unchanged.BaselineRevision, unchanged.MemberAssignments, owner.Active, failed.Lifecycle)
			}
		})
	}
}

func createRecoveryFixture(t *testing.T, ctx context.Context, client *ent.Client, observedTarget bool) (*Service, *recoveryProvider, *ent.RelayGroupMapping, *ent.RelationshipOperation) {
	t.Helper()
	user := client.User.Create().SetUsername("alice").SetEmail("alice@example.com").SetAuthSource("ldap").SetRelayUserID(42).SaveX(ctx)
	providerRow := client.RelayProvider.Create().SetName("recovery-test").SetDisplayName("Recovery Test").SetBaseURL("https://relay.example.com").SetAdminAPIKey("test-admin-key").SaveX(ctx)
	mapping := client.RelayGroupMapping.Create().SetProviderID(providerRow.ID).SetDepartmentExternalID("dept-alpha").SetDepartmentName("Department Alpha").SetPlatform("openai").SetTemplateGroupID(10).SetSourceGroupID(101).SetGroupIds([]int64{101}).SetMemberAssignments(map[string]int64{fmt.Sprint(user.ID): 101}).SetMemberSources(map[string]int64{fmt.Sprint(user.ID): 101}).SetWeeklyCostTarget(2500).SaveX(ctx)
	target := Plan{ProviderID: providerRow.ID, DepartmentID: "dept-alpha", DepartmentName: "Department Alpha", Platform: "openai", TemplateGroupID: 10, SourceGroupID: 101, WeeklyCostTarget: 2500, MappingID: mapping.ID, Assignments: []Assignment{{Index: 0, TargetGroupID: 102, TargetGroupName: "Target", UserIDs: []int{user.ID}}}, Candidates: []Candidate{{UserID: user.ID, RelayUserID: 42, SourceGroupID: 101}}}
	baseline := Mapping{ID: mapping.ID, ProviderID: mapping.ProviderID, DepartmentID: mapping.DepartmentExternalID, DepartmentName: mapping.DepartmentName, Platform: mapping.Platform, TemplateGroupID: mapping.TemplateGroupID, SourceGroupID: mapping.SourceGroupID, GroupIDs: append([]int64(nil), mapping.GroupIds...), MemberAssignments: map[string]int64{fmt.Sprint(user.ID): 101}, MemberSources: map[string]int64{fmt.Sprint(user.ID): 101}, BaselineRevision: 1}
	operation := client.RelationshipOperation.Create().SetOperationKey("recovery-op").SetProviderID(providerRow.ID).SetPlatform("openai").SetLifecycle(relationshipoperation.LifecycleInterrupted).SetBaselineSnapshot(map[string]any{"mappings": []Mapping{baseline}}).SetTargetSnapshot(jsonObject(target)).SetBaselineFingerprint("baseline").SetTargetFingerprint("target").SetSupportedDirections([]string{"resume", "restore"}).SetInitiatedByUserID(user.ID).SaveX(ctx)
	client.RelationshipOperationMapping.Create().SetOperationID(operation.ID).SetMappingID(mapping.ID).SetRole(relationshipoperationmapping.RolePrimary).SetBaselineRevision(1).SetBaselineSnapshot(jsonObject(baseline)).SaveX(ctx)
	client.RelationshipOperationStep.Create().SetOperationID(operation.ID).SetStepKey("subscription-add-target").SetAction("add").SetRelationshipType("subscription").SetDirection(relationshipoperationstep.DirectionTarget).SetLocalUserID(user.ID).SetRelayUserID(42).SetTargetGroupID(102).SetReviewedResourceIds([]int64{}).SetExpectedResult(map[string]any{"target_active": true, "baseline_active": false}).SetResumeSupported(true).SetRestoreSupported(true).SetLifecycle(relationshipoperationstep.LifecycleDispatched).SaveX(ctx)
	client.RelationshipOperationStep.Create().SetOperationID(operation.ID).SetStepKey("subscription-remove-source").SetAction("remove").SetRelationshipType("subscription").SetDirection(relationshipoperationstep.DirectionTarget).SetLocalUserID(user.ID).SetRelayUserID(42).SetTargetGroupID(101).SetReviewedResourceIds([]int64{}).SetExpectedResult(map[string]any{"target_active": false, "baseline_active": true}).SetResumeSupported(true).SetRestoreSupported(true).SetLifecycle(relationshipoperationstep.LifecycleDispatched).SaveX(ctx)
	client.RelationshipOperationStep.Create().SetOperationID(operation.ID).SetStepKey("api-key-move").SetAction("move").SetRelationshipType("api_keys").SetDirection(relationshipoperationstep.DirectionTarget).SetLocalUserID(user.ID).SetRelayUserID(42).SetSourceGroupID(101).SetTargetGroupID(102).SetReviewedResourceIds([]int64{501}).SetExpectedResult(map[string]any{"target_group_id": 102, "baseline_group_id": 101}).SetResumeSupported(true).SetRestoreSupported(true).SetLifecycle(relationshipoperationstep.LifecycleDispatched).SaveX(ctx)
	client.RelationshipOperationStep.Create().SetOperationID(operation.ID).SetStepKey("managed-member-move").SetAction("move").SetRelationshipType("managed_member").SetDirection(relationshipoperationstep.DirectionTarget).SetLocalUserID(user.ID).SetRelayUserID(42).SetSourceGroupID(101).SetTargetGroupID(102).SetReviewedResourceIds([]int64{}).SetExpectedResult(map[string]any{"target_group_id": 102}).SetResumeSupported(true).SetRestoreSupported(true).SetLifecycle(relationshipoperationstep.LifecycleDispatched).SaveX(ctx)
	client.RelationshipOperationStep.Create().SetOperationID(operation.ID).SetStepKey("target-rename").SetAction("rename").SetRelationshipType("group").SetDirection(relationshipoperationstep.DirectionTarget).SetTargetGroupID(102).SetReviewedResourceIds([]int64{}).SetExpectedResult(map[string]any{"target_name": "Reviewed Target", "baseline_name": "Baseline Target"}).SetResumeSupported(true).SetRestoreSupported(true).SetLifecycle(relationshipoperationstep.LifecycleDispatched).SaveX(ctx)
	client.RelationshipOperationStep.Create().SetOperationID(operation.ID).SetStepKey("account-priority").SetAction("update").SetRelationshipType("account_group").SetDirection(relationshipoperationstep.DirectionTarget).SetTargetGroupID(102).SetReviewedResourceIds([]int64{11}).SetExpectedResult(map[string]any{"target_priority": 2, "baseline_priority": 1}).SetResumeSupported(true).SetRestoreSupported(true).SetLifecycle(relationshipoperationstep.LifecycleDispatched).SaveX(ctx)
	client.RelationshipOperationAttempt.Create().SetOperationID(operation.ID).SetAttemptNumber(1).SetDirection(relationshipoperationattempt.DirectionInitial).SetInitiatedByUserID(user.ID).SetStatus(relationshipoperationattempt.StatusFailed).SaveX(ctx)

	observedGroup := int64(101)
	subscriptions := []relay.UserSubscription{{UserID: 42, GroupID: 101, Status: "active"}, {UserID: 42, GroupID: 777, Status: "active"}}
	if observedTarget {
		observedGroup = 102
		subscriptions = []relay.UserSubscription{{UserID: 42, GroupID: 102, Status: "active"}, {UserID: 42, GroupID: 777, Status: "active"}}
	}
	groupName, priority := "Baseline Target", 1
	if observedTarget {
		groupName, priority = "Reviewed Target", 2
	}
	provider := &recoveryProvider{
		replanRetryProvider: &replanRetryProvider{subscriptions: subscriptions, keys: []relay.APIKey{{ID: 501, UserID: 42, GroupID: observedGroup, Status: "active"}, {ID: 999, UserID: 42, GroupID: 777, Status: "active"}}},
		groups:              []relay.Group{{ID: 101, Name: "Source", Platform: "openai"}, {ID: 102, Name: groupName, Platform: "openai"}},
		accounts:            []relay.Account{{ID: 11, Platform: "openai", GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 102, Priority: priority}, {GroupID: 777, Priority: 9}}}},
	}
	service := NewService(client, relayPlanningProviderResolver(func(context.Context, int) (relay.Provider, error) { return provider, nil }), nil)
	return service, provider, mapping, operation
}

// createCreatedTargetRecoveryFixture interrupts an Operation whose frozen plan
// still carries Group 0 for a target the Relay created before the interruption,
// mirroring the production incident that persisted a Mapping with Group 0.
func createCreatedTargetRecoveryFixture(t *testing.T, ctx context.Context, client *ent.Client) (*Service, *recoveryProvider, *ent.RelayGroupMapping, *ent.RelationshipOperation, int, int) {
	t.Helper()
	alice := client.User.Create().SetUsername("alice").SetEmail("alice@example.com").SetAuthSource("ldap").SetRelayUserID(42).SaveX(ctx)
	bob := client.User.Create().SetUsername("bob").SetEmail("bob@example.com").SetAuthSource("ldap").SetRelayUserID(43).SaveX(ctx)
	providerRow := client.RelayProvider.Create().SetName("recovery-created-target").SetDisplayName("Recovery Created Target").SetBaseURL("https://relay.example.com").SetAdminAPIKey("test-admin-key").SaveX(ctx)
	mapping := client.RelayGroupMapping.Create().SetProviderID(providerRow.ID).SetDepartmentExternalID("dept-alpha").SetDepartmentName("Department Alpha").SetPlatform("openai").SetTemplateGroupID(10).SetSourceGroupID(101).SetGroupIds([]int64{101}).SetMemberAssignments(map[string]int64{fmt.Sprint(alice.ID): 101}).SetMemberSources(map[string]int64{fmt.Sprint(alice.ID): 101}).SetWeeklyCostTarget(2500).SaveX(ctx)
	target := Plan{
		ProviderID: providerRow.ID, DepartmentID: "dept-alpha", DepartmentName: "Department Alpha", Platform: "openai",
		TemplateGroupID: 10, SourceGroupID: 101, WeeklyCostTarget: 2500, MappingID: mapping.ID, AccountsReviewed: true,
		Assignments: []Assignment{
			{Index: 0, TargetGroupID: 101, TargetGroupName: "Baseline Target", CurrentTargetGroupName: "Baseline Target", UserIDs: []int{alice.ID}, DesiredAccounts: []AccountIntent{{AccountID: 11, Priority: 1}}},
			{Index: 1, TargetGroupName: "Created Target", UserIDs: []int{bob.ID}, DesiredAccounts: []AccountIntent{{AccountID: 12, Priority: 1}}},
		},
		Candidates: []Candidate{{UserID: alice.ID, RelayUserID: 42, SourceGroupID: 101}, {UserID: bob.ID, RelayUserID: 43, SourceGroupID: 101}},
	}
	baseline := Mapping{ID: mapping.ID, ProviderID: mapping.ProviderID, DepartmentID: mapping.DepartmentExternalID, DepartmentName: mapping.DepartmentName, Platform: mapping.Platform, TemplateGroupID: mapping.TemplateGroupID, SourceGroupID: mapping.SourceGroupID, GroupIDs: append([]int64(nil), mapping.GroupIds...), MemberAssignments: map[string]int64{fmt.Sprint(alice.ID): 101}, MemberSources: map[string]int64{fmt.Sprint(alice.ID): 101}, BaselineRevision: 1}
	operation := client.RelationshipOperation.Create().SetOperationKey("recovery-created-target-op").SetProviderID(providerRow.ID).SetPlatform("openai").SetLifecycle(relationshipoperation.LifecycleInterrupted).SetBaselineSnapshot(map[string]any{"mappings": []Mapping{baseline}}).SetTargetSnapshot(jsonObject(target)).SetBaselineFingerprint("baseline").SetTargetFingerprint("target").SetSupportedDirections([]string{"resume", "restore"}).SetInitiatedByUserID(alice.ID).SaveX(ctx)
	client.RelationshipOperationMapping.Create().SetOperationID(operation.ID).SetMappingID(mapping.ID).SetRole(relationshipoperationmapping.RolePrimary).SetBaselineRevision(1).SetBaselineSnapshot(jsonObject(baseline)).SaveX(ctx)
	// The create step keeps the verified effect recorded by the interrupted attempt;
	// the remaining steps still reference the target as Group 0, as the durable plan froze it.
	client.RelationshipOperationStep.Create().SetOperationID(operation.ID).SetStepKey("target:1:create").SetAction("create").SetRelationshipType("group").SetDirection(relationshipoperationstep.DirectionTarget).SetReviewedResourceIds([]int64{}).SetExpectedResult(map[string]any{"name": "Created Target"}).SetLatestVerifiedEffect(map[string]any{"group_id": 102, "name": "Created Target"}).SetResumeSupported(true).SetRestoreSupported(false).SetLifecycle(relationshipoperationstep.LifecycleDispatched).SaveX(ctx)
	client.RelationshipOperationStep.Create().SetOperationID(operation.ID).SetStepKey(fmt.Sprintf("target:1:member:%d:move", bob.ID)).SetAction("move").SetRelationshipType("managed_member").SetDirection(relationshipoperationstep.DirectionTarget).SetLocalUserID(bob.ID).SetRelayUserID(43).SetSourceGroupID(101).SetReviewedResourceIds([]int64{}).SetExpectedResult(map[string]any{"target_group_id": 0}).SetResumeSupported(true).SetRestoreSupported(true).SetLifecycle(relationshipoperationstep.LifecycleDispatched).SaveX(ctx)
	client.RelationshipOperationStep.Create().SetOperationID(operation.ID).SetStepKey("target:1:subscription:43:add:0").SetAction("add").SetRelationshipType("subscription").SetDirection(relationshipoperationstep.DirectionTarget).SetLocalUserID(bob.ID).SetRelayUserID(43).SetReviewedResourceIds([]int64{}).SetExpectedResult(map[string]any{"target_active": true, "baseline_active": false}).SetResumeSupported(true).SetRestoreSupported(true).SetLifecycle(relationshipoperationstep.LifecycleDispatched).SaveX(ctx)
	client.RelationshipOperationStep.Create().SetOperationID(operation.ID).SetStepKey("target:1:subscription:43:remove:101").SetAction("remove").SetRelationshipType("subscription").SetDirection(relationshipoperationstep.DirectionTarget).SetLocalUserID(bob.ID).SetRelayUserID(43).SetTargetGroupID(101).SetReviewedResourceIds([]int64{}).SetExpectedResult(map[string]any{"target_active": false, "baseline_active": true}).SetResumeSupported(true).SetRestoreSupported(true).SetLifecycle(relationshipoperationstep.LifecycleDispatched).SaveX(ctx)
	client.RelationshipOperationStep.Create().SetOperationID(operation.ID).SetStepKey("target:1:api-keys:43:101:0").SetAction("move").SetRelationshipType("api_keys").SetDirection(relationshipoperationstep.DirectionTarget).SetLocalUserID(bob.ID).SetRelayUserID(43).SetSourceGroupID(101).SetReviewedResourceIds([]int64{601}).SetExpectedResult(map[string]any{"baseline_group_id": 101}).SetResumeSupported(true).SetRestoreSupported(true).SetLifecycle(relationshipoperationstep.LifecycleDispatched).SaveX(ctx)
	client.RelationshipOperationStep.Create().SetOperationID(operation.ID).SetStepKey("target:1:account:12:add").SetAction("add").SetRelationshipType("account_group").SetDirection(relationshipoperationstep.DirectionTarget).SetReviewedResourceIds([]int64{12}).SetExpectedResult(map[string]any{"target_priority": 1, "baseline_priority": 0}).SetResumeSupported(true).SetRestoreSupported(true).SetLifecycle(relationshipoperationstep.LifecycleDispatched).SaveX(ctx)
	client.RelationshipOperationAttempt.Create().SetOperationID(operation.ID).SetAttemptNumber(1).SetDirection(relationshipoperationattempt.DirectionInitial).SetInitiatedByUserID(alice.ID).SetStatus(relationshipoperationattempt.StatusFailed).SaveX(ctx)

	provider := &recoveryProvider{
		replanRetryProvider: &replanRetryProvider{
			subscriptions: []relay.UserSubscription{{UserID: 42, GroupID: 101, Status: "active"}, {UserID: 43, GroupID: 102, Status: "active"}},
			keys:          []relay.APIKey{{ID: 601, UserID: 43, GroupID: 102, Status: "active"}},
		},
		groups: []relay.Group{{ID: 101, Name: "Baseline Target", Platform: "openai"}, {ID: 102, Name: "Created Target", Platform: "openai"}},
		accounts: []relay.Account{
			{ID: 11, Platform: "openai", GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 101, Priority: 1}}},
			{ID: 12, Platform: "openai", GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 102, Priority: 1}}},
		},
	}
	service := NewService(client, relayPlanningProviderResolver(func(context.Context, int) (relay.Provider, error) { return provider, nil }), nil)
	return service, provider, mapping, operation, alice.ID, bob.ID
}

func assertRecoveryGroupAndAccount(t *testing.T, provider *recoveryProvider, name string, priority int) {
	t.Helper()
	provider.mu.Lock()
	defer provider.mu.Unlock()
	if len(provider.groups) != 2 || provider.groups[1].Name != name {
		t.Fatalf("Groups after recovery = %+v, want name %q", provider.groups, name)
	}
	if len(provider.accounts) != 1 || accountRelationshipPriority(provider.accounts[0].GroupRelationships, 102) != priority || accountRelationshipPriority(provider.accounts[0].GroupRelationships, 777) != 9 {
		t.Fatalf("Accounts after recovery = %+v, want priorities 102:%d and unrelated 777:9", provider.accounts, priority)
	}
}

func assertRecoveryRelationships(t *testing.T, provider *recoveryProvider, expectedGroup int64, sourceActive bool) {
	t.Helper()
	provider.mu.Lock()
	defer provider.mu.Unlock()
	active := map[int64]bool{}
	for _, item := range provider.subscriptions {
		if item.Status == "active" {
			active[item.GroupID] = true
		}
	}
	if active[101] != sourceActive || active[102] == sourceActive || !active[777] {
		t.Fatalf("subscriptions after recovery = %v", provider.subscriptions)
	}
	if provider.keys[0].GroupID != expectedGroup || provider.keys[1].GroupID != 777 {
		t.Fatalf("API Keys after recovery = %+v", provider.keys)
	}
}

func assertRecoveryTerminalState(t *testing.T, ctx context.Context, client *ent.Client, operationID int, lifecycle relationshipoperation.Lifecycle, direction relationshipoperationattempt.Direction) {
	t.Helper()
	operation := client.RelationshipOperation.GetX(ctx, operationID)
	if operation.Lifecycle != lifecycle {
		t.Fatalf("Operation lifecycle = %q, want %q", operation.Lifecycle, lifecycle)
	}
	owner := client.RelationshipOperationMapping.Query().Where(relationshipoperationmapping.OperationIDEQ(operationID)).OnlyX(ctx)
	if owner.Active {
		t.Fatal("terminal recovery retained active Mapping ownership")
	}
	attempts := client.RelationshipOperationAttempt.Query().Where(relationshipoperationattempt.OperationIDEQ(operationID)).AllX(ctx)
	if len(attempts) != 2 || attempts[1].Direction != direction || attempts[1].Status != relationshipoperationattempt.StatusSucceeded {
		t.Fatalf("attempts = %+v, want independent successful %s attempt", attempts, direction)
	}
}
