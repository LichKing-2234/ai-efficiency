package handler

import (
	"context"
	"crypto/sha256"
	"database/sql"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"reflect"
	"slices"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/directorydepartment"
	"github.com/ai-efficiency/backend/ent/relationshipoperationmapping"
	"github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/directorysync"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/relayplanning"
	"github.com/ai-efficiency/backend/internal/testdb"
	"github.com/gin-gonic/gin"
	"go.uber.org/zap"
)

func TestRepresentativeAccountPoolReviewRequiresAdministrator(t *testing.T) {
	ctx := context.Background()
	db, dsn := testdb.OpenWithDSN(t)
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
	doRequest := func(actor string, group int64, action string, input any) *httptest.ResponseRecorder {
		t.Helper()
		encoded, err := json.Marshal(input)
		if err != nil {
			t.Fatal(err)
		}
		method := http.MethodPost
		if action == "" || strings.HasPrefix(action, "/pool/operations/") || strings.HasPrefix(action, "/user/") {
			method = http.MethodGet
		}
		url := fmt.Sprintf("/user/relay-accounts/groups/%d%s?provider_id=%d", group, action, provider.ID)
		if strings.HasPrefix(action, "/user/") || strings.HasPrefix(action, "/admin/") {
			url = action
		}
		request := httptest.NewRequest(method, url, strings.NewReader(string(encoded)))
		request.Header.Set("X-Fixture-Actor", actor)
		if token := tokens[actor]; token != "" {
			request.Header.Set("Authorization", "Bearer "+token)
		}
		response := httptest.NewRecorder()
		router.ServeHTTP(response, request)
		return response
	}
	send := func(actor string, group int64, action string, input any, status int) []byte {
		t.Helper()
		response := doRequest(actor, group, action, input)
		if response.Code != status {
			t.Fatalf("%s as %s in group %d = %d, want %d: %s", action, actor, group, response.Code, status, response.Body.String())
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
		facts.receipts = map[string]relay.AccountPoolReceipt{}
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
		currentAdminKey := "fixture-general-key"
		service := relayplanning.NewService(db, relayPlanningResolverFunc(func(context.Context, int) (relay.Provider, error) {
			return relay.NewSub2apiProvider(server.Client(), server.URL, currentAdminKey, "", zap.NewNop()), nil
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
		admin := db.User.Create().SetUsername("operator").SetEmail("operator@example.com").SetRole("admin").SetAuthSource("ldap").SaveX(ctx)
		adminPair, err := sessionAuth.GenerateTokenPairForUser(&auth.UserInfo{ID: admin.ID, Username: "operator", Role: "admin"})
		if err != nil {
			t.Fatal(err)
		}
		tokens["admin"] = adminPair.AccessToken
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
		newRouter.POST("/admin/relay-planning/operations/:operation_id/recovery/pool-receipt", auth.RequireAdmin(), NewRelayPlanningHandler(service).RecoverPoolReceipt)
		router = newRouter

		observer, err := sql.Open("postgres", dsn)
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() { _ = observer.Close() })
		apply := poolDirectoryPublisher(t, db, source.ID)
		publish := func(alpha, beta []string) {
			t.Helper()
			if err := apply(alpha, beta); err != nil {
				t.Fatal(err)
			}
		}
		alphaGrants := []string{"member-both", "member-alpha"}
		betaGrants := []string{"member-both", "member-beta"}
		localReview := preview("alpha", 11, local)
		var pausePublication atomic.Bool
		publicationReached, publicationRelease, resumePublication := poolFixturePause(t)
		db.DirectorySource.Use(func(next ent.Mutator) ent.Mutator {
			return ent.MutateFunc(func(ctx context.Context, mutation ent.Mutation) (ent.Value, error) {
				value, err := next.Mutate(ctx, mutation)
				if err == nil {
					_, publishing := mutation.(*ent.DirectorySourceMutation).LastSuccessfulRunID()
					if publishing && pausePublication.CompareAndSwap(true, false) {
						close(publicationReached)
						<-publicationRelease
					}
				}
				return value, err
			})
		})
		pausePublication.Store(true)
		published := make(chan error, 1)
		go func() { published <- apply(alphaGrants, betaGrants) }()
		awaitPoolFixture(t, publicationReached, "Directory Apply did not reach source publication")

		requestStarted := time.Now()
		admissionReply := make(chan *httptest.ResponseRecorder, 1)
		go func() {
			admissionReply <- doRequest("alpha", 11, "/pool/confirm", map[string]any{"changes": local, "review": localReview})
		}()
		dbWait, reply := observePoolFixtureLockWait(t, observer, "directory_sources", "ShareLock", admissionReply)
		if dbWait > 0 {
			t.Logf("Apply first: longest sampled admission PostgreSQL lock wait %s; HTTP request elapsed %s", dbWait, time.Since(requestStarted))
		} else {
			t.Logf("Apply first: HTTP request elapsed %s; PostgreSQL waiter was not sampled", time.Since(requestStarted))
		}
		if reply.Code != http.StatusConflict || facts.received != 0 {
			t.Fatalf("admission while Directory was publishing: %d %s, Relay requests %d", reply.Code, reply.Body, facts.received)
		}
		resumePublication()
		if err := awaitPoolFixture(t, published, "Directory Apply did not finish"); err != nil {
			t.Fatal(err)
		}
		confirm("alpha", 11, local, localReview, http.StatusNoContent)
		if got := relations()[22]; len(got) != 2 || got[0].Priority != 4 || got[1].Priority != 8 {
			t.Fatalf("local edit changed other groups: %v", got)
		}

		crossReview := preview("both", 11, move)
		publish([]string{"member-both", "member-alpha"}, []string{"member-beta"})
		raw := confirm("both", 11, move, crossReview, http.StatusForbidden)
		if facts.received != 1 || !strings.Contains(string(raw), `"group_ids":["12"]`) {
			t.Fatalf("published revocation did not stop the batch safely: %s", raw)
		}
		publish([]string{"member-both", "member-alpha"}, []string{"member-both", "member-beta"})
		revokeBeforeAdmission = true
		raw = confirm("both", 11, move, crossReview, http.StatusForbidden)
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

		facts.proveRollback = true
		crossReview = preview("both", 11, move)
		raw = confirm("both", 11, move, crossReview, http.StatusServiceUnavailable)
		if facts.received != 2 || !strings.Contains(string(raw), `"reason":"not_committed"`) ||
			db.RelationshipOperationMapping.Query().Where(relationshipoperationmapping.ActiveEQ(true)).CountX(ctx) != 0 {
			t.Fatalf("known rollback did not release ownership: %s", raw)
		}
		if got := relations()[21]; !reflect.DeepEqual(got, []relay.AccountGroupRelationship{{GroupID: 11, Priority: 1}}) {
			t.Fatalf("rollback fixture changed the account: %v", got)
		}
		confirm("both", 11, move, crossReview, http.StatusConflict)
		if facts.received != 2 {
			t.Fatal("the original rolled-back operation dispatched again")
		}

		crossReview = preview("both", 11, move)
		facts.proveRollback = false
		facts.unknownResponse = true

		admissionReached, admissionRelease, resumeAdmission := poolFixturePause(t)
		var pauseAdmission atomic.Bool
		pauseAdmission.Store(true)
		db.RelationshipOperation.Use(func(next ent.Mutator) ent.Mutator {
			return ent.MutateFunc(func(ctx context.Context, mutation ent.Mutation) (ent.Value, error) {
				value, err := next.Mutate(ctx, mutation)
				key, _ := mutation.(*ent.RelationshipOperationMutation).OperationKey()
				if err == nil && key == "representative-account-pool:"+crossReview.OperationKey &&
					pauseAdmission.CompareAndSwap(true, false) {
					close(admissionReached)
					<-admissionRelease
				}
				return value, err
			})
		})
		crossReply := make(chan *httptest.ResponseRecorder, 1)
		go func() {
			crossReply <- doRequest("both", 11, "/pool/confirm", map[string]any{"changes": move, "review": crossReview})
		}()
		awaitPoolFixture(t, admissionReached, "admission did not reach its transaction")
		applyStarted := time.Now()
		laterPublication := make(chan error, 1)
		go func() { laterPublication <- apply([]string{"member-alpha"}, []string{"member-beta"}) }()
		dbWait, _ = observePoolFixtureLockWait(t, observer, "directory_sync_runs", "RowExclusiveLock", nil)
		resumeAdmission()
		if err := awaitPoolFixture(t, laterPublication, "Apply did not finish after admission"); err != nil {
			t.Fatal(err)
		}
		t.Logf("Admission first: sampled Directory Apply PostgreSQL lock wait %s; Apply elapsed %s", dbWait, time.Since(applyStarted))
		if reply := awaitPoolFixture(t, crossReply, "admitted write did not return"); reply.Code != http.StatusBadGateway {
			t.Fatalf("want original admitted operation to report its unknown outcome: %d %s", reply.Code, reply.Body)
		}
		if facts.received != 3 {
			t.Fatalf("expected one admitted cross-group write after the rejected attempt: %d", facts.received)
		}
		if db.RelationshipOperationMapping.Query().Where(relationshipoperationmapping.ActiveEQ(true)).CountX(ctx) != 2 {
			t.Fatal("unknown receipt released affected Mappings")
		}

		// Directory publication was ordered after the local admission, independently
		// of the Relay receipt. Only the actor's opaque key remains discoverable.
		options := send("both", 0, "/user/relay-accounts/options", nil, http.StatusOK)
		if !strings.Contains(string(options), `"data":[]`) {
			t.Fatalf("revoked account still sees groups: %s", options)
		}
		navigation := "/user/relay-accounts/navigation"
		noGroupsPending := send("both", 0, navigation, nil, http.StatusOK)
		if !strings.Contains(string(noGroupsPending), `"data":{"has_groups":false,"has_pending_operations":true}`) {
			t.Fatalf("navigation should expose only pending availability: %s", noGroupsPending)
		}
		otherNavigation := send("admin", 0, navigation, nil, http.StatusOK)
		if !strings.Contains(string(otherNavigation), `"data":{"has_groups":false,"has_pending_operations":false}`) {
			t.Fatalf("navigation exposed another actor's operation: %s", otherNavigation)
		}
		page := send("both", 0, "/user/relay-accounts/pool/operations", nil, http.StatusOK)
		if !strings.Contains(string(page), fmt.Sprintf(`"data":[{"operation_key":%q}]`, crossReview.OperationKey)) {
			t.Fatalf("pending status must contain only the user's own key: %s", page)
		}
		statusPath := "/user/relay-accounts/pool/operations/" + crossReview.OperationKey
		send("alpha", 0, statusPath, nil, http.StatusForbidden)
		raw = send("both", 0, statusPath, nil, http.StatusOK)
		if !strings.Contains(string(raw), `"status":"unknown"`) {
			t.Fatalf("missing unknown status: %s", raw)
		}

		// The provider administration credential rotates and Relay no longer
		// serves receipts through the old scope key.
		currentAdminKey = "fixture-rotated-general-key"
		db.RelayProvider.UpdateOneID(provider.ID).SetAdminAPIKey(currentAdminKey).AddConfigurationVersion(1).SaveX(ctx)
		facts.adminKey = currentAdminKey
		raw = send("both", 0, statusPath, nil, http.StatusOK)
		if !strings.Contains(string(raw), `"status":"unknown"`) {
			t.Fatalf("rotation guessed status: %s", raw)
		}
		owners := db.RelationshipOperationMapping.Query().Where(relationshipoperationmapping.ActiveEQ(true)).AllX(ctx)
		if len(owners) != 2 {
			t.Fatalf("rotation released ownership: %d", len(owners))
		}
		recover := fmt.Sprintf("/admin/relay-planning/operations/%d/recovery/pool-receipt", owners[0].OperationID)
		send("both", 0, recover, nil, http.StatusForbidden)
		raw = send("admin", 0, recover, nil, http.StatusOK)
		if !strings.Contains(string(raw), `"status":"unknown"`) {
			t.Fatalf("missing admin receipt was guessed: %s", raw)
		}
		facts.showReceipts = true
		facts.wrongDigest = true
		raw = send("admin", 0, recover, nil, http.StatusOK)
		if !strings.Contains(string(raw), `"status":"unknown"`) {
			t.Fatalf("different receipt was accepted: %s", raw)
		}
		facts.wrongDigest = false
		raw = send("admin", 0, recover, nil, http.StatusOK)
		if !strings.Contains(string(raw), `"status":"committed"`) ||
			db.RelationshipOperationMapping.Query().Where(relationshipoperationmapping.ActiveEQ(true)).CountX(ctx) != 0 {
			t.Fatalf("exact administrator receipt did not settle both Mappings: %s", raw)
		}
		raw = send("both", 0, statusPath, nil, http.StatusOK)
		if !strings.Contains(string(raw), `"status":"committed"`) {
			t.Fatalf("owner could not see its resolved receipt: %s", raw)
		}
		if settled := send("both", 0, navigation, nil, http.StatusOK); !strings.Contains(string(settled), `"data":{"has_groups":false,"has_pending_operations":false}`) {
			t.Fatalf("navigation retained a settled receipt: %s", settled)
		}
		if got := relations()[21]; !reflect.DeepEqual(got, []relay.AccountGroupRelationship{{GroupID: 12, Priority: 3}}) || facts.received != 3 {
			t.Fatalf("the status check replayed or lost the move: %v, requests=%d", got, facts.received)
		}
		const legacyKey = "ba57bc54-32d5-4fb5-b8f6-055b2ac5d74c"
		legacy := db.RelationshipOperation.Create().SetOperationKey("representative-account-pool:" + legacyKey).
			SetProviderID(provider.ID).SetPlatform("openai").SetLifecycle("interrupted").
			SetBaselineSnapshot(map[string]any{}).SetSupportedDirections([]string{}).
			SetBaselineFingerprint("fixture-baseline").SetTargetFingerprint("fixture-target").SetInitiatedByUserID(both.ID).
			SetTargetSnapshot(map[string]any{"representative_pool": map[string]any{"batch": map[string]any{
				"authority_id": "synthetic-pool-authority", "operation_key": legacyKey,
			}}}).SaveX(ctx)
		db.RelationshipOperationMapping.Create().SetOperationID(legacy.ID).SetMappingID(owners[0].MappingID).
			SetRole("primary").SetBaselineRevision(1).SetBaselineSnapshot(map[string]any{}).SaveX(ctx)
		reads := facts.adminReads
		legacyPath := fmt.Sprintf("/admin/relay-planning/operations/%d/recovery/pool-receipt", legacy.ID)
		raw = send("admin", 0, legacyPath, nil, http.StatusOK)
		if !strings.Contains(string(raw), `"status":"unknown"`) || facts.adminReads != reads ||
			db.RelationshipOperationMapping.Query().Where(relationshipoperationmapping.OperationIDEQ(legacy.ID), relationshipoperationmapping.ActiveEQ(true)).CountX(ctx) != 1 {
			t.Fatalf("legacy operation with no original digest tried to synthesize proof: %s", raw)
		}

	})

}

const fixturePoolKeyID = "abcdef0123456789abcdef01"
const fixturePoolKey = "adm_sc_abcdef0123456789abcdef01_0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"

type scopedPoolRelayFixture struct {
	*scopedRelayWriteFixture
	unavailable     bool
	admission       bool
	dropHeader      bool
	unknownResponse bool
	showReceipts    bool
	receipts        map[string]relay.AccountPoolReceipt
	proveRollback   bool
	wrongDigest     bool
	adminKey        string
	adminReads      int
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
		data(map[string]any{"version": 1, "local_subscription_guard": true, "authority_id": authority, "durable_pool_receipts": true, "relay_key_id": fixturePoolKeyID})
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
		body, err := io.ReadAll(r.Body)
		if err != nil || json.Unmarshal(body, &batch) != nil || batch.AuthorityID != authority || !batch.DurableReceipt {
			w.WriteHeader(http.StatusUnprocessableEntity)
			fmt.Fprint(w, `{"code":422,"reason":"ACCOUNT_POOL_INVALID"}`)
			return
		}
		receipt := relay.AccountPoolReceipt{AccountPoolReceiptIdentity: relay.AccountPoolReceiptIdentity{
			AuthorityID: authority, OperationKey: batch.OperationKey, RelayKeyID: fixturePoolKeyID,
			RequestSHA256: fmt.Sprintf("%x", sha256.Sum256(body)),
		}, Status: "committed"}
		if f.proveRollback {
			receipt.Status = "not_committed"
			f.receipts[batch.OperationKey] = receipt
			w.WriteHeader(http.StatusServiceUnavailable)
			_ = json.NewEncoder(w).Encode(map[string]any{"code": 503, "reason": "ACCOUNT_POOL_NOT_COMMITTED", "metadata": receipt})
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
		f.receipts[batch.OperationKey] = receipt
		if f.unknownResponse {
			w.WriteHeader(http.StatusServiceUnavailable)
			fmt.Fprint(w, `{"code":503,"reason":"ACCOUNT_POOL_UNAVAILABLE"}`)
			return
		}
		data(receipt)
	case r.Method == http.MethodGet && strings.HasPrefix(r.URL.Path, poolPrefix+"/operations/") && r.Header.Get("X-API-Key") == fixturePoolKey:
		key := strings.TrimPrefix(r.URL.Path, poolPrefix+"/operations/")
		if receipt, ok := f.receipts[key]; f.showReceipts && ok {
			data(receipt)
			return
		}
		w.WriteHeader(http.StatusNotFound)
		fmt.Fprint(w, `{"code":404,"reason":"ACCOUNT_POOL_RECEIPT_UNKNOWN"}`)
	case r.Method == http.MethodGet && r.URL.Path == poolPrefix+"/recovery" && r.Header.Get("X-API-Key") == f.adminKey:
		f.adminReads++
		query := r.URL.Query()
		key := query.Get("operation_key")
		if receipt, ok := f.receipts[key]; f.showReceipts && ok && query.Get("relay_key_id") == receipt.RelayKeyID &&
			query.Get("request_sha256") == receipt.RequestSHA256 {
			if f.wrongDigest {
				receipt.RequestSHA256 = strings.Repeat("0", 64)
			}
			data(receipt)
			return
		}
		w.WriteHeader(http.StatusNotFound)
		fmt.Fprint(w, `{"code":404,"reason":"ACCOUNT_POOL_RECEIPT_UNKNOWN"}`)
	default:
		w.WriteHeader(http.StatusNotFound)
		fmt.Fprint(w, `{"code":404}`)
	}
}

type poolTestDirectoryCredential struct{}

func (poolTestDirectoryCredential) ResolveCredential(context.Context, string) (string, bool, error) {
	return "synthetic-fixture-directory-key", true, nil
}

func poolDirectoryPublisher(t *testing.T, client *ent.Client, sourceID int) func([]string, []string) error {
	t.Helper()
	var departmentGrants [2][]string
	var fixtureMu sync.Mutex
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/departments":
			fixtureMu.Lock()
			defer fixtureMu.Unlock()
			_ = json.NewEncoder(w).Encode([]map[string]any{
				{"id": "dept-alpha", "name": "Department Alpha", "leaders": departmentGrants[0]},
				{"id": "dept-beta", "name": "Department Beta", "leaders": departmentGrants[1]},
			})
		case "/members":
			_ = json.NewEncoder(w).Encode([]map[string]string{
				{"id": "member-alpha", "email": "alpha@example.com", "department": "dept-alpha"},
				{"id": "member-beta", "email": "beta@example.com", "department": "dept-beta"},
				{"id": "member-both", "email": "both@example.com", "department": "dept-alpha"},
			})
		default:
			http.NotFound(w, r)
		}
	}))
	t.Cleanup(server.Close)
	service := directorysync.NewService(client, directorysync.ServiceOptions{
		Executor:    directorysync.NewExecutor(directorysync.ExecutorOptions{AllowHTTP: true, HTTPClient: server.Client()}),
		Credentials: poolTestDirectoryCredential{},
	})
	dsl := fmt.Sprintf(`version: 1
scope: full_company
auth:
  type: header
  header: X-Directory-API-Key
  credential_ref: directory_api_key
limits:
  timeout_seconds: 5
  max_response_bytes: 1048576
  max_items: 100
steps:
  - id: departments
    request:
      method: GET
      url: %s/departments
    extract:
      items: $
    map:
      department:
        external_id: $.id
        name: $.name
        metadata:
          representative_external_ids: $.leaders
  - id: members
    request:
      method: GET
      url: %s/members
    extract:
      items: $
    map:
      member:
        external_id: $.id
        email: $.email
        department_external_id: $.department
`, server.URL, server.URL)
	ctx := context.Background()
	if _, err := service.UpdateSource(ctx, sourceID, directorysync.SourceInput{
		Name: "Fixture Directory", Scope: "full_company", Enabled: true, DSL: dsl,
	}); err != nil {
		t.Fatal(err)
	}
	return func(alpha, beta []string) error {
		fixtureMu.Lock()
		departmentGrants = [2][]string{alpha, beta}
		fixtureMu.Unlock()
		run, err := service.RunSource(ctx, sourceID, "apply", "manual")
		if err != nil {
			return err
		}
		result, err := service.ExecuteRun(ctx, run.ID)
		if err != nil || result == nil || (result.Status != "completed" && result.Status != "completed_with_warnings") {
			return fmt.Errorf("synthetic Directory publication did not complete: %v %v", result, err)
		}
		return nil
	}
}

func poolFixturePause(t *testing.T) (chan struct{}, <-chan struct{}, func()) {
	t.Helper()
	reached, release := make(chan struct{}), make(chan struct{})
	var once sync.Once
	unpause := func() { once.Do(func() { close(release) }) }
	t.Cleanup(unpause)
	return reached, release, unpause
}

func awaitPoolFixture[T any](t *testing.T, result <-chan T, timeoutMessage string) T {
	t.Helper()
	select {
	case value := <-result:
		return value
	case <-time.After(5 * time.Second):
		t.Fatal(timeoutMessage)
		var zero T
		return zero
	}
}

func observePoolFixtureLockWait(t *testing.T, observer *sql.DB, relation, mode string, replies <-chan *httptest.ResponseRecorder) (time.Duration, *httptest.ResponseRecorder) {
	t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	ticker := time.NewTicker(5 * time.Millisecond)
	defer ticker.Stop()
	var longest int64
	for {
		var milliseconds int64
		err := observer.QueryRowContext(ctx, `
			SELECT COALESCE(MAX(EXTRACT(EPOCH FROM clock_timestamp() - waitstart) * 1000), 0)::bigint
			FROM pg_locks
			WHERE locktype = 'relation' AND relation = to_regclass($1) AND mode = $2
			AND NOT granted AND waitstart IS NOT NULL`, relation, mode).Scan(&milliseconds)
		if err != nil {
			t.Fatalf("observe %s on %s: %v", mode, relation, err)
		}
		longest = max(longest, milliseconds)
		if replies == nil && longest >= 15 {
			return time.Duration(longest) * time.Millisecond, nil
		}
		select {
		case reply := <-replies:
			return time.Duration(longest) * time.Millisecond, reply
		case <-ticker.C:
		case <-ctx.Done():
			t.Fatalf("did not observe PostgreSQL waiting for %s on %s", mode, relation)
		}
	}
}
