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
	"github.com/ai-efficiency/backend/internal/relayplanning"
	"github.com/gin-gonic/gin"
	"go.uber.org/zap"
)

func registerRepresentativeAccountRoutes(routes *gin.RouterGroup, service *relayplanning.Service, logger *zap.Logger) {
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
	routes.PUT("/groups/:group_id/draft", func(c *gin.Context) {
		req, ok := representativeAccountPoolRequest(c)
		if !ok {
			return
		}
		var draft struct {
			Revision   time.Time `json:"revision"`
			AccountIDs []int64   `json:"account_ids"`
		}
		decoder := json.NewDecoder(http.MaxBytesReader(c.Writer, c.Request.Body, 8192))
		decoder.DisallowUnknownFields()
		if err := decoder.Decode(&draft); err != nil || decoder.Decode(new(any)) != io.EOF {
			pkg.Error(c, http.StatusBadRequest, "invalid account draft")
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
	return relayplanning.RepresentativeAccountPoolRequest{ActorID: actor.UserID, ProviderID: provider, GroupID: group}, true
}

func writeRepresentativeAccountError(c *gin.Context, err error) {
	switch {
	case errors.Is(err, relayplanning.ErrRepresentativeAccountScope):
		pkg.Error(c, http.StatusForbidden, relayplanning.ErrRepresentativeAccountScope.Error())
	case errors.Is(err, relayplanning.ErrRepresentativeAccountDraft):
		pkg.Error(c, http.StatusConflict, relayplanning.ErrRepresentativeAccountDraft.Error())
	case errors.Is(err, relayplanning.ErrRepresentativeAccountSelection):
		pkg.Error(c, http.StatusBadRequest, relayplanning.ErrRepresentativeAccountSelection.Error())
	default:
		pkg.Error(c, http.StatusBadGateway, "Relay account data is temporarily unavailable")
	}
}
