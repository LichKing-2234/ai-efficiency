package personalusage

import (
	"context"
	"time"
)

// HistorySnapshot pairs the last exact all-time average with independent
// five-minute rates. The average's completion time does not move on reads.
type HistorySnapshot struct {
	PreviousAverage
	Rpm       int64     `json:"rpm"`
	Tpm       int64     `json:"tpm"`
	RatesAsOf time.Time `json:"rates_as_of"`
}

// Use the same verified, fresh-only recent read as the personal page. This
// normally hits its 30-second cache and never reuses historical rates. When
// either projection is missing the caller can still use the exact stats path.
func (s *Service) historySnapshot(ctx context.Context, subject *resolvedSubject) (*StatsResponse, error) {
	recent, err := s.recentStats(ctx, subject, false)
	if err != nil || !recent.Available {
		return nil, err
	}
	average, ok := s.previousAverage(ctx, statsDimensions(subject))
	if !ok {
		return nil, nil
	}
	if ctx.Err() == nil && !s.statsCache.now().Before(average.AsOf.Add(usageStatsFreshTTL)) {
		s.prepareStats(subject)
	}
	return &StatsResponse{
		Available: true, AsOf: &average.AsOf, CacheStatus: "snapshot",
		Snapshot: &HistorySnapshot{
			PreviousAverage: average, Rpm: recent.Stats.Rpm, Tpm: recent.Stats.Tpm, RatesAsOf: *recent.AsOf,
		},
	}, nil
}
