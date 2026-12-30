package prsync

import (
	"context"
	"errors"
	"fmt"
	"time"

	"entgo.io/ent/dialect/sql"
	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/prsyncjob"
	"github.com/ai-efficiency/backend/ent/repoconfig"
	"github.com/ai-efficiency/backend/ent/scmprovider"
	"github.com/ai-efficiency/backend/internal/scm"
)

const staleSyncJobThreshold = time.Hour

const staleSyncJobMessage = "PR sync job was abandoned after no progress was recorded for more than 1h."

var ErrSyncJobChanged = errors.New("PR sync job no longer matches the reviewed state")

// IsStaleSyncJob is shared by readback and admission. A stale job may still
// be working, so only explicit confirmation can replace it.
func IsStaleSyncJob(job *ent.PRSyncJob, now time.Time) bool {
	if job == nil || job.CompletedAt != nil || job.UpdatedAt.IsZero() {
		return false
	}
	if job.Status != prsyncjob.StatusQueued && job.Status != prsyncjob.StatusRunning {
		return false
	}
	return now.Sub(job.UpdatedAt.UTC()) > staleSyncJobThreshold
}

func repoSyncJobs(client *ent.Client, repoID int) *ent.PRSyncJobQuery {
	return client.PRSyncJob.Query().
		Where(prsyncjob.RepoConfigIDEQ(repoID)).
		Order(ent.Desc(prsyncjob.FieldCreatedAt), ent.Desc(prsyncjob.FieldID))
}

type restartExpectation struct {
	jobID     int
	updatedAt time.Time
}

func (s *Service) StartSyncJob(ctx context.Context, provider scm.SCMProvider, rc *ent.RepoConfig) (*ent.PRSyncJob, bool, error) {
	return s.startSyncJob(ctx, provider, rc, nil)
}

func (s *Service) RestartSyncJob(ctx context.Context, provider scm.SCMProvider, rc *ent.RepoConfig, jobID int, expectedUpdatedAt time.Time) (*ent.PRSyncJob, error) {
	if jobID <= 0 || expectedUpdatedAt.IsZero() {
		return nil, ErrSyncJobChanged
	}
	job, _, err := s.startSyncJob(ctx, provider, rc, &restartExpectation{jobID, expectedUpdatedAt})
	return job, err
}

func (s *Service) startSyncJob(ctx context.Context, provider scm.SCMProvider, rc *ent.RepoConfig, expected *restartExpectation) (*ent.PRSyncJob, bool, error) {
	if s == nil || s.entClient == nil {
		return nil, false, fmt.Errorf("start PR sync job: ent client is required")
	}
	if provider == nil {
		return nil, false, fmt.Errorf("start PR sync job: scm provider is required")
	}
	if rc == nil || rc.ID <= 0 {
		return nil, false, fmt.Errorf("start PR sync job: repo config is required")
	}

	tx, err := s.entClient.Tx(ctx)
	if err != nil {
		return nil, false, fmt.Errorf("begin PR sync admission: %w", err)
	}
	defer tx.Rollback()
	// Serialize ordinary starts and confirmed replacements per repository.
	// No provider I/O runs under this lock.
	if err := lockSyncRepository(ctx, tx, rc); err != nil {
		return nil, false, err
	}

	active, err := repoSyncJobs(tx.Client(), rc.ID).
		Where(prsyncjob.StatusIn(prsyncjob.StatusQueued, prsyncjob.StatusRunning)).
		Limit(2).All(ctx)
	if err != nil {
		return nil, false, fmt.Errorf("query running PR sync job: %w", err)
	}
	if expected != nil {
		if len(active) != 1 || active[0].ID != expected.jobID || !active[0].UpdatedAt.Equal(expected.updatedAt) {
			return nil, false, ErrSyncJobChanged
		}
		if err := abandonReviewedJob(ctx, tx, active[0]); err != nil {
			return nil, false, err
		}
	} else if len(active) > 0 {
		return active[0].Unwrap(), true, nil
	}

	job, err := tx.PRSyncJob.Create().
		SetRepoConfigID(rc.ID).
		SetStatus(prsyncjob.StatusQueued).
		SetPhase(prsyncjob.PhaseQueued).
		SetPageSize(100).
		Save(ctx)
	if err != nil {
		return nil, false, fmt.Errorf("create PR sync job: %w", err)
	}
	if err := tx.Commit(); err != nil {
		return nil, false, fmt.Errorf("commit PR sync admission: %w", err)
	}
	return job.Unwrap(), false, nil
}

func lockSyncRepository(ctx context.Context, tx *ent.Tx, rc *ent.RepoConfig) error {
	repo := tx.RepoConfig.Query().Where(repoconfig.IDEQ(rc.ID), func(q *sql.Selector) { q.ForUpdate() })
	if binding := rc.Edges.ScmProvider; binding != nil {
		repo.Where(repoconfig.FullNameEQ(rc.FullName), repoconfig.HasScmProviderWith(scmprovider.IDEQ(binding.ID)))
	}
	if _, err := repo.OnlyID(ctx); err != nil {
		if ent.IsNotFound(err) {
			return ErrSyncJobChanged
		}
		return fmt.Errorf("lock PR sync repository: %w", err)
	}
	return nil
}

func abandonReviewedJob(ctx context.Context, tx *ent.Tx, job *ent.PRSyncJob) error {
	latestID, err := repoSyncJobs(tx.Client(), job.RepoConfigID).FirstID(ctx)
	if err != nil && !ent.IsNotFound(err) {
		return fmt.Errorf("check latest PR sync job: %w", err)
	}
	now := time.Now().UTC()
	if latestID != job.ID || !IsStaleSyncJob(job, now) {
		return ErrSyncJobChanged
	}
	// Progress and completion do not acquire the repository lock. Match the
	// exact reviewed row again in the write, including its original precision.
	n, err := tx.PRSyncJob.Update().
		Where(
			prsyncjob.IDEQ(job.ID),
			prsyncjob.RepoConfigIDEQ(job.RepoConfigID),
			prsyncjob.StatusEQ(job.Status),
			prsyncjob.CompletedAtIsNil(),
			prsyncjob.UpdatedAtEQ(job.UpdatedAt),
		).
		SetStatus(prsyncjob.StatusAbandoned).
		SetPhase(prsyncjob.PhaseFailed).
		SetLastError(staleSyncJobMessage).
		SetCompletedAt(now).
		Save(ctx)
	if err != nil {
		return fmt.Errorf("abandon stale PR sync job: %w", err)
	}
	if n != 1 {
		return ErrSyncJobChanged
	}
	return nil
}
