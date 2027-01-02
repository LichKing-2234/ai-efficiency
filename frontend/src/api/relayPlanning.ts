import client from './client'
import type { ApiResponse } from '@/types'

export interface RelayPlanningCandidateDepartment {
  external_id: string
  name: string
  display_path: string
}

export interface RelayPlanningCandidate {
  user_id: number
  relay_user_id: number
  username: string
  email: string
  department?: RelayPlanningCandidateDepartment
  range_cost: number
  week_cost?: number
  range_tokens: number
  usage_known: boolean
  range_requests: number
  peak_hour_requests?: number | null
  rpm_peak?: number | null
  global_token_rank: number
  current_group_ids?: number[]
  migratable_key_count: number
  source_member: boolean
  source_group_id?: number
  can_add: boolean
  selected: boolean
  eligible: boolean
	can_retain: boolean
	disposition: 'retained' | 'target_only' | 'migration' | 'available' | 'excluded'
  warnings?: string[]
}

export interface RelayPlanningAssignment {
  index: number
  total_cost: number
  /** Sum of the assigned candidates' advisory peak RPM; members without peak data are excluded. */
  peak_rpm_sum: number
  user_ids: number[]
  target_group_id?: number
  target_unavailable?: boolean
  target_group_name?: string
	current_target_group_name?: string
	suggested_target_group_name?: string
	rename_selected?: boolean
	desired_accounts: RelayPlanningAccountIntent[]
	accounts: RelayPlanningAccount[]
}

export interface RelayPlanningUnmanagedMember {
  relay_user_id: number
  username: string
  email: string
  target_group_ids: number[]
  range_cost: number
  cost_unknown?: boolean
}

export interface RelayPlanningPlan {
  department_change?: {
    source_department_id: string
    department_id: string
    destination_id: number
    destination_revision?: number
    destination_group_ids?: number[]
    destination_assignments?: Record<string, number>
    blocker?: 'shared' | 'busy' | 'group' | 'drift' | 'unverified'
  }
  provider_id: number
  department_id: string
  department_name: string
  platform: string
  template_group_id: number
  template_group_name: string
  source_group_id: number
  source_group_name: string
  weekly_cost_target: number
  recommended_group_count: number
  group_count: number
  global_rank_omitted?: boolean
  candidates: RelayPlanningCandidate[]
  assignments: RelayPlanningAssignment[]
	template_accounts: RelayPlanningAccount[]
	unmanaged_members?: RelayPlanningUnmanagedMember[]
	target_summaries: RelayPlanningTargetSummary[]
	warnings?: string[]
	relationship_fingerprint: string
	/** Identifies every Relay write the plan makes; execution is refused when it no longer matches the reviewed preview. */
	effects_fingerprint?: string
	accounts_reviewed: boolean
	account_pool_blockers?: RelayPlanningAccountPoolBlocker[]
	generated_at: string
  mapping_id?: number
}

export interface RelayPlanningAccountPoolBlocker {
	index: number
	target_group_id?: number
	target_group_name?: string
	member_count: number
	reason: string
}

export interface RelayPlanningTargetSummary {
	index: number
	target_group_id?: number
	target_group_name: string
	rename?: { from_name: string; to_name: string }
	accounts: Array<{ account_id: number; action: 'add' | 'remove' | 'reorder'; old_priority?: number; new_priority?: number }>
	members: Array<{ user_id?: number; relay_user_id?: number; action: 'add' | 'move' | 'remove'; additionally?: boolean; from_group_id?: number; to_group_id?: number }>
	subscriptions: Array<{ user_id?: number; relay_user_id: number; action: 'add' | 'remove'; group_id?: number }>
	api_keys: Array<{ user_id?: number; relay_user_id: number; action: 'move'; count: number; from_group_id?: number; to_group_id?: number }>
}

export interface MappingAlignmentIssue {
  kind: 'extra' | 'missing' | 'misplaced' | 'unmanaged' | 'group_unavailable' | 'mapping'
  group_ids: number[]
  user_id?: number
  message: string
}

export interface RelayPlanningMapping {
  id: number
  provider_id: number
  department_id: string
  department_name: string
  platform: string
  template_group_id: number
  template_group_name: string
  source_group_id: number
  source_group_name: string
  group_ids: number[]
  status: string
  weekly_cost_target: number
  member_assignments?: Record<string, number>
  shared_member_ids?: number[]
  unknown_subscription_member_ids?: number[]
  member_labels?: Record<string, { username?: string; email?: string }>
  member_sources?: Record<string, number>
	account_management_initialized: boolean
	desired_accounts: Record<string, RelayPlanningAccountIntent[]>
	account_pools: RelayPlanningTargetAccountPool[]
  operation_state?: Record<string, Record<string, string>>
  source_department_ids?: string[]
	baseline_revision?: number
	alignment?: 'aligned' | 'drifted' | 'operating' | 'unknown'
	alignment_differences?: string[]
	alignment_issues?: MappingAlignmentIssue[]
	active_operation?: RelayPlanningOperation
  department_suggestions?: Array<{ id: string; name: string }>
  warnings?: string[]
  updated_at: string
}

export interface RelayPlanningOperationStep {
	id: number
	step_key: string
	action: string
	relationship_type: string
	lifecycle: 'planned' | 'dispatched' | 'readback_verified' | 'failed' | 'blocked_external'
	reviewed_resource_ids: number[]
	resume_supported: boolean
	restore_supported: boolean
}

export interface RelayPlanningOperation {
	id: number
	lifecycle: 'applying' | 'interrupted' | 'resuming' | 'restoring' | 'applied' | 'restored' | 'blocked_external'
	supported_directions: Array<'resume' | 'restore'>
	affected_mapping_ids: number[]
	attempt_count: number
	steps: RelayPlanningOperationStep[]
	external_blocker?: { resource_type: string; resource_id: number; relationship: string }
}

export interface RelayPlanningRecoveryPreview {
	repair_items?: RelayMappingRepairItem[]
	repair_validity_days?: number
	operation: RelayPlanningOperation
	direction: 'resume' | 'restore'
	baseline_revisions: Record<string, number>
	relationship_fingerprint: string
	resume_only: boolean
	external_blocker?: { resource_type: string; resource_id: number; relationship: string }
	observed_facts: Array<Record<string, unknown>>
}

export interface RelayPlanningRecoveryResult {
	merged_mapping_id?: number
	merged_source_id?: number
	operation_id: number
	direction: 'resume' | 'restore'
	lifecycle: 'applied' | 'restored'
	attempt_id: number
}

export type RelayPlanningContainment =
	| { mode: 'none' }
	| { mode: 'resume_exact'; operation_key?: string }
	| { mode: 'manual_intervention'; reason: 'incomplete_identity' }

function operationEntryNeedsRetry(entry: Record<string, string>): boolean {
	return Boolean(entry.error || entry.status === 'failed' || entry.subscription === 'failed' || entry.source_removal === 'failed' || entry.api_keys?.includes(':failed:'))
}

export function relayPlanningHasLegacyRetry(mapping: RelayPlanningMapping): boolean {
	const state = mapping.operation_state ?? {}
	return state.operation?.status === 'needs_retry'
		|| Object.entries(state).some(([key, entry]) => key !== 'operation' && operationEntryNeedsRetry(entry))
}

export function relayPlanningContainment(mapping: RelayPlanningMapping): RelayPlanningContainment {
	if (mapping.status !== 'needs_retry') return { mode: 'none' }
	const state = mapping.operation_state ?? {}
	const operation = state.operation ?? {}
	const retryMembers = Object.entries(state).filter(([key, entry]) => key.startsWith('member:') && operationEntryNeedsRetry(entry))
	if (!operation.intent_hash || retryMembers.some(([, entry]) => !entry.step_identity)) {
		return { mode: 'manual_intervention', reason: 'incomplete_identity' }
	}
	return { mode: 'resume_exact', ...(operation.key ? { operation_key: operation.key } : {}) }
}

export interface RelayPlanningMappingRenewalPreview {
	mapping_id: number
	observed_at?: string
	provider_id: number
	platform: string
	renewal_days: number
	members: RelayPlanningMappingRenewalMember[]
	generated_at: string
	relationship_fingerprint: string
}

export interface RelayPlanningMappingRenewalMember {
	user_id: number
	relay_user_id: number
	subscription_id?: number
	username: string
	email: string
	expected_target_group_id: number
	expected_target_group_name: string
	status: 'active' | 'expired' | 'missing' | 'suspended' | 'unknown'
	blocked_reason?: string
	current_expiry?: string
	planned_action: 'extend' | 'renew' | 'create' | 'skip'
	resulting_expiry?: string
	drift?: Array<{ group_id: number; group_name: string; status: string; expires_at?: string }>
}

export interface RelayPlanningMappingRenewalReviewedMember {
	user_id: number
	relay_user_id?: number
	subscription_id?: number
	target_group_id: number
	planned_action: RelayPlanningMappingRenewalMember['planned_action']
}

export interface RelayPlanningMappingRenewalExecution {
	mapping_id: number
	renewal_days: number
	operation_key: string
	members: RelayPlanningMappingRenewalMemberResult[]
	preview?: RelayPlanningMappingRenewalPreview
	preview_error?: string
}

export interface RelayPlanningMappingRenewalMemberResult {
	user_id: number
	relay_user_id: number
	subscription_id?: number
	target_group_id: number
	action: RelayPlanningMappingRenewalMember['planned_action']
	status: 'succeeded' | 'skipped' | 'failed'
	error?: string
}

export interface RelayPlanningAccountIntent {
	account_id: number
	priority: number
}

export interface RelayPlanningAccount {
	id: number
	name: string
	platform: string
	type: string
	status: string
	schedulable: boolean
	priority?: number
	group_relationships?: Array<{ group_id: number; priority: number }>
}

export interface RelayPlanningTargetAccountPool {
	target_group_id: number
	current: RelayPlanningAccount[]
	desired: RelayPlanningAccountIntent[] | null
	// Set when a saved desired pool names other Accounts than Relay binds; that
	// saved pool no longer takes effect.
	saved_desired_ignored?: boolean
}

export interface RelayPlanningAccountSearchPage {
	items: RelayPlanningAccount[]
	total: number
	page: number
	page_size: number
}

export interface RelayPlanningExecution {
  plan: RelayPlanningPlan
  groups: Array<{ index: number; id?: number; name?: string; current_name?: string; status: string; rename?: string; creation?: 'completed' | 'pending' | 'failed'; error?: string }>
	accounts: Array<{ target_group_id: number; account_id?: number; desired_priority?: number; status: string; error?: string }>
  members: Array<{ user_id?: number; relay_user_id?: number; target_group_id?: number; subscription: string; source_removal: string; api_keys?: string[]; error?: string }>
  mappings?: Array<{ mapping_id: number; role: 'destination' | 'source'; status: string; error?: string }>
  mapping?: RelayPlanningMapping
  warnings?: string[]
}

export interface RelayPlanningRequest {
  provider_id: number
  department_id: string
  platform: string
  template_group_id: number
  source_group_id: number
  weekly_cost_target: number
  group_count?: number
  selected_user_ids?: number[]
  existing_mapping_id?: number
  assignments?: RelayPlanningAssignment[]
  member_sources?: Record<string, number>
  adopt_relay_user_ids?: number[]
	removed_user_ids?: number[]
	member_actions?: Record<string, RelayPlanningMemberAction>
}

export interface RelayPlanningMemberAction {
	mode: 'move_here' | 'add_additionally'
	from_mapping_id?: number
}

export interface RelayPlanningUserSearchItem {
  user_id: number
  relay_user_id?: number
  username: string
  email: string
  department?: RelayPlanningCandidateDepartment
  selectable: boolean
  disabled_reason?: string
	managed_assignments?: Array<{ mapping_id: number; department_id: string; department_name: string; target_group_id: number }>
}

export interface RelayPlanningUserSearchPage {
  items: RelayPlanningUserSearchItem[]
  total: number
  page: number
  page_size: number
}

export interface RelayPlanningAccountConfiguration {
  model_mapping?: Record<string, string>
  extra?: Record<string, unknown>
}

export interface RelayPlanningAccountConfigurationDiff {
  matches: boolean
  missing_keys?: string[]
  differing_keys?: string[]
  additional_keys?: string[]
}

export interface RelayPlanningAccountConfigurationItem {
  account: RelayPlanningAccount
  configuration: RelayPlanningAccountConfiguration
  /** Unexpired banked reset credits from the last cached upstream observation; null when none was observed. */
  reset_credits_available?: number | null
  reset_credit_expiries?: string[]
  diff?: RelayPlanningAccountConfigurationDiff
}

export interface RelayPlanningAccountConfigurationPage {
  baseline_account_id: number
  baseline_configuration?: RelayPlanningAccountConfiguration
  items: RelayPlanningAccountConfigurationItem[]
  total: number
}

export interface RelayPlanningAccountConfigurationApplyResult {
  account_id: number
  applied: boolean
  error?: string
  diff: RelayPlanningAccountConfigurationDiff
}

export interface RelayPlanningAccountConfigurationApplyResponse {
  baseline_account_id: number
  results: RelayPlanningAccountConfigurationApplyResult[]
}

interface AccountCopyOptions {
  provider_id: number
  platform: string
  copy_groups?: boolean
  groups_only?: boolean
}

export function listRelayAccountConfigurations(params: AccountCopyOptions & { baseline_account_id?: number; ignore_keys?: string }) {
  return client.get<ApiResponse<RelayPlanningAccountConfigurationPage>>('/admin/relay-planning/account-configurations', { params })
}

export function applyRelayAccountConfiguration(data: AccountCopyOptions & {
  baseline_account_id: number
  target_account_ids: number[]
  ignore_keys?: string[]
  expected_group_ids?: Record<number, number[]>
}) {
  return client.post<ApiResponse<RelayPlanningAccountConfigurationApplyResponse>>(
    '/admin/relay-planning/account-configurations/apply', data, { skipAuthReplay: true },
  )
}

export function previewRelayPlan(data: RelayPlanningRequest, signal?: AbortSignal) {
  return client.post<ApiResponse<RelayPlanningPlan>>('/admin/relay-planning/preview', data, { signal })
}

export function searchRelayPlanningUsers(params: { provider_id: number; platform: string; q?: string; page?: number; page_size?: number }) {
  return client.get<ApiResponse<RelayPlanningUserSearchPage>>('/admin/relay-planning/users', { params })
}

export function searchRelayPlanningAccounts(params: { provider_id: number; platform: string; q?: string; page?: number; page_size?: number }) {
	return client.get<ApiResponse<RelayPlanningAccountSearchPage>>('/admin/relay-planning/accounts', { params })
}

export function executeRelayPlan(data: RelayPlanningRequest & { operation_key: string; expected_relationship_fingerprint: string; expected_effects_fingerprint?: string }) {
  return client.post<ApiResponse<RelayPlanningExecution>>('/admin/relay-planning/execute', data)
}

export function getRelayPlanningWeekUsage(providerID: number, signal?: AbortSignal) {
  return client.get<ApiResponse<{ key_by: 'user_id'; items: Record<string, number> }>>('/admin/relay-planning/week-usage', {
    params: { provider_id: providerID, key_by: 'user_id' }, timeout: 60000, signal,
  })
}

export function listRelayGroupMappings(providerId?: number, summary = false, refresh = false) {
  return client.get<ApiResponse<{ items: RelayPlanningMapping[] }>>('/admin/relay-planning/mappings', {
    params: {
      ...(providerId ? { provider_id: providerId } : {}),
      ...(summary ? { summary: true } : {}),
      ...(refresh ? { refresh: true } : {}),
    },
  })
}

export function getRelayPlanningOperation(operationId: number) {
	return client.get<ApiResponse<RelayPlanningOperation>>(`/admin/relay-planning/operations/${operationId}`)
}

export function previewRelayPlanningRecovery(operationId: number, direction: 'resume' | 'restore') {
	return client.post<ApiResponse<RelayPlanningRecoveryPreview>>(`/admin/relay-planning/operations/${operationId}/recovery/preview`, { direction })
}

export function confirmRelayPlanningRecovery(operationId: number, data: { direction: 'resume' | 'restore'; expected_baseline_revisions: Record<string, number>; expected_relationship_fingerprint: string }, repair = false) {
	return client.post<ApiResponse<RelayPlanningRecoveryResult>>(`/admin/relay-planning/operations/${operationId}/recovery/confirm`, data, { skipAuthReplay: repair })
}

export interface RelayMappingRepairItem {
  id: string
  user_id: number
  relay_user_id: number
  member: string
  target_group_id: number
  target_group_name: string
  target_active: boolean
  source_group_id: number
  source_group_name: string
  subscription_id: number
  api_key_ids: number[]
  action: 'add' | 'remove' | 'move' | 'blocked'
  reason: string
}

export interface RelayMappingRepairPreview {
  mapping_id: number
  relationship_fingerprint: string
  validity_days: number
  items: RelayMappingRepairItem[]
  warnings: string[]
}

export interface RelayOwnershipDepartment {
  id: string
  name: string
  path?: string
  status: 'available' | 'missing' | 'unknown'
}

interface RelayOwnershipMember {
  id: number
  name?: string
  group_id?: string
  relay_user_id?: string
  identity_unverified?: boolean
  subscriptions_unknown?: boolean
  departments?: RelayOwnershipDepartment[]
  review?: 'unknown' | 'multiple' | 'outside' | 'split'
}

export interface RelayOwnershipPlan {
  id: number
  platform: string
  accounts_initialized: boolean
  members: RelayOwnershipMember[]
  groups: Array<{
    id: string
    name?: string
    status?: string
    accounts: Array<{ id: string; name?: string; priority: number }>
    saved_accounts: Array<{ id: string; priority: number }>
    subscriptions: Array<{ id: string; relay_user_id: string; status: string; expires_at?: string }>
  }>
}

export interface RelayDepartmentOwnershipReview {
  source: RelayOwnershipDepartment
  target?: RelayOwnershipDepartment
  plan: RelayOwnershipPlan
  conflicts?: RelayOwnershipPlan[]
  candidates?: RelayOwnershipMember[]
  candidate_count: number
  blocker?: 'directory_unknown' | 'source_available' | 'target_missing' | 'target_conflict' | 'source_busy' | 'shared_members'
  relay_unavailable?: boolean
  fingerprint?: string
}

export function previewRelayDepartmentOwnership(id: number, departmentID: string, signal: AbortSignal) {
  return client.post<ApiResponse<{ mapping_id: number; department_ownership: RelayDepartmentOwnershipReview }>>(
    `/admin/relay-planning/mappings/${id}/replan`, { department_ownership_only: true, department_id: departmentID }, { signal },
  )
}

export function saveRelayDepartmentOwnership(id: number, departmentID: string, fingerprint: string) {
  return client.post<ApiResponse<{ mapping: RelayPlanningMapping }>>(
    `/admin/relay-planning/mappings/${id}/replan/execute`, {
      department_ownership_only: true,
      department_id: departmentID,
      expected_relationship_fingerprint: fingerprint,
    }, { skipAuthReplay: true },
  )
}

export function canSelectRelayRepair(item: RelayMappingRepairItem) {
  if (!item.id || item.target_group_id <= 0 || !Array.isArray(item.api_key_ids)) return false
  if (item.action === 'add') return !item.target_active && item.source_group_id === 0 && !item.api_key_ids.length
  return (item.action === 'move' || item.action === 'remove') && item.source_group_id > 0
    && item.source_group_id !== item.target_group_id && item.subscription_id > 0
    && item.target_active === (item.action === 'remove')
}

export function previewRelayMappingRepair(id: number, signal?: AbortSignal) {
  return client.post<ApiResponse<RelayMappingRepairPreview>>(`/admin/relay-planning/mappings/${id}/repair/preview`, {}, { signal })
}

export function executeRelayMappingRepair(id: number, data: {
  expected_relationship_fingerprint: string
  item_ids: string[]
  operation_key: string
}) {
  return client.post<ApiResponse<{ mapping_id: number; operation_id: number; applied: number }>>(
    `/admin/relay-planning/mappings/${id}/repair/execute`, data, { skipAuthReplay: true },
  )
}

export function previewRelayMappingRenewal(id: number, data: { renewal_days: number; refresh?: boolean }, signal?: AbortSignal) {
	return client.post<ApiResponse<RelayPlanningMappingRenewalPreview>>(`/admin/relay-planning/mappings/${id}/renewal/preview`, data, { signal })
}

export function executeRelayMappingRenewal(id: number, data: { renewal_days: number; members: RelayPlanningMappingRenewalReviewedMember[]; expected_relationship_fingerprint: string; operation_key: string; retry: boolean }) {
	return client.post<ApiResponse<RelayPlanningMappingRenewalExecution>>(`/admin/relay-planning/mappings/${id}/renewal/execute`, data, { skipAuthReplay: true })
}

export function rebindRelayGroupMapping(id: number, data: { department_id?: string; template_group_id?: number; source_group_id?: number; group_ids: number[]; status?: string }) {
  return client.put<ApiResponse<RelayPlanningMapping>>(`/admin/relay-planning/mappings/${id}/rebind`, data)
}

export function adoptCurrentRelayAccounts(id: number) {
	return client.post<ApiResponse<RelayPlanningMapping>>(`/admin/relay-planning/mappings/${id}/accounts/adopt`, undefined, { skipAuthReplay: true })
}

export function saveRelayDesiredAccounts(id: number, desiredAccounts: Record<string, RelayPlanningAccountIntent[]>) {
	return client.put<ApiResponse<RelayPlanningMapping>>(`/admin/relay-planning/mappings/${id}/accounts`, { desired_accounts: desiredAccounts })
}

export function previewRelayReplan(id: number, data: { department_id?: string; selected_user_ids?: number[]; assignments?: RelayPlanningAssignment[]; member_sources?: Record<string, number>; removed_user_ids?: number[]; member_actions?: Record<string, RelayPlanningMemberAction>; adopt_relay_user_ids?: number[]; omit_global_rank?: boolean }, signal?: AbortSignal) {
  return client.post<ApiResponse<RelayPlanningPlan>>(`/admin/relay-planning/mappings/${id}/replan`, data, { signal })
}

export function executeRelayReplan(id: number, data: RelayPlanningRequest & { operation_key: string; expected_relationship_fingerprint: string; expected_effects_fingerprint?: string; omit_global_rank?: boolean }) {
  return client.post<ApiResponse<RelayPlanningExecution>>(`/admin/relay-planning/mappings/${id}/replan/execute`, data)
}
