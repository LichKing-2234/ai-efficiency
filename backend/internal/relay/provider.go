package relay

import (
	"context"
	"encoding/json"
	"errors"
	"time"
)

// Sentinel errors for authentication outcomes.
var (
	ErrInvalidCredentials          = errors.New("relay: invalid credentials")
	ErrUsageLoginRateLimited       = errors.New("relay: usage login rate limited")
	ErrExtraVerificationRequired   = errors.New("relay: extra verification required")
	ErrAccountRelationshipsChanged = errors.New("relay: account relationships changed")

	// ErrUsageOriginIdentityMismatch reports that the Relay user authenticated
	// for a user-usage origin read is not the requested bound Relay user. It is
	// a binding/integrity failure, not a transient origin failure.
	ErrUsageOriginIdentityMismatch = errors.New("relay: usage origin identity mismatch")
	// ErrUsageForbidden is a permission denial, never eligible for stale usage.
	ErrUsageForbidden = errors.New("relay: usage access forbidden")

	// ErrCapabilityUnsupported reports that the upstream does not implement an
	// optional capability this adapter knows how to call. It is decided by the
	// endpoint answering 404/405, not by a type assertion.
	ErrCapabilityUnsupported = errors.New("relay: capability unsupported")
	// ErrComplianceAcknowledgementRequired reports Sub2API's administrator
	// compliance lock (HTTP 423). No retry resolves it; a deployment operator has
	// to accept the compliance commitment first.
	ErrComplianceAcknowledgementRequired = errors.New("relay: administrator compliance acknowledgement required")
	// ErrUpstreamOutcomeUnknown reports a mutation whose upstream effect cannot
	// be determined. Callers must treat it as "may have happened" and never
	// retry it.
	ErrUpstreamOutcomeUnknown = errors.New("relay: upstream mutation outcome unknown")
)

type userCredentialContextKey struct{}

type UserCredential struct {
	Login    string
	Password string
}

func WithUserCredentials(ctx context.Context, login, password string) context.Context {
	return context.WithValue(ctx, userCredentialContextKey{}, UserCredential{Login: login, Password: password})
}

func UserCredentialsFromContext(ctx context.Context) (login string, password string, ok bool) {
	if ctx == nil {
		return "", "", false
	}
	cred, ok := ctx.Value(userCredentialContextKey{}).(UserCredential)
	if !ok {
		return "", "", false
	}
	if cred.Login == "" || cred.Password == "" {
		return "", "", false
	}
	return cred.Login, cred.Password, true
}

// Provider defines the unified interface for relay server interactions.
type Provider interface {
	Ping(ctx context.Context) error
	Name() string

	Authenticate(ctx context.Context, username, password string) (*User, error)
	GetUser(ctx context.Context, userID int64) (*User, error)
	ListAllowedGroupsForUser(ctx context.Context, userID int64) ([]Group, error)
	FindUserByEmail(ctx context.Context, email string) (*User, error)
	FindUserByUsername(ctx context.Context, username string) (*User, error)
	CreateUser(ctx context.Context, req CreateUserRequest) (*User, error)
	UpdateUser(ctx context.Context, userID int64, req UpdateUserRequest) (*User, error)

	ChatCompletion(ctx context.Context, req ChatCompletionRequest) (*ChatCompletionResponse, error)
	ChatCompletionWithTools(ctx context.Context, req ChatCompletionRequest, tools []ToolDef) (*ChatCompletionWithToolsResponse, error)

	GetUsageStats(ctx context.Context, userID int64, from, to time.Time) (*UsageStats, error)
	ListUserAPIKeys(ctx context.Context, userID int64) ([]APIKey, error)
	CreateUserAPIKey(ctx context.Context, userID int64, req APIKeyCreateRequest) (*APIKeyWithSecret, error)
	UpdateUserAPIKeyStatus(ctx context.Context, keyID int64, status string) error
	RevokeUserAPIKey(ctx context.Context, keyID int64) error
	ListUsageLogsByAPIKeyExact(ctx context.Context, apiKeyID int64, from, to time.Time) ([]UsageLog, error)

	GetUserUsageDashboard(ctx context.Context, login, password string, params UserUsageDashboardParams) (*UserUsageDashboardResponse, error)
}

// PlatformChatCompleter is an optional extension for relay implementations that
// need platform-native protocol probes instead of a single OpenAI-compatible path.
type PlatformChatCompleter interface {
	ChatCompletionForPlatform(ctx context.Context, platform string, req ChatCompletionRequest) (*ChatCompletionResponse, error)
}

// ProtocolCompleter sends a probe through one explicitly selected client protocol.
type ProtocolCompleter interface {
	CompletionForProtocol(ctx context.Context, platform, protocol string, req ChatCompletionRequest) (*ChatCompletionResponse, error)
}

// PlatformModelLister is an optional extension for relay implementations that
// expose platform-native model-list endpoints.
type PlatformModelLister interface {
	ListModelsForPlatform(ctx context.Context, platform string) ([]ModelOption, error)
}

// PlatformGroupLister exposes provider-wide group display metadata. Callers
// must still resolve current user membership and entitlement separately.
type PlatformGroupLister interface {
	ListPlatformGroups(ctx context.Context) ([]Group, error)
}

// GroupReader resolves one group by stable ID, including inactive groups.
type GroupReader interface {
	GetGroup(ctx context.Context, groupID int64) (*Group, error)
}

// GroupOpsHealthReader exposes upstream ops-monitoring facts for one group over
// one explicit time window. Every returned metric is passed through verbatim:
// callers display upstream facts and never recompute them.
type GroupOpsHealthReader interface {
	ReadGroupOpsHealth(ctx context.Context, groupID int64, start, end time.Time) (*GroupOpsHealth, error)
	ListGroupAccounts(ctx context.Context, groupID int64) ([]GroupAccount, error)
	TestProxy(ctx context.Context, proxyID int64) (*ProxyEgressCheck, error)
}

// RealtimeConcurrencyReader exposes Sub2API's live concurrency counts. The
// platform displays them verbatim and never estimates or recomputes a limit.
type RealtimeConcurrencyReader interface {
	// ReadUserConcurrency returns the map keyed by Sub2API user id.
	ReadUserConcurrency(ctx context.Context) (json.RawMessage, error)
	// ReadAccountConcurrency returns the map keyed by Sub2API account id.
	ReadAccountConcurrency(ctx context.Context) (json.RawMessage, error)
}

// AccountConcurrencyUpdater changes one account's configured concurrency.
// Implementations must read the value back and return the verified capacity; a
// read-back mismatch is an error, never a success with different numbers.
type AccountConcurrencyUpdater interface {
	UpdateAccountConcurrency(ctx context.Context, accountID int64, concurrency int) (*AccountCapacity, error)
}

// AccountConcurrencyReader scans the provider's whole account directory and
// returns one privacy-safe concurrency/membership entry per account. It backs
// the on-demand group concurrency filter and must not be used as a cache-warmed
// read path.
type AccountConcurrencyReader interface {
	ListAccountConcurrencyMemberships(ctx context.Context) ([]AccountConcurrencyMembership, error)
}

// AccountRelationshipReader exposes only the safe account metadata needed to
// inspect group relationships for one platform.
type AccountRelationshipReader interface {
	ListAccountsForPlatform(ctx context.Context, platform string) ([]Account, error)
}

// AccountRelationshipUpdater changes one group relationship while protecting
// every unrelated binding with an expected full-account snapshot.
type AccountRelationshipUpdater interface {
	SetAccountGroupRelationship(ctx context.Context, accountID, groupID int64, expected []AccountGroupRelationship, desiredPriority *int) error
}

// AccountGroupRelationshipsReplacer atomically replaces the complete ordered
// Group relationship set after checking the reviewed snapshot. It is used by
// the account workbench so an add/remove selection can preserve unrelated
// bindings and fail before any write when the snapshot is stale.
type AccountGroupRelationshipsReplacer interface {
	ReplaceAccountGroupRelationships(ctx context.Context, accountID int64, expected, desired []AccountGroupRelationship) error
}

// AccountConfigurationReader scopes safe accounts and allow-listed configuration
// by native platform or Composite group membership. The reset-credit
// count is never copied; see docs/adr/0004-allow-listed-account-configuration.md.
type AccountConfigurationReader interface {
	ReadAccountConfigurations(ctx context.Context, platform string) (map[int64]AccountConfigurationRecord, error)
}

// AccountConfigurationApplier merges only allow-listed settings. A nil groupIDs
// leaves memberships untouched. A non-nil list replaces them in priority order,
// including an explicitly reviewed empty list.
type AccountConfigurationApplier interface {
	ApplyAccountConfiguration(ctx context.Context, accountIDs []int64, config AccountConfiguration, groupIDs []int64) error
}

// OwnerAccountDirectoryReader lists every account on one platform through an
// owner-safe projection. The projection is the boundary that keeps parent
// identity, notes, proxies, credential material and non-allowlisted extra keys
// inside the adapter; callers must not be handed the raw account DTO.
type OwnerAccountDirectoryReader interface {
	ListOwnerAccounts(ctx context.Context, platform string) ([]OwnerAccount, error)
}

// OwnerAccountUsageReader reads the 5h and 7d usage windows of explicit
// accounts in one bounded batch read. `force` asks the upstream to re-probe
// instead of serving its own cache.
type OwnerAccountUsageReader interface {
	ReadOwnerAccountUsage(ctx context.Context, accountIDs []int64, force bool) ([]OwnerAccountUsage, error)
}

// OpenAIQuotaManager refreshes the quota observation of one account and consumes
// one of its banked reset credits. The reset is irreversible, so implementations
// must perform exactly one upstream call per invocation.
type OpenAIQuotaManager interface {
	RefreshOpenAIQuota(ctx context.Context, accountID int64) (*OpenAIQuota, error)
	ConsumeOpenAIResetCredit(ctx context.Context, accountID int64) (*OpenAIResetCreditResult, error)
}

// OpenAIReferralManager refreshes one account's invitation eligibility and sends
// one invitation taken from a fresh observation.
type OpenAIReferralManager interface {
	RefreshOpenAIReferral(ctx context.Context, accountID int64) (*OpenAIReferral, error)
	SendOpenAIReferralInvite(ctx context.Context, accountID int64, request OpenAIReferralInviteRequest) (*OpenAIReferralInviteResult, error)
}

// GroupDuplicator creates an inactive copy of a source group. The operation
// key is passed through to the upstream idempotency contract.
type GroupDuplicator interface {
	DuplicateGroup(ctx context.Context, sourceGroupID int64, operationKey string) (*Group, error)
}

// GroupRenamer changes only the display name of an existing group.
type GroupRenamer interface {
	RenameGroup(ctx context.Context, groupID int64, name string) (*Group, error)
}

// GroupStatusUpdater activates or deactivates an existing group. It is kept as
// an optional capability because read-only relay implementations do not need it.
type GroupStatusUpdater interface {
	UpdateGroupStatus(ctx context.Context, groupID int64, status string) error
}

// APIKeyGroupBinder moves one admin-managed API key to a target group.
type APIKeyGroupBinder interface {
	BindAPIKeyToGroup(ctx context.Context, keyID, groupID int64) error
}

// UserDisabler is an optional extension for relay implementations that can
// disable upstream users without exposing provider-specific request details to
// admin/offboarding handlers.
type UserDisabler interface {
	DisableUser(ctx context.Context, userID int64) error
}

// UserEnabler re-activates a disabled upstream user.
type UserEnabler interface {
	EnableUser(ctx context.Context, userID int64) error
}

// UserPasswordUpdater rotates the upstream password without reading it back.
type UserPasswordUpdater interface {
	UpdateUserPassword(ctx context.Context, userID int64, password string) error
}

type SubjectUsageDashboardProvider interface {
	GetUsageDashboardForUser(ctx context.Context, relayUserID int64, params UserUsageDashboardParams) (*UserUsageDashboardResponse, error)
}

// UserUsageOriginReader reads explicitly selected current-user usage branches
// under one request-scoped Relay session and deadline.
type UserUsageOriginReader interface {
	ReadUserUsageOrigin(ctx context.Context, request UserUsageOriginRequest) (*UserUsageOriginResult, error)
}

type UserUsageStatsRequest struct {
	Login       string
	Password    string
	RelayUserID int64
	// OnAuthenticated runs once after the session matches the expected
	// identity, before the long-running history aggregate starts.
	OnAuthenticated func()
}

// UserUsageStatsReader reads the expensive all-time stats projection on its
// own, so a slow stats query never blocks the rest of the usage dashboard.
type UserUsageStatsReader interface {
	ReadUserUsageStats(ctx context.Context, request UserUsageStatsRequest) (*UserUsageDashboardStats, error)
}

// GroupOAuthPoolUsageReader exposes privacy-safe OAuth account-pool snapshots
// for the effective access groups of one relay user.
type GroupOAuthPoolUsageReader interface {
	ReadGroupOAuthPoolUsage(ctx context.Context, groupIDs []int64) (UserUsageGroupPoolUsageState, error)
}

// RequestUsageReader reads exact provider-scoped usage rows for one Request ID.
// Callers deliberately request at most two rows so duplicates are detected,
// never summed.
type RequestUsageReader interface {
	ReadRequestUsage(ctx context.Context, requestID string, limit int) ([]RequestUsage, error)
}

type TeamUsageSummaryProvider interface {
	GetBatchUserUsageStats(ctx context.Context, userIDs []int64, params TeamUsageSummaryParams) (map[int64]TeamUserUsageStats, error)
}

type TeamMemberTrendProvider interface {
	GetUsageTrendForUsers(ctx context.Context, relayUserIDs []int64, params TeamMemberTrendParams) (map[int64][]UsageTrendPoint, error)
}

// TeamUserGroupUsageProvider exposes one user's usage split by Relay Group
// over one explicit window.
type TeamUserGroupUsageProvider interface {
	GetUserGroupUsage(ctx context.Context, relayUserID int64, params TeamUsageSummaryParams) ([]GroupUsageStat, error)
}

// TeamUserTrendProvider exposes one user's usage trend points for one explicit
// window. Hour granularity returns clock-hour labels ("YYYY-MM-DD HH:MM"); day
// granularity returns "YYYY-MM-DD".
type TeamUserTrendProvider interface {
	GetUserUsageTrend(ctx context.Context, relayUserID int64, params TeamMemberTrendParams) ([]UsageTrendPoint, error)
}

// ProviderWideTeamUsageProvider exposes bounded provider-wide roster and
// current-usage sources without changing the generic user-directory contract.
type ProviderWideTeamUsageProvider interface {
	GetProviderUserIDs(ctx context.Context) (ProviderDirectoryResult, error)
	GetProviderCurrentUsageStats(ctx context.Context, userIDs []int64) (ProviderCurrentStatsResult, error)
}

// ProviderWideTeamTrendProvider exposes validated raw usage rows before any
// request-specific authorization filter is applied.
type ProviderWideTeamTrendProvider interface {
	GetProviderUsageTrend(ctx context.Context, params TeamMemberTrendParams, limit int) (ProviderWideTrendResult, error)
}

type UserDirectoryProvider interface {
	ListUsers(ctx context.Context) ([]User, error)
}

// UserSubscriptionDirectoryProvider returns the provider directory together
// with each user's complete active subscription Group IDs in one bounded read.
type UserSubscriptionDirectoryProvider interface {
	ListUsersWithActiveSubscriptions(ctx context.Context) ([]User, map[int64][]int64, error)
}

// UserRelationshipSnapshotReader returns one request-scoped, provider-wide
// identity and subscription snapshot. Implementations must read every page.
type UserRelationshipSnapshotReader interface {
	ListUserRelationships(ctx context.Context) ([]UserRelationship, error)
}

type UserSubscriptionLister interface {
	ListUserSubscriptions(ctx context.Context, relayUserID int64) ([]UserSubscription, error)
}

// IdempotentUserSubscriptionWriter is an optional admin write capability for
// callers that must safely replay one exact subscription mutation.
type IdempotentUserSubscriptionWriter interface {
	AssignSubscriptionForUserWithOperationKey(ctx context.Context, relayUserID, groupID int64, validityDays int, operationKey string) error
	ExtendSubscriptionForUserWithOperationKey(ctx context.Context, relayUserID, groupID int64, days int, operationKey string) error
	ExtendSubscriptionByIDWithOperationKey(ctx context.Context, subscriptionID int64, days int, operationKey string) error
}

type UserSubscriptionQuotaResetter interface {
	ResetSubscriptionQuotaForUser(ctx context.Context, relayUserID, groupID int64) error
}

type GroupRateMultiplierManager interface {
	ListGroupRateMultipliers(ctx context.Context, groupID int64) ([]UserGroupRateEntry, error)
	ReplaceGroupRateMultipliers(ctx context.Context, groupID int64, entries []GroupRateMultiplierInput) error
}

type GroupRateMultiplierReadResult struct {
	GroupID int64
	Entries []UserGroupRateEntry
	Err     error
}

type GroupRateMultiplierBatchReader interface {
	GroupRateMultipliersForGroups(ctx context.Context, groupIDs []int64) []GroupRateMultiplierReadResult
}
