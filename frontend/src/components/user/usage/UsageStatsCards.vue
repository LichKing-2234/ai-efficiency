<script setup lang="ts">
import { computed } from 'vue'
import type { UserUsageDashboardStats, UserUsageTrendPoint } from '@/types'
import { useI18n } from '@/i18n'
import { formatCredits, formatTokenCount } from '@/utils/formatters'
import UsagePairInfo from '@/components/usage/UsagePairInfo.vue'

const props = withDefaults(defineProps<{
  stats: UserUsageDashboardStats | null
  trend: UserUsageTrendPoint[]
  rangeLabel: string
  hideCost?: boolean
  loading?: boolean
  trendUnavailable?: boolean
  statsError?: string
  statsPending?: boolean
  credits?: number | null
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

function formatDuration(ms: number): string {
  if (ms >= 1000) return `${(ms / 1000).toFixed(2)}s`
  return `${Math.round(ms)}ms`
}
</script>

<template>
  <div class="grid grid-cols-2 gap-4 [overflow-wrap:anywhere] [&>section]:min-w-0" :class="props.hideCost ? 'xl:grid-cols-3' : 'xl:grid-cols-4'">
    <template v-if="props.loading">
      <section
        v-for="index in (props.hideCost ? 3 : 4)"
        :key="index"
        class="rounded-lg border border-gray-200 bg-white p-4 shadow-sm"
        :class="{ 'col-span-2 xl:col-span-1': props.hideCost && index === 3 }"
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

        <section class="rounded-lg border border-gray-200 bg-white p-4 shadow-sm">
          <p class="text-xs font-medium uppercase text-gray-500">{{ t('usageDashboard.rangeRequests', { range: rangeLabel }) }}</p>
          <p class="mt-2 text-xl font-semibold sm:text-2xl text-gray-900">
            {{ formatNumber(rangeTotals.requests) }}
          </p>
          <p class="mt-1 text-xs text-gray-500">{{ t('usageDashboard.selectedRange') }}</p>
        </section>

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
      <section class="rounded-lg border border-gray-200 bg-white p-4 shadow-sm" data-testid="usage-stats-duration">
        <p class="text-xs font-medium uppercase text-gray-500">{{ t('usageDashboard.avgResponse') }}</p>
        <template v-if="stats">
          <p class="mt-2 text-xl font-semibold sm:text-2xl text-gray-900">
            {{ formatDuration(stats.average_duration_ms ?? 0) }}
          </p>
          <p class="mt-1 text-xs text-gray-500">
            {{ t('usageDashboard.rpm') }} {{ formatTokenCount(stats.rpm ?? 0) }} · {{ t('usageDashboard.tpm') }} {{ formatTokenCount(stats.tpm ?? 0) }}
          </p>
        </template>
        <template v-else>
          <p class="mt-2 text-xl font-semibold sm:text-2xl text-gray-400">--</p>
          <p class="mt-1 text-xs text-gray-500" role="status">
          {{ props.statsError ? t('usageDashboard.statsUnavailable') : props.statsPending ? t('usageDashboard.statsPending') : t('usageDashboard.loading') }}
        </p>
        </template>
      </section>
    </template>
  </div>
</template>
