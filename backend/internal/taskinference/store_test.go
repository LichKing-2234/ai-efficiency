package taskinference

import (
	"context"
	"errors"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/internal/testdb"
	"github.com/google/uuid"
)

func TestTaskGrantAtomicallyBindsPayerAndOperationBudget(t *testing.T) {
	ctx := context.Background()
	client, dsn := testdb.OpenWithDSN(t)
	store := NewStore(client)
	now := time.Now().UTC().Truncate(time.Microsecond)
	input := GrantInput{
		IntegrationID: "test-integration", RootDispatch: "64",
		UserID: 8, OIDCIssuer: "https://id.example.test", OIDCSubject: "employee-a", UserUpdatedAt: now,
		ProviderID: 2, ProviderVersion: 1, ProviderOrigin: "https://relay.example.test",
		RelayUserID: 7, GroupID: 31, KeyID: 725, Platform: "openai", BillingBucket: "wallet",
		Protocol: "chat_completions", Model: "example-model",
		BudgetMicros: 100, OperationMaximumMicros: 50, ExpiresAt: now.Add(time.Hour),
	}
	grant, err := store.Approve(ctx, input, now)
	if err != nil {
		t.Fatal(err)
	}
	same, err := store.Approve(ctx, input, now)
	if err != nil || same.ID != grant.ID {
		t.Fatalf("repeat same consent: %v", err)
	}
	t.Run("browser review recovers only the active scoped grant", func(t *testing.T) {
		scope := BrowserReview{
			IntegrationID: input.IntegrationID, RootDispatch: input.RootDispatch,
			EmployeeIssuer: input.OIDCIssuer, EmployeeSubject: input.OIDCSubject,
		}
		recovered, err := store.ReadReviewedGrant(ctx, scope, nil, now)
		if err != nil || recovered == nil || recovered.ID != grant.ID {
			t.Fatalf("active approval was not recovered: %v", err)
		}
		changed := input
		changed.ExpiresAt = input.ExpiresAt.Add(time.Minute)
		if recovered, err := store.ReadReviewedGrant(ctx, scope, &changed, now); recovered != nil || !errors.Is(err, ErrGrantConflict) {
			t.Fatalf("confirmation with different terms did not reject old grant: %v", err)
		}
		if recovered, err := store.ReadReviewedGrant(ctx, scope, nil, input.ExpiresAt); recovered != nil || !errors.Is(err, ErrGrantInactive) {
			t.Fatalf("expired grant was recoverable: %v", err)
		}
		scope.EmployeeSubject = "employee-b"
		if recovered, err := store.ReadReviewedGrant(ctx, scope, nil, now); recovered != nil || err != nil {
			t.Fatalf("another employee's grant was discoverable: %v", err)
		}
	})
	input.UserID, input.KeyID = 9, 726
	if _, err := store.Approve(ctx, input, now); !errors.Is(err, ErrGrantConflict) {
		t.Fatalf("second payer must not rebind root: %v", err)
	}
	hash := strings.Repeat("a", 64)
	key := uuid.NewString()
	run := func(keys []string) []claimResult {
		t.Helper()
		var wg sync.WaitGroup
		results := make([]claimResult, len(keys))
		for i, operationKey := range keys {
			wg.Add(1)
			go func() {
				defer wg.Done()
				row, accepted, err := store.Claim(ctx, grant, operationKey, hash, now)
				results[i] = claimResult{row, accepted, err}
			}()
		}
		wg.Wait()
		return results
	}
	duplicates := make([]string, 16)
	for i := range duplicates {
		duplicates[i] = key
	}
	results := run(duplicates)
	first := results[0].op
	if first == nil {
		t.Fatalf("no first row: %v", results[0].err)
	}
	accepted := 0
	for _, result := range results {
		if result.err != nil || result.op.ID != first.ID || result.op.RelayOperationID != first.RelayOperationID {
			t.Fatalf("duplicate did not resolve first operation: %v", result.err)
		}
		if result.accepted {
			accepted++
		}
	}
	if accepted != 1 {
		t.Fatalf("same operation sent by %d claimants, want 1", accepted)
	}
	others := make([]string, 12)
	for i := range others {
		others[i] = uuid.NewString()
	}
	accepted = 0
	for _, result := range run(others) {
		switch {
		case result.accepted && result.err == nil:
			accepted++
		case errors.Is(result.err, ErrBudget):
		default:
			t.Fatalf("unexpected response to budget race: %v", result.err)
		}
	}
	if accepted != 1 {
		t.Fatalf("remaining budget reserved by %d requests, want 1", accepted)
	}
	correlator := uuid.NewString()
	if err := store.RecordReceipt(ctx, first, correlator); err != nil {
		t.Fatal(err)
	}
	if err := store.RecordReceipt(ctx, first, uuid.NewString()); !errors.Is(err, ErrReceipt) {
		t.Fatalf("overwriting first receipt must fail: %v", err)
	}
	fresh, err := ent.Open("postgres", dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer fresh.Close()
	restarted := NewStore(fresh)
	current, err := restarted.Read(ctx, grant.PublicID, grant.IntegrationID, grant.RootDispatch)
	if err != nil || current.ReservedMicros != 100 || current.KeyID != 725 {
		t.Fatalf("grant and reservations should persist across clients: %v", err)
	}
	row, acquired, err := restarted.Claim(ctx, current, key, hash, now)
	if err != nil || acquired || row.RelayOperationID != first.RelayOperationID ||
		row.FirstRelayRequestID == nil || *row.FirstRelayRequestID != correlator {
		t.Fatalf("restarted broker did not retain original operation and receipt: %v", err)
	}
	if _, _, err := restarted.Claim(ctx, current, key, strings.Repeat("b", 64), now); !errors.Is(err, ErrOperation) {
		t.Fatalf("same operation with changed input must fail: %v", err)
	}
	if err := restarted.Revoke(ctx, grant.PublicID, 9, now); !ent.IsNotFound(err) {
		t.Fatalf("another user tried to revoke grant: %v", err)
	}
	if err := restarted.Revoke(ctx, grant.PublicID, 8, now); err != nil {
		t.Fatal(err)
	}
	if _, _, err := store.Claim(ctx, current, uuid.NewString(), hash, now); !errors.Is(err, ErrGrantInactive) {
		t.Fatalf("stale grant cannot admit after owner revocation: %v", err)
	}
}

type claimResult struct {
	op       *ent.AutoWonderTaskOperation
	accepted bool
	err      error
}
