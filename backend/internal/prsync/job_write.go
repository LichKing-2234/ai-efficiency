package prsync

import (
	"context"
	"errors"
	"fmt"

	"entgo.io/ent/dialect/sql"
	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/prsyncjob"
	"github.com/ai-efficiency/backend/internal/scm"
)

var errSyncJobInactive = errors.New("PR sync job is no longer active for this repository")

func syncJobWriteLost(err error) bool {
	return errors.Is(err, errSyncJobInactive) || errors.Is(err, ErrSyncJobChanged)
}

type syncWriteGuard func(context.Context, *ent.Tx) error

func activeSyncJob(query *ent.PRSyncJobQuery, repoID, jobID int) *ent.PRSyncJobQuery {
	return query.Where(
		prsyncjob.IDEQ(jobID),
		prsyncjob.RepoConfigIDEQ(repoID),
		prsyncjob.StatusIn(prsyncjob.StatusQueued, prsyncjob.StatusRunning),
		prsyncjob.CompletedAtIsNil(),
	)
}

func syncJobWriteGuard(rc *ent.RepoConfig, jobID int) syncWriteGuard {
	return func(ctx context.Context, tx *ent.Tx) error {
		// Admission takes the repository lock first. Lock the job row second
		// so terminal writes also serialize with this business commit.
		if err := lockSyncRepository(ctx, tx, rc); err != nil {
			return err
		}
		query := activeSyncJob(tx.PRSyncJob.Query(), rc.ID, jobID)
		if _, err := query.Where(func(q *sql.Selector) { q.ForUpdate() }).OnlyID(ctx); err != nil {
			if ent.IsNotFound(err) {
				return errSyncJobInactive
			}
			return fmt.Errorf("lock active PR sync job: %w", err)
		}
		return nil
	}
}

// withSyncJobWrite is for database-only work. Provider calls must finish
// before acquiring these locks.
func (s *Service) withSyncJobWrite(ctx context.Context, guard syncWriteGuard, write func(*ent.Tx) error) error {
	tx, err := s.entClient.Tx(ctx)
	if err != nil {
		return fmt.Errorf("begin PR sync write: %w", err)
	}
	defer tx.Rollback()
	if err := guard(ctx, tx); err != nil {
		return err
	}
	if err := write(tx); err != nil {
		return err
	}
	if err := tx.Commit(); err != nil {
		return fmt.Errorf("commit PR sync write: %w", err)
	}
	return nil
}

func (s *Service) upsertSyncPR(ctx context.Context, guard syncWriteGuard, repoID int, pr *scm.PR) (int, UpsertState, error) {
	if guard == nil {
		return s.upsertPR(ctx, repoID, pr)
	}
	var id int
	var state UpsertState
	err := s.withSyncJobWrite(ctx, guard, func(tx *ent.Tx) error {
		var err error
		id, state, err = upsertPR(ctx, tx.Client(), repoID, pr)
		return err
	})
	return id, state, err
}

func (s *Service) labelSyncPR(ctx context.Context, guard syncWriteGuard, prID int) error {
	if guard == nil {
		_, err := s.labeler.LabelPR(ctx, prID)
		return err
	}
	return s.withSyncJobWrite(ctx, guard, func(tx *ent.Tx) error {
		_, err := s.labeler.LabelPRInTx(ctx, tx, prID)
		return err
	})
}
