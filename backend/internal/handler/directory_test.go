package handler

import (
	"bytes"
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/directorysyncrun"
	"github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/directorysync"
	"github.com/gin-gonic/gin"
)

type fakeDirectoryService struct {
	validateIssues    []directorysync.ValidationIssue
	disableReq        directorysync.DisableCandidateRequest
	runListRequest    directorysync.RunListRequest
	runPage           *directorysync.RunPage
	runDetail         *ent.DirectorySyncRun
	whitelistParams   directorysync.OffboardingWhitelistListParams
	whitelistPage     *directorysync.OffboardingWhitelistPage
	whitelistAddReq   directorysync.AddOffboardingWhitelistRequest
	whitelistAddErr   error
	whitelistRemoved  int
	offboardingParams directorysync.OffboardingCandidateListParams
	offboardingPage   *directorysync.OffboardingCandidatePage
	countCall         int
	restoreReq        directorysync.RestoreCandidateRequest
	disabledParams    directorysync.DisabledOffboardingListParams
	disabledPage      *directorysync.DisabledOffboardingPage
}

func (f *fakeDirectoryService) ListSources(context.Context) ([]*ent.DirectorySource, error) {
	return []*ent.DirectorySource{{ID: 1, Name: "Example Directory", Scope: "full_company"}}, nil
}

func (f *fakeDirectoryService) CreateSource(context.Context, directorysync.SourceInput) (*ent.DirectorySource, error) {
	return &ent.DirectorySource{ID: 2, Name: "Example Directory", Scope: "full_company"}, nil
}

func (f *fakeDirectoryService) UpdateSource(_ context.Context, id int, _ directorysync.SourceInput) (*ent.DirectorySource, error) {
	return &ent.DirectorySource{ID: id, Name: "Updated Directory", Scope: "full_company"}, nil
}

func (f *fakeDirectoryService) DeleteSource(context.Context, int) error { return nil }

func (f *fakeDirectoryService) ValidateSource(context.Context, int) ([]directorysync.ValidationIssue, error) {
	return f.validateIssues, nil
}

func (f *fakeDirectoryService) RunSource(_ context.Context, sourceID int, mode, trigger string) (*ent.DirectorySyncRun, error) {
	return &ent.DirectorySyncRun{ID: 3, SourceID: sourceID, Mode: directorysyncrun.Mode(mode), Trigger: directorysyncrun.Trigger(trigger), Status: "queued"}, nil
}

func (f *fakeDirectoryService) ExecuteRun(_ context.Context, id int) (*ent.DirectorySyncRun, error) {
	return &ent.DirectorySyncRun{ID: id, SourceID: 1, Mode: "apply", Status: "completed"}, nil
}

func (f *fakeDirectoryService) GetRun(_ context.Context, id int) (*ent.DirectorySyncRun, error) {
	if f.runDetail != nil {
		return f.runDetail, nil
	}
	return &ent.DirectorySyncRun{ID: id, SourceID: 1, Mode: "apply", Status: "completed"}, nil
}

func (f *fakeDirectoryService) ListRuns(_ context.Context, request directorysync.RunListRequest) (directorysync.RunPage, error) {
	f.runListRequest = request
	if f.runPage != nil {
		return *f.runPage, nil
	}
	page := 0
	if request.Limit > 0 {
		page = request.Offset / request.Limit
	}
	return directorysync.RunPage{
		Items: []directorysync.RunSummary{{
			ID:       3,
			SourceID: request.SourceID,
			Mode:     directorysyncrun.ModeApply,
			Trigger:  directorysyncrun.TriggerManual,
			Status:   directorysyncrun.StatusCompleted,
			Phase:    directorysyncrun.PhaseCompleted,
		}},
		Total:    125,
		Page:     page,
		PageSize: request.Limit,
	}, nil
}

func (f *fakeDirectoryService) ListDepartments(context.Context, int, string) ([]directorysync.DepartmentOption, error) {
	return []directorysync.DepartmentOption{{ID: 4, SourceID: 1, ExternalID: "dept-alpha", Name: "Department Alpha", DisplayPath: "Department Alpha"}}, nil
}

func (f *fakeDirectoryService) ListMembers(context.Context, int, string) ([]*ent.DirectoryMember, error) {
	return []*ent.DirectoryMember{{ID: 5, SourceID: 1, EmailNormalized: "alice@example.com"}}, nil
}

func (f *fakeDirectoryService) ListOffboardingCandidates(_ context.Context, params directorysync.OffboardingCandidateListParams) (*directorysync.OffboardingCandidatePage, error) {
	f.offboardingParams = params
	if f.offboardingPage != nil {
		return f.offboardingPage, nil
	}
	return &directorysync.OffboardingCandidatePage{Items: []directorysync.OffboardingCandidate{{
		UserID:      7,
		Username:    "bob",
		Email:       "bob@example.org",
		RelayUserID: 99,
		Reason:      "missing_from_latest_full_company_directory",
	}}, Page: 1, PageSize: 20, Total: 1}, nil
}

func (f *fakeDirectoryService) CountOffboardingCandidates(context.Context, int) (int, error) {
	f.countCall++
	if f.offboardingPage != nil {
		return f.offboardingPage.Total, nil
	}
	return 1, nil
}

func (f *fakeDirectoryService) DisableRelayUserForCandidate(_ context.Context, req directorysync.DisableCandidateRequest) (*ent.DirectoryOffboardingAction, error) {
	f.disableReq = req
	return &ent.DirectoryOffboardingAction{ID: 8, SourceID: req.SourceID, UserID: req.UserID, Status: "succeeded"}, nil
}

func (f *fakeDirectoryService) RestoreRelayUserForCandidate(_ context.Context, req directorysync.RestoreCandidateRequest) (*ent.DirectoryOffboardingAction, error) {
	f.restoreReq = req
	return &ent.DirectoryOffboardingAction{ID: 8, SourceID: req.SourceID, UserID: req.UserID, Status: "superseded"}, nil
}

func (f *fakeDirectoryService) ListDisabledOffboarding(_ context.Context, params directorysync.DisabledOffboardingListParams) (*directorysync.DisabledOffboardingPage, error) {
	f.disabledParams = params
	if f.disabledPage != nil {
		return f.disabledPage, nil
	}
	return &directorysync.DisabledOffboardingPage{
		Items: []directorysync.DisabledOffboardingEntry{{
			ActionID:          8,
			UserID:            9,
			Username:          "dave",
			Email:             "dave@example.org",
			RelayUserID:       99,
			Trigger:           "manual",
			PerformedByUserID: 1,
		}},
		Page: 1, PageSize: 20, Total: 1,
	}, nil
}

func (f *fakeDirectoryService) ListOffboardingWhitelist(_ context.Context, params directorysync.OffboardingWhitelistListParams) (*directorysync.OffboardingWhitelistPage, error) {
	f.whitelistParams = params
	if f.whitelistPage != nil {
		return f.whitelistPage, nil
	}
	return &directorysync.OffboardingWhitelistPage{
		Items: []directorysync.OffboardingWhitelistEntry{{
			UserID:      11,
			Username:    "carol",
			Email:       "carol@example.com",
			RelayUserID: 101,
			Reason:      "external advisor",
		}},
		Page: 1, PageSize: 20, Total: 1,
	}, nil
}

func (f *fakeDirectoryService) AddOffboardingWhitelist(_ context.Context, req directorysync.AddOffboardingWhitelistRequest) (*directorysync.OffboardingWhitelistEntry, error) {
	f.whitelistAddReq = req
	if f.whitelistAddErr != nil {
		return nil, f.whitelistAddErr
	}
	return &directorysync.OffboardingWhitelistEntry{UserID: req.UserID, Reason: req.Reason}, nil
}

func (f *fakeDirectoryService) RemoveOffboardingWhitelist(_ context.Context, userID int) error {
	f.whitelistRemoved = userID
	return nil
}

func TestDirectoryHandlerValidateSource(t *testing.T) {
	gin.SetMode(gin.TestMode)
	svc := &fakeDirectoryService{validateIssues: []directorysync.ValidationIssue{{Path: "steps[0].request.url", Message: "url must use https"}}}
	router := gin.New()
	h := NewDirectoryHandler(svc)
	router.POST("/api/v1/admin/directory/sources/:id/validate", h.ValidateSource)

	req := httptest.NewRequest(http.MethodPost, "/api/v1/admin/directory/sources/1/validate", nil)
	rec := httptest.NewRecorder()
	router.ServeHTTP(rec, req)

	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d, body = %s", rec.Code, rec.Body.String())
	}
	var body struct {
		Data struct {
			Issues []directorysync.ValidationIssue `json:"issues"`
		} `json:"data"`
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
		t.Fatalf("decode response: %v", err)
	}
	if len(body.Data.Issues) != 1 || body.Data.Issues[0].Path != "steps[0].request.url" {
		t.Fatalf("issues = %+v", body.Data.Issues)
	}
}

func TestDirectoryHandlerPreviewReturnsQueuedRun(t *testing.T) {
	gin.SetMode(gin.TestMode)
	router := gin.New()
	h := NewDirectoryHandler(&fakeDirectoryService{})
	router.POST("/api/v1/admin/directory/sources/:id/preview", h.PreviewSource)

	req := httptest.NewRequest(http.MethodPost, "/api/v1/admin/directory/sources/1/preview", nil)
	rec := httptest.NewRecorder()
	router.ServeHTTP(rec, req)

	if rec.Code != http.StatusCreated {
		t.Fatalf("status = %d, body = %s", rec.Code, rec.Body.String())
	}
	var body struct {
		Data ent.DirectorySyncRun `json:"data"`
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
		t.Fatalf("decode response: %v", err)
	}
	if body.Data.Status != directorysyncrun.StatusQueued || body.Data.Mode != directorysyncrun.ModePreview {
		t.Fatalf("run = %+v, want queued preview", body.Data)
	}
}

func TestDirectoryHandlerStartRunReturnsQueuedRun(t *testing.T) {
	gin.SetMode(gin.TestMode)
	router := gin.New()
	h := NewDirectoryHandler(&fakeDirectoryService{})
	router.POST("/api/v1/admin/directory/sources/:id/runs", h.StartRun)

	req := httptest.NewRequest(http.MethodPost, "/api/v1/admin/directory/sources/1/runs", bytes.NewBufferString(`{"mode":"apply"}`))
	rec := httptest.NewRecorder()
	router.ServeHTTP(rec, req)

	if rec.Code != http.StatusCreated {
		t.Fatalf("status = %d, body = %s", rec.Code, rec.Body.String())
	}
	var body struct {
		Data ent.DirectorySyncRun `json:"data"`
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
		t.Fatalf("decode response: %v", err)
	}
	if body.Data.Status != directorysyncrun.StatusQueued || body.Data.Mode != directorysyncrun.ModeApply {
		t.Fatalf("run = %+v, want queued apply", body.Data)
	}
}

func TestDirectoryHandlerListRunsNormalizesPagination(t *testing.T) {
	tests := []struct {
		name       string
		query      string
		wantLimit  int
		wantOffset int
		wantPage   int
	}{
		{name: "absent", wantLimit: 20},
		{name: "zero limit", query: "?limit=0", wantLimit: 20},
		{name: "invalid limit", query: "?limit=invalid", wantLimit: 20},
		{name: "overflow limit", query: "?limit=999999999999999999999999999999999999", wantLimit: 20},
		{name: "negative limit", query: "?limit=-1", wantLimit: 20},
		{name: "limit above max", query: "?limit=101", wantLimit: 100},
		{name: "large limit", query: "?limit=1000", wantLimit: 100},
		{name: "negative offset", query: "?limit=20&offset=-5", wantLimit: 20},
		{name: "invalid offset", query: "?limit=20&offset=invalid", wantLimit: 20},
		{name: "overflow offset", query: "?limit=20&offset=999999999999999999999999999999999999", wantLimit: 20},
		{name: "unaligned offset", query: "?limit=20&offset=21", wantLimit: 20, wantOffset: 21, wantPage: 1},
		{name: "third page", query: "?limit=20&offset=40", wantLimit: 20, wantOffset: 40, wantPage: 2},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			gin.SetMode(gin.TestMode)
			svc := &fakeDirectoryService{}
			router := gin.New()
			h := NewDirectoryHandler(svc)
			router.GET("/api/v1/admin/directory/sources/:id/runs", h.ListRuns)

			req := httptest.NewRequest(http.MethodGet, "/api/v1/admin/directory/sources/7/runs"+tt.query, nil)
			rec := httptest.NewRecorder()
			router.ServeHTTP(rec, req)

			if rec.Code != http.StatusOK {
				t.Fatalf("status = %d, body = %s", rec.Code, rec.Body.String())
			}
			if svc.runListRequest != (directorysync.RunListRequest{SourceID: 7, Limit: tt.wantLimit, Offset: tt.wantOffset}) {
				t.Fatalf("ListRuns request = %+v, want source=7 limit=%d offset=%d", svc.runListRequest, tt.wantLimit, tt.wantOffset)
			}
			var body struct {
				Data directorysync.RunPage `json:"data"`
			}
			if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
				t.Fatalf("decode response: %v", err)
			}
			if body.Data.PageSize != tt.wantLimit || body.Data.Page != tt.wantPage || body.Data.Total != 125 {
				t.Fatalf("page = %+v, want page_size=%d page=%d total=125", body.Data, tt.wantLimit, tt.wantPage)
			}
			if len(body.Data.Items) != 1 || body.Data.Items[0].ID != 3 {
				t.Fatalf("items = %+v, want run 3", body.Data.Items)
			}
			if body.Data.LatestActiveRun != nil {
				t.Fatalf("latest_active_run = %+v, want nil", body.Data.LatestActiveRun)
			}
			var raw struct {
				Data map[string]json.RawMessage `json:"data"`
			}
			if err := json.Unmarshal(rec.Body.Bytes(), &raw); err != nil {
				t.Fatalf("decode raw response: %v", err)
			}
			if value, ok := raw.Data["latest_active_run"]; !ok || string(value) != "null" {
				t.Fatalf("latest_active_run wire value = %s (present=%v), want null", value, ok)
			}
		})
	}
}

func TestDirectoryHandlerListRunsReturnsLatestActiveSummary(t *testing.T) {
	active := directorysync.RunSummary{
		ID:       9,
		SourceID: 7,
		Mode:     directorysyncrun.ModePreview,
		Trigger:  directorysyncrun.TriggerManual,
		Status:   directorysyncrun.StatusRunning,
		Phase:    directorysyncrun.PhaseExecuting,
	}
	svc := &fakeDirectoryService{runPage: &directorysync.RunPage{
		Items:           []directorysync.RunSummary{},
		Total:           125,
		Page:            5,
		PageSize:        20,
		LatestActiveRun: &active,
	}}
	gin.SetMode(gin.TestMode)
	router := gin.New()
	h := NewDirectoryHandler(svc)
	router.GET("/api/v1/admin/directory/sources/:id/runs", h.ListRuns)

	req := httptest.NewRequest(http.MethodGet, "/api/v1/admin/directory/sources/7/runs?limit=20&offset=100", nil)
	rec := httptest.NewRecorder()
	router.ServeHTTP(rec, req)

	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d, body = %s", rec.Code, rec.Body.String())
	}
	var body struct {
		Data directorysync.RunPage `json:"data"`
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
		t.Fatalf("decode response: %v", err)
	}
	if body.Data.LatestActiveRun == nil || body.Data.LatestActiveRun.ID != active.ID {
		t.Fatalf("latest_active_run = %+v, want id %d", body.Data.LatestActiveRun, active.ID)
	}
}

func TestDirectoryHandlerListRunsOmitsDiagnostics(t *testing.T) {
	gin.SetMode(gin.TestMode)
	router := gin.New()
	h := NewDirectoryHandler(&fakeDirectoryService{})
	router.GET("/api/v1/admin/directory/sources/:id/runs", h.ListRuns)

	req := httptest.NewRequest(http.MethodGet, "/api/v1/admin/directory/sources/1/runs", nil)
	rec := httptest.NewRecorder()
	router.ServeHTTP(rec, req)

	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d, body = %s", rec.Code, rec.Body.String())
	}
	var body struct {
		Data struct {
			Items []map[string]json.RawMessage `json:"items"`
		} `json:"data"`
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
		t.Fatalf("decode response: %v", err)
	}
	if len(body.Data.Items) != 1 {
		t.Fatalf("items = %d, want 1", len(body.Data.Items))
	}
	for _, key := range []string{"warnings", "summary", "preview_diff", "error_message"} {
		if _, ok := body.Data.Items[0][key]; ok {
			t.Fatalf("list item contains diagnostic key %q: %s", key, rec.Body.String())
		}
	}
}

func TestDirectoryHandlerGetRunKeepsCompleteDiagnostics(t *testing.T) {
	errorMessage := "handler-error-marker"
	svc := &fakeDirectoryService{runDetail: &ent.DirectorySyncRun{
		ID:           9,
		SourceID:     1,
		Mode:         directorysyncrun.ModeApply,
		Trigger:      directorysyncrun.TriggerManual,
		Status:       directorysyncrun.StatusFailed,
		Phase:        directorysyncrun.PhaseFailed,
		ErrorMessage: &errorMessage,
		Warnings:     []map[string]any{{"message": "handler-warning-marker"}},
		Summary:      map[string]any{"marker": "handler-summary-marker"},
		PreviewDiff:  map[string]any{"marker": "handler-diff-marker"},
	}}
	gin.SetMode(gin.TestMode)
	router := gin.New()
	h := NewDirectoryHandler(svc)
	router.GET("/api/v1/admin/directory/runs/:id", h.GetRun)

	req := httptest.NewRequest(http.MethodGet, "/api/v1/admin/directory/runs/9", nil)
	rec := httptest.NewRecorder()
	router.ServeHTTP(rec, req)

	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d, body = %s", rec.Code, rec.Body.String())
	}
	var body struct {
		Data map[string]json.RawMessage `json:"data"`
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
		t.Fatalf("decode response: %v", err)
	}
	for _, key := range []string{"warnings", "summary", "preview_diff", "error_message"} {
		if _, ok := body.Data[key]; !ok {
			t.Fatalf("detail missing diagnostic key %q: %s", key, rec.Body.String())
		}
	}
	for _, marker := range []string{"handler-warning-marker", "handler-summary-marker", "handler-diff-marker", "handler-error-marker"} {
		if !bytes.Contains(rec.Body.Bytes(), []byte(marker)) {
			t.Fatalf("detail missing marker %q: %s", marker, rec.Body.String())
		}
	}
}

func TestDirectoryHandlerLargeRunHistoryWireBounds(t *testing.T) {
	base := time.Date(2026, 7, 15, 8, 0, 0, 0, time.UTC)
	items := make([]directorysync.RunSummary, 100)
	for i := range items {
		startedAt := base.Add(time.Duration(i%64) * time.Minute)
		completedAt := startedAt.Add(30 * time.Second)
		items[i] = directorysync.RunSummary{
			ID:                 2400 - i,
			SourceID:           7,
			Mode:               []directorysyncrun.Mode{directorysyncrun.ModePreview, directorysyncrun.ModeApply, directorysyncrun.ModeValidate}[i%3],
			Trigger:            []directorysyncrun.Trigger{directorysyncrun.TriggerManual, directorysyncrun.TriggerSchedule}[i%2],
			Status:             []directorysyncrun.Status{directorysyncrun.StatusCompleted, directorysyncrun.StatusCompletedWithWarnings, directorysyncrun.StatusFailed}[i%3],
			Phase:              directorysyncrun.PhaseCompleted,
			StartedAt:          &startedAt,
			CompletedAt:        &completedAt,
			HTTPRequestCount:   (i % 7) + 1,
			DepartmentCount:    (i % 31) + 1,
			MemberCount:        (i % 97) + 1,
			InvalidMemberCount: i % 5,
			WarningCount:       i % 3,
		}
		if items[i].Status == directorysyncrun.StatusFailed {
			items[i].Phase = directorysyncrun.PhaseFailed
		}
	}
	activeStartedAt := base.Add(65 * time.Minute)
	active := directorysync.RunSummary{
		ID:        2399,
		SourceID:  7,
		Mode:      directorysyncrun.ModePreview,
		Trigger:   directorysyncrun.TriggerManual,
		Status:    directorysyncrun.StatusRunning,
		Phase:     directorysyncrun.PhaseExecuting,
		StartedAt: &activeStartedAt,
	}
	svc := &fakeDirectoryService{runPage: &directorysync.RunPage{
		Items:           items,
		Total:           2400,
		Page:            2,
		PageSize:        100,
		LatestActiveRun: &active,
	}}

	gin.SetMode(gin.TestMode)
	router := gin.New()
	h := NewDirectoryHandler(svc)
	router.GET("/api/v1/admin/directory/sources/:id/runs", h.ListRuns)
	router.GET("/api/v1/admin/directory/runs/:id", h.GetRun)

	listRequest := httptest.NewRequest(http.MethodGet, "/api/v1/admin/directory/sources/7/runs?limit=100&offset=200", nil)
	listRecorder := httptest.NewRecorder()
	router.ServeHTTP(listRecorder, listRequest)
	if listRecorder.Code != http.StatusOK {
		t.Fatalf("list status = %d, body = %s", listRecorder.Code, listRecorder.Body.String())
	}
	const wireByteLimit = 128 * 1024
	if listRecorder.Body.Len() >= wireByteLimit {
		t.Fatalf("100-row handler wire bytes = %d, want < %d", listRecorder.Body.Len(), wireByteLimit)
	}
	var listBody struct {
		Code int                   `json:"code"`
		Data directorysync.RunPage `json:"data"`
	}
	if err := json.Unmarshal(listRecorder.Body.Bytes(), &listBody); err != nil {
		t.Fatalf("decode list wire response: %v", err)
	}
	if listBody.Code != http.StatusOK || listBody.Data.Total != 2400 || listBody.Data.Page != 2 || listBody.Data.PageSize != 100 || len(listBody.Data.Items) != 100 {
		t.Fatalf("list wire contract = code:%d page:%+v", listBody.Code, listBody.Data)
	}
	if listBody.Data.LatestActiveRun == nil || listBody.Data.LatestActiveRun.ID != active.ID {
		t.Fatalf("latest_active_run = %+v, want id %d", listBody.Data.LatestActiveRun, active.ID)
	}
	var listRaw struct {
		Data map[string]json.RawMessage `json:"data"`
	}
	if err := json.Unmarshal(listRecorder.Body.Bytes(), &listRaw); err != nil {
		t.Fatalf("decode raw list wire response: %v", err)
	}
	for _, key := range []string{"items", "total", "page", "page_size", "latest_active_run"} {
		if _, ok := listRaw.Data[key]; !ok {
			t.Fatalf("list wire response missing %q: %s", key, listRecorder.Body.String())
		}
	}
	for _, forbidden := range []string{`"warnings"`, `"summary"`, `"preview_diff"`, `"error_message"`, "handler-warning-marker", "handler-summary-marker", "handler-preview-marker", "handler-error-marker"} {
		if bytes.Contains(listRecorder.Body.Bytes(), []byte(forbidden)) {
			t.Fatalf("list wire response contains diagnostic %q", forbidden)
		}
	}

	marker := func(prefix string) string {
		return prefix + strings.Repeat("x", 4*1024-len(prefix))
	}
	errorMessage := "handler-error-marker-selected-run"
	svc.runDetail = &ent.DirectorySyncRun{
		ID:                 1777,
		SourceID:           7,
		Mode:               directorysyncrun.ModeApply,
		Trigger:            directorysyncrun.TriggerManual,
		Status:             directorysyncrun.StatusFailed,
		Phase:              directorysyncrun.PhaseFailed,
		StartedAt:          &base,
		CompletedAt:        &activeStartedAt,
		HTTPRequestCount:   9,
		DepartmentCount:    10,
		MemberCount:        11,
		InvalidMemberCount: 12,
		WarningCount:       13,
		ErrorMessage:       &errorMessage,
		Warnings:           []map[string]any{{"marker": marker("handler-warning-marker:")}},
		Summary:            map[string]any{"marker": marker("handler-summary-marker:")},
		PreviewDiff:        map[string]any{"marker": marker("handler-preview-marker:")},
	}
	populatedRequest := httptest.NewRequest(http.MethodGet, "/api/v1/admin/directory/runs/1777", nil)
	populatedRecorder := httptest.NewRecorder()
	router.ServeHTTP(populatedRecorder, populatedRequest)
	if populatedRecorder.Code != http.StatusOK {
		t.Fatalf("populated detail status = %d, body = %s", populatedRecorder.Code, populatedRecorder.Body.String())
	}
	for _, fullMarker := range []string{
		marker("handler-warning-marker:"),
		marker("handler-summary-marker:"),
		marker("handler-preview-marker:"),
		errorMessage,
	} {
		if !bytes.Contains(populatedRecorder.Body.Bytes(), []byte(fullMarker)) {
			t.Fatalf("populated detail missing full marker prefix %q", fullMarker[:min(len(fullMarker), 32)])
		}
	}
	var populatedRaw struct {
		Data map[string]json.RawMessage `json:"data"`
	}
	if err := json.Unmarshal(populatedRecorder.Body.Bytes(), &populatedRaw); err != nil {
		t.Fatalf("decode populated detail response: %v", err)
	}
	for _, key := range []string{"warnings", "summary", "preview_diff", "error_message"} {
		if _, ok := populatedRaw.Data[key]; !ok {
			t.Fatalf("populated detail missing %q", key)
		}
	}

	svc.runDetail = &ent.DirectorySyncRun{
		ID:       2401,
		SourceID: 7,
		Mode:     directorysyncrun.ModePreview,
		Trigger:  directorysyncrun.TriggerManual,
		Status:   directorysyncrun.StatusQueued,
		Phase:    directorysyncrun.PhaseValidating,
	}
	queuedRequest := httptest.NewRequest(http.MethodGet, "/api/v1/admin/directory/runs/2401", nil)
	queuedRecorder := httptest.NewRecorder()
	router.ServeHTTP(queuedRecorder, queuedRequest)
	if queuedRecorder.Code != http.StatusOK {
		t.Fatalf("queued detail status = %d, body = %s", queuedRecorder.Code, queuedRecorder.Body.String())
	}
	var queuedBody struct {
		Data ent.DirectorySyncRun `json:"data"`
	}
	if err := json.Unmarshal(queuedRecorder.Body.Bytes(), &queuedBody); err != nil {
		t.Fatalf("decode queued zero-count detail: %v", err)
	}
	if queuedBody.Data.ID != 2401 || queuedBody.Data.Status != directorysyncrun.StatusQueued || queuedBody.Data.StartedAt != nil || queuedBody.Data.CompletedAt != nil || queuedBody.Data.HTTPRequestCount != 0 {
		t.Fatalf("queued detail = %+v, want queued zero-count run", queuedBody.Data)
	}
	var queuedRaw struct {
		Data map[string]json.RawMessage `json:"data"`
	}
	if err := json.Unmarshal(queuedRecorder.Body.Bytes(), &queuedRaw); err != nil {
		t.Fatalf("decode raw queued detail: %v", err)
	}
	for _, omitted := range []string{"started_at", "completed_at", "http_request_count", "department_count", "member_count", "invalid_member_count", "warning_count"} {
		if _, present := queuedRaw.Data[omitted]; present {
			t.Fatalf("queued zero-count detail unexpectedly contains omitempty field %q: %s", omitted, queuedRecorder.Body.String())
		}
	}

	t.Logf("wire_bytes=%d populated_detail_wire_bytes=%d queued_detail_wire_bytes=%d items=%d total=%d", listRecorder.Body.Len(), populatedRecorder.Body.Len(), queuedRecorder.Body.Len(), len(items), 2400)
}

func TestDirectoryHandlerDisableCandidateRequiresConfirmation(t *testing.T) {
	gin.SetMode(gin.TestMode)
	router := gin.New()
	h := NewDirectoryHandler(&fakeDirectoryService{})
	router.POST("/api/v1/admin/directory/offboarding-candidates/:user_id/disable-relay-user", h.DisableRelayUser)

	req := httptest.NewRequest(http.MethodPost, "/api/v1/admin/directory/offboarding-candidates/7/disable-relay-user", bytes.NewBufferString(`{"source_id":1}`))
	rec := httptest.NewRecorder()
	router.ServeHTTP(rec, req)

	if rec.Code != http.StatusBadRequest {
		t.Fatalf("status = %d, want 400, body = %s", rec.Code, rec.Body.String())
	}
}

func TestDirectoryHandlerListOffboardingCandidatesUsesCurrentSourceByDefault(t *testing.T) {
	gin.SetMode(gin.TestMode)
	svc := &fakeDirectoryService{}
	router := gin.New()
	h := NewDirectoryHandler(svc)
	router.GET("/api/v1/admin/directory/offboarding-candidates", h.ListOffboardingCandidates)

	req := httptest.NewRequest(http.MethodGet, "/api/v1/admin/directory/offboarding-candidates", nil)
	rec := httptest.NewRecorder()
	router.ServeHTTP(rec, req)

	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200, body = %s", rec.Code, rec.Body.String())
	}
	if svc.offboardingParams.SourceID != 0 {
		t.Fatalf("source id = %d, want 0 for current source fallback", svc.offboardingParams.SourceID)
	}
}

func TestDirectoryHandlerListOffboardingCandidatesReturnsRequestedPage(t *testing.T) {
	gin.SetMode(gin.TestMode)
	svc := &fakeDirectoryService{offboardingPage: &directorysync.OffboardingCandidatePage{
		Items: []directorysync.OffboardingCandidate{{UserID: 7, Username: "bob", Email: "bob@example.org"}},
		Page:  2, PageSize: 25, Total: 51,
	}}
	router := gin.New()
	router.GET("/api/v1/admin/directory/offboarding-candidates", NewDirectoryHandler(svc).ListOffboardingCandidates)

	req := httptest.NewRequest(http.MethodGet, "/api/v1/admin/directory/offboarding-candidates?page=2&page_size=25&q=bob", nil)
	rec := httptest.NewRecorder()
	router.ServeHTTP(rec, req)

	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200, body = %s", rec.Code, rec.Body.String())
	}
	if svc.offboardingParams.Page != 2 || svc.offboardingParams.PageSize != 25 || svc.offboardingParams.Query != "bob" {
		t.Fatalf("list params = %+v, want page=2 page_size=25 query=bob", svc.offboardingParams)
	}
	var body struct {
		Data directorysync.OffboardingCandidatePage `json:"data"`
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
		t.Fatalf("decode response: %v", err)
	}
	if body.Data.Page != 2 || body.Data.PageSize != 25 || body.Data.Total != 51 || len(body.Data.Items) != 1 {
		t.Fatalf("response page = %+v, want items/page/page_size/total", body.Data)
	}
}

func TestDirectoryHandlerListOffboardingCandidatesRejectsNonPositivePagination(t *testing.T) {
	tests := []string{
		"page=0",
		"page=-1",
		"page_size=0",
		"page_size=-1",
	}
	for _, query := range tests {
		t.Run(query, func(t *testing.T) {
			gin.SetMode(gin.TestMode)
			router := gin.New()
			router.GET("/api/v1/admin/directory/offboarding-candidates", NewDirectoryHandler(&fakeDirectoryService{}).ListOffboardingCandidates)

			req := httptest.NewRequest(http.MethodGet, "/api/v1/admin/directory/offboarding-candidates?"+query, nil)
			rec := httptest.NewRecorder()
			router.ServeHTTP(rec, req)

			if rec.Code != http.StatusBadRequest {
				t.Fatalf("status = %d, want 400 for %s, body = %s", rec.Code, query, rec.Body.String())
			}
		})
	}
}

func TestDirectoryHandlerListOffboardingCandidatesClampsPageSize(t *testing.T) {
	gin.SetMode(gin.TestMode)
	svc := &fakeDirectoryService{}
	router := gin.New()
	router.GET("/api/v1/admin/directory/offboarding-candidates", NewDirectoryHandler(svc).ListOffboardingCandidates)

	req := httptest.NewRequest(http.MethodGet, "/api/v1/admin/directory/offboarding-candidates?page_size=1000", nil)
	rec := httptest.NewRecorder()
	router.ServeHTTP(rec, req)

	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200, body = %s", rec.Code, rec.Body.String())
	}
	if svc.offboardingParams.PageSize != 100 {
		t.Fatalf("page size = %d, want clamp to 100", svc.offboardingParams.PageSize)
	}
}

func TestDirectoryHandlerDisableCandidate(t *testing.T) {
	gin.SetMode(gin.TestMode)
	svc := &fakeDirectoryService{}
	router := gin.New()
	h := NewDirectoryHandler(svc)
	router.POST("/api/v1/admin/directory/offboarding-candidates/:user_id/disable-relay-user", h.DisableRelayUser)

	body := bytes.NewBufferString(`{"source_id":1,"confirm_email":"bob@example.org","reason":"missing_from_latest_full_company_directory"}`)
	req := httptest.NewRequest(http.MethodPost, "/api/v1/admin/directory/offboarding-candidates/7/disable-relay-user", body)
	rec := httptest.NewRecorder()
	router.ServeHTTP(rec, req)

	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d, body = %s", rec.Code, rec.Body.String())
	}
	if svc.disableReq.SourceID != 1 || svc.disableReq.UserID != 7 || svc.disableReq.ConfirmEmail != "bob@example.org" {
		t.Fatalf("disable request = %+v", svc.disableReq)
	}
}

func TestDirectoryHandlerDisableCandidateUsesCurrentSourceByDefault(t *testing.T) {
	gin.SetMode(gin.TestMode)
	svc := &fakeDirectoryService{}
	router := gin.New()
	h := NewDirectoryHandler(svc)
	router.POST("/api/v1/admin/directory/offboarding-candidates/:user_id/disable-relay-user", h.DisableRelayUser)

	body := bytes.NewBufferString(`{"confirm_email":"bob@example.org","reason":"missing_from_latest_full_company_directory"}`)
	req := httptest.NewRequest(http.MethodPost, "/api/v1/admin/directory/offboarding-candidates/7/disable-relay-user", body)
	rec := httptest.NewRecorder()
	router.ServeHTTP(rec, req)

	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d, body = %s", rec.Code, rec.Body.String())
	}
	if svc.disableReq.SourceID != 0 || svc.disableReq.UserID != 7 || svc.disableReq.ConfirmEmail != "bob@example.org" {
		t.Fatalf("disable request = %+v", svc.disableReq)
	}
}

func TestDirectoryHandlerListOffboardingWhitelistReturnsRequestedPage(t *testing.T) {
	gin.SetMode(gin.TestMode)
	svc := &fakeDirectoryService{whitelistPage: &directorysync.OffboardingWhitelistPage{
		Items: []directorysync.OffboardingWhitelistEntry{{UserID: 11, Username: "carol", Email: "carol@example.com"}},
		Page:  2, PageSize: 25, Total: 51,
	}}
	router := gin.New()
	router.GET("/api/v1/admin/directory/offboarding-whitelist", NewDirectoryHandler(svc).ListOffboardingWhitelist)

	req := httptest.NewRequest(http.MethodGet, "/api/v1/admin/directory/offboarding-whitelist?page=2&page_size=25&q=advisor", nil)
	rec := httptest.NewRecorder()
	router.ServeHTTP(rec, req)

	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d, body = %s", rec.Code, rec.Body.String())
	}
	if svc.whitelistParams.Page != 2 || svc.whitelistParams.PageSize != 25 || svc.whitelistParams.Query != "advisor" {
		t.Fatalf("whitelist params = %+v, want page=2 page_size=25 query=advisor", svc.whitelistParams)
	}
}

func TestDirectoryHandlerListOffboardingWhitelistRejectsNonPositivePagination(t *testing.T) {
	for _, query := range []string{"page=0", "page=-1", "page_size=0", "page_size=-1"} {
		t.Run(query, func(t *testing.T) {
			gin.SetMode(gin.TestMode)
			router := gin.New()
			router.GET("/api/v1/admin/directory/offboarding-whitelist", NewDirectoryHandler(&fakeDirectoryService{}).ListOffboardingWhitelist)

			req := httptest.NewRequest(http.MethodGet, "/api/v1/admin/directory/offboarding-whitelist?"+query, nil)
			rec := httptest.NewRecorder()
			router.ServeHTTP(rec, req)

			if rec.Code != http.StatusBadRequest {
				t.Fatalf("status = %d, want 400 for %s", rec.Code, query)
			}
		})
	}
}

func TestDirectoryHandlerAddOffboardingWhitelist(t *testing.T) {
	gin.SetMode(gin.TestMode)
	svc := &fakeDirectoryService{}
	router := gin.New()
	router.POST("/api/v1/admin/directory/offboarding-whitelist/:user_id", NewDirectoryHandler(svc).AddOffboardingWhitelist)

	req := httptest.NewRequest(http.MethodPost, "/api/v1/admin/directory/offboarding-whitelist/11", bytes.NewBufferString(`{"reason":"  external advisor  "}`))
	rec := httptest.NewRecorder()
	router.ServeHTTP(rec, req)

	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d, body = %s", rec.Code, rec.Body.String())
	}
	if svc.whitelistAddReq.UserID != 11 || svc.whitelistAddReq.Reason != "  external advisor  " {
		t.Fatalf("add request = %+v, want user 11 with the raw reason", svc.whitelistAddReq)
	}
}

func TestDirectoryHandlerAddOffboardingWhitelistRejectsBlankReason(t *testing.T) {
	for _, body := range []string{`{}`, `{"reason":""}`, `{"reason":"   "}`} {
		t.Run(body, func(t *testing.T) {
			gin.SetMode(gin.TestMode)
			svc := &fakeDirectoryService{}
			router := gin.New()
			router.POST("/api/v1/admin/directory/offboarding-whitelist/:user_id", NewDirectoryHandler(svc).AddOffboardingWhitelist)

			req := httptest.NewRequest(http.MethodPost, "/api/v1/admin/directory/offboarding-whitelist/11", bytes.NewBufferString(body))
			rec := httptest.NewRecorder()
			router.ServeHTTP(rec, req)

			if rec.Code != http.StatusBadRequest {
				t.Fatalf("status = %d, want 400 for %s", rec.Code, body)
			}
			if svc.whitelistAddReq.UserID != 0 {
				t.Fatalf("service must not be called for a blank reason")
			}
		})
	}
}

func TestDirectoryHandlerAddOffboardingWhitelistRejectsBadUserID(t *testing.T) {
	gin.SetMode(gin.TestMode)
	svc := &fakeDirectoryService{}
	router := gin.New()
	router.POST("/api/v1/admin/directory/offboarding-whitelist/:user_id", NewDirectoryHandler(svc).AddOffboardingWhitelist)

	req := httptest.NewRequest(http.MethodPost, "/api/v1/admin/directory/offboarding-whitelist/not-a-number", bytes.NewBufferString(`{"reason":"why"}`))
	rec := httptest.NewRecorder()
	router.ServeHTTP(rec, req)

	if rec.Code != http.StatusBadRequest {
		t.Fatalf("status = %d, want 400", rec.Code)
	}
}

func TestDirectoryHandlerAddOffboardingWhitelistMapsServiceErrors(t *testing.T) {
	cases := []struct {
		name string
		err  error
		want int
	}{
		{"conflict", &directorysync.ConflictError{Message: "already whitelisted"}, http.StatusConflict},
		{"validation", &directorysync.ValidationError{Message: "bad"}, http.StatusUnprocessableEntity},
		{"not found", &ent.NotFoundError{}, http.StatusNotFound},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			gin.SetMode(gin.TestMode)
			svc := &fakeDirectoryService{whitelistAddErr: tc.err}
			router := gin.New()
			router.POST("/api/v1/admin/directory/offboarding-whitelist/:user_id", NewDirectoryHandler(svc).AddOffboardingWhitelist)

			req := httptest.NewRequest(http.MethodPost, "/api/v1/admin/directory/offboarding-whitelist/11", bytes.NewBufferString(`{"reason":"why"}`))
			rec := httptest.NewRecorder()
			router.ServeHTTP(rec, req)

			if rec.Code != tc.want {
				t.Fatalf("status = %d, want %d, body = %s", rec.Code, tc.want, rec.Body.String())
			}
		})
	}
}

func TestDirectoryHandlerRemoveOffboardingWhitelist(t *testing.T) {
	gin.SetMode(gin.TestMode)
	svc := &fakeDirectoryService{}
	router := gin.New()
	router.DELETE("/api/v1/admin/directory/offboarding-whitelist/:user_id", NewDirectoryHandler(svc).RemoveOffboardingWhitelist)

	req := httptest.NewRequest(http.MethodDelete, "/api/v1/admin/directory/offboarding-whitelist/11", nil)
	rec := httptest.NewRecorder()
	router.ServeHTTP(rec, req)

	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d, body = %s", rec.Code, rec.Body.String())
	}
	if svc.whitelistRemoved != 11 {
		t.Fatalf("removed user = %d, want 11", svc.whitelistRemoved)
	}
}

func TestDirectoryHandlerRemoveOffboardingWhitelistRejectsBadUserID(t *testing.T) {
	gin.SetMode(gin.TestMode)
	svc := &fakeDirectoryService{}
	router := gin.New()
	router.DELETE("/api/v1/admin/directory/offboarding-whitelist/:user_id", NewDirectoryHandler(svc).RemoveOffboardingWhitelist)

	req := httptest.NewRequest(http.MethodDelete, "/api/v1/admin/directory/offboarding-whitelist/zero", nil)
	rec := httptest.NewRecorder()
	router.ServeHTTP(rec, req)

	if rec.Code != http.StatusBadRequest {
		t.Fatalf("status = %d, want 400", rec.Code)
	}
	if svc.whitelistRemoved != 0 {
		t.Fatalf("service must not be called for an invalid user id")
	}
}

func TestDirectoryHandlerRestoreOffboardingCandidatePassesOperator(t *testing.T) {
	gin.SetMode(gin.TestMode)
	svc := &fakeDirectoryService{}
	router := gin.New()
	router.Use(func(c *gin.Context) {
		c.Set(auth.ContextKeyUser, &auth.UserContext{UserID: 10002, Username: "admin", Role: "admin"})
		c.Next()
	})
	router.POST("/api/v1/admin/directory/offboarding-candidates/:user_id/restore", NewDirectoryHandler(svc).RestoreOffboardingCandidate)

	req := httptest.NewRequest(http.MethodPost, "/api/v1/admin/directory/offboarding-candidates/7/restore", nil)
	rec := httptest.NewRecorder()
	router.ServeHTTP(rec, req)

	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d, body = %s", rec.Code, rec.Body.String())
	}
	if svc.restoreReq.UserID != 7 || svc.restoreReq.RestoredByUserID != 10002 {
		t.Fatalf("restore request = %+v, want user 7 by 10002", svc.restoreReq)
	}
}

func TestDirectoryRestoreRouteRejectsNonAdmin(t *testing.T) {
	gin.SetMode(gin.TestMode)
	svc := &fakeDirectoryService{}
	router := gin.New()
	group := router.Group("/api/v1/admin/directory")
	group.Use(func(c *gin.Context) {
		c.Set(auth.ContextKeyUser, &auth.UserContext{UserID: 5, Username: "member", Role: "member"})
		c.Next()
	})
	group.Use(auth.RequireAdmin())
	RegisterDirectoryRoutes(group, NewDirectoryHandler(svc))

	req := httptest.NewRequest(http.MethodPost, "/api/v1/admin/directory/offboarding-candidates/7/restore", nil)
	rec := httptest.NewRecorder()
	router.ServeHTTP(rec, req)

	if rec.Code != http.StatusForbidden {
		t.Fatalf("status = %d, want 403, body = %s", rec.Code, rec.Body.String())
	}
	if svc.restoreReq.UserID != 0 {
		t.Fatal("service must not be called for a non-admin caller")
	}
}

func TestDirectoryHandlerListDisabledOffboarding(t *testing.T) {
	gin.SetMode(gin.TestMode)
	svc := &fakeDirectoryService{}
	router := gin.New()
	router.GET("/api/v1/admin/directory/offboarding-disabled", NewDirectoryHandler(svc).ListDisabledOffboarding)

	req := httptest.NewRequest(http.MethodGet, "/api/v1/admin/directory/offboarding-disabled?q=dave&page=2&page_size=5", nil)
	rec := httptest.NewRecorder()
	router.ServeHTTP(rec, req)

	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d, body = %s", rec.Code, rec.Body.String())
	}
	if svc.disabledParams.Query != "dave" || svc.disabledParams.Page != 2 || svc.disabledParams.PageSize != 5 {
		t.Fatalf("list params = %+v, want q=dave page=2 page_size=5", svc.disabledParams)
	}
}
