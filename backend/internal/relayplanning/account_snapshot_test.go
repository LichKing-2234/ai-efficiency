package relayplanning

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"reflect"
	"strings"
	"sync/atomic"
	"testing"

	"github.com/ai-efficiency/backend/internal/relay"
	"go.uber.org/zap"
)

type poolSnapshotProvider struct {
	*accountWriteProvider
	directory relay.UserRelationshipSnapshotReader
}

func (p *poolSnapshotProvider) ListUserRelationships(ctx context.Context) ([]relay.UserRelationship, error) {
	return p.directory.ListUserRelationships(ctx)
}

func TestReviewedEmptyPoolNeedsCompleteSubscribers(t *testing.T) {
	for _, tc := range []struct {
		name, preview, confirm string
		keep                   bool
	}{
		{"omitted", "omitted", "omitted", false},
		{"null", "null", "null", false},
		{"full", "joined", "joined", false},
		{"empty", "empty", "empty", false},
		{"after preview", "empty", "omitted", false},
		{"mixed", "null", "null", false},
		{"retain account", "omitted", "omitted", true},
		{"expand omitted", "omitted", "omitted", false},
		{"expand null", "null", "null", false},
		{"expand empty", "empty", "empty", false},
		{"expand joined", "joined", "joined", false},
		{"truncated", "empty", "truncated", false},
		{"duplicate", "empty", "duplicate", false},
		{"page failed", "empty", "page failed", false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			ctx := context.Background()
			f := newAccountPoolFixture(t)
			f.mapping = f.mapping.Update().SetMemberAssignments(map[string]int64{fmt.Sprint(f.alice.ID): 101}).SetMemberSources(map[string]int64{}).SetOperationState(map[string]map[string]string{}).SaveX(ctx)
			p := f.provider
			p.accounts[2].ID = 71
			p.accounts[2].GroupRelationships = []relay.AccountGroupRelationship{{GroupID: 901, Priority: 1}, {GroupID: 201, Priority: 2}, {GroupID: 101, Priority: 3}, {GroupID: 102, Priority: 4}}
			p.subscriptions = []relay.UserSubscription{{ID: 501, UserID: 1002, GroupID: 101, Status: "active"}}
			if tc.confirm != "empty" {
				p.subscriptions = append(p.subscriptions, relay.UserSubscription{ID: 503, UserID: 1003, GroupID: 102, Status: "active"})
			}
			var confirming atomic.Bool
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.Method != "GET" || r.URL.Path != "/api/v1/admin/users" || r.URL.Query().Get("include_subscriptions") != "true" {
					t.Errorf("unexpected %s %s", r.Method, r.URL.Path)
					http.Error(w, "unexpected", 405)
					return
				}
				mode := tc.preview
				if confirming.Load() {
					mode = tc.confirm
				}
				a := map[string]any{"id": 1002, "username": "alice", "email": "alice@example.com", "status": "active", "subscriptions": p.subscriptions[:1]}
				b := map[string]any{"id": 1003, "username": "bob", "email": "bob@example.org", "status": "active"}
				switch mode {
				case "null":
					b["subscriptions"] = nil
				case "empty":
					b["subscriptions"] = []any{}
				case "joined":
					b["subscriptions"] = p.subscriptions[1:]
				}
				data := map[string]any{"items": []any{a, b}, "pages": 1}
				switch mode {
				case "truncated":
					data["total"] = 2
					data["items"] = []any{a}
				case "duplicate":
					data["items"] = []any{a, a}
				case "page failed":
					if r.URL.Query().Get("page") == "2" {
						http.Error(w, "unavailable", 502)
						return
					}
					data["pages"] = 2
					data["items"] = []any{a}
				}
				_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": data})
			}))
			defer server.Close()
			directory := relay.NewSub2apiProvider(server.Client(), server.URL+"/v1", "test-key", "test-model", zap.NewNop()).(relay.UserRelationshipSnapshotReader)
			f.service = NewService(f.client, relayPlanningProviderResolver(func(context.Context, int) (relay.Provider, error) { return &poolSnapshotProvider{p, directory}, nil }), nil)
			assignments := []Assignment{{Index: 0, UserIDs: []int{f.alice.ID}, DesiredAccounts: intents(11, 12, 71)}, {Index: 1, UserIDs: []int{}, DesiredAccounts: intents()}}
			if tc.name == "mixed" || tc.keep {
				assignments[0].DesiredAccounts = intents(12, 71)
				if tc.keep {
					assignments[1].DesiredAccounts = intents(71)
				}
			}
			before, _ := p.ListAccountsForPlatform(ctx, "openai")
			if strings.HasPrefix(tc.name, "expand") {
				old := f.mapping.Update().SetGroupIds([]int64{101}).SaveX(ctx)
				_, err := f.service.Rebind(ctx, old.ID, "", 10, 20, []int64{101, 102}, "active")
				after := f.client.RelayGroupMapping.GetX(ctx, old.ID)
				t.Logf("rebind=%v stored=%v", err, after.GroupIds)
				want := tc.confirm == "empty"
				if (err == nil) != want || (!want && !reflect.DeepEqual(after.GroupIds, old.GroupIds)) || p.relayWriteCount() != 0 {
					t.Fatal("unsafe target expansion or false denial")
				}
				return
			}
			plan := f.preview(t, assignments)
			confirming.Store(true)
			_, err := f.service.ExecuteReplan(ctx, f.mapping.ID, ExecuteRequest{PreviewRequest: PreviewRequest{Assignments: assignments}, OperationKey: "clear-pool", ExpectedRelationshipFingerprint: plan.RelationshipFingerprint})
			row := f.client.RelayGroupMapping.GetX(ctx, f.mapping.ID)
			ops := f.client.RelationshipOperation.Query().CountX(ctx)
			t.Logf("blockers=%v error=%v accountWrites=%v statuses=%v revision=%d operations=%d", plan.AccountPoolBlockers, err, p.accountWrites, p.statusWrites, row.BaselineRevision, ops)
			if (len(plan.AccountPoolBlockers) > 0) != (tc.preview != "empty" && !tc.keep) {
				t.Error("unexpected preview safety check")
			}
			if tc.confirm == "empty" || tc.keep {
				if err != nil || ops != 1 || row.BaselineRevision != 2 {
					t.Fatal("safe edit blocked")
				}
				if tc.keep {
					if len(p.statusWrites) > 0 || !reflect.DeepEqual(p.accounts[2], before[2]) {
						t.Fatal("other account changed")
					}
				} else if fmt.Sprint(p.bindings(71)) != "[901 201 101]" || fmt.Sprint(p.statusWrites) != "[102:inactive]" {
					t.Fatal("wrong deactivation")
				}
				return
			}
			if tc.confirm == "truncated" || tc.confirm == "duplicate" || tc.confirm == "page failed" {
				if err == nil || ops != 0 || row.BaselineRevision != 1 || p.relayWriteCount() != 0 || !reflect.DeepEqual(p.accounts, before) {
					t.Fatal("incomplete directory authorized a write")
				}
				return
			}
			var blocked *AccountPoolBlockedError
			if !errors.As(err, &blocked) || len(blocked.Blockers) != 1 || blocked.Blockers[0].TargetGroupID != 102 || ops != 0 || row.BaselineRevision != 1 || p.relayWriteCount() != 0 || !reflect.DeepEqual(p.accounts, before) {
				t.Error("unverified pool removal must stop the entire batch")
			}
		})
	}
}

type interruptedPoolDirectory struct {
	*failedDeactivationProvider
	directory relay.UserRelationshipSnapshotReader
}

func (p *interruptedPoolDirectory) ListUserRelationships(ctx context.Context) ([]relay.UserRelationship, error) {
	return p.directory.ListUserRelationships(ctx)
}

func (p *interruptedPoolDirectory) ListUsersWithActiveSubscriptions(ctx context.Context) ([]relay.User, map[int64][]int64, error) {
	return p.directory.(relay.UserSubscriptionDirectoryProvider).ListUsersWithActiveSubscriptions(ctx)
}

func TestResumeEmptyPoolRequiresKnownSubscriptions(t *testing.T) {
	for _, mode := range []string{"null", "omitted user", "joined"} {
		t.Run(mode, func(t *testing.T) {
			ctx := context.Background()
			f := newAccountPoolFixture(t)
			p := &failedDeactivationProvider{proposedGroupProvider: &proposedGroupProvider{f.provider}}
			p.groups[2].Status = "active"
			var provider relay.Provider = p
			f.service = NewService(f.client, relayPlanningProviderResolver(func(context.Context, int) (relay.Provider, error) { return provider, nil }), nil)
			if _, err := f.execute(t, "empty-interrupted", []Assignment{{Index: 0, UserIDs: []int{}, DesiredAccounts: intents()}, {Index: 1, UserIDs: []int{f.alice.ID, f.bob.ID}, DesiredAccounts: intents(13)}}); err != nil {
				t.Fatal(err)
			}
			op := f.client.RelationshipOperation.Query().OnlyX(ctx)
			before := len(p.accountWrites)
			var unknown atomic.Bool
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.Method != "GET" || r.URL.Path != "/api/v1/admin/users" {
					t.Error("unexpected request")
					http.Error(w, "unexpected", 405)
					return
				}
				// The unreturned member is assigned to the *other* group. Both pages
				// and the declared count are consistent even when this row disappears.
				rows := []any{map[string]any{"id": 1002, "subscriptions": []any{map[string]any{"group_id": 102, "status": "active"}}}, map[string]any{"id": 9001, "subscriptions": []any{}}}
				if r.URL.Query().Get("page") == "2" {
					row := map[string]any{"id": 1003, "subscriptions": []any{map[string]any{"group_id": 102, "status": "active"}}}
					if unknown.Load() {
						switch mode {
						case "null":
							row["subscriptions"] = nil
						case "omitted user":
							row["id"] = 9002
						case "joined":
							row["subscriptions"] = []any{map[string]any{"group_id": 102, "status": "active"}, map[string]any{"group_id": 101, "status": "active"}}
						}
					}
					rows = []any{row}
				}
				_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": map[string]any{"items": rows, "pages": 2, "page_size": 2, "total": 3}})
			}))
			defer server.Close()
			reader := relay.NewSub2apiProvider(server.Client(), server.URL+"/v1", "test-key", "test-model", zap.NewNop()).(relay.UserRelationshipSnapshotReader)
			provider = &interruptedPoolDirectory{p, reader}
			preview, e := f.service.PreviewRecovery(ctx, op.ID, RecoveryResume)
			if e != nil {
				t.Fatal(e)
			}
			request := RecoveryConfirmRequest{OperationID: op.ID, Direction: RecoveryResume, InitiatedByUserID: f.alice.ID, ExpectedRelationshipFingerprint: preview.RelationshipFingerprint, ExpectedBaselineRevisions: preview.BaselineRevisions}
			p.subscriptions = append(p.subscriptions, relay.UserSubscription{ID: 503, UserID: 1003, GroupID: 101, Status: "active"})
			unknown.Store(true)
			if _, e := f.service.PreviewRecovery(ctx, op.ID, RecoveryResume); e == nil {
				t.Error("unsafe recovery preview")
			}
			if _, e := f.service.ConfirmRecovery(ctx, request); e == nil {
				t.Error("unsafe recovery confirm")
			}
			_, err := f.service.Recover(ctx, RecoveryRequest{OperationID: op.ID, Direction: RecoveryResume, InitiatedByUserID: f.alice.ID})
			if err == nil || len(p.accountWrites) != before || p.attempts != 1 || p.groups[2].Status != "active" {
				t.Fatalf("unexpected deactivation with incomplete directory: %v status=%s attempts=%d", err, p.groups[2].Status, p.attempts)
			}

			if f.client.RelationshipOperation.GetX(ctx, op.ID).Lifecycle != "interrupted" || f.client.RelayGroupMapping.GetX(ctx, f.mapping.ID).BaselineRevision != 1 {
				t.Fatal("failed recovery altered baseline")
			}
			p.subscriptions = p.subscriptions[:len(p.subscriptions)-1]
			unknown.Store(false)
			preview, e = f.service.PreviewRecovery(ctx, op.ID, RecoveryResume)
			if e != nil {
				t.Fatal(e)
			}
			request.ExpectedRelationshipFingerprint = preview.RelationshipFingerprint
			if _, e := f.service.ConfirmRecovery(ctx, request); e != nil || p.attempts != 2 || len(p.accountWrites) != before || f.client.RelayGroupMapping.GetX(ctx, f.mapping.ID).BaselineRevision != 2 {
				t.Fatalf("safe recovery: %v", e)
			}
		})
	}
}
