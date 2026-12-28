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
	"github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/relayplanning"
	"github.com/ai-efficiency/backend/internal/testdb"
	"github.com/gin-gonic/gin"
	"go.uber.org/zap"
)

func TestRepresentativeAccountPoolDirectWorkflow(t *testing.T) {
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

	send := func(actor string, group int64, action string, input any, status int) []byte {
		t.Helper()
		encoded, err := json.Marshal(input)
		if err != nil {
			t.Fatal(err)
		}
		method := http.MethodPost
		if action == "" {
			method = http.MethodGet
		}
		url := fmt.Sprintf("/user/relay-accounts/groups/%d%s?provider_id=%d", group, action, provider.ID)
		request := httptest.NewRequest(method, url, strings.NewReader(string(encoded)))
		request.Header.Set("X-Fixture-Actor", actor)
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
		facts.failReceipt = false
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

	t.Run("local edit preserves the shared unrepresented relation", func(t *testing.T) {
		reset(t)
		screen := send("alpha", 11, "", nil, http.StatusOK)
		if !strings.Contains(string(screen), `"apply_account_pool":true`) {
			t.Fatalf("entry unavailable: %s", screen)
		}
		review := preview("alpha", 11, local)
		confirm("alpha", 11, local, review, http.StatusNoContent)
		if got := relations()[22]; !reflect.DeepEqual(got, []relay.AccountGroupRelationship{{GroupID: 11, Priority: 4}, {GroupID: 12, Priority: 8}}) {
			t.Fatalf("shared account after patch: %+v", got)
		}
		screen = send("alpha", 11, "", nil, http.StatusOK)
		if !strings.Contains(string(screen), `"group_priority":4`) || strings.Contains(string(screen), "Group Beta") {
			t.Fatalf("scoped refresh missing mutation or exposed group: %s", screen)
		}
		confirm("alpha", 11, local, review, http.StatusConflict)
		if facts.received != 1 {
			t.Fatalf("duplicate dispatched: %d", facts.received)
		}
	})
	t.Run("mixed batch commits move and local edit", func(t *testing.T) {
		reset(t)
		confirm("both", 11, mixed, preview("both", 11, mixed), http.StatusNoContent)
		got := relations()
		if facts.received != 1 || !reflect.DeepEqual(got[21], []relay.AccountGroupRelationship{{GroupID: 12, Priority: 3}}) ||
			!reflect.DeepEqual(got[22], []relay.AccountGroupRelationship{{GroupID: 11, Priority: 4}, {GroupID: 12, Priority: 8}}) {
			t.Fatalf("batch was not applied atomically: %v, %d", got, facts.received)
		}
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
	t.Run("grant revoked after review", func(t *testing.T) {
		reset(t)
		before := relations()
		review := preview("both", 11, mixed)
		setGrant(beta.ID, "member-beta")
		t.Cleanup(func() { setGrant(beta.ID, "member-both", "member-beta") })
		confirm("both", 11, mixed, review, http.StatusForbidden)
		noWrites(t, before)
	})
	t.Run("changed relationship during dispatch rolls back whole batch", func(t *testing.T) {
		reset(t)
		review := preview("both", 11, mixed)
		facts.before = func(f *scopedRelayWriteFixture) {
			account := f.accounts[21]
			account.GroupRelationships = []relay.AccountGroupRelationship{{GroupID: 12, Priority: 7}}
			f.accounts[21] = account
		}
		confirm("both", 11, mixed, review, http.StatusConflict)
		got := relations()
		if facts.received != 1 || got[22][0].Priority != 2 || got[21][0].Priority != 7 {
			t.Fatalf("concurrent change was overwritten or mixed patch partially applied: %v", got)
		}
	})
	t.Run("different account removed from the same pool during dispatch", func(t *testing.T) {
		reset(t)
		review := preview("both", 11, mixed)
		facts.before = func(f *scopedRelayWriteFixture) {
			account := f.accounts[23]
			account.GroupRelationships = []relay.AccountGroupRelationship{{GroupID: 12, Priority: 7}}
			f.accounts[23] = account
		}
		confirm("both", 11, mixed, review, http.StatusConflict)
		got := relations()
		if facts.received != 1 || got[21][0].GroupID != 11 || got[22][0].Priority != 2 {
			t.Fatalf("concurrent pool change allowed partial write: %v", got)
		}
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
	t.Run("lost receipt is resolved by readback", func(t *testing.T) {
		reset(t)
		facts.failReceipt = true
		confirm("alpha", 11, local, preview("alpha", 11, local), http.StatusNoContent)
		if facts.received != 1 || relations()[22][0].Priority != 4 {
			t.Fatal("lost receipt replayed or not applied")
		}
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
}

const fixturePoolKey = "adm_sc_abcdef0123456789abcdef01_0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"

type scopedPoolRelayFixture struct {
	*scopedRelayWriteFixture
	unavailable bool
	failReceipt bool
}

func (f *scopedPoolRelayFixture) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	f.mu.Lock()
	defer f.mu.Unlock()
	w.Header().Set("Content-Type", "application/json")
	if r.Header.Get("X-API-Key") != fixturePoolKey {
		w.WriteHeader(http.StatusForbidden)
		fmt.Fprint(w, `{"code":403,"reason":"ACCOUNT_POOL_SCOPE_DENIED"}`)
		return
	}
	switch r.Method + " " + r.URL.Path {
	case "GET /api/v1/admin/accounts/group-relationships/capability":
		if f.unavailable {
			w.WriteHeader(http.StatusNotFound)
			fmt.Fprint(w, `{"code":404}`)
			return
		}
		fmt.Fprint(w, `{"code":0,"data":{"version":1}}`)
	case "POST /api/v1/admin/accounts/group-relationships/batch":
		f.received++
		if f.before != nil {
			f.before(f.scopedRelayWriteFixture)
			f.before = nil
		}
		var batch relay.ScopedAccountPoolBatch
		d := json.NewDecoder(r.Body)
		d.DisallowUnknownFields()
		if d.Decode(&batch) != nil || batch.Platform != "openai" {
			w.WriteHeader(http.StatusUnprocessableEntity)
			fmt.Fprint(w, `{"code":422,"reason":"ACCOUNT_POOL_INVALID"}`)
			return
		}
		for _, pool := range batch.ExpectedPoolCounts {
			count := 0
			for _, account := range f.accounts {
				if slices.ContainsFunc(account.GroupRelationships, func(link relay.AccountGroupRelationship) bool {
					return link.GroupID == pool.GroupID
				}) {
					count++
				}
			}
			if count != pool.AccountCount {
				w.WriteHeader(http.StatusConflict)
				fmt.Fprint(w, `{"code":409,"reason":"ACCOUNT_POOL_STALE"}`)
				return
			}
		}
		staged := map[int64]relay.Account{}
		for _, entry := range batch.Accounts {
			account := f.accounts[entry.AccountID]
			links := make(map[int64]int, len(account.GroupRelationships))
			for _, link := range account.GroupRelationships {
				links[link.GroupID] = link.Priority
			}
			expected := make(map[int64]int, len(entry.Expected))
			for _, link := range entry.Expected {
				expected[link.GroupID] = link.Priority
			}
			for _, edit := range entry.Edits {
				if links[entry.RequiredGroupID] == 0 || links[edit.GroupID] != expected[edit.GroupID] {
					w.WriteHeader(http.StatusConflict)
					fmt.Fprint(w, `{"code":409,"reason":"ACCOUNT_POOL_STALE"}`)
					return
				}
			}
			for _, edit := range entry.Edits {
				if edit.Priority == nil {
					delete(links, edit.GroupID)
				} else {
					links[edit.GroupID] = *edit.Priority
				}
			}
			account.GroupRelationships = make([]relay.AccountGroupRelationship, 0, len(links))
			for id, priority := range links {
				account.GroupRelationships = append(account.GroupRelationships, relay.AccountGroupRelationship{GroupID: id, Priority: priority})
			}
			slices.SortFunc(account.GroupRelationships, func(a, b relay.AccountGroupRelationship) int { return int(a.GroupID - b.GroupID) })
			staged[entry.AccountID] = account
		}
		for id, account := range staged {
			f.accounts[id] = account
		}
		if f.failReceipt {
			w.WriteHeader(http.StatusBadGateway)
			fmt.Fprint(w, `{"code":502}`)
			return
		}
		fmt.Fprintf(w, `{"code":0,"data":{"operation_key":%q}}`, batch.OperationKey)
	default:
		w.WriteHeader(http.StatusNotFound)
		fmt.Fprint(w, `{"code":404}`)
	}
}
