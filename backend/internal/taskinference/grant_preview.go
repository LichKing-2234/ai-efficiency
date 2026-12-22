package taskinference

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"errors"
	"time"
)

const (
	grantPreviewPurpose = "ai-efficiency:autowonder:grant-preview:v1"
	grantPreviewTTL     = 2 * time.Minute
	grantPreviewSize    = 8 + sha256.Size
)

// GrantPreviewSigner signs an opaque view of a proposed grant with an AE-only
// key. The shared AutoWonder assertion key cannot issue a preview.
type GrantPreviewSigner struct {
	key []byte
}

func NewGrantPreviewSigner(secret string) (*GrantPreviewSigner, error) {
	if secret == "" {
		return nil, errors.New("AutoWonder grant preview requires an AE signing secret")
	}
	mac := hmac.New(sha256.New, []byte(secret))
	mac.Write([]byte(grantPreviewPurpose))
	return &GrantPreviewSigner{key: mac.Sum(nil)}, nil
}

func (s *GrantPreviewSigner) Sign(intent string, intentExpires time.Time, grant GrantInput, now time.Time) (string, time.Time, error) {
	expires := time.Unix(min(now.Add(grantPreviewTTL).Unix(), intentExpires.Unix(), grant.ExpiresAt.Unix()), 0).UTC()
	if !expires.After(now) {
		return "", time.Time{}, errors.New("AutoWonder grant preview is already expired")
	}
	var stamp [8]byte
	binary.BigEndian.PutUint64(stamp[:], uint64(expires.Unix()))
	proof, err := s.sign(stamp[:], intent, grant)
	if err != nil {
		return "", time.Time{}, err
	}
	return base64.RawURLEncoding.EncodeToString(append(stamp[:], proof...)), expires, nil
}

func (s *GrantPreviewSigner) Verify(raw, intent string, grant GrantInput, now time.Time) bool {
	if len(raw) != base64.RawURLEncoding.EncodedLen(grantPreviewSize) {
		return false
	}
	token, err := base64.RawURLEncoding.Strict().DecodeString(raw)
	if err != nil || len(token) != grantPreviewSize {
		return false
	}
	stamp, proof := token[:8], token[8:]
	expires := time.Unix(int64(binary.BigEndian.Uint64(stamp)), 0)
	if !expires.After(now) || expires.After(now.Add(grantPreviewTTL)) {
		return false
	}
	expected, err := s.sign(stamp, intent, grant)
	return err == nil && hmac.Equal(proof, expected)
}

func (s *GrantPreviewSigner) sign(stamp []byte, intent string, grant GrantInput) ([]byte, error) {
	grant.ExpiresAt = grant.ExpiresAt.UTC().Truncate(time.Microsecond)
	grant.UserUpdatedAt = grant.UserUpdatedAt.UTC()
	if grant.TokenValidAfter != nil {
		utc := grant.TokenValidAfter.UTC()
		grant.TokenValidAfter = &utc
	}
	encoded, err := json.Marshal(grant)
	if err != nil {
		return nil, err
	}
	intentDigest := sha256.Sum256([]byte(intent))
	mac := hmac.New(sha256.New, s.key)
	mac.Write(stamp)
	mac.Write(intentDigest[:])
	mac.Write(encoded)
	return mac.Sum(nil), nil
}
