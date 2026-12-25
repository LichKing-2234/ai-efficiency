package tiboidentity

import (
	"crypto/rsa"
	"encoding/json"
	"errors"
	"io"
	"net/mail"
	"os"
	"strings"
	"time"

	jose "github.com/go-jose/go-jose/v4"
	"github.com/golang-jwt/jwt/v5"
)

const (
	assertionAudience  = "ae-tibo-wecom-identity"
	assertionType      = assertionAudience + "+jwt"
	assertionAlgorithm = "RS256"
)

var (
	errInvalidAssertion = errors.New("invalid Tibo identity assertion")
	errTrustUnavailable = errors.New("Tibo identity public keys unavailable")
)

type senderProof struct {
	jwt.RegisteredClaims
	Tenant      string `json:"tenant"`
	BotID       string `json:"bot_id"`
	UserID      string `json:"userid"`
	Email       string `json:"email"`
	CallbackRef string `json:"callback_ref"`
}

func (cfg Config) verifyAssertion(req request, now time.Time) (*senderProof, error) {
	parser := jwt.NewParser(
		jwt.WithValidMethods([]string{assertionAlgorithm}), jwt.WithStrictDecoding(),
		jwt.WithExpirationRequired(), jwt.WithIssuedAt(), jwt.WithIssuer(cfg.Issuer),
		jwt.WithAudience(assertionAudience), jwt.WithTimeFunc(func() time.Time { return now }),
	)
	header, rest, ok := strings.Cut(req.assertion, ".")
	payload, _, hasSignature := strings.Cut(rest, ".")
	if !ok || !hasSignature || !validAssertionObjects(parser, header, payload) {
		return nil, errInvalidAssertion
	}
	var proof senderProof
	token, err := parser.ParseWithClaims(req.assertion, &proof, func(token *jwt.Token) (any, error) {
		kid, _ := token.Header["kid"].(string)
		if token.Header["typ"] != assertionType || !opaqueID.MatchString(kid) {
			return nil, errInvalidAssertion
		}
		return cfg.publicKey(kid, now)
	})
	if err != nil {
		return nil, err
	}
	if !token.Valid {
		return nil, errInvalidAssertion
	}
	email, err := mail.ParseAddress(proof.Email)
	if err != nil || email.Name != "" || email.Address != proof.Email || len(proof.Email) > 254 ||
		proof.Tenant != req.tenant || proof.BotID != cfg.BotID || proof.UserID != req.userid ||
		len(proof.Audience) != 1 || !opaqueID.MatchString(proof.ID) || !opaqueID.MatchString(proof.CallbackRef) ||
		proof.IssuedAt == nil || !proof.ExpiresAt.After(proof.IssuedAt.Time) ||
		proof.ExpiresAt.Sub(proof.IssuedAt.Time) > maxAssertionAge {
		return nil, errInvalidAssertion
	}
	return &proof, nil
}

func validAssertionObjects(parser *jwt.Parser, header, payload string) bool {
	headerData, err := parser.DecodeSegment(header)
	if err != nil {
		return false
	}
	headers, ok := jsonObject(headerData)
	if !ok || len(headers) != 3 || headers["alg"] == nil || headers["kid"] == nil || headers["typ"] == nil {
		return false
	}
	payloadData, err := parser.DecodeSegment(payload)
	if err != nil {
		return false
	}
	claims, ok := jsonObject(payloadData)
	if !ok || len(claims) != 10 {
		return false
	}
	for _, name := range []string{"iss", "aud", "iat", "exp", "jti", "tenant", "bot_id", "userid", "email", "callback_ref"} {
		if claims[name] == nil {
			return false
		}
	}
	var issuedAt, expiresAt int64
	return json.Unmarshal(claims["iat"], &issuedAt) == nil && issuedAt > 0 &&
		json.Unmarshal(claims["exp"], &expiresAt) == nil && expiresAt > issuedAt
}

func (cfg Config) publicKey(kid string, now time.Time) (*rsa.PublicKey, error) {
	keys, err := cfg.publicKeys(now)
	if err != nil {
		return nil, err
	}
	if keys[kid] == nil {
		return nil, errInvalidAssertion
	}
	return keys[kid], nil
}

func (cfg Config) publicKeys(now time.Time) (map[string]*rsa.PublicKey, error) {
	if !cfg.KeyTrustUntil.After(now) {
		return nil, errTrustUnavailable
	}
	data, err := readBounded(cfg.JWKSFile, 16384)
	if err != nil {
		return nil, errTrustUnavailable
	}
	var set jose.JSONWebKeySet
	if json.Unmarshal(data, &set) != nil || len(set.Keys) == 0 {
		return nil, errTrustUnavailable
	}
	keys := make(map[string]*rsa.PublicKey, len(set.Keys))
	for _, key := range set.Keys {
		public, ok := key.Key.(*rsa.PublicKey)
		if !ok || !key.Valid() || public.N.BitLen() < 2048 || !opaqueID.MatchString(key.KeyID) ||
			key.Algorithm != assertionAlgorithm || key.Use != "sig" || keys[key.KeyID] != nil {
			return nil, errTrustUnavailable
		}
		keys[key.KeyID] = public
	}
	return keys, nil
}

func readBounded(path string, limit int64) ([]byte, error) {
	file, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer file.Close()
	data, err := io.ReadAll(io.LimitReader(file, limit+1))
	if int64(len(data)) > limit {
		return nil, errors.New("Tibo identity configuration file exceeds limit")
	}
	return data, err
}
