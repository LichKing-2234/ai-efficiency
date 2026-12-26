package personalusage

import (
	"context"
	"encoding/json"
	"time"
)

// Only this optional, timestamped scalar outlives the ordinary stats cache.
// It cannot satisfy a fresh read or extend the stale-if-error deadline.
const previousAverageTTL = 24 * time.Hour

type PreviousAverage struct {
	AverageDurationMs float64   `json:"average_duration_ms"`
	AsOf              time.Time `json:"as_of"`
}

func (a PreviousAverage) usable(now time.Time) bool {
	return a.AverageDurationMs >= 0 && !a.AsOf.IsZero() && !a.AsOf.After(now) && now.Before(a.AsOf.Add(previousAverageTTL))
}

func (s *Service) rememberAverage(ctx context.Context, key poolCacheDimensions, a PreviousAverage) {
	c := s.statsCache
	if c == nil || c.store == nil || !a.usable(c.now()) {
		return
	}
	base, err := c.cacheKey(key)
	if err != nil {
		return
	}
	raw, err := json.Marshal(a)
	if err != nil {
		return
	}
	cmd, cancel := context.WithTimeout(ctx, c.command)
	defer cancel()
	_ = c.store.Set(cmd, base+":average", raw, a.AsOf.Add(previousAverageTTL).Sub(c.now()))
}

// Called only after Relay authenticates the current binding. Prefer the
// ordinary entry, including a successful read made before this feature.
func (s *Service) previousAverage(ctx context.Context, key poolCacheDimensions) (PreviousAverage, bool) {
	c := s.statsCache
	if c == nil || c.store == nil {
		return PreviousAverage{}, false
	}
	base, err := c.cacheKey(key)
	if err != nil {
		return PreviousAverage{}, false
	}
	cmd, cancel := context.WithTimeout(ctx, c.command)
	defer cancel()
	if full, ok := c.read(cmd, base); ok && c.usable(full, c.now()) {
		a := PreviousAverage{AverageDurationMs: full.Value.AverageDurationMs, AsOf: full.GeneratedAt}
		return a, a.usable(c.now())
	}
	raw, err := c.store.Get(cmd, base+":average")
	if err != nil {
		return PreviousAverage{}, false
	}
	var a struct {
		AverageDurationMs *float64  `json:"average_duration_ms"`
		AsOf              time.Time `json:"as_of"`
	}
	if json.Unmarshal(raw, &a) != nil || a.AverageDurationMs == nil {
		return PreviousAverage{}, false
	}
	saved := PreviousAverage{AverageDurationMs: *a.AverageDurationMs, AsOf: a.AsOf}
	return saved, saved.usable(c.now())
}
