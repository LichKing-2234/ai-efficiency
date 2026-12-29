package personalusage

import (
	"context"
	"errors"
	"time"

	"github.com/ai-efficiency/backend/internal/relay"
)

const (
	recentStatsFreshTTL = 30 * time.Second
	recentStatsTimeout  = 10 * time.Second
)

// Keep the window end with the aggregate. Cache completion can be later.
type recentSample struct {
	AsOf  time.Time             `json:"as_of"`
	Stats relay.UserRecentStats `json:"stats"`
}

// RecentStats always returns the current actor's five-minute window. A page
// view can also request best-effort preparation of the separate history card.
func (s *Service) RecentStats(ctx context.Context, actorID int, prepareHistory bool) (*RecentStatsResponse, error) {
	subject, err := s.resolveSubjectWithOptions(ctx, actorID, false)
	if err != nil {
		return nil, err
	}
	if !subject.configured {
		return &RecentStatsResponse{Error: "not_configured"}, nil
	}
	return s.recentStats(ctx, subject, prepareHistory)
}

func (s *Service) recentStats(ctx context.Context, subject *resolvedSubject, prepareHistory bool) (*RecentStatsResponse, error) {
	reader, ok := subject.provider.(relay.UserRecentStatsReader)
	if !ok {
		return &RecentStatsResponse{Error: "unsupported"}, nil
	}
	load := func(loadCtx context.Context) (recentSample, error) {
		readCtx, cancel := context.WithTimeout(loadCtx, recentStatsTimeout)
		defer cancel()
		asOf := time.Now().UTC()
		if s.recentCache != nil {
			asOf = s.recentCache.now().UTC()
		}
		stats, err := reader.ReadUserRecentStats(readCtx, subject.login, subject.password, subject.relayUserID, asOf)
		if err != nil {
			return recentSample{}, err
		}
		if stats == nil {
			return recentSample{}, relay.ErrRecentUsageIncomplete
		}
		return recentSample{AsOf: asOf, Stats: *stats}, nil
	}
	var result auxCacheResult[recentSample]
	var err error
	if s.recentCache != nil {
		result, err = s.recentCache.GetOrLoad(ctx, statsDimensions(subject), load)
	} else {
		result.Value, err = load(ctx)
	}
	if err != nil {
		if errors.Is(err, relay.ErrUsageLoginRateLimited) {
			return nil, relay.ErrUsageLoginRateLimited
		}
		if denied := usageAccessError(err); denied != nil {
			return nil, denied
		}
		if errors.Is(err, relay.ErrRecentUsageIncomplete) {
			return &RecentStatsResponse{Error: "incomplete"}, nil
		}
		return &RecentStatsResponse{Error: statsFailureCode(err)}, nil
	}
	if prepareHistory && ctx.Err() == nil {
		s.prepareStats(subject)
	}
	return &RecentStatsResponse{Available: true, Stats: &result.Value.Stats, AsOf: &result.Value.AsOf, CacheStatus: result.CacheStatus}, nil
}
