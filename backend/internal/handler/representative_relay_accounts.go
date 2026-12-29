package handler

import (
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"strconv"
	"time"

	"github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/pkg"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/relayplanning"
	"github.com/gin-gonic/gin"
	"go.uber.org/zap"
)

func registerRepresentativeAccountRoutes(routes *gin.RouterGroup, service *relayplanning.Service, logger *zap.Logger) {
	routes.GET("/navigation", func(c *gin.Context) {
		actor := auth.GetUserContext(c)
		if actor == nil {
			pkg.Error(c, http.StatusUnauthorized, "authentication required")
			return
		}
		c.Header("Cache-Control", "no-store")
		var groupsErr error
		if actor.Role != "admin" {
			groups, err := service.RepresentativeAccountGroups(c.Request.Context(), actor.UserID)
			groupsErr = err
			if err == nil && len(groups) > 0 {
				pkg.Success(c, gin.H{"has_groups": true})
				return
			}
		}
		pending, err := service.HasPendingRepresentativePoolOperations(c.Request.Context(), actor.UserID)
		if err != nil {
			writeRepresentativeAccountError(c, err)
			return
		}
		if !pending && groupsErr != nil {
			writeRepresentativeAccountError(c, groupsErr)
			return
		}
		pkg.Success(c, gin.H{"has_groups": false, "has_pending_operations": pending})
	})
	routes.GET("/options", func(c *gin.Context) {
		actor := auth.GetUserContext(c)
		if actor == nil {
			pkg.Error(c, http.StatusUnauthorized, "authentication required")
			return
		}
		groups, err := service.RepresentativeAccountGroups(c.Request.Context(), actor.UserID)
		if err != nil {
			writeRepresentativeAccountError(c, err)
			return
		}
		pkg.Success(c, groups)
	})
	routes.GET("/groups/:group_id", func(c *gin.Context) {
		req, ok := representativeAccountPoolRequest(c)
		if !ok {
			return
		}
		pool, err := service.RepresentativeAccountPool(c.Request.Context(), req)
		if err != nil {
			writeRepresentativeAccountError(c, err)
			return
		}
		pkg.Success(c, pool)
	})
	routes.GET("/groups/:group_id/plan", func(c *gin.Context) {
		req, ok := representativeAccountPoolRequest(c)
		if !ok {
			return
		}
		plan, err := service.RepresentativeGroupPlan(c.Request.Context(), req)
		if err != nil {
			writeRepresentativePlanningError(c, err)
			return
		}
		c.Header("Cache-Control", "no-store")
		pkg.Success(c, plan)
	})
	routes.POST("/groups/:group_id/plan/rename/preview", func(c *gin.Context) {
		req, ok := representativeAccountPoolRequest(c)
		if !ok {
			return
		}
		var input struct {
			Name string `json:"name"`
		}
		if !decodeRepresentativeAccountJSON(c, &input) {
			return
		}
		preview, err := service.PreviewRepresentativeGroupRename(c.Request.Context(), req, input.Name)
		if err != nil {
			writeRepresentativePlanningError(c, err)
			return
		}
		c.Header("Cache-Control", "no-store")
		pkg.Success(c, preview)
	})
	routes.POST("/groups/:group_id/plan/rename/confirm", func(c *gin.Context) {
		req, ok := representativeAccountPoolRequest(c)
		if !ok {
			return
		}
		var input struct {
			Name         string `json:"name"`
			Fingerprint  string `json:"fingerprint"`
			OperationKey string `json:"operation_key"`
		}
		if !decodeRepresentativeAccountJSON(c, &input) {
			return
		}
		result, err := service.ConfirmRepresentativeGroupRename(c.Request.Context(), req, input.Name, input.Fingerprint, input.OperationKey)
		if err != nil {
			writeRepresentativePlanningError(c, err)
			return
		}
		logger.Info("representative renamed Relay group", zap.Int("actor_id", req.ActorID),
			zap.Int("provider_id", req.ProviderID), zap.Int64("group_id", req.GroupID), zap.Int("operation_id", result.OperationID))
		c.Header("Cache-Control", "no-store")
		pkg.Success(c, result)
	})
	routes.GET("/groups/:group_id/accounts/:account_id", func(c *gin.Context) {
		req, ok := representativeAccountPoolRequest(c)
		if !ok {
			return
		}
		accountID, err := strconv.ParseInt(c.Param("account_id"), 10, 64)
		if err != nil || accountID <= 0 {
			pkg.Error(c, http.StatusBadRequest, "valid Relay account is required")
			return
		}
		detail, err := service.RepresentativeAccountDetail(c.Request.Context(), req, accountID)
		if err != nil {
			writeRepresentativeAccountError(c, err)
			return
		}
		pkg.Success(c, detail)
	})
	routes.POST("/groups/:group_id/accounts", func(c *gin.Context) {
		req, ok := representativeAccountPoolRequest(c)
		if !ok {
			return
		}
		var input struct {
			Name   string `json:"name"`
			APIKey string `json:"api_key"`
		}
		if !decodeRepresentativeAccountJSON(c, &input) {
			return
		}
		id, err := service.CreateRepresentativeAPIKeyAccount(c.Request.Context(), req, input.Name, input.APIKey)
		logger.Info("representative requested Relay account creation",
			zap.Int("actor_id", req.ActorID), zap.Int("provider_id", req.ProviderID), zap.Int64("group_id", req.GroupID),
			zap.Int64("account_id", id), zap.String("result", representativeWriteResult(err)))
		if err != nil {
			writeRepresentativeAccountError(c, err)
			return
		}
		c.Header("Cache-Control", "no-store")
		pkg.Success(c, gin.H{"account_id": id})
	})
	routes.POST("/groups/:group_id/accounts/batch", func(c *gin.Context) {
		req, ok := representativeAccountPoolRequest(c)
		if !ok {
			return
		}
		var input struct {
			Accounts []relayplanning.RepresentativeAPIKeyAccountInput `json:"accounts"`
		}
		if !decodeRepresentativeAccountJSONBounded(c, &input, 64<<10) {
			return
		}
		results, err := service.CreateRepresentativeAPIKeyAccounts(c.Request.Context(), req, input.Accounts)
		if err != nil {
			writeRepresentativeAccountError(c, err)
			return
		}
		ids := make([]int64, 0, len(results))
		statuses := make([]string, 0, len(results))
		for _, result := range results {
			if result.AccountID > 0 {
				ids = append(ids, result.AccountID)
			}
			statuses = append(statuses, result.Status)
		}
		logger.Info("representative requested batch Relay account creation",
			zap.Int("actor_id", req.ActorID), zap.Int("provider_id", req.ProviderID), zap.Int64("group_id", req.GroupID),
			zap.Int64s("verified_account_ids", ids), zap.Strings("results", statuses))
		c.Header("Cache-Control", "no-store")
		pkg.Success(c, results)
	})
	routes.PUT("/groups/:group_id/draft", func(c *gin.Context) {
		req, ok := representativeAccountPoolRequest(c)
		if !ok {
			return
		}
		var draft struct {
			Revision   time.Time `json:"revision"`
			AccountIDs []int64   `json:"account_ids"`
		}
		if !decodeRepresentativeAccountJSON(c, &draft) {
			return
		}
		err := service.SaveRepresentativeAccountDraft(c.Request.Context(), req, draft.Revision, draft.AccountIDs)
		if err != nil {
			writeRepresentativeAccountError(c, err)
			return
		}
		logger.Info("representative saved Relay account draft",
			zap.Int("actor_id", req.ActorID), zap.Int("provider_id", req.ProviderID),
			zap.Int64("group_id", req.GroupID), zap.Int64s("account_ids", draft.AccountIDs))
		c.Status(http.StatusNoContent)
	})
	routes.POST("/groups/:group_id/pool/preview", func(c *gin.Context) {
		req, ok := representativeAccountPoolRequest(c)
		if !ok {
			return
		}
		var input struct {
			Changes []relayplanning.RepresentativePoolChange `json:"changes"`
		}
		if !decodeRepresentativeAccountJSONBounded(c, &input, 64<<10) {
			return
		}
		preview, err := service.PreviewRepresentativePoolChange(c.Request.Context(), req, input.Changes)
		if err != nil {
			writeRepresentativePoolError(c, err)
			return
		}
		c.Header("Cache-Control", "no-store")
		pkg.Success(c, preview)
	})
	routes.POST("/groups/:group_id/pool/confirm", func(c *gin.Context) {
		req, ok := representativeAccountPoolRequest(c)
		if !ok {
			return
		}
		var input struct {
			Changes []relayplanning.RepresentativePoolChange `json:"changes"`
			Review  relayplanning.RepresentativePoolReview   `json:"review"`
		}
		if !decodeRepresentativeAccountJSONBounded(c, &input, 64<<10) {
			return
		}
		err := service.ConfirmRepresentativePoolChange(c.Request.Context(), req, input.Changes, input.Review)
		logger.Info("representative requested confirmation of a Relay account pool review",
			zap.Int("actor_id", req.ActorID), zap.Int("provider_id", req.ProviderID),
			zap.Int64("group_id", req.GroupID), zap.String("result", representativeWriteResult(err)))
		if err != nil {
			writeRepresentativePoolError(c, err)
			return
		}
		c.Header("Cache-Control", "no-store")
		c.Status(http.StatusNoContent)
	})
	routes.GET("/pool/operations", func(c *gin.Context) {
		actor := auth.GetUserContext(c)
		if actor == nil {
			pkg.Error(c, http.StatusUnauthorized, "authentication required")
			return
		}
		operations, err := service.ListPendingRepresentativePoolOperations(c.Request.Context(), actor.UserID)
		if err != nil {
			writeRepresentativePoolError(c, err)
			return
		}
		c.Header("Cache-Control", "no-store")
		pkg.Success(c, operations)
	})
	poolOperationStatus := func(c *gin.Context) {
		actor := auth.GetUserContext(c)
		if actor == nil {
			pkg.Error(c, http.StatusUnauthorized, "authentication required")
			return
		}
		status, err := service.RepresentativePoolOperationStatus(c.Request.Context(), actor.UserID, c.Param("operation_key"))
		if err != nil {
			writeRepresentativePoolError(c, err)
			return
		}
		c.Header("Cache-Control", "no-store")
		pkg.Success(c, gin.H{"status": status})
	}
	routes.GET("/pool/operations/:operation_key", poolOperationStatus)
	routes.GET("/groups/:group_id/pool/operations/:operation_key", poolOperationStatus)
}

func writeRepresentativePoolError(c *gin.Context, err error) {
	var scope *relayplanning.RepresentativePoolScopeError
	switch {
	case errors.As(err, &scope):
		ids := make([]string, 0, len(scope.GroupIDs))
		for _, id := range scope.GroupIDs {
			ids = append(ids, strconv.FormatInt(id, 10))
		}
		pkg.ErrorWithDetails(c, http.StatusForbidden, scope.Error(), gin.H{"reason": "group_scope", "group_ids": ids})
	case errors.Is(err, relay.ErrScopedPoolRejected), errors.Is(err, relayplanning.ErrRepresentativeAccountScope):
		pkg.ErrorWithDetails(c, http.StatusForbidden, "Relay account pool is outside your representative scope", gin.H{"reason": "scope"})
	case errors.Is(err, relay.ErrScopedPoolStale), errors.Is(err, relayplanning.ErrRepresentativePoolStale):
		pkg.ErrorWithDetails(c, http.StatusConflict, relayplanning.ErrRepresentativePoolStale.Error(), gin.H{"reason": "stale"})
	case errors.Is(err, relayplanning.ErrRepresentativePoolImpact):
		pkg.ErrorWithDetails(c, http.StatusConflict, relayplanning.ErrRepresentativePoolImpact.Error(), gin.H{"reason": "impact"})
	case errors.Is(err, relay.ErrScopedPoolSubscriptions), errors.Is(err, relayplanning.ErrRepresentativePoolMembers):
		pkg.ErrorWithDetails(c, http.StatusConflict, relayplanning.ErrRepresentativePoolMembers.Error(), gin.H{"reason": "last_account"})
	case errors.Is(err, relayplanning.ErrRepresentativePoolDelegation):
		pkg.ErrorWithDetails(c, http.StatusServiceUnavailable, err.Error(), gin.H{"reason": "administrator_review_required"})
	case errors.Is(err, relayplanning.ErrRepresentativePoolSession):
		pkg.ErrorWithDetails(c, http.StatusForbidden, err.Error(), gin.H{"reason": "session_revoked"})
	case errors.Is(err, relay.ErrAccountPoolAuthority):
		pkg.ErrorWithDetails(c, http.StatusServiceUnavailable, relay.ErrAccountPoolAuthority.Error(), gin.H{"reason": "authority"})
	case errors.Is(err, relay.ErrScopedAccountPoolUnavailable):
		pkg.ErrorWithDetails(c, http.StatusServiceUnavailable, relay.ErrScopedAccountPoolUnavailable.Error(), gin.H{"reason": "unavailable"})
	case errors.Is(err, relayplanning.ErrRepresentativePoolPending):
		pkg.ErrorWithDetails(c, http.StatusConflict, err.Error(), gin.H{"reason": "pending"})
	case errors.Is(err, relay.ErrScopedPoolNotCommitted):
		pkg.ErrorWithDetails(c, http.StatusServiceUnavailable, err.Error(), gin.H{"reason": "not_committed"})
	case errors.Is(err, relay.ErrUpstreamOutcomeUnknown):
		pkg.ErrorWithDetails(c, http.StatusBadGateway, "Relay account pool result is unverified", gin.H{"reason": "unverified"})
	default:
		writeRepresentativeAccountError(c, err)
	}
}

func decodeRepresentativeAccountJSON(c *gin.Context, dest any) bool {
	return decodeRepresentativeAccountJSONBounded(c, dest, 8192)
}

func decodeRepresentativeAccountJSONBounded(c *gin.Context, dest any, maxBytes int64) bool {
	decoder := json.NewDecoder(http.MaxBytesReader(c.Writer, c.Request.Body, maxBytes))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(dest); err != nil || decoder.Decode(new(any)) != io.EOF {
		pkg.Error(c, http.StatusBadRequest, "invalid Relay account request")
		return false
	}
	return true
}

func representativeWriteResult(err error) string {
	switch {
	case err == nil:
		return "verified"
	case errors.Is(err, relay.ErrUpstreamOutcomeUnknown):
		return "unverified"
	default:
		return "rejected"
	}
}

func representativeAccountPoolRequest(c *gin.Context) (relayplanning.RepresentativeAccountPoolRequest, bool) {
	actor := auth.GetUserContext(c)
	if actor == nil {
		pkg.Error(c, http.StatusUnauthorized, "authentication required")
		return relayplanning.RepresentativeAccountPoolRequest{}, false
	}
	provider, errProvider := strconv.Atoi(c.Query("provider_id"))
	group, errGroup := strconv.ParseInt(c.Param("group_id"), 10, 64)
	if errProvider != nil || errGroup != nil || provider <= 0 || group <= 0 {
		pkg.Error(c, http.StatusBadRequest, "valid Relay provider and group are required")
		return relayplanning.RepresentativeAccountPoolRequest{}, false
	}
	return relayplanning.RepresentativeAccountPoolRequest{
		ActorID: actor.UserID, ProviderID: provider, GroupID: group,
		AccessTokenIssuedAt: actor.AccessTokenIssuedAt, AccessTokenExpiresAt: actor.AccessTokenExpiresAt,
	}, true
}

func writeRepresentativeAccountError(c *gin.Context, err error) {
	switch {
	case errors.Is(err, relayplanning.ErrRepresentativeAccountScope):
		pkg.Error(c, http.StatusForbidden, relayplanning.ErrRepresentativeAccountScope.Error())
	case errors.Is(err, relayplanning.ErrRepresentativeAccountDraft):
		pkg.Error(c, http.StatusConflict, relayplanning.ErrRepresentativeAccountDraft.Error())
	case errors.Is(err, relayplanning.ErrRepresentativeAccountSelection):
		pkg.Error(c, http.StatusBadRequest, relayplanning.ErrRepresentativeAccountSelection.Error())
	case errors.Is(err, relayplanning.ErrRepresentativeAccountWriterUnavailable):
		pkg.Error(c, http.StatusServiceUnavailable, relayplanning.ErrRepresentativeAccountWriterUnavailable.Error())
	case errors.Is(err, relay.ErrScopedAccountWriteRejected):
		pkg.Error(c, http.StatusUnprocessableEntity, "Relay rejected this scoped account change")
	case errors.Is(err, relay.ErrUpstreamOutcomeUnknown):
		pkg.Error(c, http.StatusBadGateway, "Relay may have applied the change; refresh before trying again")
	default:
		pkg.Error(c, http.StatusBadGateway, "Relay account data is temporarily unavailable")
	}
}

func writeRepresentativePlanningError(c *gin.Context, err error) {
	var busy *relayplanning.ActiveRelationshipOperationError
	switch {
	case errors.Is(err, relayplanning.ErrRepresentativeRenameInvalid):
		pkg.Error(c, http.StatusBadRequest, relayplanning.ErrRepresentativeRenameInvalid.Error())
	case errors.As(err, &busy), errors.Is(err, relayplanning.ErrRepresentativeRenameUnavailable):
		pkg.Error(c, http.StatusConflict, relayplanning.ErrRepresentativeRenameUnavailable.Error())
	case errors.Is(err, relayplanning.ErrRepresentativeRenameChanged):
		pkg.Error(c, http.StatusConflict, relayplanning.ErrRepresentativeRenameChanged.Error())
	default:
		writeRepresentativeAccountError(c, err)
	}
}
