package handler

import (
	"context"
	"net/http"

	"github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/middleware"
	"github.com/ai-efficiency/backend/internal/pkg"
	"github.com/ai-efficiency/backend/internal/workitems"
	"github.com/gin-gonic/gin"
)

type workItemsCounter interface {
	BadgeCounts(ctx context.Context, userID int, admin bool) (*workitems.CountsResponse, error)
	Counts(ctx context.Context, userID int, admin bool) (*workitems.CountsResponse, error)
}

type WorkItemsHandler struct {
	counter workItemsCounter
}

func NewWorkItemsHandler(counter workItemsCounter) *WorkItemsHandler {
	return &WorkItemsHandler{counter: counter}
}

func RegisterWorkItemsRoutes(group *gin.RouterGroup, handler *WorkItemsHandler) {
	if handler == nil {
		return
	}
	workItemsGroup := group.Group("/work-items")
	workItemsGroup.GET("/counts", handler.Counts)
}

func (h *WorkItemsHandler) Counts(c *gin.Context) {
	uc := auth.GetUserContext(c)
	if uc == nil {
		pkg.Error(c, http.StatusUnauthorized, "unauthorized")
		return
	}
	read := h.counter.Counts
	switch c.Query("defer_ai_access") {
	case "true":
		read = h.counter.BadgeCounts
	case "", "false":
	default:
		pkg.Error(c, http.StatusBadRequest, "invalid defer_ai_access")
		return
	}
	resp, err := read(c.Request.Context(), uc.UserID, uc.Role == "admin")
	if err != nil {
		if middleware.AbortCanceledRead(c, err) {
			return
		}
		pkg.Error(c, http.StatusInternalServerError, err.Error())
		return
	}
	pkg.Success(c, resp)
}
