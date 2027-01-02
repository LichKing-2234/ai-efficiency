package handler

import (
	"errors"
	"net/http"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/internal/pkg"
	"github.com/ai-efficiency/backend/internal/relayplanning"
	"github.com/gin-gonic/gin"
)

func registerRepresentativeFirstJoinRoutes(routes *gin.RouterGroup, service *relayplanning.Service) {
	join := routes.Group("/groups/:group_id/plan/first-join")
	join.Use(func(c *gin.Context) { c.Header("Cache-Control", "no-store") })
	join.POST("/preview", func(c *gin.Context) {
		req, ok := representativeAccountPoolRequest(c)
		if !ok {
			return
		}
		var input struct {
			Query string `json:"query"`
		}
		if !decodeRepresentativeAccountJSONBounded(c, &input, 2<<10) {
			return
		}
		preview, err := service.PreviewFirstJoin(c.Request.Context(), req, input.Query)
		if err != nil {
			writeFirstJoinError(c, err)
			return
		}
		pkg.Success(c, preview)
	})
	join.POST("/confirm", func(c *gin.Context) {
		req, ok := representativeAccountPoolRequest(c)
		if !ok {
			return
		}
		var input struct {
			UserID       int    `json:"user_id"`
			Fingerprint  string `json:"fingerprint"`
			OperationKey string `json:"operation_key"`
		}
		if !decodeRepresentativeAccountJSONBounded(c, &input, 2<<10) {
			return
		}
		result, err := service.ConfirmFirstJoin(c.Request.Context(), req, input.UserID, input.Fingerprint, input.OperationKey)
		if errors.Is(err, relayplanning.ErrFirstJoinNotAdmitted) {
			pkg.Success(c, relayplanning.FirstJoinResult{OperationKey: input.OperationKey, Status: "not_admitted"})
			return
		}
		if err != nil {
			writeFirstJoinError(c, err)
			return
		}
		pkg.Success(c, result)
	})
	join.GET("/operations/:operation_key", func(c *gin.Context) {
		req, ok := representativeAccountPoolRequest(c)
		if !ok {
			return
		}
		result, err := service.FirstJoinReceipt(c.Request.Context(), req, c.Param("operation_key"))
		if err != nil {
			writeFirstJoinError(c, err)
			return
		}
		pkg.Success(c, result)
	})
}

func writeFirstJoinError(c *gin.Context, err error) {
	var busy *relayplanning.ActiveRelationshipOperationError
	switch {
	case errors.Is(err, relayplanning.ErrFirstJoinDisabled):
		pkg.Error(c, http.StatusServiceUnavailable, err.Error())
	case errors.Is(err, relayplanning.ErrFirstJoinInvalid):
		pkg.Error(c, http.StatusBadRequest, err.Error())
	case errors.Is(err, relayplanning.ErrRepresentativeAccountScope), errors.Is(err, relayplanning.ErrFirstJoinUnavailable),
		errors.Is(err, relayplanning.ErrFirstJoinAssigned), ent.IsNotFound(err):
		pkg.Error(c, http.StatusNotFound, "No matching employee or operation is available")
	case errors.Is(err, relayplanning.ErrFirstJoinChanged), errors.As(err, &busy):
		pkg.Error(c, http.StatusConflict, err.Error())
	default:
		writeRepresentativePlanningError(c, err)
	}
}
