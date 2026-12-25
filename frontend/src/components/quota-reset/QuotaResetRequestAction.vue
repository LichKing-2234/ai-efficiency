<script setup lang="ts">
import { defineAsyncComponent, onBeforeUnmount, ref } from 'vue'
import { createQuotaResetRequest, getQuotaResetOptions } from '@/api/quotaReset'
import { useI18n } from '@/i18n'
import { useWorkItemsStore } from '@/stores/workItems'
import type { QuotaResetOptionGroup } from '@/types'

defineProps<{ plain?: boolean }>()
const emit = defineEmits<{ created: [] }>()

const { t } = useI18n()
const workItems = useWorkItemsStore()
const loadModal = () => import('./QuotaResetRequestModal.vue')
const QuotaResetRequestModal = defineAsyncComponent(loadModal)
const groups = ref<QuotaResetOptionGroup[] | null>(null)
const loading = ref(false)
const submitting = ref(false)
let disposed = false
onBeforeUnmount(() => { disposed = true })

async function open() {
  if (loading.value || submitting.value || groups.value) return
  loading.value = true
  try {
    const [response] = await Promise.all([getQuotaResetOptions(), loadModal()])
    if (!disposed) groups.value = response.data.data?.groups ?? []
  } catch {
    if (!disposed) ElMessage.error(t('quotaReset.optionsLoadFailed'))
  } finally {
    loading.value = false
  }
}

async function submit(payload: { group_id: string; reason: string }) {
  if (submitting.value || !groups.value) return
  submitting.value = true
  try {
    await createQuotaResetRequest(payload)
  } catch (error) {
    const message = (error as { response?: { data?: { message?: string } } })?.response?.data?.message
    if (disposed) return
    if (message === 'subscription_limit_required') {
      groups.value = null
      ElMessage.error(t('quotaReset.subscriptionLimitRequired'))
    } else {
      ElMessage.error(t('quotaReset.requestSubmitFailed'))
    }
    return
  } finally {
    submitting.value = false
  }
  if (disposed) return
  groups.value = null
  workItems.invalidateCounts()
  void workItems.loadCounts({ force: true })
  ElMessage.success(t('quotaReset.requestSubmitted'))
  emit('created')
}
</script>

<template>
  <ElButton
    type="primary"
    :plain="plain"
    class="shrink-0"
    data-testid="open-quota-reset-request"
    :loading="loading"
    :disabled="loading || submitting"
    @click="open"
  >
    {{ t('quotaReset.requestReset') }}
  </ElButton>
  <QuotaResetRequestModal
    v-if="groups"
    open
    :groups="groups"
    :submitting="submitting"
    @close="!submitting && (groups = null)"
    @submit="submit"
  />
</template>
