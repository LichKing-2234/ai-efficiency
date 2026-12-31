export type GuideLinkEntry = {
  label?: string
  url?: string
}

export interface User {
  id: number
  username: string
  email: string
  role: string
  auth_source: string
  relay_auth_password?: string | null
  reporting_capabilities?: {
    setup_available: boolean
    readiness_available: boolean
  }
  // Walkthroughs and download pages maintained outside the app
  // (Helm values → env → config → /auth/me). An entry without a URL is hidden.
  guides?: {
    ccswitch?: GuideLinkEntry
    dsh?: GuideLinkEntry
    qoder?: GuideLinkEntry
    ccswitch_download?: GuideLinkEntry
  }
}

export interface SCMProvider {
  id: number
  name: string
  type: string
  base_url: string
  ssh_host?: string | null
  api_credential_id?: number
  clone_protocol?: 'https' | 'ssh'
  clone_credential_id?: number | null
  status: string
  created_at: string
}

export interface RelayProvider {
  id: number
  name: string
  display_name: string
  base_url: string
  relay_type: string
  service_type?: 'sub2api' | 'kiro2cc'
  admin_api_key: string
  default_model: string
  is_primary: boolean
  enabled: boolean
}

export interface UserUsageKiroModel {
  model: string
  requests: number
  credits: number
  input_tokens: number
  output_tokens: number
}

export interface UserUsageKiroDay {
  date: string
  requests: number
  credits: number
}

export interface TeamUserCredits {
  user_id: number
  relay_user_id: number
  key_found: boolean
  credits: number
  credits_saved: number
  requests: number
  input_tokens: number
  output_tokens: number
  by_model: UserUsageKiroModel[]
  by_day: UserUsageKiroDay[]
  partial: boolean
  error?: string
}

export interface TeamDepartmentCredits {
  department_external_id: string
  name?: string
  display_path?: string
  credits: number
  requests: number
  by_day?: UserUsageKiroDay[]
  root?: boolean
}

export interface TeamCredits {
  available: boolean
  configured: boolean
  status: 'ok' | 'no_source' | 'unlinked' | 'no_key' | 'error'
  message?: string
  as_of: string
  credits: number
  credits_saved: number
  requests: number
  input_tokens: number
  output_tokens: number
  key_count: number
  by_model: UserUsageKiroModel[]
  by_day: UserUsageKiroDay[]
  users: TeamUserCredits[]
  departments: TeamDepartmentCredits[]
  requested_users: number
  counted_users: number
  partial: boolean
}

export interface UserUsageKiroSnapshot {
  available: boolean
  configured: boolean
  key_found: boolean
  status: 'ok' | 'no_source' | 'unlinked' | 'no_key' | 'error'
  message?: string
  as_of: string
  credits: number
  credits_saved: number
  requests: number
  input_tokens: number
  output_tokens: number
  lifetime_credits: number
  lifetime_requests: number
  by_model: UserUsageKiroModel[]
  by_day: UserUsageKiroDay[]
  partial: boolean
  ambiguous_key?: boolean
}

export interface Credential {
  id: number
  name: string
  description: string
  kind: 'secret_text' | 'username_password' | 'ssh_username_with_private_key'
  usage_count: number
  summary: Record<string, unknown>
  created_at: string
  updated_at: string
}

export interface RepoConfig {
  id: number
  repo_key: string
  name: string
  full_name: string
  clone_url: string
  default_branch: string
  status: string
  binding_state: 'bound' | 'unbound'
  group_id: number | string | null
  scm_provider_id?: number | null
  webhook_id?: string | null
  created_at: string
  edges?: {
    scm_provider?: SCMProvider
  }
}

export interface RepoInventoryScopeSummary {
  scope: string
  total_repos: number
  bound_repos: number
  unbound_repos: number
  active_repos: number
  webhook_failed_repos: number
}

export interface RepoInventoryProviderSummary {
  provider_key: string
  provider_id?: number
  name: string
  type: string
  base_url?: string
  total_repos: number
  bound_repos: number
  unbound_repos: number
  active_repos: number
  webhook_failed_repos: number
  scopes: RepoInventoryScopeSummary[]
}

export interface RepoListSelection {
  provider_key: string
  provider_id?: number
  provider_name: string
  provider_type: string
  scope: string
  binding_state: 'bound' | 'unbound'
}

export interface RepoListResponse extends PagedResponse<RepoConfig> {
  selection?: RepoListSelection
}

export interface RepoListParams {
  page?: number
  pageSize?: number
  scmProviderId?: number
  status?: string
  groupId?: string
  scope?: string
  bindingState?: 'bound' | 'unbound'
}

export interface RepoAutoBindSummary {
  scanned: number
  bound: number
  already_bound: number
  skipped_no_match: number
  skipped_ambiguous: number
  webhook_failed: number
  errors: number
}

export interface RepoAutoBindItem {
  repo_config_id: number
  repo_key?: string
  full_name?: string
  result: 'matched' | 'already_bound' | 'no_match' | 'ambiguous' | 'invalid_repo_host' | 'provider_error'
  scm_provider_id?: number
  scm_provider_name?: string
  webhook_status?: 'skipped' | 'registered' | 'failed'
  error?: string
}

export interface RepoAutoBindResult {
  summary: RepoAutoBindSummary
  items: RepoAutoBindItem[]
}

export interface RepoWebhookRepairRequest {
  force: boolean
}

export interface RepoWebhookRepairSummary {
  scanned: number
  repaired: number
  already_registered: number
  failed: number
}

export interface RepoWebhookRepairItem {
  repo_config_id: number
  full_name: string
  previous_status: string
  status: string
  webhook_status: 'registered' | 'already_registered' | 'failed'
  webhook_id?: string
  callback_url?: string
  error?: string
}

export interface RepoWebhookRepairBatchResult {
  summary: RepoWebhookRepairSummary
  items: RepoWebhookRepairItem[]
}

export type UsageStatus =
  | 'fresh'
  | 'pending_upload'
  | 'no_checkpoint'
  | 'no_usage_events'
  | 'unbound'
  | 'stale_snapshot'
  | 'refresh_failed'
  | 'unknown'

export interface CommitFreshness {
  commit_sha: string
  usage_status: UsageStatus
  usage_status_reason: string
  checkpoint_found: boolean
  usage_event_found: boolean
}

export interface PRSyncJob {
  /** Server evaluation and exact timestamp. Older servers may omit both. */
  stale?: boolean
  updated_at?: string
  id: number
  repo_config_id: number
  status: 'queued' | 'running' | 'completed' | 'failed' | 'cancelled' | 'abandoned'
  phase: 'queued' | 'fetching_prs' | 'upserting_prs' | 'labeling' | 'refreshing_usage' | 'completed' | 'failed'
  current_page: number
  page_size: number
  fetched_prs: number
  total_prs: number
  processed_prs: number
  created_prs: number
  changed_prs: number
  unchanged_prs: number
  upsert_failed_prs?: number
  label_failed_prs?: number
  usage_total_prs: number
  usage_refreshed_prs: number
  usage_skipped_prs: number
  usage_failed_prs: number
  last_error?: string | null
}

export interface PRRecord {
  id: number
  scm_pr_id: number
  scm_pr_url: string
  author: string
  title: string
  source_branch: string
  target_branch: string
  status: string
  labels: string[]
  lines_added: number
  lines_deleted: number
  ai_label: string
  ai_ratio: number
  token_cost: number
  attribution_status?: 'not_run' | 'clear' | 'ambiguous' | 'failed'
  attribution_confidence?: 'high' | 'medium' | 'low' | null
  primary_token_count?: number
  primary_token_cost?: number
  usage_input_tokens?: number
  usage_output_tokens?: number
  usage_cached_input_tokens?: number
  usage_reasoning_tokens?: number
  usage_credit_usage?: number
  usage_request_count?: number
  usage_commit_count?: number
  usage_refreshed_at?: string | null
  usage_status?: UsageStatus
  usage_status_reason?: string
  usage_status_checked_at?: string | null
  commit_freshness?: CommitFreshness[]
  metadata_summary?: Record<string, any>
  last_attributed_at?: string | null
  edges?: {
    last_attribution_run?: PRAttributionRun | null
    pr_commit_usage_snapshots?: PRCommitUsageSnapshot[] | null
  }
  cycle_time_hours: number
  merged_at: string | null
  created_at: string
}

export interface PRListSummary {
  total: number
  with_usage: number
  pending_upload: number
  no_checkpoint: number
  refresh_failed: number
}

export interface PRCommitUsageSnapshot {
  id?: number
  commit_sha: string
  commit_checkpoint_id?: number | null
  captured_at?: string | null
  input_tokens: number
  output_tokens: number
  cached_input_tokens: number
  reasoning_tokens: number
  credit_usage: number
  request_count: number
  sort_order?: number
}

export interface PRAttributionRun {
  id?: number
  result_classification?: string
  matched_commit_shas?: string[]
  matched_session_ids?: string[]
  primary_usage_summary?: Record<string, any>
  metadata_summary?: Record<string, any>
  validation_summary?: Record<string, any>
}

export interface DashboardData {
  total_repos: number
  tracked_workflows: number
  total_ai_prs: number
}

export interface LoginRequest {
  username: string
  password: string
  source: string
}

export interface PagedResponse<T> {
  total: number
  page: number
  page_size: number
  items: T[]
}

export interface ApiResponse<T> {
  code: number
  message?: string
  data?: T
}

export interface BuildVersion {
  version: string
  commit: string
  build_time: string
}

export interface ReleaseInfo {
  version: string
  url: string
}

export interface SystemVersionStatus {
  version: BuildVersion
  check_enabled: boolean
  checked?: boolean
  check_error?: string
  update_available: boolean
  latest_release?: ReleaseInfo
}

export interface UserGroupCredentialState {
  state: 'missing' | 'existing_hidden'
  api_key_id?: number
  key?: string
  name?: string
  status?: string
  created_at?: string | null
  last_used_at?: string | null
}

/**
 * Upstream Group lifecycle as projected by the platform. `inactive` means the
 * user's subscription is still valid but the Relay operator has switched the
 * Group off: it is listed for transparency and cannot create or serve keys.
 */
export type UserGroupAvailability = 'active' | 'inactive'

export type UserProviderProtocol =
  | 'responses'
  | 'chat_completions'
  | 'messages'
  | 'generate_content'
  | 'antigravity_generate_content'

export interface UserGroupCredentialSummary {
  group_id: string
  group_name: string
  platform: string
  supported_protocols: UserProviderProtocol[]
  recommended_protocol: UserProviderProtocol
  availability?: UserGroupAvailability
  credential: UserGroupCredentialState
}

export interface UserProviderSummary {
  id: number
  name: string
  display_name: string
  base_url: string
  default_model: string
  is_primary: boolean
  groups: UserGroupCredentialSummary[]
}

export interface UserProvidersResponse {
  providers: UserProviderSummary[]
  message?: string
}

export interface UserProviderModel {
  id: string
  display_name?: string
}

export interface UserProviderModelsResponse {
  models: UserProviderModel[]
  message?: string
}

export interface GroupCredentialMutationResult {
  api_key_id: number
  name: string
  status: string
  secret: string
}

export interface UserProviderTestRequest {
  platform: string
  group_id: string
  model: string
  protocol?: UserProviderProtocol
}

export interface UserProviderTestResult {
  success: boolean
  message: string
  response?: string
  relay_client_request_id?: string
}

export interface AdminUser {
  id: number
  username: string
  email: string
  role: string
  auth_source: string
  relay_user_id?: number | null
  relay_auth_password: string
  access_status?: AdminUserAccessStatus
  token_valid_after?: string | null
  relay_disabled_at?: string | null
  offboarding_status?: string
  department?: AdminUserDepartment | null
  created_at: string
  updated_at: string
}

export type AdminUserAccessStatus = 'configured' | 'disabled' | 'missing_credential'

export interface AdminUserDepartment {
  external_id: string
  name: string
  path?: string
  display_path?: string
}

export interface AdminUsersListResponse {
  items: AdminUser[]
  total: number
  page: number
  page_size: number
}

export interface AdminDirectoryDepartmentSummary {
  external_id: string
  parent_external_id?: string | null
  name: string
  path: string
  display_path: string
  depth: number
  child_count: number
  has_children: boolean
  member_count: number
  matched_user_count: number
  subtree_member_count: number
  subtree_matched_user_count: number
  representative_count: number
  matched_representative_count: number
}

export interface AdminDepartmentOption {
  external_id: string
  name: string
  display_path: string
}

export interface AdminDepartmentOptionsResponse {
  items: AdminDepartmentOption[]
  selected: AdminDepartmentOption | null
  total: number
  page: number
  page_size: number
}

export interface AdminDepartmentChildrenResponse {
  items: AdminDirectoryDepartmentSummary[]
  parent_department_id: string
  total: number
  page: number
  page_size: number
}

export interface AdminLegacyDirectoryDepartmentSummary extends Omit<AdminDirectoryDepartmentSummary, 'has_children'> {
  has_children?: boolean
}

export interface AdminUserDepartmentsResponse {
  items: AdminLegacyDirectoryDepartmentSummary[]
}

export interface AdminRelayPasswordRevealResponse {
  password: string
}

export interface AdminCreateOrgAccountRequest {
  username: string
  password: string
}

export interface AdminCreateOrgAccountResponse {
  user_id: number
  relay_user_id: number
  username: string
}

export interface AdminDisableUserAccessRequest {
  confirm_email: string
}

export interface AdminDisableUserAccessResponse {
  status: 'disabled'
  relay_user_id: number
  relay_disabled_at: string
}

export interface AdminAssignableSubscriptionGroup {
  group_id: string
  group_name: string
  platform: string
  subscription_type: string
}

export interface AdminAssignableSubscriptionProvider {
  id: number
  name: string
  display_name: string
  groups: AdminAssignableSubscriptionGroup[]
}

export interface AdminSubscriptionOptionsResponse {
  providers: AdminAssignableSubscriptionProvider[]
}

export interface DirectorySource {
  id: number
  name: string
  description: string
  scope: 'full_company'
  enabled: boolean
  dsl: string
  schedule_enabled: boolean
  schedule_interval: 'hourly' | 'daily' | 'weekly'
  schedule_timezone: string
  last_successful_run_id?: number | null
  last_run_id?: number | null
  created_at?: string
  updated_at?: string
}

export interface DirectorySourceRequest {
  name: string
  description: string
  scope: 'full_company'
  enabled: boolean
  dsl: string
  schedule_enabled: boolean
  schedule_interval: 'hourly' | 'daily' | 'weekly'
  schedule_timezone: string
}

export interface DirectorySourceListResponse {
  items: DirectorySource[]
}

export interface DirectoryValidationIssue {
  path: string
  message: string
}

export interface DirectoryValidationResponse {
  valid: boolean
  issues: DirectoryValidationIssue[]
}

export interface DirectorySyncWarning {
  code: string
  message?: string
  step_id?: string
}

export interface DirectoryRunSummary {
  id: number
  source_id: number
  mode: 'validate' | 'preview' | 'apply'
  trigger: 'manual' | 'schedule'
  status: 'queued' | 'running' | 'completed' | 'completed_with_warnings' | 'failed'
  phase: 'validating' | 'executing' | 'normalizing' | 'applying' | 'completed' | 'failed'
  started_at: string | null
  completed_at: string | null
  http_request_count: number
  department_count: number
  member_count: number
  invalid_member_count: number
  warning_count: number
}

export interface DirectorySyncRun
  extends Omit<DirectoryRunSummary,
    | 'started_at'
    | 'completed_at'
    | 'http_request_count'
    | 'department_count'
    | 'member_count'
    | 'invalid_member_count'
    | 'warning_count'> {
  started_at?: string | null
  completed_at?: string | null
  http_request_count?: number
  department_count?: number
  member_count?: number
  invalid_member_count?: number
  warning_count?: number
  warnings?: DirectorySyncWarning[]
  summary?: Record<string, unknown>
  preview_diff?: Record<string, unknown>
  error_message?: string | null
  created_at?: string
  updated_at?: string
}

export interface DirectoryRunPage {
  items: DirectoryRunSummary[]
  total: number
  page: number
  page_size: number
  latest_active_run: DirectoryRunSummary | null
}

export interface DirectoryDepartment {
  id: number
  source_id: number
  external_id: string
  parent_external_id?: string | null
  name: string
  path?: string
  display_path?: string
}

export interface DirectoryMember {
  id: number
  source_id: number
  email_normalized: string
  display_name?: string
  department_external_id?: string
  department_external_ids?: string[]
  status?: string
  matched_user_id?: number | null
}

export interface DirectoryOffboardingCandidate {
  user_id: number
  username: string
  email: string
  auth_source: string
  relay_user_id: number
  reason: string
  directory_run_id: number
  directory_run_at?: string | null
  token_valid_after?: string | null
  offboarding_status?: string
}

export interface DirectoryOffboardingCandidateListResponse {
  items: DirectoryOffboardingCandidate[]
  page: number
  page_size: number
  total: number
}

export interface DirectoryOffboardingWhitelistEntry {
  user_id: number
  username: string
  email: string
  auth_source: string
  relay_user_id: number
  reason: string
  added_by_user_id: number
  created_at: string
  in_directory: boolean
}

export interface DirectoryOffboardingWhitelistListResponse {
  items: DirectoryOffboardingWhitelistEntry[]
  page: number
  page_size: number
  total: number
}

export interface DirectoryOffboardingAction {
  id: number
  source_id: number
  user_id: number
  relay_user_id: number
  status: 'running' | 'succeeded' | 'failed' | 'partial_failed' | 'superseded'
  trigger?: 'manual' | 'automatic'
  reason: string
  restored_at?: string | null
  restored_by_user_id?: number | null
}

export interface DirectoryOffboardingDisabledEntry {
  action_id: number
  user_id: number
  username: string
  email: string
  auth_source: string
  relay_user_id: number
  source_id: number
  trigger: 'manual' | 'automatic'
  performed_by_user_id: number
  disabled_at?: string | null
  restored_at?: string | null
}

export interface DirectoryOffboardingDisabledListResponse {
  items: DirectoryOffboardingDisabledEntry[]
  page: number
  page_size: number
  total: number
}

export interface AdminAssignSubscriptionRequest {
  provider_id: number
  group_id: string
  validity_days: number
}

export interface AdminAssignSubscriptionResponse {
  status: string
  provider_id: number
  group_id: string
  relay_user_id: number
}

export type AdminSubscriptionManageScope = 'selected' | 'current_filter' | 'all_mapped'
export type AdminSubscriptionManageOperation = 'add' | 'extend' | 'remove' | 'reset_quota'

export interface AdminManageSubscriptionsRequest {
  scope: AdminSubscriptionManageScope
  user_ids?: number[]
  filters?: {
    q?: string
    department_id?: string
    access_status?: string
  }
  operation: AdminSubscriptionManageOperation
  provider_id: number
  group_id: string
  validity_days?: number
  days?: number
}

export interface AdminSubscriptionTarget {
  user_id: number
  username?: string
  email?: string
  relay_user_id?: number | null
}

export interface AdminSubscriptionJobPreview {
  targets: (AdminSubscriptionTarget & { missing?: boolean })[]
  revision: string
}

export interface AdminManageSubscriptionsResultRow extends AdminSubscriptionTarget {
  status: 'success' | 'skipped' | 'failed'
  message?: string
}

export interface AdminManageSubscriptionsResponse {
  status: string
  scope: AdminSubscriptionManageScope
  operation: AdminSubscriptionManageOperation
  provider_id: number
  group_id: string
  total_count: number
  success_count: number
  skipped_count: number
  failed_count: number
  results: AdminManageSubscriptionsResultRow[]
}

export type AdminSubscriptionJobStatus = 'queued' | 'running' | 'completed' | 'failed' | 'abandoned'
export type AdminSubscriptionJobPhase = 'queued' | 'resolving_targets' | 'processing' | 'completed' | 'failed'

export interface AdminSubscriptionJob {
  id: number
  status: AdminSubscriptionJobStatus
  phase: AdminSubscriptionJobPhase
  scope: AdminSubscriptionManageScope
  operation: AdminSubscriptionManageOperation
  provider_id: number
  group_id: string
  validity_days?: number
  days?: number
  filter_query?: string
  target_user_ids?: number[]
  requested_user_ids?: number[]
  total_count: number
  processed_count: number
  success_count: number
  skipped_count: number
  failed_count: number
  results: AdminManageSubscriptionsResultRow[]
  last_error?: string | null
  started_at?: string | null
  completed_at?: string | null
  created_at?: string
  updated_at?: string
}

export interface UserUsageDashboardParams {
  start_date?: string
  end_date?: string
  granularity?: 'day' | 'hour'
  timezone?: string
}

export interface UserUsageDashboardRange {
  start_date: string
  end_date: string
  granularity: 'day' | 'hour' | string
  timezone?: string
}

export interface UserUsageDashboardStats {
  total_requests: number
  total_input_tokens: number
  total_output_tokens: number
  total_cache_creation_tokens: number
  total_cache_read_tokens: number
  total_tokens: number
  total_cost: number
  total_actual_cost: number
  today_requests: number
  today_input_tokens: number
  today_output_tokens: number
  today_cache_creation_tokens: number
  today_cache_read_tokens: number
  today_tokens: number
  today_cost: number
  today_actual_cost: number
  average_duration_ms: number
  rpm: number
  tpm: number
}

export interface UserUsageTrendPoint {
  date: string
  requests: number
  input_tokens: number
  output_tokens: number
  cache_creation_tokens: number
  cache_read_tokens: number
  total_tokens: number
  cost: number
  actual_cost: number
}

export interface UserUsageModelStat {
  model: string
  requests: number
  input_tokens: number
  output_tokens: number
  cache_creation_tokens: number
  cache_read_tokens: number
  total_tokens: number
  cost: number
  actual_cost: number
}

export interface UserUsageGroupQuotaItem {
  group_id: string
  group_name: string
  platform: string
  used_amount?: number | null
  quota_amount?: number | null
  is_unlimited: boolean
  quota_source?: string
  reset_at?: string | null
  range_used_amount?: number | null
  window_start?: string | null
}

export interface UserUsageGroupQuotaState {
  status: 'ok' | 'empty' | 'unavailable' | string
  unit_label?: string
  message?: string
  groups: UserUsageGroupQuotaItem[]
}

export interface UserUsageFreshness {
  as_of: string
  fresh_until: string
  stale_until: string
  cache_status: 'miss' | 'fresh' | 'stale' | string
  source_status: 'ok' | 'error' | string
}

export interface UserQuotaFreshness {
  as_of: string | null
  cache_status: 'uncached' | string
  source_status: 'ok' | 'error' | string
}

export type UsageStatsScope = 'recent' | 'all'

export interface UserRecentStats {
  requests: number
  duration_samples: number
  average_duration_ms: number | null
  rpm: number
  tpm: number
}

export interface PreviousUsageAverage {
  average_duration_ms: number
  as_of: string
}

export interface UserUsageHistorySnapshot extends PreviousUsageAverage {
  rpm: number
  tpm: number
  rates_as_of: string
}

export interface UserUsageStatsResponse<T = UserUsageDashboardStats> {
  snapshot?: UserUsageHistorySnapshot
  previous?: PreviousUsageAverage
  pending?: boolean
  stats: T | null
  available: boolean
  error?: string
  as_of?: string | null
  cache_status?: string
}

export interface UserUsageGroupQuotaResponse {
  group_quotas: UserUsageGroupQuotaState
  quota_freshness: UserQuotaFreshness
}

export interface UserUsageGroupPoolUsageAccount {
  id: number
  name: string
  plan_type?: string
  /** Live per-account concurrency, shared by everyone in the pool. */
  concurrency?: AccountLiveConcurrency | null
  concurrency_unavailable?: boolean
}

export interface UserUsageGroupPoolUsageItem {
  group_id: string
  status: 'ok' | 'partial' | string
  average_weekly_utilization: number
  valid_oauth_accounts: number
  total_active_oauth_accounts: number
  next_reset_at?: string | null
  as_of?: string | null
  /** Mapped pools only: the upstream accounts behind the pool, priority order. */
  accounts?: UserUsageGroupPoolUsageAccount[]
  /** Mapped pools only: users observed in the pool, sorted by email. */
  members?: string[]
  /** The group's Ops Monitoring overview subset, copied verbatim. */
  group_ops?: GroupOpsSummary | null
}

export interface UserUsageGroupPoolUsageState {
  status: 'ok' | 'empty' | 'unavailable' | string
  message?: string
  groups: UserUsageGroupPoolUsageItem[]
  /** The caller's own live concurrency for the whole pool response. */
  user_concurrency?: AccountLiveConcurrency | null
  user_concurrency_unavailable?: boolean
}

export interface UserPoolUsageFreshness {
  live_pending?: boolean
  details_deferred?: boolean
  as_of: string | null
  cache_status: 'uncached' | string
  source_status: 'ok' | 'error' | string
}

export interface UserUsageGroupPoolUsageResponse {
  group_pool_usage: UserUsageGroupPoolUsageState
  pool_usage_freshness: UserPoolUsageFreshness
}

export interface UserUsageDashboardSnapshot {
  section_errors?: Partial<Record<'trend' | 'models' | 'stats', string>>
  configured: boolean
  range: UserUsageDashboardRange
  stats: UserUsageDashboardStats | null
  trend: UserUsageTrendPoint[]
  models: UserUsageModelStat[]
  usage_freshness?: UserUsageFreshness
  group_quotas?: UserUsageGroupQuotaState
  quota_freshness?: UserQuotaFreshness
}

export interface TeamUsageDepartment {
  external_id: string
  name: string
  display_path: string
  subtree_member_count: number
  matched_user_count: number
}

export interface TeamUsageSubject {
  subject_type: 'self' | 'member' | string
  user_id: number
  directory_member_external_id?: string
  display_name: string
  email: string
  department_external_id?: string
  department_external_ids?: string[]
  department_display_path?: string
  relay_user_id?: number | null
  selectable: boolean
}

export interface SubjectSubscriptionGroup {
  group_id: string
  group_name: string
  platform: string
  subscription_status: string
  group_default_multiplier?: number | null
  system_default_multiplier: number
  inherited_default_multiplier: number
  user_multiplier?: number | null
  effective_multiplier: number | null
  multiplier_source: 'user' | 'group' | 'system' | 'unknown'
  multiplier_metadata_status?: 'ok' | 'unavailable'
  multiplier_metadata_message?: string | null
  daily_limit_usd?: number | null
  weekly_limit_usd?: number | null
  monthly_limit_usd?: number | null
  daily_effective_allowance_usd?: number | null
  weekly_effective_allowance_usd?: number | null
  monthly_effective_allowance_usd?: number | null
  daily_effective_allowance_unlimited?: boolean
  weekly_effective_allowance_unlimited?: boolean
  monthly_effective_allowance_unlimited?: boolean
  daily_display_used_usd: number
  weekly_display_used_usd: number
  monthly_display_used_usd: number
  daily_usage_usd: number
  weekly_usage_usd: number
  monthly_usage_usd: number
  usage_value_basis: 'raw_actual_cost' | 'normalized_display_cost' | string
  quota_window_basis: string
  editable: boolean
  editable_reason?: string | null
}

export interface SelectedSubjectUsageSnapshot extends UserUsageDashboardSnapshot {
  subject: TeamUsageSubject
  subject_subscription_groups: SubjectSubscriptionGroup[]
}

export interface TeamOverviewWindow {
  start_date: string
  end_date: string
  granularity: string
  today: string
  rolling_days: number
  timezone: string
}

export interface TeamOverviewSummary {
  unavailable: boolean
  unavailable_reason?: string | null
  member_count: number
  relay_member_count: number
  range_actual_cost?: number | null
  range_total_tokens?: number | null
  today_actual_cost?: number | null
  total_actual_cost?: number | null
  unit_label: string
}

export interface TeamUsageSnapshotFreshness {
  as_of: string
  fresh_until: string
  stale_until: string
  cache_status: 'miss' | 'fresh' | 'stale' | string
  source_status: 'ok' | 'error' | string
}

export interface TeamUsageSummaryResponse extends TeamUsageSnapshotFreshness {
  scope_version: string
  request_id: string
  window: TeamOverviewWindow
  summary: TeamOverviewSummary
}

export interface TeamOverviewMember {
  rank?: number
  subject_type?: string
  user_id: number
  directory_member_external_id?: string
  display_name: string
  email: string
  department_external_id?: string
  department_external_ids?: string[]
  department_display_path: string
  relay_user_id?: number | null
  range_actual_cost: number
  range_cost_unavailable?: boolean
  today_actual_cost: number
  total_actual_cost: number
  total_tokens?: number | null
  subscription_count?: number | null
  selectable: boolean
}

export interface TeamUsageTrendPoint {
  date: string
  actual_cost: number
  total_tokens?: number | null
}

export interface TeamMemberTrendSeries {
  user_id: number
  directory_member_external_id?: string
  display_name: string
  rank: number
  unavailable: boolean
  unavailable_reason?: string | null
  points: TeamUsageTrendPoint[]
}

export interface TeamMemberTrendState {
  unit_label: string
  rank_basis: string
  unavailable: boolean
  unavailable_reason?: string | null
  series: TeamMemberTrendSeries[]
}

export interface TeamDepartmentTrendSeries {
  series_type: 'team_total' | 'department' | string
  department_external_id?: string
  display_name: string
  rank?: number
  unavailable: boolean
  unavailable_reason?: string | null
  points: TeamUsageTrendPoint[]
}

export interface TeamDepartmentTrendState {
  unit_label: string
  unavailable: boolean
  unavailable_reason?: string | null
  comparison_total_count: number
  comparison_truncated: boolean
  series: TeamDepartmentTrendSeries[]
}

export interface TeamUsageTrendResponse extends TeamUsageSnapshotFreshness {
  scope_version: string
  request_id: string
  window: TeamOverviewWindow
  top_members: TeamOverviewMember[]
  top_member_trend: TeamMemberTrendState
  department_trend: TeamDepartmentTrendState
}

export interface TeamUsageMembersResponse extends TeamUsageSnapshotFreshness {
  scope_version: string
  request_id: string
  window: TeamOverviewWindow
  items: TeamOverviewMember[]
  total_count: number
  next_cursor?: string
}

export interface TeamUsageOrganizationDepartment {
  department_external_id: string
  parent_external_id?: string | null
  name: string
  display_path: string
  depth: number
  child_count: number
  has_children: boolean
  direct_member_count: number
  aggregate_member_count: number
  connected_member_count: number
  range_actual_cost: number
  range_cost_unavailable?: boolean
  range_total_tokens?: number | null
}

export interface TeamUsageOrganizationResponse extends TeamUsageSnapshotFreshness {
  scope_version: string
  request_id: string
  window: TeamOverviewWindow
  parent_department_external_id: string | null
  departments: TeamUsageOrganizationDepartment[]
  members: TeamOverviewMember[]
  next_department_cursor?: string
  next_member_cursor?: string
}

export interface TeamUsageScopeResponse {
  is_representative: boolean
  departments: TeamUsageDepartment[]
}

export interface ListTeamUsageSubjectsResponse {
  page: number
  page_size: number
  total: number
  subjects: TeamUsageSubject[]
}

export interface TeamUsageOverviewParams {
  start_date?: string
  end_date?: string
  granularity?: 'day' | 'hour'
  timezone?: string
}

export interface TeamUsageMembersParams extends TeamUsageOverviewParams {
  cursor?: string
  limit?: number
}

export interface TeamUsageOrganizationParams extends TeamUsageOverviewParams {
  parent_department_external_id?: string
  department_cursor?: string
  department_limit?: number
  member_cursor?: string
  member_limit?: number
}

export interface TeamUsageAuditParams {
  page?: number
  page_size?: number
  target_user_id?: number
}

export interface TeamUsageAuditRecord {
  id: number
  actor_user_id: number
  target_user_id?: number | null
  target_display_name?: string
  target_email?: string
  group_id: string
  group_name: string
  action: string
  status: string
  old_multiplier?: number | null
  new_multiplier?: number | null
  changed: boolean
  rejection_reason?: string | null
  reason: string
  error_message?: string
  request_metadata?: Record<string, unknown> | null
  created_at: string
  updated_at: string
}

export interface GetTeamUsageAuditResponse {
  items: TeamUsageAuditRecord[]
  page: number
  page_size: number
  total: number
}

export interface UpdateTeamUsageRateMultiplierRequest {
  mode: 'set' | 'reset'
  rate_multiplier?: number
  reason?: string
}

export interface UpdateTeamUsageRateMultiplierResponse {
  status: string
  audit_id: number
  group_id: string
  old_multiplier?: number | null
  old_multiplier_source: string
  new_multiplier?: number | null
  new_multiplier_source: string
  changed: boolean
  old_effective_monthly_allowance_usd?: number | null
  new_effective_monthly_allowance_usd?: number | null
}

export type QuotaResetStatus =
  | 'pending'
  | 'approved_resetting'
  | 'approved_reset_succeeded'
  | 'approved_reset_failed'
  | 'rejected'
  | 'cancelled'

export interface QuotaResetOwnerGuide {
  enabled: boolean
  unavailable?: boolean
  owners: {
    name: string
    self: boolean
    credits: 'available' | 'none' | 'unknown'
  }[] | null
}

export interface QuotaResetOptionGroup {
  group_id: string
  group_name: string
  platform: string
  daily_usage_usd: number | null
  weekly_usage_usd: number | null
  monthly_usage_usd: number | null
  daily_limit_usd?: number | null
  weekly_limit_usd?: number | null
  monthly_limit_usd?: number | null
  owner_reset?: QuotaResetOwnerGuide
}

export interface QuotaResetOptionsResponse {
  provider_id: number
  groups: QuotaResetOptionGroup[]
}

export interface QuotaResetDepartmentPathNode {
  external_id: string
  display_path: string
}

export interface QuotaResetDepartmentPathEvidence {
  start_department_external_id: string
  path: QuotaResetDepartmentPathNode[]
  matched_department_external_id?: string
  matched_approver_user_ids?: number[]
  resolution: 'matched' | 'no_config_found'
}

export interface QuotaResetRequestEvent {
  id: number
  request_id: number
  actor_user_id?: number | null
  event_type: string
  metadata?: Record<string, unknown>
  error_message?: string
  created_at: string
}

export type QuotaResetWorkflowStepStatus = 'queued' | 'active' | 'approved' | 'satisfied_by_prior_approval' | 'rejected'
export interface QuotaResetWorkflowDecision {
  actor_user_id: number
  actor_display_name: string
  comment: string
  decided_at: string
}
export interface QuotaResetWorkflowStep {
  step_number: number
  label: string
  admin_fallback: boolean
  status: QuotaResetWorkflowStepStatus
  decision?: QuotaResetWorkflowDecision | null
  satisfied_by_step_number?: number | null
}
export interface QuotaResetRequestSummary {
  id: number
  requester_user_id: number
  requester_display_name?: string
  requester_email?: string
  provider_id: number
  group_id: string
  group_name: string
  group_platform: string
  reason: string
  status: QuotaResetStatus
  workflow_version?: number
  current_step?: number
  workflow_steps?: QuotaResetWorkflowStep[]
  resolved_approver_user_ids: number[]
  matched_department_paths?: QuotaResetDepartmentPathEvidence[]
  approved_by_user_id?: number | null
  rejected_by_user_id?: number | null
  decision_reason?: string
  reset_error?: string
  created_at: string
  updated_at: string
  events?: QuotaResetRequestEvent[]
}

export interface QuotaResetRequestListResponse {
  items: QuotaResetRequestSummary[]
  page: number
  page_size: number
  total: number
}

export interface QuotaResetApproverConfig {
  id: number
  directory_source_id: number
  department_external_id: string
  department_display_path: string
  approver_user_id: number
  approver_username: string
  approver_email: string
  enabled: boolean
  created_at: string
  updated_at: string
}

export interface QuotaResetApproverConfigInput {
  department_external_id: string
  department_display_path: string
  approver_user_id: number
  enabled: boolean
}

export interface QuotaResetApproverConfigListResponse {
  current_directory_source_id?: number | null
  items: QuotaResetApproverConfig[]
}

export interface QuotaResetApproverCandidate {
  user_id: number
  username: string
  email: string
  display_name: string
  directory_member_external_id: string
  representative: boolean
}

export interface QuotaResetUnmatchedApproverRepresentative {
  directory_member_external_id: string
  display_name?: string
  email?: string
}

export interface QuotaResetApproverCandidateListResponse {
  items: QuotaResetApproverCandidate[]
  unmatched_representatives?: QuotaResetUnmatchedApproverRepresentative[]
}

export interface QuotaResetNotificationSettings {
  enabled: boolean
  channel: 'generic_webhook' | 'wecom_group_robot'
  url: string
  auth_type: 'none' | 'bearer_token'
  credential_id?: number | null
  updated_at?: string
}

export interface WorkItemCounts {
  ai_access_pending?: boolean
  ai_access_unavailable?: boolean
  quota_reset_approval_count: number
  quota_reset_admin_count: number
  ai_access_setup_count: number
  offboarding_count: number
  total_count: number
}

export interface OwnerAccountUsageWindow {
  utilization_percent: number | null
  resets_at: string | null
  requests: number | null
  tokens: number | null
  api_cost_usd: number | null
  standard_cost_usd: number | null
  user_cost_usd: number | null
}

export interface OwnerAccountUsage {
  five_hour: OwnerAccountUsageWindow
  seven_day: OwnerAccountUsageWindow
  observed_at: string | null
}

export interface OwnerAccountQuota {
  reset_credits_remaining: number
  reset_credits_unknown?: boolean
  reset_credit_expiries: string[]
  codex_credits_unlimited: boolean
  codex_credits_balance: number | null
  auto_reset_credit: boolean
  observed_at: string | null
}

export interface OwnerAccountReferral {
  eligible: boolean
  program_id: string | null
  program_name: string | null
  remaining_invites: number
  consent_required: boolean | null
  observed_at: string | null
}

/** The display subset of one Sub2API group's ops overview, copied verbatim. */
export interface GroupOpsSummary {
  group_id: number
  /** Sub2API's own composite group score (0-100), same as Ops Monitoring. */
  health_score?: number | null
  upstream_error_rate?: number | null
  error_rate?: number | null
  sla?: number | null
  request_count_sla?: number | null
  ttft_p99_ms?: number | null
}

export interface OwnerAccountHealthItem {
  account_id: number
  /** The account's primary group; the score is group-scoped, not per account. */
  group_id: number
  /** Absent when the group ops read failed or timed out. */
  group_ops?: GroupOpsSummary | null
}

/** One Sub2API live concurrency row, copied verbatim. */
export interface LiveConcurrency {
  current_in_use?: number | null
  max_capacity?: number | null
  load_percentage?: number | null
  waiting_in_queue?: number | null
}

export interface AccountLiveConcurrency extends LiveConcurrency {
  account_id?: number
  user_id?: number
}

export interface OwnerAccountHealthItem {
  account_id: number
  /** The account's primary group; the score is group-scoped, not per account. */
  group_id: number
  /** Absent when the group ops read failed or timed out. */
  group_ops?: GroupOpsSummary | null
}

/** One Sub2API live concurrency row, copied verbatim. */
export interface LiveConcurrency {
  current_in_use?: number | null
  max_capacity?: number | null
  load_percentage?: number | null
  waiting_in_queue?: number | null
}

export interface OwnerUserConcurrency extends LiveConcurrency {
  user_id: number
}

export interface OwnerAccountConcurrency extends LiveConcurrency {
  account_id: number
}

export interface OwnerAccountConcurrencyParams {
  account_ids: number[]
}

export interface OwnerAccountConcurrencyResponse {
  /** The caller's own concurrency; null when the caller has no Relay identity. */
  user: OwnerUserConcurrency | null
  /** Keyed by upstream account id; only owned accounts appear. */
  accounts: Record<string, OwnerAccountConcurrency>
  user_unavailable: boolean
  accounts_unavailable: boolean
}

export interface OwnerAccountHealthBatchParams {
  account_ids: number[]
}

export interface OwnerAccountHealthBatchResponse {
  window: string
  items: OwnerAccountHealthItem[]
  errors: OwnerAccountUsageError[]
}

export interface OwnerAccountHealth {
  schedulable: boolean
  reauth_required: boolean
  banned: boolean
  forbidden: boolean
  rate_limit_reset_at: string | null
}

export type OwnerAccountMutationAction = 'reset_credit' | 'send_invitation'

export interface OwnerAccountBlockedAction {
  action: OwnerAccountMutationAction
  reason: string
  operation_id?: number | null
}

export interface OwnerAccount {
  id: number
  name: string
  email: string | null
  platform: string
  type: string
  status: string
  group_names: string[]
  quota: OwnerAccountQuota | null
  referral: OwnerAccountReferral | null
  health: OwnerAccountHealth
  blocked_actions?: OwnerAccountBlockedAction[]
  refresh_cooldown_until?: string | null
}

export interface OwnerAccountScopeResponse {
  account_count: number
  mutations_enabled: boolean
  /** Staging only: an admin may sign in as another owner. */
  impersonation_enabled?: boolean
}

export interface OwnerAccountListResponse extends PagedResponse<OwnerAccount> {
  mutations_enabled: boolean
  /** Staging only: an admin may sign in as another owner. */
  impersonation_enabled?: boolean
}

export interface OwnerAccountImpersonationRequest {
  email: string
}

export interface OwnerAccountImpersonationResponse {
  token: string
  refresh_token?: string | null
  expires_in?: number
  user: User
}

export interface OwnerAccountUsageItem {
  account_id: number
  usage: OwnerAccountUsage
}

export interface OwnerAccountUsageError {
  account_id: number
  code: string
}

export interface OwnerAccountUsageBatchResponse {
  items: OwnerAccountUsageItem[]
  errors: OwnerAccountUsageError[]
}

export interface OwnerAccountUsageBatchParams {
  account_ids: number[]
  force?: boolean
}

export interface OwnerAccountUsageResponse {
  account_id: number
  usage: OwnerAccountUsage
}

export interface OwnerAccountQuotaResponse {
  account_id: number
  quota: OwnerAccountQuota
}

export interface OwnerAccountReferralResponse {
  account_id: number
  referral: OwnerAccountReferral
}

export interface OwnerAccountMutationRequest {
  confirm: boolean
  reason?: string
}

export interface OwnerAccountInvitationRequest {
  email: string
  program_id: string | null
  consent: boolean
  reason?: string
}

export interface OwnerAccountOperationAccepted {
  operation_id: number
}

export type OwnerAccountOperationAction =
  | 'refresh_quota'
  | 'refresh_referral'
  | 'reset_credit'
  | 'send_invitation'

export type OwnerAccountOperationStatus = 'running' | 'succeeded' | 'failed' | 'unknown'

export interface OwnerAccountOperationResult {
  windows_reset?: number
  sent?: boolean
}

export interface OwnerAccountOperation {
  id: number
  account_id: number
  action: OwnerAccountOperationAction
  status: OwnerAccountOperationStatus
  error_code?: string | null
  warning_code?: string | null
  invite_email?: string | null
  reason?: string | null
  result?: OwnerAccountOperationResult | null
  started_at: string
  finished_at?: string | null
  created_at?: string
}

export interface TeamAccountKey {
  id: number
  relay_api_key_id: number
  relay_group_id: number
  name: string
  secret_preview: string
  status: string
  created_at: string
  revoked_at?: string
}

export interface TeamAccountManager {
  user_id: number
  username: string
  email: string
  role: 'owner' | 'manager' | string
}

export interface TeamAccountSummary {
  id: number
  name: string
  department_external_id: string
  department_display_path: string
  department_missing?: boolean
  owner_disabled?: boolean
  relay_username: string
  relay_user_id: number
  owner_user_id: number
  owner_username?: string
  owner_email?: string
  status: string
  created_at: string
}

export interface TeamAccountAvailableGroup {
  id: number
  name: string
  platform: string
}

export interface TeamAccountDetail extends TeamAccountSummary {
  keys: TeamAccountKey[]
  managers: TeamAccountManager[]
  available_groups?: TeamAccountAvailableGroup[]
}

export interface TeamAccountUsage {
  total_tokens: number
  total_cost: number
  days: { date: string; tokens: number; cost: number }[]
  keys: { id: number; name: string; relay_group_id: number; tokens: number; cost: number }[]
}

export interface TeamAccountEvent {
  id: number
  action: string
  actor_user_id: number | null
  actor_username?: string
  actor_email?: string
  payload: Record<string, unknown>
  created_at: string
}

export interface TeamAccountListResponse {
  items: TeamAccountSummary[]
}

export interface TeamAccountEventListResponse {
  items: TeamAccountEvent[]
}

export interface TeamAccountGroupOption {
  id: number
  name: string
  platform: string
}

export interface TeamAccountGroupOptions {
  groups: TeamAccountGroupOption[]
  default_group_ids: number[]
  grantable_group_ids: number[]
  owner_group_ids: number[]
}

export interface TeamAccountCredentials {
  username: string
  email: string
  password: string
}

export interface TeamAccountKeyCreationResponse {
  key: TeamAccountKey
  secret: string
}

export interface TeamAccountUsageParams {
  from?: string
  to?: string
}

export interface TeamAccountCreateRequest {
  /** Omitted for representative creates: the server generates the name. */
  name?: string
  department_external_id?: string
  additional_group_ids?: number[]
}

export interface AdminTeamAccountCreateRequest extends TeamAccountCreateRequest {
  owner_user_id: number
}

export interface TeamAccountKeyCreateRequest {
  relay_group_id: number
  name: string
}

export interface TeamAccountTransferRequest {
  new_owner_user_id: number
}

export interface TeamAccountDepartmentGroupRequest {
  department_external_id: string
  relay_provider_id: number
  relay_group_id: number
}

export type TeamAccountStatus = 'active' | 'suspended' | 'orphaned'

export interface TeamAccountStatusRequest {
  status: TeamAccountStatus
}

export interface TeamAccountKeyRevokeResponse {
  revoked: boolean
}

export interface TeamAccountManagerAddResponse {
  added: boolean
}

export interface TeamAccountManagerRemoveResponse {
  removed: boolean
}

export interface TeamAccountTransferResponse {
  transferred: boolean
}

export interface TeamAccountStatusResponse {
  status: string
}

export interface TeamAccountDepartmentGroupMutationResponse {
  mapped?: boolean
  deleted?: boolean
}
