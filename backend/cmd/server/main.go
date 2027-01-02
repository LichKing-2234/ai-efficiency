package main

import (
	"context"
	"database/sql"
	"fmt"
	"net"
	"net/http"
	"os"
	"os/signal"
	"strings"
	"sync/atomic"
	"syscall"
	"time"

	"github.com/ai-efficiency/backend/ent"
	_ "github.com/ai-efficiency/backend/ent/runtime"
	"github.com/ai-efficiency/backend/internal/accountquota"
	"github.com/ai-efficiency/backend/internal/attribution"
	"github.com/ai-efficiency/backend/internal/attributionledger"
	"github.com/ai-efficiency/backend/internal/attributionreconcile"
	"github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/authsettings"
	"github.com/ai-efficiency/backend/internal/authstate"
	"github.com/ai-efficiency/backend/internal/buildinfo"
	"github.com/ai-efficiency/backend/internal/checkpoint"
	"github.com/ai-efficiency/backend/internal/config"
	"github.com/ai-efficiency/backend/internal/credential"
	"github.com/ai-efficiency/backend/internal/directorysync"
	"github.com/ai-efficiency/backend/internal/efficiency"
	"github.com/ai-efficiency/backend/internal/handler"
	"github.com/ai-efficiency/backend/internal/health"
	"github.com/ai-efficiency/backend/internal/httpclient"
	"github.com/ai-efficiency/backend/internal/kirocredits"
	"github.com/ai-efficiency/backend/internal/middleware"
	"github.com/ai-efficiency/backend/internal/oauth"
	"github.com/ai-efficiency/backend/internal/opsmonitoring"
	"github.com/ai-efficiency/backend/internal/owneraccount"
	"github.com/ai-efficiency/backend/internal/personalusage"
	"github.com/ai-efficiency/backend/internal/prsync"
	"github.com/ai-efficiency/backend/internal/prusage"
	"github.com/ai-efficiency/backend/internal/readcache"
	"github.com/ai-efficiency/backend/internal/redisruntime"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/relayplanning"
	"github.com/ai-efficiency/backend/internal/relayruntime"
	"github.com/ai-efficiency/backend/internal/repo"
	"github.com/ai-efficiency/backend/internal/representativescope"
	"github.com/ai-efficiency/backend/internal/teamaccount"
	"github.com/ai-efficiency/backend/internal/teamusage"
	"github.com/ai-efficiency/backend/internal/telemetry"
	"github.com/ai-efficiency/backend/internal/versioncheck"
	"github.com/ai-efficiency/backend/internal/webhook"
	"github.com/ai-efficiency/backend/internal/workitems"
	"github.com/gin-gonic/gin"
	_ "github.com/lib/pq"
	redis "github.com/redis/go-redis/v9"

	entsql "entgo.io/ent/dialect/sql"
	"go.uber.org/zap"
)

// authTokenAdapter adapts auth.Service to the oauth.TokenGenerator interface.
type authTokenAdapter struct {
	authService *auth.Service
}

func newHTTPServer(addr string, handler http.Handler, cfg config.ServerConfig) *http.Server {
	return &http.Server{
		Addr:              addr,
		Handler:           handler,
		ReadHeaderTimeout: time.Duration(cfg.ReadHeaderTimeoutSeconds) * time.Second,
		IdleTimeout:       time.Duration(cfg.IdleTimeoutSeconds) * time.Second,
	}
}

type runtimeHTTPClients struct {
	runtimeRelay  *http.Client
	providerRelay *http.Client
	usageStats    *http.Client
	// AutoWonder inference streams may outlive the shared browser deadline.
	// Eligibility and catalog checks continue to use providerRelay.
	autoWonderInference *http.Client
	// accountOperations serves only owner-account account operations, which hold
	// one upstream call for up to a minute. It keeps its own transport so those
	// calls cannot exhaust the shared runtime pool.
	accountOperations *http.Client
	directory         *http.Client
	settings          *http.Client
	scm               *http.Client
	version           *http.Client
	webhook           *http.Client
	oidc              *http.Client
}

func (c runtimeHTTPClients) newRelayProvider(baseURL, apiKey, model string, logger *zap.Logger) relay.Provider {
	return relay.NewSub2apiProviderWithStatsClient(c.providerRelay, c.usageStats, baseURL, apiKey, model, logger)
}

func httpClientOptions(cfg config.HTTPClientConfig) httpclient.Options {
	return httpclient.Options{
		ConnectTimeout:        time.Duration(cfg.ConnectTimeoutSeconds) * time.Second,
		TLSHandshakeTimeout:   time.Duration(cfg.TLSHandshakeTimeoutSeconds) * time.Second,
		ResponseHeaderTimeout: time.Duration(cfg.ResponseHeaderTimeoutSeconds) * time.Second,
		OverallTimeout:        time.Duration(cfg.OverallTimeoutSeconds) * time.Second,
		IdleConnTimeout:       time.Duration(cfg.IdleConnTimeoutSeconds) * time.Second,
		MaxIdleConns:          cfg.MaxIdleConns,
		MaxIdleConnsPerHost:   cfg.MaxIdleConnsPerHost,
		MaxConnsPerHost:       cfg.MaxConnsPerHost,
	}
}

func newRuntimeHTTPClients(cfg config.HTTPClientConfig, relayWrappers ...httpclient.TransportWrapper) runtimeHTTPClients {
	downstreamOptions := httpClientOptions(cfg)
	relayClient := httpclient.New(downstreamOptions, relayWrappers...)
	generalClient := httpclient.New(downstreamOptions)

	// Configure the transport before wrapping it. A telemetry RoundTripper
	// hides the underlying *http.Transport from provider-level cloning.
	statsOptions := downstreamOptions
	statsOptions.ResponseHeaderTimeout = relay.UserUsageStatsTimeout
	statsOptions.OverallTimeout = relay.UserUsageStatsClientTimeout
	usageStats := httpclient.New(statsOptions, relayWrappers...)

	versionOptions := downstreamOptions
	versionOptions.OverallTimeout = config.VersionCheckTimeoutSeconds * time.Second
	version := httpclient.New(versionOptions)

	webhookOptions := downstreamOptions
	webhookOptions.OverallTimeout = config.QuotaNotificationWebhookTimeoutSeconds * time.Second
	webhook := httpclient.New(webhookOptions)

	accountOperationsOptions := downstreamOptions
	accountOperationsOptions.OverallTimeout = 60 * time.Second
	accountOperationsOptions.ResponseHeaderTimeout = 55 * time.Second
	accountOperations := httpclient.New(accountOperationsOptions, relayWrappers...)
	taskInferenceOptions := downstreamOptions
	taskInferenceOptions.OverallTimeout = 75 * time.Second
	taskInferenceOptions.ResponseHeaderTimeout = 60 * time.Second
	autoWonderInference := httpclient.New(taskInferenceOptions, relayWrappers...)

	return runtimeHTTPClients{
		runtimeRelay:        relayClient,
		providerRelay:       relayClient,
		usageStats:          usageStats,
		autoWonderInference: autoWonderInference,
		accountOperations:   accountOperations,
		directory:           generalClient,
		settings:            relayClient,
		scm:                 generalClient,
		version:             version,
		webhook:             webhook,
		oidc:                generalClient,
	}
}

func initializeRepoInventory(ctx context.Context, entClient *ent.Client, redisClient redis.UniversalClient, namespace string, metrics readcache.Metrics) (*repo.InventoryCache, *repo.InventoryRevisionStore, error) {
	revisions := repo.NewInventoryRevisionStore(entClient)
	if err := revisions.Ensure(ctx); err != nil {
		return nil, nil, fmt.Errorf("initialize repository inventory revision: %w", err)
	}
	cache, err := repo.NewInventoryCache(
		readcache.NewRedisStore(redisClient),
		revisions,
		repo.InventoryCacheOptions{Namespace: namespace, Metrics: metrics},
	)
	if err != nil {
		return nil, nil, fmt.Errorf("initialize repository inventory cache: %w", err)
	}
	return cache, revisions, nil
}

func (a *authTokenAdapter) GenerateAccessToken(userID int, username, role string) (string, string, int, error) {
	info := &auth.UserInfo{
		ID:       userID,
		Username: username,
		Role:     role,
	}
	pair, err := a.authService.GenerateTokenPairForUser(info)
	if err != nil {
		return "", "", 0, err
	}
	return pair.AccessToken, pair.RefreshToken, pair.ExpiresIn, nil
}

func main() {
	// Init logger
	logger, _ := zap.NewProduction()
	if os.Getenv("AE_SERVER_MODE") == "debug" {
		logger, _ = zap.NewDevelopment()
	}
	defer logger.Sync()

	// Load config
	explicitConfigPath := strings.TrimSpace(os.Getenv("AE_CONFIG_PATH"))
	settingsConfigPath := config.ResolveWritableConfigPath(explicitConfigPath, config.ResolveRuntimeStateDir(os.Getenv))
	loadConfigPath := settingsConfigPath
	if explicitConfigPath == "" {
		if _, statErr := os.Stat(loadConfigPath); statErr != nil {
			if os.IsNotExist(statErr) {
				loadConfigPath = ""
			} else {
				logger.Fatal("stat writable config", zap.String("path", loadConfigPath), zap.Error(statErr))
			}
		}
	}

	cfg, err := config.Load(loadConfigPath)
	if err != nil {
		logger.Fatal("load config", zap.Error(err))
	}
	attributionCutoverAt, err := config.AttributionCutoverTime(cfg.Attribution)
	if err != nil {
		logger.Fatal("load attribution cutover", zap.Error(err))
	}
	if err := config.EnsureWritableConfigFile(settingsConfigPath, cfg); err != nil {
		logger.Fatal("ensure writable config", zap.String("path", settingsConfigPath), zap.Error(err))
	}
	versionInfo := buildinfo.CurrentVersion()
	if len(os.Args) > 1 && (os.Args[1] == "--version" || os.Args[1] == "version") {
		fmt.Println(versionInfo.Version)
		return
	}
	logger.Info(
		"build metadata",
		zap.String("version", versionInfo.Version),
		zap.String("commit", versionInfo.Commit),
		zap.String("build_time", versionInfo.BuildTime),
	)
	if config.RequireExplicitDBDSN(cfg.DB.DSN) {
		logger.Fatal("DB.DSN is required and must point to PostgreSQL")
	}
	metrics := telemetry.NewMetrics(versionInfo.Version)
	cacheMetrics := newProductionCacheMetrics(metrics)
	httpClients := newRuntimeHTTPClients(
		cfg.HTTPClient,
		telemetry.WrapDependency(logger, versionInfo.Version, "relay", "http_request", metrics.DependencyObserver()),
	)
	defer httpClients.runtimeRelay.CloseIdleConnections()
	defer httpClients.usageStats.CloseIdleConnections()
	defer httpClients.accountOperations.CloseIdleConnections()
	representativeWriters, err := relay.LoadScopedAccountWriters(cfg.Relay.RepresentativeAccountWritersFile, httpClients.accountOperations)
	if err != nil {
		logger.Fatal("initialize scoped Relay account writers", zap.Error(err))
	}

	defer httpClients.directory.CloseIdleConnections()
	defer httpClients.version.CloseIdleConnections()
	defer httpClients.webhook.CloseIdleConnections()

	// Set gin mode
	if cfg.Server.Mode == "release" {
		gin.SetMode(gin.ReleaseMode)
	}

	// Connect to ai_efficiency database
	db, err := sql.Open("postgres", cfg.DB.DSN)
	if err != nil {
		logger.Fatal("connect ai_efficiency db", zap.Error(err))
	}
	sqlDB := db
	defer db.Close()
	db.SetMaxOpenConns(cfg.DB.MaxOpenConns)
	db.SetMaxIdleConns(cfg.DB.MaxIdleConns)
	db.SetConnMaxLifetime(time.Duration(cfg.DB.ConnMaxLifetime) * time.Second)
	if err := metrics.RegisterDBPool(db); err != nil {
		logger.Fatal("register database pool metrics", zap.Error(err))
	}

	if err := db.Ping(); err != nil {
		logger.Fatal("ping ai_efficiency db", zap.Error(err))
	}
	drv := entsql.OpenDB("postgres", db)
	entClient := ent.NewClient(ent.Driver(drv))
	logger.Info("connected to ai_efficiency database (PostgreSQL)")
	defer entClient.Close()

	// Auto-migrate
	if err := entClient.Schema.Create(context.Background()); err != nil {
		logger.Fatal("ent auto-migrate", zap.Error(err))
	}
	if err := dropLegacyRelayProviderAdminURL(context.Background(), db); err != nil {
		logger.Fatal("drop legacy relay provider admin_url", zap.Error(err))
	}
	if err := dropLegacyAttributionIdentityIndexes(context.Background(), db); err != nil {
		logger.Fatal("drop legacy attribution identity indexes", zap.Error(err))
	}
	if err := dropLegacyTeamAccountDepartmentUnique(context.Background(), db); err != nil {
		logger.Fatal("drop legacy team account department constraint", zap.Error(err))
	}
	if err := teamaccount.EnsureOrganizationShadowUsers(context.Background(), entClient); err != nil {
		logger.Warn("backfill organization account identities", zap.Error(err))
	}
	logger.Info("database schema migrated")
	settledOperations, err := relayplanning.SettleAbandonedOperations(
		context.Background(),
		entClient,
		relayplanning.OperationExecutionBudget+relayplanning.OperationSettlementMargin,
	)
	if err != nil {
		logger.Warn("settle abandoned Relay relationship operations", zap.Error(err))
	} else if settledOperations > 0 {
		logger.Info("settled abandoned Relay relationship operations", zap.Int("operations", settledOperations))
	}
	workItemsRevisionStore := workitems.NewRevisionStore(entClient)
	if err := workItemsRevisionStore.Ensure(context.Background()); err != nil {
		logger.Fatal("initialize work item counts revision", zap.Error(err))
	}
	if err := ensurePrimaryRelayProviderFromConfig(context.Background(), entClient, cfg.Relay, cfg.Encryption.Key); err != nil {
		logger.Fatal("bootstrap primary relay provider from config", zap.Error(err))
	}
	backfillResult, err := credential.BackfillLegacySCMCredentials(context.Background(), entClient, cfg.Encryption.Key)
	if err != nil {
		logger.Fatal("backfill legacy scm credentials", zap.Error(err))
	}
	if backfillResult != nil && len(backfillResult.Skipped) > 0 {
		logger.Warn("skipped legacy scm credential backfill rows", zap.Strings("providers", backfillResult.Skipped))
	}

	runtimeRelayCfg, relayConfigSource, err := resolveRuntimeRelayConfig(context.Background(), cfg.Relay, func(ctx context.Context) (*config.RelayConfig, error) {
		return loadPrimaryRelayConfig(ctx, entClient, cfg.Encryption.Key)
	})
	if err != nil {
		logger.Fatal("resolve runtime relay config", zap.Error(err))
	}
	cfg.Relay = runtimeRelayCfg

	// Init relay provider
	var relayProvider relay.Provider
	if cfg.Relay.URL != "" {
		relayProvider = httpClients.newRelayProvider(
			cfg.Relay.URL,
			cfg.Relay.AdminAPIKey,
			cfg.Relay.Model,
			logger,
		)
		logger.Info("relay provider initialized",
			zap.String("provider", cfg.Relay.Provider),
			zap.String("url", cfg.Relay.URL),
			zap.String("source", relayConfigSource),
		)
	}

	redisClient := redisruntime.NewClient(cfg.Redis)
	defer func() {
		if err := redisClient.Close(); err != nil {
			logger.Warn("close Redis client", zap.Error(err))
		}
	}()
	if err := metrics.RegisterRedisPool(redisClient); err != nil {
		logger.Fatal("register Redis pool metrics", zap.Error(err))
	}
	redisStore := readcache.NewRedisStore(redisClient)
	authStateStore := authstate.NewRedisStore(redisClient, cfg.Redis.Namespace)
	providerInvalidationBus, err := relayruntime.NewRedisInvalidationBus(redisClient, cfg.Redis.Namespace)
	if err != nil {
		logger.Fatal("initialize relay provider invalidation bus", zap.Error(err))
	}
	providerRuntime, err := relayruntime.NewManager(entClient, cfg.Encryption.Key, logger, relayruntime.Options{
		Namespace:       cfg.Redis.Namespace,
		Store:           redisStore,
		Bus:             providerInvalidationBus,
		MetadataMetrics: cacheMetrics.providerMetadata,
		Factory: func(row *ent.RelayProvider, adminAPIKey string) (relay.Provider, error) {
			return httpClients.newRelayProvider(
				row.BaseURL,
				adminAPIKey,
				row.DefaultModel,
				logger,
			), nil
		},
		AutoWonderInferenceFactory: func(row *ent.RelayProvider, employeeAPIKey string) (relay.Provider, error) {
			return relay.NewSub2apiProvider(
				httpClients.autoWonderInference,
				row.BaseURL,
				employeeAPIKey,
				row.DefaultModel,
				logger,
			), nil
		},
		// Owner-account mutations resolve through the long-running client: a reset
		// or invite can legitimately hold one upstream call for about a minute.
		LongRunningFactory: func(row *ent.RelayProvider, adminAPIKey string) (relay.Provider, error) {
			return relay.NewSub2apiProvider(
				httpClients.accountOperations,
				row.BaseURL,
				adminAPIKey,
				row.DefaultModel,
				logger,
			), nil
		},
	})
	if err != nil {
		logger.Fatal("initialize relay provider runtime", zap.Error(err))
	}
	providerRuntimeCtx, stopProviderRuntime := context.WithCancel(context.Background())
	defer stopProviderRuntime()
	providerRuntime.Start(providerRuntimeCtx)
	attributionReconciler, err := attributionreconcile.NewService(entClient, providerRuntime, logger, attributionreconcile.Options{Metrics: metrics.AttributionRecorder()})
	if err != nil {
		logger.Fatal("initialize v2 attribution reconciler", zap.Error(err))
	}
	attributionReconcilerCtx, stopAttributionReconciler := context.WithCancel(context.Background())
	defer stopAttributionReconciler()
	go attributionReconciler.Start(attributionReconcilerCtx)
	workItemsCache, err := workitems.NewCountsCache(
		redisStore,
		workItemsRevisionStore,
		workitems.CountsCacheOptions{
			Namespace: cfg.Redis.Namespace,
			Metrics:   cacheMetrics.workItemsCounts,
		},
	)
	if err != nil {
		logger.Fatal("initialize work item counts cache", zap.Error(err))
	}
	personalUsageCache, err := personalusage.NewCache(
		redisStore,
		personalusage.CacheOptions{
			Namespace: cfg.Redis.Namespace,
			// The refresh flight must outlive the bounded Relay origin read, so
			// an origin failure can serve an eligible stale generation instead of
			// being preempted by the flight deadline.
			RefreshTimeout:     personalusage.DefaultRefreshTimeout,
			Metrics:            cacheMetrics.personalUsage,
			QuotaMetrics:       cacheMetrics.groupQuotas,
			PoolMetrics:        cacheMetrics.groupPoolUsage,
			StatsMetrics:       cacheMetrics.usageStats,
			RecentStatsMetrics: cacheMetrics.recentStats,
		},
	)
	if err != nil {
		logger.Fatal("initialize personal usage cache", zap.Error(err))
	}
	kiroCreditsCache, err := kirocredits.NewCache(redisStore, kirocredits.CacheOptions{Namespace: cfg.Redis.Namespace})
	if err != nil {
		logger.Fatal("initialize kiro credits cache", zap.Error(err))
	}
	kiroWarmerCtx, stopKiroWarmer := context.WithCancel(context.Background())
	defer stopKiroWarmer()
	kiroCreditsService := kirocredits.NewService(entClient, cfg.Encryption.Key, kirocredits.Options{
		Logger:       logger,
		Cache:        kiroCreditsCache,
		WarmInterval: 4 * time.Minute,
	})
	go kiroCreditsService.StartWarmer(kiroWarmerCtx)

	representativeScopeCache, err := representativescope.NewCache(
		redisStore,
		representativescope.CacheOptions{Namespace: cfg.Redis.Namespace, Metrics: cacheMetrics.representativeScope},
	)
	if err != nil {
		logger.Fatal("initialize representative scope cache", zap.Error(err))
	}
	opsMonitoringCache, err := opsmonitoring.NewCache(redisStore, opsmonitoring.CacheOptions{Namespace: cfg.Redis.Namespace})
	if err != nil {
		logger.Fatal("initialize Ops Monitoring cache", zap.Error(err))
	}
	relayPlanningCache, err := relayplanning.NewCache(redisStore, relayplanning.CacheOptions{Namespace: cfg.Redis.Namespace})
	if err != nil {
		logger.Fatal("initialize Relay Planning cache", zap.Error(err))
	}
	teamUsageSnapshotCache, err := teamusage.NewSnapshotCache(
		redisStore,
		teamusage.SnapshotCacheOptions{
			Namespace:           cfg.Redis.Namespace,
			SummaryMetrics:      cacheMetrics.teamUsageSummary,
			TrendMetrics:        cacheMetrics.teamUsageTrend,
			MembersMetrics:      cacheMetrics.teamUsageMembers,
			OrganizationMetrics: cacheMetrics.teamUsageOrg,
		},
	)
	if err != nil {
		logger.Fatal("initialize team usage snapshot cache", zap.Error(err))
	}
	teamUsageOriginCache, err := teamusage.NewOriginCache(
		redisStore,
		teamusage.OriginCacheOptions{
			Namespace: cfg.Redis.Namespace,
			Metrics:   cacheMetrics.teamUsageOrigin,
		},
	)
	if err != nil {
		logger.Fatal("initialize team usage origin cache", zap.Error(err))
	}
	teamUsagePrewarmCache, err := teamusage.NewPrewarmCache(
		redisStore,
		teamusage.PrewarmCacheOptions{Namespace: cfg.Redis.Namespace},
	)
	if err != nil {
		logger.Fatal("initialize team usage prewarm cache", zap.Error(err))
	}
	teamUsagePrewarmReader, err := cacheMetrics.newTeamUsagePrewarmReader(teamUsagePrewarmCache)
	if err != nil {
		logger.Fatal("initialize team usage prewarm reader", zap.Error(err))
	}
	repoInventoryCache, repoInventoryRevisions, err := initializeRepoInventory(
		context.Background(),
		entClient,
		redisClient,
		cfg.Redis.Namespace,
		cacheMetrics.repositoryInventory,
	)
	if err != nil {
		logger.Fatal("initialize repository inventory", zap.Error(err))
	}

	// Load administrator-managed login settings. Database values override the
	// deployment configuration; a missing row falls back to deployment values.
	authSettingsStore := authsettings.NewStore(entClient, cfg.Encryption.Key)
	settingsCtx, cancelSettings := context.WithTimeout(context.Background(), 10*time.Second)

	ldapSettings := authsettings.FromConfigLDAP(cfg.Auth.LDAP)
	if stored, found, err := authSettingsStore.LoadLDAP(settingsCtx); err != nil {
		logger.Warn("load stored LDAP settings", zap.Error(err))
	} else if found {
		ldapSettings = *stored
	}

	oidcSettings := authsettings.FromConfigOIDC(cfg.Auth.OIDC)
	if stored, found, err := authSettingsStore.LoadOIDC(settingsCtx); err != nil {
		logger.Warn("load stored OIDC settings", zap.Error(err))
	} else if found {
		oidcSettings = *stored
	}
	cancelSettings()

	// Init LDAP config (shared between auth service and admin settings handler)
	var ldapConfig atomic.Pointer[config.LDAPConfig]
	ldapRuntimeConfig := ldapSettings.Config()
	ldapConfig.Store(&ldapRuntimeConfig)

	// Init auth service
	authService := auth.NewService(
		entClient,
		cfg.Auth.JWTSecret,
		cfg.Auth.AccessTokenTTL,
		cfg.Auth.RefreshTokenTTL,
		logger,
		cfg.Encryption.Key,
	)
	if oidcSettings.Enabled {
		oidcContext, cancelOIDC := context.WithTimeout(context.Background(), 30*time.Second)
		defer cancelOIDC()
		oidcRuntimeConfig := oidcSettings.AuthConfig(cfg.Server.FrontendURL)
		oidcRuntimeConfig.HTTPClient = httpClients.oidc
		oidcService, err := auth.NewOIDCServiceWithStore(oidcContext, oidcRuntimeConfig, authStateStore)
		if err != nil {
			logger.Fatal("initialize OIDC client", zap.Error(err))
		}
		authService.SetOIDCService(oidcService)
	}
	// When relay is configured, allow LDAP logins to provision/resolve a relay-side identity
	// (by stable username) for session/PR attribution.
	var relayIdentityResolver *auth.RelayIdentityResolver
	if relayProvider != nil {
		relayIdentityResolver = auth.NewRelayIdentityResolver(relayProvider, "")
		authService.SetRelayIdentityResolver(relayIdentityResolver)
	}

	// Register auth providers
	if relayProvider != nil {
		authService.RegisterProvider(auth.NewSSOProvider(relayProvider, logger))
	}
	authService.RegisterProvider(auth.NewLDAPProvider(&ldapConfig, logger))

	// Init repo service
	repoService := repo.NewService(entClient, cfg.Encryption.Key, logger, repo.ServiceOptions{
		WebhookPublicURL:       cfg.Server.PublicURL,
		FrontendURL:            cfg.Server.FrontendURL,
		ServerMode:             cfg.Server.Mode,
		HTTPClient:             httpClients.scm,
		InventoryCache:         repoInventoryCache,
		InventoryRevisionStore: repoInventoryRevisions,
	})

	// Init PR labeler (with optional relay usage stats lookup)
	labeler := efficiency.NewLabeler(entClient, relayProvider, logger)

	// Init webhook handler (with labeler for auto-labeling on PR events)
	webhookHandler := webhook.NewHandler(entClient, labeler, logger)
	prUsageService := prusage.NewService(entClient)
	syncService := prsync.NewService(entClient, labeler, logger, prUsageService)

	// Setup router
	var relayRuntimeUpdater interface {
		SetAdminAPIKey(string)
		SetModel(string)
	}
	if u, ok := relayProvider.(interface {
		SetAdminAPIKey(string)
		SetModel(string)
	}); ok {
		relayRuntimeUpdater = u
	}
	settingsHandler := handler.NewSettingsHandlerWithHTTPClient(settingsConfigPath, cfg.Relay, logger, httpClients.settings, relayRuntimeUpdater)

	// Init OAuth handler
	oauthServer := oauth.NewServer()
	oauthHandler := oauth.NewHandlerWithStore(oauthServer, cfg.Server.FrontendURL, &authTokenAdapter{authService: authService}, authStateStore)

	// Init provider handler
	providerHandler, err := handler.NewProviderHandler(entClient, cfg.Encryption.Key, logger, providerRuntime)
	if err != nil {
		logger.Fatal("initialize relay provider handler", zap.Error(err))
	}
	// Owner-account console: email-derived ownership, owner-scoped reads and the
	// gated async mutation surface. Both mutations stay off unless the deployment
	// opts in, and the startup sweep fails closed on abandoned running rows.
	ownerAccountService, err := owneraccount.NewService(entClient, sqlDB, providerRuntime, logger, owneraccount.Options{
		MutationsEnabled:     cfg.Relay.OwnerAccountMutationsEnabled,
		ImpersonationEnabled: cfg.Relay.OwnerAccountImpersonationEnabled,
		Observer:             metrics.OwnerAccountRecorder(),
	})
	if err != nil {
		logger.Fatal("initialize owner account service", zap.Error(err))
	}
	// Admin OpenAI quota sweep: the tab refreshes 额度/点数/重置券 of the pool
	// through bounded async fan-out. It never consumes a reset credit.
	accountQuotaService, err := accountquota.NewService(entClient, providerRuntime, logger, accountquota.Options{})
	if err != nil {
		logger.Fatal("initialize account quota service", zap.Error(err))
	}
	ownerAccountSweepCtx, cancelOwnerAccountSweep := context.WithTimeout(context.Background(), 10*time.Second)
	if swept, sweepErr := ownerAccountService.SweepStaleOperations(ownerAccountSweepCtx); sweepErr != nil {
		logger.Warn("sweep stale owner account operations", zap.Error(sweepErr))
	} else if swept > 0 {
		logger.Info("marked stale owner account operations unknown", zap.Int64("operations", swept))
	}
	cancelOwnerAccountSweep()

	directoryService := directorysync.NewService(entClient, directorysync.ServiceOptions{
		Executor:                  directorysync.NewExecutor(directorysync.ExecutorOptions{HTTPClient: httpClients.directory}),
		Credentials:               directorysync.NewEntCredentialResolver(entClient, cfg.Encryption.Key),
		RelayDisablers:            directorysync.NewProviderRelayDisablerResolver(providerHandler),
		RelayEnablers:             directorysync.NewProviderRelayEnablerResolver(providerHandler),
		TokenRevoker:              authService,
		WorkItemCountsInvalidator: workItemsRevisionStore,
		AutoDisableEnabled:        cfg.Directory.AutoDisable.Enabled,
	})
	directorySchedulerCtx, stopDirectoryScheduler := context.WithCancel(context.Background())
	defer stopDirectoryScheduler()
	directoryService.StartScheduler(directorySchedulerCtx, time.Minute)

	// Init admin settings handler
	adminSettingsHandler := handler.NewAdminSettingsHandler(
		authSettingsStore,
		authService,
		&ldapConfig,
		cfg.Auth.OIDC,
		cfg.Server.FrontendURL,
		httpClients.oidc,
		authStateStore,
	)

	checkpointService := checkpoint.NewService(entClient, checkpoint.ServiceOptions{
		InventoryRevisionStore: repoInventoryRevisions,
		RepoService:            repoService,
		RewriteLockDB:          sqlDB,
	})
	checkpointHandler := handler.NewCheckpointHandler(checkpointService)
	attributionService := attribution.NewService(entClient, relayProvider)
	handler.SetPRAttributionService(attributionService)
	handler.SetPRUsageService(prUsageService)
	var relayPinger health.Pinger
	if relayProvider != nil {
		relayPinger = health.FuncPinger(func(ctx context.Context) error {
			return relayProvider.Ping(ctx)
		})
	}
	healthService := health.NewService(
		health.FuncPinger(func(ctx context.Context) error {
			if sqlDB == nil {
				return nil
			}
			return sqlDB.PingContext(ctx)
		}),
		health.FuncPinger(func(ctx context.Context) error {
			if redisClient == nil {
				return nil
			}
			return redisClient.Ping(ctx).Err()
		}),
		relayPinger,
		versionInfo,
		health.WithReadyTimeout(time.Duration(cfg.Server.ReadinessTimeoutSeconds)*time.Second),
	)
	var releaseSource versioncheck.ReleaseSource
	if cfg.VersionCheck.Enabled && strings.TrimSpace(cfg.VersionCheck.ReleaseAPIURL) != "" {
		releaseSource = versioncheck.NewGitHubReleaseSource(httpClients.version, cfg.VersionCheck.ReleaseAPIURL)
	}
	versionCheckService := versioncheck.NewService(versionInfo, releaseSource)
	healthHandler := handler.NewHealthHandler(healthService, versionCheckService)
	webVitalsHandler := handler.NewWebVitalsHandler(metrics, handler.WebVitalsOptions{})
	autoWonderTasks, err := handler.NewAutoWonderTaskHandler(cfg.AutoWonder, providerHandler, entClient, cfg.Auth.JWTSecret, authStateStore)
	if err != nil {
		logger.Fatal("configure AutoWonder task inference", zap.Error(err))
	}

	r, err := handler.SetupRouter(
		entClient,
		sqlDB,
		authService,
		repoService,
		webhookHandler,
		syncService,
		settingsHandler,
		cfg.Encryption.Key,
		cfg.Server.PublicURL,
		middleware.CORS([]string{cfg.Server.FrontendURL}),
		oauthHandler,
		providerHandler,
		adminSettingsHandler,
		checkpointHandler,
		healthHandler,
		handler.RouterOptions{
			AutoWonderTasks:              autoWonderTasks,
			TeamAccounts:                 teamaccount.New(entClient, providerHandler, representativescope.NewWithCache(entClient, representativeScopeCache), cfg.Encryption.Key, logger),
			DirectoryService:             directoryService,
			PersonalUsageCache:           personalUsageCache,
			KiroCredits:                  kiroCreditsService,
			WorkItemsCache:               workItemsCache,
			WorkItemsRevisionStore:       workItemsRevisionStore,
			RepresentativeScopeCache:     representativeScopeCache,
			RepresentativeAccountWriters: representativeWriters,
			TeamUsageSnapshotCache:       teamUsageSnapshotCache,
			TeamUsageOriginCache:         teamUsageOriginCache,
			TeamUsagePrewarmReader:       teamUsagePrewarmReader,
			TeamUsageCursorSecret:        cfg.Encryption.Key,
			WebhookHTTPClient:            httpClients.webhook,
			RequestLogger:                logger,
			RequestObserver:              metrics.RequestObserver(),
			WebVitalsHandler:             webVitalsHandler,
			AttributionProtocol: attributionledger.ProtocolContract{
				LedgerEpoch: cfg.Attribution.LedgerEpoch, V1WritePolicy: cfg.Attribution.V1WritePolicy, MinimumCLIVersion: cfg.Attribution.MinimumCLIVersion,
			},
			AttributionCutoverAt:             attributionCutoverAt,
			AttributionSetupAvailable:        cfg.Attribution.SetupAvailable,
			AttributionReadinessAvailable:    cfg.Attribution.ReadinessAvailable,
			GuidesConfig:                     cfg.Guides,
			OpsMonitoringCache:               opsMonitoringCache,
			RelayPlanningCache:               relayPlanningCache,
			OwnerAccounts:                    ownerAccountService,
			OwnerAccountImpersonationEnabled: cfg.Relay.OwnerAccountImpersonationEnabled,
			RepresentativeFirstJoinEnabled:   cfg.Relay.RepresentativeFirstJoinEnabled,
			AccountQuota:                     accountQuotaService,
			Release:                          versionInfo.Version,
			RequestTimeout:                   time.Duration(cfg.Server.RequestTimeoutSeconds) * time.Second,
		},
	)
	if err != nil {
		logger.Fatal("initialize HTTP router", zap.Error(err))
	}

	// Start server
	addr := fmt.Sprintf(":%d", cfg.Server.Port)
	srv := newHTTPServer(addr, r, cfg.Server)
	metricsSrv := newMetricsServer(cfg.Metrics.ListenAddress, metrics.Handler(), cfg.Server)
	tiboClient, err := newTiboIdentityClient(cfg)
	if err != nil {
		logger.Fatal("configure Tibo identity database pool", zap.Error(err))
	}
	if tiboClient != nil {
		defer tiboClient.Close()
	}
	privateSrv, err := newTiboIdentityServer(cfg, tiboClient, authStateStore, ownerAccountService)
	if err != nil {
		logger.Fatal("configure Tibo identity private listener", zap.Error(err))
	}

	quit := make(chan os.Signal, 1)
	signal.Notify(quit, syscall.SIGINT, syscall.SIGTERM)
	defer signal.Stop(quit)
	privateShutdown := make(chan error, 1)
	if privateSrv != nil {
		listener, err := net.Listen("tcp", privateSrv.Addr)
		if err != nil {
			logger.Fatal("bind Tibo identity private listener", zap.Error(err))
		}
		go func() {
			logger.Info("starting Tibo identity private TLS server")
			if err := privateSrv.ServeTLS(listener, "", ""); err != nil && err != http.ErrServerClosed {
				logger.Fatal("Tibo identity private TLS server error", zap.Error(err))
			}
		}()
	}
	go func() {
		logger.Info("starting server", zap.String("addr", addr))
		if err := srv.ListenAndServe(); err != nil && err != http.ErrServerClosed {
			logger.Fatal("server error", zap.Error(err))
		}
	}()
	go func() {
		logger.Info("starting metrics server", zap.String("addr", cfg.Metrics.ListenAddress))
		if err := metricsSrv.ListenAndServe(); err != nil && err != http.ErrServerClosed {
			logger.Fatal("metrics server error", zap.Error(err))
		}
	}()
	// Graceful shutdown
	<-quit
	logger.Info("shutting down server...")
	stopAttributionReconciler()
	stopDirectoryScheduler()
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	if privateSrv != nil {
		go func() { privateShutdown <- privateSrv.Shutdown(ctx) }()
	}
	if err := srv.Shutdown(ctx); err != nil {
		logger.Fatal("server shutdown", zap.Error(err))
	}
	if err := metricsSrv.Shutdown(ctx); err != nil {
		logger.Fatal("metrics server shutdown", zap.Error(err))
	}
	if privateSrv != nil {
		if err := <-privateShutdown; err != nil {
			logger.Fatal("Tibo identity private TLS server shutdown", zap.Error(err))
		}
	}
	logger.Info("server stopped")
}
