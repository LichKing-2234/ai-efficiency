package workitems

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/ent/quotaresetrequest"
	"github.com/ai-efficiency/backend/internal/testdb"
)

func TestCountsColdRelayTimeoutPreservesLocalQueuesAndRetries(t *testing.T) {
	ctx := t.Context()
	db := testdb.Open(t)
	admin := createWorkItemsUser(t, ctx, db, "alice", "alice@example.com", intPtr(1001), "admin")
	user := createWorkItemsUser(t, ctx, db, "bob", "bob@example.org", intPtr(1002), "user")
	requester := createWorkItemsUser(t, ctx, db, "charlie", "charlie@example.com", intPtr(1003), "user")
	createWorkItemsQuotaRequest(t, ctx, db, requester.ID, 1003, 1, "42", quotaresetrequest.StatusWorkflowPending, []int{admin.ID, user.ID})
	createWorkItemsQuotaRequest(t, ctx, db, requester.ID, 1003, 1, "43", quotaresetrequest.StatusPending, nil)
	revisions := NewRevisionStore(db)
	if err := revisions.Ensure(ctx); err != nil {
		t.Fatal(err)
	}
	for _, tc := range []struct {
		role  string
		actor int
		want  CountsResponse
	}{
		{"admin", admin.ID, CountsResponse{QuotaResetApprovalCount: 1, QuotaResetAdminCount: 2, OffboardingCount: 1, TotalCount: 3}},
		{"user", user.ID, CountsResponse{QuotaResetApprovalCount: 1, TotalCount: 1}},
	} {
		t.Run(tc.role, func(t *testing.T) {
			store := newFakeCountsStore()
			cache := testCountsCache(t, store, revisions, "test", func(opts *CountsCacheOptions) {
				opts.RefreshTimeout = 500 * time.Millisecond
				opts.LeaseTTL = time.Second
			})
			lister := &countingProviderLister{release: make(chan struct{})}
			svc := NewService(db, &fakeOffboardingCounter{count: 1}, lister).WithCountsCache(cache)
			read := func(want CountsResponse) {
				t.Helper()
				got, err := svc.Counts(t.Context(), tc.actor, tc.role == "admin")
				if err != nil || got == nil || *got != want {
					t.Fatalf("counts = %+v, error = %v, want %+v", got, err, want)
				}
			}
			degraded := tc.want
			degraded.AIAccessUnavailable = true
			read(degraded)
			if store.setCalls != 0 || len(store.leases) != 0 {
				t.Fatalf("degraded counts: writes=%d leases=%d", store.setCalls, len(store.leases))
			}
			close(lister.release)
			recovered := tc.want
			recovered.AIAccessSetupCount = 1
			recovered.TotalCount++
			read(recovered)
			read(recovered)
			if lister.calls.Load() != 2 || store.setCalls != 1 {
				t.Fatalf("provider reads=%d writes=%d, want two reads and one successful write", lister.calls.Load(), store.setCalls)
			}
		})
	}
}

func TestCountsUncachedCallerCancellationDuringAccessRead(t *testing.T) {
	db := testdb.Open(t)
	actor := createWorkItemsUser(t, t.Context(), db, "alice", "alice@example.com", intPtr(1001), "user")
	lister := &countingProviderLister{started: make(chan struct{}), release: make(chan struct{})}
	svc := NewService(db, nil, lister)
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	go func() {
		select {
		case <-lister.started:
			cancel()
		case <-ctx.Done():
		}
	}()
	counts, err := svc.Counts(ctx, actor.ID, false)
	if !errors.Is(err, context.Canceled) || counts != nil {
		t.Fatalf("counts = %+v, error = %v, want caller cancellation", counts, err)
	}
}
