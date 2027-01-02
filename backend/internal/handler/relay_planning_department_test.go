package handler

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"reflect"
	"strings"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/relayplanning"
	"github.com/gin-gonic/gin"
)

type departmentWriteProbe struct {
	*relayPlanningSearchProvider
	afterAdd func()
}

func (p *departmentWriteProbe) AssignSubscriptionForUser(ctx context.Context, userID, groupID int64, days int) error {
	if err := p.relayPlanningSearchProvider.AssignSubscriptionForUser(ctx, userID, groupID, days); err != nil {
		return err
	}
	p.afterAdd()
	return nil
}

// Same label, different external IDs. The directory changes only after
// the final review, while the user can still click Confirm in the list.
func TestReplanDepartmentConfirmation(t *testing.T) {
	for _, tc := range []struct {
		name   string
		add    bool
		change string
		status int
	}{
		{"destination removed", false, "replace", 409},
		{"destination removed with join", true, "replace", 409},
		{"no current snapshot", false, "absent", 409},
		{"no current snapshot with join", true, "absent", 409},
		{"destination renamed", false, "rename", 200},
		{"destination renamed with join", true, "rename", 200},
		{"administrator demoted after review", true, "admin-revoked", 403},
		{"administrator demoted before a department-only save", false, "admin-revoked", 403},
		{"correct unavailable source", false, "source", 200},
		{"cross-department join", true, "none", 200},
		{"preexistingMissing", false, "missing", 409},
		{"preexisting extra", false, "extra", 409},
		{"shared aligned member", false, "shared", 409},
		{"shared with join", true, "shared", 409},
		{"source operation", false, "busy", 409},
		{"destination operation", false, "busy-target", 409},
		{"destination operation then retry", true, "busy-target", 409},
		{"merge", false, "merge", 200},
		{"merge and add", true, "merge", 200},
		{"merge and relocate a reviewed source member", false, "relocate", 200},
		{"merge interrupted after subscription", true, "recover", 422},
		{"merge drift before promotion", true, "during-write", 422},
		{"merge group inactive before promotion", true, "inactive-write", 422},
		{"merge drift before resume preview", true, "before-resume", 422},
		{"merge drift after resume preview", true, "after-resume", 422},
		{"merge inactive after resume preview", true, "inactive-resume", 422},
		{"merge unknown after resume preview", true, "unknown-resume", 422},
		{"merge drift during recovery before promotion", true, "during-resume", 422},
		{"merge source missing at promotion", true, "keep-source-write", 422},
		{"merge source inactive at promotion", true, "keep-inactive-write", 422},
		{"merge source missing before resume", true, "keep-before", 422},
		{"merge source missing after resume preview", true, "keep-after", 422},
		{"merge source inactive after resume preview", true, "keep-inactive", 422},
		{"merge source drift while resuming", true, "keep-during", 422},
		{"merge extra source relation", true, "keep-extra", 422},
		{"merge unrelated change", true, "keep-unrelated", 200},
		{"merge original destination member extra source group during write", true, "keep-cross-write", 422},
		{"merge original destination member extra source group at resume", true, "keep-cross", 422},
		{"merge source user row missing", true, "keep-lost-row", 422},
		{"merge source user misplaced", true, "keep-misplaced", 422},
		{"merge reviewed new user extra destination group", true, "keep-extra-join", 422},
		{"merge retained source member extra destination group", true, "keep-reverse", 422},
		{"destination appears", false, "appears", 409},
		{"destination appears with join", true, "appears", 409},
		{"destination disappears", false, "gone", 409},
		{"destination revision changes", true, "revision", 409},
		{"destination membership changes", false, "members", 409},
		{"destination groups change", true, "scope", 409},
		{"destination subscription disappears", true, "dest-drift", 409},
		{"destination subscription unverified", false, "dest-unknown", 409},
		{"preexistingMissing with join", true, "missing", 409},
		{"source operation with join", true, "busy", 409},
		{"source revision changes", true, "source-revision", 409},
		{"unrelated operation", true, "unrelated", 200},
		{"different reviewed destination", false, "redirect", 409},
		{"unknown after review", false, "unknown", 409},
		{"absent target group", false, "missing-group", 409},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f := newRelayPlanningRenewalExecutionFixture(t)
			ctx, p := f.ctx, f.provider
			source, run := createRelayPlanningHandlerDirectory(t, ctx, f.client, "dept-renewal")
			target := f.client.DirectoryDepartment.Create().SetExternalID("child").SetName("Department Renewal").SetPath("synthetic/child").SetSourceID(source.ID).SetLastSeenRunID(run.ID).SaveX(ctx)
			old := f.client.DirectoryDepartment.Query().AllX(ctx)
			createRelayPlanningDirectoryUser(t, ctx, f.client, source, run, "dept-renewal", "erin", "erin@example.com", 45)
			sixth := createRelayPlanningDirectoryUser(t, ctx, f.client, source, run, "dept-renewal", "frank", "frank@example.org", 46)
			p.users[45] = &relay.User{ID: 45, Username: "erin", Email: "erin@example.com", Status: "active"}
			p.users[46] = &relay.User{ID: 46, Username: sixth.Username, Email: sixth.Email, Status: "active"}
			p.mutateWrites = true
			p.groups = append(p.groups, relay.Group{ID: 10, Name: "Template", Platform: "openai", Status: "active"}, relay.Group{ID: 20, Name: "Source", Platform: "openai", Status: "active"})
			p.accounts = []relay.Account{{ID: 71, Platform: "openai", GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 901, Priority: 1}, {GroupID: 101, Priority: 2}}}, {ID: 72, Platform: "openai", GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 102, Priority: 1}}}}
			p.keys = map[int64][]relay.APIKey{46: {{ID: 346, UserID: 46, GroupID: 20, Status: "active"}}}
			assigned := map[string]int64{}
			left, right := []int{1, 3, 4}, []int{2, 5}
			for i, g := range []int64{101, 102, 101, 101, 102, 20} {
				uid := int64(41 + i)
				p.subscriptions[uid] = []relay.UserSubscription{{ID: 100 + uid, UserID: uid, GroupID: g, Status: "active", ExpiresAt: time.Now().Add(time.Hour)}}
				if g != 20 {
					assigned[fmt.Sprint(i+1)] = g
				}
			}
			row := f.mapping.Update().SetGroupIds([]int64{101, 102}).SetSourceGroupID(20).SetAccountManagementInitialized(true).SetMemberAssignments(assigned).SaveX(ctx)
			if tc.change == "relocate" {
				left = []int{3, 4}
				right = []int{2, 5, 1}
			}
			if tc.add {
				right = append(right, sixth.ID)
			}
			if tc.change == "source" {
				for _, dept := range old {
					if dept.ExternalID == row.DepartmentExternalID {
						f.client.DirectoryDepartment.DeleteOne(dept).ExecX(ctx)
					}
				}
			}
			var provider relay.Provider = p
			testSource := strings.HasPrefix(tc.change, "keep-")
			user41 := p.users[41]
			original41 := append([]relay.UserSubscription(nil), p.subscriptions[41]...)
			if testSource || strings.HasSuffix(tc.change, "-write") {
				provider = &departmentWriteProbe{p, func() {
					switch tc.change {
					case "during-write":
						delete(p.subscriptions, 47)
					case "inactive-write":
						p.inactiveGroupIDs = map[int64]bool{999: true}
					case "keep-source-write":
						delete(p.subscriptions, 41)
					case "keep-inactive-write":
						p.inactiveGroupIDs = map[int64]bool{102: true}
					case "keep-cross-write":
						p.subscriptions[47] = append(p.subscriptions[47], relay.UserSubscription{ID: 247, UserID: 47, GroupID: 101, Status: "active"})
					case "keep-unrelated":
						p.subscriptions[41] = append(p.subscriptions[41], relay.UserSubscription{ID: 941, UserID: 41, GroupID: 901, Status: "active"})
					default:
						// The selected department disappears just after the only permitted write.
						target.Update().SetExternalID("temporarily-gone").SaveX(ctx)
					}
				}}
			}
			svc := relayplanning.NewService(f.client, relayPlanningResolverFunc(func(context.Context, int) (relay.Provider, error) { return provider, nil }), nil)
			handler := NewRelayPlanningHandler(svc)
			router := gin.New()
			group := router.Group("/admin/relay-planning/mappings", func(c *gin.Context) { c.Set(auth.ContextKeyUser, &auth.UserContext{UserID: f.dana.ID, Role: "admin"}) }, auth.RequireAdmin())
			group.POST("/:id/replan", handler.Replan)
			group.POST("/:id/replan/execute", handler.ReplanExecute)
			payload := map[string]any{"department_id": "child", "selected_user_ids": append(left, right...), "member_sources": map[string]int64{"6": 0}, "assignments": []any{
				map[string]any{"index": 0, "user_ids": left, "target_group_id": 101, "desired_accounts": []any{map[string]int{"account_id": 71, "priority": 1}}},
				map[string]any{"index": 1, "user_ids": right, "target_group_id": 102, "desired_accounts": []any{map[string]int{"account_id": 72, "priority": 1}}}}}
			post := func(suffix string, want int) map[string]any {
				t.Helper()
				raw, err := json.Marshal(payload)
				if err != nil {
					t.Fatal(err)
				}
				req := httptest.NewRequest(http.MethodPost, fmt.Sprintf("/admin/relay-planning/mappings/%d/replan%s", row.ID, suffix), bytes.NewReader(raw))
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
				t.Logf("POST replan%s HTTP %d code=%v writes=%v", suffix, rec.Code, body.Details["error_code"], p.events)
				if rec.Code != want || want == 409 && body.Details["error_code"] != "stale_relay_plan" && body.Details["error_code"] != "relationship_operation_active" {
					t.Errorf("HTTP %d want %d, error=%v %s events=%v", rec.Code, want, body.Details["error_code"], body.Message, p.events)
				}
				return body.Data
			}
			switch tc.change {
			case "missing":
				delete(p.subscriptions, 42)
			case "extra":
				p.subscriptions[42] = append(p.subscriptions[42], relay.UserSubscription{ID: 202, UserID: 42, GroupID: 101, Status: "active"})
			case "shared":
				f.client.RelayGroupMapping.Create().SetProviderID(row.ProviderID).SetDepartmentExternalID("peer").SetDepartmentName("Peer").SetPlatform("openai").SetTemplateGroupID(10).SetGroupIds([]int64{999}).SetMemberAssignments(map[string]int64{"1": 999}).SaveX(ctx)
				p.subscriptions[41] = append(p.subscriptions[41], relay.UserSubscription{ID: 201, UserID: 41, GroupID: 999, Status: "active"})
			case "missing-group":
				p.inactiveGroupIDs = map[int64]bool{102: true}
			}
			ownerID := row.ID
			var destination *ent.RelayGroupMapping
			createDestination := func(dept string) *ent.RelayGroupMapping {
				return f.client.RelayGroupMapping.Create().SetProviderID(row.ProviderID).SetDepartmentExternalID(dept).SetDepartmentName("Department Renewal").SetPlatform("openai").SetTemplateGroupID(10).SetSourceGroupID(20).SetGroupIds([]int64{999}).SetAccountManagementInitialized(true).SetMemberAssignments(map[string]int64{"7": 999}).SaveX(ctx)
			}
			fixture := tc.change
			if testSource {
				fixture = "merge"
			}
			switch fixture {
			case "merge", "relocate", "recover", "during-write", "inactive-write", "before-resume", "after-resume", "inactive-resume", "unknown-resume", "during-resume", "scope", "dest-drift", "dest-unknown", "appears", "gone", "revision", "members", "busy-target", "unrelated":
				createRelayPlanningDirectoryUser(t, ctx, f.client, source, run, "child", "grace", "grace@example.com", 47)
				p.users[47] = &relay.User{ID: 47, Username: "grace", Email: "grace@example.com", Status: "active"}
				p.subscriptions[47] = []relay.UserSubscription{{ID: 147, UserID: 47, GroupID: 999, Status: "active", ExpiresAt: time.Now().Add(time.Hour)}}
				if tc.change == "unrelated" {
					ownerID = createDestination("sibling").ID
				} else if tc.change != "appears" {
					destination = createDestination("child")
					ownerID = destination.ID
				}
			}
			preview := post("", 200)
			if destination != nil {
				review, _ := preview["department_change"].(map[string]any)
				members, _ := review["destination_assignments"].(map[string]any)
				if fmt.Sprint(review["destination_id"]) != fmt.Sprint(destination.ID) || fmt.Sprint(review["destination_group_ids"]) != "[999]" || fmt.Sprint(members["7"]) != "999" {
					t.Errorf("missing merge preview: %v", review)
				}
			}
			payload["expected_relationship_fingerprint"] = preview["relationship_fingerprint"]
			payload["expected_effects_fingerprint"] = preview["effects_fingerprint"]
			payload["operation_key"] = "review-child"
			switch tc.change {
			case "admin-revoked":
				f.client.User.UpdateOneID(f.dana.ID).SetRole("user").SaveX(ctx)
			case "unknown":
				p.relationshipError = fmt.Errorf("unavailable")
			case "redirect":
				target.Update().SetExternalID("third").SaveX(ctx)
				payload["department_id"] = "third"
			case "appears":
				createDestination("child")
			case "gone":
				destination.Update().SetDepartmentExternalID("elsewhere").SaveX(ctx)
			case "scope":
				destination.Update().SetGroupIds([]int64{999, 101}).SaveX(ctx)
			case "dest-drift":
				delete(p.subscriptions, 47)
			case "dest-unknown":
				p.relationshipError = fmt.Errorf("subscriptions unavailable")
			case "source-revision":
				row.Update().AddBaselineRevision(1).SaveX(ctx)
			case "revision":
				destination.Update().AddBaselineRevision(1).SaveX(ctx)
			case "members":
				destination.Update().SetMemberAssignments(map[string]int64{}).SaveX(ctx)
			case "recover", "before-resume", "after-resume", "inactive-resume", "unknown-resume", "during-resume":
				fail := true
				f.client.Use(func(next ent.Mutator) ent.Mutator {
					return ent.MutateFunc(func(ctx context.Context, m ent.Mutation) (ent.Value, error) {
						if op, ok := m.(*ent.RelationshipOperationMutation); ok && fail {
							if state, changed := op.Lifecycle(); changed && state == "applied" {
								fail = false
								return nil, fmt.Errorf("synthetic terminal failure")
							}
						}
						return next.Mutate(ctx, m)
					})
				})
			case "busy", "busy-target", "unrelated":
				operation := f.client.RelationshipOperation.Create().SetOperationKey("test-busy").SetProviderID(row.ProviderID).SetPlatform("openai").SetLifecycle("applying").SetBaselineSnapshot(map[string]any{}).SetTargetSnapshot(map[string]any{}).SetBaselineFingerprint("before").SetTargetFingerprint("after").SetSupportedDirections([]string{"resume"}).SetInitiatedByUserID(f.dana.ID).SaveX(ctx)
				f.client.RelationshipOperationMapping.Create().SetOperationID(operation.ID).SetMappingID(ownerID).SetRole("primary").SetBaselineRevision(1).SetBaselineSnapshot(map[string]any{}).SaveX(ctx)
			case "replace":
				target.Update().SetExternalID("child-v2").SaveX(ctx)
			case "absent":
				source.Update().ClearLastSuccessfulRunID().SaveX(ctx)
			case "rename":
				target.Update().SetName("Team Five").SaveX(ctx)
			}
			snapshot := func() []byte {
				raw, err := json.Marshal(f.client.RelayGroupMapping.Query().Order(ent.Asc("id")).AllX(ctx))
				if err != nil {
					t.Fatal(err)
				}
				return raw
			}
			before := snapshot()
			ops := f.client.RelationshipOperation.Query().CountX(ctx)
			steps := f.client.RelationshipOperationStep.Query().CountX(ctx)
			owners := f.client.RelationshipOperationMapping.Query().CountX(ctx)
			attempts := f.client.RelationshipOperationAttempt.Query().CountX(ctx)
			post("/execute", tc.status)
			if tc.status == 409 || tc.status == 403 {
				if !bytes.Equal(before, snapshot()) || len(p.events) != 0 || f.client.RelationshipOperation.Query().CountX(ctx) != ops || f.client.RelationshipOperationStep.Query().CountX(ctx) != steps || f.client.RelationshipOperationMapping.Query().CountX(ctx) != owners || f.client.RelationshipOperationAttempt.Query().CountX(ctx) != attempts {
					t.Fatalf("unsafe write: rows=%s events=%v", snapshot(), p.events)
				}
				switch tc.change {
				case "replace":
					payload["department_id"] = "child-v2"
				case "busy-target":
					f.client.RelationshipOperationMapping.Update().SetActive(false).SaveX(ctx)
				default:
					return
				}
				fresh := post("", 200)
				payload["expected_relationship_fingerprint"] = fresh["relationship_fingerprint"]
				payload["expected_effects_fingerprint"] = fresh["effects_fingerprint"]
				payload["operation_key"] = "review-replacement"
				post("/execute", 200)
			}
			if tc.status == 422 {
				op := f.client.RelationshipOperation.Query().OnlyX(ctx)
				if op.Lifecycle != "interrupted" || !bytes.Equal(before, snapshot()) || f.client.RelationshipOperationMapping.Query().CountX(ctx) != 2 || len(p.events) != 1 {
					t.Fatalf("invalid interruption: %s, %v", op.Lifecycle, p.events)
				}
				if testSource {
					target.Update().SetExternalID("child").SaveX(ctx)
				}
				wantAttempts := 1
				assertInterrupted := func() {
					t.Helper()
					current := f.client.RelationshipOperation.GetX(ctx, op.ID)
					t.Logf("operation=%s actions=%v rows=%d", current.Lifecycle, p.events, f.client.RelayGroupMapping.Query().CountX(ctx))
					if current.Lifecycle != "interrupted" || len(p.events) != 1 || !bytes.Equal(before, snapshot()) || f.client.RelationshipOperationAttempt.Query().CountX(ctx) != wantAttempts {
						t.Fatal("unexpected promotion or retry")
					}
					for _, owner := range f.client.RelationshipOperationMapping.Query().AllX(ctx) {
						if !owner.Active {
							t.Fatal("released owner")
						}
					}
				}
				restore := func() {
					p.inactiveGroupIDs = nil
					p.users[41] = user41
					p.subscriptions[46] = p.subscriptions[46][:2]
					p.subscriptions[41] = original41
					p.relationshipError = nil
					p.subscriptions[47] = []relay.UserSubscription{{ID: 147, UserID: 47, GroupID: 999, Status: "active", ExpiresAt: time.Now().Add(time.Hour)}}
				}
				if tc.change == "keep-before" {
					delete(p.subscriptions, 41)
				}
				if tc.change == "before-resume" {
					delete(p.subscriptions, 47)
				}
				if strings.HasSuffix(tc.change, "-write") || tc.change == "before-resume" || tc.change == "keep-before" {
					if _, err := svc.PreviewRecovery(ctx, op.ID, relayplanning.RecoveryResume); err == nil {
						t.Error("preview ignored missing retained destination")
					}
					assertInterrupted()
					restore()
				}
				retry, e := svc.PreviewRecovery(ctx, op.ID, relayplanning.RecoveryResume)
				if e != nil {
					t.Fatal(e)
				}
				confirm := func() error {
					result, err := svc.ConfirmRecovery(ctx, relayplanning.RecoveryConfirmRequest{OperationID: op.ID, Direction: relayplanning.RecoveryResume, ExpectedBaselineRevisions: retry.BaselineRevisions, ExpectedRelationshipFingerprint: retry.RelationshipFingerprint, InitiatedByUserID: f.dana.ID})
					if err == nil && (result.MergedMappingID != destination.ID || result.MergedSourceID != row.ID) {
						t.Fatal("wrong recovery destination")
					}
					return err
				}
				switch tc.change {
				case "keep-after":
					delete(p.subscriptions, 41)
				case "keep-inactive":
					p.inactiveGroupIDs = map[int64]bool{102: true}
				case "keep-cross":
					p.subscriptions[47] = append(p.subscriptions[47], relay.UserSubscription{ID: 247, UserID: 47, GroupID: 101, Status: "active"})
				case "keep-lost-row":
					delete(p.users, 41)
				case "keep-misplaced":
					p.subscriptions[41] = []relay.UserSubscription{{ID: 241, UserID: 41, GroupID: 102, Status: "active"}}
				case "keep-extra-join":
					p.subscriptions[46] = append(p.subscriptions[46], relay.UserSubscription{ID: 246, UserID: 46, GroupID: 999, Status: "active"})
				case "keep-reverse":
					p.subscriptions[41] = append(p.subscriptions[41], relay.UserSubscription{ID: 241, UserID: 41, GroupID: 999, Status: "active"})
				case "keep-extra":
					p.subscriptions[41] = append(p.subscriptions[41], relay.UserSubscription{ID: 241, UserID: 41, GroupID: 102, Status: "active"})
				case "during-resume", "keep-during":
					wantAttempts++
					f.client.Use(func(next ent.Mutator) ent.Mutator {
						return ent.MutateFunc(func(ctx context.Context, m ent.Mutation) (ent.Value, error) {
							if retry, ok := m.(*ent.RelationshipOperationAttemptMutation); ok {
								if number, exists := retry.AttemptNumber(); exists && number == 2 {
									if testSource {
										delete(p.subscriptions, 41)
									} else {
										delete(p.subscriptions, 47)
									}
								}
							}
							return next.Mutate(ctx, m)
						})
					})
				case "after-resume":
					delete(p.subscriptions, 47)
				case "inactive-resume":
					p.inactiveGroupIDs = map[int64]bool{999: true}
				case "unknown-resume":
					p.relationshipError = fmt.Errorf("unavailable")
				default:
					target.Update().SetExternalID("withdrawn").SaveX(ctx)
				}
				if err := confirm(); err == nil {
					t.Error("resumed into changed destination")
				} else {
					t.Logf("guard=%v", err)
				}
				assertInterrupted()
				restore()
				target.Update().SetExternalID("child").SaveX(ctx)
				retry, e = svc.PreviewRecovery(ctx, op.ID, relayplanning.RecoveryResume)
				if e != nil {
					t.Fatal(e)
				}
				if e = confirm(); e != nil {
					t.Fatal(e)
				}
			}
			resultID := row.ID
			if destination != nil {
				resultID = destination.ID
				assigned["7"] = 999
				if f.client.RelayGroupMapping.Query().CountX(ctx) != 1 {
					t.Fatal("source not merged")
				}
				if tc.add {
					op := f.client.RelationshipOperation.Query().Order(ent.Desc("id")).FirstX(ctx)
					if op.Lifecycle != "applied" || f.client.RelationshipOperationStep.Query().CountX(ctx) == 0 {
						t.Fatal("missing operation evidence")
					}
					for _, owner := range f.client.RelationshipOperationMapping.Query().AllX(ctx) {
						if owner.Active || owner.MappingID != resultID {
							t.Fatal("incorrect ownership")
						}
					}
				}
			}
			saved := f.client.RelayGroupMapping.GetX(ctx, resultID)
			if destination != nil && (saved.BaselineRevision != 2 || fmt.Sprint(saved.GroupIds) != "[999 101 102]") {
				t.Fatalf("wrong merge revision %d groups %v", saved.BaselineRevision, saved.GroupIds)
			}
			if tc.add {
				assigned["6"] = 102
			}
			if tc.change == "relocate" {
				assigned["1"] = 102
			}
			t.Logf("saved #%d rev=%d dept=%s groups=%v assignments=%v events=%v", saved.ID, saved.BaselineRevision, saved.DepartmentExternalID, saved.GroupIds, saved.MemberAssignments, p.events)
			if saved.DepartmentExternalID != payload["department_id"] || !reflect.DeepEqual(saved.MemberAssignments, assigned) || p.keys[46][0].GroupID != 20 || p.subscriptions[46][0].GroupID != 20 {
				t.Fatal("wrong target or roster")
			}
			if tc.change == "relocate" {
				if fmt.Sprint(p.assigned) != "[41:102:365]" || fmt.Sprint(p.removed) != "[41:101]" || len(p.events) != 2 || len(p.subscriptions[41]) != 1 || p.subscriptions[41][0].GroupID != 102 {
					t.Fatalf("wrong move: %v", p.events)
				}
				return
			}
			if tc.add && len(p.subscriptions[46]) != 2 {
				t.Fatalf("unexpected membership %v", p.subscriptions[46])
			}
			if tc.add && fmt.Sprint(p.assigned) != "[46:102:365]" || !tc.add && len(p.events) != 0 || len(p.bound)+len(p.removed)+p.accountUpdates != 0 {
				t.Fatalf("unexpected writes %v", p.events)
			}
		})
	}
}
