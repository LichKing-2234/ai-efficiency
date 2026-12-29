<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { captureSessionOwner } from '@/auth/browserSession'
import QuotaResetRequestList from '@/components/quota-reset/QuotaResetRequestList.vue'
import QuotaResetRequestAction from '@/components/quota-reset/QuotaResetRequestAction.vue'
import QuotaResetDecisionDialog from '@/components/quota-reset/QuotaResetDecisionDialog.vue'
import {
  adminApproveQuotaResetRequest,
  adminRejectQuotaResetRequest,
  adminRetryQuotaResetRequest,
  approveQuotaResetRequest,
  cancelQuotaResetRequest,
  listAdminQuotaResetRequests,
  listMyQuotaResetRequests,
  listQuotaResetApprovals,
  rejectQuotaResetRequest,
  retryQuotaResetRequest,
  type QuotaResetListParams,
} from '@/api/quotaReset'
import { useI18n } from '@/i18n'
import { useAuthStore } from '@/stores/auth'
import { useQuotaResetActions, type QueueMode } from '@/stores/quotaResetActions'
import { useWorkItemsStore } from '@/stores/workItems'
import type { QuotaResetRequestSummary, QuotaResetStatus } from '@/types'

const { t } = useI18n()
const auth = useAuthStore()
const workItems = useWorkItemsStore()
const route = useRoute()

const actions = useQuotaResetActions()
type QueueStatus = 'idle' | 'loading' | 'loaded' | 'error'
type FilterMode = 'all' | 'pending' | 'processed' | 'failed'
type QueueLoader = (params: QuotaResetListParams) => ReturnType<typeof listMyQuotaResetRequests>

interface QueueState {
  status: QueueStatus
  items: QuotaResetRequestSummary[]
  total: number
  error: string
  actionBusy: boolean
}

interface ActiveQueueRequest {
  generation: number
  promise: Promise<void>
}

function firstQueryValue(value: unknown) {
  return Array.isArray(value) ? value[0] : value
}

function initialQueue(): QueueMode {
  const value = firstQueryValue(route.query.queue)
  if (value === 'approvals' || value === 'mine') return value
  if (value === 'admin' && auth.isAdmin) return value
  return 'mine'
}

function initialRequestID() {
  const value = firstQueryValue(route.query.request_id)
  if (typeof value !== 'string' || !/^[1-9]\d*$/.test(value)) return null
  return Number(value)
}

function createQueueState(): QueueState {
  return {
    status: 'idle',
    items: [],
    total: 0,
    error: '',
    actionBusy: false,
  }
}

const activeQueue = ref<QueueMode>(initialQueue())
const activeFilter = ref<FilterMode>('all')
const selectedRequest = ref<QuotaResetRequestSummary | null>(null)
const decisionRequest = ref<QuotaResetRequestSummary | null>(null)
const decisionAction = ref<'approve' | 'reject'>('approve')
const decisionQueue = ref<QueueMode | null>(null)
const queues = reactive<Record<QueueMode, QueueState>>({
  mine: createQueueState(),
  approvals: createQueueState(),
  admin: createQueueState(),
})
const queueGenerations: Record<QueueMode, number> = { mine: 0, approvals: 0, admin: 0 }
const activeRequests: Partial<Record<QueueMode, ActiveQueueRequest>> = {}
const filters: FilterMode[] = ['all', 'pending', 'processed', 'failed']
const queuePageSize = 100
const identityVersion = ref(0)
const checkingProfile = ref(false)
let ownsSession = captureSessionOwner()
let disposed = false

const currentQueue = computed(() => queues[activeQueue.value])
const skipsRemainingSteps = computed(() =>
  auth.isAdmin && decisionAction.value === 'approve'
  && decisionRequest.value?.workflow_steps?.some(step => step.status === 'queued'),
)
const approvalTotal = computed(() => workItems.loading || workItems.error ? 0 : workItems.counts.quota_reset_approval_count)
const adminTotal = computed(() => workItems.loading || workItems.error || !auth.isAdmin ? 0 : workItems.counts.quota_reset_admin_count)
const visibleItems = computed(() => currentQueue.value.items.filter((item) => filterMatches(item.status, activeFilter.value)))

function queueLoader(mode: QueueMode): QueueLoader {
  if (mode === 'approvals') return listQuotaResetApprovals
  if (mode === 'admin') return listAdminQuotaResetRequests
  return listMyQuotaResetRequests
}

async function loadAllQueuePages(loader: QueueLoader, current: () => boolean) {
  const items: QuotaResetRequestSummary[] = []
  for (let page = 1; ; page += 1) {
    const response = await loader({ page, page_size: queuePageSize })
    if (!current()) return null
    const data = response.data.data
    const pageItems = data?.items ?? []
    items.push(...pageItems)
    const total = data?.total ?? items.length
    if (items.length >= total || pageItems.length < queuePageSize) return { items, total }
  }
}

function invalidateQueue(mode: QueueMode) {
  queueGenerations[mode] += 1
  delete activeRequests[mode]
  const state = queues[mode]
  state.status = 'idle'
  state.items = []
  state.total = 0
  state.error = ''
}

function syncSelectedRequest(mode: QueueMode, items: QuotaResetRequestSummary[]) {
  if (activeQueue.value !== mode) return

  const selectedID = selectedRequest.value?.id ?? initialRequestID()
  if (selectedID === null) return
  const request = items.find((item) => item.id === selectedID)
  selectedRequest.value = request?.workflow_steps?.length ? request : null
}

function loadQueue(mode: QueueMode, options: { force?: boolean } = {}): Promise<void> {
  if (disposed || !auth.user || !ownsSession() || (mode === 'admin' && !auth.isAdmin)) return Promise.resolve()

  const state = queues[mode]
  const activeRequest = activeRequests[mode]
  if (!options.force) {
    if (activeRequest) return activeRequest.promise
    if (state.status !== 'idle') return Promise.resolve()
  }

  const generation = ++queueGenerations[mode]
  const current = () => !disposed && queueGenerations[mode] === generation && ownsSession()
  state.status = 'loading'
  state.items = []
  state.total = 0
  state.error = ''

  const request: ActiveQueueRequest = {
    generation,
    promise: Promise.resolve(),
  }
  activeRequests[mode] = request
  request.promise = (async () => {
    try {
      const result = await loadAllQueuePages(queueLoader(mode), current)
      if (!result || !current()) return
      state.items = result.items
      state.total = result.total
      state.status = 'loaded'
      syncSelectedRequest(mode, result.items)
    } catch {
      if (!current()) return
      state.items = []
      state.total = 0
      state.error = t('quotaReset.loadFailed')
      state.status = 'error'
    } finally {
      if (activeRequests[mode] === request) delete activeRequests[mode]
    }
  })()
  return request.promise
}

let pendingSelection: { mode: QueueMode; current: () => boolean } | null = null

function selectQueue(mode: QueueMode) {
  if (mode === 'admin' && !auth.isAdmin) return
  if (!auth.user) pendingSelection = { mode, current: captureSessionOwner() }
  activeQueue.value = mode
  void loadQueue(mode)
}

function refreshActiveQueue() {
  if (!auth.user || !ownsSession()) {
    void checkProfile()
    return
  }
  void loadQueue(activeQueue.value, { force: true })
}

function showCreatedRequest() {
  activeQueue.value = 'mine'
  activeFilter.value = 'all'
  selectedRequest.value = null
  if (auth.isAdmin) invalidateQueue('admin')
  refreshActiveQueue()
}

function filterMatches(status: QuotaResetStatus, filter: FilterMode) {
  if (filter === 'all') return true
  if (filter === 'pending') return status === 'pending' || status === 'approved_resetting'
  if (filter === 'failed') return status === 'approved_reset_failed'
  return status === 'approved_reset_succeeded' || status === 'rejected' || status === 'cancelled'
}

function filterLabel(filter: FilterMode) {
  if (filter === 'pending') return t('quotaReset.filter.pending')
  if (filter === 'processed') return t('quotaReset.filter.processed')
  if (filter === 'failed') return t('quotaReset.filter.failed')
  return t('quotaReset.filter.all')
}

function countBadge(count: number) {
  return count > 99 ? '99+' : String(count)
}

const overlappingQueues: Record<QueueMode, QueueMode[]> = {
  mine: ['admin'],
  approvals: ['admin'],
  admin: ['mine', 'approvals'],
}

watch(() => actions.applied, change => {
  if (!change || disposed || !ownsSession()) return
  for (const mode of [change.source, ...overlappingQueues[change.source]]) {
    if (mode === 'admin' && !auth.isAdmin) continue
    if (mode === activeQueue.value || (mode === change.source && queues[mode].status !== 'idle')) {
      void loadQueue(mode, { force: true })
    } else {
      invalidateQueue(mode)
    }
  }
}, { flush: 'sync' })

async function withAction(id: number, sourceQueue: QueueMode, action: () => Promise<unknown>) {
  const sourceState = queues[sourceQueue]
  if (sourceState.actionBusy || disposed || !auth.user || !ownsSession()) return false
  const version = identityVersion.value
  const current = () => version === identityVersion.value && ownsSession()
  sourceState.actionBusy = true
  try {
    const succeeded = await actions.perform(id, sourceQueue, action)
    if (!succeeded || disposed || !current()) return false
    ElMessage.success(t('quotaReset.actionSucceeded'))
    return true
  } catch {
    if (!disposed && current()) ElMessage.error(t('quotaReset.actionFailed'))
    return false
  } finally {
    if (current()) sourceState.actionBusy = false
  }
}

function handleCancel(item: QuotaResetRequestSummary) {
  void withAction(item.id, 'mine', () => cancelQuotaResetRequest(item.id))
}

function handleDecision(item: QuotaResetRequestSummary, action: 'approve' | 'reject') {
  decisionRequest.value = item
  decisionAction.value = action
  decisionQueue.value = activeQueue.value
}

function submitDecision(item: QuotaResetRequestSummary, comment: string, sourceQueue: QueueMode) {
  const submit = decisionAction.value === 'approve'
    ? (sourceQueue === 'admin' ? adminApproveQuotaResetRequest : approveQuotaResetRequest)
    : (sourceQueue === 'admin' ? adminRejectQuotaResetRequest : rejectQuotaResetRequest)
  return submit(item.id, { decision_reason: comment })
}

async function confirmDecision(comment: string) {
  const item = decisionRequest.value
  const sourceQueue = decisionQueue.value
  if (!item || !sourceQueue) return
  const succeeded = await withAction(item.id, sourceQueue, () => submitDecision(item, comment, sourceQueue))
  if (succeeded && decisionRequest.value === item) {
    decisionRequest.value = null
    decisionQueue.value = null
  }
}

function handleSelect(item: QuotaResetRequestSummary) {
  selectedRequest.value = selectedRequest.value?.id === item.id ? null : item
}

function handleRetry(item: QuotaResetRequestSummary) {
  const sourceQueue = activeQueue.value
  const retry = sourceQueue === 'admin' ? adminRetryQuotaResetRequest : retryQuotaResetRequest
  void withAction(item.id, sourceQueue, () => retry(item.id))
}

function closeDecisionDialog() {
  decisionRequest.value = null
  decisionQueue.value = null
}

function restoreQueue(mode = initialQueue()) {
  closeDecisionDialog()
  selectedRequest.value = null
  activeFilter.value = 'all'
  activeQueue.value = mode
  const state = currentQueue.value
  syncSelectedRequest(activeQueue.value, state.items)
  const target = initialRequestID()
  const missing = target !== null && !state.items.some(item => item.id === target)
  void loadQueue(activeQueue.value, { force: missing && state.status !== 'idle' })
}

// An already mounted workbench can outlive a sign-in in another tab.
// Reuse the store's identity check and its single in-flight profile read.
let profileAttempt = 0
async function checkProfile(retry = true) {
  const attempt = ++profileAttempt
  checkingProfile.value = true
  try {
    await (retry ? auth.ensureUser() : auth.waitForProfile())
  } finally {
    if (attempt === profileAttempt) checkingProfile.value = false
  }
}

if (!auth.user) void checkProfile(false)

watch([() => auth.user?.id, () => auth.user?.role], () => {
  identityVersion.value++
  ownsSession = captureSessionOwner()
  for (const mode of ['mine', 'approvals', 'admin'] as const) {
    invalidateQueue(mode)
    queues[mode].actionBusy = false
  }
  const selected = pendingSelection
  pendingSelection = null
  if (auth.user) void workItems.loadCounts()
  restoreQueue(auth.user && selected?.current() ? selected.mode : initialQueue())
}, { immediate: true, flush: 'sync' })

watch([() => route.query.queue, () => route.query.request_id], () => {
  pendingSelection = null
  if (route.path === '/usage/quota-reset') restoreQueue()
})
onBeforeUnmount(() => { disposed = true })
</script>

<template>
  <div class="space-y-6">
      <section class="grid min-w-0 grid-cols-1 items-center gap-3 sm:grid-cols-[1fr_auto]" aria-label="Quota reset queues and filters">
        <ElRadioGroup
          data-testid="quota-reset-queue-selector"
          :model-value="activeQueue"
          :class="['!grid min-w-0 w-full gap-1 sm:!inline-grid', auth.isAdmin ? 'grid-cols-3 sm:w-80' : 'grid-cols-2 sm:w-56']"
        >
          <ElRadioButton
            data-testid="quota-reset-tab-mine"
            class="quota-reset-queue-option min-w-0 w-full"
            value="mine"
            @click="selectQueue('mine')"
          >
            {{ t('quotaReset.myRequests') }}
          </ElRadioButton>
          <ElRadioButton
            data-testid="quota-reset-tab-approvals"
            class="quota-reset-queue-option min-w-0 w-full"
            value="approvals"
            @click="selectQueue('approvals')"
          >
            {{ t('quotaReset.myApprovals') }}
            <span
              v-if="approvalTotal > 0"
              data-testid="quota-reset-tab-approvals-count"
              class="ml-1 shrink-0 text-xs font-semibold tabular-nums opacity-75"
            >
              {{ countBadge(approvalTotal) }}
            </span>
          </ElRadioButton>
          <ElRadioButton
            v-if="auth.isAdmin"
            data-testid="quota-reset-tab-admin"
            class="quota-reset-queue-option min-w-0 w-full"
            value="admin"
            @click="selectQueue('admin')"
          >
            {{ t('quotaReset.adminQueue') }}
            <span
              v-if="adminTotal > 0"
              data-testid="quota-reset-tab-admin-count"
              class="ml-1 shrink-0 text-xs font-semibold tabular-nums opacity-75"
            >
              {{ countBadge(adminTotal) }}
            </span>
          </ElRadioButton>
        </ElRadioGroup>
        <QuotaResetRequestAction v-if="auth.user" :key="identityVersion" @created="showCreatedRequest" />

        <div class="flex flex-wrap items-center justify-between gap-3 sm:col-span-2">
          <label class="flex min-w-0 flex-1 items-center gap-2 text-sm text-slate-600 sm:flex-none">
            <span class="shrink-0">{{ t('quotaReset.statusFilter') }}</span>
            <ElSelect
              v-model="activeFilter"
              data-testid="quota-reset-status-filter"
              class="flex-1 sm:w-44 sm:flex-none"
            >
              <ElOption
                v-for="filter in filters"
                :key="filter"
                :value="filter"
                :label="filterLabel(filter)"
                :data-testid="`quota-reset-filter-${filter}`"
              />
            </ElSelect>
          </label>
          <ElButton
            data-testid="quota-reset-refresh"
            :loading="checkingProfile || currentQueue.status === 'loading'"
            :disabled="checkingProfile || currentQueue.status === 'loading' || currentQueue.actionBusy"
            @click="refreshActiveQueue"
          >
            {{ t('quotaReset.refresh') }}
          </ElButton>
        </div>
      </section>

      <p v-if="!auth.user && checkingProfile" role="status">{{ t('settings.loading') }}</p>
      <ElAlert v-else-if="!auth.user" type="error" :closable="false" :title="t('auth.profileLoadFailed')" />
      <ElAlert v-else-if="currentQueue.error" type="error" :closable="false" :title="currentQueue.error" />

      <QuotaResetRequestList
        v-if="auth.user && !currentQueue.error"
        :items="visibleItems"
        :pending="actions.pending"
        :loading="currentQueue.status === 'loading' || currentQueue.actionBusy"
        :mode="activeQueue"
        :actor-user-id="auth.user?.id"
        :selected-request-id="selectedRequest?.id"
        @cancel="handleCancel"
        @approve="handleDecision($event, 'approve')"
        @reject="handleDecision($event, 'reject')"
        @retry="handleRetry"
        @select="handleSelect"
      />
  </div>
  <template v-if="decisionRequest">
    <QuotaResetDecisionDialog
      :key="decisionRequest.id"
      :request="decisionRequest"
      :action="decisionAction"
      :skips-remaining-steps="skipsRemainingSteps"
      :busy="decisionQueue ? queues[decisionQueue].actionBusy : false"
      @confirm="confirmDecision"
      @cancel="closeDecisionDialog"
    />
  </template>
</template>

<style>
.quota-reset-queue-option .el-radio-button__inner {
  display: flex;
  width: 100%;
  height: 2rem;
  align-items: center;
  justify-content: center;
  padding-inline: 0.25rem;
  white-space: nowrap;
}
</style>
