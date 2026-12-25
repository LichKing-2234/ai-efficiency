package relay_test

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/internal/relay"
)

func TestReadGroupOAuthPoolUsageBoundsParallelGroupReads(t *testing.T) {
	var mu sync.Mutex
	var active, peak, calls int
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/accounts", func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		active++
		calls++
		peak = max(peak, active)
		mu.Unlock()
		time.Sleep(50 * time.Millisecond)
		mu.Lock()
		active--
		mu.Unlock()
		writeOriginEnvelope(w, map[string]any{"items": []any{}, "page": 1, "pages": 1})
	})

	reader := newTestProvider(t, mux).(relay.GroupOAuthPoolUsageReader)
	state, err := reader.ReadGroupOAuthPoolUsage(t.Context(), []int64{8, 7, 6, 5, 4, 3, 2, 1, 1, 0, -1})
	if err != nil || state.Status != "empty" {
		t.Fatalf("pool state = %+v, err = %v", state, err)
	}
	mu.Lock()
	defer mu.Unlock()
	if peak != 4 || calls != 8 {
		t.Fatalf("peak concurrent reads = %d, total = %d, want 4 and 8", peak, calls)
	}
}

func TestReadGroupOAuthPoolUsageCancelsOutstandingGroupReads(t *testing.T) {
	for _, mode := range []string{"group failure", "caller cancellation"} {
		t.Run(mode, func(t *testing.T) {
			ctx, cancel := context.WithTimeout(t.Context(), 2*time.Second)
			defer cancel()
			started := make(chan struct{})
			stopped := make(chan struct{})
			mux := http.NewServeMux()
			mux.HandleFunc("/api/v1/admin/accounts", func(w http.ResponseWriter, r *http.Request) {
				switch r.URL.Query().Get("group") {
				case "1":
					close(started)
					<-r.Context().Done()
					close(stopped)
				case "2":
					select {
					case <-started:
					case <-ctx.Done():
						return
					}
					if mode == "caller cancellation" {
						cancel()
						return
					}
					w.WriteHeader(http.StatusBadGateway)
				}
			})
			reader := newTestProvider(t, mux).(relay.GroupOAuthPoolUsageReader)
			_, err := reader.ReadGroupOAuthPoolUsage(ctx, []int64{1, 2})
			if mode == "caller cancellation" {
				if !errors.Is(err, context.Canceled) {
					t.Fatalf("expected caller cancellation, got %v", err)
				}
			} else if err == nil || !strings.Contains(err.Error(), "group 2: unexpected status 502") {
				t.Fatalf("expected original group failure, got %v", err)
			}
			select {
			case <-stopped:
			case <-time.After(time.Second):
				t.Fatal("outstanding group read was not canceled")
			}
		})
	}
}

func TestReadGroupOAuthPoolUsageFiltersAccountsAndAveragesValidSevenDaySnapshots(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/accounts", func(w http.ResponseWriter, r *http.Request) {
		if got := r.URL.Query().Get("type"); got != "oauth" {
			t.Errorf("account type filter = %q, want oauth", got)
		}
		if got := r.URL.Query().Get("status"); got != "" {
			t.Errorf("account status filter = %q, want no upstream status filter", got)
		}
		if got := r.URL.Query().Get("page_size"); got != "1000" {
			t.Errorf("account page size = %q, want 1000", got)
		}
		groupID := r.URL.Query().Get("group")
		items := []map[string]any{}
		switch groupID {
		case "42":
			items = []map[string]any{
				{"id": 1, "type": "oauth", "status": "active"},
				{"id": 2, "type": "oauth", "status": "active"},
				{"id": 6, "type": "oauth", "status": "active", "rate_limit_reset_at": "2099-07-16T00:00:00Z"},
				{"id": 3, "type": "api_key", "status": "active"},
				{"id": 4, "type": "oauth", "status": "inactive"},
			}
		case "43":
			items = []map[string]any{
				{"id": 2, "type": "oauth", "status": "active"},
				{"id": 5, "type": "oauth", "status": "active"},
			}
		default:
			t.Errorf("unexpected group filter %q", groupID)
			return
		}
		writeOriginEnvelope(w, map[string]any{"items": items, "page": 1, "pages": 1})
	})
	mux.HandleFunc("/api/v1/admin/accounts/usage/batch", func(w http.ResponseWriter, r *http.Request) {
		var payload struct {
			AccountIDs []int64 `json:"account_ids"`
			Force      bool    `json:"force"`
		}
		if err := json.NewDecoder(r.Body).Decode(&payload); err != nil {
			t.Errorf("decode batch payload: %v", err)
			return
		}
		if got, want := payload.AccountIDs, []int64{1, 2, 5, 6}; !equalInt64s(got, want) {
			t.Errorf("batch account IDs = %v, want %v", got, want)
		}
		if payload.Force {
			t.Error("batch usage force = true, want false")
		}
		writeOriginEnvelope(w, map[string]any{
			"usage": map[string]any{
				"1": map[string]any{
					"updated_at": "2099-07-15T01:00:00Z",
					"seven_day":  map[string]any{"utilization": 10, "resets_at": "2099-07-23T00:00:00Z"},
				},
				"2": map[string]any{
					"updated_at": "2099-07-15T02:00:00Z",
					"seven_day":  map[string]any{"utilization": 30, "resets_at": "2099-07-22T00:00:00Z"},
				},
				"6": map[string]any{
					"updated_at": "2099-07-15T04:00:00Z",
					"seven_day":  map[string]any{"utilization": 50, "resets_at": "2099-07-24T00:00:00Z"},
				},
				"5": map[string]any{"updated_at": "2099-07-15T03:00:00Z"},
			},
			"errors": map[string]string{},
		})
	})

	// Each pool group's ops overview is passed through: the tooltip shows the
	// same health_score the admin Ops Monitoring surface shows.
	mux.HandleFunc("/api/v1/admin/ops/dashboard/overview", func(w http.ResponseWriter, r *http.Request) {
		groupID := r.URL.Query().Get("group_id")
		scores := map[string]map[string]any{
			"42": {"health_score": 63, "upstream_error_rate": 0.0, "ttft": map[string]any{"p99_ms": 82077}},
			"43": {"health_score": 41, "upstream_error_rate": 0.25, "ttft": map[string]any{"p99_ms": 12000}},
		}
		payload, ok := scores[groupID]
		if !ok {
			http.Error(w, "unknown group", http.StatusBadGateway)
			return
		}
		writeOriginEnvelope(w, payload)
	})

	reader := newTestProvider(t, mux).(relay.GroupOAuthPoolUsageReader)
	state, err := reader.ReadGroupOAuthPoolUsage(context.Background(), []int64{43, 42, 42})
	if err != nil {
		t.Fatalf("ReadGroupOAuthPoolUsage() error = %v", err)
	}
	if state.Status != "ok" || len(state.Groups) != 2 {
		t.Fatalf("pool state = %+v, want two groups", state)
	}
	group42 := state.Groups[0]
	if group42.GroupID != "42" || group42.Status != "ok" || group42.ValidOAuthAccounts != 3 || group42.TotalActiveOAuthAccounts != 3 || group42.AverageWeeklyUtilization != 30 {
		t.Fatalf("group 42 = %+v", group42)
	}
	if got := group42.NextResetAt.UTC(); !got.Equal(time.Date(2099, 7, 22, 0, 0, 0, 0, time.UTC)) {
		t.Fatalf("group 42 reset = %s, want 2099-07-22", got)
	}
	group43 := state.Groups[1]
	if group43.GroupID != "43" || group43.Status != "partial" || group43.ValidOAuthAccounts != 1 || group43.TotalActiveOAuthAccounts != 2 || group43.AverageWeeklyUtilization != 30 {
		t.Fatalf("group 43 = %+v", group43)
	}

	if group42.GroupOps == nil || group42.GroupOps.HealthScore == nil || *group42.GroupOps.HealthScore != 63 {
		t.Fatalf("group 42 ops = %+v, want health_score 63", group42.GroupOps)
	}
	if group42.GroupOps.TTFTP99Ms == nil || *group42.GroupOps.TTFTP99Ms != 82077 {
		t.Fatalf("group 42 ttft = %+v", group42.GroupOps)
	}
	if group43.GroupOps == nil || group43.GroupOps.HealthScore == nil || *group43.GroupOps.HealthScore != 41 {
		t.Fatalf("group 43 ops = %+v, want health_score 41", group43.GroupOps)
	}

}

func equalInt64s(left, right []int64) bool {
	if len(left) != len(right) {
		return false
	}
	for i := range left {
		if left[i] != right[i] {
			return false
		}
	}
	return true
}
