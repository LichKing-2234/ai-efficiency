<template>
  <div :class="props.embedded ? 'space-y-6' : 'mx-auto max-w-7xl px-4 py-6 sm:px-6 lg:px-8'">
    <div v-if="props.memberRoute" class="mb-4">
      <RouterLink
        to="/usage/team"
        data-testid="member-usage-back"
        class="inline-flex items-center rounded-md border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
      >
        <span aria-hidden="true" class="mr-1">←</span>
        {{ t('usageDashboard.backToDepartmentManagement') }}
      </RouterLink>
    </div>

    <div class="flex flex-col gap-4 md:flex-row md:items-center md:justify-between"
      :class="props.memberRoute ? 'mb-6' : 'mb-3 md:mb-6'">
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
          :loading="usageLoading && !props.memberRoute"
          :aria-busy="usageLoading"
          @click="loadDashboard()"
        >
          {{ t('usageDashboard.refresh') }}
        </ElButton>
      </div>
    </div>

    <div v-if="!props.memberRoute" data-testid="compact-usage-summary"
      class="!mt-3 rounded-lg border border-slate-200 bg-white [overflow-wrap:anywhere] md:hidden">
      <!-- Reserve two text lines and the recent rate line with compact padding. -->
      <div ref="requestsSummary" data-testid="compact-usage-requests-slot" class="min-h-12">
        <div v-if="!desktopLayout && !compactRequestsTarget" data-testid="compact-usage-requests-state"
          class="grid grid-cols-2 items-baseline gap-x-3 px-3 py-1 text-sm leading-5">
          <p class="font-medium text-slate-700">{{ t('usageDashboard.rangeRequests', { range: selectedRangeLabel }) }}</p>
          <p class="text-right text-slate-600">{{ t(usageLoading && !accessDenied ? 'usageRead.progress' : 'usageRead.failed') }}</p>
        </div>
      </div>
      <div ref="recentSummary" data-testid="compact-usage-recent-slot" class="min-h-16">
        <div v-if="!desktopLayout && !compactRecentTarget && statsScope === 'recent'" data-testid="compact-usage-recent-state"
          class="grid grid-cols-2 items-baseline gap-x-3 px-3 py-1 text-sm leading-5">
          <p class="font-medium text-slate-700">{{ t('usageDashboard.avgResponse') }} · {{ t('usageDashboard.recentStats') }}</p>
          <p class="text-right text-slate-600">{{ compactRecentStateLabel }}</p>
        </div>
      </div>
    </div>

    <template v-if="!setupRequired && !accessDenied">
      <Suspense v-if="selectedMemberSubject && selectedSubjectSubscriptions.length > 0">
        <SelectedSubjectSubscriptionRows
          :subject-user-id="selectedMemberSubject.user_id"
          :rows="selectedSubjectSubscriptions"
          :refreshing="usageLoading"
          :update-multiplier="handleMultiplierConfirm"
        >
          <template #progress>{{ t('usageRead.progress') }}</template>
        </SelectedSubjectSubscriptionRows>
        <template #fallback>
          <div class="rounded-lg border border-slate-200 bg-white p-4 text-sm text-slate-500">
            {{ t('usageDashboard.loading') }}
          </div>
        </template>
      </Suspense>
      <Suspense>
        <UsageGroupQuotaSection
          :class="!props.memberRoute && 'max-md:!mt-3'"
          :quotas="currentGroupQuotas"
          :member-route="props.memberRoute"
          :pool-loading="poolLoading"
          :pool-stale="poolStale"
          :pool-details="poolDetails"
          @open-pool-details="openPoolDetails"
          :pool-usage="props.memberRoute ? null : personalPoolUsage"
          :loading="quotaLoading && !currentGroupQuotas"
          :range-label="selectedRangeLabel"
          :window="selectedQuotaWindow"
          :show-reset-request="canRequestQuotaReset"
        />
        <template #fallback>
          <div class="rounded-lg border border-gray-200 bg-white p-4 text-sm text-gray-500"
            :class="!props.memberRoute && 'max-md:!mt-3'" data-testid="usage-group-quotas-loading">
            {{ t('usageDashboard.loading') }}
          </div>
        </template>
      </Suspense>
    </template>

    <div v-if="usageLoading && !currentSnapshot && !showRangePlaceholders" class="flex min-h-80 items-center justify-center text-sm text-gray-500">
      {{ t('usageDashboard.loading') }}
    </div>

    <ElAlert v-else-if="setupRequired" type="warning" :closable="false" show-icon>
      <template #title>{{ t('usageDashboard.setupTitle') }}</template>
      <p class="text-sm">{{ t('usageDashboard.setupHelp') }}</p>
      <router-link to="/user" class="mt-4 inline-flex rounded-md bg-amber-600 px-4 py-2 text-sm font-medium text-white hover:bg-amber-700">
        {{ t('usageDashboard.openSetup') }}
      </router-link>
    </ElAlert>

    <ElAlert v-else-if="usageErrorKind && !currentSnapshot && !showIndependentStats" type="error" :closable="false" show-icon>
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
        @click="loadDashboard()"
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
          v-if="(props.memberRoute || !currentSnapshot) && showUsageErrorRetry"
          data-testid="usage-partial-retry"
          type="primary"
          class="mt-4"
          @click="loadDashboard()"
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
      <section v-if="showPersonalReadStatus" class="divide-y divide-slate-100 rounded-lg border border-gray-200 bg-white px-3 py-1 sm:px-4">
        <p v-if="currentSnapshot?.configured" class="py-2 text-xs text-slate-500">
          {{ t('usageRead.window', { start: snapshotSelection.startDate, end: snapshotSelection.endDate }) }}
        </p>
        <UsageReadStatus v-if="currentSnapshot?.configured" data-testid="personal-trend-status" :label="t('usageRead.personalTrend')"
          :as-of="currentSnapshot.usage_freshness?.as_of" :pending="usageLoading" :failed="!!usageErrorKind"
          :partial="snapshotPartial" :retained="true" :stale="usageIsStale"
          :action="usageErrorKind || snapshotPartial ? t('usageRead.retryPersonal') : t('usageRead.refreshPersonal')"
          @refresh="refreshSnapshot" />
        <UsageReadStatus data-testid="personal-stats-status" :label="t(statsScope === 'all' ? 'usageRead.historySnapshot' : 'usageRead.personalStats')"
          :as-of="previousAverage?.as_of ?? statsAsOf" :pending="statsLoading" :failed="!!statsError"
          :retained="!!usageStats || !!previousAverage" :stale="statsStale"
          :action="t(statsError ? 'usageRead.retryStats' : statsScope === 'all' ? 'usageRead.refreshHistory' : 'usageRead.refreshStats')"
          @refresh="loadStats(buildParams(rangeSelection), 'manual')">
          <ElSegmented
            data-testid="personal-stats-scope"
            class="max-w-full !min-h-11 md:!min-h-8"
            :aria-label="t('usageDashboard.statsScope')"
            :model-value="statsScope"
            :options="statsOptions"
            @change="changeStatsScope"
          />
          <span v-if="statsScope === 'all'" class="text-xs text-slate-500">{{ t('usageRead.snapshotHint') }}</span>
        </UsageReadStatus>
      </section>
      <UsageStatsCards
        :stats="props.memberRoute ? currentSnapshot?.stats ?? null : usageStats"
        :stats-scope="props.memberRoute ? undefined : statsScope"
        :trend="currentSnapshot?.trend ?? []"
        :range-label="snapshotRangeLabel"
        :hide-cost="props.homeMode"
        :loading="showSnapshotLoading"
        :trend-unavailable="!!currentSnapshot?.section_errors?.trend || (!currentSnapshot && !!usageErrorKind)"
        :stats-error="statsError"
        :stats-pending="statsPending"
        :previous-average="previousAverage?.average_duration_ms"
        :credits="creditsForCard"
        :requests-target="compactRequestsTarget"
        :recent-target="compactRecentTarget"
        :hide-recent-error-card="recentFailureInStatus && statsError === 'unavailable' && !usageStats"
      />
      <div v-if="hasUsableUsage || showRangePlaceholders" class="grid min-w-0 grid-cols-1 gap-6 xl:grid-cols-[minmax(0,1.35fr)_minmax(0,1fr)]">
        <UsageTrendChart
          :data="currentSnapshot?.trend ?? []"
          :unavailable="!!currentSnapshot?.section_errors?.trend"
          :loading="showSnapshotLoading"
          :kiro-by-day="props.memberRoute ? memberKiroByDay : (kiroUsage?.status === 'ok' ? kiroUsage.by_day : [])"
          :kiro-loading="kiroLoading"
          :kiro-available="props.memberRoute ? memberKiroAvailable : (kiroUsage?.available === true)"
        />
        <UsageModelChart
          :data="currentSnapshot?.models ?? []"
          :unavailable="!!currentSnapshot?.section_errors?.models"
          :kiro-data="props.memberRoute ? memberKiroModels : (kiroUsage?.status === 'ok' ? kiroUsage.by_model : [])"
          :loading="showSnapshotLoading"
          :kiro-loading="kiroLoading"
          :kiro-available="props.memberRoute ? memberKiroAvailable : (kiroUsage?.available === true)"
          :hide-cost="props.homeMode"
        />
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref } from 'vue'
import { usePersonalPool } from '@/composables/usePersonalPool'
import { useDesktopLayout } from '@/composables/useMediaQuery'
import { usePageOwner } from '@/composables/usePageSession'
import { useRoute } from 'vue-router'
import { getUserKiroUsage, getUserUsageDashboard, getUserUsageStats, getUserUsageGroupQuotas } from '@/api/userUsage'
import UsageReadStatus from '@/components/usage/UsageReadStatus.vue'
import { usageReadMessages } from '@/locales/usageRead'
import { createFeatureTranslator } from '@/utils/featureI18n'
import UsageRangePicker from '@/components/usage/UsageRangePicker.vue'
import { presetSelection, quotaWindowForSelection, rangeGranularity } from '@/utils/usageRange'
import type { UsageRangeSelection } from '@/utils/usageRange'
import { getTeamUsageSubjectDashboard, getTeamUsageSubjectCredits, updateTeamUsageRateMultiplier } from '@/api/teamUsage'
import { useI18n } from '@/i18n'
import { readUsageWindowPreference, writeUsageWindowPreference } from '@/utils/usageWindowPreference'
import type {
  SubjectSubscriptionGroup,
  TeamUsageSubject,
  UpdateTeamUsageRateMultiplierRequest,
  UserUsageDashboardParams,
  UserUsageDashboardSnapshot,
  UserUsageDashboardStats,
  UserRecentStats,
  UserUsageHistorySnapshot,
  PreviousUsageAverage,
  UsageStatsScope,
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
const { locale, t: baseT } = useI18n()
const t = createFeatureTranslator(locale, baseT, 'usageRead.', usageReadMessages)
const route = useRoute()
const pageCurrent = usePageOwner()
let disposed = false
let requestGeneration = 0
let usageController: AbortController | null = null
let statsController: AbortController | null = null
const statsScope = ref<UsageStatsScope>('recent')
const statsOptions = computed(() => [
  { label: t('usageDashboard.recentStats'), value: 'recent' },
  { label: t('usageDashboard.allStats'), value: 'all' },
])
const usageStats = ref<UserUsageDashboardStats | UserRecentStats | UserUsageHistorySnapshot | null>(null)
const { personalPoolUsage, poolLoading, poolStale, poolDetails, loadPool, openPoolDetails, clearPool } = usePersonalPool(pageCurrent, handleDeniedRead)
const statsError = ref('')
const statsLoading = ref(false)
const statsPending = ref(false)
const previousAverage = ref<PreviousUsageAverage>()
const statsAsOf = ref<string | null>(null)
const statsStale = ref(false)
const snapshotPartial = computed(() => Boolean(snapshot.value?.section_errors?.models || snapshot.value?.section_errors?.trend))
const hasLoadedUsage = ref(!!props.initialSnapshot?.configured)
const showIndependentStats = computed(() => !props.memberRoute && (!!usageStats.value || statsScope.value === 'all'))
const showRangePlaceholders = computed(() => usageLoading.value && !snapshot.value && (hasLoadedUsage.value || showIndependentStats.value))
const showSnapshotLoading = computed(() => usageLoading.value && (props.memberRoute || !snapshot.value))
let snapshotTimezone = Intl.DateTimeFormat().resolvedOptions().timeZone
let quotaController: AbortController | null = null
let kiroController: AbortController | null = null

const currentSnapshot = computed(() => snapshot.value)
const currentGroupQuotas = computed(() => props.memberRoute ? currentSnapshot.value?.group_quotas ?? null : personalQuotas.value)
const setupRequired = computed(() => !props.homeMode && currentSnapshot.value?.configured === false)
const accessDenied = computed(() => usageErrorKind.value === 'credential' || usageErrorKind.value === 'forbidden')
const usageIsStale = computed(() => currentSnapshot.value?.usage_freshness?.cache_status === 'stale')
const desktopLayout = useDesktopLayout()
const requestsSummary = ref<HTMLElement | null>(null)
const recentSummary = ref<HTMLElement | null>(null)
const compactRequestsTarget = computed(() => {
  if (desktopLayout.value || props.memberRoute || usageLoading.value || usageErrorKind.value || usageIsStale.value) return null
  const current = currentSnapshot.value
  return current?.configured && Array.isArray(current.trend) && !current.section_errors?.trend ? requestsSummary.value : null
})
const compactRecentTarget = computed(() => {
  if (desktopLayout.value || props.memberRoute || accessDenied.value || setupRequired.value
    || statsScope.value !== 'recent' || statsLoading.value || statsPending.value || statsError.value || statsStale.value) return null
  return usageStats.value ? recentSummary.value : null
})
const showPersonalReadStatus = computed(() => !props.memberRoute && (currentSnapshot.value?.configured || showIndependentStats.value))
// When the retry row already reports the recent failure, keep it as the
// announcement source and leave the summary slot in place.
const recentFailureInStatus = computed(() => !desktopLayout.value && showPersonalReadStatus.value
  && !accessDenied.value && !setupRequired.value && statsScope.value === 'recent'
  && !statsLoading.value && !statsPending.value && !!statsError.value)
const compactRecentStateLabel = computed(() => {
  if (recentFailureInStatus.value) return t('usageRead.retryStatsBelow')
  return t(!accessDenied.value && (statsLoading.value || statsPending.value) ? 'usageRead.progress' : 'usageRead.failed')
})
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

function buildParams(selection: UsageRangeSelection): Required<UserUsageDashboardParams> {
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

// Pending side reads must not restore data once access is lost.
function clearPersonalReads() {
  stopStatsClock()
  abortRangeRequests()
  statsController?.abort()
  clearPool()
  statsController = null
  statsPending.value = false
  previousAverage.value = undefined
  hasLoadedUsage.value = false
  statsScope.value = 'recent'
  usageStats.value = null
  personalQuotas.value = null
  kiroUsage.value = null
  usageLoading.value = quotaLoading.value = kiroLoading.value = statsLoading.value = false
  statsError.value = ''
  statsAsOf.value = null
  statsStale.value = false
}

function handleDeniedRead(error: unknown) {
  const kind = classifyUsageError(error)
  if (kind !== 'credential' && kind !== 'forbidden') return false
  usageErrorKind.value = kind
  snapshot.value = null
  clearPersonalReads()
  return true
}

function isCanceled(error: any, signal: AbortSignal) {
  return signal.aborted || error?.name === 'AbortError' || error?.name === 'CanceledError' || error?.code === 'ERR_CANCELED'
}

function handleRangeSelection(selection: UsageRangeSelection) {
  rangeSelection.value = selection
  if (selection.range !== 'custom') writeUsageWindowPreference(selection.range)
  void loadDashboard({ keepStats: true })
}

function loadDashboard({ keepStats = false } = {}): Promise<void> {
  if (!pageCurrent()) return Promise.resolve()
  const requestedRange = rangeSelection.value
  const generation = ++requestGeneration
  abortRangeRequests()
  return props.memberRoute
    ? loadMemberDashboard(generation, requestedRange)
    : loadPersonalDashboard(generation, requestedRange, keepStats)
}

async function loadMemberDashboard(generation: number, requestedRange: UsageRangeSelection) {
  const routeUserID = routeSubjectUserID()
  const params = buildParams(requestedRange)
  const controller = new AbortController()
  usageController = controller
  const current = () => generation === requestGeneration && !controller.signal.aborted && pageCurrent()
  const read = { signal: controller.signal, isRequestCurrent: current }
  // Member quotas come from the snapshot. Never relabel a previous
  // month's allowance with the newly selected daily or weekly window.
  if (snapshotSelection.value.startDate !== requestedRange.startDate
    || snapshotSelection.value.endDate !== requestedRange.endDate || params.timezone !== snapshotTimezone) {
    snapshot.value = null
  }
  usageLoading.value = true
  quotaLoading.value = false
  usageErrorKind.value = ''
  // These are monthly subscription facts, independent of the chart window.
  // Keep the same member's rows read-only until the new read confirms them.
  if (memberRouteSubject.value?.user_id !== routeUserID) selectedSubjectSubscriptions.value = []
  usageStats.value = null
  statsError.value = ''
  kiroUsage.value = null
  kiroLoading.value = false
  memberCredits.value = null
  memberKiroModels.value = []
  memberKiroByDay.value = []
  memberKiroAvailable.value = false
  try {
    if (routeUserID == null) throw new Error('invalid member route')
    const response = await getTeamUsageSubjectDashboard(routeUserID, params, read)
    if (!current()) return
    const next = response.data.data
    if (!next || next.subject?.user_id !== routeUserID) throw new Error('Missing member snapshot')
    snapshot.value = next
    memberRouteSubject.value = next.subject
    selectedSubjectSubscriptions.value = next.subject_subscription_groups ?? []
    snapshotSelection.value = requestedRange
    snapshotTimezone = params.timezone
    usageLoading.value = false
    // Team accounts are added to dashboard scope only. The Credits endpoint
    // rechecks directory membership and cannot serve these accounts.
    if (next.subject.subject_type === 'team_account') return
    kiroLoading.value = true
    const creditsResponse = await getTeamUsageSubjectCredits(routeUserID, params, read).catch(error => {
      if (error?.response?.status === 401 || error?.response?.status === 403) throw error
      return null
    })
    if (!current()) return
    const creditsUser = creditsResponse?.data?.data?.users?.find(user => user.user_id === routeUserID)
    memberCredits.value = creditsUser?.key_found ? creditsUser.credits : null
    memberKiroModels.value = creditsUser?.by_model ?? []
    memberKiroByDay.value = creditsUser?.by_day ?? []
    memberKiroAvailable.value = creditsUser?.key_found === true
  } catch (error: any) {
    if (!current()) return
    memberRouteSubject.value = null
    selectedSubjectSubscriptions.value = []
    handleUsageFailure(error, requestedRange)
  } finally {
    if (usageController === controller) {
      usageController = null
      usageLoading.value = false
      kiroLoading.value = false
    }
  }
}

// Scope changes cancel the old request, including any all-time rechecks.
// Never label a result or timestamp from the other scope as current.
function changeStatsScope(value: string | number | boolean) {
  if ((value !== 'recent' && value !== 'all') || value === statsScope.value) return
  statsController?.abort()
  statsController = null
  statsScope.value = value
  usageStats.value = null
  statsAsOf.value = null
  statsStale.value = false
  statsPending.value = false
  previousAverage.value = undefined
  void loadStats(buildParams(rangeSelection.value))
}

// Hidden pages do no work. On return, coalesce any missed intervals into
// one check and let the server arbitrate across tabs and replicas.
const hour = 60 * 60_000
const snapshotFollowUp = 195_000
let statsTimer: ReturnType<typeof setTimeout> | undefined
let nextHourlyRead = 0
let pendingStatsCheck: 'read' | 'collect' | undefined

function stopStatsClock() {
  clearTimeout(statsTimer)
  nextHourlyRead = 0
  pendingStatsCheck = undefined
}

function checkActiveStats() {
  if (!nextHourlyRead || document.hidden || !pageCurrent() || accessDenied.value || setupRequired.value) return
  // The elapsed timer stays due even if the wall clock moved backwards.
  // On visibility changes a missed hour supersedes a pending collection.
  const mode = Date.now() >= nextHourlyRead ? 'read' : pendingStatsCheck
  if (mode) void loadStats(buildParams(rangeSelection.value), mode)
}

function scheduleStatsCheck(collect: boolean, hourlyRead: number) {
  nextHourlyRead = hourlyRead
  const delay = Math.min(hour, Math.max(0, hourlyRead - Date.now()))
  // One follow-up after the bounded background job, never a polling loop.
  const followUp = collect && delay > snapshotFollowUp
  statsTimer = setTimeout(() => {
    pendingStatsCheck = followUp ? 'collect' : 'read'
    checkActiveStats()
  }, followUp ? snapshotFollowUp : delay)
}

// Date range changes leave this independent read alone.
async function loadStats(params: UserUsageDashboardParams, mode: 'read' | 'manual' | 'collect' = 'read') {
  if (statsController || !pageCurrent() || props.memberRoute) return
  const hourlyRead = nextHourlyRead
  stopStatsClock()
  const refreshAfter = mode === 'manual' && statsScope.value === 'all'
    ? previousAverage.value?.as_of ?? statsAsOf.value ?? undefined
    : undefined
  let collect = false
  const controller = new AbortController()
  statsController = controller
  statsLoading.value = true
  statsError.value = ''
  try {
    const { data } = (await getUserUsageStats(params, controller.signal, (previous) => {
      if (controller.signal.aborted || !pageCurrent()) return
      statsPending.value = true
      if (previous && previous.as_of !== statsAsOf.value) {
        // A newer preview may arrive from a peer. Don't pair its timestamp
        // with rates or an average from the previous generation on failure.
        previousAverage.value = previous
        usageStats.value = null
        statsAsOf.value = null
      }
    }, statsScope.value, refreshAfter)).data
    if (controller.signal.aborted || !pageCurrent()) return
    if (data?.available && (data.snapshot || data.stats)) {
      usageStats.value = data.snapshot ?? data.stats
      statsAsOf.value = data.snapshot?.as_of ?? data.as_of ?? null
      statsStale.value = data.cache_status === 'stale'
      previousAverage.value = undefined
      if (mode !== 'collect' && data.snapshot) {
        collect = Date.parse(data.snapshot.rates_as_of) - Date.parse(data.snapshot.as_of) >= 5 * 60_000
      }
    } else {
      if (data?.error === 'not_configured' || data?.error === 'unsupported') {
        usageStats.value = null
        statsAsOf.value = null
        previousAverage.value = undefined
      }
      statsError.value = data?.error || 'unavailable'
    }
  } catch (error) {
    if (!controller.signal.aborted && pageCurrent() && !handleDeniedRead(error)) statsError.value = 'unavailable'
  } finally {
    if (statsController === controller) {
      statsController = null
      statsLoading.value = false
      statsPending.value = false
      if (!controller.signal.aborted && pageCurrent() && !accessDenied.value && !setupRequired.value) {
        scheduleStatsCheck(collect, mode === 'collect' ? hourlyRead : Date.now() + hour)
      }
    }
  }
}

function refreshSnapshot() {
  if (props.memberRoute || usageLoading.value || accessDenied.value) return
  const selection = rangeSelection.value
  if (buildParams(selection).timezone !== snapshotTimezone) return loadDashboard()
  return loadPersonalSnapshot(requestGeneration, selection)
}

async function loadPersonalSnapshot(generation: number, requestedRange: UsageRangeSelection) {
  const params = buildParams(requestedRange)
  const controller = new AbortController()
  usageController = controller
  usageLoading.value = true
  usageErrorKind.value = ''
  try {
    const response = await getUserUsageDashboard(params, controller.signal)
    if (generation !== requestGeneration || controller.signal.aborted || !pageCurrent()) return
    const next = response.data.data
    if (!next) throw new Error('Missing usage snapshot')
    snapshot.value = next
    snapshotSelection.value = requestedRange
    snapshotTimezone = params.timezone
    hasLoadedUsage.value = next.configured
    if (!next.configured) clearPersonalReads()
  } catch (error) {
    if (generation !== requestGeneration || isCanceled(error, controller.signal)) return
    if (!handleDeniedRead(error)) handleUsageFailure(error, requestedRange)
  } finally {
    if (usageController === controller) {
      usageController = null
      usageLoading.value = false
    }
  }
}

async function loadPersonalDashboard(generation: number, requestedRange: UsageRangeSelection, keepStats: boolean) {
  const params = buildParams(requestedRange)
  if (snapshotSelection.value.startDate !== requestedRange.startDate
    || snapshotSelection.value.endDate !== requestedRange.endDate || params.timezone !== snapshotTimezone) {
    snapshot.value = null
    kiroUsage.value = null
  }
  const nextQuotaController = new AbortController()
  const nextKiroController = new AbortController()
  quotaController = nextQuotaController
  kiroController = nextKiroController
  quotaLoading.value = true
  personalQuotas.value = null
  kiroLoading.value = true
  selectedSubjectSubscriptions.value = []
  const usageTask = loadPersonalSnapshot(generation, requestedRange)

  const quotaTask = getUserUsageGroupQuotas(params, nextQuotaController.signal)
    .then((response) => {
      if (generation !== requestGeneration || nextQuotaController.signal.aborted || !pageCurrent()) return
      personalQuotas.value = response.data.data?.group_quotas ?? null
    })
    .catch((error: any) => {
      if (generation !== requestGeneration || isCanceled(error, nextQuotaController.signal)) return
      if (handleDeniedRead(error)) return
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
      if (!handleDeniedRead(error)) kiroUsage.value = null
    })
    .finally(() => {
      if (generation === requestGeneration) kiroLoading.value = false
    })

  // A chart change preserves the chosen scope, including a history read.
  // If access was previously lost there is no response state to keep.
  const preserveStats = keepStats && (usageStats.value || statsError.value || statsController)
  const statsTask = preserveStats ? undefined : loadStats(params)
  await Promise.allSettled([usageTask, quotaTask, kiroTask, statsTask, loadPool(params)])
}

async function handleMultiplierConfirm(event: { subjectUserId: number; groupID: string; payload: UpdateTeamUsageRateMultiplierRequest }) {
  await updateTeamUsageRateMultiplier(event.subjectUserId, event.groupID, event.payload)
  // The session and even the route ID may match again after leaving and
  // reopening this member. Only the original mounted view owns the refresh.
  if (disposed || !pageCurrent() || routeSubjectUserID() !== event.subjectUserId
    || memberRouteSubject.value?.user_id !== event.subjectUserId) return
  // A confirmed write invalidates the old multiplier, unlike a date change.
  selectedSubjectSubscriptions.value = []
  await loadDashboard()
}

onMounted(() => {
  if (props.initialSnapshot) {
    snapshotSelection.value = rangeSelection.value
    return
  }
  if (!props.memberRoute) document.addEventListener('visibilitychange', checkActiveStats)
  void loadDashboard()
})

onBeforeUnmount(() => {
  disposed = true
  document.removeEventListener('visibilitychange', checkActiveStats)
  stopStatsClock()
  requestGeneration++
  abortRangeRequests()
  statsController?.abort()
})
</script>
