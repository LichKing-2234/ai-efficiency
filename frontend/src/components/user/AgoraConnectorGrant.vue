<script setup lang="ts">
import { onMounted, onScopeDispose, ref } from 'vue'
import { captureSessionOwner, onBrowserSessionTransition } from '@/auth/browserSession'
import { getAgoraGrant, issueAgoraGrant, revokeAgoraGrant, type AgoraGrantStatus } from '@/api/agoraConnector'
import { useI18n } from '@/i18n'

const { t } = useI18n()
const status = ref<AgoraGrantStatus>()
const busy = ref(false)
const failed = ref(false)
const secret = ref('')
const secretDialog = ref(false)
const copied = ref(false)
const ownsSession = captureSessionOwner()
let mounted = true
const isCurrent = () => mounted && ownsSession()

function clearSecret() {
  secret.value = ''
  copied.value = false
}

const stop = onBrowserSessionTransition(() => {
  if (!ownsSession()) {
    status.value = undefined
    secretDialog.value = false
    clearSecret()
  }
})
onScopeDispose(() => {
  mounted = false
  stop()
  clearSecret()
})

async function load() {
  busy.value = true
  failed.value = false
  try {
    const response = await getAgoraGrant(isCurrent)
    if (isCurrent()) status.value = response.data.data
  } catch {
    if (isCurrent()) failed.value = true
  } finally {
    if (isCurrent()) busy.value = false
  }
}

async function issue() {
  if (!isCurrent() || busy.value) return
  busy.value = true
  failed.value = false
  clearSecret()
  try {
    const response = await issueAgoraGrant(isCurrent)
    if (isCurrent() && response.data.data) {
      const grant = response.data.data
      status.value = { eligible: true, active: true, expires_at: grant.expires_at }
      secret.value = grant.token
      secretDialog.value = true
    }
  } catch {
    if (isCurrent()) failed.value = true
  } finally {
    if (isCurrent()) busy.value = false
  }
}

async function revoke() {
  if (!isCurrent() || busy.value) return
  busy.value = true
  failed.value = false
  clearSecret()
  try {
    await revokeAgoraGrant(isCurrent)
    if (isCurrent()) status.value = { eligible: true, active: false }
  } catch {
    if (isCurrent()) failed.value = true
  } finally {
    if (isCurrent()) busy.value = false
  }
}

async function copy() {
  if (!secret.value || !isCurrent()) return
  try {
    await navigator.clipboard.writeText(secret.value)
    if (isCurrent() && secret.value) copied.value = true
  } catch {
    if (isCurrent()) copied.value = false
  }
}

onMounted(load)
</script>

<template>
  <section class="space-y-3 rounded-lg border border-gray-200 bg-white p-5" data-testid="agora-connector-grant">
    <h2 class="text-sm font-semibold text-gray-900">Agora Connector</h2>
    <p class="text-sm text-gray-600">{{ t('agoraConnector.help') }}</p>
    <p v-if="status?.active && status.expires_at" class="text-sm text-gray-600">
      {{ t('agoraConnector.expires') }} {{ new Date(status.expires_at).toLocaleString() }}
    </p>
    <p v-if="status && !status.eligible" class="text-sm text-gray-600">{{ t('agoraConnector.unavailable') }}</p>
    <p v-if="failed" role="alert" class="text-sm text-red-700">{{ t('agoraConnector.failed') }}</p>
    <div class="flex flex-wrap gap-2">
      <ElButton v-if="failed" :disabled="busy" @click="load">{{ t('user.refresh') }}</ElButton>
      <ElButton v-if="status?.eligible && !status.active" type="primary" :loading="busy" @click="issue">
        {{ t('agoraConnector.issue') }}
      </ElButton>
      <template v-if="status?.active">
        <ElPopconfirm :title="t('agoraConnector.rotateConfirm')" @confirm="issue">
          <template #reference>
            <ElButton :disabled="busy">{{ t('agoraConnector.rotate') }}</ElButton>
          </template>
        </ElPopconfirm>
        <ElPopconfirm :title="t('agoraConnector.revokeConfirm')" @confirm="revoke">
          <template #reference>
            <ElButton type="danger" plain :disabled="busy">{{ t('agoraConnector.revoke') }}</ElButton>
          </template>
        </ElPopconfirm>
      </template>
    </div>
    <ElDialog v-model="secretDialog" :title="t('agoraConnector.issued')" append-to-body align-center width="min(34rem, 95vw)" @close="clearSecret">
      <p class="mb-3 text-sm text-gray-600">{{ t('agoraConnector.storeOnce') }}</p>
      <ElInput :model-value="secret" readonly :aria-label="t('agoraConnector.issued')" />
      <template #footer>
        <ElButton type="primary" @click="copy">{{ copied ? t('agoraConnector.copied') : t('user.copy') }}</ElButton>
        <ElButton @click="secretDialog = false">{{ t('user.cancel') }}</ElButton>
      </template>
    </ElDialog>
  </section>
</template>
