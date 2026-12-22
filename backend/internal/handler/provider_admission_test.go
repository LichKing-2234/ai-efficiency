package handler

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

func TestUserRelayProviderTestRejectsIneligiblePersonalInference(t *testing.T) {
	const personalKey = "sk-synthetic-personal"
	for _, tc := range []struct {
		name           string
		disableUser    bool
		disableRelay   bool
		wrongUser      bool
		upstreamStatus string
		noMembership   bool
		groupOverride  map[string]any
		groupFailure   bool
		protocol       string
		keyOverride    map[string]any
		revokeOnKeys   string
		wantStatus     int
		wantMessage    string
	}{
		{name: "AE employee offboarded", disableUser: true, wantMessage: "current account is disabled"},
		{name: "provider administratively disabled", disableRelay: true, wantMessage: "provider is disabled"},
		{name: "Relay employee inactive", upstreamStatus: "disabled", wantMessage: "not eligible"},
		{name: "Relay returned a different user", wrongUser: true, wantMessage: "not eligible"},
		{name: "user lost group access", noMembership: true, wantMessage: "not currently allowed"},
		{name: "current group inactive", groupOverride: map[string]any{"status": "inactive"}, wantMessage: "not open yet"},
		{name: "current group identity differs", groupOverride: map[string]any{"id": 8}, wantMessage: "could not verify current Relay group"},
		{name: "current group platform changed", groupOverride: map[string]any{"platform": "gemini"}, wantMessage: "could not verify current Relay group"},
		{name: "fresh group read unavailable", groupFailure: true, wantMessage: "could not verify current Relay group"},
		{name: "current group removed Messages capability", protocol: "messages", wantStatus: http.StatusBadRequest, wantMessage: "not supported"},
		{name: "returned key has wrong owner", keyOverride: map[string]any{"user_id": 43}, wantMessage: "list user api keys"},
		{name: "returned key has no identity", keyOverride: map[string]any{"id": 0}, wantMessage: "no active API key"},
		{name: "returned key has contradictory group", keyOverride: map[string]any{"group_id": 8}, wantMessage: "no active API key"},
		{name: "returned key inactive", keyOverride: map[string]any{"status": "inactive"}, wantMessage: "no active API key"},
		{name: "returned key has invalid credential value", keyOverride: map[string]any{"key": "sk-invalid\r\nvalue"}, wantMessage: "no active API key"},
		{name: "returned active key already expired", keyOverride: map[string]any{"expires_at": "2020-01-01T00:00:00Z"}, wantMessage: "no active API key"},
		{name: "employee is offboarded during key read", revokeOnKeys: "employee", wantMessage: "authorization changed"},
		{name: "provider changes during key read", revokeOnKeys: "provider", wantMessage: "authorization changed"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			ctx := context.Background()
			env := setupTestEnvWithProvider(t)
			updateUser := env.client.User.UpdateOneID(env.userID).
				SetUsername("synthetic-employee").
				SetRole("user").
				SetRelayUserID(42)
			if tc.disableUser {
				updateUser.SetRelayDisabledAt(time.Now())
			}
			updateUser.SaveX(ctx)
			env.token = issueTokenForUser(t, env, env.userID, "synthetic-employee", "user")

			var relayCalls, modelCalls atomic.Int32
			var providerID atomic.Int64
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
				relayCalls.Add(1)
				reply := func(value any) {
					_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": value})
				}
				switch req.URL.Path {
				case "/api/v1/admin/users/42":
					relayUserID := 42
					if tc.wrongUser {
						relayUserID = 43
					}
					var memberships []any
					if !tc.noMembership {
						memberships = []any{map[string]any{
							"status": "active", "group": map[string]any{
								"id": 5, "name": "Synthetic Group", "platform": "openai",
								"status": "active", "allow_messages_dispatch": true,
							},
						}}
					}
					reply(map[string]any{"id": relayUserID, "status": tc.upstreamStatus, "subscriptions": memberships})
				case "/api/v1/admin/users":
					reply(map[string]any{"items": []any{}, "page": 1, "pages": 1})
				case "/api/v1/admin/groups/5":
					if tc.groupFailure {
						w.WriteHeader(http.StatusServiceUnavailable)
						return
					}
					group := map[string]any{"id": 5, "platform": "openai", "status": "active"}
					for key, value := range tc.groupOverride {
						group[key] = value
					}
					reply(group)
				case "/api/v1/admin/users/42/api-keys":
					if tc.revokeOnKeys == "employee" {
						if _, err := env.client.User.UpdateOneID(env.userID).SetRelayDisabledAt(time.Now()).Save(ctx); err != nil {
							t.Errorf("disable fixture employee: %v", err)
						}
					}
					if tc.revokeOnKeys == "provider" {
						if _, err := env.client.RelayProvider.UpdateOneID(int(providerID.Load())).AddConfigurationVersion(1).Save(ctx); err != nil {
							t.Errorf("change fixture provider: %v", err)
						}
					}
					candidate := map[string]any{
						"id": 7, "user_id": 42, "group_id": 5, "key": personalKey, "status": "active",
						"group": map[string]any{"id": 5, "platform": "openai"},
					}
					for key, value := range tc.keyOverride {
						candidate[key] = value
					}
					reply(map[string]any{"items": []any{candidate}, "page": 1, "pages": 1})
				default:
					modelCalls.Add(1)
					w.WriteHeader(http.StatusBadGateway)
				}
			}))
			defer server.Close()

			adminKey, err := encryptAESGCM("synthetic-admin-key", "0000000000000000000000000000000000000000000000000000000000000000")
			if err != nil {
				t.Fatal(err)
			}
			provider := env.client.RelayProvider.Create().SetName("synthetic-relay").
				SetDisplayName("Synthetic Relay").SetBaseURL(server.URL).
				SetAdminAPIKey(adminKey).SetEnabled(!tc.disableRelay).SaveX(ctx)
			providerID.Store(int64(provider.ID))

			w := doRequest(env, http.MethodPost, fmt.Sprintf("/api/v1/user/providers/%d/test", provider.ID), map[string]any{
				"group_id": "5", "platform": "openai", "model": "synthetic-model", "protocol": tc.protocol,
			})
			wantStatus := tc.wantStatus
			if wantStatus == 0 {
				wantStatus = http.StatusOK
			}
			if w.Code != wantStatus || !strings.Contains(w.Body.String(), tc.wantMessage) {
				t.Fatalf("probe status = %d, body = %s, want %d and %q", w.Code, w.Body.String(), wantStatus, tc.wantMessage)
			}
			result := parseResponse(t, w)
			if wantStatus == http.StatusOK && result["data"].(map[string]any)["success"] != false {
				t.Fatal("ineligible probe reported success")
			}
			if strings.Contains(w.Body.String(), personalKey) || modelCalls.Load() != 0 {
				t.Fatal("ineligible probe exposed its Key or issued an inference request")
			}
			if (tc.disableUser || tc.disableRelay) && relayCalls.Load() != 0 {
				t.Fatal("local rejection made an upstream Relay call")
			}
		})
	}
}
