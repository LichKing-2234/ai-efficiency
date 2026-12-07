<script setup lang="ts">
import { useI18n } from '@/i18n'
import { createFeatureTranslator } from '@/utils/featureI18n'
import { ownerAccountsMessages } from '@/locales/ownerAccounts'
import type { OwnerAccountHealthItem } from '@/types'

defineProps<{
  health?: OwnerAccountHealthItem | null
  loading?: boolean
  error?: string
}>()

const { t: baseT, locale } = useI18n()
const t = createFeatureTranslator(locale, baseT, 'ownerAccounts', ownerAccountsMessages)

function formatRate(value?: number | null) {
  if (value == null || !Number.isFinite(value)) return '—'
  return `${(value * 100).toFixed(1)}%`
}

function formatHealth(value?: number | null) {
  if (value == null || !Number.isFinite(value)) return '—'
  return value.toFixed(1)
}

function healthClass(value?: number | null) {
  if (value == null) return 'text-slate-500'
  if (value >= 95) return 'text-emerald-600'
  if (value >= 85) return 'text-amber-600'
  return 'text-red-600'
}
</script>

<template>
  <div
    data-testid="owner-account-current-health"
    class="rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-xs"
  >
    <div class="flex flex-wrap items-center justify-between gap-2">
      <span class="font-medium text-slate-600">{{ t('ownerAccounts.currentHealth') }}</span>
      <span v-if="loading" class="text-slate-500">{{ t('ownerAccounts.currentHealthLoading') }}</span>
    </div>
    <p v-if="error || health?.status === 'unavailable'" class="mt-1 text-slate-500">
      {{ t('ownerAccounts.currentHealthUnavailable') }}
    </p>
    <p v-else-if="!health || health.status === 'no_data' || health.upstream_error_rate == null" class="mt-1 text-slate-500">
      {{ t('ownerAccounts.currentHealthNoData') }}
    </p>
    <div v-else class="mt-1 flex flex-wrap items-baseline gap-x-4 gap-y-1">
      <span class="text-slate-600">
        {{ t('ownerAccounts.currentHealthRate', { rate: formatRate(health.upstream_error_rate) }) }}
      </span>
      <span :class="healthClass(health.health)" class="font-medium">
        {{ t('ownerAccounts.currentHealthScore', { health: formatHealth(health.health) }) }}
      </span>
    </div>
  </div>
</template>
