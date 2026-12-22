package teamaccount

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/ent"
	entuser "github.com/ai-efficiency/backend/ent/user"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/representativescope"
	"github.com/ai-efficiency/backend/internal/testdb"
)

type fakeProvider struct {
	relay.Provider
	created         []relay.CreateUserRequest
	subscriptions   map[int64]map[int64]bool
	revokedKeys     []int64
	disabled        []int64
	nextRelayID     int64
	keySecret       string
	keyAuthFailures int
	keyCalls        int
	usageTokens     int64
	usageCost       float64
}

func newFakeProvider() *fakeProvider {
	return &fakeProvider{subscriptions: map[int64]map[int64]bool{}, nextRelayID: 900, keySecret: "sk-team-secret-value-0123456789"}
}

// defaults mirrors the provider behaviour: every new Relay user is subscribed
// to Codex, Agent, Claude and China automatically.
func (f *fakeProvider) seedDefaults(relayUserID int64) {
	if f.subscriptions[relayUserID] == nil {
		f.subscriptions[relayUserID] = map[int64]bool{}
	}
	for _, group := range []int64{2, 4, 10, 12} {
		f.subscriptions[relayUserID][group] = true
	}
}

func (f *fakeProvider) CreateUser(_ context.Context, req relay.CreateUserRequest) (*relay.User, error) {
	f.created = append(f.created, req)
	f.nextRelayID++
	f.seedDefaults(f.nextRelayID)
	return &relay.User{ID: f.nextRelayID, Username: req.Username, Email: req.Email}, nil
}

func (f *fakeProvider) CreateUserAPIKey(_ context.Context, _ int64, req relay.APIKeyCreateRequest) (*relay.APIKeyWithSecret, error) {
	f.keyCalls++
	if f.keyAuthFailures > 0 {
		f.keyAuthFailures--
		return nil, fmt.Errorf("relay: create api key via jwt: relay: invalid credentials")
	}
	return &relay.APIKeyWithSecret{APIKey: relay.APIKey{ID: 555, Name: req.Name}, Secret: f.keySecret}, nil
}

func (f *fakeProvider) RevokeUserAPIKey(_ context.Context, keyID int64) error {
	f.revokedKeys = append(f.revokedKeys, keyID)
	return nil
}

func (f *fakeProvider) GetUsageStats(_ context.Context, _ int64, _, _ time.Time) (*relay.UsageStats, error) {
	return &relay.UsageStats{TotalTokens: f.usageTokens, TotalCost: f.usageCost}, nil
}

func (f *fakeProvider) ListUsageLogsByAPIKeyExact(_ context.Context, _ int64, _, _ time.Time) ([]relay.UsageLog, error) {
	return []relay.UsageLog{{TotalTokens: 10, TotalCost: 0.5, CreatedAt: time.Now()}}, nil
}

func (f *fakeProvider) AssignSubscriptionForUser(_ context.Context, userID, groupID int64, _ int) error {
	if f.subscriptions[userID] == nil {
		f.subscriptions[userID] = map[int64]bool{}
	}
	f.subscriptions[userID][groupID] = true
	return nil
}

func (f *fakeProvider) ListUserSubscriptions(_ context.Context, relayUserID int64) ([]relay.UserSubscription, error) {
	out := make([]relay.UserSubscription, 0, len(f.subscriptions[relayUserID]))
	for groupID := range f.subscriptions[relayUserID] {
		out = append(out, relay.UserSubscription{GroupID: groupID, Status: "active"})
	}
	return out, nil
}

func (f *fakeProvider) RemoveSubscriptionForUser(_ context.Context, userID, groupID int64) error {
	delete(f.subscriptions[userID], groupID)
	return nil
}

func (f *fakeProvider) DisableUser(_ context.Context, userID int64) error {
	f.disabled = append(f.disabled, userID)
	return nil
}

type fakeScope struct{ departments []string }

func (s fakeScope) Resolve(context.Context, int) (*representativescope.Scope, error) {
	return &representativescope.Scope{IsRepresentative: len(s.departments) > 0, RepresentedDepartmentIDs: s.departments}, nil
}

type fakeResolver struct{ provider relay.Provider }

func (r fakeResolver) Resolve(context.Context, int) (relay.Provider, error) { return r.provider, nil }

func seedUsers(t *testing.T, client *ent.Client) (int, int) {
	t.Helper()
	ctx := context.Background()
	owner, err := client.User.Create().SetUsername("owner").SetEmail("owner@example.com").SetAuthSource("ldap").Save(ctx)
	if err != nil {
		t.Fatalf("create owner: %v", err)
	}
	other, err := client.User.Create().SetUsername("other").SetEmail("other@example.com").SetAuthSource("ldap").Save(ctx)
	if err != nil {
		t.Fatalf("create other: %v", err)
	}
	return owner.ID, other.ID
}

func seedSuccessfulRun(client *ent.Client, sourceID int) int {
	ctx := context.Background()
	run := client.DirectorySyncRun.Create().SetSourceID(sourceID).SetMode("apply").
		SetStatus("completed").SetPhase("completed").SetCompletedAt(time.Now()).SaveX(ctx)
	client.DirectorySource.UpdateOneID(sourceID).SetLastSuccessfulRunID(run.ID).ExecX(ctx)
	return run.ID
}

func seedDepartmentMember(t *testing.T, client *ent.Client, departmentID, email string) {
	t.Helper()
	ctx := context.Background()
	source, err := client.DirectorySource.Create().
		SetName("test-directory").
		SetDsl("{}").
		Save(ctx)
	if err != nil {
		t.Fatalf("seed directory source: %v", err)
	}
	runID := seedSuccessfulRun(client, source.ID)
	client.DirectoryDepartment.Create().SetSourceID(source.ID).SetLastSeenRunID(runID).
		SetExternalID(departmentID).SetName(departmentID).SaveX(ctx)
	if _, err := client.DirectoryMember.Create().
		SetSourceID(source.ID).
		SetExternalID(email).
		SetEmailNormalized(email).
		SetDepartmentExternalID(departmentID).
		SetStatus("active").
		SetLastSeenRunID(runID).
		Save(ctx); err != nil {
		t.Fatalf("seed department member: %v", err)
	}
}

func seedProvider(t *testing.T, client *ent.Client) int {
	t.Helper()
	row, err := client.RelayProvider.Create().
		SetName("primary").
		SetDisplayName("Primary").
		SetBaseURL("https://relay.example.com").
		SetRelayType("sub2api").
		SetAdminAPIKey("admin-key").
		SetDefaultModel("deepseek-flash").
		SetIsPrimary(true).
		SetEnabled(true).
		SetConfigurationVersion(1).
		Save(context.Background())
	if err != nil {
		t.Fatalf("seed provider: %v", err)
	}
	return row.ID
}

// createTestAccount drives the shared provisioning pipeline directly. These
// tests cover provisioning mechanics; the per-surface policy (representative
// vs administrator) is covered by CreateForRepresentative/CreateForAdmin tests.
func createTestAccount(t *testing.T, service *Service, in provisionRequest) (*Account, error) {
	t.Helper()
	if in.departmentExternalID == "" {
		in.departmentExternalID = "department-alpha"
	}
	if in.ownerUserID == 0 {
		in.ownerUserID = in.actorUserID
	}
	if in.concurrency == 0 {
		in.concurrency = DefaultConcurrency
	}
	in.validateDepartment = true
	return service.provision(context.Background(), in)
}

func TestCreateProvisionsRelayIdentityAndOwnership(t *testing.T) {
	client := testdb.Open(t)
	ownerID, _ := seedUsers(t, client)
	provider := newFakeProvider()
	seedProvider(t, client)

	service := New(client, fakeResolver{provider}, fakeScope{departments: []string{"department-alpha"}}, "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef", nil)
	account, err := createTestAccount(t, service, provisionRequest{name: "Alpha Team", actorUserID: ownerID})
	if err != nil {
		t.Fatalf("Create() error = %v", err)
	}

	if account.DepartmentExternalID != "department-alpha" {
		t.Errorf("department = %q", account.DepartmentExternalID)
	}
	if account.OwnerUserID != ownerID {
		t.Errorf("owner = %d, want %d", account.OwnerUserID, ownerID)
	}
	if len(provider.created) != 1 {
		t.Fatalf("relay users created = %d", len(provider.created))
	}
	req := provider.created[0]
	if req.Username != "Alpha Team (team-department-alpha)" {
		t.Errorf("username = %q", req.Username)
	}
	if req.Email != "team-department-alpha@invalid.account" {
		t.Errorf("email = %q", req.Email)
	}
	if len(req.AllowedGroups) != 0 {
		t.Errorf("new accounts must not pin an allow-list, got %v", req.AllowedGroups)
	}

	subs := provider.subscriptions[account.RelayUserID]
	for _, defaultGroup := range []int64{2, 4, 10, 12} {
		if !subs[defaultGroup] {
			t.Errorf("default group %d missing after provisioning: %v", defaultGroup, subs)
		}
	}

	if account.Managers[0].Role != "owner" {
		t.Errorf("owner manager row missing: %+v", account.Managers)
	}

	if _, err := createTestAccount(t, service, provisionRequest{name: "Alpha Again", actorUserID: ownerID}); err == nil {
		t.Fatal("second account for the same department must fail")
	}
}

func TestCreateRequiresRepresentative(t *testing.T) {
	client := testdb.Open(t)
	ownerID, _ := seedUsers(t, client)
	provider := newFakeProvider()
	seedProvider(t, client)

	service := New(client, fakeResolver{provider}, fakeScope{}, "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef", nil)
	if _, err := service.CreateForRepresentative(context.Background(), RepresentativeCreateInput{ActorUserID: ownerID}); err == nil {
		t.Fatal("non-representative must not create an account")
	}
	if len(provider.created) != 0 {
		t.Fatalf("relay user created for a rejected request")
	}
}

func TestTransferRemovesPreviousOwner(t *testing.T) {
	client := testdb.Open(t)
	ownerID, otherID := seedUsers(t, client)
	provider := newFakeProvider()
	seedProvider(t, client)
	seedDepartmentMember(t, client, "department-alpha", "other@example.com")

	service := New(client, fakeResolver{provider}, fakeScope{departments: []string{"department-alpha"}}, "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef", nil)
	account, err := createTestAccount(t, service, provisionRequest{name: "Alpha", actorUserID: ownerID})
	if err != nil {
		t.Fatalf("Create() error = %v", err)
	}
	if err := service.Transfer(context.Background(), ownerID, false, account.ID, otherID); err != nil {
		t.Fatalf("Transfer() error = %v", err)
	}
	updated, err := service.Get(context.Background(), otherID, false, account.ID)
	if err != nil {
		t.Fatalf("Get() as new owner error = %v", err)
	}
	if updated.OwnerUserID != otherID {
		t.Errorf("owner = %d, want %d", updated.OwnerUserID, otherID)
	}
	for _, manager := range updated.Managers {
		if manager.UserID == ownerID {
			t.Fatalf("previous owner still has access: %+v", updated.Managers)
		}
	}
	if _, err := service.Get(context.Background(), ownerID, false, account.ID); err == nil {
		t.Fatal("previous owner must lose access immediately")
	}
}

func seedTransferAccount(client *ent.Client, ownerID int) (*Service, *ent.TeamAccount) {
	ctx := context.Background()
	account := client.TeamAccount.Create().SetName("Alpha").SetDepartmentExternalID("department-alpha").
		SetRelayProviderID(1).SetRelayUserID(77).SetRelayUsername("team-alpha").
		SetRelayEmail("team-alpha@invalid.account").SetOwnerUserID(ownerID).SaveX(ctx)
	client.TeamAccountManager.Create().SetTeamAccountID(account.ID).SetUserID(ownerID).SetRole("owner").SaveX(ctx)
	return New(client, fakeResolver{newFakeProvider()}, fakeScope{}, "", nil), account
}

func TestTransferUsesCurrentDepartment(t *testing.T) {
	ctx := context.Background()
	const team, outside = "department-alpha", "department-beta"
	membership := func(client *ent.Client, member *ent.DirectoryMember, department string) {
		if department != member.DepartmentExternalID {
			client.DirectoryDepartment.Create().SetSourceID(member.SourceID).SetLastSeenRunID(member.LastSeenRunID).
				SetExternalID(department).SetName(department).SaveX(ctx)
		}
		client.DirectoryMemberDepartment.Create().SetSourceID(member.SourceID).SetLastSeenRunID(member.LastSeenRunID).
			SetDirectoryMemberID(member.ID).SetMemberExternalID(member.ExternalID).
			SetMemberEmailNormalized(member.EmailNormalized).SetDepartmentExternalID(department).SaveX(ctx)
	}
	for _, tc := range []struct {
		name    string
		primary string
		prepare func(*testing.T, *ent.Client, *ent.DirectoryMember)
		allowed bool
	}{
		{name: "primary fallback", primary: team, allowed: true},
		{name: "outside department", primary: outside},
		{name: "previous successful source", primary: team, prepare: func(t *testing.T, client *ent.Client, member *ent.DirectoryMember) {
			seedDepartmentMember(t, client, outside, member.EmailNormalized)
		}},
		{name: "no published snapshot", primary: team, prepare: func(t *testing.T, client *ent.Client, member *ent.DirectoryMember) {
			client.DirectorySource.UpdateOneID(member.SourceID).ClearLastSuccessfulRunID().ExecX(ctx)
		}},
		{name: "previous run membership", primary: outside, prepare: func(t *testing.T, client *ent.Client, member *ent.DirectoryMember) {
			membership(client, member, team)
			runID := seedSuccessfulRun(client, member.SourceID)
			client.DirectoryMember.UpdateOne(member).SetLastSeenRunID(runID).ExecX(ctx)
		}},
		{name: "previous run member", primary: team, prepare: func(t *testing.T, client *ent.Client, member *ent.DirectoryMember) {
			seedSuccessfulRun(client, member.SourceID)
		}},
		{name: "matched user changed email", primary: team, allowed: true, prepare: func(t *testing.T, client *ent.Client, member *ent.DirectoryMember) {
			other := client.User.Query().Where(entuser.UsernameEQ("other")).OnlyX(ctx)
			client.DirectoryMember.UpdateOne(member).SetMatchedUserID(other.ID).SetEmailNormalized("earlier@example.com").ExecX(ctx)
		}},
		{name: "email matches a different user", primary: team, prepare: func(t *testing.T, client *ent.Client, member *ent.DirectoryMember) {
			ownerID := client.User.Query().Where(entuser.UsernameEQ("owner")).OnlyIDX(ctx)
			client.DirectoryMember.UpdateOne(member).SetMatchedUserID(ownerID).ExecX(ctx)
		}},
		{name: "membership replaces primary", primary: team, prepare: func(t *testing.T, client *ent.Client, member *ent.DirectoryMember) {
			membership(client, member, outside)
		}},
		{name: "additional department", primary: outside, allowed: true, prepare: func(t *testing.T, client *ent.Client, member *ent.DirectoryMember) {
			membership(client, member, outside)
			membership(client, member, team)
		}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			client := testdb.Open(t)
			ownerID, otherID := seedUsers(t, client)
			seedDepartmentMember(t, client, tc.primary, "other@example.com")
			member := client.DirectoryMember.Query().OnlyX(ctx)
			if tc.prepare != nil {
				tc.prepare(t, client, member)
			}
			service, account := seedTransferAccount(client, ownerID)
			owner := client.TeamAccountManager.Query().OnlyX(ctx)
			options, err := service.SearchUserOptions(ctx, ownerID, false, account.ID, "other", "transfer")
			if err != nil {
				t.Fatal(err)
			}
			if tc.allowed && (len(options) != 1 || options[0].ID != otherID) {
				t.Errorf("transfer candidates = %+v, want user %d", options, otherID)
			}
			if !tc.allowed && len(options) != 0 {
				t.Errorf("unexpected transfer candidates: %+v", options)
			}
			err = service.Transfer(ctx, ownerID, false, account.ID, otherID)
			if !tc.allowed {
				var denied *PermissionError
				if !errors.As(err, &denied) {
					t.Errorf("Transfer() = %v, want permission error", err)
				}
				role := client.TeamAccountManager.Query().OnlyX(ctx)
				if client.TeamAccount.GetX(ctx, account.ID).OwnerUserID != ownerID ||
					role.ID != owner.ID || role.UserID != ownerID || role.Role != "owner" ||
					client.TeamAccountEvent.Query().ExistX(ctx) {
					t.Fatal("denial changed owner, access or audit")
				}
				return
			}
			if err != nil {
				t.Fatal(err)
			}
			role := client.TeamAccountManager.Query().OnlyX(ctx)
			if client.TeamAccount.GetX(ctx, account.ID).OwnerUserID != otherID ||
				role.UserID != otherID || role.Role != "owner" ||
				client.TeamAccountEvent.Query().OnlyX(ctx).Action != "owner_transferred" {
				t.Fatal("transfer did not replace ownership and record one event")
			}
		})
	}
}

func TestManagerGrantsAndAdminTransfersAllowPeopleAcrossDepartments(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	ownerID, otherID := seedUsers(t, client)
	seedDepartmentMember(t, client, "department-beta", "other@example.com")
	service, account := seedTransferAccount(client, ownerID)
	admin := client.User.Create().SetUsername("admin").SetEmail("admin@example.com").SetAuthSource("ldap").SetRole("admin").SaveX(ctx)
	shadow := client.User.Create().SetUsername("shadow").SetEmail("shadow@example.com").
		SetAuthSource("relay_sso").SetLoginPolicy(entuser.LoginPolicySSOOnly).SaveX(ctx)

	managers, err := service.SearchUserOptions(ctx, ownerID, false, account.ID, "other", "manager")
	if err != nil || len(managers) != 1 || managers[0].ID != otherID {
		t.Fatalf("manager candidates = %+v, %v", managers, err)
	}
	if added, err := service.AddManager(ctx, ownerID, false, account.ID, otherID); err != nil || !added {
		t.Fatalf("AddManager() = %t, %v", added, err)
	}
	options, err := service.SearchUserOptions(ctx, admin.ID, true, account.ID, "shadow", "transfer")
	if err != nil || len(options) != 0 {
		t.Fatalf("SSO-only transfer candidates = %+v, %v", options, err)
	}
	var invalid *ValidationError
	if err := service.Transfer(ctx, admin.ID, true, account.ID, shadow.ID); !errors.As(err, &invalid) {
		t.Fatalf("transfer to SSO-only user = %v, want validation error", err)
	}
	options, err = service.SearchUserOptions(ctx, admin.ID, true, account.ID, "other", "transfer")
	if err != nil || len(options) != 1 || options[0].ID != otherID {
		t.Fatalf("admin transfer candidates = %+v, %v", options, err)
	}
	if err := service.Transfer(ctx, admin.ID, true, account.ID, otherID); err != nil {
		t.Fatal(err)
	}
	if role := client.TeamAccountManager.Query().OnlyX(ctx); role.UserID != otherID || role.Role != "owner" {
		t.Fatal("admin transfer must promote the manager to sole owner")
	}
}

func TestTransferRejectsNonOwnerManager(t *testing.T) {
	client := testdb.Open(t)
	ownerID, otherID := seedUsers(t, client)
	provider := newFakeProvider()
	seedProvider(t, client)
	seedDepartmentMember(t, client, "department-alpha", "other@example.com")
	service := New(client, fakeResolver{provider}, fakeScope{departments: []string{"department-alpha"}}, "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef", nil)
	account, err := createTestAccount(t, service, provisionRequest{name: "Alpha", actorUserID: ownerID})
	if err != nil {
		t.Fatalf("Create() error = %v", err)
	}
	if _, err := service.AddManager(context.Background(), ownerID, false, account.ID, otherID); err != nil {
		t.Fatalf("AddManager() error = %v", err)
	}
	if err := service.Transfer(context.Background(), otherID, false, account.ID, otherID); err == nil {
		t.Fatal("a plain manager must not transfer ownership")
	}
}

func TestAdminMayGrantAnyGroup(t *testing.T) {
	client := testdb.Open(t)
	adminID, _ := seedUsers(t, client)
	seedProvider(t, client)
	provider := newFakeProvider()
	service := New(client, fakeResolver{provider}, fakeScope{}, "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef", nil)

	account, err := service.CreateForAdmin(context.Background(), AdminCreateInput{
		Name: "Alpha", DepartmentExternalID: "department-alpha", ActorUserID: adminID,
		AdditionalGroupIDs: []int64{25},
	})
	if err != nil {
		t.Fatalf("admin grant failed: %v", err)
	}
	if !provider.subscriptions[account.RelayUserID][25] {
		t.Fatalf("admin grant missing: %v", provider.subscriptions[account.RelayUserID])
	}
}

func TestCreateKeyRejectsGroupsWithoutSubscription(t *testing.T) {
	client := testdb.Open(t)
	ownerID, _ := seedUsers(t, client)
	seedProvider(t, client)
	provider := newFakeProvider()
	service := New(client, fakeResolver{provider}, fakeScope{departments: []string{"department-alpha"}}, "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef", nil)
	account, err := createTestAccount(t, service, provisionRequest{name: "Alpha", actorUserID: ownerID})
	if err != nil {
		t.Fatalf("Create() error = %v", err)
	}

	if _, _, err := service.CreateKey(context.Background(), ownerID, false, account.ID, 10, "china"); err != nil {
		t.Fatalf("subscribed group must be allowed: %v", err)
	}
	if _, _, err := service.CreateKey(context.Background(), ownerID, false, account.ID, 25, "not-subscribed"); err == nil {
		t.Fatal("unsubscribed group must be rejected")
	}
}

func TestRepresentativeCannotTransferOutsideDepartment(t *testing.T) {
	client := testdb.Open(t)
	ownerID, otherID := seedUsers(t, client)
	provider := newFakeProvider()
	seedProvider(t, client)
	seedDepartmentMember(t, client, "department-alpha", "owner@example.com")
	service := New(client, fakeResolver{provider}, fakeScope{departments: []string{"department-alpha"}}, "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef", nil)
	account, err := createTestAccount(t, service, provisionRequest{name: "Alpha", actorUserID: ownerID})
	if err != nil {
		t.Fatalf("Create() error = %v", err)
	}

	err = service.Transfer(context.Background(), ownerID, false, account.ID, otherID)
	var permission *PermissionError
	if !errors.As(err, &permission) {
		t.Fatalf("Transfer() error = %v, want PermissionError", err)
	}
}

func TestRepresentativeCanAddManagerOutsideDepartment(t *testing.T) {
	client := testdb.Open(t)
	ownerID, otherID := seedUsers(t, client)
	provider := newFakeProvider()
	seedProvider(t, client)
	seedDepartmentMember(t, client, "department-alpha", "owner@example.com")
	service := New(client, fakeResolver{provider}, fakeScope{departments: []string{"department-alpha"}}, "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef", nil)
	account, err := createTestAccount(t, service, provisionRequest{name: "Alpha", actorUserID: ownerID})
	if err != nil {
		t.Fatalf("Create() error = %v", err)
	}

	added, err := service.AddManager(context.Background(), ownerID, false, account.ID, otherID)
	if err != nil || !added {
		t.Fatalf("AddManager() = %v, %v, want added", added, err)
	}
	detail, err := service.Get(context.Background(), otherID, false, account.ID)
	if err != nil {
		t.Fatalf("new manager cannot read the account: %v", err)
	}
	found := false
	for _, manager := range detail.Managers {
		if manager.UserID == otherID && manager.Role == "manager" {
			found = true
		}
	}
	if !found {
		t.Fatalf("outside-department manager missing from %+v", detail.Managers)
	}
}

func TestManagerSearchIsOpenButTransferSearchStaysDepartmentScoped(t *testing.T) {
	client := testdb.Open(t)
	ownerID, otherID := seedUsers(t, client)
	provider := newFakeProvider()
	seedProvider(t, client)
	seedDepartmentMember(t, client, "department-alpha", "owner@example.com")
	service := New(client, fakeResolver{provider}, fakeScope{departments: []string{"department-alpha"}}, "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef", nil)
	account, err := createTestAccount(t, service, provisionRequest{name: "Alpha", actorUserID: ownerID})
	if err != nil {
		t.Fatalf("Create() error = %v", err)
	}

	managers, err := service.SearchUserOptions(context.Background(), ownerID, false, account.ID, "other", "manager")
	if err != nil || len(managers) != 1 || managers[0].ID != otherID {
		t.Fatalf("manager candidates = %+v, %v; want outside-department user", managers, err)
	}
	transfer, err := service.SearchUserOptions(context.Background(), ownerID, false, account.ID, "other", "transfer")
	if err != nil {
		t.Fatalf("transfer candidates error = %v", err)
	}
	for _, candidate := range transfer {
		if candidate.ID == otherID {
			t.Fatalf("transfer candidates must stay department-scoped: %+v", transfer)
		}
	}
}

func TestManagerSearchRequiresOwner(t *testing.T) {
	client := testdb.Open(t)
	ownerID, otherID := seedUsers(t, client)
	provider := newFakeProvider()
	seedProvider(t, client)
	service := New(client, fakeResolver{provider}, fakeScope{departments: []string{"department-alpha"}}, "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef", nil)
	account, err := createTestAccount(t, service, provisionRequest{name: "Alpha", actorUserID: ownerID})
	if err != nil {
		t.Fatalf("Create() error = %v", err)
	}
	if _, err := service.AddManager(context.Background(), ownerID, false, account.ID, otherID); err != nil {
		t.Fatalf("AddManager() error = %v", err)
	}
	_, err = service.SearchUserOptions(context.Background(), otherID, false, account.ID, "owner", "manager")
	var permission *PermissionError
	if !errors.As(err, &permission) {
		t.Fatalf("SearchUserOptions() error = %v, want PermissionError", err)
	}
}

func TestOrganizationAccountRemainsIneligibleAsManager(t *testing.T) {
	client := testdb.Open(t)
	ownerID, _ := seedUsers(t, client)
	orgAccount, err := client.User.Create().
		SetUsername("org-shadow").
		SetEmail("org-shadow@invalid.account").
		SetAuthSource("relay_sso").
		SetLoginPolicy(entuser.LoginPolicySSOOnly).
		Save(context.Background())
	if err != nil {
		t.Fatalf("create organization account identity: %v", err)
	}
	provider := newFakeProvider()
	seedProvider(t, client)
	service := New(client, fakeResolver{provider}, fakeScope{departments: []string{"department-alpha"}}, "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef", nil)
	account, err := createTestAccount(t, service, provisionRequest{name: "Alpha", actorUserID: ownerID})
	if err != nil {
		t.Fatalf("Create() error = %v", err)
	}

	_, err = service.AddManager(context.Background(), ownerID, false, account.ID, orgAccount.ID)
	var validation *ValidationError
	if !errors.As(err, &validation) {
		t.Fatalf("AddManager() error = %v, want ValidationError", err)
	}
	options, err := service.SearchUserOptions(context.Background(), ownerID, false, account.ID, "org-shadow", "manager")
	if err != nil {
		t.Fatalf("SearchUserOptions() error = %v", err)
	}
	for _, candidate := range options {
		if candidate.ID == orgAccount.ID {
			t.Fatalf("organization account appeared as a manager candidate: %+v", options)
		}
	}
}

func TestGroupOptionsRequireRepresentativeRole(t *testing.T) {
	client := testdb.Open(t)
	userID, _ := seedUsers(t, client)
	provider := newFakeProvider()
	seedProvider(t, client)
	service := New(client, fakeResolver{provider}, fakeScope{departments: nil}, "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef", nil)

	_, err := service.GroupOptionsForActor(context.Background(), userID, false, 0)
	var permission *PermissionError
	if !errors.As(err, &permission) {
		t.Fatalf("GroupOptionsForActor() error = %v, want PermissionError", err)
	}
}

func TestCreateKeyRetriesAfterPasswordRotation(t *testing.T) {
	client := testdb.Open(t)
	ownerID, _ := seedUsers(t, client)
	provider := newFakeProvider()
	provider.keyAuthFailures = 1
	seedProvider(t, client)
	service := New(client, fakeResolver{provider}, fakeScope{departments: []string{"department-alpha"}}, "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef", nil)
	account, err := createTestAccount(t, service, provisionRequest{name: "Alpha", actorUserID: ownerID})
	if err != nil {
		t.Fatalf("Create() error = %v", err)
	}

	key, secret, err := service.CreateKey(context.Background(), ownerID, false, account.ID, 10, "ci")
	if err != nil {
		t.Fatalf("CreateKey() error = %v", err)
	}
	if key == nil || strings.TrimSpace(secret) == "" {
		t.Fatalf("key = %+v secret = %q", key, secret)
	}
	if provider.keyCalls != 2 {
		t.Fatalf("relay key calls = %d, want 2 (one retry)", provider.keyCalls)
	}
}

func TestAddManagerIsIdempotent(t *testing.T) {
	client := testdb.Open(t)
	ownerID, otherID := seedUsers(t, client)
	provider := newFakeProvider()
	seedProvider(t, client)
	seedDepartmentMember(t, client, "department-alpha", "other@example.com")
	service := New(client, fakeResolver{provider}, fakeScope{departments: []string{"department-alpha"}}, "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef", nil)
	account, err := createTestAccount(t, service, provisionRequest{name: "Alpha", actorUserID: ownerID})
	if err != nil {
		t.Fatalf("Create() error = %v", err)
	}

	added, err := service.AddManager(context.Background(), ownerID, false, account.ID, otherID)
	if err != nil || !added {
		t.Fatalf("first AddManager() = %v, %v, want added", added, err)
	}
	added, err = service.AddManager(context.Background(), ownerID, false, account.ID, otherID)
	if err != nil || added {
		t.Fatalf("second AddManager() = %v, %v, want not added", added, err)
	}
	rows, err := client.TeamAccountManager.Query().All(context.Background())
	if err != nil {
		t.Fatalf("list managers: %v", err)
	}
	if len(rows) != 2 {
		t.Fatalf("manager rows = %d, want owner + manager only", len(rows))
	}
	events, err := client.TeamAccountEvent.Query().All(context.Background())
	if err != nil {
		t.Fatalf("list events: %v", err)
	}
	addedEvents := 0
	for _, event := range events {
		if event.Action == "manager_added" {
			addedEvents++
		}
	}
	if addedEvents != 1 {
		t.Fatalf("manager_added events = %d, want 1", addedEvents)
	}
}

func TestReplacementAccountAfterSuspension(t *testing.T) {
	client := testdb.Open(t)
	ownerID, _ := seedUsers(t, client)
	provider := newFakeProvider()
	seedProvider(t, client)
	service := New(client, fakeResolver{provider}, fakeScope{departments: []string{"department-alpha"}}, "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef", nil)

	first, err := createTestAccount(t, service, provisionRequest{name: "Alpha", actorUserID: ownerID})
	if err != nil {
		t.Fatalf("Create() first error = %v", err)
	}
	if err := service.SetStatus(context.Background(), ownerID, first.ID, "suspended"); err != nil {
		t.Fatalf("SetStatus(suspended) error = %v", err)
	}

	second, err := createTestAccount(t, service, provisionRequest{name: "Alpha replacement", actorUserID: ownerID})
	if err != nil {
		t.Fatalf("Create() replacement error = %v", err)
	}
	if second.RelayUsername == first.RelayUsername {
		t.Fatalf("replacement reused relay identity %q", second.RelayUsername)
	}

	if _, err := createTestAccount(t, service, provisionRequest{name: "Third", actorUserID: ownerID}); err == nil {
		t.Fatal("Create() while another account is active must fail")
	}
	if err := service.SetStatus(context.Background(), ownerID, first.ID, "active"); err == nil {
		t.Fatal("restoring the suspended account while another is active must fail")
	}
}

func TestSuspendedAccountHiddenFromMembers(t *testing.T) {
	client := testdb.Open(t)
	ownerID, otherID := seedUsers(t, client)
	provider := newFakeProvider()
	seedProvider(t, client)
	seedDepartmentMember(t, client, "department-alpha", "other@example.com")
	service := New(client, fakeResolver{provider}, fakeScope{departments: []string{"department-alpha"}}, "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef", nil)
	account, err := createTestAccount(t, service, provisionRequest{name: "Alpha", actorUserID: ownerID})
	if err != nil {
		t.Fatalf("Create() error = %v", err)
	}
	if _, err := service.AddManager(context.Background(), ownerID, false, account.ID, otherID); err != nil {
		t.Fatalf("AddManager() error = %v", err)
	}
	if err := service.SetStatus(context.Background(), ownerID, account.ID, "suspended"); err != nil {
		t.Fatalf("SetStatus() error = %v", err)
	}

	accounts, err := service.List(context.Background(), ownerID, false)
	if err != nil {
		t.Fatalf("List() error = %v", err)
	}
	if len(accounts) != 0 {
		t.Fatalf("suspended account leaked into member list: %+v", accounts)
	}
	_, err = service.Get(context.Background(), otherID, false, account.ID)
	var missing *NotFoundError
	if !errors.As(err, &missing) {
		t.Fatalf("Get() error = %v, want NotFoundError", err)
	}
	if _, err := service.Get(context.Background(), ownerID, true, account.ID); err != nil {
		t.Fatalf("admin Get() error = %v", err)
	}
}

func TestCreateUsesRelayRegistrationConcurrency(t *testing.T) {
	client := testdb.Open(t)
	ownerID, _ := seedUsers(t, client)
	provider := newFakeProvider()
	seedProvider(t, client)
	seedDepartmentMember(t, client, "department-alpha", "other@example.com")
	service := New(client, fakeResolver{provider}, fakeScope{departments: []string{"department-alpha"}}, "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef", nil)
	if _, err := createTestAccount(t, service, provisionRequest{name: "Alpha", actorUserID: ownerID}); err != nil {
		t.Fatalf("Create() error = %v", err)
	}
	if len(provider.created) != 1 || provider.created[0].Concurrency != 5 {
		t.Fatalf("relay concurrency = %+v, want 5", provider.created)
	}
}

func TestRepresentativeCreatesAgentOnlyAccount(t *testing.T) {
	client := testdb.Open(t)
	ownerID, _ := seedUsers(t, client)
	provider := newFakeProvider()
	seedProvider(t, client)
	seedDepartmentMember(t, client, "department-alpha", "other@example.com")
	service := New(client, fakeResolver{provider}, fakeScope{departments: []string{"department-alpha"}}, "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef", nil)

	account, err := service.CreateForRepresentative(context.Background(), RepresentativeCreateInput{
		DepartmentExternalID: "department-alpha",
		ActorUserID:          ownerID,
	})
	if err != nil {
		t.Fatalf("CreateForRepresentative() error = %v", err)
	}
	if got := provider.created[0].Concurrency; got != AgentOnlyConcurrency {
		t.Fatalf("concurrency = %d, want %d", got, AgentOnlyConcurrency)
	}
	if account.Name != "department-alpha" {
		t.Fatalf("generated name = %q, want the department name", account.Name)
	}
	subs := provider.subscriptions[account.RelayUserID]
	if len(subs) != 1 || !subs[AgentOnlyGroupID] {
		t.Fatalf("subscriptions = %v, want only the Agent group", subs)
	}
}

func TestAdminUpdatesAccountGroups(t *testing.T) {
	client := testdb.Open(t)
	ownerID, _ := seedUsers(t, client)
	provider := newFakeProvider()
	seedProvider(t, client)
	seedDepartmentMember(t, client, "department-alpha", "other@example.com")
	service := New(client, fakeResolver{provider}, fakeScope{departments: []string{"department-alpha"}}, "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef", nil)

	account, err := createTestAccount(t, service, provisionRequest{name: "Alpha", actorUserID: ownerID})
	if err != nil {
		t.Fatalf("Create() error = %v", err)
	}
	if _, err := service.UpdateGroups(context.Background(), ownerID, account.ID, []int64{12, 67}); err != nil {
		t.Fatalf("UpdateGroups() error = %v", err)
	}
	subs := provider.subscriptions[account.RelayUserID]
	if len(subs) != 2 || !subs[12] || !subs[67] {
		t.Fatalf("subscriptions = %v, want groups 12 and 67", subs)
	}
	events, err := service.Events(context.Background(), ownerID, true, account.ID, 10)
	if err != nil {
		t.Fatalf("Events() error = %v", err)
	}
	found := false
	for _, event := range events {
		if event["action"] == "groups_updated" {
			found = true
		}
	}
	if !found {
		t.Fatalf("groups_updated event missing: %v", events)
	}
}
