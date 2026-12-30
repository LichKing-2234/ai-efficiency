<script setup lang="ts">
import { computed } from 'vue'
import type { UserUsageDashboardStats, UserUsageTrendPoint, UserRecentStats, UserUsageHistorySnapshot, UsageStatsScope } from '@/types'
import { useI18n } from '@/i18n'
import { formatCredits, formatTokenCount } from '@/utils/formatters'
import UsagePairInfo from '@/components/usage/UsagePairInfo.vue'

const props = withDefaults(defineProps<{
  stats: UserUsageDashboardStats | UserRecentStats | UserUsageHistorySnapshot | null
  statsScope?: UsageStatsScope
  trend: UserUsageTrendPoint[]
  rangeLabel: string
  hideCost?: boolean
  loading?: boolean
  trendUnavailable?: boolean
  statsError?: string
  statsPending?: boolean
  previousAverage?: number
  credits?: number | null
  requestsTarget?: HTMLElement | null
  recentTarget?: HTMLElement | null
  hideRecentErrorCard?: boolean
}>(), {
  hideCost: false,
  loading: false,
  statsError: '',
  credits: null,
})

const { t } = useI18n()

const rangeTotals = computed(() => props.trend.reduce(
  (totals, point) => ({
    requests: totals.requests + point.requests,
    inputTokens: totals.inputTokens + point.input_tokens,
    outputTokens: totals.outputTokens + point.output_tokens,
    cacheCreationTokens: totals.cacheCreationTokens + point.cache_creation_tokens,
    cacheReadTokens: totals.cacheReadTokens + point.cache_read_tokens,
    totalTokens: totals.totalTokens + point.total_tokens,
    cost: totals.cost + point.cost,
    actualCost: totals.actualCost + point.actual_cost,
  }),
  {
    requests: 0,
    inputTokens: 0,
    outputTokens: 0,
    cacheCreationTokens: 0,
    cacheReadTokens: 0,
    totalTokens: 0,
    cost: 0,
    actualCost: 0,
  },
))

function formatNumber(n: number): string {
  return n.toLocaleString()
}

function formatCost(n: number): string {
  return n.toFixed(4)
}

const durationLabel = computed(() => {
  if (props.statsScope === 'recent') return t('usageDashboard.recentStats')
  if (props.statsScope === 'all') return t('usageDashboard.allStats')
  return ''
})
const statsMessage = computed(() => {
  if (props.statsError === 'incomplete') return t('usageDashboard.incompleteStats')
  if (props.statsError) return t('usageDashboard.statsUnavailable')
  return props.statsPending ? t('usageDashboard.statsPending') : t('usageDashboard.loading')
})

function formatDuration(ms: number): string {
  if (ms >= 1000) return `${(ms / 1000).toFixed(2)}s`
  return `${Math.round(ms)}ms`
}
</script>

<template>
  <div class="grid grid-cols-2 gap-4 [overflow-wrap:anywhere] [&>section]:min-w-0" :class="props.hideCost ? 'xl:grid-cols-3' : 'xl:grid-cols-4'">
    <template v-if="props.loading">
      <section
        v-for="index in (props.hideCost ? 2 : 3) + (props.statsScope ? 0 : 1)"
        :key="index"
        class="rounded-lg border border-gray-200 bg-white p-4 shadow-sm"
        :class="{ 'order-last col-span-2 xl:order-none xl:col-span-1': props.hideCost && index === (props.statsScope ? 2 : 3) }"
        data-testid="usage-stats-loading"
      >
        <div class="h-3 w-20 animate-pulse rounded bg-gray-200"></div>
        <div class="mt-3 h-9 w-28 max-w-full animate-pulse rounded bg-gray-200"></div>
        <div class="mt-2 h-3 w-24 animate-pulse rounded bg-gray-200"></div>
      </section>
    </template>

    <template v-else>
      <section v-if="props.trendUnavailable" class="col-span-2 rounded-lg border border-gray-200 bg-white p-4 text-sm text-gray-500 shadow-sm" :class="{ 'xl:col-span-3': !props.hideCost }">
        {{ t('usageDashboard.rangeUsageUnavailable') }}
      </section>
      <template v-else>
        <section v-if="!props.hideCost" class="rounded-lg border border-gray-200 bg-white p-4 shadow-sm">
          <p class="text-xs font-medium uppercase text-gray-500">{{ t('usageDashboard.rangeCost', { range: rangeLabel }) }}</p>
          <p class="mt-2 text-xl font-semibold sm:text-2xl text-gray-900">
            ${{ formatCost(rangeTotals.actualCost) }}
          </p>
          <p class="mt-1 text-xs text-gray-500">{{ t('usageDashboard.standard') }}: ${{ formatCost(rangeTotals.cost) }}</p>
        </section>

        <Teleport :to="props.requestsTarget ?? 'body'" :disabled="!props.requestsTarget">
          <section data-testid="usage-range-requests" :class="props.requestsTarget
            ? 'grid grid-cols-2 items-baseline gap-x-3 px-3 py-2'
            : 'rounded-lg border border-gray-200 bg-white p-4 shadow-sm'">
            <p :class="props.requestsTarget ? 'text-sm font-medium leading-5 text-slate-700' : 'text-xs font-medium uppercase text-gray-500'">
              {{ t('usageDashboard.rangeRequests', { range: rangeLabel }) }}
            </p>
            <p class="font-semibold text-gray-900" :class="props.requestsTarget ? 'text-right text-base leading-5 tabular-nums' : 'mt-2 text-xl sm:text-2xl'">
              {{ props.requestsTarget && props.trend.length === 0 ? t('usageDashboard.noRequests') : formatNumber(rangeTotals.requests) }}
            </p>
            <p v-if="!props.requestsTarget" class="mt-1 text-xs text-gray-500">{{ t('usageDashboard.selectedRange') }}</p>
          </section>
        </Teleport>

        <section
          class="rounded-lg border border-gray-200 bg-white p-4 shadow-sm"
          :class="{ 'order-last col-span-2 xl:order-none xl:col-span-1': props.hideCost }"
        >
          <p class="text-xs font-medium uppercase text-gray-500">
            {{ t('usageDashboard.rangeTokenCredits', { range: rangeLabel }) }}<UsagePairInfo />
          </p>
          <p data-testid="usage-token-credits" class="mt-2 text-xl font-semibold sm:text-2xl text-gray-900">
            {{ formatTokenCount(rangeTotals.totalTokens) }}/<wbr>{{ formatCredits(props.credits) }}
          </p>
          <p class="mt-1 text-xs text-gray-500">
            {{ t('usageDashboard.inputShort') }} {{ formatTokenCount(rangeTotals.inputTokens) }} · {{ t('usageDashboard.outputShort') }} {{ formatTokenCount(rangeTotals.outputTokens) }} ·
            {{ t('usageDashboard.cache') }} {{ formatTokenCount(rangeTotals.cacheCreationTokens + rangeTotals.cacheReadTokens) }}
          </p>
        </section>
      </template>
    </template>
    <Teleport :to="props.recentTarget ?? 'body'" :disabled="!props.recentTarget">
      <section v-if="!props.hideRecentErrorCard && (!props.loading || props.statsScope)" :class="props.recentTarget
        ? 'grid grid-cols-2 items-baseline gap-x-3 px-3 py-2'
        : 'rounded-lg border border-gray-200 bg-white p-4 shadow-sm'" data-testid="usage-stats-duration">
        <p :class="props.recentTarget ? 'text-sm font-medium leading-5 text-slate-700' : 'text-xs font-medium uppercase text-gray-500'">
          {{ t('usageDashboard.avgResponse') }}<span v-if="durationLabel"> · {{ durationLabel }}</span>
        </p>
        <template v-if="statsScope === 'all' && previousAverage != null && (statsPending || !stats)">
          <p class="mt-2 text-xl font-semibold text-gray-900 sm:text-2xl">{{ formatDuration(previousAverage) }}</p>
          <p v-if="statsPending" class="mt-1 text-xs text-gray-500" role="status">{{ t('usageDashboard.previousAverage') }}</p>
        </template>
        <template v-else-if="stats">
          <p v-if="stats.average_duration_ms != null" class="font-semibold text-gray-900"
            :class="props.recentTarget ? 'text-right text-base leading-5 tabular-nums' : 'mt-2 text-xl sm:text-2xl'">
            {{ formatDuration(stats.average_duration_ms) }}
          </p>
          <p v-else class="font-medium text-gray-500" :class="props.recentTarget ? 'text-right text-sm leading-5' : 'mt-2 text-base'">
            {{ 'requests' in stats && stats.requests === 0 ? t('usageDashboard.noRequests') : t('usageDashboard.noTimings') }}
          </p>
          <p class="text-xs text-gray-500" :class="props.recentTarget ? 'col-span-2 leading-4' : 'mt-1'">
            <span v-if="statsScope === 'all'">{{ t('usageDashboard.recentStats') }} · </span>
            {{ t('usageDashboard.rpm') }} {{ formatTokenCount(stats.rpm) }} · {{ t('usageDashboard.tpm') }} {{ formatTokenCount(stats.tpm) }}
          </p>
        </template>
        <template v-else>
          <p class="mt-2 text-xl font-semibold text-gray-400 sm:text-2xl">--</p>
          <p class="mt-1 text-xs text-gray-500" role="status">{{ statsMessage }}</p>
        </template>
      </section>
    </Teleport>
  </div>
</template>
