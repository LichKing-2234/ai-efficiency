<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, shallowRef, watch } from 'vue'
import { ArrowDown, ArrowRight, Calendar, Check, Delete, Plus, Refresh, Setting, Switch } from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'
// The template resolver cannot see these programmatic messages and prompts.
import 'element-plus/es/components/message/style/css'
import 'element-plus/es/components/message-box/style/css'
import AppLayout from '@/components/AppLayout.vue'
import AdminDepartmentPicker from '@/components/admin/AdminDepartmentPicker.vue'
import { useI18n } from '@/i18n'
import { captureSessionOwner } from '@/auth/browserSession'
import { relayPlanningMessages } from '@/locales/relayPlanning'
import { listAdminUserSubscriptionOptions } from '@/api/adminUsers'
import { canRenewMember, useRelayMappingRenewal } from '@/composables/useRelayMappingRenewal'
import { useRelayTreeWeekUsage } from '@/composables/useRelayTreeWeekUsage'
import { useRelayTreeMetrics } from '@/composables/useRelayTreeMetrics'
import {
	adoptCurrentRelayAccounts,
	confirmRelayPlanningRecovery,
	recoverRelayPlanningPoolReceipt,
  executeRelayPlan,
  executeRelayReplan,
  listRelayGroupMappings,
	previewRelayPlanningRecovery,
  previewRelayPlan,
  previewRelayReplan,
  rebindRelayGroupMapping,
  searchRelayPlanningAccounts,
	searchRelayPlanningUsers,
	relayPlanningContainment,
	relayPlanningHasLegacyRetry,
	type RelayPlanningAccount,
	type RelayPlanningAccountIntent,
	type RelayPlanningCandidate,
	type RelayPlanningExecution,
	type RelayPlanningRequest,
	type RelayPlanningMapping,
	type RelayPlanningPlan,
	type RelayPlanningMemberAction,
	type RelayPlanningRecoveryPreview,
	type RelayPlanningMappingRenewalMember,
	type RelayPlanningTargetSummary,
  type RelayPlanningUserSearchItem,
} from '@/api/relayPlanning'
import { createFeatureTranslator } from '@/utils/featureI18n'
import { formatTokenCount } from '@/utils/formatters'
import { isNetworkInterruption, isRequestTimeout } from '@/api/client'
import { readRelayState } from '@/composables/relayPlanningReads'
import { useMediaQuery, useWideContentLayout } from '@/composables/useMediaQuery'
import { useRelayPlanningWorkflow, type RelayPlanningExecuteRequest } from '@/composables/useRelayPlanningWorkflow'
import RelayTreeWorkbench from '@/components/admin/relay-planning/RelayTreeWorkbench.vue'
import RelayMappingRepairItems from '@/components/admin/relay-planning/RelayMappingRepairItems.vue'
import RelayMappingRepairDialog from '@/components/admin/relay-planning/RelayMappingRepairDialog.vue'
import RelayPlanDiffDialog from '@/components/admin/relay-planning/RelayPlanDiffDialog.vue'
import RelayCopyMemberDialog from '@/components/admin/relay-planning/RelayCopyMemberDialog.vue'
import type { MappingLoadState } from '@/components/admin/relay-planning/mappingLoad'
import type { PendingAccountRetarget, PendingAccountTransfer, PendingAccountTransferPayload, PendingMemberRetarget, PendingMemberTransfer } from '@/components/admin/relay-planning/pendingTransfers'

// Accounts sharing a target carry no scheduling preference over each other.

const { t: baseT, locale } = useI18n()
const t = createFeatureTranslator(locale, baseT, 'relayPlanning.', relayPlanningMessages)
const wideContentLayout = useWideContentLayout()
const desktopPagination = useMediaQuery('(min-width: 768px)', true)

const error = ref('')
const mappingsLoading = ref(true)
const mappingsError = ref('')
const treeMode = ref(typeof window === 'undefined' || new URLSearchParams(window.location.search).get('view') !== 'list')
const createPlanOpen = ref(false)
const createStep = ref<1 | 2 | 3>(1)
const treeConfirmOpen = ref(false)
const treeIssueGroup = ref<{ id: number; name: string }>()
const treeIssueMapping = ref<RelayPlanningMapping | null>(null)

const selectedTreeMappingID = ref<number | null>(null)
const treeUndoStack = ref<Array<{ mappingID: number | null; planChanged: boolean; assignments: RelayPlanAssignmentSnapshot[]; selected: Set<number>; removed: Set<number>; sources: Record<string, number | null>; actions: Record<string, RelayPlanningMemberAction>; pending: PendingMemberTransfer[]; pendingAccounts: PendingAccountTransfer[]; unmanaged: Set<number>; groupCount: number }>>([])
interface RelayPlanAssignmentSnapshot { index: number; total_cost: number; peak_rpm_sum?: number; user_ids: number[]; target_group_id?: number; target_group_name?: string; rename_selected?: boolean; desired_accounts: RelayPlanningAccountIntent[]; accounts: RelayPlanningAccount[] }
const {
	accounts: treeAccountMetrics, health: treeGroupHealth, healthAt: treeHealthAt, provider: treeMetricsProvider,
	loading: treeAccountMetricsLoading, load: loadTreeAccountMetrics, clear: clearTreeMetrics,
} = useRelayTreeMetrics()
const pendingTreeSelection = shallowRef<{ mappingID: number; previewStarted: boolean } | null>(null)
const treePlanLoading = computed(() => pendingTreeSelection.value !== null)
const treeApplication = shallowRef<Promise<boolean> | null>(null)
const treeBaselineOutdated = ref(false)
const treeDraftConflict = ref(false)
const openedTreeMapping = shallowRef<RelayPlanningMapping | null>(null)
const treeBaselineRefreshing = ref(false)
const treeRefreshError = ref('')
const awaitingTreeOperation = ref(false)
type WriteState = 'applied' | 'unknown' | 'interrupted' | 'repair-unknown'
const treeWriteState = ref<WriteState | null>(null)
const uncertainMapping = shallowRef<RelayPlanningMapping | null>(null)
const treeAppliedRefreshing = computed(() => treeBaselineRefreshing.value && treeWriteState.value === 'applied')
const treeSubmissionText = computed(() => {
	if (treeAppliedRefreshing.value) return '已应用，正在刷新…'
	if (treeBaselineRefreshing.value) return '正在核对 Relay 最新状态…'
	if (treeApplication.value || executing.value) return '正在应用，等待结果…'
	return ''
})
const transferReviewLoading = ref(false)
const transferReviews = shallowRef<Awaited<ReturnType<typeof previewMemberTransfers>>>([])
const transferSummaries = computed(() => transferReviews.value.flatMap(({ planOut }) => planOut.target_summaries ?? []))
const treeDraftBusy = computed(() => treeIssueMapping.value !== null || transferReviewLoading.value || treePlanLoading.value || treeApplication.value !== null || treeBaselineOutdated.value)
const treeBusyText = computed(() => {
	if (transferReviewLoading.value) return '正在核对目标方案，请稍候'
	if (treePlanLoading.value) return '方案还在加载，变绿后再放下'
	if (treeAppliedRefreshing.value) return '已应用，刷新完成后可继续编辑'
	if (treeApplication.value !== null) return '正在应用改动，请稍候再操作'
	if (treeBaselineOutdated.value) return '方案状态待核对，请先刷新后再操作'
	return ''
})
// A refused edit must say why. The same conditions used to drop it silently.
function rejectBusyDraft() {
	const text = treeBusyText.value
	if (text) ElMessage.warning(text)
	return Boolean(text)
}
const pagePreviewController = new AbortController()
// Storage can change before the view is unmounted. Rotating credentials
// within the same session preserves the owner of an outstanding request.
const ownsSession = captureSessionOwner()
const pageExpired = () => pagePreviewController.signal.aborted || !ownsSession()
let prefetchController = new AbortController()
const treePrefetchedPlans = new Map<number, { plan: RelayPlanningPlan; at: number; mapping: RelayPlanningMapping }>()
const treePrefetchPromises = new Map<number, Promise<RelayPlanningPlan | null>>()
const TREE_PLAN_PREFETCH_TTL = 30_000
// Reads started while a member is dragged over a mapping that is not open. The
// plan is installed only when the member lands on a ready mapping.
const treeMappingLoads = ref<Record<number, MappingLoadState>>({})
const treeMappingLoadBase = new Map<number, RelayPlanningMapping>()
const {
	usage: treeWeekUsage, provider: treeWeekUsageProvider, loading: treeWeekUsageLoading, load: loadWeekUsage,
} = useRelayTreeWeekUsage()
const pendingTransfers = ref<PendingMemberTransfer[]>([])
const pendingAccountTransfers = ref<PendingAccountTransfer[]>([])
const treeDetailsLoading = ref(false)
const treeDetailsError = ref('')
let treeDetailsRequest = 0
let mappingsRequest = 0
// Interrupted Replans can return HTTP 200 with skipped Mapping writes.
function groupExecutionFailed(group: RelayPlanningExecution['groups'][number]) {
	return group.error || group.status === 'failed' || group.creation === 'failed' || group.rename === 'failed'
}
function executionInterrupted(result?: RelayPlanningExecution | null) {
	return Boolean(result && (result.mapping?.status === 'needs_retry'
		|| result.mappings?.some((item) => ['skipped', 'failed', 'rolled_back'].includes(item.status) || item.error)
		|| result.accounts?.some((item) => item.status === 'failed' || (item.error && item.status !== 'no_accounts'))
		|| result.members?.some((item) => item.error)
		|| result.groups?.some(groupExecutionFailed)))
}
const hasExecutionFailures = computed(() => executionInterrupted(lastExecution.value))
const copyDialogOpen = ref(false)
const copyUserID = ref<number | null>(null)
const copyUserName = ref('')
const copySourceMapping = ref<RelayPlanningMapping | null>(null)
const copyInitialMappingID = ref<number | null>(null)
const copyInitialGroupID = ref<number | null>(null)
const mappings = ref<RelayPlanningMapping[]>([])
const mappingPage = ref(1)
const mappingPageSize = 10
const operationPollIntervalMs = 5000
let operationPollTimer: number | null = null
let operationPollInFlight = false
const {
	renewalDialogOpen, renewalLoadingID, renewalPreviewLoading, renewalDepartment, renewalMapping,
	renewalDays, renewalPreview, renewalPreviewError, selectedRenewalUserIDs, renewalExecuting, renewalExecution,
	renewalUnconfirmed, renewalSelectionBlocked, renewalReviewNotice, renewalRetryNotice, failedRenewalMembers, canConfirmRenewal, renewMapping, closeRenewalOperation,
	refreshRenewalPreview, toggleRenewalMember, confirmMappingRenewal, retryMappingRenewalFailures,
} = useRelayMappingRenewal({
	t,
	mapping: id => mappings.value.find(item => item.id === id),
	locked: renewalLocked,
	selectedID: () => treeMode.value ? selectedTreeMappingID.value : undefined,
	requestErrorMessage,
})
const rebindPendingID = ref<number | null>(null)
const rebindDialogOpen = ref(false)
const rebindMapping = shallowRef<RelayPlanningMapping>()
const rebindForm = reactive({ department_id: '', template_group_id: 0, source_group_id: 0, group_ids: [] as number[] })
const accountMappingID = ref<number | null>(null)
const accountDraftBaseline = ref('')
const accountSaving = ref(false)
const accountConfirming = ref(false)
const accountAdoptionUnconfirmed = shallowRef<RelayPlanningMapping | null>(null)
const providers = ref<Array<{ id: number; name: string; display_name: string; groups: Array<{ group_id: string; group_name: string; platform: string }> }>>([])
const recoveryDialogOpen = ref(false)
const recoveryMapping = ref<RelayPlanningMapping | null>(null)
const recoveryDirection = ref<'resume' | 'restore'>('resume')
const recoveryPreview = ref<RelayPlanningRecoveryPreview | null>(null)
const recoveryLoading = ref(false)
const recoveryConfirming = ref(false)
const recoveryError = ref('')

const form = reactive({
  provider_id: 0,
  department_id: '',
  platform: '',
  template_group_id: 0,
  source_group_id: 0,
  weekly_cost_target: 0,
})

const provider = computed(() => providers.value.find((item) => item.id === form.provider_id))
const groups = computed(() => (provider.value?.groups ?? []).filter((group) => !form.platform || group.platform === form.platform))
const platforms = computed(() => Array.from(new Set((provider.value?.groups ?? []).map((group) => group.platform).filter(Boolean))))
const reviewedPlanWorkflow = useRelayPlanningWorkflow({
	previewInitial: async (request, signal) => (await previewRelayPlan(request, signal)).data.data ?? null,
	previewReplan: async (mappingID, request, signal) => (await readRelayState(() => previewRelayReplan(mappingID, replanInput(mappingID, request), signal), signal)).data.data ?? null,
	executeInitial: async (request) => (await executeRelayPlan(request)).data.data ?? null,
	executeReplan: async (mappingID, request) => (await executeRelayReplan(mappingID, replanInput(mappingID, request))).data.data ?? null,
	searchUsers: async (params) => (await searchRelayPlanningUsers(params)).data.data ?? { items: [], total: 0, page: params.page, page_size: params.page_size },
	searchAccounts: async (params) => (await searchRelayPlanningAccounts(params)).data.data ?? { items: [], total: 0, page: params.page, page_size: params.page_size },
	createOperationKey: () => crypto.randomUUID(),
	reservedGroups: () => (provider.value?.groups ?? []).map((group) => ({ id: Number(group.group_id), name: group.group_name })),
	searchError: (requestError, kind) => requestErrorMessage(requestError, t(kind === 'user' ? 'relayPlanning.searchFailed' : 'relayPlanning.accountSearchFailed')),
})
const {
	loading,
	confirming,
	executing,
	confirmDialogOpen,
	plan,
	lastExecution,
	activeMappingID,
	reviewLocked,
	selectedUserIDs,
	selectedUnmanagedRelayIDs,
	removedUserIDs,
	removalSources,
	lockedRemovalSourceUserIDs,
	memberActions,
	managedAssignmentsByUser,
	memberSources,
	targetSearches,
	previewAccountSearches,
	unassignedCandidates,
	hasTargetNameErrors,
	hasUnreviewedRemovalSources,
	preview: previewReviewedPlan,
	openReplan: openReviewedReplan,
	changeReplanDepartment,
	requestConfirmation: requestReviewedConfirmation,
	executeConfirmed: executeReviewedPlan,
	closeConfirmation,
	reset: resetReviewedPlan,
	cancelPlanPreview,
	toggleTargetRename,
	applyAllTargetNames,
	addSuggestedGroup,
	removeSuggestedGroup,
	moveCandidate,
	toggleCandidate,
	candidateAssignmentIndex,
	candidateLabel,
	setMemberSource,
	toggleUnmanagedRelayUser,
	setTargetName,
	addPreviewAccount: addAccountToPreviewTarget,
	removePreviewAccount: removeAccountFromPreviewTarget,
	setMemberAction,
	recalculateAssignments,
	scheduleUserSearch,
	searchUserPage,
	addSearchedUser: addSearchedUserToReview,
	schedulePreviewAccountSearch,
	searchPreviewAccountPage,
	dispose: disposeReviewedPlan,
} = reviewedPlanWorkflow
const accountMapping = computed(() => mappings.value.find((mapping) => mapping.id === accountMappingID.value) ?? null)
const accountPanelBlocked = computed(() => treeDraftBusy.value || mappingsLoading.value || treeDetailsLoading.value || accountSaving.value || accountConfirming.value)
function accountPanelLocked(mapping: RelayPlanningMapping) {
	return mappingLocked(mapping) && !(treeMode.value && mapping.account_management_initialized)
}
const accountDraftEditable = computed(() => {
	const mapping = accountMapping.value
	return Boolean(mapping && !mapping.account_management_initialized && mapping !== accountAdoptionUnconfirmed.value
		&& !accountPanelBlocked.value && !mappingLocked(mapping)
		&& accountDraftBaseline.value === managedAccountBaseline(mapping))
})
// Relay owns the Account relationships: a save that never reached Relay no
// longer takes effect, so the read-only panel says so once.
const accountSavedDesiredIgnored = computed(() => Boolean(accountMapping.value?.account_management_initialized
	&& accountMapping.value.account_pools?.some((pool) => pool.saved_desired_ignored)))
watch([accountMapping, mappingsLoading, treeDetailsLoading], ([mapping, loading, detailsLoading]) => {
	if (accountMappingID.value === null || loading || detailsLoading) return
	if (!mapping || accountPanelLocked(mapping) || accountDraftBaseline.value !== managedAccountBaseline(mapping)) closeManagedAccountDraft()
})

const accountDrawerOpen = computed({
	get: () => accountMappingID.value !== null,
	set: (value: boolean) => { if (!value) closeManagedAccountDraft() },
})
const paginatedMappings = computed(() => {
  const start = (mappingPage.value - 1) * mappingPageSize
  return mappings.value.slice(start, start + mappingPageSize)
})
const rebindGroups = computed(() => (providers.value.find((item) => item.id === rebindMapping.value?.provider_id)?.groups ?? [])
  .filter((group) => group.platform === rebindMapping.value?.platform))
const targetNameErrors = computed(() => Object.fromEntries(Object.entries(reviewedPlanWorkflow.targetNameErrorCodes.value).map(([index, code]) => [
	Number(index),
	t(code === 'required'
		? 'relayPlanning.targetNameRequired'
		: code === 'too_long'
			? 'relayPlanning.targetNameTooLong'
			: code === 'control'
				? 'relayPlanning.targetNameControl'
			: code === 'duplicate'
				? 'relayPlanning.targetNameDuplicate'
				: 'relayPlanning.targetNameOccupied'),
])))
const activeMapping = computed(() => mappings.value.find((mapping) => mapping.id === activeMappingID.value) ?? null)
const treeInspectorMapping = computed(() => {
	if (plan.value && activeMappingID.value === null && !pendingTreeSelection.value) return null
	return mappings.value.find(mapping => mapping.id === selectedTreeMappingID.value) ?? activeMapping.value
})
const workbench = ref<InstanceType<typeof RelayTreeWorkbench> | null>(null)
const treeStats = computed(() => {
	const counts = !treeBaselineOutdated.value && workbench.value?.countsFor(treeInspectorMapping.value?.id ?? null)
	return counts || { groups: undefined, members: undefined, planned: undefined }
})
const treeIssue = computed(() => {
	const mapping = treeInspectorMapping.value
	if (!mapping) return null
	if (mapping.active_operation?.pool_receipt_evidence_missing) {
		return { title: operationLifecycleText(mapping), description: t('relayPlanning.poolReceiptEvidenceMissing') }
	}
	if (containmentMode(mapping) !== 'none') return { title: containmentTitle(mapping), description: t(containmentMode(mapping) === 'resume_exact' ? 'relayPlanning.exactResumeHelp' : 'relayPlanning.manualInterventionHelp') }
	if (recoveryAvailable(mapping, 'resume') || recoveryAvailable(mapping, 'restore')) return { title: operationLifecycleText(mapping), description: '' }
	if (mapping.active_operation?.lifecycle === 'blocked_external') return { title: t('relayPlanning.externalBlocker'), description: t('relayPlanning.externalBlockerDetail', { type: mapping.active_operation.external_blocker?.resource_type || '-', id: mapping.active_operation.external_blocker?.resource_id || '-' }) }
	return null
})

function platformLabel(value?: string): string {
	if (!value) return ''
	return value.toLowerCase() === 'openai' ? 'OpenAI' : value
}

function containmentMode(mapping: RelayPlanningMapping) {
	return relayPlanningContainment(mapping).mode
}

function canOmitTreeGlobalRank(mapping: RelayPlanningMapping | null | undefined) {
	return treeMode.value && mapping?.status === 'active' && !mapping.active_operation
		&& !relayPlanningHasLegacyRetry(mapping) && mapping.alignment !== 'operating'
}

// Scope only display statistics. The reviewed assignments and both
// fingerprints travel unchanged, including for cross-mapping transfers.
function replanInput<T extends object>(mappingID: number, request: T) {
	return canOmitTreeGlobalRank(mappings.value.find(item => item.id === mappingID))
		? { ...request, omit_global_rank: true }
		: request
}

function sameTreeBaseline(mapping: RelayPlanningMapping, current: RelayPlanningMapping) {
	return current.id === mapping.id && current.provider_id === mapping.provider_id && current.platform === mapping.platform
		&& current.status === mapping.status && current.baseline_revision === mapping.baseline_revision
		&& current.updated_at === mapping.updated_at && relayPlanningHasLegacyRetry(current) === relayPlanningHasLegacyRetry(mapping)
}

function matchesTreePrefetchBaseline(mapping: RelayPlanningMapping, current: RelayPlanningMapping) {
	return sameTreeBaseline(mapping, current) && current.status === 'active' && !current.active_operation
		&& !replanLocked(current) && !relayPlanningHasLegacyRetry(current)
}

// A manual refresh or operation poll can replace the selected mapping even
// while a foreground read (without a shared prefetch) is still in flight.
function canInstallTreeSelection(mapping: RelayPlanningMapping, next: RelayPlanningPlan) {
	const current = mappings.value.find(item => item.id === mapping.id)
	if (current && sameTreeBaseline(mapping, current) && !replanLocked(current)
		&& (!next.global_rank_omitted || canOmitTreeGlobalRank(current))) return true
	ElMessage.warning('加载期间方案已更新，请重新打开。')
	return false
}

function containmentTitle(mapping: RelayPlanningMapping) {
	return t(containmentMode(mapping) === 'resume_exact' ? 'relayPlanning.exactResumeAvailable' : 'relayPlanning.manualInterventionRequired')
}

function mappingLocked(mapping: RelayPlanningMapping) {
	// Separate shared ownership from subscription drift without unlocking
	// transfers, account takeover or department changes for shared plans.
	return !!mapping.shared_member_ids?.length || containmentMode(mapping) !== 'none' || mapping.alignment === 'operating' || mapping.alignment === 'drifted' || mapping.alignment === 'unknown'
}

function alignmentText(mapping: RelayPlanningMapping) {
	// The list has a separate lifecycle badge. The tree has room for one status.
	if (treeMode.value && mapping.active_operation) return operationLifecycleText(mapping)
	if (!mapping.alignment || mapping.alignment === 'unknown') return treeDetailsLoading.value ? '状态加载中' : '状态未知'
	return t(mapping.alignment === 'operating' ? 'relayPlanning.alignmentOperating' : mapping.alignment === 'drifted' ? 'relayPlanning.alignmentDrifted' : 'relayPlanning.alignmentAligned')
}

function operationLifecycleText(mapping: RelayPlanningMapping) {
	const lifecycle = mapping.active_operation?.lifecycle
	if (!lifecycle) return ''
	const keys = {
		applying: 'relayPlanning.lifecycleApplying', interrupted: 'relayPlanning.lifecycleInterrupted', resuming: 'relayPlanning.lifecycleResuming', restoring: 'relayPlanning.lifecycleRestoring', applied: 'relayPlanning.lifecycleApplied', restored: 'relayPlanning.lifecycleRestored', blocked_external: 'relayPlanning.lifecycleBlockedExternal',
	} as const
	return t(keys[lifecycle])
}

function replanLocked(mapping: RelayPlanningMapping) {
	return containmentMode(mapping) === 'manual_intervention' || mapping.alignment === 'operating'
}

function recoveryAvailable(mapping: RelayPlanningMapping, direction: 'resume' | 'restore') {
	return mapping.active_operation?.lifecycle === 'interrupted' && mapping.active_operation.supported_directions.includes(direction)
}

const poolReceiptBusy = ref<number | null>(null)

async function recoverPoolReceipt(mapping: RelayPlanningMapping) {
	const operation = mapping.active_operation
	if (!operation?.pool_receipt_recovery || poolReceiptBusy.value !== null || !ownsSession()) return
	poolReceiptBusy.value = operation.id
	try {
		const { data } = await recoverRelayPlanningPoolReceipt(operation.id)
		if (!ownsSession()) return
		const status = data.data?.status ?? 'unknown'
		if (status === 'unknown') {
			ElMessage.info(t('relayPlanning.poolReceiptUnknown'))
			return
		}
		ElMessage.success(t(status === 'committed' ? 'relayPlanning.poolReceiptCommitted' : 'relayPlanning.poolReceiptNotCommitted'))
		await loadMappings({ refresh: true })
	} catch {
		if (ownsSession()) ElMessage.error(t('relayPlanning.poolReceiptCheckFailed'))
	} finally {
		poolReceiptBusy.value = null
	}
}

const wizardPlatforms = computed(() => {
	const items = platforms.value.filter((item) => item.toLowerCase() === 'openai')
	return items.length ? items : platforms.value
})

const wizardSummary = computed(() => {
	const current = plan.value
	if (!current) return null
	const assignments = current.assignments ?? []
	return {
		groups: assignments.length,
		members: assignments.reduce((sum, assignment) => sum + (assignment.user_ids?.length ?? 0), 0),
		accounts: assignments.reduce((sum, assignment) => sum + (assignment.accounts?.length ?? 0), 0),
		totalCost: assignments.reduce((sum, assignment) => sum + Number(assignment.total_cost || 0), 0),
		budget: Number(current.weekly_cost_target || 0),
	}
})

function prepareWizardDefaults() {
	if (!form.provider_id) form.provider_id = providers.value[0]?.id ?? 0
	const available = (provider.value?.groups ?? []).map((group) => group.platform)
	const preferred = available.find((item) => item.toLowerCase() === 'openai') ?? available[0] ?? ''
	if (!form.platform || !available.includes(form.platform)) {
		form.platform = preferred
		form.template_group_id = 0
		form.source_group_id = 0
	}
	const selectable = groups.value
	const template = selectable.find((group) => /template|模板/i.test(group.group_name))
	if (!form.template_group_id || !selectable.some((group) => Number(group.group_id) === Number(form.template_group_id))) {
		form.template_group_id = Number(template?.group_id || 0)
	}
	if (form.weekly_cost_target <= 0) form.weekly_cost_target = 500
}

function handleProviderChange() {
	form.platform = ''
	form.template_group_id = 0
	form.source_group_id = 0
	resetPlan()
	prepareWizardDefaults()
}

function handleWizardPlatformChange() {
	form.template_group_id = 0
	form.source_group_id = 0
	resetPlan()
	prepareWizardDefaults()
}

// Migration is an explicit choice even before a source has been selected.
const wizardSourceMode = ref<'department' | 'migration'>('department')
const wizardSourceRequired = computed(() => wizardSourceMode.value === 'migration'
	&& !groups.value.some(group => Number(group.group_id) === Number(form.source_group_id) && Number(group.group_id) > 0))

function chooseWizardSource(mode: 'department' | 'migration') {
	if (wizardSourceMode.value === mode) return
	wizardSourceMode.value = mode
	form.source_group_id = 0
	resetPlan()
}

watch(createPlanOpen, open => {
	if (!open && (loading.value || confirming.value)) cancelPlanPreview()
})

const treeHasPlanChanges = computed(() => {
	const mapping = activeMapping.value
	if (!plan.value) return false
	if (!activeMappingID.value || !mapping) return true
	if (selectedUnmanagedRelayIDs.value.size > 0) return true
	const baselineIDs = mapping.group_ids.map((id) => Number(id))
	const planIDs = plan.value.assignments.map((assignment) => Number(assignment.target_group_id || 0))
	if (baselineIDs.length !== planIDs.length || planIDs.some((id, index) => id !== baselineIDs[index])) return true
	const baselineMembers = mapping.member_assignments ?? {}
	const currentMembers: Record<string, number> = {}
	for (const assignment of plan.value.assignments) {
		for (const userID of assignment.user_ids ?? []) currentMembers[String(userID)] = Number(assignment.target_group_id || 0)
	}
	if (Object.keys(baselineMembers).length !== Object.keys(currentMembers).length) return true
	for (const [userID, groupID] of Object.entries(baselineMembers)) {
		if (Number(currentMembers[userID] ?? 0) !== Number(groupID)) return true
	}
	for (const assignment of plan.value.assignments) {
		const groupID = Number(assignment.target_group_id || 0)
		if (!groupID) return true
		if (assignment.current_target_group_name && assignment.target_group_name && assignment.target_group_name !== assignment.current_target_group_name) return true
	}
	if (mapping.account_pools?.length) {
		for (const assignment of plan.value.assignments) {
			const groupID = Number(assignment.target_group_id || 0)
			const pool = mapping.account_pools.find((item) => Number(item.target_group_id) === groupID)
			const before = new Set((pool?.current ?? []).map((account) => account.id))
			const after = new Set((assignment.accounts ?? []).map((account) => account.id))
			if (before.size !== after.size || Array.from(before).some((id) => !after.has(id))) return true
		}
	}
	return false
})

const adoptedTreeUnmanagedMembers = computed(() => {
	if (!plan.value || !selectedUnmanagedRelayIDs.value.size) return []
	return (plan.value.unmanaged_members ?? [])
		.filter((member) => selectedUnmanagedRelayIDs.value.has(member.relay_user_id))
		.map((member) => ({
			relay_user_id: member.relay_user_id,
			name: member.username || member.email || `Relay #${member.relay_user_id}`,
			target_group_ids: member.target_group_ids ?? [],
		}))
})

const pendingAccountChangeCount = computed(() => pendingAccountTransfers.value.reduce(
	(sum, item) => sum + (item.mode === 'move' ? 2 : 1),
	0,
))

const treeChangeCount = computed(() => {
	const mapping = activeMapping.value
	if (!plan.value) return pendingTransfers.value.length + pendingAccountChangeCount.value + selectedUnmanagedRelayIDs.value.size
	if (!mapping) {
		let count = pendingTransfers.value.length + pendingAccountChangeCount.value + selectedUnmanagedRelayIDs.value.size
		for (const assignment of plan.value.assignments) {
			count += 1 + (assignment.user_ids?.length ?? 0) + (assignment.accounts?.length ?? 0)
		}
		return count
	}
	let count = pendingTransfers.value.length + pendingAccountChangeCount.value + selectedUnmanagedRelayIDs.value.size
	const baselineMembers = mapping.member_assignments ?? {}
	const currentMembers: Record<string, number> = {}
	for (const assignment of plan.value.assignments) {
		for (const userID of assignment.user_ids ?? []) currentMembers[String(userID)] = Number(assignment.target_group_id || 0)
	}
	for (const [userID, groupID] of Object.entries(baselineMembers)) {
		if (!(userID in currentMembers) || Number(currentMembers[userID]) !== Number(groupID)) count++
	}
	for (const userID of Object.keys(currentMembers)) {
		if (!(userID in baselineMembers)) count++
	}
	if (mapping.account_pools?.length) {
		const left = new Map<number, Set<number>>()
		for (const pool of mapping.account_pools) left.set(Number(pool.target_group_id), new Set(pool.current.map((account) => account.id)))
		const right = new Map<number, Set<number>>()
		for (const assignment of plan.value.assignments) {
			const groupID = Number(assignment.target_group_id || 0)
			if (!groupID) continue
			right.set(groupID, new Set((assignment.accounts ?? []).map((account) => account.id)))
		}
		for (const groupID of new Set([...left.keys(), ...right.keys()])) {
			const before = left.get(groupID) ?? new Set<number>()
			const after = right.get(groupID) ?? new Set<number>()
			for (const accountID of before) if (!after.has(accountID)) count++
			for (const accountID of after) if (!before.has(accountID)) count++
		}
	}
	for (const assignment of plan.value.assignments) {
		if (!Number(assignment.target_group_id || 0)) {
			count++
			continue
		}
		if (assignment.current_target_group_name && assignment.target_group_name && assignment.target_group_name !== assignment.current_target_group_name) count++
	}
	return count
})

const treeConfirmLabel = computed(() => {
	if (treeSubmissionText.value) return treeSubmissionText.value
	if (awaitingTreeOperation.value) return '等待服务器执行…'
	if (treeBaselineOutdated.value) return '等待刷新方案'
	if (confirming.value || transferReviewLoading.value) return '正在核对预览…'
	const base = '应用改动'
	return treeChangeCount.value > 0 ? `${base}（${treeChangeCount.value} 处改动）` : base
})

const treeInspectorDraftDisabled = computed(() => treeDraftBusy.value || Boolean(activeMappingID.value && treeInspectorMapping.value?.id !== activeMappingID.value))

const treeConfirmationDisabled = computed(() => {
	if (!plan.value || treeInspectorDraftDisabled.value) return true
	return plan.value.group_count === 0
		|| hasTargetNameErrors.value
		|| hasUnreviewedRemovalSources.value
		|| (!activeMappingID.value && selectedUserIDs.value.size === 0 && selectedUnmanagedRelayIDs.value.size === 0)
})

async function scrollToInputs() {
	await nextTick()
	document.getElementById('relay-planning-inputs')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

async function openNewPlan() {
	if (treeDraftBusy.value) return
	treeMode.value = true
	if (activeMappingID.value || !plan.value) {
		if (activeMappingID.value) resetPlan()
		form.department_id = ''
		form.source_group_id = 0
		form.template_group_id = 0
		form.weekly_cost_target = 0
	}
	prepareWizardDefaults()
	wizardSourceMode.value = form.source_group_id ? 'migration' : 'department'
	createStep.value = plan.value && !activeMappingID.value ? 2 : 1
	createPlanOpen.value = true
}

async function previewFromForm() {
	if (createPlanOpen.value && wizardSourceRequired.value) return
	await preview()
	if (pagePreviewController.signal.aborted || !treeMode.value || !plan.value || error.value) return
	if (activeMappingID.value) {
		createPlanOpen.value = false
		ElMessage.info('这个部门已经有方案，已为你打开现有方案。')
		return
	}
	createStep.value = 2
}

function focusTreeMapping(mapping: RelayPlanningMapping) {
	selectedTreeMappingID.value = mapping.id
}

async function selectTreeMapping(mapping: RelayPlanningMapping): Promise<boolean> {
	selectedTreeMappingID.value = mapping.id
	if (treeBaselineOutdated.value && !treeApplication.value) return false
	// A read-only inspection is also a new selection. Retire an older
	// foreground read even when this mapping cannot start a new preview.
	if (activeMappingID.value === mapping.id || replanLocked(mapping)) {
		const pending = pendingTreeSelection.value
		if (pending) {
			pendingTreeSelection.value = null
			if (pending.previewStarted) cancelPlanPreview()
		}
		return activeMappingID.value === mapping.id
	}
	if (pendingTreeSelection.value?.mappingID === mapping.id) return false
	const selection = { mappingID: mapping.id, previewStarted: false }
	const previousMappingID = activeMappingID.value
	pendingTreeSelection.value = selection
	if (!treeApplication.value) treeConfirmOpen.value = false
	let opened = false
	try {
		const application = treeApplication.value
		// The confirmed batch refreshes the baseline before this selection is opened.
		if (application && !await application) return false
		if (pendingTreeSelection.value !== selection || treeBaselineOutdated.value) return false
		const currentMapping = mappings.value.find((item) => item.id === selection.mappingID)
		if (!currentMapping) {
			ElMessage.warning('所选方案已不存在。')
			return false
		}
		if (replanLocked(currentMapping)) {
			ElMessage.warning(currentMapping.alignment === 'operating' ? alignmentText(currentMapping) : containmentTitle(currentMapping))
			return false
		}
		const cached = treePrefetchedPlans.get(currentMapping.id)
		const cachedPlan = cached && Date.now() - cached.at < TREE_PLAN_PREFETCH_TTL && matchesTreePrefetchBaseline(cached.mapping, currentMapping)
			? cached.plan : undefined
		const prefetch = application ? undefined : cachedPlan ?? treePrefetchPromises.get(currentMapping.id)
		selection.previewStarted = true
		opened = await replan(currentMapping, prefetch)
		if (pendingTreeSelection.value !== selection) return false
		treePrefetchedPlans.delete(currentMapping.id)
		delete treeMappingLoads.value[currentMapping.id]
		treeMappingLoadBase.delete(currentMapping.id)
		if (opened) void loadWeekUsage(form.provider_id)
		return opened
	} finally {
		if (pendingTreeSelection.value === selection) {
			if (!opened && !treeBaselineOutdated.value) {
				const previous = mappings.value.find((item) => item.id === previousMappingID)
				selectedTreeMappingID.value = activeMappingID.value ?? previous?.id ?? null
			}
			pendingTreeSelection.value = null
		}
	}
}

async function adjustTreeMapping(mapping: RelayPlanningMapping) {
	selectedTreeMappingID.value = mapping.id
	if (activeMappingID.value !== mapping.id) {
		await selectTreeMapping(mapping)
	}
	await nextTick()
	if (pagePreviewController.signal.aborted) return
	document.querySelector('[data-testid="relay-tree-workbench"]')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

function manageTreeAccounts(mapping: RelayPlanningMapping) {
	manageAccounts(mapping)
}

function addTreeGroup() {
	if (treeInspectorDraftDisabled.value) return
	if (!plan.value) {
		ElMessage.warning(t('relayPlanning.requiredFields'))
		return
	}
	if (!pushTreeUndo()) return
	addSuggestedGroup()
}

function repairTreeIssue(mapping: RelayPlanningMapping, group?: { id: number; name: string }) {
	if (treeDraftBusy.value) return
	if (mapping.active_operation?.pool_receipt_recovery) {
		void recoverPoolReceipt(mapping)
		return
	}
	if (recoveryAvailable(mapping, 'resume')) {
		void reviewRecovery(mapping, 'resume')
		return
	}
	if (recoveryAvailable(mapping, 'restore')) {
		void reviewRecovery(mapping, 'restore')
		return
	}
	if (replanLocked(mapping)) {
		ElMessage.warning(containmentTitle(mapping))
		return
	}
	if (containmentMode(mapping) === 'resume_exact') {
		void replan(mapping)
		return
	}
	treeIssueGroup.value = group
	treeIssueMapping.value = mapping
}

// A repair is reviewed against saved assignments. Do not discard or mix in
// unsaved edits, including queued transfers between other mappings.
const repairDraftPending = computed(() => treeHasPlanChanges.value
	|| pendingTransfers.value.length > 0 || pendingAccountTransfers.value.length > 0)

// Only use Mapping messages for issues not covered by the fresh subscription
// inspection. In particular, "instead of" does not prove the target is absent.
const repairAdvisories = computed(() => {
	const mapping = treeIssueMapping.value
	const group = treeIssueGroup.value
	const differences = group
		? mapping?.alignment_issues?.filter(issue => issue.group_ids?.includes(group.id) && issue.message).map(issue => issue.message) ?? []
		: mapping?.alignment_differences ?? []
	return differences.flatMap(raw => {
		if (/^(unmanaged (relay )?member |member .* is subscribed to target group |mapping member .* is missing from target group )/.test(raw)) return []
		if (raw === 'Account relationship readback is unavailable') return ['无法读取 Relay 账号绑定。请先检查 Relay 连接，再刷新分组映射。']
		const reason = translateWarning(raw)
		if (raw.startsWith('department ')) return [reason + '。' + t('relayPlanning.departmentHelp')]
		if (raw.includes('group') || raw.startsWith('relay groups unavailable')) return [reason + '。请在 Relay 核对分组是否存在且可用，再刷新分组映射。']
		if (raw.includes('multiple mappings')) return [reason + '。多方案分配本身无需修复。']
		return [reason]
	})
})

type RepairOutcome = 'applied' | 'refresh' | 'repair-unknown'

async function finishTreeRepair(result: RepairOutcome, message: string, mapping = treeIssueMapping.value) {
	treeIssueMapping.value = null
	if (!mapping || pageExpired()) return
	if (result === 'applied') ElMessage.success(message)
	else ElMessage.warning(message)
	if (!treeMode.value) {
		await loadMappings({ full: true, refresh: true }).catch(() => {})
		return
	}
	// Repairs change Relay, not the AE assignment or its revision.
	treeWriteState.value = result === 'refresh' ? 'interrupted' : result
	uncertainMapping.value = mapping
	treeBaselineOutdated.value = true
	await refreshTreeBaseline()
}

function invalidateTreePrefetch() {
	prefetchController.abort()
	prefetchController = new AbortController()
	treePrefetchPromises.clear()
	treePrefetchedPlans.clear()
	treeMappingLoads.value = {}
	treeMappingLoadBase.clear()
}

function setTreeMappingLoad(mapping: RelayPlanningMapping, state: MappingLoadState) {
	treeMappingLoadBase.set(mapping.id, mapping)
	treeMappingLoads.value = { ...treeMappingLoads.value, [mapping.id]: state }
}

function prefetchFirstTreeMapping() {
	// One visible plan gets a head start. Other departments wait for intent.
	const first = mappings.value.filter(mapping => mapping.platform.toLowerCase() === 'openai')
		.sort((left, right) => left.department_name.localeCompare(right.department_name, 'zh-CN'))[0]
	if (first) prefetchTreeMapping(first)
}

// Why a mapping cannot be read ahead of time, or null when it can.
function treePrefetchBlockReason(target: RelayPlanningMapping): string | null {
	if (!treeMode.value || pageExpired()) return '页面已关闭'
	if (treeApplication.value) return '正在应用改动，请稍候再操作'
	if (treeBaselineOutdated.value) return '方案状态待核对，请先刷新后再操作'
	const mapping = mappings.value.find(item => item.id === target.id)
	if (!mapping) return '所选方案已不存在'
	if (replanLocked(mapping)) return containmentTitle(mapping)
	if (mapping.status !== 'active' || mapping.active_operation || relayPlanningHasLegacyRetry(mapping)) return '这个方案有未完成的操作，请先点开分组处理'
	return null
}

function startTreePrefetch(mapping: RelayPlanningMapping) {
	const input = canOmitTreeGlobalRank(mapping) ? { omit_global_rank: true } : {}
	setTreeMappingLoad(mapping, { status: 'loading' })
	const signal = prefetchController.signal
	const promise = readRelayState(() => previewRelayReplan(mapping.id, input, signal), signal).then((response) => {
		if (treePrefetchPromises.get(mapping.id) !== promise) return null
		const currentMapping = mappings.value.find(item => item.id === mapping.id)
		if (!currentMapping || !matchesTreePrefetchBaseline(mapping, currentMapping)) {
			setTreeMappingLoad(mapping, { status: 'failed', message: '加载期间方案已更新' })
			return null
		}
		const plan = response.data.data ?? null
		if (plan) {
			treePrefetchedPlans.set(mapping.id, { plan, mapping, at: Date.now() })
			setTreeMappingLoad(mapping, { status: 'ready' })
		} else {
			setTreeMappingLoad(mapping, { status: 'failed', message: '服务端没有返回方案内容' })
		}
		return plan
	}).catch((err: any) => {
		// A hover prefetch is an optimization; the drag flow reports the reason.
		if (treePrefetchPromises.get(mapping.id) === promise) {
			setTreeMappingLoad(mapping, { status: 'failed', message: requestErrorMessage(err, '无法加载方案') })
		}
		return null
	}).finally(() => {
		if (treePrefetchPromises.get(mapping.id) === promise) treePrefetchPromises.delete(mapping.id)
	})
	treePrefetchPromises.set(mapping.id, promise)
}

function prefetchTreeMapping(target: RelayPlanningMapping) {
	if (treePrefetchBlockReason(target) !== null) return
	if (activeMappingID.value === target.id || pendingTreeSelection.value?.mappingID === target.id) return
	if (treePrefetchPromises.has(target.id) || treePrefetchPromises.size >= 2) return
	const mapping = mappings.value.find(item => item.id === target.id)
	if (!mapping) return
	const cached = treePrefetchedPlans.get(mapping.id)
	if (cached && Date.now() - cached.at < TREE_PLAN_PREFETCH_TTL && matchesTreePrefetchBaseline(cached.mapping, mapping)) return
	startTreePrefetch(mapping)
}

// A member is being dragged over (or picked up from) a mapping that is not
// open. Read its plan ahead of the drop, but install nothing while dragging.
function preloadTreeMapping(target: RelayPlanningMapping) {
	const mapping = mappings.value.find(item => item.id === target.id)
	if (!mapping || activeMappingID.value === mapping.id) return
	const blocked = treePrefetchBlockReason(mapping)
	if (blocked !== null) {
		setTreeMappingLoad(mapping, { status: 'blocked', message: blocked })
		return
	}
	const cached = treePrefetchedPlans.get(mapping.id)
	if (cached && Date.now() - cached.at < TREE_PLAN_PREFETCH_TTL && matchesTreePrefetchBaseline(cached.mapping, mapping)) {
		setTreeMappingLoad(mapping, { status: 'ready' })
		return
	}
	if (treePrefetchPromises.has(mapping.id)) {
		if (treeMappingLoads.value[mapping.id]?.status !== 'loading') setTreeMappingLoad(mapping, { status: 'loading' })
		return
	}
	if (treePrefetchPromises.size >= 2) {
		// Both read slots are busy: wait for one to finish instead of opening a third.
		setTreeMappingLoad(mapping, { status: 'loading' })
		const waiting = [...treePrefetchPromises.values()]
		void Promise.race(waiting).then(() => setTimeout(() => {
			if (treeMappingLoads.value[mapping.id]?.status === 'loading' && !treePrefetchPromises.has(mapping.id)) preloadTreeMapping(mapping)
		}, 0))
		return
	}
	startTreePrefetch(mapping)
}

async function handleTreeUnloadedMemberDrop(payload: { mappingID: number; userID: number; targetGroupID: number }) {
	if (rejectBusyDraft()) return
	const mapping = mappings.value.find(item => item.id === payload.mappingID)
	if (!mapping) {
		ElMessage.warning('所选方案已不存在，成员没有移动。')
		return
	}
	const state = treeMappingLoads.value[mapping.id]
	const base = treeMappingLoadBase.get(mapping.id)
	if (state?.status !== 'ready' || !base || !sameTreeBaseline(base, mapping)) {
		ElMessage.warning('方案在加载期间已更新，成员没有移动。请重新拖动。')
		preloadTreeMapping(mapping)
		return
	}
	if (treeHasPlanChanges.value && activeMappingID.value !== mapping.id) {
		ElMessage.warning('当前方案有未应用改动，先应用或撤销后再操作其他方案。')
		return
	}
	const opened = await selectTreeMapping(mapping)
	if (!opened || activeMappingID.value !== mapping.id || !plan.value) {
		ElMessage.warning('方案没有成功打开，成员没有移动。')
		return
	}
	const target = plan.value.assignments.find(item => Number(item.target_group_id || 0) === payload.targetGroupID)
	const source = plan.value.assignments.find(item => (item.user_ids ?? []).includes(payload.userID))
	if (!target || !source) {
		ElMessage.warning('成员或目标分组已不在这个方案里，没有移动。请刷新后再试。')
		return
	}
	if (source.index === target.index) {
		ElMessage.info('这个成员已经在这个分组里了。')
		return
	}
	handleTreeDrop({ userID: payload.userID, assignmentIndex: target.index, copy: false })
}

function cloneJsonState<T>(value: T): T {
	return JSON.parse(JSON.stringify(value)) as T
}

function pushTreeUndo(planChanged = true) {
	if (treeDraftBusy.value) return false
	// Always push: the first pending transfer may happen before any mapping
	// plan has been loaded, and it still must be undoable.
	treeUndoStack.value.push({
		mappingID: activeMappingID.value,
		planChanged,
		assignments: plan.value ? cloneJsonState(plan.value.assignments) as RelayPlanAssignmentSnapshot[] : [],
		selected: new Set(selectedUserIDs.value),
		removed: new Set(removedUserIDs.value),
		sources: { ...removalSources.value },
		actions: cloneJsonState(memberActions.value),
		pending: cloneJsonState(pendingTransfers.value),
		pendingAccounts: cloneJsonState(pendingAccountTransfers.value),
		unmanaged: new Set(selectedUnmanagedRelayIDs.value),
		groupCount: plan.value?.group_count ?? 0,
	})
	if (treeUndoStack.value.length > 30) treeUndoStack.value.shift()
	return true
}

function undoTreeEdit() {
	if (treeDraftBusy.value) return
	const snapshot = treeUndoStack.value.pop()
	if (!snapshot) return
	pendingTransfers.value = cloneJsonState(snapshot.pending ?? [])
	pendingAccountTransfers.value = cloneJsonState(snapshot.pendingAccounts ?? [])
	if (plan.value && snapshot.mappingID === activeMappingID.value) {
		plan.value.assignments = snapshot.assignments as typeof plan.value.assignments
		selectedUserIDs.value = new Set(snapshot.selected)
		removedUserIDs.value = new Set(snapshot.removed)
		removalSources.value = { ...snapshot.sources }
		memberActions.value = cloneJsonState(snapshot.actions)
		selectedUnmanagedRelayIDs.value = new Set(snapshot.unmanaged ?? [])
		plan.value.group_count = snapshot.groupCount ?? plan.value.group_count
		recalculateAssignments()
	}
}

function handleTreeDrop(payload: { userID: number; assignmentIndex: number; copy: boolean }) {
	if (rejectBusyDraft()) return
	if (!plan.value || reviewLocked.value) return
	if (payload.copy) {
		ElMessage.info('同一方案内成员只能移动；跨方案复制请拖到其他方案的分组。')
		return
	}
	if (!plan.value.assignments.some((assignment) => assignment.index === payload.assignmentIndex)) {
		ElMessage.warning('目标分组不在当前方案里，请刷新后重试。')
		return
	}
	if (!pushTreeUndo()) return
	moveCandidate(payload.userID, payload.assignmentIndex)
}

function renameTreeGroup({ mappingId, index, name }: { mappingId: number | null; index: number; name: string }) {
	if (mappingId !== activeMappingID.value || reviewLocked.value) return
	const assignment = plan.value?.assignments.find((item) => item.index === index)
	if (!assignment) return
	const nextName = name.trim()
	if (!nextName || nextName === assignment.target_group_name) return
	if (!pushTreeUndo()) return
	if (assignment.target_group_id) toggleTargetRename(index, true)
	setTargetName(index, nextName)
}

function handleTreeAccountDrop(payload: { accountID: number; assignmentIndex: number; sourceAssignmentIndex?: number; copy: boolean }) {
	if (rejectBusyDraft()) return
	if (!plan.value || reviewLocked.value) {
		ElMessage.warning('当前方案已锁定，不能移动账号。')
		return
	}
	const target = plan.value.assignments.find((assignment) => assignment.index === payload.assignmentIndex)
	if (!target) {
		ElMessage.warning('目标分组不在当前方案里，请刷新后重试。')
		return
	}
	const source = payload.sourceAssignmentIndex !== undefined
		? plan.value.assignments.find((assignment) => assignment.index === payload.sourceAssignmentIndex && (assignment.accounts ?? []).some((account) => account.id === payload.accountID))
		: plan.value.assignments.find((assignment) => (assignment.accounts ?? []).some((account) => account.id === payload.accountID))
	if (!source) {
		ElMessage.warning('这个账号不在当前方案的账号池里，先从「账号」面板加入再拖。')
		return
	}
	if (source.index === target.index) {
		ElMessage.info('这个账号已经在这个分组里了。')
		return
	}
	if ((target.accounts ?? []).some((account) => account.id === payload.accountID)) {
		ElMessage.info(payload.copy ? '目标分组已经有这个账号，没有重复添加。' : '目标分组已经有这个账号。')
		return
	}
	const account = (source.accounts ?? []).find((item) => item.id === payload.accountID)
	if (!account) return
	if (!pushTreeUndo()) return
	if (!payload.copy) removeAccountFromPreviewTarget(source.index, payload.accountID)
	addAccountToPreviewTarget(target.index, account)
	selectedTreeMappingID.value = activeMappingID.value
}

function handleTreeRemove(userID: number) {
	if (rejectBusyDraft()) return
	if (!plan.value || reviewLocked.value) return
	if (!pushTreeUndo()) return
	moveCandidate(userID, null)
}

function handleTreeRemoveAccount(payload: { accountID: number; assignmentIndex: number }) {
	if (rejectBusyDraft()) return
	if (!plan.value || reviewLocked.value) return
	const assignment = plan.value.assignments.find((item) => item.index === payload.assignmentIndex)
	if (!assignment || !(assignment.accounts ?? []).some((account) => account.id === payload.accountID)) return
	if (!pushTreeUndo()) return
	removeAccountFromPreviewTarget(payload.assignmentIndex, payload.accountID)
}

function handleTreeTransfer(payload: Omit<PendingMemberTransfer, 'id'>) {
	if (rejectBusyDraft()) return
	const source = mappings.value.find((mapping) => mapping.id === payload.sourceMappingID)
	const target = mappings.value.find((mapping) => mapping.id === payload.targetMappingID)
	if (!source || !target) {
		ElMessage.warning('没有找到源方案或目标方案，请刷新后再试。')
		return
	}
	if (source.id === target.id) {
		ElMessage.warning('同一方案内请直接拖动成员，不需要跨方案转移。')
		return
	}
	if (source.provider_id !== target.provider_id || source.platform !== target.platform) {
		ElMessage.warning('只能在同 Provider、同平台的方案之间转移成员。')
		return
	}
	if (mappingLocked(source) || mappingLocked(target)) {
		ElMessage.warning('源方案或目标方案当前已锁定，不能转移成员。')
		return
	}
	const targetAssignments = target.id === activeMappingID.value && plan.value
		? Object.fromEntries(plan.value.assignments.flatMap((assignment) => (assignment.user_ids ?? []).map((id) => [String(id), Number(assignment.target_group_id || 0)])))
		: (target.member_assignments ?? {})
	if (Object.keys(targetAssignments).some((rawID) => Number(rawID) === payload.userID)) {
		ElMessage.info('该成员已经在目标方案里。')
		return
	}
	if (pendingTransfers.value.some((item) => item.userID === payload.userID && item.targetMappingID === payload.targetMappingID)) {
		ElMessage.info('该成员已经有一个待应用到目标方案的改动。')
		return
	}
	const hadPlanEdits = treeHasPlanChanges.value
	if (!pushTreeUndo(false)) return
	pendingTransfers.value.push({ ...payload, id: crypto.randomUUID() })
	ElMessage.success(`已加入待应用：${payload.mode === 'copy' ? '复制' : '移动'} ${payload.userName} → ${payload.targetMappingName} · ${payload.targetGroupName}（尚未写入 Relay）`)
	if (!plan.value) {
		void selectTreeMapping(source)
	} else if (!hadPlanEdits && target.id !== activeMappingID.value) {
		// Opening the destination mapping makes its upstream Accounts editable;
		// only auto-switch when the source plan has no local edits to lose.
		void selectTreeMapping(target)
	}
}

function removePendingTransfer(id: string) {
	if (!pushTreeUndo(false)) return
	pendingTransfers.value = pendingTransfers.value.filter((item) => item.id !== id)
	if (treeConfirmOpen.value) {
		treeConfirmOpen.value = false
		void requestTreeConfirmation()
	}
}

function clearPendingTransfers() {
	if (!pushTreeUndo(false)) return
	pendingTransfers.value = []
}

function handleTreeTransferAccount(payload: PendingAccountTransferPayload) {
	if (rejectBusyDraft()) return
	const mapping = mappings.value.find((item) => item.id === payload.mappingID)
	if (!mapping) {
		ElMessage.warning('没有找到目标方案，请刷新后再试。')
		return
	}
	if (mappingLocked(mapping)) {
		ElMessage.warning('当前方案已锁定，不能转移账号。')
		return
	}
	if (pendingAccountTransfers.value.some((item) => item.accountID === payload.accountID && item.mappingID === payload.mappingID && item.targetGroupIndex === payload.targetGroupIndex)) {
		ElMessage.info('该账号已有待应用到目标组的改动。')
		return
	}
	const targetPool = (mapping.account_pools ?? []).find((pool) => Number(pool.target_group_id) === Number(payload.targetGroupID))
	if (targetPool?.current?.some((account) => account.id === payload.accountID)) {
		ElMessage.info('该组已有这个账号。')
		return
	}
	const hadPlanEdits = treeHasPlanChanges.value
	if (!pushTreeUndo(false)) return
	pendingAccountTransfers.value.push({ ...payload, id: crypto.randomUUID() })
	ElMessage.success(`已加入待应用：${payload.mode === 'copy' ? '复制' : '移动'}账号 ${payload.accountName} → ${payload.mappingName} · ${payload.targetGroupName}（尚未写入 Relay）`)
	if (!plan.value) {
		void selectTreeMapping(mapping)
	} else if (!hadPlanEdits && mapping.id !== activeMappingID.value) {
		void selectTreeMapping(mapping)
	}
}

function handleTreeRetargetAccountTransfer(payload: PendingAccountRetarget) {
	if (rejectBusyDraft()) return
	const index = pendingAccountTransfers.value.findIndex((item) => item.id === payload.id)
	if (index < 0) return
	if (!pushTreeUndo(false)) return
	if (payload.cancel) {
		pendingAccountTransfers.value.splice(index, 1)
		ElMessage.info('已取消该待应用账号改动')
		return
	}
	if (payload.targetGroupIndex === undefined || payload.targetGroupID === undefined) return
	const current = pendingAccountTransfers.value[index]
	const accountMapping = mappings.value.find((item) => item.id === current.mappingID)
	if (accountMapping && mappingLocked(accountMapping)) {
		ElMessage.warning('当前方案已锁定，不能调整待应用账号改动。')
		return
	}
	pendingAccountTransfers.value.splice(index, 1, {
		...current,
		targetGroupIndex: payload.targetGroupIndex,
		targetGroupID: payload.targetGroupID,
		targetGroupName: payload.targetGroupName ?? current.targetGroupName,
	})
	ElMessage.success('已更新待应用账号目标组')
}

function removePendingAccountTransfer(id: string) {
	if (!pushTreeUndo(false)) return
	pendingAccountTransfers.value = pendingAccountTransfers.value.filter((item) => item.id !== id)
}

function handleTreeRetargetTransfer(payload: PendingMemberRetarget) {
	if (rejectBusyDraft()) return
	const index = pendingTransfers.value.findIndex((item) => item.id === payload.id)
	if (index < 0) return
	if (!pushTreeUndo(false)) return
	if (payload.cancel) {
		pendingTransfers.value.splice(index, 1)
		ElMessage.info('已取消该待应用跨方案改动')
		return
	}
	if (payload.targetMappingID === undefined || payload.targetGroupIndex === undefined || payload.targetGroupID === undefined) return
	const current = pendingTransfers.value[index]
	const transferTarget = mappings.value.find((item) => item.id === payload.targetMappingID)
	const transferSource = mappings.value.find((item) => item.id === current.sourceMappingID)
	if ((transferTarget && mappingLocked(transferTarget)) || (transferSource && mappingLocked(transferSource))) {
		ElMessage.warning('源方案或目标方案已锁定，不能调整待应用成员改动。')
		return
	}
	pendingTransfers.value.splice(index, 1, {
		...current,
		targetMappingID: payload.targetMappingID,
		targetMappingName: payload.targetMappingName ?? current.targetMappingName,
		targetGroupIndex: payload.targetGroupIndex,
		targetGroupID: payload.targetGroupID,
		targetGroupName: payload.targetGroupName ?? current.targetGroupName,
	})
	ElMessage.success('已更新待应用目标')
}

const planCancelsOrMovesRelay = computed(() => (plan.value?.target_summaries ?? []).some((summary) => (
	(summary.subscriptions ?? []).some((change) => change.action === 'remove') || (summary.api_keys ?? []).length > 0
)))

function handleTreeRemovalSource(userID: number, groupID: number) {
	if (Number(removalSources.value[String(userID)] ?? 0) === Number(groupID)) return
	if (!pushTreeUndo()) return
	setMemberSource(userID, groupID)
}

// The reviewer picked join-only or migrate for a member joining from the unassigned
// tray; the draft changes, so the confirmation is previewed again from the server.
async function handleTreeMemberSource(userID: number, groupID: number) {
	if (treeDraftBusy.value || confirming.value || !treeConfirmOpen.value) return
	if (Number(memberSources.value[String(userID)] ?? 0) === Number(groupID)) return
	if (!pushTreeUndo()) return
	treeConfirmOpen.value = false
	setMemberSource(userID, groupID)
	await requestTreeConfirmation()
}

function handleTreeToggleUnmanaged(relayUserID: number, selected: boolean) {
	if (selectedUnmanagedRelayIDs.value.has(relayUserID) === selected) return
	if (!pushTreeUndo()) return
	toggleUnmanagedRelayUser(relayUserID, selected)
}

function openTreeCopy(userID: number) {
	if (!activeMapping.value) {
		ElMessage.info('请先打开源方案。')
		return
	}
	copyUserID.value = userID
	copyUserName.value = candidateLabel(userID)
	copySourceMapping.value = activeMapping.value
	copyInitialMappingID.value = null
	copyInitialGroupID.value = null
	copyDialogOpen.value = true
}

function openTreeCopyTo(payload: { userID: number; mappingID: number; groupID: number; sourceMappingID?: number; userName?: string }) {
	const source = payload.sourceMappingID
		? mappings.value.find((mapping) => mapping.id === payload.sourceMappingID) ?? null
		: activeMapping.value
	const target = mappings.value.find((mapping) => mapping.id === payload.mappingID)
	if (!source) {
		ElMessage.warning('没有找到源方案，请重新打开源方案后再复制成员。')
		return
	}
	if (!target) {
		ElMessage.warning('没有找到目标方案，请刷新后重试。')
		return
	}
	if (target.provider_id !== source.provider_id || target.platform !== source.platform) {
		ElMessage.warning('只能在同 Provider、同平台的方案之间复制成员。')
		return
	}
	copyUserID.value = payload.userID
	copyUserName.value = payload.userName || candidateLabel(payload.userID)
	copySourceMapping.value = source
	copyInitialMappingID.value = payload.mappingID
	copyInitialGroupID.value = payload.groupID
	copyDialogOpen.value = true
}

function confirmTreeCopy({ mapping: target, groupID }: { mapping: RelayPlanningMapping; groupID: number }) {
	const source = copySourceMapping.value
	const userID = copyUserID.value
	if (!source || !userID || treeDraftBusy.value) return
	const sourceID = Number(source.member_assignments?.[String(userID)] ?? 0)
	const groups = providers.value.find(item => item.id === source.provider_id)?.groups
	const groupName = (id: number) => groups?.find(group => Number(group.group_id) === id)?.group_name || `分组 #${id}`
	const targetIndex = target.group_ids.indexOf(groupID)
	if (targetIndex < 0 || !sourceID) {
		ElMessage.warning('分组或成员关系已变化，请刷新后重试。')
		return
	}
	copyDialogOpen.value = false
	handleTreeTransfer({
		mode: 'copy', userID, userName: copyUserName.value,
		sourceMappingID: source.id, sourceMappingName: source.department_name,
		sourceGroupIndex: source.group_ids.indexOf(sourceID), sourceGroupName: groupName(sourceID),
		targetMappingID: target.id, targetMappingName: target.department_name,
		targetGroupID: groupID, targetGroupIndex: targetIndex, targetGroupName: groupName(groupID),
	})
}

async function retryFailedExecution() {
	const mapping = activeMapping.value
	if (!mapping || treeDraftBusy.value) return
	if (await replan(mapping)) await requestTreeConfirmation()
}

// A batch can change mappings other than the currently selected one.
// Extra membership only writes the destination. Moving also owns the source.
const reviewedTransfers = shallowRef(new Map<number, RelayPlanningMapping>())
const transferReviewUnavailable = computed(() => {
	if (!treeConfirmOpen.value || treeApplication.value) return false
	const ids = new Set(pendingAccountTransfers.value.map(item => item.mappingID))
	for (const item of pendingTransfers.value) {
		ids.add(item.targetMappingID)
		if (item.mode === 'move') ids.add(item.sourceMappingID)
	}
	for (const id of ids) {
		const current = currentReviewMapping(reviewedTransfers.value.get(id))
		if (!current || mappingLocked(current)) return true
	}
	return false
})

async function requestTreeConfirmation() {
	if (pageExpired() || !plan.value || confirming.value || treeDraftBusy.value) return false
	try {
		reviewedTransfers.value = new Map(mappings.value.map(mapping => [mapping.id, mapping]))
		await requestReviewedConfirmation()
		if (confirmDialogOpen.value) {
			confirmDialogOpen.value = false
			const reviewed = plan.value
			transferReviews.value = []
			if (pendingTransfers.value.length) {
				transferReviewLoading.value = true
				try {
					const reviews = await previewMemberTransfers(pendingTransfers.value)
					if (pageExpired() || reviewed !== plan.value || treePlanLoading.value || treeBaselineOutdated.value) return false
					transferReviews.value = reviews
				} finally {
					transferReviewLoading.value = false
				}
			}
			treeConfirmOpen.value = true
		}
		return treeConfirmOpen.value
	} catch (err: any) {
		if (await recoverExistingMapping(err) || pageExpired()) return false
		ElMessage.error(isNetworkInterruption(err) ? '网络中断，暂时无法核对改动。草稿已保留，请稍后重试。' : requestErrorMessage(err, t('relayPlanning.refreshPlanFailed')))
		return false
	}
}

async function confirmWizard() {
	if (wizardSourceRequired.value) return
	const opened = await requestTreeConfirmation()
	if (opened) {
		createStep.value = 3
		createPlanOpen.value = false
	}
}

async function executeTreeConfirmation() {
	if (treeDraftBusy.value || confirming.value || accountSaving.value || !treeConfirmOpen.value) return
	if (executionUnavailable.value || (plan.value?.global_rank_omitted && !canOmitTreeGlobalRank(activeMapping.value))) {
		treeConfirmOpen.value = false
		ElMessage.warning('方案状态有变化，请重新核对改动。')
		return
	}
	if (treeDetailsLoading.value || treeDetailsError.value || transferReviewUnavailable.value) return
	const application = applyTreeConfirmation()
	treeApplication.value = application
	try {
		await application
	} finally {
		treeConfirmOpen.value = false
		treeApplication.value = null
		scheduleOperationPoll()
	}
}

async function applyTreeConfirmation() {
	const pending = [...pendingTransfers.value]
	const pendingAccounts = [...pendingAccountTransfers.value]
	const hasPlanChanges = treeHasPlanChanges.value
	const draftMappingID = accountMappingID.value
	const affectsAccountDraft = draftMappingID !== null && (
		(hasPlanChanges && draftMappingID === activeMappingID.value)
		|| pending.some((item) => item.sourceMappingID === draftMappingID || item.targetMappingID === draftMappingID)
		|| pendingAccounts.some((item) => item.mappingID === draftMappingID)
	)
	invalidateTreePrefetch()
	if (!hasPlanChanges && !pending.length && !pendingAccounts.length) {
		ElMessage.info('没有需要应用的改动')
		return true
	}
	if (hasPlanChanges) {
		const applied = await executeConfirmed(false)
		if (!applied) return false
		treeUndoStack.value = []
		selectedUnmanagedRelayIDs.value = new Set()
		removedUserIDs.value = new Set()
		removalSources.value = {}
		memberActions.value = {}
	}
	treeWriteState.value = hasPlanChanges ? 'applied' : null
	try {
		if (pending.length) await applyPendingMemberTransfers(transferReviews.value, hasPlanChanges)
		if (pendingAccounts.length) await applyPendingAccountTransfers(pendingAccounts)
	} catch (error) {
		// No more writes once a batch is interrupted. A lost write response
		// must be distinguished from a failed read before the next write.
		if (!uncertainMapping.value) {
			const partial = treeWriteState.value === 'applied'
			treeWriteState.value = 'interrupted'
			if (!pageExpired()) {
				ElMessage.error((partial ? '部分改动已生效。' : '') + requestErrorMessage(error, '改动未完成，请重新核对。'))
			}
			if (!partial && isNetworkInterruption(error)) return false
		}
	}
	if (pendingTransfers.value.length < pending.length || pendingAccountTransfers.value.length < pendingAccounts.length) {
		treeUndoStack.value = []
	}
	if (pageExpired()) return false
	if (affectsAccountDraft && accountMappingID.value === draftMappingID) closeManagedAccountDraft()
	treeBaselineOutdated.value = true
	// Acknowledge only the entire confirmed batch. Keep treeApplication
	// pending so edits and queued selections still wait for a fresh baseline.
	if (treeWriteState.value === 'applied') treeConfirmOpen.value = false
	return refreshTreeBaseline()
}

function markUncertainWrite(mapping: RelayPlanningMapping | null) {
	uncertainMapping.value = mapping
	treeWriteState.value = 'unknown'
}

// Only settle the transfers for the destination whose receipt was lost.
// A move also needs a verified absence at the source.
function reconcileTransfers(before: RelayPlanningMapping, current: RelayPlanningMapping) {
	if (current.active_operation || current.status !== 'active') return
	pendingTransfers.value = pendingTransfers.value.filter(item => {
		if (item.targetMappingID !== current.id || current.member_assignments?.[item.userID] !== item.targetGroupID) return true
		const source = mappings.value.find(mapping => mapping.id === item.sourceMappingID)
		return item.mode === 'move' && (!source || !!source.member_assignments?.[item.userID])
	})
	const pool = (id: number) => current.account_pools?.find(p => p.target_group_id === id)?.current
	pendingAccountTransfers.value = pendingAccountTransfers.value.filter(item => {
		if (item.mappingID !== current.id) return true
		const target = item.targetGroupID || before.group_ids[item.targetGroupIndex]
		if (!pool(target)?.some(account => account.id === item.accountID)) return true
		return item.mode === 'move' && pool(before.group_ids[item.sourceGroupIndex])?.some(account => account.id === item.accountID) !== false
	})
}

async function refreshTreeBaseline(discardUnverified = false) {
	if (pagePreviewController.signal.aborted || treeBaselineRefreshing.value) return false
	treeBaselineRefreshing.value = true
	treeRefreshError.value = ''
	awaitingTreeOperation.value = false
	invalidateTreePrefetch()
	const state = treeWriteState.value
	let verified = false
	let missingSubscriptions = false
	try {
		// A summary only contains local assignments. Request fresh Relay facts,
		// then rebuild the plan before exposing a new count or accepting edits.
		const before = uncertainMapping.value
		for (const delay of [0, 450, 1200]) {
			if (delay) await new Promise(resolve => setTimeout(resolve, delay))
			const read = await loadMappings({ full: true, refresh: true })
			if (read === null || pagePreviewController.signal.aborted) return false
			const current = before && mappings.value.find(item => item.id === before.id)
			missingSubscriptions = Boolean(state !== 'unknown' && before && (!current || current.alignment === 'unknown') && !current?.active_operation)
			if (missingSubscriptions) continue
			const active = activeMapping.value ?? (activeMappingID.value === null && plan.value ? existingMappingFor(plan.value) : null)
			if (state === 'unknown' || state === 'repair-unknown') {
				const watched = current ?? active
				if (watched && isOperatingMapping(watched)) {
					awaitingTreeOperation.value = true
					treeRefreshError.value = '服务端正在执行，完成后会自动刷新。'
					return false
				}
			}
			if (state === 'repair-unknown' && !current?.active_operation && current?.alignment !== 'aligned'
				&& (!discardUnverified || current?.alignment !== 'drifted')) continue
			if (!discardUnverified && state === 'unknown') {
				if (current && sameTreeBaseline(before, current) && !current.active_operation && !replanLocked(current)) continue
				if (before ? !current : !active) continue
			}
			if (before && current) reconcileTransfers(before, current)
			if (active && !replanLocked(active) && !active.active_operation) {
				const openingNew = activeMappingID.value === null
				if (!await replan(active, undefined, openingNew)) return false
				if (read !== mappingsRequest || pagePreviewController.signal.aborted) return false
			} else if (activeMappingID.value !== null || state) {
				resetReviewedPlan()
			}
			if (state === 'unknown' && treeMode.value && !discardUnverified) {
				// A new revision is not a receipt for this specific operation.
				ElMessage.info('连接曾中断，已重新读取方案。请核对当前状态，未自动重复提交。')
				treeUndoStack.value = []
			}
			verified = true
			uncertainMapping.value = null
			treeWriteState.value = null
			treeBaselineOutdated.value = false
			return true
		}
		return false
	} catch {
		return false
	} finally {
		if (!verified && !awaitingTreeOperation.value) {
			if (missingSubscriptions) treeRefreshError.value = '无法读取 Relay 成员订阅，请重试刷新后再核对。不要重复提交。'
			else if (state === 'repair-unknown') treeRefreshError.value = '修复结果尚未确认。请重试刷新，核对 Relay 最新状态，避免重复提交。'
			else if (state === 'applied') treeRefreshError.value = '改动已应用，未能读取 Relay 最新状态。请重试刷新，无需再次提交。'
			else if (state === 'unknown') treeRefreshError.value = '连接中断，提交结果尚未确认。请重试刷新，避免重复提交。'
			else treeRefreshError.value = '未能读取 Relay 最新状态，请重试刷新。'
		}
		treeBaselineRefreshing.value = false
		scheduleOperationPoll()
	}
}

// The forms default to one provider, but the workbench spans all providers.
// A refresh may observe a newer saved revision of the already open plan.
function reconcileOpenTree(refresh: boolean) {
	const opened = openedTreeMapping.value
	if (!opened || opened.id !== activeMappingID.value || treeDraftBusy.value || executing.value) return
	const latest = activeMapping.value
	const changed = !latest || !sameTreeBaseline(opened, latest)
	if (!changed && (!refresh || opened.account_management_initialized)) return

	// Drift between saved and live bindings is not by itself a user edit.
	const edited = treeUndoStack.value.some(entry => entry.mappingID === opened.id && entry.planChanged)
		|| pendingTransfers.value.length || pendingAccountTransfers.value.length || selectedUnmanagedRelayIDs.value.size
	if (edited && !changed) return
	treeConfirmOpen.value = false
	cancelPlanPreview()
	if (edited) {
		treeDraftConflict.value = true
		treeBaselineOutdated.value = true
		return
	}
	resetReviewedPlan()
	if (latest && !replanLocked(latest)) void selectTreeMapping(latest)
}

async function discardUnverifiedDraft() {
	if (treeApplication.value || treeBaselineRefreshing.value) return
	try {
		await ElMessageBox.confirm('提交结果仍未知。放弃本地草稿不会撤销已发出的改动，也不会再次提交。', '放弃草稿并重新读取 Relay？', {
			confirmButtonText: '放弃并重载', cancelButtonText: '保留草稿', type: 'warning',
		})
	} catch {
		return
	}
	if (!await refreshTreeBaseline(true)) return
	treeUndoStack.value = []
	pendingTransfers.value = []
	pendingAccountTransfers.value = []
}

const manualRefresh = ref(false)
const refreshingTree = computed(() => manualRefresh.value || treeBaselineRefreshing.value || mappingsLoading.value || treeDetailsLoading.value)

async function refreshPageMappings() {
	if (manualRefresh.value || (treeMode.value && (mappingsLoading.value || treeDetailsLoading.value))) return
	manualRefresh.value = true
	try {
		await refreshMappingsOnce()
	} finally {
		manualRefresh.value = false
	}
}

async function refreshMappingsOnce() {
	if (pagePreviewController.signal.aborted || treeApplication.value || treeBaselineRefreshing.value) return
	if (!treeBaselineOutdated.value) {
		if (treeMode.value) void loadWeekUsage(form.provider_id, true)
		await loadMappings({ refresh: true }).catch(() => {})
		return
	}
	if (treeDraftConflict.value) {
		try {
			await ElMessageBox.confirm('将清除本地草稿和待应用的转移。此操作不会修改 Relay。', '放弃本地草稿并重新加载？', {
				confirmButtonText: '放弃并重载', cancelButtonText: '保留草稿', type: 'warning',
			})
		} catch {
			return
		}
	}
	if (treeWriteState.value === 'repair-unknown') {
		// This explicit re-read may expose any remaining drift for a new review;
		// never switch the administrator into a replan after a lost receipt.
		await refreshTreeBaseline(true)
		return
	}
	if (!await refreshTreeBaseline()) return
	if (treeDraftConflict.value) {
		treeDraftConflict.value = false
		treeUndoStack.value = []
		pendingTransfers.value = []
		pendingAccountTransfers.value = []
	}
	const selected = mappings.value.find((mapping) => mapping.id === selectedTreeMappingID.value)
	if (selected && selected.id !== activeMappingID.value) await selectTreeMapping(selected)
}

// Review the target plans before confirmation. A cross-mapping write must use
// the reviewed steps, including their exact source and selected Key set.
async function previewMemberTransfers(transfers: PendingMemberTransfer[], afterWrite = false) {
	const signal = afterWrite ? undefined : pagePreviewController.signal
	const reviews = []
	const grouped = new Map<number, PendingMemberTransfer[]>()
	for (const transfer of transfers) {
		const list = grouped.get(transfer.targetMappingID) ?? []
		list.push(transfer)
		grouped.set(transfer.targetMappingID, list)
	}
	for (const [targetMappingID, items] of grouped) {
		const base = await readRelayState(() => previewRelayReplan(targetMappingID, replanInput(targetMappingID, {}), signal), signal)
		const basePlan = base.data.data
		if (!basePlan) throw new Error('目标方案预检失败')
		const assignments = cloneJsonState(basePlan.assignments)
		const memberActions: Record<string, RelayPlanningMemberAction> = {}
		for (const item of items) {
			if (assignments.some((assignment) => (assignment.user_ids ?? []).includes(item.userID))) {
				throw new Error(`成员 ${item.userName} 已经在目标方案里`)
			}
			const target = (Number(item.targetGroupID) > 0
				? assignments.find((assignment) => Number(assignment.target_group_id || 0) === Number(item.targetGroupID))
				: assignments.find((assignment) => assignment.index === item.targetGroupIndex))
			if (!target) throw new Error(`目标分组不存在：${item.targetGroupName}`)
			target.user_ids = [...(target.user_ids ?? []), item.userID]
			memberActions[String(item.userID)] = {
				mode: item.mode === 'copy' ? 'add_additionally' : 'move_here',
				from_mapping_id: item.sourceMappingID,
			}
		}
		const selected = Array.from(new Set(assignments.flatMap((assignment) => assignment.user_ids ?? [])))
		const preview = await readRelayState(() => previewRelayReplan(targetMappingID, replanInput(targetMappingID, {
			selected_user_ids: selected,
			assignments,
			member_actions: memberActions,
		}), signal), signal)
		const planOut = preview.data.data
		if (!planOut?.relationship_fingerprint) throw new Error('目标方案预检失败')
		reviews.push({ targetMappingID, planOut, selected, assignments, memberActions, items: cloneJsonState(items) })
	}
	return reviews
}

async function executeTransfer(mappingID: number, request: RelayPlanningExecuteRequest) {
	if (!ownsSession()) throw new Error(t('relayPlanning.reviewUnavailable'))
	const before = mappings.value.find(mapping => mapping.id === mappingID)
	if (!before) throw new Error('未找到目标方案，请刷新后重新核对。')
	try {
		const result = await executeRelayReplan(mappingID, replanInput(mappingID, request))
		if (!result.data.data || executionInterrupted(result.data.data)) throw new Error(t('relayPlanning.executionInterrupted'))
		treeWriteState.value = 'applied'
	} catch (error) {
		if (isNetworkInterruption(error)) markUncertainWrite(before)
		throw error
	}
}

async function applyPendingMemberTransfers(reviews: Awaited<ReturnType<typeof previewMemberTransfers>>, earlierWrite: boolean) {
	for (const review of reviews) {
		if (!ownsSession()) return
		// A previous write may have edited this very destination. Rebuild from
		// its current bindings so an earlier removal cannot be added back.
		const next = earlierWrite ? (await previewMemberTransfers(review.items, true))[0] : review
		const reviewed = review.planOut
		const { targetMappingID, planOut, selected, assignments, memberActions } = next
		if (planOut.effects_fingerprint !== reviewed.effects_fingerprint
			|| (!reviewed.effects_fingerprint && planOut.relationship_fingerprint !== reviewed.relationship_fingerprint)) {
			throw new Error('目标方案的改动已变化。已停止后续操作，请重新核对。')
		}
		await executeTransfer(targetMappingID, {
			provider_id: planOut.provider_id,
			department_id: planOut.department_id,
			platform: planOut.platform,
			template_group_id: planOut.template_group_id,
			source_group_id: planOut.source_group_id,
			weekly_cost_target: planOut.weekly_cost_target,
			selected_user_ids: selected,
			assignments,
			member_actions: memberActions,
			expected_relationship_fingerprint: planOut.relationship_fingerprint,
			expected_effects_fingerprint: planOut.effects_fingerprint,
			operation_key: crypto.randomUUID(),
		})
		earlierWrite = true
		pendingTransfers.value = pendingTransfers.value.filter((item) => item.targetMappingID !== targetMappingID)
	}
}

const mergedMappingID = ref<number | null>(null)
const mergedMappingNotice = ref<HTMLElement | null>(null)

// The source no longer exists after a merge. Retire the review before
// refreshing so a slow or failed list request cannot replay its old ID.
async function finishMappingMerge(sourceID: number, destinationID: number, receipt?: RelayPlanningExecution) {
	if (activeMappingID.value === sourceID) {
		resetPlan()
		if (receipt) lastExecution.value = receipt
	}
	if (selectedTreeMappingID.value === sourceID) selectedTreeMappingID.value = destinationID
	mergedMappingID.value = destinationID
	mappings.value = mappings.value.filter(row => row.id !== sourceID)
	await loadMappings({ refresh: true }).catch(() => null)
	if (pageExpired() || mergedMappingID.value !== destinationID) return
	const index = mappings.value.findIndex(row => row.id === destinationID)
	if (index >= 0) mappingPage.value = Math.floor(index / mappingPageSize) + 1
	await nextTick()
	if (!pageExpired()) mergedMappingNotice.value?.focus()
}

async function reviewRecovery(mapping: RelayPlanningMapping, direction: 'resume' | 'restore') {
	if (pageExpired() || !mapping.active_operation || recoveryLoading.value) return
	recoveryMapping.value = mapping
	recoveryDirection.value = direction
	recoveryPreview.value = null
	recoveryError.value = ''
	recoveryDialogOpen.value = true
	recoveryLoading.value = true
	try {
		const response = await previewRelayPlanningRecovery(mapping.active_operation.id, direction)
		if (pageExpired() || !recoveryDialogOpen.value) return
		recoveryPreview.value = response.data.data ?? null
	} catch (requestError) {
		if (pageExpired() || !recoveryDialogOpen.value) return
		recoveryError.value = requestErrorMessage(requestError, t('relayPlanning.recoveryPreviewFailed'))
	} finally {
		recoveryLoading.value = false
	}
}

const repairRecovery = computed(() => Boolean(recoveryPreview.value?.repair_items?.length))
const repairRecoveryBlocked = computed(() => repairRecovery.value && treeMode.value && repairDraftPending.value)
const repairBlockerMessage = '订阅或 API Key 关系已变化，已停止执行。请人工核对 Relay 和方案中的成员归属。'

async function confirmRecovery() {
	const preview = recoveryPreview.value
	if (pageExpired() || !preview || recoveryUnavailable.value || preview.external_blocker || repairRecoveryBlocked.value || recoveryConfirming.value) return
	recoveryConfirming.value = true
	recoveryError.value = ''
	try {
		const result = (await confirmRelayPlanningRecovery(preview.operation.id, {
			direction: preview.direction,
			expected_baseline_revisions: preview.baseline_revisions,
			expected_relationship_fingerprint: preview.relationship_fingerprint,
		}, repairRecovery.value)).data.data
		if (pageExpired() || recoveryPreview.value !== preview) return
		if (repairRecovery.value) {
			recoveryDialogOpen.value = false
			await finishTreeRepair('applied', '修复已完成，正在刷新分组映射。', recoveryMapping.value)
			return
		}
		ElMessage.success(t(preview.direction === 'resume' ? 'relayPlanning.resumeCompleted' : 'relayPlanning.restoreCompleted'))
		recoveryDialogOpen.value = false
		if (result?.lifecycle === 'applied' && result.merged_mapping_id && result.merged_source_id) {
			await finishMappingMerge(result.merged_source_id, result.merged_mapping_id)
		} else {
			await loadMappings()
		}
	} catch (requestError) {
		if (pageExpired() || recoveryPreview.value !== preview) return
		const { response } = requestError as {
			response?: { status?: number; data?: { details?: {
				error_code?: string
				current_preview?: RelayPlanningRecoveryPreview
			} } }
		}
		const details = response?.data?.details
		if (details?.error_code === 'merge_relationship_changed' || (details?.error_code === 'stale_recovery_preview' && !details.current_preview)) {
			recoveryPreview.value = null
			recoveryError.value = requestErrorMessage(requestError, t('relayPlanning.recoveryConfirmFailed'))
			return
		}
		if (preview.repair_items?.length) {
			// Recovery can commit individual steps before the server reports an
			// error. Never keep the previous confirmation live after an attempt.
			if (!response?.status || response.status === 408 || response.status === 422 || response.status >= 500) {
				recoveryDialogOpen.value = false
				recoveryPreview.value = null
				await finishTreeRepair('repair-unknown', '修复结果尚未确认，正在核对 Relay，未自动重复提交。', recoveryMapping.value)
				return
			}
			if (response.status === 409 && details?.error_code === 'relationship_operation_blocked_external') {
				recoveryPreview.value = null
				recoveryError.value = repairBlockerMessage
				return
			}
			if (!details?.current_preview?.repair_items?.length) {
				recoveryPreview.value = null
				recoveryError.value = '修复未完成，请关闭后重新核对当前订阅。'
				return
			}
		}
		if (isRequestTimeout(requestError)) {
			// The recovery may still be running server-side; refresh and let the
			// operation poller report the real outcome instead of a false failure.
			await loadMappings().catch(() => {})
			if (pageExpired()) return
			const refreshed = mappings.value.find((item) => item.id === recoveryMapping.value?.id)
			if (refreshed && isOperatingMapping(refreshed)) {
				ElMessage.info(t('relayPlanning.operationStillRunning'))
				recoveryDialogOpen.value = false
				return
			}
		}
		if (response?.status === 409 && details?.current_preview) recoveryPreview.value = details.current_preview
		recoveryError.value = requestErrorMessage(requestError, t('relayPlanning.recoveryConfirmFailed'))
	} finally {
		recoveryConfirming.value = false
	}
}

function labeledWarningReference(id: string, label?: string): string {
  return label ? `${id} (${label})` : id
}

const planWarnings = computed(() => {
	const current = plan.value
	if (!current) return []
	return (current.warnings ?? []).flatMap(warning => {
		if (warning !== 'user is not a member of the selected source group') return [translateWarning(warning)]
		const affected = current.candidates.filter(candidate => candidate.warnings?.includes(warning))
		if (!affected.length) return [translateWarning(warning)]
		return [true, false].flatMap(selected => {
			const users = affected.filter(candidate => selectedUserIDs.value.has(candidate.user_id) === selected)
				.map(candidate => '#' + candidate.user_id).join(', ')
			return users ? [t(selected ? 'relayPlanning.selectedSourceWarning' : 'relayPlanning.unselectedSourceWarning', { users })] : []
		})
	})
})

const departmentMismatch = computed(() => !treeMode.value && activeMappingID.value !== null && !!plan.value && form.department_id !== plan.value.department_id)
const departmentReview = computed(() => {
	const current = plan.value
	const change = current?.department_change
	if (!current || !change) return ''
	const lines = [t('relayPlanning.departmentReview', { id: current.mapping_id ?? activeMappingID.value ?? '—', source: change.source_department_id, name: current.department_name, department: change.department_id })]
	if (change.destination_id) {
		const assignments = (members: Record<string, number | string>) => Object.entries(members).map(([id, group]) => '#' + id + ' → #' + group).join(', ') || '—'
		const groups = new Set<number | string>(change.destination_group_ids)
		const retained = change.destination_assignments ?? {}
		lines.push(t('relayPlanning.departmentMerge', { id: change.destination_id, revision: change.destination_revision ?? '—', groups: [...groups].join(', ') || '—', members: assignments(retained) }))
		const combined: Record<string, number | string> = { ...retained }
		for (const assignment of current.assignments) {
			const target = assignment.target_group_id || assignment.target_group_name || String(assignment.index + 1)
			groups.add(target)
			for (const user of assignment.user_ids) combined[user] ??= target
		}
		lines.push(t('relayPlanning.departmentResult', { count: Object.keys(combined).length, groups: [...groups].join(', ') }), assignments(combined))
	}
	if (change.blocker) lines.push(t(`relayPlanning.departmentBlock_${change.blocker}` as const))
	return lines.join('\n')
})

function translateWarning(warning: string): string {
  void locale.value
  if (warning === 'no eligible member has a valid relay mapping and source-group membership') return t('relayPlanning.warningNoEligible')
  if (warning === 'user is not a member of the selected source group') return t('relayPlanning.warningNotSourceMember')
  if (warning === 'no migratable AE-managed API key') return t('relayPlanning.warningNoMigratableKey')
  if (warning === '30-day usage is unknown; capacity may be underestimated') return t('relayPlanning.warningUnknownUsage')
  if (warning === 'user is not in the selected department') return t('relayPlanning.warningNotSelectedDepartment')
  if (warning === 'user belongs to multiple departments') return t('relayPlanning.warningMultipleDepartments')
  const noRelayMapping = warning.match(/^user (\d+)(?: \((.+)\))? has no relay mapping$/)
  if (noRelayMapping) return t('relayPlanning.warningNoRelayMapping', { user: labeledWarningReference(noRelayMapping[1], noRelayMapping[2]) })
  if (warning.startsWith('relay groups unavailable: ')) return `${t('relayPlanning.warningRelayGroupsUnavailable')}: ${warning.slice('relay groups unavailable: '.length)}`
  const unavailable = warning.match(/^(template|migration source|target) group (\d+)(?: \((.+)\))? is unavailable$/)
  if (unavailable) return t(`relayPlanning.warningUnavailable${unavailable[1] === 'template' ? 'Template' : unavailable[1] === 'migration source' ? 'Source' : 'Target'}`, { id: labeledWarningReference(unavailable[2], unavailable[3]) })
  const conflict = warning.match(/^user (\d+)(?: \((.+)\))? is assigned in multiple mappings$/)
  if (conflict) return t('relayPlanning.warningMappingConflict', { user: labeledWarningReference(conflict[1], conflict[2]) })
  const poolWithoutAccount = warning.match(/^(?:(target group) (\d+)(?: \((.+)\))?|(proposed target group .+|group \d+)) has (\d+) member\(s\) but no Account; add an Account or move its members away$/)
  if (poolWithoutAccount) {
    const group = poolWithoutAccount[1] ? `分组 ${labeledWarningReference(poolWithoutAccount[2], poolWithoutAccount[3])}` : poolWithoutAccount[4]
    return t('relayPlanning.warningPoolWithoutAccount', { group, count: poolWithoutAccount[5] })
  }
  const multipleAccounts = warning.match(/^target group (\d+)(?: \((.+)\))? has multiple Accounts$/)
  if (multipleAccounts) return t('relayPlanning.warningMultipleTargetAccounts', { group: labeledWarningReference(multipleAccounts[1], multipleAccounts[2]) })
  const reusedAccount = warning.match(/^account (\d+)(?: \((.+)\))? is reused across target groups (.+)$/)
  if (reusedAccount) return t('relayPlanning.warningReusedAccount', { account: labeledWarningReference(reusedAccount[1], reusedAccount[2]), groups: reusedAccount[3] })
  const accountDrift = warning.match(/^target group (\d+)(?: \((.+)\))? account relationships drifted: expected Accounts \[(.*)\]; observed Accounts \[(.*)\]$/)
  if (accountDrift) return t('relayPlanning.warningAccountDrift', { group: labeledWarningReference(accountDrift[1], accountDrift[2]), expected: accountDrift[3], observed: accountDrift[4] })
  if (warning === 'mapping has no target groups') return t('relayPlanning.warningNoTargetGroups')
  if (warning === 'mapping contains an invalid target group') return t('relayPlanning.warningInvalidTargetGroup')
  const invalidDepartment = warning.match(/^department (.+) is unavailable$/)
  if (invalidDepartment) return t('relayPlanning.warningUnavailableDepartment', { department: invalidDepartment[1] })
  const duplicateTarget = warning.match(/^target group (\d+)(?: \((.+)\))? is already managed by destination mapping$/)
  if (duplicateTarget) return t('relayPlanning.warningDuplicateMigrationTarget', { group: labeledWarningReference(duplicateTarget[1], duplicateTarget[2]) })
  const duplicateMember = warning.match(/^member (\d+)(?: \((.+)\))? is already managed by destination mapping$/)
  if (duplicateMember) return t('relayPlanning.warningDuplicateMigrationMember', { user: labeledWarningReference(duplicateMember[1], duplicateMember[2]) })
  const capacity = warning.match(/^user (\d+)(?: \((.+)\))? exceeds remaining planning capacity$/)
  if (capacity) return t('relayPlanning.warningRemainingCapacity', { user: labeledWarningReference(capacity[1], capacity[2]) })
  const unmanagedRelay = warning.match(/^unmanaged relay member (\d+)(?: \((.+)\))? in target group (\d+)(?: \((.+)\))?$/)
  if (unmanagedRelay) return t('relayPlanning.warningUnmanagedRelayMember', { user: labeledWarningReference(unmanagedRelay[1], unmanagedRelay[2]), group: labeledWarningReference(unmanagedRelay[3], unmanagedRelay[4]) })
  const unmanaged = warning.match(/^unmanaged member (\d+)(?: \((.+)\))? in target group (\d+)(?: \((.+)\))?$/)
  if (unmanaged) return t('relayPlanning.warningUnmanagedMember', { user: labeledWarningReference(unmanaged[1], unmanaged[2]), group: labeledWarningReference(unmanaged[3], unmanaged[4]) })
  const wrongGroup = warning.match(/^member (\d+)(?: \((.+)\))? is subscribed to target group (\d+)(?: \((.+)\))? instead of (\d+)(?: \((.+)\))?$/)
  if (wrongGroup) return t('relayPlanning.warningWrongTargetGroup', { user: labeledWarningReference(wrongGroup[1], wrongGroup[2]), actual: labeledWarningReference(wrongGroup[3], wrongGroup[4]), expected: labeledWarningReference(wrongGroup[5], wrongGroup[6]) })
  const unknown = warning.match(/^成员 #(\d+) 的分组 #(\d+) 订阅未知，请刷新后核对。$/)
  if (unknown) return t('relayPlanning.warningUnknownSubscription', { user: unknown[1], group: unknown[2] })
  const missing = warning.match(/^mapping member (\d+)(?: \((.+)\))? is missing from target group (\d+)(?: \((.+)\))?$/)
  if (missing) return t('relayPlanning.warningMissingTargetMembership', { user: labeledWarningReference(missing[1], missing[2]), group: labeledWarningReference(missing[3], missing[4]) })
  const targetMatch = warning.match(/^(.*) exceeds the planning target$/)
  if (targetMatch) return t('relayPlanning.warningExceedsTarget', { group: targetMatch[1] })
  return warning
}

function candidateDispositionText(candidate: unknown): string {
	const disposition = (candidate as RelayPlanningCandidate).disposition
	const keys = {
		retained: 'relayPlanning.dispositionRetained',
		target_only: 'relayPlanning.dispositionTargetOnly',
		migration: 'relayPlanning.dispositionMigration',
		available: 'relayPlanning.dispositionAvailable',
		excluded: 'relayPlanning.excluded',
	} as const
	return t(keys[disposition])
}

function candidateDispositionTag(candidate: unknown): 'success' | 'warning' | 'info' {
	const disposition = (candidate as RelayPlanningCandidate).disposition
	if (disposition === 'retained') return 'success'
	if (disposition === 'target_only' || disposition === 'migration') return 'warning'
	return 'info'
}

function candidateDepartmentPath(candidate: RelayPlanningCandidate): string {
  return candidate.department?.display_path || candidate.department?.name || ''
}

function candidateRequests(row: unknown): string {
  const candidate = row as RelayPlanningCandidate
  return candidate.usage_known === true ? formatTokenCount(candidate.range_requests) : '-'
}

function candidatePeakRPM(row: unknown): string {
  const candidate = row as RelayPlanningCandidate
  return typeof candidate.rpm_peak === 'number' ? formatTokenCount(candidate.rpm_peak) : '-'
}

// Candidate table sorting is display-only. Cells that render "-" (unknown 30-day
// usage, missing peak RPM) sort with a single no-value sentinel so a row never
// compares against undefined: -1 for numeric columns, '' for text columns.
// Ascending puts no-value rows first, descending puts them last.
const CANDIDATE_SORT_NO_VALUE = -1

function candidateSortNumber(value: number | null | undefined, known: boolean): number {
  return known && typeof value === 'number' ? value : CANDIDATE_SORT_NO_VALUE
}

function candidateUserSortKey(row: unknown): string {
  const candidate = row as RelayPlanningCandidate
  return (candidate.username || candidate.email || '').toLowerCase()
}

function candidateIdentity(row: unknown): string {
  const candidate = row as RelayPlanningCandidate
  return candidate.username || candidate.email
}

function candidateSecondaryEmail(row: unknown): string {
  const candidate = row as RelayPlanningCandidate
  return candidate.email && candidate.email !== candidateIdentity(candidate) ? candidate.email : ''
}

function candidateCostSort(a: unknown, b: unknown): number {
  const left = a as RelayPlanningCandidate
  const right = b as RelayPlanningCandidate
  return candidateSortNumber(left.range_cost, left.usage_known !== false) - candidateSortNumber(right.range_cost, right.usage_known !== false)
}

function candidateTokensSort(a: unknown, b: unknown): number {
  const left = a as RelayPlanningCandidate
  const right = b as RelayPlanningCandidate
  return candidateSortNumber(left.range_tokens, left.usage_known !== false) - candidateSortNumber(right.range_tokens, right.usage_known !== false)
}

function candidateRequestsSort(a: unknown, b: unknown): number {
  const left = a as RelayPlanningCandidate
  const right = b as RelayPlanningCandidate
  return candidateSortNumber(left.range_requests, left.usage_known === true) - candidateSortNumber(right.range_requests, right.usage_known === true)
}

function candidateRpmSort(a: unknown, b: unknown): number {
  const left = a as RelayPlanningCandidate
  const right = b as RelayPlanningCandidate
  return candidateSortNumber(left.rpm_peak, true) - candidateSortNumber(right.rpm_peak, true)
}

interface CandidateSection {
	key: string
	label: string
	path: string
	candidates: RelayPlanningCandidate[]
	totalCost: number
	hasUnknownUsage: boolean
	selectedCount: number
}

const unmatchedCandidateDepartmentKey = '__unmatched_department__'
const collapsedCandidateSections = ref<Set<string>>(new Set())

// Candidates are presented in collapsible department sections. This is a
// browser-local presentation: the Authoritative allocation order stays the
// backend's, and the section order only follows each department's scoped cost.
const candidateSections = computed<CandidateSection[]>(() => {
	const sections = new Map<string, CandidateSection>()
	for (const candidate of plan.value?.candidates ?? []) {
		const path = candidateDepartmentPath(candidate)
		const key = path || unmatchedCandidateDepartmentKey
		let section = sections.get(key)
		if (!section) {
			section = {
				key,
				label: path || t('relayPlanning.candidateDepartmentUnknown'),
				path,
				candidates: [],
				totalCost: 0,
				hasUnknownUsage: false,
				selectedCount: 0,
			}
			sections.set(key, section)
		}
		section.candidates.push(candidate)
		if (candidate.usage_known === false) section.hasUnknownUsage = true
		else section.totalCost += candidate.range_cost
		if (selectedUserIDs.value.has(candidate.user_id)) section.selectedCount += 1
	}
	const ordered = Array.from(sections.values())
	ordered.sort((left, right) => {
		if (!left.path || !right.path) return left.path === right.path ? 0 : left.path ? -1 : 1
		return right.totalCost - left.totalCost || left.label.localeCompare(right.label)
	})
	return ordered
})

function candidateSectionCost(section: CandidateSection): string {
	return `$${section.totalCost.toFixed(2)}${section.hasUnknownUsage ? '+' : ''}`
}

function toggleCandidateSection(key: string) {
	const collapsed = new Set(collapsedCandidateSections.value)
	if (collapsed.has(key)) collapsed.delete(key)
	else collapsed.add(key)
	collapsedCandidateSections.value = collapsed
}

watch(plan, () => {
	if (!plan.value) {
		clearTreeMetrics()
		openedTreeMapping.value = null
	}
	collapsedCandidateSections.value = new Set()
})

function translateMappingStatus(status: string): string {
  if (status === 'needs_retry') return t('relayPlanning.needsRetry')
  if (status === 'active') return t('relayPlanning.active')
  return status
}

function mappingStatusText(mapping: RelayPlanningMapping): string {
	if (mapping.status === 'needs_retry') return translateMappingStatus(mapping.status)
	if (mapping.warnings?.length) return t('relayPlanning.reviewNeeded')
	return translateMappingStatus(mapping.status)
}

function renameResultText(status?: string): string {
	if (status === 'succeeded') return t('relayPlanning.renameSucceeded')
	if (status === 'failed') return t('relayPlanning.renameNeedsRetry')
	return t('relayPlanning.renameSkipped')
}

function creationResultText(status: 'completed' | 'pending' | 'failed'): string {
	return t(`relayPlanning.creation${status === 'completed' ? 'Completed' : status === 'pending' ? 'Pending' : 'Failed'}`)
}

function summaryUser(userID?: number, relayUserID?: number): string {
	if (userID) return t('relayPlanning.userNumber', { id: userID })
	return t('relayPlanning.relayUserNumber', { id: relayUserID ?? 0 })
}

function summaryGroup(groupID: number | undefined, summary: RelayPlanningTargetSummary): string {
	return groupID ? t('relayPlanning.groupNumber', { id: groupID }) : summary.target_group_name
}

function removalSourceGroups() {
	const blocked = new Set([Number(plan.value?.template_group_id || 0), ...(plan.value?.assignments ?? []).map((assignment) => Number(assignment.target_group_id || 0))])
	return groups.value.filter((group) => !blocked.has(Number(group.group_id)))
}

function accountChangeText(change: RelayPlanningTargetSummary['accounts'][number]): string {
	if (change.action === 'add') return t('relayPlanning.accountAddEffect', { account: change.account_id, priority: change.new_priority ?? 0 })
	if (change.action === 'remove') return t('relayPlanning.accountRemoveEffect', { account: change.account_id })
	return t('relayPlanning.accountReorderEffect', { account: change.account_id, old: change.old_priority ?? 0, next: change.new_priority ?? 0 })
}

function memberChangeText(change: RelayPlanningTargetSummary['members'][number], summary: RelayPlanningTargetSummary): string {
	const user = summaryUser(change.user_id, change.relay_user_id)
	if (change.action === 'add') return t('relayPlanning.memberAddEffect', { user, target: summaryGroup(change.to_group_id, summary) })
	if (change.action === 'remove') return t('relayPlanning.memberRemoveEffect', { user, source: summaryGroup(change.from_group_id, summary) })
	return t('relayPlanning.memberMoveEffect', { user, source: summaryGroup(change.from_group_id, summary), target: summaryGroup(change.to_group_id, summary) })
}

function subscriptionChangeText(change: RelayPlanningTargetSummary['subscriptions'][number], summary: RelayPlanningTargetSummary): string {
	return t(change.action === 'add' ? 'relayPlanning.subscriptionAddEffect' : 'relayPlanning.subscriptionRemoveEffect', {
		group: summaryGroup(change.group_id, summary),
		user: summaryUser(change.user_id, change.relay_user_id),
	})
}

function apiKeyChangeText(change: RelayPlanningTargetSummary['api_keys'][number], summary: RelayPlanningTargetSummary): string {
	return t('relayPlanning.apiKeyMoveEffect', {
		count: change.count,
		source: summaryGroup(change.from_group_id, summary),
		target: summaryGroup(change.to_group_id, summary),
		user: summaryUser(change.user_id, change.relay_user_id),
	})
}

function planningRequest(): RelayPlanningRequest {
  const request: RelayPlanningRequest = {
    provider_id: Number(form.provider_id),
    department_id: String(form.department_id || ''),
    platform: String(form.platform || ''),
    template_group_id: Number(form.template_group_id),
    source_group_id: Number(form.source_group_id),
    weekly_cost_target: Number(form.weekly_cost_target || 0),
  }
  return request
}

function requestErrorMessage(requestError: unknown, fallback: string) {
	if (isNetworkInterruption(requestError)) return '连接中断，请在网络恢复后重试。'
	const error = requestError as { response?: { data?: { message?: string; details?: {
		error_code?: string; mapping_id?: number; member_id?: number; group_id?: number; reason?: string
	} } }; message?: string }
	const issue = error.response?.data?.details
	if (issue?.error_code === 'merge_relationship_changed') {
		const reason = issue.reason === 'residual_subscription'
			? (locale.value === 'zh-CN' ? '原目标订阅仍存在，暂停或过期不等于已移除' : 'The original subscription still exists, even if suspended or expired')
			: t(issue.reason === 'key' ? 'relayPlanning.apiKeyChanges'
			: issue.reason === 'group' ? 'relayPlanning.retainedGroup'
				: issue.reason === 'drift' ? 'relayPlanning.retainedDrift' : 'relayPlanning.retainedUnknown')
		const scope = [
			issue.mapping_id && t('relayPlanning.reviewMapping', { id: issue.mapping_id }),
			issue.group_id && t('relayPlanning.reviewGroup', { id: issue.group_id }),
			issue.member_id && t('relayPlanning.reviewMember', { id: issue.member_id }),
		].filter(Boolean).join(' / ')
		return t('relayPlanning.retainedHelp', { reason, scope })
	}
	if (/department .* is unavailable|load relay planning department name/.test(error.response?.data?.message ?? '')) return t('relayPlanning.departmentUnavailable')
	return error.response?.data?.message || error.message || fallback
}

function departmentSuggestionLabel(item: { name: string; id: string }): string {
  return `${item.name} (${item.id})`
}


async function loadOptions() {
  const providerResponse = await listAdminUserSubscriptionOptions()
  providers.value = providerResponse.data.data?.providers ?? []
  if (!form.provider_id) form.provider_id = providers.value[0]?.id ?? 0
  const available = (provider.value?.groups ?? []).map((group) => group.platform)
  if (!form.platform && available.length) {
    form.platform = available.find((item) => item.toLowerCase() === 'openai') ?? available[0]
  }
}

async function loadFullMappings() {
  if (treeDetailsLoading.value) return
  if (pagePreviewController.signal.aborted || treeBaselineOutdated.value) return
  const requestID = ++treeDetailsRequest
  treeDetailsLoading.value = true
  treeDetailsError.value = ''
  try {
    const response = await readRelayState(() => listRelayGroupMappings(undefined, false), pagePreviewController.signal)
    if (pagePreviewController.signal.aborted || !treeMode.value || requestID !== treeDetailsRequest) return
    const items = response.data.data?.items
    if (!Array.isArray(items)) throw new Error('方案详情未返回完整数据')
    mappings.value = items
    reconcileOpenTree(false)
    prefetchFirstTreeMapping()
    scheduleOperationPoll()
  } catch (err: any) {
    // The summary tree remains usable when the full relationship read fails,
    // but the user must see that account details are not silently pending forever.
    if (requestID === treeDetailsRequest) {
      treeDetailsError.value = requestErrorMessage(err, '账号与分组详情加载失败')
    }
  } finally {
    if (requestID === treeDetailsRequest) treeDetailsLoading.value = false
  }
}

async function loadMappings(options: { refresh?: boolean; full?: boolean } = {}) {
  if (pageExpired()) return null
  const request = ++mappingsRequest
  treeDetailsRequest++
  treeDetailsLoading.value = false
  treeDetailsError.value = ''
  mappingsLoading.value = true
  mappingsError.value = ''
  const refresh = options.refresh === true
  try {
    const summary = treeMode.value && !options.full
    const providerID = treeMode.value ? undefined : form.provider_id || undefined
    const response = await readRelayState(() => listRelayGroupMappings(providerID, summary, refresh), pagePreviewController.signal)
    if (request !== mappingsRequest || pageExpired()) return null
    const items = response.data.data?.items
    if (!Array.isArray(items)) throw new Error('方案列表未返回完整数据')
    mappings.value = items
    mappingPage.value = Math.min(mappingPage.value, Math.max(1, Math.ceil(mappings.value.length / mappingPageSize)))
    if (summary) {
      // A provider-only change does not advance the local mapping revision.
      // An explicit refresh must therefore invalidate speculative reads too.
      if (refresh) invalidateTreePrefetch()
      reconcileOpenTree(refresh)
      if (refresh && activeMapping.value && !treeDraftBusy.value) loadTreeAccountMetrics(activeMapping.value)
      prefetchFirstTreeMapping()
      void loadFullMappings()
    }
    scheduleOperationPoll()
    return request
  } catch (err: any) {
    if (request !== mappingsRequest || pageExpired()) return null
    mappingsError.value = requestErrorMessage(err, '分组映射加载失败')
    throw err
  } finally {
    if (request === mappingsRequest) mappingsLoading.value = false
  }
}

// A non-terminal Relationship Operation keeps owning its Mapping. Durable Relay
// work can outlive the browser request that started it, so an `operating`
// Mapping is polled until the operation reaches a terminal lifecycle instead of
// being left frozen on a stale snapshot.
function isOperatingMapping(mapping: RelayPlanningMapping): boolean {
  // An interrupted operation still owns the mapping but needs a user decision.
  const lifecycle = mapping.active_operation?.lifecycle
  return lifecycle ? !['applied', 'restored', 'interrupted', 'blocked_external'].includes(lifecycle) : mapping.alignment === 'operating'
}

function scheduleOperationPoll() {
  if (pagePreviewController.signal.aborted || operationPollTimer !== null || treeApplication.value || treeBaselineRefreshing.value) return
  if (treeBaselineOutdated.value && !awaitingTreeOperation.value) return
  if (!mappings.value.some(isOperatingMapping)) return
  operationPollTimer = window.setTimeout(pollOperatingMappings, operationPollIntervalMs)
}

async function pollOperatingMappings() {
  operationPollTimer = null
  if (treeApplication.value || treeBaselineRefreshing.value) return
  if (awaitingTreeOperation.value) {
    await refreshTreeBaseline()
    return
  }
  if (treeBaselineOutdated.value) return
  if (operationPollInFlight || (treeMode.value && refreshingTree.value)) {
    scheduleOperationPoll()
    return
  }
  operationPollInFlight = true
  try {
    await loadMappings()
  } catch {
    // Keep the last known Mapping snapshot; the next poll retries.
  } finally {
    operationPollInFlight = false
    scheduleOperationPoll()
  }
}

function existingMappingFor(request: RelayPlanningRequest) {
	return mappings.value.find((mapping) => (
		mapping.provider_id === request.provider_id
		&& mapping.department_id === request.department_id.trim()
		&& mapping.platform === request.platform.trim()
	))
}

function conflictingMappingID(err: any) {
	const details = err.response?.data?.details
	const mappingID = Number(details?.mapping_id)
	return err.response?.status === 409 && details?.error_code === 'existing_mapping' && mappingID > 0
		? mappingID
		: null
}

async function recoverExistingMapping(err: any) {
	if (pageExpired()) return false
	const mappingID = conflictingMappingID(err)
	if (!mappingID) return false
	try {
		await loadMappings()
	} catch {
		return false
	}
	if (pageExpired()) return false
	const mapping = mappings.value.find((item) => item.id === mappingID)
	if (!mapping) return false
	closeConfirmation()
	await replan(mapping)
	return true
}

function renewalLocked(mapping: RelayPlanningMapping) {
	if (mapping.status !== 'active' || mapping.active_operation || containmentMode(mapping) !== 'none') return true
	if (mapping.alignment !== 'drifted') return mapping.alignment === 'operating' || mapping.alignment === 'unknown'
	// The server excludes affected members and groups individually. Keep
	// the lock when an issue affects the whole mapping or has no known scope.
	const issues = mapping.alignment_issues
	return !issues?.length || issues.some(issue => {
		if (issue.kind === 'unmanaged' || issue.kind === 'group_unavailable') {
			return !issue.group_ids?.some(id => mapping.group_ids.includes(id))
		}
		return !issue.user_id || !['missing', 'extra', 'misplaced', 'mapping'].includes(issue.kind)
	})
}

function renewalStatusText(status: RelayPlanningMappingRenewalMember['status']): string {
	if (status === 'unknown') return t('relayPlanning.renewalStatusUnknown')
	if (status === 'active') return t('relayPlanning.renewalStatusActive')
	if (status === 'expired') return t('relayPlanning.renewalStatusExpired')
	if (status === 'suspended') return t('relayPlanning.renewalStatusSuspended')
	return t('relayPlanning.renewalStatusMissing')
}

function renewalActionText(action: RelayPlanningMappingRenewalMember['planned_action']): string {
	if (action === 'extend') return t('relayPlanning.renewalActionExtend')
	if (action === 'renew') return t('relayPlanning.renewalActionRenew')
	if (action === 'skip') return t('relayPlanning.renewalActionSkip')
	return t('relayPlanning.renewalActionCreate')
}

function renewalStatusTag(status: RelayPlanningMappingRenewalMember['status']): 'success' | 'warning' | 'danger' | 'info' {
	if (status === 'active') return 'success'
	if (status === 'suspended') return 'warning'
	if (status === 'expired') return 'danger'
	return 'info'
}

function renewalResultText(status: 'succeeded' | 'skipped' | 'failed'): string {
	if (status === 'succeeded') return t('relayPlanning.renewalSucceeded')
	if (status === 'skipped') return t('relayPlanning.renewalSkipped')
	return t('relayPlanning.renewalFailed')
}

function renewalResultTag(status: 'succeeded' | 'skipped' | 'failed'): 'success' | 'info' | 'danger' {
	if (status === 'succeeded') return 'success'
	if (status === 'skipped') return 'info'
	return 'danger'
}

const renewalMemberList = ref<HTMLElement>()
const blockedRenewalCount = computed(() => renewalPreview.value?.members.filter(member => !canRenewMember(member)).length ?? 0)
const renewalSummary = computed(() => {
	const counts = { succeeded: 0, failed: 0, skipped: 0 }
	for (const member of renewalExecution.value?.members ?? []) counts[member.status]++
	return t('relayPlanning.renewalSummary', counts)
})

function showBlockedRenewal() {
	const first = renewalMemberList.value?.querySelector<HTMLElement>('[data-renewal-blocked]')
	first?.focus({ preventScroll: true })
	first?.scrollIntoView({ block: 'center' })
}

const renewalDateFormat = computed(() => new Intl.DateTimeFormat(locale.value, { dateStyle: 'medium', timeStyle: 'short' }))
const renewalObservationFormat = computed(() => new Intl.DateTimeFormat(locale.value, { dateStyle: 'medium', timeStyle: 'medium' }))
function formatRenewalDate(value?: string, formatter = renewalDateFormat.value): string {
	if (!value) return '-'
	const parsed = new Date(value)
	if (Number.isNaN(parsed.getTime())) return value
	return formatter.format(parsed)
}

function managedAccountBaseline(mapping: RelayPlanningMapping) {
	return JSON.stringify([
		mapping.baseline_revision, mapping.updated_at, mapping.group_ids, mapping.account_management_initialized,
		(mapping.account_pools ?? []).map((pool) => [
			pool.target_group_id,
			(pool.desired ?? []).map((account) => [account.account_id, account.priority]),
			pool.current.map((account) => [account.id, account.priority]),
		]),
	])
}

function closeManagedAccountDraft() {
	const mappingID = accountMappingID.value
	if (mappingID === null) return
	accountMappingID.value = null
	accountDraftBaseline.value = ''
}

function manageAccounts(mapping: RelayPlanningMapping) {
	if (accountMappingID.value === mapping.id) {
		closeManagedAccountDraft()
		return
	}
	const current = mappings.value.find((item) => item.id === mapping.id)
	if (!current || accountPanelBlocked.value || pagePreviewController.signal.aborted || accountPanelLocked(current)) return
	closeManagedAccountDraft()
	accountMappingID.value = current.id
	initializeAccountDraft(current)
}

function initializeAccountDraft(mapping: RelayPlanningMapping) {
	accountDraftBaseline.value = managedAccountBaseline(mapping)
}

function replaceMapping(next: RelayPlanningMapping) {
	const index = mappings.value.findIndex((mapping) => mapping.id === next.id)
	if (index >= 0) mappings.value[index] = next
}

async function adoptCurrentAccounts(mapping: RelayPlanningMapping) {
	if (accountMapping.value !== mapping || !accountDraftEditable.value) return
	if (treeMode.value) {
		accountConfirming.value = true
		try {
			await ElMessageBox.confirm('将当前 Relay 绑定的账号记录到本方案，不会调整 Relay 的绑定。', '确认接管账号？', {
				confirmButtonText: '确认接管', cancelButtonText: '取消',
			})
		} catch {
			return
		} finally {
			accountConfirming.value = false
		}
		if (accountMapping.value !== mapping || !accountDraftEditable.value || pageExpired()) return
	}
	accountSaving.value = true
	try {
		const response = await adoptCurrentRelayAccounts(mapping.id)
		if (pageExpired() || accountMapping.value !== mapping) return
		const result = response.data.data
		if (result?.id !== mapping.id || !result.account_management_initialized) throw new Error()
		replaceMapping(result)
		initializeAccountDraft(result)
		ElMessage.success(t('relayPlanning.accountsAdopted'))
	} catch (err) {
		if (pageExpired() || accountMapping.value !== mapping) return
		const status = (err as { response?: { status?: number } })?.response?.status
		if (!status || status === 408 || status >= 500) accountAdoptionUnconfirmed.value = mapping
		else ElMessage.error(requestErrorMessage(err, t('relayPlanning.accountSaveFailed')))
	} finally {
		accountSaving.value = false
	}
}

async function preview() {
  const request = planningRequest()
  if (!request.provider_id || !request.department_id || !request.platform || !request.template_group_id) {
    ElMessage.warning(t('relayPlanning.requiredFields'))
    return
  }
  error.value = ''
	const existingMapping = existingMappingFor(request)
	if (existingMapping) {
		await replan(existingMapping)
		return
	}
  try {
    await previewReviewedPlan(request)
  } catch (err: any) {
		if (await recoverExistingMapping(err) || pageExpired()) return
    error.value = err.response?.data?.message || err.message || t('relayPlanning.previewFailed')
  }
}

function resetPlan() {
	resetReviewedPlan()
	pendingTransfers.value = []
	pendingAccountTransfers.value = []
	error.value = ''
}

async function handleDepartmentChange() {
	if (createPlanOpen.value) form.source_group_id = 0
	if (!activeMappingID.value) {
		resetPlan()
		return
	}
	try {
		await changeReplanDepartment(String(form.department_id || ''))
	} catch (err: any) {
		ElMessage.error(isNetworkInterruption(err) ? '网络中断，暂时无法核对改动。草稿已保留，请稍后重试。' : requestErrorMessage(err, t('relayPlanning.refreshPlanFailed')))
	}
}

async function addSearchedUser(targetIndex: number, item: RelayPlanningUserSearchItem) {
	if (departmentMismatch.value || loading.value) return
	try {
		await addSearchedUserToReview(targetIndex, item)
	} catch (err: any) {
		ElMessage.error(isNetworkInterruption(err) ? '网络中断，暂时无法核对改动。草稿已保留，请稍后重试。' : requestErrorMessage(err, t('relayPlanning.refreshPlanFailed')))
	}
}

async function requestExecution() {
  if (!plan.value || departmentMismatch.value || loading.value) return
  try {
    await requestReviewedConfirmation()
  } catch (err: any) {
		if (await recoverExistingMapping(err) || pageExpired()) return
    ElMessage.error(isNetworkInterruption(err) ? '网络中断，暂时无法核对改动。草稿已保留，请稍后重试。' : requestErrorMessage(err, t('relayPlanning.refreshPlanFailed')))
  }
}

async function executeConfirmed(refreshAfterWrite = true): Promise<boolean> {
  if (pageExpired() || !plan.value || executionUnavailable.value || blockedPoolMessage.value) return false
	try {
		const outcome = await executeReviewedPlan()
		if (!ownsSession()) return false
		if (outcome.kind !== 'success' && outcome.kind !== 'detached' && outcome.kind !== 'stale') return false
		if (outcome.kind === 'success' && executionInterrupted(outcome.execution)) {
			if (!pageExpired()) {
				ElMessage.error(t('relayPlanning.executionInterrupted'))
				if (treeMode.value) {
					treeWriteState.value = 'interrupted'
					treeBaselineOutdated.value = true
					await refreshTreeBaseline()
				} else {
					await loadMappings().catch(() => {})
				}
			}
			return false
		}
		if (pageExpired()) return outcome.kind === 'success'
		if (outcome.kind === 'detached' || (outcome.kind === 'success' && !outcome.execution)) {
			// A lost response may hide committed changes. Reuse the same
			// post-write baseline check before allowing any more draft edits.
			closeManagedAccountDraft()
			if (treeMode.value) {
				markUncertainWrite(activeMapping.value)
				treeBaselineOutdated.value = true
				await refreshTreeBaseline()
			} else {
				const read = await loadMappings({ full: true, refresh: true }).catch(() => null)
				if (pageExpired()) return false
				const current = activeMapping.value ?? (plan.value && existingMappingFor(plan.value))
				ElMessage.info(read && current && isOperatingMapping(current)
					? t('relayPlanning.operationStillRunning')
					: t('relayPlanning.operationUnconfirmed'))
			}
			return false
		}
		if (outcome.kind === 'stale') {
      ElMessage.warning(t(outcome.departmentUnavailable ? 'relayPlanning.departmentUnavailable' : 'relayPlanning.stalePlan'))
      return false
    }
    const receipt = outcome.execution
		const sourceID = receipt?.plan?.mapping_id
		const mergedID = receipt?.plan?.department_change?.destination_id
		if (refreshAfterWrite && sourceID && mergedID && receipt?.mapping?.id === mergedID) {
			await finishMappingMerge(sourceID, mergedID, receipt)
		} else if (refreshAfterWrite) await loadMappings().catch(() => {})
		if (refreshAfterWrite && !pageExpired()) ElMessage.success(t('relayPlanning.executionFinished'))
		return true
  } catch (err: any) {
		if (await recoverExistingMapping(err) || pageExpired()) return false
    if (err.response?.data?.details?.error_code === 'account_pool_blocked') {
      const reasons = (err.response.data.details.blockers ?? []).map((item: { reason: string }) => translateWarning(item.reason))
      ElMessage.error('未写入 Relay：' + (reasons.join('；') || '有分组仍有成员但没有账号'))
      return false
    }
    ElMessage.error(requestErrorMessage(err, t('relayPlanning.executionFailed')))
		if (err.response?.data?.details?.error_code === 'merge_relationship_changed') await loadMappings({ refresh: true }).catch(() => null)
		return false
  }
}

async function applyPendingAccountTransfers(transfers: PendingAccountTransfer[]) {
	if (!transfers.length) return
	const grouped = new Map<number, PendingAccountTransfer[]>()
	for (const transfer of transfers) {
		const list = grouped.get(transfer.mappingID) ?? []
		list.push(transfer)
		grouped.set(transfer.mappingID, list)
	}
	for (const [mappingID, items] of grouped) {
		if (!ownsSession()) return
		const base = await readRelayState(() => previewRelayReplan(mappingID, replanInput(mappingID, {})))
		const basePlan = base.data.data
		if (!basePlan) throw new Error('目标方案预检失败')
		const assignments = cloneJsonState(basePlan.assignments)
		for (const item of items) {
			const target = (Number(item.targetGroupID) > 0
				? assignments.find((assignment) => Number(assignment.target_group_id || 0) === Number(item.targetGroupID))
				: assignments.find((assignment) => assignment.index === item.targetGroupIndex))
			if (!target) throw new Error(`目标分组不存在：${item.targetGroupName}`)
			const source = assignments.find((assignment) => assignment.index === item.sourceGroupIndex)
			const desiredIDs = (assignment: typeof target) => new Set<number>(
				(assignment.desired_accounts?.length ? assignment.desired_accounts.map((intent) => intent.account_id) : (assignment.accounts ?? []).map((account) => account.id)),
			)
			if (item.mode === 'move') {
				if (!source) throw new Error(`源分组不存在：${item.sourceGroupName}`)
				const sourceIDs = desiredIDs(source)
				sourceIDs.delete(item.accountID)
				source.desired_accounts = Array.from(sourceIDs).map((accountID) => ({ account_id: accountID, priority: 1 }))
				source.accounts = (source.accounts ?? []).filter((account) => account.id !== item.accountID)
			}
			const targetIDs = desiredIDs(target)
			targetIDs.add(item.accountID)
			target.desired_accounts = Array.from(targetIDs).map((accountID) => ({ account_id: accountID, priority: 1 }))
			if (!(target.accounts ?? []).some((account) => account.id === item.accountID)) {
				target.accounts = [...(target.accounts ?? []), { ...item.account, priority: 1 }]
			}
		}
		const selected = Array.from(new Set(assignments.flatMap((assignment) => assignment.user_ids ?? [])))
		const preview = await readRelayState(() => previewRelayReplan(mappingID, replanInput(mappingID, {
			selected_user_ids: selected,
			assignments,
		})))
		const planOut = preview.data.data
		if (!planOut?.relationship_fingerprint) throw new Error('目标方案预检失败')
		if (planOut.target_summaries?.some((group) => group.subscriptions?.length || group.api_keys?.length)) {
			throw new Error('账号调整涉及额外的订阅或 API Key 变更，已停止。请打开目标方案重新核对。')
		}
		await executeTransfer(mappingID, {
			provider_id: planOut.provider_id,
			department_id: planOut.department_id,
			platform: planOut.platform,
			template_group_id: planOut.template_group_id,
			source_group_id: planOut.source_group_id,
			weekly_cost_target: planOut.weekly_cost_target,
			selected_user_ids: selected,
			assignments,
			expected_relationship_fingerprint: planOut.relationship_fingerprint,
			expected_effects_fingerprint: planOut.effects_fingerprint,
			operation_key: crypto.randomUUID(),
		})
		pendingAccountTransfers.value = pendingAccountTransfers.value.filter((item) => item.mappingID !== mappingID)
	}
}

async function replan(mapping: RelayPlanningMapping, prefetch?: RelayPlanningPlan | Promise<RelayPlanningPlan | null>, focus = true) {
	if (pagePreviewController.signal.aborted || containmentMode(mapping) === 'manual_intervention') return false
  try {
    const baseline = prefetch ? Promise.resolve(prefetch).then((prefetchedPlan) => {
      const currentMapping = mappings.value.find((item) => item.id === mapping.id)
      if (!currentMapping || replanLocked(currentMapping)) return null
      const canReuse = matchesTreePrefetchBaseline(mapping, currentMapping)
        && (!prefetchedPlan?.global_rank_omitted || canOmitTreeGlobalRank(currentMapping))
      return { mapping: currentMapping, plan: canReuse ? prefetchedPlan : null }
    }) : undefined
    const guard = pendingTreeSelection.value?.mappingID === mapping.id ? canInstallTreeSelection : undefined
    const openedMapping = await openReviewedReplan(mapping, baseline, guard)
    if (!openedMapping || pagePreviewController.signal.aborted) return false
    mergedMappingID.value = null
    if (focus) selectedTreeMappingID.value = openedMapping.id
    form.provider_id = openedMapping.provider_id
    form.department_id = openedMapping.department_id
    form.platform = openedMapping.platform
    form.template_group_id = openedMapping.template_group_id || openedMapping.source_group_id
    form.source_group_id = openedMapping.source_group_id
    form.weekly_cost_target = openedMapping.weekly_cost_target
    if (treeMode.value) {
      openedTreeMapping.value = openedMapping
      loadTreeAccountMetrics(openedMapping)
    }
    return true
  } catch (err: any) {
    if (!treeBaselineRefreshing.value && !pagePreviewController.signal.aborted) ElMessage.error(requestErrorMessage(err, t('relayPlanning.replanFailed')))
    return false
  }
}

// A different mapping can keep polling while a drawer is open. Gate the
// submitted action against the latest row without replacing edited inputs.
function currentReviewMapping(opened?: RelayPlanningMapping | null) {
	if (!opened) return
	const latest = mappings.value.find(item => item.id === opened.id)
	return latest && sameTreeBaseline(opened, latest) ? latest : undefined
}

const rebindUnavailable = computed(() => {
	const latest = currentReviewMapping(rebindMapping.value)
	return !latest || mappingLocked(latest)
})
const recoveryUnavailable = computed(() => {
	const latest = currentReviewMapping(recoveryMapping.value)
	return !latest || latest.active_operation?.id !== recoveryMapping.value?.active_operation?.id
		|| !recoveryAvailable(latest, recoveryDirection.value)
})
const repairUnavailable = computed(() => {
	const opened = treeIssueMapping.value
	const latest = currentReviewMapping(opened)
	return !latest || latest.alignment !== 'drifted' || containmentMode(latest) !== 'none'
		|| (latest.shared_member_ids ?? []).join() !== (opened?.shared_member_ids ?? []).join()
		|| (latest.unknown_subscription_member_ids ?? []).join() !== (opened?.unknown_subscription_member_ids ?? []).join()
})
const executionUnavailable = computed(() => {
	if (activeMappingID.value === null) return false
	if (!activeMapping.value || replanLocked(activeMapping.value) || departmentMismatch.value) return true
	const change = plan.value?.department_change
	if (!change) return false
	if (change.blocker) return true
	const destination = mappings.value.find(row => row.provider_id === activeMapping.value?.provider_id
		&& row.platform === activeMapping.value?.platform && row.department_id === change.department_id)
	if ((destination?.id ?? 0) !== change.destination_id) return true
	return !!destination && (replanLocked(destination) || !!destination.active_operation
		|| (destination.baseline_revision !== undefined && destination.baseline_revision !== change.destination_revision))
})
const blockedPoolMessage = computed(() => plan.value?.account_pool_blockers?.map(item => translateWarning(item.reason)).join('；'))

function rebind(mapping: RelayPlanningMapping) {
	if (mappingLocked(mapping)) return
	if (rebindPendingID.value !== null) return
	rebindMapping.value = mapping
	rebindForm.department_id = mapping.department_id
	rebindForm.template_group_id = mapping.template_group_id || mapping.source_group_id
	rebindForm.source_group_id = mapping.source_group_id
	rebindForm.group_ids = [...mapping.group_ids]
	rebindDialogOpen.value = true
}

async function submitRebind() {
	if (pageExpired() || !rebindMapping.value || rebindUnavailable.value || rebindPendingID.value !== null) return
	if (!rebindForm.department_id.trim()) {
		ElMessage.error(t('relayPlanning.departmentIdRequired'))
		return
	}
	if (rebindForm.template_group_id <= 0 || rebindForm.source_group_id <= 0) {
		ElMessage.error(t('relayPlanning.positiveGroupIdRequired'))
		return
	}
	if (rebindForm.group_ids.length === 0) {
		ElMessage.error(t('relayPlanning.numericGroupIdsRequired'))
		return
	}
	const mappingID = rebindMapping.value.id
	rebindPendingID.value = mappingID
	try {
		await rebindRelayGroupMapping(mappingID, {
			department_id: rebindForm.department_id.trim(),
			template_group_id: rebindForm.template_group_id,
			source_group_id: rebindForm.source_group_id,
			group_ids: [...rebindForm.group_ids],
		})
		if (pageExpired()) return
		await loadMappings()
		if (pageExpired()) return
		rebindDialogOpen.value = false
		ElMessage.success(t('relayPlanning.mappingRebound'))
	} catch (err: any) {
		if (pageExpired()) return
		ElMessage.error(requestErrorMessage(err, t('relayPlanning.rebindFailed')))
	} finally {
		rebindPendingID.value = null
	}
}

function refreshAfterReconnect() {
	if (treeMode.value && treeBaselineOutdated.value && treeWriteState.value && !treeDraftConflict.value) {
		if (treeWriteState.value === 'repair-unknown') void refreshTreeBaseline()
		else void refreshPageMappings()
	}
}

onMounted(async () => {
	window.addEventListener('online', refreshAfterReconnect)
  try {
    await Promise.all([loadOptions(), loadMappings()])
  } catch (err: any) {
    error.value = err.response?.data?.message || err.message || t('relayPlanning.loadFailed')
  }
  if (pagePreviewController.signal.aborted) return
  // Account metrics are only needed once the user opens a plan.
  if (treeMode.value) void loadWeekUsage(form.provider_id)
})

onBeforeUnmount(() => {
	window.removeEventListener('online', refreshAfterReconnect)
	if (operationPollTimer !== null) {
		window.clearTimeout(operationPollTimer)
		operationPollTimer = null
	}
	pendingTreeSelection.value = null
	disposeReviewedPlan()
	pagePreviewController.abort()
	prefetchController.abort()
})
</script>

<template>
  <AppLayout>
    <div class="mx-auto" :class="treeMode ? 'w-full' : 'max-w-7xl space-y-6'">
      <header v-if="!treeMode" class="flex flex-wrap items-start justify-between gap-4">
        <div>
          <div class="flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-blue-700">
            <el-icon><Switch /></el-icon>
            {{ t('relayPlanning.eyebrow') }}
          </div>
          <h1 class="mt-1 text-2xl font-semibold text-slate-900">{{ t('relayPlanning.title') }}</h1>
          <p class="mt-1 text-sm text-slate-500">{{ t('relayPlanning.subtitle') }}</p>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <el-button :icon="Refresh" :loading="loading || mappingsLoading" :disabled="treeApplication !== null || treeBaselineRefreshing" @click="refreshPageMappings">{{ t('relayPlanning.refreshMappings') }}</el-button>
        </div>
      </header>

      <section id="relay-planning-inputs" v-show="!treeMode" class="rounded-lg border border-slate-200 bg-white p-5 shadow-sm">
        <div class="mb-4 flex flex-wrap items-center gap-2 text-sm font-semibold text-slate-900">
          <el-icon><Setting /></el-icon>
          <span>{{ treeMode ? '新建方案' : t('relayPlanning.inputs') }}</span>
          <div v-if="treeMode" class="ml-3 flex items-center gap-2 text-xs font-normal">
            <span class="rounded-full px-2 py-0.5" :class="createStep === 1 ? 'bg-blue-600 text-white' : 'bg-slate-100 text-slate-500'">1 范围与来源</span>
            <span class="text-slate-300">›</span>
            <span class="rounded-full px-2 py-0.5" :class="createStep === 2 ? 'bg-blue-600 text-white' : 'bg-slate-100 text-slate-500'">2 预算与生成</span>
            <span class="text-slate-300">›</span>
            <span class="rounded-full bg-slate-100 px-2 py-0.5 text-slate-500">3 对比确认</span>
          </div>
          <el-button v-if="treeMode" class="ml-auto" size="small" text @click="createPlanOpen = false">收起</el-button>
        </div>

        <div v-show="!treeMode || createStep === 1" class="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          <el-form-item :label="t('relayPlanning.provider')" class="!mb-0">
            <el-select v-model="form.provider_id" data-testid="provider-select" class="w-full" :placeholder="t('relayPlanning.selectProvider')" @change="handleProviderChange">
              <el-option v-for="item in providers" :key="item.id" :label="item.display_name || item.name" :value="item.id" />
            </el-select>
          </el-form-item>
          <el-form-item :label="t('relayPlanning.department')" class="!mb-0 min-w-0">
            <AdminDepartmentPicker
              v-model="form.department_id"
              data-testid="department-select"
              class="w-full"
              :allow-all="false"
              :placeholder="t('relayPlanning.selectDepartment')"
              @change="handleDepartmentChange"
            />
          </el-form-item>
          <el-form-item :label="t('relayPlanning.platform')" class="!mb-0">
            <el-select v-model="form.platform" data-testid="platform-select" class="w-full" :placeholder="t('relayPlanning.selectPlatform')" @change="form.template_group_id = 0; form.source_group_id = 0; resetPlan()">
              <el-option v-for="item in platforms" :key="item" :label="item" :value="item" />
            </el-select>
          </el-form-item>
          <el-form-item :label="t('relayPlanning.templateGroup')" class="!mb-0">
            <el-select v-model="form.template_group_id" data-testid="template-group-select" class="w-full" filterable :placeholder="t('relayPlanning.selectTemplateGroup')" @change="resetPlan">
              <el-option v-for="item in groups" :key="item.group_id" :label="`${item.group_name} (#${item.group_id})`" :value="Number(item.group_id)" />
            </el-select>
          </el-form-item>
          <el-form-item :label="t('relayPlanning.migrationSource')" class="!mb-0">
            <el-select v-model="form.source_group_id" data-testid="source-group-select" class="w-full" filterable clearable :placeholder="t('relayPlanning.targetOnly')" @change="resetPlan">
              <el-option v-for="item in groups" :key="item.group_id" :label="`${item.group_name} (#${item.group_id})`" :value="Number(item.group_id)" />
            </el-select>
          </el-form-item>
          <div class="flex items-end rounded-md bg-slate-50 px-3 py-2 text-[11px] leading-5 text-slate-500 md:col-span-2 xl:col-span-1">
            配置模板只复制账号配置；迁移来源会移除旧订阅并迁移 Key。两者不是一回事。
          </div>
        </div>

        <div v-show="!treeMode || createStep === 2" class="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          <el-form-item :label="t('relayPlanning.costTarget')" class="!mb-0">
            <el-input-number v-model="form.weekly_cost_target" data-testid="cost-target-input" class="!w-full" :min="0" :precision="2" controls-position="right" />
          </el-form-item>
          <div class="rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-[11px] leading-5 text-slate-500 md:col-span-2 xl:col-span-2">
            生成后会先进入树形分配：可以按组看预算、拖动成员、再进入左右对比。预算只影响推荐组数，不会直接写 Relay。
          </div>
        </div>

        <div class="mt-4 flex flex-wrap gap-2">
          <template v-if="treeMode">
            <el-button v-if="createStep === 1" data-testid="create-step-next" type="primary" @click="createStep = 2">下一步：预算与生成</el-button>
            <template v-else>
              <el-button data-testid="create-step-back" @click="createStep = 1">上一步</el-button>
              <el-button data-testid="preview-allocation" type="primary" :loading="loading" @click="previewFromForm">生成分配</el-button>
            </template>
          </template>
          <el-button v-else data-testid="preview-allocation" type="primary" :loading="loading" @click="previewFromForm">{{ t('relayPlanning.preview') }}</el-button>
          <el-button v-if="plan && !treeMode" data-testid="open-execution-confirmation" :icon="Check" type="success" :loading="confirming" :disabled="loading || departmentMismatch || plan.group_count === 0 || hasTargetNameErrors || hasUnreviewedRemovalSources || (!activeMappingID && selectedUserIDs.size === 0 && selectedUnmanagedRelayIDs.size === 0)" @click="requestExecution">{{ t(reviewLocked ? 'relayPlanning.continueExactOperation' : 'relayPlanning.confirmExecute') }}</el-button>
        </div>
        <el-alert v-if="error" class="mt-4" type="error" :closable="false" :title="error" />
      </section>

      <section v-if="treeMode" class="grid gap-4 lg:grid-cols-[320px_minmax(0,1fr)]">
        <el-alert v-if="mappingsError && !treeBaselineOutdated" class="lg:col-span-2" data-testid="tree-load-error" type="error" :closable="false" show-icon :title="mappingsError">
          <template #default><el-button size="small" :loading="mappingsLoading" @click="!mappingsLoading && loadMappings().catch(() => {})">重试</el-button></template>
        </el-alert>
        <el-alert v-if="treeDetailsError" class="lg:col-span-2" data-testid="tree-details-error" type="warning" :closable="false" show-icon :title="`账号与分组详情加载失败：${treeDetailsError}`">
          <template #default><el-button size="small" :loading="treeDetailsLoading" @click="loadFullMappings">重试</el-button></template>
        </el-alert>
        <aside class="min-w-0 space-y-3 lg:sticky lg:top-1.5 lg:max-h-[calc(100dvh-2rem)] lg:self-start lg:overflow-y-auto" data-testid="relay-tree-inspector">
          <header class="flex items-center justify-between gap-2">
            <h1 class="text-xl font-semibold text-slate-900">Relay 分组</h1>
            <el-button data-testid="tree-new-plan" :disabled="treeDraftBusy" @click="openNewPlan">+ 新建方案</el-button>
          </header>
          <div id="relay-tree-tools" class="space-y-3" />
          <el-alert v-if="treeBaselineOutdated && !treeApplication && !treeAppliedRefreshing" type="warning" :closable="false" show-icon :title="awaitingTreeOperation ? '正在应用改动' : '刷新方案后可继续编辑'">
            <template #default>
              <span v-if="treeDraftConflict" data-testid="tree-draft-conflict">方案已在其他地方更新。已保留本地草稿，重新加载前无法应用。</span>
              <span v-else>{{ treeRefreshError || mappingsError || '正在核对 Relay 最新状态…' }}</span>
              <el-button v-if="treeWriteState === 'unknown' && !awaitingTreeOperation && !treeApplication && !treeBaselineRefreshing" data-testid="tree-discard-unknown" size="small" @click="discardUnverifiedDraft">放弃草稿并重载</el-button>
              <el-button v-if="!awaitingTreeOperation && !treeApplication && !treeBaselineRefreshing" data-testid="tree-baseline-retry" size="small" @click="refreshPageMappings">{{ treeDraftConflict ? '放弃草稿并重载' : '重试刷新' }}</el-button>
            </template>
          </el-alert>
          <div v-if="!treeInspectorMapping && !plan" data-testid="tree-no-selection"
               class="rounded-lg border border-dashed border-slate-300 px-4 py-6 text-center">
            <p class="text-sm font-medium text-slate-700">未选择方案</p>
            <p class="mt-1 text-xs text-slate-500">点击分组名称，查看和管理所属方案</p>
          </div>
          <div v-show="treeInspectorMapping || plan" class="rounded-lg border border-slate-200 bg-white p-4 shadow-sm" data-testid="tree-plan-card">
            <template v-if="treeInspectorMapping || plan">
              <div class="flex items-start justify-between gap-2">
                <div class="min-w-0">
                  <div class="break-words text-base font-semibold text-slate-900">{{ treeInspectorMapping?.department_name || plan?.department_name || '未选择方案' }}</div>
                  <div class="mt-1 text-xs text-slate-500">{{ platformLabel(treeInspectorMapping?.platform || plan?.platform) || '从分组树选择一个平台' }}</div>
                </div>
                <el-tag v-if="treeBaselineOutdated" type="info" size="small">{{ treeBaselineRefreshing ? '核对中' : '待核对' }}</el-tag>
                <el-tag v-else-if="treeInspectorMapping?.alignment === 'operating'" type="warning" size="small">{{ alignmentText(treeInspectorMapping) }}</el-tag>
                <el-tag v-else-if="treeInspectorMapping?.alignment === 'unknown'" type="info" size="small">{{ treeDetailsLoading ? '核对中' : '待核对' }}</el-tag>
              </div>
              <div class="mt-3 grid grid-cols-3 gap-2 text-center">
                <div class="rounded bg-slate-50 p-2"><div class="text-[11px] text-slate-500">分组</div><div class="text-lg font-semibold">{{ treeStats.groups ?? '—' }}</div></div>
                <div class="rounded bg-slate-50 p-2"><div class="text-[11px] text-slate-500">成员</div><div class="text-lg font-semibold">{{ treeStats.members ?? '—' }}</div></div>
                <div class="rounded bg-slate-50 p-2" data-testid="tree-inspector-plan-accounts" title="各分组方案账号数之和。方案账号即 Relay 当前绑定的账号，包含不可调度账号；已打开的方案还包含尚未确认的改动；同一账号绑在多个分组时按分组各计一次"><div class="text-[11px] text-slate-500">方案账号</div><div class="text-lg font-semibold">{{ treeStats.planned ?? (treeDetailsLoading ? '…' : '—') }}</div></div>
              </div>
            </template>
            <div v-show="plan && (!treeInspectorMapping || activeMappingID === treeInspectorMapping.id)" id="relay-tree-trays" class="mt-3" />
            <template v-if="treeInspectorMapping || plan">
              <div v-if="treePlanLoading && treeInspectorMapping && activeMappingID !== treeInspectorMapping.id"
                   role="status" class="mt-3 flex items-center gap-2 rounded-md bg-blue-50 px-3 py-2 text-xs text-blue-700">
                <el-icon class="is-loading"><Refresh /></el-icon>正在加载这个方案…
              </div>
              <div class="mt-3 grid grid-cols-2 gap-2">
                <el-button v-if="treeInspectorMapping" class="!m-0" data-testid="tree-renew"
                  :loading="renewalLoadingID === treeInspectorMapping.id"
                  :disabled="treeDraftBusy || renewalLocked(treeInspectorMapping)"
                  @click="renewMapping(treeInspectorMapping)">续期</el-button>
                <el-button class="!m-0" :class="{ 'col-span-2': !treeInspectorMapping }" :disabled="!plan || reviewLocked || treeInspectorDraftDisabled" @click="addTreeGroup">+ 新增分组</el-button>
              </div>
              <p v-if="treeInspectorMapping && renewalLocked(treeInspectorMapping) && !treeDetailsLoading && !treeBaselineOutdated"
                 class="mt-2 text-xs text-slate-500">{{ treeInspectorMapping.alignment === 'operating' ? '操作完成后可续期' : '请先核对方案状态，再续期' }}</p>
              <p v-if="treeInspectorMapping?.alignment === 'unknown' && treeInspectorMapping.warnings?.length && !treeDetailsLoading && !treeBaselineOutdated"
                 role="alert" class="mt-3 rounded-md bg-amber-50 p-3 text-xs text-amber-900">
                {{ treeInspectorMapping.warnings.map(translateWarning).join(' ') }}
              </p>
              <div v-if="treeIssue && !treeBaselineOutdated" class="mt-3 rounded-md border border-amber-200 bg-amber-50/60 p-3" data-testid="tree-issue-card">
                <div class="flex items-start gap-2">
                  <span class="mt-0.5 flex h-4 w-4 flex-none items-center justify-center rounded-full bg-amber-400 text-[9px] font-bold text-white">!</span>
                  <div class="min-w-0 flex-1">
                    <div class="text-xs font-semibold text-slate-800">{{ treeIssue.title }}</div>
                  </div>
                </div>
                <p v-if="treeInspectorMapping?.active_operation?.lifecycle === 'blocked_external' || treeInspectorMapping?.active_operation?.pool_receipt_evidence_missing" class="mt-2 text-xs text-amber-900">
                  {{ treeInspectorMapping?.active_operation?.external_blocker?.resource_type === 'repair' ? repairBlockerMessage : treeIssue.description }}
                </p>
                <el-button v-else class="mt-2" size="small" type="primary" plain :disabled="treeDraftBusy || poolReceiptBusy !== null" @click="treeInspectorMapping && repairTreeIssue(treeInspectorMapping)">{{ treeInspectorMapping?.active_operation?.pool_receipt_recovery ? t('relayPlanning.checkPoolReceipt') : '查看并修复' }}</el-button>
              </div>

              <el-button v-if="plan && (!treeInspectorMapping || activeMappingID === treeInspectorMapping.id || treeApplication || treeBaselineOutdated)" class="mt-3 w-full" type="success" :loading="confirming || transferReviewLoading || !!treeSubmissionText" :aria-busy="confirming || transferReviewLoading || !!treeSubmissionText" :aria-label="treeConfirmLabel" :disabled="treeConfirmationDisabled" @click="requestTreeConfirmation">
                <span aria-live="polite" :data-testid="treeAppliedRefreshing ? 'tree-applied-refresh' : undefined">{{ treeConfirmLabel }}</span>
              </el-button>

              <details v-if="treeInspectorMapping" :key="treeInspectorMapping.id" class="mt-3 border-t border-slate-100 pt-2 text-xs text-slate-500">
                <summary class="cursor-pointer select-none py-1 font-medium text-slate-600">更多</summary>
                <div class="mt-1 space-y-1">
                  <button type="button" class="block w-full rounded px-2 py-1 text-left hover:bg-slate-50 disabled:text-slate-300" data-testid="tree-account-bindings"
                    :disabled="accountPanelBlocked || accountPanelLocked(treeInspectorMapping)"
                    @click="manageTreeAccounts(treeInspectorMapping)">
                    {{ treeInspectorMapping.account_management_initialized ? '查看账号绑定' : '接管当前账号' }}
                  </button>
                  <button class="block w-full rounded px-2 py-1 text-left hover:bg-slate-50 disabled:text-slate-300" :disabled="treeDraftBusy || !treeInspectorMapping || mappingLocked(treeInspectorMapping)" @click="treeInspectorMapping && rebind(treeInspectorMapping)">修改方案归属</button>
                  <button v-if="treeInspectorMapping?.active_operation?.pool_receipt_recovery" class="block w-full rounded px-2 py-1 text-left hover:bg-slate-50 disabled:text-slate-300" :disabled="poolReceiptBusy !== null" @click="recoverPoolReceipt(treeInspectorMapping)">{{ t('relayPlanning.checkPoolReceipt') }}</button>
                  <button v-if="treeInspectorMapping && recoveryAvailable(treeInspectorMapping, 'resume')" class="block w-full rounded px-2 py-1 text-left hover:bg-slate-50 disabled:text-slate-300" :disabled="treeDraftBusy" @click="reviewRecovery(treeInspectorMapping!, 'resume')">继续未完成操作</button>
                  <button v-if="treeInspectorMapping && recoveryAvailable(treeInspectorMapping, 'restore')" class="block w-full rounded px-2 py-1 text-left hover:bg-slate-50 disabled:text-slate-300" :disabled="treeDraftBusy" @click="reviewRecovery(treeInspectorMapping!, 'restore')">恢复原基线</button>
                </div>
              </details>
              <div class="mt-2 text-center text-[11px] text-slate-500">确认前只改本地计划，不写 Relay</div>
            </template>
          </div>
        </aside>
        <RelayTreeWorkbench
          ref="workbench"
          :mappings="mappings"
          :providers="providers"
          :plan="plan"
          :active-mapping-id="activeMappingID"
          :inspected-mapping-id="treeInspectorMapping?.id"
          :selected-user-ids="selectedUserIDs"
          :removed-user-ids="removedUserIDs"
          :removal-sources="removalSources"
          :selected-unmanaged-relay-ids="selectedUnmanagedRelayIDs"
          :review-locked="reviewLocked || treeDraftBusy"
          :loading="!mappings.length && (loading || mappingsLoading) && !treeBaselineRefreshing"
          :account-metrics="treeAccountMetrics"
          :metrics-provider-id="treeMetricsProvider"
          :group-health="treeGroupHealth"
          :health-at="treeHealthAt"
          :can-undo="!treeDraftBusy && treeUndoStack.length > 0"
          :plan-loading="treePlanLoading"
          :details-loading="treeDetailsLoading"
          :account-metrics-loading="treeAccountMetricsLoading"
          :week-usage-loading="treeWeekUsageLoading"
          :week-usage="treeWeekUsage"
          :week-usage-provider-id="treeWeekUsageProvider"
          :pending-transfers="pendingTransfers"
          :pending-account-transfers="pendingAccountTransfers"
          :mapping-load-states="treeMappingLoads"
          :draft-busy-text="treeBusyText"
          :active-draft-dirty="treeHasPlanChanges"
          :hide-issues="treeBaselineOutdated"
          :repair-busy="treeDraftBusy || recoveryLoading || recoveryConfirming"
          @repair="repairTreeIssue"
          @select-mapping="selectTreeMapping"
          @focus-mapping="focusTreeMapping"
          @prefetch-mapping="prefetchTreeMapping"
          @preload-mapping="preloadTreeMapping"
          @drop-member-unloaded="handleTreeUnloadedMemberDrop"
          @undo="undoTreeEdit"
          @add-group="addTreeGroup"
          @confirm="requestTreeConfirmation"
          @drop-member="handleTreeDrop"
          @drop-account="handleTreeAccountDrop"
          @rename-group="renameTreeGroup"
          @remove-account="handleTreeRemoveAccount"
          @remove-member="handleTreeRemove"
          @set-removal-source="handleTreeRemovalSource"
          @toggle-unmanaged="handleTreeToggleUnmanaged"
          @copy-member="openTreeCopy"
          @copy-member-mapping="openTreeCopyTo"
          @transfer-member="handleTreeTransfer"
          @retarget-member-transfer="handleTreeRetargetTransfer"
          @transfer-account="handleTreeTransferAccount"
          @retarget-account-transfer="handleTreeRetargetAccountTransfer"
          @notify="(message) => ElMessage.info(message)"
        >
          <template #refresh>
            <button type="button" data-testid="tree-refresh" class="flex h-8 w-8 items-center justify-center rounded-md text-slate-600 hover:bg-slate-200 focus-visible:ring-2 disabled:cursor-wait disabled:opacity-60"
              :title="t('relayPlanning.refreshMappings')" :aria-busy="refreshingTree"
              :disabled="refreshingTree || !!treeApplication" @click="refreshPageMappings">
              <el-icon :class="{ 'is-loading': refreshingTree }" :size="17"><Refresh /></el-icon>
              <span class="sr-only">{{ t('relayPlanning.refreshMappings') }}</span>
            </button>
          </template>
        </RelayTreeWorkbench>
      </section>

      <section v-if="!treeMode && plan" class="space-y-4">
		<el-alert v-if="reviewLocked && activeMapping" data-testid="legacy-review-lock" type="warning" :closable="false" show-icon :title="containmentTitle(activeMapping)" :description="t('relayPlanning.exactResumeLockedHelp')" />
		<fieldset class="contents" :disabled="reviewLocked" :aria-disabled="reviewLocked">
        <div class="grid gap-4 sm:grid-cols-3">
          <div class="rounded-lg border border-slate-200 bg-white p-4"><div class="text-xs text-slate-500">{{ t('relayPlanning.plannedGroups') }}</div><div class="mt-1 text-2xl font-semibold">{{ plan.group_count }}</div><div v-if="plan.group_count !== plan.recommended_group_count" class="mt-1 text-xs text-slate-500">{{ t('relayPlanning.recommended') }}: {{ plan.recommended_group_count }}</div></div>
          <div class="rounded-lg border border-slate-200 bg-white p-4"><div class="text-xs text-slate-500">{{ t('relayPlanning.selectedMembers') }}</div><div data-testid="plan-selected-members" class="mt-1 text-2xl font-semibold">{{ selectedUserIDs.size }}</div></div>
          <div class="rounded-lg border border-slate-200 bg-white p-4"><div class="text-xs text-slate-500">{{ t('relayPlanning.planningTarget') }}</div><div class="mt-1 text-2xl font-semibold">${{ plan.weekly_cost_target.toFixed(2) }}</div></div>
        </div>
        <p v-if="departmentMismatch && !loading" role="alert" data-testid="department-preview-error" class="break-words text-sm text-red-700">{{ t('relayPlanning.departmentMismatch', { department: form.department_id }) }}</p>
        <p v-else-if="departmentReview" data-testid="department-change" class="max-h-52 overflow-y-auto whitespace-pre-line break-words text-sm" :class="plan.department_change?.blocker ? 'text-red-700' : 'text-slate-800'">{{ departmentReview }}</p>
        <el-alert v-if="planWarnings.length" type="warning" :closable="false" :title="t('relayPlanning.reviewWarnings')" class="whitespace-pre-line">
          <template #default><span data-testid="plan-warnings">{{ planWarnings.join('\n') }}</span></template>
        </el-alert>
        <div class="rounded-lg border border-slate-200 bg-white p-4">
          <div class="mb-2 text-sm font-semibold text-slate-900">{{ t('relayPlanning.candidatesRank') }}</div>
          <div data-testid="candidate-sections" class="space-y-4">
            <section v-for="(section, sectionIndex) in candidateSections" :key="section.key" :data-testid="`candidate-section-${sectionIndex}`" class="rounded-md border border-slate-200">
              <button :data-testid="`candidate-section-toggle-${sectionIndex}`" type="button" class="flex w-full items-center gap-2 px-3 py-2 text-left" :aria-expanded="!collapsedCandidateSections.has(section.key)" @click="toggleCandidateSection(section.key)">
                <el-icon class="h-4 w-4 shrink-0 text-slate-500"><ArrowRight v-if="collapsedCandidateSections.has(section.key)" /><ArrowDown v-else /></el-icon>
                <span :data-testid="`candidate-section-department-${sectionIndex}`" :title="section.path" class="min-w-0 truncate font-medium text-slate-900">{{ section.label }}</span>
                <span class="ml-auto shrink-0 text-xs text-slate-500"><span :data-testid="`candidate-section-members-${sectionIndex}`">{{ t('relayPlanning.candidateSectionMembers', { count: section.candidates.length }) }}</span> · <span :data-testid="`candidate-section-cost-${sectionIndex}`">{{ t('relayPlanning.candidateSectionCost', { cost: candidateSectionCost(section) }) }}</span> · <span :data-testid="`candidate-section-selected-${sectionIndex}`">{{ t('relayPlanning.candidateSectionSelected', { count: section.selectedCount }) }}</span></span>
              </button>
              <div v-if="!collapsedCandidateSections.has(section.key)" class="border-t border-slate-200">
                <div v-if="!wideContentLayout" data-testid="candidate-card-layout" class="space-y-3 p-3">
                  <article v-for="candidate in section.candidates" :key="candidate.user_id" class="rounded-md border border-slate-200 p-3">
                    <div class="flex items-start justify-between gap-3">
                      <div class="min-w-0"><div class="break-words font-medium text-slate-900" :data-testid="`candidate-user-${candidate.user_id}`">{{ candidateIdentity(candidate) }}</div><div v-if="candidateSecondaryEmail(candidate)" :data-testid="`candidate-email-${candidate.user_id}`" class="break-words text-xs text-slate-500">{{ candidate.email }}</div></div>
                      <el-checkbox :model-value="selectedUserIDs.has(candidate.user_id)" :disabled="!candidate.can_add" @change="(value) => toggleCandidate(candidate.user_id, value === true)" />
                    </div>
                    <dl class="mt-3 grid grid-cols-2 gap-x-4 gap-y-2 text-xs"><div><dt class="text-slate-500">{{ t('relayPlanning.cost30d') }}</dt><dd class="font-medium">{{ candidate.usage_known === false ? t('relayPlanning.unknown') : `$${candidate.range_cost.toFixed(2)}` }}</dd></div><div><dt class="text-slate-500">{{ t('relayPlanning.tokens30d') }}</dt><dd class="font-medium">{{ candidate.usage_known === false ? t('relayPlanning.unknown') : candidate.range_tokens }}</dd></div><div><dt class="text-slate-500">{{ t('relayPlanning.requests30d') }}</dt><dd :data-testid="`candidate-requests-${candidate.user_id}`" class="font-medium">{{ candidateRequests(candidate) }}</dd></div><div><dt class="text-slate-500" :title="t('relayPlanning.rpmPeakHelp')">{{ t('relayPlanning.rpmPeak') }}</dt><dd :data-testid="`candidate-rpm-${candidate.user_id}`" class="font-medium">{{ candidatePeakRPM(candidate) }}</dd></div><div><dt class="text-slate-500">{{ t('relayPlanning.globalRank') }}</dt><dd class="font-medium">{{ candidate.global_token_rank || '-' }}</dd></div><div><dt class="text-slate-500">{{ t('relayPlanning.keys') }}</dt><dd class="font-medium">{{ candidate.migratable_key_count }}</dd></div></dl>
                    <div v-if="selectedUserIDs.has(candidate.user_id)" class="mt-3"><span v-if="memberActions[String(candidate.user_id)]?.mode === 'add_additionally'" class="text-xs text-slate-600">{{ t('relayPlanning.targetOnly') }}</span><span v-else-if="candidate.disposition === 'retained'" :data-testid="`candidate-source-${candidate.user_id}`" class="text-xs text-slate-600">{{ candidateDispositionText(candidate) }}</span><el-select v-else :data-testid="`candidate-source-${candidate.user_id}`" :model-value="memberSources[String(candidate.user_id)] ?? 0" class="w-full" @change="(value) => setMemberSource(candidate.user_id, Number(value || 0))"><el-option :label="t('relayPlanning.targetOnly')" :value="0" /><el-option v-for="item in groups" :key="item.group_id" :label="`${item.group_name} (#${item.group_id})`" :value="Number(item.group_id)" /></el-select></div>
                    <div class="mt-3"><el-select v-if="candidate.can_add" :data-testid="`candidate-target-${candidate.user_id}`" :model-value="candidateAssignmentIndex(candidate.user_id)" class="w-full" clearable :placeholder="t('relayPlanning.unassigned')" @change="(value) => moveCandidate(candidate.user_id, value === null || value === undefined || value === '' ? null : Number(value))"><el-option v-for="assignment in plan.assignments" :key="assignment.index" :label="assignment.target_group_name || `${t('relayPlanning.group')} ${assignment.index + 1}`" :value="assignment.index" /></el-select><span v-else class="text-xs text-slate-400">{{ t('relayPlanning.notAvailable') }}</span></div>
                    <div class="mt-2"><el-tag :type="candidateDispositionTag(candidate)">{{ candidateDispositionText(candidate) }}</el-tag><div v-if="candidate.warnings?.length" :data-testid="`candidate-warning-${candidate.user_id}`" class="mt-1 text-xs text-amber-700">{{ candidate.warnings.map(translateWarning).join('; ') }}</div></div>
                  </article>
                </div>
                <el-table v-else data-testid="candidate-table-layout" :data="section.candidates" stripe>
                  <el-table-column :label="t('relayPlanning.select')" width="70"><template #default="scope"><el-checkbox :model-value="selectedUserIDs.has(scope.row.user_id)" :disabled="!scope.row.can_add" @change="(value) => toggleCandidate(scope.row.user_id, value === true)" /></template></el-table-column>
                  <el-table-column :label="t('relayPlanning.user')" min-width="200" sortable :sort-by="candidateUserSortKey"><template #default="scope"><div class="min-w-0"><div :data-testid="`candidate-user-${scope.row.user_id}`" class="break-words font-medium text-slate-900">{{ candidateIdentity(scope.row) }}</div><div v-if="candidateSecondaryEmail(scope.row)" :data-testid="`candidate-email-${scope.row.user_id}`" class="break-words text-xs text-slate-500">{{ scope.row.email }}</div></div></template></el-table-column>
                  <el-table-column prop="range_cost" :label="t('relayPlanning.cost30d')" width="150" sortable :sort-method="candidateCostSort"><template #default="scope">{{ scope.row.usage_known === false ? t('relayPlanning.unknown') : `$${scope.row.range_cost.toFixed(2)}` }}</template></el-table-column>
                  <el-table-column prop="range_tokens" :label="t('relayPlanning.tokens30d')" width="150" sortable :sort-method="candidateTokensSort"><template #default="scope">{{ scope.row.usage_known === false ? t('relayPlanning.unknown') : scope.row.range_tokens }}</template></el-table-column>
                  <el-table-column prop="range_requests" :label="t('relayPlanning.requests30d')" width="170" sortable :sort-method="candidateRequestsSort"><template #default="scope"><span :data-testid="`candidate-requests-${scope.row.user_id}`" class="tabular-nums">{{ candidateRequests(scope.row) }}</span></template></el-table-column>
                  <el-table-column :label="t('relayPlanning.rpmPeak')" width="130" sortable :sort-method="candidateRpmSort"><template #header><el-tooltip :content="t('relayPlanning.rpmPeakHelp')" placement="top"><span class="cursor-help border-b border-dashed border-slate-400">{{ t('relayPlanning.rpmPeak') }}</span></el-tooltip></template><template #default="scope"><span :data-testid="`candidate-rpm-${scope.row.user_id}`" class="tabular-nums">{{ candidatePeakRPM(scope.row) }}</span></template></el-table-column>
                  <el-table-column prop="global_token_rank" :label="t('relayPlanning.globalRank')" width="110" sortable />
                  <el-table-column prop="migratable_key_count" :label="t('relayPlanning.keys')" width="80" sortable />
                  <el-table-column :label="t('relayPlanning.target')" min-width="170"><template #default="scope"><el-select v-if="scope.row.can_add" :data-testid="`candidate-target-${scope.row.user_id}`" :model-value="candidateAssignmentIndex(scope.row.user_id)" clearable :placeholder="t('relayPlanning.unassigned')" @change="(value) => moveCandidate(scope.row.user_id, value === null || value === undefined || value === '' ? null : Number(value))"><el-option v-for="assignment in plan.assignments" :key="assignment.index" :label="assignment.target_group_name || `${t('relayPlanning.group')} ${assignment.index + 1}`" :value="assignment.index" /></el-select><span v-else class="text-xs text-slate-400">{{ t('relayPlanning.notAvailable') }}</span></template></el-table-column>
                  <el-table-column :label="t('relayPlanning.sourceGroup')" min-width="180"><template #default="scope"><span v-if="memberActions[String(scope.row.user_id)]?.mode === 'add_additionally'" class="text-xs text-slate-600">{{ t('relayPlanning.targetOnly') }}</span><span v-else-if="scope.row.disposition === 'retained'" :data-testid="`candidate-source-${scope.row.user_id}`" class="text-xs text-slate-600">{{ candidateDispositionText(scope.row) }}</span><el-select v-else-if="selectedUserIDs.has(scope.row.user_id)" :data-testid="`candidate-source-${scope.row.user_id}`" :model-value="memberSources[String(scope.row.user_id)] ?? 0" @change="(value) => setMemberSource(scope.row.user_id, Number(value || 0))"><el-option :label="t('relayPlanning.targetOnly')" :value="0" /><el-option v-for="item in groups" :key="item.group_id" :label="`${item.group_name} (#${item.group_id})`" :value="Number(item.group_id)" /></el-select><span v-else>-</span></template></el-table-column>
                  <el-table-column :label="t('relayPlanning.status')" min-width="180"><template #default="scope"><el-tag :type="candidateDispositionTag(scope.row)">{{ candidateDispositionText(scope.row) }}</el-tag><div v-if="scope.row.warnings?.length" :data-testid="`candidate-warning-${scope.row.user_id}`" class="mt-1 text-xs text-amber-700">{{ scope.row.warnings.map(translateWarning).join('; ') }}</div></template></el-table-column>
                </el-table>
              </div>
            </section>
          </div>
        </div>
        <div class="rounded-lg border border-slate-200 bg-white p-4">
          <div class="mb-2 flex items-center justify-between gap-3"><div class="text-sm font-semibold text-slate-900">{{ t('relayPlanning.proposedGroups') }}</div><div class="flex items-center gap-2"><el-button v-if="activeMappingID" data-testid="apply-all-target-names" size="small" type="primary" plain @click="applyAllTargetNames">{{ t('relayPlanning.applyAllNames') }}</el-button><el-button data-testid="add-suggested-group" size="small" type="primary" plain :icon="Plus" @click="addSuggestedGroup">{{ t('relayPlanning.addSuggestedGroup') }}</el-button></div></div>
          <div class="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
            <div v-for="assignment in plan.assignments" :key="assignment.index" :data-testid="`suggested-group-${assignment.index}`" class="rounded-md border border-slate-200 p-3">
              <div class="flex justify-between gap-3 text-sm font-medium"><span class="min-w-0 break-words">{{ assignment.target_group_name || `${t('relayPlanning.group')} ${assignment.index + 1}` }}<span v-if="assignment.target_group_id" class="text-slate-500"> (#{{ assignment.target_group_id }})</span></span><span class="flex shrink-0 items-center gap-2"><span class="flex flex-col items-end text-right leading-tight"><span class="tabular-nums">${{ assignment.total_cost.toFixed(2) }}</span><el-tooltip :content="t('relayPlanning.rpmSumHelp')" placement="top"><span :data-testid="`suggested-rpm-sum-${assignment.index}`" class="cursor-help whitespace-nowrap text-xs font-normal text-slate-500">{{ t('relayPlanning.rpmSum') }} {{ formatTokenCount(assignment.peak_rpm_sum) }}</span></el-tooltip></span><el-tooltip v-if="(!activeMappingID || !assignment.target_group_id) && plan.assignments.length > 1" :content="t('relayPlanning.removeSuggestedGroup')"><el-button :data-testid="`remove-suggested-group-${assignment.index}`" circle size="small" type="danger" plain :icon="Delete" :aria-label="t('relayPlanning.removeSuggestedGroup')" @click="removeSuggestedGroup(assignment.index)" /></el-tooltip></span></div>
				<div v-if="activeMappingID" class="mt-3 space-y-2">
					<div class="grid gap-1 text-xs text-slate-500"><div>{{ t('relayPlanning.currentName') }}: <span class="break-words text-slate-700">{{ assignment.current_target_group_name }}</span></div><div>{{ t('relayPlanning.suggestedName') }}: <span class="break-words text-slate-700">{{ assignment.suggested_target_group_name }}</span></div></div>
					<el-checkbox :data-testid="`rename-target-${assignment.index}`" :model-value="Boolean(assignment.rename_selected)" :disabled="assignment.target_unavailable" @change="(value) => toggleTargetRename(assignment.index, value === true)">{{ t('relayPlanning.renameTarget') }}</el-checkbox>
				</div>
				<el-input v-if="!activeMappingID || !assignment.target_group_id || assignment.rename_selected" :model-value="assignment.target_group_name" :data-testid="`target-name-${assignment.index}`" class="mt-2" maxlength="100" show-word-limit :placeholder="t('relayPlanning.targetName')" @update:model-value="(value) => setTargetName(assignment.index, String(value))" />
				<div v-if="targetNameErrors[assignment.index]" class="mt-1 text-xs text-red-600">{{ targetNameErrors[assignment.index] }}</div>
              <div class="mt-2 text-xs text-slate-500">{{ t('relayPlanning.memberCount', { count: assignment.user_ids?.length ?? 0 }) }}</div>
				<div class="mt-3 border-t border-slate-200 pt-3">
					<div class="text-xs font-semibold text-slate-500">{{ t('relayPlanning.desiredAccounts') }}</div>
					<div v-if="assignment.accounts.length" class="mt-2 space-y-2">
						<div v-for="account in assignment.accounts" :key="account.id" class="flex items-center justify-between gap-3 text-sm">
							<span class="min-w-0"><span class="block break-words font-medium">{{ account.name }} (#{{ account.id }})</span><span class="block text-xs" :class="account.status !== 'active' || !account.schedulable ? 'text-amber-700' : 'text-slate-500'">{{ account.type }} · {{ account.status }} · {{ account.schedulable ? t('relayPlanning.schedulable') : t('relayPlanning.notSchedulable') }}</span></span>
							<span class="flex shrink-0 gap-1">
								<el-tooltip :content="t('relayPlanning.remove')"><el-button :data-testid="`remove-target-account-${assignment.index}-${account.id}`" circle size="small" type="danger" plain :icon="Delete" :aria-label="t('relayPlanning.remove')" @click="removeAccountFromPreviewTarget(assignment.index, account.id)" /></el-tooltip>
							</span>
						</div>
					</div>
					<el-empty v-else :description="t('relayPlanning.noDesiredAccounts')" :image-size="48" />
						<el-input :data-testid="`target-account-search-${assignment.index}`" :model-value="previewAccountSearches[assignment.index]?.query || ''" :loading="previewAccountSearches[assignment.index]?.loading" clearable class="mt-3" :placeholder="t('relayPlanning.searchAccounts')" @input="(value) => schedulePreviewAccountSearch(assignment.index, value)" />
						<el-alert v-if="previewAccountSearches[assignment.index]?.error" class="mt-2" type="error" :closable="false" show-icon :title="previewAccountSearches[assignment.index]?.error" />
						<el-button v-if="previewAccountSearches[assignment.index]?.error" class="mt-1 !ml-0" size="small" type="primary" link @click="searchPreviewAccountPage(assignment.index, previewAccountSearches[assignment.index]?.page ?? 1)">{{ t('relayPlanning.retry') }}</el-button>
						<div v-if="previewAccountSearches[assignment.index]?.items.length" class="mt-2 divide-y divide-slate-100 border-y border-slate-100">
						<div v-for="account in previewAccountSearches[assignment.index]?.items ?? []" :key="account.id" class="flex items-center justify-between gap-3 py-2 text-sm">
							<span class="min-w-0"><span class="block truncate font-medium">{{ account.name }} (#{{ account.id }})</span><span class="block truncate text-xs" :class="account.status !== 'active' || !account.schedulable ? 'text-amber-700' : 'text-slate-500'">{{ account.type }} · {{ account.status }} · {{ account.schedulable ? t('relayPlanning.schedulable') : t('relayPlanning.notSchedulable') }}</span></span>
							<el-tooltip :content="t('relayPlanning.add')"><el-button :data-testid="`add-target-account-${assignment.index}-${account.id}`" circle size="small" type="primary" :icon="Plus" :disabled="assignment.accounts.some((item) => item.id === account.id)" :aria-label="t('relayPlanning.add')" @click="addAccountToPreviewTarget(assignment.index, account)" /></el-tooltip>
						</div>
						<el-pagination
							v-if="(previewAccountSearches[assignment.index]?.total ?? 0) > (previewAccountSearches[assignment.index]?.page_size ?? 20)"
							:data-testid="`target-account-pagination-${assignment.index}`"
							class="mt-2 justify-end"
							size="small"
							background
							:layout="desktopPagination ? 'prev, pager, next' : 'prev, slot, next'"
							:pager-count="5"
							:current-page="previewAccountSearches[assignment.index]?.page ?? 1"
							:page-size="previewAccountSearches[assignment.index]?.page_size ?? 20"
							:total="previewAccountSearches[assignment.index]?.total ?? 0"
							:disabled="previewAccountSearches[assignment.index]?.loading"
							@current-change="(page) => searchPreviewAccountPage(assignment.index, page)"
						>
							<span v-if="!desktopPagination" class="px-1 text-xs text-slate-500">{{ baseT('pagination.pageOf', { page: previewAccountSearches[assignment.index]?.page ?? 1, pages: Math.ceil((previewAccountSearches[assignment.index]?.total ?? 0) / (previewAccountSearches[assignment.index]?.page_size ?? 20)) }) }}</span>
						</el-pagination>
					</div>
				</div>
						<div v-if="assignment.user_ids?.length" class="mt-2 space-y-2 text-sm text-slate-700"><div v-for="userID in assignment.user_ids" :key="userID"><div class="flex items-center justify-between gap-2"><span class="min-w-0 break-words">{{ candidateLabel(userID) }}</span><el-tooltip v-if="activeMappingID" :content="t('relayPlanning.removeMember')"><el-button :data-testid="`remove-member-${userID}`" circle size="small" type="danger" plain :icon="Delete" :aria-label="t('relayPlanning.removeMember')" @click="moveCandidate(userID, null)" /></el-tooltip></div><div v-if="memberActions[String(userID)]" class="mt-1"><span v-if="!activeMappingID" class="text-xs text-slate-600">{{ t('relayPlanning.newPlanAdditional') }}</span><el-radio-group v-else :model-value="memberActions[String(userID)].mode" size="small" @change="(value) => setMemberAction(userID, value === 'add_additionally' ? 'add_additionally' : 'move_here')"><el-radio-button value="move_here">{{ t('relayPlanning.moveHere') }}</el-radio-button><el-radio-button value="add_additionally">{{ t('relayPlanning.addAdditionally') }}</el-radio-button></el-radio-group><div class="mt-1 text-xs text-amber-700">{{ managedAssignmentsByUser[String(userID)]?.map((item) => `${item.department_name || item.department_id} · #${item.target_group_id}`).join(', ') }}</div><div v-if="activeMappingID && memberActions[String(userID)].mode === 'add_additionally'" class="mt-1 text-xs text-amber-700">{{ t('relayPlanning.addAdditionallyWarning') }}</div></div></div></div>
						<el-input :data-testid="`target-user-search-${assignment.index}`" :model-value="targetSearches[assignment.index]?.query || ''" :loading="targetSearches[assignment.index]?.loading" clearable class="mt-3" :placeholder="t('relayPlanning.searchUsers')" @input="(value) => scheduleUserSearch(assignment.index, value)" />
						<el-alert v-if="targetSearches[assignment.index]?.error" class="mt-2" type="error" :closable="false" show-icon :title="targetSearches[assignment.index]?.error" />
						<el-button v-if="targetSearches[assignment.index]?.error" class="mt-1 !ml-0" size="small" type="primary" link @click="searchUserPage(assignment.index, targetSearches[assignment.index]?.page ?? 1)">{{ t('relayPlanning.retry') }}</el-button>
						<div v-if="targetSearches[assignment.index]?.items.length" class="mt-2 divide-y divide-slate-100 border-y border-slate-100">
							<div v-for="item in targetSearches[assignment.index]?.items ?? []" :key="item.user_id" class="flex items-center justify-between gap-3 py-2 text-sm">
                  <span class="min-w-0"><span class="block truncate font-medium">{{ item.username || item.email }}</span><span class="block truncate text-xs text-slate-500">{{ item.department?.display_path || item.department?.name || '-' }}</span><span v-if="item.disabled_reason" class="block text-xs text-amber-700">{{ item.disabled_reason }}</span></span>
                  <el-button :data-testid="`add-searched-user-${assignment.index}-${item.user_id}`" size="small" type="primary" :disabled="!item.selectable || loading || departmentMismatch" @click="addSearchedUser(assignment.index, item)">{{ t('relayPlanning.add') }}</el-button>
                </div>
							<el-pagination v-if="(targetSearches[assignment.index]?.total ?? 0) > (targetSearches[assignment.index]?.page_size ?? 20)" :data-testid="`target-user-pagination-${assignment.index}`" class="mt-2 justify-end" size="small" background :layout="desktopPagination ? 'prev, pager, next' : 'prev, slot, next'" :pager-count="5" :current-page="targetSearches[assignment.index]?.page ?? 1" :page-size="targetSearches[assignment.index]?.page_size ?? 20" :total="targetSearches[assignment.index]?.total ?? 0" :disabled="targetSearches[assignment.index]?.loading" @current-change="(page) => searchUserPage(assignment.index, page)">
								<span v-if="!desktopPagination" class="px-1 text-xs text-slate-500">{{ baseT('pagination.pageOf', { page: targetSearches[assignment.index]?.page ?? 1, pages: Math.ceil((targetSearches[assignment.index]?.total ?? 0) / (targetSearches[assignment.index]?.page_size ?? 20)) }) }}</span>
                </el-pagination>
              </div>
            </div>
          </div>
			</div>
			<div v-if="removedUserIDs.size" data-testid="removed-member-source-review" class="rounded-md border border-amber-200 bg-amber-50 p-3">
				<div class="text-sm font-semibold text-slate-900">{{ t('relayPlanning.removalDestination') }}</div>
				<el-alert v-if="hasUnreviewedRemovalSources" class="mt-2" type="warning" :closable="false" show-icon :title="t('relayPlanning.removalDestinationRequired')" />
				<div class="mt-3 space-y-2">
					<div v-for="userID in removedUserIDs" :key="userID" class="grid gap-2 sm:grid-cols-[minmax(0,1fr)_minmax(12rem,1fr)] sm:items-center">
						<span class="min-w-0 break-words text-sm text-slate-700">{{ candidateLabel(userID) }}</span>
						<el-select
							:data-testid="`removed-member-source-${userID}`"
							:model-value="removalSources[String(userID)] ?? undefined"
							class="w-full"
							:disabled="lockedRemovalSourceUserIDs.has(userID)"
							:placeholder="t('relayPlanning.removalDestinationRequired')"
							@change="(value) => setMemberSource(userID, Number(value || 0))"
						>
							<el-option :label="t('relayPlanning.targetOnly')" :value="0" />
							<el-option v-for="item in removalSourceGroups()" :key="item.group_id" :label="`${item.group_name} (#${item.group_id})`" :value="Number(item.group_id)" />
						</el-select>
					</div>
				</div>
			</div>
        <div class="rounded-lg border border-dashed border-slate-300 bg-slate-50 p-4">
          <div class="mb-2 text-sm font-semibold text-slate-900">{{ t('relayPlanning.unassigned') }}</div>
          <div v-if="unassignedCandidates.length" class="flex flex-wrap gap-2"><el-tag v-for="candidate in unassignedCandidates" :key="candidate.user_id" type="warning">{{ candidate.username || candidate.email }}</el-tag></div>
          <div v-else class="text-sm text-slate-500">{{ t('relayPlanning.noUnassigned') }}</div>
        </div>
        <div v-if="plan.unmanaged_members?.length" class="rounded-lg border border-amber-200 bg-amber-50 p-4">
          <div class="mb-2 text-sm font-semibold text-slate-900">{{ t('relayPlanning.unmanagedMembers') }}</div>
          <p class="mb-3 text-xs text-slate-600">{{ t('relayPlanning.unmanagedMembersHelp') }}</p>
          <div class="space-y-2">
            <label v-for="member in plan.unmanaged_members" :key="member.relay_user_id" class="flex items-start gap-3 rounded-md border border-amber-200 bg-white p-3 text-sm">
              <el-checkbox :model-value="selectedUnmanagedRelayIDs.has(member.relay_user_id)" @change="(value) => toggleUnmanagedRelayUser(member.relay_user_id, value === true)" />
              <span class="min-w-0"><span class="block break-words font-medium">{{ member.username || member.email || `Relay #${member.relay_user_id}` }}</span><span class="block break-words text-xs text-slate-500">{{ member.email }} · {{ member.cost_unknown ? '—' : '$' + member.range_cost.toFixed(2) }} · {{ t('relayPlanning.targetGroups') }}: {{ member.target_group_ids.join(', ') }}</span></span>
            </label>
          </div>
        </div>
		</fieldset>
      </section>

		<section v-if="lastExecution && (!treeMode || hasExecutionFailures)" class="border-y border-slate-200 bg-white px-4 py-4">
			<div class="mb-3 flex items-center gap-2 text-sm font-semibold text-slate-900">
				<span>{{ t('relayPlanning.executionResults') }}</span>
				<el-button v-if="hasExecutionFailures" class="ml-auto" size="small" type="primary" plain @click="retryFailedExecution">重试失败项</el-button>
			</div>
			<el-alert v-if="lastExecution.mapping?.status === 'needs_retry'" data-testid="execution-needs-retry" class="mb-3" type="error" :closable="false" show-icon :title="t('relayPlanning.needsRetry')" />
			<div v-if="lastExecution.members?.some((member) => member.error)" class="mb-3 divide-y divide-red-100 border-y border-red-100">
				<div v-for="member in lastExecution.members.filter((item) => item.error)" :key="`${member.user_id || 0}:${member.relay_user_id || 0}:${member.target_group_id || 0}`" :data-testid="`execution-member-error-${member.user_id || member.relay_user_id}`" class="py-2 text-sm">
					<div class="font-medium text-slate-900">{{ member.user_id ? candidateLabel(member.user_id) : `Relay #${member.relay_user_id}` }}</div>
					<div class="mt-1 break-words text-xs text-red-600">{{ member.error }}</div>
				</div>
			</div>
			<div class="divide-y divide-slate-200">
				<div v-for="group in treeMode ? lastExecution.groups?.filter(groupExecutionFailed) : lastExecution.groups" :key="group.index" class="flex flex-wrap items-start justify-between gap-3 py-3 first:pt-0 last:pb-0">
					<div class="min-w-0"><div class="break-words text-sm font-medium text-slate-900">{{ group.name || t('relayPlanning.groupNumber', { id: group.id ?? group.index + 1 }) }}</div><div v-if="group.creation" class="break-words text-xs text-slate-500">{{ t('relayPlanning.templateGroup') }}: {{ lastExecution.plan.template_group_name }}</div><div v-else-if="group.current_name && group.current_name !== group.name" class="break-words text-xs text-slate-500">{{ group.current_name }} -> {{ group.name }}</div><div v-if="group.error" class="mt-1 break-words text-xs text-red-600">{{ group.error }}</div></div>
					<el-tag :type="group.creation === 'failed' || (!group.creation && group.rename === 'failed') ? 'danger' : group.creation === 'completed' || (!group.creation && group.rename === 'succeeded') ? 'success' : 'info'">{{ group.creation ? creationResultText(group.creation) : renameResultText(group.rename) }}</el-tag>
				</div>
			</div>
		</section>

      <section v-if="!treeMode" class="rounded-lg border border-slate-200 bg-white p-4">
        <div v-if="!treeMode" class="mb-2 flex items-center justify-between"><div class="text-sm font-semibold text-slate-900">{{ t('relayPlanning.managedMappings') }}</div><span class="text-xs text-slate-500">{{ t('relayPlanning.groupIdsAuthoritative') }}</span></div>
        <p v-if="mergedMappingID" ref="mergedMappingNotice" tabindex="-1" role="status" data-testid="merged-mapping" class="my-2 break-words text-sm text-slate-700">{{ t('relayPlanning.mergedMapping', { id: mergedMappingID }) }}</p>
        <el-empty v-if="!mappings.length" :description="t('relayPlanning.noMappings')" />
        <div v-if="!treeMode && mappings.length && !wideContentLayout" data-testid="mapping-card-layout" class="space-y-3">
          <article v-for="mapping in paginatedMappings" :key="mapping.id" class="rounded-md border border-slate-200 p-3">
            <div class="flex items-start justify-between gap-3"><div class="min-w-0"><div class="break-words font-medium text-slate-900">{{ mapping.department_name || mapping.department_id }}</div><div class="text-xs text-slate-500">{{ mapping.platform }}</div></div><span class="flex shrink-0 flex-wrap justify-end gap-1"><el-tag :type="mapping.alignment === 'drifted' ? 'danger' : mapping.alignment === 'operating' ? 'warning' : 'success'">{{ alignmentText(mapping) }}</el-tag><el-tag v-if="mapping.active_operation" type="info">{{ operationLifecycleText(mapping) }}</el-tag><el-tag v-if="mapping.status === 'needs_retry'" type="warning">{{ t('relayPlanning.needsRetry') }}</el-tag></span></div>
            <dl class="mt-3 space-y-2 text-sm"><div><dt class="text-xs text-slate-500">{{ t('relayPlanning.templateGroup') }}</dt><dd class="break-words">{{ mapping.template_group_name || '-' }} (#{{ mapping.template_group_id }})</dd></div><div><dt class="text-xs text-slate-500">{{ t('relayPlanning.migrationSource') }}</dt><dd class="break-words">{{ mapping.source_group_name }} (#{{ mapping.source_group_id }})</dd></div><div><dt class="text-xs text-slate-500">{{ t('relayPlanning.managedGroups') }}</dt><dd class="break-words">{{ mapping.group_ids.join(', ') || '-' }}</dd></div></dl>
            <div v-if="mapping.warnings?.length" class="mt-2 break-words text-xs text-amber-700">{{ mapping.warnings.map(translateWarning).join('; ') }}</div>
			<el-alert v-if="containmentMode(mapping) !== 'none'" :data-testid="`mapping-containment-${mapping.id}`" class="mt-2" type="warning" :closable="false" show-icon :title="containmentTitle(mapping)" :description="t(containmentMode(mapping) === 'resume_exact' ? 'relayPlanning.exactResumeHelp' : 'relayPlanning.manualInterventionHelp')" />
			<el-alert v-else-if="mapping.alignment === 'drifted'" :data-testid="`mapping-drift-${mapping.id}`" class="mt-2" type="error" :closable="false" show-icon :title="t('relayPlanning.alignmentDrifted')" :description="mapping.alignment_differences?.map(translateWarning).join('; ')" />
			<el-alert v-if="mapping.active_operation?.lifecycle === 'blocked_external'" :data-testid="`mapping-external-blocker-${mapping.id}`" class="mt-2" type="error" :closable="false" show-icon :title="t('relayPlanning.externalBlocker')" :description="t('relayPlanning.externalBlockerDetail', { type: mapping.active_operation.external_blocker?.resource_type || '-', id: mapping.active_operation.external_blocker?.resource_id || '-' })" />
            <div v-if="mapping.department_suggestions?.length" class="mt-2 text-xs text-slate-500">{{ t('relayPlanning.departmentSuggestions') }}: {{ mapping.department_suggestions.map(departmentSuggestionLabel).join(', ') }}</div>
            <div class="mt-3 flex flex-wrap gap-2"><el-button v-if="mapping.active_operation?.pool_receipt_recovery" size="small" :loading="poolReceiptBusy === mapping.active_operation.id" :disabled="poolReceiptBusy !== null" @click="recoverPoolReceipt(mapping)">{{ t('relayPlanning.checkPoolReceipt') }}</el-button><el-button v-if="recoveryAvailable(mapping, 'resume')" :data-testid="`resume-operation-${mapping.id}`" size="small" type="primary" :loading="recoveryLoading && recoveryMapping?.id === mapping.id" @click="reviewRecovery(mapping, 'resume')">{{ t('relayPlanning.continueToTarget') }}</el-button><el-button v-if="recoveryAvailable(mapping, 'restore')" :data-testid="`restore-operation-${mapping.id}`" size="small" type="warning" plain :loading="recoveryLoading && recoveryMapping?.id === mapping.id" @click="reviewRecovery(mapping, 'restore')">{{ t('relayPlanning.restoreBaseline') }}</el-button><el-button :data-testid="`replan-mapping-${mapping.id}`" size="small" type="primary" :disabled="replanLocked(mapping)" @click="replan(mapping)">{{ t(containmentMode(mapping) === 'resume_exact' ? 'relayPlanning.continueExactOperation' : 'relayPlanning.replan') }}</el-button><el-button :data-testid="`renew-mapping-${mapping.id}`" size="small" :icon="Calendar" :loading="renewalLoadingID === mapping.id" :disabled="renewalLocked(mapping) || (renewalLoadingID !== null && renewalLoadingID !== mapping.id)" @click="renewMapping(mapping)">{{ t('relayPlanning.renewSubscriptions') }}</el-button><el-button :data-testid="`rebind-mapping-${mapping.id}`" size="small" :loading="rebindPendingID === mapping.id" :disabled="mappingLocked(mapping) || (rebindPendingID !== null && rebindPendingID !== mapping.id)" @click="rebind(mapping)">{{ t('relayPlanning.rebind') }}</el-button><el-button :data-testid="`manage-accounts-${mapping.id}`" size="small" :disabled="accountPanelBlocked || mappingLocked(mapping)" @click="manageAccounts(mapping)">{{ t('relayPlanning.manageAccounts') }}</el-button></div>
          </article>
        </div>
        <el-table v-else-if="!treeMode && mappings.length" data-testid="mapping-table-layout" :data="paginatedMappings" stripe>
          <el-table-column prop="department_name" :label="t('relayPlanning.department')" min-width="150" />
          <el-table-column prop="platform" :label="t('relayPlanning.platform')" width="110" />
          <el-table-column :label="t('relayPlanning.templateGroup')" min-width="160"><template #default="scope">{{ scope.row.template_group_name || '-' }} (#{{ scope.row.template_group_id }})</template></el-table-column>
          <el-table-column :label="t('relayPlanning.migrationSource')" min-width="160"><template #default="scope">{{ scope.row.source_group_name }} (#{{ scope.row.source_group_id }})</template></el-table-column>
          <el-table-column :label="t('relayPlanning.managedGroups')" min-width="180"><template #default="scope">{{ scope.row.group_ids.join(', ') }}</template></el-table-column>
          <el-table-column :label="t('relayPlanning.status')" min-width="210"><template #default="scope"><span class="flex flex-wrap gap-1"><el-tag :type="scope.row.alignment === 'drifted' ? 'danger' : scope.row.alignment === 'operating' ? 'warning' : 'success'">{{ alignmentText(scope.row as RelayPlanningMapping) }}</el-tag><el-tag v-if="scope.row.active_operation" type="info">{{ operationLifecycleText(scope.row as RelayPlanningMapping) }}</el-tag><el-tag v-if="scope.row.status === 'needs_retry'" type="warning">{{ t('relayPlanning.needsRetry') }}</el-tag></span><div v-if="containmentMode(scope.row as RelayPlanningMapping) !== 'none'" :data-testid="`mapping-containment-${scope.row.id}`" class="mt-1 break-words text-xs font-medium text-amber-700">{{ containmentTitle(scope.row as RelayPlanningMapping) }}</div><div v-else-if="scope.row.alignment === 'drifted'" :data-testid="`mapping-drift-${scope.row.id}`" class="mt-1 break-words text-xs font-medium text-red-700">{{ scope.row.alignment_differences?.map(translateWarning).join('; ') }}</div><div v-if="scope.row.warnings?.length" class="mt-1 break-words text-xs text-amber-700">{{ scope.row.warnings.map(translateWarning).join('; ') }}</div><div v-if="scope.row.department_suggestions?.length" class="mt-1 break-words text-xs text-slate-500">{{ t('relayPlanning.departmentSuggestions') }}: {{ scope.row.department_suggestions.map(departmentSuggestionLabel).join(', ') }}</div></template></el-table-column>
          <el-table-column :label="t('relayPlanning.actions')" min-width="440"><template #default="scope"><el-button v-if="scope.row.active_operation?.pool_receipt_recovery" link type="primary" :loading="poolReceiptBusy === scope.row.active_operation.id" :disabled="poolReceiptBusy !== null" @click="recoverPoolReceipt(scope.row as RelayPlanningMapping)">{{ t('relayPlanning.checkPoolReceipt') }}</el-button><el-button v-if="recoveryAvailable(scope.row as RelayPlanningMapping, 'resume')" :data-testid="`resume-operation-${scope.row.id}`" link type="primary" @click="reviewRecovery(scope.row as RelayPlanningMapping, 'resume')">{{ t('relayPlanning.continueToTarget') }}</el-button><el-button v-if="recoveryAvailable(scope.row as RelayPlanningMapping, 'restore')" :data-testid="`restore-operation-${scope.row.id}`" link type="warning" @click="reviewRecovery(scope.row as RelayPlanningMapping, 'restore')">{{ t('relayPlanning.restoreBaseline') }}</el-button><el-button :data-testid="`replan-mapping-${scope.row.id}`" link type="primary" :disabled="replanLocked(scope.row as RelayPlanningMapping)" @click="replan(scope.row as RelayPlanningMapping)">{{ t(containmentMode(scope.row as RelayPlanningMapping) === 'resume_exact' ? 'relayPlanning.continueExactOperation' : 'relayPlanning.replan') }}</el-button><el-button :data-testid="`renew-mapping-${scope.row.id}`" link type="primary" :icon="Calendar" :loading="renewalLoadingID === scope.row.id" :disabled="renewalLocked(scope.row as RelayPlanningMapping) || (renewalLoadingID !== null && renewalLoadingID !== scope.row.id)" @click="renewMapping(scope.row as RelayPlanningMapping)">{{ t('relayPlanning.renewSubscriptions') }}</el-button><el-button :data-testid="`rebind-mapping-${scope.row.id}`" link type="primary" :loading="rebindPendingID === scope.row.id" :disabled="mappingLocked(scope.row as RelayPlanningMapping) || (rebindPendingID !== null && rebindPendingID !== scope.row.id)" @click="rebind(scope.row as RelayPlanningMapping)">{{ t('relayPlanning.rebind') }}</el-button><el-button :data-testid="`manage-accounts-${scope.row.id}`" link type="primary" :disabled="accountPanelBlocked || mappingLocked(scope.row as RelayPlanningMapping)" @click="manageAccounts(scope.row as RelayPlanningMapping)">{{ t('relayPlanning.manageAccounts') }}</el-button></template></el-table-column>
        </el-table>
        <el-pagination v-if="!treeMode && mappings.length > mappingPageSize" data-testid="mapping-pagination" class="mt-4 justify-end" size="small" background :layout="desktopPagination ? 'prev, pager, next' : 'prev, slot, next'" :pager-count="5" :current-page="mappingPage" :page-size="mappingPageSize" :total="mappings.length" @current-change="mappingPage = $event">
          <span v-if="!desktopPagination" class="px-1 text-xs text-slate-500">{{ baseT('pagination.pageOf', { page: mappingPage, pages: Math.ceil(mappings.length / mappingPageSize) }) }}</span>
        </el-pagination>

      </section>

		<el-drawer
			v-model="accountDrawerOpen"
			direction="rtl"
			size="min(100%, 56rem)"
			:title="treeMode && accountMapping ? (accountMapping.account_management_initialized ? '查看账号绑定' : '接管当前账号') : t('relayPlanning.manageAccounts')"
			:show-close="!accountSaving"
			:close-on-click-modal="!accountSaving"
			:close-on-press-escape="!accountSaving"
			append-to-body
		>
<div v-if="accountMapping" id="relay-account-panel" class="mt-4 border-t border-slate-200 pt-4">
          <div class="flex flex-wrap items-center justify-between gap-3">
            <div><div class="text-sm font-semibold text-slate-900">{{ t('relayPlanning.accountRelationships') }}</div><div class="text-xs text-slate-500">{{ accountMapping.department_name }} · {{ accountMapping.platform }}</div></div>
			<div class="flex gap-2">
				<el-button v-if="!accountMapping.account_management_initialized" :data-testid="`adopt-current-accounts-${accountMapping.id}`" type="primary" :loading="accountSaving" :disabled="!accountDraftEditable" @click="$event.detail < 2 && adoptCurrentAccounts(accountMapping)">
					<span aria-live="polite">{{ t(accountSaving ? 'relayPlanning.accountAdopting' : 'relayPlanning.adoptCurrent') }}</span>
				</el-button>
			</div>
          </div>
          <el-alert v-if="accountMapping === accountAdoptionUnconfirmed" data-testid="account-adoption-unconfirmed" class="mt-3" type="warning" :closable="false" :title="t('relayPlanning.accountUnconfirmed')" />
          <el-alert v-else-if="!accountMapping.account_management_initialized" class="mt-3" type="info" :closable="false" :title="t('relayPlanning.accountsUninitialized')" />
          <el-alert v-else data-testid="relay-accounts-read-only" class="mt-3" type="info" :closable="false" :title="t('relayPlanning.accountsFollowRelay')" />
          <el-alert v-if="accountSavedDesiredIgnored" data-testid="relay-saved-desired-ignored" class="mt-3" type="warning" :closable="false" :title="t('relayPlanning.savedDesiredIgnored')" />
          <div class="mt-3 grid gap-3 md:grid-cols-2">
            <div v-for="pool in accountMapping.account_pools" :key="pool.target_group_id" class="rounded-md border border-slate-200 p-3">
              <div class="flex items-center justify-between gap-2"><span class="text-sm font-medium text-slate-900">{{ t('relayPlanning.targetGroupNumber', { id: pool.target_group_id }) }}</span></div>
              <div v-if="pool.current.length" class="mt-2 space-y-2">
                <div v-for="account in pool.current" :key="account.id" class="flex items-start justify-between gap-3 border-t border-slate-100 pt-2 text-sm first:border-0 first:pt-0">
                  <span class="min-w-0"><span class="block break-words font-medium">{{ account.name }} (#{{ account.id }})</span><span class="block text-xs text-slate-500">{{ account.type }} · {{ account.status }} · {{ account.schedulable ? t('relayPlanning.schedulable') : t('relayPlanning.notSchedulable') }}</span></span>
                  <span class="shrink-0 text-xs text-slate-500">{{ t('relayPlanning.priorityNumber', { priority: account.priority ?? '-' }) }}</span>
                </div>
              </div>
              <el-empty v-else :description="t('relayPlanning.noCurrentAccounts')" :image-size="48" />
            </div>
          </div>
        </div>
		</el-drawer>

		<el-drawer
			:model-value="renewalDialogOpen"
			direction="rtl"
			size="min(100%, 56rem)"
			data-testid="renewal-preview-dialog"
			:title="[t('relayPlanning.renewalPreviewTitle'), renewalDepartment, platformLabel(renewalMapping?.platform)].filter(Boolean).join(' · ')"
			append-to-body
			:show-close="!renewalExecuting"
			:close-on-click-modal="!renewalExecuting"
			:close-on-press-escape="!renewalExecuting"
			@close="closeRenewalOperation"
		>
			<div class="flex flex-wrap items-end justify-between gap-4">
				<el-form-item :label="t('relayPlanning.renewalTermDays')" class="!mb-0">
					<el-input-number v-model="renewalDays" data-testid="renewal-days-input" :min="1" :max="36500" :precision="0" :disabled="renewalExecuting || renewalUnconfirmed || renewalExecution !== null" controls-position="right" @change="refreshRenewalPreview" />
				</el-form-item>
				<div v-if="renewalPreviewLoading" data-testid="renewal-loading" role="status" class="flex items-center gap-2 text-sm text-slate-600">
					<el-icon class="animate-spin"><Refresh /></el-icon>
					{{ t('relayPlanning.renewalLoading', { name: renewalDepartment }) }}
				</div>
				<div v-else-if="renewalExecution" data-testid="renewal-summary" role="status" class="text-sm font-medium text-slate-800">{{ renewalSummary }}</div>
				<div v-else-if="renewalPreview && !renewalUnconfirmed" class="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm font-medium text-slate-700">
					<span data-testid="renewal-selected-count">{{ t('relayPlanning.renewalSelectedCount', { count: selectedRenewalUserIDs.size }) }}</span>
					<button v-if="blockedRenewalCount" type="button" data-testid="renewal-blocked-count" class="text-amber-800 underline-offset-4 hover:underline" @click="showBlockedRenewal">
						{{ t('relayPlanning.renewalBlockedCount', { count: blockedRenewalCount }) }}
					</button>
				</div>
			</div>
			<div v-if="renewalPreview?.observed_at" data-testid="renewal-observed" class="mt-2 text-xs text-slate-500">
				{{ t('relayPlanning.renewalObserved', { time: formatRenewalDate(renewalPreview.observed_at, renewalObservationFormat) }) }}
			</div>
			<el-alert v-if="renewalPreviewError" data-testid="renewal-preview-error" class="mt-3" type="error" :closable="false" show-icon :title="renewalPreviewError">
				<el-button data-testid="retry-renewal-preview" text type="primary" @click="refreshRenewalPreview">{{ t('relayPlanning.retry') }}</el-button>
			</el-alert>
			<el-alert v-if="renewalSelectionBlocked" type="warning" :closable="false" :title="t('relayPlanning.reviewUnavailable')" />
			<el-alert v-if="renewalReviewNotice" data-testid="renewal-review-alert" class="mt-3" type="warning" :closable="false" show-icon :title="renewalReviewNotice" />
			<el-alert v-if="renewalRetryNotice" data-testid="renewal-retry-blocked" class="mt-3" type="warning" :closable="false" show-icon :title="renewalRetryNotice" />
			<el-empty v-if="renewalPreview && !renewalPreview.members.length" :description="t('relayPlanning.renewalEmpty')" :image-size="48" />
			<div v-else-if="renewalPreview" ref="renewalMemberList" class="mt-4 max-h-[65vh] divide-y divide-slate-200 overflow-y-auto border-y border-slate-200">
				<div v-for="member in renewalPreview.members" :key="member.user_id" :data-testid="`renewal-member-${member.user_id}`" :data-renewal-blocked="!canRenewMember(member) || undefined" tabindex="-1" class="flex items-start gap-3 py-4 first:pt-3 last:pb-3 focus:bg-amber-50 focus:outline-none">
					<el-checkbox v-if="!renewalUnconfirmed && !renewalExecution" :aria-label="member.username || member.email || t('relayPlanning.userNumber', { id: member.user_id })" :model-value="selectedRenewalUserIDs.has(member.user_id)" :disabled="renewalExecuting || !canRenewMember(member)" class="mt-0.5" @change="(checked) => toggleRenewalMember(member.user_id, checked === true)" />
					<span class="min-w-0 flex-1">
						<span class="flex flex-wrap items-start justify-between gap-2">
							<span class="min-w-0"><span class="block break-words text-sm font-semibold text-slate-900">{{ member.username || member.email || t('relayPlanning.userNumber', { id: member.user_id }) }}</span><span v-if="member.username" class="block break-all text-xs text-slate-500">{{ member.email }}</span></span>
							<span class="flex shrink-0 flex-wrap gap-2"><el-tag :type="renewalStatusTag(member.status)" size="small">{{ renewalStatusText(member.status) }}</el-tag><el-tag v-if="!renewalUnconfirmed && !renewalExecution" type="info" size="small">{{ renewalActionText(member.planned_action) }}</el-tag></span>
						</span>
						<span class="mt-3 grid gap-3 text-sm sm:grid-cols-3">
							<span class="min-w-0"><span class="block text-xs text-slate-500">{{ t('relayPlanning.expectedTargetGroup') }}</span><span class="block break-words text-slate-800">{{ member.expected_target_group_name || t('relayPlanning.groupNumber', { id: member.expected_target_group_id }) }} (#{{ member.expected_target_group_id }})</span></span>
							<span class="min-w-0"><span class="block text-xs text-slate-500">{{ t('relayPlanning.currentExpiry') }}</span><span :data-testid="`renewal-current-expiry-${member.user_id}`" class="block break-words text-slate-800">{{ formatRenewalDate(member.current_expiry) }}</span></span>
							<span v-if="canRenewMember(member) && !renewalUnconfirmed && (!renewalExecution || failedRenewalMembers.some(item => item.user_id === member.user_id))" class="min-w-0"><span class="block text-xs text-slate-500">{{ t('relayPlanning.resultingExpiry') }}</span><span :data-testid="`renewal-resulting-expiry-${member.user_id}`" class="block break-words text-slate-800">{{ formatRenewalDate(member.resulting_expiry) }}</span></span>
						</span>
						<span v-if="member.blocked_reason" class="mt-2 block text-sm font-medium text-amber-800">{{ member.blocked_reason }}</span>
						<span v-if="member.drift?.length" class="mt-2 block text-xs text-slate-500"><span class="font-semibold">{{ t('relayPlanning.otherSubscriptions') }}:</span> {{ member.drift.map((item) => `${item.group_name || t('relayPlanning.groupNumber', { id: item.group_id })} (#${item.group_id}) · ${item.status}`).join('; ') }}</span>
					</span>
				</div>
			</div>
			<div v-if="renewalExecution" class="mt-4 border-t border-slate-200 pt-3">
				<div class="text-sm font-semibold text-slate-900">{{ t('relayPlanning.renewalResults') }}</div>
				<div class="mt-2 divide-y divide-slate-100">
					<div v-for="member in renewalExecution.members" :key="member.user_id" :data-testid="`renewal-result-${member.user_id}`" class="flex flex-wrap items-start justify-between gap-3 py-2 text-sm">
						<span class="min-w-0"><span class="block font-medium text-slate-800">{{ t('relayPlanning.userNumber', { id: member.user_id }) }} · {{ renewalActionText(member.action) }}</span><span v-if="member.error" class="block break-words text-xs text-red-600">{{ member.error }}</span></span>
						<el-tag :type="renewalResultTag(member.status)" size="small">{{ renewalResultText(member.status) }}</el-tag>
					</div>
				</div>
				<el-alert v-if="renewalExecution.preview_error" class="mt-2" type="warning" :closable="false" show-icon :title="renewalExecution.preview_error" />
			</div>
			<template #footer>
				<el-button data-testid="close-renewal" :disabled="renewalExecuting" @click="closeRenewalOperation">{{ t('relayPlanning.close') }}</el-button>
				<el-button v-if="renewalUnconfirmed" :loading="renewalPreviewLoading" :disabled="!!renewalPreviewError" @click="refreshRenewalPreview">{{ t('relayPlanning.renewalCheck') }}</el-button>
				<el-button v-else-if="!renewalExecution" data-testid="confirm-renewal" type="primary" :loading="renewalExecuting" :disabled="!canConfirmRenewal" @click="$event.detail < 2 && confirmMappingRenewal()">
					<span aria-live="polite">{{ t(renewalExecuting ? 'relayPlanning.renewalSubmitting' : 'relayPlanning.confirmRenewal') }}</span>
				</el-button>
				<el-button v-else-if="failedRenewalMembers.length" data-testid="retry-renewal-failures" type="primary" :loading="renewalExecuting || renewalPreviewLoading" :disabled="!!renewalPreviewError" @click="$event.detail < 2 && retryMappingRenewalFailures()">
					<span aria-live="polite">{{ t(renewalExecuting ? 'relayPlanning.renewalSubmitting' : renewalExecution.preview ? 'relayPlanning.retryFailedRenewals' : 'relayPlanning.renewalCheck') }}</span>
				</el-button>
			</template>
		</el-drawer>

      <el-dialog
        v-if="!treeMode"
        :model-value="confirmDialogOpen"
        :title="t('relayPlanning.confirmPlan')"
        append-to-body
        align-center
        width="min(100%, 32rem)"
        :close-on-click-modal="!executing"
        :close-on-press-escape="!executing"
        @update:model-value="(value) => { if (!value) closeConfirmation() }"
      >
		<el-alert v-if="executionUnavailable" type="warning" :closable="false" :title="t('relayPlanning.reviewUnavailable')" />
		<el-alert v-else-if="blockedPoolMessage" type="error" :closable="false" :title="blockedPoolMessage" />
		<el-alert v-else type="warning" :closable="false" show-icon :title="t(activeMappingID ? 'relayPlanning.executeReviewedWarning' : 'relayPlanning.executeWarning')" />
        <p v-if="departmentReview" data-testid="confirm-department-change" class="mt-3 max-h-52 overflow-y-auto whitespace-pre-line break-words text-sm">{{ departmentReview }}</p>
        <dl v-if="plan" class="mt-4 grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
          <dt class="text-slate-500">{{ t('relayPlanning.templateGroup') }}</dt><dd class="min-w-0 break-words font-medium text-slate-900">{{ plan.template_group_name }} (#{{ plan.template_group_id }})</dd>
          <dt class="text-slate-500">{{ t('relayPlanning.migrationSource') }}</dt><dd class="min-w-0 break-words font-medium text-slate-900">{{ plan.source_group_name }} (#{{ plan.source_group_id }})</dd>
          <dt class="text-slate-500">{{ t(plan.department_change?.destination_id ? 'relayPlanning.sourceMappingMembers' : 'relayPlanning.members') }}</dt><dd class="font-medium text-slate-900">{{ selectedUserIDs.size }}</dd>
			<dt v-if="removedUserIDs.size" class="text-slate-500">{{ t('relayPlanning.removals') }}</dt><dd v-if="removedUserIDs.size" class="font-medium text-slate-900">{{ removedUserIDs.size }}</dd>
          <dt class="text-slate-500">{{ t(plan.department_change?.destination_id ? 'relayPlanning.sourceMappingGroups' : 'relayPlanning.targetGroups') }}</dt>
          <dd class="max-h-48 space-y-1 overflow-y-auto font-medium text-slate-900">
				<div v-for="assignment in plan.assignments" :key="assignment.index" class="break-words">{{ assignment.target_group_name || `Group ${assignment.index + 1}` }} ({{ t('relayPlanning.memberCount', { count: assignment.user_ids?.length ?? 0 }) }})</div>
			  </dd>
			</dl>
			<div v-if="plan?.target_summaries?.length" class="mt-5 max-h-72 divide-y divide-slate-200 overflow-y-auto border-y border-slate-200">
				<section v-for="summary in plan.target_summaries" :key="summary.index" class="py-3 first:pt-0 last:pb-0">
					<h4 class="text-sm font-semibold text-slate-900">{{ summary.target_group_name || t('relayPlanning.groupNumber', { id: summary.target_group_id ?? summary.index + 1 }) }}</h4>
					<div v-if="summary.rename" class="mt-2"><div class="text-xs font-semibold text-slate-500">{{ t('relayPlanning.renameChanges') }}</div><div class="mt-1 break-words text-sm text-slate-700">{{ summary.rename.from_name }} -> {{ summary.rename.to_name }}</div></div>
					<div v-if="summary.accounts.length" class="mt-2">
						<div class="text-xs font-semibold text-slate-500">{{ t('relayPlanning.accountChanges') }}</div>
						<ul class="mt-1 space-y-1 text-sm text-slate-700"><li v-for="change in summary.accounts" :key="`${change.account_id}-${change.action}`">{{ accountChangeText(change) }}</li></ul>
					</div>
					<div v-if="summary.members.length" class="mt-2">
						<div class="text-xs font-semibold text-slate-500">{{ t('relayPlanning.memberChanges') }}</div>
						<ul class="mt-1 space-y-1 text-sm text-slate-700"><li v-for="change in summary.members" :key="`${change.user_id || change.relay_user_id}-${change.action}`">{{ memberChangeText(change, summary) }}</li></ul>
					</div>
					<div v-if="summary.subscriptions.length" class="mt-2">
						<div class="text-xs font-semibold text-slate-500">{{ t('relayPlanning.subscriptionChanges') }}</div>
						<ul class="mt-1 space-y-1 text-sm text-slate-700"><li v-for="change in summary.subscriptions" :key="`${change.relay_user_id}-${change.group_id}-${change.action}`">{{ subscriptionChangeText(change, summary) }}</li></ul>
					</div>
					<div v-if="summary.api_keys.length" class="mt-2">
						<div class="text-xs font-semibold text-slate-500">{{ t('relayPlanning.apiKeyChanges') }}</div>
						<ul class="mt-1 space-y-1 text-sm text-slate-700"><li v-for="change in summary.api_keys" :key="`${change.relay_user_id}-${change.from_group_id}-${change.to_group_id}`">{{ apiKeyChangeText(change, summary) }}</li></ul>
					</div>
				</section>
			</div>
			<div v-if="plan && !planCancelsOrMovesRelay" class="mt-3 text-xs text-slate-500" data-testid="confirm-no-relay-cancel">不取消订阅、不迁移 API Key</div>
			<template #footer>
	          <el-button :disabled="executing" @click="closeConfirmation">{{ t('relayPlanning.cancel') }}</el-button>
          <el-button data-testid="confirm-execution" type="danger" :disabled="executionUnavailable || !!blockedPoolMessage" :loading="executing" :aria-busy="executing" @click="executeConfirmed()">{{ executing ? '正在应用，等待结果…' : t(activeMappingID ? 'relayPlanning.applyReviewedChanges' : 'relayPlanning.createAndMigrate') }}</el-button>
			</template>
		</el-dialog>

		<el-drawer
			v-model="recoveryDialogOpen"
			direction="rtl"
			size="min(100%, 38rem)"
			data-testid="recovery-dialog"
			:title="t(recoveryDirection === 'resume' ? 'relayPlanning.continueToTarget' : 'relayPlanning.restoreBaseline')"
			append-to-body
			:show-close="!recoveryConfirming"
			:close-on-click-modal="!recoveryConfirming"
			:close-on-press-escape="!recoveryConfirming"
		>
			<div v-loading="recoveryLoading" class="min-h-24">
				<el-alert v-if="recoveryError" data-testid="recovery-error" type="error" :closable="false" show-icon :title="recoveryError" />
				<template v-if="recoveryPreview">
					<el-alert v-if="recoveryUnavailable" type="warning" :closable="false" :title="t('relayPlanning.reviewUnavailable')" />
					<el-alert v-if="recoveryPreview.resume_only" class="mb-3" type="warning" :closable="false" show-icon :title="t('relayPlanning.resumeOnly')" />
					<el-alert v-if="recoveryPreview.external_blocker?.resource_type === 'repair'" data-testid="recovery-external-blocker" class="mb-3" type="error" :closable="false" show-icon :title="repairBlockerMessage" />
					<el-alert v-else-if="recoveryPreview.external_blocker" data-testid="recovery-external-blocker" class="mb-3" type="error" :closable="false" show-icon :title="t('relayPlanning.externalBlocker')" :description="t('relayPlanning.externalBlockerDetail', { type: recoveryPreview.external_blocker.resource_type, id: recoveryPreview.external_blocker.resource_id })" />
					<dl class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-2 text-sm">
						<dt class="text-slate-500">{{ t('relayPlanning.operation') }}</dt><dd class="break-all font-medium text-slate-900">#{{ recoveryPreview.operation.id }}</dd>
						<dt class="text-slate-500">{{ t('relayPlanning.direction') }}</dt><dd class="font-medium text-slate-900">{{ t(recoveryPreview.direction === 'resume' ? 'relayPlanning.continueToTarget' : 'relayPlanning.restoreBaseline') }}</dd>
						<dt class="text-slate-500">{{ t('relayPlanning.affectedMappings') }}</dt><dd class="break-all font-medium text-slate-900">{{ recoveryPreview.operation.affected_mapping_ids.join(', ') }}</dd>
					</dl>
					<template v-if="recoveryPreview.repair_items?.length">
						<p class="my-3 text-sm">以下是此前确认的修复清单。再次确认后只继续未完成的操作。</p>
						<p v-if="repairRecoveryBlocked" class="mb-2 text-sm text-amber-800">请先应用或撤销草稿。</p>
						<RelayMappingRepairItems :items="recoveryPreview.repair_items" :validity-days="recoveryPreview.repair_validity_days" />
					</template>
					<div v-else class="mt-4 max-h-64 divide-y divide-slate-200 overflow-y-auto border-y border-slate-200">
						<div v-for="step in recoveryPreview.operation.steps" :key="step.id" class="flex flex-wrap items-start justify-between gap-3 py-3 text-sm">
							<span class="min-w-0"><span class="block break-all font-medium text-slate-900">{{ step.step_key }}</span><span class="block break-words text-xs text-slate-500">{{ step.relationship_type }} · {{ step.action }}</span></span>
							<el-tag size="small" :type="step.lifecycle === 'blocked_external' || step.lifecycle === 'failed' ? 'danger' : step.lifecycle === 'readback_verified' ? 'success' : 'info'">{{ step.lifecycle }}</el-tag>
						</div>
					</div>
				</template>
			</div>
			<template #footer>
				<div class="flex flex-wrap justify-end gap-2">
					<el-button :disabled="recoveryConfirming" @click="recoveryDialogOpen = false">{{ t('relayPlanning.cancel') }}</el-button>
					<el-button data-testid="confirm-recovery" :type="recoveryDirection === 'restore' ? 'warning' : 'primary'" :loading="recoveryConfirming" :disabled="!recoveryPreview || recoveryUnavailable || repairRecoveryBlocked || Boolean(recoveryPreview.external_blocker)" @click="confirmRecovery">{{ t('relayPlanning.confirmRecovery') }}</el-button>
				</div>
			</template>
		</el-drawer>

		<el-drawer
			v-model="rebindDialogOpen"
			direction="rtl"
			size="min(100%, 34rem)"
			data-testid="rebind-dialog"
			:title="t('relayPlanning.confirmRebind')"
			append-to-body
			:show-close="rebindPendingID === null"
			:close-on-click-modal="rebindPendingID === null"
			:close-on-press-escape="rebindPendingID === null"
		>
			<el-alert v-if="rebindUnavailable" data-testid="rebind-unavailable" type="warning" :closable="false" show-icon :title="t('relayPlanning.reviewUnavailable')" />
			<el-alert v-else type="warning" :closable="false" show-icon :title="t('relayPlanning.confirmRebindMessage')" />
			<div class="mt-5 grid gap-4">
				<el-form-item :label="t('relayPlanning.department')" class="!mb-0 min-w-0">
					<AdminDepartmentPicker
						v-model="rebindForm.department_id"
						data-testid="rebind-department-select"
						class="w-full"
						:allow-all="false"
						:placeholder="t('relayPlanning.selectDepartment')"
					/>
				</el-form-item>
				<el-form-item :label="t('relayPlanning.templateGroup')" class="!mb-0">
					<el-select v-model="rebindForm.template_group_id" data-testid="rebind-template-select" class="w-full" filterable :placeholder="t('relayPlanning.selectTemplateGroup')">
						<el-option v-for="item in rebindGroups" :key="item.group_id" :label="`${item.group_name} (#${item.group_id})`" :value="Number(item.group_id)" />
					</el-select>
				</el-form-item>
				<el-form-item :label="t('relayPlanning.migrationSource')" class="!mb-0">
					<el-select v-model="rebindForm.source_group_id" data-testid="rebind-source-select" class="w-full" filterable :placeholder="t('relayPlanning.selectMigrationSource')">
						<el-option v-for="item in rebindGroups" :key="item.group_id" :label="`${item.group_name} (#${item.group_id})`" :value="Number(item.group_id)" />
					</el-select>
				</el-form-item>
				<el-form-item :label="t('relayPlanning.managedGroups')" class="!mb-0">
					<el-select v-model="rebindForm.group_ids" data-testid="rebind-targets-select" class="w-full" multiple filterable :placeholder="t('relayPlanning.managedGroups')">
						<el-option v-for="item in rebindGroups" :key="item.group_id" :label="`${item.group_name} (#${item.group_id})`" :value="Number(item.group_id)" />
					</el-select>
				</el-form-item>
			</div>
			<template #footer>
				<el-button :disabled="rebindPendingID !== null" @click="rebindDialogOpen = false">{{ t('relayPlanning.cancel') }}</el-button>
				<el-button data-testid="confirm-rebind" type="primary" :disabled="rebindUnavailable" :loading="rebindPendingID !== null" @click="submitRebind">{{ t('relayPlanning.confirm') }}</el-button>
			</template>
		</el-drawer>
      <RelayCopyMemberDialog
        v-if="treeMode"
        v-model="copyDialogOpen"
        :mappings="mappings"
        :providers="providers"
        :source-mapping="copySourceMapping"
        :user-i-d="copyUserID"
        :user-name="copyUserName"
        :initial-target-mapping-id="copyInitialMappingID"
        :initial-target-group-id="copyInitialGroupID"
        @confirm="confirmTreeCopy"
        @cancel="copyDialogOpen = false"
      />
      <RelayMappingRepairDialog
        v-if="treeIssueMapping"
        :mapping="treeIssueMapping"
        :group="treeIssueGroup"
        :draft-pending="repairDraftPending"
        :unavailable="repairUnavailable"
        :advisories="repairAdvisories"
        @close="treeIssueMapping = null"
        @finish="finishTreeRepair"
      />

      <el-dialog
        v-if="treeMode"
        v-model="createPlanOpen"
        data-testid="create-plan-dialog"
        append-to-body
        align-center
        width="min(96vw, 1080px)"
      >
        <template #header>
          <div class="flex flex-wrap items-center gap-3">
            <div>
              <div class="text-base font-semibold text-slate-900">新建方案</div>
              <div class="mt-0.5 text-[11px] text-slate-500">三步：范围与来源 → 分配成员 → 对比确认。只有最后一步才写 Relay。</div>
            </div>
            <div class="ml-auto flex items-center gap-1 text-[11px]">
              <span class="rounded-full px-2 py-0.5" :class="createStep === 1 ? 'bg-blue-600 text-white' : 'bg-slate-100 text-slate-500'">1 范围与来源</span>
              <span class="text-slate-300">›</span>
              <span class="rounded-full px-2 py-0.5" :class="createStep === 2 ? 'bg-blue-600 text-white' : 'bg-slate-100 text-slate-500'">2 分配成员</span>
              <span class="text-slate-300">›</span>
              <span class="rounded-full px-2 py-0.5" :class="createStep === 3 ? 'bg-blue-600 text-white' : 'bg-slate-100 text-slate-500'">3 对比确认</span>
            </div>
          </div>
        </template>

        <div class="grid gap-4 lg:grid-cols-[320px_minmax(0,1fr)]">
          <section class="rounded-lg border border-slate-200 bg-white p-4">
            <div class="text-sm font-semibold text-slate-900">范围与来源</div>
            <div class="mt-1 text-[11px] text-slate-500">先确定给哪个部门建、人从哪里来。</div>
            <div class="mt-4 space-y-3">
              <div class="block">
                <span class="text-[11px] font-medium text-slate-600">服务入口</span>
                <el-select v-model="form.provider_id" data-testid="wizard-provider-select" class="mt-1 w-full" :placeholder="t('relayPlanning.selectProvider')" @change="handleProviderChange">
                  <el-option v-for="item in providers" :key="item.id" :label="item.display_name || item.name" :value="item.id" />
                </el-select>
              </div>
              <div class="block">
                <span class="text-[11px] font-medium text-slate-600">部门</span>
                <AdminDepartmentPicker
                  v-model="form.department_id"
                  data-testid="wizard-department-select"
                  class="mt-1 w-full"
                  :allow-all="false"
                  :placeholder="t('relayPlanning.selectDepartment')"
                  @change="handleDepartmentChange"
                />
              </div>
              <div class="block">
                <span class="text-[11px] font-medium text-slate-600">平台</span>
                <div v-if="wizardPlatforms.length <= 1" class="mt-1 rounded border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-700" data-testid="wizard-platform-static">{{ wizardPlatforms[0] === 'openai' ? 'OpenAI' : (wizardPlatforms[0] || 'OpenAI') }}</div>
                <el-select v-else v-model="form.platform" data-testid="wizard-platform-select" class="mt-1 w-full" :placeholder="t('relayPlanning.selectPlatform')" @change="handleWizardPlatformChange">
                  <el-option v-for="item in wizardPlatforms" :key="item" :label="item === 'openai' ? 'OpenAI' : item" :value="item" />
                </el-select>
              </div>
              <div>
                <span class="text-[11px] font-medium text-slate-600">这些人从哪来？</span>
                <div class="mt-1 space-y-2">
                  <button type="button" data-testid="wizard-source-department" class="w-full rounded-md border px-3 py-2 text-left" :class="wizardSourceMode === 'department' ? 'border-blue-300 bg-blue-50/60' : 'border-slate-200 bg-white hover:bg-slate-50'" @click="chooseWizardSource('department')">
                    <div class="flex items-center gap-2 text-xs font-medium text-slate-800"><span class="h-2 w-2 rounded-full" :class="wizardSourceMode === 'department' ? 'bg-blue-600' : 'bg-slate-300'"></span>部门现有成员</div>
                    <div class="mt-1 pl-4 text-[10px] leading-4 text-slate-500">只给选中的成员新增订阅，不改动他们已有的分组。</div>
                  </button>
                  <button type="button" data-testid="wizard-source-migration" class="w-full rounded-md border px-3 py-2 text-left" :class="wizardSourceMode === 'migration' ? 'border-blue-300 bg-blue-50/60' : 'border-slate-200 bg-white hover:bg-slate-50'" @click="chooseWizardSource('migration')">
                    <div class="flex items-center gap-2 text-xs font-medium text-slate-800"><span class="h-2 w-2 rounded-full" :class="wizardSourceMode === 'migration' ? 'bg-blue-600' : 'bg-slate-300'"></span>从旧分组迁移</div>
                    <div class="mt-1 pl-4 text-[10px] leading-4 text-slate-500">从旧分组迁入，会移除旧分组的订阅，并把 Key 迁到新分组。</div>
                  </button>
                  <el-select v-if="wizardSourceMode === 'migration'" :model-value="form.source_group_id || undefined" data-testid="wizard-source-group-select" class="w-full" filterable placeholder="请选择迁移来源分组" @change="value => { form.source_group_id = Number(value); resetPlan() }">
                    <el-option v-for="item in groups" :key="item.group_id" :label="`${item.group_name} (#${item.group_id})`" :value="Number(item.group_id)" />
                  </el-select>
                </div>
              </div>
              <div class="block">
                <span class="text-[11px] font-medium text-slate-600">配置模板</span>
                <el-select v-model="form.template_group_id" data-testid="wizard-template-group-select" class="mt-1 w-full" filterable :placeholder="t('relayPlanning.selectTemplateGroup')" @change="resetPlan">
                  <el-option v-for="item in groups" :key="item.group_id" :label="`${item.group_name} (#${item.group_id})`" :value="Number(item.group_id)" />
                </el-select>
                <span class="mt-1 block text-[10px] leading-4 text-slate-400">新分组复制这个分组的账号配置；模板不是人员来源。</span>
              </div>
            </div>
          </section>

          <section class="rounded-lg border border-slate-200 bg-white p-4">
            <div class="flex flex-wrap items-start gap-2">
              <div>
                <div class="text-sm font-semibold text-slate-900">分配成员</div>
                <div class="mt-1 text-[11px] text-slate-500">系统按费用均衡给出初版，再去树里拖拽微调。</div>
              </div>
              <div class="ml-auto flex items-center gap-2">
                <span class="text-[10px] text-slate-500">每组预算</span>
                <el-input-number v-model="form.weekly_cost_target" data-testid="wizard-cost-target-input" size="small" :min="0" :precision="2" controls-position="right" class="!w-[110px]" @change="resetPlan" />
              </div>
            </div>

            <div v-if="wizardSummary && plan" class="mt-4 space-y-2">
              <div class="rounded-md bg-slate-50 px-3 py-2 text-[11px] text-slate-600">
                <b class="text-slate-900">{{ wizardSummary.groups }} 个分组</b> · {{ wizardSummary.members }} 人 · {{ wizardSummary.accounts }} 个账号 · 合计 ${{ wizardSummary.totalCost.toFixed(2) }}
                <div class="mt-1 text-[10px] text-slate-400">名称按“部门 + 序号”自动生成，进入树里可以逐个重命名。</div>
              </div>
              <div class="max-h-[44vh] space-y-2 overflow-y-auto pr-1">
                <div v-for="assignment in plan.assignments" :key="assignment.index" class="rounded-md border border-slate-200 p-2.5" data-testid="wizard-group-card">
                  <div class="flex items-center gap-2">
                    <span class="flex h-5 w-5 items-center justify-center rounded bg-emerald-100 text-[9px] font-bold text-emerald-700">{{ String(assignment.index + 1).padStart(2, '0') }}</span>
                    <span class="min-w-0 truncate text-xs font-semibold text-slate-800">{{ assignment.target_group_name || `分组 ${assignment.index + 1}` }}</span>
                    <span class="ml-auto text-[10px] text-slate-500">{{ assignment.user_ids.length }} 人 · {{ assignment.accounts?.length ?? 0 }} 账号</span>
                  </div>
                  <div class="mt-2 flex flex-wrap gap-1">
                    <span v-for="userID in assignment.user_ids.slice(0, 8)" :key="userID" class="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-600">{{ candidateLabel(userID) }}</span>
                    <span v-if="assignment.user_ids.length > 8" class="rounded bg-slate-50 px-1.5 py-0.5 text-[10px] text-slate-400">+{{ assignment.user_ids.length - 8 }}</span>
                    <span v-if="!assignment.user_ids.length" class="text-[10px] text-slate-300">还没有成员</span>
                  </div>
                </div>
              </div>
            </div>
            <div v-else class="mt-4 flex h-56 items-center justify-center rounded-md border border-dashed border-slate-200 bg-slate-50/50 px-6 text-center text-xs leading-5 text-slate-400">
              先填写范围、来源和预算，点下方「生成分配」。生成后可以在这里看到每个组的人数，再进入树里拖拽微调。
            </div>
            <el-alert v-if="error" class="mt-3" type="error" :closable="false" :title="error" />
          </section>
        </div>

        <template #footer>
          <div class="flex flex-wrap items-center gap-2">
            <el-button @click="createPlanOpen = false">取消</el-button>
            <template v-if="!wizardSummary">
              <el-button data-testid="wizard-preview" type="primary" :disabled="wizardSourceRequired" :loading="loading" @click="previewFromForm">生成分配</el-button>
            </template>
            <template v-else>
              <el-button :loading="loading" :disabled="wizardSourceRequired" @click="previewFromForm">重新生成</el-button>
              <el-button data-testid="wizard-adjust-tree" @click="createPlanOpen = false">去树里调整</el-button>
              <el-button data-testid="wizard-confirm" type="primary" :disabled="wizardSourceRequired" :loading="confirming" @click="confirmWizard">下一步：对比确认</el-button>
            </template>
          </div>
        </template>
      </el-dialog>

      <RelayPlanDiffDialog
        v-if="treeMode && plan"
        v-model="treeConfirmOpen"
        :plan="plan"
        :mapping="activeMapping"
        :providers="providers"
        :mappings="mappings"
        :adopted-unmanaged-members="adoptedTreeUnmanagedMembers"
        :pending-transfers="pendingTransfers"
        :pending-account-transfers="pendingAccountTransfers"
        :details-loading="treeDetailsLoading"
        :details-error="treeDetailsError"
        :transfer-summaries="transferSummaries"
        :transfer-unavailable="transferReviewUnavailable"
        :busy-text="treeSubmissionText"
        @confirm="executeTreeConfirmation"
        @remove-pending-transfer="removePendingTransfer"
        @remove-pending-account-transfer="removePendingAccountTransfer"
        @set-member-source="handleTreeMemberSource"
        @cancel="treeConfirmOpen = false"
      />
	</div>
  </AppLayout>
</template>
