package relayplanning

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"reflect"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/teamusage"
	"github.com/ai-efficiency/backend/internal/testdb"
)

type previewLatencyProvider struct {
	beforeKey         func(context.Context, int64) error
	beforeGlobalTrend func(context.Context) error
	beforeBatch       func(context.Context, relay.TeamUsageSummaryParams) error
	beforeHourlyUsage func(relay.TeamMemberTrendParams)
	batchTokens       func(relay.TeamUsageSummaryParams, int64) int64
	beforeGroupUsage  func(context.Context, int64) error
	batchGate         <-chan struct{}
	batchStarted      chan struct{}
	batchStartedOnce  sync.Once
	groupUsage        func(relay.TeamUsageSummaryParams) []relay.GroupUsageStat
	hourlyTrend       []relay.UsageTrendPoint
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

func (p *previewLatencyProvider) GetBatchUserUsageStats(ctx context.Context, users []int64, params relay.TeamUsageSummaryParams) (map[int64]relay.TeamUserUsageStats, error) {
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
	if p.batchStarted != nil {
		p.batchStartedOnce.Do(func() { close(p.batchStarted) })
		select {
		case <-p.batchGate:
		case <-ctx.Done():
			return nil, ctx.Err()
		}
	}
	if p.batchErr != nil {
		return nil, p.batchErr
	}
	if p.beforeBatch != nil {
		if err := p.beforeBatch(ctx, params); err != nil {
			return nil, err
		}
	}
	out := make(map[int64]relay.TeamUserUsageStats)
	for _, id := range users {
		tokens := id
		if p.batchTokens != nil {
			tokens = p.batchTokens(params, id)
		}
		out[id] = relay.TeamUserUsageStats{UserID: id, RangeTotalTokens: int64Pointer(tokens)}
	}
	return out, nil
}

func (p *previewLatencyProvider) GetUsageTrendForUsers(ctx context.Context, _ []int64, _ relay.TeamMemberTrendParams) (map[int64][]relay.UsageTrendPoint, error) {
	if err := p.recordRead(ctx, "global trend", 15*p.delay); err != nil {
		return nil, err
	}
	if p.beforeGlobalTrend != nil {
		return nil, p.beforeGlobalTrend(ctx)
	}
	return nil, errors.New("synthetic advisory timeout")
}

func (p *previewLatencyProvider) GetUserGroupUsage(ctx context.Context, id int64, params relay.TeamUsageSummaryParams) ([]relay.GroupUsageStat, error) {
	if err := p.recordRead(ctx, "group usage", p.delay); err != nil {
		return nil, err
	}
	if p.beforeGroupUsage != nil {
		if err := p.beforeGroupUsage(ctx, id); err != nil {
			return nil, err
		}
	}
	if p.groupUsage != nil {
		return p.groupUsage(params), nil
	}
	return []relay.GroupUsageStat{{GroupID: 101, ActualCost: float64(id - 1000), TotalTokens: id}}, nil
}

func (p *previewLatencyProvider) GetUserUsageTrend(ctx context.Context, _ int64, params relay.TeamMemberTrendParams) ([]relay.UsageTrendPoint, error) {
	if err := p.recordRead(ctx, "hourly trend", 2*p.delay); err != nil {
		return nil, err
	}
	if p.beforeHourlyUsage != nil {
		p.beforeHourlyUsage(params)
	}
	if p.hourlyTrend != nil {
		return p.hourlyTrend, nil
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
	if p.beforeKey != nil {
		if err := p.beforeKey(ctx, id); err != nil {
			return nil, err
		}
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

func newPreviewLatencyFixture(t *testing.T) (*Service, *previewLatencyProvider, int, []int, []Assignment) {
	t.Helper()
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

	zero := []Assignment{
		{Index: 0, TargetGroupID: 101, UserIDs: managedIDs, DesiredAccounts: []AccountIntent{{AccountID: 71, Priority: 1}}},
		{Index: 1, TargetGroupID: 102, DesiredAccounts: []AccountIntent{{AccountID: 72, Priority: 1}}},
	}
	return svc, provider, mapping.ID, managedIDs, zero
}

func TestReplanPreviewOverlapsGlobalRankingWithCandidateReads(t *testing.T) {
	ctx := context.Background()
	svc, provider, mappingID, managedIDs, zero := newPreviewLatencyFixture(t)
	review := func(assignments []Assignment) (*Plan, error) {
		return svc.Replan(ctx, mappingID, managedIDs, assignments, nil, nil, nil, nil)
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
	_, err = svc.ExecuteReplan(ctx, mappingID, ExecuteRequest{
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

func TestReplanPreviewChoosesUsageWindowsAfterGlobalRead(t *testing.T) {
	for _, tc := range []struct {
		name               string
		before, after      time.Time
		startDate, endDate string
		wantRPM            int64
	}{
		{"completed hour", time.Date(2026, 12, 21, 11, 59, 59, 0, time.UTC), time.Date(2026, 12, 21, 12, 0, 1, 0, time.UTC), "2026-11-22", "2026-12-21", 10},
		{"new UTC day", time.Date(2026, 12, 21, 23, 59, 59, 0, time.UTC), time.Date(2026, 12, 22, 0, 0, 1, 0, time.UTC), "2026-11-23", "2026-12-22", 20},
	} {
		t.Run(tc.name, func(t *testing.T) {
			svc, provider, mappingID, managedIDs, zero := newPreviewLatencyFixture(t)
			ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
			defer cancel()
			var clock atomic.Int64
			clock.Store(tc.before.Unix())
			svc.now = func() time.Time { return time.Unix(clock.Load(), 0).UTC() }
			batchGate := make(chan struct{})
			provider.batchStarted = make(chan struct{})
			provider.batchGate = batchGate
			provider.keyStarted = make(chan struct{}, 1)
			windows := make(chan relay.TeamUsageSummaryParams, len(managedIDs))
			provider.groupUsage = func(params relay.TeamUsageSummaryParams) []relay.GroupUsageStat {
				windows <- params
				if params.StartDate != tc.startDate || params.EndDate != tc.endDate {
					return []relay.GroupUsageStat{{GroupID: 101, ActualCost: 1, TotalTokens: 60}}
				}
				return []relay.GroupUsageStat{{GroupID: 101, ActualCost: 10, TotalTokens: 600}}
			}
			provider.hourlyTrend = []relay.UsageTrendPoint{
				{Date: "2026-12-21 10:00", Requests: 60},
				{Date: "2026-12-21 11:00", Requests: 600},
				{Date: "2026-12-21 23:00", Requests: 1200},
				{Date: "2026-12-22 00:00", Requests: 4800},
			}
			type result struct {
				plan *Plan
				err  error
			}
			done := make(chan result, 1)
			go func() {
				plan, err := svc.Replan(ctx, mappingID, managedIDs, zero, nil, nil, nil, nil)
				done <- result{plan, err}
			}()
			select {
			case <-provider.batchStarted:
			case <-ctx.Done():
				t.Fatal("global usage did not start")
			}
			// The deployed baseline waits for global usage before starting any
			// candidate read. Let that version proceed even without a key read.
			select {
			case <-provider.keyStarted:
			case <-time.After(100 * time.Millisecond):
			}
			clock.Store(tc.after.Unix())
			close(batchGate)
			actual := <-done
			if actual.err != nil {
				t.Fatal(actual.err)
			}
			close(windows)
			if len(windows) != len(managedIDs) || len(actual.plan.Candidates) != len(managedIDs) {
				t.Fatalf("got %d Group usage requests and %d candidates for %d managed users", len(windows), len(actual.plan.Candidates), len(managedIDs))
			}
			for window := range windows {
				if window.StartDate != tc.startDate || window.EndDate != tc.endDate {
					t.Errorf("scoped range %s to %s, want %s to %s", window.StartDate, window.EndDate, tc.startDate, tc.endDate)
				}
			}
			if got := actual.plan.Assignments[0].PeakRpmSum; got != tc.wantRPM*int64(len(managedIDs)) {
				t.Errorf("PeakRpmSum=%d, want %d", got, tc.wantRPM*int64(len(managedIDs)))
			}
			for i, candidate := range actual.plan.Candidates {
				if candidate.RpmPeak == nil || *candidate.RpmPeak != tc.wantRPM || candidate.RangeCost != 10 || candidate.RangeTokens != 600 || candidate.UserID != managedIDs[i] {
					t.Errorf("candidate %d usage or equal-cost ordering changed: cost=%v tokens=%v RPM=%v", candidate.UserID, candidate.RangeCost, candidate.RangeTokens, candidate.RpmPeak)
				}
			}
		})
	}
}

type previewFallbackProvider struct {
	*planningFactsTestProvider
	keys *previewLatencyProvider
}

func (p previewFallbackProvider) ListUserAPIKeys(ctx context.Context, id int64) ([]relay.APIKey, error) {
	return p.keys.ListUserAPIKeys(ctx, id)
}

func (p previewFallbackProvider) GetUsageStats(ctx context.Context, id int64, _, _ time.Time) (*relay.UsageStats, error) {
	if err := p.keys.recordRead(ctx, "fallback usage", 0); err != nil {
		return nil, err
	}
	return &relay.UsageStats{TotalCost: float64(id - 1000), TotalTokens: id}, nil
}

type previewTrendFallbackProvider struct {
	previewFallbackProvider
}

func (p previewTrendFallbackProvider) GetBatchUserUsageStats(context.Context, []int64, relay.TeamUsageSummaryParams) (map[int64]relay.TeamUserUsageStats, error) {
	return map[int64]relay.TeamUserUsageStats{}, nil
}

func (p previewTrendFallbackProvider) GetUsageTrendForUsers(_ context.Context, ids []int64, _ relay.TeamMemberTrendParams) (map[int64][]relay.UsageTrendPoint, error) {
	out := make(map[int64][]relay.UsageTrendPoint, len(ids))
	for _, id := range ids {
		out[id] = []relay.UsageTrendPoint{{TotalTokens: int64Pointer(id), ActualCost: float64(id - 1000)}}
	}
	return out, nil
}

func TestReplanPreviewPreservesUsageWithoutGroupCapability(t *testing.T) {
	for _, trendFallback := range []bool{false, true} {
		t.Run(fmt.Sprintf("trend fallback=%t", trendFallback), func(t *testing.T) {
			ctx := context.Background()
			svc, provider, mappingID, managedIDs, zero := newPreviewLatencyFixture(t)
			legacy := previewFallbackProvider{planningFactsTestProvider: provider.planningFactsTestProvider, keys: provider}
			var resolved relay.Provider = legacy
			if trendFallback {
				resolved = previewTrendFallbackProvider{previewFallbackProvider: legacy}
			}
			svc.resolver = planningFactsTestResolver(func(context.Context, int) (relay.Provider, error) {
				return resolved, nil
			})
			plan, err := svc.Replan(ctx, mappingID, managedIDs, zero, nil, nil, nil, nil)
			if err != nil {
				t.Fatal(err)
			}
			if plan.Assignments[0].TotalCost != 120 || plan.Assignments[0].PeakRpmSum != 0 || len(plan.Candidates) != 15 {
				t.Fatalf("fallback totals or candidate count changed: %+v", plan.Assignments[0])
			}
			highest := plan.Candidates[0]
			if !highest.UsageKnown || highest.UserID != managedIDs[14] || highest.RangeCost != 15 || highest.RangeTokens != 1015 || highest.GlobalTokenRank != 1 {
				t.Fatalf("highest fallback candidate: %+v", highest)
			}
			want := 15
			if trendFallback {
				want = 0
			}
			if got := provider.reads["fallback usage"]; got != want {
				t.Fatalf("per-user fallback calls=%d, want %d", got, want)
			}
		})
	}
}

func TestReplanPreviewCancelsWithoutStartingCandidateUsage(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	svc, provider, mappingID, managedIDs, zero := newPreviewLatencyFixture(t)
	provider.batchStarted = make(chan struct{})
	provider.batchGate = make(chan struct{})
	type result struct {
		plan *Plan
		err  error
	}
	done := make(chan result, 1)
	go func() {
		plan, err := svc.Replan(ctx, mappingID, managedIDs, zero, nil, nil, nil, nil)
		done <- result{plan, err}
	}()
	select {
	case <-provider.batchStarted:
	case <-time.After(2 * time.Second):
		t.Fatal("global usage did not start")
	}
	cancel()
	select {
	case actual := <-done:
		if actual.plan != nil || !errors.Is(actual.err, context.Canceled) {
			t.Fatalf("canceled Replan = (plan=%v, err=%v)", actual.plan != nil, actual.err)
		}
	case <-time.After(2 * time.Second):
		t.Fatal("Replan did not finish after cancellation")
	}
	provider.mu.Lock()
	defer provider.mu.Unlock()
	if provider.reads["group usage"] != 0 || provider.reads["hourly trend"] != 0 {
		t.Fatalf("candidate advisory reads started after cancellation: %v", provider.reads)
	}
}

func TestReplanPreviewOverlapsIndependentCandidatesOnFullPrewarmHit(t *testing.T) {
	svc, provider, mappingID, managedIDs, zero := newPreviewLatencyFixture(t)
	ctx, cancel := context.WithTimeout(context.Background(), 4*time.Second)
	defer cancel()
	stats := make(map[int64]relay.TeamUserUsageStats)
	for i := range managedIDs {
		id := 1001 + int64(i)
		stats[id] = relay.TeamUserUsageStats{UserID: id, RangeTotalTokens: int64Pointer(id)}
	}
	reader := &prewarmStatsReaderStub{outcome: teamusage.PrewarmReadFullHit, stats: stats}
	svc.prewarmReader = reader
	review := func() *Plan {
		t.Helper()
		plan, err := svc.Replan(ctx, mappingID, managedIDs, zero, nil, nil, nil, nil)
		if err != nil {
			t.Fatal(err)
		}
		plan.GeneratedAt = time.Time{}
		return plan
	}

	baseline := review()
	for attempt := 0; attempt < 3; attempt++ {
		keyStarted := make(chan struct{})
		var keyFinished atomic.Bool
		var usageOverlapped atomic.Bool
		provider.beforeKey = func(ctx context.Context, id int64) error {
			if id != 1001 {
				return nil
			}
			close(keyStarted)
			defer keyFinished.Store(true)
			return provider.recordRead(ctx, "slow key", 125*time.Millisecond)
		}
		provider.beforeGroupUsage = func(ctx context.Context, id int64) error {
			if id != 1002 {
				return nil
			}
			select {
			case <-keyStarted:
			case <-ctx.Done():
				return ctx.Err()
			}
			usageOverlapped.Store(!keyFinished.Load())
			return provider.recordRead(ctx, "slow group usage", 125*time.Millisecond)
		}
		start := time.Now()
		result := review()
		elapsed := time.Since(start)
		if !usageOverlapped.Load() {
			t.Errorf("candidate B's usage was blocked by candidate A's relationship read (sample %d)", attempt+1)
		}
		if !reflect.DeepEqual(baseline, result) {
			t.Fatalf("skewed warm-cache Replan changed the response")
		}
		wire, err := json.Marshal(result)
		if err != nil {
			t.Fatal(err)
		}
		t.Logf("warm_skew_ms=%d plan=%s", elapsed.Milliseconds(), wire)
	}
	if reader.calls != 4 || provider.reads["batch"] != 0 || provider.reads["global trend"] != 0 {
		t.Fatalf("expected only full prewarm hits (reader calls=%d, Relay reads=%v)", reader.calls, provider.reads)
	}
}

func TestReplanPreviewStopsUsageAfterLateCancellation(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	svc, provider, mappingID, managedIDs, zero := newPreviewLatencyFixture(t)
	groupStarted := make(chan struct{}, 1)
	provider.beforeGroupUsage = func(ctx context.Context, _ int64) error {
		select {
		case groupStarted <- struct{}{}:
		default:
		}
		<-ctx.Done()
		return ctx.Err()
	}
	type result struct {
		plan *Plan
		err  error
	}
	done := make(chan result, 1)
	go func() {
		plan, err := svc.Replan(ctx, mappingID, managedIDs, zero, nil, nil, nil, nil)
		done <- result{plan, err}
	}()
	select {
	case <-groupStarted:
	case <-time.After(2 * time.Second):
		t.Fatal("scoped usage did not start")
	}
	cancel()
	select {
	case actual := <-done:
		if actual.plan != nil || !errors.Is(actual.err, context.Canceled) {
			t.Errorf("late canceled Replan = (plan=%v, err=%v)", actual.plan != nil, actual.err)
		}
	case <-time.After(2 * time.Second):
		t.Fatal("Replan did not finish after late cancellation")
	}
	provider.mu.Lock()
	defer provider.mu.Unlock()
	if got := provider.reads["hourly trend"]; got != 0 {
		t.Errorf("%d hourly usage reads started after scoped usage was canceled", got)
	}
}

func TestExecuteReplanReadsKeysAfterGlobalUsage(t *testing.T) {
	ctx := context.Background()
	svc, provider, mappingID, managedIDs, zero := newPreviewLatencyFixture(t)
	plan, err := svc.Replan(ctx, mappingID, managedIDs, zero, nil, nil, nil, nil)
	if err != nil {
		t.Fatal(err)
	}
	batchGate := make(chan struct{})
	provider.batchStarted = make(chan struct{})
	provider.batchGate = batchGate
	provider.keyStarted = make(chan struct{}, 1)
	provider.keyGroup = 102
	done := make(chan error, 1)
	go func() {
		_, err := svc.ExecuteReplan(ctx, mappingID, ExecuteRequest{
			PreviewRequest:                  PreviewRequest{Assignments: zero, SelectedUserIDs: managedIDs},
			ExpectedRelationshipFingerprint: plan.RelationshipFingerprint,
			OperationKey:                    "live-key-after-global",
		})
		done <- err
	}()
	select {
	case <-provider.batchStarted:
	case <-time.After(2 * time.Second):
		close(batchGate)
		t.Fatal("execution did not start its global read")
	}
	select {
	case <-provider.keyStarted:
		t.Error("execution sampled live API keys before finishing global usage")
	case <-time.After(100 * time.Millisecond):
	}
	close(batchGate)
	var stale *StalePlanError
	if err := <-done; !errors.As(err, &stale) || !reflect.DeepEqual(stale.Differences, []string{"API Key relationships changed"}) {
		t.Fatalf("execution should reject changed API key before writing: %v", err)
	}
}

func TestReplanReadsScopedUsageDuringSlowGlobalTrend(t *testing.T) {
	svc, provider, mappingID, users, assignments := newPreviewLatencyFixture(t)
	for _, cacheState := range []string{"cold", "warm"} {
		t.Run(cacheState, func(t *testing.T) {
			ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
			defer cancel()
			allScopedStarted := make(chan struct{})
			var started atomic.Int32
			provider.beforeGroupUsage = func(context.Context, int64) error {
				if started.Add(1) == int32(len(users)) {
					close(allScopedStarted)
				}
				return nil
			}
			var timedOutDespiteReadyBatch atomic.Bool
			provider.beforeGlobalTrend = func(ctx context.Context) error {
				select {
				case <-allScopedStarted:
				case <-time.After(250 * time.Millisecond):
					timedOutDespiteReadyBatch.Store(true)
				case <-ctx.Done():
					return ctx.Err()
				}
				return context.DeadlineExceeded
			}
			plan, err := svc.Replan(ctx, mappingID, users, assignments, nil, nil, nil, nil)
			if err != nil {
				t.Fatal(err)
			}
			if timedOutDespiteReadyBatch.Load() {
				t.Error("scoped usage for all 15 candidates did not start while the slow global trend ran")
			}
			if len(plan.Candidates) != 15 || plan.Candidates[0].GlobalTokenRank != 1 ||
				plan.Assignments[0].TotalCost != 120 || plan.Assignments[0].PeakRpmSum != 30 ||
				plan.RelationshipFingerprint == "" {
				t.Fatal("trend timeout should preserve batch rank, scoped capacity, and relationship fingerprint")
			}
		})
	}
}

func TestReplanRefreshesOnlyChangedUsageWindowsAfterSlowTrend(t *testing.T) {
	for _, tc := range []struct {
		name        string
		before      time.Time
		after       time.Time
		wantBatches int
		wantGroup   int
		wantRPM     int64
		wantRank    int
	}{
		{"hour", time.Date(2026, 12, 21, 11, 59, 59, 0, time.UTC), time.Date(2026, 12, 21, 12, 0, 1, 0, time.UTC), 1, 15, 10, 15},
		{"UTC day", time.Date(2026, 12, 21, 23, 59, 59, 0, time.UTC), time.Date(2026, 12, 22, 0, 0, 1, 0, time.UTC), 2, 30, 20, 1},
	} {
		t.Run(tc.name, func(t *testing.T) {
			svc, provider, mappingID, users, assignments := newPreviewLatencyFixture(t)
			ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
			defer cancel()
			var clock atomic.Int64
			clock.Store(tc.before.Unix())
			svc.now = func() time.Time { return time.Unix(clock.Load(), 0) }
			allEarlyHourly := make(chan struct{})
			var hourlyStarted atomic.Int32
			provider.beforeHourlyUsage = func(relay.TeamMemberTrendParams) {
				if hourlyStarted.Add(1) == int32(len(users)) {
					close(allEarlyHourly)
				}
			}
			var trendCalls atomic.Int32
			provider.beforeGlobalTrend = func(ctx context.Context) error {
				if trendCalls.Add(1) == 1 {
					select {
					case <-allEarlyHourly:
					case <-time.After(200 * time.Millisecond):
					case <-ctx.Done():
						return ctx.Err()
					}
					clock.Store(tc.after.Unix())
				}
				return context.DeadlineExceeded
			}
			provider.hourlyTrend = []relay.UsageTrendPoint{
				{Date: "2026-12-21 10:00", Requests: 60},
				{Date: "2026-12-21 11:00", Requests: 600},
				{Date: "2026-12-21 23:00", Requests: 1200},
				{Date: "2026-12-22 00:00", Requests: 2400},
			}
			var batchDays []string
			provider.beforeBatch = func(_ context.Context, params relay.TeamUsageSummaryParams) error {
				batchDays = append(batchDays, params.EndDate)
				return nil
			}
			provider.batchTokens = func(params relay.TeamUsageSummaryParams, id int64) int64 {
				if params.EndDate == "2026-12-22" {
					return 2000 - id
				}
				return id
			}
			wantDay := tc.after.Format(time.DateOnly)
			provider.groupUsage = func(params relay.TeamUsageSummaryParams) []relay.GroupUsageStat {
				if params.EndDate != wantDay {
					return []relay.GroupUsageStat{{GroupID: 101, ActualCost: 1, TotalTokens: 60}}
				}
				return []relay.GroupUsageStat{{GroupID: 101, ActualCost: 10, TotalTokens: 600}}
			}
			plan, err := svc.Replan(ctx, mappingID, users, assignments, nil, nil, nil, nil)
			if err != nil {
				t.Fatal(err)
			}
			if len(batchDays) != tc.wantBatches || batchDays[len(batchDays)-1] != wantDay {
				t.Fatalf("global batch dates = %v, want %d reads ending %s", batchDays, tc.wantBatches, wantDay)
			}
			if provider.reads["group usage"] != tc.wantGroup || provider.reads["hourly trend"] != 30 {
				t.Fatalf("boundary advisory calls: group=%d hourly=%d", provider.reads["group usage"], provider.reads["hourly trend"])
			}
			first := plan.Candidates[0]
			if first.UserID != users[0] || first.GlobalTokenRank != tc.wantRank || first.RangeCost != 10 ||
				first.RangeTokens != 600 || first.RpmPeak == nil || *first.RpmPeak != tc.wantRPM {
				t.Fatalf("final usage or rank used the wrong UTC window: %+v", first)
			}
			if plan.Assignments[0].TotalCost != 150 || plan.Assignments[0].PeakRpmSum != tc.wantRPM*15 {
				t.Fatal("group totals did not use the final UTC window")
			}
		})
	}
}
