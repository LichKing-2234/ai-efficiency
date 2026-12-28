package teamusage

import (
	"context"
	"errors"
	"net"
	"time"

	"github.com/ai-efficiency/backend/internal/readcache"
	"github.com/ai-efficiency/backend/internal/relay"
)

const (
	poolReadBudget    = 20 * time.Second
	poolRankWholeDays = 15
	poolRankHeadStart = 600 * time.Millisecond
)

type poolPart[T any] struct {
	window relay.TeamMemberTrendParams
	rows   []T
}

type poolReadMode uint8

const (
	poolDirect poolReadMode = iota
	poolRankingHalf
	poolWideTotal
)

func poolReadTimeout(err error) bool {
	// Unwrap single causes only. A joined error can also contain a denial.
	for cause := errors.Unwrap(err); cause != nil; cause = errors.Unwrap(cause) {
		err = cause
	}
	timeout, ok := err.(net.Error)
	return ok && timeout.Timeout()
}

// Recover only a timed-out measurement. All attempts run sequentially inside
// the original shared flight, using one slot and the same 20-second budget.
func readPoolParts[T any](ctx context.Context, s *PoolOverview, req *poolRequest, splitFirst bool, mode poolReadMode, load func(relay.TeamMemberTrendParams) ([]T, error)) ([]poolPart[T], error) {
	window := req.params
	if !splitFirst {
		// A full-pool trend can be selected before the ranking is ready.
		// Give each wide read a head start, then let slow ones overlap.
		var timer *time.Timer
		var release func()
		if mode != poolDirect {
			var err error
			release, err = s.takePoolTurn(ctx, req)
			if err != nil {
				return nil, err
			}
			timer = time.AfterFunc(poolRankHeadStart, release)
		}
		started := time.Now()
		rows, err := load(window)
		if timer != nil && timer.Stop() {
			release()
		}
		if err == nil {
			return []poolPart[T]{{window, rows}}, nil
		}
		if !poolReadTimeout(err) || ctx.Err() != nil {
			return nil, err
		}
		// Let overlapping reads drain. Early errors still have the
		// head start, so they can go straight to the shared retry turn.
		if len(s.slots) > 1 && time.Since(started) >= poolRankHeadStart {
			if err := readcache.Sleep(ctx, poolRankHeadStart+25*time.Millisecond); err != nil {
				return nil, err
			}
		}
	}
	release, err := s.takePoolTurn(ctx, req)
	if err != nil {
		return nil, err
	}
	defer release()
	// A proactive half already narrowed the query. Retry just that half
	// once. A second timeout leaves the usual split hint for a later read.
	windows := []relay.TeamMemberTrendParams{window}
	if mode != poolRankingHalf || splitFirst {
		windows = poolWindows(window, 1)
	}
	var parts []poolPart[T]
	for _, part := range windows {
		if err := ctx.Err(); err != nil {
			return nil, err
		}
		rows, err := load(part)
		if err != nil {
			return nil, err
		}
		parts = append(parts, poolPart[T]{part, rows})
	}
	return parts, nil
}

// Only starts and retries share this turn. A retry holds it to completion.
// Every caller remains under its ordinary measurement slot and deadline.
func (s *PoolOverview) takePoolTurn(ctx context.Context, req *poolRequest) (func(), error) {
	key := [2]int64{int64(req.scope.ProviderID), req.scope.Pool.GroupID}
	done := make(chan struct{})
	for {
		if err := ctx.Err(); err != nil {
			return nil, err
		}
		active, loaded := s.turns.LoadOrStore(key, done)
		if !loaded {
			return func() {
				s.turns.Delete(key)
				close(done)
			}, nil
		}
		select {
		case <-ctx.Done():
			return nil, ctx.Err()
		case <-active.(chan struct{}):
		}
	}
}

// poolWindows makes at most one balanced cut, shared by long-range
// rankings and the single recovery attempt for timed-out measurements.
func poolWindows(window relay.TeamMemberTrendParams, keepWholeDays int) []relay.TeamMemberTrendParams {
	// Use calendar dates, independently of the length of a local day.
	start, _ := time.Parse(time.DateOnly, window.StartDate)
	end, _ := time.Parse(time.DateOnly, window.EndDate)
	days := int(end.Sub(start)/(24*time.Hour)) + 1
	if days <= keepWholeDays {
		return []relay.TeamMemberTrendParams{window}
	}
	mid := start.AddDate(0, 0, (days-1)/2)
	left, right := window, window
	left.EndDate = mid.Format(time.DateOnly)
	right.StartDate = mid.AddDate(0, 0, 1).Format(time.DateOnly)
	// End dates include 24 hours from midnight. Only cut where that
	// instant coincides with the next local midnight.
	if safe, err := SplitSafe(window.Timezone, right.StartDate); err != nil || !safe {
		return []relay.TeamMemberTrendParams{window}
	}
	return []relay.TeamMemberTrendParams{left, right}
}

func poolTrendPoints(parts []poolPart[relay.PoolTrendPoint]) ([]relay.PoolTrendPoint, error) {
	if len(parts) == 1 {
		return parts[0].rows, nil
	}
	// Each response is ordered and unique. The two sides can share a
	// database-day label even though their requested instants are disjoint.
	left, right := parts[0].rows, parts[1].rows
	points := make([]relay.PoolTrendPoint, 0, len(left)+len(right))
	points = append(points, left...)
	for _, point := range right {
		if len(points) == 0 || point.Date > points[len(points)-1].Date {
			points = append(points, point)
			continue
		}
		last := &points[len(points)-1]
		if point.Date != last.Date {
			return nil, errors.New("out of order pool trend")
		}
		if err := addPoolUsage(&last.TotalTokens, &last.ActualCost, point.TotalTokens, point.ActualCost); err != nil {
			return nil, err
		}
	}
	return points, nil
}

func addPoolUsage(tokens *int64, cost *float64, moreTokens int64, moreCost float64) error {
	total, err := addPrewarmTokens(*tokens, moreTokens)
	if err != nil {
		return err
	}
	amount, err := addPrewarmCosts(*cost, moreCost)
	if err != nil {
		return err
	}
	*tokens, *cost = total, amount
	return nil
}
