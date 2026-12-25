<script setup lang="ts">
import { computed } from 'vue'
import { formatBeijingDateTime } from '@/utils/opsMonitoring'
import type { TreeAccountMetric } from '@/composables/useRelayTreeMetrics'

const props = defineProps<{
  accounts: { id: number }[]
  metrics?: Record<number, TreeAccountMetric>
  health?: number
  healthAt?: string
  generatedAt?: string
  cost?: number
  target?: number
}>()

const summary = computed(() => {
  const readings = props.accounts.map(account => props.metrics?.[account.id])
  // Only complete observations are totals. Preserve real zeroes.
  function aggregate(key: 'current' | 'max' | 'reset' | 'used5h' | 'used7d', op: (a: number, b: number) => number) {
    const values = readings.map(row => row?.[key])
    return values.length && values.every((n): n is number => n !== undefined) ? values.reduce((a, b) => op(a, b)) : undefined
  }
  const sum = (a: number, b: number) => a + b
  return {
    visible: readings.some(Boolean) || props.health !== undefined || props.cost !== undefined,
    current: aggregate('current', sum),
    max: aggregate('max', sum),
    reset: aggregate('reset', sum),
    used5h: aggregate('used5h', Math.min),
    used7d: aggregate('used7d', Math.min),
  }
})
</script>

<template>
  <div v-if="summary.visible" class="flex flex-wrap gap-3 px-2 pb-1 text-[9px] text-slate-500" data-testid="tree-group-metrics">
    <span title="组内账号的并发快照合计，非实时值">并发 <b class="text-slate-700">{{ summary.current ?? '—' }}/{{ summary.max ?? '—' }}</b></span>
    <span v-if="summary.used7d !== undefined">7d 最低余量 <b class="text-slate-700">{{ summary.used7d }}%</b></span>
    <span v-if="summary.used5h !== undefined">5h 最低余量 <b class="text-slate-700">{{ summary.used5h }}%</b></span>
    <span title="组内账号的可用重置券合计">重置券 <b class="text-slate-700">{{ summary.reset ?? '—' }}</b></span>
    <span v-if="health !== undefined" :title="'健康度快照 · ' + (healthAt || '时间未知')">组健康 <b class="text-slate-700">{{ health }}</b> · 1h</span>
    <span v-if="cost !== undefined" :title="'方案内成员在本平台近 30 个 UTC 日的实付费用，含未纳管成员。斜线后为规划目标 · 方案生成于 ' + (formatBeijingDateTime(generatedAt) || '时间未知')">30天 <b class="text-slate-700">${{ cost.toFixed(2) }}</b><template v-if="target && target > 0">/{{ target.toFixed(2) }}</template></span>
  </div>
</template>
