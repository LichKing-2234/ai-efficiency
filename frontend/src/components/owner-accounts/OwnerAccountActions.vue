<script setup lang="ts">
import { computed } from 'vue'
import { ownerAccountDateTime } from '@/utils/ownerAccounts'
import { useI18n } from '@/i18n'
import { createFeatureTranslator } from '@/utils/featureI18n'
import { ownerAccountsMessages } from '@/locales/ownerAccounts'
import type { OwnerAccount, OwnerAccountQuota, OwnerAccountReferral } from '@/types'

const props = defineProps<{
  account: OwnerAccount
  quota: OwnerAccountQuota | null
  referral: OwnerAccountReferral | null
  mutationsEnabled: boolean
  querying: boolean
  locked: boolean
  status: {
    wait: number
    running: boolean
    interrupted: boolean
    failed: { usage: boolean; quota: boolean; referral: boolean }
    review: boolean
    reviewReset: boolean
    reviewInvite: boolean
    needsUpdate: boolean
    oldQuota: boolean
    oldReferral: boolean
  }
  usageObserved?: string | null
  unknownReset: boolean
  unknownInvite: boolean
}>()

const emit = defineEmits<{
  query: []
  reset: []
  invite: []
  history: []
}>()

const { t: baseT, locale } = useI18n()
const t = createFeatureTranslator(locale, baseT, 'ownerAccounts', ownerAccountsMessages)

const resetHint = computed(() => {
  if (props.unknownReset) return t('ownerAccounts.resetBlockedUnknown')
  if (!props.quota || props.quota.reset_credits_unknown || !props.quota.observed_at) return t('ownerAccounts.resetNeedsObservation')
  if (props.quota.reset_credits_remaining <= 0) return t('ownerAccounts.resetNoCredits')
  return ''
})

const inviteHint = computed(() => {
  if (props.unknownInvite) return t('ownerAccounts.inviteBlockedUnknown')
  if (!props.referral || !props.referral.observed_at) return t('ownerAccounts.inviteNeedsObservation')
  if (props.status.oldReferral) return t('ownerAccounts.inviteObservationStale')
  if (!props.referral.eligible || !props.referral.program_id) return t('ownerAccounts.inviteUnavailable')
  if (props.referral.remaining_invites <= 0) return t('ownerAccounts.inviteNoCapacity')
  return ''
})

const badge = computed(() => {
  if (props.status.review) return t('ownerAccounts.review')
  if (props.status.interrupted) return t('ownerAccounts.pollInterruptedTitle')
  if (props.status.running) return t('ownerAccounts.actionBusy')
  if (props.querying) return t('ownerAccounts.querying')
  if (props.status.needsUpdate) return props.status.wait ? t('ownerAccounts.waiting') : t('ownerAccounts.outdated')
  if (!props.mutationsEnabled) return t('ownerAccounts.disabled')
  return resetHint.value && inviteHint.value ? t('ownerAccounts.none') : t('ownerAccounts.eligible')
})
const readings = computed(() => [
  { label: t('ownerAccounts.usage'), time: props.usageObserved, failed: props.status.failed.usage },
  { label: t('ownerAccounts.quota'), time: props.quota?.observed_at, failed: props.status.failed.quota },
  { label: t('ownerAccounts.eligibility'), time: props.referral?.observed_at, failed: props.status.failed.referral },
])
const failedSections = computed(() => readings.value.filter(reading => reading.failed)
  .map(reading => reading.label).join(locale.value === 'zh-CN' ? '、' : ', '))
const queryDisabled = computed(() => props.locked || props.querying || !!props.status.wait
  || props.status.running || props.status.interrupted)
</script>

<template>
  <div class="space-y-2">
    <div :data-testid="`owner-account-status-${account.id}`" class="space-y-2 text-xs leading-5">
      <div class="flex flex-wrap items-center gap-2">
        <ElTag :type="status.review || status.needsUpdate ? 'warning' : 'info'">{{ badge }}</ElTag>
        <span v-if="status.wait" class="text-slate-500">{{ t('ownerAccounts.cooldownLeft', { seconds: status.wait }) }}</span>
      </div>
      <p v-if="status.reviewReset && !unknownReset" class="text-amber-800">{{ t('ownerAccounts.oldReset') }}</p>
      <p v-if="status.reviewInvite && !unknownInvite" class="text-amber-800">{{ t('ownerAccounts.oldInvite') }}</p>
      <p v-if="failedSections" class="text-amber-800">{{ t('ownerAccounts.queryFailed', { sections: failedSections }) }}</p>
      <p v-else-if="status.oldQuota || status.oldReferral" class="text-amber-800">
        {{ [status.oldQuota && t('ownerAccounts.quotaOld'), status.oldReferral && t('ownerAccounts.referralOld')].filter(Boolean).join(' · ') }}
      </p>
      <p v-if="status.needsUpdate && !queryDisabled && !status.oldQuota && !status.oldReferral" class="text-amber-800">
        {{ t('ownerAccounts.missingData') }}
      </p>
      <dl class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-2 text-slate-500">
        <template v-for="reading in readings" :key="reading.label">
          <dt>{{ reading.label }}</dt>
          <dd class="text-right tabular-nums">
            <time v-if="reading.time" :datetime="reading.time">{{ ownerAccountDateTime(reading.time, locale) || '—' }}</time>
            <span v-else>{{ t('ownerAccounts.observedUnknown') }}</span>
          </dd>
        </template>
      </dl>
    </div>
    <div class="flex flex-wrap gap-2">
      <ElButton v-if="status.review" :data-testid="`owner-account-history-${account.id}`"
        size="small" type="primary" @click="emit('history')">{{ t('ownerAccounts.historyView') }}</ElButton>
      <ElButton
        :data-testid="`owner-account-query-${account.id}`"
        size="small" class="!ml-0"
        :type="status.needsUpdate && !status.wait ? 'primary' : 'default'"
        :disabled="queryDisabled"
        :loading="querying"
        @click="emit('query')"
      >
        {{ querying ? t('ownerAccounts.querying') : t('ownerAccounts.update') }}
      </ElButton>
      <ElButton
        v-if="mutationsEnabled"
        :data-testid="`owner-account-use-reset-${account.id}`"
        size="small" class="!ml-0"
        :disabled="locked || querying || status.running || !!resetHint"
        @click="emit('reset')"
      >
        {{ t('ownerAccounts.useResetCredit') }}
      </ElButton>
      <ElButton
        v-if="mutationsEnabled"
        :data-testid="`owner-account-invite-${account.id}`"
        size="small" class="!ml-0"
        :disabled="locked || querying || status.running || !!inviteHint"
        @click="emit('invite')"
      >
        {{ t('ownerAccounts.sendInvitation') }}
      </ElButton>
      <ElButton
        v-if="!status.review"
        :data-testid="`owner-account-history-${account.id}`"
        size="small" class="!ml-0"
        text
        @click="emit('history')"
      >
        {{ t('ownerAccounts.history') }}
      </ElButton>
    </div>
    <p
      v-if="mutationsEnabled && resetHint && !unknownReset"
      :data-testid="`owner-account-reset-hint-${account.id}`"
      class="text-xs text-slate-500"
    >
      {{ resetHint }}
    </p>
    <p
      v-if="mutationsEnabled && inviteHint && !unknownInvite"
      :data-testid="`owner-account-invite-hint-${account.id}`"
      class="text-xs text-slate-500"
    >
      {{ inviteHint }}
    </p>
  </div>
</template>
