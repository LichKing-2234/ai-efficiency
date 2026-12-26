package personalusage

import (
	"context"
	"errors"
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
	pending, err := g.read(context.Background(), key, func(ctx context.Context) (*StatsResponse, error) {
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
		result, err := g.read(context.Background(), other, func(context.Context) (*StatsResponse, error) {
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
	result, err := g.read(ctx, poolCacheDimensions{}, func(refresh context.Context) (*StatsResponse, error) {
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
