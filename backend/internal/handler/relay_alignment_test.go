package handler

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"reflect"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/relayplanning"
	"github.com/gin-gonic/gin"
)

func TestRelayPlanningSharedMemberWithBothSubscriptionsIsAligned(t *testing.T) {
	f := newRelayPlanningRenewalExecutionFixture(t)
	source, run := createRelayPlanningHandlerDirectory(t, f.ctx, f.client, "dept-renewal")
	f.client.DirectoryDepartment.Create().SetSourceID(source.ID).SetExternalID("dept-other").SetName("Other").
		SetPath("synthetic/dept-other").SetLastSeenRunID(run.ID).SaveX(f.ctx)
	// Alice already subscribes to 101 and 999. Each belongs to a different mapping.
	alice := fmt.Sprint(f.alice.ID)
	f.mapping.Update().SetGroupIds([]int64{101}).SetMemberAssignments(map[string]int64{alice: 101}).SaveX(f.ctx)
	f.client.RelayGroupMapping.Create().SetProviderID(f.mapping.ProviderID).SetDepartmentExternalID("dept-other").
		SetDepartmentName("Other").SetPlatform("openai").SetTemplateGroupID(10).SetGroupIds([]int64{999}).
		SetMemberAssignments(map[string]int64{alice: 999}).SaveX(f.ctx)
	f.provider.groups = append(f.provider.groups, relay.Group{ID: 10, Platform: "openai"})
	service := relayplanning.NewService(f.client, relayPlanningResolverFunc(func(context.Context, int) (relay.Provider, error) { return f.provider, nil }), nil)
	const path = "/admin/relay-planning/mappings"
	f.router.GET(path, NewRelayPlanningHandler(service).ListMappings)
	response := httptest.NewRecorder()
	f.router.ServeHTTP(response, httptest.NewRequest(http.MethodGet, path, nil))
	var body struct {
		Data struct {
			Items []struct {
				Alignment   string                                `json:"alignment"`
				Differences []string                              `json:"alignment_differences"`
				Issues      []relayplanning.MappingAlignmentIssue `json:"alignment_issues"`
				Shared      []int                                 `json:"shared_member_ids"`
			} `json:"items"`
		} `json:"data"`
	}
	if err := json.Unmarshal(response.Body.Bytes(), &body); err != nil || response.Code != http.StatusOK || len(body.Data.Items) != 2 {
		t.Fatalf("list shared mappings: %v, %s", err, response.Body.String())
	}
	for _, mapping := range body.Data.Items {
		if mapping.Alignment != "aligned" || len(mapping.Differences) != 0 || len(mapping.Issues) != 0 || !reflect.DeepEqual(mapping.Shared, []int{f.alice.ID}) {
			t.Fatalf("matching subscriptions should be aligned with a separate shared member: %+v", mapping)
		}
	}
	renewal := f.preview(t)
	if len(renewal.Members) != 1 || renewal.Members[0].PlannedAction != "skip" || renewal.Members[0].BlockedReason == "" {
		t.Fatalf("shared member must still be protected from renewal: %+v", renewal.Members)
	}
	// A real mismatch on just one side must remain visible and blocked from repair.
	correct := f.provider.subscriptions[41][0]
	f.provider.subscriptions[41] = f.provider.subscriptions[41][1:]
	service.RefreshProviderFacts(f.ctx, f.mapping.ProviderID)
	mappings, err := service.ListMappings(f.ctx, f.mapping.ProviderID)
	if err != nil || len(mappings) != 2 {
		t.Fatalf("list after missing subscription: %v, count=%d", err, len(mappings))
	}
	if mappings[0].Alignment != "drifted" || len(mappings[0].AlignmentIssues) != 1 || mappings[0].AlignmentIssues[0].Kind != "missing" ||
		!reflect.DeepEqual(mappings[0].SharedMemberIDs, []int{f.alice.ID}) || mappings[1].Alignment != "aligned" {
		t.Fatalf("expected missing subscription only in the first mapping: %+v", mappings)
	}
	repair, err := service.PreviewMappingRepair(f.ctx, f.mapping.ID)
	if err != nil || len(repair.Items) != 1 || repair.Items[0].Action != "blocked" || !strings.Contains(repair.Items[0].Reason, "其他方案") {
		t.Fatalf("shared member repair should be blocked, got %v, %+v", err, repair)
	}
	if !strings.Contains(repair.Items[0].Reason, "#101 缺少有效订阅") {
		t.Errorf("missing target was not identified: %s", repair.Items[0].Reason)
	}
	f.mapping.Update().SetGroupIds([]int64{101, 102}).SaveX(f.ctx)
	extra := correct
	extra.ID, extra.GroupID = 502, 102
	f.provider.subscriptions[41] = append(f.provider.subscriptions[41], correct, extra)
	service.RefreshProviderFacts(f.ctx, f.mapping.ProviderID)
	repair, err = service.PreviewMappingRepair(f.ctx, f.mapping.ID)
	if err != nil || len(repair.Items) != 1 || repair.Items[0].Action != "blocked" ||
		!strings.Contains(repair.Items[0].Reason, "#102 多出有效订阅") || strings.Contains(repair.Items[0].Reason, "#999") ||
		strings.Contains(repair.Items[0].Reason, "缺少") {
		t.Fatalf("only the unexpected in-plan subscription should be listed: %v, %+v", err, repair)
	}
}

// The tree needs a single, stable issue for either end of a misplaced
// subscription, and must not mark the correct target of a dual subscription.
func TestRelayPlanningListScopesAlignmentToAffectedGroups(t *testing.T) {
	f := newRelayPlanningRenewalExecutionFixture(t)
	createRelayPlanningHandlerDirectory(t, f.ctx, f.client, "dept-renewal")
	f.provider.groups = append(f.provider.groups, relay.Group{ID: 10, Platform: "openai"})
	f.provider.subscriptions[41] = append(f.provider.subscriptions[41], relay.UserSubscription{ID: 50, UserID: 41, GroupID: 102, Status: "active", ExpiresAt: time.Now().Add(time.Hour)})
	f.provider.subscriptions[42] = []relay.UserSubscription{{ID: 51, UserID: 42, GroupID: 103, Status: "active", ExpiresAt: time.Now().Add(time.Hour)}}
	f.provider.subscriptions[44][0].Status = "active"
	f.provider.subscriptions[43] = nil
	f.provider.users[45] = &relay.User{ID: 45, Username: "extra"}
	f.provider.subscriptions[45] = []relay.UserSubscription{{ID: 52, UserID: 45, GroupID: 104, Status: "active", ExpiresAt: time.Now().Add(time.Hour)}}
	router := gin.New()
	service := relayplanning.NewService(f.client, relayPlanningResolverFunc(func(_ context.Context, _ int) (relay.Provider, error) { return f.provider, nil }), nil)
	router.GET("/admin/relay-planning/mappings", NewRelayPlanningHandler(service).ListMappings)
	response := httptest.NewRecorder()
	router.ServeHTTP(response, httptest.NewRequest(http.MethodGet, "/admin/relay-planning/mappings", nil))
	var body struct {
		Data struct {
			Items []struct {
				Alignment string `json:"alignment"`
				Issues    []struct {
					Kind    string  `json:"kind"`
					Groups  []int64 `json:"group_ids"`
					UserID  int     `json:"user_id"`
					Message string  `json:"message"`
				} `json:"alignment_issues"`
			} `json:"items"`
		} `json:"data"`
	}
	if err := json.Unmarshal(response.Body.Bytes(), &body); err != nil || len(body.Data.Items) != 1 || body.Data.Items[0].Alignment != "drifted" {
		t.Fatalf("unexpected response: %v %s", err, response.Body.String())
	}
	want := map[string][]int64{
		fmt.Sprintf("extra-%d", f.alice.ID):   {102},
		fmt.Sprintf("misplaced-%d", f.bob.ID): {103, 102},
		fmt.Sprintf("missing-%d", f.carol.ID): {103},
		"unmanaged-0":                         {104},
	}
	for _, issue := range body.Data.Items[0].Issues {
		key := fmt.Sprintf("%s-%d", issue.Kind, issue.UserID)
		if issue.Message == "" || !reflect.DeepEqual(want[key], issue.Groups) {
			t.Fatalf("unexpected issue %+v", issue)
		}
		delete(want, key)
	}
	if len(want) != 0 || f.provider.relationshipReads.Load() != 1 {
		t.Fatalf("missing issues %v; relationship reads %d", want, f.provider.relationshipReads.Load())
	}
}

func TestRenewalIsolatesDriftAndBindsSubscriptionID(t *testing.T) {
	for _, tc := range []struct {
		name   string
		change func(*relayPlanningRenewalExecutionFixture)
	}{
		{"extra", func(f *relayPlanningRenewalExecutionFixture) { f.provider.subscriptions[41][1].GroupID = 102 }},
		{"extra without expiry", func(f *relayPlanningRenewalExecutionFixture) {
			f.provider.subscriptions[41][1].GroupID = 102
			f.provider.subscriptions[41][1].ExpiresAt = time.Time{}
		}},
		{"extra with contradictory expiry", func(f *relayPlanningRenewalExecutionFixture) {
			f.provider.subscriptions[41][1].GroupID = 102
			f.provider.subscriptions[41][1].ExpiresAt = time.Now().Add(-time.Hour)
		}},
		{"target missing expiry", func(f *relayPlanningRenewalExecutionFixture) { f.provider.subscriptions[41][0].ExpiresAt = time.Time{} }},
		{"target unknown status", func(f *relayPlanningRenewalExecutionFixture) { f.provider.subscriptions[41][0].Status = "invalid" }},
		{"wrong group", func(f *relayPlanningRenewalExecutionFixture) { f.provider.subscriptions[41][0].GroupID = 102 }},
		{"missing target", func(f *relayPlanningRenewalExecutionFixture) { f.provider.subscriptions[41] = nil }},
		{"ambiguous target", func(f *relayPlanningRenewalExecutionFixture) { f.provider.subscriptions[41][1].GroupID = 101 }},
		{"identity changed", func(f *relayPlanningRenewalExecutionFixture) { f.provider.users[41].Email = "other@example.com" }},
		{"user disabled", func(f *relayPlanningRenewalExecutionFixture) { f.provider.users[41].Status = "disabled" }},
		{"subscription belongs to another user", func(f *relayPlanningRenewalExecutionFixture) { f.provider.subscriptions[41][0].UserID = 42 }},
		{"conflicting assignment", func(f *relayPlanningRenewalExecutionFixture) {
			f.client.RelayGroupMapping.Create().SetProviderID(f.mapping.ProviderID).SetDepartmentExternalID("dept-other").SetDepartmentName("Other").SetPlatform("openai").SetTemplateGroupID(10).SetGroupIds([]int64{105}).SetMemberAssignments(map[string]int64{fmt.Sprint(f.alice.ID): 105}).SaveX(f.ctx)
		}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f := newRelayPlanningRenewalExecutionFixture(t)
			tc.change(f)
			preview := f.preview(t)
			if preview.Members[0].PlannedAction != "skip" || preview.Members[0].BlockedReason == "" || preview.Members[1].PlannedAction != "renew" {
				t.Fatalf("expected only healthy renewal, got actions %s and %s", preview.Members[0].PlannedAction, preview.Members[1].PlannedAction)
			}
			if strings.HasPrefix(tc.name, "target ") && preview.Members[0].Status != "unknown" {
				t.Fatalf("unknown subscription shown as %q", preview.Members[0].Status)
			}
			resp := runRenewal(t, f, preview, []int{f.alice.ID, f.bob.ID}, "mixed")
			if resp.Code != http.StatusOK || len(f.provider.renewalWrites) != 1 || f.provider.renewalWrites[0].UserID != 42 {
				t.Fatalf("unexpected writes: %v; status %d", f.provider.renewalWrites, resp.Code)
			}
		})
	}
	t.Run("replaced ID", func(t *testing.T) {
		f := newRelayPlanningRenewalExecutionFixture(t)
		preview := f.preview(t)
		f.provider.subscriptions[41][0].ID = 76
		resp := runRenewal(t, f, preview, []int{f.alice.ID}, "replaced")
		if resp.Code != http.StatusConflict || len(f.provider.renewalWrites) != 0 {
			t.Fatalf("replacement used without review: %d / %v", resp.Code, f.provider.renewalWrites)
		}
	})
}

func runRenewal(t *testing.T, f *relayPlanningRenewalExecutionFixture, preview relayplanning.MappingRenewalPreview, users []int, op string) *httptest.ResponseRecorder {
	t.Helper()
	payload := mappingRenewalExecutePayload(t, preview, users, op, false)
	req := httptest.NewRequest(http.MethodPost, f.path+"/execute", bytes.NewReader(payload))
	req.Header.Set("Content-Type", "application/json")
	resp := httptest.NewRecorder()
	f.router.ServeHTTP(resp, req)
	return resp
}

func TestMappingRepairPreviewNamesFailedReadWithoutLeakingProviderDetails(t *testing.T) {
	for _, tc := range []struct {
		stage string
		fail  func(*relayPlanningSearchProvider, error)
	}{
		{"分组", func(p *relayPlanningSearchProvider, err error) { p.groupError = err }},
		{"成员订阅", func(p *relayPlanningSearchProvider, err error) { p.relationshipError = err }},
		{"账号绑定", func(p *relayPlanningSearchProvider, err error) { p.accountError = err }},
	} {
		t.Run(tc.stage, func(t *testing.T) {
			f := newRelayPlanningRenewalExecutionFixture(t)
			f.client.RelayGroupMapping.UpdateOneID(f.mapping.ID).SetAccountManagementInitialized(true).SaveX(f.ctx)
			tc.fail(f.provider, errors.New("sensitive-upstream-text"))
			service := relayplanning.NewService(f.client, relayPlanningResolverFunc(func(context.Context, int) (relay.Provider, error) { return f.provider, nil }), nil)
			f.router.POST("/admin/relay-planning/mappings/:id/repair/preview", NewRelayPlanningHandler(service).PreviewMappingRepair)
			response := httptest.NewRecorder()
			f.router.ServeHTTP(response, httptest.NewRequest(http.MethodPost, fmt.Sprintf("/admin/relay-planning/mappings/%d/repair/preview", f.mapping.ID), nil))
			body := response.Body.String()
			if response.Code != http.StatusBadGateway || !strings.Contains(body, tc.stage) || strings.Contains(body, "sensitive-upstream-text") {
				t.Fatalf("incorrect diagnosis: %d %s", response.Code, body)
			}
		})
	}
}

func TestRenewalRetryPinsOriginalAccountAndSubscription(t *testing.T) {
	for _, tc := range []struct {
		name   string
		change func(*relayPlanningRenewalExecutionFixture)
	}{
		{"subscription rebuilt", func(f *relayPlanningRenewalExecutionFixture) {
			f.provider.subscriptions[41][0].ID = 76
		}},
		{"account rebound", func(f *relayPlanningRenewalExecutionFixture) {
			f.client.User.UpdateOneID(f.alice.ID).SetRelayUserID(51).SaveX(f.ctx)
			user := *f.provider.users[41]
			user.ID = 51
			delete(f.provider.users, 41)
			f.provider.users[51] = &user
			subs := f.provider.subscriptions[41]
			for i := range subs {
				subs[i].UserID = 51
			}
			delete(f.provider.subscriptions, 41)
			f.provider.subscriptions[51] = subs
		}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f := newRelayPlanningRenewalExecutionFixture(t)
			f.provider.renewalFailures[41] = errors.New("failed before commit")
			first := runRenewal(t, f, f.preview(t), []int{f.alice.ID}, "pin-identity")
			var receipt struct {
				Data relayplanning.MappingRenewalExecution `json:"data"`
			}
			if err := json.Unmarshal(first.Body.Bytes(), &receipt); err != nil || len(receipt.Data.Members) != 1 {
				t.Fatalf("invalid failure receipt: %d / %v", first.Code, err)
			}
			failed := receipt.Data.Members[0]
			if failed.Status != "failed" || failed.RelayUserID != 41 || failed.SubscriptionID != 1 {
				t.Fatalf("failure receipt lost original identity: %+v", failed)
			}
			delete(f.provider.renewalFailures, 41)
			tc.change(f)
			fresh := f.preview(t)
			if fresh.Members[0].PlannedAction != "extend" {
				t.Fatal("replacement must otherwise be eligible for renewal")
			}
			if fresh.Members[0].SubscriptionID == 0 {
				t.Fatal("preview missing subscription identity")
			}
			receipt.Data.Preview = &fresh
			payload := mappingRenewalRetryPayload(t, receipt.Data, "pin-identity")
			request := httptest.NewRequest(http.MethodPost, f.path+"/execute", bytes.NewReader(payload))
			request.Header.Set("Content-Type", "application/json")
			response := httptest.NewRecorder()
			f.router.ServeHTTP(response, request)
			if response.Code != http.StatusUnprocessableEntity || len(f.provider.renewalWrites) != 1 {
				t.Fatalf("retry crossed identity: %d, writes=%d", response.Code, len(f.provider.renewalWrites))
			}
		})
	}
}

// Relay's batched user directory can omit suspended and expired subscriptions.
// Only a member's subscription listing distinguishes them from a missing target.
type activeOnlyRenewalProvider struct {
	*relayPlanningSearchProvider
	mu     sync.Mutex
	reads  map[int64]int
	failID int64
}

func (p *activeOnlyRenewalProvider) ListUserRelationships(ctx context.Context) ([]relay.UserRelationship, error) {
	rows, err := p.relayPlanningSearchProvider.ListUserRelationships(ctx)
	for i := range rows {
		visible := rows[i].Subscriptions[:0]
		for _, sub := range rows[i].Subscriptions {
			if sub.Status == "active" {
				visible = append(visible, sub)
			}
		}
		rows[i].Subscriptions = visible
	}
	return rows, err
}

func (p *activeOnlyRenewalProvider) ListUserSubscriptions(ctx context.Context, uid int64) ([]relay.UserSubscription, error) {
	p.mu.Lock()
	p.reads[uid]++
	p.mu.Unlock()
	if uid == p.failID {
		return nil, errors.New("sensitive-upstream-text")
	}
	return p.relayPlanningSearchProvider.ListUserSubscriptions(ctx, uid)
}

func TestRenewalResolvesAbsentTargetsFromPersonalSubscriptions(t *testing.T) {
	f := newRelayPlanningRenewalExecutionFixture(t)
	f.provider.subscriptions[43] = nil
	p := &activeOnlyRenewalProvider{relayPlanningSearchProvider: f.provider, reads: map[int64]int{}}
	service := relayplanning.NewService(f.client, relayPlanningResolverFunc(func(context.Context, int) (relay.Provider, error) { return p, nil }), nil)
	handler := NewRelayPlanningHandler(service)
	f.router = gin.New()
	f.router.POST("/admin/relay-planning/mappings/:id/renewal/preview", handler.PreviewMappingRenewal)
	f.router.POST("/admin/relay-planning/mappings/:id/renewal/execute", handler.ExecuteMappingRenewal)

	preview := f.preview(t)
	for i, want := range []struct {
		status, action string
		id             int64
	}{{"active", "extend", 1}, {"expired", "renew", 3}, {"missing", "skip", 0}, {"suspended", "skip", 4}} {
		got := preview.Members[i]
		if got.Status != want.status || got.PlannedAction != want.action || got.SubscriptionID != want.id || (got.BlockedReason != "") != (want.action == "skip") {
			t.Fatalf("unexpected member %d: %+v", i, got)
		}
	}
	if !reflect.DeepEqual(p.reads, map[int64]int{42: 1, 43: 1, 44: 1}) || p.userReads.Load() != 0 {
		t.Fatalf("expected only absent targets to be checked, got %v", p.reads)
	}
	p.failID = 42
	failed := f.preview(t)
	if m := failed.Members[1]; m.Status != "unknown" || m.PlannedAction != "skip" || m.BlockedReason == "" || strings.Contains(m.BlockedReason, "sensitive-upstream-text") || failed.Members[0].PlannedAction != "extend" {
		t.Fatalf("read failure must be isolated and unknown: %+v", m)
	}
	if resp := runRenewal(t, f, preview, []int{f.bob.ID}, "read-failed"); resp.Code != http.StatusConflict || len(p.renewalWrites) != 0 {
		t.Fatalf("failed recheck must invalidate the preview: status=%d writes=%v", resp.Code, p.renewalWrites)
	}
	p.failID = 0
	expiry := p.subscriptions[42][0].ExpiresAt
	p.subscriptions[42][0].ExpiresAt = time.Now().Add(time.Hour)
	if m := f.preview(t).Members[1]; m.Status != "unknown" || m.PlannedAction != "skip" || m.BlockedReason == "" {
		t.Fatalf("expired flag with future expiry must be blocked: %+v", m)
	}
	p.subscriptions[42][0].ExpiresAt = expiry
	p.subscriptions[42][0].ID = 76
	if resp := runRenewal(t, f, preview, []int{f.bob.ID}, "replaced-expired"); resp.Code != http.StatusConflict || len(p.renewalWrites) != 0 {
		t.Fatalf("changed expired subscription bypassed review: status=%d writes=%v", resp.Code, p.renewalWrites)
	}
	p.subscriptions[42][0].ID = 3
	p.reads = map[int64]int{}
	result := runRenewal(t, f, preview, []int{f.bob.ID}, "renew-expired")
	if result.Code != http.StatusOK || len(p.renewalWrites) != 1 || p.renewalDirectExtends.Load() != 1 || p.renewalWrites[0].UserID != 42 || p.subscriptions[42][0].ID != 3 || p.subscriptions[42][0].Status != "active" {
		t.Fatalf("expected a single extension of subscription 3, status=%d writes=%v", result.Code, p.renewalWrites)
	}
	if p.reads[42] != 1 || p.reads[41] != 0 {
		t.Fatalf("recheck expired target once before execution and reuse active entries on readback, reads=%v", p.reads)
	}
	p.reads = map[int64]int{}
	p.users[44].Email = "different@example.org"
	if m := f.preview(t).Members[3]; m.PlannedAction != "skip" || p.reads[44] != 0 {
		t.Fatalf("unverified identity must be skipped before personal reads: %+v reads=%v", m, p.reads)
	}
}
