package personalusage

import (
	"context"
	"errors"
	"time"

	"github.com/ai-efficiency/backend/internal/readcache"
	"github.com/ai-efficiency/backend/internal/relay"
)

var ErrConfiguration = errors.New("personal usage configuration")

type UsageFreshness struct {
	AsOf         time.Time `json:"as_of"`
	FreshUntil   time.Time `json:"fresh_until"`
	StaleUntil   time.Time `json:"stale_until"`
	CacheStatus  string    `json:"cache_status"`
	SourceStatus string    `json:"source_status"`
}

type QuotaFreshness struct {
	AsOf         *time.Time `json:"as_of"`
	CacheStatus  string     `json:"cache_status"`
	SourceStatus string     `json:"source_status"`
}

type PoolView string

const (
	PoolSnapshot PoolView = "snapshot"
	PoolLive     PoolView = "live"
	PoolDetails  PoolView = "details"
)

type PoolUsageFreshness struct {
	LivePending     bool       `json:"live_pending,omitempty"`
	DetailsDeferred bool       `json:"details_deferred,omitempty"`
	AsOf            *time.Time `json:"as_of"`
	CacheStatus     string     `json:"cache_status"`
	SourceStatus    string     `json:"source_status"`
}

type Snapshot struct {
	Configured     bool                            `json:"configured"`
	Range          relay.UserUsageDashboardRange   `json:"range"`
	Stats          *relay.UserUsageDashboardStats  `json:"stats"`
	Trend          []relay.UserUsageTrendPoint     `json:"trend"`
	Models         []relay.UserUsageModelStat      `json:"models"`
	UsageFreshness *UsageFreshness                 `json:"usage_freshness,omitempty"`
	GroupQuotas    *relay.UserUsageGroupQuotaState `json:"group_quotas,omitempty"`
	QuotaFreshness *QuotaFreshness                 `json:"quota_freshness,omitempty"`
	// SectionErrors names the usage sections whose read failed even though the
	// rest of the snapshot is usable, so the page renders what it has.
	SectionErrors map[string]string `json:"section_errors,omitempty"`
}

// StatsResponse carries the standalone stats projection. A failing stats read
// stays a section-level state instead of failing the usage page.
type StatsResponse = statsResponse[relay.UserUsageDashboardStats]
type RecentStatsResponse = statsResponse[relay.UserRecentStats]

type statsResponse[T any] struct {
	Snapshot    *HistorySnapshot `json:"snapshot,omitempty"`
	Previous    *PreviousAverage `json:"previous,omitempty"`
	Stats       *T               `json:"stats"`
	Available   bool             `json:"available"`
	Pending     bool             `json:"pending,omitempty"`
	Error       string           `json:"error,omitempty"`
	AsOf        *time.Time       `json:"as_of,omitempty"`
	CacheStatus string           `json:"cache_status,omitempty"`
}

type GroupQuotaResponse struct {
	GroupQuotas    relay.UserUsageGroupQuotaState `json:"group_quotas"`
	QuotaFreshness QuotaFreshness                 `json:"quota_freshness"`
}

type GroupPoolUsageResponse struct {
	PoolUsage          relay.UserUsageGroupPoolUsageState `json:"group_pool_usage"`
	PoolUsageFreshness PoolUsageFreshness                 `json:"pool_usage_freshness"`
}

type Request struct {
	PoolView           PoolView
	UserID             int
	Params             relay.UserUsageDashboardParams
	QuotaWindow        string
	IncludeGroupQuotas bool
	PreferPrevious     bool
	Snapshot           bool
	RefreshAfter       time.Time
}

type CacheKey struct {
	ProviderID      int
	ProviderVersion int64
	ActorID         int
	RelayUserID     int64
	BindingVersion  int64
	Params          relay.UserUsageDashboardParams
}

type OriginLoadResult struct {
	Usage          *relay.UserUsageDashboardResponse
	UsageErr       error
	SectionErrors  map[string]string
	Quota          relay.UserUsageGroupQuotaState
	QuotaFreshness QuotaFreshness
	QuotaLoaded    bool
}

type OriginLoader func(context.Context, bool) (OriginLoadResult, error)

type CacheResult struct {
	Usage          *relay.UserUsageDashboardResponse
	UsageFreshness UsageFreshness
	SectionErrors  map[string]string
	Quota          relay.UserUsageGroupQuotaState
	QuotaFreshness QuotaFreshness
	QuotaLoaded    bool
}

type CacheOptions struct {
	Namespace      string
	CommandTimeout time.Duration
	RefreshTimeout time.Duration
	LeaseTTL       time.Duration
	PollInterval   time.Duration
	ReleaseTimeout time.Duration
	Now            func() time.Time
	RandFloat64    func() float64
	NewToken       func() string
	Sleep          func(context.Context, time.Duration) error
	Metrics        readcache.Metrics
	// QuotaMetrics and PoolMetrics record the two auxiliary read models
	// (group quotas, OAuth pool usage) under their own cache names.
	QuotaMetrics       readcache.Metrics
	PoolMetrics        readcache.Metrics
	StatsMetrics       readcache.Metrics
	RecentStatsMetrics readcache.Metrics
}

type ProviderResolver interface {
	Resolve(ctx context.Context, providerID int) (relay.Provider, error)
}
