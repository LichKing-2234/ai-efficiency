<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useI18n } from '@/i18n'
import type { UserUsageGroupPoolUsageItem } from '@/types'

defineProps<{
  item: UserUsageGroupPoolUsageItem
}>()

const { t } = useI18n()
const now = ref(Date.now())
const detailsVisible = ref(false)
let resetTimer: ReturnType<typeof setInterval> | null = null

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

// Product names, not copy: the upstream plan tier as the vendor labels it.
const planTypeLabels: Record<string, string> = { pro: 'Pro 20x', prolite: 'Pro 5x' }

function planTypeLabel(value?: string) {
  if (!value) return ''
  return planTypeLabels[value] ?? value
}

function formatGroupRate(value?: number | null) {
  if (value == null || !Number.isFinite(value)) return '—'
  return `${(value * 100).toFixed(2)}%`
}

function formatGroupScore(value?: number | null) {
  if (value == null || !Number.isFinite(value)) return '—'
  return String(Math.round(value))
}

function groupScoreClass(value?: number | null) {
  if (value == null) return 'opacity-60'
  if (value >= 90) return 'text-emerald-300'
  if (value >= 60) return 'text-amber-300'
  return 'text-red-300'
}

function concurrencyLabel(current?: number | null, max?: number | null) {
  const used = current ?? 0
  const limit = max ?? 0
  return limit > 0 ? `${used} / ${limit}` : String(used)
}

function concurrencyPercent(value?: number | null, current?: number | null, max?: number | null) {
  if (value != null && Number.isFinite(value)) return Math.round(value)
  if (current != null && max != null && max > 0) return Math.round((current / max) * 100)
  return null
}

function concurrencyClass(pct: number | null) {
  if (pct == null) return 'opacity-70'
  if (pct >= 100) return 'text-red-300'
  if (pct >= 80) return 'text-amber-300'
  return 'text-emerald-300'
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
  <div style="position: relative; display: inline-block; max-width: 100%">
    <button
      type="button"
      class="mt-3 inline-flex min-h-11 max-w-full cursor-pointer items-center gap-2 rounded-full border border-slate-300 bg-white px-3 py-1.5 text-left text-xs text-slate-600 shadow-sm hover:bg-slate-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-600 focus-visible:ring-offset-2 md:min-h-0"
      :data-testid="`usage-pool-${item.group_id}`"
      :aria-label="`${t('usageDashboard.poolUsageBadge')} ${item.average_weekly_utilization.toFixed(1)}%, ${t('usageDashboard.poolUsageTitle')}`"
      :aria-expanded="detailsVisible"
      :aria-controls="`usage-pool-details-${item.group_id}`"
      @mouseenter="detailsVisible = true"
      @mouseleave="detailsVisible = false"
      @focus="detailsVisible = true"
      @blur="detailsVisible = false"
      @click="detailsVisible = true"
      @keydown.esc="detailsVisible = false"
    >
      <span class="font-medium">{{ t('usageDashboard.poolUsageBadge') }}</span>
      <span class="font-semibold tabular-nums text-slate-900">{{ item.average_weekly_utilization.toFixed(1) }}%</span>
    </button>

    <div
      v-show="detailsVisible"
      :id="`usage-pool-details-${item.group_id}`"
      role="tooltip"
      class="text-xs leading-5"
      style="pointer-events: none; position: absolute; z-index: 20; bottom: calc(100% + 8px); left: 0; width: min(340px, calc(100vw - 48px)); padding: 12px; border-radius: var(--el-border-radius-base); background: var(--el-text-color-primary); color: var(--el-bg-color); box-shadow: var(--el-box-shadow-light)"
      :data-testid="`usage-pool-details-${item.group_id}`"
    >
      <div class="flex items-baseline justify-between gap-3">
        <span class="font-medium">{{ t('usageDashboard.poolUsageTitle') }}</span>
        <span class="shrink-0 text-sm font-semibold tabular-nums">{{ item.average_weekly_utilization.toFixed(1) }}%</span>
      </div>
      <p class="mt-1">{{ t('usageDashboard.poolUsageCoverage', { valid: item.valid_oauth_accounts, total: item.total_active_oauth_accounts }) }}</p>
      <p class="mt-1 opacity-75">{{ t('usageDashboard.poolUsageHelp') }}</p>
      <p
        :data-testid="`usage-pool-user-concurrency-${item.group_id}`"
        class="mt-2 border-t border-white/15 pt-2"
      >
        <span class="opacity-75">{{ t('usageDashboard.poolUsageUserConcurrency') }}</span>
        <span v-if="item.user_concurrency_unavailable" class="ml-1 opacity-60">
          {{ t('usageDashboard.poolUsageAccountConcurrencyUnavailable') }}
        </span>
        <span v-else-if="!item.user_concurrency" class="ml-1 opacity-60">
          {{ t('usageDashboard.poolUsageAccountConcurrencyNoActivity') }}
        </span>
        <template v-else>
          <span
            :class="concurrencyClass(concurrencyPercent(item.user_concurrency.load_percentage, item.user_concurrency.current_in_use, item.user_concurrency.max_capacity))"
            class="ml-1 font-medium tabular-nums"
          >
            {{ concurrencyLabel(item.user_concurrency.current_in_use, item.user_concurrency.max_capacity) }}
          </span>
          <span v-if="concurrencyPercent(item.user_concurrency.load_percentage, item.user_concurrency.current_in_use, item.user_concurrency.max_capacity) != null" class="ml-1 opacity-70">
            ({{ concurrencyPercent(item.user_concurrency.load_percentage, item.user_concurrency.current_in_use, item.user_concurrency.max_capacity) }}%)
          </span>
          <span v-if="(item.user_concurrency.waiting_in_queue ?? 0) > 0" class="ml-1 text-red-300">
            {{ t('usageDashboard.poolUsageAccountConcurrencyQueued', { count: item.user_concurrency.waiting_in_queue ?? 0 }) }}
          </span>
        </template>
      </p>
      <p v-if="item.next_reset_at" class="mt-2">
        {{ t('usageDashboard.poolUsageReset') }}
        <time class="ml-1" :datetime="item.next_reset_at ?? undefined">{{ resetDateLabel(item.next_reset_at) }}</time>
        <span class="ml-1">({{ resetCountdown(item.next_reset_at) }})</span>
      </p>
      <p v-if="item.as_of" class="mt-1 opacity-60">
        {{ t('usageDashboard.poolUsageAsOf', { value: resetDateLabel(item.as_of) }) }}
      </p>
      <div v-if="item.accounts?.length" class="mt-2">
        <p class="opacity-75">{{ t('usageDashboard.poolUsageAccounts') }}</p>
        <ul class="mt-1">
          <li v-for="account in item.accounts" :key="account.id">
            <div class="break-all">
              #{{ account.id }} {{ account.name }}
              <template v-if="account.plan_type"> · {{ planTypeLabel(account.plan_type) }}</template>
            </div>
            <div v-if="account.concurrency" :data-testid="`usage-pool-concurrency-${account.id}`" class="mt-0.5 text-[11px] opacity-80">
              {{ t('usageDashboard.poolUsageAccountConcurrency') }}
              <span
                :class="concurrencyClass(concurrencyPercent(account.concurrency.load_percentage, account.concurrency.current_in_use, account.concurrency.max_capacity))"
                class="font-medium tabular-nums"
              >
                {{ concurrencyLabel(account.concurrency.current_in_use, account.concurrency.max_capacity) }}
              </span>
              <span v-if="concurrencyPercent(account.concurrency.load_percentage, account.concurrency.current_in_use, account.concurrency.max_capacity) != null">
                ({{ concurrencyPercent(account.concurrency.load_percentage, account.concurrency.current_in_use, account.concurrency.max_capacity) }}%)
              </span>
              <span v-if="(account.concurrency.waiting_in_queue ?? 0) > 0" class="ml-1 text-red-300">
                {{ t('usageDashboard.poolUsageAccountConcurrencyQueued', { count: account.concurrency.waiting_in_queue ?? 0 }) }}
              </span>
            </div>
            <div v-else class="mt-0.5 text-[11px] opacity-60">
              {{ t('usageDashboard.poolUsageAccountConcurrencyNoActivity') }}
            </div>
          </li>
        </ul>
      </div>
      <div v-if="item.group_ops" class="mt-2 border-t border-white/15 pt-2">
        <p class="flex items-baseline justify-between gap-3">
          <span class="opacity-75">{{ t('usageDashboard.poolUsageGroupHealth') }}</span>
          <span :class="groupScoreClass(item.group_ops.health_score)" class="text-sm font-semibold tabular-nums">
            {{ formatGroupScore(item.group_ops.health_score) }}
          </span>
        </p>
        <p class="mt-1 text-[11px] opacity-70">
          {{ t('usageDashboard.poolUsageGroupRate', { rate: formatGroupRate(item.group_ops.upstream_error_rate) }) }}
          · {{ t('usageDashboard.poolUsageGroupTtft', { ms: item.group_ops.ttft_p99_ms ?? '—' }) }}
        </p>
        <p class="mt-1 text-[11px] opacity-55">{{ t('usageDashboard.poolUsageGroupHealthHelp') }}</p>
      </div>
      <div v-if="item.members?.length" class="mt-2">
        <p class="opacity-75">{{ t('usageDashboard.poolUsageMembers', { count: item.members.length }) }}</p>
        <p class="mt-1 break-all">{{ item.members.join(' · ') }}</p>
      </div>
      <span aria-hidden="true" style="position: absolute; top: 100%; left: 16px; width: 0; height: 0; border: 6px solid transparent; border-top-color: var(--el-text-color-primary)"></span>
    </div>
  </div>
</template>
