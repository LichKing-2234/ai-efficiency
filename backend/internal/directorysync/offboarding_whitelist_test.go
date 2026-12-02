package directorysync

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"sync"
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

func TestListOffboardingWhitelistSearchMatchesReason(t *testing.T) {
	client, ctx, leaver, other := seedWhitelistScenario(t)
	svc := NewService(client, ServiceOptions{})
	if _, err := svc.AddOffboardingWhitelist(ctx, AddOffboardingWhitelistRequest{UserID: leaver.ID, Reason: "External Advisor"}); err != nil {
		t.Fatalf("AddOffboardingWhitelist leaver: %v", err)
	}
	if _, err := svc.AddOffboardingWhitelist(ctx, AddOffboardingWhitelistRequest{UserID: other.ID, Reason: "长期实习生"}); err != nil {
		t.Fatalf("AddOffboardingWhitelist other: %v", err)
	}

	byReason, err := svc.ListOffboardingWhitelist(ctx, OffboardingWhitelistListParams{Query: "advisor"})
	if err != nil {
		t.Fatalf("ListOffboardingWhitelist by reason: %v", err)
	}
	if byReason.Total != 1 || len(byReason.Items) != 1 || byReason.Items[0].UserID != leaver.ID {
		t.Fatalf("reason search = %+v, want only the advisor entry", byReason.Items)
	}

	byChineseReason, err := svc.ListOffboardingWhitelist(ctx, OffboardingWhitelistListParams{Query: "实习生"})
	if err != nil {
		t.Fatalf("ListOffboardingWhitelist by Chinese reason: %v", err)
	}
	if byChineseReason.Total != 1 || byChineseReason.Items[0].UserID != other.ID {
		t.Fatalf("Chinese reason search = %+v, want only the intern entry", byChineseReason.Items)
	}

	byEmail, err := svc.ListOffboardingWhitelist(ctx, OffboardingWhitelistListParams{Query: "leaver@"})
	if err != nil {
		t.Fatalf("ListOffboardingWhitelist by email: %v", err)
	}
	if byEmail.Total != 1 || byEmail.Items[0].UserID != leaver.ID {
		t.Fatalf("email search = %+v, want only the leaver entry", byEmail.Items)
	}

	none, err := svc.ListOffboardingWhitelist(ctx, OffboardingWhitelistListParams{Query: "no-such-thing"})
	if err != nil {
		t.Fatalf("ListOffboardingWhitelist miss: %v", err)
	}
	if none.Total != 0 || len(none.Items) != 0 {
		t.Fatalf("missing search = %+v, want an empty page", none.Items)
	}
}

func TestListOffboardingWhitelistBoundsAndPagination(t *testing.T) {
	client, ctx, _, _ := seedWhitelistScenario(t)
	svc := NewService(client, ServiceOptions{})
	for i := 0; i < 3; i++ {
		u := client.User.Create().
			SetUsername(fmt.Sprintf("bulk-%d", i)).
			SetEmail(fmt.Sprintf("bulk-%d@example.com", i)).
			SetAuthSource(entuser.AuthSourceLdap).
			SetRole(entuser.RoleUser).
			SetRelayUserID(200 + i).
			SaveX(ctx)
		if _, err := svc.AddOffboardingWhitelist(ctx, AddOffboardingWhitelistRequest{UserID: u.ID, Reason: "bulk"}); err != nil {
			t.Fatalf("AddOffboardingWhitelist bulk-%d: %v", i, err)
		}
	}

	first, err := svc.ListOffboardingWhitelist(ctx, OffboardingWhitelistListParams{Page: 1, PageSize: 2})
	if err != nil {
		t.Fatalf("ListOffboardingWhitelist page 1: %v", err)
	}
	if first.Total != 3 || len(first.Items) != 2 || first.PageSize != 2 {
		t.Fatalf("page 1 = %+v, want total 3 with 2 items", first)
	}
	second, err := svc.ListOffboardingWhitelist(ctx, OffboardingWhitelistListParams{Page: 2, PageSize: 2})
	if err != nil {
		t.Fatalf("ListOffboardingWhitelist page 2: %v", err)
	}
	if len(second.Items) != 1 {
		t.Fatalf("page 2 items = %d, want 1", len(second.Items))
	}
	beyond, err := svc.ListOffboardingWhitelist(ctx, OffboardingWhitelistListParams{Page: 9, PageSize: 2})
	if err != nil {
		t.Fatalf("ListOffboardingWhitelist page 9: %v", err)
	}
	if len(beyond.Items) != 0 || beyond.Total != 3 {
		t.Fatalf("page 9 = %+v, want an empty page that still reports the total", beyond)
	}

	oversized, err := svc.ListOffboardingWhitelist(ctx, OffboardingWhitelistListParams{PageSize: 5000})
	if err != nil {
		t.Fatalf("ListOffboardingWhitelist oversized page: %v", err)
	}
	if oversized.PageSize != maxOffboardingWhitelistPageSize {
		t.Fatalf("page size = %d, want the %d cap", oversized.PageSize, maxOffboardingWhitelistPageSize)
	}
	zero, err := svc.ListOffboardingWhitelist(ctx, OffboardingWhitelistListParams{Page: -3, PageSize: -1})
	if err != nil {
		t.Fatalf("ListOffboardingWhitelist zero page: %v", err)
	}
	if zero.Page != 1 || zero.PageSize != defaultOffboardingWhitelistPageSize {
		t.Fatalf("normalized page = %d/%d, want 1/%d", zero.Page, zero.PageSize, defaultOffboardingWhitelistPageSize)
	}
}

func TestAddOffboardingWhitelistRejectsUnusableUsers(t *testing.T) {
	client, ctx, _, _ := seedWhitelistScenario(t)
	svc := NewService(client, ServiceOptions{})

	noRelay := client.User.Create().
		SetUsername("no-relay").
		SetEmail("no-relay@example.com").
		SetAuthSource(entuser.AuthSourceLdap).
		SetRole(entuser.RoleUser).
		SaveX(ctx)
	var validation *ValidationError
	if _, err := svc.AddOffboardingWhitelist(ctx, AddOffboardingWhitelistRequest{UserID: noRelay.ID, Reason: "why"}); !errors.As(err, &validation) {
		t.Fatalf("user without relay binding error = %v, want a validation error", err)
	}

	noEmail := client.User.Create().
		SetUsername("no-email").
		SetEmail("   ").
		SetAuthSource(entuser.AuthSourceLdap).
		SetRole(entuser.RoleUser).
		SetRelayUserID(300).
		SaveX(ctx)
	if _, err := svc.AddOffboardingWhitelist(ctx, AddOffboardingWhitelistRequest{UserID: noEmail.ID, Reason: "why"}); !errors.As(err, &validation) {
		t.Fatalf("blank email error = %v, want a validation error", err)
	}

	if _, err := svc.AddOffboardingWhitelist(ctx, AddOffboardingWhitelistRequest{UserID: 999999, Reason: "why"}); !ent.IsNotFound(err) {
		t.Fatalf("missing user error = %v, want not found", err)
	}
}

func TestAddOffboardingWhitelistRejectsOverlongReason(t *testing.T) {
	client, ctx, leaver, _ := seedWhitelistScenario(t)
	svc := NewService(client, ServiceOptions{})

	atLimit := strings.Repeat("a", maxOffboardingWhitelistReasonLength)
	if _, err := svc.AddOffboardingWhitelist(ctx, AddOffboardingWhitelistRequest{UserID: leaver.ID, Reason: atLimit}); err != nil {
		t.Fatalf("reason at the limit must be accepted: %v", err)
	}
	if err := svc.RemoveOffboardingWhitelist(ctx, leaver.ID); err != nil {
		t.Fatalf("RemoveOffboardingWhitelist: %v", err)
	}

	overLimit := strings.Repeat("a", maxOffboardingWhitelistReasonLength+1)
	var validation *ValidationError
	if _, err := svc.AddOffboardingWhitelist(ctx, AddOffboardingWhitelistRequest{UserID: leaver.ID, Reason: overLimit}); !errors.As(err, &validation) {
		t.Fatalf("overlong reason error = %v, want a validation error", err)
	}

	// Multibyte reasons count characters, not bytes: 500 CJK characters fit.
	cjk := strings.Repeat("白", maxOffboardingWhitelistReasonLength)
	if _, err := svc.AddOffboardingWhitelist(ctx, AddOffboardingWhitelistRequest{UserID: leaver.ID, Reason: cjk}); err != nil {
		t.Fatalf("multibyte reason at the limit must be accepted: %v", err)
	}
}

func TestWhitelistSurvivesMissingLocalUserAndMissingSnapshot(t *testing.T) {
	client, ctx, leaver, _ := seedWhitelistScenario(t)
	svc := NewService(client, ServiceOptions{})
	if _, err := svc.AddOffboardingWhitelist(ctx, AddOffboardingWhitelistRequest{UserID: leaver.ID, Reason: "orphan check"}); err != nil {
		t.Fatalf("AddOffboardingWhitelist: %v", err)
	}

	// A whitelist row whose user disappeared must be skipped rather than
	// surface a half-empty card or fail the whole page.
	client.DirectoryOffboardingWhitelist.Delete().ExecX(ctx)
	client.User.Delete().ExecX(ctx)
	if _, err := client.DirectoryOffboardingWhitelist.Create().
		SetUserID(leaver.ID).
		SetRelayUserID(51).
		SetReason("orphan check").
		SetAddedByUserID(1).
		Save(ctx); err != nil {
		t.Fatalf("seed orphan whitelist: %v", err)
	}
	orphanPage, err := svc.ListOffboardingWhitelist(ctx, OffboardingWhitelistListParams{})
	if err != nil {
		t.Fatalf("ListOffboardingWhitelist with an orphan row: %v", err)
	}
	if orphanPage.Total != 1 || len(orphanPage.Items) != 0 {
		t.Fatalf("orphan page = %+v, want a total that still counts the row with no card", orphanPage)
	}
}

func TestConcurrentWhitelistAddsKeepOneEntryPerUser(t *testing.T) {
	client, ctx, leaver, _ := seedWhitelistScenario(t)
	svc := NewService(client, ServiceOptions{})

	const attempts = 8
	var wg sync.WaitGroup
	errs := make([]error, attempts)
	wg.Add(attempts)
	for i := 0; i < attempts; i++ {
		go func(i int) {
			defer wg.Done()
			_, errs[i] = svc.AddOffboardingWhitelist(ctx, AddOffboardingWhitelistRequest{UserID: leaver.ID, Reason: fmt.Sprintf("race-%d", i)})
		}(i)
	}
	wg.Wait()

	succeeded := 0
	for _, err := range errs {
		if err == nil {
			succeeded++
			continue
		}
		var conflict *ConflictError
		if !errors.As(err, &conflict) {
			t.Fatalf("losing add error = %v, want a conflict error", err)
		}
	}
	if succeeded != 1 {
		t.Fatalf("successful adds = %d, want exactly 1", succeeded)
	}
	count, err := client.DirectoryOffboardingWhitelist.Query().Count(ctx)
	if err != nil {
		t.Fatalf("count whitelist rows: %v", err)
	}
	if count != 1 {
		t.Fatalf("whitelist rows = %d, want 1", count)
	}
	candidates, err := svc.CountOffboardingCandidates(ctx, 0)
	if err != nil {
		t.Fatalf("CountOffboardingCandidates: %v", err)
	}
	if candidates != 1 {
		t.Fatalf("offboarding candidates = %d, want 1 after the racing adds", candidates)
	}
}

func TestWhitelistedUserDisappearsAndReturnsAcrossSnapshotChanges(t *testing.T) {
	client, ctx, leaver, _ := seedWhitelistScenario(t)
	svc := NewService(client, ServiceOptions{})
	if _, err := svc.AddOffboardingWhitelist(ctx, AddOffboardingWhitelistRequest{UserID: leaver.ID, Reason: "keep access"}); err != nil {
		t.Fatalf("AddOffboardingWhitelist: %v", err)
	}

	// The user shows up in a new directory snapshot: the whitelist entry stays
	// but is flagged so an administrator can retire it.
	createDirectorySnapshot(t, ctx, client, "Next Directory", "dept-next", "leaver@example.com", time.Date(2026, 8, 1, 9, 0, 0, 0, time.UTC))
	page, err := svc.ListOffboardingWhitelist(ctx, OffboardingWhitelistListParams{})
	if err != nil {
		t.Fatalf("ListOffboardingWhitelist: %v", err)
	}
	if len(page.Items) != 1 || !page.Items[0].InDirectory {
		t.Fatalf("whitelist items = %+v, want the entry flagged as back in the directory", page.Items)
	}

	// The whitelisted user is present again, so they are not a candidate for
	// either reason; the second seeded user is still absent and remains one.
	candidates, err := svc.ListOffboardingCandidates(ctx, OffboardingCandidateListParams{})
	if err != nil {
		t.Fatalf("ListOffboardingCandidates: %v", err)
	}
	for _, item := range candidates.Items {
		if item.UserID == leaver.ID {
			t.Fatalf("candidates = %+v, want the returned user excluded", candidates.Items)
		}
	}
	if candidates.Total != 1 {
		t.Fatalf("candidates total = %d, want the 1 still-absent user", candidates.Total)
	}
}
