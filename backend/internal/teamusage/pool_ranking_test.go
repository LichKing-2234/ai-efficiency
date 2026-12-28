package teamusage

import (
	"context"
	"errors"
	"sync/atomic"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/internal/relay"
)

func TestLongPoolRankingSharesConcurrentHalvesAndCompletesEachTopPage(t *testing.T) {
	svc, dir, p := newPoolTest()
	fullPoolPage(p)
	window := weekInPool
	window.EndDate = "2026-12-30"
	left, right := relay.TeamMemberTrendParams(window), relay.TeamMemberTrendParams(window)
	left.EndDate, right.StartDate = "2026-12-15", "2026-12-16"
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	started := make(chan struct{})
	var arrivals atomic.Int32
	p.breakdown = func(readCtx context.Context, group int64, w relay.TeamMemberTrendParams) ([]relay.PoolUsageRow, error) {
		if group != 12 || (w != left && w != right) {
			return nil, errors.New("unexpected group or dates")
		}
		if arrivals.Add(1) == 2 {
			close(started)
		}
		select {
		case <-started:
		case <-readCtx.Done():
			return nil, readCtx.Err()
		}
		if w == left {
			return p.rows, nil
		}
		return p.rows[:3], nil
	}
	p.trend = func(group int64, id *int64, w relay.TeamMemberTrendParams) ([]relay.PoolTrendPoint, error) {
		if group == 12 && w == left {
			if id == nil {
				return []relay.PoolTrendPoint{{TotalTokens: 1000, ActualCost: 220}}, nil
			}
			if *id == 502 {
				return []relay.PoolTrendPoint{{TotalTokens: 31, ActualCost: .75}}, nil
			}
		}
		return nil, errors.New("trend escaped truncated half")
	}
	for range 2 {
		got, err := svc.Ranking(ctx, 7, 12, window)
		if err != nil || got.TotalTokens != 1500 || got.ActualCost != 230 || len(got.Items) != 3 ||
			!got.Items[0].IsSelf || got.Items[0].TotalTokens != 600 || got.Items[1].TotalTokens != 200 ||
			got.Items[2].TotalTokens != 31 || got.Items[2].ActualCost != .75 {
			t.Fatalf("ranking = %+v, error = %v", got, err)
		}
	}
	if half, err := svc.Ranking(ctx, 7, 12, OverviewParams(right)); err != nil || half.TotalTokens != 500 {
		t.Fatalf("right half = %+v, error = %v", half, err)
	}
	dir.verifyErr = ErrMemberSnapshotExpired
	if got, err := svc.Ranking(ctx, 7, 12, window); got != nil || !errors.Is(err, dir.verifyErr) {
		t.Fatalf("revoked rank = %+v, error = %v", got, err)
	}
	if p.reads != 2 || dir.checks != 4 {
		t.Fatalf("reads = %d, scope checks = %d", p.reads, dir.checks)
	}
}

func TestLongPoolRankingFailureCancelsOtherHalf(t *testing.T) {
	svc, dir, p := newPoolTest()
	w := weekInPool
	w.EndDate = "2026-12-29"
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	started, stopped := make(chan struct{}), make(chan struct{})
	var fail atomic.Bool
	fail.Store(true)
	p.breakdown = func(readCtx context.Context, _ int64, part relay.TeamMemberTrendParams) ([]relay.PoolUsageRow, error) {
		if !fail.Load() {
			return p.rows, nil
		}
		switch {
		case part.StartDate == w.StartDate && part.EndDate == "2026-12-15":
			close(started)
			<-readCtx.Done()
			close(stopped)
			return nil, readCtx.Err()
		case part.StartDate == "2026-12-16" && part.EndDate == w.EndDate:
			select {
			case <-started:
				return nil, ErrPoolScopeDenied
			case <-readCtx.Done():
				return nil, readCtx.Err()
			}
		}
		return nil, errors.New("unexpected range")
	}
	if got, err := svc.Ranking(ctx, 7, 12, w); got != nil || !errors.Is(err, ErrPoolScopeDenied) {
		t.Fatalf("partial rank = %v, error = %v", got, err)
	}
	select {
	case <-stopped:
	case <-ctx.Done():
		t.Fatal("other read was not canceled")
	}
	fail.Store(false)
	if got, err := svc.Ranking(ctx, 7, 12, w); err != nil || got.TotalTokens != 1000 || p.reads != 4 || dir.checks != 1 {
		t.Fatalf("retry = %v, error = %v, reads = %d, scope checks = %d", got, err, p.reads, dir.checks)
	}
}

func TestLongPoolRankingPreservesUnsafeMidnights(t *testing.T) {
	for _, w := range []OverviewParams{
		{StartDate: "2026-02-22", EndDate: "2026-03-23", Granularity: "day", Timezone: "America/New_York"},
		{StartDate: "2026-10-18", EndDate: "2026-11-16", Granularity: "day", Timezone: "America/New_York"},
	} {
		svc, _, p := newPoolTest()
		p.breakdown = func(_ context.Context, _ int64, part relay.TeamMemberTrendParams) ([]relay.PoolUsageRow, error) {
			if part != relay.TeamMemberTrendParams(w) {
				return nil, errors.New("partial day at daylight saving transition")
			}
			return p.rows, nil
		}
		if got, err := svc.Ranking(t.Context(), 7, 12, w); err != nil || got.TotalTokens != 500 || p.reads != 1 {
			t.Fatalf("window = %+v, rank = %v, error = %v, reads = %d", w, got, err, p.reads)
		}
	}
}

func TestLongPoolRankingDoesNotRetryBothTimeoutsAtOnce(t *testing.T) {
	svc, _, p := newPoolTest()
	w := weekInPool
	w.EndDate = "2026-12-30"
	var started, retrying atomic.Int32
	both := make(chan struct{})
	p.breakdown = func(ctx context.Context, _ int64, part relay.TeamMemberTrendParams) ([]relay.PoolUsageRow, error) {
		if !(part.EndDate == "2026-12-15" && part.StartDate == w.StartDate ||
			part.StartDate == "2026-12-16" && part.EndDate == w.EndDate) {
			return nil, errors.New("recovery split the window twice")
		}
		if n := started.Add(1); n <= 2 {
			if n == 2 {
				close(both)
			}
			select {
			case <-both:
				return nil, context.DeadlineExceeded
			case <-ctx.Done():
				return nil, ctx.Err()
			}
		}
		defer retrying.Add(-1)
		if retrying.Add(1) > 1 {
			return nil, errors.New("overlapping recovery reads")
		}
		select {
		case <-time.After(5 * time.Millisecond):
			return p.rows, nil
		case <-ctx.Done():
			return nil, ctx.Err()
		}
	}
	ctx, cancel := context.WithTimeout(t.Context(), 3*time.Second)
	defer cancel()
	for range 2 {
		got, err := svc.Ranking(ctx, 7, 12, w)
		if err != nil || got.TotalTokens != 1000 || got.ActualCost != 20 || p.reads != 4 {
			t.Fatalf("ranking = %v, error = %v, reads = %d", got, err, p.reads)
		}
	}
}

func TestPoolLateTimeoutHintCannotReplaceSuccessfulHalf(t *testing.T) {
	var reads poolReads[int]
	reads.remember("left", []int{42}, false)
	reads.remember("left", nil, true)
	got, err := reads.read(t.Context(), "left", make(chan struct{}, 1), func(context.Context, bool) ([]int, error) {
		return nil, errors.New("successful half was discarded")
	})
	if err != nil || len(got) != 1 || got[0] != 42 {
		t.Fatalf("late timeout replaced measurement: %v, %v", got, err)
	}
}

func TestPoolFullTrendAndLongRankingShareTheInitialHeadStart(t *testing.T) {
	svc, _, p := newPoolTest()
	w := weekInPool
	w.EndDate = "2026-12-30"
	req, err := svc.request(t.Context(), 7, 12, w)
	if err != nil {
		t.Fatal(err)
	}
	started := make(chan struct{})
	var active atomic.Int32
	var first atomic.Bool
	measure := func() error {
		defer active.Add(-1)
		if active.Add(1) != 1 {
			return errors.New("concurrent reads on a fast single-reader pool")
		}
		if first.CompareAndSwap(false, true) {
			close(started)
		}
		time.Sleep(30 * time.Millisecond)
		return nil
	}
	p.breakdown = func(context.Context, int64, relay.TeamMemberTrendParams) ([]relay.PoolUsageRow, error) {
		return p.rows, measure()
	}
	p.trend = func(int64, *int64, relay.TeamMemberTrendParams) ([]relay.PoolTrendPoint, error) {
		return []relay.PoolTrendPoint{{TotalTokens: 1000}}, measure()
	}
	ctx, cancel := context.WithTimeout(t.Context(), 3*time.Second)
	defer cancel()
	done := make(chan error, 1)
	go func() {
		_, err := svc.Ranking(ctx, 7, 12, w)
		done <- err
	}()
	select {
	case <-started:
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	_, trendErr := svc.points(ctx, req, 0)
	if rankErr := <-done; rankErr != nil || trendErr != nil {
		t.Fatalf("ranking error = %v, trend error = %v", rankErr, trendErr)
	}
}
