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
	"slices"
)

var (
	ErrScopedAccountPoolUnavailable = errors.New("Relay account pool batch capability is unavailable")
	ErrScopedAccountPoolScope       = errors.New("Relay denied the account pool change")
	ErrScopedAccountPoolStale       = errors.New("Relay account relationships changed")
)

const scopedAccountPoolPath = "/api/v1/admin/accounts/group-relationships"

type ScopedAccountPoolBatch struct {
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

type scopedAccountPoolEnvelope struct {
	Code   *int   `json:"code"`
	Reason string `json:"reason"`
	Data   struct {
		Version      int    `json:"version"`
		OperationKey string `json:"operation_key"`
	} `json:"data"`
}

func (w *ScopedAccountWriter) AccountPoolAvailable(ctx context.Context) bool {
	if w == nil || w.config.PoolKey == "" {
		return false
	}
	status, result, err := w.accountPoolRequest(ctx, http.MethodGet, "/capability", nil)
	return err == nil && status == http.StatusOK && result.Code != nil && *result.Code == 0 && result.Data.Version == 1
}

func (w *ScopedAccountWriter) AccountPoolReviewBinding(facts []byte) string {
	mac := hmac.New(sha256.New, []byte(w.config.PoolKey))
	mac.Write([]byte("ae:representative-account-pool:v1\x00"))
	mac.Write(facts)
	return base64.RawURLEncoding.EncodeToString(mac.Sum(nil))
}

func (w *ScopedAccountWriter) ApplyAccountPool(ctx context.Context, batch ScopedAccountPoolBatch) error {
	if w == nil || w.config.PoolKey == "" || batch.Platform != w.config.Platform {
		return ErrScopedAccountPoolUnavailable
	}
	for _, account := range batch.Accounts {
		if !slices.Contains(w.config.GroupIDs, account.RequiredGroupID) ||
			slices.ContainsFunc(account.Edits, func(edit ScopedAccountPoolEdit) bool {
				return !slices.Contains(w.config.GroupIDs, edit.GroupID)
			}) {
			return ErrScopedAccountPoolScope
		}
	}
	payload, err := json.Marshal(batch)
	if err != nil {
		return ErrScopedAccountWriteRejected
	}
	status, result, err := w.accountPoolRequest(ctx, http.MethodPost, "/batch", payload)
	if err != nil {
		return ErrUpstreamOutcomeUnknown
	}
	switch {
	case status == http.StatusOK && result.Code != nil && *result.Code == 0 && result.Data.OperationKey == batch.OperationKey:
		return nil
	case status == http.StatusForbidden:
		return ErrScopedAccountPoolScope
	case status == http.StatusConflict && (result.Reason == "ACCOUNT_POOL_STALE" || result.Reason == "ACCOUNT_POOL_OPERATION_CONFLICT"):
		return ErrScopedAccountPoolStale
	case status == http.StatusUnprocessableEntity && result.Reason == "ACCOUNT_POOL_INVALID":
		return ErrScopedAccountWriteRejected
	case status == http.StatusUnauthorized || status == http.StatusNotFound || status == http.StatusLocked ||
		status == http.StatusServiceUnavailable && result.Reason == "ACCOUNT_POOL_UNAVAILABLE":
		return ErrScopedAccountPoolUnavailable
	default:
		return ErrUpstreamOutcomeUnknown
	}
}

func (w *ScopedAccountWriter) accountPoolRequest(ctx context.Context, method, suffix string, body []byte) (int, scopedAccountPoolEnvelope, error) {
	var result scopedAccountPoolEnvelope
	req, err := http.NewRequestWithContext(ctx, method, w.config.Origin+scopedAccountPoolPath+suffix, bytes.NewReader(body))
	if err != nil {
		return 0, result, err
	}
	req.Header.Set("X-API-Key", w.config.PoolKey)
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	resp, err := w.client.Do(req)
	if err != nil {
		return 0, result, err
	}
	defer resp.Body.Close()
	err = json.NewDecoder(io.LimitReader(resp.Body, 16<<10)).Decode(&result)
	return resp.StatusCode, result, err
}
