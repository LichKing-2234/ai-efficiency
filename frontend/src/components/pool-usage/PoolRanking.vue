<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { Ranking } from '@/api/poolUsage'
import { usePoolText } from '@/locales/poolUsage'
import { colors, count, money, percent, ratio, type Metric } from './metrics'

const props = defineProps<{ results: Ranking }>()
const compare = defineModel<number[]>({ required: true })
const text = usePoolText()
const metric = ref<Metric>('total_tokens')
const search = ref('')
const page = ref(1)
const pageSize = 20
const ranked = computed(() => {
  const key = metric.value
  const sorted = [...props.results.items].sort((a, b) => b[key] - a[key] || a.user_id - b.user_id)
  let rank = 0
  return sorted.map((member, i) => {
    if (!i || sorted[i - 1][key] !== member[key]) rank = i + 1
    return { ...member, rank }
  })
})
const filtered = computed(() => {
  const query = search.value.trim().toLowerCase()
  return ranked.value.filter(m => m.display_name.toLowerCase().includes(query))
})
const visible = computed(() => filtered.value.slice((page.value - 1) * pageSize, page.value * pageSize))
watch([metric, search], () => { page.value = 1 })
</script>

<template>
  <section data-testid="pool-ranking" class="min-w-0 rounded-xl border border-slate-200 bg-white shadow-sm">
    <header class="flex flex-wrap items-center gap-3 px-4 py-3">
      <h2 class="mr-auto text-base font-semibold text-slate-950">{{ text.ranking }}</h2>
      <input v-model="search" data-testid="pool-search" type="search" :aria-label="text.search" :placeholder="text.search"
        class="h-8 min-w-0 flex-1 rounded border border-slate-300 px-2 focus:border-blue-500 sm:max-w-48" />
      <div class="inline-flex shrink-0 overflow-hidden rounded border border-slate-200">
        <button v-for="key in (['total_tokens','actual_cost'] as const)" :key="key" type="button"
          :data-testid="key === 'total_tokens' ? 'rank-tokens' : 'rank-cost'" :aria-pressed="metric === key"
          class="px-3 py-1.5 text-sm font-medium" :class="metric === key ? 'bg-[#409eff] text-white' : 'hover:bg-slate-50'"
          @click="metric = key">{{ key === 'total_tokens' ? text.byTokens : text.byCost }}</button>
      </div>
    </header>
    <div class="grid-row hidden bg-slate-50 text-xs font-medium text-slate-500 lg:grid">
      <span>{{ text.rank }}</span><span>{{ text.name }}</span>
      <span class="text-right">{{ text.tokens }}</span><span>{{ text.tokenShare }}</span>
      <span class="text-right">{{ text.cost }} (USD)</span><span>{{ text.costShare }}</span>
      <span class="text-center">{{ text.compare }}</span>
    </div>
    <div v-for="m in visible" :key="m.user_id" :data-pool-member="m.user_id" class="grid-row grid items-center tabular-nums">
      <span class="font-medium text-slate-500">#{{ m.rank }}</span>
      <span class="col-span-3 min-w-0 break-words font-medium text-slate-900 lg:col-auto">
        {{ m.display_name }}
        <span v-if="m.is_self" class="ml-1 rounded bg-blue-50 px-1.5 py-0.5 text-xs text-blue-600">{{ text.me }}</span>
      </span>
      <template v-for="key in (['total_tokens','actual_cost'] as const)" :key="key">
        <span class="col-span-3 min-w-0 break-words lg:col-auto lg:text-right">
          <span class="mr-1 text-xs text-slate-500 lg:hidden">{{ key === 'total_tokens' ? text.tokens : text.cost }}</span>
          {{ key === 'total_tokens' ? count.format(m[key]) : money(m[key]) }}
        </span>
        <span class="col-span-2 flex min-w-0 items-center justify-end gap-2 text-xs lg:col-auto">
          <span class="h-1.5 min-w-0 flex-1 overflow-hidden rounded-full bg-slate-100">
            <span class="block h-full rounded-full" :class="key === 'total_tokens' ? 'bg-blue-400' : 'bg-teal-500'"
              :style="{ width: (ratio(m[key], results[key]) ?? 0) + '%' }" />
          </span>
          <span class="w-14 text-right">{{ percent(ratio(m[key], results[key])) }}</span>
        </span>
      </template>
      <label class="min-h-11 lg:min-h-0 col-start-5 row-start-1 flex cursor-pointer items-center justify-end gap-1 text-xs lg:col-auto lg:row-auto lg:justify-center">
        <input v-model="compare" type="checkbox" :value="m.user_id" :aria-label="text.compare + ' ' + m.display_name"
          :disabled="compare.length >= 5 && !compare.includes(m.user_id)"
          class="size-4 cursor-pointer disabled:cursor-not-allowed"
          :style="{ accentColor: colors[compare.indexOf(m.user_id)] }" />
        <span class="lg:hidden">{{ text.compare }}</span>
      </label>
    </div>
    <p v-if="!visible.length" class="py-6 text-center text-slate-500">{{ text.none }}</p>
    <footer class="flex flex-wrap items-center gap-2 border-t border-slate-100 p-4 text-xs text-slate-500">
      <span class="mr-auto">{{ filtered.length }} {{ text.totalRows }}</span>
      <template v-if="filtered.length > pageSize">
        <button type="button" :disabled="page === 1" class="rounded border px-3 py-1 disabled:opacity-50" @click="page--">{{ text.prev }}</button>
        {{ page }} / {{ Math.ceil(filtered.length / pageSize) }}
        <button type="button" :disabled="page * pageSize >= filtered.length" class="rounded border px-3 py-1 disabled:opacity-50" @click="page++">{{ text.next }}</button>
      </template>
    </footer>
  </section>
</template>
<style scoped>
.grid-row {
  grid-template-columns: 2rem repeat(3,minmax(0,1fr)) 3.75rem;
  @apply gap-x-3 gap-y-2 border-t border-slate-100 px-4 py-3;
}
@media (min-width: 1024px) {
  .grid-row { grid-template-columns: 3rem minmax(5rem,1fr) minmax(6rem,1fr) minmax(5rem,1fr) minmax(5rem,1fr) minmax(5rem,1fr) 4rem; }
}
</style>
