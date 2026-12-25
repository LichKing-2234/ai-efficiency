<script setup lang="ts">
import { computed, defineAsyncComponent, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
// Loaded on demand: the organization-account console is only relevant to
// representatives and managers, and keeping it out of the route chunk protects
// the usage bundle budget.
const TeamAccountSection = defineAsyncComponent(() => import('@/components/team-accounts/TeamAccountSection.vue'))
import TeamOverviewMemberTable from '@/components/team-usage/TeamOverviewMemberTable.vue'
import { getTeamUsageCredits, getTeamUsageMembers, getTeamUsageSummary, getTeamUsageTrend } from '@/api/teamUsage'
import { useTeamUsageOrganization } from '@/composables/useTeamUsageOrganization'
import { useI18n } from '@/i18n'
import { formatUsagePair } from '@/utils/formatters'
import UsagePairInfo from '@/components/usage/UsagePairInfo.vue'
import UsageRangePicker from '@/components/usage/UsageRangePicker.vue'
import { presetSelection, rangeGranularity } from '@/utils/usageRange'
import type { UsageRangeSelection } from '@/utils/usageRange'
import { readUsageWindowPreference, writeUsageWindowPreference } from '@/utils/usageWindowPreference'
import type { TeamCredits, TeamOverviewMember, TeamUsageMembersResponse, TeamUsageOverviewParams, TeamUsageSummaryResponse, TeamUsageTrendResponse } from '@/types'

const PeerUsageOverview = defineAsyncComponent(() => import('@/components/team-usage/PeerUsageOverview.vue'))
const props = withDefaults(defineProps<{
  mode?: 'representative' | 'peers' | 'accounts'
  managesAccounts?: boolean
}>(), { mode: 'representative' })

const TeamOverviewMemberTrendChart = defineAsyncComponent(
  () => import('@/components/team-usage/TeamOverviewMemberTrendChart.vue'),
)

const { t } = useI18n()
const router = useRouter()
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
const peerParams = ref(buildOverviewParams(rangeSelection.value))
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
} = useTeamUsageOrganization(checkAccessDenied)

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
  const requestSeq = ++summaryRequestSeq
  summaryLoading.value = true
  summaryError.value = false
  try {
    const response = await getTeamUsageSummary(params)
    if (requestSeq !== summaryRequestSeq) return
    if (!response.data.data) throw new Error('Missing team summary')
    summary.value = response.data.data
  } catch (error) {
    if (requestSeq !== summaryRequestSeq) return
    if (checkAccessDenied(error)) return
    summary.value = null
    summaryError.value = true
  } finally {
    if (requestSeq === summaryRequestSeq) {
      summaryLoading.value = false
    }
  }
}

async function loadCredits(params: TeamUsageOverviewParams) {
  const requestSeq = ++creditsRequestSeq
  creditsLoading.value = true
  creditsError.value = false
  try {
    const response = await getTeamUsageCredits({
      start_date: params.start_date,
      end_date: params.end_date,
      granularity: params.granularity,
      timezone: params.timezone,
    } as TeamUsageOverviewParams)
    if (requestSeq !== creditsRequestSeq) return
    teamCredits.value = response.data.data ?? null
  } catch (error) {
    if (requestSeq !== creditsRequestSeq || checkAccessDenied(error)) return
    teamCredits.value = null
    creditsError.value = true
  } finally {
    if (requestSeq === creditsRequestSeq) creditsLoading.value = false
  }
}

async function loadTrend(params: TeamUsageOverviewParams) {
  const requestSeq = ++trendRequestSeq
  trendLoading.value = true
  trendError.value = false
  try {
    const response = await getTeamUsageTrend(params)
    if (requestSeq !== trendRequestSeq) return
    if (!response.data.data) throw new Error('Missing team trend')
    trend.value = response.data.data
  } catch (error) {
    if (requestSeq !== trendRequestSeq) return
    if (checkAccessDenied(error)) return
    trend.value = null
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
  const requestSeq = ++membersRequestSeq
  membersLoading.value = true
  membersError.value = null
  try {
    const response = await getTeamUsageMembers({
      ...params,
      cursor: cursor ?? undefined,
      limit: 50,
    })
    if (requestSeq !== membersRequestSeq) return
    if (!response.data.data) throw new Error('Missing team members')
    membersPage.value = response.data.data
    memberPageIndex.value = targetPageIndex
    const cursors = memberPageCursors.value.slice(0, targetPageIndex + 1)
    cursors[targetPageIndex] = cursor
    memberPageCursors.value = cursors
  } catch (error) {
    if (requestSeq !== membersRequestSeq) return
    if (recoverSnapshot && cursor != null && isSnapshotExpired(error)) {
      resetMemberPagination()
      return loadMembers(params, null, 0, false)
    }
    if (checkAccessDenied(error)) return
    if (cursor == null && memberPageIndex.value === 0) membersPage.value = null
    membersError.value = { cursor, page: targetPageIndex }
  } finally {
    if (requestSeq === membersRequestSeq) {
      membersLoading.value = false
    }
  }
}

function retryFailedReads() {
  // Keep the original absolute window and the requested member page even if
  // a retry happens after midnight. Healthy and pending reads stay untouched.
  if (memberPageParams == null || scopeDenied.value) return
  if (!summaryLoading.value && (summaryError.value || summaryPartiallyUnavailable.value)) void loadSummary(memberPageParams)
  if (!trendLoading.value && (trendError.value || trendPartiallyUnavailable.value)) void loadTrend(memberPageParams)
  if (creditsError.value) void loadCredits(memberPageParams)
  if (membersError.value) {
    void loadMembers(memberPageParams, membersError.value.cursor, membersError.value.page)
  } else if (membersPartiallyUnavailable.value && !membersLoading.value) {
    const page = memberPageIndex.value
    void loadMembers(memberPageParams, memberPageCursors.value[page] ?? null, page)
  }
  if (organizationRoot.value?.error && !organizationRoot.value.loaded) retryOrganizationBranch(null)
  else if (organizationPartiallyUnavailable.value) resetOrganization(memberPageParams)
}

function clearOverview() {
  summary.value = null
  trend.value = null
  membersPage.value = null
  teamCredits.value = null
}

function loadOverview() {
  scopeDenied.value = false
  const params = buildOverviewParams(rangeSelection.value)
  // Independent responses can arrive in either order. Only keep the previous
  // values on a refresh of the same window, never across a window change.
  if (memberPageParams && (
    memberPageParams.start_date !== params.start_date ||
    memberPageParams.end_date !== params.end_date ||
    memberPageParams.timezone !== params.timezone
  )) {
    clearOverview()
  }
  resetMemberPagination()
  memberPageParams = { ...params }
  void loadSummary(params)
  void loadCredits(params)
  void loadTrend(params)
  void loadMembers(params, null, 0)
  resetOrganization(params)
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

function checkAccessDenied(error: unknown) {
  const status = (error as { response?: { status?: number } })?.response?.status
  if (status !== 401 && status !== 403) return false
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

function formatDate(date: Date): string {
  const year = date.getFullYear()
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  return `${year}-${month}-${day}`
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
  if (props.mode === 'peers') peerParams.value = buildOverviewParams(selection)
  else if (props.mode === 'representative') loadOverview()
}

function formatSummaryCost(value: number | null | undefined, unitLabel: string) {
  if (value == null) return '-'
  return `${value.toFixed(2)} ${unitLabel}`
}

function openMember(userID: number) {
  void router.push({ name: 'UsageMember', params: { user_id: String(userID) } })
}

onMounted(() => {
  if (props.mode === 'representative') loadOverview()
})
</script>

<template>
  <div class="space-y-4">
      <TeamAccountSection v-if="props.mode !== 'peers' || props.managesAccounts" />

      <div v-if="props.mode !== 'accounts'" class="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
        <UsageRangePicker
          :model-value="rangeSelection"
          :disabled="loading"
          @update:model-value="handleRangeSelection"
        />
      </div>

      <PeerUsageOverview v-if="props.mode === 'peers'" :params="peerParams" />
      <ElAlert
        v-else-if="props.mode === 'representative' && scopeDenied"
        type="info"
        :closable="false"
        show-icon
        :title="t('teamUsage.noScope')"
      />

      <div
        v-else-if="props.mode === 'representative'"
        data-testid="team-overview-content"
        :aria-busy="loading ? 'true' : 'false'"
        :class="['space-y-4 transition-opacity', loading ? 'opacity-60' : 'opacity-100']"
      >
        <ElAlert
          v-if="loading && (summary || trend || membersPage)"
          data-testid="team-overview-refreshing"
          type="info"
          :closable="false"
          show-icon
          :title="t('teamUsage.updating')"
        />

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
              {{ t('pagination.retry') }}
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

          <section data-testid="team-overview-metrics" class="grid grid-cols-2 gap-3 md:grid-cols-4">
            <div class="rounded-lg border border-slate-200 bg-white p-4 shadow-sm">
              <div class="text-xs font-medium text-slate-500">{{ t('teamUsage.scopedMembers') }}</div>
              <div class="mt-1 text-xl font-semibold tabular-nums text-slate-950">
                {{ summary.summary.member_count.toLocaleString() }}
              </div>
            </div>
            <div class="rounded-lg border border-slate-200 bg-white p-4 shadow-sm">
              <div class="text-xs font-medium text-slate-500">{{ t('teamUsage.relayMembers') }}</div>
              <div class="mt-1 text-xl font-semibold tabular-nums text-slate-950">
                {{ summary.summary.relay_member_count.toLocaleString() }}
              </div>
            </div>
            <div class="rounded-lg border border-slate-200 bg-white p-4 shadow-sm">
              <div class="text-xs font-medium text-slate-500">{{ t('teamUsage.rangeActualCost') }}</div>
              <div class="mt-1 text-xl font-semibold tabular-nums text-slate-950">
                {{ formatSummaryCost(summary.summary.range_actual_cost, summary.summary.unit_label) }}
              </div>
            </div>
            <div class="rounded-lg border border-slate-200 bg-white p-4 shadow-sm">
              <div class="text-xs font-medium text-slate-500">{{ t('teamUsage.rangeTokenCredits') }}<UsagePairInfo /></div>
              <div class="mt-1 text-xl font-semibold tabular-nums text-slate-950">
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
