package personalusage

import (
	"bytes"
	"context"
	"time"

	"github.com/ai-efficiency/backend/internal/readcache"
	"github.com/ai-efficiency/backend/internal/relay"
)

const (
	statsPrepareInterval = time.Hour
	statsLeaseTTL        = usageStatsRefreshTimeout + RefreshTimeoutMargin + RefreshLeaseTTLMargin
	statsPeerPoll        = 250 * time.Millisecond
)

// A successful recent read is the only trigger. Drop excess hints instead
// of queuing users or retaining credentials for a later scheduled refresh.
func (s *Service) prepareStats(subject *resolvedSubject) {
	reader, ok := subject.origin.(relay.UserUsageStatsReader)
	g := &s.statsRefresh
	if !ok || s.statsCache == nil || len(g.slots) == cap(g.slots) || !g.preparing.CompareAndSwap(false, true) {
		return
	}
	go func() {
		defer g.preparing.Store(false)
		// Admission is separate from the recent HTTP request and from the
		// bounded stats job. No background work starts if Redis is down.
		ctx, cancel := context.WithTimeout(context.Background(), time.Second)
		defer cancel()
		key := statsDimensions(subject)
		_, owner := s.claimStats(ctx, key, nil, time.Time{})
		if owner == nil {
			return
		}
		defer owner.release()
		// Only one speculative query per deployment. The per-binding
		// cooldown expires naturally, even when the origin fails.
		slot := statsLease{store: owner.store, key: s.statsCache.prefix + ":prepare", token: owner.token}
		if acquired, err := slot.acquire(ctx); err != nil || !acquired {
			return
		}
		defer slot.release()
		ok, err := owner.store.TryAcquireLease(ctx, owner.key+":prepare", owner.token, statsPrepareInterval)
		if err != nil || !ok || ctx.Err() != nil {
			return
		}
		job := g.start(context.Background(), key, true, time.Time{}, func(refreshCtx context.Context, publish func(PreviousAverage)) (*StatsResponse, error) {
			return s.refreshStats(refreshCtx, subject, reader, publish, owner, time.Time{})
		})
		if job != nil {
			<-job.done
		}
	}()
}

type statsLease struct {
	store readcache.BatchStore
	key   string
	token string
}

// Only foreground jobs supply a preview callback and wait for another
// replica. They can still refresh uncached if Redis is unavailable.
func (s *Service) claimStats(ctx context.Context, key poolCacheDimensions, publish func(PreviousAverage), refreshAfter time.Time) (*StatsResponse, *statsLease) {
	c := s.statsCache
	base, err := c.cacheKey(key)
	if err != nil {
		return nil, nil
	}
	store, ok := c.store.(readcache.BatchStore)
	if !ok {
		return nil, nil
	}
	owner := &statsLease{store: store, key: base + ":lease", token: s.cache.options.NewToken()}
	wait := publish != nil
	waiting := false
	for ctx.Err() == nil {
		// Sample the lease and its confirmation atomically. A previous
		// owner's marker cannot authorize a preview for a new job.
		cmd, cancel := context.WithTimeout(ctx, c.command)
		values, err := store.MGet(cmd, base, owner.key, owner.key+":preview")
		cancel()
		if err != nil || len(values) != 3 {
			c.record("lease_failed")
			return nil, nil
		}
		if full := c.decode(values[0]); c.isFresh(full, c.now(), refreshAfter) {
			if !wait {
				return nil, nil
			}
			c.record("fresh")
			return &StatsResponse{Stats: &full.Value, Available: true, AsOf: &full.GeneratedAt, CacheStatus: "fresh"}, nil
		}
		if len(values[1]) == 0 {
			acquired, err := owner.acquire(ctx)
			if err != nil {
				c.record("lease_failed")
				return nil, nil
			}
			if acquired {
				// refreshStats checks the cache again under this lease.
				c.record("lease_acquired")
				return nil, owner
			}
		} else if publish != nil && bytes.Equal(values[1], values[2]) {
			if prior, ok := s.previousAverage(ctx, key); ok {
				publish(prior)
				publish = nil
			}
		}
		if wait && !waiting {
			c.record("lease_wait")
			waiting = true
		}
		if !wait || readcache.Sleep(ctx, statsPeerPoll) != nil {
			return nil, nil
		}
	}
	return nil, nil
}

// Share only the current lease ID. The original average keeps its own
// timestamp and expiry, and the marker is inert once the lease changes.
func (l *statsLease) confirmPreview(ctx context.Context) {
	cmd, cancel := context.WithTimeout(ctx, auxCacheCommandTimeout)
	defer cancel()
	_ = l.set(cmd, l.key+":preview", []byte(l.token), statsLeaseTTL)
}

func (l *statsLease) acquire(ctx context.Context) (bool, error) {
	cmd, cancel := context.WithTimeout(ctx, auxCacheCommandTimeout)
	defer cancel()
	return l.store.TryAcquireLease(cmd, l.key, l.token, statsLeaseTTL)
}

func (l *statsLease) set(ctx context.Context, key string, data []byte, ttl time.Duration) error {
	_, err := l.store.SetIfLeaseOwned(ctx, l.key, l.token, key, data, ttl)
	return err
}

func (l *statsLease) release() {
	ctx, cancel := context.WithTimeout(context.Background(), auxCacheCommandTimeout)
	defer cancel()
	_, _ = l.store.ReleaseLease(ctx, l.key, l.token)
}
