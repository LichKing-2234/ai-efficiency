package handler

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/prsyncjob"
	"github.com/ai-efficiency/backend/internal/efficiency"
	"github.com/ai-efficiency/backend/internal/prsync"
	"github.com/ai-efficiency/backend/internal/prusage"
	"github.com/ai-efficiency/backend/internal/scm"
	"go.uber.org/zap"
)

type completionProvider struct {
	*mockSCMProvider
	reads int
	err   error
}

func (p *completionProvider) ListPRs(context.Context, string, scm.PRListOpts) ([]*scm.PR, error) {
	p.reads++
	if p.err != nil {
		return nil, p.err
	}
	var prs []*scm.PR
	for id := 1; id <= 4; id++ {
		prs = append(prs, &scm.PR{
			ID: id, Title: "Change", Author: "alice", State: "open", CreatedAt: time.Now().UTC(),
			SourceBranch: fmt.Sprintf("feature-%d", id), TargetBranch: "main",
		})
	}
	return prs, nil
}

func TestPRSyncJobPersistsFinalCounts(t *testing.T) {
	env := setupMockTestEnv(t, nil, nil, nil, nil)
	db := env.client
	logger := zap.NewNop()
	denied := errors.New("injected job write failure")
	var failStages bool
	var reject string
	var progress, completions, failures, rejected int
	db.PRSyncJob.Use(func(next ent.Mutator) ent.Mutator {
		return ent.MutateFunc(func(ctx context.Context, mutation ent.Mutation) (ent.Value, error) {
			m := mutation.(*ent.PRSyncJobMutation)
			status, _ := m.Status()
			drop := false
			switch status {
			case prsyncjob.StatusRunning:
				progress++
				upsert, _ := m.UpsertFailedPrs()
				usage, _ := m.UsageFailedPrs()
				drop = (reject == "first" && progress == 1) || (reject == "all failures" && upsert > 0) ||
					(reject == "last" && usage == 2) || (reject == "usage" && usage > 0)
			case prsyncjob.StatusCompleted:
				completions++
				drop = reject == "completion"
			case prsyncjob.StatusFailed:
				failures++
				drop = reject == "failure"
			}
			if drop {
				rejected++
				return nil, denied
			}
			return next.Mutate(ctx, mutation)
		})
	})
	db.PrRecord.Use(func(next ent.Mutator) ent.Mutator {
		return ent.MutateFunc(func(ctx context.Context, m ent.Mutation) (ent.Value, error) {
			if id, ok := m.(*ent.PrRecordMutation).ScmPrID(); ok && id == 1 && failStages {
				return nil, errors.New("injected PR insert failure")
			}
			return next.Mutate(ctx, m)
		})
	})
	db.CommitCheckpoint.Intercept(ent.InterceptFunc(func(next ent.Querier) ent.Querier {
		return ent.QuerierFunc(func(ctx context.Context, query ent.Query) (ent.Value, error) {
			if failStages {
				return nil, errors.New("injected label input failure")
			}
			return next.Query(ctx, query)
		})
	}))
	usage := &spyPRUsageService{refreshFn: func(_ context.Context, _ scm.SCMProvider, pr *ent.PrRecord) (*prusage.Result, error) {
		if pr.ScmPrID >= 3 {
			return nil, errors.New("injected usage failure")
		}
		return &prusage.Result{}, nil
	}}
	svc := prsync.NewService(db, efficiency.NewLabeler(db, nil, logger), logger, usage)
	attachPRSyncJobRoutes(t, env, nil, svc)
	for i, tc := range []struct {
		name      string
		allStages bool
		reject    string
		rejected  int
	}{
		{"all progress saved", true, "", 0},
		{"early loss recovered", true, "first", 1},
		{"last progress lost", true, "last", 1},
		{"all failure progress lost", true, "all failures", 10},
		{"usage progress lost", false, "usage", 2},
		{"completion rejected", true, "completion", 1},
	} {
		t.Run(tc.name, func(t *testing.T) {
			failStages, reject = tc.allStages, tc.reject
			progress, completions, failures, rejected = 0, 0, 0, 0
			usage.refreshCalls = 0
			ctx := t.Context()
			name := fmt.Sprintf("project-%d", i)
			repo := db.RepoConfig.Create().SetName(name).SetFullName("demo/" + name).
				SetRepoKey("scm.example.com/demo/" + name).SetDefaultBranch("main").
				SetCloneURL("https://scm.example.com/demo/" + name + ".git").SaveX(ctx)
			provider := &completionProvider{mockSCMProvider: &mockSCMProvider{}}
			job, reused, err := svc.StartSyncJob(ctx, provider, repo)
			if err != nil || reused {
				t.Fatalf("start reused=%v error=%v", reused, err)
			}
			result, err := svc.RunSyncJob(ctx, job.ID, provider, repo)
			status, phase := prsyncjob.StatusCompleted, prsyncjob.PhaseCompleted
			if reject == "completion" {
				status, phase = prsyncjob.StatusRunning, prsyncjob.PhaseRefreshingUsage
				if result != nil || !errors.Is(err, denied) {
					t.Fatalf("completion rejection returned result=%+v err=%v", result, err)
				}
			} else if err != nil || result == nil || result.Total != 4 {
				t.Fatalf("result=%+v err=%v", result, err)
			}
			created, upsertFailed, labeled, labelFailed := 4, 0, 4, 0
			if failStages {
				created, upsertFailed, labeled, labelFailed = 3, 1, 0, 3
			}
			row := db.PRSyncJob.GetX(ctx, job.ID)
			if row.Status != status || row.Phase != phase || (row.CompletedAt != nil) != (status == prsyncjob.StatusCompleted) ||
				row.CurrentPage != 1 || row.PageSize != 100 || row.TotalPrs != 4 || row.ProcessedPrs != 4 || row.FetchedPrs != 4 ||
				row.CreatedPrs != created || row.ChangedPrs != 0 || row.UnchangedPrs != 0 || row.UpsertFailedPrs != upsertFailed ||
				row.LabeledPrs != labeled || row.LabelFailedPrs != labelFailed || row.UsageTotalPrs != created ||
				row.UsageRefreshedPrs != created-2 || row.UsageFailedPrs != 2 || row.UsageSkippedPrs != 0 {
				t.Fatalf("unexpected stored job: %v", row)
			}
			for _, path := range []string{
				fmt.Sprintf("/api/v1/pr-sync-jobs/%d", job.ID),
				fmt.Sprintf("/api/v1/repos/%d/pr-sync-job/latest", repo.ID),
			} {
				w := doMockRequest(env, http.MethodGet, path, nil)
				data, ok := parseMockResponse(t, w)["data"].(map[string]any)
				if w.Code != http.StatusOK || !ok || data["id"] != float64(job.ID) || data["status"] != string(status) ||
					data["processed_prs"] != float64(4) || data["upsert_failed_prs"] != float64(upsertFailed) ||
					data["label_failed_prs"] != float64(labelFailed) || data["usage_failed_prs"] != float64(2) ||
					data["usage_refreshed_prs"] != float64(created-2) || data["usage_total_prs"] != float64(created) {
					t.Fatalf("%s returned %d %+v", path, w.Code, data)
				}
			}
			if provider.reads != 1 || usage.refreshCalls != created || progress != 1+4+2*created || completions != 1 || failures != 0 || rejected != tc.rejected {
				t.Fatalf("reads=%d usage=%d running=%d completed=%d failed=%d rejected=%d", provider.reads, usage.refreshCalls, progress, completions, failures, rejected)
			}
		})
	}

	repo := createMockTestRepo(t, db)
	fetchErr := errors.New("injected list failure")
	for _, mode := range []string{"", "failure"} {
		reject = mode
		provider := &completionProvider{mockSCMProvider: &mockSCMProvider{}, err: fetchErr}
		job, reused, err := svc.StartSyncJob(t.Context(), provider, repo)
		if err != nil || reused {
			t.Fatalf("start after fetch error: reused=%v error=%v", reused, err)
		}
		progress, completions, failures = 0, 0, 0
		result, err := svc.RunSyncJob(t.Context(), job.ID, provider, repo)
		want := prsyncjob.StatusFailed
		if reject == "failure" {
			want = prsyncjob.StatusQueued
		}
		row := db.PRSyncJob.GetX(t.Context(), job.ID)
		if result != nil || !errors.Is(err, fetchErr) || errors.Is(err, denied) != (reject == "failure") ||
			row.Status != want || progress != 0 || completions != 0 || failures != 1 || provider.reads != 1 {
			t.Fatalf("fetch failure result=%v error=%v status=%v writes=%d/%d/%d", result, err, row.Status, progress, completions, failures)
		}
	}
}
