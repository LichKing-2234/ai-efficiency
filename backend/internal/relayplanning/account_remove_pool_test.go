package relayplanning

import (
	"context"
	"errors"
	"fmt"
	"sort"
	"strings"
	"sync"
	"testing"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/relationshipoperation"
	"github.com/ai-efficiency/backend/ent/relationshipoperationstep"
	entuser "github.com/ai-efficiency/backend/ent/user"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/testdb"
)

// accountWriteProvider is a Relay stand-in that follows the real account
// binding semantics: Account priorities are one positional ordering per Account,
// a write binds the Target Group at the first position, and a removal drops it.
type accountWriteProvider struct {
	*replanRetryProvider
	amu           sync.Mutex
	accounts      []relay.Account
	accountWrites []string
	statusWrites  []string
}

func (p *accountWriteProvider) ListAccountsForPlatform(context.Context, string) ([]relay.Account, error) {
	p.amu.Lock()
	defer p.amu.Unlock()
	items := make([]relay.Account, len(p.accounts))
	for index, account := range p.accounts {
		items[index] = account
		items[index].GroupRelationships = append([]relay.AccountGroupRelationship(nil), account.GroupRelationships...)
	}
	return items, nil
}

func (p *accountWriteProvider) SetAccountGroupRelationship(_ context.Context, accountID, groupID int64, _ []relay.AccountGroupRelationship, desiredPriority *int) error {
	p.amu.Lock()
	defer p.amu.Unlock()
	for index := range p.accounts {
		if p.accounts[index].ID != accountID {
			continue
		}
		ordered := append([]relay.AccountGroupRelationship(nil), p.accounts[index].GroupRelationships...)
		sort.SliceStable(ordered, func(i, j int) bool { return ordered[i].Priority < ordered[j].Priority })
		ids := []int64{}
		for _, relationship := range ordered {
			if relationship.GroupID != groupID {
				ids = append(ids, relationship.GroupID)
			}
		}
		if desiredPriority != nil {
			ids = append([]int64{groupID}, ids...)
		}
		next := make([]relay.AccountGroupRelationship, len(ids))
		for position, id := range ids {
			next[position] = relay.AccountGroupRelationship{GroupID: id, Priority: position + 1}
		}
		p.accounts[index].GroupRelationships = next
		p.accountWrites = append(p.accountWrites, fmt.Sprintf("%d:%v", accountID, ids))
		return nil
	}
	return fmt.Errorf("account %d not found", accountID)
}

func (p *accountWriteProvider) UpdateGroupStatus(_ context.Context, groupID int64, status string) error {
	p.amu.Lock()
	defer p.amu.Unlock()
	p.statusWrites = append(p.statusWrites, fmt.Sprintf("%d:%s", groupID, status))
	return nil
}

func (p *accountWriteProvider) bindings(accountID int64) []int64 {
	p.amu.Lock()
	defer p.amu.Unlock()
	for _, account := range p.accounts {
		if account.ID == accountID {
			ordered := append([]relay.AccountGroupRelationship(nil), account.GroupRelationships...)
			sort.SliceStable(ordered, func(i, j int) bool { return ordered[i].Priority < ordered[j].Priority })
			ids := []int64{}
			for _, relationship := range ordered {
				ids = append(ids, relationship.GroupID)
			}
			return ids
		}
	}
	return nil
}

func (p *accountWriteProvider) relayWriteCount() int {
	p.amu.Lock()
	defer p.amu.Unlock()
	p.replanRetryProvider.mu.Lock()
	defer p.replanRetryProvider.mu.Unlock()
	return len(p.accountWrites) + len(p.statusWrites) + p.assignmentCalls + len(p.bound)
}

type accountPoolFixture struct {
	service  *Service
	client   *ent.Client
	provider *accountWriteProvider
	mapping  *ent.RelayGroupMapping
	alice    *ent.User
	bob      *ent.User
}

// newAccountPoolFixture builds a Mapping with Target 101 (alice, Accounts 11 and
// 12) and Target 102 (bob, Account 13), both initialized for Account management.
func newAccountPoolFixture(t *testing.T) *accountPoolFixture {
	t.Helper()
	ctx := context.Background()
	client := testdb.Open(t)
	providerRow := client.RelayProvider.Create().SetName("relay-account-pool-test").SetDisplayName("Relay Account Pool Test").SetBaseURL("https://relay.example.com").SetAdminAPIKey("test-admin-key").SetRelayType("sub2api").SaveX(ctx)
	departmentID := "dept-pool"
	source, run := createRelayPlanningDirectorySnapshot(t, ctx, client, departmentID)
	newUser := func(name, email string, relayID int) *ent.User {
		user := client.User.Create().SetUsername(name).SetEmail(email).SetAuthSource(entuser.AuthSourceLdap).SetRelayUserID(relayID).SaveX(ctx)
		member := client.DirectoryMember.Create().SetSourceID(source.ID).SetExternalID("member-" + name).SetEmailNormalized(user.Email).SetDisplayName(user.Username).SetDepartmentExternalID(departmentID).SetMatchedUserID(user.ID).SetLastSeenRunID(run.ID).SaveX(ctx)
		client.DirectoryMemberDepartment.Create().SetSourceID(source.ID).SetDirectoryMemberID(member.ID).SetMemberExternalID(member.ExternalID).SetMemberEmailNormalized(member.EmailNormalized).SetDepartmentExternalID(departmentID).SetLastSeenRunID(run.ID).SaveX(ctx)
		return user
	}
	alice := newUser("alice", "alice@example.com", 1002)
	bob := newUser("bob", "bob@example.org", 1003)
	provider := &accountWriteProvider{
		replanRetryProvider: &replanRetryProvider{
			groups: []relay.Group{
				{ID: 10, Name: "Template", Platform: "openai"},
				{ID: 20, Name: "Source", Platform: "openai"},
				{ID: 101, Name: "Target A", Platform: "openai"},
				{ID: 102, Name: "Target B", Platform: "openai"},
			},
			relayUsers: map[int64]relay.User{
				1002: {ID: 1002, Username: "alice", Email: "alice@example.com"},
				1003: {ID: 1003, Username: "bob", Email: "bob@example.org"},
			},
			subscriptions: []relay.UserSubscription{
				{UserID: 1002, GroupID: 20, Status: "active"}, {UserID: 1002, GroupID: 101, Status: "active"},
				{UserID: 1003, GroupID: 20, Status: "active"}, {UserID: 1003, GroupID: 102, Status: "active"},
			},
		},
		accounts: []relay.Account{
			{ID: 11, Name: "Account Alpha-1", Platform: "openai", Status: "active", Schedulable: true, GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 101, Priority: 1}}},
			{ID: 12, Name: "Account Alpha-2", Platform: "openai", Status: "active", Schedulable: true, GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 101, Priority: 1}}},
			{ID: 13, Name: "Account Beta-1", Platform: "openai", Status: "active", Schedulable: true, GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 102, Priority: 1}}},
		},
	}
	service := NewService(client, relayPlanningProviderResolver(func(context.Context, int) (relay.Provider, error) { return provider, nil }), nil)
	mapping := client.RelayGroupMapping.Create().SetProviderID(providerRow.ID).SetDepartmentExternalID(departmentID).SetDepartmentName("Department Pool").SetPlatform("openai").SetTemplateGroupID(10).SetTemplateGroupName("Template").SetSourceGroupID(20).SetSourceGroupName("Source").SetGroupIds([]int64{101, 102}).
		SetMemberAssignments(map[string]int64{fmt.Sprint(alice.ID): 101, fmt.Sprint(bob.ID): 102}).
		SetMemberSources(map[string]int64{fmt.Sprint(alice.ID): 20, fmt.Sprint(bob.ID): 20}).
		SetAccountManagementInitialized(true).
		SetDesiredAccounts(map[string][]map[string]int64{
			"101": {{"account_id": 11, "priority": 1}, {"account_id": 12, "priority": 1}},
			"102": {{"account_id": 13, "priority": 1}},
		}).
		SetOperationState(map[string]map[string]string{
			"member:" + fmt.Sprint(alice.ID): {"subscription": "succeeded", "source_removal": "succeeded", "target_group_id": "101"},
			"member:" + fmt.Sprint(bob.ID):   {"subscription": "succeeded", "source_removal": "succeeded", "target_group_id": "102"},
		}).SetStatus("active").SetWeeklyCostTarget(2500).SaveX(ctx)
	return &accountPoolFixture{service: service, client: client, provider: provider, mapping: mapping, alice: alice, bob: bob}
}

func intents(ids ...int64) []AccountIntent {
	items := make([]AccountIntent, 0, len(ids))
	for _, id := range ids {
		items = append(items, AccountIntent{AccountID: id, Priority: 1})
	}
	return items
}

func (f *accountPoolFixture) preview(t *testing.T, assignments []Assignment) *Plan {
	t.Helper()
	plan, err := f.service.Replan(context.Background(), f.mapping.ID, nil, assignments, nil, nil, nil, nil)
	if err != nil {
		t.Fatalf("Replan() error = %v", err)
	}
	return plan
}

func (f *accountPoolFixture) execute(t *testing.T, key string, assignments []Assignment) (*ExecutionResult, error) {
	t.Helper()
	plan := f.preview(t, assignments)
	return f.service.ExecuteReplan(context.Background(), f.mapping.ID, ExecuteRequest{
		PreviewRequest:                  PreviewRequest{Assignments: assignments},
		OperationKey:                    key,
		ExpectedRelationshipFingerprint: plan.RelationshipFingerprint,
	})
}

func TestExecuteReplanRemovedAccountIsNotBoundBackAfterApply(t *testing.T) {
	f := newAccountPoolFixture(t)
	ctx := context.Background()
	// Account 11 moves from Target 101 to Target 102 in one reviewed plan.
	result, err := f.execute(t, "move-account-op", []Assignment{
		{Index: 0, UserIDs: []int{f.alice.ID}, DesiredAccounts: intents(12)},
		{Index: 1, UserIDs: []int{f.bob.ID}, DesiredAccounts: intents(13, 11)},
	})
	if err != nil {
		t.Fatalf("ExecuteReplan() error = %v", err)
	}
	if result.Mapping == nil || result.Mapping.BaselineRevision != 2 {
		t.Fatalf("Mapping was not promoted: %+v", result.Mapping)
	}
	if got := fmt.Sprint(f.provider.bindings(11)); got != "[102]" {
		t.Fatalf("Account 11 bindings = %s, want only Target 102 (removed Target must not be bound back)", got)
	}
	if got := fmt.Sprint(f.provider.accountWrites); got != "[11:[] 11:[102]]" {
		t.Fatalf("Account writes = %s, want one removal and one binding with no re-add or reorder", got)
	}
	operation := f.client.RelationshipOperation.Query().OnlyX(ctx)
	if operation.Lifecycle != relationshipoperation.LifecycleApplied {
		t.Fatalf("Operation lifecycle = %q, want applied", operation.Lifecycle)
	}
	removal := f.client.RelationshipOperationStep.Query().Where(relationshipoperationstep.StepKeyEQ("target:0:account:11:remove")).OnlyX(ctx)
	if removal.ExpectedResult["target_priority"] != float64(0) && removal.ExpectedResult["target_priority"] != 0 {
		t.Fatalf("remove step target_priority = %v, want 0", removal.ExpectedResult["target_priority"])
	}
	if removal.ExpectedResult["baseline_priority"] == nil || removal.ExpectedResult["baseline_priority"] == float64(0) {
		t.Fatalf("remove step baseline_priority = %v, want the observed baseline kept", removal.ExpectedResult["baseline_priority"])
	}
}

func TestBuildDurableStepPlansRecordsZeroTargetPriorityForRemoval(t *testing.T) {
	plan := &Plan{TargetSummaries: []TargetChangeSummary{{
		Index: 0, TargetGroupID: 101,
		Accounts: []AccountChange{{AccountID: 11, Action: "remove", OldPriority: 3}, {AccountID: 12, Action: "add", NewPriority: 1}},
	}}}
	for _, step := range buildDurableStepPlans(plan) {
		switch step.Action {
		case "remove":
			if step.ReviewedPriority != 0 || step.ExpectedResult["target_priority"] != 0 || step.ExpectedResult["baseline_priority"] != 3 {
				t.Fatalf("remove step = %+v, want target 0 and baseline 3", step)
			}
		case "add":
			if step.ReviewedPriority != 1 || step.ExpectedResult["target_priority"] != 1 || step.ExpectedResult["baseline_priority"] != 0 {
				t.Fatalf("add step = %+v, want target 1 and baseline 0", step)
			}
		}
	}
}

// addAccountRecoveryStep replaces the fixture's legacy Account step with one
// reviewed Account step on Target 102.
func addAccountRecoveryStep(ctx context.Context, client *ent.Client, operation *ent.RelationshipOperation, key, action string, accountID int64, expected map[string]any) {
	client.RelationshipOperationStep.Delete().Where(relationshipoperationstep.OperationIDEQ(operation.ID), relationshipoperationstep.StepKeyEQ("account-priority")).ExecX(ctx)
	client.RelationshipOperationStep.Create().SetOperationID(operation.ID).SetStepKey(key).SetAction(action).SetRelationshipType("account_group").SetDirection(relationshipoperationstep.DirectionTarget).SetTargetGroupID(102).SetReviewedResourceIds([]int64{accountID}).SetExpectedResult(expected).SetResumeSupported(true).SetRestoreSupported(true).SetLifecycle(relationshipoperationstep.LifecycleDispatched).SaveX(ctx)
}

func TestResumeOfInterruptedRemoveStepDoesNotBindAccountBack(t *testing.T) {
	for _, tt := range []struct {
		name          string
		alreadyGone   bool
		legacyTarget  int
		wantWriteKeys int
	}{
		{name: "account still bound, new data", legacyTarget: 0, wantWriteKeys: 1},
		{name: "account still bound, legacy target_priority 1", legacyTarget: 1, wantWriteKeys: 1},
		{name: "account already removed, legacy target_priority 1", alreadyGone: true, legacyTarget: 1, wantWriteKeys: 0},
	} {
		t.Run(tt.name, func(t *testing.T) {
			ctx := context.Background()
			client := testdb.Open(t)
			service, provider, _, operation := createRecoveryFixture(t, ctx, client, false)
			addAccountRecoveryStep(ctx, client, operation, "target:0:account:11:remove", "remove", 11, map[string]any{"target_priority": tt.legacyTarget, "baseline_priority": 1})
			if tt.alreadyGone {
				provider.accounts[0].GroupRelationships = []relay.AccountGroupRelationship{{GroupID: 777, Priority: 9}}
			}
			if _, err := service.Recover(ctx, RecoveryRequest{OperationID: operation.ID, Direction: RecoveryResume, InitiatedByUserID: 1}); err != nil {
				t.Fatalf("Recover(resume) error = %v", err)
			}
			if got := accountRelationshipPriority(provider.accounts[0].GroupRelationships, 102); got != 0 {
				t.Fatalf("Account 11 still bound to Target 102 at priority %d after resuming a removal", got)
			}
			if accountRelationshipPriority(provider.accounts[0].GroupRelationships, 777) != 9 {
				t.Fatalf("unrelated binding changed: %+v", provider.accounts[0].GroupRelationships)
			}
			if provider.accountWrites != tt.wantWriteKeys {
				t.Fatalf("Account writes = %d, want %d", provider.accountWrites, tt.wantWriteKeys)
			}
		})
	}
}

func TestRestoreOfRemoveStepStillUsesBaselinePriority(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	service, provider, _, operation := createRecoveryFixture(t, ctx, client, false)
	addAccountRecoveryStep(ctx, client, operation, "target:0:account:11:remove", "remove", 11, map[string]any{"target_priority": 1, "baseline_priority": 2})
	provider.accounts[0].GroupRelationships = []relay.AccountGroupRelationship{{GroupID: 777, Priority: 9}}
	if _, err := service.Recover(ctx, RecoveryRequest{OperationID: operation.ID, Direction: RecoveryRestore, InitiatedByUserID: 1}); err != nil {
		t.Fatalf("Recover(restore) error = %v", err)
	}
	if accountRelationshipPriority(provider.accounts[0].GroupRelationships, 102) == 0 {
		t.Fatalf("restore did not bind the removed Account back: %+v", provider.accounts[0].GroupRelationships)
	}
	step := client.RelationshipOperationStep.Query().Where(relationshipoperationstep.StepKeyEQ("target:0:account:11:remove")).OnlyX(ctx)
	if got := int64Value(step.LatestVerifiedEffect["priority"]); got != 2 {
		t.Fatalf("restore evidence priority = %d, want baseline 2", got)
	}
}

func TestRestoreOfAddStepRemovesAccount(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	service, provider, _, operation := createRecoveryFixture(t, ctx, client, true)
	addAccountRecoveryStep(ctx, client, operation, "target:0:account:11:add", "add", 11, map[string]any{"target_priority": 1, "baseline_priority": 0})
	if _, err := service.Recover(ctx, RecoveryRequest{OperationID: operation.ID, Direction: RecoveryRestore, InitiatedByUserID: 1}); err != nil {
		t.Fatalf("Recover(restore) error = %v", err)
	}
	if got := accountRelationshipPriority(provider.accounts[0].GroupRelationships, 102); got != 0 {
		t.Fatalf("restore left Account 11 bound to Target 102 at priority %d", got)
	}
}

func TestResumeOfAddStepDoesNotReorderAccountBoundToSeveralGroups(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	service, provider, _, operation := createRecoveryFixture(t, ctx, client, false)
	addAccountRecoveryStep(ctx, client, operation, "target:0:account:11:add", "add", 11, map[string]any{"target_priority": 1, "baseline_priority": 0})
	// The Account already belongs to Target 102 behind another Group.
	provider.accounts[0].GroupRelationships = []relay.AccountGroupRelationship{{GroupID: 777, Priority: 1}, {GroupID: 102, Priority: 2}}
	if _, err := service.Recover(ctx, RecoveryRequest{OperationID: operation.ID, Direction: RecoveryResume, InitiatedByUserID: 1}); err != nil {
		t.Fatalf("Recover(resume) error = %v", err)
	}
	if provider.accountWrites != 0 {
		t.Fatalf("Account writes = %d, want none for an Account that is already a member", provider.accountWrites)
	}
	if accountRelationshipPriority(provider.accounts[0].GroupRelationships, 777) != 1 || accountRelationshipPriority(provider.accounts[0].GroupRelationships, 102) != 2 {
		t.Fatalf("existing order changed: %+v", provider.accounts[0].GroupRelationships)
	}
}

func TestResumeOfAddStepBindsMissingAccount(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	service, provider, _, operation := createRecoveryFixture(t, ctx, client, false)
	addAccountRecoveryStep(ctx, client, operation, "target:0:account:11:add", "add", 11, map[string]any{"target_priority": 1, "baseline_priority": 0})
	provider.accounts[0].GroupRelationships = []relay.AccountGroupRelationship{{GroupID: 777, Priority: 9}}
	if _, err := service.Recover(ctx, RecoveryRequest{OperationID: operation.ID, Direction: RecoveryResume, InitiatedByUserID: 1}); err != nil {
		t.Fatalf("Recover(resume) error = %v", err)
	}
	if accountRelationshipPriority(provider.accounts[0].GroupRelationships, 102) == 0 || provider.accountWrites != 1 {
		t.Fatalf("missing Account was not bound once: writes=%d %+v", provider.accountWrites, provider.accounts[0].GroupRelationships)
	}
}

func TestPreviewBlocksTargetThatKeepsMembersWithoutAccounts(t *testing.T) {
	f := newAccountPoolFixture(t)
	plan := f.preview(t, []Assignment{
		{Index: 0, UserIDs: []int{f.alice.ID}, DesiredAccounts: intents()},
		{Index: 1, UserIDs: []int{f.bob.ID}, DesiredAccounts: intents(13)},
	})
	if len(plan.AccountPoolBlockers) != 1 {
		t.Fatalf("account pool blockers = %+v, want exactly the emptied Target", plan.AccountPoolBlockers)
	}
	blocker := plan.AccountPoolBlockers[0]
	if blocker.Index != 0 || blocker.TargetGroupID != 101 || blocker.MemberCount != 1 || blocker.Reason == "" {
		t.Fatalf("blocker = %+v", blocker)
	}
	joined := strings.Join(plan.Warnings, "\n")
	if !strings.Contains(joined, "target group 101") || !strings.Contains(joined, "no Account") {
		t.Fatalf("warnings = %v, want a readable blocking reason", plan.Warnings)
	}
}

func TestPreviewBlocksTargetThatReceivesMembersWithoutAccounts(t *testing.T) {
	f := newAccountPoolFixture(t)
	plan := f.preview(t, []Assignment{
		{Index: 0, UserIDs: []int{}, DesiredAccounts: intents(11, 12)},
		{Index: 1, UserIDs: []int{f.alice.ID, f.bob.ID}, DesiredAccounts: intents()},
	})
	if len(plan.AccountPoolBlockers) != 1 || plan.AccountPoolBlockers[0].TargetGroupID != 102 || plan.AccountPoolBlockers[0].MemberCount != 2 {
		t.Fatalf("account pool blockers = %+v", plan.AccountPoolBlockers)
	}
}

func TestExecuteReplanRejectsEmptiedPoolBeforeAnyRelayWrite(t *testing.T) {
	f := newAccountPoolFixture(t)
	ctx := context.Background()
	assignments := []Assignment{
		{Index: 0, UserIDs: []int{f.alice.ID}, DesiredAccounts: intents()},
		{Index: 1, UserIDs: []int{f.bob.ID}, DesiredAccounts: intents(13, 11, 12)},
	}
	_, err := f.execute(t, "clear-pool-blocked-op", assignments)
	var blocked *AccountPoolBlockedError
	if !errors.As(err, &blocked) || len(blocked.Blockers) != 1 || blocked.Blockers[0].TargetGroupID != 101 {
		t.Fatalf("ExecuteReplan() error = %v, want AccountPoolBlockedError for Target 101", err)
	}
	if writes := f.provider.relayWriteCount(); writes != 0 {
		t.Fatalf("Relay writes before rejection = %d (accounts %v statuses %v), want 0", writes, f.provider.accountWrites, f.provider.statusWrites)
	}
	if count := f.client.RelationshipOperation.Query().CountX(ctx); count != 0 {
		t.Fatalf("Relationship Operations = %d, want none persisted for a rejected plan", count)
	}
	if got := fmt.Sprint(f.provider.bindings(11), f.provider.bindings(12)); got != "[101] [101]" {
		t.Fatalf("Account bindings changed: %s", got)
	}
	mapping := f.client.RelayGroupMapping.GetX(ctx, f.mapping.ID)
	if mapping.BaselineRevision != f.mapping.BaselineRevision {
		t.Fatalf("Mapping revision changed to %d", mapping.BaselineRevision)
	}
}

func TestExecuteReplanAllowsEmptyingPoolWhenAllMembersMoveAway(t *testing.T) {
	f := newAccountPoolFixture(t)
	ctx := context.Background()
	plan := f.preview(t, []Assignment{
		{Index: 0, UserIDs: []int{}, DesiredAccounts: intents()},
		{Index: 1, UserIDs: []int{f.alice.ID, f.bob.ID}, DesiredAccounts: intents(13, 11, 12)},
	})
	if len(plan.AccountPoolBlockers) != 0 {
		t.Fatalf("account pool blockers = %+v, want none when the emptied Target keeps no member", plan.AccountPoolBlockers)
	}
	result, err := f.execute(t, "clear-pool-allowed-op", []Assignment{
		{Index: 0, UserIDs: []int{}, DesiredAccounts: intents()},
		{Index: 1, UserIDs: []int{f.alice.ID, f.bob.ID}, DesiredAccounts: intents(13, 11, 12)},
	})
	if err != nil {
		t.Fatalf("ExecuteReplan() error = %v", err)
	}
	if result.Mapping == nil || result.Mapping.BaselineRevision != 2 {
		t.Fatalf("Mapping was not promoted: %+v", result.Mapping)
	}
	operation := f.client.RelationshipOperation.Query().OnlyX(ctx)
	if operation.Lifecycle != relationshipoperation.LifecycleApplied {
		t.Fatalf("Operation lifecycle = %q, want applied", operation.Lifecycle)
	}
	for _, id := range []int64{11, 12} {
		if got := fmt.Sprint(f.provider.bindings(id)); got != "[102]" {
			t.Fatalf("Account %d bindings = %s, want [102]", id, got)
		}
	}
}

type concurrentAccountProvider struct {
	*accountWriteProvider
	reads int
}

func (p *concurrentAccountProvider) ListAccountsForPlatform(ctx context.Context, platform string) ([]relay.Account, error) {
	p.reads++
	if p.reads == 2 { // Shared Mapping/Preview read, then the independent live pre-write listing.
		p.accounts = append(p.accounts, relay.Account{ID: 88, Name: "Externally added", Platform: "openai", Status: "active", GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 101, Priority: 1}}})
	}
	return p.accountWriteProvider.ListAccountsForPlatform(ctx, platform)
}

func TestReviewedAccountChangesNeverSelectLateBindings(t *testing.T) {
	f := newAccountPoolFixture(t)
	assignments := []Assignment{{Index: 0, UserIDs: []int{f.alice.ID}, DesiredAccounts: intents(12)}, {Index: 1, UserIDs: []int{f.bob.ID}, DesiredAccounts: intents(13)}}
	plan := f.preview(t, assignments)
	p := &concurrentAccountProvider{accountWriteProvider: f.provider}
	svc := NewService(f.client, relayPlanningProviderResolver(func(context.Context, int) (relay.Provider, error) { return p, nil }), nil)
	_, err := svc.ExecuteReplan(context.Background(), f.mapping.ID, ExecuteRequest{PreviewRequest: PreviewRequest{Assignments: assignments}, OperationKey: "late-binding", ExpectedRelationshipFingerprint: plan.RelationshipFingerprint})
	if err != nil {
		t.Fatal(err)
	}
	if fmt.Sprint(p.bindings(88)) != "[101]" || len(p.accountWrites) != 0 {
		t.Fatalf("late account binding was not protected: writes %v", p.accountWrites)
	}
}

type relayOnlyMemberProvider struct{ *accountWriteProvider }

func (p *relayOnlyMemberProvider) ListUsersWithActiveSubscriptions(context.Context) ([]relay.User, map[int64][]int64, error) {
	return []relay.User{{ID: 9001, Username: "relay-only"}}, map[int64][]int64{9001: {101}}, nil
}

func TestEmptiedPoolBlocksWhenRelayOnlySubscriberRemains(t *testing.T) {
	f := newAccountPoolFixture(t)
	p := &relayOnlyMemberProvider{accountWriteProvider: f.provider}
	f.service = NewService(f.client, relayPlanningProviderResolver(func(context.Context, int) (relay.Provider, error) { return p, nil }), nil)
	assignments := []Assignment{{Index: 0, UserIDs: []int{}, DesiredAccounts: intents()}, {Index: 1, UserIDs: []int{f.alice.ID, f.bob.ID}, DesiredAccounts: intents(13)}}
	plan := f.preview(t, assignments)
	if len(plan.AccountPoolBlockers) != 1 || plan.AccountPoolBlockers[0].TargetGroupID != 101 {
		t.Fatalf("unprotected external subscriber %+v blockers=%v", plan.UnmanagedMembers, plan.AccountPoolBlockers)
	}
}

func TestEmptyPoolBlocksSecondSubscriptionOutsideManagedAssignment(t *testing.T) {
	f := newAccountPoolFixture(t)
	f.provider.subscriptions = append(f.provider.subscriptions, relay.UserSubscription{UserID: 1003, GroupID: 101, Status: "active"})
	assignments := []Assignment{{Index: 0, UserIDs: []int{}, DesiredAccounts: intents()}, {Index: 1, UserIDs: []int{f.alice.ID, f.bob.ID}, DesiredAccounts: intents(13)}}
	plan := f.preview(t, assignments)
	if len(plan.AccountPoolBlockers) != 1 || plan.AccountPoolBlockers[0].MemberCount != 1 || plan.AccountPoolBlockers[0].TargetGroupID != 101 {
		t.Errorf("Bob remains subscribed to 101 despite being managed on 102, blockers=%+v", plan.AccountPoolBlockers)
	}
	_, err := f.execute(t, "blocked-second-subscription", assignments)
	var blocked *AccountPoolBlockedError
	if !errors.As(err, &blocked) || f.provider.relayWriteCount() != 0 || f.client.RelationshipOperation.Query().CountX(context.Background()) != 0 {
		t.Fatalf("guard failed: err=%v accounts=%v group status=%v", err, f.provider.accountWrites, f.provider.statusWrites)
	}
}

type proposedGroupProvider struct{ *accountWriteProvider }

func (p *proposedGroupProvider) DuplicateGroup(context.Context, int64, string) (*relay.Group, error) {
	g := relay.Group{ID: 103, Name: "copy", Platform: "openai", Status: "inactive"}
	p.groups = append(p.groups, g)
	return &g, nil
}
func (p *proposedGroupProvider) GetGroup(_ context.Context, id int64) (*relay.Group, error) {
	for i := range p.groups {
		if p.groups[i].ID == id {
			return &p.groups[i], nil
		}
	}
	return nil, fmt.Errorf("group %d not found", id)
}
func (p *proposedGroupProvider) RenameGroup(ctx context.Context, id int64, name string) (*relay.Group, error) {
	g, err := p.GetGroup(ctx, id)
	if err == nil {
		g.Name = name
	}
	return g, err
}

func TestReplanJoinOnlyOnProposedTargetIsNotRetained(t *testing.T) {
	f := newMemberSourceFixture(t)
	p := &proposedGroupProvider{&accountWriteProvider{replanRetryProvider: f.provider}}
	f.service = NewService(f.client, relayPlanningProviderResolver(func(context.Context, int) (relay.Provider, error) { return p, nil }), nil)
	req := f.request(0)
	req.Assignments[1].UserIDs = nil
	req.Assignments = append(req.Assignments, Assignment{Index: 2, UserIDs: []int{f.carol.ID}, TargetGroupName: "Proposed"})
	plan := f.preview(t, req)
	mapping := mappingFromEnt(f.mapping)
	_, intents, err := buildLegacyReplanIntent(&mapping, plan, req)
	if err != nil {
		t.Fatal(err)
	}
	if intents[f.carol.ID].Action != "add" {
		t.Errorf("zero source and unresolved target: intent=%+v", intents[f.carol.ID])
	}
	result, err := f.execute(t, "proposed-join", req)
	if err != nil {
		t.Fatal(err)
	}
	for _, member := range result.Members {
		if member.UserID == f.carol.ID {
			if member.Subscription != "succeeded" || member.TargetGroupID != 103 || p.assignmentCalls != 1 || len(p.bound) > 0 || f.carolSubscriptions() != "102,103,20" {
				t.Fatalf("unexpected result: %+v writes=%d groups=%s", member, p.assignmentCalls, f.carolSubscriptions())
			}
			return
		}
	}
	t.Fatalf("missing new member: %+v", result.Members)
}

type failedDeactivationProvider struct {
	*proposedGroupProvider
	attempts int
}

func (p *failedDeactivationProvider) UpdateGroupStatus(ctx context.Context, id int64, status string) error {
	if id != 101 || status != "inactive" {
		return fmt.Errorf("unexpected status write %d/%s", id, status)
	}
	p.attempts++
	if p.attempts == 1 {
		return errors.New("deactivation timeout")
	}
	group, err := p.GetGroup(ctx, id)
	if err == nil {
		group.Status = status
	}
	return err
}

func (p *failedDeactivationProvider) ListUsersWithActiveSubscriptions(context.Context) ([]relay.User, map[int64][]int64, error) {
	groups := map[int64][]int64{}
	for _, sub := range p.subscriptions {
		if sub.Status == "active" {
			groups[sub.UserID] = append(groups[sub.UserID], sub.GroupID)
		}
	}
	return nil, groups, nil
}

func TestRecoveryOfInterruptedEmptyPoolRequiresVerifiedGroupStatus(t *testing.T) {
	for _, tc := range []struct {
		name, status            string
		newSubscriber, canRetry bool
	}{
		{name: "safe retry", status: "active", canRetry: true},
		{name: "missing original status"},
		{name: "new subscriber", status: "active", newSubscriber: true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			ctx := context.Background()
			f := newAccountPoolFixture(t)
			p := &failedDeactivationProvider{proposedGroupProvider: &proposedGroupProvider{f.provider}}
			p.groups[2].Status = tc.status
			f.service = NewService(f.client, relayPlanningProviderResolver(func(context.Context, int) (relay.Provider, error) { return p, nil }), nil)
			assignments := []Assignment{{Index: 0, UserIDs: []int{}, DesiredAccounts: intents()}, {Index: 1, UserIDs: []int{f.alice.ID, f.bob.ID}, DesiredAccounts: intents(13)}}
			if _, err := f.execute(t, "interrupted-empty-pool", assignments); err != nil {
				t.Fatal(err)
			}
			op := f.client.RelationshipOperation.Query().OnlyX(ctx)
			if op.Lifecycle != relationshipoperation.LifecycleInterrupted || p.attempts != 1 {
				t.Fatalf("initial status %s attempts=%d", op.Lifecycle, p.attempts)
			}
			if tc.newSubscriber {
				p.subscriptions = append(p.subscriptions, relay.UserSubscription{UserID: 1003, GroupID: 101, Status: "active"})
			}
			writes := len(p.accountWrites)
			_, err := f.service.Recover(ctx, RecoveryRequest{OperationID: op.ID, Direction: RecoveryResume, InitiatedByUserID: f.alice.ID})
			lifecycle := f.client.RelationshipOperation.GetX(ctx, op.ID).Lifecycle
			if len(p.accountWrites) != writes {
				t.Fatalf("unreviewed Account write %v", p.accountWrites)
			}
			if tc.canRetry {
				if err != nil || p.attempts != 2 || p.groups[2].Status != "inactive" || lifecycle != relationshipoperation.LifecycleApplied {
					t.Fatalf("deactivation not verified: err=%v attempts=%d status=%s lifecycle=%s", err, p.attempts, p.groups[2].Status, lifecycle)
				}
			} else if err == nil || lifecycle != relationshipoperation.LifecycleInterrupted || p.attempts != 1 {
				t.Fatalf("unsafe recovery: err=%v attempts=%d lifecycle=%s", err, p.attempts, lifecycle)
			}
		})
	}
}

func TestEmptyUntouchedPoolDoesNotInterruptAnotherGroup(t *testing.T) {
	f := newAccountPoolFixture(t)
	roster := []int{f.alice.ID, f.bob.ID}
	update := func(key string, accounts ...int64) {
		t.Helper()
		result, err := f.execute(t, key, []Assignment{
			{Index: 0, UserIDs: []int{}, DesiredAccounts: intents()},
			{Index: 1, UserIDs: roster, DesiredAccounts: intents(accounts...)},
		})
		if err != nil {
			t.Fatal(err)
		}
		if len(result.Mappings) == 0 || result.Mappings[0].Status != "succeeded" {
			t.Fatalf("%s failed to apply: mappings=%+v accounts=%+v", key, result.Mappings, result.Accounts)
		}
	}
	update("empty-first", 13)
	update("edit-second", 13, 11)
	if got := fmt.Sprint(f.provider.bindings(11)); got != "[102]" {
		t.Fatalf("Account 11 bindings = %s, want [102]", got)
	}
}
