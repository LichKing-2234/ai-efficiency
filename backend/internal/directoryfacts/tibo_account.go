package directoryfacts

import (
	"context"
	"database/sql"
	"errors"
	"time"

	entsql "entgo.io/ent/dialect/sql"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/directorymember"
	"github.com/ai-efficiency/backend/ent/directoryoffboardingaction"
	"github.com/ai-efficiency/backend/ent/directorysource"
	"github.com/ai-efficiency/backend/ent/directorysyncrun"
	"github.com/ai-efficiency/backend/ent/user"
	"github.com/ai-efficiency/backend/internal/adminuseraccess"
)

var (
	ErrTiboMissing             = errors.New("Tibo account missing")
	ErrTiboInactive            = errors.New("Tibo account inactive")
	ErrTiboConflict            = errors.New("Tibo account conflict")
	errTiboSnapshotUnavailable = errors.New("Tibo directory snapshot unavailable")
)

const tiboAccountTimeout = 350 * time.Millisecond

type TiboAccount struct {
	Snapshot Snapshot
	UserID   int
}

// ResolveTiboAccount reconciles an already-authorized directory email with
// the current company snapshot and the exact AE account in one read-only view.
func (s *Store) ResolveTiboAccount(ctx context.Context, sourceID int, maxAge time.Duration, email string) (TiboAccount, error) {
	if s == nil || s.client == nil {
		return TiboAccount{}, errTiboSnapshotUnavailable
	}
	ctx, cancel := context.WithTimeout(ctx, tiboAccountTimeout)
	defer cancel()
	tx, err := s.client.BeginTx(ctx, &sql.TxOptions{Isolation: sql.LevelRepeatableRead, ReadOnly: true})
	if err != nil {
		return TiboAccount{}, err
	}
	defer tx.Rollback()

	_, err = tx.Client().DirectorySource.Query().Where(directorysource.IDEQ(sourceID)).
		Aggregate(func(*entsql.Selector) string {
			return "pg_catalog.set_config('statement_timeout', '250ms', true)"
		}).String(ctx)
	if err != nil {
		return TiboAccount{}, errTiboSnapshotUnavailable
	}

	account, err := New(tx.Client()).resolveTiboAccount(ctx, sourceID, maxAge, email)
	if err != nil {
		return TiboAccount{}, err
	}
	if err := tx.Commit(); err != nil {
		return TiboAccount{}, err
	}
	return account, nil
}

func (s *Store) resolveTiboAccount(ctx context.Context, sourceID int, maxAge time.Duration, email string) (TiboAccount, error) {
	view, ok, err := s.Current(ctx)
	if err != nil {
		return TiboAccount{}, err
	}
	if !ok {
		return TiboAccount{}, errTiboSnapshotUnavailable
	}
	snapshot := view.Snapshot()
	if snapshot.SourceID != sourceID {
		return TiboAccount{}, ErrTiboConflict
	}
	enabled, err := s.client.DirectorySource.Query().
		Where(directorysource.IDEQ(sourceID), directorysource.EnabledEQ(true)).Exist(ctx)
	if err != nil || !enabled {
		return TiboAccount{}, errTiboSnapshotUnavailable
	}

	conflictingSource, err := s.client.DirectorySource.Query().Where(
		directorysource.IDNEQ(sourceID), directorysource.EnabledEQ(true), directorysource.DeletedEQ(false),
		directorysource.ScopeEQ(directorysource.ScopeFullCompany), directorysource.LastSuccessfulRunIDEQ(snapshot.RunID),
	).Exist(ctx)
	if err != nil {
		return TiboAccount{}, err
	}
	if conflictingSource {
		return TiboAccount{}, ErrTiboConflict
	}
	run, err := s.client.DirectorySyncRun.Query().
		Where(directorysyncrun.SourceIDEQ(sourceID), directorysyncrun.ModeEQ(directorysyncrun.ModeApply)).
		Order(ent.Desc(directorysyncrun.FieldID)).
		Select(directorysyncrun.FieldStatus, directorysyncrun.FieldCompletedAt,
			directorysyncrun.FieldInvalidMemberCount, directorysyncrun.FieldWarningCount).First(ctx)
	now := time.Now()
	if err != nil || run.ID != snapshot.RunID || run.Status != directorysyncrun.StatusCompleted ||
		run.InvalidMemberCount != 0 || run.WarningCount != 0 || run.CompletedAt == nil ||
		run.CompletedAt.After(now) || now.Sub(*run.CompletedAt) > maxAge {
		return TiboAccount{}, errTiboSnapshotUnavailable
	}

	member, err := s.client.DirectoryMember.Query().
		Where(directorymember.SourceIDEQ(sourceID), directorymember.LastSeenRunIDEQ(snapshot.RunID),
			directorymember.EmailNormalizedEQ(NormalizeEmail(email))).
		Select(directorymember.FieldStatus, directorymember.FieldMatchedUserID).Only(ctx)
	if ent.IsNotFound(err) {
		return TiboAccount{}, ErrTiboMissing
	}
	if ent.IsNotSingular(err) {
		return TiboAccount{}, ErrTiboConflict
	}
	if err != nil {
		return TiboAccount{}, err
	}
	if member.Status != "active" {
		return TiboAccount{}, ErrTiboInactive
	}

	// Match the local directory's normalization to detect competing
	// subjects without treating a normalized spelling as proof of identity.
	accounts, err := s.client.User.Query().Where(func(users *entsql.Selector) {
		users.Where(entsql.P(func(b *entsql.Builder) {
			b.WriteString(tiboEmailKeySQL(users.C(user.FieldEmail))).WriteOp(entsql.OpEQ).Arg(NormalizeEmail(email))
		}))
	}).Select(user.FieldEmail, user.FieldLoginPolicy).Limit(2).All(ctx)
	if err != nil {
		return TiboAccount{}, err
	}
	if len(accounts) == 0 && member.MatchedUserID == nil {
		return TiboAccount{}, ErrTiboMissing
	}
	if len(accounts) != 1 || accounts[0].Email != email ||
		member.MatchedUserID == nil || *member.MatchedUserID != accounts[0].ID {
		return TiboAccount{}, ErrTiboConflict
	}
	account := accounts[0]

	person, err := s.client.User.Query().Where(user.IDEQ(account.ID), notOrganizationAccountIdentity()).Exist(ctx)
	if err != nil {
		return TiboAccount{}, err
	}
	disabled, err := adminuseraccess.ApplyFilter(s.client.User.Query().Where(user.IDEQ(account.ID)), adminuseraccess.StatusDisabled)
	if err != nil {
		return TiboAccount{}, err
	}
	inactive, err := disabled.Exist(ctx)
	if err != nil {
		return TiboAccount{}, err
	}
	if !person || inactive || account.LoginPolicy == user.LoginPolicySSOOnly {
		return TiboAccount{}, ErrTiboInactive
	}
	pending, err := s.client.DirectoryOffboardingAction.Query().Where(
		directoryoffboardingaction.UserIDEQ(account.ID),
		directoryoffboardingaction.ActionEQ(directoryoffboardingaction.ActionDisableRelayUser),
		directoryoffboardingaction.StatusIn(directoryoffboardingaction.StatusRunning, directoryoffboardingaction.StatusPartialFailed),
	).Exist(ctx)
	if err != nil || pending {
		return TiboAccount{}, errTiboSnapshotUnavailable
	}
	return TiboAccount{Snapshot: snapshot, UserID: account.ID}, nil
}
