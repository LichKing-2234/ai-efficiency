package teamusage

import (
	"context"
	"errors"
	"fmt"
	"net"
	"time"

	"github.com/ai-efficiency/backend/internal/relay"
)

func (s *PrewarmSource) fetchTrend(ctx context.Context, provider relay.ProviderWideTeamTrendProvider, params relay.TeamMemberTrendParams) (relay.ProviderWideTrendResult, error) {
	var result relay.ProviderWideTrendResult
	err := s.limiter.Do(ctx, func(callCtx context.Context) error {
		var callErr error
		result, callErr = provider.GetProviderUsageTrend(callCtx, params, PrewarmTrendUserLimit)
		return callErr
	})
	if err != nil {
		kind := prewarmSourceFailureRelay
		if isPrewarmSourceRejection(err) {
			kind = prewarmSourceFailureValidation
		}
		return relay.ProviderWideTrendResult{}, wrapPrewarmSourceFailure(kind, err)
	}
	if result.Coverage != params {
		return relay.ProviderWideTrendResult{}, wrapPrewarmSourceFailure(prewarmSourceFailureValidation, fmt.Errorf("trend coverage does not match request"))
	}
	if err := validateTrendRows(PrewarmTrendSegment{
		Coverage: PrewarmCoverage(params), Complete: result.Complete, Points: result.Points,
		ResponseBytes: result.ResponseBytes, PointCount: result.PointCount, UniqueUserCount: result.UniqueUserCount,
	}); err != nil {
		return relay.ProviderWideTrendResult{}, wrapPrewarmSourceFailure(prewarmSourceFailureValidation, err)
	}
	points := make([]relay.ProviderWideTrendPoint, len(result.Points))
	for index, point := range result.Points {
		points[index] = point
		points[index].TotalTokens = clonePrewarmInt64Pointer(point.TotalTokens)
	}
	result.Points = points
	return result, nil
}

// fetchHistory keeps the existing single immutable segment. Short reads run
// serially per timezone and release the shared limiter between windows.
func (s *PrewarmSource) fetchHistory(ctx context.Context, provider relay.ProviderWideTeamTrendProvider, coverage relay.TeamMemberTrendParams) (relay.ProviderWideTrendResult, error) {
	var empty relay.ProviderWideTrendResult
	ctx, cancel := context.WithTimeout(ctx, prewarmRefreshSourceTimeout)
	defer cancel()
	first, err := time.Parse(time.DateOnly, coverage.StartDate)
	if err != nil {
		return empty, err
	}
	last, err := time.Parse(time.DateOnly, coverage.EndDate)
	if err != nil {
		return empty, err
	}
	result := relay.ProviderWideTrendResult{Coverage: coverage}
	lastByUser := make(map[int64]int)
	rawPoints := 0
	retried := false
	for !first.After(last) {
		if err := ctx.Err(); err != nil {
			return empty, err
		}
		next := first.AddDate(0, 0, 7)
		// Use calendar labels, not elapsed hours. The source ends a range
		// 24h after its last midnight. Never cut at a non-24-hour day.
		for !next.After(last) {
			safe, err := SplitSafe(coverage.Timezone, next.Format(time.DateOnly))
			if err != nil {
				return empty, err
			}
			if safe {
				break
			}
			next = next.AddDate(0, 0, -1)
			if !next.After(first) {
				return empty, fmt.Errorf("no safe history split")
			}
		}
		window := coverage
		window.StartDate = first.Format(time.DateOnly)
		if !next.After(last) {
			window.EndDate = next.AddDate(0, 0, -1).Format(time.DateOnly)
		}
		part, err := s.fetchTrend(ctx, provider, window)
		// A child timeout can be shorter than the segment budget. Retry
		// only that window, once across the whole segment, via the limiter.
		var timeout net.Error
		var failure *prewarmSourceFailure
		if !retried && ctx.Err() == nil && errors.As(err, &failure) && failure.kind == prewarmSourceFailureRelay &&
			errors.As(err, &timeout) && timeout.Timeout() {
			retried = true
			part, err = s.fetchTrend(ctx, provider, window)
		}
		if err != nil {
			return empty, err
		}
		if err := ctx.Err(); err != nil {
			return empty, err
		}
		rawPoints += part.PointCount
		result.ResponseBytes += part.ResponseBytes
		if rawPoints >= PrewarmTrendPointLimit || result.ResponseBytes >= PrewarmTrendResponseByteLimit {
			return empty, wrapPrewarmSourceFailure(prewarmSourceFailureValidation, fmt.Errorf("combined history exceeds source limit"))
		}
		for _, point := range part.Points {
			if i, ok := lastByUser[point.UserID]; ok && result.Points[i].Date == point.Date {
				// Relay date labels may straddle adjacent disjoint local
				// windows. Keep one label, including unknown token totals.
				prev := &result.Points[i]
				prev.ActualCost, err = addPrewarmCosts(prev.ActualCost, point.ActualCost)
				if err != nil {
					return empty, wrapPrewarmSourceFailure(prewarmSourceFailureValidation, err)
				}
				if prev.TotalTokens == nil || point.TotalTokens == nil {
					prev.TotalTokens = nil
				} else {
					total, err := addPrewarmTokens(*prev.TotalTokens, *point.TotalTokens)
					if err != nil {
						return empty, wrapPrewarmSourceFailure(prewarmSourceFailureValidation, err)
					}
					prev.TotalTokens = &total
				}
				continue
			}
			lastByUser[point.UserID] = len(result.Points)
			if len(lastByUser) >= PrewarmTrendUserLimit {
				return empty, wrapPrewarmSourceFailure(prewarmSourceFailureValidation, fmt.Errorf("combined history exceeds user limit"))
			}
			result.Points = append(result.Points, point)
		}
		first = next
	}
	result.PointCount = len(result.Points)
	result.UniqueUserCount = len(lastByUser)
	result.Complete = true
	return result, nil
}
