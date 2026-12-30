<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { createQuotaResetRequest, getQuotaResetOptions } from '@/api/quotaReset'
import { captureSessionOwner, readBrowserSession } from '@/auth/browserSession'
import { usePageOwner } from '@/composables/usePageSession'
import { useAuthStore } from '@/stores/auth'
import { useI18n } from '@/i18n'
import { useWorkItemsStore } from '@/stores/workItems'
import type { QuotaResetOptionGroup } from '@/types'
import QuotaResetRequestModal from './QuotaResetRequestModal.vue'

defineProps<{ plain?: boolean }>()
const emit = defineEmits<{ created: [] }>()

const { t } = useI18n()
const workItems = useWorkItemsStore()
const groups = ref<QuotaResetOptionGroup[] | null>(null)
const loading = ref(false)
const submitting = ref(false)
const auth = useAuthStore()
const router = useRouter()
const pageCurrent = usePageOwner()
let disposed = false
let owner: (() => boolean) | null = null
let opener: { button: HTMLButtonElement; current: () => boolean } | null = null

function discard() {
  owner = null
  opener = null
  groups.value = null
  loading.value = false
  submitting.value = false
}

function checkOwner() {
  if (owner && !owner()) discard()
}

watch([() => auth.user?.id, () => auth.user?.role], discard, { flush: 'sync' })
onBeforeUnmount(() => {
  disposed = true
  discard()
})

async function open(event: MouseEvent) {
  if (!pageCurrent() || loading.value || submitting.value || groups.value) return
  const button = event.currentTarget
  const routeAtOpen = router?.currentRoute.value
  const sessionAtOpen = captureSessionOwner()
  if (!auth.user || auth.token !== readBrowserSession().accessToken) {
    if (!await auth.ensureUser()) {
      if (!disposed) ElMessage.error(t('auth.profileLoadFailed'))
      return
    }
    if (disposed || loading.value || groups.value) return
  }
  const current = captureSessionOwner()
  owner = current
  const actor = auth.user?.id
  const role = auth.user?.role
  opener = button instanceof HTMLButtonElement && sessionAtOpen()
    ? {
      button,
      current: () => current() && router?.currentRoute.value === routeAtOpen
        && auth.user?.id === actor && auth.user?.role === role,
    }
    : null
  loading.value = true
  try {
    const response = await getQuotaResetOptions()
    if (owner === current && current()) groups.value = response.data.data?.groups ?? []
  } catch {
    if (owner === current && current()) ElMessage.error(t('quotaReset.optionsLoadFailed'))
  } finally {
    if (owner === current) loading.value = false
  }
}

function close() {
  if (submitting.value) return
  const target = opener
  discard()
  // The conditional dialog releases its focus trap as it unmounts.
  void nextTick(() => {
    if (!target || disposed || owner || !target.current() || !pageCurrent()) return
    const { button } = target
    if (document.activeElement === document.body && button.isConnected
      && !button.matches(':disabled, [aria-disabled="true"]') && !button.closest('[inert]')) {
      button.focus({ preventScroll: true })
    }
  })
}

async function submit(payload: { group_id: string; reason: string }) {
  if (!pageCurrent()) return
  checkOwner()
  const current = owner
  if (submitting.value || !groups.value || !current || !auth.user) return
  const actor = auth.user.id
  submitting.value = true
  try {
    await createQuotaResetRequest(payload)
  } catch (error) {
    const message = (error as { response?: { data?: { message?: string } } })?.response?.data?.message
    if (owner !== current || !current()) return
    if (message === 'subscription_limit_required') {
      groups.value = null
      ElMessage.error(t('quotaReset.subscriptionLimitRequired'))
    } else {
      ElMessage.error(t('quotaReset.requestSubmitFailed'))
    }
    return
  } finally {
    if (owner === current) submitting.value = false
  }
  // The shared badge can outlive this dialog, but belongs to the same actor.
  if (!current() || auth.user?.id !== actor) return
  workItems.invalidateCounts()
  void workItems.loadCounts({ force: true })
  if (owner !== current) return
  discard()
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
    @close="close"
    @submit="submit"
  />
</template>
