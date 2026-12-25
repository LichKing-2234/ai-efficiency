package teamusage

import (
	"context"
	"fmt"

	"github.com/ai-efficiency/backend/internal/relay"
)

// PeerTokens only projects IDs from the caller's already authorized roster.
// No returned entry means unavailable. A complete, sparse trend may report zero.
func (s *Service) PeerTokens(ctx context.Context, scope *PeerScope, params OverviewParams) (map[int64]int64, error) {
	window, err := normalizeOverviewParams(params)
	if err != nil {
		return nil, err
	}
	if scope == nil || scope.ProviderID <= 0 || scope.ProviderVersion <= 0 {
		return nil, ErrOutOfScope
	}
	ids := make([]int64, 0, len(scope.Members))
	for _, member := range scope.Members {
		if member.RelayUserID > 0 {
			ids = append(ids, member.RelayUserID)
		}
	}
	ids = sortedUniqueInt64s(ids)
	if len(ids) == 0 {
		return map[int64]int64{}, nil
	}

	if s.prewarmReader != nil {
		stats, outcome, readErr := s.prewarmReader.ReadAuthorizedStats(ctx, PrewarmReadRequest{
			ProviderID: scope.ProviderID, ProviderVersion: scope.ProviderVersion, Params: window, AuthorizedRelayUserIDs: ids,
		})
		if ctx.Err() != nil {
			return nil, ctx.Err()
		}
		if readErr == nil && outcome == PrewarmReadFullHit {
			return peerRangeTokens(ids, stats), nil
		}
	}

	load := func(loadCtx context.Context) (*teamUsageScopeOrigin, error) {
		provider, err := s.providerResolver.Resolve(loadCtx, scope.ProviderID)
		if err != nil {
			return nil, err
		}
		reader, ok := provider.(relay.TeamMemberTrendProvider)
		if !ok {
			return nil, ErrProviderUnsupported
		}
		return s.peerTokenOrigin(loadCtx, reader, ids, window)
	}
	var origin *teamUsageScopeOrigin
	if s.originCache != nil {
		// The shared cache contains only counts. Scope membership and the
		// local-user projection are revalidated for every reader.
		origin, err = s.originCache.GetOrLoad(ctx, OriginCacheKey{
			ProviderID: scope.ProviderID, ProviderVersion: scope.ProviderVersion, Params: window,
			ScopeVersion: "peer-tokens-v1", ScopeHash: prewarmRosterDigest(ids),
		}, load)
	} else {
		origin, err = load(ctx)
	}
	if err != nil {
		return nil, err
	}
	return peerRangeTokens(ids, origin.StatsByRelayUserID), nil
}

func peerRangeTokens(ids []int64, stats map[int64]relay.TeamUserUsageStats) map[int64]int64 {
	totals := make(map[int64]int64, len(ids))
	for _, id := range ids {
		stat := stats[id]
		if stat.UserID == id && stat.RangeTotalTokens != nil {
			totals[id] = *stat.RangeTotalTokens
		}
	}
	return totals
}

func (s *Service) peerTokenOrigin(ctx context.Context, reader relay.TeamMemberTrendProvider, ids []int64, window OverviewParams) (*teamUsageScopeOrigin, error) {
	// Sub2API's users-usage aggregate ignores range dates. Use the same
	// date-filtered batch trend as Team Overview, never a dashboard per user.
	ctx, cancel := context.WithTimeout(ctx, s.teamOverviewTrendTimeout)
	defer cancel()
	points, err := reader.GetUsageTrendForUsers(ctx, ids, relay.TeamMemberTrendParams(window))
	if err != nil {
		return nil, fmt.Errorf("read peer usage trend: %w", err)
	}
	origin := &teamUsageScopeOrigin{
		RelayUserIDs:       ids,
		StatsByRelayUserID: make(map[int64]relay.TeamUserUsageStats, len(ids)),
		PointsByUser:       make(map[int64][]relay.UsageTrendPoint, len(ids)),
	}
	for _, id := range ids {
		// Keep the cache's dense point shape without retaining trend details.
		origin.PointsByUser[id] = []relay.UsageTrendPoint{}
		_, total, complete, err := summarizePrewarmRange(points[id])
		if points[id] == nil || err != nil || !complete {
			origin.sourceErr = ErrPartialFailed
			continue
		}
		origin.StatsByRelayUserID[id] = relay.TeamUserUsageStats{UserID: id, RangeTotalTokens: &total}
	}
	return origin, nil
}
