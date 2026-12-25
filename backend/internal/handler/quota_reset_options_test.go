package handler

import (
	"context"
	"net/http"
	"reflect"
	"strings"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/internal/owneraccount"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/relayruntime"
)

func TestQuotaResetOptionsPreserveUnreportedUsage(t *testing.T) {
	env := setupOwnerAccountEnv(t, nil)
	env.alice.Update().SetRelayUserID(1001).SaveX(context.Background())
	env.upstream.subscriptions = []map[string]any{{
		"user_id": 1001, "group_id": 5, "status": "active",
		"group": map[string]any{
			"id": 5, "name": "Group Alpha", "platform": "openai",
			"daily_limit_usd": 10, "weekly_limit_usd": 80, "monthly_limit_usd": 200,
		},
		"daily_usage_usd": 0, "monthly_usage_usd": nil,
	}}
	response := env.request(http.MethodGet, "/api/v1/user/quota-reset/options", nil, env.aliceAuth)
	group := env.data(t, response)["groups"].([]any)[0].(map[string]any)
	for key, want := range map[string]any{"daily_usage_usd": float64(0), "weekly_usage_usd": nil, "monthly_usage_usd": nil} {
		if got, present := group[key]; !present || got != want {
			t.Errorf("%s = %v (present %v), want %v", key, got, present, want)
		}
	}
}

func TestQuotaResetOptionsOwnerDirectoryEdgeCases(t *testing.T) {
	for _, tt := range []struct {
		name, credits string
		modify        func(map[string]any)
	}{
		{"bare group ids", "available", func(account map[string]any) {
			delete(account, "groups")
			delete(account, "account_groups")
			account["group_ids"] = []int{5, 5, 0}
		}},
		{"link without display name", "available", func(account map[string]any) {
			delete(account, "groups")
			account["account_groups"] = []any{map[string]any{"group_id": 5}}
		}},
		{"group without display name", "available", func(account map[string]any) {
			delete(account, "account_groups")
			account["groups"] = []any{map[string]any{"id": 5}}
		}},
		{"invalid expiry", "unknown", func(account map[string]any) {
			ownerAccountResetCredits(account, 1, "unparseable")
		}},
		{"missing expiry", "unknown", func(account map[string]any) {
			account["extra"].(map[string]any)["codex_reset_credit_snapshot"] = map[string]any{"available_count": 1}
		}},
		{"expired", "none", func(account map[string]any) {
			ownerAccountResetCredits(account, 1, "2000-01-01T00:00:00Z")
		}},
		{"zero overrides stale details", "none", func(account map[string]any) {
			account["extra"].(map[string]any)["codex_reset_credit_snapshot"].(map[string]any)["available_count"] = 0
		}},
		{"trim local address", "available", nil},
	} {
		t.Run(tt.name, func(t *testing.T) {
			env := setupOwnerAccountEnv(t, nil)
			u := env.alice.Update().SetRelayUserID(1001)
			if tt.modify == nil {
				u.SetEmail("\tALICE@example.com\u00a0")
			}
			u.SaveX(context.Background())
			env.upstream.subscriptions = []relay.UserSubscription{{
				UserID: 1001, GroupID: 5, Status: "active", Group: &relay.Group{ID: 5, Name: "Group Alpha", Platform: "openai"},
			}}
			account := ownerAccountWire(11, "Example", "alice@example.com", "openai", "oauth")
			if tt.modify != nil {
				tt.modify(account)
			}
			env.upstream.setAccounts(account)
			response := env.request(http.MethodGet, "/api/v1/user/quota-reset/options", nil, env.aliceAuth)
			group := env.data(t, response)["groups"].([]any)[0].(map[string]any)
			want := map[string]any{"enabled": true, "owners": []any{map[string]any{"name": "alice", "self": true, "credits": tt.credits}}}
			if !reflect.DeepEqual(group["owner_reset"], want) {
				t.Fatalf("owner guidance = %v, want %v", group["owner_reset"], want)
			}
		})
	}
}

func TestQuotaResetOptionsLimitOwnerGuidanceToSubscribedGroups(t *testing.T) {
	env := setupOwnerAccountEnv(t, nil)
	env.alice.Update().SetRelayUserID(1001).SaveX(context.Background())
	limit := 100.0
	env.upstream.subscriptions = []relay.UserSubscription{
		{UserID: 1001, GroupID: 5, Status: "active", Group: &relay.Group{ID: 5, Name: "Group Alpha", Platform: "openai"}},
		{UserID: 1001, GroupID: 6, Status: "active", Group: &relay.Group{ID: 6, Name: "Group Beta", Platform: "openai", WeeklyLimitUSD: &limit}},
		{UserID: 1001, GroupID: 7, Status: "active", Group: &relay.Group{ID: 7, Name: "Group Gamma", Platform: "openai"}},
		{UserID: 1001, GroupID: 8, Status: "active", Group: &relay.Group{ID: 8, Name: "Group Omega", Platform: "openai"}},
	}
	other := ownerAccountWire(12, "Private name", "unmapped@example.com", "openai", "oauth")
	other["groups"] = []any{map[string]any{"id": 7, "name": "Group Alpha"}}
	delete(other, "account_groups")
	env.upstream.setAccounts(
		ownerAccountWire(11, " BOB@Example.org ", " ALICE@example.com ", "openai", "oauth"),
		other,
		ownerAccountShadow(ownerAccountWire(13, "Shadow", env.admin.Email, "openai", "oauth"), 11),
		ownerAccountWire(14, "Key", env.admin.Email, "openai", "api_key"),
	)

	response := env.request(http.MethodGet, "/api/v1/user/quota-reset/options", nil, env.aliceAuth)
	if response.Code != http.StatusOK {
		t.Fatalf("options status = %d, want 200", response.Code)
	}
	groups := env.data(t, response)["groups"].([]any)
	want := map[string]any{
		"enabled": true,
		"owners": []any{
			map[string]any{"name": "alice", "self": true, "credits": "available"},
			map[string]any{"name": "bob", "self": false, "credits": "available"},
		},
	}
	if len(groups) != 4 || !reflect.DeepEqual(groups[0].(map[string]any)["owner_reset"], want) ||
		groups[1].(map[string]any)["owner_reset"] != nil ||
		!reflect.DeepEqual(groups[2].(map[string]any)["owner_reset"], map[string]any{"enabled": true, "owners": []any{}}) ||
		groups[3].(map[string]any)["owner_reset"] != nil {
		t.Fatalf("unexpected group guidance: %#v", groups)
	}
	for _, private := range []string{"@", "Private name", "account_id", "must-not-surface", "credentials", "expires_at"} {
		if strings.Contains(response.Body.String(), private) {
			t.Fatalf("reset options exposed %q", private)
		}
	}
	rejected := env.request(http.MethodPost, "/api/v1/user/quota-reset/requests", map[string]any{"group_id": "5", "reason": "Test"}, env.aliceAuth)
	if !strings.Contains(rejected.Body.String(), "subscription_limit_required") {
		t.Fatalf("unlimited group request should fail, got %s", rejected.Body.String())
	}
	calls, _, _, _, _ := env.upstream.snapshot()
	var directoryReads int
	for _, call := range calls {
		if call == "GET /api/v1/admin/accounts" {
			directoryReads++
		}
		if !strings.HasPrefix(call, "GET ") {
			t.Fatalf("options or denied creation caused an upstream write: %s", call)
		}
	}
	if directoryReads != 1 {
		t.Fatalf("directory reads = %d, want one for all unlimited groups", directoryReads)
	}
}

func TestQuotaResetOptionsSkipOwnerDirectoryForUnrelatedSubscriptions(t *testing.T) {
	env := setupOwnerAccountEnv(t, nil)
	env.alice.Update().SetRelayUserID(1001).SaveX(context.Background())
	limit := 100.0
	env.upstream.subscriptions = []relay.UserSubscription{
		{UserID: 1001, GroupID: 5, Status: "active", Group: &relay.Group{ID: 5, Platform: "openai", DailyLimitUSD: &limit}},
		{UserID: 1001, GroupID: 6, Status: "active", Group: &relay.Group{ID: 6, Platform: "anthropic"}},
		{UserID: 1001, GroupID: 7, Status: "inactive", Group: &relay.Group{ID: 7, Platform: "openai"}},
		{UserID: 1002, GroupID: 8, Status: "active", Group: &relay.Group{ID: 8, Platform: "openai"}},
	}
	response := env.request(http.MethodGet, "/api/v1/user/quota-reset/options", nil, env.aliceAuth)
	if groups := env.data(t, response)["groups"].([]any); len(groups) != 2 || strings.Contains(response.Body.String(), "owner_reset") {
		t.Fatalf("unexpected subscription options: %#v", groups)
	}
	calls, _, _, _, _ := env.upstream.snapshot()
	if !reflect.DeepEqual(calls, []string{"GET /api/v1/admin/users/1001/subscriptions"}) {
		t.Fatalf("unexpected upstream requests: %v", calls)
	}
}

func TestQuotaResetOptionsDoNotGiveStaleResetAdvice(t *testing.T) {
	now := time.Now()
	env := setupOwnerAccountEnvWithRuntime(t, func(o *owneraccount.Options) {
		o.MutationsEnabled = false
	}, relayruntime.Options{Now: func() time.Time { return now }})
	env.alice.Update().SetRelayUserID(1001).SaveX(context.Background())
	env.admin.Update().SetRelayDisabledAt(now).SaveX(context.Background())
	env.upstream.subscriptions = []relay.UserSubscription{
		{UserID: 1001, GroupID: 5, Status: "active", Group: &relay.Group{ID: 5, Name: "Group Alpha", Platform: "openai"}},
	}
	unknown := ownerAccountWire(11, "Holder", env.alice.Email, "openai", "oauth")
	delete(unknown["extra"].(map[string]any), "codex_reset_credit_snapshot")
	missingCount := ownerAccountWire(16, "Holder", env.alice.Email, "openai", "oauth")
	delete(missingCount["extra"].(map[string]any)["codex_reset_credit_snapshot"].(map[string]any), "available_count")
	noCredits := ownerAccountWire(15, "Holder", env.bob.Email, "openai", "oauth")
	// An explicit zero must take precedence over an old unexpired detail.
	noCredits["extra"].(map[string]any)["codex_reset_credit_snapshot"].(map[string]any)["available_count"] = 0
	env.upstream.setAccounts(
		unknown,
		missingCount,
		noCredits,
		ownerAccountResetCredits(ownerAccountWire(12, "Holder", env.alice.Email, "openai", "oauth"), 0, ""),
		ownerAccountResetCredits(ownerAccountWire(13, "Holder", env.bob.Email, "openai", "oauth"), 1, "2000-01-01T00:00:00Z"),
		ownerAccountWire(14, "Holder", env.admin.Email, "openai", "oauth"),
	)
	read := func() map[string]any {
		t.Helper()
		response := env.request(http.MethodGet, "/api/v1/user/quota-reset/options", nil, env.aliceAuth)
		groups := env.data(t, response)["groups"].([]any)
		if len(groups) != 1 || groups[0].(map[string]any)["group_id"] != "5" {
			t.Fatalf("directory availability changed options: %#v", groups)
		}
		return groups[0].(map[string]any)["owner_reset"].(map[string]any)
	}
	want := map[string]any{
		"enabled": false,
		"owners": []any{
			map[string]any{"name": "alice", "self": true, "credits": "unknown"},
			map[string]any{"name": "bob", "self": false, "credits": "none"},
		},
	}
	if guide := read(); !reflect.DeepEqual(guide, want) {
		t.Fatalf("expected unknown, expired and disabled owners to be distinct, got %#v", guide)
	}
	now = now.Add(6 * time.Minute)
	env.upstream.mu.Lock()
	env.upstream.directoryStatus = http.StatusServiceUnavailable
	env.upstream.mu.Unlock()
	if guide := read(); guide["unavailable"] != true || guide["owners"] != nil {
		t.Fatalf("stale owners should not be disclosed when the directory fails: %#v", guide)
	}
}
