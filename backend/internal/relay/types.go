package relay

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"sort"
	"strconv"
	"strings"
	"time"
)

type User struct {
	ID            int64   `json:"id"`
	Email         string  `json:"email"`
	Username      string  `json:"username"`
	Role          string  `json:"role"`
	Status        string  `json:"status,omitempty"`
	Notes         string  `json:"notes,omitempty"`
	Concurrency   int     `json:"concurrency,omitempty"`
	AllowedGroups []Group `json:"allowed_groups,omitempty"`
	// AllowedGroupIDs holds IDs that need hydration when allowed_groups is not already a complete group object list.
	AllowedGroupIDs []int64 `json:"-"`
}

// RequestUsage is the narrow, privacy-safe subset needed by commit Token
// reconciliation. API key, account, group, cost, and upstream model are
// intentionally excluded.
type RequestUsage struct {
	RequestID           string
	UserID              int64
	RequestedModel      string
	UsageAt             time.Time
	InputTokens         int64
	OutputTokens        int64
	CacheCreationTokens int64
	CacheReadTokens     int64
	TotalTokens         *int64
}

type CreateUserRequest struct {
	Username      string  `json:"username"`
	Email         string  `json:"email"`
	Password      string  `json:"password"`
	Role          string  `json:"role,omitempty"`
	Notes         string  `json:"notes,omitempty"`
	Concurrency   int     `json:"concurrency,omitempty"`
	AllowedGroups []int64 `json:"allowed_groups,omitempty"`
}

type UpdateUserRequest struct {
	Email       string `json:"email,omitempty"`
	Password    string `json:"password,omitempty"`
	Username    string `json:"username,omitempty"`
	Notes       string `json:"notes,omitempty"`
	Concurrency *int   `json:"concurrency,omitempty"`
	Status      string `json:"status,omitempty"`
}

type APIKey struct {
	ID         int64      `json:"id"`
	UserID     int64      `json:"user_id"`
	GroupID    int64      `json:"group_id,omitempty"`
	Key        string     `json:"key"`
	Name       string     `json:"name"`
	Status     string     `json:"status"`
	Quota      float64    `json:"quota"`
	QuotaUsed  float64    `json:"quota_used"`
	ExpiresAt  *time.Time `json:"expires_at,omitempty"`
	CreatedAt  time.Time  `json:"created_at"`
	LastUsedAt *time.Time `json:"last_used_at"`
	Group      *Group     `json:"group"`
}

type Group struct {
	ID                    int64  `json:"id"`
	Name                  string `json:"name"`
	Platform              string `json:"platform"`
	IsExclusive           bool   `json:"is_exclusive,omitempty"`
	SubscriptionType      string `json:"subscription_type,omitempty"`
	AllowMessagesDispatch bool   `json:"allow_messages_dispatch,omitempty"`
	// Status is the upstream Group lifecycle state ("active"/"inactive").
	// A subscription can stay active while its Group is inactive; such a Group
	// is visible to the user but cannot accept API keys or serve traffic, so
	// projections must surface it instead of dropping it or marking it usable.
	Status          string   `json:"status,omitempty"`
	RateMultiplier  *float64 `json:"rate_multiplier,omitempty"`
	DailyLimitUSD   *float64 `json:"daily_limit_usd,omitempty"`
	WeeklyLimitUSD  *float64 `json:"weekly_limit_usd,omitempty"`
	MonthlyLimitUSD *float64 `json:"monthly_limit_usd,omitempty"`
	// AccountCount and ActiveAccountCount are upstream group directory facts,
	// populated only by directory listings that request them.
	AccountCount       int `json:"account_count,omitempty"`
	ActiveAccountCount int `json:"active_account_count,omitempty"`
}

// Account is the privacy-safe account relationship projection used by Relay
// planning. Provider credentials and private configuration are intentionally
// not represented. DisplayEmail is a separate display-only identity used by
// the account workspace and never participates in local-user or member
// assignment resolution. PlanType is whitelisted from the credential blob on
// its own so the projection never carries the blob itself.
type Account struct {
	ID   int64  `json:"id"`
	Name string `json:"name"`
	// DisplayEmail is an optional upstream display identity used only by the
	// account-management workbench. It is never used to derive an AE user or a
	// member_assignment.
	DisplayEmail                string                     `json:"display_email,omitempty"`
	Platform                    string                     `json:"platform"`
	Type                        string                     `json:"type"`
	Status                      string                     `json:"status"`
	Schedulable                 bool                       `json:"schedulable"`
	PlanType                    string                     `json:"plan_type,omitempty"`
	GroupRelationships          []AccountGroupRelationship `json:"group_relationships"`
	RelationshipPrioritiesKnown bool                       `json:"-"`
}

type AccountGroupRelationship struct {
	GroupID  int64 `json:"group_id"`
	Priority int   `json:"priority"`
}

// GroupOpsHealth is one group's upstream ops-monitoring overview. Overview is
// the provider's response object passed through verbatim: this platform shows
// upstream metrics and never recomputes them, so the raw payload — not a
// re-modelled subset — is the contract.
type GroupOpsHealth struct {
	GroupID  int64           `json:"group_id"`
	Overview json.RawMessage `json:"overview"`
}

// GroupProxy is the privacy-safe proxy projection of one account. Credentials
// and private configuration are intentionally absent.
type GroupProxy struct {
	ID       int64  `json:"proxy_id"`
	Name     string `json:"name"`
	Protocol string `json:"protocol"`
	Host     string `json:"host"`
	Port     int    `json:"port"`
	Status   string `json:"status"`
}

// GroupAccount is the privacy-safe account projection for one group's
// operator-facing account list, including the account's proxy binding and the
// two upstream concurrency integers.
type GroupAccount struct {
	AccountID          int64       `json:"account_id"`
	Name               string      `json:"name"`
	Platform           string      `json:"platform"`
	Type               string      `json:"type"`
	Status             string      `json:"status"`
	Schedulable        bool        `json:"schedulable"`
	Concurrency        *int        `json:"concurrency"`
	CurrentConcurrency *int        `json:"current_concurrency"`
	ProxyID            *int64      `json:"proxy_id"`
	Proxy              *GroupProxy `json:"proxy"`
}

// AccountConcurrencyMembership is one account's configured concurrency and the
// positive group IDs it currently belongs to. It is the privacy-safe index entry
// behind the Ops Monitoring group concurrency filter: credentials, usage, and
// proxy bindings are intentionally absent.
type AccountConcurrencyMembership struct {
	AccountID   int64   `json:"account_id"`
	Concurrency int     `json:"concurrency"`
	GroupIDs    []int64 `json:"group_ids"`
}

// AccountCapacity is one account's configured concurrency and its live request
// count. Both values are upstream facts passed through verbatim; this platform
// never derives or adjusts them.
type AccountCapacity struct {
	AccountID          int64 `json:"account_id"`
	Concurrency        int   `json:"concurrency"`
	CurrentConcurrency *int  `json:"current_concurrency"`
}

const (
	// MinAccountConcurrency and MaxAccountConcurrency bound the configured
	// concurrency this platform may submit upstream. The range matches
	// sub2api's own load_factor ceiling: it is a sanity guard, not a capacity
	// policy.
	MinAccountConcurrency = 1
	MaxAccountConcurrency = 10000
)

// ProxyEgressCheck is the measured egress identity of one proxy. It is an
// active upstream probe result and is never inferred from configuration.
type ProxyEgressCheck struct {
	Success     bool   `json:"success"`
	Message     string `json:"message"`
	LatencyMS   int64  `json:"latency_ms"`
	IPAddress   string `json:"ip_address"`
	City        string `json:"city"`
	Region      string `json:"region"`
	Country     string `json:"country"`
	CountryCode string `json:"country_code"`
}

const (
	ProtocolResponses                  = "responses"
	ProtocolChatCompletions            = "chat_completions"
	ProtocolMessages                   = "messages"
	ProtocolGenerateContent            = "generate_content"
	ProtocolAntigravityGenerateContent = "antigravity_generate_content"
)

type ProtocolCapabilities struct {
	Supported   []string
	Recommended string
}

func isClaudePlatform(platform string) bool {
	platform = strings.ToLower(strings.TrimSpace(platform))
	return platform == "anthropic" || platform == "claude"
}

func StableProtocolCapabilities(group Group) ProtocolCapabilities {
	if isClaudePlatform(group.Platform) {
		return ProtocolCapabilities{
			Supported:   []string{ProtocolMessages, ProtocolResponses, ProtocolChatCompletions},
			Recommended: ProtocolMessages,
		}
	}
	switch strings.ToLower(strings.TrimSpace(group.Platform)) {
	// DeepSeek groups are served through the Relay's OpenAI gateway, so they
	// share the OpenAI protocol set; Messages stays gated behind message
	// dispatch.
	case "openai", "deepseek":
		supported := []string{ProtocolResponses, ProtocolChatCompletions}
		if group.AllowMessagesDispatch {
			supported = append(supported, ProtocolMessages)
		}
		return ProtocolCapabilities{Supported: supported, Recommended: ProtocolResponses}
	case "gemini":
		return ProtocolCapabilities{
			Supported:   []string{ProtocolGenerateContent, ProtocolChatCompletions},
			Recommended: ProtocolGenerateContent,
		}
	case "antigravity":
		return ProtocolCapabilities{
			Supported:   []string{ProtocolMessages, ProtocolAntigravityGenerateContent},
			Recommended: ProtocolMessages,
		}
	case "grok":
		return ProtocolCapabilities{
			Supported:   []string{ProtocolResponses, ProtocolChatCompletions, ProtocolMessages},
			Recommended: ProtocolResponses,
		}
	case "composite":
		return ProtocolCapabilities{
			Supported:   []string{ProtocolChatCompletions, ProtocolResponses, ProtocolMessages, ProtocolGenerateContent},
			Recommended: ProtocolChatCompletions,
		}
	default:
		return ProtocolCapabilities{}
	}
}

type UserSubscription struct {
	ID              int64     `json:"id"`
	UserID          int64     `json:"user_id"`
	GroupID         int64     `json:"group_id"`
	Status          string    `json:"status"`
	StartsAt        time.Time `json:"-"`
	ExpiresAt       time.Time `json:"expires_at"`
	DailyUsageUSD   float64   `json:"daily_usage_usd"`
	WeeklyUsageUSD  float64   `json:"weekly_usage_usd"`
	MonthlyUsageUSD float64   `json:"monthly_usage_usd"`
	// Preserve the numeric fields used by existing usage reports. The reset
	// picker also needs to distinguish missing Relay data from explicit zero.
	DailyUsageMissing   bool       `json:"-"`
	WeeklyUsageMissing  bool       `json:"-"`
	MonthlyUsageMissing bool       `json:"-"`
	DailyResetAt        *time.Time `json:"daily_reset_at,omitempty"`
	WeeklyResetAt       *time.Time `json:"weekly_reset_at,omitempty"`
	MonthlyResetAt      *time.Time `json:"monthly_reset_at,omitempty"`
	DailyWindowStart    *time.Time `json:"daily_window_start,omitempty"`
	WeeklyWindowStart   *time.Time `json:"weekly_window_start,omitempty"`
	MonthlyWindowStart  *time.Time `json:"monthly_window_start,omitempty"`
	Group               *Group     `json:"group,omitempty"`
}

// Include exact subscription IDs and expiry, never volatile usage counters or
// API key secrets. A renewal or a replacement at the same group invalidates review.
type ReviewedSubscription struct {
	ID, GroupID int64
	Expiry      string
}

// ReviewSubscription distinguishes missing subscriptions (zero ID) from unsafe data.
func ReviewSubscription(subs []UserSubscription, uid, gid int64, now time.Time) (ReviewedSubscription, bool) {
	var fact ReviewedSubscription
	for _, sub := range subs {
		group := sub.GroupID
		if group == 0 && sub.Group != nil {
			group = sub.Group.ID
		}
		if group != gid {
			continue
		}
		if fact.ID != 0 || sub.ID <= 0 || sub.UserID != uid || !strings.EqualFold(sub.Status, "active") || (!sub.ExpiresAt.IsZero() && !sub.ExpiresAt.After(now)) {
			return ReviewedSubscription{}, false
		}
		fact = ReviewedSubscription{sub.ID, gid, sub.ExpiresAt.UTC().Format(time.RFC3339Nano)}
	}
	return fact, true
}

// UserRelationship is one provider-directory identity with the complete
// subscription facts returned on the same page.
type UserRelationship struct {
	// Legacy directories can omit the collection or return null. Neither
	// confirms the absence of subscriptions for this identity.
	SubscriptionsUnavailable bool `json:",omitempty"`
	User                     User
	Subscriptions            []UserSubscription
}

func (relationship UserRelationship) ActiveSubscriptionGroupIDs() []int64 {
	seen := make(map[int64]struct{}, len(relationship.Subscriptions))
	for _, subscription := range relationship.Subscriptions {
		if !strings.EqualFold(strings.TrimSpace(subscription.Status), "active") {
			continue
		}
		groupID := subscription.GroupID
		if groupID <= 0 && subscription.Group != nil {
			groupID = subscription.Group.ID
		}
		if groupID > 0 {
			seen[groupID] = struct{}{}
		}
	}
	groupIDs := make([]int64, 0, len(seen))
	for groupID := range seen {
		groupIDs = append(groupIDs, groupID)
	}
	sort.Slice(groupIDs, func(i, j int) bool { return groupIDs[i] < groupIDs[j] })
	return groupIDs
}

func (u *User) UnmarshalJSON(data []byte) error {
	var raw struct {
		ID            int64           `json:"id"`
		Email         string          `json:"email"`
		Username      string          `json:"username"`
		Role          string          `json:"role"`
		Status        string          `json:"status,omitempty"`
		Notes         string          `json:"notes,omitempty"`
		Concurrency   int             `json:"concurrency,omitempty"`
		AllowedGroups json.RawMessage `json:"allowed_groups"`
	}
	if err := json.Unmarshal(data, &raw); err != nil {
		return err
	}

	u.ID = raw.ID
	u.Email = raw.Email
	u.Username = raw.Username
	u.Role = raw.Role
	u.Status = raw.Status
	u.Notes = raw.Notes
	u.Concurrency = raw.Concurrency
	u.AllowedGroups = nil
	u.AllowedGroupIDs = nil

	groups, ids, err := decodeAllowedGroupFacts(raw.AllowedGroups)
	if err != nil {
		return err
	}
	u.AllowedGroups = groups
	u.AllowedGroupIDs = ids
	return nil
}

func decodeAllowedGroupFacts(raw json.RawMessage) ([]Group, []int64, error) {
	raw = bytes.TrimSpace(raw)
	if len(raw) == 0 || bytes.Equal(raw, []byte("null")) {
		return nil, nil, nil
	}

	var groups []Group
	if err := json.Unmarshal(raw, &groups); err == nil {
		ids := make([]int64, 0, len(groups))
		for _, group := range groups {
			if group.ID > 0 && strings.TrimSpace(group.Platform) == "" {
				ids = append(ids, group.ID)
			}
		}
		return groups, ids, nil
	}

	var ids []int64
	if err := json.Unmarshal(raw, &ids); err != nil {
		return nil, nil, err
	}
	return nil, ids, nil
}

type APIKeyCreateRequest struct {
	Name      string     `json:"name"`
	ExpiresAt *time.Time `json:"expires_at,omitempty"`
	GroupID   string     `json:"group_id,omitempty"`
}

type APIKeyWithSecret struct {
	APIKey
	Secret string `json:"secret"`
}

type UsageLog struct {
	ID           int64     `json:"id"`
	RequestID    string    `json:"request_id"`
	CreatedAt    time.Time `json:"created_at"`
	APIKeyID     int64     `json:"api_key_id"`
	UserID       int64     `json:"user_id"`
	AccountID    string    `json:"account_id"`
	GroupID      string    `json:"group_id"`
	Model        string    `json:"model"`
	InputTokens  int64     `json:"input_tokens"`
	OutputTokens int64     `json:"output_tokens"`
	CacheTokens  int64     `json:"cache_tokens"`
	TotalTokens  int64     `json:"total_tokens"`
	TotalCost    float64   `json:"total_cost"`
	ActualCost   float64   `json:"actual_cost"`
}

type UsageStats struct {
	TotalTokens int64   `json:"total_tokens"`
	TotalCost   float64 `json:"total_cost"`
}

type ChatCompletionRequest struct {
	Model       string        `json:"model"`
	Messages    []ChatMessage `json:"messages"`
	Temperature *float64      `json:"temperature,omitempty"`
	MaxTokens   *int          `json:"max_tokens,omitempty"`
	Stream      *bool         `json:"stream,omitempty"`
}

type ChatMessage struct {
	Role    string `json:"role"`
	Content string `json:"content"`
}

type ChatCompletionResponse struct {
	Content    string `json:"content"`
	TokensUsed int    `json:"tokens_used"`

	clientRequestID string
}

type ModelOption struct {
	ID          string `json:"id"`
	DisplayName string `json:"display_name,omitempty"`
}

type ToolDef struct {
	Type     string      `json:"type"`
	Function ToolFuncDef `json:"function"`
}

type ToolFuncDef struct {
	Name        string          `json:"name"`
	Description string          `json:"description"`
	Parameters  json.RawMessage `json:"parameters"`
}

type ToolCall struct {
	ID       string `json:"id"`
	Type     string `json:"type"`
	Function struct {
		Name      string `json:"name"`
		Arguments string `json:"arguments"`
	} `json:"function"`
}

type ChatCompletionWithToolsResponse struct {
	Content    string     `json:"content"`
	ToolCalls  []ToolCall `json:"tool_calls,omitempty"`
	TokensUsed int        `json:"tokens_used"`
}

type UserUsageDashboardParams struct {
	StartDate   string `json:"start_date"`
	EndDate     string `json:"end_date"`
	Granularity string `json:"granularity"`
	Timezone    string `json:"timezone"`
}

type UserUsageOriginBranches struct {
	Usage bool
	Quota bool
}

type UserUsageOriginRequest struct {
	Login       string
	Password    string
	RelayUserID int64
	Params      UserUsageDashboardParams
	Branches    UserUsageOriginBranches
	// SkipStats keeps the expensive all-time stats query out of the dashboard
	// read. Callers fetch it separately so a slow stats query cannot blank the
	// whole snapshot.
	SkipStats bool
}

type UserUsageOriginResult struct {
	Usage    *UserUsageDashboardResponse
	UsageErr error
	// SectionErrors names the usage sections that failed even though the rest
	// of the snapshot is usable ("stats", "trend", "models").
	SectionErrors map[string]error
	APIKeys       []APIKey
	Subscriptions []UserSubscription
	// GroupRangeUsage maps a relay group ID to the selected range's actual cost
	// for this user. It is best-effort: a missing group means the range read was
	// unavailable and the quota card keeps its window values only.
	GroupRangeUsage map[string]float64
	QuotaErr        error
}

type UserUsageDashboardRange struct {
	StartDate   string `json:"start_date"`
	EndDate     string `json:"end_date"`
	Granularity string `json:"granularity"`
	Timezone    string `json:"timezone"`
}

type UserUsageDashboardResponse struct {
	Configured  bool                     `json:"configured"`
	Range       UserUsageDashboardRange  `json:"range"`
	Stats       *UserUsageDashboardStats `json:"stats"`
	Trend       []UserUsageTrendPoint    `json:"trend"`
	Models      []UserUsageModelStat     `json:"models"`
	GroupQuotas UserUsageGroupQuotaState `json:"group_quotas"`
}

type UserUsageDashboardStats struct {
	TotalRequests            int64   `json:"total_requests"`
	TotalInputTokens         int64   `json:"total_input_tokens"`
	TotalOutputTokens        int64   `json:"total_output_tokens"`
	TotalCacheCreationTokens int64   `json:"total_cache_creation_tokens"`
	TotalCacheReadTokens     int64   `json:"total_cache_read_tokens"`
	TotalTokens              int64   `json:"total_tokens"`
	TotalCost                float64 `json:"total_cost"`
	TotalActualCost          float64 `json:"total_actual_cost"`
	TodayRequests            int64   `json:"today_requests"`
	TodayInputTokens         int64   `json:"today_input_tokens"`
	TodayOutputTokens        int64   `json:"today_output_tokens"`
	TodayCacheCreationTokens int64   `json:"today_cache_creation_tokens"`
	TodayCacheReadTokens     int64   `json:"today_cache_read_tokens"`
	TodayTokens              int64   `json:"today_tokens"`
	TodayCost                float64 `json:"today_cost"`
	TodayActualCost          float64 `json:"today_actual_cost"`
	AverageDurationMs        float64 `json:"average_duration_ms"`
	Rpm                      int64   `json:"rpm"`
	Tpm                      int64   `json:"tpm"`
}

type UserUsageTrendPoint struct {
	Date                string  `json:"date"`
	Requests            int64   `json:"requests"`
	InputTokens         int64   `json:"input_tokens"`
	OutputTokens        int64   `json:"output_tokens"`
	CacheCreationTokens int64   `json:"cache_creation_tokens"`
	CacheReadTokens     int64   `json:"cache_read_tokens"`
	TotalTokens         int64   `json:"total_tokens"`
	Cost                float64 `json:"cost"`
	ActualCost          float64 `json:"actual_cost"`
}

type UserUsageModelStat struct {
	Model               string  `json:"model"`
	Requests            int64   `json:"requests"`
	InputTokens         int64   `json:"input_tokens"`
	OutputTokens        int64   `json:"output_tokens"`
	CacheCreationTokens int64   `json:"cache_creation_tokens"`
	CacheReadTokens     int64   `json:"cache_read_tokens"`
	TotalTokens         int64   `json:"total_tokens"`
	Cost                float64 `json:"cost"`
	ActualCost          float64 `json:"actual_cost"`
}

type UserUsageGroupQuotaState struct {
	Status    string                         `json:"status"`
	UnitLabel string                         `json:"unit_label,omitempty"`
	Message   string                         `json:"message,omitempty"`
	Groups    []UserUsageGroupQuotaGroupItem `json:"groups"`
}

type UserUsageGroupQuotaGroupItem struct {
	GroupID     string     `json:"group_id"`
	GroupName   string     `json:"group_name"`
	Platform    string     `json:"platform"`
	UsedAmount  *float64   `json:"used_amount,omitempty"`
	QuotaAmount *float64   `json:"quota_amount,omitempty"`
	IsUnlimited bool       `json:"is_unlimited"`
	QuotaSource string     `json:"quota_source,omitempty"`
	ResetAt     *time.Time `json:"reset_at,omitempty"`
	// RangeUsedAmount is the selected range's actual cost for this group. It is
	// absent when the relay range read failed; the quota window values below do
	// not depend on it.
	RangeUsedAmount *float64 `json:"range_used_amount,omitempty"`
	// WindowStart is the start of the subscription quota window selected by the
	// range span (daily/weekly/monthly). The card labels the window instead of
	// presenting the window accumulation as a range total.
	WindowStart *time.Time `json:"window_start,omitempty"`
}

type UserUsageGroupPoolUsageState struct {
	Status  string                             `json:"status"`
	Message string                             `json:"message,omitempty"`
	Groups  []UserUsageGroupPoolUsageGroupItem `json:"groups"`
	// UserConcurrency is the caller's own live concurrency. It is filled by the
	// personal usage service per request and is never part of the cached pool
	// read, because a cached load figure would be misleading.
	UserConcurrency *UserConcurrency `json:"user_concurrency,omitempty"`
	// UserConcurrencyUnavailable reports a failed live read so the tooltip can
	// distinguish "no activity" from "could not read".
	UserConcurrencyUnavailable bool `json:"user_concurrency_unavailable,omitempty"`
}

type UserUsageGroupPoolUsageGroupItem struct {
	GroupID                  string     `json:"group_id"`
	Status                   string     `json:"status"`
	AverageWeeklyUtilization float64    `json:"average_weekly_utilization"`
	ValidOAuthAccounts       int        `json:"valid_oauth_accounts"`
	TotalActiveOAuthAccounts int        `json:"total_active_oauth_accounts"`
	NextResetAt              *time.Time `json:"next_reset_at,omitempty"`
	AsOf                     *time.Time `json:"as_of,omitempty"`
	// Accounts and Members are not Relay facts. The personal usage service
	// attaches them for managed pools only, so the tooltip can name the pool's
	// upstream accounts and the users sharing it.
	Accounts []UserUsageGroupPoolUsageAccount `json:"accounts,omitempty"`
	Members  []string                         `json:"members,omitempty"`
	// GroupOps is the group's Sub2API ops overview subset, copied verbatim. It
	// is the same number the admin Ops Monitoring surface shows, including
	// TTFT and infrastructure, so it is not an account-level metric.
	GroupOps *GroupOpsSummary `json:"group_ops,omitempty"`
}

// UserUsageGroupPoolUsageAccount is the tooltip projection of one upstream
// account behind a pool. It carries the display name and plan type; the managed
// Account relationship has no per-Account priority to report.
type UserUsageGroupPoolUsageAccount struct {
	ID       int64  `json:"id"`
	Name     string `json:"name"`
	PlanType string `json:"plan_type,omitempty"`
	// Concurrency is this account's live Sub2API concurrency, copied verbatim
	// from /admin/ops/concurrency. It is shared by everyone in the pool, so it
	// is not the caller's own limit.
	Concurrency *AccountConcurrency `json:"concurrency,omitempty"`
	// A missing Concurrency row means no activity only after a successful read.
	ConcurrencyUnavailable bool `json:"concurrency_unavailable,omitempty"`
}

type TeamUserUsageStats struct {
	UserID           int64    `json:"user_id"`
	TodayActualCost  float64  `json:"today_actual_cost"`
	TotalActualCost  float64  `json:"total_actual_cost"`
	TotalTokens      *int64   `json:"total_tokens,omitempty"`
	RangeActualCost  *float64 `json:"range_actual_cost,omitempty"`
	RangeTotalTokens *int64   `json:"range_total_tokens,omitempty"`
}

// GroupUsageStat is one Relay Group's usage row for a single Relay user over
// one explicit window.
type GroupUsageStat struct {
	GroupID     int64   `json:"group_id"`
	GroupName   string  `json:"group_name"`
	Requests    int64   `json:"requests"`
	TotalTokens int64   `json:"total_tokens"`
	Cost        float64 `json:"cost"`
	ActualCost  float64 `json:"actual_cost"`
	// Missing actual_cost cannot establish a zero in a scoped sum.
	ActualCostMissing bool `json:"-"`
}

type TeamUsageSummaryParams struct {
	StartDate            string `json:"start_date"`
	EndDate              string `json:"end_date"`
	Granularity          string `json:"granularity"`
	Timezone             string `json:"timezone"`
	RequireCompleteRange bool   `json:"-"`
}

type TeamMemberTrendParams struct {
	StartDate   string `json:"start_date"`
	EndDate     string `json:"end_date"`
	Granularity string `json:"granularity"`
	Timezone    string `json:"timezone"`
}

type UsageTrendPoint struct {
	Date        string  `json:"date"`
	Requests    int64   `json:"requests"`
	ActualCost  float64 `json:"actual_cost"`
	TotalTokens *int64  `json:"total_tokens,omitempty"`
}

type ProviderDirectoryResult struct {
	UserIDs       []int64
	ResponseBytes int64
	PageCount     int
}

type ProviderCurrentStatsResult struct {
	Stats         map[int64]TeamUserUsageStats
	ResponseBytes int64
}

type ProviderWideTrendResult struct {
	Points          []ProviderWideTrendPoint
	Coverage        TeamMemberTrendParams
	ResponseBytes   int64
	PointCount      int
	UniqueUserCount int
	Complete        bool
}

type ProviderWideTrendPoint struct {
	UserID      int64
	Date        string
	ActualCost  float64
	TotalTokens *int64
}

type UserGroupRateEntry struct {
	UserID         int64    `json:"user_id"`
	RateMultiplier *float64 `json:"rate_multiplier,omitempty"`
	RPMOverride    *int     `json:"rpm_override,omitempty"`
}

type GroupRateMultiplierInput struct {
	UserID         int64    `json:"user_id"`
	RateMultiplier *float64 `json:"rate_multiplier,omitempty"`
	RPMOverride    *int     `json:"rpm_override,omitempty"`
}

// GroupOpsSummary is the display-only subset of one group's Sub2API ops
// overview. Every value is copied from the upstream payload; nothing is
// recomputed, so it matches the admin Ops Monitoring surface exactly.
type GroupOpsSummary struct {
	GroupID int64 `json:"group_id"`
	// HealthScore is Sub2API's own composite group score (0-100). It includes
	// TTFT and infrastructure, so it is not an account-level metric.
	HealthScore       *int     `json:"health_score,omitempty"`
	UpstreamErrorRate *float64 `json:"upstream_error_rate,omitempty"`
	ErrorRate         *float64 `json:"error_rate,omitempty"`
	SLA               *float64 `json:"sla,omitempty"`
	RequestCountSLA   *int64   `json:"request_count_sla,omitempty"`
	TTFTP99Ms         *int64   `json:"ttft_p99_ms,omitempty"`
}

// UserConcurrency is one user's live concurrency from Sub2API. The platform
// copies it verbatim: it never recomputes or estimates a limit.
type UserConcurrency struct {
	UserID         int64    `json:"user_id"`
	CurrentInUse   *int64   `json:"current_in_use,omitempty"`
	MaxCapacity    *int64   `json:"max_capacity,omitempty"`
	LoadPercentage *float64 `json:"load_percentage,omitempty"`
	WaitingInQueue *int64   `json:"waiting_in_queue,omitempty"`
}

// ParseUserConcurrency extracts one user's row from the upstream user
// concurrency map. The map is keyed by the string form of the user id. Sub2API
// omits users with no activity, so a missing row is not an error.
func ParseUserConcurrency(payload json.RawMessage, userID int64) (*UserConcurrency, error) {
	rows, err := parseConcurrencyMap(payload)
	if err != nil {
		return nil, err
	}
	return parseConcurrencyRow[UserConcurrency](rows[strconv.FormatInt(userID, 10)])
}

// AccountConcurrency is one upstream account's live concurrency from Sub2API.
// It is a different quantity from UserConcurrency: a shared pool account
// counts every member's in-flight requests.
type AccountConcurrency struct {
	AccountID      int64    `json:"account_id"`
	CurrentInUse   *int64   `json:"current_in_use,omitempty"`
	MaxCapacity    *int64   `json:"max_capacity,omitempty"`
	LoadPercentage *float64 `json:"load_percentage,omitempty"`
	WaitingInQueue *int64   `json:"waiting_in_queue,omitempty"`
}

// ParseAccountConcurrencies extracts the requested accounts' rows from the
// upstream account concurrency map. An absent key means no activity. A present
// key with a nil value means that account's row could not be decoded.
func ParseAccountConcurrencies(payload json.RawMessage, accountIDs []int64) (map[int64]*AccountConcurrency, error) {
	rows, err := parseConcurrencyMap(payload)
	if err != nil {
		return nil, err
	}
	out := make(map[int64]*AccountConcurrency, len(accountIDs))
	for _, accountID := range accountIDs {
		if row, ok := rows[strconv.FormatInt(accountID, 10)]; ok {
			// A bad row must not hide valid measurements from other accounts.
			out[accountID], _ = parseConcurrencyRow[AccountConcurrency](row)
		}
	}
	return out, nil
}

func parseConcurrencyMap(payload json.RawMessage) (map[string]json.RawMessage, error) {
	var rows map[string]json.RawMessage
	if err := json.Unmarshal(payload, &rows); err != nil {
		return nil, fmt.Errorf("decode concurrency map: %w", err)
	}
	if rows == nil {
		return nil, errors.New("missing concurrency map")
	}
	return rows, nil
}

func parseConcurrencyRow[T UserConcurrency | AccountConcurrency](payload json.RawMessage) (*T, error) {
	if len(payload) == 0 {
		return nil, nil
	}
	var row *T
	if err := json.Unmarshal(payload, &row); err != nil {
		return nil, fmt.Errorf("decode concurrency row: %w", err)
	}
	if row == nil {
		return nil, errors.New("null concurrency row")
	}
	return row, nil
}

// ParseGroupOpsSummary extracts the display subset from one raw overview. A
// field the upstream omitted stays nil rather than becoming a zero.
func ParseGroupOpsSummary(groupID int64, overview json.RawMessage) GroupOpsSummary {
	summary := GroupOpsSummary{GroupID: groupID}
	if len(overview) == 0 {
		return summary
	}
	var payload struct {
		HealthScore       *int     `json:"health_score"`
		UpstreamErrorRate *float64 `json:"upstream_error_rate"`
		ErrorRate         *float64 `json:"error_rate"`
		SLA               *float64 `json:"sla"`
		RequestCountSLA   *int64   `json:"request_count_sla"`
		TTFT              struct {
			P99 *int64 `json:"p99_ms"`
		} `json:"ttft"`
	}
	if err := json.Unmarshal(overview, &payload); err != nil {
		return summary
	}
	summary.HealthScore = payload.HealthScore
	summary.UpstreamErrorRate = payload.UpstreamErrorRate
	summary.ErrorRate = payload.ErrorRate
	summary.SLA = payload.SLA
	summary.RequestCountSLA = payload.RequestCountSLA
	summary.TTFTP99Ms = payload.TTFT.P99
	return summary
}

// MatchesMappingSubscription requires one identifiable row in the reviewed
// user's collection. Mapping membership uses active status, not renewal dates.
func MatchesMappingSubscription(subs []UserSubscription, userID, groupID, subscriptionID int64) bool {
	if userID <= 0 || groupID <= 0 || subscriptionID <= 0 {
		return false
	}
	found := false
	for _, sub := range subs {
		id := sub.GroupID
		if id <= 0 && sub.Group != nil {
			id = sub.Group.ID
		}
		if id != groupID {
			continue
		}
		if found || sub.ID != subscriptionID || sub.UserID != userID || !strings.EqualFold(strings.TrimSpace(sub.Status), "active") {
			return false
		}
		found = true
	}
	return found
}
