package personalusage

import (
	"context"
	"encoding/json"
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/internal/relay"
)

func TestStatsPendingAcrossRequests(t *testing.T) {
	for _, test := range []struct {
		name string
		err  error
	}{{"completed", nil}, {"timed out", context.DeadlineExceeded}, {"credentials", relay.ErrInvalidCredentials}, {"forbidden", relay.ErrUsageForbidden}} {
		t.Run(test.name, func(t *testing.T) {
			service, origin, userID, _ := createPersonalUsageFixture(t, true)
			request := Request{UserID: userID, Params: relay.UserUsageDashboardParams{
				StartDate: "2026-07-01", EndDate: "2026-07-15", Granularity: "day", Timezone: "UTC",
			}}
			keySubject, err := service.resolveSubject(context.Background(), userID)
			if err != nil {
				t.Fatal(err)
			}
			unblock := make(chan struct{})
			origin.statsGate = unblock
			origin.statsErr = test.err
			service.statsRefresh.wait = time.Millisecond
			for _, date := range []string{"2026-07-01", "2026-07-15"} {
				request.Params.StartDate = date
				ctx, cancel := context.WithCancel(context.Background())
				got, err := service.Stats(ctx, request)
				cancel() // net/http cancels the request when the handler returns
				if err != nil || got == nil || !got.Pending || got.Available || got.Stats != nil || got.Error != "" || got.AsOf != nil {
					t.Fatalf("pending = %+v, %v", got, err)
				}
			}
			refresh := &service.statsRefresh
			refresh.mu.Lock()
			job := refresh.jobs[statsDimensions(keySubject)]
			refresh.mu.Unlock()
			close(unblock)
			if job == nil {
				t.Fatal("pending refresh was dropped")
			}
			select {
			case <-job.done:
			case <-time.After(3 * time.Second):
				t.Fatal("refresh did not complete")
			}
			refresh.wait = statsRequestWait
			got, err := service.Stats(context.Background(), request)
			switch test.err {
			case nil:
				if err != nil || got == nil || got.Pending || !got.Available || got.Stats == nil || got.AsOf == nil {
					t.Fatalf("completed = %+v, %v", got, err)
				}
				cached, err := service.Stats(context.Background(), request)
				if err != nil || cached == nil || cached.CacheStatus != "fresh" {
					t.Fatalf("cached = %+v, %v", cached, err)
				}
			case relay.ErrInvalidCredentials, relay.ErrUsageForbidden:
				if !errors.Is(err, test.err) || got != nil {
					t.Fatalf("credentials = %+v, %v", got, err)
				}
			default:
				if err != nil || got == nil || got.Pending || got.Available || got.Error != "timeout" {
					t.Fatalf("timeout = %+v, %v", got, err)
				}
			}
			if origin.statsReadCount() != 1 {
				t.Fatalf("started %d origin reads", origin.statsReadCount())
			}
			if test.err != nil {
				origin.statsErr = nil
				got, err = service.Stats(context.Background(), request)
				if err != nil || !got.Available || origin.statsReadCount() != 2 {
					t.Fatalf("retry = %+v, %v", got, err)
				}
			}
		})
	}
}

func TestStatsPendingDoesNotCrossBindingOrProviderVersions(t *testing.T) {
	g := statsRefreshes{wait: time.Millisecond}
	key := poolCacheDimensions{ProviderID: 1, ProviderVersion: 1, ActorID: 5, RelayUserID: 7, BindingVersion: 1}
	unblock := make(chan struct{})
	defer close(unblock)
	pending, err := g.read(context.Background(), key, Request{}, func(ctx context.Context, _ func(PreviousAverage)) (*StatsResponse, error) {
		select {
		case <-ctx.Done():
			return nil, ctx.Err()
		case <-unblock:
			return &StatsResponse{Available: true}, nil
		}
	})
	if err != nil || !pending.Pending {
		t.Fatalf("pending = %+v, %v", pending, err)
	}
	g.wait = statsRequestWait
	for _, change := range []func(*poolCacheDimensions){
		func(k *poolCacheDimensions) { k.ActorID++ },
		func(k *poolCacheDimensions) { k.BindingVersion++ },
		func(k *poolCacheDimensions) { k.RelayUserID++ },
		func(k *poolCacheDimensions) { k.ProviderID++ },
		func(k *poolCacheDimensions) { k.ProviderVersion++ },
	} {
		other := key
		change(&other)
		result, err := g.read(context.Background(), other, Request{}, func(context.Context, func(PreviousAverage)) (*StatsResponse, error) {
			return &StatsResponse{Error: "separate"}, nil
		})
		if err != nil || result == nil || result.Error != "separate" {
			t.Fatalf("binding reused = %+v, %v", result, err)
		}
	}
}

func TestStatsCancelsBeforePendingHandoff(t *testing.T) {
	g := statsRefreshes{wait: statsRequestWait}
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	done := make(chan struct{})
	result, err := g.read(ctx, poolCacheDimensions{}, Request{}, func(refresh context.Context, _ func(PreviousAverage)) (*StatsResponse, error) {
		cancel()
		<-refresh.Done()
		close(done)
		return nil, refresh.Err()
	})
	if !errors.Is(err, context.Canceled) || result != nil {
		t.Fatalf("abandoned request = %+v, %v", result, err)
	}
	select {
	case <-done:
	case <-time.After(3 * time.Second):
		t.Fatal("abandoned refresh kept running")
	}
}

func TestStatsCapacityAllowsFreshReads(t *testing.T) {
	service, origin, userID, _ := createPersonalUsageFixture(t, true)
	request := Request{UserID: userID, Params: relay.UserUsageDashboardParams{
		StartDate: "2026-07-01", EndDate: "2026-07-15", Granularity: "day", Timezone: "UTC",
	}}
	result, err := service.Stats(context.Background(), request)
	if err != nil || !result.Available {
		t.Fatalf("seed = %+v, %v", result, err)
	}
	for range cap(service.statsRefresh.slots) {
		service.statsRefresh.slots <- struct{}{}
	}
	result, err = service.Stats(context.Background(), request)
	if err != nil || result.CacheStatus != "fresh" {
		t.Fatalf("warm = %+v, %v", result, err)
	}
	service.statsCache = nil
	result, err = service.Stats(context.Background(), request)
	if err != nil || result.Available || result.Pending || result.Error != "unavailable" || origin.statsReadCount() != 1 {
		t.Fatalf("busy = %+v, %v", result, err)
	}
}

func TestHistoryShowsPreviousAverageBeforeSlowRefreshFinishes(t *testing.T) {
	for _, age := range []time.Duration{6 * time.Minute, 23 * time.Hour} {
		t.Run(age.String(), func(t *testing.T) {
			testHistoryPreview(t, age)
		})
	}
}

func testHistoryPreview(t *testing.T, age time.Duration) {
	service, origin, userID, clock := createPersonalUsageFixture(t, true)
	ctx := context.Background()
	at := clock()
	now := at
	service.statsCache.now = func() time.Time { return now }
	service.statsCache.store = newFakeUsageStore(service.statsCache.now)
	request := Request{UserID: userID, Params: relay.UserUsageDashboardParams{
		StartDate: "2026-07-01", EndDate: "2026-07-15", Granularity: "day", Timezone: "UTC",
	}}
	origin.stats = &relay.UserUsageDashboardStats{TotalRequests: 55, AverageDurationMs: 1250.5, Rpm: 19, Tpm: 880}
	first, err := service.Stats(ctx, request)
	if err != nil || !first.Available || first.AsOf == nil || !first.AsOf.Equal(at) {
		t.Fatalf("seed = %+v, %v", first, err)
	}
	if age < usageStatsFreshTTL+usageStatsStaleTTL {
		// Upgrades can inherit a complete entry without the new compact key.
		store := service.statsCache.store.(*fakeUsageStore)
		for key := range store.values {
			if strings.HasSuffix(key, ":average") {
				delete(store.values, key)
			}
		}
	}
	request.PreferPrevious = true
	now = at.Add(age)
	release := make(chan struct{})
	unblocked := false
	defer func() {
		if !unblocked {
			close(release)
		}
	}()
	origin.statsGate = release
	origin.stats = &relay.UserUsageDashboardStats{TotalRequests: 56, AverageDurationMs: 920.5, Rpm: 4, Tpm: 50}
	service.statsRefresh.wait = 4 * time.Second
	// The real browser can reattach to one job before its full result exists.
	for i := 0; i < 2; i++ {
		client, cancel := context.WithTimeout(ctx, 2*time.Second)
		pending, err := service.Stats(client, request)
		cancel()
		if err != nil || !pending.Pending || pending.Stats != nil || pending.Available {
			t.Fatalf("expected the previous average while Relay was still blocked, got %+v, %v", pending, err)
		}
		b, _ := json.Marshal(pending)
		var wire struct {
			Previous map[string]any `json:"previous"`
		}
		if err := json.Unmarshal(b, &wire); err != nil || len(wire.Previous) != 2 || wire.Previous["average_duration_ms"] != 1250.5 || wire.Previous["as_of"] != at.Format(time.RFC3339Nano) {
			t.Fatalf("expected only the prior average and timestamp: %s", b)
		}
	}
	close(release)
	unblocked = true
	request.PreferPrevious = false
	replaced, err := service.Stats(ctx, request)
	if err != nil || !replaced.Available || replaced.Pending || replaced.Stats.AverageDurationMs != 920.5 || !replaced.AsOf.Equal(now) || origin.statsReadCount() != 2 {
		t.Fatalf("expected one completed refresh: %+v, %v, reads %d", replaced, err, origin.statsReadCount())
	}
}

func TestStatsPreviousAverageLifetimeAndIsolation(t *testing.T) {
	service, _, userID, clock := createPersonalUsageFixture(t, true)
	ctx := context.Background()
	at := clock()
	now := at
	cache := service.statsCache
	cache.now = func() time.Time { return now }
	store := newFakeUsageStore(cache.now)
	cache.store = store
	key := poolCacheDimensions{ActorID: userID, ProviderID: 3, ProviderVersion: 4, RelayUserID: 7, BindingVersion: 5}
	base, err := cache.cacheKey(key)
	if err != nil {
		t.Fatal(err)
	}
	previous := PreviousAverage{AverageDurationMs: 23.5, AsOf: at}
	service.rememberAverage(ctx, key, previous, store.Set)
	entry := store.values[base+":average"]
	var fields map[string]any
	if len(store.values) != 1 || entry.ttl != 7*24*time.Hour || json.Unmarshal(entry.value, &fields) != nil || len(fields) != 2 {
		t.Fatalf("unexpected preview cache contents or TTL: %v, %v", fields, entry.ttl)
	}
	now = at.Add(previousAverageTTL - time.Second)
	if got, ok := service.previousAverage(ctx, key); !ok || got.AverageDurationMs != 23.5 || !got.AsOf.Equal(at) {
		t.Fatalf("last preview = %+v, %v", got, ok)
	}
	for _, change := range []func(*poolCacheDimensions){
		func(k *poolCacheDimensions) { k.ProviderID++ },
		func(k *poolCacheDimensions) { k.ProviderVersion++ },
		func(k *poolCacheDimensions) { k.ActorID++ },
		func(k *poolCacheDimensions) { k.RelayUserID++ },
		func(k *poolCacheDimensions) { k.BindingVersion++ },
	} {
		other := key
		change(&other)
		if _, ok := service.previousAverage(ctx, other); ok {
			t.Fatal("preview crossed identity or version boundaries")
		}
	}
	for _, offset := range []time.Duration{-time.Second, previousAverageTTL} {
		now = at.Add(offset)
		if _, ok := service.previousAverage(ctx, key); ok {
			t.Fatalf("preview accepted at age %s", offset)
		}
	}
	now = at.Add(7 * time.Hour)
	for _, raw := range []string{`{}`, `{"as_of":"` + at.Format(time.RFC3339Nano) + `"}`,
		`{"as_of":"` + at.Format(time.RFC3339Nano) + `","average_duration_ms":-1}`} {
		store.values[base+":average"] = fakeStoreValue{value: []byte(raw)}
		if _, ok := service.previousAverage(ctx, key); ok {
			t.Fatal("malformed preview used as a measurement")
		}
	}
}

func TestStatsPreviousNeverExtendsStaleIfError(t *testing.T) {
	service, origin, userID, clock := createPersonalUsageFixture(t, true)
	ctx := context.Background()
	now := clock()
	service.statsCache.now = func() time.Time { return now }
	service.statsCache.store = newFakeUsageStore(service.statsCache.now)
	request := Request{UserID: userID, Params: relay.UserUsageDashboardParams{
		StartDate: "2026-07-01", EndDate: "2026-07-15", Granularity: "day", Timezone: "UTC",
	}}
	if first, err := service.Stats(ctx, request); err != nil || !first.Available {
		t.Fatalf("seed = %+v, %v", first, err)
	}
	now = now.Add(2 * time.Hour)
	origin.statsErr = context.DeadlineExceeded
	got, err := service.Stats(ctx, request)
	if err != nil || got == nil || got.Available || got.Pending || got.Previous != nil || got.Stats != nil || got.Error != "timeout" {
		t.Fatalf("preview used as final result: %+v, %v", got, err)
	}
	origin.statsErr = relay.ErrUsageForbidden
	request.PreferPrevious = true
	if got, err := service.Stats(ctx, request); !errors.Is(err, relay.ErrUsageForbidden) || got != nil {
		t.Fatalf("preview used on denial: %+v, %v", got, err)
	}
}
