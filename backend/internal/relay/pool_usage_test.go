package relay_test

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/url"
	"strings"
	"testing"

	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/google/go-cmp/cmp"
)

func poolWindow() relay.TeamMemberTrendParams {
	return relay.TeamMemberTrendParams{StartDate: "2026-12-20", EndDate: "2026-12-25", Granularity: "day", Timezone: "Asia/Shanghai"}
}

func TestPoolBreakdownReadsOnlySelectedGroup(t *testing.T) {
	provider := newTestProvider(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "GET" || r.URL.Path != "/api/v1/admin/dashboard/user-breakdown" || r.Header.Get("X-API-Key") != "test-admin-key" {
			t.Errorf("unexpected pool request: %s %s", r.Method, r.URL.Path)
		}
		want := url.Values{"group_id": {"44"}, "start_date": {"2026-12-20"}, "end_date": {"2026-12-25"}, "timezone": {"Asia/Shanghai"}, "limit": {"200"}}
		if diff := cmp.Diff(want, r.URL.Query()); diff != "" {
			t.Errorf("wrong group filter (-want +got):\n%s", diff)
		}
		fmt.Fprint(w, `{"code":0,"data":{"start_date":"2026-12-20","end_date":"2026-12-25","users":[
 {"user_id":9,"email":"alice@example.com","total_tokens":151,"actual_cost":0.95,"cost":1.25,"account_cost":2.75},
 {"user_id":10,"email":"bob@example.org","total_tokens":0,"actual_cost":0}]}}`)
	}))
	reader := provider.(relay.PoolUsageReader)
	got, err := reader.PoolBreakdown(context.Background(), 44, poolWindow())
	if err != nil {
		t.Fatal(err)
	}
	want := []relay.PoolUsageRow{{UserID: 9, Email: "alice@example.com", TotalTokens: 151, ActualCost: 0.95}, {UserID: 10, Email: "bob@example.org"}}
	if diff := cmp.Diff(want, got); diff != "" {
		t.Fatal(diff)
	}
	payload, err := json.Marshal(got)
	if err != nil || strings.Contains(strings.ToLower(string(payload)), "user") || strings.Contains(string(payload), "@") {
		t.Errorf("pool breakdown serialized private identity (%v)", err)
	}
}

func TestPoolTrendUsesGroupAndOnlyExplicitMember(t *testing.T) {
	member := int64(71)
	for _, tc := range []struct {
		name               string
		id                 *int64
		granularity, label string
	}{
		{"whole group", nil, "day", "2026-12-25"},
		{"one member", &member, "hour", "2026-12-25 14:00"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			p := poolWindow()
			p.StartDate = p.EndDate
			p.Granularity = tc.granularity
			provider := newTestProvider(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.Method != "GET" || r.URL.Path != "/api/v1/admin/dashboard/trend" || r.Header.Get("X-API-Key") != "test-admin-key" {
					t.Errorf("unexpected trend request: %s %s", r.Method, r.URL.Path)
				}
				want := url.Values{"group_id": {"44"}, "start_date": {"2026-12-25"}, "end_date": {"2026-12-25"}, "timezone": {"Asia/Shanghai"}, "granularity": {tc.granularity}}
				if tc.id != nil {
					want.Set("user_id", "71")
				}
				if diff := cmp.Diff(want, r.URL.Query()); diff != "" {
					t.Errorf("wrong trend filter (-want +got):\n%s", diff)
				}
				fmt.Fprintf(w, `{"code":0,"data":{"start_date":"2026-12-25","end_date":"2026-12-25","granularity":%q,"trend":[{"date":%q,"total_tokens":300,"actual_cost":0.5,"cost":1.25}]}}`, tc.granularity, tc.label)
			}))
			got, err := provider.(relay.PoolUsageReader).PoolTrend(context.Background(), 44, tc.id, p)
			if err != nil {
				t.Fatal(err)
			}
			if diff := cmp.Diff([]relay.PoolTrendPoint{{Date: tc.label, TotalTokens: 300, ActualCost: 0.5}}, got); diff != "" {
				t.Error(diff)
			}
		})
	}
}

func TestPoolUsageRejectsMissingFiltersBeforeRequest(t *testing.T) {
	reader := newTestProvider(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		t.Errorf("invalid filter reached Relay: %s", r.URL)
		w.WriteHeader(http.StatusBadRequest)
	})).(relay.PoolUsageReader)
	p := poolWindow()
	ctx := context.Background()
	for _, id := range []int64{-1, 0} {
		if _, err := reader.PoolBreakdown(ctx, id, p); err == nil {
			t.Error("accepted invalid group")
		}
		if _, err := reader.PoolTrend(ctx, id, nil, p); err == nil {
			t.Error("accepted invalid group")
		}
		if _, err := reader.PoolTrend(ctx, 44, &id, p); err == nil {
			t.Error("accepted invalid member")
		}
	}
	for _, bad := range []relay.TeamMemberTrendParams{
		{StartDate: "", EndDate: p.EndDate, Timezone: "UTC", Granularity: "day"},
		{StartDate: p.EndDate, EndDate: p.StartDate, Timezone: "UTC", Granularity: "day"},
		{StartDate: p.StartDate, EndDate: "2026-12-32", Timezone: "UTC", Granularity: "day"},
		{StartDate: p.StartDate, EndDate: p.EndDate, Timezone: "Invalid/Zone", Granularity: "day"},
	} {
		if _, err := reader.PoolBreakdown(ctx, 44, bad); err == nil {
			t.Error("accepted invalid window")
		}
		if _, err := reader.PoolTrend(ctx, 44, nil, bad); err == nil {
			t.Error("accepted invalid window")
		}
	}
	p.Granularity = "week"
	if _, err := reader.PoolTrend(ctx, 44, nil, p); err == nil {
		t.Error("accepted invalid granularity")
	}
}

func poolResponse(t *testing.T, raw string) relay.PoolUsageReader {
	t.Helper()
	return newTestProvider(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		fmt.Fprint(w, raw)
	})).(relay.PoolUsageReader)
}

func TestPoolBreakdownValidatesCoverageAndIdentities(t *testing.T) {
	const prefix = `{"code":0,"data":{"start_date":"2026-12-20","end_date":"2026-12-25","users":`
	const single = `{"user_id":9,"email":"alice@example.com","total_tokens":15,"actual_cost":0.2}`
	ctx := context.Background()
	for _, tc := range []struct {
		name, raw string
		count     int
	}{
		{"empty", prefix + `[]}}`, 0},
		{"omitted", `{"code":0,"data":{"start_date":"2026-12-20","end_date":"2026-12-25"}}`, -1},
		{"null", prefix + `null}}`, -1},
		{"wrong window", strings.Replace(prefix, "12-20", "12-19", 1) + `[]}}`, -1},
		{"missing user", prefix + `[{"email":"alice@example.com","total_tokens":1,"actual_cost":1}]}}`, -1},
		{"missing email", prefix + `[{"user_id":9,"total_tokens":1,"actual_cost":1}]}}`, -1},
		{"missing tokens", prefix + `[{"user_id":9,"email":"","actual_cost":2}]}}`, -1},
		{"missing actual", prefix + `[{"user_id":9,"email":"","total_tokens":1,"cost":1}]}}`, -1},
		{"null actual", prefix + `[{"user_id":9,"email":"","total_tokens":1,"actual_cost":null}]}}`, -1},
		{"negative tokens", prefix + `[{"user_id":9,"email":"","total_tokens":-1,"actual_cost":1}]}}`, -1},
		{"negative actual", prefix + `[{"user_id":9,"email":"","total_tokens":1,"actual_cost":-1}]}}`, -1},
		{"duplicate", prefix + "[" + single + "," + single + "]}}", -1},
		{"upstream error", strings.Replace(prefix, `"code":0`, `"success":true,"code":403`, 1) + `[]}}`, -1},
		{"trailing JSON", prefix + `[]}}{}`, -1},
	} {
		t.Run(tc.name, func(t *testing.T) {
			rows, err := poolResponse(t, tc.raw).PoolBreakdown(ctx, 44, poolWindow())
			if tc.count < 0 {
				if err == nil || rows != nil {
					t.Error("invalid upstream data accepted")
				}
			} else if err != nil || rows == nil || len(rows) != tc.count {
				t.Fatalf("expected %d valid rows, got %d, err=%v", tc.count, len(rows), err)
			}
		})
	}
}
func TestPoolBreakdownKeepsFullLimitAndRejectsExcess(t *testing.T) {
	var rows []string
	for n := 1; n <= 201; n++ {
		rows = append(rows, fmt.Sprintf(`{"user_id":%d,"email":"","total_tokens":10,"actual_cost":0}`, n))
		if n < 200 {
			continue
		}
		body := `{"code":0,"data":{"start_date":"2026-12-20","end_date":"2026-12-25","users":[` + strings.Join(rows, ",") + `]}}`
		got, err := poolResponse(t, body).PoolBreakdown(context.Background(), 44, poolWindow())
		if n == 200 && (err != nil || len(got) != 200) {
			t.Errorf("missing full page: %d rows, err=%v", len(got), err)
		}
		if n > 200 && (err == nil || got != nil) {
			t.Error("accepted an oversized page")
		}
	}
}

func TestPoolTrendRequiresReliableBuckets(t *testing.T) {
	const prefix = `{"code":0,"data":{"start_date":"2026-12-20","end_date":"2026-12-25","granularity":"day","trend":`
	const point = `{"date":"2026-12-21","total_tokens":0,"actual_cost":0}`
	for _, tc := range []struct {
		name, raw string
		count     int
	}{
		{"empty", prefix + "[]}}", 0},
		{"zero", prefix + "[" + point + "]}}", 1},
		{"null", prefix + "null}}", -1},
		{"omitted", `{"code":0,"data":{"start_date":"2026-12-20","end_date":"2026-12-25","granularity":"day"}}`, -1},
		{"wrong granularity", strings.Replace(prefix, `"day"`, `"hour"`, 1) + "[]}}", -1},
		{"missing tokens", prefix + `[{"date":"2026-12-20","actual_cost":0}]}}`, -1},
		{"missing actual", prefix + `[{"date":"2026-12-20","total_tokens":15,"cost":0.4}]}}`, -1},
		{"wrong label", prefix + `[{"date":"2026-12-20 12:00","total_tokens":15,"actual_cost":0.4}]}}`, -1},
		{"duplicate", prefix + "[" + point + "," + point + "]}}", -1},
		{"nonmonotonic", prefix + "[" + point + "," + strings.Replace(point, "12-21", "12-20", 1) + "]}}", -1},
	} {
		t.Run(tc.name, func(t *testing.T) {
			got, err := poolResponse(t, tc.raw).PoolTrend(context.Background(), 44, nil, poolWindow())
			if tc.count < 0 {
				if err == nil || got != nil {
					t.Error("invalid upstream trend accepted")
				}
			} else if err != nil || got == nil || len(got) != tc.count {
				t.Fatalf("expected %d buckets, got %d, err=%v", tc.count, len(got), err)
			}
		})
	}
}
