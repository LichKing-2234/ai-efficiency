<template>
  <div :class="props.embedded ? 'space-y-6' : 'mx-auto max-w-7xl px-4 py-6 sm:px-6 lg:px-8'">
    <div v-if="props.memberRoute" class="mb-4">
      <RouterLink
        to="/usage/team"
        data-testid="member-usage-back"
        class="inline-flex items-center rounded-md border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
      >
        <span aria-hidden="true" class="mr-1">←</span>
        {{ t('usageDashboard.backToTeamOverview') }}
      </RouterLink>
    </div>

    <div class="mb-6 flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
      <div v-if="!props.embedded || props.memberRoute" class="min-w-0">
        <h1 class="text-2xl font-semibold text-gray-900">
          {{ dashboardTitle }}
        </h1>
        <p class="mt-1 break-words text-sm text-gray-500">{{ dashboardSubtitle }}</p>
      </div>
      <div class="flex max-w-full shrink-0 flex-wrap items-center gap-2 pb-1 sm:flex-nowrap sm:overflow-x-auto">
        <UsageRangePicker
          :model-value="rangeSelection"
          @update:model-value="handleRangeSelection"
        />
        <ElButton
          :disabled="usageLoading"
          :loading="usageLoading"
          @click="loadDashboard"
        >
          {{ t('usageDashboard.refresh') }}
        </ElButton>
      </div>
    </div>

    <template v-if="!setupRequired && !accessDenied">
      <Suspense v-if="selectedMemberSubject && selectedSubjectSubscriptions.length > 0">
        <SelectedSubjectSubscriptionRows
          :subject-user-id="selectedMemberSubject.user_id"
          :rows="selectedSubjectSubscriptions"
          :update-multiplier="handleMultiplierConfirm"
        />
        <template #fallback>
          <div class="rounded-lg border border-slate-200 bg-white p-4 text-sm text-slate-500">
            {{ t('usageDashboard.loading') }}
          </div>
        </template>
      </Suspense>
      <Suspense>
        <UsageGroupQuotaSection
          :quotas="currentGroupQuotas"
          :pool-loading="poolLoading"
          :pool-usage="props.memberRoute ? null : personalPoolUsage"
          :loading="quotaLoading && !currentGroupQuotas"
          :range-label="selectedRangeLabel"
          :window="selectedQuotaWindow"
          :show-reset-request="canRequestQuotaReset"
          :reset-request-loading="quotaResetOptionsLoading"
          @request-reset="openQuotaResetModal"
        />
        <template #fallback>
          <div class="rounded-lg border border-gray-200 bg-white p-4 text-sm text-gray-500" data-testid="usage-group-quotas-loading">
            {{ t('usageDashboard.loading') }}
          </div>
        </template>
      </Suspense>
    </template>

    <div v-if="usageLoading && !currentSnapshot" class="flex min-h-80 items-center justify-center text-sm text-gray-500">
      {{ t('usageDashboard.loading') }}
    </div>

    <ElAlert v-else-if="setupRequired" type="warning" :closable="false" show-icon>
      <template #title>{{ t('usageDashboard.setupTitle') }}</template>
      <p class="text-sm">{{ t('usageDashboard.setupHelp') }}</p>
      <router-link to="/user" class="mt-4 inline-flex rounded-md bg-amber-600 px-4 py-2 text-sm font-medium text-white hover:bg-amber-700">
        {{ t('usageDashboard.openSetup') }}
      </router-link>
    </ElAlert>

    <ElAlert v-else-if="usageErrorKind && !currentSnapshot" type="error" :closable="false" show-icon>
      <template #title>{{ usageErrorTitle }}</template>
      <p class="text-sm">{{ usageErrorHelp }}</p>
      <router-link v-if="usageErrorKind === 'credential' && !props.homeMode" to="/user" class="mt-4 inline-flex rounded-md bg-red-600 px-4 py-2 text-sm font-medium text-white hover:bg-red-700">
        {{ t('usageDashboard.openSetup') }}
      </router-link>
      <ElButton
        v-if="showUsageErrorRetry"
        data-testid="usage-error-retry"
        type="primary"
        class="mt-4"
        @click="loadDashboard"
      >
        {{ t('usageDashboard.errorRetry') }}
      </ElButton>
    </ElAlert>

    <div v-else class="space-y-6">
      <ElAlert
        v-if="usageErrorKind"
        data-testid="usage-partial-error"
        type="warning"
        :closable="false"
        show-icon
      >
        <template #title>{{ usageErrorTitle }}</template>
        <p class="text-sm">{{ usageErrorHelp }}</p>
        <ElButton
          v-if="showUsageErrorRetry"
          data-testid="usage-partial-retry"
          type="primary"
          class="mt-4"
          @click="loadDashboard"
        >
          {{ t('usageDashboard.errorRetry') }}
        </ElButton>
      </ElAlert>
      <ElAlert
        v-if="usageIsStale"
        data-testid="usage-stale-marker"
        type="warning"
        :closable="false"
        show-icon
        :title="t('usageDashboard.staleSnapshot')"
      />
      <UsageStatsCards
        :stats="usageStats ?? currentSnapshot?.stats ?? null"
        :trend="currentSnapshot?.trend ?? []"
        :range-label="snapshotRangeLabel"
        :hide-cost="props.homeMode"
        :loading="usageLoading"
        :trend-unavailable="!!currentSnapshot?.section_errors?.trend"
        :stats-error="statsError"
        :credits="creditsForCard"
      />
      <div v-if="hasUsableUsage" class="grid min-w-0 grid-cols-1 gap-6 xl:grid-cols-[minmax(0,1.35fr)_minmax(0,1fr)]">
        <UsageTrendChart
          :data="currentSnapshot?.trend ?? []"
          :unavailable="!!currentSnapshot?.section_errors?.trend"
          :loading="usageLoading"
          :kiro-by-day="props.memberRoute ? memberKiroByDay : (kiroUsage?.status === 'ok' ? kiroUsage.by_day : [])"
          :kiro-loading="kiroLoading"
          :kiro-available="props.memberRoute ? memberKiroAvailable : (kiroUsage?.available === true)"
        />
        <UsageModelChart
          :data="currentSnapshot?.models ?? []"
          :unavailable="!!currentSnapshot?.section_errors?.models"
          :kiro-data="props.memberRoute ? memberKiroModels : (kiroUsage?.status === 'ok' ? kiroUsage.by_model : [])"
          :loading="usageLoading"
          :kiro-loading="kiroLoading"
          :kiro-available="props.memberRoute ? memberKiroAvailable : (kiroUsage?.available === true)"
          :hide-cost="props.homeMode"
        />
      </div>
    </div>

    <QuotaResetRequestModal
      v-if="quotaResetModalOpen"
      :open="quotaResetModalOpen"
      :groups="quotaResetGroups"
      :submitting="quotaResetSubmitting || quotaResetOptionsLoading"
      @close="quotaResetModalOpen = false"
      @submit="submitQuotaResetRequest"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { createQuotaResetRequest, getQuotaResetOptions } from '@/api/quotaReset'
import { getUserKiroUsage, getUserUsageDashboard, getUserUsageStats, getUserUsageGroupPoolUsage, getUserUsageGroupQuotas } from '@/api/userUsage'
import UsageRangePicker from '@/components/usage/UsageRangePicker.vue'
import { presetSelection, quotaWindowForSelection, rangeGranularity } from '@/utils/usageRange'
import type { UsageRangeSelection } from '@/utils/usageRange'
import { getTeamUsageSubjectDashboard, getTeamUsageSubjectCredits, updateTeamUsageRateMultiplier } from '@/api/teamUsage'
import { useI18n } from '@/i18n'
import { readUsageWindowPreference, writeUsageWindowPreference } from '@/utils/usageWindowPreference'
import type {
  QuotaResetOptionGroup,
  SubjectSubscriptionGroup,
  TeamUsageSubject,
  UpdateTeamUsageRateMultiplierRequest,
  UserUsageDashboardParams,
  UserUsageDashboardSnapshot,
  UserUsageDashboardStats,
  UserUsageGroupPoolUsageState,
  UserUsageGroupQuotaState,
  UserUsageKiroDay,
  UserUsageKiroModel,
  UserUsageKiroSnapshot,
} from '@/types'

const UsageStatsCards = defineAsyncComponent(() => import('@/components/user/usage/UsageStatsCards.vue'))
const UsageTrendChart = defineAsyncComponent(() => import('@/components/user/usage/UsageTrendChart.vue'))
const UsageModelChart = defineAsyncComponent(() => import('@/components/user/usage/UsageModelChart.vue'))
const UsageGroupQuotaSection = defineAsyncComponent(() => import('@/components/user/usage/UsageGroupQuotaSection.vue'))
const SelectedSubjectSubscriptionRows = defineAsyncComponent(() => import('@/components/user/usage/SelectedSubjectSubscriptionRows.vue'))
const loadQuotaResetRequestModal = () => import('@/components/quota-reset/QuotaResetRequestModal.vue')
const QuotaResetRequestModal = defineAsyncComponent(loadQuotaResetRequestModal)

const props = withDefaults(defineProps<{
  embedded?: boolean
  homeMode?: boolean
  memberRoute?: boolean
  initialSnapshot?: UserUsageDashboardSnapshot | null
}>(), {
  embedded: false,
  homeMode: false,
  memberRoute: false,
  initialSnapshot: null,
})

const initialSelection = presetSelection(readUsageWindowPreference())
const rangeSelection = ref<UsageRangeSelection>(initialSelection)
const snapshotSelection = ref<UsageRangeSelection>(initialSelection)
const snapshot = ref<UserUsageDashboardSnapshot | null>(props.initialSnapshot)
const personalQuotas = ref<UserUsageGroupQuotaState | null>(props.initialSnapshot?.group_quotas ?? null)
const personalPoolUsage = ref<UserUsageGroupPoolUsageState | null>(null)
const kiroUsage = ref<UserUsageKiroSnapshot | null>(null)
const kiroLoading = ref(false)
const memberCredits = ref<number | null>(null)
const memberKiroModels = ref<UserUsageKiroModel[]>([])
const memberKiroByDay = ref<UserUsageKiroDay[]>([])
const memberKiroAvailable = ref(false)
const memberRouteSubject = ref<TeamUsageSubject | null>(null)
const selectedSubjectSubscriptions = ref<SubjectSubscriptionGroup[]>([])
const usageLoading = ref(!props.initialSnapshot)
const creditsForCard = computed(() => {
  if (props.memberRoute) return memberCredits.value
  return kiroUsage.value?.available === true ? kiroUsage.value.credits : null
})
const quotaLoading = ref(false)
type UsageErrorKind = '' | 'credential' | 'transient' | 'unexpected' | 'rateLimited' | 'forbidden'
const usageErrorKind = ref<UsageErrorKind>('')
const quotaResetModalOpen = ref(false)
const quotaResetOptionsLoading = ref(false)
const quotaResetSubmitting = ref(false)
const quotaResetGroups = ref<QuotaResetOptionGroup[]>([])
const { t } = useI18n()
const route = useRoute()
let requestGeneration = 0
let usageController: AbortController | null = null
let statsController: AbortController | null = null
const usageStats = ref<UserUsageDashboardStats | null>(null)
const poolLoading = ref(false)
const statsError = ref('')
let quotaController: AbortController | null = null
let poolController: AbortController | null = null
let kiroController: AbortController | null = null

const currentSnapshot = computed(() => snapshot.value)
const currentGroupQuotas = computed(() => props.memberRoute ? currentSnapshot.value?.group_quotas ?? null : personalQuotas.value)
const setupRequired = computed(() => !props.homeMode && currentSnapshot.value?.configured === false)
const accessDenied = computed(() => usageErrorKind.value === 'credential' || usageErrorKind.value === 'forbidden')
const usageIsStale = computed(() => currentSnapshot.value?.usage_freshness?.cache_status === 'stale')
const hasUsableUsage = computed(() => {
  const snapshot = currentSnapshot.value
  if (snapshot?.configured !== true) return false
  return !!snapshot.section_errors?.trend || !!snapshot.section_errors?.models
    || snapshot.stats != null || usageStats.value != null
    || (snapshot.trend?.length ?? 0) > 0 || (snapshot.models?.length ?? 0) > 0
})
const selectedRangeLabel = computed(() => rangeLabel(rangeSelection.value))
const selectedQuotaWindow = computed(() => quotaWindowForSelection(rangeSelection.value))
const snapshotRangeLabel = computed(() => rangeLabel(snapshotSelection.value))
const dashboardTitle = computed(() => {
  if (props.memberRoute) return t('usageDashboard.memberTitle')
  return props.embedded ? t('usageDashboard.embeddedTitle') : t('usageDashboard.title')
})
const dashboardSubtitle = computed(() => {
  if (!props.memberRoute) return t('usageDashboard.subtitle')
  const subject = memberRouteSubject.value
  if (!subject) return t('usageDashboard.memberSubtitle')
  return [subject.email, subject.department_display_path].filter(Boolean).join(' · ') || t('usageDashboard.memberSubtitle')
})
const selectedMemberSubject = computed(() => props.memberRoute ? memberRouteSubject.value : null)
const canRequestQuotaReset = computed(() => !props.memberRoute && (currentGroupQuotas.value?.groups?.length ?? 0) > 0)
const usageErrorTitle = computed(() => {
  if (usageErrorKind.value === 'rateLimited') return t('usageDashboard.rateLimited')
  if (usageErrorKind.value === 'forbidden') return t('usageDashboard.forbidden')
  if (usageErrorKind.value === 'credential') return t('usageDashboard.credentialError')
  if (usageErrorKind.value === 'transient') return t('usageDashboard.transientErrorTitle')
  if (usageErrorKind.value === 'unexpected') return t('usageDashboard.unavailable')
  return ''
})
const usageErrorHelp = computed(() => {
  if (usageErrorKind.value === 'rateLimited') return t('usageDashboard.rateLimitedHelp')
  if (usageErrorKind.value === 'forbidden') return t('usageDashboard.forbiddenHelp')
  if (usageErrorKind.value === 'credential') return t('usageDashboard.retryHelp')
  if (usageErrorKind.value === 'transient') return t('usageDashboard.transientErrorHelp')
  if (usageErrorKind.value === 'unexpected') return t('usageDashboard.unexpectedErrorHelp')
  return ''
})
const showUsageErrorRetry = computed(() => !!usageErrorKind.value && !accessDenied.value)

function classifyUsageError(error: any): UsageErrorKind {
  const status = error?.response?.status
  if (status === 429) return 'rateLimited'
  // The member API returns 404 when the subject leaves the caller's scope.
  if (status === 401 || status === 403 || (props.memberRoute && status === 404)) return 'forbidden'
  if (status === 409) return 'credential'
  if (typeof status === 'number' && status >= 500) return 'transient'
  return 'unexpected'
}

function rangeLabel(selection: UsageRangeSelection) {
  if (selection.range === 'today') return t('usageDashboard.today')
  if (selection.range === '7d') return t('usageDashboard.sevenDays')
  if (selection.range === '30d') return t('usageDashboard.thirtyDays')
  return `${selection.startDate.slice(5)} ~ ${selection.endDate.slice(5)}`
}

function buildParams(selection: UsageRangeSelection): UserUsageDashboardParams {
  return {
    start_date: selection.startDate,
    end_date: selection.endDate,
    granularity: rangeGranularity(selection),
    timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
  }
}

function routeSubjectUserID() {
  const raw = Array.isArray(route.params.user_id) ? route.params.user_id[0] : route.params.user_id
  const subjectUserID = Number(raw)
  return Number.isInteger(subjectUserID) && subjectUserID > 0 ? subjectUserID : null
}

function abortRangeRequests() {
  usageController?.abort()
  quotaController?.abort()
  kiroController?.abort()
  usageController = null
  quotaController = null
  kiroController = null
}

function handleUsageFailure(error: unknown, requestedRange: UsageRangeSelection) {
  usageErrorKind.value = classifyUsageError(error)
  const previous = snapshotSelection.value
  // Retain data only for a retry of the same period with continuing access.
  if (accessDenied.value || previous.startDate !== requestedRange.startDate || previous.endDate !== requestedRange.endDate) {
    snapshot.value = null
  }
}

function isCanceled(error: any, signal: AbortSignal) {
  return signal.aborted || error?.name === 'AbortError' || error?.name === 'CanceledError' || error?.code === 'ERR_CANCELED'
}

function handleRangeSelection(selection: UsageRangeSelection) {
  rangeSelection.value = selection
  if (selection.range !== 'custom') writeUsageWindowPreference(selection.range)
  void loadDashboard()
}

function loadDashboard(): Promise<void> {
  const requestedRange = rangeSelection.value
  const generation = ++requestGeneration
  abortRangeRequests()
  return props.memberRoute
    ? loadMemberDashboard(generation, requestedRange)
    : loadPersonalDashboard(generation, requestedRange)
}

async function loadMemberDashboard(generation: number, requestedRange: UsageRangeSelection) {
  usageLoading.value = true
  quotaLoading.value = false
  usageErrorKind.value = ''
  selectedSubjectSubscriptions.value = []
  usageStats.value = null
  statsError.value = ''
  kiroUsage.value = null
  kiroLoading.value = false
  memberCredits.value = null
  memberKiroModels.value = []
  memberKiroByDay.value = []
  memberKiroAvailable.value = false
  try {
    const routeUserID = routeSubjectUserID()
    if (routeUserID == null) throw new Error('invalid member route')
    const response = await getTeamUsageSubjectDashboard(routeUserID, buildParams(requestedRange))
    if (generation !== requestGeneration) return
    snapshot.value = response.data.data ?? null
    memberRouteSubject.value = (response.data.data as any)?.subject ?? null
    selectedSubjectSubscriptions.value = (response.data.data as any)?.subject_subscription_groups ?? []
    snapshotSelection.value = requestedRange
    usageLoading.value = false
    kiroLoading.value = true
    const creditsResponse = await getTeamUsageSubjectCredits(routeUserID, buildParams(requestedRange)).catch(() => null)
    if (generation !== requestGeneration) return
    const creditsUser = creditsResponse?.data?.data?.users?.[0]
    memberCredits.value = creditsUser?.key_found ? creditsUser.credits : null
    memberKiroModels.value = creditsUser?.by_model ?? []
    memberKiroByDay.value = creditsUser?.by_day ?? []
    memberKiroAvailable.value = creditsUser?.key_found === true
  } catch (error: any) {
    if (generation !== requestGeneration) return
    memberRouteSubject.value = null
    selectedSubjectSubscriptions.value = []
    handleUsageFailure(error, requestedRange)
  } finally {
    if (generation === requestGeneration) {
      usageLoading.value = false
      kiroLoading.value = false
    }
  }
}

// These current-state reads are independent of the date range. Let an
// in-flight request finish across range changes instead of restarting it.
async function loadStats(params: UserUsageDashboardParams) {
  if (statsController) return
  const controller = new AbortController()
  statsController = controller
  usageStats.value = null
  statsError.value = ''
  try {
    const { data } = (await getUserUsageStats(params, controller.signal)).data
    if (controller.signal.aborted) return
    if (data?.available && data.stats) usageStats.value = data.stats
    else statsError.value = data?.error || 'unavailable'
  } catch {
    if (!controller.signal.aborted) statsError.value = 'unavailable'
  } finally {
    statsController = null
  }
}

async function loadPool(params: UserUsageDashboardParams) {
  if (poolController) return
  const controller = new AbortController()
  poolController = controller
  poolLoading.value = true
  personalPoolUsage.value = null
  try {
    const { data } = (await getUserUsageGroupPoolUsage(params, controller.signal)).data
    if (!controller.signal.aborted) personalPoolUsage.value = data?.group_pool_usage ?? null
  } catch {
    // A missing response is distinct from a successful idle pool.
    if (!controller.signal.aborted) personalPoolUsage.value = null
  } finally {
    poolController = null
    poolLoading.value = false
  }
}

async function loadPersonalDashboard(generation: number, requestedRange: UsageRangeSelection) {
  const params = buildParams(requestedRange)
  const nextUsageController = new AbortController()
  const nextQuotaController = new AbortController()
  const nextKiroController = new AbortController()
  usageController = nextUsageController
  quotaController = nextQuotaController
  kiroController = nextKiroController
  usageLoading.value = true
  quotaLoading.value = true
  personalQuotas.value = null
  kiroUsage.value = null
  kiroLoading.value = true
  usageErrorKind.value = ''
  selectedSubjectSubscriptions.value = []

  const usageTask = getUserUsageDashboard(params, nextUsageController.signal)
    .then((response) => {
      if (generation !== requestGeneration || nextUsageController.signal.aborted) return
      const nextSnapshot = response.data.data ?? null
      snapshot.value = nextSnapshot
      if (nextSnapshot?.group_quotas) personalQuotas.value = nextSnapshot.group_quotas
      snapshotSelection.value = requestedRange
    })
    .catch((error: any) => {
      if (generation !== requestGeneration || isCanceled(error, nextUsageController.signal)) return
      handleUsageFailure(error, requestedRange)
    })
    .finally(() => {
      if (generation === requestGeneration) usageLoading.value = false
    })

  const quotaTask = getUserUsageGroupQuotas(params, nextQuotaController.signal)
    .then((response) => {
      if (generation !== requestGeneration || nextQuotaController.signal.aborted) return
      personalQuotas.value = response.data.data?.group_quotas ?? null
    })
    .catch((error: any) => {
      if (generation !== requestGeneration || isCanceled(error, nextQuotaController.signal)) return
      personalQuotas.value = {
        status: 'unavailable',
        message: t('usageDashboard.groupQuotasUnavailable'),
        groups: [],
      }
    })
    .finally(() => {
      if (generation === requestGeneration) quotaLoading.value = false
    })

  const kiroTask = getUserKiroUsage(params, nextKiroController.signal)
    .then((response) => {
      if (generation !== requestGeneration || nextKiroController.signal.aborted) return
      kiroUsage.value = response.data.data ?? null
    })
    .catch((error: any) => {
      if (generation !== requestGeneration || isCanceled(error, nextKiroController.signal)) return
      kiroUsage.value = null
    })
    .finally(() => {
      if (generation === requestGeneration) kiroLoading.value = false
    })

  await Promise.allSettled([usageTask, quotaTask, kiroTask, loadStats(params), loadPool(params)])
}

async function handleMultiplierConfirm(event: { subjectUserId: number; groupID: string; payload: UpdateTeamUsageRateMultiplierRequest }) {
  await updateTeamUsageRateMultiplier(event.subjectUserId, event.groupID, event.payload)
  await loadDashboard()
}

async function openQuotaResetModal() {
  if (quotaResetOptionsLoading.value) return
  quotaResetOptionsLoading.value = true
  try {
    const [response] = await Promise.all([getQuotaResetOptions(), loadQuotaResetRequestModal()])
    quotaResetGroups.value = response.data.data?.groups ?? []
    quotaResetModalOpen.value = true
  } catch {
    ElMessage.error(t('quotaReset.optionsLoadFailed'))
  } finally {
    quotaResetOptionsLoading.value = false
  }
}

async function submitQuotaResetRequest(payload: { group_id: string; reason: string }) {
  quotaResetSubmitting.value = true
  try {
    await createQuotaResetRequest(payload)
    quotaResetModalOpen.value = false
    ElMessage.success(t('quotaReset.requestSubmitted'))
  } catch (error: any) {
    if (error?.response?.data?.message === 'subscription_limit_required') {
      ElMessage.error(t('quotaReset.subscriptionLimitRequired'))
    } else {
      ElMessage.error(t('quotaReset.requestSubmitFailed'))
    }
  } finally {
    quotaResetSubmitting.value = false
  }
}

onMounted(() => {
  if (props.initialSnapshot) {
    snapshotSelection.value = rangeSelection.value
    return
  }
  void loadDashboard()
})

onBeforeUnmount(() => {
  requestGeneration++
  abortRangeRequests()
  statsController?.abort()
  poolController?.abort()
})
</script>
