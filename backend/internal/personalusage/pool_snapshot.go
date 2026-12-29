package personalusage

import (
	"context"
	"slices"
	"strconv"

	"github.com/ai-efficiency/backend/internal/relay"
)

// Use the same version-checked metadata reader as AI setup. It resolves
// current membership every time, but can reuse the platform group directory.
type poolGroupLister interface {
	ListAllowedGroupsForUser(context.Context, int, int64, int64) ([]relay.Group, error)
}

func (s *Service) allowedPoolGroups(ctx context.Context, subject *resolvedSubject) ([]relay.Group, error) {
	if reader, ok := s.resolver.(poolGroupLister); ok {
		return reader.ListAllowedGroupsForUser(ctx, subject.providerID, subject.providerVersion, subject.relayUserID)
	}
	return subject.provider.ListAllowedGroupsForUser(ctx, subject.relayUserID)
}

// The aggregate can be displayed immediately. Directory information and
// live load never come from a stored snapshot, including legacy entries.
func poolAggregate(value relay.UserUsageGroupPoolUsageState) relay.UserUsageGroupPoolUsageState {
	value.UserConcurrency = nil
	value.UserConcurrencyUnavailable = false
	value.Groups = slices.Clone(value.Groups)
	for i := range value.Groups {
		value.Groups[i].Members = nil
		value.Groups[i].Accounts = nil
	}
	return value
}

func (s *Service) cachedPool(ctx context.Context, subject *resolvedSubject) *GroupPoolUsageResponse {
	c := s.poolCache
	if c == nil {
		return nil
	}
	key, err := c.cacheKey(poolDimensions(subject))
	if err != nil {
		return nil
	}
	current := c.read(ctx, key)
	now := c.now()
	if !c.usable(current, now) || current.GeneratedAt.IsZero() || current.GeneratedAt.After(now) ||
		!now.Before(current.GeneratedAt.Add(c.fresh+c.stale)) || (current.Value.Status != "ok" && current.Value.Status != "empty") {
		return nil
	}
	status := "fresh"
	if !now.Before(current.FreshUntil) {
		status = "stale"
	}
	c.record(status)
	return &GroupPoolUsageResponse{
		PoolUsage:          poolAggregate(current.Value),
		PoolUsageFreshness: PoolUsageFreshness{AsOf: &current.GeneratedAt, CacheStatus: status, SourceStatus: "ok", LivePending: true, DetailsDeferred: true},
	}
}

func (s *Service) loadPoolView(ctx context.Context, subject *resolvedSubject, reader relay.GroupOAuthPoolUsageReader, view PoolView) *GroupPoolUsageResponse {
	// A cold page needs the caller's live limit, not every pool member.
	// Start this independent read alongside the aggregate.
	var live chan relay.UserUsageGroupPoolUsageState
	if view == PoolSnapshot || view == PoolLive {
		live = make(chan relay.UserUsageGroupPoolUsageState, 1)
		liveCtx, cancel := context.WithCancel(ctx)
		defer cancel()
		go func() {
			var limit relay.UserUsageGroupPoolUsageState
			s.attachUserConcurrency(liveCtx, subject, &limit)
			live <- limit
		}()
	}
	load := func(ctx context.Context) (relay.UserUsageGroupPoolUsageState, error) {
		groups, err := s.allowedPoolGroups(ctx, subject)
		if err != nil {
			return relay.UserUsageGroupPoolUsageState{}, err
		}
		ids := make([]int64, 0, len(groups))
		for _, group := range groups {
			if group.ID > 0 {
				ids = append(ids, group.ID)
			}
		}
		pool, err := reader.ReadGroupOAuthPoolUsage(ctx, ids)
		return poolAggregate(pool), err
	}
	var response GroupPoolUsageResponse
	if s.poolCache != nil {
		result, err := s.poolCache.GetOrLoad(ctx, poolDimensions(subject), load)
		if err != nil {
			return unavailablePoolUsageResponse()
		}
		response.PoolUsage = poolAggregate(result.Value)
		response.PoolUsageFreshness = PoolUsageFreshness{AsOf: &result.AsOf, CacheStatus: result.CacheStatus, SourceStatus: "ok"}
	} else {
		pool, err := load(ctx)
		if err != nil {
			return unavailablePoolUsageResponse()
		}
		response.PoolUsage = pool
		response.PoolUsageFreshness = PoolUsageFreshness{AsOf: latestPoolAsOf(pool), CacheStatus: "uncached", SourceStatus: "ok"}
	}
	state := &response.PoolUsage
	if live != nil {
		response.PoolUsageFreshness.DetailsDeferred = true
		select {
		case limit := <-live:
			state.UserConcurrency = limit.UserConcurrency
			state.UserConcurrencyUnavailable = limit.UserConcurrencyUnavailable
		case <-ctx.Done():
			state.UserConcurrencyUnavailable = true
		}
		return &response
	}
	if view == PoolDetails {
		// Cached utilization is never proof of access to member or account
		// details. Check the current allowlist again before enrichment.
		groups, err := s.allowedPoolGroups(ctx, subject)
		if err != nil {
			return unavailablePoolUsageResponse()
		}
		allowed := make(map[string]bool, len(groups))
		for _, g := range groups {
			if g.ID > 0 {
				allowed[strconv.FormatInt(g.ID, 10)] = true
			}
		}
		state.Groups = slices.DeleteFunc(state.Groups, func(item relay.UserUsageGroupPoolUsageGroupItem) bool { return !allowed[item.GroupID] })
		if len(state.Groups) == 0 {
			*state = emptyGroupPoolUsage()
			return &response
		}
		s.attachPoolContext(ctx, subject, state.Groups)
	} else {
		s.enrichPool(ctx, subject, state)
	}
	return &response
}
