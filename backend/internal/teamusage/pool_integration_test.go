package teamusage

import (
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strconv"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/internal/relay"
	"go.uber.org/zap"
)

// Exercise the actual Relay adapter and the directory, with one person in
// two pools. Both the member and interval stay identical across switches.
func TestPoolUsageIsolationAcrossGroups(t *testing.T) {
	f := newPoolScopeFixture(t)
	actor, _ := f.person(t, "actor", "dev")
	other, _ := f.person(t, "other", "sales")
	type fields = map[string]any
	subscription := func(group int, id int, email string) fields {
		return fields{"id": id*100 + group, "user_id": id, "group_id": group, "status": "active", "expires_at": time.Now().AddDate(0, 1, 0),
			"user":  fields{"id": id, "email": email, "status": "active"},
			"group": fields{"id": group, "name": fmt.Sprintf("Pool %d", group), "platform": "openai", "status": "active"}}
	}
	actorSub := func(g int) fields { return subscription(g, *actor.RelayUserID, actor.Email) }
	otherSub := func(g int) fields { return subscription(g, *other.RelayUserID, other.Email) }
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var data any
		path := r.URL.Path
		switch path {
		case fmt.Sprintf("/api/v1/admin/users/%d", *actor.RelayUserID):
			data = actorSub(7)["user"]
		case fmt.Sprintf("/api/v1/admin/users/%d/subscriptions", *actor.RelayUserID):
			data = []fields{actorSub(7), actorSub(8)}
		case "/api/v1/admin/groups/7/subscriptions", "/api/v1/admin/groups/8/subscriptions":
			g := 7
			if path == "/api/v1/admin/groups/8/subscriptions" {
				g = 8
			}
			data = fields{"items": []fields{actorSub(g), otherSub(g)}, "page": 1, "page_size": 200, "total": 2, "pages": 1}
		case "/api/v1/admin/dashboard/user-breakdown", "/api/v1/admin/dashboard/trend":
			q := r.URL.Query()
			value, ok := map[string]int{"7": 100, "8": 900}[q.Get("group_id")]
			if !ok {
				t.Errorf("incorrect group: %v", q)
			}
			resp := fields{"start_date": weekInPool.StartDate, "end_date": weekInPool.EndDate}
			if path == "/api/v1/admin/dashboard/user-breakdown" {
				resp["users"] = []fields{{"user_id": *other.RelayUserID, "email": other.Email, "total_tokens": value, "actual_cost": value / 100}}
			} else {
				if q.Get("user_id") != strconv.Itoa(*other.RelayUserID) {
					t.Errorf("incorrect member: %v", q)
				}
				resp["granularity"] = "day"
				resp["trend"] = []fields{{"date": weekInPool.StartDate, "total_tokens": value, "actual_cost": value / 100}}
			}
			data = resp
		default:
			t.Errorf("unexpected pool call %s", path)
			http.NotFound(w, r)
			return
		}
		json.NewEncoder(w).Encode(fields{"code": 0, "data": data})
	}))
	defer upstream.Close()
	provider := relay.NewSub2apiProvider(upstream.Client(), upstream.URL+"/v1", "test-key", "test-model", zap.NewNop())
	provider.(interface{ SetAdminAPIKey(string) }).SetAdminAPIKey("test")
	f.providerResolver = fakeProviderResolver{provider: provider}
	overview := NewPoolOverview(f.Service)
	for _, tc := range []struct{ group, tokens int64 }{{7, 100}, {8, 900}, {7, 100}} {
		ranking, err := overview.Ranking(t.Context(), actor.ID, tc.group, weekInPool)
		if err != nil || ranking.TotalTokens != tc.tokens || len(ranking.Items) != 2 ||
			ranking.Items[1].UserID != other.ID || ranking.Items[1].ActualCost != float64(tc.tokens/100) {
			t.Fatalf("ranking %v err %v", ranking, err)
		}
		trend, err := overview.Trend(t.Context(), actor.ID, tc.group, other.ID, weekInPool)
		if err != nil || len(trend) != 1 || trend[0].TotalTokens != tc.tokens {
			t.Fatalf("trend %v err %v", trend, err)
		}
	}
	if _, err := overview.Ranking(t.Context(), actor.ID, 9, weekInPool); !errors.Is(err, ErrPoolScopeDenied) {
		t.Fatalf("unexpected result %v", err)
	}
}
