package adminuseraccess

import (
	"testing"
	"time"

	"github.com/ai-efficiency/backend/ent"
)

// TestDisabledIgnoresTokenFreshnessFloor locks the distinction between a token
// revocation watermark and a locally disabled account. OIDC back-channel logout
// writes users.token_valid_after on ordinary logout; treating that floor as
// "disabled" hid the owner-account console and dropped active approvers until
// the column was cleared by hand.
func TestDisabledIgnoresTokenFreshnessFloor(t *testing.T) {
	t.Parallel()

	floor := time.Date(2026, 12, 8, 6, 58, 13, 0, time.UTC)
	relayDisabledAt := time.Date(2026, 12, 9, 0, 0, 0, 0, time.UTC)

	tests := []struct {
		name                 string
		user                 *ent.User
		offboardingSucceeded bool
		want                 bool
	}{
		{name: "nil user", user: nil, want: true},
		{name: "active user", user: &ent.User{}, want: false},
		{name: "token freshness floor only", user: &ent.User{TokenValidAfter: &floor}, want: false},
		{name: "token floor with succeeded offboarding", user: &ent.User{TokenValidAfter: &floor}, offboardingSucceeded: true, want: true},
		{name: "relay access disabled", user: &ent.User{RelayDisabledAt: &relayDisabledAt}, want: true},
		{
			name:                 "relay access disabled with token floor",
			user:                 &ent.User{TokenValidAfter: &floor, RelayDisabledAt: &relayDisabledAt},
			offboardingSucceeded: true,
			want:                 true,
		},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			if got := Disabled(tt.user, tt.offboardingSucceeded); got != tt.want {
				t.Fatalf("Disabled() = %v, want %v", got, tt.want)
			}
			if status := Derive(tt.user, "ciphertext", tt.offboardingSucceeded); (status == StatusDisabled) != tt.want {
				t.Fatalf("Derive() = %q, want disabled=%v", status, tt.want)
			}
		})
	}
}

// TestDeriveTokenFloorStillUsesCredentials proves a revoked-token user is
// classified by credentials, not hidden from every access-status filter.
func TestDeriveTokenFloorStillUsesCredentials(t *testing.T) {
	t.Parallel()

	floor := time.Date(2026, 12, 8, 6, 58, 13, 0, time.UTC)
	user := &ent.User{TokenValidAfter: &floor}
	if got := Derive(user, "ciphertext", false); got != StatusConfigured {
		t.Fatalf("Derive(configured) = %q, want %q", got, StatusConfigured)
	}
	if got := Derive(user, "  ", false); got != StatusMissingCredential {
		t.Fatalf("Derive(missing) = %q, want %q", got, StatusMissingCredential)
	}
}
