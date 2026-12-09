<script setup lang="ts">
import { useI18n } from '@/i18n'
import { createFeatureTranslator } from '@/utils/featureI18n'
import { ownerAccountsMessages } from '@/locales/ownerAccounts'
import type { OwnerAccountConcurrency, OwnerUserConcurrency } from '@/types'

defineProps<{
  user?: OwnerUserConcurrency | null
  userUnavailable?: boolean
  account?: OwnerAccountConcurrency | null
  accountUnavailable?: boolean
  loading?: boolean
}>()

const { t: baseT, locale } = useI18n()
const t = createFeatureTranslator(locale, baseT, 'ownerAccounts', ownerAccountsMessages)

function usage(value?: number | null, max?: number | null) {
  const current = value ?? 0
  const limit = max ?? 0
  if (limit <= 0) return String(current)
  return `${current} / ${limit}`
}

function percent(value?: number | null, current?: number | null, max?: number | null) {
  if (value != null && Number.isFinite(value)) return Math.round(value)
  if (current != null && max != null && max > 0) return Math.round((current / max) * 100)
  return null
}

function loadClass(pct: number | null) {
  if (pct == null) return 'text-slate-500'
  if (pct >= 100) return 'text-red-600'
  if (pct >= 80) return 'text-amber-600'
  return 'text-slate-900'
}
</script>

<template>
  <div
    data-testid="owner-account-concurrency"
    class="rounded-md border border-slate-200 bg-white px-3 py-2 text-xs"
  >
    <div class="flex flex-wrap items-center justify-between gap-2">
      <span class="font-medium text-slate-600">{{ t('ownerAccounts.concurrency') }}</span>
      <span v-if="loading" class="text-slate-500">{{ t('ownerAccounts.concurrencyLoading') }}</span>
    </div>

    <dl class="mt-1 grid gap-1 sm:grid-cols-2">
      <div data-testid="owner-account-concurrency-user" class="flex items-baseline justify-between gap-2">
        <dt class="text-slate-500">{{ t('ownerAccounts.concurrencyUser') }}</dt>
        <dd class="text-right">
          <span v-if="userUnavailable" class="text-slate-500">{{ t('ownerAccounts.concurrencyUnavailable') }}</span>
          <span v-else-if="!user" class="text-slate-500">{{ t('ownerAccounts.concurrencyNoActivity') }}</span>
          <template v-else>
            <span :class="loadClass(percent(user.load_percentage, user.current_in_use, user.max_capacity))" class="font-medium tabular-nums">
              {{ usage(user.current_in_use, user.max_capacity) }}
            </span>
            <span v-if="percent(user.load_percentage, user.current_in_use, user.max_capacity) != null" class="ml-1 text-slate-500">
              ({{ percent(user.load_percentage, user.current_in_use, user.max_capacity) }}%)
            </span>
            <span v-if="(user.waiting_in_queue ?? 0) > 0" class="ml-1 text-red-600">
              {{ t('ownerAccounts.concurrencyQueued', { count: user.waiting_in_queue ?? 0 }) }}
            </span>
          </template>
        </dd>
      </div>

      <div data-testid="owner-account-concurrency-account" class="flex items-baseline justify-between gap-2">
        <dt class="text-slate-500">{{ t('ownerAccounts.concurrencyAccount') }}</dt>
        <dd class="text-right">
          <span v-if="accountUnavailable" class="text-slate-500">{{ t('ownerAccounts.concurrencyUnavailable') }}</span>
          <span v-else-if="!account" class="text-slate-500">{{ t('ownerAccounts.concurrencyNoActivity') }}</span>
          <template v-else>
            <span :class="loadClass(percent(account.load_percentage, account.current_in_use, account.max_capacity))" class="font-medium tabular-nums">
              {{ usage(account.current_in_use, account.max_capacity) }}
            </span>
            <span v-if="percent(account.load_percentage, account.current_in_use, account.max_capacity) != null" class="ml-1 text-slate-500">
              ({{ percent(account.load_percentage, account.current_in_use, account.max_capacity) }}%)
            </span>
            <span v-if="(account.waiting_in_queue ?? 0) > 0" class="ml-1 text-red-600">
              {{ t('ownerAccounts.concurrencyQueued', { count: account.waiting_in_queue ?? 0 }) }}
            </span>
          </template>
        </dd>
      </div>
    </dl>

    <p class="mt-1 text-[11px] text-slate-400">{{ t('ownerAccounts.concurrencyHelp') }}</p>
  </div>
</template>
