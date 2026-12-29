<script setup lang="ts">
import { computed, ref, useId } from 'vue'
import { useI18n } from '@/i18n'
import { quotaResetMessages } from '@/locales/quotaReset'
import type { QuotaResetRequestSummary } from '@/types'
import { createFeatureTranslator } from '@/utils/featureI18n'

const props = defineProps<{
  request: QuotaResetRequestSummary
  action: 'approve' | 'reject'
  skipsRemainingSteps?: boolean
  busy?: boolean
}>()
const emit = defineEmits<{
  confirm: [comment: string]
  cancel: []
}>()
const { t: baseT, locale } = useI18n()
const t = createFeatureTranslator(locale, baseT, 'quotaReset.', quotaResetMessages)
const comment = ref('')
const hintID = useId()
const onlyWhitespace = computed(() => comment.value.length > 0 && !comment.value.trim())
const canSubmit = computed(() => comment.value.trim().length > 0 && !props.busy)
</script>
<template>
  <ElDialog
    :model-value="true"
    append-to-body
    align-center
    width="min(28rem, calc(100vw - 2rem))"
    :title="t(action === 'approve' ? 'quotaReset.approveTitle' : 'quotaReset.rejectTitle')"
    data-testid="quota-reset-decision-dialog"
    @close="emit('cancel')"
  >
    <form role="dialog" :aria-label="t(action === 'approve' ? 'quotaReset.approveTitle' : 'quotaReset.rejectTitle')" @submit.prevent="canSubmit && emit('confirm', comment.trim())">
      <dl class="mb-4 grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-2 text-sm text-slate-900 [overflow-wrap:anywhere]">
        <dt class="text-slate-500">{{ t('quotaReset.requester') }}</dt>
        <dd>
          {{ request.requester_display_name || request.requester_email || '#' + request.requester_user_id }}
          <span v-if="request.requester_display_name && request.requester_email && request.requester_display_name !== request.requester_email"
            class="block text-slate-600">{{ request.requester_email }}</span>
        </dd>
        <dt class="text-slate-500">{{ t('quotaReset.subscriptionGroup') }}</dt>
        <dd>
          {{ request.group_name || '#' + request.group_id }}
          <span v-if="request.group_platform" class="text-slate-600"> · {{ request.group_platform }}</span>
        </dd>
        <dt class="text-slate-500">{{ t('quotaReset.reason') }}</dt>
        <dd class="whitespace-pre-wrap">{{ request.reason }}</dd>
      </dl>
      <ElAlert v-if="skipsRemainingSteps" type="warning" :closable="false" :title="t('quotaReset.adminApprovalNotice')" />
      <label class="mt-4 block">
        <span class="text-sm font-medium text-slate-700">{{ t('quotaReset.decisionComment') }}</span>
        <ElInput
          v-model="comment"
          data-testid="quota-reset-decision-comment"
          type="textarea"
          required
          aria-required="true"
          :aria-invalid="onlyWhitespace || undefined"
          :aria-describedby="onlyWhitespace ? hintID : undefined"
          :rows="4"
          class="mt-1 w-full"
          :placeholder="t('quotaReset.decisionCommentPlaceholder')"
        />
      </label>
      <p v-if="onlyWhitespace" :id="hintID" role="alert" class="mt-1 text-sm text-red-600">
        {{ t('quotaReset.commentBlank') }}
      </p>
      <div class="mt-4 flex justify-end gap-2">
        <ElButton :disabled="busy" @click="emit('cancel')">
          {{ t('settings.cancel') }}
        </ElButton>
        <ElButton
          native-type="submit"
          data-testid="quota-reset-decision-confirm"
          :type="action === 'approve' ? 'primary' : 'danger'"
          :loading="busy"
          :disabled="!canSubmit"
        >
          {{ busy ? t('settings.saving') : t(action === 'approve' ? 'quotaReset.approve' : 'quotaReset.reject') }}
        </ElButton>
      </div>
    </form>
  </ElDialog>
</template>
