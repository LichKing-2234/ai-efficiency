package relay

import (
	"context"
	"fmt"
	"net/http"
	"net/http/httptest"
	"reflect"
	"sync/atomic"
	"testing"
	"time"

	"go.uber.org/zap"
)

func TestReadGroupRangeUsageOneScopedRead(t *testing.T) {
	var calls atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		q := r.URL.Query()
		if r.Method != http.MethodGet || r.URL.Path != "/api/v1/admin/dashboard/groups" ||
			q.Get("user_id") != "192" || q.Get("start_date") != "2026-12-06" ||
			q.Get("end_date") != "2026-12-07" || q.Get("timezone") != "Asia/Shanghai" || len(q) != 4 {
			t.Errorf("unexpected scoped read %s %s", r.Method, r.URL)
			http.NotFound(w, r)
			return
		}
		fmt.Fprint(w, `{"success":true,"data":{"groups":[
            {"group_id":42,"actual_cost":12.5,"cost":99},
            {"group_id":43,"actual_cost":0},
            {"group_id":44,"actual_cost":77},
            {"group_id":45,"cost":19},
            {"group_id":46,"actual_cost":null},
            {"group_id":0,"actual_cost":2}
        ]}}`)
	}))
	defer server.Close()
	provider := &sub2apiRelay{client: server.Client(), adminURL: server.URL, apiKey: "test-admin-key", logger: zap.NewNop()}
	keys := []APIKey{
		{ID: 1, Status: "active", Group: &Group{ID: 42}},
		{ID: 2, Status: "active", Group: &Group{ID: 43}},
		{ID: 3, Status: "inactive", Group: &Group{ID: 44}},
		{ID: 4, Status: "active", Group: &Group{ID: 42}},
		{ID: 5, Status: "active", Group: &Group{ID: 45}},
		{ID: 6, Status: "active", Group: &Group{ID: 46}},
		{ID: 7, Status: "active", Group: &Group{ID: 47}},
	}
	params := UserUsageDashboardParams{StartDate: "2026-12-06", EndDate: "2026-12-07", Timezone: "Asia/Shanghai", Granularity: "hour"}
	got := provider.readGroupRangeUsage(context.Background(), 192, params, keys)
	// A complete grouped query omits groups without traffic. A returned row
	// without actual_cost, in contrast, does not establish a zero.
	if want := map[string]float64{"42": 12.5, "43": 0, "47": 0}; !reflect.DeepEqual(got, want) {
		t.Fatalf("range usage = %#v, want %#v", got, want)
	}
	provider.readGroupRangeUsage(context.Background(), 0, params, keys)
	provider.readGroupRangeUsage(context.Background(), 192, params, keys[2:3])
	if calls.Load() != 1 {
		t.Fatalf("expected exactly one grouped request, got %d", calls.Load())
	}
}

func TestReadGroupRangeUsageNeedsCompleteGroups(t *testing.T) {
	for _, tc := range []struct {
		name, data string
		want       map[string]float64
	}{
		{"no activity", `{"groups":[]}`, map[string]float64{"42": 0}},
		{"absent", `{}`, nil},
		{"null", `{"groups":null}`, nil},
		{"no group id", `{"groups":[{"actual_cost":3}]}`, nil},
		{"duplicate", `{"groups":[{"group_id":42,"actual_cost":1},{"group_id":42,"actual_cost":2}]}`, nil},
		{"missing actual cost", `{"groups":[{"group_id":42,"cost":3}]}`, nil},
	} {
		t.Run(tc.name, func(t *testing.T) {
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				fmt.Fprintf(w, `{"code":0,"data":%s}`, tc.data)
			}))
			defer server.Close()
			p := &sub2apiRelay{client: server.Client(), adminURL: server.URL, apiKey: "test-admin-key", logger: zap.NewNop()}
			params := UserUsageDashboardParams{StartDate: "2026-12-06", EndDate: "2026-12-07", Timezone: "UTC"}
			got := p.readGroupRangeUsage(context.Background(), 192, params, []APIKey{{Status: "active", Group: &Group{ID: 42}}})
			if !reflect.DeepEqual(got, tc.want) {
				t.Fatalf("got %#v, want %#v", got, tc.want)
			}
		})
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
