package handler

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/ent/agoraconnectorgrant"
	"github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/connectoraccess"
	"github.com/ai-efficiency/backend/internal/personalusage"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/testdb"
	"github.com/gin-gonic/gin"
	"go.uber.org/zap"
)

type agoraUsageFixture struct {
	at   time.Time
	last personalusage.Request
}

func (f *agoraUsageFixture) Dashboard(_ context.Context, req personalusage.Request) (*personalusage.Snapshot, error) {
	f.last = req
	return &personalusage.Snapshot{Configured: true,
		Range: relay.UserUsageDashboardRange{
			StartDate: req.Params.StartDate, EndDate: req.Params.EndDate,
			Timezone: req.Params.Timezone, Granularity: req.Params.Granularity,
		},
		Trend:          []relay.UserUsageTrendPoint{{Requests: int64(req.UserID), TotalTokens: 10, ActualCost: 1}},
		UsageFreshness: &personalusage.UsageFreshness{AsOf: f.at, CacheStatus: "stale"},
		Models:         []relay.UserUsageModelStat{{Model: "internal-model"}},
	}, nil
}

func (f *agoraUsageFixture) GroupQuotas(_ context.Context, req personalusage.Request) (*personalusage.GroupQuotaResponse, error) {
	f.last = req
	quota := float64(req.UserID)
	return &personalusage.GroupQuotaResponse{
		GroupQuotas: relay.UserUsageGroupQuotaState{Status: "ok", UnitLabel: "USD", Groups: []relay.UserUsageGroupQuotaGroupItem{
			{GroupID: "internal-id", GroupName: "Group Alpha", QuotaAmount: &quota, QuotaSource: "group_monthly_subscription"},
		}},
		QuotaFreshness: personalusage.QuotaFreshness{AsOf: &f.at, CacheStatus: "fresh"},
	}, nil
}

func TestAgoraConnectorEmployeeGrantAndReads(t *testing.T) {
	ctx := context.Background()
	db := testdb.Open(t)
	clock := time.Date(2026, time.November, 30, 17, 35, 0, 0, time.UTC)
	zone, err := time.LoadLocation(agoraUsageTimezone)
	if err != nil {
		t.Fatal(err)
	}
	source := db.DirectorySource.Create().SetName("company test directory").SetEnabled(true).SetDsl("version: 1").SaveX(ctx)
	run := db.DirectorySyncRun.Create().SetSourceID(source.ID).SetMode("apply").SetStatus("completed").SetPhase("completed").SetCompletedAt(clock).SaveX(ctx)
	db.DirectorySource.UpdateOne(source).SetLastSuccessfulRunID(run.ID).ExecX(ctx)
	service := auth.NewService(db, "synthetic-test-secret", 600, 3600, zap.NewNop())
	employee := func(name string) (id int, browser string) {
		email := name + "@example.com"
		u := db.User.Create().SetUsername(name).SetEmail(email).SetAuthSource("oidc").SaveX(ctx)
		db.DirectoryMember.Create().SetSourceID(source.ID).SetExternalID(name).SetEmailNormalized(email).
			SetMatchedUserID(u.ID).SetLastSeenRunID(run.ID).SaveX(ctx)
		pair, err := service.GenerateTokenPairForUser(&auth.UserInfo{ID: u.ID, Username: name, Role: "user"})
		if err != nil {
			t.Fatal(err)
		}
		return u.ID, pair.AccessToken
	}
	alice, aliceJWT := employee("alice")
	bob, bobJWT := employee("bob")
	router := gin.New()
	api := router.Group("/api/v1")
	web := api.Group("", auth.RequireAuth(service))
	web.GET("/auth/me", func(c *gin.Context) { c.Status(http.StatusOK) })
	web.GET("/admin/check", auth.RequireAdmin(), func(c *gin.Context) { c.Status(http.StatusOK) })
	fixture := &agoraUsageFixture{at: clock}
	handler := &agoraConnectorHandler{
		client: db, grants: connectoraccess.New(db, source.ID, []int{alice, bob}),
		usage: fixture, now: func() time.Time { return clock }, zone: zone,
	}
	handler.register(api, web)

	do := func(method, path, bearer string, want int) *httptest.ResponseRecorder {
		t.Helper()
		request := httptest.NewRequest(method, "/api/v1"+path, nil)
		request.Header.Set("Authorization", "Bearer "+bearer)
		res := httptest.NewRecorder()
		router.ServeHTTP(res, request)
		if res.Code != want {
			t.Fatalf("%s %s returned %d, want %d", method, path, res.Code, want)
		}
		return res
	}
	issue := func(jwt string) string {
		t.Helper()
		res := do(http.MethodPut, "/user/connections/agora", jwt, http.StatusOK)
		var payload struct{ Data connectoraccess.IssuedGrant }
		if err := json.Unmarshal(res.Body.Bytes(), &payload); err != nil || payload.Data.Token == "" {
			t.Fatal("missing issued connector credential")
		}
		if res.Header().Get("Cache-Control") != "no-store" {
			t.Fatal("issuance response is cacheable")
		}
		return payload.Data.Token
	}
	me := func(token string) connectoraccess.Identity {
		t.Helper()
		res := do(http.MethodGet, "/connectors/agora/me", token, http.StatusOK)
		var payload struct{ Data connectoraccess.Identity }
		if err := json.Unmarshal(res.Body.Bytes(), &payload); err != nil {
			t.Fatal(err)
		}
		return payload.Data
	}

	aliceToken, bobToken := issue(aliceJWT), issue(bobJWT)
	aliceIdentity, bobIdentity := me(aliceToken), me(bobToken)
	if aliceIdentity.EmployeeEmail != "alice@example.com" || bobIdentity.EmployeeEmail != "bob@example.com" ||
		aliceIdentity.Subject == "" || bobIdentity.Subject == aliceIdentity.Subject {
		t.Fatal("issued connections do not identify different verified employees")
	}
	stored := db.AgoraConnectorGrant.Query().Where(agoraconnectorgrant.UserIDEQ(alice)).OnlyX(ctx)
	if stored.TokenDigest == nil || *stored.TokenDigest == aliceToken {
		t.Fatal("missing digest or stored an unprotected credential")
	}

	usage := do(http.MethodGet, "/connectors/agora/me/usage?window=month", aliceToken, http.StatusOK)
	if fixture.last.UserID != alice || fixture.last.Params.StartDate != "2026-12-01" ||
		fixture.last.Params.EndDate != "2026-12-01" || fixture.last.Params.Timezone != agoraUsageTimezone {
		t.Fatalf("wrong employee or month boundary: %+v", fixture.last)
	}
	if body := usage.Body.String(); !strings.Contains(body, `"freshness":"stale"`) || strings.Contains(body, "internal-model") || strings.Contains(body, "@example.com") {
		t.Fatal("incorrect usage projection")
	}
	quotas := do(http.MethodGet, "/connectors/agora/me/quotas?window=month", bobToken, http.StatusOK)
	if fixture.last.UserID != bob || fixture.last.QuotaWindow != "monthly" ||
		strings.Contains(quotas.Body.String(), "internal-id") || !strings.Contains(quotas.Body.String(), `"quota_window":"monthly"`) {
		t.Fatal("incorrect quota employee, window or projection")
	}
	do(http.MethodGet, "/connectors/agora/me?email=bob%40example.com", aliceToken, http.StatusBadRequest)
	do(http.MethodGet, "/connectors/agora/me/usage?window=7d&window=30d", aliceToken, http.StatusBadRequest)
	do(http.MethodGet, "/connectors/agora/me/quotas?user_id=2", aliceToken, http.StatusBadRequest)
	do(http.MethodGet, "/connectors/agora/me", aliceJWT, http.StatusUnauthorized)
	do(http.MethodGet, "/auth/me", aliceToken, http.StatusUnauthorized)
	do(http.MethodGet, "/admin/check", aliceToken, http.StatusUnauthorized)
	do(http.MethodPut, "/user/connections/agora", aliceToken, http.StatusUnauthorized)

	newAliceToken := issue(aliceJWT)
	do(http.MethodGet, "/connectors/agora/me", aliceToken, http.StatusUnauthorized)
	if me(newAliceToken).Subject != aliceIdentity.Subject {
		t.Fatal("rotation changed the binding subject")
	}
	do(http.MethodDelete, "/user/connections/agora", aliceJWT, http.StatusNoContent)
	do(http.MethodGet, "/connectors/agora/me", newAliceToken, http.StatusUnauthorized)
	do(http.MethodGet, "/connectors/agora/me", bobToken, http.StatusOK)

	db.User.UpdateOneID(bob).SetRelayDisabledAt(time.Now()).ExecX(ctx)
	do(http.MethodGet, "/connectors/agora/me/usage", bobToken, http.StatusForbidden)
	do(http.MethodPut, "/user/connections/agora", bobJWT, http.StatusForbidden)
	if err := connectoraccess.RevokeForUser(ctx, db, bob, time.Now()); err != nil {
		t.Fatal(err)
	}
	db.User.UpdateOneID(bob).ClearRelayDisabledAt().ExecX(ctx)
	do(http.MethodGet, "/connectors/agora/me", bobToken, http.StatusUnauthorized)

	expired := issue(bobJWT)
	db.AgoraConnectorGrant.UpdateOneID(db.AgoraConnectorGrant.Query().Where(agoraconnectorgrant.UserIDEQ(bob)).OnlyIDX(ctx)).
		SetExpiresAt(time.Now().Add(-time.Second)).ExecX(ctx)
	do(http.MethodGet, "/connectors/agora/me/quotas", expired, http.StatusUnauthorized)
}
