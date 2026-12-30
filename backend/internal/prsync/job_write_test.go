package prsync

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"sync/atomic"
	"testing"
	"time"

	"entgo.io/ent/dialect/sql"
	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/prrecord"
	"github.com/ai-efficiency/backend/ent/prsyncjob"
	"github.com/ai-efficiency/backend/ent/repoconfig"
	"github.com/ai-efficiency/backend/internal/efficiency"
	"github.com/ai-efficiency/backend/internal/prusage"
	"github.com/ai-efficiency/backend/internal/scm"
	"github.com/ai-efficiency/backend/internal/testdb"
	"github.com/lib/pq"
	"go.uber.org/zap"
)

type writeTestProvider struct {
	mockSCMProvider
	readCommits func(context.Context) ([]string, error)
}

func (p *writeTestProvider) ListPRCommits(ctx context.Context, _ string, _ int) ([]string, error) {
	return p.readCommits(ctx)
}

type oldWorkerKey struct{}

func TestReplacedPRSyncWorkerCannotWrite(t *testing.T) {
	for _, stage := range []string{"PR list", "label", "usage commits"} {
		t.Run(stage, func(t *testing.T) {
			db := testdb.Open(t)
			ctx, cancel := context.WithTimeout(t.Context(), 20*time.Second)
			defer cancel()
			inputRepo := createTestRepo(t, ctx, db, "late-worker")
			repo := db.RepoConfig.Query().Where(repoconfig.IDEQ(inputRepo.ID)).WithScmProvider().OnlyX(ctx)
			logger := zap.NewNop()
			svc := NewService(db, efficiency.NewLabeler(db, nil, logger), logger, prusage.NewService(db))

			entered, release := make(chan struct{}), make(chan struct{})
			wait := func(ctx context.Context) error {
				close(entered)
				select {
				case <-release:
					return nil
				case <-ctx.Done():
					return ctx.Err()
				}
			}
			var oldLists, newLists, oldLabelWrites atomic.Int32
			old := &writeTestProvider{}
			old.listPRsFunc = func(ctx context.Context, _ string, _ scm.PRListOpts) ([]*scm.PR, error) {
				oldLists.Add(1)
				if stage == "PR list" {
					if err := wait(ctx); err != nil {
						return nil, err
					}
				}
				return writeTestPR("Earlier snapshot"), nil
			}
			old.readCommits = func(ctx context.Context) ([]string, error) {
				if stage == "usage commits" {
					if err := wait(ctx); err != nil {
						return nil, err
					}
				}
				return []string{"early-commit"}, nil
			}
			next := &writeTestProvider{}
			next.listPRsFunc = func(context.Context, string, scm.PRListOpts) ([]*scm.PR, error) {
				newLists.Add(1)
				return writeTestPR("Later snapshot"), nil
			}
			next.readCommits = func(context.Context) ([]string, error) { return []string{"late-commit"}, nil }
			if stage == "label" {
				db.PRSyncJob.Use(func(mutator ent.Mutator) ent.Mutator {
					return ent.MutateFunc(func(ctx context.Context, m ent.Mutation) (ent.Value, error) {
						phase, _ := m.(*ent.PRSyncJobMutation).Phase()
						if ctx.Value(oldWorkerKey{}) != nil && phase == prsyncjob.PhaseUpsertingPrs {
							if err := wait(ctx); err != nil {
								return nil, err
							}
						}
						return mutator.Mutate(ctx, m)
					})
				})
			}
			db.PrRecord.Use(func(mutator ent.Mutator) ent.Mutator {
				return ent.MutateFunc(func(ctx context.Context, m ent.Mutation) (ent.Value, error) {
					if _, set := m.(*ent.PrRecordMutation).AiLabel(); set && ctx.Value(oldWorkerKey{}) != nil {
						oldLabelWrites.Add(1)
					}
					return mutator.Mutate(ctx, m)
				})
			})

			original, reused, err := svc.StartSyncJob(ctx, old, repo)
			if err != nil || reused || original == nil {
				t.Fatalf("start original: reused=%v err=%v", reused, err)
			}
			workerErr, workerDone := make(chan error, 1), make(chan struct{})
			go func() {
				defer close(workerDone)
				_, err := svc.RunSyncJob(context.WithValue(ctx, oldWorkerKey{}, true), original.ID, old, repo)
				workerErr <- err
			}()
			defer func() {
				cancel()
				select {
				case <-workerDone:
				case <-time.After(2 * time.Second):
					t.Error("old worker did not exit")
				}
			}()
			select {
			case <-entered:
			case <-ctx.Done():
				t.Fatal("old worker did not reach the gate")
			}
			reviewed := db.PRSyncJob.UpdateOneID(original.ID).
				SetStatus(prsyncjob.StatusRunning).
				SetUpdatedAt(time.Now().UTC().Add(-2 * time.Hour).Truncate(time.Microsecond)).
				SaveX(ctx)
			latest, err := svc.GetLatestSyncJobForRepo(ctx, repo.ID)
			if err != nil || latest == nil || latest.ID != reviewed.ID || !latest.UpdatedAt.Equal(reviewed.UpdatedAt) || !IsStaleSyncJob(latest, time.Now()) {
				t.Fatalf("stale readback = %v, %v", latest, err)
			}
			replacement, err := svc.RestartSyncJob(ctx, next, repo, reviewed.ID, reviewed.UpdatedAt)
			if err != nil || replacement == nil || replacement.ID == reviewed.ID {
				t.Fatalf("restart = %v, %v", replacement, err)
			}
			if _, err := svc.RunSyncJob(ctx, replacement.ID, next, repo); err != nil {
				t.Fatalf("replacement did not finish: %v", err)
			}
			readPR := func() *ent.PrRecord {
				return db.PrRecord.Query().
					Where(prrecord.ScmPrIDEQ(41), prrecord.HasRepoConfigWith(repoconfig.IDEQ(repo.ID))).
					OnlyX(ctx)
			}
			jobSnapshot := func(id int) string {
				t.Helper()
				b, err := json.Marshal(db.PRSyncJob.GetX(ctx, id))
				if err != nil {
					t.Fatal(err)
				}
				return string(b)
			}
			before := readPR()
			assertReplacementPR(t, ctx, before)
			if db.PRSyncJob.GetX(ctx, original.ID).Status != prsyncjob.StatusAbandoned ||
				db.PRSyncJob.GetX(ctx, replacement.ID).Status != prsyncjob.StatusCompleted {
				t.Fatal("expected abandoned original and completed replacement")
			}
			beforeOld, beforeNew := jobSnapshot(original.ID), jobSnapshot(replacement.ID)
			labelWrites := oldLabelWrites.Load()

			close(release)
			select {
			case err := <-workerErr:
				if err == nil {
					t.Error("retired worker reported success")
				}
			case <-ctx.Done():
				t.Fatal("old worker did not return")
			}
			after := readPR()
			assertReplacementPR(t, ctx, after)
			if after.ID != before.ID || !after.UpdatedAt.Equal(before.UpdatedAt) ||
				oldLabelWrites.Load() != labelWrites || jobSnapshot(original.ID) != beforeOld ||
				jobSnapshot(replacement.ID) != beforeNew || db.PRSyncJob.Query().CountX(ctx) != 2 ||
				oldLists.Load() != 1 || newLists.Load() != 1 {
				t.Fatal("late completion changed a record, job, or read count")
			}
		})
	}
}

func writeTestPR(title string) []*scm.PR {
	return []*scm.PR{{
		ID: 41, Title: title, Author: "alice", State: "open",
		URL: "https://scm.example.com/demo/alpha/pull/41", SourceBranch: "topic", TargetBranch: "main",
		CreatedAt: time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC),
	}}
}

func assertReplacementPR(t *testing.T, ctx context.Context, pr *ent.PrRecord) {
	t.Helper()
	commits := pr.QueryPrCommitUsageSnapshots().AllX(ctx)
	if pr.Title != "Later snapshot" || pr.AiLabel != prrecord.AiLabelNoAiDetected ||
		pr.UsageCommitCount != 1 || len(commits) != 1 || commits[0].CommitSha != "late-commit" {
		t.Fatalf("replacement PR = %v, commits = %v", pr, commits)
	}
}

func TestRunPRSyncJobRequiresMatchingRepository(t *testing.T) {
	db := testdb.Open(t)
	ctx := t.Context()
	repo := createTestRepo(t, ctx, db, "authorized-sync")
	other := db.RepoConfig.Create().SetName("other").SetFullName("demo/other").
		SetRepoKey("scm.example.com/demo/other").SetCloneURL("https://scm.example.com/demo/other.git").SaveX(ctx)
	svc := NewService(db, nil, zap.NewNop())
	var reads int
	provider := &mockSCMProvider{listPRsFunc: func(context.Context, string, scm.PRListOpts) ([]*scm.PR, error) {
		reads++
		return nil, fmt.Errorf("unexpected provider read")
	}}
	job, reused, err := svc.StartSyncJob(ctx, provider, repo)
	if err != nil || reused || job == nil {
		t.Fatalf("start = %v, %v, %v", job, reused, err)
	}
	if _, err := svc.RunSyncJob(ctx, job.ID, provider, other); err == nil {
		t.Fatal("wrong repository accepted")
	}
	stored := db.PRSyncJob.GetX(ctx, job.ID)
	if reads != 0 || stored.Status != prsyncjob.StatusQueued || stored.CompletedAt != nil || stored.LastError != nil {
		t.Fatalf("wrong repository changed %v or made %d reads", stored, reads)
	}
}

func TestPRSyncBusinessCommitHoldsRepositoryAndJobLocks(t *testing.T) {
	db := testdb.Open(t)
	ctx, cancel := context.WithTimeout(t.Context(), 20*time.Second)
	defer cancel()
	repo := createTestRepo(t, ctx, db, "job-locks")
	other := db.RepoConfig.Create().SetName("independent").SetFullName("demo/independent").
		SetRepoKey("scm.example.com/demo/independent").SetCloneURL("https://scm.example.com/demo/independent.git").SaveX(ctx)
	svc := NewService(db, nil, zap.NewNop())
	provider := &mockSCMProvider{listPRsFunc: func(context.Context, string, scm.PRListOpts) ([]*scm.PR, error) {
		return writeTestPR("Later snapshot"), nil
	}}
	job, reused, err := svc.StartSyncJob(ctx, provider, repo)
	if err != nil || reused || job == nil {
		t.Fatalf("start = %v, %v, %v", job, reused, err)
	}
	probeLock := func(selectID func(*ent.Tx) (int, error)) error {
		tx, err := db.Tx(ctx)
		if err != nil {
			return err
		}
		defer tx.Rollback()
		_, err = selectID(tx)
		var pgErr *pq.Error
		if !errors.As(err, &pgErr) || pgErr.Code != "55P03" {
			return fmt.Errorf("competing transaction did not see the row lock: %v", err)
		}
		return nil
	}
	lockWithoutWaiting := func(q *sql.Selector) { q.ForUpdate(sql.WithLockAction(sql.NoWait)) }
	var probes int
	db.PrRecord.Use(func(next ent.Mutator) ent.Mutator {
		return ent.MutateFunc(func(ctx context.Context, m ent.Mutation) (ent.Value, error) {
			if err := probeLock(func(tx *ent.Tx) (int, error) {
				return tx.RepoConfig.Query().Where(repoconfig.IDEQ(repo.ID), lockWithoutWaiting).OnlyID(ctx)
			}); err != nil {
				return nil, fmt.Errorf("repository: %w", err)
			}
			if err := probeLock(func(tx *ent.Tx) (int, error) {
				return tx.PRSyncJob.Query().Where(prsyncjob.IDEQ(job.ID), lockWithoutWaiting).OnlyID(ctx)
			}); err != nil {
				return nil, fmt.Errorf("job: %w", err)
			}
			otherTx, err := db.Tx(ctx)
			if err != nil {
				return nil, err
			}
			defer otherTx.Rollback()
			if _, err := otherTx.RepoConfig.Query().Where(repoconfig.IDEQ(other.ID), lockWithoutWaiting).OnlyID(ctx); err != nil {
				return nil, fmt.Errorf("independent repository blocked: %w", err)
			}
			probes++
			return next.Mutate(ctx, m)
		})
	})
	result, err := svc.RunSyncJob(ctx, job.ID, provider, repo)
	if err != nil || result == nil || result.Created != 1 || probes != 1 ||
		db.PRSyncJob.GetX(ctx, job.ID).Status != prsyncjob.StatusCompleted {
		t.Fatalf("guarded commit = %v, %v, lock probes=%d", result, err, probes)
	}
}

func TestPRSyncBusinessWriteRollsBackOnMutationError(t *testing.T) {
	db := testdb.Open(t)
	ctx := t.Context()
	repo := createTestRepo(t, ctx, db, "job-rollback")
	svc := NewService(db, nil, zap.NewNop())
	provider := &mockSCMProvider{listPRsFunc: func(context.Context, string, scm.PRListOpts) ([]*scm.PR, error) {
		return writeTestPR("Should not persist"), nil
	}}
	job, reused, err := svc.StartSyncJob(ctx, provider, repo)
	if err != nil || reused || job == nil {
		t.Fatalf("start = %v, %v, %v", job, reused, err)
	}
	var writes int
	db.PrRecord.Use(func(next ent.Mutator) ent.Mutator {
		return ent.MutateFunc(func(ctx context.Context, m ent.Mutation) (ent.Value, error) {
			if _, err := next.Mutate(ctx, m); err != nil {
				return nil, err
			}
			writes++
			return nil, errors.New("synthetic error after business SQL")
		})
	})
	result, err := svc.RunSyncJob(ctx, job.ID, provider, repo)
	row := db.PRSyncJob.GetX(ctx, job.ID)
	if err != nil || result == nil || result.Created != 0 || writes != 1 ||
		db.PrRecord.Query().CountX(ctx) != 0 || row.Status != prsyncjob.StatusCompleted || row.UpsertFailedPrs != 1 {
		t.Fatalf("rolled-back commit = %v, %v, writes=%d, job=%v", result, err, writes, row)
	}
}
