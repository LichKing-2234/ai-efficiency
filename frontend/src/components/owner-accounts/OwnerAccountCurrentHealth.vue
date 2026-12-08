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

function formatScore(value?: number | null) {
  if (value == null || !Number.isFinite(value)) return '—'
  return String(Math.round(value))
}

function scoreClass(value?: number | null) {
  if (value == null) return 'text-slate-500'
  if (value >= 90) return 'text-emerald-600'
  if (value >= 60) return 'text-amber-600'
  return 'text-red-600'
}

function formatRate(value?: number | null) {
  if (value == null || !Number.isFinite(value)) return '—'
  return `${(value * 100).toFixed(2)}%`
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
    <p v-if="error || (health && !health.group_ops)" class="mt-1 text-slate-500">
      {{ t('ownerAccounts.currentHealthUnavailable') }}
    </p>
    <div v-else-if="health?.group_ops" class="mt-1 flex flex-wrap items-baseline gap-x-4 gap-y-1">
      <span :class="scoreClass(health.group_ops.health_score)" class="text-base font-semibold">
        {{ t('ownerAccounts.currentHealthScore', { health: formatScore(health.group_ops.health_score) }) }}
      </span>
      <span class="text-slate-600">
        {{ t('ownerAccounts.currentHealthRate', { rate: formatRate(health.group_ops.upstream_error_rate) }) }}
      </span>
      <span class="text-slate-500">
        {{ t('ownerAccounts.currentHealthTtft', { ms: health.group_ops.ttft_p99_ms ?? '—' }) }}
      </span>
    </div>
    <p class="mt-1 text-[11px] text-slate-400">{{ t('ownerAccounts.currentHealthScope') }}</p>
  </div>
</template>
