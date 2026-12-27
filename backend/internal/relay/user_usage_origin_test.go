package relay_test

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"sync"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/internal/relay"
)

func TestReadUserUsageOriginCombinedFansOutAfterOneLogin(t *testing.T) {
	started := make(chan string, 5)
	release := make(chan struct{})
	var mu sync.Mutex
	counts := map[string]int{}

	mux := http.NewServeMux()
	registerUsageOriginLoginHandlers(mux, &mu, counts)
	registerBlockingOriginHandler(mux, "/api/v1/usage/dashboard/stats", "stats", started, release, func(w http.ResponseWriter) {
		writeOriginEnvelope(w, map[string]any{"total_requests": 3})
	})
	registerBlockingOriginHandler(mux, "/api/v1/usage/dashboard/trend", "trend", started, release, func(w http.ResponseWriter) {
		writeOriginEnvelope(w, map[string]any{"start_date": "2026-07-01", "end_date": "2026-07-15", "granularity": "day", "trend": []any{}})
	})
	registerBlockingOriginHandler(mux, "/api/v1/usage/dashboard/models", "models", started, release, func(w http.ResponseWriter) {
		writeOriginEnvelope(w, map[string]any{"models": []any{}})
	})
	registerBlockingOriginHandler(mux, "/api/v1/admin/users/7/api-keys", "keys", started, release, func(w http.ResponseWriter) {
		writeOriginEnvelope(w, map[string]any{
			"items": []any{map[string]any{"id": 11, "user_id": 7, "status": "active"}},
			"page":  1,
			"pages": 1,
		})
	})
	registerBlockingOriginHandler(mux, "/api/v1/admin/users/7/subscriptions", "subscriptions", started, release, func(w http.ResponseWriter) {
		writeOriginEnvelope(w, []any{})
	})

	reader := newTestProvider(t, mux).(relay.UserUsageOriginReader)
	type readOutcome struct {
		result *relay.UserUsageOriginResult
		err    error
	}
	done := make(chan readOutcome, 1)
	go func() {
		result, err := reader.ReadUserUsageOrigin(context.Background(), relay.UserUsageOriginRequest{
			Login:       "alice@example.com",
			Password:    "test-password",
			RelayUserID: 7,
			Params: relay.UserUsageDashboardParams{
				StartDate:   "2026-07-01",
				EndDate:     "2026-07-15",
				Granularity: "day",
				Timezone:    "Asia/Shanghai",
			},
			Branches: relay.UserUsageOriginBranches{Usage: true, Quota: true},
		})
		done <- readOutcome{result: result, err: err}
	}()

	seen := make(map[string]bool, 5)
	for len(seen) < 5 {
		select {
		case name := <-started:
			seen[name] = true
		case <-time.After(time.Second):
			t.Fatalf("only %d origin branches started before release: %v", len(seen), seen)
		}
	}
	close(release)
	outcome := <-done
	if outcome.err != nil {
		t.Fatalf("ReadUserUsageOrigin() error = %v", outcome.err)
	}
	if outcome.result == nil || outcome.result.Usage == nil || outcome.result.UsageErr != nil || outcome.result.QuotaErr != nil {
		t.Fatalf("unexpected origin result: %+v", outcome.result)
	}
	if len(outcome.result.APIKeys) != 1 || outcome.result.APIKeys[0].ID != 11 {
		t.Fatalf("API keys = %+v", outcome.result.APIKeys)
	}
	mu.Lock()
	defer mu.Unlock()
	if counts["login"] != 1 || counts["me"] != 1 {
		t.Fatalf("login/me count = %d/%d, want 1/1", counts["login"], counts["me"])
	}
}

func TestReadUserUsageOriginHonorsBranchSelection(t *testing.T) {
	var mu sync.Mutex
	counts := map[string]int{}
	mux := http.NewServeMux()
	registerUsageOriginLoginHandlers(mux, &mu, counts)
	registerCountingOriginHandlers(mux, &mu, counts, http.StatusOK, http.StatusOK)
	reader := newTestProvider(t, mux).(relay.UserUsageOriginReader)
	params := relay.UserUsageDashboardParams{StartDate: "2026-07-01", EndDate: "2026-07-15", Granularity: "day"}

	usage, err := reader.ReadUserUsageOrigin(context.Background(), relay.UserUsageOriginRequest{
		Login: "alice@example.com", Password: "test-password", RelayUserID: 7, Params: params,
		Branches: relay.UserUsageOriginBranches{Usage: true},
	})
	if err != nil || usage == nil || usage.Usage == nil || usage.UsageErr != nil {
		t.Fatalf("usage-only result=%+v err=%v", usage, err)
	}
	mu.Lock()
	if counts["keys"] != 0 || counts["subscriptions"] != 0 {
		t.Fatalf("usage-only quota calls = keys:%d subscriptions:%d", counts["keys"], counts["subscriptions"])
	}
	mu.Unlock()

	quota, err := reader.ReadUserUsageOrigin(context.Background(), relay.UserUsageOriginRequest{
		RelayUserID: 7,
		Params:      params,
		Branches:    relay.UserUsageOriginBranches{Quota: true},
	})
	if err != nil || quota == nil || quota.QuotaErr != nil {
		t.Fatalf("quota-only result=%+v err=%v", quota, err)
	}
	mu.Lock()
	defer mu.Unlock()
	if counts["login"] != 1 || counts["stats"] != 1 || counts["trend"] != 1 || counts["models"] != 1 {
		t.Fatalf("unexpected usage/login counts: %+v", counts)
	}
	if counts["keys"] != 1 || counts["subscriptions"] != 1 {
		t.Fatalf("quota-only counts: %+v", counts)
	}
}

func TestReadUserUsageOriginUsesSubscriptionProgressForResetTimes(t *testing.T) {
	var mu sync.Mutex
	counts := map[string]int{}
	mux := http.NewServeMux()
	registerUsageOriginLoginHandlers(mux, &mu, counts)
	mux.HandleFunc("/api/v1/subscriptions/progress", func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer test-user-token" {
			t.Fatalf("progress authorization = %q", r.Header.Get("Authorization"))
		}
		writeOriginEnvelope(w, []any{
			map[string]any{
				"subscription": map[string]any{
					"id": 12, "user_id": 7, "group_id": 42, "status": "active",
					"monthly_usage_usd": 25,
				},
				"progress": map[string]any{
					"daily":   map[string]any{"resets_at": "2099-07-16T00:00:00Z"},
					"weekly":  map[string]any{"resets_at": "2099-07-22T00:00:00Z"},
					"monthly": map[string]any{"resets_at": "2099-08-01T00:00:00Z"},
				},
			},
		})
	})
	mux.HandleFunc("/api/v1/admin/users/7/api-keys", func(w http.ResponseWriter, r *http.Request) {
		writeOriginEnvelope(w, []any{})
	})
	mux.HandleFunc("/api/v1/admin/users/7/subscriptions", func(w http.ResponseWriter, r *http.Request) {
		writeOriginEnvelope(w, []any{map[string]any{
			"id": 12, "user_id": 7, "group_id": 42, "status": "active",
			"monthly_usage_usd": 25,
		}})
	})

	reader := newTestProvider(t, mux).(relay.UserUsageOriginReader)
	result, err := reader.ReadUserUsageOrigin(context.Background(), relay.UserUsageOriginRequest{
		Login: "alice@example.com", Password: "test-password", RelayUserID: 7,
		Branches: relay.UserUsageOriginBranches{Quota: true},
	})
	if err != nil || result == nil || result.QuotaErr != nil {
		t.Fatalf("origin result=%+v err=%v", result, err)
	}
	if len(result.Subscriptions) != 1 {
		t.Fatalf("subscriptions = %+v", result.Subscriptions)
	}
	subscription := result.Subscriptions[0]
	for label, item := range map[string]struct {
		got  *time.Time
		want time.Time
	}{
		"daily":   {subscription.DailyResetAt, time.Date(2099, 7, 16, 0, 0, 0, 0, time.UTC)},
		"weekly":  {subscription.WeeklyResetAt, time.Date(2099, 7, 22, 0, 0, 0, 0, time.UTC)},
		"monthly": {subscription.MonthlyResetAt, time.Date(2099, 8, 1, 0, 0, 0, 0, time.UTC)},
	} {
		if item.got == nil || !item.got.UTC().Equal(item.want) {
			t.Errorf("%s reset = %v, want %s", label, item.got, item.want)
		}
	}
}

func TestReadUserUsageOriginRetainsSubscriptionsOmittedByPartialProgress(t *testing.T) {
	var mu sync.Mutex
	counts := map[string]int{}
	mux := http.NewServeMux()
	registerUsageOriginLoginHandlers(mux, &mu, counts)
	mux.HandleFunc("/api/v1/subscriptions/progress", func(w http.ResponseWriter, r *http.Request) {
		writeOriginEnvelope(w, []any{map[string]any{
			"subscription": map[string]any{
				"id": 12, "user_id": 7, "group_id": 42, "status": "active",
				"monthly_usage_usd": 25,
			},
			"progress": map[string]any{
				"monthly": map[string]any{"resets_at": "2099-08-01T00:00:00Z"},
			},
		}})
	})
	mux.HandleFunc("/api/v1/admin/users/7/api-keys", func(w http.ResponseWriter, r *http.Request) {
		writeOriginEnvelope(w, []any{})
	})
	mux.HandleFunc("/api/v1/admin/users/7/subscriptions", func(w http.ResponseWriter, r *http.Request) {
		writeOriginEnvelope(w, []any{
			map[string]any{"id": 12, "user_id": 7, "group_id": 42, "status": "active", "monthly_usage_usd": 25},
			map[string]any{"id": 13, "user_id": 7, "group_id": 43, "status": "active", "monthly_usage_usd": 7},
		})
	})

	reader := newTestProvider(t, mux).(relay.UserUsageOriginReader)
	result, err := reader.ReadUserUsageOrigin(context.Background(), relay.UserUsageOriginRequest{
		Login: "alice@example.com", Password: "test-password", RelayUserID: 7,
		Branches: relay.UserUsageOriginBranches{Quota: true},
	})
	if err != nil || result == nil || result.QuotaErr != nil {
		t.Fatalf("origin result=%+v err=%v", result, err)
	}
	if len(result.Subscriptions) != 2 {
		t.Fatalf("subscriptions = %+v, want omitted subscription retained", result.Subscriptions)
	}
	byID := make(map[int64]relay.UserSubscription, len(result.Subscriptions))
	for _, subscription := range result.Subscriptions {
		byID[subscription.ID] = subscription
	}
	if got := byID[13].MonthlyUsageUSD; got != 7 {
		t.Fatalf("omitted subscription monthly usage = %v, want 7", got)
	}
	if byID[12].MonthlyResetAt == nil || !byID[12].MonthlyResetAt.UTC().Equal(time.Date(2099, 8, 1, 0, 0, 0, 0, time.UTC)) {
		t.Fatalf("progress reset = %v, want 2099-08-01T00:00:00Z", byID[12].MonthlyResetAt)
	}
}

func TestReadUserUsageOriginSkipsStatsWhenAsked(t *testing.T) {
	var mu sync.Mutex
	counts := map[string]int{}
	mux := http.NewServeMux()
	registerUsageOriginLoginHandlers(mux, &mu, counts)
	registerCountingOriginHandlers(mux, &mu, counts, http.StatusOK, http.StatusOK)

	reader := newTestProvider(t, mux).(relay.UserUsageOriginReader)
	result, err := reader.ReadUserUsageOrigin(context.Background(), relay.UserUsageOriginRequest{
		Login: "alice@example.com", Password: "test-password", RelayUserID: 7,
		Branches:  relay.UserUsageOriginBranches{Usage: true},
		SkipStats: true,
	})
	if err != nil || result == nil || result.UsageErr != nil {
		t.Fatalf("origin result=%+v err=%v", result, err)
	}
	mu.Lock()
	statsCalls := counts["stats"]
	mu.Unlock()
	if statsCalls != 0 {
		t.Fatalf("stats calls = %d, want 0 when stats are skipped", statsCalls)
	}
	if result.Usage == nil || result.Usage.Stats != nil || len(result.SectionErrors) != 0 {
		t.Fatalf("unexpected usage: %+v", result.Usage)
	}
}

func TestReadUserUsageStatsPreservesDenial(t *testing.T) {
	var mu sync.Mutex
	mux := http.NewServeMux()
	registerUsageOriginLoginHandlers(mux, &mu, map[string]int{})
	mux.HandleFunc("/api/v1/usage/dashboard/stats", func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusForbidden)
	})
	reader := newTestProvider(t, mux).(relay.UserUsageStatsReader)
	stats, err := reader.ReadUserUsageStats(context.Background(), relay.UserUsageStatsRequest{Login: "alice@example.com", Password: "test-password", RelayUserID: 7})
	if stats != nil || !errors.Is(err, relay.ErrUsageForbidden) {
		t.Fatalf("stats = %+v, error = %v", stats, err)
	}
}

func TestReadUserUsageStatsConfirmsIdentityBeforePreview(t *testing.T) {
	var mu sync.Mutex
	counts := map[string]int{}
	mux := http.NewServeMux()
	registerUsageOriginLoginHandlers(mux, &mu, counts)
	reader := newTestProvider(t, mux).(relay.UserUsageStatsReader)
	for _, id := range []int64{0, 8} {
		previewed := false
		got, err := reader.ReadUserUsageStats(t.Context(), relay.UserUsageStatsRequest{
			Login: "alice@example.com", Password: "test-password", RelayUserID: id,
			OnAuthenticated: func() { previewed = true },
		})
		if previewed || got != nil || !errors.Is(err, relay.ErrUsageOriginIdentityMismatch) {
			t.Fatalf("unverified user %d: preview=%v, result=%v, error=%v", id, previewed, got, err)
		}
	}
}

func TestReadUserUsageStatsReadsOnlyStats(t *testing.T) {
	var mu sync.Mutex
	counts := map[string]int{}
	mux := http.NewServeMux()
	registerUsageOriginLoginHandlers(mux, &mu, counts)
	registerCountingOriginHandlers(mux, &mu, counts, http.StatusOK, http.StatusOK)

	reader := newTestProvider(t, mux).(relay.UserUsageStatsReader)
	stats, err := reader.ReadUserUsageStats(context.Background(), relay.UserUsageStatsRequest{Login: "alice@example.com", Password: "test-password", RelayUserID: 7})
	if err != nil {
		t.Fatalf("ReadUserUsageStats() error = %v", err)
	}
	if stats == nil || stats.TotalRequests != 1 {
		t.Fatalf("stats = %+v", stats)
	}
	mu.Lock()
	trendCalls, modelCalls := counts["trend"], counts["models"]
	mu.Unlock()
	if trendCalls != 0 || modelCalls != 0 {
		t.Fatalf("trend/models calls = %d/%d, want 0", trendCalls, modelCalls)
	}
}

func TestReadUserUsageOriginFallsBackWhenSubscriptionProgressFails(t *testing.T) {
	var mu sync.Mutex
	counts := map[string]int{}
	mux := http.NewServeMux()
	registerUsageOriginLoginHandlers(mux, &mu, counts)
	mux.HandleFunc("/api/v1/subscriptions/progress", func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusBadGateway)
		_ = json.NewEncoder(w).Encode(map[string]any{"code": http.StatusBadGateway, "message": "synthetic progress outage"})
	})
	mux.HandleFunc("/api/v1/admin/users/7/api-keys", func(w http.ResponseWriter, r *http.Request) {
		writeOriginEnvelope(w, []any{})
	})
	mux.HandleFunc("/api/v1/admin/users/7/subscriptions", func(w http.ResponseWriter, r *http.Request) {
		writeOriginEnvelope(w, []any{map[string]any{
			"id": 12, "user_id": 7, "group_id": 42, "status": "active",
			"monthly_usage_usd": 25,
		}})
	})

	reader := newTestProvider(t, mux).(relay.UserUsageOriginReader)
	result, err := reader.ReadUserUsageOrigin(context.Background(), relay.UserUsageOriginRequest{
		Login: "alice@example.com", Password: "test-password", RelayUserID: 7,
		Branches: relay.UserUsageOriginBranches{Quota: true},
	})
	if err != nil || result == nil || result.QuotaErr != nil {
		t.Fatalf("origin result=%+v err=%v", result, err)
	}
	if len(result.Subscriptions) != 1 || result.Subscriptions[0].MonthlyUsageUSD != 25 {
		t.Fatalf("fallback subscriptions = %+v", result.Subscriptions)
	}
}

func TestReadUserUsageOriginIsolatesRangeFailures(t *testing.T) {
	for _, tc := range []struct {
		name         string
		trendStatus  int
		modelsStatus int
		partial      string
		hardError    error
	}{
		{"trend unavailable", http.StatusBadGateway, http.StatusOK, "trend", nil},
		{"models unavailable", http.StatusOK, http.StatusGatewayTimeout, "models", nil},
		{"missing trend data", http.StatusOK, http.StatusOK, "trend", nil},
		{"missing models data", http.StatusOK, http.StatusOK, "models", nil},
		{"both unavailable", http.StatusBadGateway, http.StatusBadGateway, "", nil},
		{"unauthorized", http.StatusUnauthorized, http.StatusOK, "", relay.ErrInvalidCredentials},
		{"forbidden", http.StatusOK, http.StatusForbidden, "", relay.ErrUsageForbidden},
		{"auth error wins over transient failure", http.StatusBadGateway, http.StatusUnauthorized, "", relay.ErrInvalidCredentials},
	} {
		t.Run(tc.name, func(t *testing.T) {
			mux := http.NewServeMux()
			registerUsageOriginLoginHandlers(mux, &sync.Mutex{}, map[string]int{})
			for name, status := range map[string]int{"trend": tc.trendStatus, "models": tc.modelsStatus} {
				mux.HandleFunc("/api/v1/usage/dashboard/"+name, func(w http.ResponseWriter, r *http.Request) {
					if status != http.StatusOK {
						w.WriteHeader(status)
						return
					}
					if name == tc.partial {
						writeOriginEnvelope(w, map[string]any{})
						return
					}
					writeOriginEnvelope(w, map[string]any{name: []any{map[string]any{"requests": 7}}})
				})
			}
			reader := newTestProvider(t, mux).(relay.UserUsageOriginReader)
			params := relay.UserUsageDashboardParams{StartDate: "2026-07-01", EndDate: "2026-07-30", Granularity: "day", Timezone: "Asia/Shanghai"}
			result, err := reader.ReadUserUsageOrigin(t.Context(), relay.UserUsageOriginRequest{
				Login: "alice@example.com", Password: "test-password", RelayUserID: 7,
				Branches: relay.UserUsageOriginBranches{Usage: true}, SkipStats: true, Params: params,
			})
			if err != nil || result == nil {
				t.Fatalf("origin result=%+v err=%v", result, err)
			}
			if tc.partial == "" {
				if result.Usage != nil || result.UsageErr == nil || (tc.hardError != nil && !errors.Is(result.UsageErr, tc.hardError)) {
					t.Fatalf("expected fatal usage failure (%v), got %+v", tc.hardError, result)
				}
				return
			}
			usage := result.Usage
			if usage == nil || result.UsageErr != nil || len(result.SectionErrors) != 1 || result.SectionErrors[tc.partial] == nil {
				t.Fatalf("expected only %s unavailable, got %+v", tc.partial, result)
			}
			if usage.Trend == nil || usage.Models == nil || usage.Range.StartDate != params.StartDate || usage.Range.EndDate != params.EndDate {
				t.Fatalf("invalid range or missing arrays: %+v", usage)
			}
			if tc.partial == "trend" && (len(usage.Trend) != 0 || len(usage.Models) != 1 || usage.Models[0].Requests != 7) {
				t.Fatalf("expected surviving models, got %+v", usage)
			}
			if tc.partial == "models" && (len(usage.Models) != 0 || len(usage.Trend) != 1 || usage.Trend[0].Requests != 7) {
				t.Fatalf("expected surviving trend, got %+v", usage)
			}
		})
	}
}

func TestReadUserUsageOriginSeparatesUsageAndQuotaErrors(t *testing.T) {
	t.Run("usage error preserves current quota facts", func(t *testing.T) {
		var mu sync.Mutex
		counts := map[string]int{}
		mux := http.NewServeMux()
		registerUsageOriginLoginHandlers(mux, &mu, counts)
		registerCountingOriginHandlers(mux, &mu, counts, http.StatusBadGateway, http.StatusOK)
		reader := newTestProvider(t, mux).(relay.UserUsageOriginReader)
		result, err := reader.ReadUserUsageOrigin(context.Background(), relay.UserUsageOriginRequest{
			Login: "alice@example.com", Password: "test-password", RelayUserID: 7,
			Branches: relay.UserUsageOriginBranches{Usage: true, Quota: true},
		})
		if err != nil {
			t.Fatalf("top-level error = %v", err)
		}
		// A failing stats section no longer blanks the snapshot: trend/models
		// still produce a usable generation and the failure is named.
		if result == nil || result.Usage == nil || result.UsageErr != nil || result.QuotaErr != nil {
			t.Fatalf("unexpected result: %+v", result)
		}
		if result.Usage.Stats != nil {
			t.Fatalf("stats = %+v, want nil for the failed section", result.Usage.Stats)
		}
		if result.SectionErrors["stats"] == nil {
			t.Fatalf("section errors = %+v, want stats", result.SectionErrors)
		}
	})

	t.Run("quota error does not fail atomic usage", func(t *testing.T) {
		var mu sync.Mutex
		counts := map[string]int{}
		mux := http.NewServeMux()
		registerUsageOriginLoginHandlers(mux, &mu, counts)
		registerCountingOriginHandlers(mux, &mu, counts, http.StatusOK, http.StatusBadGateway)
		reader := newTestProvider(t, mux).(relay.UserUsageOriginReader)
		result, err := reader.ReadUserUsageOrigin(context.Background(), relay.UserUsageOriginRequest{
			Login: "alice@example.com", Password: "test-password", RelayUserID: 7,
			Branches: relay.UserUsageOriginBranches{Usage: true, Quota: true},
		})
		if err != nil {
			t.Fatalf("top-level error = %v", err)
		}
		if result == nil || result.Usage == nil || result.UsageErr != nil || result.QuotaErr == nil {
			t.Fatalf("unexpected result: %+v", result)
		}
	})
}

func TestReadUserUsageOriginCancellationTerminatesBranches(t *testing.T) {
	started := make(chan struct{}, 3)
	mux := http.NewServeMux()
	var mu sync.Mutex
	counts := map[string]int{}
	registerUsageOriginLoginHandlers(mux, &mu, counts)
	for _, path := range []string{
		"/api/v1/usage/dashboard/stats",
		"/api/v1/usage/dashboard/trend",
		"/api/v1/usage/dashboard/models",
	} {
		mux.HandleFunc(path, func(w http.ResponseWriter, r *http.Request) {
			started <- struct{}{}
			<-r.Context().Done()
		})
	}
	reader := newTestProvider(t, mux).(relay.UserUsageOriginReader)
	ctx, cancel := context.WithCancel(context.Background())
	done := make(chan error, 1)
	go func() {
		result, err := reader.ReadUserUsageOrigin(ctx, relay.UserUsageOriginRequest{
			Login: "alice@example.com", Password: "test-password", RelayUserID: 7,
			Branches: relay.UserUsageOriginBranches{Usage: true},
		})
		if err == nil && result != nil {
			err = result.UsageErr
		}
		done <- err
	}()
	for i := 0; i < 3; i++ {
		select {
		case <-started:
		case <-time.After(time.Second):
			t.Fatal("usage branches did not all start")
		}
	}
	cancel()
	select {
	case err := <-done:
		if !errors.Is(err, context.Canceled) {
			t.Fatalf("error = %v, want context canceled", err)
		}
	case <-time.After(time.Second):
		t.Fatal("origin read did not terminate after cancellation")
	}
}

func TestReadUserUsageOriginReportsIdentityMismatchAsSentinel(t *testing.T) {
	var mu sync.Mutex
	counts := map[string]int{}
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/auth/login", func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		counts["login"]++
		mu.Unlock()
		writeOriginEnvelope(w, map[string]any{"access_token": "test-user-token"})
	})
	mux.HandleFunc("/api/v1/auth/me", func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		counts["me"]++
		mu.Unlock()
		writeOriginEnvelope(w, map[string]any{"id": 99, "username": "bob", "email": "bob@example.org"})
	})
	reader := newTestProvider(t, mux).(relay.UserUsageOriginReader)

	_, err := reader.ReadUserUsageOrigin(context.Background(), relay.UserUsageOriginRequest{
		Login:       "alice@example.com",
		Password:    "test-password",
		RelayUserID: 7,
		Params: relay.UserUsageDashboardParams{
			StartDate: "2026-07-01", EndDate: "2026-07-15", Granularity: "day", Timezone: "Asia/Shanghai",
		},
		Branches: relay.UserUsageOriginBranches{Usage: true},
	})
	if !errors.Is(err, relay.ErrUsageOriginIdentityMismatch) {
		t.Fatalf("ReadUserUsageOrigin() error = %v, want relay.ErrUsageOriginIdentityMismatch", err)
	}
	mu.Lock()
	defer mu.Unlock()
	if counts["login"] != 1 || counts["me"] != 1 {
		t.Fatalf("login/me count = %d/%d, want 1/1", counts["login"], counts["me"])
	}
}

func registerUsageOriginLoginHandlers(mux *http.ServeMux, mu *sync.Mutex, counts map[string]int) {
	mux.HandleFunc("/api/v1/auth/login", func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		counts["login"]++
		mu.Unlock()
		writeOriginEnvelope(w, map[string]any{"access_token": "test-user-token"})
	})
	mux.HandleFunc("/api/v1/auth/me", func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		counts["me"]++
		mu.Unlock()
		writeOriginEnvelope(w, map[string]any{"id": 7, "username": "alice", "email": "alice@example.com"})
	})
}

func registerBlockingOriginHandler(mux *http.ServeMux, path, name string, started chan<- string, release <-chan struct{}, respond func(http.ResponseWriter)) {
	mux.HandleFunc(path, func(w http.ResponseWriter, r *http.Request) {
		started <- name
		select {
		case <-release:
			respond(w)
		case <-r.Context().Done():
		}
	})
}

func registerCountingOriginHandlers(mux *http.ServeMux, mu *sync.Mutex, counts map[string]int, statsStatus, subscriptionStatus int) {
	register := func(path, name string, status int, data any) {
		mux.HandleFunc(path, func(w http.ResponseWriter, r *http.Request) {
			mu.Lock()
			counts[name]++
			mu.Unlock()
			if status != http.StatusOK {
				w.WriteHeader(status)
				_ = json.NewEncoder(w).Encode(map[string]any{"code": status, "message": "synthetic upstream failure"})
				return
			}
			writeOriginEnvelope(w, data)
		})
	}
	register("/api/v1/usage/dashboard/stats", "stats", statsStatus, map[string]any{"total_requests": 1})
	register("/api/v1/usage/dashboard/trend", "trend", http.StatusOK, map[string]any{"trend": []any{}})
	register("/api/v1/usage/dashboard/models", "models", http.StatusOK, map[string]any{"models": []any{}})
	register("/api/v1/admin/users/7/api-keys", "keys", http.StatusOK, map[string]any{"items": []any{}, "page": 1, "pages": 1})
	register("/api/v1/admin/users/7/subscriptions", "subscriptions", subscriptionStatus, []any{})
}

func writeOriginEnvelope(w http.ResponseWriter, data any) {
	w.Header().Set("Content-Type", "application/json")
	_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": data})
}

func TestConcurrentPersonalReadsShareOnlyInFlightLogin(t *testing.T) {
	var mu sync.Mutex
	counts := map[string]int{}
	mux := http.NewServeMux()
	registerUsageOriginLoginHandlers(mux, &mu, counts)
	registerCountingOriginHandlers(mux, &mu, counts, http.StatusOK, http.StatusOK)
	mux.HandleFunc("/api/v1/subscriptions/progress", func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		counts["progress"]++
		mu.Unlock()
		writeOriginEnvelope(w, []any{})
	})

	// Keep Relay login in flight while the three independent requests start.
	release := make(chan struct{})
	started := make(chan struct{}, 3)
	provider := newTestProvider(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/api/v1/auth/login" {
			started <- struct{}{}
			select {
			case <-release:
			case <-r.Context().Done():
				return
			}
		}
		mux.ServeHTTP(w, r)
	}))
	releaseLogin := sync.OnceFunc(func() { close(release) })
	defer releaseLogin()
	const login, password = "alice@example.com", "test-password"
	errs := make(chan error, 3)
	for _, branch := range []relay.UserUsageOriginBranches{{Usage: true}, {Quota: true}} {
		go func() {
			result, err := provider.(relay.UserUsageOriginReader).ReadUserUsageOrigin(t.Context(), relay.UserUsageOriginRequest{
				Login: login, Password: password, RelayUserID: 7, Branches: branch, SkipStats: true,
			})
			if err == nil {
				err = errors.Join(result.UsageErr, result.QuotaErr)
			}
			errs <- err
		}()
	}
	readStats := func() error {
		_, err := provider.(relay.UserUsageStatsReader).ReadUserUsageStats(t.Context(), relay.UserUsageStatsRequest{Login: login, Password: password, RelayUserID: 7})
		return err
	}
	go func() { errs <- readStats() }()
	select {
	case <-started:
	case <-time.After(2 * time.Second):
		t.Fatal("login never started")
	}
	select {
	case <-started:
		// A duplicate login has already reached Relay.
	case <-time.After(100 * time.Millisecond):
	}
	releaseLogin()
	for range 3 {
		if err := <-errs; err != nil {
			t.Fatalf("concurrent read failed: %v", err)
		}
	}
	mu.Lock()
	for _, route := range []string{"login", "me", "trend", "models", "progress", "stats"} {
		if counts[route] != 1 {
			t.Fatalf("concurrent reads issued %d %s calls, want 1; all calls: %v", counts[route], route, counts)
		}
	}
	mu.Unlock()
	err := readStats()
	mu.Lock()
	defer mu.Unlock()
	if err != nil || counts["login"] != 2 {
		t.Fatalf("subsequent read must login again; login count=%d, err=%v", counts["login"], err)
	}
}

func TestUsageLoginIsolatedByCredentialsAndWaiterCancellation(t *testing.T) {
	const login, password = "alice@example.com", "test-password"
	var mu sync.Mutex
	counts := map[string]int{}
	mux := http.NewServeMux()
	registerUsageOriginLoginHandlers(mux, &mu, counts)
	registerCountingOriginHandlers(mux, &mu, counts, http.StatusOK, http.StatusOK)
	started, release := make(chan struct{}, 2), make(chan struct{})
	provider := newTestProvider(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/api/v1/auth/login" {
			var body struct{ Email, Password string }
			if json.NewDecoder(r.Body).Decode(&body) != nil || body.Email != login || body.Password != password {
				w.WriteHeader(http.StatusUnauthorized)
				return
			}
			started <- struct{}{}
			select {
			case <-release:
			case <-r.Context().Done():
				return
			}
		}
		mux.ServeHTTP(w, r)
	}))
	releaseLogin := sync.OnceFunc(func() { close(release) })
	defer releaseLogin()
	reader := provider.(relay.UserUsageStatsReader)
	done := make(chan error, 1)
	go func() {
		_, err := reader.ReadUserUsageStats(t.Context(), relay.UserUsageStatsRequest{Login: login, Password: password, RelayUserID: 7})
		done <- err
	}()
	select {
	case <-started:
	case <-time.After(2 * time.Second):
		t.Fatal("login never started")
	}
	ctx, cancel := context.WithTimeout(t.Context(), 2*time.Second)
	defer cancel()
	for _, other := range [][2]string{{"bob@example.org", password}, {login, "rotated-test-password"}} {
		if _, err := reader.ReadUserUsageStats(ctx, relay.UserUsageStatsRequest{Login: other[0], Password: other[1], RelayUserID: 7}); !errors.Is(err, relay.ErrInvalidCredentials) {
			t.Fatalf("unrelated credentials joined the pending login: %v", err)
		}
	}
	short, stop := context.WithTimeout(ctx, 50*time.Millisecond)
	defer stop()
	if _, err := reader.ReadUserUsageStats(short, relay.UserUsageStatsRequest{Login: login, Password: password, RelayUserID: 7}); !errors.Is(err, context.DeadlineExceeded) {
		t.Fatalf("waiter error = %v, want deadline exceeded", err)
	}
	releaseLogin()
	if err := <-done; err != nil {
		t.Fatalf("remaining read failed: %v", err)
	}
	if len(started) != 0 {
		t.Fatal("short-lived waiter started a second login")
	}
}

func TestUsageLoginStatusErrorsAreSpecificToUsageReads(t *testing.T) {
	const login, password = "alice@example.com", "test-password"
	for _, tc := range []struct {
		name   string
		path   string
		status int
		want   error
	}{
		{"rate limited", "/api/v1/auth/login", http.StatusTooManyRequests, relay.ErrUsageLoginRateLimited},
		{"login forbidden", "/api/v1/auth/login", http.StatusForbidden, relay.ErrUsageForbidden},
		{"identity forbidden", "/api/v1/auth/me", http.StatusForbidden, relay.ErrUsageForbidden},
	} {
		t.Run(tc.name, func(t *testing.T) {
			provider := newTestProvider(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.URL.Path == tc.path {
					w.WriteHeader(tc.status)
					_ = json.NewEncoder(w).Encode(map[string]int{"code": tc.status})
					return
				}
				writeOriginEnvelope(w, map[string]any{"access_token": "test-user-token"})
			}))
			_, err := provider.(relay.UserUsageOriginReader).ReadUserUsageOrigin(t.Context(), relay.UserUsageOriginRequest{
				Login: login, Password: password, RelayUserID: 7,
				Branches: relay.UserUsageOriginBranches{Usage: true},
			})
			if !errors.Is(err, tc.want) {
				t.Fatalf("usage login error = %v, want %v", err, tc.want)
			}
			err = provider.UpdateUserAPIKeyStatus(relay.WithUserCredentials(t.Context(), login, password), 1, "active")
			if err == nil || errors.Is(err, tc.want) {
				t.Fatalf("expected ordinary mutation login failure, got %v", err)
			}
		})
	}
}
