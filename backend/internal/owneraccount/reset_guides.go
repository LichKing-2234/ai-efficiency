package owneraccount

import (
	"context"
	"fmt"
	"slices"
	"sort"
	"strings"
	"time"

	"entgo.io/ent/dialect/sql"
	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/user"
	"github.com/ai-efficiency/backend/internal/adminuseraccess"
	"github.com/ai-efficiency/backend/internal/relay"
)

// ResetGuide is safe to show to a group subscriber. Do not return the upstream
// identities, account IDs or per-account balances used to derive it.
type ResetGuide struct {
	Enabled     bool         `json:"enabled"`
	Owners      []ResetOwner `json:"owners"`
	Unavailable bool         `json:"unavailable,omitempty"`
}

type ResetOwner struct {
	Name    string `json:"name"`
	Self    bool   `json:"self"`
	Credits string `json:"credits"`
}

// ResetGuides receives only the requester's verified unlimited subscriptions.
// A cached credit snapshot can guide navigation but can never authorize a spend.
func (s *Service) ResetGuides(ctx context.Context, provider *ent.RelayProvider, actorID int, groupIDs []int64) (map[int64]*ResetGuide, error) {
	if len(groupIDs) == 0 || provider == nil || !provider.Enabled || !provider.IsPrimary {
		return nil, nil
	}
	if _, err := s.loadActor(ctx, actorID); err != nil {
		return nil, err
	}
	accounts, err := s.runtime.CurrentOwnerAccounts(ctx, provider.ID, provider.ConfigurationVersion, platformOpenAI)
	if err != nil {
		return nil, err
	}
	wanted := make(map[int64]bool, len(groupIDs))
	for _, id := range groupIDs {
		wanted[id] = true
	}
	guides := make(map[int64]*ResetGuide)
	byEmail := make(map[string]map[int64]string)
	now := time.Now()
	for _, account := range accounts {
		if !isOwnerAccount(account) || !strings.EqualFold(account.Status, "active") {
			continue
		}
		credential, name := ownerEmails(account)
		for _, groupID := range account.GroupIDs {
			if !wanted[groupID] {
				continue
			}
			if guides[groupID] == nil {
				guides[groupID] = &ResetGuide{Enabled: s.options.MutationsEnabled, Owners: []ResetOwner{}}
			}
			for _, email := range []string{credential, name} {
				if email == "" {
					continue
				}
				if byEmail[email] == nil {
					byEmail[email] = make(map[int64]string)
				}
				byEmail[email][groupID] = mergeCreditStatus(byEmail[email][groupID], account.ResetCredits, now)
			}
		}
	}
	if len(byEmail) == 0 {
		return guides, nil
	}
	emails := make([]any, 0, len(byEmail))
	for email := range byEmail {
		emails = append(emails, email)
	}
	// BTRIM defaults to ASCII space only. Use the Unicode whitespace set of
	// strings.TrimSpace so this prefilter agrees with the owner console.
	const whitespace = "\t\n\v\f\r \u0085\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"
	owners, err := s.client.User.Query().Where(func(q *sql.Selector) {
		q.Where(sql.P(func(b *sql.Builder) {
			b.WriteString("LOWER(BTRIM(").Ident(q.C(user.FieldEmail)).Comma().Arg(whitespace).
				WriteString(")) IN (").Args(emails...).WriteString(")")
		}))
	}).Select(user.FieldID, user.FieldUsername, user.FieldEmail, user.FieldRelayDisabledAt).All(ctx)
	if err != nil {
		return nil, fmt.Errorf("find group custodians: %w", err)
	}
	ids := make([]int, 0, len(owners))
	for _, owner := range owners {
		ids = append(ids, owner.ID)
	}
	offboarding, err := adminuseraccess.OffboardingFactsForUsers(ctx, s.client, ids)
	if err != nil {
		return nil, err
	}
	for _, owner := range owners {
		label, _, _ := strings.Cut(strings.TrimSpace(owner.Username), "@")
		if label == "" || adminuseraccess.Disabled(owner, offboarding[owner.ID].Succeeded) {
			continue
		}
		for id, credits := range byEmail[normalizeEmail(owner.Email)] {
			guides[id].Owners = append(guides[id].Owners, ResetOwner{Name: label, Self: owner.ID == actorID, Credits: credits})
		}
	}
	for _, guide := range guides {
		sort.Slice(guide.Owners, func(i, j int) bool {
			a, b := guide.Owners[i], guide.Owners[j]
			if a.Self != b.Self {
				return a.Self
			}
			return a.Name < b.Name
		})
	}
	return guides, nil
}

// One live credit suffices for a custodian. A missing snapshot never proves zero.
func mergeCreditStatus(previous string, credits *relay.OwnerAccountResetCredits, now time.Time) string {
	if previous == "available" {
		return previous
	}
	if credits == nil {
		return "unknown"
	}
	if credits.Available > 0 && slices.ContainsFunc(credits.ExpiresAt, now.Before) {
		return "available"
	}
	if previous == "unknown" || credits.IncompleteExpiry {
		return "unknown"
	}
	return "none"
}
