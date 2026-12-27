package relay_test

import (
	"fmt"
	"net/http"
	"testing"

	"github.com/ai-efficiency/backend/internal/relay"
)

func TestPoolSubscribersReadAllPagesAndCheckMembership(t *testing.T) {
	reader := newTestProvider(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "GET" || r.URL.Path != "/api/v1/admin/groups/72/subscriptions" || r.URL.Query().Get("page_size") != "200" {
			t.Errorf("unexpected request %s %s", r.Method, r.URL)
			http.NotFound(w, r)
			return
		}
		switch r.URL.Query().Get("page") {
		case "1":
			fmt.Fprint(w, `{"code":0,"data":{"total":4,"pages":2,"page":1,"page_size":2,"items":[
        {"id":4,"user_id":72,"group_id":72,"status":"active","expires_at":"2000-01-01T00:00:00Z"},
        {"id":3,"user_id":15,"group_id":72,"status":"active","expires_at":"2099-01-01T00:00:00Z","user":{"id":15,"status":"active","email":"alice@example.com"}}
     ]}}`)
		case "2":
			fmt.Fprint(w, `{"code":0,"data":{"total":4,"pages":2,"page":2,"page_size":2,"items":[
        {"id":2,"user_id":24,"group_id":72,"status":"suspended","expires_at":"2099-01-01T00:00:00Z"},
        {"id":1,"user_id":26,"group_id":72,"status":"active","expires_at":"2099-01-01T00:00:00Z"}
     ]}}`)
		default:
			http.NotFound(w, r)
		}
	})).(relay.PoolSubscriberReader)
	got, err := reader.ListPoolSubscribers(t.Context(), 72)
	if err != nil || len(got) != 2 || got[0].UserID != 15 || got[0].Email != "alice@example.com" || got[1].UserID != 26 || got[1].Email != "" {
		t.Fatalf("subscribers = %+v, err = %v", got, err)
	}
}

func TestPoolSubscribersRejectsPartialOrMismatchedResponse(t *testing.T) {
	for name, body := range map[string]string{
		"wrong group":                 `{"code":0,"data":{"page":1,"page_size":200,"total":1,"pages":1,"items":[{"id":1,"group_id":73,"user_id":2}]}}`,
		"wrong user":                  `{"code":0,"data":{"page":1,"page_size":200,"total":1,"pages":1,"items":[{"id":1,"group_id":72,"user_id":2,"user":{"id":5}}]}}`,
		"incomplete":                  `{"code":0,"data":{"page":1,"page_size":200,"total":2,"pages":1,"items":[{"id":1,"group_id":72,"user_id":2}]}}`,
		"duplicate":                   `{"code":0,"data":{"page":1,"page_size":200,"total":2,"pages":1,"items":[{"id":1,"group_id":72,"user_id":2},{"id":1,"group_id":72,"user_id":3}]}}`,
		"missing pages":               `{"code":0,"data":{"page":1,"page_size":200,"total":0,"items":[]}}`,
		"missing items":               `{"code":0,"data":{"page":1,"page_size":200,"pages":1,"total":0}}`,
		"impossible empty page count": `{"code":0,"data":{"page":1,"page_size":200,"pages":2,"total":0,"items":[]}}`,
		"missing total":               `{"code":0,"data":{"page":1,"page_size":200,"pages":1,"items":[]}}`,
		"unverified":                  `{"code":0,"data":{"page":1,"page_size":200,"pages":1,"total":1,"items":[{"id":1}]}}`,
	} {
		t.Run(name, func(t *testing.T) {
			reader := newTestProvider(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { fmt.Fprint(w, body) })).(relay.PoolSubscriberReader)
			if got, err := reader.ListPoolSubscribers(t.Context(), 72); err == nil || got != nil {
				t.Fatalf("accepted %v, %v", got, err)
			}
		})
	}
}

func TestPoolActorLookupDoesNotPageDirectoryForMissingAllowedGroups(t *testing.T) {
	provider := newTestProvider(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/api/v1/admin/users/8" || r.Method != http.MethodGet {
			t.Errorf("extra request: %v", r.URL)
			http.NotFound(w, r)
			return
		}
		fmt.Fprint(w, `{"code":0,"data":{"id":8,"email":"alice@example.com","status":"active"}}`)
	}))
	user, err := provider.(relay.PoolIdentityReader).GetPoolIdentity(t.Context(), 8)
	if err != nil || user.ID != 8 || user.Email != "alice@example.com" || user.Status != "active" {
		t.Fatalf("user=%+v, err=%v", user, err)
	}
}

func TestPoolSubscribersEmptyGroupAfterRevocation(t *testing.T) {
	for _, pages := range []int{0, 1} {
		t.Run(fmt.Sprintf("pages=%d", pages), func(t *testing.T) {
			reader := newTestProvider(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				fmt.Fprintf(w, `{"code":0,"data":{"page":1,"page_size":200,"pages":%d,"total":0,"items":[]}}`, pages)
			})).(relay.PoolSubscriberReader)
			if got, err := reader.ListPoolSubscribers(t.Context(), 72); err != nil || len(got) != 0 {
				t.Fatalf("empty group: got=%v err=%v", got, err)
			}
		})
	}
}
