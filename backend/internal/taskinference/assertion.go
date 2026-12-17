package taskinference

import (
	"bytes"
	"encoding/json"
	"errors"
	"net/url"
	"regexp"
	"strconv"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"

	"github.com/golang-jwt/jwt/v5"
	"github.com/google/uuid"
)

const (
	AssertionConsent = "consent"
	AssertionExecute = "execute"

	assertionAudience    = "ai-efficiency:autowonder-task"
	maxAssertionSize     = 8192
	maxAssertionLifetime = 5 * time.Minute
	assertionClockSkew   = 15 * time.Second
)

var (
	errInvalidAssertion  = errors.New("invalid AutoWonder assertion")
	integrationIDPattern = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$`)
	assertionHashPattern = regexp.MustCompile(`^[0-9a-f]{64}$`)
)

// Assertion identifies the root dispatch and exactly one authorized action.
type Assertion struct {
	IntegrationID   string
	RootDispatch    string
	Kind            string
	EmployeeIssuer  string
	EmployeeSubject string
	GrantID         string
	OperationKey    string
	RequestSHA256   string
	IssuedAt        time.Time
	ExpiresAt       time.Time
}

type AssertionVerifier struct {
	integrationID string
	signingSecret []byte
}

func NewAssertionVerifier(integrationID string, signingSecret []byte) (*AssertionVerifier, error) {
	if !integrationIDPattern.MatchString(integrationID) || len(signingSecret) < 32 || len(signingSecret) > 256 {
		return nil, errors.New("invalid AutoWonder assertion verifier configuration")
	}
	return &AssertionVerifier{integrationID: integrationID, signingSecret: bytes.Clone(signingSecret)}, nil
}

func (v *AssertionVerifier) Verify(raw string, expectedKind string, now time.Time) (Assertion, error) {
	if v == nil || len(v.signingSecret) < 32 || raw == "" || len(raw) > maxAssertionSize || now.IsZero() ||
		(expectedKind != AssertionConsent && expectedKind != AssertionExecute) {
		return Assertion{}, errInvalidAssertion
	}

	claims := &assertionClaims{}
	parser := jwt.NewParser(
		jwt.WithValidMethods([]string{jwt.SigningMethodHS256.Alg()}),
		jwt.WithIssuer(v.integrationID),
		jwt.WithAudience(assertionAudience),
		jwt.WithExpirationRequired(),
		jwt.WithIssuedAt(),
		jwt.WithTimeFunc(func() time.Time { return now }),
		jwt.WithLeeway(assertionClockSkew),
		jwt.WithStrictDecoding(),
	)
	token, err := parser.ParseWithClaims(raw, claims, func(token *jwt.Token) (any, error) {
		kind, hasType := token.Header["typ"]
		if token.Method != jwt.SigningMethodHS256 ||
			(hasType && (kind != "JWT" || len(token.Header) != 2)) ||
			(!hasType && len(token.Header) != 1) {
			return nil, errInvalidAssertion
		}
		return v.signingSecret, nil
	})
	if err != nil || token == nil || !token.Valid {
		return Assertion{}, errInvalidAssertion
	}

	kind, _ := claims.MapClaims["kind"].(string)
	rootDispatch, _ := claims.GetSubject()
	id, idErr := strconv.ParseInt(rootDispatch, 10, 64)
	audience, audErr := claims.GetAudience()
	issuedAt, iatErr := assertionDate(claims.MapClaims["iat"])
	expiresAt, expErr := assertionDate(claims.MapClaims["exp"])
	if kind != expectedKind || idErr != nil || id < 1 || rootDispatch != strconv.FormatInt(id, 10) ||
		audErr != nil || len(audience) != 1 || audience[0] != assertionAudience ||
		iatErr != nil || expErr != nil || !expiresAt.After(issuedAt) || expiresAt.After(issuedAt.Add(maxAssertionLifetime)) {
		return Assertion{}, errInvalidAssertion
	}
	result := Assertion{
		IntegrationID: v.integrationID, RootDispatch: rootDispatch, Kind: kind,
		IssuedAt: issuedAt, ExpiresAt: expiresAt,
	}
	switch kind {
	case AssertionConsent:
		result.EmployeeIssuer, _ = claims.MapClaims["employee_issuer"].(string)
		result.EmployeeSubject, _ = claims.MapClaims["employee_subject"].(string)
		if len(claims.MapClaims) != 8 || !validEmployeeIssuer(result.EmployeeIssuer) ||
			len(result.EmployeeSubject) == 0 || len(result.EmployeeSubject) > 255 ||
			strings.TrimSpace(result.EmployeeSubject) != result.EmployeeSubject ||
			strings.ContainsFunc(result.EmployeeSubject, unicode.IsControl) ||
			strings.ContainsRune(result.EmployeeSubject, unicode.ReplacementChar) {
			return Assertion{}, errInvalidAssertion
		}
	case AssertionExecute:
		result.GrantID, _ = claims.MapClaims["grant_id"].(string)
		result.OperationKey, _ = claims.MapClaims["operation_key"].(string)
		result.RequestSHA256, _ = claims.MapClaims["request_sha256"].(string)
		if len(claims.MapClaims) != 9 || !validAssertionUUID(result.GrantID) || !validAssertionUUID(result.OperationKey) ||
			!assertionHashPattern.MatchString(result.RequestSHA256) {
			return Assertion{}, errInvalidAssertion
		}
	}
	return result, nil
}

func assertionDate(value any) (time.Time, error) {
	number, ok := value.(json.Number)
	if !ok {
		return time.Time{}, errInvalidAssertion
	}
	seconds, err := number.Int64()
	if err != nil || seconds <= 0 {
		return time.Time{}, errInvalidAssertion
	}
	return time.Unix(seconds, 0).UTC(), nil
}

func validEmployeeIssuer(value string) bool {
	if len(value) > 2048 || !strings.HasPrefix(value, "https://") || strings.ContainsAny(value, "?#") {
		return false
	}
	issuer, err := url.Parse(value)
	return err == nil && issuer.Hostname() != "" && issuer.User == nil && issuer.String() == value
}

func validAssertionUUID(value string) bool {
	id, err := uuid.Parse(value)
	return err == nil && id.Version() == 4 && id.Variant() == uuid.RFC4122 && value == id.String()
}

type assertionClaims struct{ jwt.MapClaims }

// Reject duplicate claims so every signed field has one interpretation.
func (c *assertionClaims) UnmarshalJSON(data []byte) error {
	if !utf8.Valid(data) {
		return errInvalidAssertion
	}
	decoder := json.NewDecoder(bytes.NewReader(data))
	decoder.UseNumber()
	start, err := decoder.Token()
	if err != nil || start != json.Delim('{') {
		return errInvalidAssertion
	}
	c.MapClaims = make(jwt.MapClaims)
	for decoder.More() {
		keyToken, err := decoder.Token()
		key, ok := keyToken.(string)
		if err != nil || !ok {
			return errInvalidAssertion
		}
		if _, exists := c.MapClaims[key]; exists {
			return errInvalidAssertion
		}
		var value any
		if err := decoder.Decode(&value); err != nil {
			return errInvalidAssertion
		}
		c.MapClaims[key] = value
	}
	_, err = decoder.Token()
	return err
}
