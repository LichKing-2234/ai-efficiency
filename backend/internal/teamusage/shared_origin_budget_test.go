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

// Hold the cold statistics batch until the independent trend request starts.
// A serial implementation exhausts the shared budget before it gets that far.
type slowScopeTrend struct {
	*sharedOriginProbeProvider
	startTrend   sync.Once
	releaseStats chan struct{}
}

func (p *slowScopeTrend) GetUsageTrendForUsers(ctx context.Context, _ []int64, _ relay.TeamMemberTrendParams) (map[int64][]relay.UsageTrendPoint, error) {
	p.trendCalls.Add(1)
	p.startTrend.Do(func() { close(p.releaseStats) })
	<-ctx.Done()
	return nil, ctx.Err()
}

func TestSharedOriginColdTrendTimeoutPreservesFourLanes(t *testing.T) {
	client := testdb.Open(t)
	createPrimaryRelayProvider(t, client)
	scope, base := membersTestData(2)
	release := make(chan struct{})
	provider := &slowScopeTrend{sharedOriginProbeProvider: &sharedOriginProbeProvider{
		fakeRelayProvider: base, statsStarted: make(chan struct{}), release: release,
	}, releaseStats: release}
	cache, snapshots := testSnapshotCache(t, time.Now(), 0)
	origin, origins := testOriginCache(t, time.Now, "slow-trend")
	service := newServiceWithSnapshotCacheForTest(client, fakeScopeResolver{scope: scope}, fakeProviderResolver{provider: provider}, nil, cache, testMemberCursorSecret)
	service.originCache = origin

	// Exercise the production deadline ordering on a shorter clock.
	var shared OriginCacheOptions
	var outer SnapshotCacheOptions
	applyOriginCacheDefaults(&shared)
	applySnapshotCacheDefaults(&outer)
	if shared.RefreshTimeout <= defaultTeamOverviewTrendTimeout || outer.RefreshTimeout <= shared.RefreshTimeout || outer.RefreshTimeout >= 35*time.Second {
		t.Errorf("invalid nested budgets: trend=%s origin=%s snapshot=%s", defaultTeamOverviewTrendTimeout, shared.RefreshTimeout, outer.RefreshTimeout)
	}
	const scale = 25
	service.teamOverviewTrendTimeout = defaultTeamOverviewTrendTimeout / scale
	origin.options.RefreshTimeout = shared.RefreshTimeout / scale
	for _, options := range []*SnapshotCacheOptions{&cache.summary.options, &cache.trend.options, &cache.members.options, &cache.organization.options} {
		options.RefreshTimeout = outer.RefreshTimeout / scale
	}

	ctx := t.Context()
	window := testMembersParams().OverviewParams
	var wg sync.WaitGroup
	wg.Add(4)
	go func() {
		defer wg.Done()
		s, err := service.Summary(ctx, 1, window)
		if err != nil || s.Summary.RangeTotalTokens == nil || *s.Summary.RangeTotalTokens != 2000 {
			t.Errorf("summary lost known usage: %v", err)
		}
	}()
	go func() {
		defer wg.Done()
		s, err := service.Trend(ctx, 1, window)
		if err != nil || !s.TopMemberTrend.Unavailable || !s.DepartmentTrend.Unavailable || len(s.TopMemberTrend.Series) != 0 {
			t.Errorf("trend should be explicitly unavailable: %v", err)
		}
	}()
	go func() {
		defer wg.Done()
		s, err := service.Members(ctx, 1, testMembersParams())
		if err != nil || len(s.Items) != 2 || s.Items[0].TotalTokens == nil || *s.Items[0].TotalTokens != 1000 {
			t.Errorf("members lost known usage: %v", err)
		}
	}()
	go func() {
		defer wg.Done()
		s, err := service.Organization(ctx, 1, testOrganizationParams(""))
		if err != nil || len(s.Departments) != 1 || s.Departments[0].RangeTotalTokens == nil || *s.Departments[0].RangeTotalTokens != 2000 {
			t.Errorf("organization lost known usage: %v", err)
		}
	}()
	wg.Wait()
	if stats, trend := provider.statsCalls.Load(), provider.trendCalls.Load(); stats != 1 || trend != 1 {
		t.Errorf("stats=%d trend=%d, want one shared load each", stats, trend)
	}
	if len(origins.Keys()) != 0 || len(snapshots.Keys()) != 0 {
		t.Error("partial results must not be cached as a healthy refresh")
	}
}

func TestSharedOriginTrendDoesNotMaskHardFailures(t *testing.T) {
	scope, base := membersTestData(2)
	service := &Service{teamOverviewTrendTimeout: time.Second}
	read := func(ctx context.Context, want error) {
		t.Helper()
		got, err := service.loadTeamUsageScopeOrigin(ctx, scope, base, testMembersParams().OverviewParams)
		if got != nil || !errors.Is(err, want) {
			t.Fatalf("shared origin returned result=%v error=%v, want %v", got != nil, err, want)
		}
	}
	base.trendErr = relay.ErrInvalidCredentials
	read(t.Context(), relay.ErrInvalidCredentials)
	base.trendErr = nil
	base.trendWait = time.Second
	base.summaryErr = errors.New("statistics failed")
	read(t.Context(), base.summaryErr)
	base.summaryErr = nil
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	read(ctx, context.Canceled)
}
