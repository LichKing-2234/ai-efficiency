package relay

import (
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/url"
	"slices"
	"strings"
)

var (
	ErrScopedAccountPoolUnavailable = errors.New("Relay account pool capability is unavailable")
	ErrAccountPoolAuthority         = errors.New("the Relay account pool data source cannot be verified")
	ErrScopedPoolSubscriptions      = errors.New("Relay group has active subscriptions")
	ErrScopedPoolRejected           = errors.New("Relay rejected the account pool change")
	ErrScopedPoolStale              = errors.New("the reviewed Relay account pool changed")
	ErrScopedPoolNotCommitted       = errors.New("Relay confirmed the account pool change was not committed")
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
	DurablePoolReceipts    bool   `json:"durable_pool_receipts"`
	RelayKeyID             string `json:"relay_key_id"`
}

type accountPoolResponse struct {
	Code     *int               `json:"code"`
	Reason   string             `json:"reason"`
	Data     json.RawMessage    `json:"data"`
	Metadata AccountPoolReceipt `json:"metadata"`
}

type ScopedAccountPoolBatch struct {
	AuthorityID        string                    `json:"authority_id,omitempty"`
	OperationKey       string                    `json:"operation_key"`
	Platform           string                    `json:"platform"`
	Accounts           []ScopedAccountPoolChange `json:"accounts"`
	ExpectedPoolCounts []ScopedAccountPoolCount  `json:"expected_pool_counts,omitempty"`
	DurableReceipt     bool                      `json:"durable_receipt,omitempty"`
}

type AccountPoolReceiptIdentity struct {
	AuthorityID   string `json:"authority_id"`
	OperationKey  string `json:"operation_key"`
	RelayKeyID    string `json:"relay_key_id"`
	RequestSHA256 string `json:"request_sha256"`
}

func (id AccountPoolReceiptIdentity) Complete() bool {
	digest, err := hex.DecodeString(id.RequestSHA256)
	key, keyErr := hex.DecodeString(id.RelayKeyID)
	return id.AuthorityID != "" && id.OperationKey != "" &&
		err == nil && len(digest) == sha256.Size && hex.EncodeToString(digest) == id.RequestSHA256 &&
		keyErr == nil && len(key) == 12 && hex.EncodeToString(key) == id.RelayKeyID
}

type AccountPoolReceipt struct {
	AccountPoolReceiptIdentity
	Status string `json:"status"`
}

type AccountPoolSubmission struct {
	Identity AccountPoolReceiptIdentity
	body     []byte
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
	if capability.Version != 1 || !capability.LocalSubscriptionGuard || !capability.DurablePoolReceipts ||
		capability.AuthorityID == "" || capability.RelayKeyID != w.accountPoolKeyID() {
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
	var capability AccountPoolCapability
	if json.Unmarshal(result.Data, &capability) != nil {
		return AccountPoolCapability{}
	}
	return capability
}

func (w *ScopedAccountWriter) accountPoolKeyID() string {
	key, _, _ := strings.Cut(strings.TrimPrefix(w.config.PoolKey, "adm_sc_"), "_")
	return key
}

func (w *ScopedAccountWriter) AccountPoolReviewBinding(facts []byte) string {
	mac := hmac.New(sha256.New, []byte(w.config.PoolKey))
	mac.Write([]byte("ae:representative-account-pool:v1\x00"))
	mac.Write(facts)
	return base64.RawURLEncoding.EncodeToString(mac.Sum(nil))
}

func (w *ScopedAccountWriter) PrepareAccountPoolSubmission(batch ScopedAccountPoolBatch) (AccountPoolSubmission, error) {
	if !w.AccountPoolSubmitConfigured() || batch.AuthorityID == "" || batch.Platform != w.config.Platform || !batch.DurableReceipt {
		return AccountPoolSubmission{}, ErrAccountPoolAuthority
	}
	data, err := json.Marshal(batch)
	if err != nil {
		return AccountPoolSubmission{}, ErrScopedPoolRejected
	}
	digest := sha256.Sum256(data)
	id := AccountPoolReceiptIdentity{AuthorityID: batch.AuthorityID, OperationKey: batch.OperationKey,
		RelayKeyID: w.accountPoolKeyID(), RequestSHA256: hex.EncodeToString(digest[:])}
	if !id.Complete() {
		return AccountPoolSubmission{}, ErrAccountPoolAuthority
	}
	return AccountPoolSubmission{Identity: id, body: data}, nil
}

func (w *ScopedAccountWriter) SubmitAccountPool(ctx context.Context, submission AccountPoolSubmission) error {
	id := submission.Identity
	status, result, err := w.poolRequest(ctx, http.MethodPost, "/batch", id.AuthorityID, submission.body)
	if err != nil {
		return ErrUpstreamOutcomeUnknown
	}
	if status == http.StatusOK {
		if receipt, ok := result.receipt(id); ok && receipt.Status == "committed" {
			return nil
		}
		return ErrUpstreamOutcomeUnknown
	}
	if result.Code == nil || *result.Code != status ||
		result.Metadata.AccountPoolReceiptIdentity != id || result.Metadata.Status != "not_committed" {
		return ErrUpstreamOutcomeUnknown
	}
	switch {
	case status == http.StatusServiceUnavailable && result.Reason == "ACCOUNT_POOL_NOT_COMMITTED":
		return ErrScopedPoolNotCommitted
	case status == http.StatusConflict && result.Reason == "ACCOUNT_POOL_ACTIVE_SUBSCRIPTIONS":
		return ErrScopedPoolSubscriptions
	case status == http.StatusConflict && result.Reason == "ACCOUNT_POOL_AUTHORITY_MISMATCH":
		return ErrAccountPoolAuthority
	case status == http.StatusConflict && result.Reason == "ACCOUNT_POOL_STALE":
		return ErrScopedPoolStale
	case status == http.StatusForbidden && result.Reason == "ACCOUNT_POOL_SCOPE_DENIED",
		status == http.StatusUnprocessableEntity && result.Reason == "ACCOUNT_POOL_INVALID":
		return ErrScopedPoolRejected
	}
	return ErrUpstreamOutcomeUnknown
}

func (response accountPoolResponse) receipt(id AccountPoolReceiptIdentity) (AccountPoolReceipt, bool) {
	var receipt AccountPoolReceipt
	if !id.Complete() || response.Code == nil || *response.Code != 0 || json.Unmarshal(response.Data, &receipt) != nil ||
		receipt.AccountPoolReceiptIdentity != id || receipt.Status != "committed" && receipt.Status != "not_committed" {
		return AccountPoolReceipt{}, false
	}
	return receipt, true
}

// AccountPoolCommitted uses Relay's scoped receipt. Relay checks the
// submitting key ID and version against this receipt. Callers must still
// require the original Provider and enrollment.
func (w *ScopedAccountWriter) AccountPoolCommitted(ctx context.Context, authorityID, operationKey string) bool {
	if !w.AccountPoolSubmitConfigured() || authorityID == "" {
		return false
	}
	status, result, err := w.poolRequest(ctx, http.MethodGet, "/operations/"+url.PathEscape(operationKey), authorityID, nil)
	var receipt AccountPoolReceipt
	return err == nil && status == http.StatusOK && result.Code != nil && *result.Code == 0 &&
		json.Unmarshal(result.Data, &receipt) == nil && receipt.OperationKey == operationKey &&
		receipt.AuthorityID == authorityID && receipt.Status == "committed"
}

// AccountPoolRecoveryReader only reads terminal evidence. It uses the
// Provider's current administrator credential, independently of the old
// machine credential that submitted the operation.
type AccountPoolRecoveryReader interface {
	RecoverAccountPoolReceipt(ctx context.Context, id AccountPoolReceiptIdentity) (AccountPoolReceipt, bool)
}

func (s *sub2apiRelay) RecoverAccountPoolReceipt(ctx context.Context, id AccountPoolReceiptIdentity) (AccountPoolReceipt, bool) {
	if !id.Complete() {
		return AccountPoolReceipt{}, false
	}
	query := url.Values{"relay_key_id": {id.RelayKeyID}, "operation_key": {id.OperationKey}, "request_sha256": {id.RequestSHA256}}
	ctx = WithAccountPoolAuthority(ctx, id.AuthorityID)
	resp, err := s.doAdminRequest(ctx, http.MethodGet, scopedAccountPoolPath+"/recovery?"+query.Encode(), nil)
	if err != nil {
		return AccountPoolReceipt{}, false
	}
	defer resp.Body.Close()
	var result accountPoolResponse
	if json.NewDecoder(io.LimitReader(resp.Body, 16<<10)).Decode(&result) != nil {
		return AccountPoolReceipt{}, false
	}
	return result.receipt(id)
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
	if authorityID != "" && response.StatusCode == http.StatusOK && response.Header.Get(accountPoolAuthorityHeader) != authorityID {
		return response.StatusCode, result, ErrAccountPoolAuthority
	}
	err = json.NewDecoder(io.LimitReader(response.Body, 16<<10)).Decode(&result)
	return response.StatusCode, result, err
}
