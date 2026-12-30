package relayplanning

import (
	"context"
	"database/sql"
	"errors"
	"reflect"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/directorymember"
	"github.com/ai-efficiency/backend/ent/relaygroupmapping"
	"github.com/ai-efficiency/backend/ent/user"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/testdb"
)

type ownershipTestProvider struct {
	*repairProvider
}

func (p ownershipTestProvider) ListAccountsForPlatform(_ context.Context, platform string) ([]relay.Account, error) {
	if platform == "anthropic" {
		return []relay.Account{{ID: 81, Name: "Account Beta", Platform: platform, GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 203}}}}, nil
	}
	return []relay.Account{{ID: 71, Name: "Account Alpha", Platform: "openai", GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 101}}}}, nil
}

func ownershipFixture(t *testing.T) (*memberSourceFixture, *repairProvider, *ent.User, *ent.DirectoryDepartment) {
	return seedOwnershipFixture(t, testdb.Open(t))
}

func seedOwnershipFixture(t *testing.T, client *ent.Client) (*memberSourceFixture, *repairProvider, *ent.User, *ent.DirectoryDepartment) {
	t.Helper()
	ctx := context.Background()
	f, p := seedRepairFixture(seedMemberSourceFixture(t, client))
	target := f.client.DirectoryDepartment.Query().OnlyX(ctx)
	parent := f.client.DirectoryDepartment.Create().SetSourceID(target.SourceID).SetLastSeenRunID(target.LastSeenRunID).
		SetExternalID("dept-parent").SetName("Parent").SaveX(ctx)
	target = target.Update().SetParentExternalID(parent.ExternalID).SetEffectiveParentExternalID(parent.ExternalID).SaveX(ctx)
	f.mapping = f.mapping.Update().SetDepartmentExternalID("dept-obsolete").SetDepartmentName(target.Name).SaveX(ctx)
	admin := f.client.User.Create().SetUsername("admin").SetEmail("admin@example.org").SetAuthSource(user.AuthSourceLdap).SetRole(user.RoleAdmin).SaveX(ctx)
	f.service = NewService(f.client, relayPlanningProviderResolver(func(context.Context, int) (relay.Provider, error) {
		return ownershipTestProvider{p}, nil
	}), nil)
	return f, p, admin, target
}

func TestDepartmentOwnershipSeesOrdinaryPlanningWritesThatCommitWhileWaiting(t *testing.T) {
	for _, writer := range []string{"new plan reservation", "replan", "maintenance rebind"} {
		t.Run(writer, func(t *testing.T) {
			ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
			defer cancel()
			client, dsn := testdb.OpenWithDSN(t)
			f, p, admin, target := seedOwnershipFixture(t, client)
			p.groups = append(p.groups,
				relay.Group{ID: 201, Name: "Other Template", Platform: "anthropic", Status: "active"},
				relay.Group{ID: 202, Name: "Other Source", Platform: "anthropic", Status: "active"},
				relay.Group{ID: 203, Name: "Other Target", Platform: "anthropic", Status: "active"})
			beforeSubs, beforeKeys := append([]relay.UserSubscription(nil), p.subscriptions...), append([]relay.APIKey(nil), p.keys...)
			var ordinary *ent.RelayGroupMapping
			if writer != "new plan reservation" {
				ordinary = client.RelayGroupMapping.Create().SetProviderID(f.mapping.ProviderID).
					SetPlatform("anthropic").SetDepartmentExternalID("dept-parent").SetDepartmentName("Parent").
					SetTemplateGroupID(201).SetSourceGroupID(202).SetGroupIds([]int64{203}).SetWeeklyCostTarget(2500).SaveX(ctx)
			}
			review := reviewedOwnership(t, f, admin.ID, target.ExternalID)
			probe, err := sql.Open("postgres", dsn)
			if err != nil {
				t.Fatal(err)
			}
			defer probe.Close()
			guard, err := probe.BeginTx(ctx, nil)
			if err != nil {
				t.Fatal(err)
			}
			defer guard.Rollback()
			var blockerPID int
			if err := guard.QueryRowContext(ctx, "SELECT pg_backend_pid() FROM users WHERE id = $1 FOR UPDATE", admin.ID).Scan(&blockerPID); err != nil {
				t.Fatal(err)
			}
			confirmation := make(chan error, 1)
			go func() {
				_, err := executeOwnership(ctx, f, admin.ID, target.ExternalID, review.Fingerprint)
				confirmation <- err
			}()
			tick := time.NewTicker(10 * time.Millisecond)
			defer tick.Stop()
			for {
				var blocked bool
				if err := probe.QueryRowContext(ctx, "SELECT EXISTS (SELECT 1 FROM pg_stat_activity WHERE $1 = ANY(pg_blocking_pids(pid)))", blockerPID).Scan(&blocked); err != nil {
					t.Fatal(err)
				}
				if blocked {
					break
				}
				select {
				case err := <-confirmation:
					t.Fatalf("ownership confirmation bypassed the row barrier: %v", err)
				case <-tick.C:
				case <-ctx.Done():
					t.Fatal("ownership confirmation did not reach the row barrier")
				}
			}
			switch writer {
			case "new plan reservation":
				_, created, err := f.service.beginInitialDurableExecution(ctx, &Plan{
					ProviderID: f.mapping.ProviderID, Platform: "anthropic", DepartmentID: target.ExternalID, DepartmentName: target.Name,
					TemplateGroupID: 201, SourceGroupID: 202, RelationshipFingerprint: "test-initial-preview",
				}, ExecuteRequest{OperationKey: "test-ordinary-create", InitiatedByUserID: admin.ID})
				if err != nil || created == nil {
					t.Fatalf("ordinary initial planning admission: %+v, %v", created, err)
				}
			case "replan":
				request := PreviewRequest{DepartmentID: target.ExternalID, Assignments: []Assignment{{Index: 0, TargetGroupID: 203}}}
				plan, err := f.service.PreviewReplan(ctx, ordinary.ID, ReplanPreviewRequest{
					DepartmentID: request.DepartmentID, Assignments: request.Assignments,
				})
				if err != nil {
					t.Fatalf("ordinary Replan preview: %v", err)
				}
				result, err := f.service.ExecuteReplan(ctx, ordinary.ID, ExecuteRequest{PreviewRequest: request,
					OperationKey: "test-ordinary-replan", InitiatedByUserID: admin.ID,
					ExpectedRelationshipFingerprint: plan.RelationshipFingerprint, ExpectedEffectsFingerprint: plan.EffectsFingerprint})
				if err != nil || result.Mapping == nil || result.Mapping.DepartmentID != target.ExternalID {
					t.Fatalf("ordinary Replan confirm: %+v, %v", result, err)
				}
			case "maintenance rebind":
				if _, err := f.service.Rebind(ctx, ordinary.ID, target.ExternalID, 0, 0, []int64{203}, "active"); err != nil {
					t.Fatalf("ordinary Rebind: %v", err)
				}
			}
			if err := guard.Rollback(); err != nil {
				t.Fatal(err)
			}
			var stale *StalePlanError
			if err := <-confirmation; !errors.As(err, &stale) {
				t.Fatalf("expected ownership confirmation to reject the now-occupied target: %v", err)
			}
			occupant := client.RelayGroupMapping.Query().Where(relaygroupmapping.ProviderIDEQ(f.mapping.ProviderID),
				relaygroupmapping.DepartmentExternalIDEQ(target.ExternalID)).OnlyX(ctx)
			source := client.RelayGroupMapping.GetX(ctx, f.mapping.ID)
			if occupant.Platform != "anthropic" || source.DepartmentExternalID != f.mapping.DepartmentExternalID || source.BaselineRevision != f.mapping.BaselineRevision {
				t.Fatalf("unexpected target %+v or source %+v", occupant, source)
			}
			if p.assignmentCalls != 0 || len(p.removed) != 0 || len(p.bound) != 0 ||
				!reflect.DeepEqual(p.subscriptions, beforeSubs) || !reflect.DeepEqual(p.keys, beforeKeys) {
				t.Fatal("planning contention changed Relay relationships")
			}
		})
	}
}

func TestOrdinaryPlanningKeepsPerPlatformRulesAfterOwnershipSave(t *testing.T) {
	ctx := context.Background()
	f, _, admin, target := ownershipFixture(t)
	review := reviewedOwnership(t, f, admin.ID, target.ExternalID)
	if _, err := executeOwnership(ctx, f, admin.ID, target.ExternalID, review.Fingerprint); err != nil {
		t.Fatal(err)
	}
	ordinary := func(platform string) error {
		_, _, err := f.service.beginInitialDurableExecution(ctx, &Plan{
			ProviderID: f.mapping.ProviderID, Platform: platform, DepartmentID: target.ExternalID,
			DepartmentName: target.Name, RelationshipFingerprint: "test-ordinary-preview",
		}, ExecuteRequest{OperationKey: "test-ordinary-" + platform, InitiatedByUserID: admin.ID})
		return err
	}
	var existing *ExistingMappingError
	if err := ordinary("openai"); !errors.As(err, &existing) || existing.MappingID != f.mapping.ID {
		t.Fatalf("expected existing OpenAI mapping: %v", err)
	}
	if err := ordinary("anthropic"); err != nil {
		t.Fatalf("ordinary planning must still permit a separate Anthropic mapping: %v", err)
	}
}

func reviewedOwnership(t *testing.T, f *memberSourceFixture, adminID int, targetID string) *DepartmentOwnershipReview {
	t.Helper()
	plan, err := f.service.PreviewReplan(context.Background(), f.mapping.ID, ReplanPreviewRequest{
		DepartmentOwnershipOnly: true, DepartmentID: targetID, InitiatedByUserID: adminID,
	})
	if err != nil || plan == nil || plan.DepartmentOwnership == nil {
		t.Fatalf("preview = %+v, error = %v", plan, err)
	}
	return plan.DepartmentOwnership
}

func executeOwnership(ctx context.Context, f *memberSourceFixture, adminID int, targetID, fingerprint string) (*ExecutionResult, error) {
	return f.service.ExecuteReplan(ctx, f.mapping.ID, ExecuteRequest{
		PreviewRequest: PreviewRequest{DepartmentID: targetID}, DepartmentOwnershipOnly: true,
		InitiatedByUserID: adminID, ExpectedRelationshipFingerprint: fingerprint,
	})
}

func TestDepartmentOwnershipOnlyUpdatesSavedDepartment(t *testing.T) {
	ctx := context.Background()
	f, relayProvider, admin, target := ownershipFixture(t)
	f.mapping = f.mapping.Update().SetAccountManagementInitialized(true).
		SetDesiredAccounts(map[string][]map[string]int64{"101": {{"account_id": 9007199254740993, "priority": 1}}}).SaveX(ctx)
	if source := reviewedOwnership(t, f, admin.ID, "").Source; source.Status != "missing" || source.ID != f.mapping.DepartmentExternalID {
		t.Fatalf("unexpected source %+v", source)
	}
	member := f.client.DirectoryMember.Query().Where(directorymember.MatchedUserIDEQ(f.dave.ID)).OnlyX(ctx)
	f.client.DirectoryMemberDepartment.Create().SetSourceID(target.SourceID).SetLastSeenRunID(target.LastSeenRunID).
		SetDirectoryMemberID(member.ID).SetMemberExternalID(member.ExternalID).SetMemberEmailNormalized(member.EmailNormalized).
		SetDepartmentExternalID("dept-parent").SaveX(ctx)
	review := reviewedOwnership(t, f, admin.ID, target.ExternalID)
	if review.Fingerprint == "" || review.Target.Path != "Parent / Department Alpha" || len(review.Plan.Members) != 2 ||
		review.Plan.Members[1].Review != "multiple" || review.CandidateCount != 1 || review.Candidates[0].ID != f.carol.ID ||
		len(review.Plan.Groups[0].Accounts) != 1 || review.Plan.Groups[0].Accounts[0].ID != 71 ||
		len(review.Plan.Groups[0].SavedAccounts) != 1 || review.Plan.Groups[0].SavedAccounts[0].ID != 9007199254740993 ||
		len(review.Plan.Groups[0].Subscriptions) != 2 {
		t.Fatalf("unexpected preview %+v, plan %+v", review, review.Plan)
	}
	beforeSubscriptions := append([]relay.UserSubscription(nil), relayProvider.subscriptions...)
	beforeKeys := append([]relay.APIKey(nil), relayProvider.keys...)
	result, err := executeOwnership(ctx, f, admin.ID, target.ExternalID, review.Fingerprint)
	if err != nil || result == nil || result.Mapping == nil || result.Mapping.DepartmentID != target.ExternalID {
		t.Fatalf("save: %+v, %v", result, err)
	}
	row := f.client.RelayGroupMapping.GetX(ctx, f.mapping.ID)
	if row.DepartmentName != target.Name || row.BaselineRevision != f.mapping.BaselineRevision+1 ||
		!reflect.DeepEqual(row.SourceDepartmentIds, []string{"dept-obsolete", target.ExternalID}) ||
		!reflect.DeepEqual(row.GroupIds, f.mapping.GroupIds) || !reflect.DeepEqual(row.MemberAssignments, f.mapping.MemberAssignments) ||
		!reflect.DeepEqual(row.MemberSources, f.mapping.MemberSources) || !reflect.DeepEqual(row.OperationState, f.mapping.OperationState) ||
		!reflect.DeepEqual(row.DesiredAccounts, f.mapping.DesiredAccounts) {
		t.Fatalf("unexpected saved mapping %+v", row)
	}
	_, err = executeOwnership(ctx, f, admin.ID, target.ExternalID, review.Fingerprint)
	var stale *StalePlanError
	if !errors.As(err, &stale) || f.client.RelayGroupMapping.GetX(ctx, f.mapping.ID).BaselineRevision != row.BaselineRevision {
		t.Fatalf("old confirmation after save: %v", err)
	}
	if relayProvider.assignmentCalls != 0 || len(relayProvider.removed) != 0 || len(relayProvider.bound) != 0 ||
		!reflect.DeepEqual(relayProvider.subscriptions, beforeSubscriptions) || !reflect.DeepEqual(relayProvider.keys, beforeKeys) ||
		f.client.RelationshipOperation.Query().CountX(ctx) != 0 {
		t.Fatal("ownership save changed Relay relationships")
	}
}

func TestDepartmentOwnershipStaleAndConflictingReviewsWriteNothing(t *testing.T) {
	ctx := context.Background()
	for _, scenario := range []string{"same name new ID", "source recovered", "destination plan", "assigned group changed", "subscription changed", "relay identity replaced", "role lost"} {
		t.Run(scenario, func(t *testing.T) {
			f, relayProvider, admin, target := ownershipFixture(t)
			review := reviewedOwnership(t, f, admin.ID, target.ExternalID)
			if review.Fingerprint == "" {
				t.Fatalf("not confirmable: %+v", review)
			}
			switch scenario {
			case "same name new ID":
				target.Update().SetExternalID("dept-replaced-again").SaveX(ctx)
			case "source recovered":
				f.client.DirectoryDepartment.Create().SetSourceID(target.SourceID).SetLastSeenRunID(target.LastSeenRunID).
					SetExternalID(f.mapping.DepartmentExternalID).SetName(f.mapping.DepartmentName).SaveX(ctx)
				if check := reviewedOwnership(t, f, admin.ID, ""); check.Source.Status != "available" {
					t.Fatalf("source recovery ignored: %+v", check)
				}
			case "destination plan":
				f.client.RelayGroupMapping.Create().SetProviderID(f.mapping.ProviderID).SetPlatform("openai").
					SetDepartmentExternalID(target.ExternalID).SetGroupIds([]int64{102}).SaveX(ctx)
				blocked := reviewedOwnership(t, f, admin.ID, target.ExternalID)
				if blocked.Blocker != "target_conflict" || len(blocked.Conflicts) != 1 || blocked.Fingerprint != "" {
					t.Fatalf("conflict omitted: %+v", blocked)
				}
			case "assigned group changed":
				f.mapping.Update().SetMemberAssignments(map[string]int64{}).SaveX(ctx)
			case "subscription changed":
				relayProvider.subscriptions[0].Status = "expired"
			case "relay identity replaced":
				relayID := int64(*f.alice.RelayUserID)
				remote := relayProvider.relayUsers[relayID]
				remote.Email, remote.Username = "other@example.com", "other"
				relayProvider.relayUsers[relayID] = remote
				next := reviewedOwnership(t, f, admin.ID, target.ExternalID)
				member := next.Plan.Members[0]
				if !member.IdentityUnverified || !member.SubscriptionsUnknown || member.RelayID != "" ||
					len(next.Plan.Groups[0].Subscriptions) != 1 || next.Fingerprint == review.Fingerprint {
					t.Fatalf("attributed subscriptions to unverified member: %+v, %+v", member, next.Plan.Groups)
				}
			case "role lost":
				admin.Update().SetRole(user.RoleUser).SaveX(ctx)
			}
			_, err := executeOwnership(ctx, f, admin.ID, target.ExternalID, review.Fingerprint)
			var stale *StalePlanError
			if scenario == "role lost" {
				if !errors.Is(err, ErrDepartmentOwnershipForbidden) {
					t.Fatalf("expected forbidden, got %v", err)
				}
			} else if !errors.As(err, &stale) {
				t.Fatalf("expected stale, got %v", err)
			}
			if row := f.client.RelayGroupMapping.GetX(ctx, f.mapping.ID); row.DepartmentExternalID != f.mapping.DepartmentExternalID || row.BaselineRevision != f.mapping.BaselineRevision {
				t.Fatalf("unexpected save: %+v", row)
			}
			if relayProvider.assignmentCalls != 0 || len(relayProvider.removed) != 0 || len(relayProvider.bound) != 0 {
				t.Fatal("rejected confirmation wrote to Relay")
			}
		})
	}
}

func TestDepartmentOwnershipWithoutSuccessfulDirectoryIsUnknown(t *testing.T) {
	f, _, admin, target := ownershipFixture(t)
	f.client.DirectorySource.UpdateOneID(target.SourceID).ClearLastSuccessfulRunID().SaveX(context.Background())
	review := reviewedOwnership(t, f, admin.ID, "")
	if review.Source.Status != "unknown" || review.Blocker != "directory_unknown" || review.Fingerprint != "" {
		t.Fatalf("classified unknown as absent: %+v", review)
	}
}
