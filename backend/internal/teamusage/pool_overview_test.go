package teamusage

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"slices"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/internal/relay"
)

type poolTestDirectory struct {
	scope     *PoolScope
	verifyErr error
	checks    int
}

func (d *poolTestDirectory) PoolOptions(context.Context, int) ([]PoolOption, error) {
	return []PoolOption{d.scope.Pool}, nil
}
func (d *poolTestDirectory) PoolScope(_ context.Context, actorID int, groupID int64) (*PoolScope, error) {
	if actorID != 7 || groupID != d.scope.Pool.GroupID {
		return nil, ErrPoolScopeDenied
	}
	return d.scope, nil
}
func (d *poolTestDirectory) VerifyPoolScope(_ context.Context, id int, scope *PoolScope) error {
	d.checks++
	if id != 7 || scope != d.scope {
		return ErrPoolScopeDenied
	}
	return d.verifyErr
}

type poolTestRelay struct {
	relay.Provider
	rows      []relay.PoolUsageRow
	readMu    sync.Mutex
	reads     int
	breakdown func(context.Context, int64, relay.TeamMemberTrendParams) ([]relay.PoolUsageRow, error)
	trend     func(int64, *int64, relay.TeamMemberTrendParams) ([]relay.PoolTrendPoint, error)
}

func (p *poolTestRelay) PoolBreakdown(ctx context.Context, g int64, params relay.TeamMemberTrendParams) ([]relay.PoolUsageRow, error) {
	p.readMu.Lock()
	p.reads++
	p.readMu.Unlock()
	if p.breakdown != nil {
		return p.breakdown(ctx, g, params)
	}
	if g != 12 || params.StartDate != "2026-12-01" || params.EndDate != "2026-12-07" || params.Timezone != "Asia/Shanghai" {
		return nil, errors.New("wrong upstream group or time window")
	}
	return p.rows, nil
}
func (p *poolTestRelay) PoolTrend(ctx context.Context, g int64, id *int64, params relay.TeamMemberTrendParams) ([]relay.PoolTrendPoint, error) {
	return p.trend(g, id, params)
}

var weekInPool = OverviewParams{StartDate: "2026-12-01", EndDate: "2026-12-07", Granularity: "day", Timezone: "Asia/Shanghai"}

func newPoolTest() (*PoolOverview, *poolTestDirectory, *poolTestRelay) {
	p := &poolTestRelay{rows: []relay.PoolUsageRow{
		{UserID: 311, Email: "alice@test.com", TotalTokens: 300, ActualCost: 1.5},
		{UserID: 412, Email: "bob@test.com", TotalTokens: 100, ActualCost: 3.5},
		{UserID: 913, Email: "former@test.com", TotalTokens: 100, ActualCost: 5},
	}}
	d := &poolTestDirectory{scope: &PoolScope{Pool: PoolOption{GroupID: 12}, ProviderID: 1, Provider: p, Members: []PoolMember{
		{UserID: 7, RelayUserID: 311, Email: "alice@test.com", DisplayName: "Alice"},
		{UserID: 8, RelayUserID: 412, Email: "bob@test.com", DisplayName: "Bob"},
		{UserID: 9, RelayUserID: 502, Email: "new@test.com", DisplayName: "New"},
	}}}
	return NewPoolOverview(d), d, p
}
func TestPoolRankingIsScopedAndKeepsTheFullPoolDenominator(t *testing.T) {
	svc, dir, provider := newPoolTest()
	got, err := svc.Ranking(context.Background(), 7, 12, weekInPool)
	if err != nil {
		t.Fatal(err)
	}
	if len(got.Items) != 3 || got.TotalTokens != 500 || got.ActualCost != 10 || dir.checks != 1 {
		t.Fatalf("wrong pool %+v", got)
	}
	rows := map[int]PoolRankRow{}
	for _, item := range got.Items {
		rows[item.UserID] = item
	}
	if !rows[7].IsSelf || rows[7].TotalTokens != 300 || rows[8].ActualCost != 3.5 || rows[9].DisplayName != "New" || rows[9].TotalTokens != 0 {
		t.Fatalf("bad projection %+v", rows)
	}
	raw, _ := json.Marshal(got)
	if strings.Contains(string(raw), "@") || strings.Contains(string(raw), "913") || strings.Contains(string(raw), "311") {
		t.Fatalf("leaked identity %s", raw)
	}
	if _, err = svc.Ranking(context.Background(), 7, 13, weekInPool); !errors.Is(err, ErrPoolScopeDenied) || provider.reads != 1 {
		t.Fatal("another group read")
	}
	dir.verifyErr = ErrMemberSnapshotExpired
	if denied, err := svc.Ranking(context.Background(), 7, 12, weekInPool); denied != nil || !errors.Is(err, ErrMemberSnapshotExpired) || provider.reads != 1 {
		t.Fatal("cache must not bypass revocation")
	}
}

func TestPoolTrendTranslatesOnlyVisibleLocalMembers(t *testing.T) {
	svc, d, p := newPoolTest()
	calls := 0
	p.trend = func(g int64, id *int64, w relay.TeamMemberTrendParams) ([]relay.PoolTrendPoint, error) {
		calls++
		if g != 12 || w.Timezone != "Asia/Shanghai" {
			t.Fatal("lost pool or timezone")
		}
		n := int64(100)
		if id != nil {
			if *id != 412 {
				t.Errorf("not the local member's relay id: %v", id)
			}
			n = 20
		}
		return []relay.PoolTrendPoint{{Date: "2026-12-01", TotalTokens: n}}, nil
	}
	for _, id := range []int{412, -1, 913, 10000} {
		if got, err := svc.Trend(context.Background(), 7, 12, id, weekInPool); err == nil || got != nil {
			t.Errorf("unauthorized ID %d", id)
		}
	}
	for _, id := range []int{0, 8, 8} {
		got, err := svc.Trend(context.Background(), 7, 12, id, weekInPool)
		if err != nil || len(got) != 1 || got[0].TotalTokens != map[int]int64{0: 100, 8: 20}[id] {
			t.Fatalf("trend %v: %v", got, err)
		}
	}
	if calls != 2 || d.checks != 3 {
		t.Fatalf("origin reads=%d scope checks=%d", calls, d.checks)
	}
	d.verifyErr = ErrMemberSnapshotExpired
	if got, err := svc.Trend(context.Background(), 7, 12, 8, weekInPool); err == nil || got != nil {
		t.Fatal("stale result escaped")
	}
}

func TestPoolTrendRecoversTimedOutWindowAndPreservesBucketLabels(t *testing.T) {
	svc, dir, p := newPoolTest()
	var reads []relay.TeamMemberTrendParams
	whole := relay.TeamMemberTrendParams(weekInPool)
	left, right := whole, whole
	left.EndDate, right.StartDate = "2026-12-04", "2026-12-05"
	p.trend = func(group int64, id *int64, w relay.TeamMemberTrendParams) ([]relay.PoolTrendPoint, error) {
		if group != 12 || id == nil || *id != 412 {
			return nil, errors.New("wrong scope")
		}
		reads = append(reads, w)
		switch w {
		case whole:
			return nil, fmt.Errorf("read: %w", context.DeadlineExceeded)
		case left:
			return []relay.PoolTrendPoint{{Date: "2026-12-01", TotalTokens: 10, ActualCost: 1}, {Date: "2026-12-04", TotalTokens: 3, ActualCost: .75}}, nil
		case right:
			// The database labels buckets in its own time zone.
			return []relay.PoolTrendPoint{{Date: "2026-12-04", TotalTokens: 5, ActualCost: .5}, {Date: "2026-12-07", TotalTokens: 2, ActualCost: .25}}, nil
		}
		return nil, errors.New("unexpected dates")
	}
	want := []relay.PoolTrendPoint{
		{Date: "2026-12-01", TotalTokens: 10, ActualCost: 1},
		{Date: "2026-12-04", TotalTokens: 8, ActualCost: 1.25},
		{Date: "2026-12-07", TotalTokens: 2, ActualCost: .25},
	}
	for range 2 {
		got, err := svc.Trend(context.Background(), 7, 12, 8, weekInPool)
		if err != nil || !slices.Equal(got, want) {
			t.Fatalf("trend = %v, error = %v", got, err)
		}
	}
	dir.verifyErr = ErrMemberSnapshotExpired
	if got, err := svc.Trend(context.Background(), 7, 12, 8, weekInPool); got != nil || !errors.Is(err, ErrMemberSnapshotExpired) {
		t.Fatal("recovered trend bypassed scope checks")
	}
	if dir.checks != 3 || !slices.Equal(reads, []relay.TeamMemberTrendParams{whole, left, right}) {
		t.Fatalf("scope checks = %d, reads = %v", dir.checks, reads)
	}
}

func TestPoolTrendRetryAfterTwoTimeoutsSkipsTheSlowWindowOnly(t *testing.T) {
	svc, dir, p := newPoolTest()
	fullCalls, partCalls := 0, 0
	p.trend = func(_ int64, id *int64, w relay.TeamMemberTrendParams) ([]relay.PoolTrendPoint, error) {
		if id != nil {
			if *id != 412 || w != relay.TeamMemberTrendParams(weekInPool) {
				return nil, errors.New("unexpected member read")
			}
			return []relay.PoolTrendPoint{}, nil
		}
		if w == relay.TeamMemberTrendParams(weekInPool) {
			fullCalls++
			return nil, context.DeadlineExceeded
		}
		partCalls++
		if partCalls == 2 {
			return nil, context.DeadlineExceeded
		}
		return []relay.PoolTrendPoint{{Date: w.StartDate, TotalTokens: int64(partCalls)}}, nil
	}
	ctx := context.Background()
	if got, err := svc.Trend(ctx, 7, 12, 0, weekInPool); got != nil || !errors.Is(err, context.DeadlineExceeded) {
		t.Fatalf("partial result %v, error %v", got, err)
	}
	if got, err := svc.Trend(ctx, 7, 12, 8, weekInPool); err != nil || got == nil || len(got) != 0 {
		t.Fatalf("member affected by pool timeout: %v, %v", got, err)
	}
	for range 2 {
		got, err := svc.Trend(ctx, 7, 12, 0, weekInPool)
		if err != nil || len(got) != 2 || got[0].TotalTokens != 3 || got[1].TotalTokens != 4 {
			t.Fatalf("did not refresh both parts: %v, %v", got, err)
		}
	}
	if fullCalls != 1 || partCalls != 4 || dir.checks != 3 {
		t.Fatalf("whole = %d, parts = %d, scope checks = %d", fullCalls, partCalls, dir.checks)
	}
}

func TestPoolTimeoutDoesNotChangeUnsafeWindows(t *testing.T) {
	for _, window := range []OverviewParams{
		{StartDate: "2026-12-01", EndDate: "2026-12-01", Granularity: "hour", Timezone: "Asia/Shanghai"},
		{StartDate: "2026-03-08", EndDate: "2026-03-09", Granularity: "day", Timezone: "America/New_York"},
		{StartDate: "2026-11-01", EndDate: "2026-11-02", Granularity: "day", Timezone: "America/New_York"},
	} {
		t.Run(window.StartDate, func(t *testing.T) {
			svc, _, p := newPoolTest()
			p.breakdown = func(_ context.Context, _ int64, w relay.TeamMemberTrendParams) ([]relay.PoolUsageRow, error) {
				if w != relay.TeamMemberTrendParams(window) {
					return nil, errors.New("changed the requested interval")
				}
				if p.reads == 1 {
					return nil, context.DeadlineExceeded
				}
				return p.rows, nil
			}
			got, err := svc.Ranking(context.Background(), 7, 12, window)
			if err != nil || got.TotalTokens != 500 || p.reads != 2 {
				t.Fatalf("ranking = %v, reads = %d, error = %v", got, p.reads, err)
			}
		})
	}
}

func TestPoolNoRecoveryOnNonTimeoutOrMixedError(t *testing.T) {
	for _, failure := range []error{
		ErrPoolScopeDenied, context.Canceled, errors.New("bad data"),
		errors.Join(context.DeadlineExceeded, ErrMemberSnapshotExpired),
	} {
		svc, _, p := newPoolTest()
		p.breakdown = func(_ context.Context, _ int64, w relay.TeamMemberTrendParams) ([]relay.PoolUsageRow, error) {
			if w != relay.TeamMemberTrendParams(weekInPool) {
				return nil, errors.New("unexpected split")
			}
			return nil, failure
		}
		for range 2 {
			if got, err := svc.Ranking(context.Background(), 7, 12, weekInPool); got != nil || !errors.Is(err, failure) {
				t.Fatalf("ranking = %v, error = %v, expected %v", got, err, failure)
			}
		}
		if p.reads != 2 {
			t.Fatalf("unexpected retries for %v: %d", failure, p.reads)
		}
	}
}

func TestPoolRankingAbandonmentStopsRecovery(t *testing.T) {
	svc, _, p := newPoolTest()
	started, stopped := make(chan struct{}), make(chan struct{})
	p.breakdown = func(ctx context.Context, _ int64, w relay.TeamMemberTrendParams) ([]relay.PoolUsageRow, error) {
		if w == relay.TeamMemberTrendParams(weekInPool) {
			return nil, context.DeadlineExceeded
		}
		if w.StartDate != weekInPool.StartDate {
			t.Error("read a second part after the last waiter left")
			return nil, context.Canceled
		}
		close(started)
		<-ctx.Done()
		close(stopped)
		return p.rows, nil
	}
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	done := make(chan error, 1)
	go func() {
		_, err := svc.Ranking(ctx, 7, 12, weekInPool)
		done <- err
	}()
	select {
	case <-started:
	case <-time.After(3 * time.Second):
		t.Fatal("recovery did not start")
	}
	cancel()
	select {
	case <-stopped:
	case <-time.After(3 * time.Second):
		t.Fatal("recovery outlived its waiter")
	}
	if err := <-done; !errors.Is(err, context.Canceled) {
		t.Fatalf("canceled read returned %v", err)
	}
}

func TestPoolRankingRejectsOverflowInCompletedSeries(t *testing.T) {
	svc, _, p := newPoolTest()
	fullPoolPage(p)
	p.trend = func(_ int64, id *int64, _ relay.TeamMemberTrendParams) ([]relay.PoolTrendPoint, error) {
		if id != nil {
			return []relay.PoolTrendPoint{}, nil
		}
		return []relay.PoolTrendPoint{
			{Date: "2026-12-01", TotalTokens: 1500, ActualCost: math.MaxFloat64},
			{Date: "2026-12-02", TotalTokens: 1000, ActualCost: math.MaxFloat64},
		}, nil
	}
	if got, err := svc.Ranking(context.Background(), 7, 12, weekInPool); got != nil || err == nil {
		t.Fatalf("completion accepted overflow: %+v", got)
	}
}

func fullPoolPage(p *poolTestRelay) {
	// 197 additional users had traffic in the pool. None are visible today.
	for i := int64(1); i <= 197; i++ {
		p.rows = append(p.rows, relay.PoolUsageRow{UserID: 1000 + i, TotalTokens: 1, ActualCost: 1})
	}
}

func TestPoolRankingRecoversWithFullPageInOnePart(t *testing.T) {
	svc, dir, p := newPoolTest()
	fullPoolPage(p)
	whole := relay.TeamMemberTrendParams(weekInPool)
	left, right := whole, whole
	left.EndDate, right.StartDate = "2026-12-04", "2026-12-05"
	p.breakdown = func(_ context.Context, group int64, w relay.TeamMemberTrendParams) ([]relay.PoolUsageRow, error) {
		if group != 12 {
			return nil, errors.New("wrong group")
		}
		switch w {
		case whole:
			return nil, fmt.Errorf("read: %w", context.DeadlineExceeded)
		case left:
			return p.rows, nil
		case right:
			return []relay.PoolUsageRow{
				p.rows[0], p.rows[2], // include a former member only in the denominator
				{UserID: 502, Email: dir.scope.Members[2].Email, TotalTokens: 7, ActualCost: 2},
			}, nil
		default:
			return nil, errors.New("wrong dates")
		}
	}
	p.trend = func(group int64, id *int64, w relay.TeamMemberTrendParams) ([]relay.PoolTrendPoint, error) {
		if group != 12 {
			return nil, errors.New("wrong group")
		}
		if w == whole && id == nil {
			return []relay.PoolTrendPoint{{TotalTokens: 1407, ActualCost: 228.5}}, nil
		}
		if w == left && id == nil {
			return []relay.PoolTrendPoint{{TotalTokens: 1000, ActualCost: 220}}, nil
		}
		if w == left && id != nil && *id == 502 {
			return []relay.PoolTrendPoint{{TotalTokens: 31, ActualCost: .75}}, nil
		}
		return nil, errors.New("completion escaped its part")
	}
	ctx := context.Background()
	// A cached full-window total must not be used to complete a subwindow.
	if _, err := svc.Trend(ctx, 7, 12, 0, weekInPool); err != nil {
		t.Fatal(err)
	}
	for range 2 {
		got, err := svc.Ranking(ctx, 7, 12, weekInPool)
		if err != nil {
			t.Fatal(err)
		}
		if got.TotalTokens != 1407 || got.ActualCost != 228.5 || len(got.Items) != 3 ||
			got.Items[0].TotalTokens != 600 || !got.Items[0].IsSelf || got.Items[1].TotalTokens != 100 ||
			got.Items[2].TotalTokens != 38 || got.Items[2].ActualCost != 2.75 {
			t.Fatalf("wrong merged ranking: %+v", got)
		}
	}
	dir.verifyErr = ErrMemberSnapshotExpired
	if got, err := svc.Ranking(ctx, 7, 12, weekInPool); got != nil || !errors.Is(err, ErrMemberSnapshotExpired) {
		t.Fatal("recovered ranking bypassed scope checks")
	}
	if p.reads != 3 || dir.checks != 4 {
		t.Fatalf("breakdown reads = %d, scope checks = %d", p.reads, dir.checks)
	}
}

func TestPoolFullRankingCompletesOnlyMissingMembers(t *testing.T) {
	svc, d, p := newPoolTest()
	fullPoolPage(p)
	d.scope.Members = append(d.scope.Members, PoolMember{UserID: 10, RelayUserID: 503, DisplayName: "No traffic", Email: "none@example.org"})
	var mu sync.Mutex
	calls := map[int64]int{}
	p.trend = func(g int64, id *int64, w relay.TeamMemberTrendParams) ([]relay.PoolTrendPoint, error) {
		if g != 12 || w != relay.TeamMemberTrendParams(weekInPool) {
			return nil, errors.New("incorrect pool or window")
		}
		var key int64
		if id != nil {
			key = *id
		}
		mu.Lock()
		calls[key]++
		mu.Unlock()
		switch key {
		case 0:
			return []relay.PoolTrendPoint{{Date: "2026-12-01", TotalTokens: 900, ActualCost: 120}, {Date: "2026-12-02", TotalTokens: 100, ActualCost: 100}}, nil
		case 502:
			return []relay.PoolTrendPoint{{Date: "2026-12-02", TotalTokens: 51, ActualCost: 0.5}, {Date: "2026-12-03", TotalTokens: 10, ActualCost: 0.25}}, nil
		case 503:
			return []relay.PoolTrendPoint{}, nil
		default:
			return nil, errors.New("unexpected identity")
		}
	}
	ctx := context.Background()
	// The chart can load before the ranking. Both should reuse the same series.
	if _, err := svc.Trend(ctx, 7, 12, 0, weekInPool); err != nil {
		t.Fatal(err)
	}
	got, err := svc.Ranking(ctx, 7, 12, weekInPool)
	if err != nil {
		t.Fatal(err)
	}
	if len(got.Items) != 4 || got.TotalTokens != 1000 || got.ActualCost != 220 || got.Items[0].TotalTokens != 300 || got.Items[2].TotalTokens != 61 || got.Items[2].ActualCost != 0.75 || got.Items[3].TotalTokens != 0 {
		t.Fatalf("truncated or misattributed ranking: %+v", got)
	}
	if _, err := svc.Trend(ctx, 7, 12, 9, weekInPool); err != nil {
		t.Fatal(err)
	}
	d.verifyErr = ErrMemberSnapshotExpired
	if got, err := svc.Ranking(ctx, 7, 12, weekInPool); got != nil || !errors.Is(err, ErrMemberSnapshotExpired) {
		t.Fatal("revoked ranking escaped from cache")
	}
	if got, err := svc.Ranking(ctx, 7, 13, weekInPool); got != nil || !errors.Is(err, ErrPoolScopeDenied) {
		t.Fatal("wrong pool escaped from cache")
	}
	if d.checks != 4 || p.reads != 1 || len(calls) != 3 || calls[0] != 1 || calls[502] != 1 || calls[503] != 1 {
		t.Fatalf("checks=%d reads=%d calls=%v", d.checks, p.reads, calls)
	}
}

func TestPoolFullRankingRejectsUnreliableTotals(t *testing.T) {
	upstream := errors.New("missing trend")
	for _, tc := range []struct {
		name               string
		totals             []relay.PoolTrendPoint
		poolErr, memberErr error
	}{
		{"pool unavailable", nil, upstream, nil},
		{"pool inexplicably empty", []relay.PoolTrendPoint{}, nil, nil},
		{"member unavailable", []relay.PoolTrendPoint{{TotalTokens: 1500, ActualCost: 300}}, nil, upstream},
		{"pool older than first page", []relay.PoolTrendPoint{{TotalTokens: 696, ActualCost: 300}}, nil, nil},
		{"pool older than completed member", []relay.PoolTrendPoint{{TotalTokens: 1500, ActualCost: 207}}, nil, nil},
	} {
		t.Run(tc.name, func(t *testing.T) {
			svc, _, p := newPoolTest()
			fullPoolPage(p)
			p.trend = func(_ int64, id *int64, _ relay.TeamMemberTrendParams) ([]relay.PoolTrendPoint, error) {
				if id == nil {
					return tc.totals, tc.poolErr
				}
				return []relay.PoolTrendPoint{{TotalTokens: 5, ActualCost: 0.5}}, tc.memberErr
			}
			got, err := svc.Ranking(context.Background(), 7, 12, weekInPool)
			if got != nil || err == nil {
				t.Fatalf("published invalid full ranking %+v", got)
			}
			if (tc.memberErr != nil || tc.poolErr != nil) && !errors.Is(err, upstream) {
				t.Fatalf("missing upstream error %v", err)
			}
		})
	}
}

func TestPoolFullRankingBoundsMemberReads(t *testing.T) {
	svc, dir, p := newPoolTest()
	fullPoolPage(p)
	// Nine missing members share three workers.
	for i := 0; i < 8; i++ {
		dir.scope.Members = append(dir.scope.Members, PoolMember{UserID: 20 + i, RelayUserID: 600 + int64(i)})
	}
	var active, reads atomic.Int32
	entered, release := make(chan struct{}, 9), make(chan struct{})
	p.trend = func(_ int64, id *int64, _ relay.TeamMemberTrendParams) ([]relay.PoolTrendPoint, error) {
		if id == nil {
			return []relay.PoolTrendPoint{{TotalTokens: 1000, ActualCost: 300}}, nil
		}
		reads.Add(1)
		defer active.Add(-1)
		if active.Add(1) > 3 {
			return nil, errors.New("too many concurrent member reads")
		}
		entered <- struct{}{}
		<-release
		return []relay.PoolTrendPoint{{TotalTokens: 5, ActualCost: 0.25}}, nil
	}
	done := make(chan error, 1)
	go func() {
		_, err := svc.Ranking(context.Background(), 7, 12, weekInPool)
		done <- err
	}()
	timer := time.NewTimer(3 * time.Second)
	defer timer.Stop()
	for range 3 {
		select {
		case <-entered:
		case <-timer.C:
			close(release)
			t.Fatal("three member reads did not start")
		}
	}
	close(release)
	if err := <-done; err != nil || reads.Load() != 9 {
		t.Fatalf("reads=%d err=%v", reads.Load(), err)
	}
}
