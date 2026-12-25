package teamusage

import (
	"context"
	"errors"
	"maps"
	"math"
	"slices"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/internal/relay"
)

func TestPeerTokensReadsPrewarmOnlyForAuthorizedMembers(t *testing.T) {
	now := func() time.Time { return time.Date(2026, 7, 21, 8, 0, 0, 0, time.UTC) }
	resolver := &countingTeamProviderResolver{err: errors.New("unexpected Relay call")}
	service := newUncachedServiceForTest(nil, nil, resolver, nil)
	cache := mustNewPrewarmCache(t, newRecordingPrewarmStore(), now)
	seedAuthorizedPrewarmManifest(t, cache, PrewarmCacheIdentity{
		ProviderID: 7, ProviderVersion: 11,
		Timezone: "UTC", AnchorDate: "2026-07-21",
	}, now(), []int64{101, 102, 103})
	service.prewarmReader = mustPrewarmReader(t, cache, PrewarmReaderOptions{Now: now})
	scope := &PeerScope{ProviderID: 7, ProviderVersion: 11, Members: []PeerMember{{RelayUserID: 101}, {RelayUserID: 102}}}
	got, err := service.PeerTokens(t.Context(), scope, prewarmReader7dParams())
	if err != nil || !maps.Equal(got, map[int64]int64{101: 10, 102: 0}) || resolver.calls.Load() != 0 {
		t.Fatalf("prewarm result = %v, err = %v, Relay lookups = %d", got, err, resolver.calls.Load())
	}
}

type peerTrendProvider struct {
	*fakeRelayProvider
	window relay.TeamMemberTrendParams
}

func (p *peerTrendProvider) GetUsageTrendForUsers(ctx context.Context, ids []int64, params relay.TeamMemberTrendParams) (map[int64][]relay.UsageTrendPoint, error) {
	p.window = params
	return p.fakeRelayProvider.GetUsageTrendForUsers(ctx, ids, params)
}

func TestPeerTokensUsesOneBoundedBatchAndKeepsIncompleteCountsUnknown(t *testing.T) {
	provider := &peerTrendProvider{fakeRelayProvider: &fakeRelayProvider{
		trendPoints: map[int64][]relay.UsageTrendPoint{
			101: {{TotalTokens: int64Ptr(2)}, {TotalTokens: int64Ptr(3)}},
			102: {},
			103: {{TotalTokens: int64Ptr(7)}, {TotalTokens: nil}},
			104: nil,
			106: {{TotalTokens: int64Ptr(math.MaxInt64)}, {TotalTokens: int64Ptr(1)}},
			999: {{TotalTokens: int64Ptr(123)}},
		},
	}}
	service := newUncachedServiceForTest(nil, nil, fakeProviderResolver{provider: provider}, nil)
	service.originCache, _ = testOriginCache(t, time.Now, "peer-read")
	scope := &PeerScope{ProviderID: 7, ProviderVersion: 11, Members: []PeerMember{
		{RelayUserID: 102}, {RelayUserID: 101}, {RelayUserID: 101}, {}, {RelayUserID: -1},
		{RelayUserID: 103}, {RelayUserID: 104}, {RelayUserID: 105}, {RelayUserID: 106},
	}}
	window := prewarmReader7dParams()
	window.Timezone = "Asia/Shanghai"
	got, err := service.PeerTokens(t.Context(), scope, window)
	if err != nil || !maps.Equal(got, map[int64]int64{101: 5, 102: 0}) {
		t.Fatalf("batch result = %v, err = %v", got, err)
	}
	if provider.window != relay.TeamMemberTrendParams(window) || !slices.Equal(provider.trendRequestUserIDs, []int64{101, 102, 103, 104, 105, 106}) {
		t.Fatalf("wrong window or scope: %+v, %v", provider.window, provider.trendRequestUserIDs)
	}
	if provider.trendCalls != 1 || len(provider.summaryRequestBatches) != 0 || len(provider.dashboardRequestUserIDs) != 0 {
		t.Fatalf("unexpected reads: trends=%d summaries=%d dashboards=%d", provider.trendCalls, len(provider.summaryRequestBatches), len(provider.dashboardRequestUserIDs))
	}
	provider.trendErr = errors.New("transient trend failure")
	if retry, err := service.PeerTokens(t.Context(), scope, window); !errors.Is(err, provider.trendErr) || retry != nil {
		t.Fatalf("partial response was cached or errors hidden: %v, %v", retry, err)
	}
}

func TestPeerTokensFallbackCacheIsScopedAndWindowed(t *testing.T) {
	provider := &fakeRelayProvider{trendPoints: map[int64][]relay.UsageTrendPoint{101: {{TotalTokens: int64Ptr(2)}}, 102: {}}}
	service := newUncachedServiceForTest(nil, nil, fakeProviderResolver{provider: provider}, nil)
	service.originCache, _ = testOriginCache(t, time.Now, "peer-read")
	now := func() time.Time { return time.Date(2026, 7, 21, 8, 0, 0, 0, time.UTC) }
	service.prewarmReader = mustPrewarmReader(t, mustNewPrewarmCache(t, newRecordingPrewarmStore(), now), PrewarmReaderOptions{Now: now})
	window := prewarmReader7dParams()
	scope := &PeerScope{ProviderID: 7, ProviderVersion: 11, Members: []PeerMember{{RelayUserID: 101}, {RelayUserID: 102}}}
	read := func(wantCalls int) {
		t.Helper()
		got, err := service.PeerTokens(t.Context(), scope, window)
		if err != nil || len(got) != len(scope.Members) || provider.trendCalls != wantCalls {
			t.Fatalf("result = %v, err = %v, trend calls = %d, want %d", got, err, provider.trendCalls, wantCalls)
		}
	}
	read(1)
	slices.Reverse(scope.Members)
	read(1)
	scope.Members = scope.Members[:1]
	read(2)
	window.Timezone = "Asia/Shanghai"
	read(3)
	window.StartDate = "2026-07-16"
	read(4)
	scope.ProviderVersion++
	read(5)
	scope.Members = nil
	read(5)
}
