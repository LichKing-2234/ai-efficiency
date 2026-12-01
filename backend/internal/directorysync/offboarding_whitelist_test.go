package directorysync

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/ent"
	entuser "github.com/ai-efficiency/backend/ent/user"
	"github.com/ai-efficiency/backend/internal/testdb"
)

func seedWhitelistScenario(t *testing.T) (*ent.Client, context.Context, *ent.User, *ent.User) {
	t.Helper()
	client := testdb.Open(t)
	ctx := context.Background()
	createDirectorySnapshot(t, ctx, client, "Current Directory", "dept-current", "present@example.com", time.Date(2026, 7, 14, 9, 0, 0, 0, time.UTC))
	leaver := client.User.Create().
		SetUsername("leaver").
		SetEmail("leaver@example.com").
		SetAuthSource(entuser.AuthSourceLdap).
		SetRole(entuser.RoleUser).
		SetRelayUserID(51).
		SaveX(ctx)
	other := client.User.Create().
		SetUsername("other").
		SetEmail("other@example.com").
		SetAuthSource(entuser.AuthSourceLdap).
		SetRole(entuser.RoleUser).
		SetRelayUserID(52).
		SaveX(ctx)
	return client, ctx, leaver, other
}

func TestOffboardingWhitelistHidesCandidateAndKeepsCountInSync(t *testing.T) {
	client, ctx, leaver, other := seedWhitelistScenario(t)
	svc := NewService(client, ServiceOptions{})

	before, err := svc.ListOffboardingCandidates(ctx, OffboardingCandidateListParams{})
	if err != nil {
		t.Fatalf("ListOffboardingCandidates before: %v", err)
	}
	if before.Total != 2 {
		t.Fatalf("candidates before whitelist = %d, want 2", before.Total)
	}

	if _, err := svc.AddOffboardingWhitelist(ctx, AddOffboardingWhitelistRequest{
		UserID:        leaver.ID,
		Reason:        "external advisor without a directory record",
		AddedByUserID: 1,
	}); err != nil {
		t.Fatalf("AddOffboardingWhitelist: %v", err)
	}

	after, err := svc.ListOffboardingCandidates(ctx, OffboardingCandidateListParams{})
	if err != nil {
		t.Fatalf("ListOffboardingCandidates after: %v", err)
	}
	if after.Total != 1 {
		t.Fatalf("candidates after whitelist = %d, want 1", after.Total)
	}
	if len(after.Items) != 1 || after.Items[0].UserID != other.ID {
		t.Fatalf("candidates after whitelist = %+v, want only the non-whitelisted user", after.Items)
	}
	count, err := svc.CountOffboardingCandidates(ctx, 0)
	if err != nil {
		t.Fatalf("CountOffboardingCandidates: %v", err)
	}
	if count != 1 {
		t.Fatalf("offboarding count = %d, want 1; the whitelist must also leave the work item count", count)
	}

	whitelist, err := svc.ListOffboardingWhitelist(ctx, OffboardingWhitelistListParams{})
	if err != nil {
		t.Fatalf("ListOffboardingWhitelist: %v", err)
	}
	if whitelist.Total != 1 || len(whitelist.Items) != 1 {
		t.Fatalf("whitelist page = %+v, want one entry", whitelist)
	}
	if whitelist.Items[0].UserID != leaver.ID || whitelist.Items[0].Reason == "" {
		t.Fatalf("whitelist entry = %+v, want the leaver with its reason", whitelist.Items[0])
	}
}

func TestOffboardingWhitelistRemovalRestoresCandidate(t *testing.T) {
	client, ctx, leaver, _ := seedWhitelistScenario(t)
	svc := NewService(client, ServiceOptions{})
	if _, err := svc.AddOffboardingWhitelist(ctx, AddOffboardingWhitelistRequest{UserID: leaver.ID, Reason: "temporary exemption"}); err != nil {
		t.Fatalf("AddOffboardingWhitelist: %v", err)
	}
	if err := svc.RemoveOffboardingWhitelist(ctx, leaver.ID); err != nil {
		t.Fatalf("RemoveOffboardingWhitelist: %v", err)
	}
	page, err := svc.ListOffboardingCandidates(ctx, OffboardingCandidateListParams{})
	if err != nil {
		t.Fatalf("ListOffboardingCandidates: %v", err)
	}
	found := false
	for _, item := range page.Items {
		if item.UserID == leaver.ID {
			found = true
		}
	}
	if !found {
		t.Fatalf("candidates = %+v, want the removed whitelist user back", page.Items)
	}
	var conflict *ValidationError
	if err := svc.RemoveOffboardingWhitelist(ctx, leaver.ID); !errors.As(err, &conflict) {
		t.Fatalf("second removal error = %v, want a validation error", err)
	}
}

func TestOffboardingWhitelistRejectsDuplicateAndMissingReason(t *testing.T) {
	client, ctx, leaver, _ := seedWhitelistScenario(t)
	svc := NewService(client, ServiceOptions{})

	var validation *ValidationError
	if _, err := svc.AddOffboardingWhitelist(ctx, AddOffboardingWhitelistRequest{UserID: leaver.ID, Reason: "   "}); !errors.As(err, &validation) {
		t.Fatalf("blank reason error = %v, want a validation error", err)
	}
	if _, err := svc.AddOffboardingWhitelist(ctx, AddOffboardingWhitelistRequest{UserID: leaver.ID, Reason: "first"}); err != nil {
		t.Fatalf("AddOffboardingWhitelist: %v", err)
	}
	var conflict *ConflictError
	if _, err := svc.AddOffboardingWhitelist(ctx, AddOffboardingWhitelistRequest{UserID: leaver.ID, Reason: "second"}); !errors.As(err, &conflict) {
		t.Fatalf("duplicate whitelist error = %v, want a conflict error", err)
	}
}

func TestDisableRelayUserRejectsWhitelistedCandidate(t *testing.T) {
	client, ctx, leaver, _ := seedWhitelistScenario(t)
	disabler := &fakeRelayDisabler{}
	svc := NewService(client, ServiceOptions{
		RelayDisablers: fakeRelayDisablerResolver{disabler: disabler},
		TokenRevoker:   &fakeTokenRevoker{},
	})
	if _, err := svc.AddOffboardingWhitelist(ctx, AddOffboardingWhitelistRequest{UserID: leaver.ID, Reason: "keep access"}); err != nil {
		t.Fatalf("AddOffboardingWhitelist: %v", err)
	}
	_, err := svc.DisableRelayUserForCandidate(ctx, DisableCandidateRequest{
		UserID:       leaver.ID,
		ConfirmEmail: "leaver@example.com",
		Reason:       offboardingReasonMissingFromDirectory,
	})
	var conflict *ConflictError
	if !errors.As(err, &conflict) {
		t.Fatalf("disable error = %v, want a conflict error", err)
	}
	if len(disabler.disabled) != 0 {
		t.Fatalf("relay disabler calls = %d, want 0", len(disabler.disabled))
	}
}

func TestListOffboardingWhitelistMarksReturnedMembers(t *testing.T) {
	client, ctx, leaver, _ := seedWhitelistScenario(t)
	svc := NewService(client, ServiceOptions{})
	if _, err := svc.AddOffboardingWhitelist(ctx, AddOffboardingWhitelistRequest{UserID: leaver.ID, Reason: "keep access"}); err != nil {
		t.Fatalf("AddOffboardingWhitelist: %v", err)
	}
	page, err := svc.ListOffboardingWhitelist(ctx, OffboardingWhitelistListParams{})
	if err != nil {
		t.Fatalf("ListOffboardingWhitelist: %v", err)
	}
	if len(page.Items) != 1 || page.Items[0].InDirectory {
		t.Fatalf("whitelist items = %+v, want one entry not present in the directory", page.Items)
	}
}
