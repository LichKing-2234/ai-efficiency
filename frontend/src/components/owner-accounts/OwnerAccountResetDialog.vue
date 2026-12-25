<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from '@/i18n'
import { createFeatureTranslator } from '@/utils/featureI18n'
import { ownerAccountsMessages } from '@/locales/ownerAccounts'
import { ownerAccountCountdown, ownerAccountDateTime, ownerAccountUtilization } from '@/utils/ownerAccounts'
import type { OwnerAccount, OwnerAccountQuota, OwnerAccountUsage } from '@/types'

const props = defineProps<{
  open: boolean
  account: OwnerAccount
  usage: OwnerAccountUsage | null
  quota: OwnerAccountQuota | null
  submitting: boolean
  refreshing?: boolean
  cooldownUntil?: string
  error?: string
}>()

const emit = defineEmits<{
  close: []
  confirm: []
  refresh: []
}>()

const { t: baseT, locale } = useI18n()
const t = createFeatureTranslator(locale, baseT, 'ownerAccounts', ownerAccountsMessages)
const QUOTA_OBSERVATION_MAX_AGE_MS = 15 * 60 * 1000
const acknowledged = ref(false)
const now = ref(Date.now())
let freshnessTimer: ReturnType<typeof setInterval> | undefined
// One automatic observation per opening. A failed attempt must fall back to the
// stale banner instead of retrying in a loop.
let autoRefreshRequested = false

// The server gate is authoritative; this precondition only stops an obviously
// stale observation from reaching it.
const observationStale = computed(() => {
  const observed = props.quota?.observed_at
  if (!observed) return false
  const time = new Date(observed).getTime()
  return Number.isNaN(time) || now.value - time > QUOTA_OBSERVATION_MAX_AGE_MS
})
const hasFreshQuota = computed(() => !!props.quota?.observed_at && !observationStale.value)
const hasCredits = computed(() => (props.quota?.reset_credits_remaining ?? 0) > 0)
const canSubmit = computed(() => hasFreshQuota.value && hasCredits.value)
const expiries = computed(() => props.quota?.reset_credit_expiries ?? [])
const observation = computed(() => ownerAccountDateTime(props.quota?.observed_at, locale.value))

const cooldownSeconds = computed(() => {
  const until = props.cooldownUntil ? new Date(props.cooldownUntil).getTime() : Number.NaN
  if (Number.isNaN(until)) return 0
  const remaining = until - now.value
  return remaining > 0 ? Math.ceil(remaining / 1000) : 0
})
const refreshing = computed(() => props.refreshing === true)
const refreshBlocked = computed(() => refreshing.value || cooldownSeconds.value > 0 || props.submitting)
const refreshLabel = computed(() => (cooldownSeconds.value > 0
  ? t('ownerAccounts.resetRefreshCooldown', { seconds: cooldownSeconds.value })
  : t('ownerAccounts.resetRefreshNow')))
const preconditionTitle = computed(() => {
  if (refreshing.value) return t('ownerAccounts.resetRefreshing')
  return observationStale.value ? t('ownerAccounts.resetObservationStale') : t('ownerAccounts.resetPrecondition')
})

function requestObservationIfStale() {
  if (autoRefreshRequested || refreshing.value) return
  if (cooldownSeconds.value > 0) return
  if (props.quota?.observed_at && !observationStale.value) return
  autoRefreshRequested = true
  emit('refresh')
}

watch(
  () => props.open,
  (open) => {
    if (freshnessTimer) clearInterval(freshnessTimer)
    freshnessTimer = undefined
    autoRefreshRequested = false
    if (!open) return
    acknowledged.value = false
    now.value = Date.now()
    // The countdown text and the observation deadline both follow a one-second
    // tick, so a dialog left open stops admitting an aged-out observation
    // within a second instead of the previous thirty.
    freshnessTimer = setInterval(() => {
      now.value = Date.now()
    }, 1000)
    requestObservationIfStale()
  },
  { immediate: true },
)

onBeforeUnmount(() => {
  if (freshnessTimer) clearInterval(freshnessTimer)
})
</script>

<template>
  <ElDialog
    :model-value="open"
    append-to-body
    align-center
    width="min(38rem, calc(100vw - 2rem))"
    :title="t('ownerAccounts.resetDialogTitle')"
    @close="emit('close')"
  >
    <div data-testid="owner-account-reset-dialog" class="space-y-4">
      <p class="text-sm text-slate-600">{{ t('ownerAccounts.resetDialogIntro') }}</p>

      <ElAlert
        v-if="!canSubmit"
        data-testid="owner-account-reset-precondition"
        type="warning"
        :closable="false"
        show-icon
        :title="preconditionTitle"
      >
        <ElButton
          data-testid="owner-account-reset-refresh"
          size="small"
          :disabled="refreshBlocked"
          :loading="refreshing"
          @click="emit('refresh')"
        >
          {{ refreshLabel }}
        </ElButton>
      </ElAlert>

      <div v-if="usage" class="space-y-2 rounded-md border border-slate-200 bg-slate-50 p-3 text-sm">
        <p
          v-for="item in [
            { key: 'five_hour', label: t('ownerAccounts.window5h') },
            { key: 'seven_day', label: t('ownerAccounts.window7d') },
          ] as const"
          :key="item.key"
          class="flex flex-wrap justify-between gap-2"
        >
          <span class="text-slate-600">{{ item.label }}</span>
          <span class="font-medium text-slate-900">
            {{ ownerAccountUtilization(usage[item.key].utilization_percent) }}
            <template v-if="usage[item.key].resets_at">
              · {{ t('ownerAccounts.resetsIn', { duration: ownerAccountCountdown(usage[item.key].resets_at, now, t) }) }}
            </template>
          </span>
        </p>
      </div>

      <dl class="grid gap-1 text-sm">
        <div class="flex flex-wrap justify-between gap-2">
          <dt class="text-slate-500">{{ t('ownerAccounts.resetObservationLabel') }}</dt>
          <dd class="font-medium text-slate-900">{{ observation || t('ownerAccounts.observedUnknown') }}</dd>
        </div>
        <div class="flex flex-wrap justify-between gap-2">
          <dt class="text-slate-500">{{ t('ownerAccounts.resetCredits') }}</dt>
          <dd class="font-medium text-slate-900">{{ !quota || quota.reset_credits_unknown ? '—' : t('ownerAccounts.resetCreditsRemaining', { count: quota.reset_credits_remaining }) }}</dd>
        </div>
        <div class="flex flex-wrap justify-between gap-2">
          <dt class="text-slate-500">{{ t('ownerAccounts.creditExpiryLabel') }}</dt>
          <dd class="font-medium text-slate-900">
            <span v-for="(expiry, index) in expiries" :key="`${expiry}-${index}`" class="block">
              {{ ownerAccountDateTime(expiry, locale) }}
            </span>
            <span v-if="expiries.length === 0">{{ t('ownerAccounts.creditNoExpiry') }}</span>
          </dd>
        </div>
      </dl>

      <ElAlert
        v-if="quota?.auto_reset_credit"
        data-testid="owner-account-reset-caveat"
        type="info"
        :closable="false"
        :title="t('ownerAccounts.resetCaveat')"
      />
      <ElAlert
        data-testid="owner-account-reset-irreversible"
        type="warning"
        :closable="false"
        :title="t('ownerAccounts.resetIrreversible')"
      />

      <ElAlert
        v-if="error"
        data-testid="owner-account-reset-error"
        type="error"
        :closable="false"
        show-icon
        :title="error"
      />

      <ElCheckbox
        v-model="acknowledged"
        data-testid="owner-account-reset-ack"
        :disabled="!canSubmit || submitting"
      >
        {{ t('ownerAccounts.resetAcknowledge') }}
      </ElCheckbox>
    </div>

    <template #footer>
      <div class="flex justify-end gap-2">
        <ElButton :disabled="submitting" @click="emit('close')">{{ t('ownerAccounts.cancel') }}</ElButton>
        <ElButton
          data-testid="owner-account-reset-confirm"
          type="primary"
          :disabled="!acknowledged || !canSubmit || submitting"
          :loading="submitting"
          @click="emit('confirm')"
        >
          {{ submitting ? t('ownerAccounts.submitting') : t('ownerAccounts.confirmReset') }}
        </ElButton>
      </div>
    </template>
  </ElDialog>
</template>
