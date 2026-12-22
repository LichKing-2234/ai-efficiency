package taskinference

import (
	"encoding/base64"
	"encoding/json"
	"strings"
	"testing"
	"time"

	"github.com/golang-jwt/jwt/v5"
)

const (
	testIntegration = "autowonder-example"
	testIssuer      = "https://identity.example.org/application/o/autowonder/"
	testGrant       = "2d668db5-797a-4bf6-8da9-ed07f188ab0d"
	testOperation   = "3a801697-fd58-4efa-a9c9-938a9fa3ef05"
)

var assertionTestTime = time.Date(2026, 12, 17, 2, 0, 0, 0, time.UTC)

func testAssertionClaims(kind string) jwt.MapClaims {
	claims := jwt.MapClaims{
		"iss": testIntegration, "aud": assertionAudience, "sub": "10037",
		"iat": assertionTestTime.Add(-time.Minute).Unix(), "exp": assertionTestTime.Add(time.Minute).Unix(),
		"kind": kind,
	}
	if kind == AssertionConsent {
		claims["employee_issuer"] = testIssuer
		claims["employee_subject"] = "employee-subject-example"
	} else {
		claims["grant_id"] = testGrant
		claims["operation_key"] = testOperation
		claims["request_sha256"] = strings.Repeat("2a", 32)
	}
	return claims
}

func testVerifier(t *testing.T) (*AssertionVerifier, []byte) {
	t.Helper()
	secret := []byte(strings.Repeat("test-assertion-key-", 2))
	verifier, err := NewAssertionVerifier(testIntegration, secret)
	if err != nil {
		t.Fatal(err)
	}
	return verifier, secret
}

func signTestAssertion(t *testing.T, method jwt.SigningMethod, claims jwt.MapClaims, key any) string {
	t.Helper()
	raw, err := jwt.NewWithClaims(method, claims).SignedString(key)
	if err != nil {
		t.Fatal(err)
	}
	return raw
}

func TestVerifyAssertionConsentAndExecute(t *testing.T) {
	verifier, secret := testVerifier(t)
	for _, kind := range []string{AssertionConsent, AssertionExecute} {
		t.Run(kind, func(t *testing.T) {
			claims := testAssertionClaims(kind)
			claims["aud"] = []string{assertionAudience}
			raw := signTestAssertion(t, jwt.SigningMethodHS256, claims, secret)
			got, err := verifier.Verify(raw, kind, assertionTestTime)
			if err != nil {
				t.Fatal(err)
			}
			want := Assertion{
				IntegrationID: testIntegration, RootDispatch: "10037", Kind: kind,
				IssuedAt: assertionTestTime.Add(-time.Minute), ExpiresAt: assertionTestTime.Add(time.Minute),
			}
			if kind == AssertionConsent {
				want.EmployeeIssuer = testIssuer
				want.EmployeeSubject = "employee-subject-example"
			} else {
				want.GrantID = testGrant
				want.OperationKey = testOperation
				want.RequestSHA256 = strings.Repeat("2a", 32)
			}
			if got != want {
				t.Fatal("verified assertion differs from the signed claims")
			}
		})
	}
}

func TestVerifyAssertionRejectsInvalidClaimShapes(t *testing.T) {
	verifier, secret := testVerifier(t)
	cases := []struct {
		name, kind, field string
		value             any
		remove            bool
	}{
		{name: "foreign integration", kind: AssertionConsent, field: "iss", value: "other-integration"},
		{name: "missing issuer", kind: AssertionConsent, field: "iss", remove: true},
		{name: "foreign audience", kind: AssertionConsent, field: "aud", value: "other-service"},
		{name: "extra audience", kind: AssertionConsent, field: "aud", value: []string{assertionAudience, "other-service"}},
		{name: "missing kind", kind: AssertionConsent, field: "kind", remove: true},
		{name: "missing issued at", kind: AssertionConsent, field: "iat", remove: true},
		{name: "missing expiration", kind: AssertionConsent, field: "exp", remove: true},
		{name: "expired", kind: AssertionConsent, field: "exp", value: assertionTestTime.Add(-assertionClockSkew - time.Second).Unix()},
		{name: "future issued at", kind: AssertionConsent, field: "iat", value: assertionTestTime.Add(assertionClockSkew + time.Second).Unix()},
		{name: "inverted lifetime", kind: AssertionConsent, field: "exp", value: assertionTestTime.Add(-time.Minute).Unix()},
		{name: "excess lifetime", kind: AssertionConsent, field: "exp", value: assertionTestTime.Add(4*time.Minute + time.Second).Unix()},
		{name: "fractional time", kind: AssertionConsent, field: "exp", value: float64(assertionTestTime.Unix()) + 30.5},
		{name: "negative root", kind: AssertionConsent, field: "sub", value: "-1"},
		{name: "zero root", kind: AssertionConsent, field: "sub", value: "0"},
		{name: "leading zero", kind: AssertionConsent, field: "sub", value: "010037"},
		{name: "plus root", kind: AssertionConsent, field: "sub", value: "+10037"},
		{name: "numeric root", kind: AssertionConsent, field: "sub", value: 10037},
		{name: "root overflow", kind: AssertionConsent, field: "sub", value: "9223372036854775808"},
		{name: "empty employee subject", kind: AssertionConsent, field: "employee_subject", value: ""},
		{name: "long employee subject", kind: AssertionConsent, field: "employee_subject", value: strings.Repeat("a", 256)},
		{name: "control in employee subject", kind: AssertionConsent, field: "employee_subject", value: "subject\nexample"},
		{name: "HTTP employee issuer", kind: AssertionConsent, field: "employee_issuer", value: "http://identity.example.org"},
		{name: "missing employee issuer authority", kind: AssertionConsent, field: "employee_issuer", value: "https:///application"},
		{name: "query in employee issuer", kind: AssertionConsent, field: "employee_issuer", value: testIssuer + "?x=y"},
		{name: "fragment in employee issuer", kind: AssertionConsent, field: "employee_issuer", value: testIssuer + "#"},
		{name: "employee issuer user info", kind: AssertionConsent, field: "employee_issuer", value: "https://employee@identity.example.org"},
		{name: "consent grant field", kind: AssertionConsent, field: "grant_id", value: testGrant},
		{name: "consent empty operation field", kind: AssertionConsent, field: "operation_key", value: ""},
		{name: "consent null digest field", kind: AssertionConsent, field: "request_sha256", value: nil},
		{name: "execute employee field", kind: AssertionExecute, field: "employee_subject", value: nil},
		{name: "execute unknown identity", kind: AssertionExecute, field: "employee_id", value: 10},
		{name: "execute wrong UUID version", kind: AssertionExecute, field: "operation_key", value: "3a801697-fd58-7efa-a9c9-938a9fa3ef05"},
		{name: "execute wrong UUID variant", kind: AssertionExecute, field: "operation_key", value: "3a801697-fd58-4efa-19c9-938a9fa3ef05"},
		{name: "execute uppercase grant", kind: AssertionExecute, field: "grant_id", value: strings.ToUpper(testGrant)},
		{name: "execute noncanonical grant", kind: AssertionExecute, field: "grant_id", value: "urn:uuid:" + testGrant},
		{name: "execute missing grant", kind: AssertionExecute, field: "grant_id", remove: true},
		{name: "execute uppercase digest", kind: AssertionExecute, field: "request_sha256", value: strings.Repeat("A", 64)},
		{name: "execute truncated digest", kind: AssertionExecute, field: "request_sha256", value: strings.Repeat("a", 63)},
	}
	for _, tt := range cases {
		t.Run(tt.name, func(t *testing.T) {
			claims := testAssertionClaims(tt.kind)
			if tt.remove {
				delete(claims, tt.field)
			} else {
				claims[tt.field] = tt.value
			}
			raw := signTestAssertion(t, jwt.SigningMethodHS256, claims, secret)
			if got, err := verifier.Verify(raw, tt.kind, assertionTestTime); got != (Assertion{}) || err != errInvalidAssertion {
				t.Fatal("invalid claims were accepted or leaked verification detail")
			}
		})
	}
}

func TestVerifyAssertionRejectsInvalidSignaturesAndEnvelopes(t *testing.T) {
	verifier, secret := testVerifier(t)
	claims := testAssertionClaims(AssertionConsent)
	valid := signTestAssertion(t, jwt.SigningMethodHS256, claims, secret)
	altered := strings.Split(valid, ".")
	altered[2] = base64.RawURLEncoding.EncodeToString(make([]byte, 32))
	cases := map[string]string{
		"unsecured":         signTestAssertion(t, jwt.SigningMethodNone, claims, jwt.UnsafeAllowNoneSignatureType),
		"other HMAC":        signTestAssertion(t, jwt.SigningMethodHS384, claims, secret),
		"other signing key": signTestAssertion(t, jwt.SigningMethodHS256, claims, []byte(strings.Repeat("x", 32))),
		"changed signature": strings.Join(altered, "."),
		"oversized":         strings.Repeat("a", maxAssertionSize+1),
		"invalid encoding":  "not.a.jwt",
	}
	for name, raw := range cases {
		t.Run(name, func(t *testing.T) {
			if got, err := verifier.Verify(raw, AssertionConsent, assertionTestTime); got != (Assertion{}) || err != errInvalidAssertion {
				t.Fatal("invalid signature or envelope was accepted")
			}
		})
	}
	if _, err := verifier.Verify(valid, AssertionExecute, assertionTestTime); err != errInvalidAssertion {
		t.Fatal("consent assertion authorized execution")
	}
}

func TestVerifyAssertionRejectsDuplicateClaims(t *testing.T) {
	verifier, secret := testVerifier(t)
	payload, err := json.Marshal(testAssertionClaims(AssertionConsent))
	if err != nil {
		t.Fatal(err)
	}
	duplicate := `{"employee_subject":"ambiguous",` + string(payload[1:])
	prefix := base64.RawURLEncoding.EncodeToString([]byte(`{"alg":"HS256","typ":"JWT"}`)) + "." +
		base64.RawURLEncoding.EncodeToString([]byte(duplicate))
	signature, err := jwt.SigningMethodHS256.Sign(prefix, secret)
	if err != nil {
		t.Fatal(err)
	}
	if _, err = verifier.Verify(prefix+"."+base64.RawURLEncoding.EncodeToString(signature), AssertionConsent,
		assertionTestTime); err != errInvalidAssertion {
		t.Fatal("duplicate authenticated claim accepted")
	}
}

func TestAssertionVerifierConfigurationAndSecretCopy(t *testing.T) {
	if verifier, err := NewAssertionVerifier(" ", make([]byte, 32)); verifier != nil || err == nil {
		t.Fatal("invalid integration accepted")
	}
	if verifier, err := NewAssertionVerifier(testIntegration, make([]byte, 31)); verifier != nil || err == nil {
		t.Fatal("short signing key accepted")
	}
	if verifier, err := NewAssertionVerifier(testIntegration, make([]byte, 257)); verifier != nil || err == nil {
		t.Fatal("oversized signing key accepted")
	}
	verifier, secret := testVerifier(t)
	claims := testAssertionClaims(AssertionConsent)
	claims["iat"] = assertionTestTime.Add(assertionClockSkew).Unix()
	claims["exp"] = assertionTestTime.Add(assertionClockSkew + maxAssertionLifetime).Unix()
	raw := signTestAssertion(t, jwt.SigningMethodHS256, claims, secret)
	clear(secret)
	if _, err := verifier.Verify(raw, AssertionConsent, assertionTestTime); err != nil {
		t.Fatal("valid assertion at clock and lifetime boundaries was rejected")
	}
}
