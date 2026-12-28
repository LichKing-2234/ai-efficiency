package handler

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"reflect"
	"strings"
	"testing"

	"github.com/ai-efficiency/backend/ent/directorydepartment"
	"github.com/ai-efficiency/backend/ent/relationshipoperation"
	"github.com/ai-efficiency/backend/ent/relationshipoperationmapping"
	"github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/relayplanning"
	"github.com/ai-efficiency/backend/internal/testdb"
	"github.com/gin-gonic/gin"
	"go.uber.org/zap"
)

type representativeAccountFixtureProvider struct {
	*relayPlanningSearchProvider
	configurationReads     int
	afterConfigurationRead func()
	afterGroupRead         func()
	loseRenameReceipt      bool
}

func (p *representativeAccountFixtureProvider) GetGroup(_ context.Context, id int64) (*relay.Group, error) {
	for _, group := range p.groups {
		if group.ID == id {
			if p.afterGroupRead != nil {
				p.afterGroupRead()
			}
			return &group, nil
		}
	}
	return nil, nil
}

func (p *representativeAccountFixtureProvider) RenameGroup(_ context.Context, id int64, name string) (*relay.Group, error) {
	for i := range p.groups {
		if p.groups[i].ID == id {
			p.groups[i].Name = name
			p.events = append(p.events, fmt.Sprintf("rename:%d", id))
			if p.loseRenameReceipt {
				return nil, errors.New("synthetic lost rename receipt")
			}
			return &p.groups[i], nil
		}
	}
	return nil, fmt.Errorf("fixture group %d not found", id)
}

func (p *representativeAccountFixtureProvider) ReadAccountConfigurations(context.Context, string) (map[int64]relay.AccountConfigurationRecord, error) {
	p.configurationReads++
	if p.afterConfigurationRead != nil {
		p.afterConfigurationRead()
	}
	return map[int64]relay.AccountConfigurationRecord{
		21: {Configuration: relay.AccountConfiguration{ModelMapping: map[string]string{"public-model": "provider-model"}}},
		22: {Configuration: relay.AccountConfiguration{Extra: map[string]any{"privacy_mode": "training_off"}}},
		23: {Configuration: relay.AccountConfiguration{ModelMapping: map[string]string{"private-model": "private-target"}}},
	}, nil
}

func TestRepresentativeRelayAccountDraftScope(t *testing.T) {
	ctx := context.Background()
	db := testdb.Open(t)
	provider := db.RelayProvider.Create().SetName("provider-alpha").SetDisplayName("Provider Alpha").
		SetBaseURL("https://relay.example.com").SetAdminAPIKey("fixture-admin-secret").SaveX(ctx)
	otherProvider := db.RelayProvider.Create().SetName("provider-beta").SetDisplayName("Provider Beta").
		SetBaseURL("https://other.example.com").SetAdminAPIKey("fixture-other-provider-secret").SaveX(ctx)
	source, run := createRelayPlanningHandlerDirectory(t, ctx, db, "dept-alpha")
	representative := createRelayPlanningDirectoryUser(t, ctx, db, source, run, "dept-alpha", "rep", "rep@example.com", 1)
	member := createRelayPlanningDirectoryUser(t, ctx, db, source, run, "dept-alpha", "member", "member@example.com", 2)
	alpha := db.DirectoryDepartment.Query().Where(directorydepartment.ExternalIDEQ("dept-alpha")).OnlyX(ctx)
	grant := map[string]any{"representative_external_ids": []string{"member-rep"}}
	db.DirectoryDepartment.UpdateOneID(alpha.ID).SetMetadata(grant).SaveX(ctx)
	db.DirectoryDepartment.Create().SetSourceID(source.ID).SetLastSeenRunID(run.ID).
		SetExternalID("dept-child").SetName("Child Department").SetPath("alpha/child").
		SetParentExternalID(alpha.ExternalID).SetEffectiveParentExternalID(alpha.ExternalID).SaveX(ctx)
	createMapping := func(providerID int, dept string, ids ...int64) int {
		return db.RelayGroupMapping.Create().SetProviderID(providerID).SetPlatform("openai").
			SetDepartmentExternalID(dept).SetDepartmentName(dept).SetTemplateGroupID(13).
			SetSourceGroupID(14).SetGroupIds(ids).SaveX(ctx).ID
	}
	mappingID := createMapping(provider.ID, "dept-alpha", 11, 15)
	createMapping(provider.ID, "dept-child", 12)
	createMapping(otherProvider.ID, "dept-child", 11)
	db.RelayGroupMapping.UpdateOneID(mappingID).SetMemberAssignments(map[string]int64{
		fmt.Sprint(representative.ID): 11,
		fmt.Sprint(member.ID):         15,
	}).SaveX(ctx)
	account := func(id int64, name, platform string, groupIDs ...int64) relay.Account {
		relationships := make([]relay.AccountGroupRelationship, 0, len(groupIDs))
		for i, groupID := range groupIDs {
			relationships = append(relationships, relay.AccountGroupRelationship{GroupID: groupID, Priority: i + 1})
		}
		return relay.Account{ID: id, Name: name, Platform: platform, Type: "oauth", GroupRelationships: relationships}
	}
	upstream := &representativeAccountFixtureProvider{relayPlanningSearchProvider: &relayPlanningSearchProvider{
		groups: []relay.Group{
			{ID: 11, Name: "Group Alpha", Platform: "openai", Status: "active"},
			{ID: 12, Name: "Private Child Name", Platform: "openai"},
			{ID: 13, Name: "Template", Platform: "openai"},
			{ID: 14, Name: "Source", Platform: "openai"},
			{ID: 15, Name: "Sibling", Platform: "openai", Status: "active"},
		},
		accounts: []relay.Account{
			account(21, "Owned Account", "openai", 11),
			account(22, "Shared Account", "openai", 12, 11),
			account(23, "Private Child Account", "openai", 12),
			account(24, "Wrong Platform Account", "anthropic", 11),
			account(25, "Sibling Account", "openai", 15),
			account(26, "Unbound Account", "openai"),
		},
	}}
	resolutions := 0
	service := relayplanning.NewService(db, relayPlanningResolverFunc(func(_ context.Context, id int) (relay.Provider, error) {
		resolutions++
		if id != provider.ID {
			t.Fatalf("out-of-scope provider was resolved: %d", id)
		}
		return upstream, nil
	}), nil)

	router := gin.New()
	router.Use(func(c *gin.Context) {
		switch c.GetHeader("X-Fixture-Actor") {
		case "rep":
			c.Set(auth.ContextKeyUser, &auth.UserContext{UserID: representative.ID, Role: "user"})
		case "member":
			c.Set(auth.ContextKeyUser, &auth.UserContext{UserID: member.ID, Role: "user"})
		case "admin":
			c.Set(auth.ContextKeyUser, &auth.UserContext{UserID: member.ID, Role: "admin"})
		}
	})
	registerRepresentativeAccountRoutes(router.Group("/user/relay-accounts"), service, zap.NewNop())
	admin := router.Group("/admin/relay-planning", auth.RequireAdmin())
	admin.GET("/accounts", NewRelayPlanningHandler(service).SearchAccounts)
	admin.POST("/operations/:operation_id/recovery/preview", NewRelayPlanningHandler(service).PreviewRecovery)

	send := func(actor, method, path, body string, status int) string {
		t.Helper()
		request := httptest.NewRequest(method, path, strings.NewReader(body))
		request.Header.Set("X-Fixture-Actor", actor)
		response := httptest.NewRecorder()
		router.ServeHTTP(response, request)
		if response.Code != status {
			t.Fatalf("%s %s as %s = %d, want %d, body: %s", method, path, actor, response.Code, status, response.Body.String())
		}
		return response.Body.String()
	}
	groupURL := func(providerID int, groupID int64, suffix string) string {
		return fmt.Sprintf("/user/relay-accounts/groups/%d%s?provider_id=%d", groupID, suffix, providerID)
	}
	path, draftPath := groupURL(provider.ID, 11, ""), groupURL(provider.ID, 11, "/draft")
	options := send("rep", http.MethodGet, "/user/relay-accounts/options", "", 200)
	if !strings.Contains(options, `"group_id":"11"`) || strings.Contains(options, `"group_id":"12"`) || strings.Contains(options, "fixture-admin-secret") {
		t.Fatalf("bad options: %s", options)
	}
	send("", http.MethodGet, path, "", 401)
	denied := send("member", http.MethodGet, path, "", 403)
	for _, route := range []string{groupURL(provider.ID, 12, ""), groupURL(provider.ID, 13, ""), groupURL(provider.ID, 14, ""), groupURL(otherProvider.ID, 11, "")} {
		if got := send("rep", http.MethodGet, route, "", 403); got != denied {
			t.Fatalf("scope response differed for %s: %s", route, got)
		}
	}
	if resolutions != 0 {
		t.Fatalf("forbidden requests read upstream %d times", resolutions)
	}
	planPath := groupURL(provider.ID, 11, "/plan")
	send("", http.MethodGet, planPath, "", 401)
	send("member", http.MethodGet, planPath, "", 403)
	send("rep", http.MethodGet, groupURL(provider.ID, 12, "/plan"), "", 403)
	send("rep", http.MethodGet, groupURL(otherProvider.ID, 11, "/plan"), "", 403)
	plan := send("rep", http.MethodGet, planPath, "", 200)
	var planningResponse struct {
		Data struct {
			PlannedMembers []struct {
				UserID   int    `json:"user_id"`
				Username string `json:"username"`
			} `json:"planned_members"`
			CreateAPIKeyAccount bool `json:"create_api_key_account"`
		}
	}
	if err := json.Unmarshal([]byte(plan), &planningResponse); err != nil {
		t.Fatal(err)
	}
	if members := planningResponse.Data.PlannedMembers; len(members) != 1 ||
		members[0].UserID != representative.ID || members[0].Username != representative.Username ||
		planningResponse.Data.CreateAPIKeyAccount || strings.Contains(plan, "rep@example.com") {
		t.Fatalf("unexpected planning projection: %s", plan)
	}
	readPool := func() relayplanning.RepresentativeAccountPool {
		t.Helper()
		body := send("rep", http.MethodGet, path, "", 200)
		for _, forbidden := range []string{"Private Child", "Wrong Platform", "Unbound", "group_relationships", "fixture-admin-secret", "credentials"} {
			if strings.Contains(body, forbidden) {
				t.Fatalf("response leaks %q: %s", forbidden, body)
			}
		}
		var result struct {
			Data relayplanning.RepresentativeAccountPool
		}
		if err := json.Unmarshal([]byte(body), &result); err != nil {
			t.Fatal(err)
		}
		return result.Data
	}
	pool := readPool()
	if !pool.Editable || len(pool.Accounts) != 3 || pool.GroupName != "Group Alpha" {
		t.Fatalf("unexpected pool: %+v", pool)
	}
	detail := func(id int64) string {
		return groupURL(provider.ID, 11, fmt.Sprintf("/accounts/%d", id))
	}
	if result := send("rep", http.MethodGet, detail(22), "", 200); !strings.Contains(result, "training_off") ||
		strings.Contains(result, "Private Child") || strings.Contains(result, "private-model") {
		t.Fatalf("shared account detail is incorrectly scoped: %s", result)
	}
	send("rep", http.MethodGet, detail(23), "", 403)
	send("rep", http.MethodGet, detail(25), "", 403)
	if upstream.configurationReads != 1 {
		t.Fatalf("unauthorized account detail read upstream configuration: %d", upstream.configurationReads)
	}
	upstream.afterConfigurationRead = func() {
		upstream.accounts[0] = account(21, "Now Private Account", "openai", 12)
	}
	if result := send("rep", http.MethodGet, detail(21), "", 403); strings.Contains(result, "public-model") {
		t.Fatalf("detail response returned configuration after the account moved: %s", result)
	}
	upstream.afterConfigurationRead = nil
	upstream.accounts[0] = account(21, "Owned Account", "openai", 11)
	draft := func(ids string) string {
		return fmt.Sprintf(`{"revision":%q,"account_ids":%s}`, pool.Revision.Format("2006-01-02T15:04:05.999999999Z07:00"), ids)
	}
	send("rep", http.MethodPut, draftPath, draft("[21,23]"), 403)
	send("rep", http.MethodPut, draftPath, draft("[21,24]"), 403)
	send("rep", http.MethodPut, draftPath, draft("[21,21]"), 400)
	send("rep", http.MethodPut, draftPath, draft("null"), 400)
	send("rep", http.MethodPut, draftPath, strings.TrimSuffix(draft("[21]"), "}")+`,"group_id":"12"}`, 400)
	send("rep", http.MethodPut, groupURL(provider.ID, 12, "/draft"), draft("[21]"), 403)
	send("member", http.MethodPut, draftPath, draft("[21]"), 403)
	if row := db.RelayGroupMapping.GetX(ctx, mappingID); row.AccountManagementInitialized {
		t.Fatal("rejected batch modified the mapping")
	}
	send("rep", http.MethodPut, draftPath, draft("[22,25]"), 204)
	row := db.RelayGroupMapping.GetX(ctx, mappingID)
	if got, want := row.DesiredAccounts, (map[string][]map[string]int64{
		"11": {{"account_id": 22, "priority": 1}, {"account_id": 25, "priority": 1}},
		"15": {{"account_id": 25, "priority": 1}},
	}); !reflect.DeepEqual(got, want) {
		t.Fatalf("draft persisted %+v, want %+v", got, want)
	}
	if len(upstream.events) != 0 {
		t.Fatalf("saving the draft invoked Relay writes: %v", upstream.events)
	}
	send("rep", http.MethodPut, draftPath, draft("[21]"), 409)
	pool = readPool()
	for _, item := range pool.Accounts {
		if item.Desired != (item.ID == 22 || item.ID == 25) {
			t.Fatalf("read-back returned incorrect selection: %+v", item)
		}
	}

	// A formerly accessible account moving to another group is no longer a
	// valid selection even with the same draft revision.
	upstream.accounts[0] = account(21, "Now Private Account", "openai", 12)
	send("rep", http.MethodPut, draftPath, draft("[21]"), 403)
	upstream.accountError = errors.New("upstream diagnostic: private-provider-data")
	hiddenError := send("rep", http.MethodGet, path, "", 502)
	if strings.Contains(hiddenError, "private-provider-data") {
		t.Fatalf("leaked upstream diagnostic: %s", hiddenError)
	}
	upstream.accountError = nil

	db.DirectoryDepartment.UpdateOneID(alpha.ID).SetMetadata(map[string]any{}).SaveX(ctx)
	send("rep", http.MethodGet, path, "", 403)
	send("rep", http.MethodGet, planPath, "", 403)
	send("rep", http.MethodPut, draftPath, draft("[22]"), 403)
	if result := send("rep", http.MethodGet, "/user/relay-accounts/options", "", 200); !strings.Contains(result, `"data":[]`) {
		t.Fatalf("revoked representative has group options: %s", result)
	}

	adminPath := fmt.Sprintf("/admin/relay-planning/accounts?provider_id=%d&platform=openai", provider.ID)
	send("rep", http.MethodGet, adminPath, "", 403)
	if result := send("admin", http.MethodGet, adminPath, "", 200); !strings.Contains(result, "Private Child Account") {
		t.Fatalf("admin account search changed: %s", result)
	}

	db.DirectoryDepartment.UpdateOneID(alpha.ID).SetMetadata(grant).SaveX(ctx)
	beforeRename := db.RelayGroupMapping.GetX(ctx, mappingID)
	previewPath := groupURL(provider.ID, 11, "/plan/rename/preview")
	confirmPath := groupURL(provider.ID, 11, "/plan/rename/confirm")
	preview := func(name string) relayplanning.RepresentativeGroupRenamePreview {
		t.Helper()
		body := send("rep", http.MethodPost, previewPath, fmt.Sprintf(`{"name":%q}`, name), 200)
		var reply struct {
			Data relayplanning.RepresentativeGroupRenamePreview
		}
		if err := json.Unmarshal([]byte(body), &reply); err != nil {
			t.Fatal(err)
		}
		return reply.Data
	}
	confirm := func(review relayplanning.RepresentativeGroupRenamePreview, operationKey string, expected int) {
		t.Helper()
		send("rep", http.MethodPost, confirmPath,
			fmt.Sprintf(`{"name":%q,"fingerprint":%q,"operation_key":%q}`, review.NewName, review.Fingerprint, operationKey), expected)
	}
	send("member", http.MethodPost, previewPath, `{"name":"Reviewed Alpha"}`, 403)
	send("rep", http.MethodPost, groupURL(provider.ID, 12, "/plan/rename/preview"), `{"name":"Reviewed Child"}`, 403)
	send("rep", http.MethodPost, previewPath, `{"name":"Sibling"}`, 400)
	review := preview("Reviewed Alpha")
	if review.GroupID != 11 || review.CurrentName != "Group Alpha" || review.Fingerprint == "" || len(upstream.events) != 0 {
		t.Fatalf("invalid or mutating rename preview: %+v %v", review, upstream.events)
	}
	forged := fmt.Sprintf(`{"name":%q,"fingerprint":%q,"operation_key":"outside-group-confirm"}`, review.NewName, review.Fingerprint)
	send("member", http.MethodPost, confirmPath, forged, 403)
	send("rep", http.MethodPost, groupURL(provider.ID, 12, "/plan/rename/confirm"), forged, 403)
	send("rep", http.MethodPost, groupURL(otherProvider.ID, 11, "/plan/rename/confirm"), forged, 403)
	upstream.groups[0].Name = "External Alpha"
	confirm(review, "stale-group-name-preview", 409)
	if len(upstream.events) != 0 {
		t.Fatalf("stale rename wrote to Relay: %v", upstream.events)
	}
	review = preview("Reviewed Alpha")
	upstream.afterGroupRead = func() {
		db.DirectoryDepartment.UpdateOneID(alpha.ID).SetMetadata(map[string]any{}).SaveX(ctx)
	}
	confirm(review, "revoked-group-name-confirm", 403)
	upstream.afterGroupRead = nil
	if len(upstream.events) != 0 || db.RelationshipOperationMapping.Query().Where(relationshipoperationmapping.ActiveEQ(true)).ExistX(ctx) {
		t.Fatalf("pre-dispatch revocation wrote to Relay or left ownership: %v", upstream.events)
	}
	db.DirectoryDepartment.UpdateOneID(alpha.ID).SetMetadata(grant).SaveX(ctx)
	review = preview("Reviewed Alpha")
	confirm(review, "owned-group-name-confirm", 200)
	if !reflect.DeepEqual(upstream.events, []string{"rename:11"}) ||
		upstream.groups[0].Name != "Reviewed Alpha" || upstream.groups[1].Name != "Private Child Name" ||
		upstream.groups[4].Name != "Sibling" {
		t.Fatalf("rename affected the wrong Relay target: %+v %v", upstream.groups, upstream.events)
	}

	review = preview("Interrupted Alpha")
	upstream.loseRenameReceipt = true
	confirm(review, "lost-group-name-confirm", 502)
	upstream.loseRenameReceipt = false
	pending := db.RelationshipOperation.Query().Where(relationshipoperation.LifecycleEQ(relationshipoperation.LifecycleInterrupted)).OnlyX(ctx)
	recoveryPath := fmt.Sprintf("/admin/relay-planning/operations/%d/recovery/preview", pending.ID)
	send("rep", http.MethodPost, recoveryPath, `{"direction":"resume"}`, 403)
	db.RelayProvider.UpdateOneID(provider.ID).AddConfigurationVersion(1).SaveX(ctx)
	var staleProvider *relayplanning.StaleRecoveryError
	if _, err := service.PreviewRecovery(ctx, pending.ID, relayplanning.RecoveryResume); !errors.As(err, &staleProvider) {
		t.Fatalf("recovery accepted changed provider configuration: %v", err)
	}
	db.RelayProvider.UpdateOneID(provider.ID).SetConfigurationVersion(provider.ConfigurationVersion).SaveX(ctx)
	upstream.groups[0].Name = "Another Alpha"
	blocked, err := service.PreviewRecovery(ctx, pending.ID, relayplanning.RecoveryResume)
	if err != nil || blocked.ExternalBlocker == nil {
		t.Fatalf("recovery allowed overwriting a different live name: %+v %v", blocked, err)
	}
	upstream.groups[0].Name = "Interrupted Alpha"
	recovery, err := service.PreviewRecovery(ctx, pending.ID, relayplanning.RecoveryResume)
	if err != nil || recovery.ExternalBlocker != nil {
		t.Fatalf("recovery could not verify the observed rename: %+v %v", recovery, err)
	}
	if _, err := service.ConfirmRecovery(ctx, relayplanning.RecoveryConfirmRequest{
		OperationID: pending.ID, Direction: relayplanning.RecoveryResume, InitiatedByUserID: member.ID,
		ExpectedBaselineRevisions: recovery.BaselineRevisions, ExpectedRelationshipFingerprint: recovery.RelationshipFingerprint,
	}); err != nil {
		t.Fatal(err)
	}
	afterRename := db.RelayGroupMapping.GetX(ctx, mappingID)
	if !reflect.DeepEqual(upstream.events, []string{"rename:11", "rename:11"}) ||
		!reflect.DeepEqual(beforeRename.MemberAssignments, afterRename.MemberAssignments) ||
		!reflect.DeepEqual(beforeRename.DesiredAccounts, afterRename.DesiredAccounts) ||
		!reflect.DeepEqual(beforeRename.GroupIds, afterRename.GroupIds) ||
		beforeRename.BaselineRevision != afterRename.BaselineRevision {
		t.Fatalf("rename or recovery replayed writes or promoted unrelated mapping changes: %v", upstream.events)
	}
}
