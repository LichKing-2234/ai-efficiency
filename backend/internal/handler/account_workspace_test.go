package handler

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync"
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

const workspaceAuthority = "492ee181-7f74-437c-8248-37260cea918e"
const workspaceKeyID = "0123456789abcdef01234567"
const workspacePoolKey = "adm_sc_" + workspaceKeyID + "_0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"

type workspaceLoopback struct {
	mu            sync.Mutex
	bindings      []relay.AccountGroupRelationship
	writes        int
	shortReads    int
	recoveryReads int
	latest        relay.ScopedAccountPoolBatch
	receipt       relay.AccountPoolReceipt
	lost          bool
	ready         bool
	remove        bool
	reject        bool
}

func (peer *workspaceLoopback) ServeHTTP(w http.ResponseWriter, req *http.Request) {
	peer.mu.Lock()
	defer peer.mu.Unlock()
	w.Header().Set("Content-Type", "application/json")
	reply := func(code int, data any) {
		w.WriteHeader(code)
		_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": data})
	}
	page := func(items any) { reply(200, map[string]any{"items": items, "page": 1, "pages": 1}) }
	route := strings.TrimPrefix(req.URL.Path, "/api/v1/admin/")
	if strings.HasPrefix(route, "accounts/group-relationships/") && route != "accounts/group-relationships/recovery" {
		if req.Header.Get("X-API-Key") != workspacePoolKey {
			http.Error(w, "unexpected pool credential", http.StatusForbidden)
			return
		}
	} else if req.Header.Get("X-API-Key") != "fixture-read-key" {
		http.Error(w, "unexpected fixture read credential", http.StatusForbidden)
		return
	}
	if req.Header.Get("X-Relay-Authority-ID") == workspaceAuthority {
		w.Header().Set("X-Relay-Authority-ID", workspaceAuthority)
	}
	switch {
	case route == "groups" && req.Method == http.MethodGet:
		page([]relay.Group{
			{ID: 11, Name: "Group Alpha", Platform: "openai", Status: "active"},
			{ID: 12, Name: "Group Beta", Platform: "openai", Status: "active"},
			{ID: 13, Name: "Private Group", Platform: "openai", Status: "active"},
		})
	case route == "accounts" && req.Method == http.MethodGet:
		page([]any{
			map[string]any{"id": 21, "name": "Shared", "type": "oauth", "platform": "openai", "status": "active", "schedulable": true, "account_groups": peer.bindings},
			map[string]any{"id": 22, "name": "Unbound", "type": "oauth", "platform": "openai", "status": "active", "schedulable": true},
			map[string]any{"id": 23, "name": "Private Account", "type": "oauth", "platform": "openai", "account_groups": []relay.AccountGroupRelationship{{GroupID: 13, Priority: 3}}},
		})
	case route == "accounts/group-relationships/capability" && req.Method == http.MethodGet:
		reply(200, relay.AccountPoolCapability{
			Version: 1, AuthorityID: workspaceAuthority, RelayKeyID: workspaceKeyID,
			LocalSubscriptionGuard: true, DurablePoolReceipts: peer.ready,
		})
	case route == "accounts/group-relationships/batch" && req.Method == http.MethodPost:
		peer.writes++
		raw, err := io.ReadAll(req.Body)
		if err != nil || json.Unmarshal(raw, &peer.latest) != nil || len(peer.latest.Accounts) != 1 ||
			!peer.latest.DurableReceipt || peer.latest.AuthorityID != workspaceAuthority {
			http.Error(w, "invalid synthetic command", http.StatusBadRequest)
			return
		}
		change := peer.latest.Accounts[0]
		if change.AccountID != 21 || change.RequiredGroupID != 11 || len(change.Edits) != 1 {
			http.Error(w, "unexpected synthetic edit", http.StatusBadRequest)
			return
		}
		if peer.remove {
			wantCount := relay.ScopedAccountPoolCount{GroupID: 11, AccountCount: 1}
			if change.Edits[0].GroupID != 11 || change.Edits[0].Priority != nil ||
				!slices.Equal(change.Expected, peer.bindings[:1]) ||
				!slices.Equal(peer.latest.ExpectedPoolCounts, []relay.ScopedAccountPoolCount{wantCount}) {
				http.Error(w, "unexpected synthetic removal", http.StatusBadRequest)
				return
			}
		} else if change.Edits[0].GroupID != 12 || change.Edits[0].Priority == nil || len(change.Expected) != 0 {
			http.Error(w, "unexpected synthetic addition", http.StatusBadRequest)
			return
		}

		digest := sha256.Sum256(raw)
		peer.receipt = relay.AccountPoolReceipt{
			AccountPoolReceiptIdentity: relay.AccountPoolReceiptIdentity{
				AuthorityID: workspaceAuthority, RelayKeyID: workspaceKeyID,
				OperationKey: peer.latest.OperationKey, RequestSHA256: hex.EncodeToString(digest[:]),
			},
			Status: "committed",
		}
		if peer.reject {
			peer.receipt.Status = "not_committed"
			w.WriteHeader(http.StatusConflict)
			_ = json.NewEncoder(w).Encode(map[string]any{
				"code": 409, "reason": "ACCOUNT_POOL_STALE", "metadata": peer.receipt,
			})
			return
		}
		if peer.remove {
			peer.bindings = slices.Clone(peer.bindings[1:])
		} else {
			peer.bindings = append(peer.bindings, relay.AccountGroupRelationship{GroupID: 12, Priority: *change.Edits[0].Priority})
		}

		if peer.lost {
			http.Error(w, "synthetic lost response", http.StatusServiceUnavailable)
			return
		}
		reply(200, peer.receipt)
	case route == "accounts/group-relationships/operations/"+peer.receipt.OperationKey && req.Method == http.MethodGet:
		peer.shortReads++
		reply(200, map[string]string{"operation_key": peer.receipt.OperationKey, "authority_id": workspaceAuthority, "status": "committed"})
	case route == "accounts/group-relationships/recovery" && req.Method == http.MethodGet:
		peer.recoveryReads++
		params := req.URL.Query()
		if req.Header.Get("X-Relay-Authority-ID") != peer.receipt.AuthorityID ||
			params.Get("relay_key_id") != peer.receipt.RelayKeyID || params.Get("request_sha256") != peer.receipt.RequestSHA256 ||
			params.Get("operation_key") != peer.receipt.OperationKey {
			http.NotFound(w, req)
			return
		}
		reply(200, peer.receipt)
	default:
		if req.Method != http.MethodGet {
			peer.writes++
		}
		http.NotFound(w, req)
	}
}

func TestWorkspaceAnchoredAccountBinding(t *testing.T) {
	for _, name := range []string{"single-group", "unchanged", "cross-group", "missing-group", "stale", "relay-stale", "revoked", "session", "unknown", "capability", "unbound-admin"} {
		t.Run(name, func(t *testing.T) {
			ctx := context.Background()
			db := testdb.Open(t)
			peer := &workspaceLoopback{
				bindings: []relay.AccountGroupRelationship{{GroupID: 11, Priority: 17}, {GroupID: 13, Priority: 73}},
				lost:     name == "unknown", ready: name != "capability",
			}
			server := httptest.NewTLSServer(peer)
			t.Cleanup(server.Close)
			upstream := relay.NewSub2apiProvider(server.Client(), server.URL+"/v1", "", "", zap.NewNop())
			upstream.(interface{ SetAdminAPIKey(string) }).SetAdminAPIKey("fixture-read-key")
			provider := db.RelayProvider.Create().SetName("fixture").SetDisplayName("Fixture").SetBaseURL(server.URL).
				SetAdminAPIKey("fixture-read-key").SaveX(ctx)
			source, run := createRelayPlanningHandlerDirectory(t, ctx, db, "dept-alpha")
			user := createRelayPlanningDirectoryUser(t, ctx, db, source, run, "dept-alpha", "alice", "alice@example.com", 1)
			alpha := db.DirectoryDepartment.Query().Where(directorydepartment.ExternalIDEQ("dept-alpha")).OnlyX(ctx)
			grant := map[string]any{"representative_external_ids": []string{"member-alice"}}
			db.DirectoryDepartment.UpdateOneID(alpha.ID).SetMetadata(grant).SaveX(ctx)
			beta := db.DirectoryDepartment.Create().SetSourceID(source.ID).SetLastSeenRunID(run.ID).
				SetExternalID("dept-beta").SetName("Department Beta").SetPath("synthetic/dept-beta").SaveX(ctx)
			if name != "missing-group" && name != "single-group" {
				db.DirectoryDepartment.UpdateOneID(beta.ID).SetMetadata(grant).SaveX(ctx)
			}
			mapping := db.RelayGroupMapping.Create().SetProviderID(provider.ID).SetPlatform("openai").
				SetDepartmentExternalID("dept-alpha").SetDepartmentName("Department Alpha").SetGroupIds([]int64{11}).SaveX(ctx)
			db.RelayGroupMapping.Create().SetProviderID(provider.ID).SetPlatform("openai").
				SetDepartmentExternalID("dept-beta").SetDepartmentName("Department Beta").SetGroupIds([]int64{12}).SaveX(ctx)
			path := "/api/v1/user/relay-accounts/workspace"
			role := "user"
			accountID := 21
			if name == "unbound-admin" {
				role, path, accountID = "admin", "/api/v1/admin/relay-accounts", 22
				db.User.UpdateOneID(user.ID).SetRole("admin").SaveX(ctx)
			}
			file := filepath.Join(t.TempDir(), "enrollment.json")
			if err := os.WriteFile(file, []byte(fmt.Sprintf(
				`[{"provider_id":%d,"origin":%q,"platform":"openai","group_ids":[11,12],"pool_key":%q,"pool_submit_enabled":true}]`, provider.ID, server.URL, workspacePoolKey,
			)), 0600); err != nil {
				t.Fatal(err)
			}
			writers, err := relay.LoadScopedAccountWriters(file, server.Client())
			if err != nil {
				t.Fatal(err)
			}
			service := relayplanning.NewService(db, relayPlanningResolverFunc(func(context.Context, int) (relay.Provider, error) {
				return upstream, nil
			}), nil).WithRepresentativeAccountWriters(writers)
			var reviewerID int
			if name == "unknown" {
				reviewerID = db.User.Create().SetUsername("bob").SetEmail("bob@example.org").
					SetAuthSource("ldap").SetRole("admin").SaveX(ctx).ID
			}
			router := gin.New()
			issued := time.Now().Add(-time.Minute)
			router.Use(func(c *gin.Context) {
				id, currentRole := user.ID, role
				if reviewerID > 0 && strings.HasPrefix(c.Request.URL.Path, "/api/v1/admin/relay-accounts/") {
					id, currentRole = reviewerID, "admin"
				}
				c.Set(auth.ContextKeyUser, &auth.UserContext{
					UserID: id, Role: currentRole, AccessTokenIssuedAt: issued,
					AccessTokenExpiresAt: issued.Add(time.Hour),
				})
			})
			registerAccountWorkspaceRoutes(router.Group(path), service, role == "admin")
			if reviewerID > 0 {
				registerAccountWorkspaceRoutes(router.Group("/api/v1/admin/relay-accounts", auth.RequireAdmin()), service, true)
			}
			send := func(method, uri string, body any, want int, out any) string {
				t.Helper()
				raw, err := json.Marshal(body)
				if err != nil {
					t.Fatal(err)
				}
				request := httptest.NewRequest(method, path+uri, bytes.NewReader(raw))
				request.Header.Set("Content-Type", "application/json")
				response := httptest.NewRecorder()
				router.ServeHTTP(response, request)
				if response.Code != want {
					t.Fatalf("%s returned %d, want %d: %s", uri, response.Code, want, response.Body.String())
				}
				if out != nil {
					if err := json.Unmarshal(response.Body.Bytes(), out); err != nil {
						t.Fatal(err)
					}
				}
				return response.Body.String()
			}
			if role == "user" {
				raw := send(http.MethodGet, "/accounts", nil, 200, nil)
				for _, hidden := range []string{"Unbound", "Private Group", "Private Account", workspacePoolKey} {
					if strings.Contains(raw, hidden) {
						t.Fatalf("representative search exposes %q", hidden)
					}
				}
			}
			groups := []int64{11, 12}
			if name == "unchanged" || name == "unbound-admin" {
				groups = []int64{11}
			}
			if name == "single-group" {
				groups = []int64{}
			}
			input := map[string]any{"provider_id": provider.ID, "group_ids": groups}
			base := fmt.Sprintf("/accounts/%d/binding", accountID)
			if name == "missing-group" {
				send(http.MethodPost, base+"/preview", input, 403, nil)
				peer.mu.Lock()
				defer peer.mu.Unlock()
				if peer.writes != 0 {
					t.Fatal("denial dispatched a write")
				}
				return
			}

			var preview struct {
				Data relayplanning.AccountBindingPreview
			}
			send(http.MethodPost, base+"/preview", input, 200, &preview)
			if name == "capability" || name == "unbound-admin" {
				if preview.Data.CanConfirm || preview.Data.UnavailableReason == "" {
					t.Fatal("unsupported Relay capability or first binding was offered")
				}
				peer.mu.Lock()
				defer peer.mu.Unlock()
				if peer.writes != 0 {
					t.Fatal("unavailable preview dispatched a write")
				}
				return
			}
			if !preview.Data.CanConfirm {
				t.Fatalf("available review was refused: %+v", preview.Data)
			}
			input["expected_fingerprint"] = preview.Data.Fingerprint
			input["expected_revision"] = preview.Data.Revision
			input["operation_key"] = preview.Data.OperationKey
			input["expires_at"] = preview.Data.ExpiresAt
			var result struct {
				Data relayplanning.AccountBindingApplyResult
			}
			wantWrites, wantHTTP, wantState := 1, 200, "committed"
			switch name {
			case "unchanged":
				wantWrites, wantState = 0, "unchanged"
			case "relay-stale":
				wantState = "rejected"
			case "stale":
				peer.mu.Lock()
				peer.bindings[0].Priority = 18
				peer.mu.Unlock()
				wantWrites, wantHTTP = 0, 409
			case "revoked":
				db.DirectoryDepartment.UpdateOneID(beta.ID).SetMetadata(map[string]any{}).SaveX(ctx)
				wantWrites, wantHTTP = 0, 403
			case "session":
				db.User.UpdateOneID(user.ID).SetTokenValidAfter(time.Now()).SaveX(ctx)
				wantWrites, wantHTTP = 0, 403
			case "unknown":
				wantState = "unknown"
			}
			send(http.MethodPost, base+"/confirm", input, wantHTTP, &result)
			if wantHTTP == 200 {
				if result.Data.Status != wantState {
					t.Fatalf("status = %q, want %q", result.Data.Status, wantState)
				}
				send(http.MethodPost, base+"/confirm", input, 200, &result)
				if result.Data.Status != wantState {
					t.Fatalf("repeated confirmation returned %q, want %q", result.Data.Status, wantState)
				}
			}
			if name == "unknown" {
				send(http.MethodGet, "/operations/"+preview.Data.OperationKey, nil, 200, &result)
				if result.Data.Status != "unknown" {
					t.Fatalf("representative read settled an unknown operation: %q", result.Data.Status)
				}
				response := httptest.NewRecorder()
				router.ServeHTTP(response, httptest.NewRequest(http.MethodGet, "/api/v1/admin/relay-accounts/operations/"+preview.Data.OperationKey, nil))
				if response.Code != 200 || json.Unmarshal(response.Body.Bytes(), &result) != nil || result.Data.Status != "committed" {
					t.Fatalf("administrator exact receipt read did not settle the operation: %s", response.Body.String())
				}
			}
			peer.mu.Lock()
			defer peer.mu.Unlock()
			if peer.writes != wantWrites {
				t.Fatalf("writes = %d, want %d", peer.writes, wantWrites)
			}
			wantBindings := []relay.AccountGroupRelationship{{GroupID: 11, Priority: 17}, {GroupID: 13, Priority: 73}}
			switch name {
			case "single-group":
				wantBindings = wantBindings[1:]
			case "stale":
				wantBindings[0].Priority = 18
			}
			if wantWrites == 1 && name != "single-group" && name != "relay-stale" {
				wantBindings = append(wantBindings, relay.AccountGroupRelationship{GroupID: 12, Priority: 1})
			}
			if !slices.Equal(peer.bindings, wantBindings) {
				t.Fatalf("bindings or preserved priority changed: got %v want %v", peer.bindings, wantBindings)
			}

			wantUsers := 1
			if name == "unknown" {
				wantUsers++
				if peer.shortReads != 0 || peer.recoveryReads != 1 {
					t.Fatalf("legacy reads = %d, durable reads = %d", peer.shortReads, peer.recoveryReads)
				}
			}
			if db.User.Query().CountX(ctx) != wantUsers || len(db.RelayGroupMapping.GetX(ctx, mapping.ID).MemberAssignments) != 0 {
				t.Fatal("account operation modified Member facts")
			}
		})
	}
}
