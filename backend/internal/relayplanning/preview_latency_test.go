package relayplanning

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"reflect"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/testdb"
)

type previewLatencyProvider struct {
	*planningFactsTestProvider
	mu            sync.Mutex
	reads         map[string]int
	delay         time.Duration
	waitForKey    <-chan struct{}
	keyStarted    chan struct{}
	batchTimedOut bool
	batchErr      error
	keyGroup      int64
	keyErr        error
}

func (p *previewLatencyProvider) recordRead(ctx context.Context, kind string, duration time.Duration) error {
	p.mu.Lock()
	p.reads[kind]++
	p.mu.Unlock()
	timer := time.NewTimer(duration)
	defer timer.Stop()
	select {
	case <-ctx.Done():
		return ctx.Err()
	case <-timer.C:
		return nil
	}
}

func (p *previewLatencyProvider) GetBatchUserUsageStats(ctx context.Context, users []int64, _ relay.TeamUsageSummaryParams) (map[int64]relay.TeamUserUsageStats, error) {
	if err := p.recordRead(ctx, "batch", 12*p.delay); err != nil {
		return nil, err
	}
	if p.waitForKey != nil {
		select {
		case <-p.waitForKey:
		case <-time.After(300 * time.Millisecond):
			p.batchTimedOut = true
		case <-ctx.Done():
			return nil, ctx.Err()
		}
	}
	if p.batchErr != nil {
		return nil, p.batchErr
	}
	out := make(map[int64]relay.TeamUserUsageStats)
	for _, id := range users {
		out[id] = relay.TeamUserUsageStats{UserID: id, RangeTotalTokens: int64Pointer(id)}
	}
	return out, nil
}

func (p *previewLatencyProvider) GetUsageTrendForUsers(ctx context.Context, _ []int64, _ relay.TeamMemberTrendParams) (map[int64][]relay.UsageTrendPoint, error) {
	if err := p.recordRead(ctx, "global trend", 15*p.delay); err != nil {
		return nil, err
	}
	return nil, errors.New("synthetic advisory timeout")
}

func (p *previewLatencyProvider) GetUserGroupUsage(ctx context.Context, id int64, _ relay.TeamUsageSummaryParams) ([]relay.GroupUsageStat, error) {
	if err := p.recordRead(ctx, "group usage", p.delay); err != nil {
		return nil, err
	}
	return []relay.GroupUsageStat{{GroupID: 101, ActualCost: float64(id - 1000), TotalTokens: id}}, nil
}

func (p *previewLatencyProvider) GetUserUsageTrend(ctx context.Context, _ int64, _ relay.TeamMemberTrendParams) ([]relay.UsageTrendPoint, error) {
	if err := p.recordRead(ctx, "hourly trend", 2*p.delay); err != nil {
		return nil, err
	}
	return []relay.UsageTrendPoint{{Date: "2026-12-20 02:00", Requests: 120}}, nil
}

func (p *previewLatencyProvider) ListUserAPIKeys(ctx context.Context, id int64) ([]relay.APIKey, error) {
	if p.keyStarted != nil {
		select {
		case p.keyStarted <- struct{}{}:
		default:
		}
	}
	if err := p.recordRead(ctx, "API keys", p.delay); err != nil {
		return nil, err
	}
	if p.keyErr != nil {
		return nil, p.keyErr
	}
	groupID := p.keyGroup
	if groupID == 0 {
		groupID = 101
	}
	return []relay.APIKey{{ID: id + 1000, UserID: id, GroupID: groupID, Status: "active"}}, nil
}

func TestReplanPreviewOverlapsGlobalRankingWithCandidateReads(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	department := "dept-alpha"
	createRelayPlanningDirectorySnapshot(t, ctx, client, department)
	providerRow := client.RelayProvider.Create().SetName("preview-latency").SetDisplayName("Preview Latency").SetBaseURL("https://relay.example.com").SetAdminAPIKey("test-admin-key").SaveX(ctx)
	provider := &previewLatencyProvider{planningFactsTestProvider: &planningFactsTestProvider{}, reads: map[string]int{}}
	provider.setGroups([]relay.Group{
		{ID: 10, Name: "Template", Platform: "openai"},
		{ID: 101, Name: "Group Alpha", Platform: "openai"},
		{ID: 102, Name: "Group Beta", Platform: "openai"},
	}, nil)
	provider.setAccounts("openai", []relay.Account{
		{ID: 71, Name: "Account Alpha", Platform: "openai", GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 101, Priority: 1}}},
		{ID: 72, Name: "Account Beta", Platform: "openai", GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 102, Priority: 1}}},
	}, nil)
	var relationships []relay.UserRelationship
	var managedIDs []int
	memberAssignments := map[string]int64{}
	for i := 1; i <= 15; i++ {
		username := fmt.Sprintf("user-%02d", i)
		email := username + "@example.com"
		relayID := 1000 + i
		u := client.User.Create().SetUsername(username).SetEmail(email).SetAuthSource("ldap").SetRelayUserID(relayID).SaveX(ctx)
		managedIDs = append(managedIDs, u.ID)
		memberAssignments[fmt.Sprint(u.ID)] = 101
		relationships = append(relationships, relay.UserRelationship{
			User:          relay.User{ID: int64(relayID), Username: username, Email: email},
			Subscriptions: []relay.UserSubscription{{UserID: int64(relayID), GroupID: 101, Status: "active"}},
		})
	}
	provider.setRelationships(relationships, nil)
	mapping := client.RelayGroupMapping.Create().SetProviderID(providerRow.ID).SetDepartmentExternalID(department).SetDepartmentName("Department Alpha").
		SetPlatform("openai").SetTemplateGroupID(10).SetGroupIds([]int64{101, 102}).SetMemberAssignments(memberAssignments).
		SetAccountManagementInitialized(true).SetDesiredAccounts(map[string][]map[string]int64{
		"101": {{"account_id": 71, "priority": 1}}, "102": {{"account_id": 72, "priority": 1}},
	}).SetWeeklyCostTarget(2500).SaveX(ctx)
	store := newPlanningFactsStore()
	cache, err := NewCache(store, CacheOptions{Namespace: "preview-latency"})
	if err != nil {
		t.Fatal(err)
	}
	svc := NewService(client, planningFactsTestResolver(func(context.Context, int) (relay.Provider, error) {
		return provider, nil
	}), nil).WithCache(cache)
	svc.now = func() time.Time { return time.Date(2026, 12, 21, 12, 0, 0, 0, time.UTC) }

	review := func(assignments []Assignment) (*Plan, error) {
		return svc.Replan(ctx, mapping.ID, managedIDs, assignments, nil, nil, nil, nil)
	}
	zero := []Assignment{
		{Index: 0, TargetGroupID: 101, UserIDs: managedIDs, DesiredAccounts: []AccountIntent{{AccountID: 71, Priority: 1}}},
		{Index: 1, TargetGroupID: 102, DesiredAccounts: []AccountIntent{{AccountID: 72, Priority: 1}}},
	}
	cold, err := review(zero)
	if err != nil {
		t.Fatalf("cold Replan: %v", err)
	}
	gate := make(chan struct{}, 1)
	provider.waitForKey, provider.keyStarted = gate, gate
	warm, err := review(zero)
	if err != nil {
		t.Fatalf("warm Replan: %v", err)
	}
	if provider.batchTimedOut {
		t.Error("candidate API key reads could not start while the advisory batch was in flight")
	}
	provider.waitForKey, provider.keyStarted = nil, nil
	cold.GeneratedAt, warm.GeneratedAt = time.Time{}, time.Time{}
	if !reflect.DeepEqual(cold, warm) {
		t.Fatal("cold and warm requests returned different plans")
	}
	if counts := provider.readCounts(); counts.groups != 1 || counts.relationships != 1 || counts.accounts["openai"] != 1 {
		t.Fatalf("cold then warm provider facts = %+v, want one read each", counts)
	}
	if cold.RelationshipFingerprint == "" || len(cold.Candidates) != 15 || cold.Candidates[0].GlobalTokenRank != 1 {
		t.Fatalf("missing relationship fingerprint or advisory rank: candidates=%d", len(cold.Candidates))
	}
	if cold.Assignments[0].TotalCost != 120 || cold.Assignments[0].PeakRpmSum != 30 {
		t.Fatalf("usage totals = %v cost, %v peak RPM", cold.Assignments[0].TotalCost, cold.Assignments[0].PeakRpmSum)
	}

	rename := append([]Assignment(nil), zero...)
	rename[0].TargetGroupName, rename[0].RenameSelected = "Group Renamed", true
	add := append(append([]Assignment(nil), zero...), Assignment{Index: 2, DesiredAccounts: []AccountIntent{{AccountID: 72, Priority: 1}}})
	memberAccount := append([]Assignment(nil), zero...)
	memberAccount[0].UserIDs = managedIDs[:len(managedIDs)-1]
	memberAccount[1].UserIDs = managedIDs[len(managedIDs)-1:]
	memberAccount[1].DesiredAccounts = []AccountIntent{{AccountID: 71, Priority: 1}}
	for _, scenario := range []struct {
		name        string
		assignments []Assignment
	}{
		{"zero", zero}, {"rename", rename}, {"new", add}, {"member-and-account", memberAccount}, {"undo", zero},
	} {
		t.Run(scenario.name, func(t *testing.T) {
			provider.delay = 15 * time.Millisecond
			var samples []int64
			var plan *Plan
			for attempt := 0; attempt < 3; attempt++ {
				start := time.Now()
				var err error
				plan, err = review(scenario.assignments)
				if err != nil {
					t.Fatal(err)
				}
				samples = append(samples, time.Since(start).Milliseconds())
			}
			provider.delay = 0
			plan.GeneratedAt = time.Time{}
			if scenario.name == "undo" && !reflect.DeepEqual(cold, plan) {
				t.Fatal("undo changed the zero-change plan")
			}
			wire, err := json.Marshal(plan)
			if err != nil {
				t.Fatal(err)
			}
			t.Logf("samples_ms=%v plan=%s", samples, wire)
		})
	}

	beforeConfirm := provider.readCounts()
	provider.keyGroup = 102
	_, err = svc.ExecuteReplan(ctx, mapping.ID, ExecuteRequest{
		PreviewRequest:                  PreviewRequest{Assignments: zero, SelectedUserIDs: managedIDs},
		ExpectedRelationshipFingerprint: warm.RelationshipFingerprint,
		OperationKey:                    "preview-latency-stale",
	})
	var stale *StalePlanError
	if !errors.As(err, &stale) || !reflect.DeepEqual(stale.Differences, []string{"API Key relationships changed"}) {
		t.Fatalf("changed live key relationship should invalidate preview before writes: %v", err)
	}
	afterConfirm := provider.readCounts()
	if afterConfirm.groups <= beforeConfirm.groups || afterConfirm.relationships <= beforeConfirm.relationships || afterConfirm.accounts["openai"] <= beforeConfirm.accounts["openai"] {
		t.Fatalf("confirmation did not refresh Group, membership and Account facts: before=%+v after=%+v", beforeConfirm, afterConfirm)
	}
	provider.keyGroup = 0

	provider.batchErr = errors.New("synthetic advisory batch failure")
	if plan, err := review(zero); plan != nil || err == nil || !strings.Contains(err.Error(), "load 30-day usage") {
		t.Fatalf("batch failure = (%v, %v), want existing usage error", plan != nil, err)
	}
	provider.batchErr = nil
	provider.keyErr = errors.New("synthetic key failure")
	if plan, err := review(zero); plan != nil || err == nil || !strings.Contains(err.Error(), "fingerprint relay relationships") {
		t.Fatalf("API key failure = (%v, %v), want fail-closed fingerprint error", plan != nil, err)
	}
}
