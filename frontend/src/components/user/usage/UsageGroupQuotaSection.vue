<script setup lang="ts">
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref } from 'vue'
import QuotaResetRequestAction from '@/components/quota-reset/QuotaResetRequestAction.vue'
import { useI18n } from '@/i18n'
import { concurrencyLabel } from '@/utils/concurrencyLabel'
import type { UserUsageGroupPoolUsageState, UserUsageGroupQuotaState } from '@/types'

const UsagePoolSnapshot = defineAsyncComponent(() => import('./UsagePoolSnapshot.vue'))

const emit = defineEmits<{ 'open-pool-details': [] }>()
const props = defineProps<{
  quotas?: UserUsageGroupQuotaState | null
  memberRoute?: boolean
  poolLoading?: boolean
  poolStale?: boolean
  poolDetails?: 'idle' | 'loading' | 'error'
  poolUsage?: UserUsageGroupPoolUsageState | null
  loading?: boolean
  rangeLabel?: string
  /** Enforcement window the parent requested; wins over the label heuristic. */
  window?: 'daily' | 'weekly' | 'monthly' | ''
  showResetRequest?: boolean
}>()

const { t } = useI18n()
const now = ref(Date.now())
let resetTimer: ReturnType<typeof setInterval> | null = null

const hideQuotas = computed(() => {
  if (props.loading) return false
  if (!props.quotas) return true
  if (props.quotas.status === 'empty') return true
  if ((props.quotas.groups?.length ?? 0) === 0 && props.quotas.status !== 'unavailable') return true
  return false
})

const skeletonCount = computed(() => {
  const count = props.quotas?.groups?.length ?? 0
  if (count > 0) return count
  return 2
})

function formatCurrency(amount: number | null | undefined, unitLabel?: string) {
  if (amount == null) return '--'
  if ((unitLabel ?? '').toUpperCase() === 'USD' || !unitLabel) return `$${amount.toFixed(2)}`
  return `${unitLabel} ${amount.toFixed(2)}`
}

function displayQuotaValue(group: NonNullable<UserUsageGroupQuotaState['groups']>[number], unitLabel?: string) {
  if (group.is_unlimited) {
    return '∞'
  }
  if (group.quota_amount == null) {
    return '-'
  }
  return formatCurrency(group.quota_amount, unitLabel)
}

function quotaValueClass(group: NonNullable<UserUsageGroupQuotaState['groups']>[number]) {
  if (group.is_unlimited) {
    return 'text-green-600'
  }
  if (group.quota_amount == null || group.quota_amount <= 0 || group.used_amount == null) {
    return 'text-gray-900'
  }
  const pct = (group.used_amount / group.quota_amount) * 100
  if (pct >= 100) return 'text-red-600'
  if (pct >= 80) return 'text-amber-500'
  return 'text-green-600'
}

function quotaUsedLabel(window?: string) {
  if (window === 'daily') return t('usageDashboard.dailyQuotaUsed')
  if (window === 'weekly') return t('usageDashboard.weeklyQuotaUsed')
  if (window === 'monthly') return t('usageDashboard.monthlyQuotaUsed')
  return t('usageDashboard.quotaUsed')
}

function windowStartLabel(value?: string | null) {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return new Intl.DateTimeFormat(undefined, {
    month: 'numeric',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(date)
}

function resetDateLabel(value?: string | null) {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(date)
}

function resetCountdown(value?: string | null) {
  if (!value) return ''
  const timestamp = Date.parse(value)
  if (!Number.isFinite(timestamp)) return ''
  const remaining = timestamp - now.value
  if (remaining <= 0) return t('usageDashboard.resetDue')
  const minutes = Math.max(1, Math.ceil(remaining / 60_000))
  if (minutes < 60) return t('usageDashboard.resetInMinutes', { count: minutes })
  const hours = Math.ceil(minutes / 60)
  if (hours < 24) return t('usageDashboard.resetInHours', { count: hours })
  return t('usageDashboard.resetInDays', { count: Math.ceil(hours / 24) })
}

function poolItem(groupID: string) {
  return props.poolUsage?.groups?.find((item) => item.group_id === groupID) ?? null
}

// The caller's own concurrency is one figure for the whole response, so it
// belongs in this section header rather than inside a single pool's tooltip.
const userConcurrency = computed(() => props.poolUsage?.user_concurrency ?? null)
const userConcurrencyUnavailable = computed(() => !props.poolUsage || props.poolUsage.status === 'unavailable' || props.poolUsage.user_concurrency_unavailable === true)

// A configured user may have a live Relay limit without any active key.
const showConcurrencyOnly = computed(() => {
  if (props.memberRoute || props.quotas?.status !== 'empty' || props.poolLoading || userConcurrencyUnavailable.value) return false
  const row = userConcurrency.value
  return row?.current_in_use != null || row?.max_capacity != null || row?.load_percentage != null || (row?.waiting_in_queue ?? 0) > 0
})

function concurrencyPercent(value?: number | null, current?: number | null, max?: number | null) {
  if (value != null && Number.isFinite(value)) return Math.round(value)
  if (current != null && max != null && max > 0) return Math.round((current / max) * 100)
  return null
}

const userConcurrencyPercent = computed(() => concurrencyPercent(
  userConcurrency.value?.load_percentage,
  userConcurrency.value?.current_in_use,
  userConcurrency.value?.max_capacity,
))

function concurrencyClass(pct: number | null) {
  if (pct == null) return 'text-gray-900'
  if (pct >= 100) return 'text-red-600'
  if (pct >= 80) return 'text-amber-600'
  return 'text-emerald-600'
}

onMounted(() => {
  resetTimer = setInterval(() => {
    now.value = Date.now()
  }, 60_000)
})

onBeforeUnmount(() => {
  if (resetTimer) clearInterval(resetTimer)
  resetTimer = null
})
</script>

<template>
  <section v-if="!hideQuotas || showConcurrencyOnly" :class="{ 'rounded-lg border border-gray-200 bg-white p-4 shadow-sm': !hideQuotas }"
    :data-testid="hideQuotas ? undefined : 'usage-group-quotas'">
    <div class="flex items-start justify-between gap-3">
      <div>
        <h2 v-if="!hideQuotas" class="text-base font-semibold text-gray-900">{{ t('usageDashboard.groupUsageQuotasTitle') }}</h2>
        <p
          v-if="!props.memberRoute"
          data-testid="usage-user-concurrency"
          class="mt-2 inline-flex flex-wrap items-baseline gap-x-2 rounded-md border border-gray-200 bg-gray-50 px-2.5 py-1 text-sm"
        >
          <span class="text-gray-500">{{ t('usageDashboard.userConcurrencyLabel') }}</span>
          <span v-if="props.poolLoading" class="text-gray-500">{{ t('usageDashboard.concurrencyLoading') }}</span>
          <span v-else-if="userConcurrencyUnavailable" class="text-gray-500">
            {{ t('usageDashboard.concurrencyUnavailable') }}
          </span>
          <span v-else-if="!userConcurrency" class="text-gray-500">
            {{ t('usageDashboard.concurrencyNoActivity') }}
          </span>
          <template v-else>
            <span :class="concurrencyClass(userConcurrencyPercent)" class="font-semibold tabular-nums">
              {{ concurrencyLabel(userConcurrency) }}
            </span>
            <span v-if="userConcurrencyPercent != null" class="text-gray-500">
              ({{ userConcurrencyPercent }}%)
            </span>
            <span v-if="(userConcurrency.waiting_in_queue ?? 0) > 0" class="text-red-600">
              {{ t('usageDashboard.concurrencyQueued', { count: userConcurrency.waiting_in_queue ?? 0 }) }}
            </span>
          </template>
        </p>
        <p v-if="props.poolStale" data-testid="pool-snapshot-status" role="status" class="mt-1 text-xs text-amber-700">
          {{ t(props.poolLoading ? 'usageDashboard.poolUpdating' : 'usageDashboard.poolPrevious') }}
        </p>
        <p v-if="!hideQuotas && !props.memberRoute" class="mt-1 text-sm text-gray-500">{{ t('usageDashboard.groupQuotasHelp') }}</p>
      </div>
      <QuotaResetRequestAction v-if="!hideQuotas && props.showResetRequest" plain />
    </div>

    <div v-if="props.loading" class="mt-4 grid grid-cols-1 gap-4 lg:grid-cols-2 2xl:grid-cols-3" data-testid="usage-group-quotas-loading">
      <article
        v-for="index in skeletonCount"
        :key="index"
        class="rounded-lg border border-gray-200 bg-gray-50 p-4"
      >
        <div class="h-3 w-16 animate-pulse rounded bg-gray-200"></div>
        <div class="mt-3 h-7 w-32 animate-pulse rounded bg-gray-200"></div>
        <div class="mt-4 h-3 w-20 animate-pulse rounded bg-gray-200"></div>
        <div class="mt-3 h-9 w-40 animate-pulse rounded bg-gray-200"></div>
      </article>
    </div>

    <ElAlert
      v-else-if="props.quotas?.status === 'unavailable'"
      class="mt-4"
      type="warning"
      :closable="false"
      :title="props.quotas?.message || t('usageDashboard.groupQuotasUnavailable')"
    />

    <div
      v-else-if="!hideQuotas"
      class="mt-4 grid grid-cols-1 gap-4 lg:grid-cols-2 2xl:grid-cols-3"
      :class="(props.quotas?.groups?.length ?? 0) === 1 ? 'max-w-xl lg:grid-cols-1 2xl:grid-cols-1' : ''"
    >
      <article
        v-for="group in props.quotas?.groups ?? []"
        :key="group.group_id"
        class="rounded-lg border border-gray-200 bg-gray-50 p-4"
      >
        <p class="text-xs font-medium uppercase tracking-wide text-gray-500">{{ group.platform }}</p>
        <h3 class="mt-2 text-lg font-semibold text-gray-900">{{ group.group_name }}</h3>
        <p class="mt-2 text-xs font-medium uppercase text-gray-500">
          {{ t('usageDashboard.selectedRangeUsage') }}
        </p>
        <p class="mt-2 text-2xl font-semibold text-gray-900" data-testid="quota-range-used">
          {{ formatCurrency(group.range_used_amount, props.quotas?.unit_label) }}
        </p>
        <p v-if="group.range_used_amount == null" class="mt-1 text-xs text-gray-500">
          {{ t('usageDashboard.rangeUsageUnavailable') }}
        </p>
        <p class="mt-3 text-xs font-medium text-gray-500" data-testid="quota-window-used">
          {{ quotaUsedLabel(props.window) }}
          <span class="ml-1 font-semibold" :class="quotaValueClass(group)">
            {{ formatCurrency(group.used_amount, props.quotas?.unit_label) }} /
            {{ displayQuotaValue(group, props.quotas?.unit_label) }}
          </span>
          <span v-if="windowStartLabel(group.window_start)" class="ml-1 font-normal text-gray-500">
            {{ t('usageDashboard.quotaSince', { time: windowStartLabel(group.window_start) }) }}
          </span>
        </p>
        <div
          v-if="resetDateLabel(group.reset_at)"
          class="mt-2 text-xs text-gray-500"
          :data-testid="`usage-subscription-reset-${group.group_id}`"
        >
          <span class="font-medium text-gray-600">{{ t('usageDashboard.subscriptionReset') }}</span>
          <time class="ml-1" :datetime="group.reset_at ?? undefined">{{ resetDateLabel(group.reset_at) }}</time>
          <span class="ml-1">({{ resetCountdown(group.reset_at) }})</span>
        </div>
        <Suspense v-if="poolItem(group.group_id)">
          <UsagePoolSnapshot
            :item="poolItem(group.group_id)!"
            :details="props.poolDetails"
            @open="emit('open-pool-details')"
          />
          <template #fallback>
            <div
              class="mt-3 rounded-md border border-dashed border-slate-200 bg-white px-3 py-2 text-xs text-slate-500"
              :data-testid="`usage-pool-loading-${group.group_id}`"
            >
              {{ t('usageDashboard.poolUsageLoading') }}
            </div>
          </template>
        </Suspense>
      </article>
    </div>
  </section>
</template>
