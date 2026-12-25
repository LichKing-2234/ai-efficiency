package relay

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"sync"
	"testing"
	"time"

	"go.uber.org/zap"
)

func TestReadGroupRangeUsageQueriesEachActiveGroupOnce(t *testing.T) {
	var mu sync.Mutex
	queries := map[string]map[string]string{}
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/api/v1/admin/usage/stats" {
			http.NotFound(w, r)
			return
		}
		query := r.URL.Query()
		groupID := query.Get("group_id")
		mu.Lock()
		queries[groupID] = map[string]string{
			"user_id":    query.Get("user_id"),
			"start_date": query.Get("start_date"),
			"end_date":   query.Get("end_date"),
			"timezone":   query.Get("timezone"),
		}
		mu.Unlock()
		cost := 12.5
		if groupID == "43" {
			cost = 0
		}
		if groupID == "45" {
			http.Error(w, "boom", http.StatusInternalServerError)
			return
		}
		_ = json.NewEncoder(w).Encode(map[string]any{
			"success": true,
			"data":    map[string]any{"total_actual_cost": cost},
		})
	}))
	t.Cleanup(server.Close)

	provider := &sub2apiRelay{client: server.Client(), adminURL: server.URL, apiKey: "test-admin-key", logger: zap.NewNop()}
	keys := []APIKey{
		{ID: 1, Status: "active", Group: &Group{ID: 42}},
		{ID: 2, Status: "active", Group: &Group{ID: 43}},
		{ID: 3, Status: "inactive", Group: &Group{ID: 44}},
		{ID: 4, Status: "active", Group: &Group{ID: 42}},
		{ID: 5, Status: "active", Group: &Group{ID: 45}},
	}
	got := provider.readGroupRangeUsage(context.Background(), 192, UserUsageDashboardParams{
		StartDate: "2026-12-06",
		EndDate:   "2026-12-07",
		Timezone:  "Asia/Shanghai",
	}, keys)

	if len(got) != 2 || got["42"] != 12.5 || got["43"] != 0 {
		t.Fatalf("range usage = %#v, want group 42 = 12.5 and group 43 = 0", got)
	}
	if _, ok := got["45"]; ok {
		t.Fatalf("range usage = %#v, want failed group 45 omitted", got)
	}
	if _, ok := queries["44"]; ok {
		t.Fatalf("inactive group 44 was queried: %#v", queries)
	}
	if len(queries) != 3 {
		t.Fatalf("queried groups = %#v, want 42, 43 and 45 exactly once each", queries)
	}
	wantQuery := map[string]string{
		"user_id":    "192",
		"start_date": "2026-12-06",
		"end_date":   "2026-12-07",
		"timezone":   "Asia/Shanghai",
	}
	for groupID, query := range queries {
		if query["user_id"] != wantQuery["user_id"] || query["start_date"] != wantQuery["start_date"] ||
			query["end_date"] != wantQuery["end_date"] || query["timezone"] != wantQuery["timezone"] {
			t.Fatalf("group %s query = %#v, want %#v", groupID, query, wantQuery)
		}
	}
}

func TestReadGroupRangeUsageReturnsNilWhenEveryReadFails(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		http.Error(w, "boom", http.StatusInternalServerError)
	}))
	t.Cleanup(server.Close)

	provider := &sub2apiRelay{client: server.Client(), adminURL: server.URL, apiKey: "test-admin-key", logger: zap.NewNop()}
	got := provider.readGroupRangeUsage(context.Background(), 192, UserUsageDashboardParams{
		StartDate: "2026-12-06", EndDate: "2026-12-07", Timezone: "Asia/Shanghai",
	}, []APIKey{{ID: 1, Status: "active", Group: &Group{ID: 42}}})
	if got != nil {
		t.Fatalf("range usage = %#v, want nil when every group read fails", got)
	}
}

func TestMergeSubscriptionProgressPreservesUnreportedWindowsAndExplicitZero(t *testing.T) {
	day, zero := 7.25, 0.0
	base := userSubscriptionFromSub2API(sub2apiUserSubscription{DailyUsageUSD: &day})
	progress := userSubscriptionFromSub2API(sub2apiUserSubscription{WeeklyUsageUSD: &zero})
	got := mergeSubscriptionProgress(base, progress)
	if got.DailyUsageMissing || got.DailyUsageUSD != day || got.WeeklyUsageMissing ||
		got.WeeklyUsageUSD != 0 || !got.MonthlyUsageMissing {
		t.Fatalf("unexpected usage after partial progress: %+v", got)
	}
	overridden := mergeSubscriptionProgress(got, userSubscriptionFromSub2API(sub2apiUserSubscription{DailyUsageUSD: &zero}))
	if overridden.DailyUsageMissing || overridden.DailyUsageUSD != 0 {
		t.Fatal("explicit zero must replace previous daily usage")
	}
}

func TestUserSubscriptionFromSub2APIMapsWindowStarts(t *testing.T) {
	daily := time.Date(2026, 12, 7, 0, 0, 0, 0, time.UTC)
	weekly := time.Date(2026, 12, 4, 9, 19, 4, 0, time.UTC)
	monthly := time.Date(2026, 11, 19, 9, 19, 4, 0, time.UTC)
	got := userSubscriptionFromSub2API(sub2apiUserSubscription{
		ID: 1, UserID: 7, GroupID: 42, Status: "active",
		DailyWindowStart: &daily, WeeklyWindowStart: &weekly, MonthlyWindowStart: &monthly,
	})
	if got.DailyWindowStart == nil || !got.DailyWindowStart.Equal(daily) ||
		got.WeeklyWindowStart == nil || !got.WeeklyWindowStart.Equal(weekly) ||
		got.MonthlyWindowStart == nil || !got.MonthlyWindowStart.Equal(monthly) {
		t.Fatalf("window starts = daily %v, weekly %v, monthly %v", got.DailyWindowStart, got.WeeklyWindowStart, got.MonthlyWindowStart)
	}
}
