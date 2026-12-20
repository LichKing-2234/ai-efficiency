package handler

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/authstate"
	"github.com/ai-efficiency/backend/internal/config"
	"github.com/ai-efficiency/backend/internal/middleware"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/relayruntime"
	"github.com/ai-efficiency/backend/internal/repo"
	"github.com/ai-efficiency/backend/internal/testdb"
	"github.com/ai-efficiency/backend/internal/webhook"
	"github.com/gin-gonic/gin"
	"github.com/golang-jwt/jwt/v5"
	"github.com/google/uuid"
	"go.uber.org/zap"
)

func TestAutoWonderRelayBindingUsesOnlyItsApprovedKey(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	person := client.User.Create().SetUsername("alice").SetEmail("alice@example.com").
		SetAuthSource("oidc").SetOidcIssuer("https://identity.example.com").SetOidcSubject("oidc-alice").
		SetRelayUserID(42).SaveX(ctx)
	// Create returns the in-memory pre-write timestamp (nanoseconds on Linux);
	// compare against the stored microsecond value that the service rereads.
	person = client.User.GetX(ctx, person.ID)

	const approved = "test-approved-personal-key"
	const replacement = "test-different-personal-key"
	const admin = "test-admin-key"
	var phase atomic.Int32
	var catalogCalls, relayCalls atomic.Int32
	server := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		relayCalls.Add(1)
		if req.Method != http.MethodGet {
			t.Error("a metadata read issued an inference or mutation")
			http.Error(w, "unexpected method", http.StatusBadRequest)
			return
		}
		if req.URL.Path != "/v1/models" && req.Header.Get("X-API-Key") != admin {
			t.Error("the credential for an administrative read was not the test admin Key")
		}
		reply := func(data any) {
			_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": data})
		}
		switch req.URL.Path {
		case "/api/v1/admin/users/42":
			reply(map[string]any{"id": 42, "status": "active", "allowed_groups": []int{5}})
		case "/api/v1/admin/groups/5":
			billingType := "standard"
			if phase.Load() >= 4 {
				billingType = "subscription"
			}
			reply(map[string]any{"id": 5, "platform": "openai", "status": "active", "subscription_type": billingType})
		case "/api/v1/admin/users/42/subscriptions":
			expires := time.Now().Add(time.Hour)
			var subscriptionID int64 = 8
			if phase.Load() == 5 {
				expires = time.Now().Add(-time.Hour)
			}
			if phase.Load() == 6 {
				subscriptionID = 9
			}
			subscriptions := []map[string]any{{"id": subscriptionID, "user_id": 42, "group_id": 5, "status": "active", "expires_at": expires}}
			if phase.Load() == 7 {
				subscriptions = append(subscriptions, map[string]any{"id": 9, "user_id": 42, "group_id": 5, "status": "active", "expires_at": expires})
			}
			reply(subscriptions)
		case "/api/v1/admin/users/42/api-keys":
			key := func(id, group int, secret string) map[string]any {
				return map[string]any{"id": id, "user_id": 42, "status": "active", "group_id": group, "key": secret}
			}
			keys := []map[string]any{key(1, 0, "test-unbound-key"), key(13, 5, replacement)}
			if phase.Load() != 2 {
				keys = append(keys, key(7, 5, approved))
			}
			if phase.Load() > 0 && phase.Load() < 4 {
				keys = append(keys, key(2, 5, replacement))
			}
			reply(keys)
		case "/v1/models":
			catalogCalls.Add(1)
			if req.Header.Get("Authorization") != "Bearer "+approved || req.Header.Get("x-api-key") != approved {
				t.Error("model availability was not checked with the exact approved employee Key")
			}
			models := []map[string]string{{"id": "approved-model"}}
			if phase.Load() == 3 {
				models[0]["id"] = "different-model"
			}
			reply(models)
		default:
			http.NotFound(w, req)
		}
	}))
	t.Cleanup(server.Close)

	handler, provider := newAutoWonderTaskTestProvider(t, client, server, admin)

	selection := autoWonderRelaySelection{
		ProviderID: provider.ID, GroupID: 5, Platform: "openai",
		Protocol: relay.ProtocolChatCompletions, Model: "approved-model",
	}
	binding, err := handler.resolveAutoWonderRelayConsent(ctx, person.ID, selection)
	if err != nil {
		t.Fatal(err)
	}
	if binding.KeyID != 7 || binding.UserID != person.ID || binding.RelayUserID != 42 ||
		binding.ProviderVersion != provider.ConfigurationVersion || binding.ProviderOrigin != server.URL ||
		binding.OIDCIssuer != "https://identity.example.com" || binding.OIDCSubject != "oidc-alice" ||
		binding.BillingBucket != "wallet" || binding.SubscriptionID != 0 ||
		!binding.UserUpdatedAt.Equal(person.UpdatedAt) || catalogCalls.Load() != 1 {
		t.Fatalf("unexpected approved binding: %#v", binding)
	}

	phase.Store(1)
	if scoped, err := handler.resolveAutoWonderRelayExecution(ctx, binding); err != nil || scoped == nil || catalogCalls.Load() != 2 {
		t.Fatalf("resumed binding did not use its original Key, provider %T, error %v", scoped, err)
	}
	phase.Store(2)
	if scoped, err := handler.resolveAutoWonderRelayExecution(ctx, binding); !errors.Is(err, errAutoWonderRelayAccess) ||
		scoped != nil || catalogCalls.Load() != 2 {
		t.Fatalf("the missing approved Key must stop before catalog or inference, provider %T, error %v", scoped, err)
	}
	phase.Store(3)
	if scoped, err := handler.resolveAutoWonderRelayExecution(ctx, binding); !errors.Is(err, errAutoWonderRelayAccess) || scoped != nil {
		t.Fatalf("the withdrawn model must stop inference, provider %T, error %v", scoped, err)
	}
	phase.Store(4)
	if scoped, err := handler.resolveAutoWonderRelayExecution(ctx, binding); !errors.Is(err, errAutoWonderRelayAccess) || scoped != nil {
		t.Fatalf("a wallet grant must not switch to subscription billing, provider %T, error %v", scoped, err)
	}
	subscription, err := handler.resolveAutoWonderRelayConsent(ctx, person.ID, selection)
	if err != nil || subscription.BillingBucket != "subscription" || subscription.SubscriptionID != 8 {
		t.Fatalf("the grant must freeze the active subscription, got %#v, error %v", subscription, err)
	}
	if scoped, err := handler.resolveAutoWonderRelayExecution(ctx, subscription); err != nil || scoped == nil {
		t.Fatalf("same active subscription must preserve eligibility, provider %T, error %v", scoped, err)
	}
	for _, deniedPhase := range []int32{5, 6, 7} {
		phase.Store(deniedPhase)
		if scoped, err := handler.resolveAutoWonderRelayExecution(ctx, subscription); !errors.Is(err, errAutoWonderRelayAccess) || scoped != nil {
			t.Fatalf("expired, replaced or ambiguous subscription admitted in phase %d, provider %T, error %v", deniedPhase, scoped, err)
		}
	}

	phase.Store(1)
	before := relayCalls.Load()
	client.User.UpdateOneID(person.ID).SetRelayDisabledAt(time.Now()).SetTokenValidAfter(time.Now()).SaveX(ctx)
	client.User.UpdateOneID(person.ID).ClearRelayDisabledAt().ClearTokenValidAfter().SaveX(ctx)
	if scoped, err := handler.resolveAutoWonderRelayExecution(ctx, binding); !errors.Is(err, errAutoWonderRelayAccess) ||
		scoped != nil || relayCalls.Load() != before {
		t.Fatalf("offboarding and restoration must invalidate an old grant before exposing credentials, provider %T, error %v", scoped, err)
	}
}

const autoWonderTestEncryptionKey = "0000000000000000000000000000000000000000000000000000000000000000"

func newAutoWonderTaskTestProvider(t *testing.T, client *ent.Client, server *httptest.Server, admin string) (*ProviderHandler, *ent.RelayProvider) {
	t.Helper()
	ctx := context.Background()
	encryptedAdmin, err := encryptAESGCM(admin, autoWonderTestEncryptionKey)
	if err != nil {
		t.Fatal(err)
	}
	provider := client.RelayProvider.Create().SetName("synthetic-relay").SetDisplayName("Synthetic Relay").
		SetBaseURL(server.URL + "/v1/").SetAdminAPIKey(encryptedAdmin).SaveX(ctx)
	logger := zap.NewNop()
	runtime, err := relayruntime.NewManager(client, autoWonderTestEncryptionKey, logger, relayruntime.Options{
		Factory: func(row *ent.RelayProvider, credential string) (relay.Provider, error) {
			return relay.NewSub2apiProvider(server.Client(), row.BaseURL, credential, row.DefaultModel, logger), nil
		},
	})
	if err != nil {
		t.Fatal(err)
	}
	handler, err := NewProviderHandler(client, autoWonderTestEncryptionKey, logger, runtime)
	if err != nil {
		t.Fatal(err)
	}
	return handler, provider
}

func TestAutoWonderTaskHTTPConsentAndReplay(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	const oidcIssuer = "https://identity.example.com"
	alice := client.User.Create().SetUsername("alice").SetEmail("alice@example.com").
		SetAuthSource("oidc").SetOidcIssuer(oidcIssuer).SetOidcSubject("oidc-alice").
		SetRelayUserID(42).SaveX(ctx)
	bob := client.User.Create().SetUsername("bob").SetEmail("bob@example.org").
		SetAuthSource("oidc").SetOidcIssuer(oidcIssuer).SetOidcSubject("oidc-bob").
		SetRelayUserID(43).SaveX(ctx)

	const (
		aliceKey   = "test-alice-key"
		bobKey     = "test-bob-key"
		adminKey   = "test-admin-key"
		model      = "task-test-model"
		streamBody = "{\"model\":\"task-test-model\",\"messages\":[{\"role\":\"user\",\"content\":\"synthetic fixture\"}],\"stream\":true}"
		plainBody  = "{\"model\":\"task-test-model\",\"messages\":[{\"role\":\"user\",\"content\":\"synthetic fixture\"}],\"stream\":false}"
		streamData = "data: {\"delta\":\"synthetic\"}\n\ndata: [DONE]\n\n"
		plainData  = "{\"result\":\"synthetic\"}"
	)
	streamReceipt, plainReceipt := uuid.NewString(), uuid.NewString()
	var upstreamPOSTs atomic.Int32
	var omitReceipt atomic.Bool
	var aliceKeyID atomic.Int64
	aliceKeyID.Store(6)
	server := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		reply := func(data any) {
			_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": data})
		}
		switch req.URL.Path {
		case "/api/v1/admin/users/42":
			reply(map[string]any{"id": 42, "status": "active", "allowed_groups": []int{5}})
		case "/api/v1/admin/users/43":
			reply(map[string]any{"id": 43, "status": "active", "allowed_groups": []int{5}})
		case "/api/v1/admin/groups/5":
			reply(map[string]any{"id": 5, "platform": "openai", "status": "active", "subscription_type": "standard"})
		case "/api/v1/admin/users/42/api-keys":
			reply([]map[string]any{{"id": aliceKeyID.Load(), "user_id": 42, "group_id": 5, "status": "active", "key": aliceKey}})
		case "/api/v1/admin/users/43/api-keys":
			reply([]map[string]any{{"id": 7, "user_id": 43, "group_id": 5, "status": "active", "key": bobKey}})
		case "/v1/models":
			bearer := req.Header.Get("Authorization")
			if bearer != "Bearer "+aliceKey && bearer != "Bearer "+bobKey {
				t.Error("catalog received a credential outside the synthetic employee scope")
			}
			reply([]map[string]string{{"id": model}})
		case "/v1/chat/completions":
			upstreamPOSTs.Add(1)
			op, err := uuid.Parse(req.Header.Get("X-Request-ID"))
			if err != nil || op.Version() != 7 || req.Method != http.MethodPost || req.Header.Get("Authorization") != "Bearer "+aliceKey ||
				req.Header.Get("X-Relay-Operation-ID") != "" || req.Header.Get("Idempotency-Key") != "" {
				t.Error("the inference did not use Alice's exact Key and a persisted operation")
				http.Error(w, "invalid synthetic execution", http.StatusBadRequest)
				return
			}
			body, err := io.ReadAll(req.Body)
			if err != nil {
				t.Error("failed to read the synthetic inference request")
				return
			}
			// Match stock Relay: the request correlation header is independently
			// generated; the gateway has no AutoWonder admission protocol.
			if omitReceipt.Load() {
				w.Header().Set("Content-Type", "application/json")
				_, _ = io.WriteString(w, plainData)
				return
			}
			switch string(body) {
			case streamBody:
				w.Header().Set("X-Client-Request-ID", streamReceipt)
				w.Header().Set("Content-Type", "text/event-stream")
				_, _ = io.WriteString(w, "data: {\"delta\":\"synthetic\"}\n\n")
				w.(http.Flusher).Flush()
				_, _ = io.WriteString(w, "data: [DONE]\n\n")
			case plainBody:
				w.Header().Set("X-Client-Request-ID", plainReceipt)
				w.Header().Set("Content-Type", "application/json")
				_, _ = io.WriteString(w, plainData)
			default:
				t.Error("the broker changed the signed inference request")
				http.Error(w, "unexpected synthetic request", http.StatusBadRequest)
			}
		default:
			http.NotFound(w, req)
		}
	}))
	t.Cleanup(server.Close)
	providerHandler, provider := newAutoWonderTaskTestProvider(t, client, server, adminKey)
	logger := zap.NewNop()
	authService := auth.NewService(client, "test-only-local-synthetic-jwt-secret", 7200, 604800, logger)
	secret := []byte("test-only-task-signing-secret-for-synthetic-assertions")
	const integrationID = "test-aw"
	policy := config.AutoWonderTaskConfig{
		Enabled: true, IntegrationID: integrationID, SigningSecret: base64.StdEncoding.EncodeToString(secret),
		ProviderID: provider.ID, ProviderOrigin: server.URL, GroupID: 5,
		Platform: "openai", Protocol: relay.ProtocolChatCompletions, Model: model,
		OperationMaximumMicros: 100, GrantMaximumMicros: 400,
	}
	reviewState := authstate.NewMemoryStore()
	newRouter := func() *gin.Engine {
		t.Helper()
		h, err := NewAutoWonderTaskHandler(policy, providerHandler, client, "test-only-local-synthetic-jwt-secret", reviewState)
		if err != nil {
			t.Fatal(err)
		}
		return setupRouterForTest(t, client, nil, authService, repo.NewService(client, autoWonderTestEncryptionKey, logger),
			webhook.NewHandler(client, nil, logger), nil, nil, autoWonderTestEncryptionKey, "", middleware.CORS(nil),
			nil, providerHandler, nil, nil, nil, RouterOptions{AutoWonderTasks: h})
	}
	router := newRouter()
	request := func(method, path, bearer, data string) *httptest.ResponseRecorder {
		t.Helper()
		req := httptest.NewRequest(method, path, strings.NewReader(data))
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("Authorization", "Bearer "+bearer)
		w := httptest.NewRecorder()
		router.ServeHTTP(w, req)
		return w
	}
	getEmployeeToken := func(user *ent.User) string {
		t.Helper()
		pair, err := authService.GenerateTokenPairForUser(&auth.UserInfo{ID: user.ID, Username: user.Username, Role: "user"})
		if err != nil {
			t.Fatal(err)
		}
		return pair.AccessToken
	}
	assertion := func(kind, root string, fields jwt.MapClaims) string {
		t.Helper()
		now := time.Now().UTC()
		claims := jwt.MapClaims{"iss": integrationID, "aud": "ai-efficiency:autowonder-task", "sub": root,
			"kind": kind, "iat": now.Unix(), "exp": now.Add(time.Minute).Unix()}
		for key, value := range fields {
			claims[key] = value
		}
		raw, err := jwt.NewWithClaims(jwt.SigningMethodHS256, claims).SignedString(secret)
		if err != nil {
			t.Fatal(err)
		}
		return raw
	}
	const grantPath = "/api/v1/autowonder/task-grants"
	const executePath = "/api/v1/autowonder/inference"
	const rootDispatch = "1234"
	aliceToken, bobToken := getEmployeeToken(alice), getEmployeeToken(bob)
	intent := assertion("consent", rootDispatch, jwt.MapClaims{"employee_issuer": oidcIssuer, "employee_subject": *alice.OidcSubject})
	approval, err := json.Marshal(map[string]any{"intent": intent, "confirmed": true, "budget_micros": 400, "expires_at": time.Now().UTC().Add(time.Hour)})
	if err != nil {
		t.Fatal(err)
	}
	if response := request(http.MethodPost, grantPath, bobToken, string(approval)); response.Code != http.StatusForbidden ||
		bytes.Contains(response.Body.Bytes(), []byte("binding_receipt")) {
		t.Fatalf("Bob used Alice's root consent assertion: HTTP %d", response.Code)
	}
	previewPath := grantPath + "/preview"
	reviewedPath := grantPath + "/approve-preview"
	if response := request(http.MethodPost, previewPath, "", string(approval)); response.Code != http.StatusUnauthorized {
		t.Fatalf("unauthenticated preview returned HTTP %d", response.Code)
	}
	if response := request(http.MethodPost, previewPath, bobToken, string(approval)); response.Code != http.StatusForbidden {
		t.Fatalf("Bob previewed Alice's consent: HTTP %d", response.Code)
	}
	previewed := request(http.MethodPost, previewPath, aliceToken, string(approval))
	if previewed.Code != http.StatusOK || previewed.Header().Get("Cache-Control") != "no-store" ||
		bytes.Contains(previewed.Body.Bytes(), []byte(aliceKey)) || bytes.Contains(previewed.Body.Bytes(), []byte(adminKey)) ||
		bytes.Contains(previewed.Body.Bytes(), []byte(intent)) || bytes.Contains(previewed.Body.Bytes(), []byte("binding_receipt")) {
		t.Fatalf("Alice's preview did not return safe review metadata: HTTP %d", previewed.Code)
	}
	var preview struct {
		Token            string    `json:"preview_binding"`
		RootDispatch     string    `json:"root_dispatch"`
		KeyID            int64     `json:"key_id"`
		BillingBucket    string    `json:"billing_bucket"`
		SubscriptionID   *int64    `json:"subscription_id"`
		Model            string    `json:"model"`
		BudgetMicros     int64     `json:"budget_micros"`
		GrantExpiresAt   time.Time `json:"expires_at"`
		PreviewExpiresAt time.Time `json:"preview_expires_at"`
	}
	if err := json.Unmarshal(previewed.Body.Bytes(), &preview); err != nil || preview.Token == "" ||
		preview.RootDispatch != rootDispatch || preview.KeyID != 6 || preview.BillingBucket != "wallet" ||
		preview.SubscriptionID != nil || preview.Model != model || preview.BudgetMicros != 400 ||
		!preview.PreviewExpiresAt.After(time.Now()) {
		t.Fatal("preview did not identify the exact proposed billing terms")
	}
	reviewedApproval := func(binding string, budget int64, expiry time.Time) string {
		t.Helper()
		payload, err := json.Marshal(map[string]any{"intent": intent, "confirmed": true, "budget_micros": budget,
			"expires_at": expiry, "preview_binding": binding})
		if err != nil {
			t.Fatal(err)
		}
		return string(payload)
	}
	assertReviewConflict := func(body string) {
		t.Helper()
		response := request(http.MethodPost, reviewedPath, aliceToken, body)
		if response.Code != http.StatusConflict || response.Body.String() != `{"code":"TASK_GRANT_PREVIEW_CHANGED"}` {
			t.Fatalf("changed review was not rejected: HTTP %d, %s", response.Code, response.Body.String())
		}
	}
	assertReviewConflict(string(approval))
	assertReviewConflict(reviewedApproval(preview.Token, 399, preview.GrantExpiresAt))
	assertReviewConflict(reviewedApproval(preview.Token, 400, preview.GrantExpiresAt.Add(time.Second)))
	exactReview := reviewedApproval(preview.Token, 400, preview.GrantExpiresAt)
	aliceKeyID.Store(8)
	assertReviewConflict(exactReview)
	aliceKeyID.Store(6)
	if client.AutoWonderTaskGrant.Query().CountX(ctx) != 0 || upstreamPOSTs.Load() != 0 {
		t.Fatal("preview or declined approvals persisted a grant or sent inference")
	}
	router = newRouter()
	created := request(http.MethodPost, reviewedPath, aliceToken, exactReview)
	if created.Code != http.StatusCreated || created.Header().Get("Cache-Control") != "no-store" ||
		bytes.Contains(created.Body.Bytes(), []byte(aliceKey)) {
		t.Fatalf("Alice's task was not granted safely: HTTP %d, %s", created.Code, created.Body.String())
	}
	var approvalResult struct {
		GrantID        string `json:"grant_id"`
		RootDispatch   string `json:"root_dispatch"`
		BindingReceipt string `json:"binding_receipt"`
	}
	if err := json.Unmarshal(created.Body.Bytes(), &approvalResult); err != nil ||
		approvalResult.GrantID == "" || approvalResult.RootDispatch != rootDispatch {
		t.Fatalf("unexpected grant envelope: %s", created.Body.String())
	}
	stored := client.AutoWonderTaskGrant.Query().OnlyX(ctx)
	if stored.PublicID != approvalResult.GrantID || stored.KeyID != 6 || stored.UserID != alice.ID ||
		stored.RelayUserID != 42 || stored.OidcSubject != *alice.OidcSubject ||
		string(stored.BillingBucket) != "wallet" || stored.SubscriptionID != 0 {
		t.Fatal("the durable grant did not bind Alice's employee and Relay identity")
	}
	verifyBindingReceipt := func(raw string) {
		t.Helper()
		claims := jwt.MapClaims{}
		token, err := jwt.NewParser(jwt.WithValidMethods([]string{"HS256"}), jwt.WithIssuer(integrationID),
			jwt.WithAudience("autowonder:ae-task-grant"), jwt.WithExpirationRequired(), jwt.WithJSONNumber()).
			ParseWithClaims(raw, claims, func(_ *jwt.Token) (any, error) { return secret, nil })
		if err != nil || !token.Valid || len(claims) != 13 || claims["kind"] != "grant" || claims["sub"] != stored.RootDispatch ||
			claims["grant_id"] != stored.PublicID || claims["employee_issuer"] != stored.OidcIssuer ||
			claims["employee_subject"] != stored.OidcSubject || claims["model"] != stored.Model || claims["protocol"] != stored.Protocol ||
			claims["budget_micros"] != json.Number("400") {
			t.Fatalf("receipt did not prove the exact stored grant: %v", err)
		}
		grantExpiry, err := claims["grant_expires_at"].(json.Number).Int64()
		if err != nil || grantExpiry != stored.ExpiresAt.Unix() {
			t.Fatal("receipt did not preserve grant expiry")
		}
	}
	verifyBindingReceipt(approvalResult.BindingReceipt)
	reapproved := request(http.MethodPost, grantPath, aliceToken, string(approval))
	if reapproved.Code != http.StatusCreated || reapproved.Header().Get("Cache-Control") != "no-store" {
		t.Fatalf("exact approval replay did not yield a no-store receipt: HTTP %d", reapproved.Code)
	}
	if err := json.Unmarshal(reapproved.Body.Bytes(), &approvalResult); err != nil || approvalResult.GrantID != stored.PublicID {
		t.Fatal("approval replay rebound the grant")
	}
	verifyBindingReceipt(approvalResult.BindingReceipt)
	if response := request(http.MethodPost, executePath, approvalResult.BindingReceipt, streamBody); response.Code != http.StatusUnauthorized {
		t.Fatalf("a binding receipt was treated as an execution assertion: HTTP %d", response.Code)
	}
	grantPathByID := grantPath + "/" + approvalResult.GrantID
	if response := request(http.MethodDelete, grantPathByID, bobToken, ""); response.Code != http.StatusNotFound {
		t.Fatalf("Bob was able to revoke Alice's grant: HTTP %d", response.Code)
	}

	execution := func(root, operationKey, body string) string {
		bodyHash := sha256.Sum256([]byte(body))
		return assertion("execute", root, jwt.MapClaims{"grant_id": approvalResult.GrantID,
			"operation_key": operationKey, "request_sha256": hex.EncodeToString(bodyHash[:])})
	}
	if response := request(http.MethodPost, executePath, execution("1235", uuid.NewString(), streamBody), streamBody); response.Code != http.StatusForbidden {
		t.Fatalf("a different root unlocked Alice's grant: HTTP %d", response.Code)
	}
	streamToken := execution(rootDispatch, uuid.NewString(), streamBody)
	first := request(http.MethodPost, executePath, streamToken, streamBody)
	if first.Code != http.StatusOK || first.Body.String() != streamData || !first.Flushed ||
		first.Header().Get("Content-Type") != "text/event-stream" || first.Header().Get("X-Client-Request-ID") != streamReceipt {
		t.Fatalf("the protected stream did not preserve its body and receipt: HTTP %d, %s", first.Code, first.Body.String())
	}
	router = newRouter()
	replay := request(http.MethodPost, executePath, streamToken, streamBody)
	if replay.Code != http.StatusConflict || replay.Header().Get("X-Relay-Original-Request-ID") != streamReceipt ||
		replay.Header().Get("X-Relay-Operation-ID") != first.Header().Get("X-Relay-Operation-ID") || upstreamPOSTs.Load() != 1 {
		t.Fatalf("replay did not recover its first receipt without a second POST: HTTP %d, %s", replay.Code, replay.Body.String())
	}
	plain := request(http.MethodPost, executePath, execution(rootDispatch, uuid.NewString(), plainBody), plainBody)
	if plain.Code != http.StatusOK || plain.Body.String() != plainData || plain.Header().Get("X-Client-Request-ID") != plainReceipt ||
		plain.Header().Get("Content-Type") != "application/json" || upstreamPOSTs.Load() != 2 {
		t.Fatalf("the protected JSON response did not preserve its body and receipt: HTTP %d, %s", plain.Code, plain.Body.String())
	}
	omitReceipt.Store(true)
	unknownToken := execution(rootDispatch, uuid.NewString(), plainBody)
	unknown := request(http.MethodPost, executePath, unknownToken, plainBody)
	if unknown.Code != http.StatusBadGateway || !strings.Contains(unknown.Body.String(), "TASK_OPERATION_AWAITING_RECONCILIATION") || upstreamPOSTs.Load() != 3 {
		t.Fatalf("missing native receipt did not hold the admitted operation: HTTP %d, %s", unknown.Code, unknown.Body.String())
	}
	// A different handler momentarily shares no process state with the first.
	// Even after a restart and a working upstream, the durable claim fences replay.
	router = newRouter()
	omitReceipt.Store(false)
	unknownReplay := request(http.MethodPost, executePath, unknownToken, plainBody)
	if unknownReplay.Code != http.StatusConflict || !strings.Contains(unknownReplay.Body.String(), "TASK_OPERATION_AWAITING_RECONCILIATION") ||
		unknownReplay.Header().Get("X-Relay-Original-Request-ID") != "" || upstreamPOSTs.Load() != 3 {
		t.Fatalf("uncertain operation was retransmitted: HTTP %d, %s", unknownReplay.Code, unknownReplay.Body.String())
	}
	if response := request(http.MethodDelete, grantPathByID, aliceToken, ""); response.Code != http.StatusNoContent {
		t.Fatalf("Alice could not revoke her grant: HTTP %d", response.Code)
	}
	if response := request(http.MethodPost, grantPath, aliceToken, string(approval)); response.Code != http.StatusConflict ||
		bytes.Contains(response.Body.Bytes(), []byte("binding_receipt")) {
		t.Fatalf("a revoked grant received a new binding receipt: HTTP %d", response.Code)
	}
	if response := request(http.MethodPost, executePath, execution(rootDispatch, uuid.NewString(), plainBody), plainBody); response.Code != http.StatusForbidden ||
		upstreamPOSTs.Load() != 3 {
		t.Fatalf("a revoked grant made an upstream request: HTTP %d, %s", response.Code, response.Body.String())
	}
	t.Run("opaque employee review and service result", func(t *testing.T) {
		const reviewsPath = "/api/v1/autowonder/task-reviews"
		const reviewRoot = "2468"
		employee := jwt.MapClaims{"employee_issuer": oidcIssuer, "employee_subject": *alice.OidcSubject}
		reviewIntent := assertion("consent", reviewRoot, employee)
		expires := time.Now().UTC().Add(time.Hour).Truncate(time.Second)
		body := func(values map[string]any) string {
			t.Helper()
			data, err := json.Marshal(values)
			if err != nil {
				t.Fatal(err)
			}
			return string(data)
		}
		check := func(path, bearer, payload string, status int) *httptest.ResponseRecorder {
			t.Helper()
			response := request(http.MethodPost, reviewsPath+path, bearer, payload)
			if response.Code != status {
				t.Fatalf("%s returned HTTP %d, expected %d", path, response.Code, status)
			}
			return response
		}
		start := func(rawIntent string) string {
			t.Helper()
			response := check("/start", "", body(map[string]any{"intent": rawIntent}), http.StatusCreated)
			var data struct {
				Code      string    `json:"review_code"`
				ExpiresAt time.Time `json:"expires_at"`
			}
			if err := json.Unmarshal(response.Body.Bytes(), &data); err != nil || len(data.Code) != 43 ||
				!data.ExpiresAt.After(time.Now()) || response.Header().Get("Cache-Control") != "no-store" {
				t.Fatal("invalid browser review code")
			}
			return data.Code
		}
		check("/start", aliceToken, body(map[string]any{"intent": "unsigned"}), http.StatusBadRequest)
		code := start(reviewIntent)
		secondCode := start(reviewIntent)
		codeBody := body(map[string]any{"review_code": code})
		check("/resolve", bobToken, codeBody, http.StatusNotFound)
		router = newRouter()
		resolved := check("/resolve", aliceToken, codeBody, http.StatusOK)
		if bytes.Contains(resolved.Body.Bytes(), []byte(reviewIntent)) ||
			!bytes.Contains(resolved.Body.Bytes(), []byte(`"root_dispatch":"2468"`)) {
			t.Fatal("the review did not expose only the expected task scope")
		}
		poll := func(rawIntent, reviewCode string, status int) *httptest.ResponseRecorder {
			t.Helper()
			return check("/result", "", body(map[string]any{"intent": rawIntent, "review_code": reviewCode}), status)
		}
		wrongRoot := assertion("consent", "2469", employee)
		wrongEmployee := assertion("consent", reviewRoot, jwt.MapClaims{"employee_issuer": oidcIssuer, "employee_subject": *bob.OidcSubject})
		poll(wrongRoot, code, http.StatusNotFound)
		poll(wrongEmployee, code, http.StatusNotFound)
		if got := poll(reviewIntent, code, http.StatusOK).Body.String(); got != `{"status":"pending"}` {
			t.Fatal("unconfirmed review did not remain pending")
		}

		terms := map[string]any{"review_code": code, "budget_micros": 400, "expires_at": expires}
		previewed := check("/preview", aliceToken, body(terms), http.StatusOK)
		var preview struct {
			Binding string `json:"preview_binding"`
		}
		if err := json.Unmarshal(previewed.Body.Bytes(), &preview); err != nil || preview.Binding == "" ||
			bytes.Contains(previewed.Body.Bytes(), []byte(aliceKey)) || bytes.Contains(previewed.Body.Bytes(), []byte(reviewIntent)) {
			t.Fatal("the preview returned unsafe or incomplete data")
		}
		terms["confirmed"], terms["preview_binding"] = true, preview.Binding
		terms["review_code"] = secondCode
		check("/approve", aliceToken, body(terms), http.StatusConflict)
		terms["review_code"] = code
		check("/approve", bobToken, body(terms), http.StatusNotFound)
		if client.AutoWonderTaskGrant.Query().CountX(ctx) != 1 {
			t.Fatal("an unapproved review persisted a grant")
		}
		approved := check("/approve", aliceToken, body(terms), http.StatusOK)
		if approved.Body.String() != `{"status":"approved"}` || approved.Header().Get("Cache-Control") != "no-store" {
			t.Fatal("browser approval disclosed more than status")
		}
		check("/approve", aliceToken, body(terms), http.StatusOK)
		freshIntent := assertion("consent", reviewRoot, jwt.MapClaims{
			"employee_issuer": oidcIssuer, "employee_subject": *alice.OidcSubject,
			"iat": time.Now().Add(time.Second).Unix(), "exp": time.Now().Add(61 * time.Second).Unix(),
		})
		polled := poll(freshIntent, code, http.StatusOK)
		var result struct {
			Status         string `json:"status"`
			BindingReceipt string `json:"binding_receipt"`
		}
		if err := json.Unmarshal(polled.Body.Bytes(), &result); err != nil || result.Status != "approved" ||
			result.BindingReceipt == "" || polled.Header().Get("Cache-Control") != "no-store" {
			t.Fatal("the service did not retrieve the approved grant")
		}
		claims := jwt.MapClaims{}
		_, err := jwt.NewParser(jwt.WithAudience("autowonder:ae-task-grant"), jwt.WithValidMethods([]string{"HS256"})).
			ParseWithClaims(result.BindingReceipt, claims, func(*jwt.Token) (any, error) { return secret, nil })
		if err != nil || claims["sub"] != reviewRoot || claims["employee_subject"] != *alice.OidcSubject {
			t.Fatal("the receipt rebound the reviewed task or payer")
		}
		recoveryCode := start(freshIntent)
		router = newRouter()
		poll(wrongRoot, recoveryCode, http.StatusNotFound)
		poll(wrongEmployee, recoveryCode, http.StatusNotFound)
		recovered := poll(freshIntent, recoveryCode, http.StatusOK)
		result.BindingReceipt = ""
		if err := json.Unmarshal(recovered.Body.Bytes(), &result); err != nil || result.Status != "approved" {
			t.Fatal("a fresh review could not recover the existing approval")
		}
		recoveredClaims := jwt.MapClaims{}
		_, err = jwt.NewParser(jwt.WithAudience("autowonder:ae-task-grant"), jwt.WithValidMethods([]string{"HS256"})).
			ParseWithClaims(result.BindingReceipt, recoveredClaims, func(*jwt.Token) (any, error) { return secret, nil })
		if err != nil || recoveredClaims["grant_id"] != claims["grant_id"] || recoveredClaims["budget_micros"] != claims["budget_micros"] ||
			recoveredClaims["grant_expires_at"] != claims["grant_expires_at"] || recoveredClaims["employee_subject"] != claims["employee_subject"] {
			t.Fatal("a new review changed the existing approval")
		}
		client.User.UpdateOneID(alice.ID).SetOidcSubject("different-current-employee").SaveX(ctx)
		poll(freshIntent, recoveryCode, http.StatusNotFound)
		client.User.UpdateOneID(alice.ID).SetOidcSubject(*alice.OidcSubject).SaveX(ctx)
		approvedID, ok := claims["grant_id"].(string)
		if !ok || approvedID == "" {
			t.Fatal("missing approved grant ID")
		}
		if revoked := request(http.MethodDelete, grantPath+"/"+approvedID, aliceToken, ""); revoked.Code != http.StatusNoContent {
			t.Fatalf("could not revoke the recovered grant: HTTP %d", revoked.Code)
		}
		poll(freshIntent, recoveryCode, http.StatusConflict)
		poll(freshIntent, code, http.StatusConflict)
		if client.AutoWonderTaskGrant.Query().CountX(ctx) != 2 || upstreamPOSTs.Load() != 3 {
			t.Fatal("review recovery duplicated the grant or triggered inference")
		}
	})

}
