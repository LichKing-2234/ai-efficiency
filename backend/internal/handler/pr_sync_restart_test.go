package handler

import (
	"context"
	"fmt"
	"net/http"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/prsyncjob"
	"github.com/ai-efficiency/backend/internal/prsync"
	"github.com/ai-efficiency/backend/internal/scm"
	"go.uber.org/zap"
)

type observedSyncStarter struct {
	*prsync.Service
	runs chan int
}

func (s *observedSyncStarter) RunSyncJob(_ context.Context, id int, _ scm.SCMProvider, _ *ent.RepoConfig) (*prsync.SyncResult, error) {
	s.runs <- id
	return &prsync.SyncResult{}, nil
}

func TestPRSyncRestartRequiresMatchingReadbackAndConfirmation(t *testing.T) {
	ctx := t.Context()
	env := setupMockTestEnv(t, nil, nil, nil, nil)
	repo := createMockTestRepo(t, env.client)
	provider := &mockRepoSCMProvider{
		getSCMProviderFn: func(context.Context, int) (scm.SCMProvider, *ent.RepoConfig, error) {
			return &mockSCMProvider{}, repo, nil
		},
	}
	svc := &observedSyncStarter{prsync.NewService(env.client, nil, zap.NewNop()), make(chan int, 8)}
	attachPRSyncJobRoutes(t, env, provider, svc)
	updated := time.Now().UTC().Add(-2 * time.Hour).Truncate(time.Second).Add(123456 * time.Microsecond)
	job := env.client.PRSyncJob.Create().SetRepoConfigID(repo.ID).SetStatus(prsyncjob.StatusRunning).
		SetPhase(prsyncjob.PhaseLabeling).SetUpdatedAt(updated).SetCreatedAt(updated).SaveX(ctx)
	base := fmt.Sprintf("/api/v1/repos/%d", repo.ID)
	latest := base + "/pr-sync-job/latest"
	restart := base + "/pr-sync-job/restart"
	byID := fmt.Sprintf("/api/v1/pr-sync-jobs/%d", job.ID)
	stamp := updated.Format(time.RFC3339Nano)
	for _, path := range []string{byID, latest} {
		w := doMockRequest(env, http.MethodGet, path, nil)
		data, ok := parseMockResponse(t, w)["data"].(map[string]any)
		if w.Code != http.StatusOK || !ok || data["id"] != float64(job.ID) || data["repo_config_id"] != float64(repo.ID) ||
			data["status"] != "running" || data["updated_at"] != stamp || data["stale"] != true || w.Header().Get("Cache-Control") != "private, no-store" {
			t.Fatalf("%s returned %d %+v", path, w.Code, data)
		}
	}
	w := doMockRequest(env, http.MethodPost, base+"/sync-prs", nil)
	data, ok := parseMockResponse(t, w)["data"].(map[string]any)
	if w.Code != http.StatusOK || !ok || data["reused"] != true || data["job_id"] != float64(job.ID) {
		t.Fatalf("ordinary start replaced a stale job: %d %+v", w.Code, data)
	}
	confirmed := map[string]any{"job_id": job.ID, "expected_updated_at": stamp, "confirm": true}
	for _, tc := range []struct {
		path string
		body any
		code int
	}{
		{restart, nil, 400},
		{restart, map[string]any{"job_id": job.ID, "expected_updated_at": stamp}, 400},
		{restart, map[string]any{"job_id": job.ID, "expected_updated_at": stamp, "confirm": false}, 400},
		{restart, map[string]any{"job_id": job.ID, "expected_updated_at": "invalid", "confirm": true}, 400},
		{restart, map[string]any{"job_id": job.ID + 1, "expected_updated_at": stamp, "confirm": true}, 409},
		{restart, map[string]any{"job_id": job.ID, "expected_updated_at": updated.Truncate(time.Millisecond).Format(time.RFC3339Nano), "confirm": true}, 409},
		{fmt.Sprintf("/api/v1/repos/%d/pr-sync-job/restart", repo.ID+1), confirmed, 409},
	} {
		w := doMockRequest(env, http.MethodPost, tc.path, tc.body)
		if w.Code != tc.code {
			t.Fatalf("request=%v returned %d, want %d", tc.body, w.Code, tc.code)
		}
		if tc.code == http.StatusConflict {
			details, _ := parseMockResponse(t, w)["details"].(map[string]any)
			if details["error_code"] != "pr_sync_job_changed" {
				t.Fatalf("unexpected conflict: %v", details)
			}
		}
	}
	row := env.client.PRSyncJob.GetX(ctx, job.ID)
	if row.Status != prsyncjob.StatusRunning || !row.UpdatedAt.Equal(updated) || env.client.PRSyncJob.Query().CountX(ctx) != 1 || len(svc.runs) != 0 {
		t.Fatal("reads, ordinary start or rejected confirmations modified or dispatched the job")
	}
	w = doMockRequest(env, http.MethodPost, restart, confirmed)
	data, ok = parseMockResponse(t, w)["data"].(map[string]any)
	newest, err := svc.GetLatestSyncJobForRepo(ctx, repo.ID)
	if err != nil || newest == nil || newest.ID == job.ID || w.Code != http.StatusOK || !ok || data["reused"] != false ||
		data["job_id"] != float64(newest.ID) || data["repo_config_id"] != float64(repo.ID) || data["status"] != "queued" || data["phase"] != "queued" {
		t.Fatalf("restart returned %d %+v, latest=%v error=%v", w.Code, data, newest, err)
	}
	select {
	case id := <-svc.runs:
		if id != newest.ID {
			t.Fatalf("dispatched %d, want %d", id, newest.ID)
		}
	case <-time.After(5 * time.Second):
		t.Fatal("no replacement dispatched")
	}
	w = doMockRequest(env, http.MethodPost, restart, confirmed)
	if w.Code != http.StatusConflict || len(svc.runs) != 0 || env.client.PRSyncJob.Query().CountX(ctx) != 2 {
		t.Fatal("duplicate confirmation created another job")
	}
	for path, status := range map[string]string{byID: "abandoned", latest: "queued"} {
		w := doMockRequest(env, http.MethodGet, path, nil)
		data, ok := parseMockResponse(t, w)["data"].(map[string]any)
		if w.Code != http.StatusOK || !ok || data["status"] != status || data["stale"] != false {
			t.Fatalf("%s after replacement = %+v", path, data)
		}
	}
}
