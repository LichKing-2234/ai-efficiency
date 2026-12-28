package handler

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"reflect"
	"slices"
	"strings"
	"testing"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/relayplanning"
	"github.com/gin-gonic/gin"
)

// Faults happen after the last successful delete, not at Preview. A batch
// omission is distinguishable from an explicitly empty target-only removal.
func TestMergeRemovedMembership(t *testing.T) {
	for _, tc := range []struct {
		name, mode           string
		only, initial, empty bool
	}{
		{"resume return null", "null", false, false, false},
		{"resume return null hidden extra", "null-extra", false, false, false},
		{"resume return row absent", "gone", false, false, false},
		{"resume return field omitted", "omitted", false, false, false},
		{"resume return missing in batch", "empty", false, false, false},
		{"resume return absent both", "lost-return", false, false, false},
		{"resume return personal extra", "hide-extra", false, false, false},
		{"resume return visible extra", "extra", false, false, false},
		{"initial deletion id changed after review", "preflight-id", false, true, false},
		{"legacy missing subscription identity", "legacy-id", false, false, false},
		{"initial grant disappears before resume", "first-grant-lost", false, false, false},
		{"initial key regressed before resume", "first-key-back", false, false, false},
		{"resume unverified delete replacement", "during-delete", false, false, false},
		{"resume unknown subscription id", "unknown-id", false, false, false},
		{"resume different subscription before retry", "replacement-id", false, false, false},
		{"resume completed delete not replayed against replacement", "reappears", false, false, false},
		{"resume completed key not rebound again", "key-back", false, false, false},
		{"resume return moved key regresses", "key", false, false, false},
		{"resume return key disappears", "no-key", false, false, false},
		{"initial return personal extra", "hide-extra", false, true, false},
		{"initial return null", "null", false, true, false},
		{"initial return absent both", "lost-return", false, true, false},
		{"initial return visible extra", "extra", false, true, false},
		{"resume target only null", "null", true, false, false},
		{"resume target only gone", "gone", true, false, false},
		{"resume target only hidden extra", "hide-extra", true, false, false},
		{"resume target only complete empty", "", true, false, false},
		{"resume target only unrelated", "unrelated", true, false, false},
		{"resume return unrelated", "unrelated", false, false, false},
		{"resume return reused and lost", "reused-lost", false, false, false},
		{"resume target only key moved", "key", true, false, false},
		{"resume target only missing row leaving empty roster", "gone", true, false, true},
		{"restore with department withdrawn", "restore", false, false, false},
		{"review suspended return still visible", "residual-review", false, false, false},
		{"review suspended target-only still visible", "residual-review", true, false, false},
		{"review suspended personal only", "hide-residual-review", true, false, false},
		{"review suspended batch only", "batch-residual-review", true, false, false},
		{"resume inactive target still visible", "residual", false, false, false},
		{"initial inactive target still visible", "residual", false, true, false},
		{"resume inactive target personal only", "hide-residual", true, false, false},
		{"resume inactive target batch only", "batch-residual", true, false, false},
		{"initial return clean", "", false, true, false},
		{"initial remove last member", "", true, true, true},
		{"resume remove last member", "", true, false, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f := newRelayPlanningRenewalExecutionFixture(t)
			ctx := f.ctx
			p := &pendingMergeProvider{relayPlanningSearchProvider: f.provider, failRemove: !tc.initial}
			src, run := createRelayPlanningHandlerDirectory(t, ctx, f.client, "dept-renewal")
			targetDept := f.client.DirectoryDepartment.Create().SetSourceID(src.ID).SetLastSeenRunID(run.ID).SetExternalID("child").SetName("Child").SetPath("synthetic/child").SaveX(ctx)
			p.groups = append(p.groups, relay.Group{ID: 10, Platform: "openai", Status: "active", Name: "Template"}, relay.Group{ID: 11, Platform: "openai", Status: "active", Name: "Return"}, relay.Group{ID: 201, Platform: "openai", Status: "active", Name: "Destination"})
			p.accounts = []relay.Account{{ID: 71, Platform: "openai", GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 101, Priority: 1}}}, {ID: 72, Platform: "openai", GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 102, Priority: 1}}}}
			p.mutateWrites = true
			uid, id, returnID := int64(44), 4, int64(11)
			if tc.only {
				u := createRelayPlanningDirectoryUser(t, ctx, f.client, src, run, "dept-renewal", "erin", "erin@example.org", 45)
				uid, id, returnID = 45, u.ID, 0
				p.users[uid] = &relay.User{ID: uid, Username: u.Username, Email: u.Email, Status: "active"}
			}
			p.faultID = uid
			key := fmt.Sprint(id)
			oldMembers, kept := map[string]int64{key: 102}, map[string]int64{}
			var left, right []int
			p.subscriptions = map[int64][]relay.UserSubscription{}
			sub := func(user, group int64) relay.UserSubscription {
				return relay.UserSubscription{ID: 1000*user + group, UserID: user, GroupID: group, Status: "active"}
			}
			p.subscriptions[uid] = []relay.UserSubscription{sub(uid, 102)}
			if tc.mode == "reused-lost" {
				p.subscriptions[uid] = append(p.subscriptions[uid], sub(uid, 11))
			}
			if !tc.empty {
				oldMembers["1"] = 101
				oldMembers["2"] = 102
				kept["3"] = 201
				left = []int{1}
				right = []int{2}
				for u, g := range map[int64]int64{41: 101, 42: 102, 43: 201} {
					p.subscriptions[u] = []relay.UserSubscription{sub(u, g)}
				}
			}
			p.keys = map[int64][]relay.APIKey{uid: {{ID: 64, UserID: uid, GroupID: 102, Status: "active"}, {ID: 65, UserID: uid, GroupID: 901, Status: "active"}}}
			old := f.mapping.Update().SetAccountManagementInitialized(true).SetSourceGroupID(11).SetMemberAssignments(oldMembers).SetMemberSources(map[string]int64{key: returnID}).SetGroupIds([]int64{101, 102}).SaveX(ctx)
			dest := f.client.RelayGroupMapping.Create().SetProviderID(old.ProviderID).SetDepartmentExternalID("child").SetDepartmentName("Child").SetPlatform("openai").SetTemplateGroupID(10).SetSourceGroupID(11).SetGroupIds([]int64{201}).SetAccountManagementInitialized(true).SetMemberAssignments(kept).SaveX(ctx)
			// Compare the persisted baseline at PostgreSQL's timestamp precision.
			old = f.client.RelayGroupMapping.GetX(ctx, old.ID)
			dest = f.client.RelayGroupMapping.GetX(ctx, dest.ID)
			svc := relayplanning.NewService(f.client, relayPlanningResolverFunc(func(context.Context, int) (relay.Provider, error) { return p, nil }), nil)
			request := relayplanning.PreviewRequest{DepartmentID: "child", SelectedUserIDs: append(left, right...), MemberSources: map[string]int64{key: returnID}, RemovedUserIDs: []int{id}, Assignments: []relayplanning.Assignment{
				{Index: 0, TargetGroupID: 101, UserIDs: left, DesiredAccounts: []relayplanning.AccountIntent{{AccountID: 71, Priority: 1}}},
				{Index: 1, TargetGroupID: 102, UserIDs: right, DesiredAccounts: []relayplanning.AccountIntent{{AccountID: 72, Priority: 1}}}}}
			plan, err := svc.PreviewReplan(ctx, old.ID, relayplanning.ReplanPreviewRequest{DepartmentID: request.DepartmentID, SelectedUserIDs: request.SelectedUserIDs, RemovedUserIDs: request.RemovedUserIDs, MemberSources: request.MemberSources, Assignments: request.Assignments})
			if err != nil {
				t.Fatal(err)
			}
			var healthy []relay.UserSubscription
			var healthyKeys []relay.APIKey
			p.afterRemove = func() {
				healthy = slices.Clone(p.subscriptions[uid])
				healthyKeys = slices.Clone(p.keys[uid])
				p.mode = strings.TrimSuffix(tc.mode, "-review")
				switch p.mode {
				case "null-extra", "hide-extra", "extra":
					if tc.mode == "null-extra" {
						p.mode = "null"
					}
					p.subscriptions[uid] = append(p.subscriptions[uid], sub(uid, 201))
				case "lost-return", "reused-lost":
					p.subscriptions[uid] = nil
				case "during-delete":
					replacement := sub(uid, 102)
					replacement.ID = 809
					p.subscriptions[uid] = append(p.subscriptions[uid], replacement)
				case "reappears":
					p.mode = "null"
				case "key-back":
					p.keys[uid][0].GroupID = 102
				case "key":
					p.keys[uid][0].GroupID = 901
				case "no-key":
					p.keys[uid] = p.keys[uid][1:]
				case "residual", "hide-residual":
					item := sub(uid, 102)
					item.Status = "suspended"
					p.subscriptions[uid] = append(p.subscriptions[uid], item)
					if tc.mode == "hide-residual" {
						p.mode = "hide-extra"
					}
				case "unrelated":
					p.subscriptions[uid] = append(p.subscriptions[uid], sub(uid, 901))
				}
			}
			if tc.mode == "preflight-id" {
				p.subscriptions[uid][0].ID = 809
			}
			if tc.mode == "legacy-id" {
				// Simulate a stored pre-ID operation without touching a real DB.
				f.client.Use(func(next ent.Mutator) ent.Mutator {
					return ent.MutateFunc(func(ctx context.Context, m ent.Mutation) (ent.Value, error) {
						if m.Op() == ent.OpCreate {
							switch mutation := m.(type) {
							case *ent.RelationshipOperationMutation:
								snapshot, _ := mutation.TargetSnapshot()
								for _, summary := range snapshot["target_summaries"].([]any) {
									for _, sub := range summary.(map[string]any)["subscriptions"].([]any) {
										delete(sub.(map[string]any), "reviewed_subscription_id")
									}
								}
								mutation.SetTargetSnapshot(snapshot)
							case *ent.RelationshipOperationStepMutation:
								if kind, _ := mutation.RelationshipType(); kind == "subscription" {
									mutation.SetReviewedResourceIds([]int64{})
								}
							}
						}
						return next.Mutate(ctx, m)
					})
				})
			}
			_, err = svc.ExecuteReplan(ctx, old.ID, relayplanning.ExecuteRequest{PreviewRequest: request, OperationKey: "removed", InitiatedByUserID: 1, ExpectedRelationshipFingerprint: plan.RelationshipFingerprint, ExpectedEffectsFingerprint: plan.EffectsFingerprint})
			if tc.mode == "preflight-id" {
				if err == nil || len(p.events) != 0 || f.client.RelationshipOperation.Query().CountX(ctx) != 0 {
					t.Fatalf("unreviewed ID accepted: %v, %v", err, p.events)
				}
				return
			}
			op := f.client.RelationshipOperation.Query().OnlyX(ctx)
			state := func(label string) string {
				current := f.client.RelationshipOperation.GetX(ctx, op.ID)
				t.Logf("%s lifecycle=%s rows=%d attempts=%d adds=%d removes=%d writes=%v", label, current.Lifecycle, f.client.RelayGroupMapping.Query().CountX(ctx), f.client.RelationshipOperationAttempt.Query().CountX(ctx), p.additions, p.removals, p.events)
				return string(current.Lifecycle)
			}
			resume := func() error {
				reviewed, e := svc.PreviewRecovery(ctx, op.ID, relayplanning.RecoveryResume)
				if e != nil {
					return e
				}
				_, e = svc.ConfirmRecovery(ctx, relayplanning.RecoveryConfirmRequest{OperationID: op.ID, Direction: relayplanning.RecoveryResume, InitiatedByUserID: 1, ExpectedRelationshipFingerprint: reviewed.RelationshipFingerprint, ExpectedBaselineRevisions: reviewed.BaselineRevisions})
				return e
			}
			if !tc.initial {
				if state("initial") != "interrupted" || len(p.removed) != 0 {
					t.Fatalf("expected failed first delete: %v", err)
				}
				if tc.mode == "legacy-id" || tc.mode == "first-key-back" || tc.mode == "first-grant-lost" {
					if tc.mode == "first-key-back" {
						p.keys[uid][0].GroupID = 102
					}
					savedSubs := slices.Clone(p.subscriptions[uid])
					if tc.mode == "first-grant-lost" {
						p.subscriptions[uid] = p.subscriptions[uid][:1]
					}
					actions := slices.Clone(p.events)
					e := resume()
					if state("unverified") != "interrupted" || e == nil || !slices.Equal(p.events, actions) || p.removals != 1 || f.client.RelationshipOperationAttempt.Query().CountX(ctx) != 1 {
						t.Fatal("unverified legacy or repeated key action")
					}
					if tc.mode == "legacy-id" {
						return
					}
					p.keys[uid][0].GroupID = 11
					p.subscriptions[uid] = savedSubs
				}
				if tc.mode == "replacement-id" || tc.mode == "unknown-id" {
					original := p.subscriptions[uid][0].ID
					p.subscriptions[uid][0].ID = 809
					if tc.mode == "unknown-id" {
						p.subscriptions[uid][0].ID = 0
					}
					e := resume()
					if state("unverified") != "interrupted" || e == nil || p.removals != 1 || f.client.RelationshipOperationAttempt.Query().CountX(ctx) != 1 {
						t.Fatal("unverified subscription deletion")
					}
					p.subscriptions[uid][0].ID = original
				}
				if tc.mode == "restore" {
					f.client.DirectoryDepartment.DeleteOne(targetDept).ExecX(ctx)
					restore, e := svc.PreviewRecovery(ctx, op.ID, relayplanning.RecoveryRestore)
					if e != nil {
						t.Fatal(e)
					}
					_, e = svc.ConfirmRecovery(ctx, relayplanning.RecoveryConfirmRequest{OperationID: op.ID, Direction: relayplanning.RecoveryRestore, InitiatedByUserID: 1, ExpectedRelationshipFingerprint: restore.RelationshipFingerprint, ExpectedBaselineRevisions: restore.BaselineRevisions})
					if e != nil || state("restored") != "restored" || p.keys[uid][0].GroupID != 102 || len(p.subscriptions[uid]) != 1 || p.subscriptions[uid][0].GroupID != 102 || f.client.RelayGroupMapping.Query().CountX(ctx) != 2 {
						t.Fatalf("wrong restore: %v", e)
					}
					return
				}
				err = resume()
			}
			if len(p.removed) != 1 {
				t.Fatalf("delete not observed: %v", err)
			}
			if tc.mode != "" && tc.mode != "unrelated" && tc.mode != "first-key-back" && tc.mode != "first-grant-lost" && tc.mode != "replacement-id" && tc.mode != "unknown-id" {
				if state("fault") != "interrupted" {
					t.Fatalf("promoted with invalid final evidence: %v", err)
				}
				if !old.UpdatedAt.Equal(f.client.RelayGroupMapping.GetX(ctx, old.ID).UpdatedAt) || !dest.UpdatedAt.Equal(f.client.RelayGroupMapping.GetX(ctx, dest.ID).UpdatedAt) {
					t.Fatal("baseline modified")
				}
				for _, owner := range f.client.RelationshipOperationMapping.Query().AllX(ctx) {
					if !owner.Active {
						t.Fatal("owner released")
					}
				}
				if strings.HasSuffix(tc.mode, "-review") {
					calls := p.removals
					attempts := f.client.RelationshipOperationAttempt.Query().CountX(ctx)
					handler := NewRelayPlanningHandler(svc)
					router := gin.New()
					group := router.Group("/admin/relay-planning/operations", func(c *gin.Context) {
						c.Set(auth.ContextKeyUser, &auth.UserContext{UserID: 1, Role: "admin"})
					}, auth.RequireAdmin())
					group.POST("/:operation_id/recovery/preview", handler.PreviewRecovery)
					group.POST("/:operation_id/recovery/confirm", handler.ConfirmRecovery)
					for _, path := range []string{"preview", "confirm"} {
						req := httptest.NewRequest(http.MethodPost, fmt.Sprintf("/admin/relay-planning/operations/%d/recovery/%s", op.ID, path), strings.NewReader(`{"direction":"resume","expected_relationship_fingerprint":"old","expected_baseline_revisions":{"1":1,"2":1}}`))
						req.Header.Set("Content-Type", "application/json")
						rec := httptest.NewRecorder()
						router.ServeHTTP(rec, req)
						var body struct{ Details map[string]any }
						if e := json.Unmarshal(rec.Body.Bytes(), &body); e != nil {
							t.Fatal(e)
						}
						t.Logf("%s HTTP %d reason=%v attempts=%d removes=%d", path, rec.Code, body.Details["reason"], f.client.RelationshipOperationAttempt.Query().CountX(ctx), p.removals)
						if rec.Code != 422 || body.Details["reason"] != "residual_subscription" || body.Details["group_id"] != float64(102) || body.Details["member_id"] != float64(id) {
							t.Errorf("wrong blocker on %s: %v", path, body.Details)
						}
					}
					_, resumeErr := svc.Recover(ctx, relayplanning.RecoveryRequest{OperationID: op.ID, Direction: relayplanning.RecoveryResume, InitiatedByUserID: 1})
					if resumeErr == nil || state("blocked") != "interrupted" || p.removals != calls || f.client.RelationshipOperationAttempt.Query().CountX(ctx) != attempts {
						t.Fatal("invalid new attempt or delete")
					}
				}
				writes := slices.Clone(p.events)
				p.mode = ""
				// The original delete has now been verified by the personal
				// read. The operation was interrupted by the later batch check.
				if tc.mode == "reappears" {
					replacement := sub(uid, 102)
					replacement.ID = 809
					p.subscriptions[uid] = append(p.subscriptions[uid], replacement)
				}
				if tc.mode == "reappears" || tc.mode == "key-back" || tc.mode == "during-delete" {
					attempts := f.client.RelationshipOperationAttempt.Query().CountX(ctx)
					err := resume()
					state("still-changed")
					if err == nil || attempts != f.client.RelationshipOperationAttempt.Query().CountX(ctx) || !reflect.DeepEqual(p.events, writes) {
						t.Fatal("verified action replayed")
					}
				}
				p.subscriptions[uid] = healthy
				p.keys[uid] = healthyKeys
				err = resume()
				if !reflect.DeepEqual(p.events, writes) {
					t.Fatalf("repeated writes %v", p.events)
				}
			}
			if state("complete") != "applied" || err != nil {
				t.Fatalf("recovery failed: %v", err)
			}
			result := f.client.RelayGroupMapping.Query().OnlyX(ctx)
			if !tc.empty {
				kept["1"] = 101
				kept["2"] = 102
			}
			if result.ID != dest.ID || result.BaselineRevision != 2 || !reflect.DeepEqual(result.MemberAssignments, kept) {
				t.Fatalf("wrong destination %v", result.MemberAssignments)
			}
			if tc.only {
				if fmt.Sprint(p.events) != "[subscription-remove:45:102]" || p.keys[uid][0].GroupID != 102 {
					t.Fatal("changed target-only scope")
				}
			} else if tc.mode == "reused-lost" {
				if fmt.Sprint(p.events) != "[api-key:64:11 subscription-remove:44:102]" {
					t.Fatal("recreated preexisting return")
				}
			} else if fmt.Sprint(p.events) != "[subscription-add:44:11 api-key:64:11 subscription-remove:44:102]" || p.keys[uid][0].GroupID != 11 {
				t.Fatal("wrong return effects")
			}
			if p.keys[uid][1].GroupID != 901 || p.accountUpdates != 0 {
				t.Fatal("unrelated writes")
			}
		})
	}
}
