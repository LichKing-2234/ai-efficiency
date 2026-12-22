<script setup lang="ts">
import { isAxiosError } from 'axios'
import { computed, onScopeDispose, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import {
  approveAutoWonderTaskReview,
  previewAutoWonderTaskReview,
  resolveAutoWonderTaskReview,
  type AutoWonderTaskPreview,
  type AutoWonderTaskReview,
} from '@/api/autoWonderTaskReview'
import { onBrowserSessionTransition, readBrowserSession } from '@/auth/browserSession'
import AuthShell from '@/components/AuthShell.vue'
import { useI18n, type MessageKey } from '@/i18n'

const microsPerUnit = 1_000_000
const maximumLifetimeMs = 24 * 60 * 60 * 1000
const route = useRoute()
const { locale, t } = useI18n()

const reviewCode = computed(() => {
  const code = route.query.review
  return typeof code === 'string' && /^[a-zA-Z0-9_-]{43}$/.test(code) ? code : ''
})
const sessionGeneration = ref(readBrowserSession().generation)
const stopSessionTransition = onBrowserSessionTransition((event) => {
  sessionGeneration.value = event.current.generation
})
onScopeDispose(stopSessionTransition)

const review = ref<AutoWonderTaskReview | null>(null)
const preview = ref<AutoWonderTaskPreview | null>(null)
const activity = ref<'resolve' | 'preview' | 'approve' | null>('resolve')
const outcome = ref<'approved' | 'bound' | 'unknown' | null>(null)
const notice = ref<MessageKey | null>(null)
const budget = ref('')
const expires = ref('')
let activeReview: AbortController | null = null

function amount(micros: number) {
  const whole = Math.floor(micros / microsPerUnit)
  const fraction = String(micros % microsPerUnit).padStart(6, '0').replace(/0+$/, '')
  return fraction ? `${whole}.${fraction}` : String(whole)
}

function parseBudget(value: string) {
  const parts = /^(\d{0,13})(?:\.(\d{1,6}))?$/.exec(value)
  if (!parts || !value) return null
  const micros = Number(parts[1]) * microsPerUnit + Number((parts[2] || '').padEnd(6, '0'))
  return Number.isSafeInteger(micros) ? micros : null
}

function localInputTime(date: Date) {
  const local = new Date(date.getTime() - date.getTimezoneOffset() * 60_000)
  return local.toISOString().slice(0, 16)
}

function displayTime(value: string) {
  return new Intl.DateTimeFormat(locale.value, {
    year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', timeZoneName: 'short',
  }).format(new Date(value))
}

function errorCode(error: unknown) {
  return isAxiosError<{ code?: string }>(error) ? error.response?.data?.code : undefined
}

function validReview(data: AutoWonderTaskReview) {
  return data && typeof data.root_dispatch === 'string' && /^[1-9]\d*$/.test(data.root_dispatch)
    && Number.isSafeInteger(data.operation_maximum_micros) && data.operation_maximum_micros > 0
    && Number.isSafeInteger(data.grant_maximum_micros) && data.grant_maximum_micros >= data.operation_maximum_micros
    && Date.parse(data.review_expires_at) > Date.now()
}

watch([reviewCode, sessionGeneration], async ([code], _, onCleanup) => {
  const controller = new AbortController()
  activeReview = controller
  onCleanup(() => controller.abort())
  review.value = null
  preview.value = null
  outcome.value = null
  notice.value = null
  budget.value = ''
  expires.value = ''
  activity.value = null
  if (!code) {
    notice.value = 'autoWonderReview.unavailable'
    return
  }
  if (!readBrowserSession().accessToken) return

  activity.value = 'resolve'
  try {
    const data = await resolveAutoWonderTaskReview(code, controller.signal)
    if (controller.signal.aborted) return
    if (!validReview(data)) {
      notice.value = 'autoWonderReview.unavailable'
      return
    }
    review.value = data
    budget.value = amount(data.operation_maximum_micros)
    expires.value = localInputTime(new Date(Date.now() + 60 * 60 * 1000))
  } catch (error) {
    if (controller.signal.aborted) return
    notice.value = errorCode(error) === 'TASK_REVIEW_NOT_FOUND'
      ? 'autoWonderReview.unavailable' : 'autoWonderReview.cannotLoad'
  } finally {
    if (!controller.signal.aborted) activity.value = null
  }
}, { immediate: true, flush: 'sync' })

watch([budget, expires], () => {
  preview.value = null
}, { flush: 'sync' })

function presentError(error: unknown, confirming: boolean) {
  switch (errorCode(error)) {
    case 'TASK_REVIEW_NOT_FOUND':
      review.value = null
      notice.value = 'autoWonderReview.unavailable'
      break
    case 'TASK_EMPLOYEE_OR_RELAY_INELIGIBLE':
      notice.value = 'autoWonderReview.ineligible'
      break
    case 'TASK_GRANT_ALREADY_BOUND':
      outcome.value = 'bound'
      break
    case 'TASK_GRANT_PREVIEW_CHANGED':
      notice.value = 'autoWonderReview.previewAgain'
      break
    case 'INVALID_TASK_BUDGET_OR_EXPIRY':
      notice.value = 'autoWonderReview.invalidTerms'
      break
    default:
      if (confirming) outcome.value = 'unknown'
      else notice.value = 'autoWonderReview.cannotPreview'
  }
}

async function reviewTerms() {
  const current = review.value
  const signal = activeReview?.signal
  if (!current || !signal || signal.aborted || activity.value || outcome.value) return

  notice.value = null
  preview.value = null
  const requestedBudget = parseBudget(budget.value)
  const requestedExpiry = Date.parse(expires.value)
  const now = Date.now()
  if (requestedBudget === null || requestedBudget < current.operation_maximum_micros
    || requestedBudget > current.grant_maximum_micros || !Number.isFinite(requestedExpiry)
    || requestedExpiry <= now || requestedExpiry > now + maximumLifetimeMs) {
    notice.value = 'autoWonderReview.invalidTerms'
    return
  }

  const expiry = new Date(requestedExpiry).toISOString().replace('.000Z', 'Z')
  activity.value = 'preview'
  try {
    const data = await previewAutoWonderTaskReview(
      reviewCode.value, { budget_micros: requestedBudget, expires_at: expiry }, signal,
    )
    if (signal.aborted) return
    if (data.root_dispatch !== current.root_dispatch || data.budget_micros !== requestedBudget
      || Date.parse(data.expires_at) !== requestedExpiry || !(Date.parse(data.preview_expires_at) > Date.now())
      || !data.preview_binding || (data.billing_bucket !== 'wallet' && data.billing_bucket !== 'subscription')
      || (data.billing_bucket === 'subscription' && !data.subscription_id)) {
      notice.value = 'autoWonderReview.previewAgain'
      return
    }
    if (parseBudget(budget.value) === requestedBudget && Date.parse(expires.value) === requestedExpiry) {
      preview.value = data
    }
  } catch (error) {
    if (!signal.aborted) presentError(error, false)
  } finally {
    if (!signal.aborted) activity.value = null
  }
}

async function confirmApproval() {
  const selected = preview.value
  const signal = activeReview?.signal
  if (!selected || !signal || signal.aborted || activity.value || outcome.value) return

  if (Date.parse(selected.preview_expires_at) <= Date.now()) {
    preview.value = null
    notice.value = 'autoWonderReview.previewAgain'
    return
  }

  activity.value = 'approve'
  notice.value = null
  try {
    const result = await approveAutoWonderTaskReview(reviewCode.value, selected, signal)
    if (!signal.aborted) outcome.value = result.status === 'approved' ? 'approved' : 'unknown'
  } catch (error) {
    if (!signal.aborted) presentError(error, true)
  } finally {
    if (!signal.aborted) {
      preview.value = null
      activity.value = null
    }
  }
}
</script>

<template>
  <AuthShell
    title-key="autoWonderReview.title"
    subtitle-key="autoWonderReview.subtitle"
    eyebrow-key="auth.authorizeEyebrow"
  >
    <p v-if="activity === 'resolve'" role="status" class="text-sm text-slate-600">
      {{ t('autoWonderReview.loading') }}
    </p>

    <el-alert
      v-if="notice"
      :closable="false"
      :title="t(notice)"
      type="warning"
      show-icon
      class="mb-4"
    />

    <el-alert
      v-if="outcome"
      :closable="false"
      :title="t(outcome === 'approved' ? 'autoWonderReview.approved'
        : outcome === 'bound' ? 'autoWonderReview.alreadyBound' : 'autoWonderReview.approvalUnknown')"
      :type="outcome === 'approved' ? 'success' : 'warning'"
      show-icon
    />

    <template v-else-if="review">
      <div class="mb-4 flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-3 text-sm">
        <span class="text-slate-600">{{ t('autoWonderReview.rootDispatch') }}</span>
        <bdi class="font-semibold text-slate-900">{{ review.root_dispatch }}</bdi>
      </div>

      <form class="space-y-3" @submit.prevent="reviewTerms">
        <div>
          <label for="auto-wonder-budget" class="mb-1 block text-sm font-medium text-slate-800">
            {{ t('autoWonderReview.budget') }}
          </label>
          <input
            id="auto-wonder-budget"
            v-model="budget"
            required
            inputmode="decimal"
            aria-describedby="auto-wonder-budget-range"
            :disabled="activity !== null"
            class="w-full rounded border border-slate-300 px-3 py-2 text-sm"
          />
          <p id="auto-wonder-budget-range" class="mt-1 text-xs text-slate-600">
            {{ t('autoWonderReview.budgetRange', {
              min: amount(review.operation_maximum_micros), max: amount(review.grant_maximum_micros),
            }) }}
          </p>
        </div>
        <div>
          <label for="auto-wonder-expiry" class="mb-1 block text-sm font-medium text-slate-800">
            {{ t('autoWonderReview.expiryLocal') }}
          </label>
          <input
            id="auto-wonder-expiry"
            v-model="expires"
            required
            type="datetime-local"
            :disabled="activity !== null"
            class="w-full rounded border border-slate-300 px-3 py-2 text-sm"
          />
        </div>
        <el-button
          native-type="submit"
          :loading="activity === 'preview'"
          :disabled="activity !== null"
          :type="preview ? 'default' : 'primary'"
          class="w-full"
        >
          {{ t('autoWonderReview.preview') }}
        </el-button>
      </form>

      <section v-if="preview" class="mt-5 space-y-3 rounded-md border border-slate-200 p-4">
        <h2 class="text-sm font-semibold text-slate-900">{{ t('autoWonderReview.terms') }}</h2>
        <dl class="grid grid-cols-2 gap-2 text-sm text-slate-700">
          <dt>{{ t('autoWonderReview.billing') }}</dt>
          <dd class="break-words font-medium">
            {{ preview.billing_bucket === 'wallet' ? t('autoWonderReview.wallet')
              : t('autoWonderReview.subscription', { id: preview.subscription_id ?? '' }) }}
          </dd>
          <dt>{{ t('autoWonderReview.provider') }}</dt>
          <dd><bdi>{{ preview.provider_id }}</bdi></dd>
          <dt>{{ t('autoWonderReview.group') }}</dt>
          <dd><bdi>{{ preview.group_id }}</bdi></dd>
          <dt>{{ t('autoWonderReview.keyRef') }}</dt>
          <dd><bdi>{{ preview.key_id }}</bdi></dd>
          <dt>{{ t('autoWonderReview.model') }}</dt>
          <dd class="break-words"><bdi>{{ preview.model }}</bdi></dd>
          <dt>{{ t('autoWonderReview.protocol') }}</dt>
          <dd class="break-words"><bdi>{{ preview.protocol }}</bdi></dd>
          <dt>{{ t('autoWonderReview.budget') }}</dt>
          <dd class="font-medium"><bdi>{{ amount(preview.budget_micros) }}</bdi></dd>
          <dt>{{ t('autoWonderReview.operationMaximum') }}</dt>
          <dd><bdi>{{ amount(preview.operation_maximum_micros) }}</bdi></dd>
          <dt>{{ t('autoWonderReview.expiry') }}</dt>
          <dd>{{ displayTime(preview.expires_at) }}</dd>
        </dl>
        <el-button type="primary" :loading="activity === 'approve'" :disabled="activity !== null"
          class="w-full" @click="confirmApproval">
          {{ t('autoWonderReview.approve') }}
        </el-button>
      </section>
    </template>
  </AuthShell>
</template>
