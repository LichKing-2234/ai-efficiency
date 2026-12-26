<script setup lang="ts">
import { computed, onMounted, ref, shallowRef, watch } from 'vue'
import { previewAdminUserSubscriptionJob } from '@/api/adminUsers'
import { useMediaQuery } from '@/composables/useMediaQuery'
import { matchesSubscriptionTarget, useSubscriptionLabels } from '@/composables/useSubscriptionLabels'
import type { AdminManageSubscriptionsRequest, AdminSubscriptionJobPreview } from '@/types'

const props = defineProps<{
  request: AdminManageSubscriptionsRequest
  group: string
  provider: string
  criteria: string[]
  submitting: boolean
  startJob: (request: AdminManageSubscriptionsRequest, revision: string) => Promise<void>
}>()
const emit = defineEmits<{ close: [] }>()
const { t, operationName, scopeName, userCount } = useSubscriptionLabels()
const wide = useMediaQuery('(min-width: 540px)')
const operation = computed(() => operationName(props.request.operation))
const dangerous = computed(() => ['remove', 'reset_quota'].includes(props.request.operation))
const preview = shallowRef<AdminSubscriptionJobPreview | null>(null)
const loading = ref(false)
const acknowledged = ref(false)
const error = ref('')
const expanded = ref(false)
const targets = computed(() => preview.value?.targets ?? [])
const missing = computed(() => targets.value.filter(user => user.missing).length)
const linked = computed(() => targets.value.filter(user => !user.missing && (user.relay_user_id ?? 0) > 0).length)
const skipped = computed(() => targets.value.length - missing.value - linked.value)
const sharedBindings = computed(() => {
  const seen = new Set<number>()
  const shared = new Set<number>()
  if (props.request.operation !== 'extend') return shared
  for (const user of targets.value) {
    const id = user.relay_user_id
    if (user.missing || !id || id < 0) continue
    if (seen.has(id)) shared.add(id)
    seen.add(id)
  }
  return shared
})
const canSubmit = computed(() => preview.value?.revision && linked.value > 0 && !props.submitting &&
  (!dangerous.value || acknowledged.value))
const query = ref('')
const page = ref(1)
const limit = 10
const matches = computed(() => targets.value.filter(user => matchesSubscriptionTarget(user, query.value)))
const visible = computed(() => matches.value.slice((page.value - 1) * limit, page.value * limit))
const list = ref<HTMLElement>()
watch(expanded, () => { query.value = ''; page.value = 1 })
watch(query, () => { page.value = 1 })
watch([page, query], () => { if (list.value) list.value.scrollTop = 0 })

function reviewError(err: any) {
  const message = err.response?.data?.message || err.message
  if (err.response?.status === 409) return t('adminReview.changed')
  if (err.response?.status === 422 && message?.includes('maximum is 500')) return t('adminReview.tooMany')
  return message || t('adminReview.previewFailed')
}

async function review() {
  if (loading.value || props.submitting) return
  loading.value = true
  error.value = ''
  try {
    const { data } = await previewAdminUserSubscriptionJob(props.request)
    if (data.data?.revision && Array.isArray(data.data.targets)) preview.value = data.data
    else error.value = t('adminReview.previewFailed')
  } catch (err) {
    error.value = reviewError(err)
  } finally {
    loading.value = false
  }
}

async function submit() {
  if (!canSubmit.value || !preview.value) return
  try {
    await props.startJob(props.request, preview.value.revision)
  } catch (err: any) {
    preview.value = null
    acknowledged.value = false
    expanded.value = false
    error.value = reviewError(err)
  }
}
onMounted(review)
</script>

<template>
  <ElDialog
    :model-value="true"
    :title="t('adminReview.title', { operation })"
    width="min(36rem, calc(100vw - 1.5rem))"
    align-center
    append-to-body
    :close-on-click-modal="false"
    :close-on-press-escape="!submitting"
    :show-close="!submitting"
    @close="emit('close')"
  >
    <div data-testid="subscription-review" class="space-y-3 text-sm [overflow-wrap:anywhere]">
      <div class="flex flex-wrap items-start justify-between gap-x-4 gap-y-1">
        <div class="min-w-0 flex-1">
          <h3 class="text-base font-semibold text-gray-900">{{ group }}</h3>
          <p class="text-xs text-gray-500">{{ provider }} · #{{ request.group_id }}</p>
        </div>
        <strong v-if="preview" class="text-base" :class="dangerous ? 'text-red-700' : 'text-blue-700'">
          {{ userCount(targets.length) }}
        </strong>
      </div>
      <div class="flex flex-wrap gap-1.5">
        <span class="rounded bg-blue-50 px-2 py-1 text-xs text-blue-800">{{ scopeName(request.scope) }}</span>
        <span v-for="item in criteria" :key="item" class="rounded bg-gray-100 px-2 py-1 text-xs text-gray-700">{{ item }}</span>
      </div>
      <p v-if="loading" role="status">{{ t('adminReview.checking') }}</p>
      <ElAlert v-else-if="error" type="error" :title="error" :closable="false" show-icon />
      <template v-else-if="preview">
        <p v-if="targets.length === 0" role="status">{{ t('adminReview.empty') }}</p>
        <div v-else class="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span>{{ t('adminReview.linked', { count: linked }) }}</span>
          <span v-if="skipped" class="text-amber-800">{{ t('adminReview.skipped', { count: skipped }) }}</span>
          <span v-if="missing" class="text-red-700">{{ t('adminReview.missing', { count: missing }) }}</span>
          <ElButton link type="primary" data-testid="subscription-review-roster" :aria-expanded="expanded" @click="expanded = !expanded">
            {{ expanded ? t('adminReview.collapse') : t('adminReview.roster') }}
          </ElButton>
        </div>
        <p v-if="sharedBindings.size" role="alert" data-testid="subscription-shared-bindings"
          class="max-h-28 overflow-y-auto rounded-md bg-amber-50 px-3 py-2 text-amber-900">
          {{ t('adminReview.sharedRenewal') }}
          <b v-for="id in sharedBindings" :key="id" class="ml-1 inline-block">#{{ id }}</b>
        </p>
        <div v-if="expanded" class="rounded-md border border-gray-200 p-2">
          <ElInput
            v-model="query" clearable data-testid="subscription-roster-search"
            :aria-label="t('adminReview.query')" :placeholder="t('adminReview.query')"
          />
          <ul ref="list" class="mt-2 max-h-52 divide-y divide-gray-100 overflow-y-auto text-xs" tabindex="0" :aria-label="t('adminReview.roster')">
            <li v-for="user in visible" :key="user.user_id" class="flex flex-wrap items-center justify-between gap-2 px-1 py-2">
              <div class="min-w-0 flex-1">
                <b class="text-gray-900">{{ user.username }} #{{ user.user_id }}</b>
                <p v-if="user.email" class="text-gray-500">{{ user.email }}</p>
              </div>
              <span v-if="user.missing" class="text-red-700">{{ t('adminReview.missingUser') }}</span>
              <span v-else-if="(user.relay_user_id ?? 0) > 0">Relay #{{ user.relay_user_id }}</span>
              <span v-else class="text-amber-800">{{ t('adminReview.noLink') }}</span>
            </li>
            <li v-if="!visible.length" class="py-3 text-center text-gray-500">{{ t('adminReview.noMatches') }}</li>
          </ul>
          <ElPagination
            v-if="matches.length > limit" v-model:current-page="page" data-testid="subscription-roster-pagination"
            :total="matches.length" :page-size="limit" :pager-count="5" class="mt-2 justify-center"
            :layout="wide ? 'prev, pager, next' : 'prev, slot, next'"
          >
            <span class="px-2">{{ page }} / {{ Math.ceil(matches.length / limit) }}</span>
          </ElPagination>
        </div>
        <p class="rounded-md px-3 py-2" :class="dangerous ? 'bg-red-50 text-red-800' : 'bg-blue-50 text-blue-800'">
          {{ t(`adminReview.${request.operation}`, { days: request.validity_days ?? request.days ?? 0 }) }}
        </p>
        <ElCheckbox
          v-if="dangerous && linked" v-model="acknowledged" :disabled="submitting" class="review-check"
          :data-testid="request.operation === 'remove' ? 'confirm-remove-subscription' : 'confirm-reset-subscription-quota'"
        >
          {{ t('adminReview.confirm', { count: targets.length, operation }) }}
        </ElCheckbox>
      </template>
    </div>
    <template #footer>
      <div class="flex flex-wrap justify-end gap-y-2">
        <ElButton data-testid="subscription-review-back" :disabled="submitting" @click="emit('close')">{{ t('adminReview.edit') }}</ElButton>
        <ElButton v-if="error" data-testid="subscription-review-reload" type="primary" @click="review">{{ t('adminReview.reload') }}</ElButton>
        <ElButton
          v-else data-testid="manage-subscriptions-submit" :type="dangerous ? 'danger' : 'primary'"
          :disabled="!canSubmit" :loading="submitting" @click="submit"
        >
          {{ t('adminReview.submit', { operation }) }}
        </ElButton>
      </div>
    </template>
  </ElDialog>
</template>

<style scoped>
.review-check.el-checkbox {
  height: auto;
  max-width: 100%;
  white-space: normal;
}
.review-check :deep(.el-checkbox__label) {
  line-height: 1.5;
  white-space: normal;
}
</style>
