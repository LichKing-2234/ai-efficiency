package owneraccount

import (
	"context"
	"database/sql"
	"slices"
	"testing"

	"github.com/ai-efficiency/backend/ent/user"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/testdb"
	"go.uber.org/zap"
)

type probeScopeDirectory struct {
	relay.Provider
	accounts  []relay.OwnerAccount
	platforms []string
}

func (d *probeScopeDirectory) ListOwnerAccounts(_ context.Context, platform string) ([]relay.OwnerAccount, error) {
	d.platforms = append(d.platforms, platform)
	return d.accounts, nil
}

type probeScopeRuntime struct {
	ProviderRuntime
	directory *probeScopeDirectory
}

func (r probeScopeRuntime) Resolve(_ context.Context, _ int) (relay.Provider, error) {
	return r.directory, nil
}

func TestProbeAccountIDsUsesCurrentOwnerScope(t *testing.T) {
	ctx := context.Background()
	client, dsn := testdb.OpenWithDSN(t)
	db, err := sql.Open("postgres", dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()

	actor := client.User.Create().SetUsername("alice").SetEmail("alice@example.com").
		SetAuthSource(user.AuthSourceOidc).SaveX(ctx)
	provider := client.RelayProvider.Create().SetName("primary").SetDisplayName("Primary").
		SetBaseURL("https://relay.example.test").SetAdminAPIKey("fixture-only").SetDefaultModel("fixture").
		SetEnabled(true).SetIsPrimary(true).SaveX(ctx)
	directory := &probeScopeDirectory{accounts: []relay.OwnerAccount{
		{ID: 13, Email: actor.Email, Platform: "openai", Type: "oauth"},
		{ID: 17, Email: "bob@example.org", Platform: "openai", Type: "oauth"},
		{ID: 19, Email: actor.Email, Platform: "openai", Type: "apikey"},
		{ID: 23, Email: actor.Email, Platform: "openai", Type: "oauth", Shadow: true},
	}}
	service, err := NewService(client, db, probeScopeRuntime{directory: directory}, zap.NewNop(), Options{})
	if err != nil {
		t.Fatal(err)
	}
	const probeSource = "https://relay.example.test/api/v1"
	ids, err := service.ProbeAccountIDs(ctx, actor.ID, actor.Email, probeSource)
	if err != nil || !slices.Equal(ids, []int64{13}) {
		t.Fatalf("unexpected owner scope: %v, %v", ids, err)
	}
	if _, err := service.ProbeAccountIDs(ctx, actor.ID, "bob@example.org", probeSource); err == nil {
		t.Fatal("accepted different actor email")
	}
	if _, err := service.ProbeAccountIDs(ctx, actor.ID, actor.Email, "https://other.example.test/api/v1"); err == nil {
		t.Fatal("accepted a different Probe account directory")
	}
	directory.accounts[0].Email = "bob@example.org"
	ids, err = service.ProbeAccountIDs(ctx, actor.ID, actor.Email, probeSource)
	if err != nil || len(ids) != 0 {
		t.Fatalf("served outdated account ownership: %v, %v", ids, err)
	}
	client.RelayProvider.UpdateOneID(provider.ID).SetBaseURL("https://other.example.test").SaveX(ctx)
	if _, err := service.ProbeAccountIDs(ctx, actor.ID, actor.Email, probeSource); err == nil {
		t.Fatal("accepted the same provider ID after its account directory changed")
	}
	if !slices.Equal(directory.platforms, []string{"openai", "openai"}) {
		t.Fatalf("unexpected account directory actions: %v", directory.platforms)
	}
}
