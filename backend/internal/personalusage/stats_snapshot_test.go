package personalusage

import (
	"context"
	"errors"
	"sync"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/internal/relay"
)

func TestHistorySnapshotUsesVerifiedRecentRatesAndReturnsDuringPreparation(t *testing.T) {
	s, origin, id, clock := createPersonalUsageFixture(t, true)
	s.resolver.(*providerResolverStub).provider = &recentStatsStub{origin, nil}
	subject, err := s.resolveSubject(t.Context(), id)
	if err != nil {
		t.Fatal(err)
	}
	prior := PreviousAverage{AverageDurationMs: 1250.5, AsOf: clock().Add(-72 * time.Hour)}
	s.rememberAverage(t.Context(), statsDimensions(subject), prior, s.statsCache.store.Set)
	gate := make(chan struct{})
	release := sync.OnceFunc(func() { close(gate) })
	defer release()
	origin.statsGate = gate
	origin.stats = &relay.UserUsageDashboardStats{AverageDurationMs: 300.125, Rpm: 999}
	recent, err := s.RecentStats(t.Context(), id, true)
	if err != nil || recent.Stats == nil || *recent.Stats.AverageDurationMs != 42 {
		t.Fatalf("recent = %+v, %v", recent, err)
	}
	waitForCondition(t, 2*time.Second, func() bool { return origin.statsReadCount() == 1 }, "preparation")
	peer := NewService(s.client, s.resolver, s.encryptionKey, s.cache)
	request := historyRequest(id)
	request.Snapshot = true
	for _, replica := range []*Service{s, peer} {
		ctx, cancel := context.WithTimeout(t.Context(), time.Second)
		got, err := replica.Stats(ctx, request)
		cancel()
		if err != nil || got == nil || !got.Available || got.Pending || got.Stats != nil || got.Snapshot == nil || got.Snapshot.PreviousAverage != prior || got.Snapshot.Rpm != 1 || !got.Snapshot.RatesAsOf.Equal(*recent.AsOf) {
			t.Fatalf("cached snapshot = %+v, %v", got, err)
		}
	}
	release()
	waitForPreparation(t, s)
	waitForPreparation(t, peer)
	updated, err := peer.Stats(t.Context(), request)
	if err != nil || updated.Snapshot == nil || updated.Snapshot.AverageDurationMs != 300.125 || updated.Snapshot.Rpm != 1 || !updated.Snapshot.AsOf.Equal(clock()) || origin.statsReadCount() != 1 {
		t.Fatalf("updated snapshot = %+v, %v, reads=%d", updated, err, origin.statsReadCount())
	}
	waitForPreparation(t, peer)
}

func TestHistorySnapshotManualRefreshReplacesOnlySelectedGeneration(t *testing.T) {
	s, origin, id, clock := createPersonalUsageFixture(t, true)
	s.resolver.(*providerResolverStub).provider = &recentStatsStub{origin, nil}
	now := clock()
	s.statsCache.now = func() time.Time { return now }
	req := historyRequest(id)
	req.Snapshot = true
	origin.stats = &relay.UserUsageDashboardStats{AverageDurationMs: 123, Rpm: 99}
	first, err := s.Stats(t.Context(), req)
	if err != nil || first.Stats == nil || first.AsOf == nil || first.Stats.AverageDurationMs != 123 {
		t.Fatalf("first read = %+v, %v", first, err)
	}
	now = now.Add(time.Minute)
	got, err := s.Stats(t.Context(), req)
	if err != nil || got.Snapshot == nil || got.Snapshot.AverageDurationMs != 123 || got.Snapshot.Rpm != 1 {
		t.Fatalf("fresh snapshot = %+v, %v", got, err)
	}
	waitForPreparation(t, s)
	req.Snapshot = false
	req.PreferPrevious = false
	req.RefreshAfter = *first.AsOf
	origin.stats = &relay.UserUsageDashboardStats{AverageDurationMs: 456}
	for i := 0; i < 2; i++ {
		got, err = s.Stats(t.Context(), req)
		if err != nil || got.Stats == nil || got.Stats.AverageDurationMs != 456 || got.AsOf == nil || !got.AsOf.Equal(now) || origin.statsReadCount() != 2 {
			t.Fatalf("manual refresh or repeated poll = %+v, %v, reads=%d", got, err, origin.statsReadCount())
		}
	}
	req.RefreshAfter = now
	now = now.Add(time.Minute)
	origin.statsErr = context.DeadlineExceeded
	got, err = s.Stats(t.Context(), req)
	if err != nil || got == nil || got.Available || got.Error != "timeout" {
		t.Fatalf("failed refresh = %+v, %v", got, err)
	}
	req.RefreshAfter = time.Time{}
	req.Snapshot = true
	got, err = s.Stats(t.Context(), req)
	if err != nil || got.Snapshot == nil || got.Snapshot.AverageDurationMs != 456 || !got.Snapshot.AsOf.Equal(now.Add(-time.Minute)) || origin.statsReadCount() != 3 {
		t.Fatalf("retained snapshot = %+v, %v", got, err)
	}
	waitForPreparation(t, s)
}

func TestHistorySnapshotDoesNotDisclosePreviousOnAccessLoss(t *testing.T) {
	s, origin, id, clock := createPersonalUsageFixture(t, true)
	subject, err := s.resolveSubject(t.Context(), id)
	if err != nil {
		t.Fatal(err)
	}
	s.rememberAverage(t.Context(), statsDimensions(subject), PreviousAverage{AverageDurationMs: 421, AsOf: clock().Add(-2 * time.Hour)}, s.statsCache.store.Set)
	req := historyRequest(id)
	req.Snapshot = true
	for _, denied := range []error{relay.ErrUsageForbidden, relay.ErrInvalidCredentials, relay.ErrUsageOriginIdentityMismatch} {
		s.resolver.(*providerResolverStub).provider = &recentStatsStub{origin, denied}
		got, err := s.Stats(t.Context(), req)
		if !errors.Is(err, denied) || got != nil || origin.statsReadCount() != 0 {
			t.Fatalf("expected denial, got %+v, %v", got, err)
		}
	}
}

func TestHistorySnapshotManualRefreshSkipsCompletedHandoffAndJoinsActiveOwner(t *testing.T) {
	s, origin, id, clock := createPersonalUsageFixture(t, true)
	s.resolver.(*providerResolverStub).provider = &recentStatsStub{origin, nil}
	now := clock()
	s.statsCache.now = func() time.Time { return now }
	peer := NewService(s.client, s.resolver, s.encryptionKey, s.cache)
	peer.statsCache.now = s.statsCache.now
	s.statsRefresh.wait = time.Millisecond
	peer.statsRefresh.wait = 20 * time.Millisecond
	subject, err := s.resolveSubject(t.Context(), id)
	if err != nil {
		t.Fatal(err)
	}
	gate := make(chan struct{})
	release := sync.OnceFunc(func() { close(gate) })
	defer release()
	origin.statsGate = gate
	origin.stats = &relay.UserUsageDashboardStats{AverageDurationMs: 800}
	req := historyRequest(id)
	if first, err := s.Stats(t.Context(), req); err != nil || !first.Pending {
		t.Fatalf("first read = %+v, %v", first, err)
	}
	key := statsDimensions(subject)
	current := func() *statsJob {
		s.statsRefresh.mu.Lock()
		defer s.statsRefresh.mu.Unlock()
		return s.statsRefresh.jobs[key]
	}
	old := current()
	release()
	select {
	case <-old.done:
	case <-time.After(3 * time.Second):
		t.Fatal("first refresh timed out")
	}
	req.Snapshot = true
	saved, err := s.Stats(t.Context(), req)
	if err != nil || saved.Snapshot == nil || saved.Snapshot.AverageDurationMs != 800 {
		t.Fatalf("handoff snapshot = %+v, %v", saved, err)
	}
	now = now.Add(30 * time.Second)
	req.RefreshAfter = saved.Snapshot.AsOf
	req.Snapshot = false
	gate2 := make(chan struct{})
	release2 := sync.OnceFunc(func() { close(gate2) })
	defer release2()
	origin.statsGate = gate2
	origin.stats = &relay.UserUsageDashboardStats{AverageDurationMs: 900}
	for _, replica := range []*Service{s, peer} {
		pending, err := replica.Stats(t.Context(), req)
		if err != nil || !pending.Pending {
			t.Fatalf("refresh consumed the old result = %+v, %v", pending, err)
		}
		waitForCondition(t, 2*time.Second, func() bool { return origin.statsReadCount() == 2 }, "single manual refresh")
	}
	req.PreferPrevious = false
	release2()
	for _, replica := range []*Service{s, peer} {
		replica.statsRefresh.wait = statsRequestWait
		final, err := replica.Stats(t.Context(), req)
		if err != nil || !final.Available || final.Stats == nil || final.Stats.AverageDurationMs != 900 || !final.AsOf.Equal(now) || origin.statsReadCount() != 2 {
			t.Fatalf("shared result = %+v, %v, reads=%d", final, err, origin.statsReadCount())
		}
	}
}
