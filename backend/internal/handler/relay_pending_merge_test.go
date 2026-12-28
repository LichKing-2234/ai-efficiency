package handler

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"slices"
	"testing"

	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/relayplanning"
	"go.uber.org/zap"
)

// Batch responses go through the actual adapter. Detail and mutation calls
// use the same recording provider, with explicit faults at the write boundary.
type pendingMergeProvider struct {
	*relayPlanningSearchProvider
	mode, afterKey      string
	failAdd, failRemove bool
	additions, removals int
	afterRemove         func()
	faultID             int64
}

func (p *pendingMergeProvider) ListUserRelationships(ctx context.Context) ([]relay.UserRelationship, error) {
	users := []any{}
	for _, id := range []int64{41, 42, 43, 44, 45} {
		u := p.users[id]
		if u == nil {
			continue
		}
		row := map[string]any{"id": id, "username": u.Username, "email": u.Email, "status": "active"}
		subs := []any{}
		for _, sub := range p.subscriptions[id] {
			subs = append(subs, map[string]any{"user_id": id, "id": sub.ID, "group_id": sub.GroupID, "status": sub.Status})
		}
		row["subscriptions"] = subs
		if id == p.faultID || p.faultID == 0 && id == 44 {
			switch p.mode {
			case "gone":
				continue
			case "omitted":
				delete(row, "subscriptions")
			case "null":
				row["subscriptions"] = nil
			case "batch-residual":
				row["subscriptions"] = append(subs, map[string]any{"id": 44102, "user_id": id, "group_id": 102, "status": "suspended"})
			case "hide-extra":
				row["subscriptions"] = subs[:len(subs)-1]
			case "empty":
				row["subscriptions"] = []any{}
			}
		}
		users = append(users, row)
	}
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "GET" || r.URL.Path != "/api/v1/admin/users" {
			http.NotFound(w, r)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": map[string]any{"items": users, "pages": 1, "total": len(users)}})
	}))
	defer server.Close()
	provider := relay.NewSub2apiProvider(server.Client(), server.URL+"/v1", "test-key", "test-model", zap.NewNop())
	return provider.(relay.UserRelationshipSnapshotReader).ListUserRelationships(ctx)
}

func (p *pendingMergeProvider) AssignSubscriptionForUser(ctx context.Context, uid, gid int64, days int) error {
	p.additions++
	if p.failAdd {
		p.failAdd = false
		return fmt.Errorf("synthetic add failure")
	}
	if err := p.relayPlanningSearchProvider.AssignSubscriptionForUser(ctx, uid, gid, days); err != nil {
		return err
	}
	if p.afterKey == "before-key" {
		p.mode = "null"
		p.afterKey = ""
	}
	return nil
}

func (p *pendingMergeProvider) BindAPIKeyToGroup(ctx context.Context, key, gid int64) error {
	if err := p.relayPlanningSearchProvider.BindAPIKeyToGroup(ctx, key, gid); err != nil {
		return err
	}
	p.mode = p.afterKey
	if p.mode == "additional" {
		p.subscriptions[44] = append(p.subscriptions[44], relay.UserSubscription{ID: 444, UserID: 44, GroupID: 999, Status: "active"})
	}
	return nil
}

func (p *pendingMergeProvider) RemoveSubscriptionForUser(ctx context.Context, uid, gid int64) error {
	p.removals++
	if p.failRemove {
		p.failRemove = false
		return fmt.Errorf("synthetic remove failure")
	}
	if err := p.relayPlanningSearchProvider.RemoveSubscriptionForUser(ctx, uid, gid); err != nil {
		return err
	}
	if p.afterRemove != nil {
		p.afterRemove()
		p.afterRemove = nil
	}
	return nil
}

func TestPendingMergeSubscriptionFacts(t *testing.T) {
	for _, tc := range []struct {
		name, mode                  string
		join, early, extra, initial bool
	}{
		{"move row absent", "gone", false, false, true, false},
		{"move omitted", "omitted", false, false, false, false},
		{"move null", "null", false, false, true, false},
		{"move missing both sides", "no-active", false, true, false, false},
		{"move unavailable alone", "null", false, false, false, false},
		{"move absent before preview", "gone", false, true, false, false},
		{"move visible extra", "", false, false, true, false},
		{"move contradictory empty", "empty", false, false, true, false},
		{"only join row absent", "gone", true, false, false, false},
		{"only join omitted", "omitted", true, false, false, false},
		{"only join null", "null", true, false, false, false},
		{"only join unavailable before preview", "null", true, true, false, false},
		{"only join conflicting batch", "empty", true, false, true, false},
		{"move row gone after key", "gone", false, false, false, true},
		{"move null after key", "null", false, false, false, true},
		{"move extra after key", "additional", false, false, false, true},
		{"move subscriptions missing before key", "before-key", false, false, false, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f := newRelayPlanningRenewalExecutionFixture(t)
			ctx := f.ctx
			p := &pendingMergeProvider{relayPlanningSearchProvider: f.provider, failAdd: tc.join, failRemove: !tc.join && !tc.initial}
			if tc.initial {
				p.afterKey = tc.mode
			}
			src, run := createRelayPlanningHandlerDirectory(t, ctx, f.client, "dept-renewal")
			f.client.DirectoryDepartment.Create().SetSourceID(src.ID).SetLastSeenRunID(run.ID).SetExternalID("child").SetName("Child").SetPath("synthetic/child").SaveX(ctx)
			p.groups = append(p.groups, relay.Group{ID: 10, Platform: "openai", Status: "active", Name: "Template"}, relay.Group{ID: 20, Platform: "openai", Status: "active", Name: "Source"})
			p.accounts = []relay.Account{{ID: 71, Platform: "openai", GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 101, Priority: 1}}}, {ID: 72, Platform: "openai", GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 102, Priority: 1}}}}
			p.mutateWrites = true
			saved := map[string]int64{"1": 101, "2": 102}
			from := int64(102)
			if tc.join {
				from = 20
			} else {
				saved["4"] = 102
			}
			for uid, gid := range map[int64]int64{41: 101, 42: 102, 43: 999, 44: from} {
				p.subscriptions[uid] = []relay.UserSubscription{{ID: 100 + uid, UserID: uid, GroupID: gid, Status: "active"}}
			}
			p.keys = map[int64][]relay.APIKey{44: {{ID: 64, UserID: 44, GroupID: from, Status: "active"}}}
			old := f.mapping.Update().SetAccountManagementInitialized(true).SetSourceGroupID(20).SetMemberAssignments(saved).SetGroupIds([]int64{101, 102}).SaveX(ctx)
			dest := f.client.RelayGroupMapping.Create().SetProviderID(old.ProviderID).SetDepartmentExternalID("child").SetDepartmentName("Child").SetPlatform("openai").SetTemplateGroupID(10).SetSourceGroupID(20).SetGroupIds([]int64{999}).SetAccountManagementInitialized(true).SetMemberAssignments(map[string]int64{"3": 999}).SaveX(ctx)
			// Capture PostgreSQL's persisted timestamps before comparing later reads.
			old = f.client.RelayGroupMapping.GetX(ctx, old.ID)
			dest = f.client.RelayGroupMapping.GetX(ctx, dest.ID)
			svc := relayplanning.NewService(f.client, relayPlanningResolverFunc(func(context.Context, int) (relay.Provider, error) { return p, nil }), nil)
			request := relayplanning.PreviewRequest{DepartmentID: "child", SelectedUserIDs: []int{1, 4, 2}, MemberSources: map[string]int64{"4": 0}, Assignments: []relayplanning.Assignment{
				{Index: 0, TargetGroupID: 101, UserIDs: []int{1, 4}, DesiredAccounts: []relayplanning.AccountIntent{{AccountID: 71, Priority: 1}}},
				{Index: 1, TargetGroupID: 102, UserIDs: []int{2}, DesiredAccounts: []relayplanning.AccountIntent{{AccountID: 72, Priority: 1}}}}}
			review, err := svc.PreviewReplan(ctx, old.ID, relayplanning.ReplanPreviewRequest{DepartmentID: request.DepartmentID, SelectedUserIDs: request.SelectedUserIDs, MemberSources: request.MemberSources, Assignments: request.Assignments})
			if err != nil {
				t.Fatal(err)
			}
			_, executeErr := svc.ExecuteReplan(ctx, old.ID, relayplanning.ExecuteRequest{PreviewRequest: request, OperationKey: "pending", InitiatedByUserID: f.dana.ID, ExpectedRelationshipFingerprint: review.RelationshipFingerprint, ExpectedEffectsFingerprint: review.EffectsFingerprint})
			op := f.client.RelationshipOperation.Query().OnlyX(ctx)
			check := func(label string) {
				t.Helper()
				attempts := f.client.RelationshipOperationAttempt.Query().CountX(ctx)
				lifecycle := f.client.RelationshipOperation.GetX(ctx, op.ID).Lifecycle
				t.Logf("%s: lifecycle=%s attempts=%d adds=%d removes=%d events=%v", label, lifecycle, attempts, p.additions, p.removals, p.events)
				expectedKey, bound, removes := int64(101), 1, 1
				if tc.initial || tc.join {
					removes = 0
				}
				if tc.join || tc.mode == "before-key" {
					expectedKey = from
					bound = 0
				}
				if lifecycle != "interrupted" || attempts != 1 || p.additions != 1 || p.removals != removes || len(p.removed) != 0 ||
					len(p.bound) != bound || p.keys[44][0].GroupID != expectedKey || (tc.join && len(p.assigned) != 0) {
					t.Fatal("unexpected attempt, mutation or promotion")
				}
				if !f.client.RelayGroupMapping.GetX(ctx, old.ID).UpdatedAt.Equal(old.UpdatedAt) || !f.client.RelayGroupMapping.GetX(ctx, dest.ID).UpdatedAt.Equal(dest.UpdatedAt) {
					t.Fatal("mapping changed")
				}
				for _, o := range f.client.RelationshipOperationMapping.Query().AllX(ctx) {
					if !o.Active {
						t.Fatal("ownership released")
					}
				}
			}
			t.Logf("first error=%v", executeErr)
			check("first")
			preview := func() (*relayplanning.RecoveryPreview, error) {
				return svc.PreviewRecovery(ctx, op.ID, relayplanning.RecoveryResume)
			}
			confirm := func(v *relayplanning.RecoveryPreview) error {
				_, err := svc.ConfirmRecovery(ctx, relayplanning.RecoveryConfirmRequest{OperationID: op.ID, Direction: relayplanning.RecoveryResume, InitiatedByUserID: f.dana.ID, ExpectedBaselineRevisions: v.BaselineRevisions, ExpectedRelationshipFingerprint: v.RelationshipFingerprint})
				return err
			}
			healthy := slices.DeleteFunc(slices.Clone(p.subscriptions[44]), func(sub relay.UserSubscription) bool { return sub.GroupID == 999 })
			if !tc.initial {
				var reviewed *relayplanning.RecoveryPreview
				if !tc.early {
					reviewed, err = preview()
					if err != nil {
						t.Fatal(err)
					}
				}
				p.mode = tc.mode
				if tc.mode == "no-active" {
					p.subscriptions[44] = nil
				}
				if tc.extra {
					p.subscriptions[44] = append(p.subscriptions[44], relay.UserSubscription{ID: 444, UserID: 44, GroupID: 999, Status: "active"})
				}
				if tc.early {
					_, err = preview()
				} else {
					err = confirm(reviewed)
				}
				if err == nil {
					t.Error("incomplete change permitted")
				}
				t.Logf("guard=%v", err)
				check("rejected")
			}
			p.mode = ""
			p.subscriptions[44] = append(healthy, relay.UserSubscription{ID: 944, UserID: 44, GroupID: 901, Status: "active"})
			corrected, err := preview()
			if err != nil {
				t.Fatal(err)
			}
			if err = confirm(corrected); err != nil {
				t.Fatal(err)
			}
			t.Logf("corrected: attempts=%d adds=%d removes=%d events=%v", f.client.RelationshipOperationAttempt.Query().CountX(ctx), p.additions, p.removals, p.events)
			if f.client.RelationshipOperationAttempt.Query().CountX(ctx) != 2 || f.client.RelationshipOperation.GetX(ctx, op.ID).Lifecycle != "applied" || f.client.RelayGroupMapping.GetX(ctx, dest.ID).MemberAssignments["4"] != 101 || len(p.assigned) != 1 {
				t.Fatal("promotion or addition mismatch")
			}
			if tc.join {
				if len(p.events) != 1 || p.keys[44][0].GroupID != 20 || len(p.subscriptions[44]) != 3 {
					t.Fatal("join touched source")
				}
			} else if fmt.Sprint(p.events) != "[subscription-add:44:101 api-key:64:101 subscription-remove:44:102]" || len(p.subscriptions[44]) != 2 {
				t.Fatal("replayed write or incorrect removal")
			}
		})
	}
}
