<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Search } from '@element-plus/icons-vue'
import { getTeamUsagePeerCredits, getTeamUsagePeers } from '@/api/teamUsage'
import UsagePairInfo from '@/components/usage/UsagePairInfo.vue'
import { useWideContentLayout } from '@/composables/useMediaQuery'
import { useI18n, type MessageKey } from '@/i18n'
import type { TeamUsageOverviewParams, TeamUsagePeer } from '@/types'
import { formatCredits, formatTokenCount } from '@/utils/formatters'

const props = defineProps<{ params: TeamUsageOverviewParams }>()
const { t, locale } = useI18n()
const wide = useWideContentLayout()
const peers = ref<TeamUsagePeer[] | null>(null)
const credits = ref(new Map<number, number | null>())
const creditsLoading = ref(false)
const failure = ref<MessageKey | null>(null)
const retry = ref(0)
const query = ref('')
const order = ref<'tokens' | 'credits' | 'name'>('tokens')
const page = ref(1)
const pageSize = 20

watch([() => props.params, retry], ([params], _, onCleanup) => {
  page.value = 1
  peers.value = null
  credits.value.clear()
  creditsLoading.value = false
  failure.value = null
  if (!params.start_date || !params.end_date || Date.parse(params.end_date) - Date.parse(params.start_date) >= 30 * 86_400_000) {
    failure.value = 'teamUsage.peerRangeLimit'
    return
  }
  // Both reads belong to one access decision. Revocation invalidates even
  // a successful sibling response, including one that finishes after abort.
  const controller = new AbortController()
  const { signal } = controller
  onCleanup(() => controller.abort())
  function fail(error: unknown, creditsOnly = false) {
    if (signal.aborted) return
    const status = (error as { response?: { status?: number } })?.response?.status
    const denied = status === 401 || status === 403 || status === 404 || status === 409
    if (creditsOnly && !denied && status !== 422 && status !== 400) return
    controller.abort()
    peers.value = null
    credits.value.clear()
    creditsLoading.value = false
    if (denied) failure.value = 'teamUsage.peerAccessChanged'
    else if (status === 422) failure.value = 'teamUsage.scopeTooLarge'
    else if (status === 400) failure.value = 'teamUsage.peerRangeLimit'
    else failure.value = 'teamUsage.unavailable'
  }

  creditsLoading.value = true
  void getTeamUsagePeers(params, signal).then(({ data }) => {
    if (signal.aborted) return
    if (!Array.isArray(data.data?.items)) return fail(null)
    peers.value = data.data.items
  }).catch((error) => fail(error))
  void getTeamUsagePeerCredits(params, signal).then(({ data }) => {
    if (signal.aborted) return
    credits.value = new Map((data.data?.items ?? []).map((row) => [row.user_id, row.credits]))
  }).catch((error) => fail(error, true)).finally(() => {
    if (!signal.aborted) creditsLoading.value = false
  })
}, { immediate: true })

const members = computed(() => (peers.value ?? []).map((peer) => ({
  ...peer, credits: credits.value.get(peer.user_id) ?? null,
})))
const self = computed(() => members.value.find((row) => row.is_self))

function aggregate(field: 'total_tokens' | 'credits') {
  const values = members.value.map((row) => row[field]).filter((n) => n != null)
  return { count: values.length, total: values.length ? values.reduce((sum, n) => sum + n, 0) : null }
}
const tokensTotal = computed(() => aggregate('total_tokens'))
const creditsTotal = computed(() => aggregate('credits'))

function tokenText(tokens: number | null) {
  return tokens == null ? t('teamUsage.peerMissing') : formatTokenCount(tokens)
}

function creditText(amount: number | null) {
  if (creditsLoading.value) return '…'
  return amount == null ? t('teamUsage.peerMissing') : formatCredits(amount)
}

const ranked = computed(() => {
  const collator = new Intl.Collator(locale.value, { numeric: true })
  const field = order.value === 'tokens' ? 'total_tokens' : 'credits'
  return [...members.value].sort((a, b) => {
    if (order.value !== 'name') {
      const difference = (b[field] ?? -1) - (a[field] ?? -1)
      if (difference) return difference
    }
    return collator.compare(a.display_name, b.display_name) || a.user_id - b.user_id
  }).map((row, index) => ({ ...row, rank: index + 1 }))
})
const filtered = computed(() => {
  const name = query.value.trim().toLocaleLowerCase()
  return ranked.value.filter((row) => row.display_name.toLocaleLowerCase().includes(name))
})
watch([query, order], () => { page.value = 1 })
const start = computed(() => (page.value - 1) * pageSize)
const visible = computed(() => filtered.value.slice(start.value, start.value + pageSize))
</script>

<template>
  <div data-testid="team-overview-content" class="space-y-4" :aria-busy="peers == null && !failure">
    <ElAlert v-if="failure" :title="t(failure)" type="warning" :closable="false" show-icon>
      <ElButton v-if="failure !== 'teamUsage.peerRangeLimit'" link type="primary" @click="retry++">
        {{ t('pagination.retry') }}
      </ElButton>
    </ElAlert>
    <ElAlert v-else-if="peers == null" type="info" :closable="false" :title="t('settings.loading')" />
    <template v-else>
      <p class="text-sm text-slate-600">{{ t('teamUsage.peerScope') }}</p>
      <section data-testid="team-overview-metrics" class="grid grid-cols-2 gap-3 md:grid-cols-3">
        <div class="rounded-lg border border-slate-200 bg-white p-4 shadow-sm">
          <div class="text-xs font-medium text-slate-500">{{ t('teamUsage.scopedMembers') }}</div>
          <div class="mt-1 text-base font-semibold tabular-nums text-slate-950 sm:text-xl">{{ members.length }}</div>
        </div>
        <div class="order-last col-span-2 rounded-lg border border-slate-200 bg-white p-4 shadow-sm md:order-none md:col-span-1">
          <div class="text-xs font-medium text-slate-500">{{ t('teamUsage.rangeTokenCreditsUsage') }}<UsagePairInfo /></div>
          <div class="mt-1 text-base font-semibold tabular-nums text-slate-950 sm:text-xl">
            <span class="whitespace-nowrap">{{ tokenText(tokensTotal.total) }}/</span><wbr><span class="whitespace-nowrap">{{ creditText(creditsTotal.total) }}</span>
          </div>
          <p v-if="tokensTotal.count < members.length || (!creditsLoading && creditsTotal.count < members.length)"
            class="mt-1 text-xs text-slate-600">
            {{ t('teamUsage.peerCoverage', { tokens: tokensTotal.count, credits: creditsLoading ? '…' : creditsTotal.count, total: members.length }) }}
          </p>
        </div>
        <div class="rounded-lg border border-slate-200 bg-white p-4 shadow-sm">
          <div class="text-xs font-medium text-slate-500">{{ t('teamUsage.myUsage') }} · Token/Credits</div>
          <div class="mt-1 text-base font-semibold tabular-nums text-slate-950 sm:text-xl">
            <template v-if="self">
              <span class="whitespace-nowrap">{{ tokenText(self.total_tokens) }}/</span><wbr><span class="whitespace-nowrap">{{ creditText(self.credits) }}</span>
            </template>
            <template v-else>{{ t('teamUsage.peerMissing') }}</template>
          </div>
        </div>
      </section>

      <section class="rounded-lg border border-slate-200 bg-white shadow-sm">
        <div class="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-4 py-3">
          <h2 class="text-base font-semibold text-slate-950">{{ t('teamUsage.memberTable') }}</h2>
          <div class="flex min-w-0 flex-wrap items-center gap-3">
            <ElInput v-model="query" clearable class="sm:!w-56" :prefix-icon="Search" data-testid="peer-search"
              :placeholder="t('teamUsage.peerSearch')" :aria-label="t('teamUsage.peerSearch')" />
            <ElRadioGroup v-model="order" :size="wide ? 'default' : 'small'" :aria-label="t('teamUsage.memberTable')">
              <ElRadioButton data-testid="team-overview-ranking-view" value="tokens">{{ t('teamUsage.rankingView') }}</ElRadioButton>
              <ElRadioButton data-testid="team-overview-credits-view" value="credits" :disabled="creditsLoading">
                {{ t('teamUsage.creditsRankingView') }}
              </ElRadioButton>
              <ElRadioButton data-testid="peer-sort-name" value="name">{{ t('teamUsage.memberName') }}</ElRadioButton>
            </ElRadioGroup>
          </div>
        </div>

        <p v-if="filtered.length === 0" class="p-4 text-sm text-slate-500">{{ t('teamUsage.peerEmpty') }}</p>
        <ElTable v-else-if="wide" :data="visible" row-key="user_id" data-testid="team-overview-ranking-table">
          <ElTableColumn label="#" prop="rank" width="76" />
          <ElTableColumn :label="t('teamUsage.memberName')" min-width="160">
            <template #default="{ row }">
              <span class="font-medium text-slate-900">{{ row.display_name }}</span>
              <ElTag v-if="row.is_self" class="ml-2" size="small" effect="plain">{{ t('teamUsage.peerSelf') }}</ElTag>
            </template>
          </ElTableColumn>
          <ElTableColumn align="right" min-width="200">
            <template #header>{{ t('teamUsage.rangeTokenCreditsUsage') }}<UsagePairInfo /></template>
            <template #default="{ row }">
              <span class="tabular-nums text-slate-900">{{ tokenText(row.total_tokens) }}/<wbr>{{ creditText(row.credits) }}</span>
            </template>
          </ElTableColumn>
        </ElTable>
        <div v-else data-testid="team-overview-ranking-table" class="divide-y divide-slate-100">
          <article v-for="row in visible" :key="row.user_id" class="space-y-2 p-4">
            <div class="flex min-w-0 items-center gap-2">
              <span class="text-sm tabular-nums text-slate-500">#{{ row.rank }}</span>
              <span class="min-w-0 break-words font-medium text-slate-900">{{ row.display_name }}</span>
              <ElTag v-if="row.is_self" size="small" effect="plain">{{ t('teamUsage.peerSelf') }}</ElTag>
            </div>
            <div class="flex flex-wrap justify-between gap-2 text-sm">
              <span class="text-slate-500">{{ t('teamUsage.rangeTokenCredits') }}</span>
              <span class="tabular-nums text-slate-900">{{ tokenText(row.total_tokens) }}/<wbr>{{ creditText(row.credits) }}</span>
            </div>
          </article>
        </div>
        <div v-if="filtered.length > pageSize" class="flex flex-wrap items-center justify-between gap-2 border-t border-slate-200 px-4 py-3">
          <span class="text-sm text-slate-500">{{ t('pagination.range', { start: start + 1, end: start + visible.length, total: filtered.length }) }}</span>
          <ElPagination v-model:current-page="page" :total="filtered.length" :page-size="pageSize"
            :layout="wide ? 'prev, pager, next' : 'prev, slot, next'" :pager-count="5">
            <span class="px-2 text-sm">{{ t('pagination.pageOf', { page, pages: Math.ceil(filtered.length / pageSize) }) }}</span>
          </ElPagination>
        </div>
      </section>
    </template>
  </div>
</template>
