package handler

import (
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"errors"
	"io"
	"mime"
	"net/http"
	"net/url"
	"strings"
	"time"
	"unicode"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/config"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/taskinference"
	"github.com/gin-gonic/gin"
	"github.com/google/uuid"
)

type AutoWonderTaskHandler struct {
	provider *ProviderHandler
	store    *taskinference.Store
	verifier *taskinference.AssertionVerifier
	policy   config.AutoWonderTaskConfig
}

func NewAutoWonderTaskHandler(cfg config.AutoWonderTaskConfig, provider *ProviderHandler, client *ent.Client) (*AutoWonderTaskHandler, error) {
	if !cfg.Enabled {
		return nil, nil
	}
	secret, err := base64.StdEncoding.Strict().DecodeString(cfg.SigningSecret)
	if err != nil {
		return nil, errors.New("AutoWonder task signing secret must use standard base64")
	}
	verifier, err := taskinference.NewAssertionVerifier(cfg.IntegrationID, secret)
	clear(secret)
	if err != nil {
		return nil, err
	}
	if provider == nil || client == nil || !validAutoWonderTaskPolicy(cfg) {
		return nil, errors.New("AutoWonder tasks require an exact Relay origin, model, group and positive billing limits")
	}
	cfg.SigningSecret = ""
	return &AutoWonderTaskHandler{provider: provider, store: taskinference.NewStore(client), verifier: verifier, policy: cfg}, nil
}

func validAutoWonderTaskPolicy(cfg config.AutoWonderTaskConfig) bool {
	origin, err := url.Parse(cfg.ProviderOrigin)
	if err != nil || origin.Scheme != "https" || origin.Hostname() == "" || origin.User != nil ||
		origin.Opaque != "" || cfg.ProviderOrigin != "https://"+origin.Host {
		return false
	}
	switch cfg.Protocol {
	case relay.ProtocolChatCompletions, relay.ProtocolMessages, relay.ProtocolResponses:
	default:
		return false
	}
	return cfg.ProviderID > 0 && cfg.GroupID > 0 && cfg.Platform != "" && cfg.Model != "" &&
		strings.TrimSpace(cfg.Platform) == cfg.Platform && strings.TrimSpace(cfg.Model) == cfg.Model &&
		!strings.ContainsFunc(cfg.Model, unicode.IsControl) && !strings.ContainsRune(cfg.Model, unicode.ReplacementChar) &&
		len(cfg.Platform) <= 80 && len(cfg.Model) <= 255 && len(cfg.ProviderOrigin) <= 255 &&
		cfg.OperationMaximumMicros > 0 && cfg.GrantMaximumMicros >= cfg.OperationMaximumMicros
}

func (h *AutoWonderTaskHandler) Approve(c *gin.Context) {
	actor := auth.GetUserContext(c)
	if actor == nil || actor.UserID <= 0 {
		taskInferenceError(c, http.StatusUnauthorized, "EMPLOYEE_AUTH_REQUIRED")
		return
	}
	var req struct {
		Intent       string    `json:"intent"`
		BudgetMicros int64     `json:"budget_micros"`
		ExpiresAt    time.Time `json:"expires_at"`
		Confirmed    bool      `json:"confirmed"`
	}
	c.Request.Body = http.MaxBytesReader(c.Writer, c.Request.Body, 16<<10)
	if c.ShouldBindJSON(&req) != nil || !req.Confirmed {
		taskInferenceError(c, http.StatusBadRequest, "EMPLOYEE_CONFIRMATION_REQUIRED")
		return
	}
	now := time.Now().UTC()
	intent, err := h.verifier.Verify(req.Intent, taskinference.AssertionConsent, now)
	if err != nil {
		taskInferenceError(c, http.StatusBadRequest, "INVALID_TASK_INTENT")
		return
	}
	configured := h.policy
	if req.BudgetMicros > configured.GrantMaximumMicros || req.BudgetMicros < configured.OperationMaximumMicros ||
		!req.ExpiresAt.After(now) || req.ExpiresAt.After(now.Add(24*time.Hour)) {
		taskInferenceError(c, http.StatusBadRequest, "INVALID_TASK_BUDGET_OR_EXPIRY")
		return
	}
	binding, err := h.provider.resolveAutoWonderRelayConsent(c.Request.Context(), actor.UserID, autoWonderRelaySelection{
		ProviderID: configured.ProviderID, GroupID: configured.GroupID,
		Platform: configured.Platform, Protocol: configured.Protocol, Model: configured.Model,
	})
	if err != nil || binding.OIDCIssuer != intent.EmployeeIssuer || binding.OIDCSubject != intent.EmployeeSubject ||
		binding.ProviderOrigin != configured.ProviderOrigin {
		taskInferenceError(c, http.StatusForbidden, "TASK_EMPLOYEE_OR_RELAY_INELIGIBLE")
		return
	}
	now = time.Now().UTC()
	if !intent.ExpiresAt.After(now) {
		taskInferenceError(c, http.StatusBadRequest, "INVALID_TASK_INTENT")
		return
	}
	if req.ExpiresAt.Unix() <= now.Unix() {
		taskInferenceError(c, http.StatusBadRequest, "INVALID_TASK_BUDGET_OR_EXPIRY")
		return
	}
	grant, err := h.store.Approve(c.Request.Context(), taskinference.GrantInput{
		IntegrationID: intent.IntegrationID, RootDispatch: intent.RootDispatch,
		UserID: binding.UserID, ProviderID: binding.ProviderID, ProviderVersion: binding.ProviderVersion,
		OIDCIssuer: binding.OIDCIssuer, OIDCSubject: binding.OIDCSubject, TokenValidAfter: binding.TokenValidAfter,
		UserUpdatedAt: binding.UserUpdatedAt, ProviderOrigin: binding.ProviderOrigin,
		RelayUserID: binding.RelayUserID, GroupID: binding.GroupID, KeyID: binding.KeyID,
		BillingBucket: binding.BillingBucket, SubscriptionID: binding.SubscriptionID,
		Platform: binding.Platform, Protocol: binding.Protocol, Model: binding.Model,
		BudgetMicros: req.BudgetMicros, OperationMaximumMicros: configured.OperationMaximumMicros, ExpiresAt: req.ExpiresAt,
	}, now)
	if err != nil {
		if errors.Is(err, taskinference.ErrGrantConflict) || errors.Is(err, taskinference.ErrGrantInactive) {
			taskInferenceError(c, http.StatusConflict, "TASK_GRANT_ALREADY_BOUND")
		} else {
			taskInferenceError(c, http.StatusServiceUnavailable, "TASK_GRANT_STORE_UNAVAILABLE")
		}
		return
	}
	receipt, err := h.verifier.SignGrantBindingReceipt(grant, time.Now().UTC())
	if err != nil {
		taskInferenceError(c, http.StatusServiceUnavailable, "TASK_GRANT_RECEIPT_UNAVAILABLE")
		return
	}
	c.Header("Cache-Control", "no-store")
	c.JSON(http.StatusCreated, gin.H{"grant_id": grant.PublicID, "root_dispatch": grant.RootDispatch, "model": grant.Model,
		"protocol": grant.Protocol, "budget_micros": grant.BudgetMicros, "expires_at": grant.ExpiresAt, "binding_receipt": receipt})
}

func (h *AutoWonderTaskHandler) Revoke(c *gin.Context) {
	actor := auth.GetUserContext(c)
	if actor == nil || actor.UserID <= 0 {
		taskInferenceError(c, http.StatusUnauthorized, "EMPLOYEE_AUTH_REQUIRED")
		return
	}
	id := c.Param("id")
	grantID, err := uuid.Parse(id)
	if err != nil || grantID.String() != id || grantID.Version() != 4 || grantID.Variant() != uuid.RFC4122 {
		taskInferenceError(c, http.StatusNotFound, "TASK_GRANT_NOT_FOUND")
		return
	}
	err = h.store.Revoke(c.Request.Context(), id, actor.UserID, time.Now().UTC())
	switch {
	case ent.IsNotFound(err):
		taskInferenceError(c, http.StatusNotFound, "TASK_GRANT_NOT_FOUND")
	case err != nil:
		taskInferenceError(c, http.StatusServiceUnavailable, "TASK_GRANT_STORE_UNAVAILABLE")
	default:
		c.Status(http.StatusNoContent)
	}
}

func (h *AutoWonderTaskHandler) Execute(c *gin.Context) {
	headers := c.Request.Header.Values("Authorization")
	if len(headers) != 1 || !strings.HasPrefix(headers[0], "Bearer ") {
		taskInferenceError(c, http.StatusUnauthorized, "TASK_ASSERTION_REQUIRED")
		return
	}
	ctx := c.Request.Context()
	now := time.Now().UTC()
	intent, err := h.verifier.Verify(strings.TrimPrefix(headers[0], "Bearer "), taskinference.AssertionExecute, now)
	if err != nil {
		taskInferenceError(c, http.StatusUnauthorized, "INVALID_TASK_ASSERTION")
		return
	}
	body, err := io.ReadAll(http.MaxBytesReader(c.Writer, c.Request.Body, relay.AutoWonderTaskMaxRequestBytes))
	if err != nil || len(body) == 0 {
		taskInferenceError(c, http.StatusBadRequest, "INVALID_TASK_REQUEST_BODY")
		return
	}
	digest := sha256.Sum256(body)
	if hex.EncodeToString(digest[:]) != intent.RequestSHA256 {
		taskInferenceError(c, http.StatusForbidden, "TASK_BODY_OUTSIDE_ASSERTION")
		return
	}
	if !relay.ValidAutoWonderTaskPayload(body, h.policy.Model) {
		taskInferenceError(c, http.StatusBadRequest, "INVALID_TASK_REQUEST_BODY")
		return
	}
	grant, err := h.store.Read(ctx, intent.GrantID, intent.IntegrationID, intent.RootDispatch)
	if err != nil {
		if ent.IsNotFound(err) {
			taskInferenceError(c, http.StatusForbidden, "TASK_GRANT_UNAVAILABLE")
		} else {
			taskInferenceError(c, http.StatusServiceUnavailable, "TASK_GRANT_STORE_UNAVAILABLE")
		}
		return
	}
	if !h.permitsGrant(grant, now) {
		taskInferenceError(c, http.StatusForbidden, "TASK_GRANT_UNAVAILABLE")
		return
	}
	client, err := h.provider.resolveAutoWonderRelayExecution(ctx, autoWonderRelayBinding{
		UserID: grant.UserID, ProviderID: grant.ProviderID, ProviderVersion: grant.ProviderVersion,
		OIDCIssuer: grant.OidcIssuer, OIDCSubject: grant.OidcSubject, TokenValidAfter: grant.TokenValidAfter,
		UserUpdatedAt: grant.UserUpdatedAt, ProviderOrigin: grant.ProviderOrigin,
		RelayUserID: grant.RelayUserID, GroupID: grant.GroupID, KeyID: grant.KeyID,
		BillingBucket: string(grant.BillingBucket), SubscriptionID: grant.SubscriptionID,
		Platform: grant.Platform, Protocol: grant.Protocol, Model: grant.Model,
	})
	transport, supported := client.(relay.AutoWonderTaskTransport)
	if err != nil || !supported {
		taskInferenceError(c, http.StatusForbidden, "TASK_EMPLOYEE_OR_RELAY_INELIGIBLE")
		return
	}
	claimTime := time.Now().UTC()
	if !intent.ExpiresAt.After(claimTime) {
		taskInferenceError(c, http.StatusUnauthorized, "INVALID_TASK_ASSERTION")
		return
	}
	op, acquired, err := h.store.Claim(ctx, grant, intent.OperationKey, intent.RequestSHA256, claimTime)
	if err != nil {
		switch {
		case errors.Is(err, taskinference.ErrBudget):
			taskInferenceError(c, http.StatusPaymentRequired, "TASK_BUDGET_EXCEEDED")
		case errors.Is(err, taskinference.ErrOperation):
			taskInferenceError(c, http.StatusConflict, "TASK_OPERATION_PAYLOAD_CHANGED")
		case errors.Is(err, taskinference.ErrGrantInactive):
			taskInferenceError(c, http.StatusForbidden, "TASK_GRANT_UNAVAILABLE")
		default:
			taskInferenceError(c, http.StatusServiceUnavailable, "TASK_OPERATION_STORE_UNAVAILABLE")
		}
		return
	}
	c.Header("Cache-Control", "no-store")
	c.Header("X-Relay-Operation-ID", op.RelayOperationID)
	if !acquired {
		taskInferenceReplay(c, op.FirstRelayRequestID)
		return
	}
	h.forward(c, transport, grant, op, body)
}

func (h *AutoWonderTaskHandler) permitsGrant(grant *ent.AutoWonderTaskGrant, now time.Time) bool {
	cfg := h.policy
	return grant.RevokedAt == nil && grant.ExpiresAt.After(now) &&
		grant.ProviderID == cfg.ProviderID && grant.ProviderOrigin == cfg.ProviderOrigin &&
		grant.GroupID == cfg.GroupID && grant.Platform == cfg.Platform && grant.Protocol == cfg.Protocol &&
		grant.Model == cfg.Model && grant.OperationMaximumMicros == cfg.OperationMaximumMicros &&
		grant.BudgetMicros <= cfg.GrantMaximumMicros
}

func (h *AutoWonderTaskHandler) forward(c *gin.Context, transport relay.AutoWonderTaskTransport,
	grant *ent.AutoWonderTaskGrant, op *ent.AutoWonderTaskOperation, body []byte) {
	ctx := c.Request.Context()
	result, err := transport.InferAutoWonderTask(ctx, relay.AutoWonderTaskRequest{
		Protocol: grant.Protocol, ApprovedOrigin: grant.ProviderOrigin, OperationID: op.RelayOperationID, Body: body,
	})
	if err != nil || result == nil {
		taskInferenceError(c, http.StatusBadGateway, "TASK_OPERATION_AWAITING_RECONCILIATION")
		return
	}
	if result.Body != nil {
		defer result.Body.Close()
	}
	requestID := result.ClientRequestID
	if result.OriginalRequestID != "" {
		requestID = result.OriginalRequestID
	}
	if err := h.store.RecordReceipt(ctx, op, requestID); err != nil {
		taskInferenceError(c, http.StatusBadGateway, "TASK_OPERATION_AWAITING_RECONCILIATION")
		return
	}
	if result.OriginalRequestID != "" {
		taskInferenceReplay(c, &requestID)
		return
	}
	c.Header("X-Client-Request-ID", requestID)
	mediaType, _, err := mime.ParseMediaType(result.ContentType)
	if err != nil || (mediaType != "application/json" && mediaType != "text/event-stream") {
		taskInferenceError(c, http.StatusBadGateway, "TASK_OPERATION_AWAITING_RECONCILIATION")
		return
	}
	c.Header("Content-Type", result.ContentType)
	c.Header("X-Content-Type-Options", "nosniff")
	c.Header("Trailer", "X-AE-Stream-Status")
	c.Status(result.StatusCode)
	chunk := make([]byte, 16<<10)
	for result.Body != nil {
		n, readErr := result.Body.Read(chunk)
		if n > 0 {
			if _, err := c.Writer.Write(chunk[:n]); err != nil {
				return
			}
			c.Writer.Flush()
		}
		if readErr != nil {
			if readErr != io.EOF {
				c.Writer.Header().Set("X-AE-Stream-Status", "incomplete")
			}
			break
		}
	}
}

func taskInferenceReplay(c *gin.Context, receipt *string) {
	if receipt == nil {
		taskInferenceError(c, http.StatusConflict, "TASK_OPERATION_AWAITING_RECONCILIATION")
		return
	}
	c.Header("X-Relay-Original-Request-ID", *receipt)
	taskInferenceError(c, http.StatusConflict, "TASK_OPERATION_ALREADY_ADMITTED")
}

func taskInferenceError(c *gin.Context, status int, reason string) {
	c.Header("Cache-Control", "no-store")
	c.JSON(status, gin.H{"code": reason})
}
