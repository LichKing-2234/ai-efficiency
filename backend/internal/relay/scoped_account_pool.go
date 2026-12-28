package relay

import (
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/url"
	"slices"
)

var (
	ErrScopedAccountPoolUnavailable = errors.New("Relay account pool capability is unavailable")
	ErrAccountPoolAuthority         = errors.New("the Relay account pool data source cannot be verified")
	ErrScopedPoolSubscriptions      = errors.New("Relay group has active subscriptions")
	ErrScopedPoolRejected           = errors.New("Relay rejected the account pool change")
	ErrScopedPoolStale              = errors.New("the reviewed Relay account pool changed")
)

const scopedAccountPoolPath = "/api/v1/admin/accounts/group-relationships"
const accountPoolAuthorityHeader = "X-Relay-Authority-ID"

type accountPoolAuthorityContextKey struct{}

func WithAccountPoolAuthority(ctx context.Context, authorityID string) context.Context {
	return context.WithValue(ctx, accountPoolAuthorityContextKey{}, authorityID)
}

type AccountPoolCapability struct {
	Version                int    `json:"version"`
	AuthorityID            string `json:"authority_id"`
	LocalSubscriptionGuard bool   `json:"local_subscription_guard"`
}

type accountPoolResponse struct {
	Code   *int   `json:"code"`
	Reason string `json:"reason"`
	Data   struct {
		AccountPoolCapability
		OperationKey string `json:"operation_key"`
		Status       string `json:"status"`
	} `json:"data"`
}

type ScopedAccountPoolBatch struct {
	AuthorityID        string                    `json:"authority_id,omitempty"`
	OperationKey       string                    `json:"operation_key"`
	Platform           string                    `json:"platform"`
	Accounts           []ScopedAccountPoolChange `json:"accounts"`
	ExpectedPoolCounts []ScopedAccountPoolCount  `json:"expected_pool_counts,omitempty"`
}

type ScopedAccountPoolCount struct {
	GroupID      int64 `json:"group_id"`
	AccountCount int   `json:"account_count"`
}

type ScopedAccountPoolChange struct {
	AccountID       int64                      `json:"account_id"`
	RequiredGroupID int64                      `json:"required_group_id"`
	Expected        []AccountGroupRelationship `json:"expected"`
	Edits           []ScopedAccountPoolEdit    `json:"edits"`
}

type ScopedAccountPoolEdit struct {
	GroupID  int64 `json:"group_id"`
	Priority *int  `json:"priority"`
}

func (w *ScopedAccountWriters) ForPool(providerID int, origin, platform string, groupIDs []int64) *ScopedAccountWriter {
	if w == nil || len(groupIDs) == 0 {
		return nil
	}
	origin = scopedAccountOrigin(origin)
	for _, writer := range w.entries {
		entry := writer.config
		if entry.PoolKey != "" && entry.ProviderID == providerID && entry.Origin == origin && entry.Platform == platform &&
			!slices.ContainsFunc(groupIDs, func(groupID int64) bool { return !slices.Contains(entry.GroupIDs, groupID) }) {
			return writer
		}
	}
	return nil
}

// AccountPoolPreviewAvailable checks the Relay wire contract. It does not
// authorize an AE representative to submit a Relay mutation.
func (w *ScopedAccountWriter) AccountPoolPreviewAvailable(ctx context.Context) bool {
	return w.accountPoolCapability(ctx).Version == 1
}

func (w *ScopedAccountWriter) AccountPoolSubmitConfigured() bool {
	return w != nil && w.config.PoolSubmitEnabled && w.config.PoolKey != ""
}

func (w *ScopedAccountWriter) AccountPoolSubmitAuthority(ctx context.Context) (string, error) {
	if !w.AccountPoolSubmitConfigured() {
		return "", ErrScopedAccountPoolUnavailable
	}
	capability := w.accountPoolCapability(ctx)
	if capability.Version != 1 || !capability.LocalSubscriptionGuard || capability.AuthorityID == "" {
		return "", ErrAccountPoolAuthority
	}
	return capability.AuthorityID, nil
}

func (w *ScopedAccountWriter) accountPoolCapability(ctx context.Context) AccountPoolCapability {
	if w == nil || w.config.PoolKey == "" {
		return AccountPoolCapability{}
	}
	status, result, err := w.poolRequest(ctx, http.MethodGet, "/capability", "", nil)
	if err != nil || status != http.StatusOK || result.Code == nil || *result.Code != 0 {
		return AccountPoolCapability{}
	}
	return result.Data.AccountPoolCapability
}

func (w *ScopedAccountWriter) AccountPoolReviewBinding(facts []byte) string {
	mac := hmac.New(sha256.New, []byte(w.config.PoolKey))
	mac.Write([]byte("ae:representative-account-pool:v1\x00"))
	mac.Write(facts)
	return base64.RawURLEncoding.EncodeToString(mac.Sum(nil))
}

func (w *ScopedAccountWriter) SubmitAccountPool(ctx context.Context, batch ScopedAccountPoolBatch) error {
	if !w.AccountPoolSubmitConfigured() || batch.AuthorityID == "" || batch.Platform != w.config.Platform {
		return ErrAccountPoolAuthority
	}
	data, err := json.Marshal(batch)
	if err != nil {
		return ErrScopedPoolRejected
	}
	status, result, err := w.poolRequest(ctx, http.MethodPost, "/batch", batch.AuthorityID, data)
	if err != nil {
		return ErrUpstreamOutcomeUnknown
	}
	switch {
	case status == http.StatusOK && result.Code != nil && *result.Code == 0 &&
		result.Data.OperationKey == batch.OperationKey && result.Data.AuthorityID == batch.AuthorityID:
		return nil
	case status == http.StatusConflict && result.Reason == "ACCOUNT_POOL_ACTIVE_SUBSCRIPTIONS":
		return ErrScopedPoolSubscriptions
	case status == http.StatusConflict && result.Reason == "ACCOUNT_POOL_AUTHORITY_MISMATCH":
		return ErrAccountPoolAuthority
	case status == http.StatusConflict && result.Reason == "ACCOUNT_POOL_STALE":
		return ErrScopedPoolStale
	case status == http.StatusForbidden && result.Reason == "ACCOUNT_POOL_SCOPE_DENIED",
		status == http.StatusUnprocessableEntity && result.Reason == "ACCOUNT_POOL_INVALID":
		return ErrScopedPoolRejected
	default:
		return ErrUpstreamOutcomeUnknown
	}
}

func (w *ScopedAccountWriter) AccountPoolCommitted(ctx context.Context, authorityID, operationKey string) bool {
	if !w.AccountPoolSubmitConfigured() || authorityID == "" {
		return false
	}
	status, result, err := w.poolRequest(ctx, http.MethodGet, "/operations/"+url.PathEscape(operationKey), authorityID, nil)
	return err == nil && status == http.StatusOK && result.Code != nil && *result.Code == 0 &&
		result.Data.OperationKey == operationKey && result.Data.AuthorityID == authorityID && result.Data.Status == "committed"
}

func (w *ScopedAccountWriter) poolRequest(ctx context.Context, method, endpoint, authorityID string, body []byte) (int, accountPoolResponse, error) {
	var result accountPoolResponse
	req, err := http.NewRequestWithContext(ctx, method, w.config.Origin+scopedAccountPoolPath+endpoint, bytes.NewReader(body))
	if err != nil {
		return 0, result, err
	}
	req.Header.Set("X-API-Key", w.config.PoolKey)
	if authorityID != "" {
		req.Header.Set(accountPoolAuthorityHeader, authorityID)
	}
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	response, err := w.client.Do(req)
	if err != nil {
		return 0, result, err
	}
	defer response.Body.Close()
	err = json.NewDecoder(io.LimitReader(response.Body, 16<<10)).Decode(&result)
	return response.StatusCode, result, err
}
