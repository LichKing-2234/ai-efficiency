<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, ref, shallowRef } from 'vue'
import PoolTrend from '@/components/pool-usage/PoolTrend.vue'
import PoolRanking from '@/components/pool-usage/PoolRanking.vue'
import * as api from '@/api/poolUsage'
import type { PoolOption, Ranking, WindowParams } from '@/api/poolUsage'
import UsageRangePicker from '@/components/usage/UsageRangePicker.vue'
import { presetSelection, rangeGranularity, type UsageRangeSelection } from '@/utils/usageRange'
import { readUsageWindowPreference, writeUsageWindowPreference } from '@/utils/usageWindowPreference'
import { usePoolText } from '@/locales/poolUsage'
import { count, money, percent, ratio } from '@/components/pool-usage/metrics'

const text = usePoolText()
const options = ref<PoolOption[]>([])
const selected = ref<number>()
const range = ref(presetSelection(readUsageWindowPreference()))
const results = shallowRef<Ranking>()
const loading = ref(true)
const loadingRank = ref(false)
const error = ref<'unavailable' | 'denied' | 'tooLarge'>()
const rankFailed = ref(false)
const params = shallowRef<WindowParams>()
const compare = ref<number[]>([])
const me = computed(() => results.value?.items.find(m => m.is_self))
const active = computed(() => results.value?.items.filter(m => m.total_tokens > 0 || m.actual_cost > 0).length)
const invalidRange = computed(() => Date.parse(range.value.endDate) - Date.parse(range.value.startDate) >= 30 * 86400000)
const clockChange = computed(() => {
  const end = new Date(range.value.endDate + 'T00:00:00')
  const next = new Date(end)
  next.setDate(end.getDate() + 1)
  return end.getTimezoneOffset() !== next.getTimezoneOffset()
})
let discovery: AbortController | undefined
let request: AbortController | undefined
function clear() {
  request?.abort()
  params.value = undefined
  results.value = undefined
  compare.value = []
  rankFailed.value = false
  loadingRank.value = false
}
function fail(status?: number) {
  clear()
  error.value = status === 422 ? 'tooLarge' : [401,403,404,409].includes(status ?? 0) ? 'denied' : 'unavailable'
}
async function discover() {
  discovery?.abort()
  clear()
  error.value = undefined
  loading.value = true
  options.value = []
  const controller = discovery = new AbortController()
  try {
    const groups = await api.pools(controller.signal)
    if (controller.signal.aborted) return
    options.value = groups
    if (!groups.some(p => p.group_id === selected.value)) selected.value = groups[0]?.group_id
    load()
  } catch (e: any) {
    if (!controller.signal.aborted) fail(e.response?.status)
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}
function load() {
  clear()
  error.value = undefined
  if (!selected.value || invalidRange.value) return
  const r = range.value
  params.value = {
    group_id: selected.value, start_date: r.startDate, end_date: r.endDate,
    granularity: rangeGranularity(r), timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC',
  }
  void loadRanking()
}
async function loadRanking() {
  if (!params.value) return
  const controller = request = new AbortController()
  loadingRank.value = true
  try {
    const result = await api.ranking(params.value, controller.signal)
    if (controller.signal.aborted) return
    rankFailed.value = false
    results.value = result
    const leaders = [...result.items].sort((a,b)=> b.total_tokens-a.total_tokens || b.actual_cost-a.actual_cost)
    compare.value = [...new Set([...(me.value ? [me.value.user_id] : []), ...leaders.slice(0,3).map(m=>m.user_id)])].slice(0,3)
  } catch (e: any) {
    if (controller.signal.aborted) return
    const status = e.response?.status
    if ([401,403,404,409,422].includes(status)) fail(status)
    else rankFailed.value = true
  } finally {
    if (!controller.signal.aborted) loadingRank.value = false
  }
}
function changeRange(next: UsageRangeSelection) {
  range.value = next
  if (next.range !== 'custom') writeUsageWindowPreference(next.range)
  load()
}
onMounted(discover)
onBeforeUnmount(() => { discovery?.abort(); request?.abort() })
</script>

<template>
  <section data-testid="pool-overview" class="min-w-0 space-y-4 text-sm text-slate-700">
    <div v-if="loading" role="status" class="py-6">{{ text.loading }}</div>
    <template v-else-if="options.length">
      <div class="flex flex-wrap items-center gap-3">
        <label class="flex min-w-0 max-w-full items-center gap-2 font-medium">
          <span class="shrink-0">{{ text.pool }}</span>
          <select v-model="selected" data-testid="pool-selector" class="h-8 min-w-0 max-w-64 rounded border border-slate-300 bg-white px-2 text-slate-900 focus:border-blue-500" @change="load">
            <option v-for="pool in options" :key="pool.group_id" :value="pool.group_id">{{ pool.name }} · {{ pool.platform }}</option>
          </select>
        </label>
        <UsageRangePicker :model-value="range" @update:model-value="changeRange" />
        <ElButton :disabled="loadingRank" @click="discover">{{ text.refresh }}</ElButton>
      </div>
    </template>
    <div v-if="error" role="alert" class="rounded bg-amber-50 p-3 text-amber-800">
      {{ text[error] }} <ElButton link type="primary" @click="discover">{{ text.retry }}</ElButton>
    </div>
    <div v-else-if="!loading && !options.length" class="rounded-xl border bg-white p-8 text-center text-slate-500">{{ text.noPools }}</div>
    <div v-else-if="invalidRange" role="alert" class="rounded bg-amber-50 p-3 text-amber-800">{{ text.range }}</div>
    <template v-else-if="params">
      <p v-if="clockChange" role="status" class="text-xs text-amber-700">{{ text.dst }}</p>
      <div v-if="results" class="grid grid-cols-1 gap-3 lg:grid-cols-3">
        <div class="summary">
          <span>{{ text.count }}</span><strong>{{ results.items.length }}</strong>
          <span>{{ active }} {{ text.used }}</span>
        </div>
        <div v-for="metric in (['total_tokens','actual_cost'] as const)" :key="metric" class="summary">
          <span>{{ metric === 'total_tokens' ? text.poolTokens : text.poolCost }}</span>
          <strong>{{ metric === 'total_tokens' ? count.format(results[metric]) : money(results[metric]) }}</strong>
          <span v-if="me">{{ text.my }} {{ metric === 'total_tokens' ? count.format(me[metric]) : money(me[metric]) }} · {{ percent(ratio(me[metric],results[metric])) }}</span>
        </div>
      </div>
      <div v-if="rankFailed && !loadingRank" role="alert" class="rounded bg-amber-50 p-3 text-amber-800">
        {{ text.noRanking }} <ElButton link type="primary" @click="loadRanking">{{ text.retry }}</ElButton>
      </div>
      <div v-else-if="loadingRank" role="status" class="py-4">{{ text.loading }}</div>
      <PoolTrend v-model="compare" :params="params" :members="results?.items ?? []"
        :awaiting-ranking="loadingRank && !rankFailed" @denied="fail" />
      <PoolRanking v-if="results" v-model="compare" :results="results" />
      <p class="text-xs leading-relaxed text-slate-500">{{ text.info }}</p>
    </template>
  </section>
</template>
<style scoped>
.summary { @apply min-w-0 space-y-1.5 rounded-xl border border-slate-200 bg-white p-4 text-xs text-slate-500 shadow-sm; }
.summary strong { @apply block break-words text-xl font-semibold tabular-nums text-slate-950; }
@media (max-width: 767px) {
  section :deep(button), section :deep(select), section :deep(input[type="search"]) { min-height: 44px; }
}
</style>
