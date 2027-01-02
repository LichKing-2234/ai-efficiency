package relayplanning

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"fmt"
	"strings"
)

// The operation key comes from a server-issued preview and names the actor,
// provider and group. The MAC also binds the local person and reviewed facts.
func (s *Service) signFirstJoinPreview(key string, userID int, digest string) string {
	mac := hmac.New(sha256.New, []byte(s.firstJoinPreviewSecret))
	_, _ = fmt.Fprintf(mac, "ae-relay-first-join-preview:v1\n%s\n%d\n%s", key, userID, digest)
	return digest + "." + base64.RawURLEncoding.EncodeToString(mac.Sum(nil))
}

func (s *Service) verifyFirstJoinPreview(key string, userID int, proof string) (string, bool) {
	digest, _, ok := strings.Cut(proof, ".")
	if !ok || len(proof) != len("sha256:")+sha256.Size*2+1+base64.RawURLEncoding.EncodedLen(sha256.Size) ||
		s.firstJoinPreviewSecret == "" || !strings.HasPrefix(digest, "sha256:") {
		return "", false
	}
	raw, err := hex.DecodeString(strings.TrimPrefix(digest, "sha256:"))
	if err != nil || len(raw) != sha256.Size ||
		!hmac.Equal([]byte(proof), []byte(s.signFirstJoinPreview(key, userID, digest))) {
		return "", false
	}
	return digest, true
}
