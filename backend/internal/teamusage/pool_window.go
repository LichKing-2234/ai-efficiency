package teamusage

import (
	"context"
	"errors"
	"net"
	"time"

	"github.com/ai-efficiency/backend/internal/relay"
)

type poolPart[T any] struct {
	window relay.TeamMemberTrendParams
	rows   []T
}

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
func readPoolParts[T any](ctx context.Context, window relay.TeamMemberTrendParams, splitFirst bool, load func(relay.TeamMemberTrendParams) ([]T, error)) ([]poolPart[T], error) {
	if !splitFirst {
		rows, err := load(window)
		if err == nil {
			return []poolPart[T]{{window, rows}}, nil
		}
		if !poolReadTimeout(err) || ctx.Err() != nil {
			return nil, err
		}
	}
	var parts []poolPart[T]
	for _, part := range poolRecoveryWindows(window) {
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

func poolRecoveryWindows(window relay.TeamMemberTrendParams) []relay.TeamMemberTrendParams {
	if window.StartDate == window.EndDate {
		return []relay.TeamMemberTrendParams{window}
	}
	// Use calendar dates, independently of the length of a local day.
	start, _ := time.Parse(time.DateOnly, window.StartDate)
	end, _ := time.Parse(time.DateOnly, window.EndDate)
	days := int(end.Sub(start)/(24*time.Hour)) + 1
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
