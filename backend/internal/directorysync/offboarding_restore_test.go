package directorysync

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/directoryoffboardingaction"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/testdb"
)

type fakeRelayEnablerResolver struct {
	enabler relay.UserEnabler
}

func (f fakeRelayEnablerResolver) ResolveRelayEnabler(_ context.Context, _ int) (relay.UserEnabler, error) {
	return f.enabler, nil
}

type fakeRelayEnabler struct {
	enabled []int64
	err     error
}

func (f *fakeRelayEnabler) EnableUser(_ context.Context, userID int64) error {
	if f.err != nil {
		return f.err
	}
	f.enabled = append(f.enabled, userID)
	return nil
}

func createSucceededDisableAction(t *testing.T, ctx context.Context, client *ent.Client, sourceID, userID, relayUserID, performedBy int, trigger directoryoffboardingaction.Trigger) *ent.DirectoryOffboardingAction {
	t.Helper()
	action, err := client.DirectoryOffboardingAction.Create().
		SetSourceID(sourceID).
		SetUserID(userID).
		SetRelayUserID(relayUserID).
		SetDirectoryRunID(0).
		SetAction(directoryoffboardingaction.ActionDisableRelayUser).
		SetStatus(directoryoffboardingaction.StatusSucceeded).
		SetTrigger(trigger).
		SetReason(offboardingReasonMissingFromDirectory).
		SetPerformedByUserID(performedBy).
		Save(ctx)
	if err != nil {
		t.Fatalf("create succeeded disable action for user %d: %v", userID, err)
	}
	return action
}

func markUserDisabled(t *testing.T, ctx context.Context, client *ent.Client, userID int, disabledAt time.Time, absentSince *time.Time) {
	t.Helper()
	update := client.User.UpdateOneID(userID).
		SetTokenValidAfter(disabledAt).
		SetRelayDisabledAt(disabledAt)
	if absentSince != nil {
		update.SetDirectoryAbsentSince(*absentSince)
	}
	if _, err := update.Save(ctx); err != nil {
		t.Fatalf("mark user %d disabled: %v", userID, err)
	}
}

func TestServiceRestoreCandidateReenablesUpstreamAndClearsLocalDisableState(t *testing.T) {
	client := testdb.Open(t)
	ctx := context.Background()
	completedAt := time.Date(2026, 7, 14, 9, 0, 0, 0, time.UTC)
	source := createDirectorySnapshot(t, ctx, client, "Current Directory", "dept-current", "alice@example.com", completedAt)
	bob := createRelayBoundUsers(t, ctx, client, []offboardingUserFixture{{username: "bob", email: "bob@example.org"}})[0]
	disabledAt := time.Date(2026, 7, 14, 10, 0, 0, 0, time.UTC)
	absentSince := disabledAt.Add(-72 * time.Hour)
	markUserDisabled(t, ctx, client, bob.ID, disabledAt, &absentSince)
	action := createSucceededDisableAction(t, ctx, client, source.ID, bob.ID, *bob.RelayUserID, 77, directoryoffboardingaction.TriggerManual)

	revisions := newDirectoryRevisionStore(t, ctx, client)
	enabler := &fakeRelayEnabler{}
	restoredAt := time.Date(2026, 7, 15, 8, 0, 0, 0, time.UTC)
	svc := NewService(client, ServiceOptions{
		RelayEnablers:             fakeRelayEnablerResolver{enabler: enabler},
		WorkItemCountsInvalidator: revisions,
		Now:                       func() time.Time { return restoredAt },
	})
	beforeRevision := currentDirectoryRevision(t, ctx, revisions)

	restored, err := svc.RestoreRelayUserForCandidate(ctx, RestoreCandidateRequest{
		SourceID:         source.ID,
		UserID:           bob.ID,
		RestoredByUserID: 10002,
	})
	if err != nil {
		t.Fatalf("RestoreRelayUserForCandidate: %v", err)
	}
	if len(enabler.enabled) != 1 || enabler.enabled[0] != int64(*bob.RelayUserID) {
		t.Fatalf("relay enable calls = %v, want [%d]", enabler.enabled, *bob.RelayUserID)
	}
	if restored.Status != directoryoffboardingaction.StatusSuperseded {
		t.Fatalf("action status = %s, want superseded", restored.Status)
	}
	if restored.RestoredAt == nil || !restored.RestoredAt.Equal(restoredAt) {
		t.Fatalf("restored_at = %v, want %v", restored.RestoredAt, restoredAt)
	}
	if restored.UpstreamRestoredAt == nil {
		t.Fatal("upstream_restored_at is nil, want recorded")
	}
	if restored.RestoredByUserID == nil || *restored.RestoredByUserID != 10002 {
		t.Fatalf("restored_by_user_id = %v, want 10002", restored.RestoredByUserID)
	}

	reloaded := client.User.GetX(ctx, bob.ID)
	if reloaded.TokenValidAfter != nil {
		t.Fatalf("token_valid_after = %v, want nil after restore", reloaded.TokenValidAfter)
	}
	if reloaded.RelayDisabledAt != nil {
		t.Fatalf("relay_disabled_at = %v, want nil after restore", reloaded.RelayDisabledAt)
	}
	if reloaded.DirectoryAbsentSince != nil {
		t.Fatalf("directory_absent_since = %v, want nil after restore", reloaded.DirectoryAbsentSince)
	}
	stored := client.DirectoryOffboardingAction.GetX(ctx, action.ID)
	if stored.Status != directoryoffboardingaction.StatusSuperseded {
		t.Fatalf("stored action status = %s, want superseded", stored.Status)
	}
	if after := currentDirectoryRevision(t, ctx, revisions); after == beforeRevision {
		t.Fatalf("revision after restore = %q, want change", after)
	}
}

func TestServiceRestoreCandidateIsIdempotentAfterSupersede(t *testing.T) {
	client := testdb.Open(t)
	ctx := context.Background()
	source := createDirectorySnapshot(t, ctx, client, "Current Directory", "dept-current", "alice@example.com", time.Date(2026, 7, 14, 9, 0, 0, 0, time.UTC))
	bob := createRelayBoundUsers(t, ctx, client, []offboardingUserFixture{{username: "bob", email: "bob@example.org"}})[0]
	markUserDisabled(t, ctx, client, bob.ID, time.Date(2026, 7, 14, 10, 0, 0, 0, time.UTC), nil)
	createSucceededDisableAction(t, ctx, client, source.ID, bob.ID, *bob.RelayUserID, 77, directoryoffboardingaction.TriggerManual)

	enabler := &fakeRelayEnabler{}
	svc := NewService(client, ServiceOptions{RelayEnablers: fakeRelayEnablerResolver{enabler: enabler}})

	for attempt := 0; attempt < 3; attempt++ {
		restored, err := svc.RestoreRelayUserForCandidate(ctx, RestoreCandidateRequest{SourceID: source.ID, UserID: bob.ID, RestoredByUserID: 10002})
		if err != nil {
			t.Fatalf("restore attempt %d: %v", attempt+1, err)
		}
		if restored.Status != directoryoffboardingaction.StatusSuperseded {
			t.Fatalf("attempt %d status = %s, want superseded", attempt+1, restored.Status)
		}
	}
	if len(enabler.enabled) != 1 {
		t.Fatalf("relay enable calls = %v, want exactly one", enabler.enabled)
	}
}

func TestServiceRestoreCandidateLocalFailureIsPartialAndRetrySkipsUpstream(t *testing.T) {
	client := testdb.Open(t)
	ctx := context.Background()
	source := createDirectorySnapshot(t, ctx, client, "Current Directory", "dept-current", "alice@example.com", time.Date(2026, 7, 14, 9, 0, 0, 0, time.UTC))
	bob := createRelayBoundUsers(t, ctx, client, []offboardingUserFixture{{username: "bob", email: "bob@example.org"}})[0]
	disabledAt := time.Date(2026, 7, 14, 10, 0, 0, 0, time.UTC)
	markUserDisabled(t, ctx, client, bob.ID, disabledAt, nil)
	createSucceededDisableAction(t, ctx, client, source.ID, bob.ID, *bob.RelayUserID, 77, directoryoffboardingaction.TriggerManual)

	revisions := newDirectoryRevisionStore(t, ctx, client)
	failNextRevision := installDirectoryRevisionFailureHook(client)
	enabler := &fakeRelayEnabler{}
	svc := NewService(client, ServiceOptions{
		RelayEnablers:             fakeRelayEnablerResolver{enabler: enabler},
		WorkItemCountsInvalidator: revisions,
	})
	failNextRevision()

	action, err := svc.RestoreRelayUserForCandidate(ctx, RestoreCandidateRequest{SourceID: source.ID, UserID: bob.ID, RestoredByUserID: 10002})
	if err == nil {
		t.Fatal("restore succeeded despite injected local finalization failure")
	}
	if action == nil || action.Status != directoryoffboardingaction.StatusPartialFailed {
		t.Fatalf("action after local failure = %+v, want partial_failed", action)
	}
	if action.UpstreamRestoredAt == nil {
		t.Fatal("upstream_restored_at not persisted before local failure")
	}
	if action.RestoreErrorMessage == nil || *action.RestoreErrorMessage == "" {
		t.Fatal("restore_error_message not recorded on local failure")
	}
	if len(enabler.enabled) != 1 {
		t.Fatalf("relay enable calls = %v, want one", enabler.enabled)
	}
	if reloaded := client.User.GetX(ctx, bob.ID); reloaded.TokenValidAfter == nil || reloaded.RelayDisabledAt == nil {
		t.Fatalf("user local disable markers cleared despite rollback: token=%v relay_disabled=%v", reloaded.TokenValidAfter, reloaded.RelayDisabledAt)
	}

	retried, err := svc.RestoreRelayUserForCandidate(ctx, RestoreCandidateRequest{SourceID: source.ID, UserID: bob.ID, RestoredByUserID: 10002})
	if err != nil {
		t.Fatalf("retry restore after partial failure: %v", err)
	}
	if retried.Status != directoryoffboardingaction.StatusSuperseded {
		t.Fatalf("retried status = %s, want superseded", retried.Status)
	}
	if len(enabler.enabled) != 1 {
		t.Fatalf("relay enable calls after retry = %v, want no double upstream enable", enabler.enabled)
	}
	if reloaded := client.User.GetX(ctx, bob.ID); reloaded.TokenValidAfter != nil || reloaded.RelayDisabledAt != nil {
		t.Fatalf("user still disabled after retry: token=%v relay_disabled=%v", reloaded.TokenValidAfter, reloaded.RelayDisabledAt)
	}
}

func TestServiceRestoreCandidateUpstreamFailureKeepsActionRetryable(t *testing.T) {
	client := testdb.Open(t)
	ctx := context.Background()
	source := createDirectorySnapshot(t, ctx, client, "Current Directory", "dept-current", "alice@example.com", time.Date(2026, 7, 14, 9, 0, 0, 0, time.UTC))
	bob := createRelayBoundUsers(t, ctx, client, []offboardingUserFixture{{username: "bob", email: "bob@example.org"}})[0]
	markUserDisabled(t, ctx, client, bob.ID, time.Date(2026, 7, 14, 10, 0, 0, 0, time.UTC), nil)
	createSucceededDisableAction(t, ctx, client, source.ID, bob.ID, *bob.RelayUserID, 77, directoryoffboardingaction.TriggerManual)

	enabler := &fakeRelayEnabler{err: errors.New("relay unavailable")}
	svc := NewService(client, ServiceOptions{RelayEnablers: fakeRelayEnablerResolver{enabler: enabler}})

	action, err := svc.RestoreRelayUserForCandidate(ctx, RestoreCandidateRequest{SourceID: source.ID, UserID: bob.ID, RestoredByUserID: 10002})
	if err == nil {
		t.Fatal("restore succeeded despite upstream enable failure")
	}
	if _, ok := err.(*UpstreamError); !ok {
		t.Fatalf("error = %T %v, want UpstreamError", err, err)
	}
	if action == nil || action.Status != directoryoffboardingaction.StatusSucceeded {
		t.Fatalf("action after upstream failure = %+v, want unchanged succeeded", action)
	}
	if action.UpstreamRestoredAt != nil {
		t.Fatal("upstream_restored_at set despite failed enable")
	}
	if action.RestoreErrorMessage == nil || *action.RestoreErrorMessage == "" {
		t.Fatal("restore_error_message not recorded on upstream failure")
	}
	if len(enabler.enabled) != 0 {
		t.Fatalf("successful relay enables = %v, want none", enabler.enabled)
	}

	enabler.err = nil
	retried, err := svc.RestoreRelayUserForCandidate(ctx, RestoreCandidateRequest{SourceID: source.ID, UserID: bob.ID, RestoredByUserID: 10002})
	if err != nil {
		t.Fatalf("retry restore after upstream failure: %v", err)
	}
	if retried.Status != directoryoffboardingaction.StatusSuperseded {
		t.Fatalf("retried status = %s, want superseded", retried.Status)
	}
	if len(enabler.enabled) != 1 {
		t.Fatalf("relay enable calls after retry = %v, want one", enabler.enabled)
	}
}

func TestServiceRestoreCandidateRejectsNonRestorableState(t *testing.T) {
	client := testdb.Open(t)
	ctx := context.Background()
	source := createDirectorySnapshot(t, ctx, client, "Current Directory", "dept-current", "alice@example.com", time.Date(2026, 7, 14, 9, 0, 0, 0, time.UTC))
	users := createRelayBoundUsers(t, ctx, client, []offboardingUserFixture{
		{username: "bob", email: "bob@example.org"},
		{username: "carol", email: "carol@example.org"},
		{username: "dave", email: "dave@example.org"},
	})
	failedUser := users[1]
	createDirectoryOffboardingAction(t, ctx, client, source.ID, 0, failedUser, directoryoffboardingaction.StatusFailed)

	enabler := &fakeRelayEnabler{}
	svc := NewService(client, ServiceOptions{RelayEnablers: fakeRelayEnablerResolver{enabler: enabler}})

	if _, err := svc.RestoreRelayUserForCandidate(ctx, RestoreCandidateRequest{SourceID: source.ID, UserID: users[0].ID}); err == nil {
		t.Fatal("restore succeeded for user without a disable action")
	} else if _, ok := err.(*ConflictError); !ok {
		t.Fatalf("no action error = %T %v, want ConflictError", err, err)
	}
	if _, err := svc.RestoreRelayUserForCandidate(ctx, RestoreCandidateRequest{SourceID: source.ID, UserID: failedUser.ID}); err == nil {
		t.Fatal("restore succeeded for failed disable action")
	} else if _, ok := err.(*ConflictError); !ok {
		t.Fatalf("failed action error = %T %v, want ConflictError", err, err)
	}
	if len(enabler.enabled) != 0 {
		t.Fatalf("relay enable calls = %v, want none", enabler.enabled)
	}
}

func TestServiceListDisabledOffboardingShowsTimeTriggerAndOperator(t *testing.T) {
	client := testdb.Open(t)
	ctx := context.Background()
	source := createDirectorySnapshot(t, ctx, client, "Current Directory", "dept-current", "present@example.com", time.Date(2026, 7, 14, 9, 0, 0, 0, time.UTC))
	users := createRelayBoundUsers(t, ctx, client, []offboardingUserFixture{
		{username: "alice", email: "alice@example.com"},
		{username: "bob", email: "bob@example.org"},
		{username: "carol", email: "carol@example.org"},
		{username: "dave", email: "dave@example.org"},
	})
	alice, bob, carol, dave := users[0], users[1], users[2], users[3]

	restoredAt := time.Date(2026, 7, 14, 11, 0, 0, 0, time.UTC)
	if _, err := client.DirectoryOffboardingAction.Create().
		SetSourceID(source.ID).
		SetUserID(alice.ID).
		SetRelayUserID(*alice.RelayUserID).
		SetDirectoryRunID(0).
		SetAction(directoryoffboardingaction.ActionDisableRelayUser).
		SetStatus(directoryoffboardingaction.StatusSuperseded).
		SetReason(offboardingReasonMissingFromDirectory).
		SetPerformedByUserID(77).
		SetRestoredAt(restoredAt).
		Save(ctx); err != nil {
		t.Fatalf("create superseded action: %v", err)
	}

	bobDisabledAt := time.Date(2026, 7, 13, 10, 0, 0, 0, time.UTC)
	carolDisabledAt := time.Date(2026, 7, 12, 10, 0, 0, 0, time.UTC)
	markUserDisabled(t, ctx, client, bob.ID, bobDisabledAt, nil)
	markUserDisabled(t, ctx, client, carol.ID, carolDisabledAt, nil)
	createSucceededDisableAction(t, ctx, client, source.ID, bob.ID, *bob.RelayUserID, 77, directoryoffboardingaction.TriggerManual)
	createSucceededDisableAction(t, ctx, client, source.ID, carol.ID, *carol.RelayUserID, 0, directoryoffboardingaction.TriggerAutomatic)
	daveAction := createSucceededDisableAction(t, ctx, client, source.ID, dave.ID, *dave.RelayUserID, 88, directoryoffboardingaction.TriggerManual)

	svc := NewService(client, ServiceOptions{})
	page, err := svc.ListDisabledOffboarding(ctx, DisabledOffboardingListParams{Page: 1, PageSize: 20})
	if err != nil {
		t.Fatalf("ListDisabledOffboarding: %v", err)
	}
	if page.Total != 3 {
		t.Fatalf("total = %d, want 3", page.Total)
	}
	if len(page.Items) != 3 {
		t.Fatalf("items = %d, want 3", len(page.Items))
	}
	byUserID := make(map[int]DisabledOffboardingEntry, len(page.Items))
	for _, item := range page.Items {
		byUserID[item.UserID] = item
	}
	if _, ok := byUserID[alice.ID]; ok {
		t.Fatal("superseded (restored) action listed as disabled")
	}
	bobEntry := byUserID[bob.ID]
	if bobEntry.Trigger != string(directoryoffboardingaction.TriggerManual) || bobEntry.PerformedByUserID != 77 {
		t.Fatalf("bob entry = %+v, want manual/77", bobEntry)
	}
	if bobEntry.DisabledAt == nil || !bobEntry.DisabledAt.Equal(bobDisabledAt) {
		t.Fatalf("bob disabled_at = %v, want %v", bobEntry.DisabledAt, bobDisabledAt)
	}
	carolEntry := byUserID[carol.ID]
	if carolEntry.Trigger != string(directoryoffboardingaction.TriggerAutomatic) || carolEntry.PerformedByUserID != 0 {
		t.Fatalf("carol entry = %+v, want automatic/0", carolEntry)
	}
	if carolEntry.DisabledAt == nil || !carolEntry.DisabledAt.Equal(carolDisabledAt) {
		t.Fatalf("carol disabled_at = %v, want %v", carolEntry.DisabledAt, carolDisabledAt)
	}
	daveEntry := byUserID[dave.ID]
	if daveEntry.DisabledAt == nil || !daveEntry.DisabledAt.Truncate(time.Microsecond).Equal(daveAction.UpdatedAt.Truncate(time.Microsecond)) {
		t.Fatalf("dave disabled_at = %v, want action updated_at %v", daveEntry.DisabledAt, daveAction.UpdatedAt)
	}

	filtered, err := svc.ListDisabledOffboarding(ctx, DisabledOffboardingListParams{Query: "bob", Page: 1, PageSize: 20})
	if err != nil {
		t.Fatalf("ListDisabledOffboarding filtered: %v", err)
	}
	if filtered.Total != 1 || len(filtered.Items) != 1 || filtered.Items[0].UserID != bob.ID {
		t.Fatalf("filtered items = %+v total=%d, want only bob", filtered.Items, filtered.Total)
	}

	paged, err := svc.ListDisabledOffboarding(ctx, DisabledOffboardingListParams{Page: 2, PageSize: 2})
	if err != nil {
		t.Fatalf("ListDisabledOffboarding page 2: %v", err)
	}
	if paged.Total != 3 || len(paged.Items) != 1 {
		t.Fatalf("page 2 = %+v total=%d, want 1 of 3", paged.Items, paged.Total)
	}
}
