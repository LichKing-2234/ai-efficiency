package handler

import (
	"fmt"
	"net/http"
	"testing"

	"github.com/ai-efficiency/backend/ent/prsyncjob"
	"github.com/ai-efficiency/backend/internal/prsync"
	"go.uber.org/zap"
)

func TestPRSyncJobReadsPreserveStageFailures(t *testing.T) {
	env := setupMockTestEnv(t, nil, nil, nil, nil)
	svc := prsync.NewService(env.client, nil, zap.NewNop())
	attachPRSyncJobRoutes(t, env, nil, svc)
	repo := createMockTestRepo(t, env.client)
	job, _, err := svc.StartSyncJob(t.Context(), &mockSCMProvider{}, repo)
	if err != nil {
		t.Fatal(err)
	}
	check := func(status string, upsert, label, usage int) {
		t.Helper()
		for _, route := range []string{
			fmt.Sprintf("/api/v1/pr-sync-jobs/%d", job.ID),
			fmt.Sprintf("/api/v1/repos/%d/pr-sync-job/latest", repo.ID),
		} {
			w := doMockRequest(env, http.MethodGet, route, nil)
			if w.Code != http.StatusOK {
				t.Fatalf("%s returned %d", route, w.Code)
			}
			data := parseMockResponse(t, w)["data"].(map[string]any)
			for field, want := range map[string]any{
				"status":            status,
				"upsert_failed_prs": float64(upsert),
				"label_failed_prs":  float64(label),
				"usage_failed_prs":  float64(usage),
			} {
				if data[field] != want {
					t.Errorf("%s: %s = %v, want %v", route, field, data[field], want)
				}
			}
		}
	}
	check("queued", 0, 0, 0)
	if err := svc.UpdateProgress(t.Context(), job.ID, prsync.SyncProgress{
		Phase: string(prsyncjob.PhaseRefreshingUsage), TotalPRs: 4, FetchedPRs: 4, ProcessedPRs: 4, CreatedPRs: 3, UpsertFailedPRs: 1,
		LabeledPRs: 1, LabelFailedPRs: 2, UsageTotalPRs: 3, UsageFailedPRs: 3,
	}); err != nil {
		t.Fatal(err)
	}
	check("running", 1, 2, 3)
	if err := svc.CompleteJob(t.Context(), job.ID, prsync.SyncResult{Total: 4, Created: 3}); err != nil {
		t.Fatal(err)
	}
	check("completed", 1, 2, 3)
}
