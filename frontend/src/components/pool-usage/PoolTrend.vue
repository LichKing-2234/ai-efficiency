<script setup lang="ts">
import { computed, defineAsyncComponent, onBeforeUnmount, ref, shallowReactive, watch } from 'vue'
import type { ChartData, ChartOptions } from 'chart.js'
import { trend, type PoolMember, type PoolPoint, type WindowParams } from '@/api/poolUsage'
import { usePoolText } from '@/locales/poolUsage'
import { colors, count, money, percent, ratio } from './metrics'

const LineChartCanvas = defineAsyncComponent(() => import('@/components/charts/LineChartCanvas.vue'))
const props = defineProps<{ params: WindowParams; members: PoolMember[] }>()
const compare = defineModel<number[]>({ required: true })
const emit = defineEmits<{ denied: [status: number] }>()
const text = usePoolText()
const choices = ['tokens', 'cost', 'tokenShare', 'costShare'] as const
const metric = ref<typeof choices[number]>('tokens')
const share = computed(() => metric.value === 'tokenShare' || metric.value === 'costShare')
const field = computed(() => metric.value === 'cost' || metric.value === 'costShare' ? 'actual_cost' : 'total_tokens')
const series = shallowReactive(new Map<number, Map<string, PoolPoint>>())
const pending = shallowReactive(new Map<number, AbortController>())
const failed = shallowReactive(new Set<number>())
const byID = computed(() => new Map(props.members.map(m => [m.user_id, m])))
const showTotal = ref(false)
const poolID = 0 // Local series key only. Pool totals omit user_id on the wire.

function cancel() {
  for (const controller of pending.values()) controller.abort()
  pending.clear()
  failed.clear()
  series.clear()
}
async function read(id: number) {
  if (series.has(id) || pending.has(id)) return
  const controller = new AbortController()
  pending.set(id, controller)
  failed.delete(id)
  try {
    const params = id === poolID ? props.params : { ...props.params, user_id: id }
    const points = await trend(params, controller.signal)
    if (!controller.signal.aborted) series.set(id, new Map(points.map(point => [point.date, point])))
  } catch (e: any) {
    if (controller.signal.aborted) return
    const status = e.response?.status
    if ([401, 403, 404, 409, 422].includes(status)) {
      cancel()
      emit('denied', status)
    } else failed.add(id)
  } finally {
    if (!controller.signal.aborted) pending.delete(id)
  }
}
watch(() => props.params, () => {
  cancel()
  showTotal.value = false
  void read(poolID)
}, { immediate: true })
watch(compare, ids => {
  for (const [id, controller] of pending) {
    if (id && !ids.includes(id)) { controller.abort(); pending.delete(id) }
  }
  for (const id of failed) if (id && !ids.includes(id)) failed.delete(id)
  for (const id of ids) if (!failed.has(id)) void read(id)
}, { immediate: true })
onBeforeUnmount(cancel)

const lines = computed(() => {
  const ids = compare.value.filter(id => byID.value.has(id))
  const legend = ids.map((id, i) => ({id, name:byID.value.get(id)!.display_name, color:colors[i]}))
  if (!share.value && (showTotal.value || !legend.length)) legend.push({ id: poolID, name: text.value.total, color: '#64748b' })
  return legend
})
const dates = computed(() => {
  const labels = new Set(series.get(poolID)?.keys())
  for (const {id} of lines.value) series.get(id)?.forEach((_,date) => labels.add(date))
  return [...labels].sort()
})
// The pool and its members can have different upstream refresh times.
// Retain raw series and omit just the inconsistent percentage buckets.
const inconsistent = computed(() => {
  const total = series.get(poolID)
  const invalid = new Set<string>()
  if (!total || !share.value) return invalid
  const key = field.value
  for (const date of dates.value) {
    const sum = compare.value.reduce((acc, id) => acc + (series.get(id)?.get(date)?.[key] ?? 0), 0)
    const pool = total.get(date)?.[key] ?? 0
    if (sum > pool * (key === 'actual_cost' ? 1 + 1e-12 : 1)) invalid.add(date)
  }
  return invalid
})
const data = computed<ChartData<'line'>>(() => {
  const key = field.value
  const whole = series.get(poolID)
  const spansMidnight = dates.value[0]?.slice(0,10) !== dates.value[dates.value.length-1]?.slice(0,10)
  return {
    labels: dates.value.map(date => date.length > 10 && !spansMidnight ? date.slice(11,16) : date.slice(5)),
    datasets: lines.value.filter(line => series.has(line.id)).map(line => ({
      label: line.name,
      data: dates.value.map(date => {
        if (inconsistent.value.has(date)) return null
        // Missing buckets in a successful sparse series mean zero usage.
        // Missing whole-pool values cannot provide a percentage denominator.
        const value = series.get(line.id)?.get(date)?.[key] ?? 0
        return share.value ? ratio(value, whole?.get(date)?.[key] ?? 0) : value
      }),
      borderColor: line.color, backgroundColor: line.color, borderWidth: 2,
      borderDash: line.id === poolID ? [5, 4] : undefined,
      pointRadius: dates.value.length > 15 ? 2 : 3, pointHoverRadius: 5, tension: 0.15,
    })),
  }
})
const options = computed<ChartOptions<'line'>>(() => {
  const format = share.value ? percent : field.value === 'actual_cost' ? money : (n: number) => count.format(n)
  const compact = new Intl.NumberFormat('en-US',{ notation: 'compact', maximumFractionDigits: 2 })
  return {
    responsive: true, maintainAspectRatio: false, animation: false,
    interaction: { mode:'index', intersect:false },
    plugins: {
      legend: { display:false },
      tooltip: { callbacks: { label: ctx => ctx.dataset.label + '  ' + format(ctx.parsed.y ?? 0) } },
    },
    scales: {
      x: { grid:{ display:false }, ticks:{ maxTicksLimit:10, maxRotation:0 } },
      y: { beginAtZero:true, suggestedMax:share.value ? 100 : undefined,
        grid:{ color:'#edf1f7' }, ticks:{ maxTicksLimit:6, callback: v => share.value ? v + '%' :
          (field.value === 'actual_cost' ? '$' : '') + compact.format(Number(v)) } },
    },
  }
})
function retry() {
  for (const id of [...failed]) void read(id)
}
</script>

<template>
  <section data-testid="pool-trends" class="min-w-0 space-y-4 rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
    <header class="flex flex-wrap items-center justify-between gap-3">
      <div class="flex items-center gap-2">
        <h2 class="text-base font-semibold text-slate-950">{{ text.trend }}</h2>
        <span class="text-xs text-slate-500">{{ params.granularity === 'hour' ? text.hourly : text.daily }} · {{ text.clock }}</span>
      </div>
      <div class="flex max-w-full flex-wrap overflow-hidden rounded border border-slate-200">
        <button v-for="key in choices" :key="key" type="button" :data-testid="'metric-' + key" :aria-pressed="metric === key"
          class="flex-auto px-2.5 py-1.5 text-xs font-medium sm:text-sm" :class="metric === key ? 'bg-[#409eff] text-white' : 'hover:bg-slate-50'"
          @click="metric = key">{{ text[key] }}</button>
      </div>
    </header>
    <div class="flex flex-wrap items-center gap-x-4 gap-y-2 text-xs">
      <button v-for="line of lines.filter(l => l.id)" :key="line.id" type="button"
        :aria-label="text.remove + ' ' + line.name" class="inline-flex min-w-0 items-center gap-1.5 hover:text-blue-600"
        @click="compare = compare.filter(id => id !== line.id)">
        <span class="size-2.5 shrink-0 rounded-full" :style="{ background: line.color }" />
        <span class="truncate">{{ line.name }}</span>
        <span v-if="failed.has(line.id)" class="text-amber-700">!</span>
        <span v-else-if="pending.has(line.id)">…</span>
        <span aria-hidden="true" class="text-slate-400">×</span>
      </button>
      <label v-if="!share && compare.length" class="inline-flex min-h-11 md:min-h-0 cursor-pointer items-center gap-1.5">
        <input v-model="showTotal" type="checkbox" class="accent-slate-500" />{{ text.total }}
      </label>
      <span v-if="share" class="text-slate-500">{{ text.shareHint }}</span>
    </div>
    <div v-if="failed.size" role="alert" class="rounded bg-amber-50 p-2 text-amber-800">
      {{ text.seriesError }} · {{ [...failed].map(id => byID.get(id)?.display_name ?? text.total).join('、') }}
      <ElButton link type="primary" data-testid="retry-trend" @click="retry">{{ text.retry }}</ElButton>
    </div>
    <p v-if="inconsistent.size" role="status" class="text-xs text-amber-700">{{ text.stale }}</p>
    <div class="relative h-60 min-w-0 sm:h-72">
      <p v-if="share && !compare.length" class="pt-20 text-center text-slate-500">{{ text.select }}</p>
      <div v-else-if="(!share || series.has(poolID)) && data.datasets.length && data.labels?.length" class="h-full">
        <LineChartCanvas :data="data" :options="options" />
      </div>
      <p v-else role="status" class="pt-20 text-center text-slate-500">
        {{ pending.size ? text.loading : failed.size ? text.noTrend : text.empty }}
      </p>
    </div>
    <p class="text-xs leading-relaxed text-slate-500">{{ text.compareHint }}</p>
  </section>
</template>
