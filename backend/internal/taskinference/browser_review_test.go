package taskinference

import (
	"context"
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/internal/authstate"
	"github.com/alicebob/miniredis/v2"
	redis "github.com/redis/go-redis/v9"
)

func TestBrowserReviewStateAcrossRedisReplicas(t *testing.T) {
	ctx := context.Background()
	server := miniredis.RunT(t)
	open := func() *BrowserReviewStore {
		client := redis.NewClient(&redis.Options{Addr: server.Addr()})
		t.Cleanup(func() { _ = client.Close() })
		return NewBrowserReviewStore(authstate.NewRedisStore(client, "review-service-test"))
	}
	first, second := open(), open()
	now := time.Date(2030, time.June, 18, 12, 0, 0, 0, time.UTC)
	intent := Assertion{
		Kind: AssertionConsent, IntegrationID: "test-aw", RootDispatch: "15",
		EmployeeIssuer: "https://identity.example.com", EmployeeSubject: "employee-a",
		ExpiresAt: now.Add(time.Minute),
	}
	code, initial, err := first.Start(ctx, intent, now)
	if err != nil || len(code) != 43 || !initial.ExpiresAt.Equal(now.Add(10*time.Minute)) {
		t.Fatalf("failed to issue opaque review, error %v", err)
	}
	view, err := second.Read(ctx, code, now)
	if err != nil || !view.Matches(intent) {
		t.Fatalf("review unavailable to second replica, error %v", err)
	}
	for _, key := range server.Keys() {
		if strings.Contains(key, code) {
			t.Fatal("the raw review code was retained as a Redis key")
		}
	}
	if pending, err := second.Confirmation(ctx, view, now); err != nil || pending != nil {
		t.Fatalf("review unexpectedly confirmed: %v", err)
	}
	grant := GrantInput{
		IntegrationID: intent.IntegrationID, RootDispatch: intent.RootDispatch,
		OIDCIssuer: intent.EmployeeIssuer, OIDCSubject: intent.EmployeeSubject, BudgetMicros: 500,
	}
	wrong := grant
	wrong.OIDCSubject = "employee-b"
	if err := first.Confirm(ctx, view, wrong, now); !errors.Is(err, ErrGrantConflict) {
		t.Fatalf("cross-user review accepted: %v", err)
	}
	if err := first.Confirm(ctx, view, grant, now); err != nil {
		t.Fatal(err)
	}
	if err := second.Confirm(ctx, view, grant, now); err != nil {
		t.Fatalf("the same confirmed terms cannot be recovered after a lost response: %v", err)
	}
	wrong = grant
	wrong.BudgetMicros--
	if err := second.Confirm(ctx, view, wrong, now); !errors.Is(err, ErrGrantConflict) {
		t.Fatalf("previously confirmed terms were changed: %v", err)
	}
	confirmed, err := second.Confirmation(ctx, view, now)
	if err != nil || confirmed == nil || confirmed.BudgetMicros != grant.BudgetMicros {
		t.Fatalf("exact confirmed terms missing on second replica: %v", err)
	}
	server.FastForward(10 * time.Minute)
	if _, err := first.Read(ctx, code, now.Add(10*time.Minute)); !errors.Is(err, ErrBrowserReviewNotFound) {
		t.Fatalf("expired review still readable: %v", err)
	}
	if len(server.Keys()) != 0 {
		t.Fatal("handoff or confirmation outlived the review TTL")
	}
}
