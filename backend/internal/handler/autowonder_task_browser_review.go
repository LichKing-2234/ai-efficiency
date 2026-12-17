package handler

import (
	"context"
	"errors"
	"net/http"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/taskinference"
	"github.com/gin-gonic/gin"
)

type signedBrowserReviewRequest struct {
	Intent     string `json:"intent"`
	ReviewCode string `json:"review_code"`
}

func (h *AutoWonderTaskHandler) StartBrowserReview(c *gin.Context) {
	_, intent, ok := h.readBrowserReviewIntent(c)
	if !ok {
		return
	}
	code, review, err := h.reviews.Start(c.Request.Context(), intent, time.Now().UTC())
	if err != nil {
		respondBrowserReviewError(c, err)
		return
	}
	c.Header("Cache-Control", "no-store")
	c.JSON(http.StatusCreated, gin.H{"review_code": code, "expires_at": review.ExpiresAt})
}

func (h *AutoWonderTaskHandler) BrowserReviewResult(c *gin.Context) {
	req, intent, ok := h.readBrowserReviewIntent(c)
	if !ok {
		return
	}
	ctx := c.Request.Context()
	now := time.Now().UTC()
	review, err := h.reviews.Read(ctx, req.ReviewCode, now)
	if err != nil {
		respondBrowserReviewError(c, err)
		return
	}
	if !review.Matches(intent) {
		respondBrowserReviewError(c, taskinference.ErrBrowserReviewNotFound)
		return
	}
	confirmed, err := h.reviews.Confirmation(ctx, review, now)
	if err != nil {
		respondBrowserReviewError(c, err)
		return
	}
	c.Header("Cache-Control", "no-store")
	grant, err := h.store.ReadReviewedGrant(ctx, review, confirmed, now)
	if err != nil {
		respondTaskGrantError(c, err)
		return
	}
	if grant == nil {
		c.JSON(http.StatusOK, gin.H{"status": "pending"})
		return
	}
	if err := h.requireCurrentReviewEmployee(ctx, grant.UserID, review); err != nil {
		respondBrowserReviewError(c, err)
		return
	}
	now = time.Now().UTC()
	if !review.ExpiresAt.After(now) || !intent.ExpiresAt.After(now) {
		respondBrowserReviewError(c, taskinference.ErrBrowserReviewNotFound)
		return
	}
	receipt, err := h.verifier.SignGrantBindingReceipt(grant, now)
	if err != nil {
		taskInferenceError(c, http.StatusServiceUnavailable, "TASK_GRANT_RECEIPT_UNAVAILABLE")
		return
	}
	c.JSON(http.StatusOK, gin.H{"status": "approved", "binding_receipt": receipt})
}

func (h *AutoWonderTaskHandler) readBrowserReviewIntent(c *gin.Context) (signedBrowserReviewRequest, taskinference.Assertion, bool) {
	var req signedBrowserReviewRequest
	c.Request.Body = http.MaxBytesReader(c.Writer, c.Request.Body, 16<<10)
	if err := c.ShouldBindJSON(&req); err != nil {
		taskInferenceError(c, http.StatusBadRequest, "INVALID_TASK_INTENT")
		return req, taskinference.Assertion{}, false
	}
	now := time.Now().UTC()
	intent, err := h.verifier.Verify(req.Intent, taskinference.AssertionConsent, now)
	if err != nil || !intent.ExpiresAt.After(now) {
		taskInferenceError(c, http.StatusBadRequest, "INVALID_TASK_INTENT")
		return req, taskinference.Assertion{}, false
	}
	return req, intent, true
}

func (h *AutoWonderTaskHandler) ResolveBrowserReview(c *gin.Context) {
	req, ok := readBrowserGrantRequest(c, false)
	if !ok {
		return
	}
	owned, ok := h.readOwnedBrowserReview(c, req.ReviewCode, time.Now().UTC())
	if !ok {
		return
	}
	c.Header("Cache-Control", "no-store")
	c.JSON(http.StatusOK, gin.H{
		"root_dispatch": owned.review.RootDispatch, "review_expires_at": owned.review.ExpiresAt,
		"operation_maximum_micros": h.policy.OperationMaximumMicros, "grant_maximum_micros": h.policy.GrantMaximumMicros,
	})
}

func (h *AutoWonderTaskHandler) PreviewBrowserReview(c *gin.Context) {
	input, _, now, ok := h.resolveBrowserGrant(c, false)
	if ok {
		h.respondGrantPreview(c, input, now)
	}
}

func (h *AutoWonderTaskHandler) ApproveBrowserReview(c *gin.Context) {
	input, review, now, ok := h.resolveBrowserGrant(c, true)
	if !ok {
		return
	}
	if !h.previews.Verify(input.request.PreviewBinding, input.request.Intent, input.grant, now) {
		taskInferenceError(c, http.StatusConflict, "TASK_GRANT_PREVIEW_CHANGED")
		return
	}
	ctx := c.Request.Context()
	if err := h.reviews.Confirm(ctx, review, input.grant, now); err != nil {
		respondBrowserReviewError(c, err)
		return
	}
	now = time.Now().UTC()
	if !h.previews.Verify(input.request.PreviewBinding, input.request.Intent, input.grant, now) {
		taskInferenceError(c, http.StatusConflict, "TASK_GRANT_PREVIEW_CHANGED")
		return
	}
	if _, err := h.store.Approve(ctx, input.grant, now); err != nil {
		respondTaskGrantError(c, err)
		return
	}
	c.Header("Cache-Control", "no-store")
	c.JSON(http.StatusOK, gin.H{"status": "approved"})
}

func readBrowserGrantRequest(c *gin.Context, confirm bool) (autoWonderTaskGrantRequest, bool) {
	var req autoWonderTaskGrantRequest
	c.Request.Body = http.MaxBytesReader(c.Writer, c.Request.Body, 16<<10)
	err := c.ShouldBindJSON(&req)
	if confirm && (err != nil || !req.Confirmed) {
		taskInferenceError(c, http.StatusBadRequest, "EMPLOYEE_CONFIRMATION_REQUIRED")
		return req, false
	}
	if err != nil {
		taskInferenceError(c, http.StatusBadRequest, "INVALID_TASK_PREVIEW_REQUEST")
		return req, false
	}
	return req, true
}

type ownedBrowserReview struct {
	userID int
	review taskinference.BrowserReview
}

func (h *AutoWonderTaskHandler) readOwnedBrowserReview(c *gin.Context, code string, now time.Time) (ownedBrowserReview, bool) {
	actor := auth.GetUserContext(c)
	if actor == nil || actor.UserID <= 0 {
		taskInferenceError(c, http.StatusUnauthorized, "EMPLOYEE_AUTH_REQUIRED")
		return ownedBrowserReview{}, false
	}
	ctx := c.Request.Context()
	review, err := h.reviews.Read(ctx, code, now)
	if err != nil {
		respondBrowserReviewError(c, err)
		return ownedBrowserReview{}, false
	}
	if err := h.requireCurrentReviewEmployee(ctx, actor.UserID, review); err != nil {
		respondBrowserReviewError(c, err)
		return ownedBrowserReview{}, false
	}
	return ownedBrowserReview{userID: actor.UserID, review: review}, true
}

func (h *AutoWonderTaskHandler) requireCurrentReviewEmployee(ctx context.Context, userID int, review taskinference.BrowserReview) error {
	user, err := h.provider.entClient.User.Get(ctx, userID)
	if ent.IsNotFound(err) {
		return taskinference.ErrBrowserReviewNotFound
	}
	if err != nil {
		return err
	}
	if user.RelayDisabledAt != nil || user.OidcIssuer == nil || user.OidcSubject == nil ||
		*user.OidcIssuer != review.EmployeeIssuer || *user.OidcSubject != review.EmployeeSubject {
		return taskinference.ErrBrowserReviewNotFound
	}
	return nil
}

func (h *AutoWonderTaskHandler) resolveBrowserGrant(c *gin.Context, confirm bool) (autoWonderGrantReview, taskinference.BrowserReview, time.Time, bool) {
	req, ok := readBrowserGrantRequest(c, confirm)
	if !ok {
		return autoWonderGrantReview{}, taskinference.BrowserReview{}, time.Time{}, false
	}
	now := time.Now().UTC()
	owned, ok := h.readOwnedBrowserReview(c, req.ReviewCode, now)
	if !ok {
		return autoWonderGrantReview{}, taskinference.BrowserReview{}, time.Time{}, false
	}
	review := owned.review
	req.Intent = "browser-review:" + req.ReviewCode
	input, now, ok := h.resolveGrantTerms(c, owned.userID, req, taskinference.Assertion{
		IntegrationID: review.IntegrationID, RootDispatch: review.RootDispatch,
		EmployeeIssuer: review.EmployeeIssuer, EmployeeSubject: review.EmployeeSubject, ExpiresAt: review.ExpiresAt,
	}, now)
	return input, review, now, ok
}

func respondBrowserReviewError(c *gin.Context, err error) {
	switch {
	case errors.Is(err, taskinference.ErrBrowserReviewNotFound):
		taskInferenceError(c, http.StatusNotFound, "TASK_REVIEW_NOT_FOUND")
	case errors.Is(err, taskinference.ErrGrantConflict):
		taskInferenceError(c, http.StatusConflict, "TASK_GRANT_ALREADY_BOUND")
	default:
		taskInferenceError(c, http.StatusServiceUnavailable, "TASK_REVIEW_STORE_UNAVAILABLE")
	}
}

func respondTaskGrantError(c *gin.Context, err error) {
	if errors.Is(err, taskinference.ErrGrantConflict) || errors.Is(err, taskinference.ErrGrantInactive) {
		taskInferenceError(c, http.StatusConflict, "TASK_GRANT_ALREADY_BOUND")
		return
	}
	taskInferenceError(c, http.StatusServiceUnavailable, "TASK_GRANT_STORE_UNAVAILABLE")
}
