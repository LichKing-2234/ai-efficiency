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
import { formatTokenCount, formatUsagePair } from '@/utils/formatters'
import UsagePairInfo from '@/components/usage/UsagePairInfo.vue'
import UsageRangePicker from '@/components/usage/UsageRangePicker.vue'
import { presetSelection, rangeGranularity } from '@/utils/usageRange'
import type { UsageRangeSelection } from '@/utils/usageRange'
import { readUsageWindowPreference, writeUsageWindowPreference } from '@/utils/usageWindowPreference'
import type { TeamCredits, TeamUsageMembersResponse, TeamUsageOverviewParams, TeamUsageSummaryResponse, TeamUsageTrendResponse } from '@/types'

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
const summaryError = ref<'no_scope' | 'unavailable' | null>(null)
const trendError = ref<'no_scope' | 'unavailable' | null>(null)
const membersError = ref<'no_scope' | 'unavailable' | null>(null)
const rangeSelection = ref<UsageRangeSelection>(presetSelection(readUsageWindowPreference()))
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
  reset: resetOrganization,
  ensureBranch: ensureOrganizationBranch,
  loadMoreDepartments: loadMoreOrganizationDepartments,
  loadMoreMembers: loadMoreOrganizationMembers,
  retryBranch: retryOrganizationBranch,
} = useTeamUsageOrganization()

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

async function loadSummary(params: TeamUsageOverviewParams) {
  const requestSeq = ++summaryRequestSeq
  summaryLoading.value = true
  summaryError.value = null
  try {
    const response = await getTeamUsageSummary(params)
    if (requestSeq !== summaryRequestSeq) return
    summary.value = response.data.data ?? null
  } catch (error) {
    if (requestSeq !== summaryRequestSeq) return
    summary.value = null
    summaryError.value = isForbidden(error) ? 'no_scope' : 'unavailable'
  } finally {
    if (requestSeq === summaryRequestSeq) {
      summaryLoading.value = false
    }
  }
}

async function loadCredits(params: TeamUsageOverviewParams) {
  const requestSeq = ++creditsRequestSeq
  creditsLoading.value = true
  try {
    const response = await getTeamUsageCredits({
      start_date: params.start_date,
      end_date: params.end_date,
      granularity: params.granularity,
      timezone: params.timezone,
    } as TeamUsageOverviewParams)
    if (requestSeq !== creditsRequestSeq) return
    teamCredits.value = response.data.data ?? null
  } catch {
    if (requestSeq !== creditsRequestSeq) return
    teamCredits.value = null
  } finally {
    if (requestSeq === creditsRequestSeq) creditsLoading.value = false
  }
}

async function loadTrend(params: TeamUsageOverviewParams) {
  const requestSeq = ++trendRequestSeq
  trendLoading.value = true
  trendError.value = null
  try {
    const response = await getTeamUsageTrend(params)
    if (requestSeq !== trendRequestSeq) return
    trend.value = response.data.data ?? null
  } catch (error) {
    if (requestSeq !== trendRequestSeq) return
    trend.value = null
    trendError.value = isForbidden(error) ? 'no_scope' : 'unavailable'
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
    membersPage.value = response.data.data ?? null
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
    if (cursor == null) {
      membersPage.value = null
    }
    membersError.value = isForbidden(error) ? 'no_scope' : 'unavailable'
  } finally {
    if (requestSeq === membersRequestSeq) {
      membersLoading.value = false
    }
  }
}

function loadOverview() {
  const params = buildOverviewParams(rangeSelection.value)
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

function isForbidden(error: unknown) {
  if (typeof error !== 'object' || error == null) return false
  const response = (error as { response?: { status?: number } }).response
  return response?.status === 403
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
  void loadOverview()
}

function formatSummaryCost(value: number | null | undefined, unitLabel: string) {
  if (value == null) return '-'
  return `${value.toFixed(2)} ${unitLabel}`
}

function openMember(userID: number) {
  void router.push({ name: 'UsageMember', params: { user_id: String(userID) } })
}

onMounted(loadOverview)
</script>

<template>
  <div class="space-y-4">
      <TeamAccountSection />

      <div class="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
        <UsageRangePicker
          :model-value="rangeSelection"
          :disabled="loading"
          @update:model-value="handleRangeSelection"
        />
      </div>

      <ElAlert
        v-if="summaryError === 'no_scope'"
        type="info"
        :closable="false"
        show-icon
        :title="t('teamUsage.noScope')"
      />

      <div
        v-else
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

        <ElAlert
          v-if="summaryLoading && !summary"
          data-testid="team-overview-summary-loading"
          type="info"
          :closable="false"
          :title="t('settings.loading')"
        />
        <ElAlert
          v-else-if="summaryError === 'unavailable' && !summary"
          data-testid="team-overview-summary-error"
          type="warning"
          :closable="false"
          show-icon
          :title="t('teamUsage.unavailable')"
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
            v-else-if="summaryPartiallyUnavailable"
            type="warning"
            :closable="false"
            show-icon
            :title="t('teamUsage.summaryUnavailable')"
          />
        </div>

        <ElAlert
          v-if="trendLoading && !trend"
          data-testid="team-overview-trend-loading"
          type="info"
          :closable="false"
          :title="t('settings.loading')"
        />
        <ElAlert
          v-else-if="trendError && !trend"
          data-testid="team-overview-trend-error"
          type="warning"
          :closable="false"
          show-icon
          :title="trendError === 'no_scope' ? t('teamUsage.noScope') : t('teamUsage.trendUnavailable')"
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
          <ElAlert
            v-if="creditsCoverage"
            data-testid="team-credits-coverage"
            type="warning"
            :closable="false"
            show-icon
            :title="t('teamUsage.creditsCoverage', creditsCoverage)"
          />
          <TeamOverviewMemberTrendChart
            :state="trend.top_member_trend"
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
          v-if="membersLoading || membersPage || membersError || organizationRoot"
          :members="membersPage?.items ?? []"
          :organization-root="organizationRoot"
          :organization-branches="organizationBranches"
          :organization-invalidated-department-ids="organizationInvalidatedDepartmentIds"
          :organization-reset-version="organizationResetVersion"
          :organization-branch-for="organizationBranchFor"
          :member-loading="membersLoading"
          :member-error="membersError != null"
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
