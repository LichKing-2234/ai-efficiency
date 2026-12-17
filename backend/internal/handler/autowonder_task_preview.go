package handler

import (
	"net/http"
	"time"

	"github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/taskinference"
	"github.com/gin-gonic/gin"
)

type autoWonderTaskGrantRequest struct {
	Intent         string    `json:"intent"`
	ReviewCode     string    `json:"review_code"`
	BudgetMicros   int64     `json:"budget_micros"`
	ExpiresAt      time.Time `json:"expires_at"`
	Confirmed      bool      `json:"confirmed"`
	PreviewBinding string    `json:"preview_binding"`
}

type autoWonderGrantReview struct {
	request       autoWonderTaskGrantRequest
	grant         taskinference.GrantInput
	intentExpires time.Time
}

func (h *AutoWonderTaskHandler) Preview(c *gin.Context) {
	input, now, ok := h.resolveGrantReview(c, false)
	if !ok {
		return
	}
	h.respondGrantPreview(c, input, now)
}

func (h *AutoWonderTaskHandler) respondGrantPreview(c *gin.Context, input autoWonderGrantReview, now time.Time) {
	token, expires, err := h.previews.Sign(input.request.Intent, input.intentExpires, input.grant, now)
	if err != nil {
		taskInferenceError(c, http.StatusBadRequest, "INVALID_TASK_INTENT")
		return
	}
	grant := input.grant
	var subscriptionID *int64
	if grant.SubscriptionID > 0 {
		subscriptionID = &grant.SubscriptionID
	}
	c.Header("Cache-Control", "no-store")
	c.JSON(http.StatusOK, gin.H{
		"preview_binding": token, "preview_expires_at": expires, "root_dispatch": grant.RootDispatch,
		"provider_id": grant.ProviderID, "group_id": grant.GroupID, "key_id": grant.KeyID,
		"billing_bucket": grant.BillingBucket, "subscription_id": subscriptionID,
		"model": grant.Model, "protocol": grant.Protocol, "budget_micros": grant.BudgetMicros,
		"expires_at": grant.ExpiresAt, "operation_maximum_micros": grant.OperationMaximumMicros,
	})
}

func (h *AutoWonderTaskHandler) resolveGrantReview(c *gin.Context, requireConfirmation bool) (autoWonderGrantReview, time.Time, bool) {
	actor := auth.GetUserContext(c)
	if actor == nil || actor.UserID <= 0 {
		taskInferenceError(c, http.StatusUnauthorized, "EMPLOYEE_AUTH_REQUIRED")
		return autoWonderGrantReview{}, time.Time{}, false
	}
	var req autoWonderTaskGrantRequest
	c.Request.Body = http.MaxBytesReader(c.Writer, c.Request.Body, 16<<10)
	if err := c.ShouldBindJSON(&req); err != nil || requireConfirmation && !req.Confirmed {
		reason := "INVALID_TASK_PREVIEW_REQUEST"
		if requireConfirmation {
			reason = "EMPLOYEE_CONFIRMATION_REQUIRED"
		}
		taskInferenceError(c, http.StatusBadRequest, reason)
		return autoWonderGrantReview{}, time.Time{}, false
	}
	now := time.Now().UTC()
	intent, err := h.verifier.Verify(req.Intent, taskinference.AssertionConsent, now)
	if err != nil {
		taskInferenceError(c, http.StatusBadRequest, "INVALID_TASK_INTENT")
		return autoWonderGrantReview{}, time.Time{}, false
	}
	return h.resolveGrantTerms(c, actor.UserID, req, intent, now)
}

func (h *AutoWonderTaskHandler) resolveGrantTerms(c *gin.Context, userID int, req autoWonderTaskGrantRequest, intent taskinference.Assertion, now time.Time) (autoWonderGrantReview, time.Time, bool) {
	configured := h.policy
	if req.BudgetMicros > configured.GrantMaximumMicros || req.BudgetMicros < configured.OperationMaximumMicros ||
		!req.ExpiresAt.After(now) || req.ExpiresAt.After(now.Add(24*time.Hour)) {
		taskInferenceError(c, http.StatusBadRequest, "INVALID_TASK_BUDGET_OR_EXPIRY")
		return autoWonderGrantReview{}, time.Time{}, false
	}
	binding, err := h.provider.resolveAutoWonderRelayConsent(c.Request.Context(), userID, autoWonderRelaySelection{
		ProviderID: configured.ProviderID, GroupID: configured.GroupID,
		Platform: configured.Platform, Protocol: configured.Protocol, Model: configured.Model,
	})
	if err != nil || binding.OIDCIssuer != intent.EmployeeIssuer || binding.OIDCSubject != intent.EmployeeSubject ||
		binding.ProviderOrigin != configured.ProviderOrigin {
		taskInferenceError(c, http.StatusForbidden, "TASK_EMPLOYEE_OR_RELAY_INELIGIBLE")
		return autoWonderGrantReview{}, time.Time{}, false
	}
	now = time.Now().UTC()
	if !intent.ExpiresAt.After(now) {
		taskInferenceError(c, http.StatusBadRequest, "INVALID_TASK_INTENT")
		return autoWonderGrantReview{}, time.Time{}, false
	}
	if req.ExpiresAt.Unix() <= now.Unix() {
		taskInferenceError(c, http.StatusBadRequest, "INVALID_TASK_BUDGET_OR_EXPIRY")
		return autoWonderGrantReview{}, time.Time{}, false
	}
	grant := taskinference.GrantInput{
		IntegrationID: intent.IntegrationID, RootDispatch: intent.RootDispatch,
		UserID: binding.UserID, ProviderID: binding.ProviderID, ProviderVersion: binding.ProviderVersion,
		OIDCIssuer: binding.OIDCIssuer, OIDCSubject: binding.OIDCSubject, TokenValidAfter: binding.TokenValidAfter,
		UserUpdatedAt: binding.UserUpdatedAt, ProviderOrigin: binding.ProviderOrigin,
		RelayUserID: binding.RelayUserID, GroupID: binding.GroupID, KeyID: binding.KeyID,
		BillingBucket: binding.BillingBucket, SubscriptionID: binding.SubscriptionID,
		Platform: binding.Platform, Protocol: binding.Protocol, Model: binding.Model,
		BudgetMicros: req.BudgetMicros, OperationMaximumMicros: configured.OperationMaximumMicros,
		ExpiresAt: req.ExpiresAt.UTC().Truncate(time.Microsecond),
	}
	return autoWonderGrantReview{request: req, grant: grant, intentExpires: intent.ExpiresAt}, now, true
}
