<script setup lang="ts">
import { ref } from 'vue'
import { storeToRefs } from 'pinia'
import { createProvider, deleteProvider, listProviders, updateProvider } from '@/api/scmProvider'
import { useWideContentLayout } from '@/composables/useMediaQuery'
import SettingsLoadError from './SettingsLoadError.vue'
import { useSettingsRead } from './useSettingsRead'
import { useI18n } from '@/i18n'
import { useSettingsResourcesStore } from '@/stores/settingsResources'
import type { SCMProvider } from '@/types'
import { credentialKindLabel, scmProviderStatusLabel, scmProviderTypeLabel } from '@/utils/displayLabels'

const { locale, t } = useI18n()
const isDesktop = useWideContentLayout()
const settingsResources = useSettingsResourcesStore()
const { credentials } = storeToRefs(settingsResources)
const providers = ref<SCMProvider[]>([])
const confirmingProviderId = ref<number | null>(null)
const deletingProviderId = ref<number | null>(null)
const showDialog = ref(false)
const editingId = ref<number | null>(null)
const githubDefaultSSHHost = 'github.com'
const form = ref({
  name: '',
  type: 'github',
  base_url: 'https://api.github.com',
  ssh_host: githubDefaultSSHHost,
  api_credential_id: 0,
  clone_protocol: 'https' as 'https' | 'ssh',
  clone_credential_id: null as number | null,
})
const formError = ref('')
const formLoading = ref(false)

function formatDate(date: string) {
  return new Date(date).toLocaleDateString(locale.value)
}

function tableProvider(row: unknown) {
  return row as SCMProvider
}

function providerStatusType(status: string) {
  if (status === 'active') return 'success'
  if (status === 'error') return 'danger'
  return 'info'
}

const { loading, failed, load: fetchProviders, current, ownsSession } = useSettingsRead(listProviders, ({ data }) => {
  const items = Array.isArray(data.data) ? data.data : data.data?.items
  if (!Array.isArray(items)) throw new Error('Missing code platforms')
  providers.value = items
})

function closeProviderDialog() {
  showDialog.value = false
}

const pendingProvider = ref<SCMProvider>()
const credentialRequest = ref(0)

async function openDialog(provider?: SCMProvider) {
  const request = ++credentialRequest.value
  pendingProvider.value = provider
  await settingsResources.loadCredentials()
  if (!current() || request !== credentialRequest.value || settingsResources.credentialsError
    || !settingsResources.credentialsLoaded || settingsResources.credentialsLoading) return
  if (provider) openEditDialog(provider)
  else openAddDialog()
}

function openAddDialog() {
  editingId.value = null
  const defaultAPICredential = credentials.value.find((credential) => credential.kind !== 'ssh_username_with_private_key')?.id ?? 0
  form.value = {
    name: '',
    type: 'github',
    base_url: 'https://api.github.com',
    ssh_host: githubDefaultSSHHost,
    api_credential_id: defaultAPICredential,
    clone_protocol: 'https',
    clone_credential_id: null,
  }
  formError.value = ''
  showDialog.value = true
}

function openEditDialog(provider: SCMProvider) {
  editingId.value = provider.id
  const defaultAPICredential = credentials.value.find((credential) => credential.kind !== 'ssh_username_with_private_key')?.id ?? 0
  form.value = {
    name: provider.name,
    type: provider.type,
    base_url: provider.base_url,
    ssh_host: provider.ssh_host || '',
    api_credential_id: provider.api_credential_id || defaultAPICredential,
    clone_protocol: provider.clone_protocol || 'https',
    clone_credential_id: provider.clone_credential_id ?? null,
  }
  formError.value = ''
  showDialog.value = true
}

function onTypeChange() {
  if (form.value.type === 'github') {
    form.value.base_url = 'https://api.github.com'
    form.value.ssh_host = githubDefaultSSHHost
  } else {
    form.value.base_url = ''
    form.value.ssh_host = ''
  }
}

async function handleSubmit() {
  if (formLoading.value || !current()) return
  const submitted = form.value
  formError.value = ''
  if (!form.value.name) { formError.value = t('settings.nameRequired'); return }
  if (!form.value.base_url) { formError.value = t('settings.baseUrlRequired'); return }
  if (!form.value.api_credential_id) { formError.value = t('settings.apiCredentialRequired'); return }
  if (form.value.clone_protocol === 'ssh' && !form.value.clone_credential_id) { formError.value = t('settings.sshCloneCredentialRequired'); return }

  formLoading.value = true
  try {
    const fields = {
      name: submitted.name,
      base_url: submitted.base_url,
      api_credential_id: submitted.api_credential_id,
      clone_protocol: submitted.clone_protocol,
      clone_credential_id: submitted.clone_protocol === 'ssh' ? submitted.clone_credential_id : null,
    }
    const sshHost = submitted.ssh_host.trim()
    if (editingId.value) {
      const previous = providers.value.find(provider => provider.id === editingId.value)
      const { data } = await updateProvider(editingId.value, { ...fields, ssh_host: sshHost })
      const changed = previous?.api_credential_id !== (data.data?.api_credential_id ?? fields.api_credential_id)
        || (previous?.clone_credential_id ?? null) !== (data.data?.clone_credential_id ?? fields.clone_credential_id)
      if (changed && ownsSession()) settingsResources.invalidateCredentialUsage()
    } else {
      await createProvider({ ...fields, type: submitted.type, ...(sshHost ? { ssh_host: sshHost } : {}) })
      if (ownsSession()) settingsResources.invalidateCredentialUsage()
    }
    if (!current()) return
    if (form.value === submitted) showDialog.value = false
    await fetchProviders()
  } catch (error: any) {
    if (!current() || form.value !== submitted) return
    formError.value = error.response?.data?.message || t('settings.operationFailed')
  } finally {
    formLoading.value = false
  }
}

async function confirmDelete(id: number, event: MouseEvent, close: (event: MouseEvent) => void) {
  if (deletingProviderId.value !== null || !current()) return

  deletingProviderId.value = id
  try {
    await deleteProvider(id)
    if (ownsSession()) settingsResources.invalidateCredentialUsage()
    if (!current()) return
    confirmingProviderId.value = null
    close(event)
    await fetchProviders()
  } catch {
    // Keep the row available for another attempt.
  } finally {
    deletingProviderId.value = null
  }
}

function setProviderDeleteVisibility(id: number, visible: boolean) {
  if (visible) {
    confirmingProviderId.value = id
  } else if (confirmingProviderId.value === id && deletingProviderId.value === null) {
    confirmingProviderId.value = null
  }
}

function cancelProviderDelete(event: MouseEvent, close: (event: MouseEvent) => void) {
  if (deletingProviderId.value !== null) return
  confirmingProviderId.value = null
  close(event)
}
</script>

<template>
  <div class="space-y-4">
    <div class="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
      <div>
        <h2 class="text-xl font-bold text-gray-900">{{ t('settings.codePlatforms') }}</h2>
        <p class="mt-1 text-sm text-gray-500">{{ t('settings.codePlatformsHelp') }}</p>
      </div>
      <ElButton v-if="!failed && !loading && providers.length > 0" type="primary" @click="openDialog()">
        {{ t('settings.addProvider') }}
      </ElButton>
    </div>

    <SettingsLoadError
      v-if="credentialRequest && settingsResources.credentialsError"
      :resource="t('settings.credentialStore')"
      @retry="openDialog(pendingProvider)"
    />
    <div v-if="loading" class="py-12 text-center text-gray-500">{{ t('settings.loading') }}</div>

    <SettingsLoadError v-else-if="failed" :resource="t('settings.codePlatforms')" @retry="fetchProviders" />
    <div v-else class="rounded-lg bg-white shadow">
      <ElEmpty
        v-if="providers.length === 0"
        data-testid="settings-empty-code-platforms"
        :description="t('settings.noScmProviders')"
        :image-size="64"
      >
        <ElButton data-testid="settings-empty-add-platform" type="primary" @click="openDialog()">
          {{ t('settings.addProvider') }}
        </ElButton>
      </ElEmpty>
      <div v-else-if="!isDesktop" class="space-y-3 p-4">
        <article v-for="p in providers" :key="p.id" class="rounded-lg border border-gray-100 p-4">
          <div class="flex items-start justify-between gap-3">
            <div class="min-w-0">
              <div class="truncate text-sm font-medium text-gray-900">{{ p.name }}</div>
              <div class="mt-1 break-all font-mono text-xs text-gray-500">{{ p.base_url }}</div>
              <div v-if="p.ssh_host" class="mt-1 break-all font-mono text-xs text-gray-500">{{ p.ssh_host }}</div>
            </div>
            <ElTag :type="p.type === 'github' ? 'info' : 'primary'">
              {{ scmProviderTypeLabel(p.type, t) }}
            </ElTag>
          </div>
          <dl class="mt-3 grid grid-cols-2 gap-3 text-xs">
            <div>
              <dt class="text-gray-400">{{ t('settings.status') }}</dt>
              <dd class="mt-1"><ElTag :type="providerStatusType(p.status)" size="small">{{ scmProviderStatusLabel(p.status, t) }}</ElTag></dd>
            </div>
            <div>
              <dt class="text-gray-400">{{ t('settings.created') }}</dt>
              <dd class="mt-1 text-gray-800">{{ formatDate(p.created_at) }}</dd>
            </div>
          </dl>
          <div class="mt-3 flex flex-wrap gap-3 text-sm">
            <ElButton :data-testid="`provider-edit-${p.id}`" link type="primary" @click="openDialog(p)">{{ t('settings.edit') }}</ElButton>
            <ElPopconfirm
              :title="`${t('settings.confirm')} ${t('settings.delete')}?`"
              :teleported="false"
              :visible="confirmingProviderId === p.id"
              @update:visible="setProviderDeleteVisibility(p.id, $event)"
            >
              <template #reference>
                <ElButton
                  :data-testid="`provider-delete-${p.id}`"
                  :disabled="deletingProviderId !== null"
                  link
                  type="danger"
                  @click="confirmingProviderId = p.id"
                >{{ t('settings.delete') }}</ElButton>
              </template>
              <template #actions="{ confirm, cancel }">
                <ElButton
                  :data-testid="`provider-confirm-delete-${p.id}`"
                  :loading="deletingProviderId === p.id"
                  :disabled="deletingProviderId !== null"
                  link
                  type="danger"
                  @click="confirmDelete(p.id, $event, confirm)"
                >{{ t('settings.confirm') }}</ElButton>
                <ElButton
                  :data-testid="`provider-cancel-delete-${p.id}`"
                  :disabled="deletingProviderId !== null"
                  link
                  @click="cancelProviderDelete($event, cancel)"
                >{{ t('settings.cancel') }}</ElButton>
              </template>
            </ElPopconfirm>
          </div>
        </article>
      </div>
      <ElTable v-if="isDesktop && providers.length > 0" :data="providers" row-key="id" class="w-full">
        <ElTableColumn prop="name" :label="t('settings.name')" min-width="140" />
        <ElTableColumn :label="t('settings.type')" min-width="130">
          <template #default="{ row: p }">
            <ElTag :type="p.type === 'github' ? 'info' : 'primary'">
              {{ scmProviderTypeLabel(p.type, t) }}
            </ElTag>
          </template>
        </ElTableColumn>
        <ElTableColumn :label="t('settings.baseUrl')" min-width="210">
          <template #default="{ row: p }"><span class="break-all font-mono text-xs text-gray-500">{{ p.base_url }}</span></template>
        </ElTableColumn>
        <ElTableColumn :label="t('settings.sshHost')" min-width="140">
          <template #default="{ row: p }"><span class="break-all font-mono text-xs text-gray-500">{{ p.ssh_host || '—' }}</span></template>
        </ElTableColumn>
        <ElTableColumn :label="t('settings.status')" min-width="100">
          <template #default="{ row: p }">
            <ElTag :type="providerStatusType(p.status)">{{ scmProviderStatusLabel(p.status, t) }}</ElTag>
          </template>
        </ElTableColumn>
        <ElTableColumn :label="t('settings.created')" min-width="130">
          <template #default="{ row: p }">{{ formatDate(p.created_at) }}</template>
        </ElTableColumn>
        <ElTableColumn :label="t('settings.actions')" min-width="140" align="right">
          <template #default="{ row: p }">
            <div class="flex justify-end gap-1">
              <ElButton :data-testid="`provider-edit-${p.id}`" class="!ml-0" link type="primary" @click="openDialog(tableProvider(p))">{{ t('settings.edit') }}</ElButton>
              <ElPopconfirm
                :title="`${t('settings.confirm')} ${t('settings.delete')}?`"
                :teleported="false"
                :visible="confirmingProviderId === p.id"
                @update:visible="setProviderDeleteVisibility(p.id, $event)"
              >
                <template #reference>
                  <ElButton
                    :data-testid="`provider-delete-${p.id}`"
                    class="!ml-0"
                    :disabled="deletingProviderId !== null"
                    link
                    type="danger"
                    @click="confirmingProviderId = p.id"
                  >{{ t('settings.delete') }}</ElButton>
                </template>
                <template #actions="{ confirm, cancel }">
                  <ElButton
                    :data-testid="`provider-confirm-delete-${p.id}`"
                    :loading="deletingProviderId === p.id"
                    :disabled="deletingProviderId !== null"
                    link
                    type="danger"
                    @click="confirmDelete(p.id, $event, confirm)"
                  >{{ t('settings.confirm') }}</ElButton>
                  <ElButton
                    :data-testid="`provider-cancel-delete-${p.id}`"
                    :disabled="deletingProviderId !== null"
                    link
                    @click="cancelProviderDelete($event, cancel)"
                  >{{ t('settings.cancel') }}</ElButton>
                </template>
              </ElPopconfirm>
            </div>
          </template>
        </ElTableColumn>
      </ElTable>
    </div>
  </div>

  <ElDialog
    v-model="showDialog"
    data-testid="code-platform-dialog"
    :title="editingId ? t('settings.editProvider') : t('settings.addScmProvider')"
    width="min(90vw, 32rem)"
    append-to-body
    align-center
    destroy-on-close
  >
      <div class="space-y-3">
        <div>
          <label class="block text-sm font-medium text-gray-700">{{ t('settings.name') }}</label>
          <ElInput name="provider-name" v-model="form.name" placeholder="e.g. GitHub" class="mt-1" autofocus />
        </div>
        <div v-if="!editingId">
          <label class="block text-sm font-medium text-gray-700">{{ t('settings.type') }}</label>
          <ElSelect v-model="form.type" class="mt-1 w-full" :teleported="false" :aria-label="t('settings.type')" @change="onTypeChange">
            <ElOption value="github" label="GitHub" />
            <ElOption value="bitbucket_server" label="Bitbucket Server" />
          </ElSelect>
        </div>
        <div>
          <label class="block text-sm font-medium text-gray-700">{{ t('settings.baseUrl') }}</label>
          <ElInput v-model="form.base_url" placeholder="https://api.github.com" class="mt-1" />
        </div>
        <div>
          <label class="block text-sm font-medium text-gray-700">{{ t('settings.sshHost') }}</label>
          <ElInput name="provider-ssh-host" v-model="form.ssh_host" placeholder="git.example.com" class="mt-1" />
          <p class="mt-1 text-xs text-gray-400">{{ t('settings.sshHostHelp') }}</p>
        </div>
        <div>
          <label class="block text-sm font-medium text-gray-700">{{ t('settings.apiCredential') }}</label>
          <ElSelect v-model="form.api_credential_id" data-testid="provider-api-credential" class="mt-1 w-full" :teleported="false" :aria-label="t('settings.apiCredential')">
            <ElOption :value="0" :label="t('settings.selectApiCredential')" disabled />
            <ElOption v-for="credential in credentials.filter(item => item.kind !== 'ssh_username_with_private_key')" :key="credential.id" :value="credential.id" :label="`${credential.name} (${credentialKindLabel(credential.kind, t)})`" />
          </ElSelect>
        </div>
        <div>
          <label class="block text-sm font-medium text-gray-700">{{ t('settings.cloneProtocol') }}</label>
          <ElSelect v-model="form.clone_protocol" data-testid="provider-clone-protocol" class="mt-1 w-full" :teleported="false" :aria-label="t('settings.cloneProtocol')">
            <ElOption value="https" label="https" />
            <ElOption value="ssh" label="ssh" />
          </ElSelect>
        </div>
        <div v-if="form.clone_protocol === 'ssh'">
          <label class="block text-sm font-medium text-gray-700">{{ t('settings.cloneCredential') }}</label>
          <ElSelect v-model="form.clone_credential_id" data-testid="provider-clone-credential" class="mt-1 w-full" :placeholder="t('settings.selectSshCredential')" :teleported="false" :aria-label="t('settings.cloneCredential')" clearable>
            <ElOption v-for="credential in credentials.filter(item => item.kind === 'ssh_username_with_private_key')" :key="credential.id" :value="credential.id" :label="credential.name" />
          </ElSelect>
          <p class="mt-1 text-xs text-gray-400">{{ t('settings.sshCloneHelp') }}</p>
        </div>
        <ElAlert v-if="formError" type="error" :title="formError" :closable="false" />
      </div>

      <template #footer>
      <div class="mt-5 flex justify-end space-x-3">
        <ElButton @click="closeProviderDialog">{{ t('settings.cancel') }}</ElButton>
        <ElButton type="primary" :loading="formLoading" @click="handleSubmit">
          {{ editingId ? t('settings.update') : t('settings.create') }}
        </ElButton>
      </div>
      </template>
  </ElDialog>
</template>
