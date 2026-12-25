package kirocredits

import (
	"context"
	"errors"
	"fmt"
	"os"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/relayprovider"
	"github.com/ai-efficiency/backend/internal/pkg"
	"go.uber.org/zap"
)

const (
	serviceTypeKiro2CC = "kiro2cc"
	dateLayout         = "2006-01-02"
)

// Options configures a Service. Zero values fall back to the defaults.
type Options struct {
	Logger      *zap.Logger
	CacheTTL    time.Duration
	HTTPTimeout time.Duration
	Now         func() time.Time

	// Cache is the optional Redis read model. When nil the service keeps its
	// process-local caches (tests and deployments without Redis).
	Cache *Cache
	// CollectBudget bounds one team batch fan-out. When it expires the batch
	// returns the users it already aggregated instead of failing as a whole.
	CollectBudget time.Duration
	// PerCallTimeout bounds one kiro2cc admin HTTP call.
	PerCallTimeout time.Duration
	// LongCollectBudget bounds a fan-out over a window longer than a week.
	// Those reads need an order of magnitude more kiro2cc pages than a week,
	// so they get their own budget instead of failing every heavy key.
	LongCollectBudget time.Duration
	// WarmInterval enables the background warmer when positive.
	WarmInterval time.Duration
	// WarmLongInterval pre-generates the long window when positive. Long
	// windows cost far more page reads, so they are refreshed less often.
	WarmLongInterval time.Duration
	// WarmTimezone is the IANA timezone the warmer pre-generates for.
	WarmTimezone string
}

type cachedSnapshot struct {
	value     Snapshot
	expiresAt time.Time
}

type cachedKeys struct {
	value     []adminKey
	expiresAt time.Time
}

type cachedTeam struct {
	value     TeamCredits
	expiresAt time.Time
}

// Service resolves the kiro2cc service entry, maps an AI Efficiency user to the
// gateway-provisioned kiro2cc API key and aggregates that key's credits.
type Service struct {
	client        *ent.Client
	encryptionKey string
	logger        *zap.Logger
	cacheTTL      time.Duration
	httpTimeout   time.Duration
	now           func() time.Time

	mu        sync.Mutex
	snapshots map[string]cachedSnapshot
	keys      map[string]cachedKeys
	teams     map[string]cachedTeam

	cache            *Cache
	collectBudget    time.Duration
	longBudget       time.Duration
	perCallTimeout   time.Duration
	warmInterval     time.Duration
	warmLongInterval time.Duration
	warmTimezone     string
	warmToken        string
}

// NewService builds a credits service. A nil logger is replaced with a no-op
// logger so callers do not have to guard optional wiring.
func NewService(client *ent.Client, encryptionKey string, options Options) *Service {
	logger := options.Logger
	if logger == nil {
		logger = zap.NewNop()
	}
	cacheTTL := options.CacheTTL
	if cacheTTL <= 0 {
		cacheTTL = defaultCacheTTL
	}
	httpTimeout := options.HTTPTimeout
	if httpTimeout <= 0 {
		httpTimeout = defaultTimeout
	}
	now := options.Now
	if now == nil {
		now = time.Now
	}
	collectBudget := options.CollectBudget
	if collectBudget <= 0 {
		collectBudget = defaultCollectBudget
	}
	longBudget := options.LongCollectBudget
	if longBudget <= 0 {
		longBudget = defaultLongCollectBudget
	}
	perCallTimeout := options.PerCallTimeout
	if perCallTimeout <= 0 {
		perCallTimeout = defaultPerCallTimeout
	}
	warmLongInterval := options.WarmLongInterval
	if warmLongInterval <= 0 {
		warmLongInterval = defaultWarmLongInterval
	}
	warmTimezone := options.WarmTimezone
	if warmTimezone == "" {
		warmTimezone = defaultWarmTimezone
	}
	return &Service{
		client:         client,
		encryptionKey:  encryptionKey,
		logger:         logger,
		cacheTTL:       cacheTTL,
		httpTimeout:    httpTimeout,
		now:            now,
		snapshots:      map[string]cachedSnapshot{},
		keys:           map[string]cachedKeys{},
		teams:          map[string]cachedTeam{},
		cache:            options.Cache,
		collectBudget:    collectBudget,
		longBudget:       longBudget,
		perCallTimeout:   perCallTimeout,
		warmInterval:     options.WarmInterval,
		warmLongInterval: warmLongInterval,
		warmTimezone:     warmTimezone,
		warmToken:        fmt.Sprintf("%d-%d", os.Getpid(), time.Now().UnixNano()),
	}
}

// Credits returns the credits snapshot for one user and dashboard range. It
// never returns an error: every failure is expressed as an unavailable
// snapshot so the usage dashboard can fail soft.
func (s *Service) Credits(ctx context.Context, userID int, params Params) Snapshot {
	now := s.now().UTC()
	snapshot := Snapshot{AsOf: now, Status: StatusError}
	if s == nil || s.client == nil {
		snapshot.Message = "Kiro 用量服务未配置"
		return snapshot
	}
	user, err := s.client.User.Get(ctx, userID)
	if err != nil {
		s.logger.Warn("kiro credits: load user", zap.Int("user_id", userID), zap.Error(err))
		snapshot.Message = "无法读取当前用户"
		return snapshot
	}
	if user.RelayUserID == nil || *user.RelayUserID <= 0 {
		snapshot.Status = StatusUnlinked
		snapshot.Message = "当前账号未关联 AI 服务用户"
		return snapshot
	}
	relayUserID := int64(*user.RelayUserID)

	row, err := s.source(ctx)
	if err != nil {
		if ent.IsNotFound(err) {
			snapshot.Status = StatusNoSource
			snapshot.Message = "尚未配置 kiro2cc 服务入口"
			return snapshot
		}
		s.logger.Warn("kiro credits: resolve service entry", zap.Error(err))
		snapshot.Message = "Kiro 用量暂时不可用"
		return snapshot
	}
	snapshot.Configured = true

	window, err := parseWindow(params, now)
	if err != nil {
		s.logger.Warn("kiro credits: invalid range", zap.Error(err), zap.Int("user_id", userID))
		snapshot.Message = "用量时间范围无效"
		return snapshot
	}

	if s.cache != nil {
		token, err := pkg.Decrypt(row.AdminAPIKey, s.encryptionKey)
		if err != nil || strings.TrimSpace(token) == "" {
			s.logger.Warn("kiro credits: decrypt admin token", zap.Int("provider_id", row.ID), zap.Error(err))
			snapshot.Message = "kiro2cc 凭据无法解密"
			return snapshot
		}
		client := newAdminClient(row.BaseURL, token, s.httpTimeout, s.perCallTimeout)
		value, err := s.cachedCreditsFor(ctx, client, row, relayUserID, params)
		if err != nil {
			s.logger.Warn("kiro credits: cached read", zap.Int("provider_id", row.ID), zap.Error(err))
			snapshot.Message = "Kiro 用量暂时不可用"
			return snapshot
		}
		return snapshotFromValue(value, now)
	}

	cacheKey := cacheKeyFor(row, relayUserID, window)
	if cached, ok := s.loadSnapshot(cacheKey, now); ok {
		return cached
	}

	snapshot = s.collect(ctx, row, relayUserID, window, params.Granularity, now)
	s.storeSnapshot(cacheKey, snapshot, now)
	return snapshot
}

func (s *Service) source(ctx context.Context) (*ent.RelayProvider, error) {
	return s.client.RelayProvider.Query().
		Where(
			relayprovider.ServiceTypeEQ(serviceTypeKiro2CC),
			relayprovider.EnabledEQ(true),
		).
		Order(ent.Asc(relayprovider.FieldID)).
		First(ctx)
}

func (s *Service) collect(ctx context.Context, row *ent.RelayProvider, relayUserID int64, window window, granularity string, now time.Time) Snapshot {
	snapshot := Snapshot{
		Configured: true,
		AsOf:       now,
		ByModel:    []ModelCredits{},
		ByDay:      []DayCredits{},
	}

	token, err := pkg.Decrypt(row.AdminAPIKey, s.encryptionKey)
	if err != nil || strings.TrimSpace(token) == "" {
		s.logger.Warn("kiro credits: decrypt admin token", zap.Int("provider_id", row.ID), zap.Error(err))
		snapshot.Status = StatusError
		snapshot.Message = "kiro2cc 凭据无法解密"
		return snapshot
	}
	client := newAdminClient(row.BaseURL, token, s.httpTimeout, s.perCallTimeout)

	keys, err := s.listKeys(ctx, client, row)
	if err != nil {
		s.logger.Warn("kiro credits: list kiro2cc keys", zap.Int("provider_id", row.ID), zap.Error(err))
		snapshot.Status = StatusError
		snapshot.Message = "Kiro 用量暂时不可用"
		return snapshot
	}
	key, found, ambiguous := matchKey(keys, relayUserID)
	if !found {
		snapshot.Status = StatusNoKey
		snapshot.Message = "尚未在该用户下产生 Kiro CLI 调用"
		return snapshot
	}
	snapshot.KeyFound = true
	snapshot.AmbiguousKey = ambiguous

	summary, err := client.usageSummary(ctx, key.ID)
	if err != nil {
		s.logger.Warn("kiro credits: read key usage", zap.Int("provider_id", row.ID), zap.Error(err))
		snapshot.Status = StatusError
		snapshot.Message = "Kiro 用量暂时不可用"
		return snapshot
	}
	snapshot.LifetimeCredits = summary.TotalCredits
	snapshot.LifetimeRequests = summary.TotalRequests

	aggregated, rangePartial, err := s.collectRange(ctx, client, key.ID, window, granularity)
	if err != nil {
		s.logger.Warn("kiro credits: read key records", zap.Int("provider_id", row.ID), zap.Error(err))
		snapshot.Status = StatusError
		snapshot.Message = "Kiro 用量暂时不可用"
		return snapshot
	}
	snapshot.Credits = aggregated.credits
	snapshot.CreditsSaved = aggregated.creditsSaved
	snapshot.Requests = aggregated.requests
	snapshot.InputTokens = aggregated.inputTokens
	snapshot.OutputTokens = aggregated.outputTokens
	snapshot.ByModel = aggregated.byModel
	snapshot.ByDay = aggregated.byDay
	if rangePartial || aggregated.missingCredits {
		// Records without a real metering value can only be a lower bound.
		snapshot.Partial = true
	}

	snapshot.Available = true
	snapshot.Status = StatusOK
	return snapshot
}

// collectRange reads one key's records inside the window and aggregates them.
// It returns partial=true when the record page cap is hit before the window's
// oldest record, so callers can render the totals as a lower bound.
// collectAggregate prefers kiro2cc's daily-store aggregation (one request) and
// falls back to the record walk when the endpoint is missing on older kiro2cc
// builds or the requested dimension cannot be expressed by it.
func (s *Service) collectAggregate(ctx context.Context, client *adminClient, keyID int64, window window, granularity string) (aggregateResult, error) {
	aggregated, ok, err := s.collectFromRange(ctx, client, keyID, window, granularity)
	if err != nil {
		return aggregateResult{}, err
	}
	if ok {
		return aggregated, nil
	}
	walked, partial, err := s.collectRange(ctx, client, keyID, window, granularity)
	if err != nil {
		return aggregateResult{}, err
	}
	if partial {
		walked.missingCredits = true
	}
	return walked, nil
}

// collectFromRange asks kiro2cc for the window in one call. The daily store is
// keyed by CST dates and has no hourly buckets, so hourly views and callers in
// other timezones keep using the record walk.
func (s *Service) collectFromRange(ctx context.Context, client *adminClient, keyID int64, window window, granularity string) (aggregateResult, bool, error) {
	if granularity == "hour" || window.location.String() != defaultWarmTimezone {
		return aggregateResult{}, false, nil
	}
	start := window.start.In(window.location).Format(dateLayout)
	end := window.endExclusive.Add(-time.Nanosecond).In(window.location).Format(dateLayout)
	summary, err := client.usageRange(ctx, keyID, start, end)
	if err != nil {
		if errors.Is(err, errAdminRouteMissing) {
			return aggregateResult{}, false, nil
		}
		return aggregateResult{}, false, err
	}
	return aggregateFromRange(summary), true, nil
}

// aggregateFromRange maps kiro2cc's daily aggregation onto the internal shape.
// Its credits already fall back to the per-model estimate, so the value is
// complete rather than a lower bound.
func aggregateFromRange(summary *usageRangeSummary) aggregateResult {
	result := aggregateResult{
		credits:      summary.TotalCredits,
		creditsSaved: summary.TotalCreditsSaved,
		requests:     summary.TotalRequests,
		inputTokens:  summary.TotalInputTokens,
		outputTokens: summary.TotalOutputTokens,
		byModel:      make([]ModelCredits, 0, len(summary.ByModel)),
		byDay:        make([]DayCredits, 0, len(summary.ByDay)),
	}
	for _, day := range summary.ByDay {
		result.byDay = append(result.byDay, DayCredits{
			Date:     day.Date,
			Requests: day.Requests,
			Credits:  day.Credits,
		})
	}
	for _, model := range summary.ByModel {
		result.byModel = append(result.byModel, ModelCredits{
			Model:        model.Model,
			Requests:     model.Requests,
			InputTokens:  model.InputTokens,
			OutputTokens: model.OutputTokens,
			Credits:      model.Credits,
		})
	}
	return result
}

func (s *Service) collectRange(ctx context.Context, client *adminClient, keyID int64, window window, granularity string) (aggregateResult, bool, error) {
	records := make([]usageRecord, 0, 128)
	partial := false
	page := 1
	for page <= maxRecordPages {
		if ctx.Err() != nil {
			// The per-request budget ran out: return what we already aggregated
			// as a lower bound instead of failing the whole user.
			if len(records) == 0 {
				return aggregateResult{}, false, ctx.Err()
			}
			partial = true
			break
		}
		pageData, err := client.usageRecords(ctx, keyID, page, recordPageSize)
		if err != nil {
			if ctx.Err() != nil && len(records) > 0 {
				partial = true
				break
			}
			return aggregateResult{}, false, err
		}
		reachedOlder := false
		for _, record := range pageData.Records {
			if record.CreatedAt.Before(window.start) {
				reachedOlder = true
				continue
			}
			if record.CreatedAt.Before(window.endExclusive) {
				records = append(records, record)
			}
		}
		if reachedOlder || page >= pageData.TotalPages || len(pageData.Records) == 0 {
			break
		}
		if page == maxRecordPages {
			partial = true
		}
		page++
	}
	return aggregateRecords(window, records, granularity), partial, nil
}

type aggregateResult struct {
	credits        float64
	creditsSaved   float64
	requests       int64
	inputTokens    int64
	outputTokens   int64
	byModel        []ModelCredits
	byDay          []DayCredits
	missingCredits bool
}

// aggregateRecords buckets the in-range kiro2cc records by model and by the
// caller's timezone day. Nil credits values are treated as unknown (zero) and
// flagged so callers can render the totals as a lower bound.
func aggregateRecords(window window, records []usageRecord, granularity string) aggregateResult {
	result := aggregateResult{byModel: []ModelCredits{}, byDay: []DayCredits{}}
	modelBuckets := map[string]*ModelCredits{}
	dayBuckets := map[string]*DayCredits{}
	for _, record := range records {
		credits := 0.0
		if record.CreditsUsed != nil {
			credits = *record.CreditsUsed
		} else {
			result.missingCredits = true
		}
		saved := 0.0
		if record.CreditsSaved != nil {
			saved = *record.CreditsSaved
		}
		result.credits += credits
		result.creditsSaved += saved
		result.requests++
		result.inputTokens += record.InputTokens
		result.outputTokens += record.OutputTokens

		modelBucket := modelBuckets[record.Model]
		if modelBucket == nil {
			modelBucket = &ModelCredits{Model: record.Model}
			modelBuckets[record.Model] = modelBucket
		}
		modelBucket.Requests++
		modelBucket.Credits += credits
		modelBucket.InputTokens += record.InputTokens
		modelBucket.OutputTokens += record.OutputTokens

		day := bucketKey(record.CreatedAt, window.location, granularity)
		dayBucket := dayBuckets[day]
		if dayBucket == nil {
			dayBucket = &DayCredits{Date: day}
			dayBuckets[day] = dayBucket
		}
		dayBucket.Requests++
		dayBucket.Credits += credits
	}
	for _, bucket := range modelBuckets {
		result.byModel = append(result.byModel, *bucket)
	}
	sort.Slice(result.byModel, func(i, j int) bool {
		if result.byModel[i].Credits != result.byModel[j].Credits {
			return result.byModel[i].Credits > result.byModel[j].Credits
		}
		return result.byModel[i].Model < result.byModel[j].Model
	})
	for _, bucket := range dayBuckets {
		result.byDay = append(result.byDay, *bucket)
	}
	sort.Slice(result.byDay, func(i, j int) bool { return result.byDay[i].Date < result.byDay[j].Date })
	return result
}

func (s *Service) listKeys(ctx context.Context, client *adminClient, row *ent.RelayProvider) ([]adminKey, error) {
	cacheKey := strconv.Itoa(row.ID) + ":" + strconv.FormatInt(row.ConfigurationVersion, 10)
	now := s.now()
	s.mu.Lock()
	cached, ok := s.keys[cacheKey]
	s.mu.Unlock()
	if ok && now.Before(cached.expiresAt) {
		return cached.value, nil
	}
	keys, err := client.listKeys(ctx)
	if err != nil {
		return nil, err
	}
	s.mu.Lock()
	s.keys[cacheKey] = cachedKeys{value: keys, expiresAt: now.Add(defaultKeyTTL)}
	s.mu.Unlock()
	return keys, nil
}

// matchKey returns the kiro2cc key provisioned by the native gateway for one
// sub2api user. Modern keys are named sub2api-<user id>-<identity>; the legacy
// spelling sub2api-user-<user id> is also accepted.
func matchKey(keys []adminKey, relayUserID int64) (adminKey, bool, bool) {
	modernPrefix := modernKeyNameBase + strconv.FormatInt(relayUserID, 10) + "-"
	legacyName := legacyKeyNameBase + strconv.FormatInt(relayUserID, 10)
	var matches []adminKey
	for _, key := range keys {
		name := strings.TrimSpace(key.Name)
		if strings.HasPrefix(name, modernPrefix) || name == legacyName {
			matches = append(matches, key)
		}
	}
	if len(matches) == 0 {
		return adminKey{}, false, false
	}
	sort.Slice(matches, func(i, j int) bool { return matches[i].ID > matches[j].ID })
	return matches[0], true, len(matches) > 1
}

type window struct {
	start        time.Time
	endExclusive time.Time
	location     *time.Location
}

// budgetFor bounds one collection. Long windows need an order of magnitude
// more kiro2cc pages than a week, so they get the long budget; everything else
// keeps the short one that also protects the team fan-out latency.
func (s *Service) budgetFor(w window) time.Duration {
	if s.longBudget > 0 && w.endExclusive.Sub(w.start) > longWindowSpan {
		return s.longBudget
	}
	return s.collectBudget
}

func parseWindow(params Params, now time.Time) (window, error) {
	location := time.UTC
	if tz := strings.TrimSpace(params.Timezone); tz != "" {
		if loaded, err := time.LoadLocation(tz); err == nil {
			location = loaded
		}
	}
	startDate := strings.TrimSpace(params.StartDate)
	endDate := strings.TrimSpace(params.EndDate)
	if startDate == "" || endDate == "" {
		today := now.In(location)
		startDate = today.AddDate(0, 0, -6).Format(dateLayout)
		endDate = today.Format(dateLayout)
	}
	start, err := time.ParseInLocation(dateLayout, startDate, location)
	if err != nil {
		return window{}, fmt.Errorf("invalid start date %q: %w", startDate, err)
	}
	end, err := time.ParseInLocation(dateLayout, endDate, location)
	if err != nil {
		return window{}, fmt.Errorf("invalid end date %q: %w", endDate, err)
	}
	if end.Before(start) {
		return window{}, fmt.Errorf("end date %q is before start date %q", endDate, startDate)
	}
	return window{start: start, endExclusive: end.AddDate(0, 0, 1), location: location}, nil
}

func cacheKeyFor(row *ent.RelayProvider, relayUserID int64, window window) string {
	return fmt.Sprintf("%d:%d:%d:%s:%s:%s",
		row.ID,
		row.ConfigurationVersion,
		relayUserID,
		window.start.Format(time.RFC3339),
		window.endExclusive.Format(time.RFC3339),
		window.location.String(),
	)
}

func (s *Service) loadSnapshot(key string, now time.Time) (Snapshot, bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	cached, ok := s.snapshots[key]
	if !ok || !now.Before(cached.expiresAt) {
		if ok {
			delete(s.snapshots, key)
		}
		return Snapshot{}, false
	}
	return cached.value, true
}

func (s *Service) storeSnapshot(key string, snapshot Snapshot, now time.Time) {
	s.mu.Lock()
	defer s.mu.Unlock()
	// Keep the map bounded: dashboards are per user and range, and a stale
	// entry only costs a re-read.
	if len(s.snapshots) > 4096 {
		for existing := range s.snapshots {
			delete(s.snapshots, existing)
		}
	}
	s.snapshots[key] = cachedSnapshot{value: snapshot, expiresAt: now.Add(s.cacheTTL)}
}

// ResetCache drops cached snapshots and key lists. Tests use it; production
// relies on the short TTL instead.
func (s *Service) ResetCache() {
	if s == nil {
		return
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	s.snapshots = map[string]cachedSnapshot{}
	s.keys = map[string]cachedKeys{}
	s.teams = map[string]cachedTeam{}
}

// Batch aggregates credits for a set of users over one dashboard range. It is
// read-only and fails soft: any upstream failure yields an unavailable
// TeamCredits instead of an error.
func (s *Service) Batch(ctx context.Context, users []UserRef, params Params) TeamCredits {
	now := s.now().UTC()
	result := TeamCredits{
		AsOf:    now,
		Status:  StatusError,
		ByModel: []ModelCredits{},
		ByDay:   []DayCredits{},
		Users:   []UserCredits{},
	}
	if s == nil || s.client == nil {
		result.Message = "Kiro 用量服务未配置"
		return result
	}
	refs := normalizeRefs(users)
	if len(refs) == 0 {
		result.Status = StatusOK
		result.Available = true
		return result
	}

	row, err := s.source(ctx)
	if err != nil {
		if ent.IsNotFound(err) {
			result.Status = StatusNoSource
			result.Message = "尚未配置 kiro2cc 服务入口"
			return result
		}
		s.logger.Warn("kiro credits: resolve service entry for batch", zap.Error(err))
		result.Message = "Kiro 用量暂时不可用"
		return result
	}
	result.Configured = true

	window, err := parseWindow(params, now)
	if err != nil {
		s.logger.Warn("kiro credits: invalid team range", zap.Error(err))
		result.Message = "用量时间范围无效"
		return result
	}
	if budget := s.budgetFor(window); budget > 0 {
		var cancel context.CancelFunc
		ctx, cancel = context.WithTimeout(ctx, budget)
		defer cancel()
	}

	cacheKey := teamCacheKey(row, refs, window, params.Granularity)
	if cached, ok := s.loadTeam(cacheKey, now); ok {
		return cached
	}

	token, err := pkg.Decrypt(row.AdminAPIKey, s.encryptionKey)
	if err != nil || strings.TrimSpace(token) == "" {
		s.logger.Warn("kiro credits: decrypt admin token for batch", zap.Int("provider_id", row.ID), zap.Error(err))
		result.Message = "kiro2cc 凭据无法解密"
		return result
	}
	client := newAdminClient(row.BaseURL, token, s.httpTimeout, s.perCallTimeout)
	var keys []adminKey
	if s.cache == nil {
		keys, err = s.listKeys(ctx, client, row)
		if err != nil {
			s.logger.Warn("kiro credits: list kiro2cc keys for batch", zap.Int("provider_id", row.ID), zap.Error(err))
			result.Message = "Kiro 用量暂时不可用"
			return result
		}
	}

	perUser := make([]UserCredits, len(refs))
	errs := make([]error, len(refs))
	sem := make(chan struct{}, 4)
	var wg sync.WaitGroup
	for index := range refs {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			sem <- struct{}{}
			defer func() { <-sem }()
			ref := refs[i]
			entry := UserCredits{
				UserID:      ref.UserID,
				RelayUserID: ref.RelayUserID,
				ByModel:     []ModelCredits{},
				ByDay:       []DayCredits{},
			}
			if s.cache != nil {
				value, readErr := s.cachedCreditsFor(ctx, client, row, ref.RelayUserID, params)
				if readErr != nil {
					errs[i] = readErr
					entry.Partial = true
					entry.Error = creditsErrorReason(readErr)
					perUser[i] = entry
					return
				}
				entry.KeyFound = value.KeyFound
				entry.Credits = value.Credits
				entry.CreditsSaved = value.CreditsSaved
				entry.Requests = value.Requests
				entry.InputTokens = value.InputTokens
				entry.OutputTokens = value.OutputTokens
				entry.ByModel = value.ByModel
				entry.ByDay = value.ByDay
				entry.Partial = value.partial()
				perUser[i] = entry
				return
			}
			key, found, _ := matchKey(keys, ref.RelayUserID)
			if !found {
				perUser[i] = entry
				return
			}
			entry.KeyFound = true
			aggregated, partial, err := s.collectRange(ctx, client, key.ID, window, params.Granularity)
			if err != nil {
				errs[i] = err
				entry.Partial = true
				entry.Error = creditsErrorReason(err)
				perUser[i] = entry
				return
			}
			entry.Credits = aggregated.credits
			entry.CreditsSaved = aggregated.creditsSaved
			entry.Requests = aggregated.requests
			entry.InputTokens = aggregated.inputTokens
			entry.OutputTokens = aggregated.outputTokens
			entry.ByModel = aggregated.byModel
			entry.ByDay = aggregated.byDay
			entry.Partial = partial || aggregated.missingCredits
			perUser[i] = entry
		}(index)
	}
	wg.Wait()
	result.RequestedUsers = len(refs)
	counted := 0
	for index, err := range errs {
		if err != nil {
			// One slow user must not blank the whole team table: keep the users
			// that answered, mark the rest partial and keep the coverage honest.
			s.logger.Warn("kiro credits: batch user range failed", zap.Int64("relay_user_id", refs[index].RelayUserID), zap.Error(err))
			perUser[index].Partial = true
			continue
		}
		counted++
	}
	result.CountedUsers = counted
	if counted < len(refs) {
		result.Partial = true
	}

	modelBuckets := map[string]*ModelCredits{}
	dayBuckets := map[string]*DayCredits{}
	for _, entry := range perUser {
		if entry.KeyFound {
			result.KeyCount++
		}
		result.Credits += entry.Credits
		result.CreditsSaved += entry.CreditsSaved
		result.Requests += entry.Requests
		result.InputTokens += entry.InputTokens
		result.OutputTokens += entry.OutputTokens
		result.Partial = result.Partial || entry.Partial
		for _, model := range entry.ByModel {
			bucket := modelBuckets[model.Model]
			if bucket == nil {
				bucket = &ModelCredits{Model: model.Model}
				modelBuckets[model.Model] = bucket
			}
			bucket.Requests += model.Requests
			bucket.Credits += model.Credits
			bucket.InputTokens += model.InputTokens
			bucket.OutputTokens += model.OutputTokens
		}
		for _, day := range entry.ByDay {
			bucket := dayBuckets[day.Date]
			if bucket == nil {
				bucket = &DayCredits{Date: day.Date}
				dayBuckets[day.Date] = bucket
			}
			bucket.Requests += day.Requests
			bucket.Credits += day.Credits
		}
	}
	for _, bucket := range modelBuckets {
		result.ByModel = append(result.ByModel, *bucket)
	}
	sort.Slice(result.ByModel, func(i, j int) bool {
		if result.ByModel[i].Credits != result.ByModel[j].Credits {
			return result.ByModel[i].Credits > result.ByModel[j].Credits
		}
		return result.ByModel[i].Model < result.ByModel[j].Model
	})
	for _, bucket := range dayBuckets {
		result.ByDay = append(result.ByDay, *bucket)
	}
	sort.Slice(result.ByDay, func(i, j int) bool { return result.ByDay[i].Date < result.ByDay[j].Date })
	result.Users = perUser

	result.Available = true
	result.Status = StatusOK
	s.storeTeam(cacheKey, result, now)
	return result
}

func bucketKey(value time.Time, location *time.Location, granularity string) string {
	local := value.In(location)
	if granularity == "hour" {
		return local.Format("2006-01-02T15:00")
	}
	return local.Format(dateLayout)
}

func normalizeRefs(users []UserRef) []UserRef {
	seen := map[int64]struct{}{}
	refs := make([]UserRef, 0, len(users))
	for _, user := range users {
		if user.RelayUserID <= 0 {
			continue
		}
		if _, ok := seen[user.RelayUserID]; ok {
			continue
		}
		seen[user.RelayUserID] = struct{}{}
		refs = append(refs, user)
	}
	sort.Slice(refs, func(i, j int) bool { return refs[i].RelayUserID < refs[j].RelayUserID })
	return refs
}

func teamCacheKey(row *ent.RelayProvider, refs []UserRef, window window, granularity string) string {
	ids := make([]string, 0, len(refs))
	for _, ref := range refs {
		ids = append(ids, strconv.Itoa(ref.UserID)+"/"+strconv.FormatInt(ref.RelayUserID, 10))
	}
	// Peer totals use daily data. A representative viewing the same
	// roster and dates may require hourly buckets or different local IDs.
	return fmt.Sprintf("%d:%d:team:%s:%s:%s:%s:%s",
		row.ID,
		row.ConfigurationVersion,
		granularity,
		strings.Join(ids, ","),
		window.start.Format(time.RFC3339),
		window.endExclusive.Format(time.RFC3339),
		window.location.String(),
	)
}

func (s *Service) loadTeam(key string, now time.Time) (TeamCredits, bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	cached, ok := s.teams[key]
	if !ok || !now.Before(cached.expiresAt) {
		if ok {
			delete(s.teams, key)
		}
		return TeamCredits{}, false
	}
	return cached.value, true
}

func (s *Service) storeTeam(key string, value TeamCredits, now time.Time) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if len(s.teams) > 1024 {
		for existing := range s.teams {
			delete(s.teams, existing)
		}
	}
	s.teams[key] = cachedTeam{value: value, expiresAt: now.Add(s.cacheTTL)}
}

// creditsErrorReason maps a per-member read failure to the short reason the
// dashboard renders inside the credits cell.
func creditsErrorReason(err error) string {
	if errors.Is(err, context.DeadlineExceeded) || errors.Is(err, context.Canceled) {
		return "timeout"
	}
	return "error"
}
