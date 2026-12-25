package handler

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/teamusage"
	"github.com/gin-gonic/gin"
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
