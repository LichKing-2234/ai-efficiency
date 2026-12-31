package handler

import (
	"context"
	"errors"
	"net/http"
	"net/url"
	"strings"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/connectoraccess"
	"github.com/ai-efficiency/backend/internal/personalusage"
	"github.com/ai-efficiency/backend/internal/pkg"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/gin-gonic/gin"
)

const agoraUsageTimezone = "Asia/Shanghai"

type agoraUsageReader interface {
	Dashboard(ctx context.Context, request personalusage.Request) (*personalusage.Snapshot, error)
	GroupQuotas(ctx context.Context, request personalusage.Request) (*personalusage.GroupQuotaResponse, error)
}

type agoraConnectorHandler struct {
	client *ent.Client
	grants *connectoraccess.Service
	usage  agoraUsageReader
	now    func() time.Time
	zone   *time.Location
}

func (h *agoraConnectorHandler) register(api, protected *gin.RouterGroup) {
	settings := protected.Group("/user/connections/agora")
	settings.GET("", h.grantStatus)
	settings.PUT("", h.issue)
	settings.DELETE("", h.revoke)
	reads := api.Group("/connectors/agora/me")
	reads.GET("", h.me)
	reads.GET("/usage", h.myUsage)
	reads.GET("/quotas", h.myQuotas)
}

func (h *agoraConnectorHandler) grantStatus(c *gin.Context) {
	c.Header("Cache-Control", "no-store")
	result, err := h.grants.Status(c.Request.Context(), auth.GetUserContext(c).UserID)
	if err != nil {
		writeAgoraError(c, err)
		return
	}
	pkg.Success(c, result)
}

func (h *agoraConnectorHandler) issue(c *gin.Context) {
	c.Header("Cache-Control", "no-store")
	result, err := h.grants.Issue(c.Request.Context(), auth.GetUserContext(c).UserID)
	if err != nil {
		writeAgoraError(c, err)
		return
	}
	pkg.Success(c, result)
}

func (h *agoraConnectorHandler) revoke(c *gin.Context) {
	c.Header("Cache-Control", "no-store")
	if err := connectoraccess.RevokeForUser(c.Request.Context(), h.client, auth.GetUserContext(c).UserID, h.now()); err != nil {
		writeAgoraError(c, err)
		return
	}
	c.Status(http.StatusNoContent)
}

func agoraCaller(c *gin.Context, grants *connectoraccess.Service) (connectoraccess.Identity, bool) {
	c.Header("Cache-Control", "no-store")
	headers := c.Request.Header.Values("Authorization")
	if len(headers) != 1 {
		writeAgoraError(c, connectoraccess.ErrInvalid)
		return connectoraccess.Identity{}, false
	}
	scheme, token, ok := strings.Cut(headers[0], " ")
	if !ok || !strings.EqualFold(scheme, "bearer") {
		writeAgoraError(c, connectoraccess.ErrInvalid)
		return connectoraccess.Identity{}, false
	}
	identity, err := grants.Authenticate(c.Request.Context(), token)
	if err != nil {
		writeAgoraError(c, err)
		return connectoraccess.Identity{}, false
	}
	return identity, true
}

func (h *agoraConnectorHandler) me(c *gin.Context) {
	identity, ok := agoraCaller(c, h.grants)
	if !ok {
		return
	}
	if c.Request.URL.RawQuery != "" {
		pkg.Error(c, http.StatusBadRequest, "invalid_request")
		return
	}
	pkg.Success(c, identity)
}

type agoraReportRange struct {
	Window    string `json:"window"`
	StartDate string `json:"start_date"`
	EndDate   string `json:"end_date"`
	Timezone  string `json:"timezone"`
}

func (h *agoraConnectorHandler) rangeRequest(c *gin.Context, userID int) (agoraReportRange, personalusage.Request, bool) {
	query, err := url.ParseQuery(c.Request.URL.RawQuery)
	if err != nil || len(query) > 1 || (len(query) == 1 && len(query["window"]) != 1) {
		pkg.Error(c, http.StatusBadRequest, "invalid_request")
		return agoraReportRange{}, personalusage.Request{}, false
	}
	window := query.Get("window")
	if len(query) == 0 {
		window = "7d"
	}
	today := h.now().In(h.zone)
	start, granularity, quotaWindow := today, "day", ""
	switch window {
	case "today":
		granularity = "hour"
	case "7d":
		start = today.AddDate(0, 0, -6)
	case "30d":
		start = today.AddDate(0, 0, -29)
	case "month":
		start = time.Date(today.Year(), today.Month(), 1, 0, 0, 0, 0, h.zone)
		quotaWindow = "monthly"
	default:
		pkg.Error(c, http.StatusBadRequest, "invalid_request")
		return agoraReportRange{}, personalusage.Request{}, false
	}
	reportRange := agoraReportRange{Window: window, StartDate: start.Format(time.DateOnly), EndDate: today.Format(time.DateOnly), Timezone: agoraUsageTimezone}
	request := personalusage.Request{UserID: userID, QuotaWindow: quotaWindow, Params: relay.UserUsageDashboardParams{
		StartDate: reportRange.StartDate, EndDate: reportRange.EndDate, Timezone: reportRange.Timezone, Granularity: granularity,
	}}
	return reportRange, request, true
}

type agoraUsageTotals struct {
	Requests      int64   `json:"requests"`
	TotalTokens   int64   `json:"total_tokens"`
	ActualCostUSD float64 `json:"actual_cost_usd"`
}

type agoraUsageReport struct {
	agoraReportRange
	Status    string            `json:"status"`
	Freshness string            `json:"freshness"`
	AsOf      *time.Time        `json:"as_of"`
	Totals    *agoraUsageTotals `json:"totals"`
}

func (h *agoraConnectorHandler) myUsage(c *gin.Context) {
	identity, ok := agoraCaller(c, h.grants)
	if !ok {
		return
	}
	reportRange, request, ok := h.rangeRequest(c, identity.UserID)
	if !ok {
		return
	}
	snapshot, err := h.usage.Dashboard(c.Request.Context(), request)
	if _, ok := agoraCaller(c, h.grants); !ok {
		return
	}
	if err != nil {
		writeAgoraError(c, err)
		return
	}
	result := agoraUsageReport{agoraReportRange: reportRange, Status: "unavailable", Freshness: "unknown"}
	switch {
	case !snapshot.Configured:
		result.Status = "unconfigured"
	case snapshot.SectionErrors["trend"] == "" && snapshot.UsageFreshness != nil &&
		snapshot.Range.StartDate == reportRange.StartDate && snapshot.Range.EndDate == reportRange.EndDate &&
		snapshot.Range.Granularity == request.Params.Granularity && snapshot.Range.Timezone == reportRange.Timezone:
		totals := &agoraUsageTotals{}
		for _, point := range snapshot.Trend {
			totals.Requests += point.Requests
			totals.TotalTokens += point.TotalTokens
			totals.ActualCostUSD += point.ActualCost
		}
		result.Status, result.Totals = "ok", totals
		result.AsOf = &snapshot.UsageFreshness.AsOf
		result.Freshness = agoraFreshness(result.AsOf, snapshot.UsageFreshness.CacheStatus)
	}
	pkg.Success(c, result)
}

type agoraQuotaGroup struct {
	GroupName   string     `json:"group_name,omitempty"`
	Platform    string     `json:"platform"`
	QuotaWindow string     `json:"quota_window"`
	UsedAmount  *float64   `json:"used_amount"`
	QuotaAmount *float64   `json:"quota_amount"`
	IsUnlimited bool       `json:"is_unlimited"`
	WindowStart *time.Time `json:"window_start"`
	ResetAt     *time.Time `json:"reset_at"`
}

type agoraQuotaReport struct {
	agoraReportRange
	Status    string            `json:"status"`
	Freshness string            `json:"freshness"`
	AsOf      *time.Time        `json:"as_of"`
	Unit      string            `json:"unit"`
	Groups    []agoraQuotaGroup `json:"groups"`
}

func (h *agoraConnectorHandler) myQuotas(c *gin.Context) {
	identity, ok := agoraCaller(c, h.grants)
	if !ok {
		return
	}
	reportRange, request, ok := h.rangeRequest(c, identity.UserID)
	if !ok {
		return
	}
	response, err := h.usage.GroupQuotas(c.Request.Context(), request)
	if _, ok := agoraCaller(c, h.grants); !ok {
		return
	}
	if err != nil {
		writeAgoraError(c, err)
		return
	}
	state, fresh := response.GroupQuotas, response.QuotaFreshness
	result := agoraQuotaReport{
		agoraReportRange: reportRange, Status: state.Status, AsOf: fresh.AsOf, Unit: state.UnitLabel,
		Freshness: agoraFreshness(fresh.AsOf, fresh.CacheStatus), Groups: make([]agoraQuotaGroup, 0, len(state.Groups)),
	}
	if state.Status == "empty" && fresh.AsOf == nil {
		result.Status = "unconfigured"
	}
	for _, item := range state.Groups {
		group := agoraQuotaGroup{Platform: item.Platform, UsedAmount: item.UsedAmount, QuotaAmount: item.QuotaAmount,
			IsUnlimited: item.IsUnlimited, WindowStart: item.WindowStart, ResetAt: item.ResetAt, QuotaWindow: "unknown"}
		if item.GroupName != item.GroupID {
			group.GroupName = item.GroupName
		}
		source := strings.Split(item.QuotaSource, "_")
		if item.QuotaSource == "api_key" {
			group.QuotaWindow = "api_key"
		} else if len(source) >= 2 && source[0] == "group" {
			switch source[1] {
			case "daily", "weekly", "monthly":
				group.QuotaWindow = source[1]
			}
		}
		result.Groups = append(result.Groups, group)
	}
	pkg.Success(c, result)
}

func agoraFreshness(asOf *time.Time, cache string) string {
	if asOf == nil || asOf.IsZero() {
		return "unknown"
	}
	if cache == "stale" {
		return "stale"
	}
	return "fresh"
}

func writeAgoraError(c *gin.Context, err error) {
	switch {
	case errors.Is(err, connectoraccess.ErrInvalid):
		pkg.Error(c, http.StatusUnauthorized, "invalid_credential")
	case errors.Is(err, connectoraccess.ErrDenied), errors.Is(err, relay.ErrUsageForbidden),
		errors.Is(err, relay.ErrUsageOriginIdentityMismatch), errors.Is(err, relay.ErrExtraVerificationRequired):
		pkg.Error(c, http.StatusForbidden, "access_denied")
	case errors.Is(err, connectoraccess.ErrConflict):
		pkg.Error(c, http.StatusConflict, "grant_changed")
	case errors.Is(err, relay.ErrUsageLoginRateLimited):
		pkg.Error(c, http.StatusTooManyRequests, "rate_limited")
	default:
		pkg.Error(c, http.StatusServiceUnavailable, "temporarily_unavailable")
	}
}
