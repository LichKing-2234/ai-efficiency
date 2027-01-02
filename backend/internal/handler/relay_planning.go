package handler

import (
	"errors"
	"io"
	"net/http"
	"strconv"
	"strings"

	appauth "github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/pkg"
	"github.com/ai-efficiency/backend/internal/relayplanning"
	"github.com/gin-gonic/gin"
)

// RelayPlanningHandler exposes the explicit admin-only department/group
// planning workflow. It deliberately keeps the HTTP layer thin; all relay
// mutations and allocation decisions live in relayplanning.Service.
type RelayPlanningHandler struct {
	service *relayplanning.Service
}

func NewRelayPlanningHandler(service *relayplanning.Service) *RelayPlanningHandler {
	return &RelayPlanningHandler{service: service}
}

func (h *RelayPlanningHandler) SearchUsers(c *gin.Context) {
	providerID, _ := strconv.Atoi(strings.TrimSpace(c.Query("provider_id")))
	page, _ := strconv.Atoi(strings.TrimSpace(c.Query("page")))
	pageSize, _ := strconv.Atoi(strings.TrimSpace(c.Query("page_size")))
	result, err := h.service.SearchUsers(c.Request.Context(), relayplanning.UserSearchRequest{
		ProviderID: providerID,
		Platform:   c.Query("platform"),
		Query:      c.Query("q"),
		Page:       page,
		PageSize:   pageSize,
	})
	if err != nil {
		pkg.Error(c, http.StatusUnprocessableEntity, err.Error())
		return
	}
	pkg.Success(c, result)
}

func (h *RelayPlanningHandler) SearchAccounts(c *gin.Context) {
	providerID, _ := strconv.Atoi(strings.TrimSpace(c.Query("provider_id")))
	page, _ := strconv.Atoi(strings.TrimSpace(c.Query("page")))
	pageSize, _ := strconv.Atoi(strings.TrimSpace(c.Query("page_size")))
	result, err := h.service.SearchAccounts(c.Request.Context(), relayplanning.AccountSearchRequest{ProviderID: providerID, Platform: c.Query("platform"), Query: c.Query("q"), Page: page, PageSize: pageSize})
	if err != nil {
		pkg.Error(c, http.StatusUnprocessableEntity, err.Error())
		return
	}
	pkg.Success(c, result)
}

func (h *RelayPlanningHandler) ListAccountConfigurations(c *gin.Context) {
	providerID, _ := strconv.Atoi(strings.TrimSpace(c.Query("provider_id")))
	baselineAccountID, _ := strconv.ParseInt(strings.TrimSpace(c.Query("baseline_account_id")), 10, 64)
	copyGroups, groupErr := strconv.ParseBool(c.DefaultQuery("copy_groups", "false"))
	groupsOnly, onlyErr := strconv.ParseBool(c.DefaultQuery("groups_only", "false"))
	if groupErr != nil || onlyErr != nil {
		pkg.Error(c, http.StatusBadRequest, "invalid group copy options")
		return
	}
	result, err := h.service.ListAccountConfigurations(c.Request.Context(), relayplanning.ListAccountConfigurationsRequest{
		ProviderID:        providerID,
		Platform:          c.Query("platform"),
		BaselineAccountID: baselineAccountID,
		IgnoreKeys:        ignoreKeysQuery(c),
		CopyGroups:        copyGroups,
		GroupsOnly:        groupsOnly,
	})
	if err != nil {
		writeAccountConfigurationError(c, err)
		return
	}
	pkg.Success(c, result)
}

// ignoreKeysQuery reads the per-operation ignore list. Repeated parameters and
// comma-separated values are both accepted so a caller can pass either form.
func ignoreKeysQuery(c *gin.Context) []string {
	var keys []string
	for _, value := range c.QueryArray("ignore_keys") {
		for _, key := range strings.Split(value, ",") {
			if key = strings.TrimSpace(key); key != "" {
				keys = append(keys, key)
			}
		}
	}
	return keys
}

func (h *RelayPlanningHandler) ApplyAccountConfiguration(c *gin.Context) {
	var req relayplanning.ApplyAccountConfigurationRequest
	if err := c.ShouldBindJSON(&req); err != nil {
		pkg.Error(c, http.StatusBadRequest, "invalid account configuration request")
		return
	}
	result, err := h.service.ApplyAccountConfiguration(c.Request.Context(), req)
	if err != nil {
		writeAccountConfigurationError(c, err)
		return
	}
	pkg.Success(c, result)
}

func writeAccountConfigurationError(c *gin.Context, err error) {
	status := http.StatusUnprocessableEntity
	if errors.Is(err, relayplanning.ErrAccountGroupReviewChanged) {
		status = http.StatusConflict
	}
	pkg.Error(c, status, err.Error())
}

func (h *RelayPlanningHandler) Preview(c *gin.Context) {
	var req relayplanning.PreviewRequest
	if err := c.ShouldBindJSON(&req); err != nil {
		pkg.Error(c, http.StatusBadRequest, "invalid planning request")
		return
	}
	req.ExistingMappingID = 0
	plan, err := h.service.Preview(c.Request.Context(), req)
	if err != nil {
		if writeRelayPlanningExistingMappingError(c, err) {
			return
		}
		pkg.Error(c, http.StatusUnprocessableEntity, err.Error())
		return
	}
	pkg.Success(c, plan)
}

func (h *RelayPlanningHandler) Execute(c *gin.Context) {
	var req relayplanning.ExecuteRequest
	if err := c.ShouldBindJSON(&req); err != nil {
		pkg.Error(c, http.StatusBadRequest, "invalid planning execution request")
		return
	}
	req.ExistingMappingID = 0
	if actor := appauth.GetUserContext(c); actor != nil {
		req.InitiatedByUserID = actor.UserID
		req.RequireCurrentAdmin = true
	}
	result, err := h.service.Execute(c.Request.Context(), req)
	if err != nil {
		writeRelayPlanningExecutionError(c, err)
		return
	}
	pkg.Success(c, result)
}

func (h *RelayPlanningHandler) ListMappings(c *gin.Context) {
	providerID, _ := strconv.Atoi(strings.TrimSpace(c.Query("provider_id")))
	summary := strings.EqualFold(strings.TrimSpace(c.Query("summary")), "true") || strings.TrimSpace(c.Query("summary")) == "1"
	refresh := strings.EqualFold(strings.TrimSpace(c.Query("refresh")), "true") || strings.TrimSpace(c.Query("refresh")) == "1"
	if refresh {
		h.service.RefreshProviderFacts(c.Request.Context(), providerID)
	}
	var (
		items []relayplanning.Mapping
		err   error
	)
	if summary {
		items, err = h.service.ListMappingSummaries(c.Request.Context(), providerID)
	} else {
		items, err = h.service.ListMappings(c.Request.Context(), providerID)
	}
	if err != nil {
		pkg.Error(c, http.StatusInternalServerError, err.Error())
		return
	}
	pkg.Success(c, gin.H{"items": items})
	if summary {
		// The summary response is already written; fill the provider-facts
		// cache in the background so the first full mapping or Replan click is
		// not the request that pays for Relay reads.
		h.service.WarmProviderFacts(c.Request.Context(), items)
	}
}

func (h *RelayPlanningHandler) WeekUsage(c *gin.Context) {
	providerID, err := strconv.Atoi(c.Query("provider_id"))
	if err != nil || providerID <= 0 {
		pkg.Error(c, http.StatusBadRequest, "provider_id is required")
		return
	}
	read := h.service.WeekUsage
	keyBy := c.Query("key_by")
	if keyBy == "user_id" {
		read = h.service.MemberWeekUsage
	} else if keyBy != "" {
		pkg.Error(c, http.StatusBadRequest, "unsupported week usage key")
		return
	}
	usage, err := read(c.Request.Context(), providerID)
	if err != nil {
		pkg.Error(c, http.StatusInternalServerError, err.Error())
		return
	}
	result := gin.H{"items": usage}
	if keyBy != "" {
		result["key_by"] = keyBy
	}
	pkg.Success(c, result)
}

func (h *RelayPlanningHandler) AuditLegacyMigration(c *gin.Context) {
	report, err := h.service.AuditLegacyOperations(c.Request.Context())
	if err != nil {
		pkg.Error(c, http.StatusInternalServerError, err.Error())
		return
	}
	pkg.Success(c, report)
}

func (h *RelayPlanningHandler) ApplyLegacyMigration(c *gin.Context) {
	actor := appauth.GetUserContext(c)
	if actor == nil || actor.UserID <= 0 {
		pkg.Error(c, http.StatusUnauthorized, "authenticated administrator is required")
		return
	}
	report, err := h.service.MigrateLegacyOperations(c.Request.Context(), relayplanning.LegacyMigrationRequest{Apply: true, InitiatedByUserID: actor.UserID})
	if err != nil {
		pkg.Error(c, http.StatusUnprocessableEntity, err.Error())
		return
	}
	pkg.Success(c, report)
}

func (h *RelayPlanningHandler) GetOperation(c *gin.Context) {
	id, err := strconv.Atoi(c.Param("operation_id"))
	if err != nil || id <= 0 {
		pkg.Error(c, http.StatusBadRequest, "invalid operation id")
		return
	}
	result, err := h.service.GetRelationshipOperation(c.Request.Context(), id)
	if err != nil {
		pkg.Error(c, http.StatusUnprocessableEntity, err.Error())
		return
	}
	pkg.Success(c, result)
}

func (h *RelayPlanningHandler) PreviewRecovery(c *gin.Context) {
	id, err := strconv.Atoi(c.Param("operation_id"))
	if err != nil || id <= 0 {
		pkg.Error(c, http.StatusBadRequest, "invalid operation id")
		return
	}
	var req struct {
		Direction relayplanning.RecoveryDirection `json:"direction"`
	}
	if err := c.ShouldBindJSON(&req); err != nil {
		pkg.Error(c, http.StatusBadRequest, "invalid recovery preview request")
		return
	}
	result, err := h.service.PreviewRecovery(c.Request.Context(), id, req.Direction)
	if err != nil {
		if writeMergeRelationshipError(c, err) {
			return
		}

		pkg.Error(c, http.StatusUnprocessableEntity, err.Error())
		return
	}
	pkg.Success(c, result)
}

func (h *RelayPlanningHandler) ConfirmRecovery(c *gin.Context) {
	id, err := strconv.Atoi(c.Param("operation_id"))
	if err != nil || id <= 0 {
		pkg.Error(c, http.StatusBadRequest, "invalid operation id")
		return
	}
	var req struct {
		Direction                       relayplanning.RecoveryDirection `json:"direction"`
		ExpectedBaselineRevisions       map[string]int64                `json:"expected_baseline_revisions"`
		ExpectedRelationshipFingerprint string                          `json:"expected_relationship_fingerprint"`
	}
	if err := c.ShouldBindJSON(&req); err != nil {
		pkg.Error(c, http.StatusBadRequest, "invalid recovery confirmation request")
		return
	}
	request := relayplanning.RecoveryConfirmRequest{OperationID: id, Direction: req.Direction, ExpectedBaselineRevisions: req.ExpectedBaselineRevisions, ExpectedRelationshipFingerprint: req.ExpectedRelationshipFingerprint}
	if actor := appauth.GetUserContext(c); actor != nil {
		request.InitiatedByUserID = actor.UserID
	}
	result, err := h.service.ConfirmRecovery(c.Request.Context(), request)
	if err != nil {
		if writeMergeRelationshipError(c, err) {
			return
		}

		var stale *relayplanning.StaleRecoveryError
		if errors.As(err, &stale) {
			pkg.ErrorWithDetails(c, http.StatusConflict, stale.Error(), gin.H{"error_code": "stale_recovery_preview", "reason": stale.Reason, "current_preview": stale.Current})
			return
		}
		var blocker *relayplanning.ExternalRecoveryBlockerError
		if errors.As(err, &blocker) {
			pkg.ErrorWithDetails(c, http.StatusConflict, blocker.Error(), gin.H{"error_code": "relationship_operation_blocked_external", "resource_type": blocker.ResourceType, "resource_id": blocker.ResourceID, "relationship": blocker.Relationship, "retryable": false})
			return
		}
		pkg.Error(c, http.StatusUnprocessableEntity, err.Error())
		return
	}
	pkg.Success(c, result)
}

func (h *RelayPlanningHandler) PreviewMappingRenewal(c *gin.Context) {
	id, err := strconv.Atoi(c.Param("id"))
	if err != nil || id <= 0 {
		pkg.Error(c, http.StatusBadRequest, "invalid mapping id")
		return
	}
	var req relayplanning.MappingRenewalPreviewRequest
	if err := c.ShouldBindJSON(&req); err != nil && err != io.EOF {
		pkg.Error(c, http.StatusBadRequest, "invalid mapping renewal preview request")
		return
	}
	preview, err := h.service.PreviewMappingRenewal(c.Request.Context(), id, req)
	if err != nil {
		pkg.Error(c, http.StatusUnprocessableEntity, err.Error())
		return
	}
	pkg.Success(c, preview)
}

func (h *RelayPlanningHandler) ExecuteMappingRenewal(c *gin.Context) {
	id, err := strconv.Atoi(c.Param("id"))
	if err != nil || id <= 0 {
		pkg.Error(c, http.StatusBadRequest, "invalid mapping id")
		return
	}
	var req relayplanning.MappingRenewalExecuteRequest
	if err := c.ShouldBindJSON(&req); err != nil {
		pkg.Error(c, http.StatusBadRequest, "invalid mapping renewal execution request")
		return
	}
	result, err := h.service.ExecuteMappingRenewal(c.Request.Context(), id, req)
	if err != nil {
		var stale *relayplanning.StaleMappingRenewalError
		if errors.As(err, &stale) {
			pkg.ErrorWithDetails(c, http.StatusConflict, stale.Error(), gin.H{
				"error_code":                        "stale_relay_plan",
				"expected_relationship_fingerprint": stale.ExpectedFingerprint,
				"current_relationship_fingerprint":  stale.CurrentFingerprint,
				"refreshed_preview":                 stale.RefreshedPreview,
				"differences":                       stale.Differences,
			})
			return
		}
		pkg.Error(c, http.StatusUnprocessableEntity, err.Error())
		return
	}
	pkg.Success(c, result)
}

func (h *RelayPlanningHandler) Rebind(c *gin.Context) {
	id, err := strconv.Atoi(c.Param("id"))
	if err != nil || id <= 0 {
		pkg.Error(c, http.StatusBadRequest, "invalid mapping id")
		return
	}
	var req struct {
		DepartmentID    string  `json:"department_id"`
		TemplateGroupID int64   `json:"template_group_id"`
		SourceGroupID   int64   `json:"source_group_id"`
		GroupIDs        []int64 `json:"group_ids"`
		Status          string  `json:"status"`
	}
	if err := c.ShouldBindJSON(&req); err != nil {
		pkg.Error(c, http.StatusBadRequest, "invalid rebind request")
		return
	}
	mapping, err := h.service.Rebind(c.Request.Context(), id, req.DepartmentID, req.TemplateGroupID, req.SourceGroupID, req.GroupIDs, req.Status)
	if err != nil {
		pkg.Error(c, http.StatusUnprocessableEntity, err.Error())
		return
	}
	pkg.Success(c, mapping)
}

func (h *RelayPlanningHandler) AdoptCurrentAccounts(c *gin.Context) {
	id, err := strconv.Atoi(c.Param("id"))
	if err != nil || id <= 0 {
		pkg.Error(c, http.StatusBadRequest, "invalid mapping id")
		return
	}
	mapping, err := h.service.AdoptCurrentAccounts(c.Request.Context(), id)
	if err != nil {
		pkg.Error(c, http.StatusUnprocessableEntity, err.Error())
		return
	}
	pkg.Success(c, mapping)
}

func (h *RelayPlanningHandler) SaveDesiredAccounts(c *gin.Context) {
	id, err := strconv.Atoi(c.Param("id"))
	if err != nil || id <= 0 {
		pkg.Error(c, http.StatusBadRequest, "invalid mapping id")
		return
	}
	var req struct {
		DesiredAccounts map[string][]relayplanning.AccountIntent `json:"desired_accounts"`
	}
	if err := c.ShouldBindJSON(&req); err != nil {
		pkg.Error(c, http.StatusBadRequest, "invalid desired account request")
		return
	}
	mapping, err := h.service.SaveDesiredAccounts(c.Request.Context(), id, req.DesiredAccounts)
	if err != nil {
		pkg.Error(c, http.StatusUnprocessableEntity, err.Error())
		return
	}
	pkg.Success(c, mapping)
}

func (h *RelayPlanningHandler) Replan(c *gin.Context) {
	id, err := strconv.Atoi(c.Param("id"))
	if err != nil || id <= 0 {
		pkg.Error(c, http.StatusBadRequest, "invalid mapping id")
		return
	}
	var req relayplanning.ReplanPreviewRequest
	if err := c.ShouldBindJSON(&req); err != nil && err != io.EOF {
		pkg.Error(c, http.StatusBadRequest, "invalid replan request")
		return
	}
	plan, err := h.service.PreviewReplan(c.Request.Context(), id, req)
	if err != nil {
		pkg.Error(c, http.StatusUnprocessableEntity, err.Error())
		return
	}
	pkg.Success(c, plan)
}

func (h *RelayPlanningHandler) ReplanExecute(c *gin.Context) {
	id, err := strconv.Atoi(c.Param("id"))
	if err != nil || id <= 0 {
		pkg.Error(c, http.StatusBadRequest, "invalid mapping id")
		return
	}
	var req relayplanning.ExecuteRequest
	if err := c.ShouldBindJSON(&req); err != nil {
		pkg.Error(c, http.StatusBadRequest, "invalid replan execution request")
		return
	}
	if req.ExistingMappingID == 0 {
		req.ExistingMappingID = id
	}
	if actor := appauth.GetUserContext(c); actor != nil {
		req.InitiatedByUserID = actor.UserID
		req.RequireCurrentAdmin = true
	}
	result, err := h.service.ExecuteReplan(c.Request.Context(), id, req)
	if err != nil {
		writeRelayPlanningExecutionError(c, err)
		return
	}
	pkg.Success(c, result)
}

func (h *RelayPlanningHandler) CancelReadOnlyFirstJoin(c *gin.Context) {
	id, err := strconv.Atoi(c.Param("operation_id"))
	actor := appauth.GetUserContext(c)
	if err != nil || id <= 0 || actor == nil {
		pkg.Error(c, http.StatusBadRequest, "invalid first-join operation")
		return
	}
	if err := h.service.CancelReadOnlyFirstJoin(c.Request.Context(), id, actor.UserID); err != nil {
		if errors.Is(err, relayplanning.ErrRepresentativeAccountScope) {
			pkg.Error(c, http.StatusForbidden, "admin access required")
			return
		}
		writeFirstJoinError(c, err)
		return
	}
	c.Status(http.StatusNoContent)
}

func writeMergeRelationshipError(c *gin.Context, err error) bool {
	var issue *relayplanning.MergeRelationshipError
	if !errors.As(err, &issue) {
		return false
	}
	pkg.ErrorWithDetails(c, http.StatusUnprocessableEntity, issue.Error(), gin.H{"error_code": "merge_relationship_changed", "mapping_id": issue.MappingID, "reason": issue.Reason, "member_id": issue.MemberID, "group_id": issue.GroupID})
	return true
}

func writeRelayPlanningExecutionError(c *gin.Context, err error) {
	if errors.Is(err, relayplanning.ErrRepresentativeAccountScope) {
		pkg.Error(c, http.StatusForbidden, "admin access required")
		return
	}
	if errors.Is(err, relayplanning.ErrFirstJoinAssigned) {
		pkg.Error(c, http.StatusConflict, err.Error())
		return
	}
	if writeMergeRelationshipError(c, err) {
		return
	}
	if writeRelayPlanningExistingMappingError(c, err) {
		return
	}
	var persistence *relayplanning.MappingPersistenceError
	if errors.As(err, &persistence) {
		pkg.ErrorWithDetails(c, http.StatusUnprocessableEntity, persistence.Error(), gin.H{
			"error_code": "mapping_persistence_failed",
			"retryable":  true,
			"mappings":   persistence.Results,
		})
		return
	}
	var activeOperation *relayplanning.ActiveRelationshipOperationError
	if errors.As(err, &activeOperation) {
		pkg.ErrorWithDetails(c, http.StatusConflict, activeOperation.Error(), gin.H{
			"error_code": "relationship_operation_active",
			"mapping_id": activeOperation.MappingID,
			"retryable":  false,
		})
		return
	}
	var stale *relayplanning.StalePlanError
	if errors.As(err, &stale) {
		pkg.ErrorWithDetails(c, http.StatusConflict, stale.Error(), gin.H{
			"error_code":                        "stale_relay_plan",
			"expected_relationship_fingerprint": stale.ExpectedFingerprint,
			"current_relationship_fingerprint":  stale.CurrentFingerprint,
			"refreshed_plan":                    stale.RefreshedPlan,
			"differences":                       stale.Differences,
		})
		return
	}
	var poolBlocked *relayplanning.AccountPoolBlockedError
	if errors.As(err, &poolBlocked) {
		pkg.ErrorWithDetails(c, http.StatusConflict, poolBlocked.Error(), gin.H{
			"error_code": "account_pool_blocked",
			"blockers":   poolBlocked.Blockers,
			"retryable":  false,
		})
		return
	}
	var legacy *relayplanning.LegacyOperationConflictError
	if errors.As(err, &legacy) {
		pkg.ErrorWithDetails(c, http.StatusConflict, legacy.Error(), gin.H{
			"error_code": "legacy_operation_conflict",
			"reason":     legacy.Reason,
			"retryable":  false,
		})
		return
	}
	pkg.Error(c, http.StatusUnprocessableEntity, err.Error())
}

func writeRelayPlanningExistingMappingError(c *gin.Context, err error) bool {
	var existing *relayplanning.ExistingMappingError
	if !errors.As(err, &existing) {
		return false
	}
	pkg.ErrorWithDetails(c, http.StatusConflict, existing.Error(), gin.H{
		"error_code": "existing_mapping",
		"mapping_id": existing.MappingID,
	})
	return true
}

func (h *RelayPlanningHandler) PreviewMappingRepair(c *gin.Context) {
	id, err := strconv.Atoi(c.Param("id"))
	if err != nil || id <= 0 {
		pkg.Error(c, http.StatusBadRequest, "方案编号无效")
		return
	}
	result, err := h.service.PreviewMappingRepair(c.Request.Context(), id)
	if err != nil {
		writeRepairError(c, err, false)
		return
	}
	pkg.Success(c, result)
}

func (h *RelayPlanningHandler) ExecuteMappingRepair(c *gin.Context) {
	id, err := strconv.Atoi(c.Param("id"))
	var req relayplanning.MappingRepairRequest
	if err != nil || id <= 0 || c.ShouldBindJSON(&req) != nil {
		pkg.Error(c, http.StatusBadRequest, "请核对方案和选中的修复项")
		return
	}
	actor := appauth.GetUserContext(c)
	if actor == nil || actor.UserID <= 0 {
		pkg.Error(c, http.StatusUnauthorized, "请重新登录")
		return
	}
	req.InitiatedByUserID = actor.UserID
	result, err := h.service.ExecuteMappingRepair(c.Request.Context(), id, req)
	if err != nil {
		writeRepairError(c, err, true)
		return
	}
	pkg.Success(c, result)
}

func writeRepairError(c *gin.Context, err error, executing bool) {
	var failedRead *relayplanning.InspectionReadError
	var active *relayplanning.ActiveRelationshipOperationError
	var legacy *relayplanning.LegacyOperationConflictError
	switch {
	case errors.Is(err, relayplanning.ErrStaleRepair):
		pkg.ErrorWithDetails(c, http.StatusConflict, relayplanning.ErrStaleRepair.Error(), gin.H{"error_code": "stale_relay_repair", "retryable": false})
	case errors.As(err, &active) || errors.As(err, &legacy):
		pkg.ErrorWithDetails(c, http.StatusConflict, "方案存在未完成的操作，请刷新并查看处理进度。", gin.H{"error_code": "active_operation", "retryable": false})
	case errors.Is(err, relayplanning.ErrInvalidRepair):
		pkg.Error(c, http.StatusBadRequest, relayplanning.ErrInvalidRepair.Error())
	case executing:
		pkg.Error(c, http.StatusUnprocessableEntity, "修复结果尚未确认，请刷新方案查看实际状态和未完成操作。")
	case errors.As(err, &failedRead):
		pkg.Error(c, http.StatusBadGateway, failedRead.Error())
	default:
		pkg.Error(c, http.StatusBadGateway, "暂时无法核对 Relay 订阅和 Key，请稍后重新查看。")
	}
}
