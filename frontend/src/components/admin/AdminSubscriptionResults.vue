<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useMediaQuery } from '@/composables/useMediaQuery'
import { matchesSubscriptionTarget, useSubscriptionLabels } from '@/composables/useSubscriptionLabels'
import { subscriptionResultStatusLabel } from '@/utils/displayLabels'
import type { AdminManageSubscriptionsResultRow, AdminSubscriptionJob } from '@/types'

const props = defineProps<{ job: AdminSubscriptionJob, group: string, provider: string }>()
const { t, operationName, scopeName } = useSubscriptionLabels()
const desktop = useMediaQuery('(min-width: 640px)')
const statuses = ['failed', 'skipped', 'success'] as const
const status = ref<AdminManageSubscriptionsResultRow['status'] | ''>('')
const query = ref('')
const page = ref(1)
const limit = 6
const detail = ref<AdminManageSubscriptionsResultRow>()
const root = ref<HTMLElement>()
const results = computed(() => (props.job.results ?? [])
  .filter(row => (!status.value || row.status === status.value) && matchesSubscriptionTarget(row, query.value))
  .sort((a, b) => Number(b.status === 'failed') - Number(a.status === 'failed')))
const pageCount = computed(() => Math.max(1, Math.ceil(results.value.length / limit)))
const visible = computed(() => results.value.slice((page.value - 1) * limit, page.value * limit))
const progress = computed(() => Math.min(100, Math.round(props.job.processed_count * 100 / Math.max(1, props.job.total_count))))
const message = computed(() => {
  const job = props.job
  if (job.status === 'queued' || job.status === 'running') {
    return t(job.status === 'queued' ? 'adminUsers.subscriptionJobQueued' : 'adminUsers.subscriptionJobRunning',
      { processed: job.processed_count, total: job.total_count })
  }
  if (job.status === 'completed') {
    return t('adminUsers.subscriptionJobCompleted', {
      success: job.success_count, skipped: job.skipped_count, failed: job.failed_count,
    })
  }
  if (job.status === 'abandoned') return t('adminReview.stopped')
  return t('adminUsers.subscriptionJobFailed', { message: job.last_error || t('adminUsers.unknownError') })
})

watch([query, status], () => { page.value = 1 })
watch(pageCount, count => { page.value = Math.min(page.value, count) })

async function focusResults(failures = false) {
  if (failures) {
    status.value = 'failed'
    query.value = ''
    page.value = 1
  }
  await nextTick()
  root.value?.focus({ preventScroll: true })
  root.value?.scrollIntoView?.({ block: 'start' })
}
defineExpose({ focusResults })
</script>

<template>
  <section ref="root" data-testid="subscription-job" tabindex="-1" class="mt-4 scroll-mt-16 space-y-3 rounded-lg border border-gray-200 p-3 [overflow-wrap:anywhere] focus-visible:outline-blue-500">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h3 class="text-sm font-semibold text-gray-900">
        {{ t('adminReview.task', { id: job.id }) }} · {{ operationName(job.operation) }} · {{ group }}
      </h3>
      <span class="text-xs text-gray-500">{{ provider }} · {{ scopeName(job.scope) }}</span>
    </div>
    <div role="status" class="flex flex-wrap items-center justify-between gap-1 text-sm">
      <span :class="job.status === 'abandoned' || job.status === 'failed' ? 'text-red-700' : 'text-gray-700'">{{ message }}</span>
      <span class="tabular-nums text-gray-500">{{ job.processed_count }} / {{ job.total_count }}</span>
    </div>
    <ElProgress v-if="job.status === 'queued' || job.status === 'running'" :show-text="false" :percentage="progress" />
    <div v-if="job.status !== 'completed'" class="flex flex-wrap gap-x-3 gap-y-1 text-xs">
      <span class="text-emerald-700">{{ t('adminUsers.subscriptionSuccessCount', { count: job.success_count }) }}</span>
      <span class="text-gray-500">{{ t('adminUsers.subscriptionSkippedCount', { count: job.skipped_count }) }}</span>
      <span class="text-red-700">{{ t('adminUsers.subscriptionFailedCount', { count: job.failed_count }) }}</span>
    </div>
    <template v-if="job.results?.length">
      <div class="grid gap-2 sm:grid-cols-[minmax(0,1fr)_10rem]">
        <ElInput v-model="query" clearable data-testid="subscription-results-search" :placeholder="t('adminReview.query')" :aria-label="t('adminReview.query')" />
        <ElSelect v-model="status" data-testid="subscription-results-status" :aria-label="t('adminReview.status')">
          <ElOption value="" data-testid="subscription-status-all" :label="t('adminReview.all')" />
          <ElOption
            v-for="kind in statuses" :key="kind" :value="kind" :data-testid="`subscription-status-${kind}`"
            :label="subscriptionResultStatusLabel(kind, t)"
          />
        </ElSelect>
      </div>
      <div class="divide-y divide-gray-100 text-sm">
        <div
          v-for="row in visible" :key="row.user_id" :data-testid="`subscription-result-${row.user_id}`"
          class="grid items-center gap-x-3 gap-y-1 py-2 sm:grid-cols-[minmax(0,2fr)_7rem_minmax(0,3fr)]"
        >
          <div class="min-w-0">
            <ElButton link type="primary" class="result-name" @click="detail = row">
              {{ row.username || row.email || `#${row.user_id}` }}
            </ElButton>
            <p v-if="row.email && row.username" class="mt-0.5 text-xs text-gray-500">{{ row.email }}</p>
          </div>
          <ElTag class="w-fit" :type="row.status === 'failed' ? 'danger' : row.status === 'skipped' ? 'info' : 'success'">
            {{ subscriptionResultStatusLabel(row.status, t) }}
          </ElTag>
          <p v-if="row.message" class="line-clamp-2 text-xs text-gray-600">{{ row.message }}</p>
        </div>
        <p v-if="!visible.length" class="py-5 text-center text-gray-500">{{ t('adminReview.noMatches') }}</p>
      </div>
      <ElPagination
        v-if="pageCount > 1" v-model:current-page="page" data-testid="subscription-results-pagination"
        :total="results.length" :page-size="limit" :pager-count="5" class="justify-center"
        :layout="desktop ? 'prev, pager, next' : 'prev, slot, next'"
      >
        <span class="px-2">{{ page }} / {{ pageCount }}</span>
      </ElPagination>
    </template>
  </section>
  <ElDrawer
    :model-value="!!detail" :title="t('adminReview.detail')" size="min(27rem, 100vw)" append-to-body
    @close="detail = undefined"
  >
    <div v-if="detail" data-testid="subscription-result-detail" class="space-y-4 text-sm [overflow-wrap:anywhere]">
      <div>
        <h3 class="text-lg font-semibold">{{ detail.username }} #{{ detail.user_id }}</h3>
        <p v-if="detail.email" class="text-gray-500">{{ detail.email }}</p>
      </div>
      <dl class="grid grid-cols-[auto_minmax(0,1fr)] gap-3">
        <dt class="text-gray-500">Relay ID</dt><dd>{{ detail.relay_user_id || t('adminReview.noLink') }}</dd>
        <dt class="text-gray-500">{{ t('adminReview.task', { id: job.id }) }}</dt><dd>{{ operationName(job.operation) }} · {{ scopeName(job.scope) }}</dd>
        <dt class="text-gray-500">{{ t('adminReview.provider') }}</dt><dd>{{ provider }}</dd>
        <dt class="text-gray-500">{{ t('adminReview.group') }}</dt><dd>{{ group }} · #{{ job.group_id }}</dd>
      </dl>
      <div class="rounded-md p-3" :class="detail.status === 'failed' ? 'bg-red-50 text-red-800' : 'bg-gray-50 text-gray-800'">
        <b>{{ subscriptionResultStatusLabel(detail.status, t) }}</b>
        <p v-if="detail.message" class="mt-1 whitespace-pre-wrap">{{ detail.message }}</p>
      </div>
      <ElButton data-testid="subscription-results-back" @click="detail = undefined">{{ t('adminReview.back') }}</ElButton>
    </div>
  </ElDrawer>
</template>

<style scoped>
.result-name.el-button {
  max-width: 100%;
  height: auto;
  white-space: normal;
  text-align: left;
}
</style>
