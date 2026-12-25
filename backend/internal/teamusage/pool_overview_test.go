package teamusage

import (
	"context"
	"encoding/json"
	"errors"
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
	rows  []relay.PoolUsageRow
	reads int
	trend func(int64, *int64, relay.TeamMemberTrendParams) ([]relay.PoolTrendPoint, error)
}

func (p *poolTestRelay) PoolBreakdown(ctx context.Context, g int64, params relay.TeamMemberTrendParams) ([]relay.PoolUsageRow, error) {
	p.reads++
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

func fullPoolPage(p *poolTestRelay) {
	// 197 additional users had traffic in the pool. None are visible today.
	for i := int64(1); i <= 197; i++ {
		p.rows = append(p.rows, relay.PoolUsageRow{UserID: 1000 + i, TotalTokens: 1, ActualCost: 1})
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
