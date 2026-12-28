package teamusage

import (
	"context"
	"errors"
	"fmt"
	"slices"
	"strings"
	"sync"
	"time"

	"github.com/ai-efficiency/backend/internal/readcache"
	"github.com/ai-efficiency/backend/internal/relay"
)

type poolAccess interface {
	PoolOptions(context.Context, int) ([]PoolOption, error)
	PoolScope(context.Context, int, int64) (*PoolScope, error)
	VerifyPoolScope(context.Context, int, *PoolScope) error
}

// PoolOverview shares only the upstream measurements. Membership checks
// and the projection from Relay identities to local names run per caller.
type PoolOverview struct {
	access    poolAccess
	breakdown poolReads[poolPart[relay.PoolUsageRow]]
	series    poolReads[relay.PoolTrendPoint]
	slots     chan struct{}
	turns     sync.Map // (provider, pool) -> next opportunity to start a wide read or retry
}

func NewPoolOverview(access poolAccess) *PoolOverview {
	return &PoolOverview{access: access, slots: make(chan struct{}, 6)}
}
func (s *PoolOverview) Options(ctx context.Context, actor int) ([]PoolOption, error) {
	return s.access.PoolOptions(ctx, actor)
}

type poolReads[T any] struct {
	mu     sync.Mutex
	values map[string]poolEntry[T]
	flight readcache.FlightGroup[[]T]
}
type poolEntry[T any] struct {
	values    []T
	until     time.Time
	splitNext bool
}

func (c *poolReads[T]) read(ctx context.Context, key string, slots chan struct{}, load func(ctx context.Context, splitFirst bool) ([]T, error)) ([]T, error) {
	return c.flight.Do(ctx, key, poolReadBudget, func(ctx context.Context) ([]T, error) {
		c.mu.Lock()
		hit := c.values[key]
		c.mu.Unlock()
		fresh := time.Now().Before(hit.until)
		if fresh && !hit.splitNext {
			return hit.values, nil
		}
		select {
		case slots <- struct{}{}:
			defer func() { <-slots }()
		case <-ctx.Done():
			return nil, ctx.Err()
		}
		values, err := load(ctx, fresh && hit.splitNext)
		if err == nil {
			err = ctx.Err()
		}
		if err != nil && (ctx.Err() == context.Canceled || !poolReadTimeout(err)) {
			return nil, err
		}
		// A timeout stores only a query strategy for the next attempt.
		// Never serve an error or a partial measurement as a cache hit.
		if err != nil {
			values = nil
		} else if values == nil {
			values = []T{}
		}
		c.remember(key, values, err != nil)
		return values, err
	})
}

func (c *poolReads[T]) remember(key string, values []T, splitNext bool) {
	c.mu.Lock()
	defer c.mu.Unlock()
	now := time.Now()
	if c.values == nil {
		c.values = make(map[string]poolEntry[T])
	}
	if len(c.values) >= 512 {
		for k, v := range c.values {
			if !now.Before(v.until) {
				delete(c.values, k)
			}
		}
	}
	// A late timeout must not replace a successful shared measurement.
	if current := c.values[key]; splitNext && !current.splitNext && now.Before(current.until) {
		return
	}
	if _, exists := c.values[key]; exists || len(c.values) < 512 {
		c.values[key] = poolEntry[T]{values: values, until: now.Add(time.Minute), splitNext: splitNext}
	}
}

type PoolRanking struct {
	Items       []PoolRankRow `json:"items"`
	TotalTokens int64         `json:"total_tokens"`
	ActualCost  float64       `json:"actual_cost"`
}
type PoolRankRow struct {
	UserID      int     `json:"user_id"`
	DisplayName string  `json:"display_name"`
	IsSelf      bool    `json:"is_self"`
	TotalTokens int64   `json:"total_tokens"`
	ActualCost  float64 `json:"actual_cost"`
}
type poolRequest struct {
	scope  *PoolScope
	reader relay.PoolUsageReader
	params relay.TeamMemberTrendParams
}

func (r *poolRequest) key() string {
	w := r.params
	return fmt.Sprintf("%d/%d/%d/%s/%s/%s/%s", r.scope.ProviderID, r.scope.ProviderVersion, r.scope.Pool.GroupID, w.StartDate, w.EndDate, w.Granularity, w.Timezone)
}

func (s *PoolOverview) request(ctx context.Context, actor int, groupID int64, params OverviewParams) (*poolRequest, error) {
	w, err := normalizeOverviewParams(params)
	if err != nil {
		return nil, err
	}
	start, _ := time.Parse(time.DateOnly, w.StartDate)
	if groupID <= 0 || w.EndDate > start.AddDate(0, 0, 29).Format(time.DateOnly) || w.Granularity == "hour" && w.StartDate != w.EndDate {
		return nil, ErrInvalidOverviewParams
	}
	scope, err := s.access.PoolScope(ctx, actor, groupID)
	if err != nil {
		return nil, err
	}
	if scope == nil || scope.Pool.GroupID != groupID || len(scope.Members) == 0 {
		return nil, ErrPoolScopeDenied
	}
	reader, ok := scope.Provider.(relay.PoolUsageReader)
	if !ok {
		return nil, ErrProviderUnsupported
	}
	return &poolRequest{scope, reader, relay.TeamMemberTrendParams(w)}, nil
}

func (s *PoolOverview) Ranking(ctx context.Context, actor int, groupID int64, params OverviewParams) (*PoolRanking, error) {
	ctx, cancel := context.WithTimeout(ctx, 35*time.Second)
	defer cancel()
	req, err := s.request(ctx, actor, groupID, params)
	if err != nil {
		return nil, err
	}
	parts, err := s.rankingParts(ctx, *req)
	if err != nil {
		return nil, err
	}
	// Complete each top page in its own window before adding results.
	// Membership and row order are fixed by this caller's scope.
	var result *PoolRanking
	for _, part := range parts {
		sub := *req
		sub.params = part.window
		rank, err := s.rankPart(ctx, actor, &sub, part.rows)
		if err != nil {
			return nil, err
		}
		if result == nil {
			result = rank
			continue
		}
		if err := addPoolUsage(&result.TotalTokens, &result.ActualCost, rank.TotalTokens, rank.ActualCost); err != nil {
			return nil, err
		}
		for i, row := range rank.Items {
			item := &result.Items[i]
			if err := addPoolUsage(&item.TotalTokens, &item.ActualCost, row.TotalTokens, row.ActualCost); err != nil {
				return nil, err
			}
		}
	}
	if err := s.access.VerifyPoolScope(ctx, actor, req.scope); err != nil {
		return nil, err
	}
	return result, nil
}

// Read long ranges in two independently cached halves. Only cold origin
// reads need to stagger their starts, so cache hits never wait for a turn.
func (s *PoolOverview) rankingParts(ctx context.Context, req poolRequest) ([]poolPart[relay.PoolUsageRow], error) {
	windows := poolWindows(req.params, poolRankWholeDays)
	if len(windows) == 1 {
		return s.readBreakdown(ctx, req, poolDirect)
	}
	deadline := time.Now().Add(poolReadBudget)
	ctx, stop := context.WithDeadline(ctx, deadline)
	defer stop()
	ctx, cancel := context.WithCancelCause(ctx)
	defer cancel(nil)
	var halves [2][]poolPart[relay.PoolUsageRow]
	fetch := func(i int) {
		sub := req
		sub.params = windows[i]
		parts, err := s.readBreakdown(ctx, sub, poolRankingHalf)
		if err != nil {
			// The common deadline can expire before the second flight's
			// own timer. Keep the retry hint for that half as well.
			if err == context.DeadlineExceeded && !time.Now().Before(deadline) {
				s.breakdown.remember(sub.key(), nil, true)
			}
			cancel(err)
			return
		}
		halves[i] = parts
	}
	done := make(chan struct{})
	go func() {
		defer close(done)
		fetch(0)
	}()
	fetch(1)
	<-done
	if err := context.Cause(ctx); err != nil {
		return nil, err
	}
	return slices.Concat(halves[:]...), nil
}

func (s *PoolOverview) readBreakdown(ctx context.Context, req poolRequest, mode poolReadMode) ([]poolPart[relay.PoolUsageRow], error) {
	return s.breakdown.read(ctx, req.key(), s.slots, func(ctx context.Context, splitFirst bool) ([]poolPart[relay.PoolUsageRow], error) {
		return readPoolParts(ctx, s, &req, splitFirst, mode, func(w relay.TeamMemberTrendParams) ([]relay.PoolUsageRow, error) {
			return req.reader.PoolBreakdown(ctx, req.scope.Pool.GroupID, w)
		})
	})
}

func (s *PoolOverview) rankPart(ctx context.Context, actor int, req *poolRequest, rows []relay.PoolUsageRow) (*PoolRanking, error) {
	if len(rows) > relay.PoolBreakdownLimit {
		return nil, errors.New("oversized pool breakdown")
	}
	result := &PoolRanking{Items: make([]PoolRankRow, 0, len(req.scope.Members))}
	byID := make(map[int64]relay.PoolUsageRow, len(rows))
	// The denominator is for the entire pool, including historical usage by
	// people whose names the caller is no longer allowed to see.
	for _, row := range rows {
		byID[row.UserID] = row
		if err := addPoolUsage(&result.TotalTokens, &result.ActualCost, row.TotalTokens, row.ActualCost); err != nil {
			return nil, err
		}
	}
	var missing []int
	for i, m := range req.scope.Members {
		row, ok := byID[m.RelayUserID]
		if !ok && len(rows) == relay.PoolBreakdownLimit {
			if m.RelayUserID <= 0 {
				return nil, ErrMemberSnapshotExpired
			}
			missing = append(missing, i)
		}
		if ok && !strings.EqualFold(strings.TrimSpace(row.Email), m.Email) {
			return nil, ErrMemberSnapshotExpired
		}
		result.Items = append(result.Items, PoolRankRow{UserID: m.UserID, DisplayName: m.DisplayName, IsSelf: m.UserID == actor, TotalTokens: row.TotalTokens, ActualCost: row.ActualCost})
	}
	if len(rows) == relay.PoolBreakdownLimit {
		if err := s.completePoolRanking(ctx, req, result, missing); err != nil {
			return nil, err
		}
	}
	return result, nil
}

// A full user-breakdown page is only the top spenders. Even if every
// visible member appears, the denominator must include the entire pool.
func (s *PoolOverview) completePoolRanking(ctx context.Context, req *poolRequest, result *PoolRanking, missing []int) error {
	totals, err := s.points(ctx, req, 0)
	if err != nil {
		return err
	}
	// The top page and trend may come from different short-lived snapshots.
	// Never divide by a denominator smaller than the known consumption.
	if len(totals) == 0 {
		return errors.New("pool total missing for a full breakdown")
	}
	tokens, cost, err := poolSeriesTotal(totals)
	if err != nil {
		return err
	}
	knownTokens, knownCost := result.TotalTokens, result.ActualCost
	inconsistent := func() bool {
		// Sum order can differ between the two SQL aggregations.
		return knownTokens > tokens || knownCost > cost*(1+1e-12)
	}
	if inconsistent() {
		return errors.New("pool total below breakdown")
	}

	// The scope is bounded before this read. Share its existing 35 s
	// deadline and stop sibling reads on the first failure.
	ctx, cancel := context.WithCancelCause(ctx)
	defer cancel(nil)
	var wg sync.WaitGroup
	workers := min(3, len(missing))
	for worker := range workers {
		wg.Add(1)
		go func() {
			defer wg.Done()
			// Each worker owns disjoint output rows.
			for n := worker; n < len(missing) && ctx.Err() == nil; n += workers {
				i := missing[n]
				points, err := s.points(ctx, req, req.scope.Members[i].RelayUserID)
				if err != nil {
					cancel(err)
					return
				}
				result.Items[i].TotalTokens, result.Items[i].ActualCost, err = poolSeriesTotal(points)
				if err != nil {
					cancel(err)
					return
				}
			}
		}()
	}
	wg.Wait()
	if err := context.Cause(ctx); err != nil {
		return err
	}
	for _, i := range missing {
		if err := addPoolUsage(&knownTokens, &knownCost, result.Items[i].TotalTokens, result.Items[i].ActualCost); err != nil {
			return err
		}
	}
	if inconsistent() {
		return errors.New("pool total below completed breakdown")
	}
	result.TotalTokens, result.ActualCost = tokens, cost
	return nil
}

func poolSeriesTotal(points []relay.PoolTrendPoint) (tokens int64, cost float64, err error) {
	for _, p := range points {
		if err := addPoolUsage(&tokens, &cost, p.TotalTokens, p.ActualCost); err != nil {
			return 0, 0, err
		}
	}
	return tokens, cost, nil
}

// Trend returns just one series. A zero local ID is reserved for the full
// pool. The HTTP layer rejects explicit zero rather than widening its scope.
func (s *PoolOverview) Trend(ctx context.Context, actor int, groupID int64, localID int, params OverviewParams) ([]relay.PoolTrendPoint, error) {
	ctx, cancel := context.WithTimeout(ctx, 35*time.Second)
	defer cancel()
	req, err := s.request(ctx, actor, groupID, params)
	if err != nil {
		return nil, err
	}
	var relayID int64
	if localID != 0 {
		for _, m := range req.scope.Members {
			if m.UserID == localID {
				relayID = m.RelayUserID
				break
			}
		}
		if relayID <= 0 {
			return nil, ErrPoolScopeDenied
		}
	}
	points, err := s.points(ctx, req, relayID)
	if err != nil {
		return nil, err
	}
	if err = s.access.VerifyPoolScope(ctx, actor, req.scope); err != nil {
		return nil, err
	}
	return points, nil
}

func (s *PoolOverview) points(ctx context.Context, req *poolRequest, relayID int64) ([]relay.PoolTrendPoint, error) {
	key := fmt.Sprintf("%s/%d", req.key(), relayID)
	return s.series.read(ctx, key, s.slots, func(ctx context.Context, splitFirst bool) ([]relay.PoolTrendPoint, error) {
		var userID *int64
		mode := poolDirect
		if relayID != 0 {
			userID = &relayID
		} else if len(poolWindows(req.params, poolRankWholeDays)) == 2 {
			mode = poolWideTotal
		}
		parts, err := readPoolParts(ctx, s, req, splitFirst, mode, func(w relay.TeamMemberTrendParams) ([]relay.PoolTrendPoint, error) {
			return req.reader.PoolTrend(ctx, req.scope.Pool.GroupID, userID, w)
		})
		if err != nil {
			return nil, err
		}
		return poolTrendPoints(parts)
	})
}
