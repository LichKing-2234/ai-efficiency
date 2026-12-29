<script setup lang="ts">
import { computed, defineAsyncComponent, inject, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
// Loaded on demand: the organization-account console is only relevant to
// representatives and managers, and keeping it out of the route chunk protects
// the usage bundle budget.
const TeamAccountSection = defineAsyncComponent(() => import('@/components/team-accounts/TeamAccountSection.vue'))
import TeamOverviewMemberTable from '@/components/team-usage/TeamOverviewMemberTable.vue'
import { getTeamUsageCredits, getTeamUsageMembers, getTeamUsageSummary, getTeamUsageTrend } from '@/api/teamUsage'
import { teamAccess, useTeamSession } from '@/composables/useTeamSession'
import { isRepresentativeDenied } from '@/utils/teamAccounts'
import { useTeamUsageOrganization } from '@/composables/useTeamUsageOrganization'
import { useI18n } from '@/i18n'
import { formatUsagePair } from '@/utils/formatters'
import UsagePairInfo from '@/components/usage/UsagePairInfo.vue'
import UsageReadStatus from '@/components/usage/UsageReadStatus.vue'
import { usageReadMessages } from '@/locales/usageRead'
import { createFeatureTranslator } from '@/utils/featureI18n'
import UsageRangePicker from '@/components/usage/UsageRangePicker.vue'
import { presetSelection, rangeGranularity } from '@/utils/usageRange'
import type { UsageRangeSelection } from '@/utils/usageRange'
import { readUsageWindowPreference, writeUsageWindowPreference } from '@/utils/usageWindowPreference'
import type { TeamCredits, TeamOverviewMember, TeamUsageMembersResponse, TeamUsageOverviewParams, TeamUsageSummaryResponse, TeamUsageTrendResponse } from '@/types'

const props = withDefaults(defineProps<{
  mode?: 'representative' | 'accounts'
}>(), { mode: 'representative' })

const TeamOverviewMemberTrendChart = defineAsyncComponent(
  () => import('@/components/team-usage/TeamOverviewMemberTrendChart.vue'),
)

const { locale, t: baseT } = useI18n()
const t = createFeatureTranslator(locale, baseT, 'usageRead.', usageReadMessages)
const router = useRouter()
const access = inject(teamAccess, null)
const session = useTeamSession()
const generation = session.generation.value
const currentSession = () => session.current(generation)
const summary = ref<TeamUsageSummaryResponse | null>(null)
const teamCredits = ref<TeamCredits | null>(null)
const creditsLoading = ref(false)
const trend = ref<TeamUsageTrendResponse | null>(null)
const membersPage = ref<TeamUsageMembersResponse | null>(null)
const summaryLoading = ref(false)
const trendLoading = ref(false)
const membersLoading = ref(false)
const scopeDenied = ref(false)
const summaryError = ref(false)
const trendError = ref(false)
const creditsError = ref(false)
const membersError = ref<{ cursor: string | null; page: number } | null>(null)
const hasFailedReads = computed(() => summaryError.value || trendError.value || creditsError.value || membersError.value != null)
const rangeSelection = ref<UsageRangeSelection>(presetSelection(readUsageWindowPreference()))
// The five reads and subsequent branch pages share a date window. A
// same-window retry must leave the other sections running.
let windowReads: AbortController | undefined
let summaryRequestSeq = 0
let creditsRequestSeq = 0
let trendRequestSeq = 0
let membersRequestSeq = 0
const memberPageCursors = ref<Array<string | null>>([null])
const memberPageIndex = ref(0)
let memberPageParams: TeamUsageOverviewParams | null = null
const {
  branches: organizationBranches,
  rootBranch: organizationRoot,
  invalidatedDepartmentIds: organizationInvalidatedDepartmentIds,
  resetVersion: organizationResetVersion,
  branchFor: organizationBranchFor,
  clear: clearOrganization,
  reset: resetOrganization,
  ensureBranch: ensureOrganizationBranch,
  loadMoreDepartments: loadMoreOrganizationDepartments,
  loadMoreMembers: loadMoreOrganizationMembers,
  retryBranch: retryOrganizationBranch,
  refreshBranch: refreshOrganizationBranch,
} = useTeamUsageOrganization(checkAccessDenied, currentSession)

// Credits is an optional add-on that fans out to kiro2cc: keep it out of the
// page-level loading state so a slow credit read cannot dim or block the
// summary/trend/members sections.
const loading = computed(() => summaryLoading.value || membersLoading.value)

const creditsByUser = computed(() => {
  const map: Record<number, TeamCredits['users'][number]> = {}
  for (const user of teamCredits.value?.users ?? []) {
    // Keep members whose read failed or who have no kiro key: the table shows
    // the reason instead of a bare placeholder.
    map[user.user_id] = user
  }
  return map
})

const creditsByDepartment = computed(() => {
  const map: Record<string, number> = {}
  for (const department of teamCredits.value?.departments ?? []) {
    map[department.department_external_id] = department.credits
  }
  return map
})

const creditGroups = computed(() => (teamCredits.value?.departments ?? [])
  .filter((department) => department.root === true)
  .sort((a, b) => b.credits - a.credits))

const creditTeamByDay = computed(() => teamCredits.value?.by_day ?? [])

const creditTrendUsers = computed(() => (teamCredits.value?.users ?? [])
  .filter((user) => user.key_found)
  .map((user) => ({
    ...user,
    display_name: membersPage.value?.items.find((member) => member.user_id === user.user_id)?.display_name,
  })))

// Credits fan out per member; when some members do not report, the total is a
// lower bound and must say so instead of reading as the team total.
const creditsCoverage = computed(() => {
  const credits = teamCredits.value
  if (!credits) return null
  const requested = credits.requested_users ?? 0
  const counted = credits.counted_users ?? 0
  if (requested <= 0) return null
  // A truncated value is already marked per member (>=), so the coverage note
  // is only about members that did not report at all.
  if (counted >= requested) return null
  return { requested, counted }
})

const rangeCredits = computed(() => {
  if (!teamCredits.value?.available || (teamCredits.value.key_count ?? 0) === 0) return null
  return teamCredits.value.credits
})

const scopeTooLarge = computed(() => {
  return summary.value?.summary.unavailable_reason === 'scope_too_large'
    || trend.value?.top_member_trend.unavailable_reason === 'scope_too_large'
    || trend.value?.department_trend.unavailable_reason === 'scope_too_large'
})

const summaryPartiallyUnavailable = computed(() => {
  return summary.value?.summary.unavailable === true
    && summary.value.summary.unavailable_reason !== 'scope_too_large'
})

// A successful HTTP request can still report a degraded Relay range. Do not
// treat a directory-only member without a Relay identity as a failed read.
function missingMappedCost(member: TeamOverviewMember) {
  return member.relay_user_id != null && member.range_cost_unavailable === true
}

const trendPartiallyUnavailable = computed(() => {
  const data = trend.value
  return data != null && [data.top_member_trend, data.department_trend].some(
    (part) => part.unavailable && part.unavailable_reason === 'provider_error',
  )
})
const membersPartiallyUnavailable = computed(() => membersPage.value?.items.some(missingMappedCost) === true)
const organizationPartiallyUnavailable = computed(() => Object.values(organizationBranches.value).some(
  (branch) => branch.departments.some((row) => row.range_cost_unavailable) || branch.members.some(missingMappedCost),
))
// Use the summary warning when possible and a single common warning otherwise.
const showReadError = computed(() => hasFailedReads.value || (!summaryPartiallyUnavailable.value && (
  trendPartiallyUnavailable.value || membersPartiallyUnavailable.value || organizationPartiallyUnavailable.value
)))

const onlyTrendUnavailable = computed(() =>
  (trendError.value || trendPartiallyUnavailable.value)
  && !summaryError.value && !summaryPartiallyUnavailable.value
  && !membersError.value && !membersPartiallyUnavailable.value && !creditsError.value
  && !organizationPartiallyUnavailable.value && !organizationRoot.value?.error,
)

async function loadSummary(params: TeamUsageOverviewParams) {
  if (!currentSession()) return
  const requestSeq = ++summaryRequestSeq
  summaryLoading.value = true
  summaryError.value = false
  try {
    const response = await getTeamUsageSummary(params, () => currentSession() && requestSeq === summaryRequestSeq, windowReads?.signal)
    if (!currentSession() || requestSeq !== summaryRequestSeq) return
    if (!response.data.data) throw new Error('Missing team summary')
    summary.value = response.data.data
  } catch (error) {
    if (!currentSession() || requestSeq !== summaryRequestSeq) return
    if (checkAccessDenied(error)) return
    summaryError.value = true
  } finally {
    if (requestSeq === summaryRequestSeq) {
      summaryLoading.value = false
    }
  }
}

async function loadCredits(params: TeamUsageOverviewParams) {
  if (!currentSession()) return
  const requestSeq = ++creditsRequestSeq
  creditsLoading.value = true
  creditsError.value = false
  try {
    const response = await getTeamUsageCredits({
      start_date: params.start_date,
      end_date: params.end_date,
      granularity: params.granularity,
      timezone: params.timezone,
    } as TeamUsageOverviewParams, () => currentSession() && requestSeq === creditsRequestSeq, windowReads?.signal)
    if (!currentSession() || requestSeq !== creditsRequestSeq) return
    teamCredits.value = response.data.data ?? null
  } catch (error) {
    if (!currentSession() || requestSeq !== creditsRequestSeq || checkAccessDenied(error, 'credits')) return
    creditsError.value = true
  } finally {
    if (requestSeq === creditsRequestSeq) creditsLoading.value = false
  }
}

async function loadTrend(params: TeamUsageOverviewParams) {
  if (!currentSession()) return
  const requestSeq = ++trendRequestSeq
  trendLoading.value = true
  trendError.value = false
  try {
    const response = await getTeamUsageTrend(params, () => currentSession() && requestSeq === trendRequestSeq, windowReads?.signal)
    if (!currentSession() || requestSeq !== trendRequestSeq) return
    if (!response.data.data) throw new Error('Missing team trend')
    trend.value = response.data.data
  } catch (error) {
    if (!currentSession() || requestSeq !== trendRequestSeq) return
    if (checkAccessDenied(error)) return
    trendError.value = true
  } finally {
    if (requestSeq === trendRequestSeq) {
      trendLoading.value = false
    }
  }
}

async function loadMembers(
  params: TeamUsageOverviewParams,
  cursor: string | null,
  targetPageIndex: number,
  recoverSnapshot = true,
): Promise<void> {
  if (!currentSession()) return
  const requestSeq = ++membersRequestSeq
  membersLoading.value = true
  membersError.value = null
  try {
    const response = await getTeamUsageMembers({
      ...params,
      cursor: cursor ?? undefined,
      limit: 50,
    }, () => currentSession() && requestSeq === membersRequestSeq, windowReads?.signal)
    if (!currentSession() || requestSeq !== membersRequestSeq) return
    if (!response.data.data) throw new Error('Missing team members')
    membersPage.value = response.data.data
    memberPageIndex.value = targetPageIndex
    const cursors = memberPageCursors.value.slice(0, targetPageIndex + 1)
    cursors[targetPageIndex] = cursor
    memberPageCursors.value = cursors
  } catch (error) {
    if (!currentSession() || requestSeq !== membersRequestSeq) return
    if (recoverSnapshot && cursor != null && isSnapshotExpired(error)) {
      resetMemberPagination()
      return loadMembers(params, null, 0, false)
    }
    if (checkAccessDenied(error)) return
    membersError.value = { cursor, page: targetPageIndex }
  } finally {
    if (requestSeq === membersRequestSeq) {
      membersLoading.value = false
    }
  }
}

const statusPanel = ref<HTMLElement | null>(null)
const pinRefresh = ref(false)
let panelObserver: IntersectionObserver | undefined
const failedBranches = computed(() => Object.values(organizationBranches.value).filter(branch =>
  branch.error || branch.departments.some(row => row.range_cost_unavailable) || branch.members.some(missingMappedCost),
))
const organizationBusy = computed(() => Object.values(organizationBranches.value).some(
  branch => branch.loading || branch.departmentLoading || branch.memberLoading,
))
const anyPending = computed(() => loading.value || trendLoading.value || creditsLoading.value || organizationBusy.value)
const failedCount = computed(() => [
  summaryError.value || summaryPartiallyUnavailable.value,
  trendError.value || trendPartiallyUnavailable.value,
  membersError.value || membersPartiallyUnavailable.value,
  creditsError.value,
  failedBranches.value.length > 0,
].filter(Boolean).length)

function refreshSummary() {
  if (memberPageParams && !summaryLoading.value) void loadSummary(memberPageParams)
}

function refreshTrend() {
  if (memberPageParams && !trendLoading.value) void loadTrend(memberPageParams)
}

function refreshCredits() {
  if (memberPageParams && !creditsLoading.value) void loadCredits(memberPageParams)
}

function refreshMembers() {
  if (!memberPageParams || membersLoading.value) return
  const page = membersError.value?.page ?? memberPageIndex.value
  const cursor = membersError.value ? membersError.value.cursor : memberPageCursors.value[page] ?? null
  void loadMembers(memberPageParams, cursor, page)
}

// Re-read loaded branches in order. A missing child after a parent refresh
// and a change of dates or access both invalidate older branch requests.
async function refreshOrganization(failedOnly: boolean) {
  const params = memberPageParams
  if (!params) return
  const branches = failedOnly ? failedBranches.value : Object.values(organizationBranches.value)
  for (const branch of branches) {
    if (!currentSession() || memberPageParams !== params) return
    const current = branch.parentID === null ? organizationRoot.value : organizationBranchFor(branch.parentID)
    if (current?.requestSequence !== branch.requestSequence) continue
    if (failedOnly && branch.error) await retryOrganizationBranch(branch.parentID)
    else await refreshOrganizationBranch(branch.parentID)
  }
}

function retryFailedReads() {
  if (summaryError.value || summaryPartiallyUnavailable.value) refreshSummary()
  if (trendError.value || trendPartiallyUnavailable.value) refreshTrend()
  if (creditsError.value) refreshCredits()
  if (membersError.value || membersPartiallyUnavailable.value) refreshMembers()
  void refreshOrganization(true)
}

function refreshAll() {
  if (!memberPageParams || anyPending.value || scopeDenied.value) return
  if (memberPageParams.timezone !== Intl.DateTimeFormat().resolvedOptions().timeZone) {
    loadOverview()
    return
  }
  refreshSummary()
  refreshTrend()
  refreshCredits()
  refreshMembers()
  void refreshOrganization(false)
}

function showStatus() {
  statusPanel.value?.focus({ preventScroll: true })
  statusPanel.value?.scrollIntoView({ block: 'start' })
}

function clearOverview() {
  windowReads?.abort()
  summary.value = null
  trend.value = null
  membersPage.value = null
  teamCredits.value = null
}

function loadOverview() {
  if (!currentSession()) return
  scopeDenied.value = false
  const params = buildOverviewParams(rangeSelection.value)
  // Independent responses can arrive in either order. Only keep the previous
  // values on a refresh of the same window, never across a window change.
  if (memberPageParams && memberPageParams.start_date === params.start_date
    && memberPageParams.end_date === params.end_date && memberPageParams.timezone === params.timezone) {
    refreshAll()
    return
  }
  clearOverview()
  windowReads = new AbortController()
  resetMemberPagination()
  memberPageParams = { ...params }
  void loadSummary(params)
  void loadCredits(params)
  void loadTrend(params)
  void loadMembers(params, null, 0)
  resetOrganization({ params, signal: windowReads.signal })
}

function resetMemberPagination() {
  memberPageCursors.value = [null]
  memberPageIndex.value = 0
}

function loadNextMemberPage() {
  const cursor = membersPage.value?.next_cursor
  if (!cursor || membersLoading.value || memberPageParams == null) return
  void loadMembers(memberPageParams, cursor, memberPageIndex.value + 1)
}

function loadPreviousMemberPage() {
  if (memberPageIndex.value <= 0 || membersLoading.value || memberPageParams == null) return
  const targetPageIndex = memberPageIndex.value - 1
  const cursor = memberPageCursors.value[targetPageIndex] ?? null
  void loadMembers(memberPageParams, cursor, targetPageIndex)
}

function checkAccessDenied(error: unknown, source: 'overview' | 'credits' = 'overview') {
  const status = (error as { response?: { status?: number } })?.response?.status
  if (status !== 401 && status !== 403) return false
  if (isRepresentativeDenied(error, source)) {
    access?.revokeRepresentative()
  }
  // Revocation takes precedence over any earlier successful or pending read.
  scopeDenied.value = true
  summaryRequestSeq++
  trendRequestSeq++
  membersRequestSeq++
  creditsRequestSeq++
  summaryLoading.value = trendLoading.value = membersLoading.value = creditsLoading.value = false
  clearOverview()
  clearOrganization()
  resetMemberPagination()
  membersError.value = null
  memberPageParams = null
  return true
}

function isSnapshotExpired(error: unknown) {
  if (typeof error !== 'object' || error == null) return false
  const response = (error as { response?: { status?: number; data?: { message?: string } } }).response
  return response?.status === 409 && response.data?.message === 'snapshot_expired'
}

function buildOverviewParams(selection: UsageRangeSelection): TeamUsageOverviewParams {
  return {
    start_date: selection.startDate,
    end_date: selection.endDate,
    granularity: rangeGranularity(selection),
    timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
  }
}

function handleRangeSelection(selection: UsageRangeSelection) {
  rangeSelection.value = selection
  if (selection.range !== 'custom') writeUsageWindowPreference(selection.range)
  if (props.mode === 'representative') loadOverview()
}

function formatSummaryCost(value: number | null | undefined, unitLabel: string) {
  if (value == null) return '-'
  return `${value.toFixed(2)} ${unitLabel}`
}

function openMember(userID: number) {
  if (!currentSession()) return
  void router.push({ name: 'UsageMember', params: { user_id: String(userID) } })
}

watch(statusPanel, panel => {
  panelObserver?.disconnect()
  pinRefresh.value = false
  if (!panel || typeof IntersectionObserver === 'undefined') return
  panelObserver = new IntersectionObserver(([entry]) => {
    if (entry?.target === statusPanel.value) pinRefresh.value = entry.boundingClientRect.bottom <= 56
  }, { rootMargin: '-56px 0px 0px 0px' })
  panelObserver.observe(panel)
}, { flush: 'post' })

onBeforeUnmount(() => {
  windowReads?.abort()
  panelObserver?.disconnect()
  memberPageParams = null
  clearOrganization()
})

onMounted(() => {
  if (props.mode === 'representative') loadOverview()
})
</script>

<template>
  <div class="space-y-4">
      <TeamAccountSection />

      <div v-if="props.mode !== 'accounts'" class="flex flex-wrap items-center justify-between gap-3">
        <UsageRangePicker :model-value="rangeSelection" @update:model-value="handleRangeSelection" />
        <ElButton v-if="!scopeDenied" type="primary" data-testid="team-refresh-all"
          class="!ml-0 w-full sm:w-auto" :disabled="anyPending" :loading="anyPending" @click="refreshAll">
          {{ t('usageRead.teamRefresh') }}
        </ElButton>
      </div>

      <Teleport v-if="pinRefresh && !scopeDenied" to="body">
        <section data-testid="team-quick-actions" class="fixed inset-x-0 top-14 z-20 flex items-center justify-between gap-2 border-b border-slate-200 bg-white px-3 py-2 shadow-sm md:hidden">
          <ElButton text class="min-w-0 !px-0" @click="showStatus">
            <span class="flex flex-col items-start gap-1 text-xs">
              <span :class="failedCount ? 'text-amber-700' : 'text-blue-700'">
                {{ anyPending ? t('usageRead.progress') : failedCount ? t('usageRead.failedCount', { count: failedCount }) : t('usageRead.teamUpdated') }}
              </span>
              <span class="text-slate-500">{{ rangeSelection.startDate.slice(5) }} – {{ rangeSelection.endDate.slice(5) }}</span>
            </span>
          </ElButton>
          <ElButton type="primary" class="!ml-0" :disabled="anyPending" data-testid="team-quick-refresh" @click="refreshAll">
            {{ t('usageRead.teamRefresh') }}
          </ElButton>
        </section>
      </Teleport>

      <ElAlert
        v-if="props.mode === 'representative' && scopeDenied"
        type="info"
        :closable="false"
        show-icon
        :title="t('teamUsage.noScope')"
      />

      <div
        v-else-if="props.mode === 'representative'"
        data-testid="team-overview-content"
        :aria-busy="loading ? 'true' : 'false'"
        class="space-y-4 opacity-100"
      >
        <section ref="statusPanel" tabindex="-1" data-testid="team-read-status"
          class="scroll-mt-32 divide-y divide-slate-100 rounded-lg border border-gray-200 bg-white px-3 py-1 outline-none sm:px-4">
          <div class="flex flex-wrap items-center justify-between gap-2 py-2 text-xs text-slate-500">
            <span>{{ t('usageRead.window', { start: rangeSelection.startDate, end: rangeSelection.endDate }) }}</span>
            <span v-if="loading && (summary || trend || membersPage)" data-testid="team-overview-refreshing">
              {{ t('teamUsage.updating') }}
            </span>
            <span v-else-if="anyPending">{{ t('usageRead.progress') }}</span>
          </div>
          <UsageReadStatus data-testid="team-summary-status" :label="t('usageRead.summary')"
            :pending="summaryLoading" :failed="summaryError" :retained="!!summary" :partial="summaryPartiallyUnavailable"
            :stale="summary?.cache_status === 'stale'" :as-of="summary?.as_of"
            :action="summaryError || summaryPartiallyUnavailable ? t('usageRead.retrySummary') : t('usageRead.refreshSummary')"
            @refresh="refreshSummary" />
          <UsageReadStatus data-testid="team-trend-status" :label="t('usageRead.trend')"
            :pending="trendLoading" :failed="trendError" :retained="!!trend" :partial="trendPartiallyUnavailable"
            :stale="trend?.cache_status === 'stale'" :as-of="trend?.as_of"
            :action="trendError || trendPartiallyUnavailable ? t('usageRead.retryTrend') : t('usageRead.refreshTrend')"
            @refresh="refreshTrend" />
          <UsageReadStatus data-testid="team-members-status" :label="t('usageRead.members')"
            :pending="membersLoading" :failed="!!membersError" :retained="!!membersPage" :partial="membersPartiallyUnavailable"
            :stale="membersPage?.cache_status === 'stale'" :as-of="membersPage?.as_of"
            :action="membersError || membersPartiallyUnavailable ? t('usageRead.retryMembers') : t('usageRead.refreshMembers')"
            @refresh="refreshMembers" />
          <div v-if="creditsError || failedBranches.length" class="flex flex-wrap gap-x-3 py-1">
            <ElButton v-if="creditsError" data-testid="team-retry-credits" text type="primary"
              :disabled="creditsLoading" @click="refreshCredits">{{ t('usageRead.retryCredits') }}</ElButton>
            <ElButton v-if="failedBranches.length" data-testid="team-retry-organization" text type="primary"
              class="!ml-0" :disabled="organizationBusy" @click="refreshOrganization(true)">{{ t('usageRead.retryOrg') }}</ElButton>
          </div>
        </section>

        <ElAlert v-if="showReadError" type="warning" :closable="false" show-icon
          data-testid="team-overview-error"
          :title="onlyTrendUnavailable ? t('teamUsage.trendUnavailable') : t('teamUsage.unavailable')">
          <div class="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span v-if="summaryError || summaryPartiallyUnavailable" data-testid="team-overview-summary-error">{{ t('settings.summary') }}</span>
            <span v-if="trendError || trendPartiallyUnavailable" data-testid="team-overview-trend-error">{{ t('teamUsage.topMembers') }}</span>
            <span v-if="membersError || membersPartiallyUnavailable" data-testid="team-overview-members-error">{{ t('teamUsage.memberTable') }}</span>
            <span v-if="creditsError">{{ t('usageDashboard.kiroCreditsColumn') }}</span>
            <span v-if="organizationPartiallyUnavailable || (organizationRoot?.error && !organizationRoot.loaded)">{{ t('teamUsage.organizationView') }}</span>
            <ElButton data-testid="team-overview-retry" type="primary" @click="retryFailedReads">
              {{ t('usageRead.retryFailed') }}
            </ElButton>
          </div>
        </ElAlert>

        <ElAlert
          v-if="summaryLoading && !summary"
          data-testid="team-overview-summary-loading"
          type="info"
          :closable="false"
          :title="t('settings.loading')"
        />
        <div v-else-if="summary" data-testid="team-overview-summary" class="space-y-3">
          <ElAlert
            v-if="summary.cache_status === 'stale'"
            data-testid="team-summary-stale-marker"
            type="warning"
            :closable="false"
            show-icon
            :title="t('usageDashboard.staleSnapshot')"
          />

          <section data-testid="team-overview-metrics" class="grid grid-cols-2 gap-3 xl:grid-cols-4">
            <div class="min-w-0 rounded-lg border border-slate-200 bg-white p-3 shadow-sm sm:p-4">
              <div class="text-xs font-medium text-slate-500">{{ t('teamUsage.scopedMembers') }}</div>
              <div class="mt-1 text-base font-semibold tabular-nums text-slate-950 [overflow-wrap:anywhere] sm:text-xl">
                {{ summary.summary.member_count.toLocaleString() }}
              </div>
            </div>
            <div class="min-w-0 rounded-lg border border-slate-200 bg-white p-3 shadow-sm sm:p-4">
              <div class="text-xs font-medium text-slate-500">{{ t('teamUsage.relayMembers') }}</div>
              <div class="mt-1 text-base font-semibold tabular-nums text-slate-950 [overflow-wrap:anywhere] sm:text-xl">
                {{ summary.summary.relay_member_count.toLocaleString() }}
              </div>
            </div>
            <div class="min-w-0 rounded-lg border border-slate-200 bg-white p-3 shadow-sm sm:p-4">
              <div class="text-xs font-medium text-slate-500">{{ t('teamUsage.rangeActualCost') }}</div>
              <div class="mt-1 text-base font-semibold tabular-nums text-slate-950 [overflow-wrap:anywhere] sm:text-xl">
                {{ formatSummaryCost(summary.summary.range_actual_cost, summary.summary.unit_label) }}
              </div>
            </div>
            <div class="min-w-0 rounded-lg border border-slate-200 bg-white p-3 shadow-sm sm:p-4">
              <div class="text-xs font-medium text-slate-500">{{ t('teamUsage.rangeTokenCredits') }}<UsagePairInfo /></div>
              <div class="mt-1 text-base font-semibold tabular-nums text-slate-950 [overflow-wrap:anywhere] sm:text-xl">
                {{ formatUsagePair(summary.summary.range_total_tokens, rangeCredits) }}
              </div>
            </div>
          </section>

          <ElAlert
            v-if="scopeTooLarge"
            type="warning"
            :closable="false"
            show-icon
            :title="t('teamUsage.scopeTooLarge')"
          />
          <ElAlert
            v-else-if="summaryPartiallyUnavailable && !showReadError"
            type="warning"
            :closable="false"
            show-icon
            :title="t('teamUsage.summaryUnavailable')"
          >
            <ElButton data-testid="team-overview-retry" type="primary" :loading="summaryLoading" @click="retryFailedReads">
              {{ t('pagination.retry') }}
            </ElButton>
          </ElAlert>
        </div>

        <section v-if="!summary && rangeCredits != null" class="rounded-lg border border-slate-200 bg-white p-4 shadow-sm">
          <div class="text-xs font-medium text-slate-500">{{ t('teamUsage.rangeTokenCreditsUsage') }}<UsagePairInfo /></div>
          <div class="mt-1 text-xl font-semibold tabular-nums text-slate-950">{{ formatUsagePair(null, rangeCredits) }}</div>
        </section>
        <ElAlert
          v-if="creditsCoverage"
          data-testid="team-credits-coverage"
          type="warning"
          :closable="false"
          show-icon
          :title="t('teamUsage.creditsCoverage', creditsCoverage)"
        />

        <ElAlert
          v-if="trendLoading && !trend"
          data-testid="team-overview-trend-loading"
          type="info"
          :closable="false"
          :title="t('settings.loading')"
        />
        <div v-else-if="trend" data-testid="team-overview-trend" class="space-y-3">
          <ElAlert
            v-if="trend.cache_status === 'stale'"
            data-testid="team-trend-stale-marker"
            type="warning"
            :closable="false"
            show-icon
            :title="t('usageDashboard.staleSnapshot')"
          />
          <TeamOverviewMemberTrendChart
            :state="trend.top_member_trend"
            :unavailable-reported="trendPartiallyUnavailable"
            :department-trend="trend.department_trend"
            :window="trend.window"
            :tokens-total="summary?.summary.range_total_tokens ?? null"
            :credits-total="rangeCredits"
            :credits-users="creditTrendUsers"
            :credits-groups="creditGroups"
            :credits-team-by-day="creditTeamByDay"
          />
        </div>

        <div v-if="membersError || failedBranches.length" class="flex flex-wrap gap-2">
          <ElButton v-if="membersError" data-testid="team-local-retry-members" :disabled="membersLoading"
            @click="refreshMembers">{{ t('usageRead.retryMembers') }}</ElButton>
          <ElButton v-if="failedBranches.length" data-testid="team-local-retry-organization"
            :disabled="organizationBusy" @click="refreshOrganization(true)">{{ t('usageRead.retryOrg') }}</ElButton>
        </div>
        <ElAlert
          v-if="membersPage?.cache_status === 'stale'"
          data-testid="team-members-stale-marker"
          type="warning"
          :closable="false"
          show-icon
          :title="t('usageDashboard.staleSnapshot')"
        />
        <TeamOverviewMemberTable
          v-if="membersLoading || membersPage || (organizationRoot && (!membersError || organizationRoot.loaded))"
          :members="membersPage?.items ?? []"
          :organization-root="organizationRoot"
          :organization-branches="organizationBranches"
          :organization-invalidated-department-ids="organizationInvalidatedDepartmentIds"
          :organization-reset-version="organizationResetVersion"
          :organization-branch-for="organizationBranchFor"
          :member-loading="membersLoading"
          :credits-by-user="creditsByUser"
          :credits-by-department="creditsByDepartment"
          :member-total-count="membersPage?.total_count ?? 0"
          :has-previous-page="memberPageIndex > 0"
          :has-next-page="Boolean(membersPage?.next_cursor)"
          @open-member="openMember"
          @previous-page="loadPreviousMemberPage"
          @next-page="loadNextMemberPage"
          @expand-department="ensureOrganizationBranch"
          @load-more-departments="loadMoreOrganizationDepartments"
          @load-more-members="loadMoreOrganizationMembers"
          @retry-organization-branch="retryOrganizationBranch"
        />
      </div>
  </div>
</template>
