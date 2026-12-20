package teamaccount

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"unicode/utf8"

	"github.com/ai-efficiency/backend/internal/relay"
)

// Relay limits usernames to 100 bytes. Keep the unique login suffix and the
// end of a long department path, where the team's own name is located.
func relayDisplayName(departmentLabel, login string) string {
	const maxBytes = 100
	label := strings.Join(strings.Fields(departmentLabel), " ")
	suffix := " (" + login + ")"
	if label == "" || label == login || len(suffix) >= maxBytes {
		return login
	}
	if len(label)+len(suffix) > maxBytes {
		start := len(label) + len(suffix) + len("…") - maxBytes
		for start < len(label) && !utf8.RuneStart(label[start]) {
			start++
		}
		if start >= len(label) {
			return login
		}
		label = strings.TrimSpace(label[start:])
		if label == "" {
			return login
		}
		label = "…" + label
	}
	return label + suffix
}

type RelayNameResult struct {
	DisplayName string `json:"display_name"`
	Updated     bool   `json:"updated"`
}

// SyncRelayName upgrades a generated label on request. Opening a list or
// account detail never writes to Relay, and a hand-edited label is preserved.
func (s *Service) SyncRelayName(ctx context.Context, actorUserID int, isAdmin bool, accountID int) (*RelayNameResult, error) {
	account, err := s.loadAccount(ctx, accountID)
	if err != nil {
		return nil, err
	}
	if err := s.assertOwner(ctx, actorUserID, isAdmin, accountID); err != nil {
		return nil, err
	}
	path := s.departmentLabel(ctx, account.DepartmentExternalID, "")
	if path == "" {
		return nil, &ValidationError{Message: "current department name unavailable"}
	}
	alias := account.RelayUsername
	if !strings.HasPrefix(alias, teamUsernamePrefix) || account.RelayEmail != alias+"@"+EmailDomain || account.RelayUserID <= 0 {
		return nil, &ConflictError{Message: "unexpected team login identity"}
	}
	desired := relayDisplayName(path, alias)
	provider, err := s.resolver.Resolve(ctx, account.RelayProviderID)
	if err != nil {
		return nil, fmt.Errorf("resolve relay provider: %w", err)
	}
	matches := func(u *relay.User) bool {
		return u != nil && u.ID == account.RelayUserID && u.Email == account.RelayEmail &&
			u.Role == "user" && u.Notes == teamProvisioningNote
	}
	current, err := provider.GetUser(ctx, account.RelayUserID)
	if err != nil {
		return nil, fmt.Errorf("read relay user: %w", err)
	}
	if !matches(current) {
		return nil, &ConflictError{Message: "relay account identity does not match"}
	}
	if current.Username == desired {
		return &RelayNameResult{DisplayName: desired}, nil
	}
	if current.Username != alias {
		return nil, &ConflictError{Message: "relay username has been customized"}
	}

	// A lost response is ambiguous. Check the existing identity once instead
	// of issuing another update or returning the upstream error body.
	_, updateErr := provider.UpdateUser(ctx, account.RelayUserID, relay.UpdateUserRequest{Username: desired})
	saved, err := provider.GetUser(ctx, account.RelayUserID)
	if err != nil || !matches(saved) || saved.Username != desired {
		if updateErr != nil {
			return nil, errors.New("relay name update failed or could not be confirmed")
		}
		return nil, errors.New("relay display name could not be verified")
	}
	if err := s.recordStandaloneEvent(ctx, accountID, actorUserID, 0, "relay_name_synced", map[string]any{
		"relay_user_id": account.RelayUserID,
	}); err != nil {
		return nil, err
	}
	return &RelayNameResult{DisplayName: desired, Updated: true}, nil
}
