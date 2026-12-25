package teamusage

import (
	"context"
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

type poolScopeFixture struct {
	*Service
	source   *ent.DirectorySource
	run      *ent.DirectorySyncRun
	primary  *ent.RelayProvider
	provider *poolScopeRelay
}

func newPoolScopeFixture(t *testing.T) *poolScopeFixture {
	ctx := t.Context()
	client := testdb.Open(t)
	source := client.DirectorySource.Create().SetName("Directory").SetEnabled(true).SetDsl("version: 1").SaveX(ctx)
	run := client.DirectorySyncRun.Create().SetSourceID(source.ID).SetMode("apply").SetStatus("completed").
		SetPhase("completed").SetCompletedAt(time.Now()).SaveX(ctx)
	client.DirectorySource.UpdateOne(source).SetLastSuccessfulRunID(run.ID).ExecX(ctx)
	provider := &poolScopeRelay{fakeRelayProvider: &fakeRelayProvider{
		usersByID:           map[int64]*relay.User{},
		subscriptionsByUser: map[int64][]relay.UserSubscription{},
	}}
	s := newUncachedServiceForTest(client, representativescope.New(client), fakeProviderResolver{provider: provider}, nil)
	f := &poolScopeFixture{s, source, run, createPrimaryRelayProvider(t, client), provider}
	client.RelayGroupMapping.Create().SetProviderID(f.primary.ID).SetPlatform("openai").
		SetDepartmentExternalID("alpha").SetGroupIds([]int64{7, 8}).SaveX(ctx)
	return f
}

func (f *poolScopeFixture) person(t *testing.T, name, primary string) (*ent.User, *ent.DirectoryMember) {
	ctx := t.Context()
	relayID := 1000 + len(f.provider.usersByID)
	u := createTeamUsageUser(t, f.client, name, name+"@example.com", &relayID)
	m := f.client.DirectoryMember.Create().SetSourceID(f.source.ID).SetLastSeenRunID(f.run.ID).
		SetExternalID(name).SetMatchedUserID(u.ID).SetEmailNormalized(u.Email).SetDisplayName(name).
		SetDepartmentExternalID(primary).SaveX(ctx)
	f.provider.usersByID[int64(relayID)] = &relay.User{ID: int64(relayID), Email: u.Email, Status: "active"}
	return u, m
}

func (f *poolScopeFixture) offboard(t *testing.T, u *ent.User) {
	f.client.DirectoryOffboardingAction.Create().SetDirectoryRunID(f.run.ID).SetSourceID(f.source.ID).
		SetUserID(u.ID).SetRelayUserID(*u.RelayUserID).SetPerformedByUserID(u.ID).SetReason("test").
		SetAction("disable_relay_user").SetStatus("succeeded").SaveX(t.Context())
}

type poolScopeRelay struct {
	*fakeRelayProvider
	groups  []relay.Group
	members map[int64][]relay.PoolSubscriber
	reads   int
}

func (p *poolScopeRelay) ListPoolSubscribers(_ context.Context, g int64) ([]relay.PoolSubscriber, error) {
	p.reads++
	return p.members[g], nil
}

func (p *poolScopeRelay) ListPlatformGroups(context.Context) ([]relay.Group, error) {
	return p.groups, nil
}

func (f *poolScopeFixture) subscribe(u *ent.User, g int64) {
	if f.provider.members == nil {
		f.provider.members = make(map[int64][]relay.PoolSubscriber)
	}
	id := int64(*u.RelayUserID)
	f.provider.members[g] = append(f.provider.members[g], relay.PoolSubscriber{UserID: id, Email: u.Email})
	f.provider.subscriptionsByUser[id] = append(f.provider.subscriptionsByUser[id], relay.UserSubscription{
		UserID: id, GroupID: g, Status: "active", ExpiresAt: time.Now().Add(time.Hour),
		Group: &relay.Group{ID: g, Name: "Pool", Platform: "openai", Status: "active"},
	})
}

func TestPoolOptionsOnlyManagedCurrentSubscriptions(t *testing.T) {
	f := newPoolScopeFixture(t)
	actor, _ := f.person(t, "actor", "beta")
	f.subscribe(actor, 7)
	f.subscribe(actor, 8)
	f.subscribe(actor, 9)
	f.provider.subscriptionsByUser[int64(*actor.RelayUserID)][1].ExpiresAt = time.Now().Add(-time.Minute)
	options, err := f.PoolOptions(t.Context(), actor.ID)
	if err != nil || !slices.Equal(options, []PoolOption{{GroupID: 7, Name: "Pool", Platform: "openai"}}) || f.provider.reads != 0 {
		t.Fatalf("options=%v reads=%d err=%v", options, f.provider.reads, err)
	}
}

func TestPoolOptionsExcludeFutureSubscriptionBeforeReadingRoster(t *testing.T) {
	ctx := t.Context()
	f := newPoolScopeFixture(t)
	actor, _ := f.person(t, "alice", "alpha")
	f.subscribe(actor, 7) // missing start is supported
	f.subscribe(actor, 8)
	sub := &f.provider.subscriptionsByUser[int64(*actor.RelayUserID)][1]
	sub.StartsAt = time.Now().Add(30 * time.Minute)
	options, err := f.PoolOptions(ctx, actor.ID)
	if err != nil || len(options) != 1 || options[0].GroupID != 7 {
		t.Fatalf("options=%v err=%v", options, err)
	}
	if _, err := f.PoolScope(ctx, actor.ID, 8); !errors.Is(err, ErrPoolScopeDenied) || f.provider.reads != 0 {
		t.Fatalf("future subscription used, reads=%d err=%v", f.provider.reads, err)
	}
	sub.StartsAt = time.Now().Add(-time.Hour)
	if options, err := f.PoolOptions(ctx, actor.ID); err != nil || len(options) != 2 {
		t.Fatalf("current subscription missing: options=%v err=%v", options, err)
	}
}

func TestPoolScopeOnlyVerifiedCurrentMembersAcrossDepartments(t *testing.T) {
	ctx := t.Context()
	f := newPoolScopeFixture(t)
	actor, m := f.person(t, "actor", "alpha")
	m.Update().SetMetadata(map[string]any{"leader_department_ids": []string{"beta"}}).SaveX(ctx)
	actor.Update().SetRole(entuser.RoleAdmin).SaveX(ctx)
	same, _ := f.person(t, "same", "alpha")
	other, m := f.person(t, "other", "beta")
	m.Update().SetDisplayName("Other <other@example.com>").SaveX(ctx)
	f.subscribe(same, 8)
	f.subscribe(actor, 7)
	f.subscribe(other, 7)
	offboard, _ := f.person(t, "left", "alpha")
	f.subscribe(offboard, 7)
	f.offboard(t, offboard)
	disabled, _ := f.person(t, "disabled", "alpha")
	f.subscribe(disabled, 7)
	disabled.Update().SetRelayDisabledAt(time.Now()).SaveX(ctx)
	inactive, m := f.person(t, "inactive", "alpha")
	f.subscribe(inactive, 7)
	m.Update().SetStatus("inactive").SaveX(ctx)
	org, _ := f.person(t, "org", "alpha")
	f.subscribe(org, 7)
	org.Update().SetLoginPolicy(entuser.LoginPolicySSOOnly).SaveX(ctx)
	stale, _ := f.person(t, "stale", "alpha")
	f.subscribe(stale, 7)
	stale.Update().SetRelayUserID(999).SaveX(ctx)
	if _, err := f.PoolScope(ctx, actor.ID, 8); !errors.Is(err, ErrPoolScopeDenied) || f.provider.reads != 0 {
		t.Fatalf("unsubscribed group read, err=%v, reads=%d", err, f.provider.reads)
	}
	scope, err := f.PoolScope(ctx, actor.ID, 7)
	if err != nil {
		t.Fatal(err)
	}
	if len(scope.Members) != 2 || scope.Members[0].UserID != actor.ID ||
		scope.Members[1].UserID != other.ID || strings.Contains(scope.Members[1].DisplayName, "@") {
		t.Fatalf("members=%+v", scope.Members)
	}
	if raw, err := json.Marshal(scope); err != nil || string(raw) != "{}" {
		t.Fatalf("scope serialized: %s, %v", raw, err)
	}
	if raw, err := json.Marshal(scope.Members[0]); err != nil || string(raw) != "{}" {
		t.Fatalf("member serialized: %s, %v", raw, err)
	}
	if err := f.VerifyPoolScope(ctx, actor.ID, scope); err != nil {
		t.Fatal(err)
	}
	original := f.provider.members[7]
	f.provider.members[7] = nil
	if err := f.VerifyPoolScope(ctx, actor.ID, scope); !errors.Is(err, ErrPoolScopeDenied) {
		t.Fatalf("empty roster did not revoke access: %v", err)
	}
	f.provider.members[7] = original[:1]
	if err := f.VerifyPoolScope(ctx, actor.ID, scope); !errors.Is(err, ErrMemberSnapshotExpired) {
		t.Fatalf("accepted departed member %v", err)
	}
}

func TestPoolScopeRechecksMembershipProviderAndBindings(t *testing.T) {
	ctx := t.Context()
	f := newPoolScopeFixture(t)
	actor, _ := f.person(t, "alice", "alpha")
	other, _ := f.person(t, "other", "beta")
	f.subscribe(actor, 7)
	f.subscribe(other, 7)
	// A restricted response still proves group membership but omits nested
	// users and groups. Resolve display and identity from the same provider.
	actorRelay := int64(*actor.RelayUserID)
	sub := &f.provider.subscriptionsByUser[actorRelay][0]
	f.provider.groups = []relay.Group{*sub.Group, {ID: 8, Name: "Unrelated", Platform: "openai", Status: "active"}}
	sub.Group = nil
	f.provider.members[7][0].Email = ""
	f.provider.members[7][1].Email = ""
	scope, err := f.PoolScope(ctx, actor.ID, 7)
	if err != nil || len(scope.Members) != 2 {
		t.Fatalf("restricted roster: %+v %v", scope, err)
	}
	check := func(want error) {
		t.Helper()
		if err := f.VerifyPoolScope(ctx, actor.ID, scope); !errors.Is(err, want) {
			t.Fatalf("verify scope = %v, want %v", err, want)
		}
	}
	check(nil)
	if f.provider.listUsersCalls != 1 {
		t.Fatalf("directory read %d times", f.provider.listUsersCalls)
	}
	if err := f.VerifyPoolScope(ctx, other.ID, scope); !errors.Is(err, ErrPoolScopeDenied) {
		t.Fatalf("other user got scope: %v", err)
	}
	f.fullScopeCap = 1
	check(ErrPoolScopeTooLarge)
	f.fullScopeCap = 2
	sub.Status = "suspended"
	check(ErrPoolScopeDenied)
	sub.Status = "active"
	f.provider.usersByID[actorRelay].Status = "disabled"
	check(ErrPoolScopeDenied)
	f.provider.usersByID[actorRelay].Status = "active"
	f.provider.usersByID[actorRelay].Email = "reassigned@example.com"
	check(ErrPoolScopeDenied)
	f.provider.usersByID[actorRelay].Email = actor.Email
	f.provider.groups[0].Status = "inactive"
	check(ErrPoolScopeDenied)
	f.provider.groups[0].Status = "active"
	f.primary.Update().AddConfigurationVersion(1).SaveX(ctx)
	check(ErrMemberSnapshotExpired)
	if f.provider.listUsersCalls != 2 {
		t.Fatal("retained old provider roster across configuration change")
	}
	f.client.RelayGroupMapping.Query().OnlyX(ctx).Update().SetStatus("inactive").SaveX(ctx)
	check(ErrPoolScopeDenied)
}

func TestPoolScopeDeniedForIneligibleActorBeforeRelay(t *testing.T) {
	ctx := t.Context()
	f := newPoolScopeFixture(t)
	actor, _ := f.person(t, "leaver", "alpha")
	f.subscribe(actor, 7)
	f.offboard(t, actor)
	if _, err := f.PoolOptions(ctx, actor.ID); !errors.Is(err, ErrPoolScopeDenied) {
		t.Fatalf("offboarded actor options %v", err)
	}
	if _, err := f.PoolScope(ctx, actor.ID, 7); !errors.Is(err, ErrPoolScopeDenied) {
		t.Fatalf("offboarded actor scope %v", err)
	}
	if len(f.provider.getUserRequestUserIDs) > 0 || len(f.provider.subscriptionRequestUserIDs) > 0 || f.provider.reads > 0 {
		t.Fatal("rejection read Relay")
	}
}
