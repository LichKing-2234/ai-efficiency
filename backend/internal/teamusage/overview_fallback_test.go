package teamusage

import (
	"context"
	"errors"
	"sync"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/testdb"
)

// A cold user-stat batch occupies most of the fallback budget. Neither
// request depends on the other's result. Block it until trend starts to
// exercise the ordering deterministically without sleeping for ten seconds.
type overviewFallbackProbe struct {
	*sharedOriginProbeProvider
	trendStarted sync.Once
	releaseStats chan struct{}
	offline      bool
}

func (p *overviewFallbackProbe) GetUsageTrendForUsers(ctx context.Context, ids []int64, params relay.TeamMemberTrendParams) (map[int64][]relay.UsageTrendPoint, error) {
	p.trendStarted.Do(func() { close(p.releaseStats) })
	if p.offline {
		return nil, errors.New("trend unavailable")
	}
	return p.sharedOriginProbeProvider.GetUsageTrendForUsers(ctx, ids, params)
}

func TestTeamOverviewTodayColdFallback(t *testing.T) {
	client := testdb.Open(t)
	createPrimaryRelayProvider(t, client)
	scope, base := membersTestData(2)
	for id, stat := range base.summaryStats {
		stat.RangeActualCost = nil
		stat.RangeTotalTokens = nil
		base.summaryStats[id] = stat
		base.trendPoints[id][0].Date = "2026-07-07T09:00"
	}
	release := make(chan struct{})
	provider := &overviewFallbackProbe{
		sharedOriginProbeProvider: &sharedOriginProbeProvider{fakeRelayProvider: base, statsStarted: make(chan struct{}), release: release},
		releaseStats:              release,
	}
	cache, _ := testSnapshotCache(t, time.Date(2026, 7, 7, 4, 0, 0, 0, time.UTC), 0)
	origin, _ := testOriginCache(t, time.Now, "fallback")
	origin.options.RefreshTimeout = 400 * time.Millisecond
	service := newServiceWithSnapshotCacheForTest(client, fakeScopeResolver{scope: scope}, fakeProviderResolver{provider: provider}, nil, cache, testMemberCursorSecret)
	service.originCache = origin
	window := OverviewParams{StartDate: "2026-07-07", EndDate: "2026-07-07", Granularity: "hour", Timezone: "Asia/Shanghai"}
	var wg sync.WaitGroup
	wg.Add(3)
	go func() {
		defer wg.Done()
		summary, err := service.Summary(t.Context(), 1, window)
		if err != nil || summary.Summary.RangeTotalTokens == nil || *summary.Summary.RangeTotalTokens != 2000 {
			t.Errorf("summary unavailable or wrong total: %v, %+v", err, summary)
		}
	}()
	go func() {
		defer wg.Done()
		result, err := service.Trend(t.Context(), 1, window)
		if err != nil || result.TopMemberTrend.Unavailable {
			t.Errorf("trend unavailable: %v", err)
		}
	}()
	go func() {
		defer wg.Done()
		result, err := service.Members(t.Context(), 1, MembersParams{OverviewParams: window})
		if err != nil || len(result.Items) != 2 || result.Items[0].TotalTokens == nil || *result.Items[0].TotalTokens != 1000 {
			t.Errorf("members unavailable: %v", err)
		}
	}()
	wg.Wait()
	if provider.statsCalls.Load() != 1 || provider.trendCalls.Load() != 1 {
		t.Fatalf("stats=%d trend=%d, want one shared request each", provider.statsCalls.Load(), provider.trendCalls.Load())
	}
}

func TestTeamOverviewColdLoadBudgetContainsNestedReads(t *testing.T) {
	var origin OriginCacheOptions
	applyOriginCacheDefaults(&origin)
	var options SnapshotCacheOptions
	applySnapshotCacheDefaults(&options)
	if origin.RefreshTimeout <= defaultTeamOverviewTrendTimeout || options.RefreshTimeout <= origin.RefreshTimeout || options.RefreshTimeout >= 35*time.Second {
		t.Fatalf("insufficient headroom: trend=%v, origin=%v, outer snapshot=%v", defaultTeamOverviewTrendTimeout, origin.RefreshTimeout, options.RefreshTimeout)
	}
}

// A trend failure must not cache a null range as a successful snapshot. A
// retry after Relay recovers must be able to replace it immediately.
func TestTeamOverviewFallbackRecoversMissingRangeOnRetry(t *testing.T) {
	client := testdb.Open(t)
	createPrimaryRelayProvider(t, client)
	scope, base := membersTestData(2)
	for id, stat := range base.summaryStats {
		stat.RangeActualCost = nil
		stat.RangeTotalTokens = nil
		base.summaryStats[id] = stat
	}
	release := make(chan struct{})
	close(release)
	provider := &overviewFallbackProbe{sharedOriginProbeProvider: &sharedOriginProbeProvider{
		fakeRelayProvider: base, statsStarted: make(chan struct{}), release: release,
	}, offline: true}
	provider.releaseStats = make(chan struct{})
	cache, _ := testSnapshotCache(t, time.Date(2026, 7, 7, 4, 0, 0, 0, time.UTC), 0)
	origin, _ := testOriginCache(t, time.Now, "recovery")
	service := newServiceWithSnapshotCacheForTest(client, fakeScopeResolver{scope: scope}, fakeProviderResolver{provider: provider}, nil, cache, testMemberCursorSecret)
	service.originCache = origin
	params := testMembersParams()
	partial, err := service.Summary(t.Context(), 1, params.OverviewParams)
	if err != nil || !partial.Summary.Unavailable || partial.Summary.RangeTotalTokens != nil {
		t.Fatalf("expected unknown range during outage: %+v, %v", partial, err)
	}
	before, err := service.Members(t.Context(), 1, params)
	if err != nil || len(before.Items) != 2 || before.Items[0].TotalTokens != nil || !before.Items[0].RangeCostUnavailable {
		t.Fatalf("expected roster and missing range: %+v, %v", before, err)
	}
	provider.offline = false
	retry, err := service.Summary(t.Context(), 1, params.OverviewParams)
	if err != nil || retry.Summary.Unavailable || retry.Summary.RangeTotalTokens == nil || *retry.Summary.RangeTotalTokens != 2000 {
		t.Errorf("stale incomplete summary on retry: %+v, %v", retry, err)
	}
	after, err := service.Members(t.Context(), 1, params)
	if err != nil || len(after.Items) != 2 || after.Items[0].TotalTokens == nil || *after.Items[0].TotalTokens != 1000 || after.Items[0].RangeCostUnavailable {
		t.Errorf("stale incomplete member rows on retry: %v", err)
	}
}

func TestTeamOverviewCostCoverageDistinguishesMissingFromZero(t *testing.T) {
	id := 77
	rows := map[string]OverviewMember{"unbound": {RangeCostUnavailable: true}, "known": {RelayUserID: &id, RangeActualCost: 0}}
	_, _, zero, _, unavailable := organizationMemberTotals(rows)
	if unavailable || zero != 0 {
		t.Fatal("zero-cost connected member must still have an amount")
	}
	rows["known"] = OverviewMember{RelayUserID: &id, RangeCostUnavailable: true}
	if _, _, _, _, unavailable := organizationMemberTotals(rows); !unavailable {
		t.Fatal("missing cost was added to the department as a known zero")
	}
}
