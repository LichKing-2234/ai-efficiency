package personalusage

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/internal/relay"
)

type auxTestValue struct {
	Label string `json:"label"`
}

func newTestAuxCache(t *testing.T, store *fakeUsageStore, now func() time.Time) *auxCache[auxTestValue] {
	t.Helper()
	cache := newAuxCache[auxTestValue](store, "test-aux", "group-quotas", time.Minute, 10*time.Minute, now, nil)
	if cache == nil {
		t.Fatal("newAuxCache() = nil")
	}
	return cache
}

func TestAuxCacheServesFreshValueWithoutLoading(t *testing.T) {
	now := time.Date(2026, 11, 30, 8, 0, 0, 0, time.UTC)
	store := newFakeUsageStore(func() time.Time { return now })
	cache := newTestAuxCache(t, store, func() time.Time { return now })

	loads := 0
	load := func(context.Context) (auxTestValue, error) {
		loads++
		return auxTestValue{Label: "first"}, nil
	}
	first, err := cache.GetOrLoad(context.Background(), map[string]string{"user": "1"}, load)
	if err != nil {
		t.Fatalf("GetOrLoad() error = %v", err)
	}
	if first.CacheStatus != "miss" || first.Value.Label != "first" {
		t.Fatalf("first = %+v, want a miss", first)
	}

	second, err := cache.GetOrLoad(context.Background(), map[string]string{"user": "1"}, load)
	if err != nil {
		t.Fatalf("GetOrLoad() error = %v", err)
	}
	if second.CacheStatus != "fresh" || loads != 1 {
		t.Fatalf("second = %+v loads = %d, want one fresh hit", second, loads)
	}
}

func TestAuxCacheServesStaleValueWhenRefreshFails(t *testing.T) {
	now := time.Date(2026, 11, 30, 8, 0, 0, 0, time.UTC)
	clock := now
	store := newFakeUsageStore(func() time.Time { return clock })
	cache := newTestAuxCache(t, store, func() time.Time { return clock })
	dims := map[string]string{"user": "1"}

	if _, err := cache.GetOrLoad(context.Background(), dims, func(context.Context) (auxTestValue, error) {
		return auxTestValue{Label: "complete"}, nil
	}); err != nil {
		t.Fatalf("warm GetOrLoad() error = %v", err)
	}

	// Past the fresh window but inside the stale window.
	clock = now.Add(2 * time.Minute)
	stale, err := cache.GetOrLoad(context.Background(), dims, func(context.Context) (auxTestValue, error) {
		return auxTestValue{}, errors.New("relay timeout")
	})
	if err != nil {
		t.Fatalf("GetOrLoad() error = %v, want stale fallback", err)
	}
	if stale.CacheStatus != "stale" || stale.Value.Label != "complete" {
		t.Fatalf("stale = %+v, want the complete stale generation", stale)
	}
}

func TestAuxCacheRejectsStaleOnAuthoritativeErrors(t *testing.T) {
	now := time.Date(2026, 11, 30, 8, 0, 0, 0, time.UTC)
	clock := func() time.Time { return now }
	cache := newTestAuxCache(t, newFakeUsageStore(clock), clock)
	ctx := context.Background()
	if _, err := cache.GetOrLoad(ctx, "key", func(context.Context) (auxTestValue, error) {
		return auxTestValue{Label: "complete"}, nil
	}); err != nil {
		t.Fatal(err)
	}
	now = now.Add(2 * time.Minute)
	for _, failure := range []error{relay.ErrInvalidCredentials, relay.ErrUsageForbidden, relay.ErrExtraVerificationRequired, relay.ErrUsageOriginIdentityMismatch, ErrConfiguration, context.Canceled} {
		if _, err := cache.GetOrLoad(ctx, "key", func(context.Context) (auxTestValue, error) {
			return auxTestValue{}, failure
		}); !errors.Is(err, failure) {
			t.Errorf("want %v, got %v", failure, err)
		}
	}
}

func TestAuxCacheFailsAfterStaleWindow(t *testing.T) {
	now := time.Date(2026, 11, 30, 8, 0, 0, 0, time.UTC)
	clock := now
	store := newFakeUsageStore(func() time.Time { return clock })
	cache := newTestAuxCache(t, store, func() time.Time { return clock })
	dims := map[string]string{"user": "1"}

	if _, err := cache.GetOrLoad(context.Background(), dims, func(context.Context) (auxTestValue, error) {
		return auxTestValue{Label: "complete"}, nil
	}); err != nil {
		t.Fatalf("warm GetOrLoad() error = %v", err)
	}

	clock = now.Add(11 * time.Minute)
	if _, err := cache.GetOrLoad(context.Background(), dims, func(context.Context) (auxTestValue, error) {
		return auxTestValue{}, errors.New("relay timeout")
	}); err == nil {
		t.Fatal("GetOrLoad() error = nil, want the refresh failure once stale is unusable")
	}
}

func TestAuxCacheIsolatesKeysByDimensions(t *testing.T) {
	now := time.Date(2026, 11, 30, 8, 0, 0, 0, time.UTC)
	store := newFakeUsageStore(func() time.Time { return now })
	cache := newTestAuxCache(t, store, func() time.Time { return now })

	loads := 0
	load := func(context.Context) (auxTestValue, error) {
		loads++
		return auxTestValue{Label: "value"}, nil
	}
	if _, err := cache.GetOrLoad(context.Background(), map[string]string{"timezone": "Asia/Shanghai"}, load); err != nil {
		t.Fatalf("GetOrLoad() error = %v", err)
	}
	if _, err := cache.GetOrLoad(context.Background(), map[string]string{"timezone": "America/Los_Angeles"}, load); err != nil {
		t.Fatalf("GetOrLoad() error = %v", err)
	}
	if loads != 2 {
		t.Fatalf("loads = %d, want one load per dimension set", loads)
	}
}

func TestAuxCacheSharesOneFlightAcrossCallers(t *testing.T) {
	now := time.Date(2026, 11, 30, 8, 0, 0, 0, time.UTC)
	store := newFakeUsageStore(func() time.Time { return now })
	cache := newTestAuxCache(t, store, func() time.Time { return now })

	loads := 0
	started := make(chan struct{})
	load := func(context.Context) (auxTestValue, error) {
		loads++
		close(started)
		time.Sleep(50 * time.Millisecond)
		return auxTestValue{Label: "shared"}, nil
	}

	const callers = 5
	results := make(chan error, callers)
	for i := 0; i < callers; i++ {
		go func() {
			value, err := cache.GetOrLoad(context.Background(), map[string]string{"user": "1"}, load)
			if err == nil && value.Value.Label != "shared" {
				err = errors.New("unexpected value")
			}
			results <- err
		}()
	}
	for i := 0; i < callers; i++ {
		if err := <-results; err != nil {
			t.Fatalf("concurrent GetOrLoad() error = %v", err)
		}
	}
	if loads != 1 {
		t.Fatalf("loads = %d, want a single shared flight", loads)
	}
}
