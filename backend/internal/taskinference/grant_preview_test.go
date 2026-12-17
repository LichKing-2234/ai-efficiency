package taskinference

import (
	"testing"
	"time"
)

func TestGrantPreviewBindsIntentAndGrantTerms(t *testing.T) {
	signer, err := NewGrantPreviewSigner("test-only-AE-private-signing-key")
	if err != nil {
		t.Fatal(err)
	}
	other, err := NewGrantPreviewSigner("test-only-different-AE-private-key")
	if err != nil {
		t.Fatal(err)
	}
	now := time.Date(2030, time.June, 18, 12, 0, 0, 0, time.UTC)
	grant := GrantInput{
		IntegrationID: "test-aw", RootDispatch: "42", UserID: 8, OIDCIssuer: "https://identity.example.com",
		OIDCSubject: "employee-a", ProviderID: 6, ProviderVersion: 2,
		ProviderOrigin: "https://relay.example.com", RelayUserID: 7, GroupID: 3, KeyID: 9,
		BillingBucket: "subscription", SubscriptionID: 4, Model: "synthetic-model", Protocol: "responses",
		BudgetMicros: 500, OperationMaximumMicros: 100, ExpiresAt: now.Add(time.Hour),
	}
	const intent = "test-only-consent-assertion"
	intentExpires := now.Add(time.Minute)
	token, expires, err := signer.Sign(intent, intentExpires, grant, now)
	if err != nil || !expires.Equal(intentExpires) || !signer.Verify(token, intent, grant, now) {
		t.Fatalf("could not verify the review before intent expiry: %v", err)
	}
	if signer.Verify(token, intent, grant, expires) || signer.Verify(token, intent+"2", grant, now) ||
		other.Verify(token, intent, grant, now) || signer.Verify(token+"A", intent, grant, now) {
		t.Fatal("an expired, altered or cross-origin review was accepted")
	}
	mutations := map[string]func(*GrantInput){
		"root dispatch":   func(g *GrantInput) { g.RootDispatch = "43" },
		"employee id":     func(g *GrantInput) { g.UserID++ },
		"employee OIDC":   func(g *GrantInput) { g.OIDCSubject = "employee-b" },
		"provider":        func(g *GrantInput) { g.ProviderVersion++ },
		"Key":             func(g *GrantInput) { g.KeyID++ },
		"group":           func(g *GrantInput) { g.GroupID++ },
		"billing source":  func(g *GrantInput) { g.BillingBucket, g.SubscriptionID = "wallet", 0 },
		"subscription":    func(g *GrantInput) { g.SubscriptionID++ },
		"model":           func(g *GrantInput) { g.Model = "different-model" },
		"protocol":        func(g *GrantInput) { g.Protocol = "messages" },
		"budget":          func(g *GrantInput) { g.BudgetMicros-- },
		"operation limit": func(g *GrantInput) { g.OperationMaximumMicros++ },
		"grant expiry":    func(g *GrantInput) { g.ExpiresAt = g.ExpiresAt.Add(time.Second) },
	}
	for name, mutate := range mutations {
		t.Run(name, func(t *testing.T) {
			changed := grant
			mutate(&changed)
			if signer.Verify(token, intent, changed, now) {
				t.Fatal("changed grant terms passed review")
			}
		})
	}
	_, maxExpiry, err := signer.Sign(intent, now.Add(time.Hour), grant, now)
	if err != nil || !maxExpiry.Equal(now.Add(2*time.Minute)) {
		t.Fatalf("unbounded review validity: %v, expiry %v", err, maxExpiry)
	}
}
