package relay_test

import (
	"context"
	"fmt"
	"net/http"
	"strconv"
	"sync/atomic"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/internal/relay"
)

func TestRelationshipPagesOverlapAndRemainOrdered(t *testing.T) {
	third := make(chan struct{})
	var calls, running atomic.Int32
	p := newTestProvider(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		if running.Add(1) > 2 {
			t.Error("too many concurrent pages")
		}
		defer running.Add(-1)
		n, _ := strconv.Atoi(r.URL.Query().Get("page"))
		switch n {
		case 2:
			select {
			case <-third:
			case <-time.After(time.Second):
				t.Error("third page was held behind a slow second page")
			}
		case 3:
			close(third)
		}
		fmt.Fprintf(w, `{"code":0,"data":{"items":[{"id":%d,"subscriptions":[]}],"page":%d,"pages":5}}`, n, n)
	}))
	got, err := p.(relay.UserRelationshipSnapshotReader).ListUserRelationships(context.Background())
	if err != nil || len(got) != 5 || calls.Load() != 5 {
		t.Fatalf("pages %d, calls %d: %v", len(got), calls.Load(), err)
	}
	for i, row := range got {
		if row.User.ID != int64(i+1) {
			t.Fatalf("page %d: got user %d", i+1, row.User.ID)
		}
	}
}

func TestRelationshipPageErrorsNeverReturnPartialRows(t *testing.T) {
	for _, fail := range []string{"failed", "changed", "duplicate"} {
		t.Run(fail, func(t *testing.T) {
			p := newTestProvider(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				n, _ := strconv.Atoi(r.URL.Query().Get("page"))
				pages, id := 3, n
				if n == 2 {
					switch fail {
					case "failed":
						http.Error(w, "failed", http.StatusBadGateway)
						return
					case "changed":
						pages = 4
					case "duplicate":
						id = 1
					}
				}
				fmt.Fprintf(w, `{"code":0,"data":{"items":[{"id":%d,"subscriptions":[]}],"page":%d,"pages":%d}}`, id, n, pages)
			}))
			got, err := p.(relay.UserRelationshipSnapshotReader).ListUserRelationships(context.Background())
			if err == nil || len(got) > 0 {
				t.Fatalf("got %d members, error %v", len(got), err)
			}
		})
	}
}

func TestRelationshipDirectoryMetadata(t *testing.T) {
	for _, tc := range []struct {
		name, first, second string
		ok                  bool
	}{
		{"short", `{"items":[{"id":1}],"pages":2,"total":3}`, `{"items":[{"id":2}],"pages":2,"total":3}`, false},
		{"total changes", `{"items":[{"id":1}],"pages":2,"total":2}`, `{"items":[{"id":2}],"pages":2,"total":3}`, false},
		{"page size changes", `{"items":[{"id":1}],"pages":2,"page_size":1}`, `{"items":[{"id":2}],"pages":2,"page_size":10}`, false},
		{"page overflow", `{"items":[{"id":1},{"id":2}],"pages":1,"page_size":1}`, "", false},
		{"page mismatch", `{"items":[{"id":1}],"pages":2}`, `{"items":[{"id":2}],"page":1,"pages":2}`, false},
		{"empty first", `{"items":[],"pages":2}`, `{"items":[{"id":2}],"pages":2}`, false},
		{"missing items", `{"pages":1}`, "", false},
		{"duplicate on single page", `[{"id":1},{"id":1}]`, "", false},
		{"invalid identity", `[{"id":0}]`, "", false},
		{"empty directory", `{"items":[],"pages":0,"total":0}`, "", true},
		{"legacy list", `[{"id":41},{"id":42}]`, "", true},
		{"legacy page", `{"items":[{"id":1}],"pages":2}`, `{"items":[{"id":2}],"pages":2}`, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			p := newTestProvider(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				data := tc.first
				if r.URL.Query().Get("page") == "2" {
					data = tc.second
				}
				fmt.Fprintf(w, `{"code":0,"data":%s}`, data)
			}))
			got, err := p.(relay.UserRelationshipSnapshotReader).ListUserRelationships(context.Background())
			if (err == nil) != tc.ok || (err != nil && len(got) != 0) {
				t.Fatalf("returned %d rows, err %v", len(got), err)
			}
		})
	}
}
