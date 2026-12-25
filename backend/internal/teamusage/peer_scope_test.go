package teamusage

import (
	"encoding/json"
	"errors"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/ent"
	entuser "github.com/ai-efficiency/backend/ent/user"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/representativescope"
	"github.com/ai-efficiency/backend/internal/testdb"
)

type peerFixture struct {
	*Service
	source   *ent.DirectorySource
	run      *ent.DirectorySyncRun
	primary  *ent.RelayProvider
	provider *fakeRelayProvider
}

func newPeerFixture(t *testing.T) *peerFixture {
	ctx := t.Context()
	client := testdb.Open(t)
	source := client.DirectorySource.Create().SetName("Directory").SetEnabled(true).SetDsl("version: 1").SaveX(ctx)
	run := client.DirectorySyncRun.Create().SetSourceID(source.ID).SetMode("apply").SetStatus("completed").
		SetPhase("completed").SetCompletedAt(time.Now()).SaveX(ctx)
	client.DirectorySource.UpdateOne(source).SetLastSuccessfulRunID(run.ID).ExecX(ctx)
	provider := &fakeRelayProvider{usersByID: map[int64]*relay.User{}}
	s := newUncachedServiceForTest(client, representativescope.New(client), fakeProviderResolver{provider: provider}, nil)
	f := &peerFixture{s, source, run, createPrimaryRelayProvider(t, client), provider}
	for _, d := range []struct{ id, parent string }{{"parent", ""}, {"alpha", "parent"}, {"beta", "parent"}, {"child", "alpha"}} {
		create := client.DirectoryDepartment.Create().SetSourceID(source.ID).SetLastSeenRunID(run.ID).SetName(d.id).SetExternalID(d.id).SetPath(d.id)
		if d.parent != "" {
			create.SetEffectiveParentExternalID(d.parent).SetParentExternalID(d.parent)
		}
		create.SaveX(ctx)
	}
	return f
}

func (f *peerFixture) person(t *testing.T, name, primary string, memberships ...string) (*ent.User, *ent.DirectoryMember) {
	ctx := t.Context()
	relayID := 1000 + len(f.provider.usersByID)
	u := createTeamUsageUser(t, f.client, name, name+"@example.com", &relayID)
	m := f.client.DirectoryMember.Create().SetSourceID(f.source.ID).SetLastSeenRunID(f.run.ID).
		SetExternalID(name).SetMatchedUserID(u.ID).SetEmailNormalized(u.Email).SetDisplayName(name).
		SetDepartmentExternalID(primary).SaveX(ctx)
	for _, dept := range memberships {
		f.client.DirectoryMemberDepartment.Create().SetSourceID(f.source.ID).SetLastSeenRunID(f.run.ID).
			SetDirectoryMemberID(m.ID).SetMemberEmailNormalized(u.Email).SetDepartmentExternalID(dept).SaveX(ctx)
	}
	f.provider.usersByID[int64(relayID)] = &relay.User{ID: int64(relayID), Email: u.Email, Status: "active"}
	return u, m
}

func (f *peerFixture) offboard(t *testing.T, u *ent.User) {
	f.client.DirectoryOffboardingAction.Create().SetDirectoryRunID(f.run.ID).SetSourceID(f.source.ID).
		SetUserID(u.ID).SetRelayUserID(*u.RelayUserID).SetPerformedByUserID(u.ID).SetReason("test").
		SetAction("disable_relay_user").SetStatus("succeeded").SaveX(t.Context())
}

func TestPeerScopeOnlyDirectActivePeople(t *testing.T) {
	ctx := t.Context()
	f := newPeerFixture(t)
	bob, m := f.person(t, "bob", "parent", "alpha", "beta")
	m.Update().SetDisplayName("Bob <bob@example.com>").SaveX(ctx)
	actor, _ := f.person(t, "actor", "parent", "alpha", "beta")
	alice, m := f.person(t, "alice", "beta")
	m.Update().ClearMatchedUserID().SaveX(ctx)
	alice.Update().SetTokenValidAfter(time.Now()).SaveX(ctx) // logout does not disable access
	f.person(t, "ancestor", "parent")
	f.person(t, "child", "child")
	f.person(t, "transferred", "alpha", "child")
	_, inactive := f.person(t, "inactive", "beta")
	inactive.Update().SetStatus("inactive").SaveX(ctx)
	disabled, _ := f.person(t, "disabled", "alpha")
	disabled.Update().SetRelayDisabledAt(time.Now()).SaveX(ctx)
	left, _ := f.person(t, "offboarded", "alpha")
	f.offboard(t, left)
	org, _ := f.person(t, "org", "alpha")
	org.Update().SetLoginPolicy(entuser.LoginPolicySSOOnly).SaveX(ctx)
	team, _ := f.person(t, "team", "alpha")
	f.client.TeamAccount.Create().SetDepartmentExternalID("alpha").SetName("Team").
		SetRelayProviderID(f.primary.ID).SetRelayUserID(int64(*team.RelayUserID)).
		SetRelayUsername(team.Username).SetRelayEmail(team.Email).SetOwnerUserID(actor.ID).SaveX(ctx)
	noBinding, _ := f.person(t, "unbound", "alpha")
	noBinding.Update().ClearRelayUserID().SaveX(ctx)
	stale, _ := f.person(t, "stale", "beta")
	f.provider.usersByID[int64(*stale.RelayUserID)].Email = "other@example.org"
	suspended, _ := f.person(t, "suspended", "beta")
	f.provider.usersByID[int64(*suspended.RelayUserID)].Status = "disabled"

	probe, err := f.Scope(ctx, actor.ID)
	if err != nil || !probe.CanViewPeers || probe.IsRepresentative || len(probe.Departments) != 0 || f.provider.listUsersCalls != 0 {
		t.Fatalf("ordinary member probe = %+v, err=%v, Relay reads=%d", probe, err, f.provider.listUsersCalls)
	}
	if _, err := f.Subjects(ctx, actor.ID, "", 1, 20); err == nil {
		t.Fatal("peer gained representative access")
	}
	scope, err := f.PeerScope(ctx, actor.ID)
	if err != nil {
		t.Fatal(err)
	}
	var ids []int
	for _, m := range scope.Members {
		ids = append(ids, m.UserID)
		if m.DisplayName == "" || strings.Contains(m.DisplayName, "@") {
			t.Fatalf("unsafe name: %q", m.DisplayName)
		}
	}
	if !slices.Equal(ids, []int{bob.ID, actor.ID, alice.ID}) {
		t.Fatalf("unexpected peers %v", ids)
	}
	if err := f.VerifyPeerScope(ctx, actor.ID, scope); err != nil {
		t.Fatal(err)
	}
	if f.provider.listUsersCalls != 1 || len(f.provider.getUserRequestUserIDs) != 0 {
		t.Fatalf("expected one directory read, no per-user reads")
	}
	if raw, err := json.Marshal(scope.Members[0]); err != nil || string(raw) != "{}" {
		t.Fatalf("peer identity serialized: %s, %v", raw, err)
	}
}

func TestPeerScopeRejectsInvalidActorAndRepresentatives(t *testing.T) {
	ctx := t.Context()
	f := newPeerFixture(t)
	representative, m := f.person(t, "representative", "alpha")
	m.Update().SetMetadata(map[string]any{"leader_department_ids": []string{"beta"}}).SaveX(ctx)
	disabled, _ := f.person(t, "disabled", "alpha")
	disabled.Update().SetRelayDisabledAt(time.Now()).SaveX(ctx)
	left, _ := f.person(t, "offboarded", "alpha")
	f.offboard(t, left)
	orphan, _ := f.person(t, "orphan", "missing")
	org, _ := f.person(t, "org", "alpha")
	org.Update().SetLoginPolicy(entuser.LoginPolicySSOOnly).SaveX(ctx)
	inactive, m := f.person(t, "inactive", "beta")
	m.Update().SetStatus("inactive").SaveX(ctx)
	for _, actor := range []*ent.User{representative, disabled, left, orphan, org, inactive} {
		probe, err := f.Scope(ctx, actor.ID)
		if err != nil || probe.CanViewPeers || probe.IsRepresentative != (actor == representative) {
			t.Fatalf("%s probe=%+v err=%v", actor.Username, probe, err)
		}
		if _, err := f.PeerScope(ctx, actor.ID); !errors.Is(err, ErrPeerScopeDenied) {
			t.Fatalf("%s should be denied, got %v", actor.Username, err)
		}
	}
	if f.provider.listUsersCalls != 0 {
		t.Fatal("actor rejection performed Relay reads")
	}
}

func TestPeerScopeRechecksAfterReads(t *testing.T) {
	ctx := t.Context()
	f := newPeerFixture(t)
	actor, membership := f.person(t, "actor", "alpha")
	peer, _ := f.person(t, "peer", "alpha")
	scope, err := f.PeerScope(ctx, actor.ID)
	if err != nil {
		t.Fatal(err)
	}
	if err := f.VerifyPeerScope(ctx, peer.ID, scope); !errors.Is(err, ErrPeerScopeDenied) {
		t.Fatalf("other actor verified scope: %v", err)
	}
	membership.Update().SetDepartmentExternalID("beta").SaveX(ctx)
	if err := f.VerifyPeerScope(ctx, actor.ID, scope); !errors.Is(err, ErrMemberSnapshotExpired) {
		t.Fatalf("actor transfer accepted: %v", err)
	}
	membership.Update().SetDepartmentExternalID("alpha").SaveX(ctx)
	peer.Update().SetRelayDisabledAt(time.Now()).SaveX(ctx)
	if err := f.VerifyPeerScope(ctx, actor.ID, scope); !errors.Is(err, ErrMemberSnapshotExpired) {
		t.Fatalf("disabled peer accepted: %v", err)
	}
	peer.Update().ClearRelayDisabledAt().SaveX(ctx)
	f.primary.Update().AddConfigurationVersion(1).SaveX(ctx)
	if err := f.VerifyPeerScope(ctx, actor.ID, scope); !errors.Is(err, ErrMemberSnapshotExpired) {
		t.Fatalf("provider change accepted: %v", err)
	}
	if f.provider.listUsersCalls != 2 {
		t.Fatal("stale provider directory reused after version change")
	}
	scope, err = f.PeerScope(ctx, actor.ID)
	if err != nil {
		t.Fatal(err)
	}
	actor.Update().SetRole(entuser.RoleAdmin).SaveX(ctx)
	if err := f.VerifyPeerScope(ctx, actor.ID, scope); !errors.Is(err, ErrMemberSnapshotExpired) {
		t.Fatalf("actor role change accepted: %v", err)
	}
	f.source.Update().ClearLastSuccessfulRunID().SaveX(ctx)
	if err := f.VerifyPeerScope(ctx, actor.ID, scope); !errors.Is(err, ErrPeerScopeDenied) {
		t.Fatalf("missing directory accepted: %v", err)
	}
}

func TestPeerScopeFailsClosedOverCapAndOnUnverifiedBinding(t *testing.T) {
	ctx := t.Context()
	f := newPeerFixture(t)
	actor, _ := f.person(t, "actor", "alpha")
	f.person(t, "peer", "alpha")
	f.fullScopeCap = 1
	if _, err := f.PeerScope(ctx, actor.ID); !errors.Is(err, ErrPeerScopeTooLarge) || f.provider.listUsersCalls != 0 {
		t.Fatalf("over-cap scope %v, relay reads=%d", err, f.provider.listUsersCalls)
	}
	f.fullScopeCap = 2
	f.provider.usersByID[int64(*actor.RelayUserID)].Email = "other@example.com"
	if _, err := f.PeerScope(ctx, actor.ID); !errors.Is(err, ErrPeerScopeDenied) {
		t.Fatalf("actor with a stale binding allowed: %v", err)
	}
}
