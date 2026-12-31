package handler

import (
	"context"
	"database/sql"
	"fmt"
	"net/http"
	"strings"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/internal/attributionclaim"
	"github.com/ai-efficiency/backend/internal/attributionledger"
	"github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/config"
	"github.com/ai-efficiency/backend/internal/connectoraccess"
	"github.com/ai-efficiency/backend/internal/kirocredits"
	"github.com/ai-efficiency/backend/internal/middleware"
	"github.com/ai-efficiency/backend/internal/oauth"
	"github.com/ai-efficiency/backend/internal/opsmonitoring"
	"github.com/ai-efficiency/backend/internal/owneraccount"
	"github.com/ai-efficiency/backend/internal/personalusage"
	"github.com/ai-efficiency/backend/internal/quotareset"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/relayplanning"
	"github.com/ai-efficiency/backend/internal/repo"
	"github.com/ai-efficiency/backend/internal/representativescope"
	"github.com/ai-efficiency/backend/internal/teamaccount"
	"github.com/ai-efficiency/backend/internal/teamusage"
	"github.com/ai-efficiency/backend/internal/telemetry"
	"github.com/ai-efficiency/backend/internal/toolusage"
	"github.com/ai-efficiency/backend/internal/usersetup"
	"github.com/ai-efficiency/backend/internal/web"
	"github.com/ai-efficiency/backend/internal/webhook"
	"github.com/ai-efficiency/backend/internal/workitems"
	"github.com/gin-gonic/gin"
	"go.uber.org/zap"
)

var prAttributionService prAttributionSettler
var prUsageService prUsageRefresher
var ginDefaultNotFoundBody = []byte("404 page not found")

// RouterOptions supplies the runtime dependencies required by the production router.
type RouterOptions struct {
	AutoWonderTasks               *AutoWonderTaskHandler
	AgoraConnector                config.AgoraConnectorConfig
	DirectoryService              DirectoryAdminService
	PersonalUsageCache            *personalusage.Cache
	KiroCredits                   *kirocredits.Service
	WorkItemsCache                *workitems.CountsCache
	WorkItemsRevisionStore        *workitems.RevisionStore
	RepresentativeScopeCache      *representativescope.Cache
	RepresentativeAccountWriters  *relay.ScopedAccountWriters
	TeamUsageSnapshotCache        *teamusage.SnapshotCache
	TeamUsageOriginCache          *teamusage.OriginCache
	TeamUsagePrewarmReader        *teamusage.PrewarmReader
	TeamUsageCursorSecret         string
	WebhookHTTPClient             *http.Client
	RequestLogger                 *zap.Logger
	RequestObserver               telemetry.RequestObserver
	WebVitalsHandler              *WebVitalsHandler
	AttributionProtocol           attributionledger.ProtocolContract
	AttributionCutoverAt          time.Time
	AttributionSetupAvailable     bool
	AttributionReadinessAvailable bool
	// Guide links are maintained outside the binary (Helm values → env vars) so
	// documentation can be edited without a release.
	GuidesConfig       config.GuidesConfig
	OpsMonitoringCache *opsmonitoring.Cache
	// RelayPlanningCache caches reconstructible Relay provider facts for the
	// planning tree workbench. It is optional in tests that exercise other
	// routes; production always supplies it.
	RelayPlanningCache *relayplanning.Cache
	// OwnerAccounts is the owner-account console service. It is required in
	// production and may be nil in tests that do not exercise those routes.
	OwnerAccounts *owneraccount.Service
	// OwnerAccountImpersonationEnabled exposes the staging-only "sign in as an
	// owner" endpoint. It is off unless the deployment opts in.
	OwnerAccountImpersonationEnabled bool
	// AccountQuota is the admin OpenAI quota sweep service. It is required in
	// production and may be nil in tests that do not exercise those routes.
	AccountQuota accountQuotaService
	// TeamAccounts is the department team account service. It may be nil in
	// tests that do not exercise those routes.
	TeamAccounts   *teamaccount.Service
	Release        string
	RequestTimeout time.Duration
}

func validateRouterDependencies(providerHandler *ProviderHandler, options RouterOptions) error {
	missing := make([]string, 0, 16)
	if providerHandler == nil || providerHandler.runtime == nil {
		missing = append(missing, "provider runtime")
	}
	if strings.TrimSpace(options.TeamUsageCursorSecret) == "" {
		missing = append(missing, "cursor secret")
	}
	if options.DirectoryService == nil {
		missing = append(missing, "directory service")
	}
	if options.PersonalUsageCache == nil {
		missing = append(missing, "personal usage cache")
	}
	if options.WorkItemsCache == nil {
		missing = append(missing, "work items cache")
	}
	if options.WorkItemsRevisionStore == nil {
		missing = append(missing, "work items revision store")
	}
	if options.RepresentativeScopeCache == nil {
		missing = append(missing, "representative scope cache")
	}
	if options.TeamUsageSnapshotCache == nil {
		missing = append(missing, "team usage snapshot cache")
	}
	if options.TeamUsageOriginCache == nil {
		missing = append(missing, "team usage origin cache")
	}
	if options.TeamUsagePrewarmReader == nil {
		missing = append(missing, "team usage prewarm reader")
	}
	if options.WebhookHTTPClient == nil {
		missing = append(missing, "webhook HTTP client")
	}
	if options.RequestLogger == nil {
		missing = append(missing, "request logger")
	}
	if options.RequestObserver == nil {
		missing = append(missing, "request observer")
	}
	if options.WebVitalsHandler == nil {
		missing = append(missing, "Web Vitals handler")
	}
	if options.OwnerAccounts == nil {
		missing = append(missing, "owner account service")
	}
	if strings.TrimSpace(options.Release) == "" {
		missing = append(missing, "release")
	}
	if options.RequestTimeout <= 0 {
		missing = append(missing, "request timeout")
	}
	if len(missing) > 0 {
		return fmt.Errorf("missing production router dependencies: %s", strings.Join(missing, ", "))
	}
	return nil
}

func SetPRAttributionService(service prAttributionSettler) {
	prAttributionService = service
}

func SetPRUsageService(service prUsageRefresher) {
	prUsageService = service
}

// Inference requests originate from the signed AutoWonder server integration,
// whose streaming deadline differs from that of first-party browser requests.
// The employee review routes keep the shared request timeout.
func requestTimeoutMiddleware(timeout time.Duration, autoWonderEnabled bool) gin.HandlerFunc {
	regular := middleware.RequestTimeout(timeout)
	taskInference := middleware.RequestTimeout(85 * time.Second)
	return func(c *gin.Context) {
		if autoWonderEnabled && c.Request.Method == http.MethodPost && c.FullPath() == "/api/v1/autowonder/inference" {
			taskInference(c)
			return
		}
		regular(c)
	}
}

// SetupRouter validates production dependencies and configures all route groups.
func SetupRouter(
	entClient *ent.Client,
	sqlDB *sql.DB,
	authService *auth.Service,
	repoService *repo.Service,
	webhookHandler *webhook.Handler,
	syncService prSyncer,
	settingsHandler *SettingsHandler,
	encryptionKey string,
	publicURL string,
	corsMiddleware gin.HandlerFunc,
	oauthHandler *oauth.Handler,
	providerHandler *ProviderHandler,
	adminSettingsHandler *AdminSettingsHandler,
	checkpointHandler *CheckpointHandler,
	healthHandler *HealthHandler,
	options RouterOptions,
) (*gin.Engine, error) {
	protocol, err := attributionledger.NormalizeProtocolContract(options.AttributionProtocol)
	if err != nil {
		return nil, fmt.Errorf("initialize attribution protocol: %w", err)
	}
	options.AttributionProtocol = protocol
	if protocol.LedgerEpoch == attributionledger.LedgerEpochFormalV2 {
		if options.AttributionCutoverAt.IsZero() || options.AttributionCutoverAt.Location() != time.UTC {
			return nil, fmt.Errorf("attribution cutover requires one explicit UTC instant for formal_v2")
		}
	} else if !options.AttributionCutoverAt.IsZero() {
		return nil, fmt.Errorf("attribution cutover must be empty outside formal_v2")
	}
	if options.AttributionReadinessAvailable && !options.AttributionSetupAvailable {
		return nil, fmt.Errorf("reporting readiness capability requires setup capability")
	}
	if options.AttributionReadinessAvailable && protocol.LedgerEpoch != attributionledger.LedgerEpochFormalV2 {
		return nil, fmt.Errorf("reporting readiness capability requires the formal v2 ledger epoch")
	}
	if err := validateRouterDependencies(providerHandler, options); err != nil {
		return nil, err
	}
	return setupRouter(
		entClient,
		sqlDB,
		authService,
		repoService,
		webhookHandler,
		syncService,
		settingsHandler,
		encryptionKey,
		publicURL,
		corsMiddleware,
		oauthHandler,
		providerHandler,
		adminSettingsHandler,
		checkpointHandler,
		healthHandler,
		options,
		protocol,
	)
}

func setupRouter(
	entClient *ent.Client,
	sqlDB *sql.DB,
	authService *auth.Service,
	repoService *repo.Service,
	webhookHandler *webhook.Handler,
	syncService prSyncer,
	settingsHandler *SettingsHandler,
	encryptionKey string,
	publicURL string,
	corsMiddleware gin.HandlerFunc,
	oauthHandler *oauth.Handler,
	providerHandler *ProviderHandler,
	adminSettingsHandler *AdminSettingsHandler,
	checkpointHandler *CheckpointHandler,
	healthHandler *HealthHandler,
	options RouterOptions,
	protocol attributionledger.ProtocolContract,
) (*gin.Engine, error) {
	r := gin.New()
	// Keep canonical redirects inside the correlation and telemetry chain.
	r.RedirectTrailingSlash = false
	r.RemoveExtraSlash = true
	r.Use(middleware.RequestTelemetry(options.RequestLogger, options.Release, options.RequestObserver))
	r.Use(middleware.Recovery(options.RequestLogger, options.Release))
	if options.RequestTimeout > 0 {
		r.Use(requestTimeoutMiddleware(options.RequestTimeout, options.AutoWonderTasks != nil))
	}
	r.Use(corsMiddleware)
	r.Use(web.RedirectCanonicalBrowserPath())
	if web.HasEmbeddedFrontend() {
		r.Use(web.ServeEmbeddedFrontend())
	}
	// Finalize Gin's default body before request telemetry unwinds.
	r.NoRoute(func(c *gin.Context) {
		c.Data(http.StatusNotFound, gin.MIMEPlain, ginDefaultNotFoundBody)
	})

	// OAuth endpoints — at root /oauth/* (not under /api/v1)
	if oauthHandler != nil {
		r.GET("/oauth/authorize", oauthHandler.Authorize)
		r.HEAD("/oauth/authorize", oauthHandler.Authorize)
		r.GET("/oauth/device", oauthHandler.DevicePage)
		r.HEAD("/oauth/device", oauthHandler.DevicePage)
		r.POST("/oauth/device/code", oauthHandler.DeviceCode)
		r.POST("/oauth/token", oauthHandler.Token)

		oauthAuth := r.Group("/oauth")
		oauthAuth.Use(auth.RequireAuth(authService))
		oauthAuth.POST("/authorize/approve", oauthHandler.Approve)
		oauthAuth.POST("/device/verify", oauthHandler.VerifyDevice)
	}

	// Handlers
	authHandler := NewAuthHandler(authService, entClient, adminSettingsHandler, ReportingCapabilities{
		SetupAvailable: options.AttributionSetupAvailable, ReadinessAvailable: options.AttributionReadinessAvailable,
	}, NewGuides(
		GuideLinkOption{Label: options.GuidesConfig.CCSwitch.Label, URL: options.GuidesConfig.CCSwitch.URL},
		GuideLinkOption{Label: options.GuidesConfig.DSH.Label, URL: options.GuidesConfig.DSH.URL},
		GuideLinkOption{Label: options.GuidesConfig.Qoder.Label, URL: options.GuidesConfig.Qoder.URL},
		GuideLinkOption{Label: options.GuidesConfig.CCSwitchDownload.Label, URL: options.GuidesConfig.CCSwitchDownload.URL},
	), options.RequestLogger)
	r.GET("/auth/oidc/start", authHandler.OIDCStart)
	r.GET("/auth/oidc/callback", authHandler.OIDCCallback)
	r.GET("/auth/oidc/complete", authHandler.OIDCComplete)
	r.POST("/auth/oidc/backchannel-logout", authHandler.OIDCBackchannelLogout)
	credentialHandler := NewCredentialHandler(entClient, encryptionKey)
	scmProviderHandler := NewSCMProviderHandler(entClient, encryptionKey, repoService)
	repoHandler := NewRepoHandler(repoService)
	prHandler := NewPRHandler(entClient, repoService, syncService, prAttributionService, prUsageService)
	efficiencyHandler := NewEfficiencyHandler(entClient)
	toolUsageHandler := NewToolUsageHandler(toolusage.NewService(entClient))
	eventsHandler := NewEventsHandler(toolusage.NewQueryService(entClient))
	installationService := attributionledger.NewInstallationService(entClient, protocol)
	teamUsageService, err := newTeamUsageService(entClient, sqlDB, providerHandler, options.RepresentativeScopeCache, options.TeamUsageSnapshotCache, options.TeamUsageOriginCache, options.TeamUsagePrewarmReader, options.TeamUsageCursorSecret)
	if err != nil {
		return nil, fmt.Errorf("initialize team usage service: %w", err)
	}
	kiroCreditsService := options.KiroCredits
	if kiroCreditsService == nil {
		kiroCreditsService = kirocredits.NewService(entClient, encryptionKey, kirocredits.Options{Logger: options.RequestLogger})
	}

	var personalUsageService *personalusage.Service
	if providerHandler != nil {
		personalUsageService = personalusage.NewService(entClient, providerHandler, encryptionKey, options.PersonalUsageCache)
	}
	attributionHandler := NewAttributionHandler(installationService, attributionclaim.NewService(entClient, protocol))
	userSetupService := usersetup.NewService(entClient, providerHandler, encryptionKey)
	userSetupHandler := NewUserSetupHandler(userSetupService)
	adminUsersHandler := NewAdminUsersHandler(entClient, encryptionKey)
	var relayPlanningHandler *RelayPlanningHandler
	var opsMonitoringHandler *OpsMonitoringHandler
	var accountQuotaHandler *AccountQuotaHandler
	var offboardingCounter interface {
		CountOffboardingCandidates(context.Context, int) (int, error)
	}
	if options.DirectoryService != nil {
		offboardingCounter = options.DirectoryService
	}
	workItemsService := workitems.NewService(entClient, offboardingCounter)
	if providerHandler != nil {
		workItemsService = workitems.NewService(entClient, offboardingCounter, userSetupService)
	}
	workItemsService.WithCountsCache(options.WorkItemsCache)
	workItemsHandler := NewWorkItemsHandler(workItemsService)
	var ownerAccountsHandler *OwnerAccountsHandler
	if options.OwnerAccounts != nil {
		ownerAccountsHandler = NewOwnerAccountsHandler(options.OwnerAccounts)
	}
	if options.AccountQuota != nil {
		accountQuotaHandler = NewAccountQuotaHandler(options.AccountQuota)
	}
	var quotaResetHandler *QuotaResetHandler
	if providerHandler != nil {
		adminUsersHandler = NewAdminUsersHandler(entClient, encryptionKey, providerHandler)
		adminUsersHandler.logger = providerHandler.logger
		relayPlanningService := relayplanning.NewService(entClient, providerHandler, options.TeamUsagePrewarmReader).
			WithRepresentativeAccountWriters(options.RepresentativeAccountWriters)
		if options.RelayPlanningCache != nil {
			relayPlanningService = relayPlanningService.WithCache(options.RelayPlanningCache)
		}
		relayPlanningHandler = NewRelayPlanningHandler(relayPlanningService)
		opsMonitoringHandler = NewOpsMonitoringHandler(opsmonitoring.NewService(providerHandler, options.OpsMonitoringCache))
		quotaResetService := quotareset.NewService(
			entClient,
			providerHandler,
			quotareset.NewApproverResolver(entClient),
			quotareset.NewWebhookNotifier(entClient, encryptionKey, publicURL, options.WebhookHTTPClient),
			options.WorkItemsRevisionStore,
		)
		if options.OwnerAccounts != nil {
			quotaResetService.WithOwnerGuides(options.OwnerAccounts)
		}
		quotaResetHandler = NewQuotaResetHandler(quotaResetService)
	}

	api := r.Group("/api/v1")

	// Health check — no auth
	api.GET("/health", func(c *gin.Context) {
		c.JSON(200, gin.H{"status": "ok", "service": "ai-efficiency"})
	})
	if healthHandler != nil {
		api.GET("/health/live", healthHandler.Live)
		api.GET("/health/ready", healthHandler.Ready)
	}

	// Auth routes — no auth middleware
	authGroup := api.Group("/auth")
	{
		authGroup.GET("/options", authHandler.Options)
		authGroup.POST("/login", authHandler.Login)
		authGroup.POST("/refresh", authHandler.Refresh)
		authGroup.GET("/me", auth.RequireAuth(authService), authHandler.Me)

		// Dev login — only available in debug mode
		if gin.Mode() == gin.DebugMode {
			authGroup.POST("/dev-login", func(c *gin.Context) {
				authHandler.DevLogin(c, entClient)
			})
		}
	}

	// Webhook routes — no auth middleware (signature-verified internally)
	webhookGroup := api.Group("/webhooks")
	{
		webhookGroup.POST("/github", webhookHandler.HandleGitHub)
		webhookGroup.POST("/bitbucket", webhookHandler.HandleBitbucket)
	}

	// Protected routes
	protected := api.Group("")
	protected.Use(auth.RequireAuth(authService))
	if options.AgoraConnector.Enabled {
		if personalUsageService == nil || options.AgoraConnector.DirectorySourceID <= 0 {
			return nil, fmt.Errorf("Agora Connector requires personal usage and a directory source")
		}
		zone, err := time.LoadLocation(agoraUsageTimezone)
		if err != nil {
			return nil, fmt.Errorf("load Agora Connector timezone: %w", err)
		}
		connector := &agoraConnectorHandler{
			client: entClient,
			grants: connectoraccess.New(entClient, options.AgoraConnector.DirectorySourceID, options.AgoraConnector.PilotUserIDs),
			usage:  personalUsageService, now: time.Now, zone: zone,
		}
		connector.register(api, protected)
		authHandler.agoraConnectorEnabled = true
	}

	if taskHandler := options.AutoWonderTasks; taskHandler != nil {
		protected.POST("/autowonder/task-grants", taskHandler.Approve)
		protected.POST("/autowonder/task-grants/preview", taskHandler.Preview)
		protected.POST("/autowonder/task-grants/approve-preview", taskHandler.ApprovePreview)
		protected.POST("/autowonder/task-reviews/resolve", taskHandler.ResolveBrowserReview)
		protected.POST("/autowonder/task-reviews/preview", taskHandler.PreviewBrowserReview)
		protected.POST("/autowonder/task-reviews/approve", taskHandler.ApproveBrowserReview)
		api.POST("/autowonder/task-reviews/start", taskHandler.StartBrowserReview)
		api.POST("/autowonder/task-reviews/result", taskHandler.BrowserReviewResult)
		protected.DELETE("/autowonder/task-grants/:id", taskHandler.Revoke)
		api.POST("/autowonder/inference", taskHandler.Execute)
	}

	if healthHandler != nil {
		systemGroup := protected.Group("/system")
		systemGroup.Use(auth.RequireAdmin())
		{
			systemGroup.GET("/version", healthHandler.Version)
			systemGroup.POST("/version/check", healthHandler.CheckVersion)
		}
	}

	// SCM Providers — admin only
	scmGroup := protected.Group("/scm-providers")
	scmGroup.Use(auth.RequireAdmin())
	{
		scmGroup.GET("", scmProviderHandler.List)
		scmGroup.POST("", scmProviderHandler.Create)
		scmGroup.PUT("/:id", scmProviderHandler.Update)
		scmGroup.DELETE("/:id", scmProviderHandler.Delete)
	}

	// CLI repository discovery keeps normal authenticated access.
	repoGroup := protected.Group("/repos")
	{
		repoGroup.POST("/ensure-remote", repoHandler.EnsureRemote)
		repoGroup.POST("/resolve-remote", repoHandler.ResolveRemote)
		repoGroup.POST("/hook-eligible", repoHandler.HookEligible)
	}
	// Browser repository integration management is administrator-only.
	adminRepoGroup := protected.Group("/repos")
	adminRepoGroup.Use(auth.RequireAdmin())
	{
		adminRepoGroup.GET("", repoHandler.List)
		adminRepoGroup.POST("", repoHandler.Create)
		adminRepoGroup.GET("/inventory", repoHandler.Inventory)
		adminRepoGroup.POST("/direct", repoHandler.CreateDirect)
		adminRepoGroup.POST("/auto-bind-unbound", repoHandler.AutoBindUnbound)
		adminRepoGroup.POST("/repair-webhooks", repoHandler.RepairFailedWebhooks)
		adminRepoGroup.POST("/:id/repair-webhook", repoHandler.RepairWebhook)
		adminRepoGroup.GET("/:id", repoHandler.Get)
		adminRepoGroup.PUT("/:id", repoHandler.Update)
		adminRepoGroup.DELETE("/:id", repoHandler.Delete)
		adminRepoGroup.GET("/:id/prs", prHandler.ListByRepo)
		adminRepoGroup.POST("/:id/sync-prs", prHandler.SyncPRs)
		adminRepoGroup.GET("/:id/pr-sync-job/latest", prHandler.GetLatestSyncJobForRepo)
	}

	// PRs
	prGroup := protected.Group("/prs")
	{
		prGroup.GET("/:id", prHandler.Get)
		prGroup.POST("/:id/refresh-usage", prHandler.RefreshUsage)
		prGroup.POST("/:id/settle", prHandler.Settle)
	}

	prSyncJobGroup := protected.Group("/pr-sync-jobs")
	{
		prSyncJobGroup.GET("/:id", prHandler.GetSyncJob)
	}

	// Efficiency
	effGroup := protected.Group("/efficiency")
	{
		effGroup.GET("/dashboard", efficiencyHandler.Dashboard)
	}

	toolUsageGroup := protected.Group("/tool-usage-events")
	toolUsageGroup.POST("", toolUsageHandler.Create)
	toolUsageGroup.POST("/batch", toolUsageHandler.CreateBatch)

	eventsGroup := protected.Group("/events")
	{
		eventsGroup.GET("/summary", eventsHandler.Summary)
		eventsGroup.GET("/users", eventsHandler.Users)
		eventsGroup.GET("", eventsHandler.List)
		eventsGroup.GET("/:id", eventsHandler.Get)
	}

	attributionReadGroup := protected.Group("/attribution")
	{
		if options.AttributionReadinessAvailable {
			attributionReadGroup.GET("/status", attributionHandler.Status)
		}
		attributionReadGroup.POST("/installations", attributionHandler.EnsureInstallation)
		attributionReadGroup.PUT("/installations/:installation_id", attributionHandler.SetInstallationEnabled)
		attributionReadGroup.POST("/installations/:installation_id/credentials/rotate", attributionHandler.RotateInstallationCredentials)
	}

	attributionReporterGroup := api.Group("/attribution")
	attributionReporterGroup.Use(requireInstallationToken(installationService))
	{
		attributionReporterGroup.POST("/v2/claim-groups/batch", attributionHandler.CreateV2Claims)
		attributionReporterGroup.POST("/repos/resolve-remote", repoHandler.ResolveRemote)
		attributionReporterGroup.POST("/repos/ensure-remote", repoHandler.EnsureReportingRemote)
		if checkpointHandler != nil {
			attributionReporterGroup.POST("/checkpoints/commit", checkpointHandler.CompactCommit)
			attributionReporterGroup.POST("/checkpoints/rewrite", checkpointHandler.CompactRewrite)
		}
	}

	RegisterWorkItemsRoutes(protected, workItemsHandler)
	RegisterWebVitalsRoutes(protected, options.WebVitalsHandler)

	teamUsageHandler := NewTeamUsageHandlerWithCredits(
		teamUsageService,
		representativescope.NewWithCache(entClient, options.RepresentativeScopeCache),
		kiroCreditsService,
	)

	userGroup := protected.Group("/user")
	{
		if relayPlanningHandler != nil {
			registerRepresentativeAccountRoutes(userGroup.Group("/relay-accounts"), relayPlanningHandler.service, providerHandler.logger)
		}
		if options.TeamAccounts != nil {
			teamAccountHandler := NewTeamAccountHandler(options.TeamAccounts)
			teamAccountGroup := userGroup.Group("/team-accounts")
			teamAccountGroup.GET("", teamAccountHandler.List)
			teamAccountGroup.POST("", teamAccountHandler.Create)
			teamAccountGroup.GET("/:id", teamAccountHandler.Get)
			teamAccountGroup.GET("/:id/usage", teamAccountHandler.Usage)
			teamAccountGroup.GET("/:id/events", teamAccountHandler.Events)
			teamAccountGroup.GET("/:id/user-options", teamAccountHandler.UserOptions)
			teamAccountGroup.POST("/:id/credentials", teamAccountHandler.RevealCredentials)
			teamAccountGroup.POST("/:id/sync-relay-name", teamAccountHandler.SyncRelayName)
			teamAccountGroup.POST("/:id/keys", teamAccountHandler.CreateKey)
			teamAccountGroup.POST("/:id/keys/:key_id/revoke", teamAccountHandler.RevokeKey)
			teamAccountGroup.POST("/:id/managers", teamAccountHandler.AddManager)
			teamAccountGroup.DELETE("/:id/managers/:user_id", teamAccountHandler.RemoveManager)
			teamAccountGroup.POST("/:id/transfer", teamAccountHandler.Transfer)
		}
		userGroup.GET("/providers", userSetupHandler.ListProviders)
		if quotaResetHandler != nil {
			userGroup.GET("/quota-reset/options", quotaResetHandler.Options)
			userGroup.POST("/quota-reset/requests", quotaResetHandler.CreateRequest)
			userGroup.GET("/quota-reset/requests", quotaResetHandler.ListMine)
			userGroup.POST("/quota-reset/requests/:id/cancel", quotaResetHandler.Cancel)
			userGroup.GET("/quota-reset/approvals", quotaResetHandler.ListApprovals)
			userGroup.POST("/quota-reset/approvals/:id/approve", quotaResetHandler.Approve)
			userGroup.POST("/quota-reset/approvals/:id/reject", quotaResetHandler.Reject)
			userGroup.POST("/quota-reset/approvals/:id/retry-reset", quotaResetHandler.RetryReset)
		}
		if ownerAccountsHandler != nil {
			userGroup.GET("/owner-accounts/scope", ownerAccountsHandler.Scope)
			userGroup.GET("/owner-accounts", ownerAccountsHandler.List)
			userGroup.POST("/owner-accounts/usage", ownerAccountsHandler.Usage)
			userGroup.POST("/owner-accounts/health", ownerAccountsHandler.Health)
			userGroup.POST("/owner-accounts/:id/usage/refresh", ownerAccountsHandler.RefreshUsage)
			userGroup.POST("/owner-accounts/:id/quota/refresh", ownerAccountsHandler.RefreshQuota)
			userGroup.POST("/owner-accounts/:id/referral/refresh", ownerAccountsHandler.RefreshReferral)
			userGroup.POST("/owner-accounts/:id/reset-credit", ownerAccountsHandler.ResetCredit)
			userGroup.POST("/owner-accounts/:id/invitations", ownerAccountsHandler.Invite)
			userGroup.GET("/owner-accounts/operations/:operation_id", ownerAccountsHandler.Operation)
			userGroup.GET("/owner-accounts/:id/operations", ownerAccountsHandler.ListOperations)
		}
		pools := &poolUsageHandler{service: teamusage.NewPoolOverview(teamUsageService), logger: options.RequestLogger}
		userGroup.GET("/pool-usage/pools", pools.options)
		userGroup.GET("/pool-usage/ranking", pools.ranking)
		userGroup.GET("/pool-usage/trend", pools.trend)
		userGroup.GET("/team-usage/scope", teamUsageHandler.Scope)
		userGroup.GET("/team-usage/subjects", teamUsageHandler.Subjects)
		userGroup.GET("/team-usage/subjects/:user_id/usage/dashboard", teamUsageHandler.SubjectDashboard)
		userGroup.PUT("/team-usage/subjects/:user_id/groups/:group_id/rate-multiplier", teamUsageHandler.UpdateMultiplier)
		userGroup.GET("/team-usage/summary", teamUsageHandler.Summary)
		userGroup.GET("/team-usage/trend", teamUsageHandler.Trend)
		userGroup.GET("/team-usage/members", teamUsageHandler.Members)
		userGroup.GET("/team-usage/organization", teamUsageHandler.Organization)
		userGroup.GET("/team-usage/audit", teamUsageHandler.Audit)
		userGroup.GET("/team-usage/credits", teamUsageHandler.Credits)
		userGroup.GET("/team-usage/subjects/:user_id/usage/credits", teamUsageHandler.SubjectCredits)
		if providerHandler != nil {
			userGroup.GET("/providers/:id/groups/:group_id/models", providerHandler.Models)
			userGroup.POST("/providers/:id/test", providerHandler.Test)

			// User usage dashboard
			userUsageHandler := NewUserUsageHandler(personalUsageService)
			userGroup.GET("/usage/dashboard", userUsageHandler.Dashboard)
			userGroup.GET("/usage/stats", userUsageHandler.Stats)
			userGroup.GET("/usage/recent-stats", userUsageHandler.RecentStats)
			userGroup.GET("/usage/group-quotas", userUsageHandler.GroupQuotas)
			userGroup.GET("/usage/group-pool-usage", userUsageHandler.GroupPoolUsage)
			kiroUsageHandler := NewKiroUsageHandler(kiroCreditsService)
			userGroup.GET("/usage/kiro", kiroUsageHandler.Get)
		}
		userGroup.POST("/providers/:id/groups/:group_id/credential", userSetupHandler.CreateGroupCredential)
		userGroup.POST("/providers/:id/groups/:group_id/credential/regenerate", userSetupHandler.RegenerateGroupCredential)
	}

	if checkpointHandler != nil {
		checkpointGroup := protected.Group("/checkpoints")
		{
			checkpointGroup.POST("/commit", checkpointHandler.Commit)
			checkpointGroup.POST("/rewrite", checkpointHandler.Rewrite)
		}
	}

	// Providers (ae-cli API key delivery)
	if providerHandler != nil {
		protected.GET("/providers", providerHandler.ListForUser)

		adminProviderGroup := protected.Group("/admin/providers")
		adminProviderGroup.Use(auth.RequireAdmin())
		{
			adminProviderGroup.GET("", providerHandler.List)
			adminProviderGroup.POST("", providerHandler.Create)
			adminProviderGroup.PUT("/:id", providerHandler.Update)
			adminProviderGroup.DELETE("/:id", providerHandler.Delete)
		}
	}

	adminUsersGroup := protected.Group("/admin/users")
	adminUsersGroup.Use(auth.RequireAdmin())
	{
		adminUsersGroup.GET("", adminUsersHandler.List)
		adminUsersGroup.GET("/department-options", adminUsersHandler.ListDepartmentOptions)
		adminUsersGroup.GET("/department-children", adminUsersHandler.ListDepartmentChildren)
		adminUsersGroup.GET("/departments", adminUsersHandler.ListDepartments)
		adminUsersGroup.GET("/subscription-options", adminUsersHandler.ListSubscriptionOptions)
		adminUsersGroup.POST("/subscription-jobs/preview", adminUsersHandler.PreviewSubscriptionJob)
		adminUsersGroup.POST("/subscription-jobs", adminUsersHandler.StartSubscriptionJob)
		adminUsersGroup.GET("/subscription-jobs/latest", adminUsersHandler.GetLatestSubscriptionJob)
		adminUsersGroup.GET("/subscription-jobs/:id", adminUsersHandler.GetSubscriptionJob)
		adminUsersGroup.POST("/subscriptions/batch", adminUsersHandler.ManageSubscriptions)
		adminUsersGroup.POST("/:id/disable-access", adminUsersHandler.DisableAccess)
		adminUsersGroup.POST("/:id/relay-password/reveal", adminUsersHandler.RevealRelayPassword)
		adminUsersGroup.POST("/:id/subscriptions", adminUsersHandler.AssignSubscription)
	}
	if options.TeamAccounts != nil {
		teamAccountAdminHandler := NewTeamAccountHandler(options.TeamAccounts)
		adminTeamAccountsGroup := protected.Group("/admin/team-accounts")
		adminTeamAccountsGroup.Use(auth.RequireAdmin())
		{
			adminTeamAccountsGroup.GET("", teamAccountAdminHandler.AdminList)
			adminTeamAccountsGroup.GET("/group-options", teamAccountAdminHandler.AdminGroupOptions)
			adminTeamAccountsGroup.POST("", teamAccountAdminHandler.AdminCreate)
			adminTeamAccountsGroup.GET("/:id", teamAccountAdminHandler.Get)
			adminTeamAccountsGroup.PUT("/:id/groups", teamAccountAdminHandler.AdminUpdateGroups)
			adminTeamAccountsGroup.GET("/:id/usage", teamAccountAdminHandler.Usage)
			adminTeamAccountsGroup.GET("/:id/events", teamAccountAdminHandler.Events)
			adminTeamAccountsGroup.GET("/:id/user-options", teamAccountAdminHandler.UserOptions)
			adminTeamAccountsGroup.POST("/:id/credentials", teamAccountAdminHandler.RevealCredentials)
			adminTeamAccountsGroup.POST("/:id/sync-relay-name", teamAccountAdminHandler.SyncRelayName)
			adminTeamAccountsGroup.POST("/:id/keys", teamAccountAdminHandler.CreateKey)
			adminTeamAccountsGroup.POST("/:id/keys/:key_id/revoke", teamAccountAdminHandler.RevokeKey)
			adminTeamAccountsGroup.POST("/:id/managers", teamAccountAdminHandler.AddManager)
			adminTeamAccountsGroup.DELETE("/:id/managers/:user_id", teamAccountAdminHandler.RemoveManager)
			adminTeamAccountsGroup.POST("/:id/transfer", teamAccountAdminHandler.Transfer)
			adminTeamAccountsGroup.POST("/:id/status", teamAccountAdminHandler.AdminSetStatus)
		}
	}

	if relayPlanningHandler != nil {
		relayPlanningGroup := protected.Group("/admin/relay-planning")
		relayPlanningGroup.Use(auth.RequireAdmin())
		{
			relayPlanningGroup.GET("/users", relayPlanningHandler.SearchUsers)
			relayPlanningGroup.GET("/accounts", relayPlanningHandler.SearchAccounts)
			relayPlanningGroup.GET("/account-configurations", relayPlanningHandler.ListAccountConfigurations)
			relayPlanningGroup.POST("/account-configurations/apply", relayPlanningHandler.ApplyAccountConfiguration)
			relayPlanningGroup.POST("/preview", relayPlanningHandler.Preview)
			relayPlanningGroup.POST("/execute", relayPlanningHandler.Execute)
			relayPlanningGroup.GET("/mappings", relayPlanningHandler.ListMappings)
			relayPlanningGroup.GET("/week-usage", relayPlanningHandler.WeekUsage)
			relayPlanningGroup.GET("/legacy-migration/audit", relayPlanningHandler.AuditLegacyMigration)
			relayPlanningGroup.POST("/legacy-migration/apply", relayPlanningHandler.ApplyLegacyMigration)
			relayPlanningGroup.GET("/operations/:operation_id", relayPlanningHandler.GetOperation)
			relayPlanningGroup.POST("/operations/:operation_id/recovery/preview", relayPlanningHandler.PreviewRecovery)
			relayPlanningGroup.POST("/operations/:operation_id/recovery/confirm", relayPlanningHandler.ConfirmRecovery)
			relayPlanningGroup.POST("/mappings/:id/repair/preview", relayPlanningHandler.PreviewMappingRepair)
			relayPlanningGroup.POST("/mappings/:id/repair/execute", relayPlanningHandler.ExecuteMappingRepair)
			relayPlanningGroup.POST("/mappings/:id/renewal/preview", relayPlanningHandler.PreviewMappingRenewal)
			relayPlanningGroup.POST("/mappings/:id/renewal/execute", relayPlanningHandler.ExecuteMappingRenewal)
			relayPlanningGroup.PUT("/mappings/:id/rebind", relayPlanningHandler.Rebind)
			relayPlanningGroup.POST("/mappings/:id/accounts/adopt", relayPlanningHandler.AdoptCurrentAccounts)
			relayPlanningGroup.PUT("/mappings/:id/accounts", relayPlanningHandler.SaveDesiredAccounts)
			relayPlanningGroup.POST("/mappings/:id/replan", relayPlanningHandler.Replan)
			relayPlanningGroup.POST("/mappings/:id/replan/execute", relayPlanningHandler.ReplanExecute)
		}
	}

	if opsMonitoringHandler != nil {
		opsMonitoringGroup := protected.Group("/admin/ops-monitoring")
		opsMonitoringGroup.Use(auth.RequireAdmin())
		{
			opsMonitoringGroup.GET("/groups", opsMonitoringHandler.ListGroups)
			opsMonitoringGroup.GET("/groups/:group_id/accounts", opsMonitoringHandler.ListGroupAccounts)
			opsMonitoringGroup.PUT("/groups/:group_id/accounts/:account_id/concurrency", opsMonitoringHandler.UpdateAccountConcurrency)
			opsMonitoringGroup.GET("/accounts/concurrency", opsMonitoringHandler.ListAccountConcurrency)
			opsMonitoringGroup.POST("/proxies/:proxy_id/test", opsMonitoringHandler.TestProxy)
		}
	}

	if accountQuotaHandler != nil {
		adminAccountQuotaGroup := protected.Group("/admin/account-quotas")
		adminAccountQuotaGroup.Use(auth.RequireAdmin())
		{
			adminAccountQuotaGroup.GET("", accountQuotaHandler.List)
			adminAccountQuotaGroup.POST("/sweeps", accountQuotaHandler.StartSweep)
			adminAccountQuotaGroup.GET("/sweeps/latest", accountQuotaHandler.LatestSweep)
			adminAccountQuotaGroup.GET("/sweeps/:id", accountQuotaHandler.GetSweep)
		}
	}

	if ownerAccountsHandler != nil {
		adminOwnerOperationsGroup := protected.Group("/admin/owner-operations")
		adminOwnerOperationsGroup.Use(auth.RequireAdmin())
		{
			adminOwnerOperationsGroup.GET("", ownerAccountsHandler.AdminListOperations)
			adminOwnerOperationsGroup.POST("/impersonate", func(c *gin.Context) {
				authHandler.ImpersonateOwner(c, options.OwnerAccountImpersonationEnabled)
			})
		}
	}

	adminTeamUsageGroup := protected.Group("/admin/team-usage")
	adminTeamUsageGroup.Use(auth.RequireAdmin())
	{
		adminTeamUsageGroup.GET("/audit", teamUsageHandler.AdminAudit)
	}

	if quotaResetHandler != nil {
		adminQuotaResetGroup := protected.Group("/admin/quota-reset")
		adminQuotaResetGroup.Use(auth.RequireAdmin())
		{
			adminQuotaResetGroup.GET("/approver-candidates", quotaResetHandler.ListApproverCandidates)
			adminQuotaResetGroup.GET("/approver-configs", quotaResetHandler.ListApproverConfigs)
			adminQuotaResetGroup.PUT("/approver-configs", quotaResetHandler.SaveApproverConfigs)
			adminQuotaResetGroup.GET("/requests", quotaResetHandler.ListAdmin)
			adminQuotaResetGroup.POST("/requests/:id/approve", quotaResetHandler.AdminApprove)
			adminQuotaResetGroup.POST("/requests/:id/reject", quotaResetHandler.AdminReject)
			adminQuotaResetGroup.POST("/requests/:id/retry-reset", quotaResetHandler.AdminRetryReset)
			adminQuotaResetGroup.GET("/notification-settings", quotaResetHandler.GetNotificationSettings)
			adminQuotaResetGroup.PUT("/notification-settings", quotaResetHandler.UpdateNotificationSettings)
			adminQuotaResetGroup.POST("/notification-settings/test", quotaResetHandler.TestNotificationSettings)
		}
	}

	adminCredentialGroup := protected.Group("/admin/credentials")
	adminCredentialGroup.Use(auth.RequireAdmin())
	{
		adminCredentialGroup.GET("", credentialHandler.List)
		adminCredentialGroup.POST("", credentialHandler.Create)
		adminCredentialGroup.GET("/:id", credentialHandler.Get)
		adminCredentialGroup.PUT("/:id", credentialHandler.Update)
		adminCredentialGroup.DELETE("/:id", credentialHandler.Delete)
	}

	// Login settings — admin only. Values live in the database and override
	// deployment configuration at runtime.
	if adminSettingsHandler != nil {
		ldapGroup := protected.Group("/admin/settings/ldap")
		ldapGroup.Use(auth.RequireAdmin())
		{
			ldapGroup.GET("", adminSettingsHandler.GetLDAP)
			ldapGroup.PUT("", adminSettingsHandler.UpdateLDAP)
			ldapGroup.POST("/test", adminSettingsHandler.TestLDAP)
		}
		oidcGroup := protected.Group("/admin/settings/oidc")
		oidcGroup.Use(auth.RequireAdmin())
		{
			oidcGroup.GET("", adminSettingsHandler.GetOIDC)
			oidcGroup.PUT("", adminSettingsHandler.UpdateOIDC)
			oidcGroup.DELETE("", adminSettingsHandler.DeleteOIDC)
			oidcGroup.POST("/test", adminSettingsHandler.TestOIDC)
		}
	}

	if options.DirectoryService != nil {
		directoryGroup := protected.Group("/admin/directory")
		directoryGroup.Use(auth.RequireAdmin())
		RegisterDirectoryRoutes(directoryGroup, NewDirectoryHandler(options.DirectoryService))
	}

	// Settings — admin only
	if settingsHandler != nil {
		settingsGroup := protected.Group("/settings")
		settingsGroup.Use(auth.RequireAdmin())
		{
			settingsGroup.GET("/llm", settingsHandler.GetLLMConfig)
			settingsGroup.PUT("/llm", settingsHandler.UpdateLLMConfig)
			settingsGroup.POST("/llm/test", settingsHandler.TestLLMConnection)
		}
	}

	return r, nil
}
