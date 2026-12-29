package personalusage

import (
	"context"
	"errors"
	"fmt"
	"net"
	"strings"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/relayprovider"
	"github.com/ai-efficiency/backend/internal/pkg"
	"github.com/ai-efficiency/backend/internal/relay"
)

type Service struct {
	client        *ent.Client
	resolver      ProviderResolver
	encryptionKey string
	cache         *Cache
	poolContext   *poolContextCache
	quotaCache    *auxCache[relay.UserUsageGroupQuotaState]
	poolCache     *auxCache[relay.UserUsageGroupPoolUsageState]
	statsCache    *auxCache[relay.UserUsageDashboardStats]
	statsRefresh  statsRefreshes
	recentCache   *auxCache[recentSample]
}

type resolvedSubject struct {
	configured      bool
	actorID         int
	relayUserID     int64
	bindingVersion  int64
	login           string
	password        string
	providerID      int
	providerVersion int64
	provider        relay.Provider
	origin          relay.UserUsageOriginReader
}

func NewService(client *ent.Client, resolver ProviderResolver, encryptionKey string, cache *Cache) *Service {
	service := &Service{client: client, resolver: resolver, encryptionKey: encryptionKey, cache: cache, poolContext: &poolContextCache{}}
	service.statsRefresh = statsRefreshes{wait: statsRequestWait, slots: make(chan struct{}, maxStatsOrigins)}
	if cache != nil {
		// Group quotas and pool usage are their own Redis read model: the
		// dashboard snapshot is requested without quotas, so caching them only
		// inside the snapshot leaves every reload paying the Relay roundtrips.
		service.quotaCache = newAuxCache[relay.UserUsageGroupQuotaState](
			cache.store, cache.options.Namespace, "group-quotas",
			auxCacheFreshTTL, auxCacheStaleTTL, cache.options.Now, cache.options.QuotaMetrics,
		)
		service.poolCache = newAuxCache[relay.UserUsageGroupPoolUsageState](
			cache.store, cache.options.Namespace, "group-pool-usage",
			auxCacheFreshTTL, auxCacheStaleTTL, cache.options.Now, cache.options.PoolMetrics,
		)
		// The all-time stats query is the slow one (tens of seconds for heavy
		// accounts), so it gets its own cache and its own request path.
		service.statsCache = newAuxCache[relay.UserUsageDashboardStats](
			cache.store, cache.options.Namespace, "usage-stats",
			usageStatsFreshTTL, usageStatsStaleTTL, cache.options.Now, cache.options.StatsMetrics,
		)
		service.recentCache = newAuxCache[recentSample](
			cache.store, cache.options.Namespace, "recent-stats",
			recentStatsFreshTTL, 0, cache.options.Now, cache.options.RecentStatsMetrics,
		)
	}
	return service
}

func (s *Service) Dashboard(ctx context.Context, request Request) (*Snapshot, error) {
	if err := validateRequest(request); err != nil {
		return nil, err
	}
	subject, err := s.resolveSubject(ctx, request.UserID)
	if err != nil {
		return nil, err
	}
	if !subject.configured {
		return unconfiguredSnapshot(request), nil
	}
	if s.cache == nil {
		return nil, fmt.Errorf("%w: cache is unavailable", ErrConfiguration)
	}

	key := CacheKey{
		ProviderID: subject.providerID, ProviderVersion: subject.providerVersion,
		ActorID: subject.actorID, RelayUserID: subject.relayUserID, BindingVersion: subject.bindingVersion,
		Params: request.Params,
	}
	loader := func(loadCtx context.Context, includeQuota bool) (OriginLoadResult, error) {
		originResult, originErr := subject.origin.ReadUserUsageOrigin(loadCtx, relay.UserUsageOriginRequest{
			Login: subject.login, Password: subject.password, RelayUserID: subject.relayUserID,
			Params:    request.Params,
			Branches:  relay.UserUsageOriginBranches{Usage: true, Quota: includeQuota},
			SkipStats: true,
		})
		if originErr != nil {
			return OriginLoadResult{}, originErr
		}
		if originResult == nil {
			return OriginLoadResult{UsageErr: errors.New("personal usage origin returned an empty result")}, nil
		}
		if errors.Is(originResult.UsageErr, relay.ErrInvalidCredentials) {
			return OriginLoadResult{}, originResult.UsageErr
		}
		// Surface a flight deadline or all-waiters cancellation to the cache:
		// staleIfError treats the bounded flight deadline as stale-eligible and
		// caller cancellation as never stale-eligible.
		if loadCtx.Err() != nil {
			return OriginLoadResult{}, loadCtx.Err()
		}
		loaded := OriginLoadResult{
			Usage:         originResult.Usage,
			UsageErr:      originResult.UsageErr,
			SectionErrors: sectionErrorStrings(originResult.SectionErrors),
		}
		if includeQuota {
			loaded.Quota, loaded.QuotaFreshness = quotaResult(originResult, s.cache.now(), request.Params)
			loaded.QuotaLoaded = true
		}
		return loaded, nil
	}

	result, err := s.cache.GetOrLoad(ctx, key, request.IncludeGroupQuotas, loader)
	if err != nil {
		return nil, err
	}
	if result == nil || result.Usage == nil {
		return nil, errors.New("personal usage cache returned no usage")
	}
	if request.IncludeGroupQuotas && !result.QuotaLoaded {
		result.Quota, result.QuotaFreshness, err = s.loadQuota(ctx, subject, request.Params)
		if err != nil {
			return nil, err
		}
		result.QuotaLoaded = true
	}
	return snapshotFromResult(result, request.IncludeGroupQuotas), nil
}

// Stats reads the all-time stats projection on its own. It never fails the
// page: an unavailable read is reported as a section-level state.
func (s *Service) Stats(ctx context.Context, request Request) (*StatsResponse, error) {
	if err := validateRequest(request); err != nil {
		return nil, err
	}
	subject, err := s.resolveSubjectWithOptions(ctx, request.UserID, false)
	if err != nil {
		return nil, err
	}
	if !subject.configured {
		return &StatsResponse{Available: false, Error: "not_configured"}, nil
	}
	reader, ok := subject.origin.(relay.UserUsageStatsReader)
	if !ok {
		return &StatsResponse{Available: false, Error: "unsupported"}, nil
	}
	if request.Snapshot && s.statsCache != nil {
		if saved, err := s.historySnapshot(ctx, subject); saved != nil || err != nil {
			return saved, err
		}
	}
	key := statsDimensions(subject)
	response, err := s.statsRefresh.read(ctx, key, request, func(refreshCtx context.Context, publish func(PreviousAverage)) (*StatsResponse, error) {
		var owner *statsLease
		if s.statsCache != nil {
			var fresh *StatsResponse
			fresh, owner = s.claimStats(refreshCtx, key, publish, request.RefreshAfter)
			if fresh != nil {
				return fresh, nil
			}
			if owner != nil {
				defer owner.release()
			}
		}
		return s.refreshStats(refreshCtx, subject, reader, publish, owner, request.RefreshAfter)
	})
	if response != nil && response.Previous != nil && !response.Previous.usable(s.statsCache.now()) {
		// Only pending responses carry a preview. They are per-waiter values.
		response.Previous = nil
	}
	// Stale eligibility can expire between finishing and collecting a job.
	if response != nil && response.CacheStatus == "stale" && response.AsOf != nil &&
		!s.statsCache.now().Before(response.AsOf.Add(usageStatsFreshTTL+usageStatsStaleTTL)) {
		return unavailableStats(context.DeadlineExceeded), nil
	}
	return response, err
}

func (s *Service) refreshStats(refreshCtx context.Context, subject *resolvedSubject, reader relay.UserUsageStatsReader, publish func(PreviousAverage), owner *statsLease, refreshAfter time.Time) (*StatsResponse, error) {
	key := statsDimensions(subject)
	var set auxSet
	if owner != nil {
		set = owner.set
	}
	load := func(loadCtx context.Context) (relay.UserUsageDashboardStats, error) {
		// Limit only expensive origin reads. Fresh cards are still served at capacity.
		select {
		case s.statsRefresh.slots <- struct{}{}:
			defer func() { <-s.statsRefresh.slots }()
		default:
			return relay.UserUsageDashboardStats{}, errors.New("usage stats refresh capacity reached")
		}
		stats, err := reader.ReadUserUsageStats(loadCtx, relay.UserUsageStatsRequest{
			Login: subject.login, Password: subject.password, RelayUserID: subject.relayUserID,
			OnAuthenticated: func() {
				if prior, ok := s.previousAverage(loadCtx, key); ok {
					publish(prior)
					if owner != nil {
						owner.confirmPreview(loadCtx)
					}
				}
			},
		})
		if err != nil {
			return relay.UserUsageDashboardStats{}, err
		}
		if stats == nil {
			return relay.UserUsageDashboardStats{}, errors.New("empty usage stats")
		}
		return *stats, nil
	}
	var result auxCacheResult[relay.UserUsageDashboardStats]
	var loadErr error
	if s.statsCache != nil {
		result, loadErr = s.statsCache.getOrLoad(refreshCtx, key, load, set, refreshAfter)
	} else {
		result.Value, loadErr = load(refreshCtx)
		result.AsOf = time.Now().UTC()
	}
	if loadErr != nil {
		if denied := usageAccessError(loadErr); denied != nil {
			return nil, denied
		}
		return unavailableStats(loadErr), nil
	}
	if result.CacheStatus == "miss" {
		s.rememberAverage(refreshCtx, key, PreviousAverage{AverageDurationMs: result.Value.AverageDurationMs, AsOf: result.AsOf}, set)
	}
	return &StatsResponse{Stats: &result.Value, Available: true, AsOf: &result.AsOf, CacheStatus: result.CacheStatus}, nil
}

// Preserve access denials through an asynchronous read without retaining raw
// upstream errors in the job or serving an older measurement.
func usageAccessError(err error) error {
	for _, denied := range []error{relay.ErrInvalidCredentials, relay.ErrUsageForbidden, relay.ErrExtraVerificationRequired, relay.ErrUsageOriginIdentityMismatch} {
		if errors.Is(err, denied) {
			return denied
		}
	}
	return nil
}

func unavailableStats(err error) *StatsResponse {
	return &StatsResponse{Error: statsFailureCode(err)}
}

func statsFailureCode(err error) string {
	var netErr net.Error
	if errors.Is(err, context.DeadlineExceeded) || (errors.As(err, &netErr) && netErr.Timeout()) {
		return "timeout"
	}
	return "unavailable"
}

func sectionErrorStrings(sectionErrors map[string]error) map[string]string {
	if len(sectionErrors) == 0 {
		return nil
	}
	out := make(map[string]string, len(sectionErrors))
	for section, err := range sectionErrors {
		if err != nil {
			out[section] = "unavailable"
		}
	}
	return out
}

func (s *Service) GroupQuotas(ctx context.Context, request Request) (*GroupQuotaResponse, error) {
	if err := validateRequest(request); err != nil {
		return nil, err
	}
	subject, err := s.resolveSubject(ctx, request.UserID)
	if err != nil {
		return nil, err
	}
	if !subject.configured {
		return &GroupQuotaResponse{
			GroupQuotas:    emptyGroupQuotas(),
			QuotaFreshness: QuotaFreshness{CacheStatus: "uncached", SourceStatus: "error"},
		}, nil
	}
	if s.quotaCache != nil {
		result, cacheErr := s.quotaCache.GetOrLoad(ctx, quotaDimensions(subject, request.Params), func(loadCtx context.Context) (relay.UserUsageGroupQuotaState, error) {
			return s.loadQuotaAuthoritative(loadCtx, subject, request.Params)
		})
		if cacheErr != nil {
			// Keep the panel up with an explicit unavailable state instead of
			// failing the page; the cache contract only reaches here when no
			// usable generation exists either.
			return &GroupQuotaResponse{
				GroupQuotas:    unavailableGroupQuotas(),
				QuotaFreshness: QuotaFreshness{CacheStatus: "uncached", SourceStatus: "error"},
			}, nil
		}
		asOf := result.AsOf
		return &GroupQuotaResponse{
			GroupQuotas:    result.Value,
			QuotaFreshness: QuotaFreshness{AsOf: &asOf, CacheStatus: result.CacheStatus, SourceStatus: "ok"},
		}, nil
	}
	quota, freshness, err := s.loadQuota(ctx, subject, request.Params)
	if err != nil {
		return nil, err
	}
	return &GroupQuotaResponse{GroupQuotas: quota, QuotaFreshness: freshness}, nil
}

// loadQuotaAuthoritative performs the quota read the cache stores. Unlike
// loadQuota it surfaces origin failures so the cache can serve a fresh-enough
// stale generation instead of caching an "unavailable" placeholder.
func (s *Service) loadQuotaAuthoritative(ctx context.Context, subject *resolvedSubject, params relay.UserUsageDashboardParams) (relay.UserUsageGroupQuotaState, error) {
	result, err := subject.origin.ReadUserUsageOrigin(ctx, relay.UserUsageOriginRequest{
		Login:       subject.login,
		Password:    subject.password,
		RelayUserID: subject.relayUserID,
		Params:      params,
		Branches:    relay.UserUsageOriginBranches{Quota: true},
	})
	if err != nil {
		return relay.UserUsageGroupQuotaState{}, err
	}
	if result == nil {
		return relay.UserUsageGroupQuotaState{}, errors.New("quota origin returned an empty result")
	}
	if result.QuotaErr != nil {
		return relay.UserUsageGroupQuotaState{}, result.QuotaErr
	}
	return mergeGroupQuotas(result.APIKeys, result.Subscriptions, quotaWindow(params), result.GroupRangeUsage), nil
}

func (s *Service) GroupPoolUsage(ctx context.Context, request Request) (*GroupPoolUsageResponse, error) {
	if err := validateRequest(request); err != nil {
		return nil, err
	}
	subject, err := s.resolveSubjectWithOptions(ctx, request.UserID, false)
	if err != nil {
		return nil, err
	}
	if !subject.configured {
		return &GroupPoolUsageResponse{
			PoolUsage:          emptyGroupPoolUsage(),
			PoolUsageFreshness: PoolUsageFreshness{CacheStatus: "uncached", SourceStatus: "error"},
		}, nil
	}
	reader, ok := subject.provider.(relay.GroupOAuthPoolUsageReader)
	if !ok {
		return unavailablePoolUsageResponse(), nil
	}
	loadPool := func(loadCtx context.Context) (relay.UserUsageGroupPoolUsageState, error) {
		groups, err := subject.provider.ListAllowedGroupsForUser(loadCtx, subject.relayUserID)
		if err != nil {
			return relay.UserUsageGroupPoolUsageState{}, err
		}
		groupIDs := make([]int64, 0, len(groups))
		for _, group := range groups {
			if group.ID > 0 {
				groupIDs = append(groupIDs, group.ID)
			}
		}
		return reader.ReadGroupOAuthPoolUsage(loadCtx, groupIDs)
	}
	if s.poolCache != nil {
		result, cacheErr := s.poolCache.GetOrLoad(ctx, poolDimensions(subject), loadPool)
		if cacheErr != nil {
			return unavailablePoolUsageResponse(), nil
		}
		s.enrichPool(ctx, subject, &result.Value)
		asOf := result.AsOf
		return &GroupPoolUsageResponse{
			PoolUsage: result.Value,
			PoolUsageFreshness: PoolUsageFreshness{
				AsOf:         &asOf,
				CacheStatus:  result.CacheStatus,
				SourceStatus: "ok",
			},
		}, nil
	}
	pool, err := loadPool(ctx)
	if err != nil {
		return unavailablePoolUsageResponse(), nil
	}
	s.enrichPool(ctx, subject, &pool)
	return &GroupPoolUsageResponse{
		PoolUsage: pool,
		PoolUsageFreshness: PoolUsageFreshness{
			AsOf:         latestPoolAsOf(pool),
			CacheStatus:  "uncached",
			SourceStatus: "ok",
		},
	}, nil
}

func unavailablePoolUsageResponse() *GroupPoolUsageResponse {
	return &GroupPoolUsageResponse{
		PoolUsage:          unavailableGroupPoolUsage(),
		PoolUsageFreshness: PoolUsageFreshness{CacheStatus: "uncached", SourceStatus: "error"},
	}
}

func (s *Service) loadQuota(ctx context.Context, subject *resolvedSubject, params relay.UserUsageDashboardParams) (relay.UserUsageGroupQuotaState, QuotaFreshness, error) {
	result, err := subject.origin.ReadUserUsageOrigin(ctx, relay.UserUsageOriginRequest{
		Login:       subject.login,
		Password:    subject.password,
		RelayUserID: subject.relayUserID,
		Params:      params,
		Branches:    relay.UserUsageOriginBranches{Quota: true},
	})
	if err != nil {
		if ctx.Err() != nil {
			return relay.UserUsageGroupQuotaState{}, QuotaFreshness{}, ctx.Err()
		}
		return unavailableGroupQuotas(), QuotaFreshness{CacheStatus: "uncached", SourceStatus: "error"}, nil
	}
	quota, freshness := quotaResult(result, s.cache.now(), params)
	return quota, freshness, nil
}

func quotaResult(result *relay.UserUsageOriginResult, now time.Time, params relay.UserUsageDashboardParams) (relay.UserUsageGroupQuotaState, QuotaFreshness) {
	if result == nil || result.QuotaErr != nil {
		return unavailableGroupQuotas(), QuotaFreshness{CacheStatus: "uncached", SourceStatus: "error"}
	}
	asOf := now.UTC()
	return mergeGroupQuotas(result.APIKeys, result.Subscriptions, quotaWindow(params), result.GroupRangeUsage), QuotaFreshness{
		AsOf: &asOf, CacheStatus: "uncached", SourceStatus: "ok",
	}
}

func (s *Service) resolveSubject(ctx context.Context, userID int) (*resolvedSubject, error) {
	return s.resolveSubjectWithOptions(ctx, userID, true)
}

func (s *Service) resolveSubjectWithOptions(ctx context.Context, userID int, requireOrigin bool) (*resolvedSubject, error) {
	if s == nil || s.client == nil || s.resolver == nil {
		return nil, fmt.Errorf("%w: service dependencies are unavailable", ErrConfiguration)
	}
	user, err := s.client.User.Get(ctx, userID)
	if err != nil {
		return nil, fmt.Errorf("%w: fetch user: %w", ErrConfiguration, err)
	}
	if user.RelayAuthPassword == nil || strings.TrimSpace(*user.RelayAuthPassword) == "" {
		return &resolvedSubject{configured: false, actorID: user.ID}, nil
	}
	if user.RelayUserID == nil || *user.RelayUserID <= 0 {
		return nil, fmt.Errorf("%w: current user has no Relay binding", ErrConfiguration)
	}
	password, err := pkg.Decrypt(strings.TrimSpace(*user.RelayAuthPassword), s.encryptionKey)
	if err != nil {
		return nil, fmt.Errorf("%w: decrypt Relay password: %w", ErrConfiguration, err)
	}
	login := firstNonEmpty(user.Email, user.Username)
	if login == "" {
		return nil, fmt.Errorf("%w: current user has no Relay login", ErrConfiguration)
	}
	providerRow, err := s.client.RelayProvider.Query().
		Where(relayprovider.IsPrimary(true), relayprovider.Enabled(true)).
		Order(ent.Asc(relayprovider.FieldID)).
		First(ctx)
	if err != nil {
		return nil, fmt.Errorf("%w: resolve primary provider: %w", ErrConfiguration, err)
	}
	provider, err := s.resolver.Resolve(ctx, providerRow.ID)
	if err != nil {
		return nil, fmt.Errorf("%w: resolve Relay provider: %w", ErrConfiguration, err)
	}
	origin, ok := provider.(relay.UserUsageOriginReader)
	if requireOrigin && !ok {
		return nil, fmt.Errorf("%w: Relay provider does not support personal usage origin reads", ErrConfiguration)
	}
	bindingVersion := user.UpdatedAt.UTC().UnixNano()
	if bindingVersion <= 0 {
		bindingVersion = 1
	}
	return &resolvedSubject{
		configured: true, actorID: user.ID, relayUserID: int64(*user.RelayUserID),
		bindingVersion: bindingVersion, login: login, password: password,
		providerID: providerRow.ID, providerVersion: providerRow.ConfigurationVersion, provider: provider, origin: origin,
	}, nil
}

func validateRequest(request Request) error {
	if request.UserID <= 0 {
		return fmt.Errorf("%w: user ID must be positive", ErrConfiguration)
	}
	if request.Params.StartDate == "" || request.Params.EndDate == "" || request.Params.Granularity == "" {
		return fmt.Errorf("%w: usage range is incomplete", ErrConfiguration)
	}
	return nil
}

func unconfiguredSnapshot(request Request) *Snapshot {
	snapshot := &Snapshot{
		Configured: false,
		Range: relay.UserUsageDashboardRange{
			StartDate: request.Params.StartDate, EndDate: request.Params.EndDate,
			Granularity: request.Params.Granularity, Timezone: request.Params.Timezone,
		},
		Trend:  []relay.UserUsageTrendPoint{},
		Models: []relay.UserUsageModelStat{},
	}
	if request.IncludeGroupQuotas {
		quota := emptyGroupQuotas()
		snapshot.GroupQuotas = &quota
	}
	return snapshot
}

func snapshotFromResult(result *CacheResult, includeQuota bool) *Snapshot {
	snapshot := &Snapshot{
		Configured: true,
		Range:      result.Usage.Range, Stats: result.Usage.Stats,
		Trend:          append([]relay.UserUsageTrendPoint{}, result.Usage.Trend...),
		Models:         append([]relay.UserUsageModelStat{}, result.Usage.Models...),
		UsageFreshness: &result.UsageFreshness,
		SectionErrors:  result.SectionErrors,
	}
	if includeQuota {
		quota := result.Quota
		quotaFreshness := result.QuotaFreshness
		snapshot.GroupQuotas = &quota
		snapshot.QuotaFreshness = &quotaFreshness
	}
	return snapshot
}
