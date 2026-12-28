package personalusage

import (
	"context"
	"errors"
	"sync"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/internal/relay"
)

type recentStatsStub struct {
	*originProviderStub
	err error
}

func (p *recentStatsStub) ReadUserRecentStats(context.Context, string, string, int64, time.Time) (*relay.UserRecentStats, error) {
	if p.err != nil {
		return nil, p.err
	}
	avg := 42.0
	return &relay.UserRecentStats{Requests: 9, DurationSamples: 4, AverageDurationMs: &avg, Rpm: 1}, nil
}

func historyRequest(user int) Request {
	return Request{UserID: user, PreferPrevious: true, Params: relay.UserUsageDashboardParams{
		StartDate: "2026-07-01", EndDate: "2026-07-15", Granularity: "day", Timezone: "UTC",
	}}
}

func waitForPreparation(t *testing.T, s *Service) {
	t.Helper()
	waitForCondition(t, 3*time.Second, func() bool {
		return !s.statsRefresh.preparing.Load()
	}, "history preparation to release its slot")
}

func TestHistoryPreparationDoesNotBlockRecentAndSharesTheAuthenticatedPreview(t *testing.T) {
	s, origin, id, clock := createPersonalUsageFixture(t, true)
	s.resolver.(*providerResolverStub).provider = &recentStatsStub{origin, nil}
	subject, err := s.resolveSubject(t.Context(), id)
	if err != nil {
		t.Fatal(err)
	}
	prior := PreviousAverage{AverageDurationMs: 123.75, AsOf: clock().Add(-2 * time.Hour)}
	s.rememberAverage(t.Context(), statsDimensions(subject), prior, s.statsCache.store.Set)
	gate := make(chan struct{})
	release := sync.OnceFunc(func() { close(gate) })
	defer release()
	origin.statsGate = gate
	origin.stats = &relay.UserUsageDashboardStats{TotalRequests: 970003, AverageDurationMs: 456.125, Rpm: 15}
	page, leave := context.WithTimeout(t.Context(), 2*time.Second)
	recent, err := s.RecentStats(page, id, true)
	leave()
	if err != nil || !recent.Available || recent.Pending || recent.Stats.Rpm != 1 || *recent.Stats.AverageDurationMs != 42 {
		t.Fatalf("recent = %+v, error = %v", recent, err)
	}
	waitForCondition(t, 2*time.Second, func() bool { return origin.statsReadCount() == 1 }, "page to start history")
	req := historyRequest(id)
	peer := NewService(s.client, s.resolver, s.encryptionKey, s.cache)
	peer.statsRefresh.wait = time.Second
	for i, instance := range []*Service{s, peer} {
		pending, err := instance.Stats(t.Context(), req)
		if err != nil || !pending.Pending || pending.Available || pending.Stats != nil || pending.Previous == nil ||
			pending.Previous.AverageDurationMs != prior.AverageDurationMs || !pending.Previous.AsOf.Equal(prior.AsOf) {
			t.Fatalf("instance %d pending = %+v, error = %v", i, pending, err)
		}
	}
	release()
	waitForPreparation(t, s)
	req.PreferPrevious = false
	for _, instance := range []*Service{s, peer} {
		got, err := instance.Stats(t.Context(), req)
		if err != nil || !got.Available || got.Stats.AverageDurationMs != 456.125 || got.Stats.Rpm != 15 || origin.statsReadCount() != 1 {
			t.Fatalf("history = %+v, error = %v, reads = %d", got, err, origin.statsReadCount())
		}
	}
}

func TestHistoryPeerCannotUseAnEarlierOwnersConfirmation(t *testing.T) {
	s, origin, id, clock := createPersonalUsageFixture(t, true)
	subject, err := s.resolveSubject(t.Context(), id)
	if err != nil {
		t.Fatal(err)
	}
	key := statsDimensions(subject)
	base, err := s.statsCache.cacheKey(key)
	if err != nil {
		t.Fatal(err)
	}
	s.rememberAverage(t.Context(), key, PreviousAverage{AverageDurationMs: 10, AsOf: clock().Add(-time.Hour)}, s.statsCache.store.Set)
	if err := s.statsCache.store.Set(t.Context(), base+":lease:preview", []byte("earlier-owner"), time.Minute); err != nil {
		t.Fatal(err)
	}
	gate := make(chan struct{})
	release := sync.OnceFunc(func() { close(gate) })
	defer release()
	origin.statsGate, origin.statsErr = gate, relay.ErrUsageForbidden
	s.prepareStats(subject)
	waitForCondition(t, 2*time.Second, func() bool { return origin.statsReadCount() == 1 }, "new owner")
	peer := NewService(s.client, s.resolver, s.encryptionKey, s.cache)
	peer.statsRefresh.wait = 50 * time.Millisecond
	req := historyRequest(id)
	if got, err := peer.Stats(t.Context(), req); err != nil || !got.Pending || got.Previous != nil || got.Stats != nil {
		t.Fatalf("unverified preview = %+v, %v", got, err)
	}
	release()
	waitForPreparation(t, s)
	peer.statsRefresh.wait = statsRequestWait
	if got, err := peer.Stats(t.Context(), req); !errors.Is(err, relay.ErrUsageForbidden) || got != nil {
		t.Fatalf("expected denial without preview, got %+v, %v", got, err)
	}
}

func TestHistoryPreparationSkipsFailedRecentAndUncoordinatedReads(t *testing.T) {
	s, origin, id, _ := createPersonalUsageFixture(t, true)
	provider := &recentStatsStub{origin, relay.ErrRecentUsageIncomplete}
	s.resolver.(*providerResolverStub).provider = provider
	store := s.statsCache.store.(*fakeUsageStore)
	if recent, err := s.RecentStats(t.Context(), id, true); err != nil || recent.Available || recent.Error != "incomplete" {
		t.Fatalf("incomplete = %+v, error = %v", recent, err)
	}
	waitForPreparation(t, s)
	provider.err = nil
	store.acquireErr = errors.New("redis unavailable")
	if recent, err := s.RecentStats(t.Context(), id, true); err != nil || !recent.Available {
		t.Fatalf("recent = %+v, error = %v", recent, err)
	}
	waitForPreparation(t, s)
	if origin.statsReadCount() != 0 {
		t.Fatal("failed recent read or unavailable coordination started history")
	}
	for range 2 {
		if got, err := s.Stats(t.Context(), historyRequest(id)); err != nil || !got.Available {
			t.Fatalf("manual read = %+v, error = %v", got, err)
		}
	}
	if origin.statsReadCount() != 2 {
		t.Fatal("an uncoordinated refresh was published")
	}
}

func TestHistoryPreparationAndManualReadShareOneOriginAcrossReplicas(t *testing.T) {
	s, origin, id, _ := createPersonalUsageFixture(t, true)
	subject, err := s.resolveSubject(t.Context(), id)
	if err != nil {
		t.Fatal(err)
	}
	gate := make(chan struct{})
	release := sync.OnceFunc(func() { close(gate) })
	defer release()
	origin.statsGate = gate
	s.prepareStats(subject)
	waitForCondition(t, 2*time.Second, func() bool { return origin.statsReadCount() == 1 }, "history owner")
	peer := NewService(s.client, s.resolver, s.encryptionKey, s.cache)
	peer.statsRefresh.wait = 20 * time.Millisecond
	pending, err := peer.Stats(t.Context(), historyRequest(id))
	if err != nil || !pending.Pending || pending.Previous != nil || pending.Stats != nil {
		t.Fatalf("peer result = %+v, error = %v", pending, err)
	}
	release()
	waitForPreparation(t, s)
	peer.statsRefresh.wait = statsRequestWait
	got, err := peer.Stats(t.Context(), historyRequest(id))
	if err != nil || !got.Available || got.CacheStatus != "fresh" || origin.statsReadCount() != 1 {
		t.Fatalf("peer = %+v, error = %v, origin reads = %d", got, err, origin.statsReadCount())
	}
}

func TestLateHistoryPreparationCannotOverwriteTheNewOwner(t *testing.T) {
	s, origin, id, _ := createPersonalUsageFixture(t, true)
	subject, err := s.resolveSubject(t.Context(), id)
	if err != nil {
		t.Fatal(err)
	}
	gate := make(chan struct{})
	release := sync.OnceFunc(func() { close(gate) })
	defer release()
	origin.statsGate = gate
	s.prepareStats(subject)
	waitForCondition(t, 2*time.Second, func() bool { return origin.statsReadCount() == 1 }, "history owner")
	store := s.statsCache.store.(*fakeUsageStore)
	key, err := s.statsCache.cacheKey(statsDimensions(subject))
	if err != nil {
		t.Fatal(err)
	}
	store.mu.Lock()
	store.leases[key+":lease"] = fakeLease{token: "test-replacement", expiresAt: store.now().Add(statsLeaseTTL)}
	store.mu.Unlock()
	release()
	waitForPreparation(t, s)
	store.mu.Lock()
	defer store.mu.Unlock()
	if store.leases[key+":lease"].token != "test-replacement" || len(store.values) != 0 {
		t.Fatal("late preparation published an average or full result, or released its successor")
	}
}

func TestHistoryPreparationLimitsAndManualRetry(t *testing.T) {
	s, origin, id, clock := createPersonalUsageFixture(t, true)
	subject, err := s.resolveSubject(t.Context(), id)
	if err != nil {
		t.Fatal(err)
	}
	now := clock()
	s.statsCache.now = func() time.Time { return now }
	s.statsCache.store.(*fakeUsageStore).now = s.statsCache.now
	gate := make(chan struct{})
	release := sync.OnceFunc(func() { close(gate) })
	defer release()
	origin.statsGate, origin.statsErr = gate, relay.ErrUsageForbidden
	s.prepareStats(subject)
	waitForCondition(t, 2*time.Second, func() bool { return origin.statsReadCount() == 1 }, "first history read")
	peer := NewService(s.client, s.resolver, s.encryptionKey, s.cache)
	other := *subject
	other.actorID++
	peer.prepareStats(&other)
	waitForPreparation(t, peer)
	if origin.statsReadCount() != 1 || len(s.statsRefresh.slots) != 1 {
		t.Fatal("more than one background origin across replicas")
	}
	release()
	waitForPreparation(t, s)
	origin.statsErr = nil
	now = now.Add(time.Minute)
	s.prepareStats(subject)
	waitForPreparation(t, s)
	if origin.statsReadCount() != 1 {
		t.Fatal("failed preparation did not cool down")
	}
	got, err := s.Stats(t.Context(), historyRequest(id))
	if err != nil || !got.Available || origin.statsReadCount() != 2 {
		t.Fatalf("manual retry = %+v, error = %v, reads = %d", got, err, origin.statsReadCount())
	}
	now = now.Add(time.Hour)
	s.prepareStats(subject)
	waitForPreparation(t, s)
	if origin.statsReadCount() != 3 {
		t.Fatal("expired cooldown still blocked preparation")
	}
}
