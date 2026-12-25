package handler

import (
	"context"
	"errors"
	"net/http"

	"github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/pkg"
	"github.com/ai-efficiency/backend/internal/teamusage"
	"github.com/gin-gonic/gin"
)

func peerOverviewHandler[T teamusage.PeerUsageRow | teamusage.PeerCreditRow](read func(context.Context, int, teamusage.OverviewParams) ([]T, error)) gin.HandlerFunc {
	return func(c *gin.Context) {
		c.Header("Cache-Control", "private, no-store")
		actor := auth.GetUserContext(c)
		if actor == nil {
			pkg.Error(c, http.StatusUnauthorized, "unauthorized")
			return
		}
		params, ok := parseUserUsageDashboardParams(c)
		if !ok {
			return
		}
		items, err := read(c.Request.Context(), actor.UserID, teamusage.OverviewParams(params))
		switch {
		case err == nil:
			pkg.Success(c, gin.H{"items": items})
		case errors.Is(err, teamusage.ErrInvalidOverviewParams), errors.Is(err, teamusage.ErrMemberSnapshotExpired):
			writeTeamUsageError(c, err)
		case errors.Is(err, teamusage.ErrPeerScopeDenied):
			pkg.Error(c, http.StatusForbidden, "peer_scope_denied")
		case errors.Is(err, teamusage.ErrPeerScopeTooLarge):
			pkg.Error(c, http.StatusUnprocessableEntity, "peer_scope_too_large")
		default:
			pkg.Error(c, http.StatusServiceUnavailable, "peer_usage_unavailable")
		}
	}
}
