package handler

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"slices"
	"testing"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/relayplanning"
	"github.com/gin-gonic/gin"
	"go.uber.org/zap"
)

// Exercise the real sub2api key owner validation and exact-ID DELETE.
// The only permitted mutation endpoint belongs to subscription 505.
type retainedKeyAPI interface {
	ListUserAPIKeys(context.Context, int64) ([]relay.APIKey, error)
	relay.UserSubscriptionLister
	RemoveSubscriptionByID(context.Context, int64, int64, int64) error
}

type retainedKeyProvider struct {
	*pendingMergeProvider
	api retainedKeyAPI
}

func (p *retainedKeyProvider) ListUserAPIKeys(ctx context.Context, id int64) ([]relay.APIKey, error) {
	return p.api.ListUserAPIKeys(ctx, id)
}

func (p *retainedKeyProvider) ListUserSubscriptions(ctx context.Context, id int64) ([]relay.UserSubscription, error) {
	return p.api.ListUserSubscriptions(ctx, id)
}

func (p *retainedKeyProvider) RemoveSubscriptionByID(ctx context.Context, uid, gid, id int64) error {
	return p.api.RemoveSubscriptionByID(ctx, uid, gid, id)
}

func (p *retainedKeyProvider) RemoveSubscriptionForUser(context.Context, int64, int64) error {
	return fmt.Errorf("unexpected group-only delete")
}

func newRetainedKeyProvider(t *testing.T, backing *pendingMergeProvider) *retainedKeyProvider {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /api/v1/admin/users/45/api-keys", func(w http.ResponseWriter, r *http.Request) {
		if backing.keyError != nil {
			w.WriteHeader(503)
			return
		}
		rows := []gin.H{}
		for _, k := range backing.keys[45] {
			rows = append(rows, gin.H{"id": k.ID, "user_id": k.UserID, "group_id": k.GroupID, "status": k.Status})
		}
		_ = json.NewEncoder(w).Encode(gin.H{"code": 0, "data": gin.H{"items": rows, "pages": 1}})
	})
	mux.HandleFunc("GET /api/v1/admin/users/45/subscriptions", func(w http.ResponseWriter, r *http.Request) {
		_ = json.NewEncoder(w).Encode(gin.H{"code": 0, "data": backing.subscriptions[45]})
	})
	mux.HandleFunc("DELETE /api/v1/admin/subscriptions/505", func(w http.ResponseWriter, r *http.Request) {
		if err := backing.RemoveSubscriptionForUser(r.Context(), 45, 102); err != nil {
			w.WriteHeader(http.StatusOK) // Failure before applying, no reply envelope.
			return
		}
		_ = json.NewEncoder(w).Encode(gin.H{"code": 0, "data": gin.H{}})
	})
	server := httptest.NewServer(mux)
	t.Cleanup(server.Close)
	p := &retainedKeyProvider{pendingMergeProvider: backing}
	p.api = relay.NewSub2apiProvider(server.Client(), server.URL+"/v1", "test-key", "test-model", zap.NewNop()).(retainedKeyAPI)
	return p
}

// A zero return group leaves reviewed Keys on the old target. Count attempts
// and deletion requests separately from effective writes and response codes.
func TestMergeRetainedKeyBeforeDelete(t *testing.T) {
	for _, tc := range []struct{ name, phase, change string }{
		{"before first confirmation", "first", "moved"},
		{"moved before review", "preview", "moved"},
		{"gone after review", "confirm", "gone"},
		{"owner before review", "preview", "owner"},
		{"duplicate inconsistent", "confirm", "duplicate"},
		{"zero reversed", "confirm", "moved"},
		{"gone before review", "preview", "gone"},
		{"unavailable after review", "confirm", "unknown"},
		{"ownership changed", "confirm", "owner"},
		{"moved before direct resume", "direct", "moved"},
		{"after resume starts", "late", "moved"},
		{"during first dispatch", "initial", "moved"},
		{"unrelated key", "ok", "unrelated"},
		{"new key on target", "ok", "new"},
		{"no reviewed key", "ok", "none"},
		{"inactive at review is not retained", "ok", "inactive"},
		{"inactive after review still bound", "ok", "disabled"},
		{"no keys frozen on old member step", "ok", "legacy"},
		{"second reviewed key changed", "confirm", "second"},
		{"unchanged", "ok", ""},
		{"restore", "restore", ""},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f := newRelayPlanningRenewalExecutionFixture(t)
			ctx := f.ctx
			p := newRetainedKeyProvider(t, &pendingMergeProvider{relayPlanningSearchProvider: f.provider, failRemove: tc.phase != "initial", faultID: 45})
			src, run := createRelayPlanningHandlerDirectory(t, ctx, f.client, "dept-renewal")
			f.client.DirectoryDepartment.Create().SetSourceID(src.ID).SetLastSeenRunID(run.ID).SetExternalID("child").SetName("Child").SetPath("synthetic/child").SaveX(ctx)
			u := createRelayPlanningDirectoryUser(t, ctx, f.client, src, run, "dept-renewal", "erin", "erin@example.org", 45)
			p.users[45] = &relay.User{ID: 45, Username: u.Username, Email: u.Email, Status: "active"}
			p.groups = append(p.groups, relay.Group{ID: 10, Platform: "openai", Name: "Template", Status: "active"}, relay.Group{ID: 11, Platform: "openai", Name: "Return", Status: "active"}, relay.Group{ID: 201, Platform: "openai", Name: "Destination", Status: "active"})
			p.accounts = []relay.Account{{ID: 72, Platform: "openai", GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 102, Priority: 1}}}}
			p.subscriptions = map[int64][]relay.UserSubscription{45: {{ID: 505, UserID: 45, GroupID: 102, Status: "active"}}}
			p.keys = map[int64][]relay.APIKey{45: {{ID: 65, UserID: 45, GroupID: 102, Status: "active"}, {ID: 965, UserID: 45, GroupID: 901, Status: "active"}}}
			if tc.change == "none" {
				p.keys[45] = p.keys[45][1:]
			}
			if tc.change == "inactive" {
				p.keys[45][0].Status = "inactive"
			}
			if tc.change == "second" {
				p.keys[45] = append(p.keys[45], relay.APIKey{ID: 88, UserID: 45, GroupID: 102, Status: "active"})
			}
			if tc.change == "legacy" {
				f.client.Use(func(next ent.Mutator) ent.Mutator {
					return ent.MutateFunc(func(ctx context.Context, m ent.Mutation) (ent.Value, error) {
						if step, ok := m.(*ent.RelationshipOperationStepMutation); ok && m.Op() == ent.OpCreate {
							if kind, _ := step.RelationshipType(); kind == "managed_member" {
								step.SetReviewedResourceIds([]int64{})
							}
						}
						return next.Mutate(ctx, m)
					})
				})
			}
			keys := slices.Clone(p.keys[45])
			p.mutateWrites = true
			key := fmt.Sprint(u.ID)
			old := f.mapping.Update().SetSourceGroupID(11).SetGroupIds([]int64{102}).SetMemberAssignments(map[string]int64{key: 102}).SetMemberSources(map[string]int64{key: 0}).SetAccountManagementInitialized(true).SaveX(ctx)
			dest := f.client.RelayGroupMapping.Create().SetProviderID(old.ProviderID).SetDepartmentExternalID("child").SetDepartmentName("Child").SetPlatform("openai").SetTemplateGroupID(10).SetSourceGroupID(11).SetGroupIds([]int64{201}).SetAccountManagementInitialized(true).SaveX(ctx)
			// Compare the persisted baseline at PostgreSQL's timestamp precision.
			old = f.client.RelayGroupMapping.GetX(ctx, old.ID)
			dest = f.client.RelayGroupMapping.GetX(ctx, dest.ID)
			change := func() {
				switch tc.change {
				case "moved":
					p.keys[45][0].GroupID = 901
				case "duplicate":
					p.keys[45] = append([]relay.APIKey{{ID: 65, UserID: 45, GroupID: 901, Status: "active"}}, p.keys[45]...)
				case "gone":
					p.keys[45] = p.keys[45][1:]
				case "unknown":
					p.keyError = fmt.Errorf("synthetic read unavailable")
				case "owner":
					p.keys[45][0].UserID = 44
				case "disabled":
					p.keys[45][0].Status = "inactive"
				case "second":
					p.keys[45][2].GroupID = 901
				case "inactive":
					p.keys[45][0].GroupID = 901
				case "unrelated":
					p.keys[45][1].GroupID = 902
				case "new":
					p.keys[45] = append(p.keys[45], relay.APIKey{ID: 67, UserID: 45, GroupID: 102, Status: "active"})
				}
			}
			if tc.phase == "late" || tc.phase == "initial" {
				f.client.Use(func(next ent.Mutator) ent.Mutator {
					return ent.MutateFunc(func(ctx context.Context, m ent.Mutation) (ent.Value, error) {
						if attempt, ok := m.(*ent.RelationshipOperationAttemptMutation); ok && m.Op() == ent.OpCreate {
							number, _ := attempt.AttemptNumber()
							if number == 2 && tc.phase == "late" || number == 1 && tc.phase == "initial" {
								change()
							}
						}
						return next.Mutate(ctx, m)
					})
				})
			}
			svc := relayplanning.NewService(f.client, relayPlanningResolverFunc(func(context.Context, int) (relay.Provider, error) { return p, nil }), nil)
			h := NewRelayPlanningHandler(svc)
			router := gin.New()
			group := router.Group("/admin/relay-planning", func(c *gin.Context) { c.Set(auth.ContextKeyUser, &auth.UserContext{UserID: f.dana.ID, Role: "admin"}) }, auth.RequireAdmin())
			group.POST("/mappings/:id/replan", h.Replan)
			group.POST("/mappings/:id/replan/execute", h.ReplanExecute)
			group.POST("/operations/:operation_id/recovery/preview", h.PreviewRecovery)
			group.POST("/operations/:operation_id/recovery/confirm", h.ConfirmRecovery)
			post := func(path string, payload any, want int) map[string]any {
				t.Helper()
				raw, e := json.Marshal(payload)
				if e != nil {
					t.Fatal(e)
				}
				req := httptest.NewRequest(http.MethodPost, "/admin/relay-planning"+path, bytes.NewReader(raw))
				req.Header.Set("Content-Type", "application/json")
				rec := httptest.NewRecorder()
				router.ServeHTTP(rec, req)
				var body struct {
					Data    map[string]any
					Details map[string]any
					Message string
				}
				if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
					t.Fatal(err)
				}
				t.Logf("POST %s HTTP %d reason=%v attempts=%d DELETE=%d events=%v", path, rec.Code, body.Details["reason"], f.client.RelationshipOperationAttempt.Query().CountX(ctx), p.removals, p.events)
				if rec.Code != want || want == 422 && body.Details["reason"] != "key" {
					t.Errorf("want %d, got %d %s", want, rec.Code, body.Message)
				}
				return body.Data
			}
			reviewPath := fmt.Sprintf("/mappings/%d/replan", old.ID)
			req := map[string]any{"department_id": "child", "selected_user_ids": []int{}, "removed_user_ids": []int{u.ID}, "member_sources": map[string]int64{key: 0}, "assignments": []any{map[string]any{"index": 0, "target_group_id": 102, "user_ids": []int{}, "desired_accounts": []any{map[string]int{"account_id": 72, "priority": 1}}}}}
			preview := post(reviewPath, req, 200)
			req["expected_effects_fingerprint"] = preview["effects_fingerprint"]
			req["expected_relationship_fingerprint"] = preview["relationship_fingerprint"]
			req["operation_key"] = "remove-505"
			if tc.phase == "first" {
				change()
				post(reviewPath+"/execute", req, 409)
				if p.removals != 0 || len(p.events) != 0 || f.client.RelationshipOperation.Query().CountX(ctx) != 0 {
					t.Fatal("unexpected first dispatch")
				}
				return
			}
			post(reviewPath+"/execute", req, 200)
			op := f.client.RelationshipOperation.Query().OnlyX(ctx)
			check := func(attempts, deletes int) {
				t.Helper()
				lifecycle := f.client.RelationshipOperation.GetX(ctx, op.ID).Lifecycle
				owners := f.client.RelationshipOperationMapping.Query().AllX(ctx)
				if lifecycle != "interrupted" || len(owners) != 2 || !owners[0].Active || !owners[1].Active || p.removals != deletes || len(p.events) != 0 || len(p.subscriptions[45]) != 1 || f.client.RelationshipOperationAttempt.Query().CountX(ctx) != attempts {
					t.Fatalf("unsafe state lifecycle=%s DELETE=%d events=%v", lifecycle, p.removals, p.events)
				}
				for _, row := range []*ent.RelayGroupMapping{old, dest} {
					if !row.UpdatedAt.Equal(f.client.RelayGroupMapping.GetX(ctx, row.ID).UpdatedAt) {
						t.Fatal("changed baseline")
					}
				}
			}
			deletes, attempts := 1, 1
			if tc.phase == "initial" {
				deletes = 0
			}
			check(attempts, deletes)
			base := fmt.Sprintf("/operations/%d/recovery/", op.ID)
			direction := "resume"
			if tc.phase == "restore" {
				direction = "restore"
			}
			review := func(status int) map[string]any {
				return post(base+"preview", map[string]string{"direction": direction}, status)
			}
			confirm := func(plan map[string]any, status int) {
				post(base+"confirm", map[string]any{"direction": direction, "expected_baseline_revisions": plan["baseline_revisions"], "expected_relationship_fingerprint": plan["relationship_fingerprint"]}, status)
			}
			switch tc.phase {
			case "confirm", "late":
				plan := review(200)
				if tc.phase == "confirm" {
					change()
				} else {
					attempts++
				}
				confirm(plan, 422)
			case "preview":
				change()
				review(422)
			case "direct":
				change()
				_, err := svc.Recover(ctx, relayplanning.RecoveryRequest{OperationID: op.ID, InitiatedByUserID: 1, Direction: relayplanning.RecoveryResume})
				if err == nil {
					t.Error("direct resume not rejected")
				}
			case "ok":
				change()
			}
			check(attempts, deletes)
			if tc.phase != "ok" {
				p.keys[45] = keys
				p.keyError = nil
			}
			expected := slices.Clone(p.keys[45])
			confirm(review(200), 200)
			t.Logf("readback lifecycle=%s rows=%d retained=%d DELETE=%d writes=%v", f.client.RelationshipOperation.GetX(ctx, op.ID).Lifecycle, f.client.RelayGroupMapping.Query().CountX(ctx), len(expected), p.removals, p.events)
			if !slices.EqualFunc(p.keys[45], expected, func(a, b relay.APIKey) bool { return a.ID == b.ID && a.GroupID == b.GroupID }) || len(p.bound)+p.additions+p.accountUpdates != 0 || f.client.RelationshipOperationAttempt.Query().CountX(ctx) != attempts+1 {
				t.Fatal("unexpected mutation or attempt")
			}
			for _, owner := range f.client.RelationshipOperationMapping.Query().AllX(ctx) {
				if owner.Active {
					t.Fatal("ownership remained after success")
				}
			}
			if direction == "restore" {
				if p.removals != 1 || len(p.events) != 0 || len(p.subscriptions[45]) != 1 || f.client.RelationshipOperation.GetX(ctx, op.ID).Lifecycle != "restored" {
					t.Fatal("unexpected restore")
				}
				return
			}
			merged := f.client.RelayGroupMapping.Query().OnlyX(ctx)
			if merged.ID != dest.ID || merged.BaselineRevision != 2 || len(merged.MemberAssignments) != 0 || len(p.subscriptions[45]) != 0 || p.removals != deletes+1 || fmt.Sprint(p.events) != "[subscription-remove:45:102]" {
				t.Fatal("wrong promotion or repeated deletion")
			}
		})
	}
}
