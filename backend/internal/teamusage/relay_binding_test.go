package teamusage

import (
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"

	"github.com/ai-efficiency/backend/internal/relay"
	"go.uber.org/zap"
)

func TestRelayBindingUsesOnlyIdentityAndReconcilesOnMiss(t *testing.T) {
	const matched = `"id":7,"email":"alice@example.com"`
	for _, tc := range []struct {
		name, fields string
		status       int
		wantID       int64
		wantSearches int32
	}{
		{"absent groups", matched, 200, 7, 0},
		{"empty groups", matched + `,"allowed_groups":[]`, 200, 7, 0},
		{"normal groups", matched + `,"allowed_groups":[42]`, 200, 7, 0},
		{"invalid groups", matched + `,"allowed_groups":"invalid"`, 200, 0, 0},
		{"invalid subscriptions", matched + `,"subscriptions":false`, 200, 0, 0},
		{"lookup failure", "", 503, 0, 0},
		{"missing identity", "", 404, 8, 1},
		{"changed identity", `"id":7,"email":"bob@example.org"`, 200, 8, 1},
	} {
		t.Run(tc.name, func(t *testing.T) {
			var details, searches, directory atomic.Int32
			mux := http.NewServeMux()
			mux.HandleFunc("/api/v1/admin/users/7", func(w http.ResponseWriter, r *http.Request) {
				details.Add(1)
				w.WriteHeader(tc.status)
				fmt.Fprintf(w, `{"success":true,"data":{%s}}`, tc.fields)
			})
			mux.HandleFunc("/api/v1/admin/users", func(w http.ResponseWriter, r *http.Request) {
				if r.URL.Query().Get("search") != "alice@example.com" {
					directory.Add(1)
					http.Error(w, "unexpected list", http.StatusBadRequest)
					return
				}
				searches.Add(1)
				fmt.Fprint(w, `{"success":true,"data":[{"id":8,"email":"alice@example.com"}]}`)
			})
			server := httptest.NewServer(mux)
			defer server.Close()
			provider := relay.NewSub2apiProvider(server.Client(), server.URL, "test-key", "test-model", zap.NewNop())
			id, err := (&Service{}).resolveRelayUserID(t.Context(), provider, 1, "alice@example.com", 7)
			if id != tc.wantID || (err != nil) != (tc.wantID == 0) || err != nil && !strings.Contains(err.Error(), "get cached relay user") {
				t.Fatalf("id = %d, err = %v, want id %d", id, err, tc.wantID)
			}
			if details.Load() != 1 || searches.Load() != tc.wantSearches || directory.Load() != 0 {
				t.Fatalf("detail = %d, search = %d, directory = %d", details.Load(), searches.Load(), directory.Load())
			}
		})
	}
}
