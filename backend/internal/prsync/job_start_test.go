package prsync

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/prsyncjob"
	"github.com/ai-efficiency/backend/internal/testdb"
	"go.uber.org/zap"
)

func TestStaleSyncJobUsesOnlyUnfinishedActiveJobsAndStrictUpdateAge(t *testing.T) {
	now := time.Date(2026, 1, 2, 3, 4, 5, 123456000, time.UTC)
	old := now.Add(-2 * time.Hour)
	for _, status := range []prsyncjob.Status{
		prsyncjob.StatusQueued, prsyncjob.StatusRunning, prsyncjob.StatusCompleted,
		prsyncjob.StatusFailed, prsyncjob.StatusCancelled, prsyncjob.StatusAbandoned,
	} {
		job := &ent.PRSyncJob{Status: status, CreatedAt: old, StartedAt: &old}
		for _, age := range []time.Duration{time.Hour - 1, time.Hour, time.Hour + 1} {
			job.UpdatedAt = now.Add(-age)
			want := age > time.Hour && (status == prsyncjob.StatusQueued || status == prsyncjob.StatusRunning)
			if IsStaleSyncJob(job, now) != want {
				t.Fatalf("status=%s age=%v want stale=%v", status, age, want)
			}
		}
		job.CompletedAt = &now
		if IsStaleSyncJob(job, now) {
			t.Fatalf("finished %s job eligible", status)
		}
	}
	if IsStaleSyncJob(nil, now) || IsStaleSyncJob(&ent.PRSyncJob{Status: prsyncjob.StatusRunning}, now) {
		t.Fatal("missing job or missing updated_at was eligible")
	}
}

func TestRestartSyncJobRequiresSingleLatestMatchingJob(t *testing.T) {
	db := testdb.Open(t)
	ctx := t.Context()
	svc := NewService(db, nil, zap.NewNop())
	provider := &mockSCMProvider{}
	repo := createTestRepo(t, ctx, db, "reviewed")
	other := db.RepoConfig.Create().SetName("other").SetFullName("demo/other").
		SetRepoKey("scm.example.com/demo/other").SetCloneURL("https://scm.example.com/demo/other.git").SaveX(ctx)
	old := time.Now().UTC().Add(-2 * time.Hour).Truncate(time.Second).Add(123456 * time.Microsecond)
	job := db.PRSyncJob.Create().SetRepoConfigID(repo.ID).SetCreatedAt(old).SetUpdatedAt(old).SaveX(ctx)
	conflict := func(repo *ent.RepoConfig, id int, updated time.Time) {
		t.Helper()
		got, err := svc.RestartSyncJob(ctx, provider, repo, id, updated)
		if got != nil || !errors.Is(err, ErrSyncJobChanged) {
			t.Fatalf("restart repo=%d id=%d time=%v returned %v, %v", repo.ID, id, updated, got, err)
		}
	}
	conflict(other, job.ID, old)
	conflict(repo, job.ID+1, old)
	conflict(repo, job.ID, old.Truncate(time.Millisecond))
	conflict(repo, job.ID, old.Add(time.Nanosecond))
	conflict(repo, job.ID, time.Time{})
	if db.PRSyncJob.Query().CountX(ctx) != 1 || db.PRSyncJob.GetX(ctx, job.ID).Status != prsyncjob.StatusQueued {
		t.Fatal("mismatched review mutated jobs")
	}
	// Same creation timestamp, different ID. Latest must be deterministic.
	newer := db.PRSyncJob.Create().SetRepoConfigID(repo.ID).SetCreatedAt(old).SetUpdatedAt(old).SaveX(ctx)
	latest, err := svc.GetLatestSyncJobForRepo(ctx, repo.ID)
	if err != nil || latest == nil || latest.ID != newer.ID {
		t.Fatalf("latest = %v err=%v", latest, err)
	}
	conflict(repo, newer.ID, old) // ambiguous active jobs
	if err := svc.CompleteJob(ctx, newer.ID, SyncResult{}); err != nil {
		t.Fatal(err)
	}
	conflict(repo, job.ID, old) // the active job is no longer latest
	conflict(repo, newer.ID, old)
	if db.PRSyncJob.Query().CountX(ctx) != 2 || db.PRSyncJob.GetX(ctx, job.ID).Status != prsyncjob.StatusQueued {
		t.Fatal("obsolete confirmation changed jobs")
	}
}

func TestRestartSyncJobRechecksAtWriteAndRollsBackCreationFailure(t *testing.T) {
	db := testdb.Open(t)
	ctx, cancel := context.WithTimeout(t.Context(), 30*time.Second)
	defer cancel()
	svc := NewService(db, nil, zap.NewNop())
	provider := &mockSCMProvider{}
	repo := createTestRepo(t, ctx, db, "restart-race")
	old := time.Now().UTC().Add(-2 * time.Hour).Truncate(time.Microsecond)
	job := db.PRSyncJob.Create().SetRepoConfigID(repo.ID).SetStatus(prsyncjob.StatusRunning).
		SetPhase(prsyncjob.PhaseFetchingPrs).SetCreatedAt(old).SetUpdatedAt(old).SaveX(ctx)
	denied := errors.New("injected queue failure")
	failCreate := true
	var beforeUpdate func() error
	db.PRSyncJob.Use(func(next ent.Mutator) ent.Mutator {
		return ent.MutateFunc(func(ctx context.Context, m ent.Mutation) (ent.Value, error) {
			status, _ := m.(*ent.PRSyncJobMutation).Status()
			if status == prsyncjob.StatusQueued && failCreate {
				return nil, denied
			}
			if status == prsyncjob.StatusAbandoned && beforeUpdate != nil {
				if err := beforeUpdate(); err != nil {
					return nil, err
				}
			}
			return next.Mutate(ctx, m)
		})
	})
	if got, err := svc.RestartSyncJob(ctx, provider, repo, job.ID, old); got != nil || !errors.Is(err, denied) {
		t.Fatalf("queue failure returned %v, %v", got, err)
	}
	if row := db.PRSyncJob.GetX(ctx, job.ID); row.Status != prsyncjob.StatusRunning || row.CompletedAt != nil ||
		!row.UpdatedAt.Equal(old) || row.LastError != nil || db.PRSyncJob.Query().CountX(ctx) != 1 {
		t.Fatalf("queue failure left a partial replacement: %v", row)
	}
	failCreate = false
	// Another connection advances the same job after all admission reads.
	beforeUpdate = func() error {
		return svc.UpdateProgress(ctx, job.ID, SyncProgress{Phase: string(prsyncjob.PhaseUpsertingPrs), ProcessedPRs: 3})
	}
	if got, err := svc.RestartSyncJob(ctx, provider, repo, job.ID, old); got != nil || !errors.Is(err, ErrSyncJobChanged) {
		t.Fatalf("racing progress returned %v, %v", got, err)
	}
	advanced := db.PRSyncJob.GetX(ctx, job.ID)
	if advanced.Status != prsyncjob.StatusRunning || advanced.ProcessedPrs != 3 || advanced.UpdatedAt.Equal(old) {
		t.Fatalf("racing progress was overwritten: %v", advanced)
	}
	if _, err := svc.RestartSyncJob(ctx, provider, repo, job.ID, advanced.UpdatedAt); !errors.Is(err, ErrSyncJobChanged) {
		t.Fatalf("fresh job restart error = %v", err)
	}
	db.PRSyncJob.UpdateOneID(job.ID).SetUpdatedAt(old).SaveX(ctx)
	beforeUpdate = func() error { return svc.CompleteJob(ctx, job.ID, SyncResult{Total: 4}) }
	if got, err := svc.RestartSyncJob(ctx, provider, repo, job.ID, old); got != nil || !errors.Is(err, ErrSyncJobChanged) {
		t.Fatalf("racing completion returned %v, %v", got, err)
	}
	if db.PRSyncJob.GetX(ctx, job.ID).Status != prsyncjob.StatusCompleted || db.PRSyncJob.Query().CountX(ctx) != 1 {
		t.Fatal("racing completion was replaced")
	}
}

func TestRestartSyncJobOnlyOneConcurrentConfirmationWins(t *testing.T) {
	db := testdb.Open(t)
	ctx, cancel := context.WithTimeout(t.Context(), 30*time.Second)
	defer cancel()
	repo := createTestRepo(t, ctx, db, "duplicate-confirmation")
	old := time.Now().UTC().Add(-2 * time.Hour).Truncate(time.Microsecond)
	job := db.PRSyncJob.Create().SetRepoConfigID(repo.ID).SetCreatedAt(old).SetUpdatedAt(old).SaveX(ctx)
	svc := NewService(db, nil, zap.NewNop())
	start := make(chan struct{})
	results := make(chan error, 2)
	for i := 0; i < 2; i++ {
		go func() {
			<-start
			_, err := svc.RestartSyncJob(ctx, &mockSCMProvider{}, repo, job.ID, old)
			results <- err
		}()
	}
	close(start)
	a, b := <-results, <-results
	if !((a == nil && errors.Is(b, ErrSyncJobChanged)) || (b == nil && errors.Is(a, ErrSyncJobChanged))) {
		t.Fatalf("concurrent confirmation errors = %v, %v", a, b)
	}
	active, reused, err := svc.StartSyncJob(ctx, &mockSCMProvider{}, repo)
	if err != nil || !reused || active.ID == job.ID || active.Status != prsyncjob.StatusQueued ||
		db.PRSyncJob.Query().CountX(ctx) != 2 || db.PRSyncJob.GetX(ctx, job.ID).Status != prsyncjob.StatusAbandoned {
		t.Fatalf("expected exactly one replacement: job=%v reused=%v error=%v", active, reused, err)
	}
}
