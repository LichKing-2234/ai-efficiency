package relay

import (
	"context"
	"fmt"
	"net/http"
	"net/url"
	"strconv"
	"time"
)

// PoolBreakdownLimit is Sub2API's largest accepted limit. Larger requests
// silently fall back to 50. A full page may have omitted additional users.
const PoolBreakdownLimit = 200

type PoolUsageReader interface {
	PoolBreakdown(ctx context.Context, groupID int64, p TeamMemberTrendParams) ([]PoolUsageRow, error)
	PoolTrend(ctx context.Context, groupID int64, userID *int64, p TeamMemberTrendParams) ([]PoolTrendPoint, error)
}

// PoolUsageRow is an internal join input. Only the service's authorized
// projection may expose an identity to a caller.
type PoolUsageRow struct {
	UserID      int64   `json:"-"`
	Email       string  `json:"-"`
	TotalTokens int64   `json:"total_tokens"`
	ActualCost  float64 `json:"actual_cost"`
}

func (s *sub2apiRelay) PoolBreakdown(ctx context.Context, groupID int64, p TeamMemberTrendParams) ([]PoolUsageRow, error) {
	q := url.Values{"limit": {strconv.Itoa(PoolBreakdownLimit)}}
	data, err := s.poolUsage(ctx, "user-breakdown", groupID, p, q)
	if err != nil {
		return nil, err
	}
	if data.Users == nil || len(data.Users) > PoolBreakdownLimit {
		return nil, fmt.Errorf("relay: pool usage: missing or oversized user breakdown")
	}
	seen := make(map[int64]bool, len(data.Users))
	rows := make([]PoolUsageRow, 0, len(data.Users))
	for _, u := range data.Users {
		if u.UserID <= 0 || seen[u.UserID] || u.Email == nil || !u.valid() {
			return nil, fmt.Errorf("relay: pool usage: invalid or duplicate user")
		}
		seen[u.UserID] = true
		rows = append(rows, PoolUsageRow{UserID: u.UserID, Email: *u.Email, TotalTokens: *u.TotalTokens, ActualCost: *u.ActualCost})
	}
	return rows, nil
}

type PoolTrendPoint struct {
	Date        string  `json:"date"`
	TotalTokens int64   `json:"total_tokens"`
	ActualCost  float64 `json:"actual_cost"`
}

// PoolTrend reads the whole pool for nil userID and a single member otherwise.
// The similarly named users-trend endpoint ignores group_id.
func (s *sub2apiRelay) PoolTrend(ctx context.Context, groupID int64, userID *int64, p TeamMemberTrendParams) ([]PoolTrendPoint, error) {
	if p.Granularity != "hour" && p.Granularity != "day" {
		return nil, fmt.Errorf("relay: pool usage: invalid granularity")
	}
	q := url.Values{"granularity": {p.Granularity}}
	if userID != nil {
		if *userID <= 0 {
			return nil, fmt.Errorf("relay: pool usage: invalid member ID")
		}
		q.Set("user_id", strconv.FormatInt(*userID, 10))
	}
	data, err := s.poolUsage(ctx, "trend", groupID, p, q)
	if err != nil {
		return nil, err
	}
	if data.Trend == nil || data.Granularity != p.Granularity {
		return nil, fmt.Errorf("relay: pool usage: missing or mismatched trend")
	}
	layout := time.DateOnly
	if p.Granularity == "hour" {
		layout += " 15:00"
	}
	// Sub2API filters by the requested timezone but labels the sorted buckets
	// in the database timezone. Preserve the returned labels for both series.
	points := make([]PoolTrendPoint, 0, len(data.Trend))
	previous := ""
	for _, bucket := range data.Trend {
		when, err := time.Parse(layout, bucket.Date)
		if err != nil || when.Format(layout) != bucket.Date || bucket.Date <= previous || !bucket.valid() {
			return nil, fmt.Errorf("relay: pool usage: invalid or duplicate trend bucket")
		}
		points = append(points, PoolTrendPoint{Date: bucket.Date, TotalTokens: *bucket.TotalTokens, ActualCost: *bucket.ActualCost})
		previous = bucket.Date
	}
	return points, nil
}

// Absent metrics must never be confused with real zero usage.
type poolUsageMetrics struct {
	TotalTokens *int64   `json:"total_tokens"`
	ActualCost  *float64 `json:"actual_cost"`
}

func (m poolUsageMetrics) valid() bool {
	return m.TotalTokens != nil && *m.TotalTokens >= 0 && m.ActualCost != nil && *m.ActualCost >= 0
}

type poolUsageData struct {
	Granularity string `json:"granularity"`
	Trend       []struct {
		Date string `json:"date"`
		poolUsageMetrics
	} `json:"trend"`
	StartDate string `json:"start_date"`
	EndDate   string `json:"end_date"`
	Users     []struct {
		UserID int64   `json:"user_id"`
		Email  *string `json:"email"`
		poolUsageMetrics
	} `json:"users"`
}

func (s *sub2apiRelay) poolUsage(ctx context.Context, endpoint string, groupID int64, p TeamMemberTrendParams, q url.Values) (*poolUsageData, error) {
	// Sub2API silently widens non-positive IDs to a provider-wide query
	// and substitutes default dates for invalid dates.
	if groupID <= 0 {
		return nil, fmt.Errorf("relay: pool usage: invalid group ID")
	}
	start, startErr := time.Parse(time.DateOnly, p.StartDate)
	end, endErr := time.Parse(time.DateOnly, p.EndDate)
	_, zoneErr := time.LoadLocation(p.Timezone)
	if startErr != nil || endErr != nil || end.Before(start) || p.Timezone == "" || zoneErr != nil {
		return nil, fmt.Errorf("relay: pool usage: invalid time window")
	}
	q.Set("group_id", strconv.FormatInt(groupID, 10))
	q.Set("start_date", p.StartDate)
	q.Set("end_date", p.EndDate)
	q.Set("timezone", p.Timezone)
	resp, err := s.doAdminRequest(ctx, http.MethodGet, "/api/v1/admin/dashboard/"+endpoint+"?"+q.Encode(), nil)
	if err != nil {
		return nil, fmt.Errorf("relay: pool usage: %w", err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("relay: pool usage: unexpected status %d", resp.StatusCode)
	}
	body, err := readBodyStrictlyBelow(resp.Body, 1<<20)
	if err != nil {
		return nil, fmt.Errorf("relay: pool usage: %w", err)
	}
	var envelope struct {
		envelopeStatus
		Data *poolUsageData `json:"data"`
	}
	if err := decodeSingleJSON(body, &envelope); err != nil || !envelope.ok() || (envelope.Code != nil && *envelope.Code != 0) || envelope.Data == nil {
		return nil, fmt.Errorf("relay: pool usage: invalid response")
	}
	if envelope.Data.StartDate != p.StartDate || envelope.Data.EndDate != p.EndDate {
		return nil, fmt.Errorf("relay: pool usage: unexpected time window")
	}
	return envelope.Data, nil
}
