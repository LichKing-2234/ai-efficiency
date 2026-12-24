package relayplanning

import (
	"context"
	"fmt"
	"reflect"
	"strings"
	"testing"

	"github.com/ai-efficiency/backend/internal/relay"
)

// driftedRelayAccounts reproduces the production shape: Group 101 holds Account
// 71 in the saved desired pool, while Relay binds two more Accounts to it. The
// extra Accounts carry priority 2 and are also bound to Group 102, and one of
// them is unschedulable.
func driftedRelayAccounts() []relay.Account {
	return []relay.Account{
		{ID: 71, Name: "Account Alpha", Platform: "openai", Schedulable: true, GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 101, Priority: 1}}},
		{ID: 72, Name: "Account Beta", Platform: "openai", Schedulable: true, GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 102, Priority: 1}}},
		{ID: 91, Name: "Account Gamma", Platform: "openai", Schedulable: false, GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 101, Priority: 2}, {GroupID: 102, Priority: 2}}},
		{ID: 92, Name: "Account Delta", Platform: "openai", Schedulable: true, GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 102, Priority: 2}, {GroupID: 101, Priority: 2}}},
	}
}

func accountIDs(accounts []TargetAccount) []int64 {
	ids := make([]int64, 0, len(accounts))
	for _, account := range accounts {
		ids = append(ids, account.ID)
	}
	return ids
}

func intentIDs(intents []AccountIntent) []int64 {
	ids := make([]int64, 0, len(intents))
	for _, intent := range intents {
		ids = append(ids, intent.AccountID)
	}
	return ids
}

func TestReplanOpensInitializedMappingWithRelayBoundAccounts(t *testing.T) {
	ctx := context.Background()
	svc, provider, mappingID, _, _ := newPreviewLatencyFixture(t)
	provider.setAccounts("openai", driftedRelayAccounts(), nil)

	plan, err := svc.PreviewReplan(ctx, mappingID, ReplanPreviewRequest{})
	if err != nil {
		t.Fatalf("PreviewReplan() error = %v", err)
	}
	if got, want := accountIDs(plan.Assignments[0].Accounts), []int64{71, 91, 92}; !reflect.DeepEqual(got, want) {
		t.Fatalf("Group 101 plan accounts = %v, want the Relay-bound %v in Relay priority order", got, want)
	}
	if got, want := intentIDs(plan.Assignments[0].DesiredAccounts), []int64{71, 91, 92}; !reflect.DeepEqual(got, want) {
		t.Fatalf("Group 101 desired accounts = %v, want %v", got, want)
	}
	for _, intent := range plan.Assignments[0].DesiredAccounts {
		if intent.Priority != accountPriority {
			t.Fatalf("desired account %d priority = %d, want the reviewed priority %d", intent.AccountID, intent.Priority, accountPriority)
		}
	}
	if got, want := accountIDs(plan.Assignments[1].Accounts), []int64{72, 91, 92}; !reflect.DeepEqual(got, want) {
		t.Fatalf("Group 102 plan accounts = %v, want %v", got, want)
	}
	for _, target := range plan.TargetSummaries {
		if len(target.Accounts) != 0 {
			t.Fatalf("opening the plan proposes Account changes %+v for target %d", target.Accounts, target.TargetGroupID)
		}
	}
	if !plan.AccountsReviewed {
		t.Fatal("an initialized mapping keeps reviewing its Accounts")
	}
}

func TestReplanReviewsOnlyTheAccountsTheUserEdited(t *testing.T) {
	ctx := context.Background()
	svc, provider, mappingID, _, _ := newPreviewLatencyFixture(t)
	provider.setAccounts("openai", driftedRelayAccounts(), nil)
	opened, err := svc.PreviewReplan(ctx, mappingID, ReplanPreviewRequest{})
	if err != nil {
		t.Fatalf("open PreviewReplan() error = %v", err)
	}

	edited := append([]Assignment(nil), opened.Assignments...)
	edited[0].DesiredAccounts = []AccountIntent{{AccountID: 71, Priority: accountPriority}, {AccountID: 92, Priority: accountPriority}}
	plan, err := svc.PreviewReplan(ctx, mappingID, ReplanPreviewRequest{Assignments: edited})
	if err != nil {
		t.Fatalf("edited PreviewReplan() error = %v", err)
	}
	if got := plan.TargetSummaries[0].Accounts; !reflect.DeepEqual(got, []AccountChange{{AccountID: 91, Action: "remove", OldPriority: 2}}) {
		t.Fatalf("Group 101 account changes = %+v, want only the removed Account 91", got)
	}
	if len(plan.TargetSummaries[1].Accounts) != 0 {
		t.Fatalf("Group 102 account changes = %+v, want none", plan.TargetSummaries[1].Accounts)
	}
	steps := buildDurableStepPlans(plan)
	var accountSteps []string
	for _, step := range steps {
		if step.RelationshipType == "account_group" {
			accountSteps = append(accountSteps, step.Key)
		}
	}
	if !reflect.DeepEqual(accountSteps, []string{"target:0:account:91:remove"}) {
		t.Fatalf("durable Account steps = %v, want only the removed Account", accountSteps)
	}
}

func TestGetMappingDoesNotReportAccountDriftForRelayBindings(t *testing.T) {
	ctx := context.Background()
	svc, provider, mappingID, _, _ := newPreviewLatencyFixture(t)
	provider.setAccounts("openai", driftedRelayAccounts(), nil)

	mapping, err := svc.GetMapping(ctx, mappingID)
	if err != nil {
		t.Fatalf("GetMapping() error = %v", err)
	}
	for _, warning := range mapping.Warnings {
		if strings.Contains(warning, "drifted") {
			t.Fatalf("GetMapping() reports Account drift %q", warning)
		}
	}
	if got, want := intentIDs(mapping.DesiredAccounts["101"]), []int64{71, 91, 92}; !reflect.DeepEqual(got, want) {
		t.Fatalf("mapping desired accounts for Group 101 = %v, want the Relay-bound %v", got, want)
	}
	if got, want := intentIDs(mapping.AccountPools[0].Desired), []int64{71, 91, 92}; !reflect.DeepEqual(got, want) {
		t.Fatalf("account pool desired for Group 101 = %v, want %v", got, want)
	}
	summaries, err := svc.ListMappings(ctx, mapping.ProviderID)
	if err != nil {
		t.Fatalf("ListMappings() error = %v", err)
	}
	for _, listed := range summaries {
		for _, difference := range listed.AlignmentDifferences {
			if strings.Contains(difference, "account relationships drifted") {
				t.Fatalf("ListMappings() reports Account drift %q", difference)
			}
		}
	}
}

func TestReplanListsRelayBoundAccountsInRelayPriorityOrder(t *testing.T) {
	ctx := context.Background()
	svc, provider, mappingID, _, _ := newPreviewLatencyFixture(t)
	provider.setAccounts("openai", []relay.Account{
		{ID: 5, Name: "Account Epsilon", Platform: "openai", GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 101, Priority: 30}}},
		{ID: 9, Name: "Account Zeta", Platform: "openai", GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 101, Priority: 10}}},
		{ID: 7, Name: "Account Eta", Platform: "openai", Schedulable: false, GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 101, Priority: 20}}},
		{ID: 72, Name: "Account Beta", Platform: "openai", GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 102, Priority: 1}}},
	}, nil)

	opened, err := svc.PreviewReplan(ctx, mappingID, ReplanPreviewRequest{})
	if err != nil {
		t.Fatalf("PreviewReplan() error = %v", err)
	}
	if got, want := accountIDs(opened.Assignments[0].Accounts), []int64{9, 7, 5}; !reflect.DeepEqual(got, want) {
		t.Fatalf("plan accounts = %v, want %v in Relay priority order including the unschedulable Account", got, want)
	}

	// A review echoes the desired pool in ID order and adds an Account that Relay
	// does not bind yet: the bound Accounts keep Relay's order and the new one
	// follows them.
	edited := append([]Assignment(nil), opened.Assignments...)
	edited[0].DesiredAccounts = []AccountIntent{{AccountID: 5, Priority: 1}, {AccountID: 7, Priority: 1}, {AccountID: 9, Priority: 1}, {AccountID: 72, Priority: 1}}
	reviewed, err := svc.PreviewReplan(ctx, mappingID, ReplanPreviewRequest{Assignments: edited})
	if err != nil {
		t.Fatalf("edited PreviewReplan() error = %v", err)
	}
	if got, want := accountIDs(reviewed.Assignments[0].Accounts), []int64{9, 7, 5, 72}; !reflect.DeepEqual(got, want) {
		t.Fatalf("reviewed accounts = %v, want %v", got, want)
	}
	if got := reviewed.TargetSummaries[0].Accounts; !reflect.DeepEqual(got, []AccountChange{{AccountID: 72, Action: "add", NewPriority: accountPriority}}) {
		t.Fatalf("reviewed account changes = %+v, want only the added Account 72", got)
	}
}

// writeRecordingProvider records every Account relationship write and applies it
// to an in-memory Relay.
type writeRecordingProvider struct {
	relay.Provider
	accounts []relay.Account
	writes   []string
}

func (p *writeRecordingProvider) ListAccountsForPlatform(context.Context, string) ([]relay.Account, error) {
	return append([]relay.Account(nil), p.accounts...), nil
}

func (p *writeRecordingProvider) SetAccountGroupRelationship(_ context.Context, accountID, groupID int64, _ []relay.AccountGroupRelationship, desired *int) error {
	if desired == nil {
		p.writes = append(p.writes, fmt.Sprintf("remove account %d group %d", accountID, groupID))
	} else {
		p.writes = append(p.writes, fmt.Sprintf("bind account %d group %d priority %d", accountID, groupID, *desired))
	}
	return nil
}

func TestConfirmWritesOnlyTheAccountsTheUserChanged(t *testing.T) {
	provider := &writeRecordingProvider{accounts: driftedRelayAccounts()}
	mapping := Mapping{
		Platform: "openai", GroupIDs: []int64{101, 102}, AccountManagementInitialized: true,
		// The reviewed pool is what the opened plan carried: Relay's own bindings,
		// with one Account removed from Group 101 and a new one added to Group 102.
		DesiredAccounts: map[string][]AccountIntent{
			"101": {{AccountID: 71, Priority: 1}, {AccountID: 92, Priority: 1}},
			"102": {{AccountID: 72, Priority: 1}, {AccountID: 91, Priority: 1}, {AccountID: 92, Priority: 1}, {AccountID: 71, Priority: 1}},
		},
	}
	results, blocked := (&Service{}).applyDesiredAccountRelationships(context.Background(), provider, mapping, nil, nil)
	if len(blocked) != 0 {
		t.Fatalf("blocked targets = %v, want none", blocked)
	}
	want := []string{"remove account 91 group 101", "bind account 71 group 102 priority 1"}
	if !reflect.DeepEqual(provider.writes, want) {
		t.Fatalf("Relay writes = %v, want only %v; unchanged bindings and their priorities stay as Relay holds them", provider.writes, want)
	}
	for _, result := range results {
		if result.Status == "succeeded" {
			continue
		}
		if result.Status != "unchanged" {
			t.Fatalf("unexpected account result %+v", result)
		}
	}
}

func TestAccountPoolWarningRequiresPreviouslySavedPool(t *testing.T) {
	m := Mapping{Platform: "openai", GroupIDs: []int64{101}, AccountManagementInitialized: true}
	if pool := accountPools(m, driftedRelayAccounts())[0]; pool.SavedDesiredIgnored || len(pool.Desired) != 3 {
		t.Fatal("an absent saved pool must not be reported as superseded")
	}
	m.DesiredAccounts = map[string][]AccountIntent{"101": {}}
	if !accountPools(m, driftedRelayAccounts())[0].SavedDesiredIgnored {
		t.Fatal("an explicitly saved empty pool still differs from the actual bindings")
	}
}
