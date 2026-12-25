package handler

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"reflect"
	"strconv"
	"strings"
	"sync/atomic"
	"testing"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/relationshipoperation"
	"github.com/ai-efficiency/backend/ent/relationshipoperationmapping"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/relayplanning"
	"github.com/ai-efficiency/backend/internal/testdb"
	"github.com/gin-gonic/gin"
)

type relayPlanningProjectionProvider struct {
	*relayPlanningSearchProvider
	batchCalls  atomic.Int64
	trendCalls  atomic.Int64
	groupCalls  atomic.Int64
	batchErr    error
	groupErrors map[int64]error
}

func (p *relayPlanningProjectionProvider) GetBatchUserUsageStats(ctx context.Context, ids []int64, params relay.TeamUsageSummaryParams) (map[int64]relay.TeamUserUsageStats, error) {
	p.batchCalls.Add(1)
	if p.batchErr != nil {
		return nil, p.batchErr
	}
	return p.relayPlanningSearchProvider.GetBatchUserUsageStats(ctx, ids, params)
}

func (p *relayPlanningProjectionProvider) GetUsageTrendForUsers(context.Context, []int64, relay.TeamMemberTrendParams) (map[int64][]relay.UsageTrendPoint, error) {
	p.trendCalls.Add(1)
	return nil, context.DeadlineExceeded
}

func (p *relayPlanningProjectionProvider) GetUserGroupUsage(_ context.Context, id int64, _ relay.TeamUsageSummaryParams) ([]relay.GroupUsageStat, error) {
	p.groupCalls.Add(1)
	if err := p.groupErrors[id]; err != nil {
		return nil, err
	}
	return []relay.GroupUsageStat{{GroupID: 101, ActualCost: float64(id), TotalTokens: id + 100, Requests: 6}}, nil
}

func (p *relayPlanningProjectionProvider) GetUserUsageTrend(_ context.Context, _ int64, params relay.TeamMemberTrendParams) ([]relay.UsageTrendPoint, error) {
	return []relay.UsageTrendPoint{{Date: params.StartDate + " 10:00", Requests: 120}}, nil
}

func TestRelayPlanningTreePreviewProjectionKeepsReviewedRelationships(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	config := client.RelayProvider.Create().SetName("tree-projection").SetDisplayName("Tree Projection").
		SetBaseURL("https://relay.example.com").SetAdminAPIKey("test-admin-key").SetEnabled(true).SaveX(ctx)
	source, run := createRelayPlanningHandlerDirectory(t, ctx, client, "dept-alpha")
	alice := createRelayPlanningDirectoryUser(t, ctx, client, source, run, "dept-alpha", "alice", "alice@example.com", 42)
	bob := createRelayPlanningDirectoryUser(t, ctx, client, source, run, "dept-alpha", "bob", "bob@example.org", 43)
	mapping := client.RelayGroupMapping.Create().SetProviderID(config.ID).SetDepartmentExternalID("dept-alpha").
		SetDepartmentName("Department Alpha").SetPlatform("openai").SetTemplateGroupID(10).SetGroupIds([]int64{101}).
		SetMemberAssignments(map[string]int64{strconv.Itoa(alice.ID): 101}).SetWeeklyCostTarget(10).SaveX(ctx)
	neighbor := client.RelayGroupMapping.Create().SetProviderID(config.ID).SetDepartmentExternalID("dept-beta").
		SetDepartmentName("Department Beta").SetPlatform("openai").SetTemplateGroupID(10).SetGroupIds([]int64{102}).
		SetMemberAssignments(map[string]int64{strconv.Itoa(bob.ID): 102}).SetWeeklyCostTarget(10).SaveX(ctx)
	aliceRemote := relay.User{ID: 42, Username: "alice", Email: "alice@example.com"}
	bobRemote := relay.User{ID: 43, Username: "bob", Email: "bob@example.org"}
	unmanaged := relay.User{ID: 91, Username: "relay-only", Email: "relay-only@example.org"}
	totalTokens := int64(120)
	backing := &relayPlanningSearchProvider{
		users:          map[int64]*relay.User{42: &aliceRemote, 43: &bobRemote, 91: &unmanaged},
		directoryUsers: []relay.User{aliceRemote, bobRemote, unmanaged},
		groups: []relay.Group{{ID: 10, Name: "Group Template", Platform: "openai"},
			{ID: 101, Name: "Group Alpha", Platform: "openai"}, {ID: 102, Name: "Group Beta", Platform: "openai"}},
		activeSubscriptionIDs: map[int64][]int64{42: {101}, 43: {102}, 91: {101}},
		subscriptions: map[int64][]relay.UserSubscription{
			42: {{UserID: 42, GroupID: 101, Status: "active"}},
			43: {{UserID: 43, GroupID: 102, Status: "active"}},
			91: {{UserID: 91, GroupID: 101, Status: "active"}},
		},
		keys: map[int64][]relay.APIKey{42: {{ID: 73, UserID: 42, GroupID: 101, Status: "active"}}},
		usage: map[int64]relay.TeamUserUsageStats{
			42: {UserID: 42, RangeTotalTokens: &totalTokens, TotalActualCost: 22},
			43: {UserID: 43, RangeTotalTokens: &totalTokens, TotalActualCost: 23},
		},
	}
	provider := &relayPlanningProjectionProvider{relayPlanningSearchProvider: backing}
	var resolved relay.Provider = provider
	service := relayplanning.NewService(client, relayPlanningResolverFunc(func(context.Context, int) (relay.Provider, error) { return resolved, nil }), nil)
	handler := NewRelayPlanningHandler(service)
	router := gin.New()
	router.POST("/admin/relay-planning/mappings/:id/replan", handler.Replan)
	router.POST("/admin/relay-planning/mappings/:id/replan/execute", handler.ReplanExecute)
	path := fmt.Sprintf("/admin/relay-planning/mappings/%d/replan", mapping.ID)
	send := func(route, body string) *httptest.ResponseRecorder {
		request := httptest.NewRequest(http.MethodPost, route, strings.NewReader(body))
		request.Header.Set("Content-Type", "application/json")
		response := httptest.NewRecorder()
		router.ServeHTTP(response, request)
		return response
	}
	read := func(body string) map[string]any {
		t.Helper()
		response := send(path, body)
		if response.Code != http.StatusOK {
			t.Fatalf("Replan status=%d body=%s", response.Code, response.Body)
		}
		var payload struct{ Data map[string]any }
		if err := json.Unmarshal(response.Body.Bytes(), &payload); err != nil {
			t.Fatal(err)
		}
		delete(payload.Data, "generated_at")
		return payload.Data
	}

	crossMapping := fmt.Sprintf(`"selected_user_ids":[%d,%d],"assignments":[{"index":0,"target_group_id":101,"user_ids":[%d,%d]}],"member_actions":{"%d":{"mode":"add_additionally","from_mapping_id":%d}}`,
		alice.ID, bob.ID, alice.ID, bob.ID, bob.ID, neighbor.ID)
	zero := fmt.Sprintf(`"selected_user_ids":[%d],"assignments":[{"index":0,"target_group_id":101,"user_ids":[%d]}]`, alice.ID, alice.ID)
	var fingerprint string
	for _, scenario := range []string{crossMapping, zero} {
		full := read("{" + scenario + "}")
		if len(full["unmanaged_members"].([]any)) != 1 {
			t.Fatal("fixture must include unmanaged Relay usage")
		}
		if full["candidates"].([]any)[0].(map[string]any)["global_token_rank"] == float64(0) {
			t.Fatal("default Replan must still provide global ranking")
		}
		batchBefore, trendBefore, groupBefore := provider.batchCalls.Load(), provider.trendCalls.Load(), provider.groupCalls.Load()
		projected := read(`{"omit_global_rank":true,` + scenario + "}")
		if projected["global_rank_omitted"] != true || provider.batchCalls.Load() != batchBefore ||
			provider.trendCalls.Load() != trendBefore || provider.groupCalls.Load() <= groupBefore {
			t.Fatalf("tree read did not omit only global ranking: marker=%v, batch=%d, trend=%d, scoped=%d",
				projected["global_rank_omitted"], provider.batchCalls.Load()-batchBefore,
				provider.trendCalls.Load()-trendBefore, provider.groupCalls.Load()-groupBefore)
		}
		delete(projected, "global_rank_omitted")
		for _, item := range projected["candidates"].([]any) {
			if item.(map[string]any)["global_token_rank"] != float64(0) {
				t.Fatal("omitted ranking must not claim a rank")
			}
			delete(item.(map[string]any), "global_token_rank")
		}
		for _, item := range full["candidates"].([]any) {
			delete(item.(map[string]any), "global_token_rank")
		}
		if !reflect.DeepEqual(projected, full) {
			t.Fatal("only the declared rank projection may differ from full Replan")
		}
		fingerprint = projected["relationship_fingerprint"].(string)
	}

	provider.groupErrors = map[int64]error{42: errors.New("synthetic scoped usage failure")}
	fullFailedUsage := read("{" + zero + "}")
	treeFailedUsage := read(`{"omit_global_rank":true,` + zero + "}")
	failedCandidate := treeFailedUsage["candidates"].([]any)[0].(map[string]any)
	if failedCandidate["usage_known"] != false || failedCandidate["range_cost"] != float64(0) ||
		!reflect.DeepEqual(treeFailedUsage["warnings"], fullFailedUsage["warnings"]) ||
		!strings.Contains(fmt.Sprint(treeFailedUsage["warnings"]), "30-day usage is unknown") {
		t.Fatal("scoped usage failure must keep the unknown-capacity warning")
	}
	provider.groupErrors = map[int64]error{91: errors.New("synthetic unmanaged usage failure")}
	if got := send(path, `{"omit_global_rank":true,`+zero+"}"); got.Code != http.StatusUnprocessableEntity {
		t.Fatalf("unmanaged usage failure must retain its error response, got %d", got.Code)
	}
	provider.groupErrors = nil
	assertFullPreview := func(scenario string) {
		t.Helper()
		full := read("{" + zero + "}")
		batchBefore, trendBefore := provider.batchCalls.Load(), provider.trendCalls.Load()
		requestedProjection := read(`{"omit_global_rank":true,` + zero + "}")
		rank := requestedProjection["candidates"].([]any)[0].(map[string]any)["global_token_rank"]
		batch, trend := provider.batchCalls.Load()-batchBefore, provider.trendCalls.Load()-trendBefore
		if !reflect.DeepEqual(requestedProjection, full) || requestedProjection["global_rank_omitted"] != nil ||
			rank != float64(1) || batch != 1 || trend != 1 {
			t.Errorf("%s must keep the full preview: marker=%v rank=%v batch=%d trend=%d",
				scenario, requestedProjection["global_rank_omitted"], rank, batch, trend)
		}
	}
	client.RelayGroupMapping.UpdateOneID(mapping.ID).SetStatus("needs_retry").SaveX(ctx)
	assertFullPreview("mapping status needs_retry")

	for _, tc := range []struct {
		name  string
		state map[string]map[string]string
	}{
		{"legacy operation status needs_retry", map[string]map[string]string{"operation": {"status": "needs_retry"}}},
		{"legacy step error", map[string]map[string]string{"target:0": {"error": "test failure"}}},
		{"legacy account step failed", map[string]map[string]string{"account:7:101": {"status": "failed"}}},
		{"legacy member subscription failed", map[string]map[string]string{"member:" + strconv.Itoa(alice.ID): {"subscription": "failed"}}},
		{"legacy member source removal failed", map[string]map[string]string{"member:" + strconv.Itoa(alice.ID): {"source_removal": "failed"}}},
		{"legacy member Key binding failed", map[string]map[string]string{"member:" + strconv.Itoa(alice.ID): {"api_keys": "73:failed:bind timeout"}}},
	} {
		client.RelayGroupMapping.UpdateOneID(mapping.ID).SetStatus("active").SetOperationState(tc.state).SaveX(ctx)
		assertFullPreview(tc.name)
	}
	for _, tc := range []struct {
		name  string
		state map[string]map[string]string
	}{
		{"completed legacy metadata", map[string]map[string]string{
			"operation":                        {"status": "active", "intent_hash": "completed-intent"},
			"member:" + strconv.Itoa(alice.ID): {"status": "succeeded", "subscription": "succeeded", "source_removal": "succeeded", "api_keys": "73:succeeded"},
		}},
		{"successful Key binding alone", map[string]map[string]string{
			"member:" + strconv.Itoa(alice.ID): {"api_keys": "73:succeeded"},
		}},
		{"empty operation state", map[string]map[string]string{}},
	} {
		client.RelayGroupMapping.UpdateOneID(mapping.ID).SetOperationState(tc.state).SaveX(ctx)
		batchBefore, trendBefore := provider.batchCalls.Load(), provider.trendCalls.Load()
		if projected := read(`{"omit_global_rank":true,` + zero + "}"); projected["global_rank_omitted"] != true || provider.batchCalls.Load() != batchBefore ||
			provider.trendCalls.Load() != trendBefore {
			t.Errorf("%s must still allow projection", tc.name)
		}
	}

	operation := client.RelationshipOperation.Create().
		SetOperationKey("tree-projection-active-operation").SetProviderID(config.ID).
		SetPlatform("openai").SetLifecycle(relationshipoperation.LifecycleInterrupted).
		SetBaselineSnapshot(map[string]any{}).SetTargetSnapshot(map[string]any{}).
		SetBaselineFingerprint("test-baseline").SetTargetFingerprint("test-target").
		SetSupportedDirections([]string{"resume"}).SetInitiatedByUserID(alice.ID).SaveX(ctx)
	owner := client.RelationshipOperationMapping.Create().SetOperationID(operation.ID).SetMappingID(mapping.ID).
		SetRole(relationshipoperationmapping.RolePrimary).SetBaselineRevision(1).
		SetBaselineSnapshot(map[string]any{}).SaveX(ctx)
	assertFullPreview("active durable ownership")
	client.RelationshipOperationMapping.UpdateOneID(owner.ID).SetActive(false).SaveX(ctx)

	var ownershipReadUnavailable atomic.Bool
	client.RelationshipOperationMapping.Intercept(ent.InterceptFunc(func(next ent.Querier) ent.Querier {
		return ent.QuerierFunc(func(ctx context.Context, query ent.Query) (ent.Value, error) {
			if ownershipReadUnavailable.Load() {
				return nil, errors.New("synthetic ownership read error")
			}
			return next.Query(ctx, query)
		})
	}))
	ownershipReadUnavailable.Store(true)
	assertFullPreview("ownership lookup error")
	ownershipReadUnavailable.Store(false)

	resolved = backing
	fullFallback := read("{" + zero + "}")
	projectedFallback := read(`{"omit_global_rank":true,` + zero + "}")
	if !reflect.DeepEqual(projectedFallback, fullFallback) {
		t.Fatal("unscoped Provider must retain full Replan, including quantity inputs and rank")
	}
	resolved = provider
	provider.batchErr = errors.New("synthetic global usage dependency failure")
	if got := send(path, "{"+zero+"}"); got.Code != http.StatusUnprocessableEntity {
		t.Fatalf("the full preview must still report a failed ranking dependency, got %d", got.Code)
	}
	if got := send(path, `{"omit_global_rank":true,`+zero+"}"); got.Code != http.StatusOK {
		t.Fatalf("the scoped tree preview has no ranking dependency, got %d", got.Code)
	}
	if got := send(path+"/execute", fmt.Sprintf(`{"omit_global_rank":true,"operation_key":"tree-projection-live","expected_relationship_fingerprint":%q,%s}`, fingerprint, zero)); got.Code == http.StatusOK {
		t.Fatal("external projection flag must not change execution's global precheck")
	}
	provider.batchErr = nil
	backing.keys[42] = []relay.APIKey{{ID: 73, UserID: 42, GroupID: 102, Status: "active"}}
	batchBefore := provider.batchCalls.Load()
	execute := send(path+"/execute", fmt.Sprintf(`{"omit_global_rank":true,"operation_key":"tree-projection-live","expected_relationship_fingerprint":%q,%s}`, fingerprint, zero))
	if execute.Code != http.StatusConflict || provider.batchCalls.Load() != batchBefore+1 || !strings.Contains(execute.Body.String(), "API Key relationships changed") ||
		len(backing.assigned) != 0 || len(backing.bound) != 0 {
		t.Fatalf("execute must use complete live precheck and reject stale Key facts before writing, status=%d body=%s", execute.Code, execute.Body)
	}
	// A fully reviewed tree plan never needs the provider-wide ranking. Even
	// with ranking down, execution must still catch changed live Key facts.
	provider.batchErr = errors.New("ranking unavailable")
	review := read(`{"omit_global_rank":true,` + zero + "}")
	body := fmt.Sprintf(`{"omit_global_rank":true,"operation_key":"tree-reviewed","expected_relationship_fingerprint":%q,"expected_effects_fingerprint":%q,%s}`,
		review["relationship_fingerprint"], review["effects_fingerprint"], zero)
	backing.keys[42] = []relay.APIKey{{ID: 73, UserID: 42, GroupID: 101, Status: "active"}}
	batchBefore = provider.batchCalls.Load()
	groupBefore := provider.groupCalls.Load()
	if got := send(path+"/execute", body); got.Code != http.StatusConflict || !strings.Contains(got.Body.String(), "API Key relationships changed") ||
		provider.batchCalls.Load() != batchBefore || provider.groupCalls.Load() <= groupBefore || len(backing.assigned)+len(backing.bound) != 0 {
		t.Fatalf("scoped execution lost live preflight or consulted global rank: status=%d batch=%d body=%s", got.Code, provider.batchCalls.Load()-batchBefore, got.Body)
	}

}
