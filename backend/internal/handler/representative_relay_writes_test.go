package handler

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync"
	"testing"

	"github.com/ai-efficiency/backend/ent/directorydepartment"
	"github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/relayplanning"
	"github.com/ai-efficiency/backend/internal/testdb"
	"github.com/gin-gonic/gin"
	"go.uber.org/zap"
)

type scopedRelayWriteFixture struct {
	relay.Provider
	mu         sync.Mutex
	groups     []relay.Group
	accounts   map[int64]relay.Account
	received   int
	before     func(*scopedRelayWriteFixture)
	rejectName string
}

func (f *scopedRelayWriteFixture) ListPlatformGroups(context.Context) ([]relay.Group, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	return slices.Clone(f.groups), nil
}

func (f *scopedRelayWriteFixture) ListAccountsForPlatform(context.Context, string) ([]relay.Account, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	items := []relay.Account{}
	for _, account := range f.accounts {
		account.GroupRelationships = slices.Clone(account.GroupRelationships)
		items = append(items, account)
	}
	return items, nil
}

func (f *scopedRelayWriteFixture) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.received++
	if f.before != nil {
		f.before(f)
		f.before = nil
	}
	w.Header().Set("Content-Type", "application/json")
	if r.Method != http.MethodPost || r.URL.Path != "/api/v1/admin/accounts" || r.Header.Get("X-API-Key") != "adm_sc_0123456789abcdef01234567_0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef" {
		w.WriteHeader(http.StatusForbidden)
		fmt.Fprint(w, `{"code":403,"message":"fixture private diagnostic"}`)
		return
	}
	var body struct {
		Name        string            `json:"name"`
		Platform    string            `json:"platform"`
		Type        string            `json:"type"`
		Credentials map[string]string `json:"credentials"`
		Groups      []int64           `json:"group_ids"`
		Concurrency int               `json:"concurrency"`
		Priority    int               `json:"priority"`
	}
	decoder := json.NewDecoder(r.Body)
	decoder.DisallowUnknownFields()
	if decoder.Decode(&body) != nil || body.Type != "apikey" || body.Platform != "openai" ||
		len(body.Groups) != 1 || !slices.Contains([]int64{11, 15}, body.Groups[0]) ||
		len(body.Credentials) != 1 || body.Credentials["api_key"] != "fixture-upstream-api-key" ||
		body.Concurrency != 1 || body.Priority != 50 || body.Name == f.rejectName ||
		!slices.ContainsFunc(f.groups, func(g relay.Group) bool { return g.ID == body.Groups[0] }) {
		w.WriteHeader(http.StatusForbidden)
		fmt.Fprint(w, `{"code":403,"message":"fixture private diagnostic"}`)
		return
	}
	id := int64(29 + f.received)
	f.accounts[id] = relay.Account{
		ID: id, Name: body.Name, Type: body.Type, Platform: body.Platform,
		GroupRelationships: []relay.AccountGroupRelationship{{GroupID: body.Groups[0], Priority: 1}},
	}
	fmt.Fprintf(w, `{"code":0,"data":{"id":%d,"status":"active"}}`, id)
}

func TestRepresentativeDirectRelayWritesUseRestrictedKeyAndCurrentGrants(t *testing.T) {
	ctx := context.Background()
	db := testdb.Open(t)
	peer := &scopedRelayWriteFixture{
		groups: []relay.Group{{ID: 11, Platform: "openai"}, {ID: 15, Platform: "openai"}, {ID: 12, Platform: "openai"}},
		accounts: map[int64]relay.Account{
			21: {ID: 21, Name: "Shared", Type: "apikey", Platform: "openai", GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 11, Priority: 1}, {GroupID: 12, Priority: 73}}},
			22: {ID: 22, Name: "Foreign", Type: "apikey", Platform: "openai", GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 12, Priority: 8}}},
		},
	}
	server := httptest.NewTLSServer(peer)
	t.Cleanup(server.Close)
	provider := db.RelayProvider.Create().SetName("fixture").SetDisplayName("Fixture").SetBaseURL(server.URL + "/v1").
		SetAdminAPIKey("fixture-global-admin-key").SaveX(ctx)
	source, run := createRelayPlanningHandlerDirectory(t, ctx, db, "dept-alpha")
	rep := createRelayPlanningDirectoryUser(t, ctx, db, source, run, "dept-alpha", "rep-write", "rep-write@example.com", 1)
	member := createRelayPlanningDirectoryUser(t, ctx, db, source, run, "dept-alpha", "member-write", "member-write@example.com", 2)
	grant := map[string]any{"representative_external_ids": []string{"member-rep-write"}}
	db.DirectoryDepartment.Update().Where(directorydepartment.ExternalIDEQ("dept-alpha")).SetMetadata(grant).SaveX(ctx)
	child := db.DirectoryDepartment.Create().SetSourceID(source.ID).SetLastSeenRunID(run.ID).
		SetExternalID("dept-child").SetName("Child").SetPath("alpha/child").SetMetadata(grant).
		SetParentExternalID("dept-alpha").SetEffectiveParentExternalID("dept-alpha").SaveX(ctx)
	db.RelayGroupMapping.Create().SetProviderID(provider.ID).SetDepartmentExternalID("dept-alpha").
		SetPlatform("openai").SetGroupIds([]int64{11}).SaveX(ctx)
	db.RelayGroupMapping.Create().SetProviderID(provider.ID).SetDepartmentExternalID("dept-child").
		SetPlatform("openai").SetGroupIds([]int64{15}).SaveX(ctx)
	file := filepath.Join(t.TempDir(), "scoped-keys.json")
	if err := os.WriteFile(file, []byte(fmt.Sprintf(`[{"provider_id":%d,"origin":%q,"platform":"openai","group_ids":[11,15],"create_key":"adm_sc_0123456789abcdef01234567_0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"}]`, provider.ID, server.URL)), 0600); err != nil {
		t.Fatal(err)
	}
	writers, err := relay.LoadScopedAccountWriters(file, server.Client())
	if err != nil {
		t.Fatal(err)
	}
	service := relayplanning.NewService(db, relayPlanningResolverFunc(func(context.Context, int) (relay.Provider, error) {
		return peer, nil
	}), nil).WithRepresentativeAccountWriters(writers)
	router := gin.New()
	router.Use(func(c *gin.Context) {
		actor := rep.ID
		if c.GetHeader("X-Fixture-Actor") == "member" {
			actor = member.ID
		}
		c.Set(auth.ContextKeyUser, &auth.UserContext{UserID: actor})
	})
	registerRepresentativeAccountRoutes(router.Group("/user/relay-accounts"), service, zap.NewNop())
	path := func(group int64, suffix string) string {
		return fmt.Sprintf("/user/relay-accounts/groups/%d%s?provider_id=%d", group, suffix, provider.ID)
	}
	send := func(actor, method, url, body string, want int) string {
		t.Helper()
		req := httptest.NewRequest(method, url, strings.NewReader(body))
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("X-Fixture-Actor", actor)
		w := httptest.NewRecorder()
		router.ServeHTTP(w, req)
		if w.Code != want {
			t.Fatalf("%s %s got %d, want %d: %s", method, url, w.Code, want, w.Body)
		}
		result := w.Body.String()
		for _, forbidden := range []string{"adm_sc_", "fixture-global-admin-key", "fixture-upstream-api-key", "fixture private diagnostic"} {
			if strings.Contains(result, forbidden) {
				t.Fatalf("response included an internal credential or diagnostic: %s", result)
			}
		}
		return result
	}
	create := `{"name":"New account","api_key":"fixture-upstream-api-key"}`
	send("member", http.MethodPost, path(11, "/accounts"), create, 403)
	send("rep", http.MethodPost, path(12, "/accounts"), create, 403)
	send("rep", http.MethodPost, path(11, "/accounts"), strings.TrimSuffix(create, "}")+`,"group_ids":["12"]}`, 400)
	send("rep", http.MethodPost, path(11, "/accounts"), strings.TrimSuffix(create, "}")+`,"platform":"anthropic"}`, 400)
	send("rep", http.MethodPut, path(11, "/accounts/21/groups"), `{"group_ids":["15"]}`, 404)
	peer.mu.Lock()
	received := peer.received
	peer.mu.Unlock()
	if received != 0 {
		t.Fatalf("%d unauthorized writes reached Relay", received)
	}
	if result := send("rep", http.MethodPost, path(11, "/accounts"), create, 200); !strings.Contains(result, `"account_id":30`) {
		t.Fatalf("missing verified new account ID: %s", result)
	}

	peer.mu.Lock()
	peer.before = func(p *scopedRelayWriteFixture) {
		// Model an independent upstream writer deleting the selected group
		// after AE resolves it but before Relay obtains its write locks.
		p.groups = slices.DeleteFunc(p.groups, func(group relay.Group) bool { return group.ID == 11 })
	}
	peer.mu.Unlock()
	send("rep", http.MethodPost, path(11, "/accounts"), create, 422)
	peer.mu.Lock()
	if got := len(peer.accounts); got != 3 {
		peer.mu.Unlock()
		t.Fatalf("failed scoped create left an account behind: %d accounts", got)
	}
	peer.groups = append(peer.groups, relay.Group{ID: 11, Platform: "openai"})
	peer.mu.Unlock()

	batchPath := path(11, "/accounts/batch")
	batch := func(names ...string) string {
		t.Helper()
		accounts := make([]map[string]string, 0, len(names))
		for _, name := range names {
			accounts = append(accounts, map[string]string{"name": name, "api_key": "fixture-upstream-api-key"})
		}
		body, err := json.Marshal(map[string]any{"accounts": accounts})
		if err != nil {
			t.Fatal(err)
		}
		return string(body)
	}
	assertBatch := func(body string, want ...string) {
		t.Helper()
		var response struct {
			Data []relayplanning.RepresentativeAccountCreateResult `json:"data"`
		}
		if err := json.Unmarshal([]byte(body), &response); err != nil || len(response.Data) != len(want) {
			t.Fatalf("unexpected batch response: %s", body)
		}
		for i, item := range response.Data {
			if item.Status != want[i] || (item.Status == "created") != (item.AccountID > 0) {
				t.Fatalf("unexpected batch result at %d: %s, expected %v", i, body, want)
			}
		}
	}
	send("member", http.MethodPost, batchPath, batch("No grant"), 403)
	send("rep", http.MethodPost, path(12, "/accounts/batch"), batch("Unrepresented group"), 403)
	send("rep", http.MethodPost, batchPath, `{"accounts":[{"name":"Safe","api_key":"fixture-upstream-api-key"},{"name":"Override","api_key":"fixture-upstream-api-key","group_ids":["12"]}]}`, 400)
	send("rep", http.MethodPost, batchPath, batch("Valid row", ""), 400)
	peer.mu.Lock()
	gotRequests := peer.received
	peer.mu.Unlock()
	if gotRequests != 2 {
		t.Fatalf("an invalid batch reached %d Relay writes instead of the two single writes", gotRequests)
	}

	assertBatch(send("rep", http.MethodPost, batchPath, batch("Batch A", "Batch B"), 200), "created", "created")

	peer.mu.Lock()
	peer.rejectName = "Invalid upstream account"
	peer.mu.Unlock()
	assertBatch(send("rep", http.MethodPost, batchPath, batch("Batch C", "Invalid upstream account", "Skipped"), 200), "created", "rejected", "not_attempted")
	peer.mu.Lock()
	beforeRevocation := peer.received
	peer.before = func(p *scopedRelayWriteFixture) {
		// The first request is already in Relay when another AE actor revokes
		// a grant required by the provisioned key. No later row may dispatch.
		db.DirectoryDepartment.UpdateOneID(child.ID).SetMetadata(map[string]any{}).SaveX(ctx)
	}
	peer.mu.Unlock()
	assertBatch(send("rep", http.MethodPost, batchPath, batch("Already dispatched", "After revocation"), 200), "unverified", "not_attempted")
	peer.mu.Lock()
	gotRequests = peer.received
	peer.mu.Unlock()
	if gotRequests != beforeRevocation+1 {
		t.Fatalf("revocation allowed more writes: before=%d after=%d", beforeRevocation, gotRequests)
	}
	send("rep", http.MethodPost, path(11, "/accounts"), create, 503)
	if result := send("rep", http.MethodGet, path(11, ""), "", 200); !strings.Contains(result, `"create_api_key_account":false`) {
		t.Fatalf("revocation exposed a wider scoped credential: %s", result)
	}
}
