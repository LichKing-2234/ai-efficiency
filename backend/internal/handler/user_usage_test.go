package handler

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"sync"
	"testing"
	"time"

	authpkg "github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/personalusage"
	"github.com/ai-efficiency/backend/internal/pkg"
	"github.com/ai-efficiency/backend/internal/readcache"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/alicebob/miniredis/v2"
	"github.com/gin-gonic/gin"
	redis "github.com/redis/go-redis/v9"
)

const userUsageTestEncryptionKey = "0000000000000000000000000000000000000000000000000000000000000000"

type userUsageResolverFunc func(ctx context.Context, providerID int) (relay.Provider, error)

func (f userUsageResolverFunc) Resolve(ctx context.Context, providerID int) (relay.Provider, error) {
	return f(ctx, providerID)
}

type userUsageRelayStub struct {
	relay.Provider

	beforeOrigin  func(context.Context)
	mu            sync.Mutex
	requests      []relay.UserUsageOriginRequest
	response      *relay.UserUsageDashboardResponse
	apiKeys       []relay.APIKey
	subscriptions []relay.UserSubscription
	groups        []relay.Group
	pool          relay.UserUsageGroupPoolUsageState
	poolErr       error
	topErr        error
	usageErr      error
	quotaErr      error
	recentReads   int
	recentErr     error
	allReads      int
}

func (s *userUsageRelayStub) ReadUserUsageOrigin(ctx context.Context, request relay.UserUsageOriginRequest) (*relay.UserUsageOriginResult, error) {
	if s.beforeOrigin != nil {
		s.beforeOrigin(ctx)
	}
	s.mu.Lock()
	s.requests = append(s.requests, request)
	topErr := s.topErr
	usageErr := s.usageErr
	quotaErr := s.quotaErr
	response := s.response
	apiKeys := append([]relay.APIKey(nil), s.apiKeys...)
	subscriptions := append([]relay.UserSubscription(nil), s.subscriptions...)
	s.mu.Unlock()
	if topErr != nil {
		return nil, topErr
	}
	result := &relay.UserUsageOriginResult{}
	if request.Branches.Usage {
		result.Usage = response
		result.UsageErr = usageErr
	}
	if request.Branches.Quota {
		result.APIKeys = apiKeys
		result.Subscriptions = subscriptions
		result.QuotaErr = quotaErr
	}
	return result, nil
}

func (s *userUsageRelayStub) ListAllowedGroupsForUser(_ context.Context, _ int64) ([]relay.Group, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return append([]relay.Group(nil), s.groups...), nil
}

func (s *userUsageRelayStub) ReadGroupOAuthPoolUsage(_ context.Context, _ []int64) (relay.UserUsageGroupPoolUsageState, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.pool, s.poolErr
}

func (s *userUsageRelayStub) setErrors(topErr, usageErr, quotaErr error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.topErr = topErr
	s.usageErr = usageErr
	s.quotaErr = quotaErr
}

func (s *userUsageRelayStub) requestSnapshot() []relay.UserUsageOriginRequest {
	s.mu.Lock()
	defer s.mu.Unlock()
	return append([]relay.UserUsageOriginRequest(nil), s.requests...)
}

type userUsageHTTPFixture struct {
	env    *testEnv
	router *gin.Engine
	stub   *userUsageRelayStub
	now    time.Time
}

func newUserUsageHTTPFixture(t *testing.T, configured bool) *userUsageHTTPFixture {
	t.Helper()
	env := setupTestEnv(t)
	if configured {
		ciphertext, err := pkg.Encrypt("test-password", userUsageTestEncryptionKey)
		if err != nil {
			t.Fatalf("encrypt password: %v", err)
		}
		if err := env.client.User.UpdateOneID(env.userID).
			SetRelayAuthPassword(ciphertext).
			SetRelayUserID(7).
			Exec(context.Background()); err != nil {
			t.Fatalf("configure user Relay identity: %v", err)
		}
	}
	provider := env.client.RelayProvider.Create().
		SetName("primary").
		SetDisplayName("Primary").
		SetBaseURL("https://relay.example.com").
		SetAdminAPIKey("synthetic-encrypted-key").
		SetDefaultModel("example-model").
		SetIsPrimary(true).
		SetEnabled(true).
		SaveX(context.Background())

	monthlyLimit := 100.0
	stub := &userUsageRelayStub{
		response: &relay.UserUsageDashboardResponse{
			Configured: true,
			Range: relay.UserUsageDashboardRange{
				StartDate: "2026-07-01", EndDate: "2026-07-15", Granularity: "day", Timezone: "Asia/Shanghai",
			},
			Stats:  &relay.UserUsageDashboardStats{TotalRequests: 12, TotalTokens: 3456},
			Trend:  []relay.UserUsageTrendPoint{{Date: "2026-07-15", TotalTokens: 3456}},
			Models: []relay.UserUsageModelStat{{Model: "example-model", Requests: 12, TotalTokens: 3456}},
		},
		apiKeys: []relay.APIKey{{
			ID: 11, UserID: 7, Status: "active",
			Group: &relay.Group{ID: 42, Name: "Group Alpha", Platform: "example", SubscriptionType: "subscription", MonthlyLimitUSD: &monthlyLimit},
		}},
		subscriptions: []relay.UserSubscription{{ID: 12, UserID: 7, GroupID: 42, Status: "active", MonthlyUsageUSD: 25}},
		groups:        []relay.Group{{ID: 42, Name: "Group Alpha", Platform: "example"}},
	}
	resolver := userUsageResolverFunc(func(_ context.Context, providerID int) (relay.Provider, error) {
		if providerID != provider.ID {
			t.Fatalf("provider ID = %d, want %d", providerID, provider.ID)
		}
		return stub, nil
	})
	server := miniredis.RunT(t)
	redisClient := redis.NewClient(&redis.Options{Addr: server.Addr()})
	t.Cleanup(func() { _ = redisClient.Close() })
	fixture := &userUsageHTTPFixture{
		env: env, stub: stub,
		now: time.Date(2026, 7, 15, 8, 0, 0, 0, time.UTC),
	}
	cache, err := personalusage.NewCache(readcache.NewRedisStore(redisClient), personalusage.CacheOptions{
		Namespace:   "test-blue",
		Now:         func() time.Time { return fixture.now },
		RandFloat64: func() float64 { return 0 },
	})
	if err != nil {
		t.Fatalf("NewCache() error = %v", err)
	}
	service := personalusage.NewService(env.client, resolver, userUsageTestEncryptionKey, cache)
	handler := NewUserUsageHandler(service)
	router := gin.New()
	userGroup := router.Group("/api/v1/user", authpkg.RequireAuth(env.authSvc))
	userGroup.GET("/usage/dashboard", handler.Dashboard)
	userGroup.GET("/usage/recent-stats", handler.RecentStats)
	userGroup.GET("/usage/stats", handler.Stats)
	userGroup.GET("/usage/group-quotas", handler.GroupQuotas)
	userGroup.GET("/usage/group-pool-usage", handler.GroupPoolUsage)
	fixture.router = router
	return fixture
}

func (f *userUsageHTTPFixture) get(target string) *httptest.ResponseRecorder {
	req := httptest.NewRequest(http.MethodGet, target, nil)
	req.Header.Set("Authorization", "Bearer "+f.env.token)
	recorder := httptest.NewRecorder()
	f.router.ServeHTTP(recorder, req)
	return recorder
}

func decodeUserUsageData[T any](t *testing.T, recorder *httptest.ResponseRecorder) T {
	t.Helper()
	var response struct {
		Data T `json:"data"`
	}
	if err := json.Unmarshal(recorder.Body.Bytes(), &response); err != nil {
		t.Fatalf("decode response: %v; body=%s", err, recorder.Body.String())
	}
	return response.Data
}

func TestUserUsageDashboardPreservesCombinedCompatibility(t *testing.T) {
	fixture := newUserUsageHTTPFixture(t, true)
	recorder := fixture.get("/api/v1/user/usage/dashboard?start_date=2026-07-01&end_date=2026-07-15&granularity=day&timezone=Asia%2FShanghai")
	if recorder.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200; body=%s", recorder.Code, recorder.Body.String())
	}
	snapshot := decodeUserUsageData[personalusage.Snapshot](t, recorder)
	if !snapshot.Configured || snapshot.Stats == nil || snapshot.Stats.TotalRequests != 12 || snapshot.UsageFreshness == nil {
		t.Fatalf("usage snapshot = %+v", snapshot)
	}
	if snapshot.GroupQuotas == nil || snapshot.GroupQuotas.Status != "ok" || snapshot.QuotaFreshness == nil || snapshot.QuotaFreshness.SourceStatus != "ok" {
		t.Fatalf("quota snapshot = %+v freshness=%+v", snapshot.GroupQuotas, snapshot.QuotaFreshness)
	}
	requests := fixture.stub.requestSnapshot()
	if len(requests) != 1 || !requests[0].Branches.Usage || !requests[0].Branches.Quota {
		t.Fatalf("origin requests = %+v, want one combined read", requests)
	}
}

func TestUserUsageDashboardUsageOnlyProjection(t *testing.T) {
	fixture := newUserUsageHTTPFixture(t, true)
	recorder := fixture.get("/api/v1/user/usage/dashboard?start_date=2026-07-01&end_date=2026-07-15&include_group_quotas=false")
	if recorder.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200; body=%s", recorder.Code, recorder.Body.String())
	}
	snapshot := decodeUserUsageData[personalusage.Snapshot](t, recorder)
	if snapshot.UsageFreshness == nil || snapshot.GroupQuotas != nil || snapshot.QuotaFreshness != nil {
		t.Fatalf("usage-only snapshot = %+v", snapshot)
	}
	requests := fixture.stub.requestSnapshot()
	if len(requests) != 1 || !requests[0].Branches.Usage || requests[0].Branches.Quota {
		t.Fatalf("origin requests = %+v, want one usage-only read", requests)
	}
}

func TestUserUsageGroupQuotasReturnsOnlyFreshQuotaProjection(t *testing.T) {
	fixture := newUserUsageHTTPFixture(t, true)
	recorder := fixture.get("/api/v1/user/usage/group-quotas?start_date=2026-07-01&end_date=2026-07-15")
	if recorder.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200; body=%s", recorder.Code, recorder.Body.String())
	}
	response := decodeUserUsageData[personalusage.GroupQuotaResponse](t, recorder)
	if response.GroupQuotas.Status != "ok" || response.QuotaFreshness.CacheStatus != "miss" || response.QuotaFreshness.AsOf == nil {
		t.Fatalf("quota response = %+v", response)
	}
	requests := fixture.stub.requestSnapshot()
	if len(requests) != 1 || requests[0].Branches.Usage || !requests[0].Branches.Quota {
		t.Fatalf("origin requests = %+v, want one quota-only read", requests)
	}

	// The same window is served from the Redis read model on the next reload.
	again := fixture.get("/api/v1/user/usage/group-quotas?start_date=2026-07-01&end_date=2026-07-15")
	if again.Code != http.StatusOK {
		t.Fatalf("second status = %d, want 200; body=%s", again.Code, again.Body.String())
	}
	cached := decodeUserUsageData[personalusage.GroupQuotaResponse](t, again)
	if cached.QuotaFreshness.CacheStatus != "fresh" {
		t.Fatalf("second quota freshness = %+v, want a fresh cache hit", cached.QuotaFreshness)
	}
	if after := fixture.stub.requestSnapshot(); len(after) != 1 {
		t.Fatalf("origin requests after cache hit = %d, want still 1", len(after))
	}
	var raw map[string]any
	if err := json.Unmarshal(recorder.Body.Bytes(), &raw); err != nil {
		t.Fatalf("decode raw response: %v", err)
	}
	data := raw["data"].(map[string]any)
	if _, exists := data["stats"]; exists {
		t.Fatalf("quota response contains usage fields: %s", recorder.Body.String())
	}
}

func TestUserUsageGroupPoolUsageReturnsPrivacySafeProjection(t *testing.T) {
	fixture := newUserUsageHTTPFixture(t, true)
	fixture.stub.pool = relay.UserUsageGroupPoolUsageState{
		Status: "ok",
		Groups: []relay.UserUsageGroupPoolUsageGroupItem{{
			GroupID: "42", Status: "partial", AverageWeeklyUtilization: 37.5,
			ValidOAuthAccounts: 3, TotalActiveOAuthAccounts: 4,
		}},
	}
	recorder := fixture.get("/api/v1/user/usage/group-pool-usage?start_date=2026-07-01&end_date=2026-07-15")
	if recorder.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200; body=%s", recorder.Code, recorder.Body.String())
	}
	response := decodeUserUsageData[personalusage.GroupPoolUsageResponse](t, recorder)
	if response.PoolUsage.Status != "ok" || len(response.PoolUsage.Groups) != 1 || response.PoolUsage.Groups[0].AverageWeeklyUtilization != 37.5 {
		t.Fatalf("pool response = %+v", response)
	}
}

func TestUserUsageGroupPoolUsageFailureIsSectionLocal(t *testing.T) {
	fixture := newUserUsageHTTPFixture(t, true)
	fixture.stub.poolErr = errors.New("synthetic pool outage")
	recorder := fixture.get("/api/v1/user/usage/group-pool-usage?start_date=2026-07-01&end_date=2026-07-15")
	if recorder.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200; body=%s", recorder.Code, recorder.Body.String())
	}
	response := decodeUserUsageData[personalusage.GroupPoolUsageResponse](t, recorder)
	if response.PoolUsage.Status != "unavailable" || response.PoolUsageFreshness.SourceStatus != "error" {
		t.Fatalf("pool failure response = %+v", response)
	}
	quota := fixture.get("/api/v1/user/usage/group-quotas?start_date=2026-07-01&end_date=2026-07-15")
	if quota.Code != http.StatusOK {
		t.Fatalf("quota status after pool failure = %d; body=%s", quota.Code, quota.Body.String())
	}
}

func TestUserUsageDashboardRejectsInvalidQuotaProjection(t *testing.T) {
	fixture := newUserUsageHTTPFixture(t, true)
	recorder := fixture.get("/api/v1/user/usage/dashboard?include_group_quotas=not-a-bool")
	if recorder.Code != http.StatusBadRequest {
		t.Fatalf("status = %d, want 400; body=%s", recorder.Code, recorder.Body.String())
	}
	if len(fixture.stub.requestSnapshot()) != 0 {
		t.Fatalf("origin called for invalid projection: %+v", fixture.stub.requestSnapshot())
	}
}

func TestUserUsageDashboardReturnsConfiguredFalseWithoutFreshness(t *testing.T) {
	fixture := newUserUsageHTTPFixture(t, false)
	recorder := fixture.get("/api/v1/user/usage/dashboard")
	if recorder.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200; body=%s", recorder.Code, recorder.Body.String())
	}
	snapshot := decodeUserUsageData[personalusage.Snapshot](t, recorder)
	if snapshot.Configured || snapshot.UsageFreshness != nil || snapshot.QuotaFreshness != nil || snapshot.Trend == nil || snapshot.Models == nil {
		t.Fatalf("unconfigured snapshot = %+v", snapshot)
	}
	if len(fixture.stub.requestSnapshot()) != 0 {
		t.Fatalf("origin called without credentials: %+v", fixture.stub.requestSnapshot())
	}
}

func TestUserUsageDashboardInvalidCredentialsNeverUseStale(t *testing.T) {
	fixture := newUserUsageHTTPFixture(t, true)
	target := "/api/v1/user/usage/dashboard?start_date=2026-07-01&end_date=2026-07-15&include_group_quotas=false"
	if recorder := fixture.get(target); recorder.Code != http.StatusOK {
		t.Fatalf("seed status = %d; body=%s", recorder.Code, recorder.Body.String())
	}
	fixture.now = fixture.now.Add(28 * time.Second)
	fixture.stub.setErrors(relay.ErrInvalidCredentials, nil, nil)
	recorder := fixture.get(target)
	if recorder.Code != http.StatusConflict {
		t.Fatalf("status = %d, want 409; body=%s", recorder.Code, recorder.Body.String())
	}
}

func TestUserUsageDashboardUsesEligibleStaleOnTransientFailure(t *testing.T) {
	fixture := newUserUsageHTTPFixture(t, true)
	target := "/api/v1/user/usage/dashboard?start_date=2026-07-01&end_date=2026-07-15"
	if recorder := fixture.get(target); recorder.Code != http.StatusOK {
		t.Fatalf("seed status = %d; body=%s", recorder.Code, recorder.Body.String())
	}
	fixture.now = fixture.now.Add(28 * time.Second)
	fixture.stub.setErrors(nil, errors.New("synthetic Relay outage"), nil)
	recorder := fixture.get(target)
	if recorder.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200; body=%s", recorder.Code, recorder.Body.String())
	}
	snapshot := decodeUserUsageData[personalusage.Snapshot](t, recorder)
	if snapshot.UsageFreshness == nil || snapshot.UsageFreshness.CacheStatus != "stale" || snapshot.UsageFreshness.SourceStatus != "error" {
		t.Fatalf("stale freshness = %+v", snapshot.UsageFreshness)
	}
	if snapshot.GroupQuotas == nil || snapshot.GroupQuotas.Status != "ok" {
		t.Fatalf("fresh quota missing from stale usage response: %+v", snapshot.GroupQuotas)
	}
}

func TestUserUsageQuotaFailureRemainsSectionLocal(t *testing.T) {
	fixture := newUserUsageHTTPFixture(t, true)
	fixture.stub.setErrors(nil, nil, errors.New("synthetic quota outage"))
	recorder := fixture.get("/api/v1/user/usage/dashboard?start_date=2026-07-01&end_date=2026-07-15")
	if recorder.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200; body=%s", recorder.Code, recorder.Body.String())
	}
	snapshot := decodeUserUsageData[personalusage.Snapshot](t, recorder)
	if snapshot.Stats == nil || snapshot.GroupQuotas == nil || snapshot.GroupQuotas.Status != "unavailable" {
		t.Fatalf("snapshot = %+v", snapshot)
	}
	if snapshot.QuotaFreshness == nil || snapshot.QuotaFreshness.SourceStatus != "error" || snapshot.QuotaFreshness.AsOf != nil {
		t.Fatalf("quota freshness = %+v", snapshot.QuotaFreshness)
	}
}

func TestUserUsageDashboardRelayRejections(t *testing.T) {
	for _, tc := range []struct {
		name    string
		failure error
		status  int
	}{
		{"rate limited", relay.ErrUsageLoginRateLimited, http.StatusTooManyRequests},
		{"forbidden", relay.ErrUsageForbidden, http.StatusForbidden},
		{"identity mismatch", relay.ErrUsageOriginIdentityMismatch, http.StatusForbidden},
		{"extra verification", relay.ErrExtraVerificationRequired, http.StatusForbidden},
	} {
		t.Run(tc.name, func(t *testing.T) {
			fixture := newUserUsageHTTPFixture(t, true)
			fixture.stub.setErrors(tc.failure, nil, nil)
			recorder := fixture.get("/api/v1/user/usage/dashboard?include_group_quotas=false")
			if recorder.Code != tc.status {
				t.Fatalf("status = %d, want %d", recorder.Code, tc.status)
			}
		})
	}
}

func TestUserUsageDashboardCallerCanceledDuringRefresh(t *testing.T) {
	fixture := newUserUsageHTTPFixture(t, true)
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	stopped := make(chan struct{})
	fixture.stub.beforeOrigin = func(shared context.Context) {
		cancel()
		<-shared.Done()
		close(stopped)
	}

	req := httptest.NewRequestWithContext(ctx, http.MethodGet, "/api/v1/user/usage/dashboard?include_group_quotas=false", nil)
	req.Header.Set("Authorization", "Bearer "+fixture.env.token)
	rec := httptest.NewRecorder()
	fixture.router.ServeHTTP(rec, req)
	select {
	case <-stopped:
	case <-time.After(2 * time.Second):
		t.Fatal("last caller left but shared refresh did not stop")
	}
	if rec.Code != 499 || rec.Body.Len() != 0 {
		t.Fatalf("abandoned dashboard read returned %d with %d bytes, want empty 499", rec.Code, rec.Body.Len())
	}
}

func TestUserUsageDashboardUpstreamCanceledWithActiveCaller(t *testing.T) {
	fixture := newUserUsageHTTPFixture(t, true)
	fixture.stub.setErrors(context.Canceled, nil, nil)
	rec := fixture.get("/api/v1/user/usage/dashboard?include_group_quotas=false")
	if rec.Code != http.StatusBadGateway {
		t.Fatalf("upstream-only cancellation returned %d, want 502", rec.Code)
	}
}

func TestUserUsageDashboardColdTransientFailureReturnsBadGateway(t *testing.T) {
	fixture := newUserUsageHTTPFixture(t, true)
	fixture.stub.setErrors(nil, errors.New("synthetic Relay outage"), nil)
	recorder := fixture.get("/api/v1/user/usage/dashboard")
	if recorder.Code != http.StatusBadGateway {
		t.Fatalf("status = %d, want 502; body=%s", recorder.Code, recorder.Body.String())
	}
}

func TestUserUsageRoutesAreRegisteredAndAuthProtected(t *testing.T) {
	env := setupTestEnvWithProvider(t)
	routes := make(map[string]bool)
	for _, route := range env.router.Routes() {
		routes[route.Method+" "+route.Path] = true
	}
	for _, target := range []string{"/api/v1/user/usage/stats", "/api/v1/user/usage/recent-stats", "/api/v1/user/usage/dashboard", "/api/v1/user/usage/group-quotas", "/api/v1/user/usage/group-pool-usage"} {
		if !routes[http.MethodGet+" "+target] {
			t.Fatalf("route %s is not registered", target)
		}
		recorder := httptest.NewRecorder()
		env.router.ServeHTTP(recorder, httptest.NewRequest(http.MethodGet, target, nil))
		if recorder.Code != http.StatusUnauthorized {
			t.Fatalf("unauthenticated %s status = %d, want 401", target, recorder.Code)
		}
	}
}

func (s *userUsageRelayStub) ReadUserRecentStats(ctx context.Context, login, password string, relayUserID int64, asOf time.Time) (*relay.UserRecentStats, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.recentReads++
	if relayUserID != 7 || login == "" || password == "" || asOf.IsZero() {
		return nil, relay.ErrUsageOriginIdentityMismatch
	}
	if deadline, ok := ctx.Deadline(); !ok || time.Until(deadline) > 10*time.Second {
		return nil, errors.New("recent read lacks a short deadline")
	}
	if s.recentErr != nil {
		return nil, s.recentErr
	}
	avg := 123.5
	return &relay.UserRecentStats{Requests: 5, DurationSamples: 2, AverageDurationMs: &avg, Rpm: 1, Tpm: 220}, nil
}

func (s *userUsageRelayStub) ReadUserUsageStats(context.Context, relay.UserUsageStatsRequest) (*relay.UserUsageDashboardStats, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.allReads++
	return &relay.UserUsageDashboardStats{TotalRequests: 90, AverageDurationMs: 800}, nil
}

func TestUserUsageRecentStatsIndependentCache(t *testing.T) {
	f := newUserUsageHTTPFixture(t, true)
	const path = "/api/v1/user/usage/recent-stats"
	first := decodeUserUsageData[personalusage.RecentStatsResponse](t, f.get(path+"?user_id=9"))
	if !first.Available || first.Pending || first.Stats == nil || first.Stats.AverageDurationMs == nil ||
		*first.Stats.AverageDurationMs != 123.5 || first.Stats.Requests != 5 || first.AsOf == nil || !first.AsOf.Equal(f.now) || f.stub.allReads != 0 {
		t.Fatalf("unexpected initial window %+v", first)
	}
	f.now = f.now.Add(29 * time.Second)
	cached := decodeUserUsageData[personalusage.RecentStatsResponse](t, f.get(path+"?start_date=2026-01-01"))
	if cached.CacheStatus != "fresh" || cached.AsOf == nil || !cached.AsOf.Equal(*first.AsOf) || f.stub.recentReads != 1 || f.stub.allReads != 0 {
		t.Fatalf("unexpected cached recent stats %+v", cached)
	}
	history := decodeUserUsageData[personalusage.StatsResponse](t, f.get("/api/v1/user/usage/stats"))
	if !history.Available || history.Stats == nil || history.Stats.TotalRequests != 90 || f.stub.allReads != 1 || f.stub.recentReads != 1 {
		t.Fatalf("historical cache contaminated %+v", history)
	}
	f.now = f.now.Add(time.Second)
	for _, tc := range []struct {
		err   error
		code  int
		label string
	}{
		{context.DeadlineExceeded, 200, "timeout"},
		{relay.ErrRecentUsageIncomplete, 200, "incomplete"},
		{errors.New("transport failure"), 200, "unavailable"},
		{relay.ErrUsageOriginIdentityMismatch, 403, ""},
		{relay.ErrInvalidCredentials, 409, ""},
		{relay.ErrUsageForbidden, 403, ""},
		{relay.ErrExtraVerificationRequired, 403, ""},
		{relay.ErrUsageLoginRateLimited, 429, ""},
	} {
		f.stub.recentErr = tc.err
		rec := f.get(path)
		if rec.Code != tc.code {
			t.Fatalf("error %v status = %d", tc.err, rec.Code)
		}
		if tc.code == 200 {
			got := decodeUserUsageData[personalusage.RecentStatsResponse](t, rec)
			if got.Available || got.Pending || got.Stats != nil || got.Error != tc.label || got.AsOf != nil {
				t.Fatalf("window error leaked stale or partial data %+v", got)
			}
		}
	}
	f.stub.recentErr = nil
	next := decodeUserUsageData[personalusage.RecentStatsResponse](t, f.get(path))
	if !next.Available || next.AsOf == nil || !next.AsOf.Equal(f.now) || f.stub.allReads != 1 {
		t.Fatalf("failed read cached or fell back to history %+v", next)
	}
	// A fresh generation no longer applies after the user's binding changes.
	if err := f.env.client.User.UpdateOneID(f.env.userID).SetRelayUserID(99).Exec(context.Background()); err != nil {
		t.Fatal(err)
	}
	if rec := f.get(path); rec.Code != http.StatusForbidden {
		t.Fatalf("binding change returned %d", rec.Code)
	}
}

func TestUserUsageRecentStatsUnconfigured(t *testing.T) {
	f := newUserUsageHTTPFixture(t, false)
	got := decodeUserUsageData[personalusage.RecentStatsResponse](t, f.get("/api/v1/user/usage/recent-stats"))
	if got.Available || got.Error != "not_configured" || f.stub.recentReads != 0 || f.stub.allReads != 0 {
		t.Fatalf("unconfigured recent read %+v", got)
	}
}

func TestPersonalUsagePagePreparesHistoryForTheCurrentUser(t *testing.T) {
	f := newUserUsageHTTPFixture(t, true)
	const page = "/api/v1/user/usage/recent-stats?prepare_history=true&user_id=9"
	for range 2 {
		recent := decodeUserUsageData[personalusage.RecentStatsResponse](t, f.get(page))
		if !recent.Available || recent.Pending || recent.Stats == nil || recent.Stats.Requests != 5 || recent.Stats.Rpm != 1 {
			t.Fatalf("unexpected recent stats %+v", recent)
		}
	}
	deadline := time.Now().Add(2 * time.Second)
	for {
		f.stub.mu.Lock()
		started := f.stub.allReads > 0
		f.stub.mu.Unlock()
		if started {
			break
		}
		if time.Now().After(deadline) {
			t.Fatal("page did not start history preparation")
		}
		time.Sleep(time.Millisecond)
	}
	history := decodeUserUsageData[personalusage.StatsResponse](t, f.get("/api/v1/user/usage/stats"))
	f.stub.mu.Lock()
	defer f.stub.mu.Unlock()
	if !history.Available || history.Stats == nil || history.Stats.TotalRequests != 90 || history.Stats.AverageDurationMs != 800 ||
		f.stub.allReads != 1 || f.stub.recentReads != 1 {
		t.Fatalf("invalid history %+v, reads = %d, recent = %d", history, f.stub.allReads, f.stub.recentReads)
	}
}

func TestUserUsageStatsSnapshotAndConditionalRefresh(t *testing.T) {
	f := newUserUsageHTTPFixture(t, true)
	const path = "/api/v1/user/usage/stats"
	for _, query := range []string{"?refresh_after=", "?refresh_after=bad", "?snapshot=true&refresh_after=2026-07-01T10:00:00Z"} {
		if got := f.get(path + query); got.Code != http.StatusBadRequest {
			t.Fatalf("invalid mode returned %d", got.Code)
		}
	}
	initial := decodeUserUsageData[personalusage.StatsResponse](t, f.get(path))
	if initial.AsOf == nil || initial.Stats == nil || initial.Snapshot != nil {
		t.Fatal("missing initial stats")
	}
	f.now = f.now.Add(time.Second)
	got := decodeUserUsageData[personalusage.StatsResponse](t, f.get(path+"?snapshot=true&user_id=9"))
	if got.Snapshot == nil || got.CacheStatus != "snapshot" || got.Stats != nil || !got.Available || got.Pending || !got.Snapshot.AsOf.Equal(*initial.AsOf) || got.Snapshot.AverageDurationMs != 800 || got.Snapshot.Rpm != 1 || got.Snapshot.Tpm != 220 || !got.Snapshot.RatesAsOf.Equal(f.now) || f.stub.allReads != 1 {
		t.Fatalf("unexpected snapshot = %+v", got)
	}
	query := "?refresh_after=" + initial.AsOf.UTC().Format(time.RFC3339Nano)
	for range 2 {
		refreshed := decodeUserUsageData[personalusage.StatsResponse](t, f.get(path+query))
		if refreshed.AsOf == nil || !refreshed.AsOf.Equal(f.now) || refreshed.Stats == nil || f.stub.allReads != 2 {
			t.Fatalf("unexpected manual read = %+v, calls=%d", refreshed, f.stub.allReads)
		}
	}
	if err := f.env.client.User.UpdateOneID(f.env.userID).SetRelayUserID(99).Exec(t.Context()); err != nil {
		t.Fatal(err)
	}
	if got := f.get(path + "?snapshot=true"); got.Code != http.StatusForbidden {
		t.Fatalf("changed binding returned %d", got.Code)
	}
}

func TestUserUsageGroupPoolUsageStagedReads(t *testing.T) {
	fixture := newUserUsageHTTPFixture(t, true)
	fixture.stub.pool = relay.UserUsageGroupPoolUsageState{
		Status: "ok",
		Groups: []relay.UserUsageGroupPoolUsageGroupItem{{
			GroupID: "42", Status: "ok", AverageWeeklyUtilization: 37.5, ValidOAuthAccounts: 1, TotalActiveOAuthAccounts: 1,
			Members: []string{"alice@example.com"}, Accounts: []relay.UserUsageGroupPoolUsageAccount{{ID: 12}},
		}},
	}
	const path = "/api/v1/user/usage/group-pool-usage?start_date=2026-07-01&end_date=2026-07-15&view="
	for _, tc := range []struct {
		view    string
		pending bool
	}{{"snapshot", false}, {"snapshot", true}, {"live", false}} {
		res := fixture.get(path + tc.view)
		if res.Code != http.StatusOK {
			t.Fatalf("%s status=%d", tc.view, res.Code)
		}
		v := decodeUserUsageData[personalusage.GroupPoolUsageResponse](t, res)
		if !v.PoolUsageFreshness.DetailsDeferred || v.PoolUsageFreshness.LivePending != tc.pending || len(v.PoolUsage.Groups) != 1 || v.PoolUsage.Groups[0].AverageWeeklyUtilization != 37.5 || len(v.PoolUsage.Groups[0].Members)+len(v.PoolUsage.Groups[0].Accounts) != 0 {
			t.Fatalf("unexpected %s projection: %+v", tc.view, v.PoolUsageFreshness)
		}
	}
	if got := fixture.get(path + "invalid").Code; got != http.StatusBadRequest {
		t.Fatalf("invalid view returned %d", got)
	}
}
