package teamusage

import (
	"context"
	"fmt"
	"time"

	"github.com/ai-efficiency/backend/internal/kirocredits"
)

// Keep this projection independent of OverviewMember. In particular, adding a
// field to the representative view must never expose it to peers.
type PeerUsageRow struct {
	UserID      int    `json:"user_id"`
	DisplayName string `json:"display_name"`
	IsSelf      bool   `json:"is_self"`
	TotalTokens *int64 `json:"total_tokens"`
}

type PeerCreditRow struct {
	UserID  int      `json:"user_id"`
	Credits *float64 `json:"credits"`
}

type peerUsageSource interface {
	PeerScope(context.Context, int) (*PeerScope, error)
	VerifyPeerScope(context.Context, int, *PeerScope) error
	PeerTokens(context.Context, *PeerScope, OverviewParams) (map[int64]int64, error)
}

type peerCreditSource interface {
	Batch(context.Context, []kirocredits.UserRef, kirocredits.Params) kirocredits.TeamCredits
}

// PeerOverview provides the two independent reads for the read-only team tab.
type PeerOverview struct {
	usage   peerUsageSource
	credits peerCreditSource
}

func NewPeerOverview(usage peerUsageSource, credits peerCreditSource) *PeerOverview {
	return &PeerOverview{usage: usage, credits: credits}
}

// Each request resolves its own roster and rechecks it after the upstream
// read. Neither a successful tab probe nor a previous response is a grant.
func readPeerRows[T any](ctx context.Context, usage peerUsageSource, actorID int, params OverviewParams, project func(*PeerScope, OverviewParams) []T) ([]T, error) {
	window, err := normalizeOverviewParams(params)
	if err != nil {
		return nil, err
	}
	// Bound the exact trend fallback by calendar days, including across DST.
	start, _ := time.Parse(time.DateOnly, window.StartDate) // already normalized
	if window.EndDate > start.AddDate(0, 0, 29).Format(time.DateOnly) ||
		(window.Granularity == "hour" && window.StartDate != window.EndDate) {
		return nil, fmt.Errorf("%w: peer usage supports at most 30 days and hourly data for one day", ErrInvalidOverviewParams)
	}
	scope, err := usage.PeerScope(ctx, actorID)
	if err != nil {
		return nil, err
	}
	if scope == nil || len(scope.Members) == 0 {
		return nil, ErrPeerScopeDenied
	}
	rows := project(scope, window)
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	if err := usage.VerifyPeerScope(ctx, actorID, scope); err != nil {
		return nil, err
	}
	return rows, nil
}

func (p *PeerOverview) Members(ctx context.Context, actorID int, params OverviewParams) ([]PeerUsageRow, error) {
	return readPeerRows(ctx, p.usage, actorID, params, func(scope *PeerScope, window OverviewParams) []PeerUsageRow {
		members := scope.Members
		// If the Token read fails, the verified roster still lets Credits render.
		tokens, err := p.usage.PeerTokens(ctx, scope, window)
		rows := make([]PeerUsageRow, 0, len(members))
		for _, m := range members {
			row := PeerUsageRow{UserID: m.UserID, DisplayName: m.DisplayName, IsSelf: m.UserID == actorID}
			if total, ok := tokens[m.RelayUserID]; err == nil && ok && m.RelayUserID > 0 {
				row.TotalTokens = &total
			}
			rows = append(rows, row)
		}
		return rows
	})
}

func (p *PeerOverview) Credits(ctx context.Context, actorID int, params OverviewParams) ([]PeerCreditRow, error) {
	return readPeerRows(ctx, p.usage, actorID, params, func(scope *PeerScope, window OverviewParams) []PeerCreditRow {
		members := scope.Members
		refs := make([]kirocredits.UserRef, 0, len(members))
		for _, m := range members {
			if m.RelayUserID > 0 {
				refs = append(refs, kirocredits.UserRef{UserID: m.UserID, RelayUserID: m.RelayUserID})
			}
		}
		// Match both the Relay and local IDs against
		// the current roster and never forward its user objects or totals.
		amounts := make(map[kirocredits.UserRef]float64, len(refs))
		if p.credits != nil && len(refs) > 0 {
			batch := p.credits.Batch(ctx, refs, kirocredits.Params{
				StartDate: window.StartDate, EndDate: window.EndDate,
				// The peer table needs only the total, even for today's hourly
				// Token window. Use the daily aggregate and its warmed keys.
				Timezone: window.Timezone, Granularity: "day",
			})
			if batch.Available {
				for _, entry := range batch.Users {
					if entry.KeyFound && !entry.Partial && entry.Error == "" {
						amounts[kirocredits.UserRef{UserID: entry.UserID, RelayUserID: entry.RelayUserID}] = entry.Credits
					}
				}
			}
		}
		rows := make([]PeerCreditRow, 0, len(members))
		for _, m := range members {
			row := PeerCreditRow{UserID: m.UserID}
			if value, ok := amounts[kirocredits.UserRef{UserID: m.UserID, RelayUserID: m.RelayUserID}]; ok && m.RelayUserID > 0 {
				row.Credits = &value
			}
			rows = append(rows, row)
		}
		return rows
	})
}
