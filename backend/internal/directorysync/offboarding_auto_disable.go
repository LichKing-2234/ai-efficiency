package directorysync

import (
	"context"
	"fmt"
	"time"

	entsql "entgo.io/ent/dialect/sql"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/directorymember"
	"github.com/ai-efficiency/backend/ent/directoryoffboardingaction"
	"github.com/ai-efficiency/backend/ent/directorysource"
	"github.com/ai-efficiency/backend/ent/predicate"
	entuser "github.com/ai-efficiency/backend/ent/user"
)

// autoDisableAbsenceThreshold is how long a relay-bound user must be missing
// from the full-company directory before the sweep disables the account.
const autoDisableAbsenceThreshold = 24 * time.Hour

// updateAbsenceClockTx maintains directory_absent_since inside the facts
// transaction. Users present in this snapshot restart their absence clock, while
// relay-bound users missing from it start the clock at this sync time. An
// existing absence start is never refreshed, so the clock keeps measuring the
// first observed absence.
func (s *Service) updateAbsenceClockTx(ctx context.Context, tx *ent.Tx, sourceID int, syncAt time.Time) error {
	if _, err := tx.User.Update().
		Where(entuser.DirectoryAbsentSinceNotNil(), directoryMemberPresentForSource(sourceID)).
		ClearDirectoryAbsentSince().
		Save(ctx); err != nil {
		return err
	}
	if _, err := tx.User.Update().
		Where(
			entuser.RelayUserIDNotNil(),
			entuser.DirectoryAbsentSinceIsNil(),
			directoryMemberAbsentForSource(sourceID),
		).
		SetDirectoryAbsentSince(syncAt).
		Save(ctx); err != nil {
		return err
	}
	return nil
}

// runAutoDisableSweep disables relay-bound users whose directory absence has
// outlived autoDisableAbsenceThreshold. It runs after a successful full-company
// apply and is a no-op unless the feature is enabled. Each disable reuses the
// manual flow, recorded with trigger=automatic and no operating user; a failed
// candidate is recorded by that flow and does not stop the remaining ones.
func (s *Service) runAutoDisableSweep(ctx context.Context, source *ent.DirectorySource, syncAt time.Time) error {
	if s == nil || s.client == nil || !s.autoDisableEnabled || source == nil {
		return nil
	}
	if source.Scope != directorysource.ScopeFullCompany {
		return nil
	}
	users, err := s.client.User.Query().
		Where(
			entuser.RelayUserIDNotNil(),
			entuser.DirectoryAbsentSinceNotNil(),
			entuser.DirectoryAbsentSinceLT(syncAt.Add(-autoDisableAbsenceThreshold)),
			// Organization accounts are never offboarding candidates even when
			// they carry a Relay binding.
			entuser.LoginPolicyNEQ(entuser.LoginPolicySSOOnly),
			notOffboardingWhitelistedForUsers(),
			notOrganizationAccountIdentityForUsers(),
			directoryMemberAbsentForSource(source.ID),
			// Never re-disable a user whose disable is still running or already
			// succeeded; a failed/partial_failed action stays retryable.
			offboardingNoOpenDisableActionForUsers(source.ID),
		).
		Order(ent.Asc(entuser.FieldID)).
		All(ctx)
	if err != nil {
		return fmt.Errorf("list automatic offboarding candidates: %w", err)
	}
	for _, u := range users {
		_, _ = s.DisableRelayUserForCandidate(ctx, DisableCandidateRequest{
			SourceID:          source.ID,
			UserID:            u.ID,
			ConfirmEmail:      u.Email,
			Reason:            offboardingReasonMissingFromDirectory,
			PerformedByUserID: 0,
			Trigger:           directoryoffboardingaction.TriggerAutomatic,
		})
	}
	return nil
}

func directoryMemberPresentForSource(sourceID int) predicate.User {
	return func(users *entsql.Selector) {
		members := entsql.Table(directorymember.Table)
		users.Where(entsql.Exists(
			entsql.SelectExpr(entsql.Expr("1")).
				From(members).
				Where(entsql.And(
					entsql.EQ(members.C(directorymember.FieldSourceID), sourceID),
					directoryMemberEmailMatchesUser(members, users),
				)),
		))
	}
}

func directoryMemberAbsentForSource(sourceID int) predicate.User {
	return func(users *entsql.Selector) {
		members := entsql.Table(directorymember.Table)
		users.Where(entsql.NotExists(
			entsql.SelectExpr(entsql.Expr("1")).
				From(members).
				Where(entsql.And(
					entsql.EQ(members.C(directorymember.FieldSourceID), sourceID),
					directoryMemberEmailMatchesUser(members, users),
				)),
		))
	}
}

func directoryMemberEmailMatchesUser(members *entsql.SelectTable, users *entsql.Selector) *entsql.Predicate {
	return entsql.P(func(builder *entsql.Builder) {
		builder.Ident(members.C(directorymember.FieldEmailNormalized)).
			WriteOp(entsql.OpEQ).
			WriteString("LOWER(BTRIM(").
			Ident(users.C(entuser.FieldEmail)).
			WriteString("))")
	})
}

// offboardingNoOpenDisableActionForUsers excludes users whose disable action is
// running or already succeeded for this source, so a repeated sweep is
// idempotent and never disables the upstream account twice.
func offboardingNoOpenDisableActionForUsers(sourceID int) predicate.User {
	return func(users *entsql.Selector) {
		actions := entsql.Table(directoryoffboardingaction.Table)
		exists := entsql.SelectExpr(entsql.Expr("1")).
			From(actions).
			Where(entsql.And(
				entsql.EQ(actions.C(directoryoffboardingaction.FieldSourceID), sourceID),
				entsql.ColumnsEQ(actions.C(directoryoffboardingaction.FieldUserID), users.C(entuser.FieldID)),
				entsql.EQ(actions.C(directoryoffboardingaction.FieldAction), string(directoryoffboardingaction.ActionDisableRelayUser)),
				entsql.In(
					actions.C(directoryoffboardingaction.FieldStatus),
					string(directoryoffboardingaction.StatusRunning),
					string(directoryoffboardingaction.StatusSucceeded),
				),
			))
		users.Where(entsql.NotExists(exists))
	}
}
