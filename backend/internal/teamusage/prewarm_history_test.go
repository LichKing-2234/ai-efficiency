package teamusage

import (
	"context"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/internal/relay"
)

func TestPrewarmHistoryUsesShortExactWindows(t *testing.T) {
	// March 8 is a 23-hour day in Los Angeles. Ending an intermediate
	// request there would include an extra hour from the following day.
	const zone = "America/Los_Angeles"
	start := "2026-03-02"
	days := 0
	source := mustPrewarmSource(t, passthroughSourceLimiter{}, fixedGenerationOptions())
	provider := &prewarmSourceProvider{trendFn: func(p relay.TeamMemberTrendParams, limit int) (relay.ProviderWideTrendResult, error) {
		if p.StartDate != start || p.Granularity != "day" || p.Timezone != zone || limit != PrewarmTrendUserLimit {
			t.Fatalf("unexpected coverage %+v, expected start %s", p, start)
		}
		d, _ := time.Parse(time.DateOnly, p.StartDate)
		end, _ := time.Parse(time.DateOnly, p.EndDate)
		if end.Before(d) || end.Sub(d) >= 7*24*time.Hour {
			return relay.ProviderWideTrendResult{}, context.DeadlineExceeded
		}
		if p.EndDate == "2026-03-08" {
			t.Fatal("cut across a daylight-saving transition")
		}
		part := relay.ProviderWideTrendResult{Coverage: p, Complete: true, UniqueUserCount: 1}
		for !d.After(end) {
			tokens := int64(10)
			part.Points = append(part.Points, relay.ProviderWideTrendPoint{UserID: 1, Date: d.Format(time.DateOnly), ActualCost: 1, TotalTokens: &tokens})
			days++
			d = d.AddDate(0, 0, 1)
		}
		part.PointCount = len(part.Points)
		part.ResponseBytes = int64(part.PointCount * 100)
		start = d.Format(time.DateOnly)
		return part, nil
	}}
	got, err := source.FetchSegment(context.Background(), prewarmBinding(provider), zone, "2026-03-31", SegmentHistory29d)
	if err != nil || days != 29 || start != "2026-03-31" || got.PointCount != 29 || got.UniqueUserCount != 1 || got.ResponseBytes != 2900 || ValidateTrendSegment(got) != nil {
		t.Fatalf("invalid 29-day result, err=%v days=%d end=%s points=%d", err, days, start, got.PointCount)
	}
	if got.Points[28].Date != "2026-03-30" || *got.Points[0].TotalTokens != 10 {
		t.Fatal("history lost date or tokens")
	}
}

func TestPrewarmHistoryTimeoutRetriesOnlyFailedWindow(t *testing.T) {
	for _, test := range []struct {
		name      string
		failures  int
		wantCalls int
		wantOK    bool
	}{
		{"once", 1, 6, true}, {"persistent", 2, 3, false},
	} {
		t.Run(test.name, func(t *testing.T) {
			calls := 0
			provider := &prewarmSourceProvider{trendFn: func(p relay.TeamMemberTrendParams, _ int) (relay.ProviderWideTrendResult, error) {
				calls++
				if calls >= 2 && calls <= 1+test.failures {
					if p.StartDate != "2026-06-29" {
						t.Fatalf("wrong retry date %s", p.StartDate)
					}
					return relay.ProviderWideTrendResult{}, context.DeadlineExceeded
				}
				return relay.ProviderWideTrendResult{Coverage: p, Complete: true, ResponseBytes: 20}, nil
			}}
			limiter := &countingSourceLimiter{}
			source := mustPrewarmSource(t, limiter, fixedGenerationOptions())
			got, err := source.FetchSegment(t.Context(), prewarmBinding(provider), "UTC", "2026-07-21", SegmentHistory29d)
			if (err == nil) != test.wantOK || got.Complete != test.wantOK || limiter.calls != test.wantCalls || calls != test.wantCalls {
				t.Fatalf("got %d calls, %d admitted, complete=%t, err=%v", calls, limiter.calls, got.Complete, err)
			}
		})
	}
}

func TestPrewarmHistoryRejectsIncompleteOrOversizedWindows(t *testing.T) {
	for _, bad := range []string{"incomplete", "coverage", "raw limit", "count", "users", "duplicate", "auth", "canceled"} {
		t.Run(bad, func(t *testing.T) {
			calls := 0
			provider := &prewarmSourceProvider{trendFn: func(p relay.TeamMemberTrendParams, _ int) (relay.ProviderWideTrendResult, error) {
				calls++
				r := relay.ProviderWideTrendResult{Coverage: p, Complete: true, ResponseBytes: PrewarmTrendResponseByteLimit / 2}
				if calls == 1 {
					return r, nil
				}
				r.ResponseBytes = 10
				switch bad {
				case "incomplete":
					r.Complete = false
				case "coverage":
					r.Coverage.EndDate = p.StartDate
				case "raw limit":
					r.ResponseBytes = PrewarmTrendResponseByteLimit / 2
				case "count":
					r.PointCount = 1
				case "users":
					r.UniqueUserCount = 1
				case "duplicate":
					point := relay.ProviderWideTrendPoint{UserID: 1, Date: p.StartDate}
					r.Points = []relay.ProviderWideTrendPoint{point, point}
					r.PointCount = 2
					r.UniqueUserCount = 1
				case "auth":
					return r, relay.ErrInvalidCredentials
				case "canceled":
					return r, context.Canceled
				}
				return r, nil
			}}
			source := mustPrewarmSource(t, passthroughSourceLimiter{}, fixedGenerationOptions())
			v, err := source.FetchSegment(t.Context(), prewarmBinding(provider), "UTC", "2026-07-21", SegmentHistory29d)
			if err == nil || v.Complete || len(v.Points) > 0 || calls != 2 {
				t.Fatalf("calls=%d err=%v result=%+v", calls, err, v)
			}
		})
	}
}

func TestPrewarmHistoryJoinsAdjacentSourceLabels(t *testing.T) {
	var calls int
	provider := &prewarmSourceProvider{trendFn: func(p relay.TeamMemberTrendParams, _ int) (relay.ProviderWideTrendResult, error) {
		calls++
		r := relay.ProviderWideTrendResult{Coverage: p, Complete: true}
		if calls <= 2 {
			n := int64(3)
			r.Points = []relay.ProviderWideTrendPoint{
				{UserID: 10, Date: "2026-06-29", ActualCost: 1, TotalTokens: &n},
				{UserID: 20, Date: "2026-06-29", ActualCost: 2, TotalTokens: &n},
			}
			if calls == 2 {
				r.Points[1].TotalTokens = nil
			}
			r.PointCount = 2
			r.UniqueUserCount = 2
		}
		return r, nil
	}}
	source := mustPrewarmSource(t, passthroughSourceLimiter{}, fixedGenerationOptions())
	got, err := source.FetchSegment(t.Context(), prewarmBinding(provider), "Asia/Shanghai", "2026-07-21", SegmentHistory29d)
	if err != nil || got.PointCount != 2 || got.UniqueUserCount != 2 || got.Points[0].ActualCost != 2 || *got.Points[0].TotalTokens != 6 || got.Points[1].ActualCost != 4 || got.Points[1].TotalTokens != nil {
		t.Fatalf("lost boundary contribution: %+v, err=%v", got, err)
	}
}
