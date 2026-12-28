package quotareset

import (
	"context"
	"errors"
	"testing"

	"github.com/ai-efficiency/backend/ent/quotaresetrequestevent"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/testdb"
)

func TestRequesterHistoryAfterCancellationAndResubmission(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	alice := createQuotaResetUser(t, ctx, client, "alice", "alice@example.com", intPtr(1001), "user")
	bob := createQuotaResetUser(t, ctx, client, "bob", "bob@example.org", intPtr(1002), "user")
	provider := createQuotaResetRelayProvider(t, ctx, client)
	aliceSubscription := activeQuotaResetSubscription(42, "Group Alpha")
	bobSubscription := aliceSubscription
	bobSubscription.ID++
	bobSubscription.UserID = 1002
	fake := &fakeQuotaResetProvider{subscriptions: []relay.UserSubscription{aliceSubscription, bobSubscription}}
	svc := NewService(client, fakeProviderResolver(provider.ID, fake), NewApproverResolver(client), nil)

	create := func(actor int, reason string) int {
		t.Helper()
		request, err := svc.CreateRequest(ctx, CreateRequestInput{RequesterUserID: actor, GroupID: "42", Reason: reason})
		if err != nil {
			t.Fatal(err)
		}
		return request.ID
	}

	first := create(alice.ID, "Build")
	other := create(bob.ID, "Review")
	if _, err := svc.Cancel(ctx, alice.ID, first); err != nil {
		t.Fatal(err)
	}
	if _, err := svc.Cancel(ctx, alice.ID, first); !errors.Is(err, ErrInvalidStatus) {
		t.Fatalf("repeat cancel returned %v, want invalid status", err)
	}
	replacement := create(alice.ID, "Rebuild")

	// Read through a fresh service to verify persisted ownership and public status.
	reader := NewService(client, nil, nil, nil)
	for actor, want := range map[int]map[int]string{
		alice.ID: {first: "cancelled", replacement: "pending"},
		bob.ID:   {other: "pending"},
	} {
		history, err := reader.ListMine(ctx, actor, ListParams{})
		if err != nil {
			t.Fatal(err)
		}
		if history.Total != len(want) || len(history.Items) != len(want) {
			t.Fatalf("actor %d got %d rows, total %d, want %d", actor, len(history.Items), history.Total, len(want))
		}
		for _, row := range history.Items {
			if row.RequesterUserID != actor || row.Status != want[row.ID] {
				t.Fatalf("actor %d saw request %d for %d with status %q", actor, row.ID, row.RequesterUserID, row.Status)
			}
			delete(want, row.ID)
		}
	}
	event := client.QuotaResetRequestEvent.Query().Where(
		quotaresetrequestevent.EventTypeEQ(quotaresetrequestevent.EventTypeCancelled),
	).OnlyX(ctx)
	if event.RequestID != first || event.ActorUserID == nil || *event.ActorUserID != alice.ID {
		t.Fatal("cancellation audit does not identify the original requester and request")
	}
}
