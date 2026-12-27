package handler

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/teamusage"
	"github.com/ai-efficiency/backend/internal/telemetry"
	"github.com/gin-gonic/gin"
	"go.uber.org/zap"
	"go.uber.org/zap/zaptest/observer"
)

func TestUsageScopeDiscoveryDoesNotExposeDirectoryErrors(t *testing.T) {
	w := httptest.NewRecorder()
	c, _ := gin.CreateTestContext(w)
	c.Request = httptest.NewRequest(http.MethodGet, "/team-usage/scope", nil)
	c.Set(auth.ContextKeyUser, &auth.UserContext{UserID: 1})
	NewTeamUsageHandler(&fakeTeamUsageService{
		scopeFn: func(context.Context, int) (*teamusage.ScopeResponse, error) {
			return nil, errors.New("internal directory error")
		},
	}).Scope(c)
	if w.Code != http.StatusServiceUnavailable || strings.Contains(w.Body.String(), "internal directory error") || w.Header().Get("Cache-Control") != "private, no-store" {
		t.Fatalf("unexpected discovery error: %d %s", w.Code, w.Body)
	}
}

type poolRouteFake struct {
	poolUsageService
	calls int
	err   error
}

func (f *poolRouteFake) Trend(_ context.Context, actor int, groupID int64, member int, window teamusage.OverviewParams) ([]relay.PoolTrendPoint, error) {
	f.calls++
	if actor != 41 || groupID != 12 || member != 7 || window.Granularity != "day" || window.Timezone != "Asia/Shanghai" {
		return nil, errors.New("unexpected query")
	}
	return []relay.PoolTrendPoint{{Date: "2026-01-01", TotalTokens: 100, ActualCost: 0.5}}, f.err
}

func TestPoolHTTPValidatesScopeAndHidesInternalErrors(t *testing.T) {
	fake := &poolRouteFake{}
	handler := &poolUsageHandler{service: fake}
	valid := "?group_id=12&user_id=7&actor_id=7&timezone=Asia%2FShanghai&start_date=2026-01-01&end_date=2026-01-01"
	for _, tc := range []struct {
		query  string
		err    error
		status int
	}{
		{"", nil, 401}, {"?group_id=0", nil, 400}, {"?group_id=-1", nil, 400}, {"?group_id=12&user_id=0", nil, 400},
		{valid + "&user_id=5", nil, 400}, {valid + "&group_id=2", nil, 400}, {valid + "&granularity=month", nil, 400},
		{valid, teamusage.ErrPoolScopeDenied, 403}, {valid, teamusage.ErrMemberSnapshotExpired, 409}, {valid, teamusage.ErrPoolScopeTooLarge, 422},
		{valid, errors.New("internal details"), 503}, {valid, nil, 200},
	} {
		w := httptest.NewRecorder()
		c, _ := gin.CreateTestContext(w)
		c.Request = httptest.NewRequest(http.MethodGet, "/pool-usage/trend"+tc.query, nil)
		if tc.status != 401 {
			c.Set(auth.ContextKeyUser, &auth.UserContext{UserID: 41})
		}
		fake.err = tc.err
		handler.trend(c)
		if w.Code != tc.status || strings.Contains(w.Body.String(), "internal details") || w.Header().Get("Cache-Control") != "private, no-store" || strings.Contains(w.Body.String(), "actual_cost") != (tc.status == 200) {
			t.Fatalf("query %s unexpected %d %s", tc.query, w.Code, w.Body)
		}
	}
	if fake.calls != 5 {
		t.Errorf("called with malformed IDs: %d", fake.calls)
	}
}

func TestPoolHTTPSeparatesAbandonedTrendsFromOriginFailures(t *testing.T) {
	for _, tc := range []struct {
		name    string
		aborted bool
		err     error
		status  int
	}{
		{"hidden by caller", true, fmt.Errorf("read: %w", context.Canceled), 499},
		{"dependency canceled", false, context.Canceled, 503},
		{"dependency timeout", true, context.DeadlineExceeded, 503},
		{"mixed failure", true, errors.Join(context.Canceled, errors.New("other failure")), 503},
		{"scope changed", true, teamusage.ErrPoolScopeDenied, 403},
	} {
		t.Run(tc.name, func(t *testing.T) {
			w := httptest.NewRecorder()
			c, _ := gin.CreateTestContext(w)
			ctx, cancel := context.WithCancel(context.Background())
			defer cancel()
			if tc.aborted {
				cancel()
			}
			c.Request = httptest.NewRequestWithContext(ctx, http.MethodGet, "/pool-usage/trend?group_id=12&user_id=7&timezone=Asia%2FShanghai&start_date=2026-01-01&end_date=2026-01-01", nil)
			c.Set(auth.ContextKeyUser, &auth.UserContext{UserID: 41})
			handler := &poolUsageHandler{service: &poolRouteFake{err: tc.err}}
			handler.trend(c)
			if w.Code != tc.status || (w.Body.Len() == 0) != (tc.status == 499) {
				t.Fatalf("status %d, bytes %d", w.Code, w.Body.Len())
			}
		})
	}
}

func TestPoolHTTPFailureLogsOnlyTheReadShape(t *testing.T) {
	core, logs := observer.New(zap.InfoLevel)
	fake := &poolRouteFake{}
	handler := &poolUsageHandler{service: fake, logger: zap.New(core)}
	for _, failure := range []error{nil, errors.New("private upstream details")} {
		fake.err = failure
		c, _ := gin.CreateTestContext(httptest.NewRecorder())
		ctx := telemetry.WithRequestID(context.Background(), "test-request")
		c.Request = httptest.NewRequestWithContext(ctx, http.MethodGet, "/pool-usage/trend?group_id=12&user_id=7&timezone=Asia%2FShanghai&start_date=2026-01-01&end_date=2026-01-30", nil)
		c.Set(auth.ContextKeyUser, &auth.UserContext{UserID: 41})
		handler.trend(c)
	}
	if logs.Len() != 1 {
		t.Fatalf("expected one failure record, got %d", logs.Len())
	}
	entry := logs.All()[0]
	fields := entry.ContextMap()
	if entry.Message != "pool_usage_read" || len(fields) != 4 || fields["event"] != "pool_usage_read" ||
		fields["request_id"] != "test-request" || fields["read_kind"] != "member_trend" || fields["window_days"] != int64(30) {
		t.Fatal("unexpected read diagnostics")
	}
}
