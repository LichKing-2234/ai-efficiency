package relay_test

import (
	"context"
	"errors"
	"net/http"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/internal/relay"
)

var recentAt = time.Date(2026, 7, 2, 0, 2, 0, 0, time.UTC)

func recentRow(id int, age time.Duration, ms any) map[string]any {
	return map[string]any{
		"id": id, "user_id": 7, "created_at": recentAt.Add(-age),
		"input_tokens": 3, "output_tokens": 4, "cache_read_tokens": 999, "cache_creation_tokens": 999,
		"duration_ms": ms,
	}
}

func recentReader(t *testing.T, handler http.HandlerFunc) relay.UserRecentStatsReader {
	t.Helper()
	mux := http.NewServeMux()
	registerUsageOriginLoginHandlers(mux, &sync.Mutex{}, map[string]int{})
	mux.HandleFunc("/api/v1/usage", handler)
	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		t.Errorf("unexpected stats dependency %s", r.URL.Path)
		w.WriteHeader(http.StatusNotFound)
	})
	return newTestProvider(t, mux).(relay.UserRecentStatsReader)
}

func readRecent(t *testing.T, reader relay.UserRecentStatsReader) (*relay.UserRecentStats, error) {
	t.Helper()
	return reader.ReadUserRecentStats(context.Background(), "alice@example.com", "test-password", 7, recentAt)
}

func TestRecentStatsReadsOneUserPrefixAcrossMidnight(t *testing.T) {
	var calls atomic.Int32
	reader := recentReader(t, func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		q := r.URL.Query()
		if r.Method != http.MethodGet || !strings.HasPrefix(r.Header.Get("Authorization"), "Bearer ") ||
			r.Header.Get("x-api-key") != "" || q.Has("user_id") || q.Get("start_date") != "2026-07-01" || q.Get("end_date") != "2026-07-02" ||
			q.Get("timezone") != "UTC" || q.Get("sort_by") != "created_at" || q.Get("sort_order") != "desc" || q.Get("page") != "1" || q.Get("page_size") != "100" {
			t.Error("expected one date-bounded descending user log query")
		}
		items := []any{
			recentRow(8, -time.Millisecond, 50000), recentRow(7, 0, 0), recentRow(6, time.Second, 100),
			recentRow(5, 2*time.Second, nil), recentRow(4, time.Minute, 101), recentRow(3, 4*time.Minute, nil),
			recentRow(2, 5*time.Minute, 200), recentRow(1, 5*time.Minute+time.Nanosecond, 50000),
		}
		writeOriginEnvelope(w, map[string]any{"items": items, "page": 1, "page_size": 100, "total": len(items)})
	})
	got, err := readRecent(t, reader)
	if err != nil || got == nil || got.Requests != 6 || got.DurationSamples != 4 || got.AverageDurationMs == nil ||
		*got.AverageDurationMs != 100.25 || got.Rpm != 1 || got.Tpm != 8 || calls.Load() != 1 {
		t.Fatalf("unexpected five-minute aggregate %+v, %v", got, err)
	}
}

func TestRecentStatsCompleteness(t *testing.T) {
	for _, tt := range []struct {
		name                     string
		total, inside, wantCalls int
		incomplete               bool
	}{
		{"no requests", 0, 0, 1, false},
		{"missing durations", 2, 2, 1, false},
		{"older boundary stops read", 70000, 4, 1, false},
		{"covers first page exactly", 100, 100, 1, false},
		{"replace prefix instead of adding two overlapping pages", 80000, 138, 2, false},
		{"too busy to cover bounded window", 1001, 1001, 2, true},
	} {
		t.Run(tt.name, func(t *testing.T) {
			var calls atomic.Int32
			reader := recentReader(t, func(w http.ResponseWriter, r *http.Request) {
				n := calls.Add(1)
				size, _ := strconv.Atoi(r.URL.Query().Get("page_size"))
				if r.URL.Query().Get("page") != "1" || (n == 1 && size != 100) || (n == 2 && size != 1000) {
					t.Error("unexpected prefix size or offset")
				}
				items := make([]any, 0)
				for i := 0; i < min(size, tt.total); i++ {
					age := time.Minute
					if i >= tt.inside {
						age = 6 * time.Minute
					}
					items = append(items, recentRow(tt.total-i, age, nil))
				}
				writeOriginEnvelope(w, map[string]any{"items": items, "page": 1, "page_size": size, "total": tt.total})
			})
			got, err := readRecent(t, reader)
			if calls.Load() != int32(tt.wantCalls) {
				t.Fatalf("reads = %d", calls.Load())
			}
			if tt.incomplete {
				if !errors.Is(err, relay.ErrRecentUsageIncomplete) || got != nil {
					t.Fatalf("truncated stats = %+v, %v", got, err)
				}
				return
			}
			if err != nil || got == nil || got.Requests != int64(tt.inside) || got.Rpm != int64(tt.inside/5) || got.Tpm != int64(tt.inside*7/5) || got.DurationSamples != 0 || got.AverageDurationMs != nil {
				t.Fatalf("incomplete/empty window = %+v, %v", got, err)
			}
		})
	}
}

func TestRecentStatsRejectsUntrustedOrPartialData(t *testing.T) {
	for _, name := range []string{"login mismatch", "row mismatch", "unsorted", "missing id", "duplicate", "invalid duration", "missing tokens", "negative tokens", "missing total", "lower bound", "short page", "wrong page", "wrong size", "null list", "no date", "forbidden", "invalid credentials", "large body"} {
		t.Run(name, func(t *testing.T) {
			reader := recentReader(t, func(w http.ResponseWriter, r *http.Request) {
				first, second := recentRow(2, time.Second, 10), recentRow(1, time.Minute, 20)
				data := map[string]any{"items": []any{first, second}, "page": 1, "page_size": 100, "total": 2}
				switch name {
				case "login mismatch":
					t.Error("mismatch should stop before /usage")
				case "row mismatch":
					second["user_id"] = 8
				case "unsorted":
					second["created_at"] = recentAt
				case "missing id":
					delete(first, "id")
				case "duplicate":
					second["id"] = 2
				case "invalid duration":
					first["duration_ms"] = -1
				case "missing tokens":
					delete(first, "output_tokens")
				case "negative tokens":
					first["input_tokens"] = -1
				case "missing total":
					delete(data, "total")
				case "lower bound":
					data["total_is_lower_bound"] = true
				case "short page":
					data["total"] = 3
				case "wrong page":
					data["page"] = 2
				case "wrong size":
					data["page_size"] = 50
				case "null list":
					data["items"] = nil
					data["total"] = 0
				case "no date":
					delete(first, "created_at")
				case "forbidden":
					w.WriteHeader(http.StatusForbidden)
					return
				case "invalid credentials":
					w.WriteHeader(http.StatusUnauthorized)
					return
				case "large body":
					data["extra"] = strings.Repeat("x", 4<<20)
				}
				writeOriginEnvelope(w, data)
			})
			id := int64(7)
			want := relay.ErrRecentUsageIncomplete
			switch name {
			case "login mismatch":
				id = 8
				want = relay.ErrUsageOriginIdentityMismatch
			case "row mismatch":
				want = relay.ErrUsageOriginIdentityMismatch
			case "forbidden":
				want = relay.ErrUsageForbidden
			case "invalid credentials":
				want = relay.ErrInvalidCredentials
			case "large body":
				want = nil
			}
			got, err := reader.ReadUserRecentStats(context.Background(), "alice@example.com", "test-password", id, recentAt)
			if got != nil || err == nil || (want != nil && !errors.Is(err, want)) {
				t.Fatalf("returned %+v, %v", got, err)
			}
		})
	}
}

// Relay hydrates associations on each usage row. The response budget must
// account for those fields even though the aggregate has no use for them.
func TestRecentStatsHydratedPrefix(t *testing.T) {
	for _, tc := range []struct {
		name   string
		inside int
		age    time.Duration
		sizes  []int
	}{
		{"ordinary user", 12, 2 * time.Minute, []int{100}},
		{"busy user", 347, 2 * time.Minute, []int{100, 500}},
		{"dense minute", 827, 30 * time.Second, []int{100, 1000}},
		{"sudden burst", 713, 2 * time.Minute, []int{100, 500, 1000}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			var calls atomic.Int32
			metadata := strings.Repeat("x", 12<<10)
			reader := recentReader(t, func(w http.ResponseWriter, r *http.Request) {
				idx := int(calls.Add(1)) - 1
				size, _ := strconv.Atoi(r.URL.Query().Get("page_size"))
				if idx >= len(tc.sizes) || size != tc.sizes[idx] || r.URL.Query().Get("page") != "1" {
					t.Errorf("unexpected prefix %d at read %d", size, idx+1)
				}
				items := make([]any, 0, size)
				for i := 0; i < size; i++ {
					age := tc.age
					if i >= tc.inside {
						age = 6 * time.Minute
					}
					row := recentRow(45000-i, age, 125)
					row["group"] = map[string]any{"description": metadata}
					items = append(items, row)
				}
				writeOriginEnvelope(w, map[string]any{"items": items, "total": 45000, "page": 1, "page_size": size})
			})
			got, err := readRecent(t, reader)
			if err != nil || got == nil || got.Requests != int64(tc.inside) || got.DurationSamples != got.Requests ||
				got.AverageDurationMs == nil || *got.AverageDurationMs != 125 || got.Rpm != int64(tc.inside/5) || got.Tpm != int64(tc.inside*7/5) || int(calls.Load()) != len(tc.sizes) {
				t.Fatalf("expected %d records in %d reads, got %+v in %d reads, %v", tc.inside, len(tc.sizes), got, calls.Load(), err)
			}
		})
	}
}

func TestRecentStatsValidatesCompleteEnvelope(t *testing.T) {
	const data = `{"page":1,"items":[],"page_size":100,"total":0}`
	for _, tc := range []struct {
		name, body string
		ok         bool
	}{
		{"status after data", `{"data":` + data + `,"code":0,"extra":{"ignored":[1,2]}}`, true},
		{"boolean status", `{"success":true,"data":` + data + `}`, true},
		{"failed status after data", `{"data":` + data + `,"code":7}`, false},
		{"missing status", `{"data":` + data + `}`, false},
		{"missing page", `{"code":0}`, false},
		{"duplicate page", `{"code":0,"data":` + data + `,"data":` + data + `}`, false},
		{"duplicate items", `{"code":0,"data":{"items":[],"page":1,"page_size":100,"total":0,"items":[]}}`, false},
		{"invalid row", `{"code":0,"data":{"items":[false],"page":1,"page_size":100,"total":1}}`, false},
		{"malformed array", `{"code":0,"data":{"items":[}}`, false},
		{"truncated envelope", `{"code":0,"data":` + data, false},
		{"trailing content", `{"code":0,"data":` + data + `}{}`, false},
		{"over budget", `{"code":0,"data":` + data + `}` + strings.Repeat(" ", 4<<20), false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			reader := recentReader(t, func(w http.ResponseWriter, r *http.Request) {
				_, _ = w.Write([]byte(tc.body))
			})
			got, err := readRecent(t, reader)
			if tc.ok && (err != nil || got == nil || got.Requests != 0) || !tc.ok && (err == nil || got != nil) {
				t.Fatalf("unexpected result: %+v, %v", got, err)
			}
		})
	}
}
