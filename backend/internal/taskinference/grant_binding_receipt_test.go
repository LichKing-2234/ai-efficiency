package taskinference

import (
	"encoding/json"
	"maps"
	"strconv"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/golang-jwt/jwt/v5"
)

func TestSignGrantBindingReceipt(t *testing.T) {
	verifier, secret := testVerifier(t)
	now := assertionTestTime.Add(123 * time.Millisecond)
	grant := ent.AutoWonderTaskGrant{
		IntegrationID: testIntegration, RootDispatch: "10037", PublicID: testGrant,
		OidcIssuer: testIssuer, OidcSubject: "employee-subject-example", Model: "test-model",
		Protocol: "messages", BudgetMicros: 9007199254740993, ExpiresAt: now.Add(2 * time.Minute),
	}
	for _, tc := range []struct {
		name     string
		issuedAt time.Time
		deadline time.Time
	}{
		{"grant expires first", now, grant.ExpiresAt},
		{"replayed approval gets fresh issue time", now.Add(time.Second), grant.ExpiresAt},
		{"receipt expires first", now.Add(-10 * time.Minute), now.Add(-5 * time.Minute)},
	} {
		t.Run(tc.name, func(t *testing.T) {
			raw, err := verifier.SignGrantBindingReceipt(&grant, tc.issuedAt)
			if err != nil {
				t.Fatal(err)
			}
			claims := jwt.MapClaims{}
			token, err := jwt.NewParser(jwt.WithValidMethods([]string{"HS256"}), jwt.WithJSONNumber(), jwt.WithStrictDecoding(),
				jwt.WithIssuer(testIntegration), jwt.WithAudience(grantBindingReceiptAudience),
				jwt.WithExpirationRequired(), jwt.WithTimeFunc(func() time.Time { return tc.issuedAt })).
				ParseWithClaims(raw, claims, func(_ *jwt.Token) (any, error) { return secret, nil })
			if err != nil || !token.Valid || len(token.Header) != 2 || token.Header["typ"] != "JWT" || token.Header["alg"] != "HS256" {
				t.Fatalf("invalid grant receipt signature/header: %v", err)
			}
			integer := func(n int64) json.Number { return json.Number(strconv.FormatInt(n, 10)) }
			want := jwt.MapClaims{
				"iss": testIntegration, "aud": grantBindingReceiptAudience, "sub": grant.RootDispatch, "kind": "grant",
				"employee_issuer": testIssuer, "employee_subject": grant.OidcSubject, "grant_id": testGrant,
				"model": grant.Model, "protocol": grant.Protocol, "budget_micros": integer(grant.BudgetMicros),
				"grant_expires_at": integer(grant.ExpiresAt.Unix()), "iat": integer(tc.issuedAt.Unix()), "exp": integer(tc.deadline.Unix()),
			}
			if !maps.Equal(claims, want) {
				t.Fatalf("grant receipt did not preserve its exact claims: %#v", claims)
			}
			for _, kind := range []string{AssertionConsent, AssertionExecute} {
				if _, err := verifier.Verify(raw, kind, tc.issuedAt); err == nil {
					t.Fatalf("AE accepted its own receipt as a %s assertion", kind)
				}
			}
		})
	}
}

func TestSignGrantBindingReceiptRejectsUnavailableGrant(t *testing.T) {
	verifier, _ := testVerifier(t)
	now := assertionTestTime
	for _, tc := range []struct {
		name   string
		mutate func(*ent.AutoWonderTaskGrant)
	}{
		{"foreign integration", func(g *ent.AutoWonderTaskGrant) { g.IntegrationID = "another-app" }},
		{"noncanonical root", func(g *ent.AutoWonderTaskGrant) { g.RootDispatch = "010037" }},
		{"revoked", func(g *ent.AutoWonderTaskGrant) { g.RevokedAt = &now }},
		{"expired", func(g *ent.AutoWonderTaskGrant) { g.ExpiresAt = now }},
		{"no whole receipt second", func(g *ent.AutoWonderTaskGrant) { g.ExpiresAt = now.Add(time.Millisecond) }},
		{"invalid grant ID", func(g *ent.AutoWonderTaskGrant) { g.PublicID = "invalid" }},
		{"invalid company identity", func(g *ent.AutoWonderTaskGrant) { g.OidcSubject = "subject\n" }},
		{"invalid budget", func(g *ent.AutoWonderTaskGrant) { g.BudgetMicros = 0 }},
		{"invalid protocol", func(g *ent.AutoWonderTaskGrant) { g.Protocol = "generate_content" }},
	} {
		t.Run(tc.name, func(t *testing.T) {
			grant := ent.AutoWonderTaskGrant{
				IntegrationID: testIntegration, RootDispatch: "10037", PublicID: testGrant,
				OidcIssuer: testIssuer, OidcSubject: "employee-subject-example", Model: "test-model",
				Protocol: "messages", BudgetMicros: 200, ExpiresAt: now.Add(time.Hour),
			}
			tc.mutate(&grant)
			if receipt, err := verifier.SignGrantBindingReceipt(&grant, now); err == nil || receipt != "" {
				t.Fatal("invalid grant received a binding receipt")
			}
		})
	}
}
