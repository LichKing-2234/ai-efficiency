package handler

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"reflect"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/ent/directorydepartment"
	"github.com/ai-efficiency/backend/ent/relationshipoperationmapping"
	"github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/relayplanning"
	"github.com/ai-efficiency/backend/internal/testdb"
	"github.com/gin-gonic/gin"
	"go.uber.org/zap"
)

func TestRepresentativeAccountPoolReviewRequiresAdministrator(t *testing.T) {
	ctx := context.Background()
	db := testdb.Open(t)
	source, run := createRelayPlanningHandlerDirectory(t, ctx, db, "dept-alpha")
	alpha := db.DirectoryDepartment.Query().Where(directorydepartment.ExternalIDEQ("dept-alpha")).OnlyX(ctx)
	beta := db.DirectoryDepartment.Create().SetSourceID(source.ID).SetLastSeenRunID(run.ID).
		SetExternalID("dept-beta").SetName("Department Beta").SetPath("beta").SaveX(ctx)
	both := createRelayPlanningDirectoryUser(t, ctx, db, source, run, "dept-alpha", "both", "both@example.com", 101)
	onlyAlpha := createRelayPlanningDirectoryUser(t, ctx, db, source, run, "dept-alpha", "alpha", "alpha@example.com", 102)
	onlyBeta := createRelayPlanningDirectoryUser(t, ctx, db, source, run, "dept-beta", "beta", "beta@example.com", 103)
	setGrant := func(dept int, users ...string) {
		t.Helper()
		db.DirectoryDepartment.UpdateOneID(dept).SetMetadata(map[string]any{"representative_external_ids": users}).SaveX(ctx)
	}
	setGrant(alpha.ID, "member-both", "member-alpha")
	setGrant(beta.ID, "member-both", "member-beta")

	facts := &scopedPoolRelayFixture{scopedRelayWriteFixture: &scopedRelayWriteFixture{
		groups: []relay.Group{
			{ID: 11, Name: "Group Alpha", Platform: "openai", Status: "active"},
			{ID: 12, Name: "Group Beta", Platform: "openai", Status: "active"},
		},
	}}
	server := httptest.NewTLSServer(facts)
	t.Cleanup(server.Close)
	provider := db.RelayProvider.Create().SetName("provider-alpha").SetDisplayName("Provider Alpha").
		SetBaseURL(server.URL).SetAdminAPIKey("fixture-general-key").SaveX(ctx)
	for _, group := range []struct {
		dept string
		id   int64
	}{{"dept-alpha", 11}, {"dept-beta", 12}} {
		db.RelayGroupMapping.Create().SetProviderID(provider.ID).SetPlatform("openai").
			SetDepartmentExternalID(group.dept).SetDepartmentName(group.dept).SetTemplateGroupID(13).SetGroupIds([]int64{group.id}).SaveX(ctx)
	}
	path := filepath.Join(t.TempDir(), "pool-enrollment.json")
	config, err := json.Marshal([]any{map[string]any{
		"provider_id": provider.ID, "origin": server.URL, "platform": "openai", "group_ids": []int64{11, 12}, "pool_key": fixturePoolKey,
	}})
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, config, 0o600); err != nil {
		t.Fatal(err)
	}
	writers, err := relay.LoadScopedAccountWriters(path, server.Client())
	if err != nil {
		t.Fatal(err)
	}
	service := relayplanning.NewService(db, relayPlanningResolverFunc(func(context.Context, int) (relay.Provider, error) {
		return facts, nil
	}), nil).WithRepresentativeAccountWriters(writers)

	router := gin.New()
	router.Use(func(c *gin.Context) {
		actors := map[string]int{"both": both.ID, "alpha": onlyAlpha.ID, "beta": onlyBeta.ID}
		if id := actors[c.GetHeader("X-Fixture-Actor")]; id != 0 {
			c.Set(auth.ContextKeyUser, &auth.UserContext{UserID: id, Role: "user"})
		}
	})
	registerRepresentativeAccountRoutes(router.Group("/user/relay-accounts"), service, zap.NewNop())

	tokens := map[string]string{}
	send := func(actor string, group int64, action string, input any, status int) []byte {
		t.Helper()
		encoded, err := json.Marshal(input)
		if err != nil {
			t.Fatal(err)
		}
		method := http.MethodPost
		if action == "" || strings.HasPrefix(action, "/pool/operations/") {
			method = http.MethodGet
		}
		url := fmt.Sprintf("/user/relay-accounts/groups/%d%s?provider_id=%d", group, action, provider.ID)
		request := httptest.NewRequest(method, url, strings.NewReader(string(encoded)))
		request.Header.Set("X-Fixture-Actor", actor)
		if token := tokens[actor]; token != "" {
			request.Header.Set("Authorization", "Bearer "+token)
		}
		response := httptest.NewRecorder()
		router.ServeHTTP(response, request)
		if response.Code != status {
			t.Fatalf("%s %s as %s = %d, want %d: %s", method, url, actor, response.Code, status, response.Body.String())
		}
		return response.Body.Bytes()
	}
	preview := func(actor string, group int64, edits []relayplanning.RepresentativePoolChange) relayplanning.RepresentativePoolReview {
		t.Helper()
		raw := send(actor, group, "/pool/preview", map[string]any{"changes": edits}, http.StatusOK)
		var result struct {
			Data relayplanning.RepresentativePoolPreview
		}
		if err := json.Unmarshal(raw, &result); err != nil || result.Data.Binding == "" || len(result.Data.Changes) != len(edits) {
			t.Fatalf("invalid preview: %s, %v", raw, err)
		}
		return result.Data.RepresentativePoolReview
	}
	confirm := func(actor string, group int64, edits []relayplanning.RepresentativePoolChange, review relayplanning.RepresentativePoolReview, status int) []byte {
		t.Helper()
		return send(actor, group, "/pool/confirm", map[string]any{"changes": edits, "review": review}, status)
	}
	patch := func(accountID, groupID int64, priority int) relayplanning.RepresentativePoolChange {
		return relayplanning.RepresentativePoolChange{AccountID: accountID, GroupID: groupID, Priority: &priority}
	}
	move := []relayplanning.RepresentativePoolChange{{AccountID: 21, GroupID: 11, Remove: true}, patch(21, 12, 3)}
	local := []relayplanning.RepresentativePoolChange{patch(22, 11, 4)}
	mixed := append(slices.Clone(move), local...)
	relations := func() map[int64][]relay.AccountGroupRelationship {
		t.Helper()
		rows, _ := facts.ListAccountsForPlatform(ctx, "openai")
		result := make(map[int64][]relay.AccountGroupRelationship)
		for _, row := range rows {
			result[row.ID] = row.GroupRelationships
		}
		return result
	}
	reset := func(t *testing.T) {
		t.Helper()
		facts.mu.Lock()
		defer facts.mu.Unlock()
		facts.received = 0
		facts.unavailable = false
		facts.accounts = map[int64]relay.Account{}
		for id, links := range map[int64][]relay.AccountGroupRelationship{
			21: {{GroupID: 11, Priority: 1}}, 22: {{GroupID: 11, Priority: 2}, {GroupID: 12, Priority: 8}},
			23: {{GroupID: 11, Priority: 5}},
		} {
			facts.accounts[id] = relay.Account{ID: id, Name: fmt.Sprintf("Account %d", id), Platform: "openai",
				GroupRelationships: links, RelationshipPrioritiesKnown: true}
		}
	}
	noWrites := func(t *testing.T, before map[int64][]relay.AccountGroupRelationship) {
		t.Helper()
		if facts.received != 0 || !reflect.DeepEqual(before, relations()) {
			t.Fatalf("unexpected write: received=%d, accounts=%v", facts.received, relations())
		}
	}

	t.Run("local review leaves other group facts out of the response", func(t *testing.T) {
		reset(t)
		before := relations()
		screen := send("alpha", 11, "", nil, http.StatusOK)
		if !strings.Contains(string(screen), `"preview_account_pool":true`) || strings.Contains(string(screen), "Group Beta") {
			t.Fatalf("unexpected scoped pool: %s", screen)
		}
		raw := send("alpha", 11, "/pool/preview", map[string]any{"changes": local}, http.StatusOK)
		if strings.Contains(string(raw), "Group Beta") || !strings.Contains(string(raw), `"before":2,"after":4`) {
			t.Fatalf("unexpected local review: %s", raw)
		}
		noWrites(t, before)
	})
	t.Run("one group and two group reviews both require administrator confirmation", func(t *testing.T) {
		reset(t)
		before := relations()
		for _, test := range []struct {
			actor   string
			changes []relayplanning.RepresentativePoolChange
		}{{"alpha", local}, {"both", mixed}} {
			raw := confirm(test.actor, 11, test.changes, preview(test.actor, 11, test.changes), http.StatusServiceUnavailable)
			if !strings.Contains(string(raw), `"reason":"administrator_review_required"`) {
				t.Fatalf("missing reason for %s: %s", test.actor, raw)
			}
		}
		noWrites(t, before)
	})
	for _, item := range []struct {
		actor          string
		group, missing int64
	}{{"alpha", 11, 12}, {"beta", 12, 11}} {
		t.Run("missing "+item.actor, func(t *testing.T) {
			reset(t)
			before := relations()
			raw := send(item.actor, item.group, "/pool/preview", map[string]any{"changes": mixed}, http.StatusForbidden)
			if !strings.Contains(string(raw), fmt.Sprintf(`"group_ids":["%d"]`, item.missing)) || strings.Contains(string(raw), "Group ") {
				t.Fatalf("unsafe or missing denial details: %s", raw)
			}
			noWrites(t, before)
		})
	}
	t.Run("grant revoked before confirmation", func(t *testing.T) {
		reset(t)
		before := relations()
		review := preview("both", 11, mixed)
		setGrant(beta.ID, "member-beta")
		t.Cleanup(func() { setGrant(beta.ID, "member-both", "member-beta") })
		raw := confirm("both", 11, mixed, review, http.StatusForbidden)
		if !strings.Contains(string(raw), `"group_ids":["12"]`) {
			t.Fatalf("missing current grant denial: %s", raw)
		}
		noWrites(t, before)
	})
	t.Run("expired and altered review cannot write", func(t *testing.T) {
		reset(t)
		before := relations()
		review := preview("alpha", 11, local)
		confirm("alpha", 11, []relayplanning.RepresentativePoolChange{patch(22, 11, 5)}, review, http.StatusConflict)
		review.ExpiresAt = review.ExpiresAt.Add(-10 * time.Minute)
		confirm("alpha", 11, local, review, http.StatusConflict)
		noWrites(t, before)
	})
	t.Run("legacy capability and ungrouped edits fail closed", func(t *testing.T) {
		reset(t)
		before := relations()
		send("alpha", 11, "/pool/preview", map[string]any{"changes": []relayplanning.RepresentativePoolChange{
			{AccountID: 21, GroupID: 11, Remove: true},
		}}, http.StatusConflict)
		facts.unavailable = true
		send("alpha", 11, "/pool/preview", map[string]any{"changes": local}, http.StatusServiceUnavailable)
		noWrites(t, before)
	})
	t.Run("opted-in admission has one source and one durable dispatch", func(t *testing.T) {
		reset(t)
		facts.admission = true
		facts.receipts = map[string]bool{}
		config, err := json.Marshal([]any{map[string]any{
			"provider_id": provider.ID, "origin": server.URL, "platform": "openai", "group_ids": []int64{11, 12},
			"pool_key": fixturePoolKey, "pool_submit_enabled": true,
		}})
		if err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(path, config, 0o600); err != nil {
			t.Fatal(err)
		}
		writers, err := relay.LoadScopedAccountWriters(path, server.Client())
		if err != nil {
			t.Fatal(err)
		}
		realAdapter := relay.NewSub2apiProvider(server.Client(), server.URL, "fixture-general-key", "", zap.NewNop())
		service := relayplanning.NewService(db, relayPlanningResolverFunc(func(context.Context, int) (relay.Provider, error) {
			return realAdapter, nil
		}), nil).WithRepresentativeAccountWriters(writers)
		newRouter := gin.New()
		sessionAuth := auth.NewService(db, "synthetic-account-pool-session-key-1234", 3600, 7200, zap.NewNop())
		for name, id := range map[string]int{"both": both.ID, "alpha": onlyAlpha.ID, "beta": onlyBeta.ID} {
			pair, err := sessionAuth.GenerateTokenPairForUser(&auth.UserInfo{ID: id, Username: name, Role: "user"})
			if err != nil {
				t.Fatal(err)
			}
			tokens[name] = pair.AccessToken
		}
		newRouter.Use(auth.RequireAuth(sessionAuth))
		revokeBeforeAdmission := false
		newRouter.Use(func(c *gin.Context) {
			if revokeBeforeAdmission {
				revokeBeforeAdmission = false
				actor := auth.GetUserContext(c)
				if err := sessionAuth.RevokeUserTokens(c.Request.Context(), actor.UserID, time.Now()); err != nil {
					t.Errorf("revoke the synthetic session: %v", err)
				}
			}
		})
		registerRepresentativeAccountRoutes(newRouter.Group("/user/relay-accounts"), service, zap.NewNop())
		router = newRouter

		localReview := preview("alpha", 11, local)
		directoryWrite, err := db.Tx(ctx)
		if err != nil {
			t.Fatal(err)
		}
		defer directoryWrite.Rollback()
		directoryWrite.DirectorySource.UpdateOneID(source.ID).SetName("Fixture publication").SaveX(ctx)
		confirm("alpha", 11, local, localReview, http.StatusConflict)
		if facts.received != 0 {
			t.Fatal("busy Directory authority dispatched")
		}
		if err := directoryWrite.Rollback(); err != nil {
			t.Fatal(err)
		}
		confirm("alpha", 11, local, localReview, http.StatusNoContent)
		if got := relations()[22]; len(got) != 2 || got[0].Priority != 4 || got[1].Priority != 8 {
			t.Fatalf("local edit changed other groups: %v", got)
		}

		crossReview := preview("both", 11, move)
		setGrant(beta.ID, "member-beta")
		confirm("both", 11, move, crossReview, http.StatusForbidden)
		if facts.received != 1 {
			t.Fatal("revoked review dispatched")
		}
		setGrant(beta.ID, "member-both", "member-beta")
		revokeBeforeAdmission = true
		raw := confirm("both", 11, move, crossReview, http.StatusForbidden)
		if !strings.Contains(string(raw), `"reason":"session_revoked"`) || facts.received != 1 {
			t.Fatalf("revoked session reached dispatch or lacks denial reason: %s", raw)
		}
		db.User.UpdateOneID(both.ID).ClearTokenValidAfter().SaveX(ctx)
		facts.dropHeader = true
		raw = confirm("both", 11, move, crossReview, http.StatusServiceUnavailable)
		if !strings.Contains(string(raw), `"reason":"authority"`) {
			t.Fatalf("missing data source rejection: %s", raw)
		}
		if facts.received != 1 {
			t.Fatal("unverified Relay source dispatched")
		}
		facts.dropHeader = false

		crossReview = preview("both", 11, move)
		facts.unknownResponse = true
		confirm("both", 11, move, crossReview, http.StatusBadGateway)
		if facts.received != 2 {
			t.Fatalf("expected exactly one admitted cross-group write: %d", facts.received)
		}
		active := db.RelationshipOperationMapping.Query().Where(relationshipoperationmapping.ActiveEQ(true)).CountX(ctx)
		if active != 2 {
			t.Fatalf("unknown receipt released affected Mappings: %d", active)
		}
		page := send("both", 11, "", nil, http.StatusOK)
		if !strings.Contains(string(page), fmt.Sprintf(`"pending_pool_operation":%q`, crossReview.OperationKey)) {
			t.Fatalf("scope did not expose its own verification action: %s", page)
		}
		statusPath := "/pool/operations/" + crossReview.OperationKey
		raw = send("both", 11, statusPath, nil, http.StatusOK)
		if !strings.Contains(string(raw), `"status":"unknown"`) {
			t.Fatalf("missing unknown status: %s", raw)
		}
		confirm("both", 11, move, crossReview, http.StatusConflict)
		facts.showReceipts = true
		raw = send("both", 11, statusPath, nil, http.StatusOK)
		if !strings.Contains(string(raw), `"status":"committed"`) ||
			db.RelationshipOperationMapping.Query().Where(relationshipoperationmapping.ActiveEQ(true)).CountX(ctx) != 0 {
			t.Fatalf("exact committed receipt did not settle both Mappings: %s", raw)
		}
		if got := relations()[21]; !reflect.DeepEqual(got, []relay.AccountGroupRelationship{{GroupID: 12, Priority: 3}}) || facts.received != 2 {
			t.Fatalf("the status check replayed or lost the move: %v, requests=%d", got, facts.received)
		}
	})

}

const fixturePoolKey = "adm_sc_abcdef0123456789abcdef01_0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"

type scopedPoolRelayFixture struct {
	*scopedRelayWriteFixture
	unavailable     bool
	admission       bool
	dropHeader      bool
	unknownResponse bool
	showReceipts    bool
	receipts        map[string]bool
}

func (f *scopedPoolRelayFixture) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	f.mu.Lock()
	defer f.mu.Unlock()
	w.Header().Set("Content-Type", "application/json")
	const authority = "synthetic-pool-authority"
	data := func(value any) {
		_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": value})
	}
	const poolPrefix = "/api/v1/admin/accounts/group-relationships"
	if r.Method == http.MethodGet && r.URL.Path == poolPrefix+"/capability" && !f.unavailable && r.Header.Get("X-API-Key") == fixturePoolKey {
		data(map[string]any{"version": 1, "local_subscription_guard": true, "authority_id": authority})
		return
	}
	if !f.admission {
		if r.Method == http.MethodPost {
			f.received++
		}
		w.WriteHeader(http.StatusNotFound)
		fmt.Fprint(w, `{"code":404}`)
		return
	}
	expected := r.Header.Get("X-Relay-Authority-ID")
	if (expected != "" || strings.HasPrefix(r.URL.Path, poolPrefix)) && expected != authority {
		w.WriteHeader(http.StatusConflict)
		fmt.Fprint(w, `{"code":409,"reason":"ACCOUNT_POOL_AUTHORITY_MISMATCH"}`)
		return
	}
	if expected == authority && !f.dropHeader {
		w.Header().Set("X-Relay-Authority-ID", authority)
	}
	switch {
	case r.Method == http.MethodGet && r.URL.Path == "/api/v1/admin/groups":
		data(map[string]any{"items": f.groups, "page": 1, "pages": 1})
	case r.Method == http.MethodGet && r.URL.Path == "/api/v1/admin/accounts":
		accounts := make([]map[string]any, 0, len(f.accounts))
		for _, account := range f.accounts {
			accounts = append(accounts, map[string]any{"id": account.ID, "name": account.Name, "platform": account.Platform,
				"type": "apikey", "account_groups": account.GroupRelationships})
		}
		data(map[string]any{"items": accounts, "page": 1, "pages": 1})
	case r.Method == http.MethodPost && r.URL.Path == poolPrefix+"/batch" && r.Header.Get("X-API-Key") == fixturePoolKey:
		f.received++
		var batch relay.ScopedAccountPoolBatch
		if json.NewDecoder(r.Body).Decode(&batch) != nil || batch.AuthorityID != authority {
			w.WriteHeader(http.StatusUnprocessableEntity)
			fmt.Fprint(w, `{"code":422,"reason":"ACCOUNT_POOL_INVALID"}`)
			return
		}
		for _, change := range batch.Accounts {
			account := f.accounts[change.AccountID]
			for _, edit := range change.Edits {
				account.GroupRelationships = slices.DeleteFunc(account.GroupRelationships, func(link relay.AccountGroupRelationship) bool {
					return link.GroupID == edit.GroupID
				})
				if edit.Priority != nil {
					account.GroupRelationships = append(account.GroupRelationships, relay.AccountGroupRelationship{GroupID: edit.GroupID, Priority: *edit.Priority})
				}
			}
			slices.SortFunc(account.GroupRelationships, func(a, b relay.AccountGroupRelationship) int { return int(a.GroupID - b.GroupID) })
			f.accounts[account.ID] = account
		}
		f.receipts[batch.OperationKey] = true
		if f.unknownResponse {
			w.WriteHeader(http.StatusBadGateway)
			fmt.Fprint(w, `{"code":502}`)
			return
		}
		data(map[string]any{"operation_key": batch.OperationKey, "authority_id": authority})
	case r.Method == http.MethodGet && strings.HasPrefix(r.URL.Path, poolPrefix+"/operations/") && r.Header.Get("X-API-Key") == fixturePoolKey:
		key := strings.TrimPrefix(r.URL.Path, poolPrefix+"/operations/")
		if f.showReceipts && f.receipts[key] {
			data(map[string]any{"status": "committed", "operation_key": key, "authority_id": authority})
			return
		}
		w.WriteHeader(http.StatusNotFound)
		fmt.Fprint(w, `{"code":404,"reason":"ACCOUNT_POOL_RECEIPT_UNKNOWN"}`)
	default:
		w.WriteHeader(http.StatusNotFound)
		fmt.Fprint(w, `{"code":404}`)
	}
}
