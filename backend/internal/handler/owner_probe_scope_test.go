package handler

import (
	"context"
	"slices"
	"testing"
)

func TestProbeAccountIDsUsesCurrentOwnerScope(t *testing.T) {
	ctx := context.Background()
	env := setupOwnerAccountEnv(t, nil)
	env.upstream.setAccounts(
		ownerAccountWire(13, "first-account", env.alice.Email, "openai", "oauth"),
		ownerAccountWire(17, "second-account", env.bob.Email, "openai", "oauth"),
		ownerAccountWire(19, "excluded-api-key", env.alice.Email, "openai", "apikey"),
	)
	ids, err := env.service.ProbeAccountIDs(ctx, env.alice.ID, env.alice.Email, env.provider.ID)
	if err != nil || !slices.Equal(ids, []int64{13}) {
		t.Fatalf("unexpected owner scope: %v, %v", ids, err)
	}
	if _, err := env.service.ProbeAccountIDs(ctx, env.alice.ID, env.bob.Email, env.provider.ID); err == nil {
		t.Fatal("accepted different actor email")
	}
	if _, err := env.service.ProbeAccountIDs(ctx, env.alice.ID, env.alice.Email, env.provider.ID+1); err == nil {
		t.Fatal("accepted a different Probe provider")
	}
	env.upstream.setAccounts(ownerAccountWire(13, "transferred", env.bob.Email, "openai", "oauth"))
	ids, err = env.service.ProbeAccountIDs(ctx, env.alice.ID, env.alice.Email, env.provider.ID)
	if err != nil || len(ids) != 0 {
		t.Fatalf("served outdated account ownership: %v, %v", ids, err)
	}
	calls, _, _, _, _ := env.upstream.snapshot()
	if !slices.Equal(calls, []string{"GET /api/v1/admin/accounts", "GET /api/v1/admin/accounts"}) {
		t.Fatalf("unexpected upstream actions: %v", calls)
	}
}
