package directorysync

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"sync"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/directoryoffboardingaction"
	entuser "github.com/ai-efficiency/backend/ent/user"
	"github.com/ai-efficiency/backend/internal/testdb"
)

// mutableDirectoryServer serves a directory member list that a test can swap
// between applies, so successive syncs can simulate leavers and returns.
type mutableDirectoryServer struct {
	server *httptest.Server
	mu     sync.Mutex
	emails []string
}

func newMutableDirectoryServer(t *testing.T) *mutableDirectoryServer {
	t.Helper()
	m := &mutableDirectoryServer{}
	m.server = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("X-Directory-API-Key") != "test-directory-secret" {
			w.WriteHeader(http.StatusUnauthorized)
			return
		}
		switch r.URL.Path {
		case "/departments":
			_ = json.NewEncoder(w).Encode(map[string]any{"data": map[string]any{"departments": []map[string]any{
				{"id": "dept-alpha", "name": "Department Alpha", "path": "Department Alpha"},
			}}})
		case "/users":
			m.mu.Lock()
			emails := append([]string(nil), m.emails...)
			m.mu.Unlock()
			users := make([]map[string]any, 0, len(emails))
			for _, email := range emails {
				users = append(users, map[string]any{"id": email, "email": email, "name": email, "status": "active"})
			}
			_ = json.NewEncoder(w).Encode(map[string]any{"data": map[string]any{"users": users}})
		default:
			http.NotFound(w, r)
		}
	}))
	t.Cleanup(m.server.Close)
	return m
}

func (m *mutableDirectoryServer) members(emails ...string) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.emails = append([]string(nil), emails...)
}

func newAutoDisableTestService(client *ent.Client, clock *time.Time, disabler *fakeRelayDisabler, revoker *fakeTokenRevoker, enabled bool) *Service {
	return NewService(client, ServiceOptions{
		Executor:           NewExecutor(ExecutorOptions{AllowHTTP: true}),
		Credentials:        staticCredentialResolver{"directory_api_key": "test-directory-secret"},
		RelayDisablers:     fakeRelayDisablerResolver{disabler: disabler},
		TokenRevoker:       revoker,
		Now:                func() time.Time { return *clock },
		AutoDisableEnabled: enabled,
	})
}

func applyDirectorySync(t *testing.T, ctx context.Context, svc *Service, sourceID int) *ent.DirectorySyncRun {
	t.Helper()
	run, err := svc.RunSource(ctx, sourceID, "apply", "manual")
	if err != nil {
		t.Fatalf("RunSource apply: %v", err)
	}
	completed, err := svc.ExecuteRun(ctx, run.ID)
	if err != nil {
		t.Fatalf("ExecuteRun apply: %v", err)
	}
	return completed
}

func assertAbsentSince(t *testing.T, ctx context.Context, client *ent.Client, userID int, want *time.Time) {
	t.Helper()
	u := client.User.GetX(ctx, userID)
	if want == nil {
		if u.DirectoryAbsentSince != nil {
			t.Fatalf("user %d directory_absent_since = %v, want nil", userID, u.DirectoryAbsentSince)
		}
		return
	}
	if u.DirectoryAbsentSince == nil {
		t.Fatalf("user %d directory_absent_since = nil, want %v", userID, *want)
	}
	got := u.DirectoryAbsentSince.Truncate(time.Microsecond)
	if !got.Equal(want.Truncate(time.Microsecond)) {
		t.Fatalf("user %d directory_absent_since = %v, want %v", userID, got, *want)
	}
}

func TestDirectoryApplyMaintainsAbsentClock(t *testing.T) {
	client := testdb.Open(t)
	ctx := context.Background()
	server := newMutableDirectoryServer(t)
	source := createDirectoryTestSource(t, ctx, client, server.server.URL)

	users := createRelayBoundUsers(t, ctx, client, []offboardingUserFixture{
		{username: "alice", email: "alice@example.com"},
		{username: "bob", email: "bob@example.org"},
	})
	alice, bob := users[0], users[1]
	charlie := client.User.Create().
		SetUsername("charlie").
		SetEmail("charlie@example.net").
		SetAuthSource(entuser.AuthSourceLdap).
		SetRole(entuser.RoleUser).
		SaveX(ctx)

	t0 := time.Date(2026, 8, 3, 9, 0, 0, 0, time.UTC)
	stale := t0.Add(-48 * time.Hour)
	client.User.UpdateOneID(alice.ID).SetDirectoryAbsentSince(stale).SaveX(ctx)

	clock := t0
	disabler := &fakeRelayDisabler{}
	revoker := &fakeTokenRevoker{}
	// The flag stays off: the clock is maintained but nothing is disabled.
	svc := newAutoDisableTestService(client, &clock, disabler, revoker, false)

	server.members("alice@example.com")
	applyDirectorySync(t, ctx, svc, source.ID)
	assertAbsentSince(t, ctx, client, alice.ID, nil)
	assertAbsentSince(t, ctx, client, bob.ID, &t0)
	// A user without a Relay binding is not an offboarding candidate, so it gets
	// no absence clock.
	assertAbsentSince(t, ctx, client, charlie.ID, nil)

	// Returning to the directory clears the clock.
	clock = t0.Add(2 * time.Hour)
	server.members("alice@example.com", "bob@example.org")
	applyDirectorySync(t, ctx, svc, source.ID)
	assertAbsentSince(t, ctx, client, bob.ID, nil)

	// The next absence starts the clock again at that sync time.
	clock = t0.Add(4 * time.Hour)
	server.members("alice@example.com")
	applyDirectorySync(t, ctx, svc, source.ID)
	reAbsent := t0.Add(4 * time.Hour)
	assertAbsentSince(t, ctx, client, bob.ID, &reAbsent)

	// A further sync must not refresh an existing absence start.
	clock = t0.Add(5 * time.Hour)
	applyDirectorySync(t, ctx, svc, source.ID)
	assertAbsentSince(t, ctx, client, bob.ID, &reAbsent)

	if len(disabler.disabled) != 0 || len(revoker.calls) != 0 {
		t.Fatalf("disabled=%v revoked=%v, want no side effects with the flag off", disabler.disabled, revoker.calls)
	}
	if count := client.DirectoryOffboardingAction.Query().CountX(ctx); count != 0 {
		t.Fatalf("offboarding action count = %d, want 0", count)
	}
}

func TestDirectoryAutoDisableTriggersOnlyAfterThresholdAndIsIdempotent(t *testing.T) {
	client := testdb.Open(t)
	ctx := context.Background()
	server := newMutableDirectoryServer(t)
	server.members("alice@example.com")
	source := createDirectoryTestSource(t, ctx, client, server.server.URL)

	users := createRelayBoundUsers(t, ctx, client, []offboardingUserFixture{
		{username: "alice", email: "alice@example.com"},
		{username: "bob", email: "bob@example.org"},
		{username: "dave", email: "dave@example.net"},
	})
	alice, bob, dave := users[0], users[1], users[2]

	t0 := time.Date(2026, 8, 3, 9, 0, 0, 0, time.UTC)
	clock := t0
	disabler := &fakeRelayDisabler{}
	revoker := &fakeTokenRevoker{}
	svc := newAutoDisableTestService(client, &clock, disabler, revoker, true)

	applyDirectorySync(t, ctx, svc, source.ID)
	assertAbsentSince(t, ctx, client, alice.ID, nil)
	assertAbsentSince(t, ctx, client, bob.ID, &t0)
	assertAbsentSince(t, ctx, client, dave.ID, &t0)

	// 23 hours of absence is below the threshold.
	clock = t0.Add(23 * time.Hour)
	applyDirectorySync(t, ctx, svc, source.ID)
	if len(disabler.disabled) != 0 {
		t.Fatalf("relay disabled = %v before the 24h threshold, want none", disabler.disabled)
	}
	if count := client.DirectoryOffboardingAction.Query().CountX(ctx); count != 0 {
		t.Fatalf("offboarding action count = %d before the threshold, want 0", count)
	}

	// Past 24 hours the next completed sync disables both absent accounts.
	clock = t0.Add(25 * time.Hour)
	applyDirectorySync(t, ctx, svc, source.ID)
	if len(disabler.disabled) != 2 {
		t.Fatalf("relay disabled = %v, want both absent users disabled", disabler.disabled)
	}
	for _, u := range []*ent.User{bob, dave} {
		action, err := client.DirectoryOffboardingAction.Query().
			Where(directoryoffboardingaction.UserIDEQ(u.ID)).
			Only(ctx)
		if err != nil {
			t.Fatalf("load automatic action for user %d: %v", u.ID, err)
		}
		if action.Trigger != directoryoffboardingaction.TriggerAutomatic {
			t.Fatalf("action trigger for user %d = %s, want automatic", u.ID, action.Trigger)
		}
		if action.PerformedByUserID != 0 {
			t.Fatalf("action performed_by for user %d = %d, want 0", u.ID, action.PerformedByUserID)
		}
		if action.Status != directoryoffboardingaction.StatusSucceeded {
			t.Fatalf("action status for user %d = %s, want succeeded", u.ID, action.Status)
		}
	}
	if len(revoker.calls) != 2 {
		t.Fatalf("token revocations = %d, want 2", len(revoker.calls))
	}

	// A repeated sync over the same absence must not disable upstream again.
	clock = t0.Add(26 * time.Hour)
	applyDirectorySync(t, ctx, svc, source.ID)
	if len(disabler.disabled) != 2 {
		t.Fatalf("relay disabled after repeat sync = %v, want still 2", disabler.disabled)
	}
	if count := client.DirectoryOffboardingAction.Query().CountX(ctx); count != 2 {
		t.Fatalf("offboarding action count after repeat sync = %d, want 2", count)
	}
}

func TestDirectoryAutoDisableSkipsWhitelistedAndAlreadyDisabled(t *testing.T) {
	client := testdb.Open(t)
	ctx := context.Background()
	server := newMutableDirectoryServer(t)
	server.members("alice@example.com")
	source := createDirectoryTestSource(t, ctx, client, server.server.URL)

	users := createRelayBoundUsers(t, ctx, client, []offboardingUserFixture{
		{username: "alice", email: "alice@example.com"},
		{username: "bob", email: "bob@example.org"},
		{username: "carol", email: "carol@example.net"},
	})
	alice, bob, carol := users[0], users[1], users[2]

	t0 := time.Date(2026, 8, 3, 9, 0, 0, 0, time.UTC)
	deadline := t0.Add(-30 * time.Hour)
	client.User.UpdateOneID(bob.ID).SetDirectoryAbsentSince(deadline).SaveX(ctx)
	client.User.UpdateOneID(carol.ID).SetDirectoryAbsentSince(deadline).SaveX(ctx)
	client.DirectoryOffboardingAction.Create().
		SetSourceID(source.ID).
		SetUserID(carol.ID).
		SetRelayUserID(*carol.RelayUserID).
		SetDirectoryRunID(0).
		SetAction(directoryoffboardingaction.ActionDisableRelayUser).
		SetStatus(directoryoffboardingaction.StatusSucceeded).
		SetTrigger(directoryoffboardingaction.TriggerManual).
		SetReason(offboardingReasonMissingFromDirectory).
		SetPerformedByUserID(1).
		SaveX(ctx)

	clock := t0
	disabler := &fakeRelayDisabler{}
	revoker := &fakeTokenRevoker{}
	svc := newAutoDisableTestService(client, &clock, disabler, revoker, true)
	if _, err := svc.AddOffboardingWhitelist(ctx, AddOffboardingWhitelistRequest{UserID: bob.ID, Reason: "retained advisor"}); err != nil {
		t.Fatalf("AddOffboardingWhitelist: %v", err)
	}

	applyDirectorySync(t, ctx, svc, source.ID)

	if len(disabler.disabled) != 0 {
		t.Fatalf("relay disabled = %v, want none for whitelisted or already-disabled users", disabler.disabled)
	}
	if count := client.DirectoryOffboardingAction.Query().CountX(ctx); count != 1 {
		t.Fatalf("offboarding action count = %d, want the pre-existing action only", count)
	}
	// The whitelisted user keeps accruing absence, so removing the exemption
	// later resumes automatic handling with an accurate clock.
	assertAbsentSince(t, ctx, client, bob.ID, &deadline)
	assertAbsentSince(t, ctx, client, alice.ID, nil)
}

func TestDirectoryRestoreResetsAbsenceClockBeforeAutoDisable(t *testing.T) {
	client := testdb.Open(t)
	ctx := context.Background()
	server := newMutableDirectoryServer(t)
	server.members("alice@example.com")
	source := createDirectoryTestSource(t, ctx, client, server.server.URL)

	users := createRelayBoundUsers(t, ctx, client, []offboardingUserFixture{
		{username: "alice", email: "alice@example.com"},
		{username: "bob", email: "bob@example.org"},
	})
	bob := users[1]

	t0 := time.Date(2026, 8, 3, 9, 0, 0, 0, time.UTC)
	disabledAt := t0.Add(-96 * time.Hour)
	oldAbsence := t0.Add(-72 * time.Hour)
	client.User.UpdateOneID(bob.ID).
		SetTokenValidAfter(disabledAt).
		SetRelayDisabledAt(disabledAt).
		SetDirectoryAbsentSince(oldAbsence).
		SaveX(ctx)
	action := client.DirectoryOffboardingAction.Create().
		SetSourceID(source.ID).
		SetUserID(bob.ID).
		SetRelayUserID(*bob.RelayUserID).
		SetDirectoryRunID(0).
		SetAction(directoryoffboardingaction.ActionDisableRelayUser).
		SetStatus(directoryoffboardingaction.StatusSucceeded).
		SetTrigger(directoryoffboardingaction.TriggerManual).
		SetReason(offboardingReasonMissingFromDirectory).
		SetPerformedByUserID(1).
		SaveX(ctx)

	clock := t0
	disabler := &fakeRelayDisabler{}
	revoker := &fakeTokenRevoker{}
	enabler := &fakeRelayEnabler{}
	svc := NewService(client, ServiceOptions{
		Executor:           NewExecutor(ExecutorOptions{AllowHTTP: true}),
		Credentials:        staticCredentialResolver{"directory_api_key": "test-directory-secret"},
		RelayDisablers:     fakeRelayDisablerResolver{disabler: disabler},
		RelayEnablers:      fakeRelayEnablerResolver{enabler: enabler},
		TokenRevoker:       revoker,
		Now:                func() time.Time { return clock },
		AutoDisableEnabled: true,
	})

	if _, err := svc.RestoreRelayUserForCandidate(ctx, RestoreCandidateRequest{UserID: bob.ID, RestoredByUserID: 1}); err != nil {
		t.Fatalf("RestoreRelayUserForCandidate: %v", err)
	}
	assertAbsentSince(t, ctx, client, bob.ID, nil)

	// The first sync after a restore restarts the absence clock and must not
	// immediately re-disable the account.
	applyDirectorySync(t, ctx, svc, source.ID)
	assertAbsentSince(t, ctx, client, bob.ID, &t0)
	if len(disabler.disabled) != 0 {
		t.Fatalf("relay disabled right after restore = %v, want none", disabler.disabled)
	}

	// Once the restarted absence passes 24h the next sync disables again.
	clock = t0.Add(25 * time.Hour)
	applyDirectorySync(t, ctx, svc, source.ID)
	if len(disabler.disabled) != 1 || disabler.disabled[0] != int64(*bob.RelayUserID) {
		t.Fatalf("relay disabled = %v, want bob re-disabled", disabler.disabled)
	}
	reloaded := client.DirectoryOffboardingAction.GetX(ctx, action.ID)
	if reloaded.Trigger != directoryoffboardingaction.TriggerAutomatic || reloaded.Status != directoryoffboardingaction.StatusSucceeded {
		t.Fatalf("reused action = trigger %s status %s, want automatic/succeeded", reloaded.Trigger, reloaded.Status)
	}
}
