package taskinference

import (
	"errors"
	"strconv"
	"strings"
	"time"
	"unicode"

	"github.com/ai-efficiency/backend/ent"
	"github.com/golang-jwt/jwt/v5"
)

const grantBindingReceiptAudience = "autowonder:ae-task-grant"

var errInvalidGrantBindingReceipt = errors.New("invalid AutoWonder grant binding receipt")

// SignGrantBindingReceipt signs the exact persisted grant for transfer through
// the employee's browser. Its audience and kind are distinct from the incoming
// consent and execution assertions.
func (v *AssertionVerifier) SignGrantBindingReceipt(grant *ent.AutoWonderTaskGrant, now time.Time) (string, error) {
	if v == nil || len(v.signingSecret) < 32 || grant == nil || now.IsZero() ||
		grant.IntegrationID != v.integrationID || grant.RevokedAt != nil ||
		!grant.ExpiresAt.After(now) || !validAssertionUUID(grant.PublicID) ||
		!validEmployeeIssuer(grant.OidcIssuer) || !validEmployeeSubject(grant.OidcSubject) ||
		grant.BudgetMicros <= 0 || !validGrantBindingRoute(grant.Model, grant.Protocol) {
		return "", errInvalidGrantBindingReceipt
	}
	rootID, err := strconv.ParseInt(grant.RootDispatch, 10, 64)
	if err != nil || rootID <= 0 || strconv.FormatInt(rootID, 10) != grant.RootDispatch {
		return "", errInvalidGrantBindingReceipt
	}
	issuedAt := now.Unix()
	grantExpiresAt := grant.ExpiresAt.Unix()
	expiresAt := min(now.Add(maxAssertionLifetime).Unix(), grantExpiresAt)
	if issuedAt <= 0 || expiresAt <= issuedAt {
		return "", errInvalidGrantBindingReceipt
	}

	return jwt.NewWithClaims(jwt.SigningMethodHS256, jwt.MapClaims{
		"iss":              grant.IntegrationID,
		"aud":              grantBindingReceiptAudience,
		"sub":              grant.RootDispatch,
		"kind":             "grant",
		"employee_issuer":  grant.OidcIssuer,
		"employee_subject": grant.OidcSubject,
		"grant_id":         grant.PublicID,
		"model":            grant.Model,
		"protocol":         grant.Protocol,
		"budget_micros":    grant.BudgetMicros,
		"grant_expires_at": grantExpiresAt,
		"iat":              issuedAt,
		"exp":              expiresAt,
	}).SignedString(v.signingSecret)
}

func validGrantBindingRoute(model, protocol string) bool {
	if model == "" || len(model) > 255 || strings.TrimSpace(model) != model || strings.ContainsFunc(model, unicode.IsControl) ||
		strings.ContainsRune(model, unicode.ReplacementChar) {
		return false
	}
	switch protocol {
	case "chat_completions", "messages", "responses":
		return true
	default:
		return false
	}
}
