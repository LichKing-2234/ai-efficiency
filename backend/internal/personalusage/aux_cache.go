package personalusage

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"time"

	"github.com/ai-efficiency/backend/internal/readcache"
	"github.com/ai-efficiency/backend/internal/relay"
)

const (
	auxCacheSchemaVersion = 1

	// Group quotas and OAuth pool usage move on the order of a Relay
	// subscription edit, not a page view: a short fresh window removes the two
	// Relay roundtrips from every reload, and a long stale window keeps the
	// panels available while the Relay is slow or briefly failing.
	auxCacheFreshTTL = 60 * time.Second
	auxCacheStaleTTL = 15 * time.Minute

	auxCacheCommandTimeout = 100 * time.Millisecond
	auxCacheRefreshTimeout = relay.UserUsageOriginTimeout + RefreshTimeoutMargin

	// The all-time stats projection is the expensive read: it aggregates a
	// user's entire history (tens of seconds for heavy accounts). It is cached
	// longer and refreshed independently from the trend/models snapshot.
	usageStatsFreshTTL = 5 * time.Minute
	usageStatsStaleTTL = time.Hour
	// usageStatsRefreshTimeout must exceed the stats read budget.
	usageStatsRefreshTimeout = relay.UserUsageStatsTimeout + RefreshTimeoutMargin
)

// auxValueEnvelope is the stored shape for one auxiliary personal usage read.
type auxValueEnvelope[T any] struct {
	SchemaVersion int       `json:"schema_version"`
	GeneratedAt   time.Time `json:"generated_at"`
	FreshUntil    time.Time `json:"fresh_until"`
	StaleUntil    time.Time `json:"stale_until"`
	Value         T         `json:"value"`
}

type auxFlightResult[T any] struct {
	envelope *auxValueEnvelope[T]
	stale    bool
}

// auxCacheResult is one served value plus how current it is.
type auxCacheResult[T any] struct {
	Value       T
	AsOf        time.Time
	CacheStatus string
}

// auxCache is a small Redis read model for personal usage side reads that do
// not belong to the dashboard snapshot. It keeps the same fresh/stale +
// single-flight + stale-if-error contract as the dashboard cache.
type auxCache[T any] struct {
	store   readcache.Store
	prefix  string
	fresh   time.Duration
	stale   time.Duration
	command time.Duration
	refresh time.Duration
	now     func() time.Time
	metrics readcache.Metrics
	flights readcache.FlightGroup[auxFlightResult[T]]
}

func newAuxCache[T any](
	store readcache.Store,
	namespace string,
	kind string,
	fresh time.Duration,
	stale time.Duration,
	now func() time.Time,
	metrics readcache.Metrics,
) *auxCache[T] {
	if store == nil || namespace == "" || kind == "" {
		return nil
	}
	if fresh <= 0 {
		fresh = auxCacheFreshTTL
	}
	// A zero stale window is fresh-only, as required for rolling rates.
	stale = max(stale, 0)
	refresh := auxCacheRefreshTimeout
	if fresh >= usageStatsFreshTTL {
		refresh = usageStatsRefreshTimeout
	}
	if now == nil {
		now = time.Now
	}
	return &auxCache[T]{
		store:   store,
		prefix:  fmt.Sprintf("ae:%s:personal-aux:v%d:%s", namespace, auxCacheSchemaVersion, kind),
		fresh:   fresh,
		stale:   stale,
		command: auxCacheCommandTimeout,
		refresh: refresh,
		now:     now,
		metrics: metrics,
	}
}

func (c *auxCache[T]) record(outcome string) {
	if c != nil && c.metrics != nil {
		c.metrics.Record(outcome)
	}
}

func (c *auxCache[T]) cacheKey(dimensions any) (string, error) {
	encoded, err := json.Marshal(dimensions)
	if err != nil {
		return "", fmt.Errorf("encode aux cache dimensions: %w", err)
	}
	digest := sha256.Sum256(encoded)
	return fmt.Sprintf("%s:%x", c.prefix, digest), nil
}

// GetOrLoad shares a refresh per key within the process. Only an eligible
// refresh failure may return an older value.
func (c *auxCache[T]) GetOrLoad(ctx context.Context, dimensions any, load func(context.Context) (T, error)) (auxCacheResult[T], error) {
	var zero auxCacheResult[T]
	if c == nil || c.store == nil {
		return zero, errors.New("aux cache is not configured")
	}
	key, err := c.cacheKey(dimensions)
	if err != nil {
		return zero, err
	}
	now := c.now()
	if current, ok := c.read(ctx, key); ok && c.isFresh(current, now) {
		c.record("fresh")
		return auxCacheResult[T]{Value: current.Value, AsOf: current.GeneratedAt, CacheStatus: "fresh"}, nil
	}

	result, err := c.flights.Do(ctx, key, c.refresh, func(flightCtx context.Context) (auxFlightResult[T], error) {
		now := c.now()
		stale, hasStale := c.read(flightCtx, key)
		if hasStale && c.isFresh(stale, now) {
			return auxFlightResult[T]{envelope: stale}, nil
		}
		value, loadErr := load(flightCtx)
		// A slow refresh may cross the hard stale deadline.
		now = c.now()
		if loadErr != nil {
			c.record("error")
			if hasStale && c.usable(stale, now) && !errors.Is(loadErr, context.Canceled) &&
				!errors.Is(loadErr, ErrConfiguration) && usageAccessError(loadErr) == nil {
				c.record("stale")
				return auxFlightResult[T]{envelope: stale, stale: true}, nil
			}
			return auxFlightResult[T]{}, loadErr
		}
		c.record("refresh")
		envelope := &auxValueEnvelope[T]{
			SchemaVersion: auxCacheSchemaVersion,
			GeneratedAt:   now,
			FreshUntil:    now.Add(c.fresh),
			StaleUntil:    now.Add(c.fresh + c.stale),
			Value:         value,
		}
		c.write(flightCtx, key, envelope)
		return auxFlightResult[T]{envelope: envelope}, nil
	})
	if err != nil {
		return zero, err
	}
	if result.envelope == nil {
		return zero, errors.New("aux cache returned no value")
	}
	status := "miss"
	switch {
	case result.stale:
		status = "stale"
	case now.Before(result.envelope.FreshUntil) && result.envelope.GeneratedAt.Before(now):
		// Another replica refreshed this key while we waited on the flight.
		status = "fresh"
	}
	return auxCacheResult[T]{Value: result.envelope.Value, AsOf: result.envelope.GeneratedAt, CacheStatus: status}, nil
}

func (c *auxCache[T]) read(ctx context.Context, key string) (*auxValueEnvelope[T], bool) {
	if c == nil || c.store == nil {
		return nil, false
	}
	commandCtx, cancel := context.WithTimeout(ctx, c.command)
	defer cancel()
	raw, err := c.store.Get(commandCtx, key)
	if err != nil {
		return nil, false
	}
	var envelope auxValueEnvelope[T]
	if err := json.Unmarshal(raw, &envelope); err != nil {
		return nil, false
	}
	if envelope.SchemaVersion != auxCacheSchemaVersion {
		return nil, false
	}
	return &envelope, true
}

func (c *auxCache[T]) write(ctx context.Context, key string, envelope *auxValueEnvelope[T]) {
	if c == nil || c.store == nil || envelope == nil {
		return
	}
	raw, err := json.Marshal(envelope)
	if err != nil {
		return
	}
	commandCtx, cancel := context.WithTimeout(ctx, c.command)
	defer cancel()
	_ = c.store.Set(commandCtx, key, raw, envelope.StaleUntil.Sub(c.now()))
}

func (c *auxCache[T]) isFresh(envelope *auxValueEnvelope[T], now time.Time) bool {
	return envelope != nil && now.Before(envelope.FreshUntil)
}

func (c *auxCache[T]) usable(envelope *auxValueEnvelope[T], now time.Time) bool {
	return envelope != nil && now.Before(envelope.StaleUntil)
}

// quotaCacheDimensions identify one quota projection read.
type quotaCacheDimensions struct {
	ProviderID      int    `json:"provider_id"`
	ProviderVersion int64  `json:"provider_version"`
	ActorID         int    `json:"actor_id"`
	RelayUserID     int64  `json:"relay_user_id"`
	BindingVersion  int64  `json:"binding_version"`
	StartDate       string `json:"start_date"`
	EndDate         string `json:"end_date"`
	Granularity     string `json:"granularity"`
	Timezone        string `json:"timezone"`
}

// poolCacheDimensions identify one OAuth pool usage read. The pool state is
// current, not window-scoped, so the window params stay out of the key.
type poolCacheDimensions struct {
	ProviderID      int   `json:"provider_id"`
	ProviderVersion int64 `json:"provider_version"`
	ActorID         int   `json:"actor_id"`
	RelayUserID     int64 `json:"relay_user_id"`
	BindingVersion  int64 `json:"binding_version"`
}

func quotaDimensions(subject *resolvedSubject, params relay.UserUsageDashboardParams) quotaCacheDimensions {
	return quotaCacheDimensions{
		ProviderID:      subject.providerID,
		ProviderVersion: subject.providerVersion,
		ActorID:         subject.actorID,
		RelayUserID:     subject.relayUserID,
		BindingVersion:  subject.bindingVersion,
		StartDate:       params.StartDate,
		EndDate:         params.EndDate,
		Granularity:     params.Granularity,
		Timezone:        params.Timezone,
	}
}

// statsCacheDimensions identify the standalone stats read. It is current state
// for the user, not window-scoped.
func statsDimensions(subject *resolvedSubject) poolCacheDimensions {
	return poolDimensions(subject)
}

func poolDimensions(subject *resolvedSubject) poolCacheDimensions {
	return poolCacheDimensions{
		ProviderID:      subject.providerID,
		ProviderVersion: subject.providerVersion,
		ActorID:         subject.actorID,
		RelayUserID:     subject.relayUserID,
		BindingVersion:  subject.bindingVersion,
	}
}
