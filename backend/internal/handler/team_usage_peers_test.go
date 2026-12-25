package handler

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/teamusage"
	"github.com/gin-gonic/gin"
)

func TestPeerOverviewHandlerOnlyAcceptsActorFromAuth(t *testing.T) {
	router := gin.New()
	calls := 0
	handler := peerOverviewHandler(func(ctx context.Context, id int, window teamusage.OverviewParams) ([]teamusage.PeerUsageRow, error) {
		calls++
		if id != 41 || window != (teamusage.OverviewParams{StartDate: "2026-05-01", EndDate: "2026-05-07", Timezone: "Asia/Shanghai", Granularity: "day"}) {
			t.Fatalf("unexpected actor or range %d %+v", id, window)
		}
		return []teamusage.PeerUsageRow{{UserID: id, DisplayName: "Member", IsSelf: true}}, nil
	})
	router.GET("/public", handler)
	router.GET("/peers", func(c *gin.Context) { c.Set(auth.ContextKeyUser, &auth.UserContext{UserID: 41}) }, handler)
	for _, tc := range []struct {
		path   string
		status int
	}{
		{"/public?user_id=10", 401},
		{"/peers?granularity=minute", 400},
		{"/peers?start_date=2026-05-01&end_date=2026-05-07&timezone=Asia%2FShanghai&user_id=10&department_id=1&actor_id=10", 200},
	} {
		w := httptest.NewRecorder()
		router.ServeHTTP(w, httptest.NewRequest(http.MethodGet, tc.path, nil))
		if w.Code != tc.status || w.Header().Get("Cache-Control") != "private, no-store" {
			t.Fatalf("%s returned %d %s", tc.path, w.Code, w.Body)
		}
		if tc.status == 200 && w.Body.String() != `{"code":200,"data":{"items":[{"user_id":41,"display_name":"Member","is_self":true,"total_tokens":null}]}}` {
			t.Fatalf("unexpected response %s", w.Body)
		}
	}
	if calls != 1 {
		t.Fatalf("calls = %d", calls)
	}
}

func TestPeerOverviewHandlerHidesInternalErrors(t *testing.T) {
	for _, tc := range []struct {
		err    error
		status int
	}{
		{teamusage.ErrPeerScopeDenied, 403},
		{teamusage.ErrPeerScopeTooLarge, 422},
		{teamusage.ErrMemberSnapshotExpired, 409},
		{teamusage.ErrInvalidOverviewParams, 400},
		{errors.New("directory internal details"), 503},
	} {
		w := httptest.NewRecorder()
		c, _ := gin.CreateTestContext(w)
		c.Request = httptest.NewRequest(http.MethodGet, "/team-usage/peers/credits", nil)
		c.Set(auth.ContextKeyUser, &auth.UserContext{UserID: 41})
		peerOverviewHandler(func(context.Context, int, teamusage.OverviewParams) ([]teamusage.PeerCreditRow, error) {
			return []teamusage.PeerCreditRow{{UserID: 41}}, tc.err
		})(c)
		if w.Code != tc.status || strings.Contains(w.Body.String(), "internal details") || strings.Contains(w.Body.String(), "user_id") {
			t.Fatalf("%v returned %d %s", tc.err, w.Code, w.Body)
		}
	}
}

func TestPeerOverviewDiscoveryDoesNotExposeDirectoryErrors(t *testing.T) {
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
