package relay

import (
	"context"
	"errors"
	"fmt"
	"net/url"
	"strconv"
	"time"
)

const (
	recentMinutes     = 5
	recentPageSize    = 100
	maxRecentPageSize = 1000 // Relay's maximum page size
)

var ErrRecentUsageIncomplete = errors.New("relay: incomplete recent usage window")

// UserRecentStatsReader projects one authenticated user's rolling five minutes.
// The reference instant is fixed before reading any pages.
type UserRecentStatsReader interface {
	ReadUserRecentStats(ctx context.Context, login, password string, relayUserID int64, asOf time.Time) (*UserRecentStats, error)
}

type UserRecentStats struct {
	Requests          int64    `json:"requests"`
	DurationSamples   int64    `json:"duration_samples"`
	AverageDurationMs *float64 `json:"average_duration_ms"`
	Rpm               int64    `json:"rpm"`
	Tpm               int64    `json:"tpm"`
}

// Decode only the fields used to check ownership, ordering and the aggregate.
// No log content, keys, request IDs or models leave the adapter.
type recentUsageRow struct {
	ID           int64     `json:"id"`
	UserID       int64     `json:"user_id"`
	CreatedAt    time.Time `json:"created_at"`
	DurationMs   *int32    `json:"duration_ms"`
	InputTokens  *int32    `json:"input_tokens"`
	OutputTokens *int32    `json:"output_tokens"`
}

type recentUsagePage struct {
	Items      []recentUsageRow `json:"items"`
	Page       int              `json:"page"`
	PageSize   int              `json:"page_size"`
	Total      *int64           `json:"total"`
	LowerBound bool             `json:"total_is_lower_bound"`
}

func (s *sub2apiRelay) ReadUserRecentStats(ctx context.Context, login, password string, relayUserID int64, asOf time.Time) (*UserRecentStats, error) {
	if relayUserID <= 0 || asOf.IsZero() {
		return nil, ErrRecentUsageIncomplete
	}
	token, user, err := s.loginSessionToken(ctx, login, password)
	if err != nil {
		return nil, fmt.Errorf("relay: login for recent usage: %w", err)
	}
	if user == nil || user.ID != relayUserID {
		return nil, ErrUsageOriginIdentityMismatch
	}
	end := asOf.UTC()
	start := end.Add(-recentMinutes * time.Minute)
	query := url.Values{
		"start_date": {start.Format(time.DateOnly)}, "end_date": {end.Format(time.DateOnly)}, "timezone": {"UTC"},
		"sort_by": {"created_at"}, "sort_order": {"desc"}, "page": {"1"},
	}
	// Use one ordered prefix. If the first page is too short, replace it with a
	// larger one. Merging offset pages could skip or count rows twice as new
	// requests arrive. Never turn a truncated window into a low rate.
	for _, size := range []int{recentPageSize, maxRecentPageSize} {
		query.Set("page_size", strconv.Itoa(size))
		var page recentUsagePage
		if err := s.getUserDashboardJSON(ctx, token, "/api/v1/usage", query, &page); err != nil {
			return nil, fmt.Errorf("relay: read recent usage: %w", err)
		}
		stats, complete, err := page.summarize(relayUserID, size, start, end)
		if err != nil || complete {
			return stats, err
		}
	}
	return nil, ErrRecentUsageIncomplete
}

func (p recentUsagePage) summarize(userID int64, size int, start, end time.Time) (*UserRecentStats, bool, error) {
	if p.Page != 1 || p.PageSize != size || p.Total == nil || p.LowerBound || p.Items == nil ||
		int64(len(p.Items)) != min(*p.Total, int64(size)) {
		return nil, false, ErrRecentUsageIncomplete
	}
	var stats UserRecentStats
	var tokens, durations int64
	seen := make(map[int64]bool, len(p.Items))
	for i, row := range p.Items {
		if row.UserID != userID {
			return nil, false, ErrUsageOriginIdentityMismatch
		}
		if row.ID <= 0 || seen[row.ID] || row.CreatedAt.IsZero() || (i > 0 && row.CreatedAt.After(p.Items[i-1].CreatedAt)) {
			return nil, false, ErrRecentUsageIncomplete
		}
		seen[row.ID] = true
		if row.CreatedAt.Before(start) || row.CreatedAt.After(end) {
			continue
		}
		if row.InputTokens == nil || row.OutputTokens == nil || *row.InputTokens < 0 || *row.OutputTokens < 0 {
			return nil, false, ErrRecentUsageIncomplete
		}
		stats.Requests++
		tokens += int64(*row.InputTokens) + int64(*row.OutputTokens)
		if row.DurationMs != nil {
			if *row.DurationMs < 0 {
				return nil, false, ErrRecentUsageIncomplete
			}
			stats.DurationSamples++
			durations += int64(*row.DurationMs)
		}
	}
	if *p.Total > int64(len(p.Items)) && !p.Items[len(p.Items)-1].CreatedAt.Before(start) {
		return nil, false, nil
	}
	// Match Relay's integer per-minute rates and AVG(duration_ms) NULL semantics.
	stats.Rpm = stats.Requests / recentMinutes
	stats.Tpm = tokens / recentMinutes
	if stats.DurationSamples > 0 {
		avg := float64(durations) / float64(stats.DurationSamples)
		stats.AverageDurationMs = &avg
	}
	return &stats, true, nil
}
