<script setup lang="ts">
import { useI18n } from '@/i18n'
import { createFeatureTranslator } from '@/utils/featureI18n'
import { ownerAccountsMessages } from '@/locales/ownerAccounts'

const props = defineProps<{
  accountId: number
  operation: {
    id: number
    action: 'refresh_quota' | 'refresh_referral' | 'reset_credit' | 'send_invitation'
    status: 'running' | 'succeeded' | 'failed' | 'unknown'
    windowsReset?: number
    sent?: boolean
    errorCode?: string
  } | null
  interrupted?: boolean
  unknownReset: boolean
  unknownInvite: boolean
}>()

const emit = defineEmits<{
  'retry-poll': []
  history: []
}>()

const { t: baseT, locale } = useI18n()
const t = createFeatureTranslator(locale, baseT, 'ownerAccounts', ownerAccountsMessages)
</script>

<template>
  <div class="space-y-2">
    <ElAlert
      v-if="unknownReset || unknownInvite"
      :data-testid="`owner-account-unknown-${accountId}`"
      type="error"
      :closable="false"
      show-icon
      :title="t('ownerAccounts.unknownTitle')"
    >
      <p v-if="unknownReset" class="text-sm">{{ t('ownerAccounts.unknownReset') }}</p>
      <p v-if="unknownInvite" class="text-sm">{{ t('ownerAccounts.unknownInvite') }}</p>
    </ElAlert>

    <ElAlert
      v-if="interrupted"
      :data-testid="`owner-account-poll-interrupted-${accountId}`"
      type="warning"
      :closable="false"
      show-icon
      :title="t('ownerAccounts.pollInterruptedTitle')"
    >
      <p class="text-sm">{{ t('ownerAccounts.pollInterruptedBody') }}</p>
      <div class="mt-2 flex flex-wrap gap-2">
        <ElButton
          :data-testid="`owner-account-retry-poll-${accountId}`"
          size="small"
          @click="emit('retry-poll')"
        >
          {{ t('ownerAccounts.retry') }}
        </ElButton>
        <ElButton size="small" text @click="emit('history')">{{ t('ownerAccounts.history') }}</ElButton>
      </div>
    </ElAlert>

    <ElAlert
      v-else-if="operation && operation.status !== 'unknown'"
      :data-testid="`owner-account-operation-${accountId}`"
      :type="operation.status === 'succeeded' ? 'success' : operation.status === 'failed' ? 'error' : 'info'"
      :closable="false"
      show-icon
      :title="operation.status === 'running'
        ? t('ownerAccounts.operationRunning')
        : operation.status === 'succeeded'
          ? (operation.action === 'reset_credit'
            ? t('ownerAccounts.resetSucceeded', { count: operation.windowsReset ?? 0 })
            : t('ownerAccounts.inviteSucceeded'))
          : t('ownerAccounts.operationFailed')"
    >
      <p v-if="operation.status === 'running'" class="text-sm">{{ t('ownerAccounts.operationProgress') }}</p>
      <p v-else-if="operation.status === 'failed' && operation.errorCode" class="text-sm">{{ operation.errorCode }}</p>
    </ElAlert>
  </div>
</template>
