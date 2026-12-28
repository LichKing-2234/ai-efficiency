package relayplanning

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"net/http"
	"net/http/httptest"
	"sync/atomic"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/internal/relay"
	"go.uber.org/zap"
)

// Exercise the actual sub2api adapter and a raw snapshot cache. Only the
// HTTP origin, clock and cache store are synthetic.
func TestMappingSubscriptionSnapshot(t *testing.T) {
	ctx := context.Background()
	expiry := time.Date(2031, 1, 2, 0, 0, 0, 0, time.UTC)
	for _, tc := range []struct {
		name                     string
		offset                   time.Duration
		alignment, repair, renew string
	}{
		{"before", -time.Nanosecond, "aligned", "", "extend"},
		{"at", 0, "aligned", "", "renew"},
		{"after", time.Nanosecond, "aligned", "", "renew"},
		{"extra expired", 0, "drifted", "blocked", "skip"},
		{"no expiry", 0, "aligned", "", "skip"},
		{"duplicate", 0, "aligned", "", "skip"},
		{"suspended", 0, "drifted", "blocked", "skip"},
		{"expired", 0, "drifted", "blocked", "renew"},
		{"empty", 0, "drifted", "add", "skip"},
		{"conflict", 0, "drifted", "stale", "extend"},
		{"omitted", 0, "unknown", "blocked", "extend"},
		{"null", 0, "unknown", "blocked", "extend"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f, _ := newRepairFixture(t)
			f.mapping.Update().SetMemberAssignments(map[string]int64{fmt.Sprint(f.alice.ID): 102}).SaveX(ctx)
			sub := map[string]any{"id": 11, "user_id": 1002, "group_id": 102, "status": "active", "expires_at": expiry}
			subs := []any{sub}
			person := map[string]any{"id": 1002, "username": "alice", "email": "alice@example.com", "status": "active"}
			switch tc.name {
			case "expired", "suspended":
				sub["status"] = tc.name
			case "no expiry":
				delete(sub, "expires_at")
			case "empty":
				subs = []any{}
			case "omitted", "null", "conflict", "extra expired", "duplicate":
				sub["expires_at"] = expiry.Add(time.Hour)
				if tc.name == "extra expired" || tc.name == "duplicate" {
					group := 101
					if tc.name == "duplicate" {
						group = 102
					}
					subs = append(subs, map[string]any{"id": 12, "user_id": 1002, "group_id": group, "status": "active", "expires_at": expiry})
				}
			}
			person["subscriptions"] = subs
			switch tc.name {
			case "omitted":
				delete(person, "subscriptions")
			case "null":
				person["subscriptions"] = nil
			case "conflict":
				person["subscriptions"] = []any{}
			}
			var batch, detail, writes atomic.Int32
			var restored, noTarget atomic.Bool
			dave := map[string]any{"id": 1005, "username": "dave", "email": "dave@example.org", "status": "active", "subscriptions": []any{}}
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.Method != "GET" {
					writes.Add(1)
					http.Error(w, "forbidden", 405)
					return
				}
				var data any
				switch r.URL.Path {
				case "/api/v1/admin/users":
					batch.Add(1)
					row := person
					if restored.Load() || noTarget.Load() {
						row = maps.Clone(person)
						row["subscriptions"] = subs
						if noTarget.Load() {
							row["subscriptions"] = []any{}
						}
					}
					data = map[string]any{"items": []any{row, dave}, "pages": 1}
				case "/api/v1/admin/groups":
					data = map[string]any{"items": []any{map[string]any{"id": 10, "platform": "openai", "status": "active"}, map[string]any{"id": 20, "platform": "openai", "status": "active"}, map[string]any{"id": 101, "platform": "openai", "status": "active"}, map[string]any{"id": 102, "platform": "openai", "status": "active"}}, "pages": 1}
				case "/api/v1/admin/accounts":
					data = map[string]any{"items": []any{}, "pages": 1}
				case "/api/v1/admin/users/1002/subscriptions":
					detail.Add(1)
					data = subs
					if noTarget.Load() {
						data = []any{}
					}
				case "/api/v1/admin/users/1005/subscriptions", "/api/v1/admin/users/1005/api-keys":
					data = []any{}
				case "/api/v1/admin/users/1002/api-keys":
					data = []any{}
				default:
					t.Errorf("unexpected read %s", r.URL.Path)
					http.NotFound(w, r)
					return
				}
				w.Header().Set("Content-Type", "application/json")
				_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": data})
			}))
			defer server.Close()
			provider := relay.NewSub2apiProvider(server.Client(), server.URL+"/v1", "test-key", "test-model", zap.NewNop())
			cache, err := NewCache(newPlanningFactsStore(), CacheOptions{Namespace: "snapshot"})
			if err != nil {
				t.Fatal(err)
			}
			service := NewService(f.client, relayPlanningProviderResolver(func(context.Context, int) (relay.Provider, error) { return provider, nil }), nil).WithCache(cache)
			now := expiry.Add(-time.Second)
			service.now = func() time.Time { return now }
			list := func() Mapping {
				t.Helper()
				ms, e := service.ListMappings(ctx, f.mapping.ProviderID)
				if e != nil || len(ms) != 1 {
					t.Fatalf("list %v", e)
				}
				return ms[0]
			}
			list()
			now = expiry.Add(tc.offset)
			m := list()
			if batch.Load() != 1 || detail.Load() != 0 {
				t.Fatalf("cache batch=%d detail=%d", batch.Load(), detail.Load())
			}
			repair, e := service.PreviewMappingRepair(ctx, f.mapping.ID)
			action := ""
			if errors.Is(e, ErrStaleRepair) {
				action = "stale"
			} else if e != nil {
				t.Fatal(e)
			} else if len(repair.Items) > 0 {
				action = repair.Items[0].Action
			}
			renew, e := service.PreviewMappingRenewal(ctx, f.mapping.ID, MappingRenewalPreviewRequest{Refresh: true})
			if e != nil || len(renew.Members) != 1 {
				t.Fatalf("renewal %v", e)
			}
			member := renew.Members[0]
			t.Logf("alignment=%s issues=%v repair=%q renewal=%s/%s detail=%d writes=%d", m.Alignment, m.AlignmentIssues, action, member.Status, member.PlannedAction, detail.Load(), writes.Load())
			if m.Alignment != tc.alignment || action != tc.repair || member.PlannedAction != tc.renew || writes.Load() != 0 {
				t.Errorf("want %s/%q/%s with no writes", tc.alignment, tc.repair, tc.renew)
			}
			if tc.name == "omitted" || tc.name == "null" || tc.name == "conflict" {
				// A missing subscription and an incomplete collection in the same plan.
				f.mapping.Update().SetMemberAssignments(map[string]int64{fmt.Sprint(f.alice.ID): 102, fmt.Sprint(f.dave.ID): 101}).SaveX(ctx)
				mixed := list()
				want := 1
				if tc.name == "conflict" {
					want = 2
				}
				if mixed.Alignment != "drifted" || len(mixed.AlignmentIssues) != want {
					t.Errorf("mixed list: %v", mixed.AlignmentIssues)
				}
				t.Logf("mixed: %v", mixed.AlignmentIssues)
				noTarget.Store(true)
				old, e := service.PreviewMappingRepair(ctx, f.mapping.ID)
				if e != nil || len(old.Items) != 2 || old.Items[0].Action != "add" {
					t.Fatalf("initial missing review %v", e)
				}
				noTarget.Store(false)
				_, e = service.ExecuteMappingRepair(ctx, f.mapping.ID, MappingRepairRequest{InitiatedByUserID: f.dave.ID, OperationKey: "test-conflict", ExpectedRelationshipFingerprint: old.RelationshipFingerprint, ItemIDs: []string{old.Items[0].ID}})
				if !errors.Is(e, ErrStaleRepair) || writes.Load() != 0 || f.client.RelationshipOperation.Query().CountX(ctx) != 0 {
					t.Fatalf("old review err=%v writes=%d", e, writes.Load())
				}
				restored.Store(true)
				service.RefreshProviderFacts(ctx, f.mapping.ProviderID)
				fresh := list()
				if len(fresh.AlignmentIssues) != 1 || fresh.AlignmentIssues[0].UserID != f.dave.ID || fresh.AlignmentIssues[0].Kind != "missing" {
					t.Errorf("refresh: %v", fresh.AlignmentIssues)
				}
			}
			if tc.name == "before" {
				now = expiry
				_, e := service.ExecuteMappingRenewal(ctx, f.mapping.ID, MappingRenewalExecuteRequest{RenewalDays: 365, OperationKey: "test-renewal", ExpectedRelationshipFingerprint: renew.RelationshipFingerprint, Members: []MappingRenewalReviewedMember{{UserID: f.alice.ID, TargetGroupID: 102, PlannedAction: "extend", RelayUserID: &member.RelayUserID, SubscriptionID: &member.SubscriptionID}}})
				var stale *StaleMappingRenewalError
				if !errors.As(e, &stale) || writes.Load() != 0 {
					t.Fatalf("crossing expiry err=%v writes=%d", e, writes.Load())
				}
			}
		})
	}
}
