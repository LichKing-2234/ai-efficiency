package handler

import (
	"context"
	"errors"
	"net/http"
	"strconv"
	"time"

	"github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/middleware"
	"github.com/ai-efficiency/backend/internal/pkg"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/teamusage"
	"github.com/ai-efficiency/backend/internal/telemetry"
	"github.com/gin-gonic/gin"
	"go.uber.org/zap"
)

type poolUsageService interface {
	Options(context.Context, int) ([]teamusage.PoolOption, error)
	Ranking(context.Context, int, int64, teamusage.OverviewParams) (*teamusage.PoolRanking, error)
	Trend(context.Context, int, int64, int, teamusage.OverviewParams) ([]relay.PoolTrendPoint, error)
}
type poolUsageHandler struct {
	service poolUsageService
	logger  *zap.Logger
}

func poolActor(c *gin.Context) int {
	c.Header("Cache-Control", "private, no-store")
	actor := auth.GetUserContext(c)
	if actor == nil || actor.UserID <= 0 {
		pkg.Error(c, http.StatusUnauthorized, "unauthorized")
		return 0
	}
	return actor.UserID
}
func poolResult(c *gin.Context, value any, err error) {
	switch {
	case err == nil:
		pkg.Success(c, value)
	case middleware.AbortCanceledRead(c, err):
		return
	case errors.Is(err, teamusage.ErrPoolScopeDenied):
		pkg.Error(c, http.StatusForbidden, "pool_scope_denied")
	case errors.Is(err, teamusage.ErrPoolScopeTooLarge):
		pkg.Error(c, http.StatusUnprocessableEntity, "pool_scope_too_large")
	case errors.Is(err, teamusage.ErrInvalidOverviewParams), errors.Is(err, teamusage.ErrMemberSnapshotExpired):
		writeTeamUsageError(c, err)
	default:
		pkg.Error(c, http.StatusServiceUnavailable, "pool_usage_unavailable")
	}
}
func (h *poolUsageHandler) options(c *gin.Context) {
	actor := poolActor(c)
	if actor == 0 {
		return
	}
	items, err := h.service.Options(c.Request.Context(), actor)
	if items == nil {
		items = []teamusage.PoolOption{}
	}
	poolResult(c, gin.H{"items": items}, err)
}
func (h *poolUsageHandler) ranking(c *gin.Context) { h.usage(c, false) }
func (h *poolUsageHandler) trend(c *gin.Context)   { h.usage(c, true) }
func (h *poolUsageHandler) usage(c *gin.Context, trend bool) {
	actor := poolActor(c)
	if actor == 0 {
		return
	}
	query := c.Request.URL.Query()
	groupID, err := strconv.ParseInt(query.Get("group_id"), 10, 64)
	if len(query["group_id"]) != 1 || err != nil || groupID <= 0 {
		pkg.Error(c, http.StatusBadRequest, "invalid group_id")
		return
	}
	params, ok := parseUserUsageDashboardParams(c)
	if !ok {
		return
	}
	window := teamusage.OverviewParams(params)
	var id int
	if query.Has("user_id") {
		id, err = strconv.Atoi(query.Get("user_id"))
		if !trend || len(query["user_id"]) != 1 || err != nil || id <= 0 {
			pkg.Error(c, http.StatusBadRequest, "invalid user_id")
			return
		}
	}
	if h.logger != nil {
		defer h.logPoolRead(c, time.Now(), window, trend, id)
	}
	if trend {
		points, err := h.service.Trend(c.Request.Context(), actor, groupID, id, window)
		poolResult(c, gin.H{"items": points}, err)
		return
	}
	result, err := h.service.Ranking(c.Request.Context(), actor, groupID, window)
	poolResult(c, result, err)
}

// Correlate with http_request for timing and status. Never log query strings,
// dates, user or group identifiers, or the upstream error.
func (h *poolUsageHandler) logPoolRead(c *gin.Context, started time.Time, w teamusage.OverviewParams, trend bool, member int) {
	status := c.Writer.Status()
	if status != http.StatusServiceUnavailable && (status != http.StatusOK || time.Since(started) < 5*time.Second) {
		return
	}
	start, startErr := time.Parse(time.DateOnly, w.StartDate)
	end, endErr := time.Parse(time.DateOnly, w.EndDate)
	days := int(end.Sub(start)/(24*time.Hour)) + 1
	if startErr != nil || endErr != nil || days < 1 || days > 30 {
		return
	}
	kind := "ranking"
	if trend && member > 0 {
		kind = "member_trend"
	} else if trend {
		kind = "pool_trend"
	}
	h.logger.Info("pool_usage_read",
		zap.String("event", "pool_usage_read"),
		zap.String("request_id", telemetry.RequestID(c.Request.Context())),
		zap.String("read_kind", kind), zap.Int("window_days", days))
}
