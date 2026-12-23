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
	account := func(id int64, name, platform string, groupIDs ...int64) relay.Account {
		relationships := make([]relay.AccountGroupRelationship, 0, len(groupIDs))
		for i, groupID := range groupIDs {
			relationships = append(relationships, relay.AccountGroupRelationship{GroupID: groupID, Priority: i + 1})
		}
		return relay.Account{ID: id, Name: name, Platform: platform, Type: "oauth", GroupRelationships: relationships}
	}
	upstream := &representativeAccountFixtureProvider{relayPlanningSearchProvider: &relayPlanningSearchProvider{
		groups: []relay.Group{
			{ID: 11, Name: "Group Alpha", Platform: "openai"},
			{ID: 12, Name: "Private Child Name", Platform: "openai"},
			{ID: 13, Name: "Template", Platform: "openai"},
			{ID: 14, Name: "Source", Platform: "openai"},
			{ID: 15, Name: "Sibling", Platform: "openai"},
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
	send("rep", http.MethodPut, draftPath, draft("[22]"), 403)
	if result := send("rep", http.MethodGet, "/user/relay-accounts/options", "", 200); !strings.Contains(result, `"data":[]`) {
		t.Fatalf("revoked representative has group options: %s", result)
	}

	adminPath := fmt.Sprintf("/admin/relay-planning/accounts?provider_id=%d&platform=openai", provider.ID)
	send("rep", http.MethodGet, adminPath, "", 403)
	if result := send("admin", http.MethodGet, adminPath, "", 200); !strings.Contains(result, "Private Child Account") {
		t.Fatalf("admin account search changed: %s", result)
	}
}
