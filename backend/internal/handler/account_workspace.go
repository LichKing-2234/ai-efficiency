package handler

import (
	"errors"
	"net/http"
	"strconv"
	"strings"
	"time"

	"github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/pkg"
	"github.com/ai-efficiency/backend/internal/relayplanning"
	"github.com/gin-gonic/gin"
)

func registerAccountWorkspaceRoutes(routes *gin.RouterGroup, service *relayplanning.Service, admin bool) {
	routes.GET("/accounts", func(c *gin.Context) {
		actor := auth.GetUserContext(c)
		if actor == nil {
			pkg.Error(c, http.StatusUnauthorized, "authentication required")
			return
		}
		providerID, _ := strconv.Atoi(strings.TrimSpace(c.Query("provider_id")))
		page, _ := strconv.Atoi(strings.TrimSpace(c.Query("page")))
		pageSize, _ := strconv.Atoi(strings.TrimSpace(c.Query("page_size")))
		result, err := service.SearchAccountWorkspace(c.Request.Context(), actor.UserID, admin, relayplanning.AccountWorkspaceSearchRequest{
			ProviderID: providerID, Platform: c.Query("platform"), Type: c.Query("type"),
			Status: c.Query("status"), Query: c.Query("q"), Page: page, PageSize: pageSize,
		})
		if err != nil {
			writeAccountWorkspaceError(c, err)
			return
		}
		c.Header("Cache-Control", "no-store")
		pkg.Success(c, result)
	})

	routes.GET("/operations", func(c *gin.Context) {
		actor := auth.GetUserContext(c)
		if actor == nil {
			pkg.Error(c, http.StatusUnauthorized, "authentication required")
			return
		}
		keys, err := service.PendingAccountBindings(c.Request.Context(), actor.UserID)
		if err != nil {
			writeAccountWorkspaceError(c, err)
			return
		}
		c.Header("Cache-Control", "no-store")
		pkg.Success(c, keys)
	})
	routes.GET("/operations/:operation_key", func(c *gin.Context) {
		actor := auth.GetUserContext(c)
		if actor == nil {
			pkg.Error(c, http.StatusUnauthorized, "authentication required")
			return
		}
		result, err := service.AccountBindingStatus(c.Request.Context(), actor.UserID, admin, c.Param("operation_key"))
		if err != nil {
			writeAccountWorkspaceError(c, err)
			return
		}
		c.Header("Cache-Control", "no-store")
		pkg.Success(c, result)
	})

	routes.POST("/accounts/:account_id/binding/preview", func(c *gin.Context) {
		actor := auth.GetUserContext(c)
		if actor == nil {
			pkg.Error(c, http.StatusUnauthorized, "authentication required")
			return
		}
		accountID, err := strconv.ParseInt(c.Param("account_id"), 10, 64)
		if err != nil || accountID <= 0 {
			pkg.Error(c, http.StatusBadRequest, "valid Relay account is required")
			return
		}
		var input struct {
			ProviderID int     `json:"provider_id"`
			GroupIDs   []int64 `json:"group_ids"`
		}
		if !decodeRepresentativeAccountJSON(c, &input) {
			return
		}
		result, err := service.PreviewAccountBinding(c.Request.Context(), actor.UserID, admin, relayplanning.AccountBindingPreviewRequest{
			ProviderID: input.ProviderID, AccountID: accountID, GroupIDs: input.GroupIDs,
		})
		if err != nil {
			writeAccountWorkspaceError(c, err)
			return
		}
		c.Header("Cache-Control", "no-store")
		pkg.Success(c, result)
	})

	routes.POST("/accounts/:account_id/binding/confirm", func(c *gin.Context) {
		actor := auth.GetUserContext(c)
		if actor == nil {
			pkg.Error(c, http.StatusUnauthorized, "authentication required")
			return
		}
		accountID, err := strconv.ParseInt(c.Param("account_id"), 10, 64)
		if err != nil || accountID <= 0 {
			pkg.Error(c, http.StatusBadRequest, "valid Relay account is required")
			return
		}
		var input struct {
			ProviderID          int       `json:"provider_id"`
			GroupIDs            []int64   `json:"group_ids"`
			ExpectedFingerprint string    `json:"expected_fingerprint"`
			ExpectedRevision    string    `json:"expected_revision"`
			OperationKey        string    `json:"operation_key"`
			ExpiresAt           time.Time `json:"expires_at"`
		}
		if !decodeRepresentativeAccountJSON(c, &input) {
			return
		}
		result, err := service.ApplyAccountBinding(c.Request.Context(), actor.UserID, admin, relayplanning.AccountBindingApplyRequest{
			ProviderID: input.ProviderID, AccountID: accountID, GroupIDs: input.GroupIDs,
			ExpectedFingerprint: input.ExpectedFingerprint, ExpectedRevision: input.ExpectedRevision,
			OperationKey: input.OperationKey, ExpiresAt: input.ExpiresAt,
			SessionIssuedAt: actor.AccessTokenIssuedAt, SessionExpiresAt: actor.AccessTokenExpiresAt,
		})
		if err != nil {
			writeAccountWorkspaceError(c, err)
			return
		}
		c.Header("Cache-Control", "no-store")
		pkg.Success(c, result)
	})
}

func writeAccountWorkspaceError(c *gin.Context, err error) {
	status := http.StatusUnprocessableEntity
	message := err.Error()
	switch {
	case errors.Is(err, relayplanning.ErrAccountBindingScope), errors.Is(err, relayplanning.ErrAccountBindingSession):
		status = http.StatusForbidden
	case errors.Is(err, relayplanning.ErrAccountBindingReview):
		status = http.StatusConflict
	case errors.Is(err, relayplanning.ErrAccountBindingSelection):
		status = http.StatusBadRequest
	case errors.Is(err, relayplanning.ErrAccountBindingUnavailable):
		status = http.StatusServiceUnavailable
	default:
		message = "unable to verify Relay account workspace facts"
	}
	pkg.Error(c, status, message)
}
