package relay

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/url"
	"strconv"
	"time"

	"go.uber.org/zap"
)

const (
	recentMinutes        = 5
	recentPageSize       = 100
	mediumRecentPageSize = 500
	maxRecentPageSize    = 1000 // Relay's maximum page size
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
	for size := recentPageSize; ; {
		query.Set("page_size", strconv.Itoa(size))
		var page recentUsagePage
		err := s.withUserDashboardBody(ctx, s.client, token, "/api/v1/usage", query, func(body io.Reader) error {
			return page.read(body, size, s.logger)
		})
		if err != nil {
			return nil, fmt.Errorf("relay: read recent usage: %w", err)
		}
		stats, complete, err := page.summarize(relayUserID, size, start, end)
		if err != nil || complete {
			return stats, err
		}
		if size == maxRecentPageSize {
			return nil, ErrRecentUsageIncomplete
		}
		// If 100 rows cover more than a minute, try 500 before fetching
		// 1,000. This estimate only selects the next read, never the result.
		if size == recentPageSize && page.Items[len(page.Items)-1].CreatedAt.Before(end.Add(-time.Minute)) {
			size = mediumRecentPageSize
		} else {
			size = maxRecentPageSize
		}
	}
}

// A usage log can contain hydrated user, key, group and subscription data.
// Decode the array one row at a time so those objects never accumulate in
// memory. The budget applies to decompressed bytes, including ignored fields.
func (p *recentUsagePage) read(body io.Reader, size int, logger *zap.Logger) error {
	limit := max(4<<20, (16<<20)*int64(size)/maxRecentPageSize)
	input := &io.LimitedReader{R: body, N: limit + 1}
	err := p.decode(input, size)
	if input.N == 0 {
		err = ErrRecentUsageIncomplete
	}
	if logger != nil && (size > recentPageSize || err != nil) {
		logger.Info("recent usage page", zap.Int("page_size", size), zap.Int64("bytes_read", limit+1-input.N),
			zap.Bool("over_limit", input.N == 0), zap.Bool("decoded", err == nil))
	}
	return err
}

func (p *recentUsagePage) decode(body io.Reader, size int) error {
	dec := json.NewDecoder(body)
	var status envelopeStatus
	err := recentObject(dec, func(key string) error {
		switch key {
		case "success":
			return dec.Decode(&status.Success)
		case "code":
			return dec.Decode(&status.Code)
		case "data":
			return p.readData(dec, size)
		default:
			return dec.Decode(new(json.RawMessage))
		}
	})
	if err != nil {
		return fmt.Errorf("decode recent usage: %w", err)
	}
	if _, err := dec.Token(); err != io.EOF {
		return ErrRecentUsageIncomplete
	}
	if !status.ok() {
		return errors.New("recent usage request failed")
	}
	return nil
}

func (p *recentUsagePage) readData(dec *json.Decoder, size int) error {
	return recentObject(dec, func(key string) error {
		switch key {
		case "page":
			return dec.Decode(&p.Page)
		case "page_size":
			return dec.Decode(&p.PageSize)
		case "total":
			return dec.Decode(&p.Total)
		case "total_is_lower_bound":
			return dec.Decode(&p.LowerBound)
		case "items":
			tok, err := dec.Token()
			if err != nil {
				return err
			}
			if tok != json.Delim('[') {
				return ErrRecentUsageIncomplete
			}
			p.Items = make([]recentUsageRow, 0, size)
			for dec.More() {
				if len(p.Items) >= size {
					return ErrRecentUsageIncomplete
				}
				var row recentUsageRow
				if err := dec.Decode(&row); err != nil {
					return err
				}
				p.Items = append(p.Items, row)
			}
			_, err = dec.Token() // matching array end checked by encoding/json
			return err
		default:
			return dec.Decode(new(json.RawMessage))
		}
	})
}

// The envelope and page metadata can precede or follow the rows. Validate
// both objects completely before allowing a result to be cached.
func recentObject(dec *json.Decoder, field func(string) error) error {
	start, err := dec.Token()
	if err != nil {
		return err
	}
	if start != json.Delim('{') {
		return ErrRecentUsageIncomplete
	}
	// Only the two small metadata objects use this key set.
	seen := make(map[string]bool)
	for dec.More() {
		token, err := dec.Token()
		if err != nil {
			return err
		}
		key, ok := token.(string)
		if !ok || seen[key] || len(seen) >= 64 {
			return ErrRecentUsageIncomplete
		}
		seen[key] = true
		if err := field(key); err != nil {
			return err
		}
	}
	_, err = dec.Token()
	return err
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
