package personalusage

import (
	"context"
	"encoding/json"
	"errors"
	"sync"
	"testing"

	"github.com/ai-efficiency/backend/internal/relay"
)

// poolContextProviderStub serves the two provider-wide reads the managed-pool
// directory needs, plus the per-user group list and pool metrics.
type poolContextProviderStub struct {
	relay.Provider
	mu          sync.Mutex
	userLoads   int
	accounts    []relay.Account
	users       []relay.User
	activeGroup map[int64][]int64
	pool        relay.UserUsageGroupPoolUsageState
	accountConc map[string]any
	userConc    map[string]any
}

func (s *poolContextProviderStub) ListAllowedGroupsForUser(context.Context, int64) ([]relay.Group, error) {
	return []relay.Group{{ID: 42, Name: "Group Alpha", Platform: "openai"}}, nil
}

func (s *poolContextProviderStub) ReadGroupOAuthPoolUsage(context.Context, []int64) (relay.UserUsageGroupPoolUsageState, error) {
	return s.pool, nil
}

func (s *poolContextProviderStub) ReadUserConcurrency(context.Context) (json.RawMessage, error) {
	if s.userConc == nil {
		return nil, errors.New("no user concurrency fixture")
	}
	return json.Marshal(s.userConc)
}

func (s *poolContextProviderStub) ReadAccountConcurrency(context.Context) (json.RawMessage, error) {
	if s.accountConc == nil {
		return nil, errors.New("no concurrency fixture")
	}
	return json.Marshal(s.accountConc)
}

func (s *poolContextProviderStub) ListAccountsForPlatform(_ context.Context, platform string) ([]relay.Account, error) {
	if platform != "openai" {
		return nil, nil
	}
	return s.accounts, nil
}

func (s *poolContextProviderStub) ListUsersWithActiveSubscriptions(context.Context) ([]relay.User, map[int64][]int64, error) {
	s.mu.Lock()
	s.userLoads++
	s.mu.Unlock()
	return s.users, s.activeGroup, nil
}

func (s *poolContextProviderStub) loadCount() int {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.userLoads
}

func newPoolContextStub() *poolContextProviderStub {
	return &poolContextProviderStub{
		accountConc: map[string]any{},
		accounts: []relay.Account{
			{ID: 2, Name: "second@example.com", Platform: "openai", Type: "oauth", Status: "active", PlanType: "prolite", GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 42, Priority: 2}}},
			{ID: 1, Name: "upstream@example.com", Platform: "openai", Type: "oauth", Status: "active", PlanType: "pro", GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 42, Priority: 1}}},
			// Not an OAuth account: the pool metric never counts it.
			{ID: 3, Name: "apikey@example.com", Platform: "openai", Type: "api_key", Status: "active", GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 42, Priority: 3}}},
			// Another platform group that no mapping owns.
			{ID: 4, Name: "unmanaged@example.com", Platform: "openai", Type: "oauth", Status: "active", PlanType: "pro", GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 99, Priority: 1}}},
		},
		users: []relay.User{
			{ID: 100, Email: "alice@example.com"},
			{ID: 101, Email: "bob@example.org"},
			{ID: 102, Email: "carol@example.net"},
			{ID: 103, Email: "  "},
			// A team/organization account uses the reserved invalid.account
			// domain; it must never be presented as a pool member.
			{ID: 104, Email: "team-dept-a@invalid.account"},
		},
		activeGroup: map[int64][]int64{
			100: {42},
			101: {42, 99},
			102: {99},
			103: {42},
			104: {42},
		},
		pool: relay.UserUsageGroupPoolUsageState{
			Status: "ok",
			Groups: []relay.UserUsageGroupPoolUsageGroupItem{{
				GroupID:                  "42",
				Status:                   "ok",
				AverageWeeklyUtilization: 13.8,
				ValidOAuthAccounts:       2,
				TotalActiveOAuthAccounts: 2,
			}},
		},
	}
}

func poolContextRequest(userID int) Request {
	return Request{
		UserID: userID,
		Params: relay.UserUsageDashboardParams{StartDate: "2026-07-01", EndDate: "2026-07-15", Granularity: "day"},
	}
}

type concurrentPoolReader struct {
	*poolContextProviderStub
	userStarted chan struct{}
}

func (r *concurrentPoolReader) ReadUserConcurrency(context.Context) (json.RawMessage, error) {
	close(r.userStarted)
	return json.RawMessage("{}"), nil
}

func (r *concurrentPoolReader) ReadAccountConcurrency(ctx context.Context) (json.RawMessage, error) {
	select {
	case <-r.userStarted:
		return r.poolContextProviderStub.ReadAccountConcurrency(ctx)
	case <-ctx.Done():
		return nil, ctx.Err()
	}
}

func TestGroupPoolUsageOverlapsLiveReadsAndIsolatesSharedGroups(t *testing.T) {
	service, _, userID, _ := createPersonalUsageFixture(t, true)
	stub := &concurrentPoolReader{newPoolContextStub(), make(chan struct{})}
	stub.accountConc = map[string]any{"1": map[string]any{"account_id": 1, "current_in_use": 2}}
	service.resolver.(*providerResolverStub).provider = stub
	ctx := context.Background()
	provider := service.client.RelayProvider.Query().OnlyX(ctx)
	service.client.RelayGroupMapping.Create().SetProviderID(provider.ID).
		SetDepartmentExternalID("dept-alpha").SetPlatform("openai").SetGroupIds([]int64{42}).SaveX(ctx)
	response, err := service.GroupPoolUsage(ctx, poolContextRequest(userID))
	if err != nil {
		t.Fatal(err)
	}
	if len(stub.pool.Groups[0].Accounts) > 0 {
		t.Error("request-local account details mutated the shared group snapshot")
	}
	if response.PoolUsage.Groups[0].Accounts[0].Concurrency == nil {
		t.Error("account concurrency timed out waiting for user concurrency to start")
	}
}

func TestGroupPoolUsageAttachesManagedPoolAccountsAndMembers(t *testing.T) {
	service, _, userID, _ := createPersonalUsageFixture(t, true)
	stub := newPoolContextStub()
	service.resolver.(*providerResolverStub).provider = stub

	providerRow, err := service.client.RelayProvider.Query().Only(context.Background())
	if err != nil {
		t.Fatalf("load provider: %v", err)
	}
	if _, err := service.client.RelayGroupMapping.Create().
		SetProviderID(providerRow.ID).
		SetDepartmentExternalID("dept-alpha").
		SetDepartmentName("Department Alpha").
		SetPlatform("openai").
		SetGroupIds([]int64{42}).
		Save(context.Background()); err != nil {
		t.Fatalf("create mapping: %v", err)
	}

	response, err := service.GroupPoolUsage(context.Background(), poolContextRequest(userID))
	if err != nil {
		t.Fatalf("GroupPoolUsage() error = %v", err)
	}
	if len(response.PoolUsage.Groups) != 1 {
		t.Fatalf("pool groups = %+v", response.PoolUsage.Groups)
	}
	group := response.PoolUsage.Groups[0]

	wantAccounts := []relay.UserUsageGroupPoolUsageAccount{
		{ID: 1, Name: "upstream@example.com", PlanType: "pro"},
		{ID: 2, Name: "second@example.com", PlanType: "prolite"},
	}
	if len(group.Accounts) != len(wantAccounts) {
		t.Fatalf("accounts = %+v, want %+v", group.Accounts, wantAccounts)
	}
	for index, want := range wantAccounts {
		if group.Accounts[index] != want {
			t.Fatalf("account %d = %+v, want %+v", index, group.Accounts[index], want)
		}
	}

	wantMembers := []string{"alice@example.com", "bob@example.org"}
	if len(group.Members) != len(wantMembers) {
		t.Fatalf("members = %+v, want %+v", group.Members, wantMembers)
	}
	for index, want := range wantMembers {
		if group.Members[index] != want {
			t.Fatalf("member %d = %q, want %q", index, group.Members[index], want)
		}
	}
}

func TestGroupPoolUsageKeepsGroupOpsBesideAccounts(t *testing.T) {
	service, _, userID, _ := createPersonalUsageFixture(t, true)
	stub := newPoolContextStub()
	score := 63
	stub.pool.Groups[0].GroupOps = &relay.GroupOpsSummary{GroupID: 42, HealthScore: &score}
	service.resolver.(*providerResolverStub).provider = stub

	providerRow, err := service.client.RelayProvider.Query().Only(context.Background())
	if err != nil {
		t.Fatalf("load provider: %v", err)
	}
	if _, err := service.client.RelayGroupMapping.Create().
		SetProviderID(providerRow.ID).
		SetDepartmentExternalID("dept-alpha").
		SetDepartmentName("Department Alpha").
		SetPlatform("openai").
		SetGroupIds([]int64{42}).
		Save(context.Background()); err != nil {
		t.Fatalf("create mapping: %v", err)
	}

	response, err := service.GroupPoolUsage(context.Background(), poolContextRequest(userID))
	if err != nil {
		t.Fatalf("GroupPoolUsage() error = %v", err)
	}
	group := response.PoolUsage.Groups[0]
	if group.GroupOps == nil || group.GroupOps.HealthScore == nil || *group.GroupOps.HealthScore != 63 {
		t.Fatalf("group ops = %+v, want health_score 63", group.GroupOps)
	}
	if len(group.Accounts) != 2 {
		t.Fatalf("accounts = %+v", group.Accounts)
	}
}

func TestGroupPoolUsageAttachesLiveAccountConcurrency(t *testing.T) {
	service, _, userID, _ := createPersonalUsageFixture(t, true)
	stub := newPoolContextStub()
	stub.accountConc = map[string]any{
		"1": map[string]any{
			"account_id": 1, "current_in_use": 7, "max_capacity": 20,
			"load_percentage": 35, "waiting_in_queue": 0,
		},
	}
	service.resolver.(*providerResolverStub).provider = stub

	providerRow, err := service.client.RelayProvider.Query().Only(context.Background())
	if err != nil {
		t.Fatalf("load provider: %v", err)
	}
	if _, err := service.client.RelayGroupMapping.Create().
		SetProviderID(providerRow.ID).
		SetDepartmentExternalID("dept-alpha").
		SetDepartmentName("Department Alpha").
		SetPlatform("openai").
		SetGroupIds([]int64{42}).
		Save(context.Background()); err != nil {
		t.Fatalf("create mapping: %v", err)
	}

	response, err := service.GroupPoolUsage(context.Background(), poolContextRequest(userID))
	if err != nil {
		t.Fatalf("GroupPoolUsage() error = %v", err)
	}
	group := response.PoolUsage.Groups[0]
	if len(group.Accounts) != 2 {
		t.Fatalf("accounts = %+v", group.Accounts)
	}
	first := group.Accounts[0]
	if first.ID != 1 || first.Concurrency == nil {
		t.Fatalf("account 1 concurrency = %+v", first)
	}
	if first.Concurrency.CurrentInUse == nil || *first.Concurrency.CurrentInUse != 7 {
		t.Fatalf("account 1 current_in_use = %+v", first.Concurrency)
	}
	if first.Concurrency.MaxCapacity == nil || *first.Concurrency.MaxCapacity != 20 {
		t.Fatalf("account 1 max_capacity = %+v", first.Concurrency)
	}
	idle := group.Accounts[1]
	if idle.Concurrency != nil || idle.ConcurrencyUnavailable {
		t.Fatalf("account 2 should be idle: %+v", idle)
	}

	// A subsequent failure is independent of the caller's read and must not
	// populate the account directory with a live failure or stale count.
	stub.accountConc = nil
	stub.userConc = map[string]any{"7": map[string]any{"user_id": 7, "current_in_use": 6}}
	failed, err := service.GroupPoolUsage(context.Background(), poolContextRequest(userID))
	if err != nil {
		t.Fatal(err)
	}
	for _, account := range failed.PoolUsage.Groups[0].Accounts {
		if !account.ConcurrencyUnavailable || account.Concurrency != nil {
			t.Fatalf("account should be unavailable: %+v", account)
		}
	}
	if failed.PoolUsage.UserConcurrency == nil || failed.PoolUsage.UserConcurrencyUnavailable {
		t.Fatalf("expected successful caller read: %+v", failed.PoolUsage)
	}

	stub.accountConc = map[string]any{
		"1": map[string]any{"account_id": 1, "current_in_use": 0},
		"2": nil,
	}
	stub.userConc = nil
	recovered, err := service.GroupPoolUsage(context.Background(), poolContextRequest(userID))
	if err != nil {
		t.Fatal(err)
	}
	accounts := recovered.PoolUsage.Groups[0].Accounts
	if accounts[0].ConcurrencyUnavailable || accounts[0].Concurrency == nil ||
		accounts[0].Concurrency.CurrentInUse == nil || *accounts[0].Concurrency.CurrentInUse != 0 {
		t.Fatalf("account should recover with explicit zero: %+v", accounts[0])
	}
	if !accounts[1].ConcurrencyUnavailable || !recovered.PoolUsage.UserConcurrencyUnavailable {
		t.Fatalf("expected unreadable account row and caller failure: %+v", recovered.PoolUsage)
	}
	if stub.loadCount() != 1 || first.ConcurrencyUnavailable || *first.Concurrency.CurrentInUse != 7 {
		t.Fatal("live reads must leave the cached directory and older responses untouched")
	}
}

func TestGroupPoolUsageAttachesCallerUserConcurrency(t *testing.T) {
	service, _, userID, _ := createPersonalUsageFixture(t, true)
	stub := newPoolContextStub()
	// The fixture binds the local user to Relay user 7.
	stub.userConc = map[string]any{
		"7": map[string]any{
			"user_id": 7, "current_in_use": 6, "max_capacity": 10,
			"load_percentage": 60, "waiting_in_queue": 0,
		},
	}
	service.resolver.(*providerResolverStub).provider = stub

	providerRow, err := service.client.RelayProvider.Query().Only(context.Background())
	if err != nil {
		t.Fatalf("load provider: %v", err)
	}
	if _, err := service.client.RelayGroupMapping.Create().
		SetProviderID(providerRow.ID).
		SetDepartmentExternalID("dept-alpha").
		SetDepartmentName("Department Alpha").
		SetPlatform("openai").
		SetGroupIds([]int64{42}).
		Save(context.Background()); err != nil {
		t.Fatalf("create mapping: %v", err)
	}

	response, err := service.GroupPoolUsage(context.Background(), poolContextRequest(userID))
	if err != nil {
		t.Fatalf("GroupPoolUsage() error = %v", err)
	}
	user := response.PoolUsage.UserConcurrency
	if user == nil {
		t.Fatalf("user concurrency = nil, want the caller row")
	}
	if user.CurrentInUse == nil || *user.CurrentInUse != 6 {
		t.Fatalf("user current_in_use = %+v", user)
	}
	if user.MaxCapacity == nil || *user.MaxCapacity != 10 {
		t.Fatalf("user max_capacity = %+v", user)
	}
	if response.PoolUsage.UserConcurrencyUnavailable {
		t.Fatal("user concurrency reported unavailable despite a successful read")
	}
}

func TestGroupPoolUsageSkipsTheDirectoryForUnmanagedGroups(t *testing.T) {
	service, _, userID, _ := createPersonalUsageFixture(t, true)
	stub := newPoolContextStub()
	// The mapped group is 43; the pool row reports 42, which no mapping owns.
	stub.pool.Groups[0].GroupID = "44"
	service.resolver.(*providerResolverStub).provider = stub

	providerRow, err := service.client.RelayProvider.Query().Only(context.Background())
	if err != nil {
		t.Fatalf("load provider: %v", err)
	}
	if _, err := service.client.RelayGroupMapping.Create().
		SetProviderID(providerRow.ID).
		SetDepartmentExternalID("dept-alpha").
		SetPlatform("openai").
		SetGroupIds([]int64{43}).
		Save(context.Background()); err != nil {
		t.Fatalf("create mapping: %v", err)
	}

	response, err := service.GroupPoolUsage(context.Background(), poolContextRequest(userID))
	if err != nil {
		t.Fatalf("GroupPoolUsage() error = %v", err)
	}
	group := response.PoolUsage.Groups[0]
	if len(group.Accounts) != 0 || len(group.Members) != 0 {
		t.Fatalf("unmanaged group leaked pool context: %+v", group)
	}
	if got := stub.loadCount(); got != 0 {
		t.Fatalf("provider user loads = %d, want 0 for an unmanaged pool", got)
	}
}

func TestGroupPoolUsageCachesTheDirectoryWithinItsTTL(t *testing.T) {
	service, _, userID, _ := createPersonalUsageFixture(t, true)
	stub := newPoolContextStub()
	service.resolver.(*providerResolverStub).provider = stub

	providerRow, err := service.client.RelayProvider.Query().Only(context.Background())
	if err != nil {
		t.Fatalf("load provider: %v", err)
	}
	if _, err := service.client.RelayGroupMapping.Create().
		SetProviderID(providerRow.ID).
		SetDepartmentExternalID("dept-alpha").
		SetPlatform("openai").
		SetGroupIds([]int64{42}).
		Save(context.Background()); err != nil {
		t.Fatalf("create mapping: %v", err)
	}

	for attempt := 0; attempt < 2; attempt++ {
		if _, err := service.GroupPoolUsage(context.Background(), poolContextRequest(userID)); err != nil {
			t.Fatalf("GroupPoolUsage() attempt %d error = %v", attempt, err)
		}
	}
	if got := stub.loadCount(); got != 1 {
		t.Fatalf("provider user loads = %d, want 1", got)
	}
}
