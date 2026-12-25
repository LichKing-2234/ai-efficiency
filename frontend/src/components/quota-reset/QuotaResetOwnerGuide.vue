<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from '@/i18n'
import { quotaResetMessages } from '@/locales/quotaReset'
import type { QuotaResetOwnerGuide } from '@/types'
import { createFeatureTranslator } from '@/utils/featureI18n'

const props = defineProps<{ guide: QuotaResetOwnerGuide }>()
const { t: baseT, locale } = useI18n()
const t = createFeatureTranslator(locale, baseT, 'quotaReset.', quotaResetMessages)
const creditLabels = {
  available: 'quotaReset.creditsAvailable',
  none: 'quotaReset.creditsNone',
  unknown: 'quotaReset.creditsUnknown',
} as const
const owners = computed(() => props.guide.owners ?? [])
const canCheckOwnAccount = computed(() => props.guide.enabled && !props.guide.unavailable
  && owners.value.some(owner => owner.self && owner.credits !== 'none'))
const instructions = computed(() => {
  if (props.guide.unavailable) return t('quotaReset.ownerUnavailable')
  if (!owners.value.length) return t('quotaReset.ownerMissing')
  if (!props.guide.enabled) return t('quotaReset.ownerDisabled')
  if (owners.value.every(owner => owner.credits === 'none')) return t('quotaReset.ownerEmpty')
  return t(canCheckOwnAccount.value ? 'quotaReset.ownerSelf' : 'quotaReset.ownerContact')
})
</script>

<template>
  <section data-testid="quota-reset-owner-guide" aria-live="polite" class="space-y-3 text-sm">
    <div v-if="owners.length" class="space-y-1.5">
      <h3 class="font-medium text-slate-800">{{ t('quotaReset.owners') }}</h3>
      <ul class="max-h-40 divide-y divide-slate-100 overflow-y-auto">
        <li
          v-for="(owner, index) in owners"
          :key="index"
          class="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 py-1.5"
        >
          <span class="break-all">{{ owner.self ? t('quotaReset.self', { name: owner.name }) : owner.name }}</span>
          <span class="text-xs" :class="owner.credits === 'available' ? 'text-emerald-700' : 'text-slate-600'">
            {{ t(creditLabels[owner.credits]) }}
          </span>
        </li>
      </ul>
    </div>
    <ElAlert :closable="false" :type="guide.unavailable || !guide.enabled ? 'warning' : 'info'">
      <template #title><span class="text-slate-700">{{ instructions }}</span></template>
    </ElAlert>
    <ElButton v-if="canCheckOwnAccount" tag="a" href="/usage/accounts" type="primary" plain>
      {{ t('quotaReset.myAccounts') }}
    </ElButton>
  </section>
</template>
