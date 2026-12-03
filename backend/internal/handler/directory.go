package handler

import (
	"context"
	"errors"
	"net/http"
	"strconv"
	"strings"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/directorysync"
	"github.com/ai-efficiency/backend/internal/pkg"
	"github.com/gin-gonic/gin"
)

type DirectoryAdminService interface {
	ListSources(ctx context.Context) ([]*ent.DirectorySource, error)
	CreateSource(ctx context.Context, input directorysync.SourceInput) (*ent.DirectorySource, error)
	UpdateSource(ctx context.Context, id int, input directorysync.SourceInput) (*ent.DirectorySource, error)
	DeleteSource(ctx context.Context, id int) error
	ValidateSource(ctx context.Context, sourceID int) ([]directorysync.ValidationIssue, error)
	RunSource(ctx context.Context, sourceID int, mode, trigger string) (*ent.DirectorySyncRun, error)
	ExecuteRun(ctx context.Context, runID int) (*ent.DirectorySyncRun, error)
	GetRun(ctx context.Context, runID int) (*ent.DirectorySyncRun, error)
	ListRuns(ctx context.Context, request directorysync.RunListRequest) (directorysync.RunPage, error)
	ListDepartments(ctx context.Context, sourceID int, q string) ([]directorysync.DepartmentOption, error)
	ListMembers(ctx context.Context, sourceID int, q string) ([]*ent.DirectoryMember, error)
	ListOffboardingCandidates(ctx context.Context, params directorysync.OffboardingCandidateListParams) (*directorysync.OffboardingCandidatePage, error)
	CountOffboardingCandidates(ctx context.Context, sourceID int) (int, error)
	DisableRelayUserForCandidate(ctx context.Context, req directorysync.DisableCandidateRequest) (*ent.DirectoryOffboardingAction, error)
	RestoreRelayUserForCandidate(ctx context.Context, req directorysync.RestoreCandidateRequest) (*ent.DirectoryOffboardingAction, error)
	ListDisabledOffboarding(ctx context.Context, params directorysync.DisabledOffboardingListParams) (*directorysync.DisabledOffboardingPage, error)
	ListOffboardingWhitelist(ctx context.Context, params directorysync.OffboardingWhitelistListParams) (*directorysync.OffboardingWhitelistPage, error)
	AddOffboardingWhitelist(ctx context.Context, req directorysync.AddOffboardingWhitelistRequest) (*directorysync.OffboardingWhitelistEntry, error)
	RemoveOffboardingWhitelist(ctx context.Context, userID int) error
}

type DirectoryHandler struct {
	service DirectoryAdminService
}

func NewDirectoryHandler(service DirectoryAdminService) *DirectoryHandler {
	return &DirectoryHandler{service: service}
}

type directorySourceRequest struct {
	Name             string `json:"name"`
	Description      string `json:"description"`
	Scope            string `json:"scope"`
	Enabled          bool   `json:"enabled"`
	DSL              string `json:"dsl"`
	ScheduleEnabled  bool   `json:"schedule_enabled"`
	ScheduleInterval string `json:"schedule_interval"`
	ScheduleTimezone string `json:"schedule_timezone"`
}

type directoryRunRequest struct {
	Mode string `json:"mode"`
}

type disableRelayUserRequest struct {
	SourceID     int    `json:"source_id"`
	ConfirmEmail string `json:"confirm_email"`
	Reason       string `json:"reason"`
}

type addOffboardingWhitelistRequest struct {
	Reason string `json:"reason"`
}

func (h *DirectoryHandler) ListSources(c *gin.Context) {
	items, err := h.service.ListSources(c.Request.Context())
	if err != nil {
		writeDirectoryError(c, err)
		return
	}
	pkg.Success(c, gin.H{"items": items})
}

func (h *DirectoryHandler) CreateSource(c *gin.Context) {
	var req directorySourceRequest
	if err := c.ShouldBindJSON(&req); err != nil {
		pkg.Error(c, http.StatusBadRequest, "invalid request")
		return
	}
	source, err := h.service.CreateSource(c.Request.Context(), req.toInput())
	if err != nil {
		writeDirectoryError(c, err)
		return
	}
	pkg.Created(c, source)
}

func (h *DirectoryHandler) GetSource(c *gin.Context) {
	id, ok := directoryIDParam(c, "id")
	if !ok {
		return
	}
	sources, err := h.service.ListSources(c.Request.Context())
	if err != nil {
		writeDirectoryError(c, err)
		return
	}
	for _, source := range sources {
		if source.ID == id {
			pkg.Success(c, source)
			return
		}
	}
	pkg.Error(c, http.StatusNotFound, "directory source not found")
}

func (h *DirectoryHandler) UpdateSource(c *gin.Context) {
	id, ok := directoryIDParam(c, "id")
	if !ok {
		return
	}
	var req directorySourceRequest
	if err := c.ShouldBindJSON(&req); err != nil {
		pkg.Error(c, http.StatusBadRequest, "invalid request")
		return
	}
	source, err := h.service.UpdateSource(c.Request.Context(), id, req.toInput())
	if err != nil {
		writeDirectoryError(c, err)
		return
	}
	pkg.Success(c, source)
}

func (h *DirectoryHandler) DeleteSource(c *gin.Context) {
	id, ok := directoryIDParam(c, "id")
	if !ok {
		return
	}
	if err := h.service.DeleteSource(c.Request.Context(), id); err != nil {
		writeDirectoryError(c, err)
		return
	}
	pkg.Success(c, gin.H{"deleted": true})
}

func (h *DirectoryHandler) ValidateSource(c *gin.Context) {
	id, ok := directoryIDParam(c, "id")
	if !ok {
		return
	}
	issues, err := h.service.ValidateSource(c.Request.Context(), id)
	if err != nil {
		writeDirectoryError(c, err)
		return
	}
	pkg.Success(c, gin.H{"valid": len(issues) == 0, "issues": issues})
}

func (h *DirectoryHandler) PreviewSource(c *gin.Context) {
	id, ok := directoryIDParam(c, "id")
	if !ok {
		return
	}
	run, err := h.service.RunSource(c.Request.Context(), id, "preview", "manual")
	if err != nil {
		writeDirectoryError(c, err)
		return
	}
	h.executeRunAsync(run.ID)
	pkg.Created(c, run)
}

func (h *DirectoryHandler) StartRun(c *gin.Context) {
	id, ok := directoryIDParam(c, "id")
	if !ok {
		return
	}
	var req directoryRunRequest
	if c.Request.Body != nil {
		_ = c.ShouldBindJSON(&req)
	}
	mode := strings.TrimSpace(req.Mode)
	if mode == "" {
		mode = "apply"
	}
	run, err := h.service.RunSource(c.Request.Context(), id, mode, "manual")
	if err != nil {
		writeDirectoryError(c, err)
		return
	}
	h.executeRunAsync(run.ID)
	pkg.Created(c, run)
}

func (h *DirectoryHandler) executeRunAsync(runID int) {
	go func() {
		ctx, cancel := context.WithTimeout(context.Background(), 30*time.Minute)
		defer cancel()
		_, _ = h.service.ExecuteRun(ctx, runID)
	}()
}

func (h *DirectoryHandler) ListRuns(c *gin.Context) {
	id, ok := directoryIDParam(c, "id")
	if !ok {
		return
	}
	limit, err := strconv.Atoi(c.Query("limit"))
	if err != nil {
		limit = 0
	}
	offset, err := strconv.Atoi(c.Query("offset"))
	if err != nil {
		offset = 0
	}
	limit, offset = directorysync.NormalizeRunPage(limit, offset)
	page, err := h.service.ListRuns(c.Request.Context(), directorysync.RunListRequest{
		SourceID: id,
		Limit:    limit,
		Offset:   offset,
	})
	if err != nil {
		writeDirectoryError(c, err)
		return
	}
	pkg.Success(c, page)
}

func (h *DirectoryHandler) GetRun(c *gin.Context) {
	id, ok := directoryIDParam(c, "id")
	if !ok {
		return
	}
	run, err := h.service.GetRun(c.Request.Context(), id)
	if err != nil {
		writeDirectoryError(c, err)
		return
	}
	pkg.Success(c, run)
}

func (h *DirectoryHandler) ListDepartments(c *gin.Context) {
	sourceID, ok := directoryQueryID(c, "source_id")
	if !ok {
		return
	}
	items, err := h.service.ListDepartments(c.Request.Context(), sourceID, c.Query("q"))
	if err != nil {
		writeDirectoryError(c, err)
		return
	}
	pkg.Success(c, gin.H{"items": items})
}

func (h *DirectoryHandler) ListMembers(c *gin.Context) {
	sourceID, ok := directoryQueryID(c, "source_id")
	if !ok {
		return
	}
	items, err := h.service.ListMembers(c.Request.Context(), sourceID, c.Query("q"))
	if err != nil {
		writeDirectoryError(c, err)
		return
	}
	pkg.Success(c, gin.H{"items": items})
}

func (h *DirectoryHandler) ListOffboardingCandidates(c *gin.Context) {
	sourceID, ok := directoryOptionalQueryID(c, "source_id")
	if !ok {
		return
	}
	page, ok := directoryOptionalPositiveQueryInt(c, "page", 1, 0)
	if !ok {
		return
	}
	pageSize, ok := directoryOptionalPositiveQueryInt(c, "page_size", 20, 100)
	if !ok {
		return
	}
	result, err := h.service.ListOffboardingCandidates(c.Request.Context(), directorysync.OffboardingCandidateListParams{
		SourceID: sourceID,
		Query:    c.Query("q"),
		Page:     page,
		PageSize: pageSize,
	})
	if err != nil {
		writeDirectoryError(c, err)
		return
	}
	pkg.Success(c, result)
}

func (h *DirectoryHandler) DisableRelayUser(c *gin.Context) {
	userID, ok := directoryIDParam(c, "user_id")
	if !ok {
		return
	}
	var req disableRelayUserRequest
	if err := c.ShouldBindJSON(&req); err != nil {
		pkg.Error(c, http.StatusBadRequest, "invalid request")
		return
	}
	if strings.TrimSpace(req.ConfirmEmail) == "" {
		pkg.Error(c, http.StatusBadRequest, "confirm_email is required")
		return
	}
	performedBy := 0
	if uc := auth.GetUserContext(c); uc != nil {
		performedBy = uc.UserID
	}
	action, err := h.service.DisableRelayUserForCandidate(c.Request.Context(), directorysync.DisableCandidateRequest{
		SourceID:          req.SourceID,
		UserID:            userID,
		ConfirmEmail:      req.ConfirmEmail,
		Reason:            req.Reason,
		PerformedByUserID: performedBy,
	})
	if err != nil {
		writeDirectoryError(c, err)
		return
	}
	pkg.Success(c, action)
}

func (h *DirectoryHandler) RestoreOffboardingCandidate(c *gin.Context) {
	userID, ok := directoryIDParam(c, "user_id")
	if !ok {
		return
	}
	performedBy := 0
	if uc := auth.GetUserContext(c); uc != nil {
		performedBy = uc.UserID
	}
	action, err := h.service.RestoreRelayUserForCandidate(c.Request.Context(), directorysync.RestoreCandidateRequest{
		UserID:           userID,
		RestoredByUserID: performedBy,
	})
	if err != nil {
		writeDirectoryError(c, err)
		return
	}
	pkg.Success(c, action)
}

func (h *DirectoryHandler) ListDisabledOffboarding(c *gin.Context) {
	page, ok := directoryOptionalPositiveQueryInt(c, "page", 1, 0)
	if !ok {
		return
	}
	pageSize, ok := directoryOptionalPositiveQueryInt(c, "page_size", 20, 100)
	if !ok {
		return
	}
	result, err := h.service.ListDisabledOffboarding(c.Request.Context(), directorysync.DisabledOffboardingListParams{
		Query:    c.Query("q"),
		Page:     page,
		PageSize: pageSize,
	})
	if err != nil {
		writeDirectoryError(c, err)
		return
	}
	pkg.Success(c, result)
}

func (h *DirectoryHandler) ListOffboardingWhitelist(c *gin.Context) {
	page, ok := directoryOptionalPositiveQueryInt(c, "page", 1, 0)
	if !ok {
		return
	}
	pageSize, ok := directoryOptionalPositiveQueryInt(c, "page_size", 20, 100)
	if !ok {
		return
	}
	result, err := h.service.ListOffboardingWhitelist(c.Request.Context(), directorysync.OffboardingWhitelistListParams{
		Query:    c.Query("q"),
		Page:     page,
		PageSize: pageSize,
	})
	if err != nil {
		writeDirectoryError(c, err)
		return
	}
	pkg.Success(c, result)
}

func (h *DirectoryHandler) AddOffboardingWhitelist(c *gin.Context) {
	userID, ok := directoryIDParam(c, "user_id")
	if !ok {
		return
	}
	var req addOffboardingWhitelistRequest
	if err := c.ShouldBindJSON(&req); err != nil {
		pkg.Error(c, http.StatusBadRequest, "invalid request")
		return
	}
	if strings.TrimSpace(req.Reason) == "" {
		pkg.Error(c, http.StatusBadRequest, "reason is required")
		return
	}
	performedBy := 0
	if uc := auth.GetUserContext(c); uc != nil {
		performedBy = uc.UserID
	}
	entry, err := h.service.AddOffboardingWhitelist(c.Request.Context(), directorysync.AddOffboardingWhitelistRequest{
		UserID:        userID,
		Reason:        req.Reason,
		AddedByUserID: performedBy,
	})
	if err != nil {
		writeDirectoryError(c, err)
		return
	}
	pkg.Success(c, entry)
}

func (h *DirectoryHandler) RemoveOffboardingWhitelist(c *gin.Context) {
	userID, ok := directoryIDParam(c, "user_id")
	if !ok {
		return
	}
	if err := h.service.RemoveOffboardingWhitelist(c.Request.Context(), userID); err != nil {
		writeDirectoryError(c, err)
		return
	}
	pkg.Success(c, gin.H{"removed": true})
}

func (r directorySourceRequest) toInput() directorysync.SourceInput {
	return directorysync.SourceInput{
		Name:             r.Name,
		Description:      r.Description,
		Scope:            r.Scope,
		Enabled:          r.Enabled,
		DSL:              r.DSL,
		ScheduleEnabled:  r.ScheduleEnabled,
		ScheduleInterval: r.ScheduleInterval,
		ScheduleTimezone: r.ScheduleTimezone,
	}
}

func directoryIDParam(c *gin.Context, name string) (int, bool) {
	id, err := strconv.Atoi(c.Param(name))
	if err != nil || id <= 0 {
		pkg.Error(c, http.StatusBadRequest, "invalid "+name)
		return 0, false
	}
	return id, true
}

func directoryQueryID(c *gin.Context, name string) (int, bool) {
	id, err := strconv.Atoi(c.Query(name))
	if err != nil || id <= 0 {
		pkg.Error(c, http.StatusBadRequest, name+" is required")
		return 0, false
	}
	return id, true
}

func directoryOptionalQueryID(c *gin.Context, name string) (int, bool) {
	raw := strings.TrimSpace(c.Query(name))
	if raw == "" {
		return 0, true
	}
	id, err := strconv.Atoi(raw)
	if err != nil || id <= 0 {
		pkg.Error(c, http.StatusBadRequest, "invalid "+name)
		return 0, false
	}
	return id, true
}

func directoryOptionalPositiveQueryInt(c *gin.Context, name string, defaultValue, maxValue int) (int, bool) {
	raw := strings.TrimSpace(c.Query(name))
	if raw == "" {
		return defaultValue, true
	}
	value, err := strconv.Atoi(raw)
	if err != nil || value <= 0 {
		pkg.Error(c, http.StatusBadRequest, "invalid "+name)
		return 0, false
	}
	if maxValue > 0 && value > maxValue {
		value = maxValue
	}
	return value, true
}

func writeDirectoryError(c *gin.Context, err error) {
	var validation *directorysync.ValidationError
	var conflict *directorysync.ConflictError
	var upstream *directorysync.UpstreamError
	switch {
	case errors.As(err, &validation):
		pkg.Error(c, http.StatusUnprocessableEntity, validation.Error())
	case errors.As(err, &conflict):
		pkg.Error(c, http.StatusConflict, conflict.Error())
	case errors.As(err, &upstream):
		pkg.Error(c, http.StatusBadGateway, upstream.Error())
	case ent.IsNotFound(err):
		pkg.Error(c, http.StatusNotFound, "not found")
	default:
		pkg.Error(c, http.StatusInternalServerError, err.Error())
	}
}

func RegisterDirectoryRoutes(group *gin.RouterGroup, handler *DirectoryHandler) {
	group.GET("/sources", handler.ListSources)
	group.POST("/sources", handler.CreateSource)
	group.GET("/sources/:id", handler.GetSource)
	group.PUT("/sources/:id", handler.UpdateSource)
	group.DELETE("/sources/:id", handler.DeleteSource)
	group.POST("/sources/:id/validate", handler.ValidateSource)
	group.POST("/sources/:id/preview", handler.PreviewSource)
	group.POST("/sources/:id/runs", handler.StartRun)
	group.GET("/sources/:id/runs", handler.ListRuns)
	group.GET("/runs/:id", handler.GetRun)
	group.GET("/departments", handler.ListDepartments)
	group.GET("/members", handler.ListMembers)
	group.GET("/offboarding-candidates", handler.ListOffboardingCandidates)
	group.POST("/offboarding-candidates/:user_id/disable-relay-user", handler.DisableRelayUser)
	group.POST("/offboarding-candidates/:user_id/restore", handler.RestoreOffboardingCandidate)
	group.GET("/offboarding-disabled", handler.ListDisabledOffboarding)
	group.GET("/offboarding-whitelist", handler.ListOffboardingWhitelist)
	group.POST("/offboarding-whitelist/:user_id", handler.AddOffboardingWhitelist)
	group.DELETE("/offboarding-whitelist/:user_id", handler.RemoveOffboardingWhitelist)
}
