<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, useId } from 'vue'
import {
  getQuotaResetApproverConfigs,
  getQuotaResetNotificationSettings,
  listQuotaResetApproverCandidates,
  saveQuotaResetApproverConfigs,
  testQuotaResetNotificationSettings,
  updateQuotaResetNotificationSettings,
} from '@/api/quotaReset'
import SettingsLoadError from './SettingsLoadError.vue'
import { useSettingsRead } from './useSettingsRead'
import AdminDepartmentPicker from '@/components/admin/AdminDepartmentPicker.vue'
import { useWideContentLayout } from '@/composables/useMediaQuery'
import { useI18n } from '@/i18n'
import { useSettingsResourcesStore } from '@/stores/settingsResources'
import { quotaResetSettingsMessages } from '@/locales/quotaResetSettings'
import { createFeatureTranslator } from '@/utils/featureI18n'
import type {
  AdminDepartmentOption,
  Credential,
  QuotaResetApproverCandidate,
  QuotaResetApproverConfig,
  QuotaResetApproverConfigInput,
  QuotaResetApproverConfigListResponse,
  QuotaResetNotificationSettings,
  QuotaResetUnmatchedApproverRepresentative,
} from '@/types'

const props = defineProps<{
  credentials: Credential[]
}>()

const { t: baseT, locale } = useI18n()
const t = createFeatureTranslator(locale, baseT, 'quotaResetSettings.', quotaResetSettingsMessages)
const departmentLabelID = useId()
const configs = ref<QuotaResetApproverConfig[]>([])
const loading = ref(false)
const savingConfigs = ref(false)
const savingNotification = ref(false)
const testingNotification = ref(false)
const loadingApproverCandidates = ref(false)
const message = ref('')
const error = ref('')
const selectedDirectorySourceID = ref<number | null>(null)
const sourceVersion = ref(0)
const sourceNotice = ref<'changed' | 'unavailable' | null>(null)
const configsEdited = ref(false)
const candidatesFailed = ref(false)
const approverCandidates = ref<QuotaResetApproverCandidate[]>([])
const approverFilter = ref('')
const unmatchedRepresentatives = ref<QuotaResetUnmatchedApproverRepresentative[]>([])
const desktopApproverConfigs = useWideContentLayout()
let candidateGeneration = 0

const configForm = ref({
  department_external_id: '',
  department_display_path: '',
  approver_user_id: null as number | null,
  enabled: true,
})

const notification = ref<QuotaResetNotificationSettings | null>(null)
const settingsResources = useSettingsResourcesStore()
let savedCredentialID: number | null = null
const {
  loading: notificationLoading,
  failed: notificationFailed,
  load: reloadNotification,
  current: notificationCurrent,
  ownsSession,
} = useSettingsRead(getQuotaResetNotificationSettings, ({ data }) => {
  const saved = data.data
  // A disabled webhook is a valid saved configuration. Missing fields are not.
  if (!saved || typeof saved.enabled !== 'boolean' || typeof saved.url !== 'string'
    || !['generic_webhook', 'wecom_group_robot'].includes(saved.channel)
    || !['none', 'bearer_token'].includes(saved.auth_type)
    || (saved.auth_type === 'bearer_token' && (!Number.isSafeInteger(saved.credential_id) || (saved.credential_id ?? 0) <= 0))) {
    throw new Error('Missing webhook configuration')
  }
  savedCredentialID = saved.credential_id ?? null
  notification.value = { ...saved }
})

const bearerCredentials = computed(() => props.credentials.filter((credential) => credential.kind === 'secret_text'))
const selectedApprover = computed(() => approverCandidates.value.find((candidate) => candidate.user_id === configForm.value.approver_user_id))
const sourceReady = computed(() => !!selectedDirectorySourceID.value && sourceNotice.value !== 'unavailable')
const canEditConfigs = computed(() => sourceReady.value && !loading.value && !savingConfigs.value)
const canSaveConfigs = computed(() => canEditConfigs.value && !loadingApproverCandidates.value
  && (configsEdited.value || !!selectedApprover.value))
const filteredApproverCandidates = computed(() => {
  const query = approverFilter.value.trim().toLowerCase()
  return query ? approverCandidates.value.filter((candidate) => approverOptionLabel(candidate).toLowerCase().includes(query)) : approverCandidates.value
})

onMounted(reloadSource)

onBeforeUnmount(() => {
  sourceVersion.value += 1
  candidateGeneration += 1
})

function approverOptionLabel(candidate: QuotaResetApproverCandidate) {
  const name = candidate.display_name || candidate.username || `User #${candidate.user_id}`
  const identity = candidate.email ? `${name} · ${candidate.email}` : name
  return candidate.representative
    ? `${identity} · ${t('quotaResetSettings.representativeMarker')}`
    : identity
}

function unmatchedRepresentativeLabel(representative: QuotaResetUnmatchedApproverRepresentative) {
  const name = representative.display_name || representative.directory_member_external_id
  return representative.email ? `${name} · ${representative.email}` : name
}

function filterApprovers(query: string) {
  approverFilter.value = query
}

function handleApproverVisibility(open: boolean) {
  if (!open) approverFilter.value = ''
}

function resetDraft() {
  candidateGeneration += 1
  loadingApproverCandidates.value = false
  candidatesFailed.value = false
  configForm.value = { department_external_id: '', department_display_path: '', approver_user_id: null, enabled: true }
  approverFilter.value = ''
  approverCandidates.value = []
  unmatchedRepresentatives.value = []
}

function applyApproverConfigs(data?: QuotaResetApproverConfigListResponse, saved = false) {
  const sourceID = data?.current_directory_source_id
  if (!sourceID || !Number.isSafeInteger(sourceID) || sourceID < 1 || !Array.isArray(data?.items)
      || data.items.some(row => !row || (row.directory_source_id != null && row.directory_source_id !== sourceID))) {
    // Suspend local edits until a successful read confirms their original source.
    sourceNotice.value = 'unavailable'
    sourceVersion.value += 1
    if (loadingApproverCandidates.value) resetDraft()
    return false
  }
  const previous = selectedDirectorySourceID.value
  const changed = previous !== null && sourceID !== previous
  if (sourceID !== previous || saved) {
    sourceVersion.value += 1
    selectedDirectorySourceID.value = sourceID
    configs.value = data.items
    configsEdited.value = false
    resetDraft()
  } else if (!configsEdited.value && (savingConfigs.value || sourceNotice.value === 'unavailable')) {
    configs.value = data.items
  }
  sourceNotice.value = changed ? 'changed' : null
  return !changed
}

// Department pages omit their source. Only accept the readback for the still-active operation.
async function verifySource(isCurrent: () => boolean = () => true) {
  const version = sourceVersion.value
  const result = await getQuotaResetApproverConfigs().catch(() => undefined)
  if (version !== sourceVersion.value || !isCurrent()) return false
  return applyApproverConfigs(result?.data?.data)
}

async function verifyPickerSource(isCurrent: () => boolean) {
  // Save owns the source immediately, before Vue disables the picker on the next render.
  if (savingConfigs.value) return false
  return verifySource(() => !savingConfigs.value && isCurrent())
}

async function reloadSource() {
  loading.value = true
  try {
    await verifySource()
  } finally {
    loading.value = false
  }
}

async function selectDepartment(department: AdminDepartmentOption | null) {
  const sourceID = selectedDirectorySourceID.value
  if (!sourceID || !department || !canEditConfigs.value) return
  const departmentID = department.external_id.trim()
  if (!departmentID) return
  resetDraft()
  const generation = candidateGeneration
  const isCurrent = () => generation === candidateGeneration && sourceID === selectedDirectorySourceID.value
  loadingApproverCandidates.value = true
  const verified = await verifySource(isCurrent)
  if (!verified || !isCurrent()) return
  configForm.value.department_external_id = departmentID
  configForm.value.department_display_path = department.display_path || department.name || departmentID

  const matchesDepartment = () => isCurrent() && departmentID === configForm.value.department_external_id
  try {
    const res = await listQuotaResetApproverCandidates({
      source_id: sourceID,
      department_external_id: departmentID,
    })
    if (!matchesDepartment()) return
    const data = res.data.data
    if (!Array.isArray(data?.items)) throw new Error('Missing approver candidate list')
    approverCandidates.value = data.items
    unmatchedRepresentatives.value = data.unmatched_representatives ?? []
  } catch {
    if (!matchesDepartment()) return
    candidatesFailed.value = true
    await verifySource(matchesDepartment)
  } finally {
    if (matchesDepartment()) loadingApproverCandidates.value = false
  }
}

function configRowsForSave(): QuotaResetApproverConfigInput[] {
  const existing = configs.value.map((config) => ({
    department_external_id: config.department_external_id.trim(),
    department_display_path: config.department_display_path.trim(),
    approver_user_id: Number(config.approver_user_id),
    enabled: config.enabled,
  })).filter((config) => config.department_external_id && Number.isInteger(config.approver_user_id) && config.approver_user_id > 0)
  const departmentID = configForm.value.department_external_id.trim()
  const approverID = Number(configForm.value.approver_user_id)
  if (!departmentID || !Number.isInteger(approverID) || approverID <= 0) {
    return existing
  }
  return [
    ...existing,
    {
      department_external_id: departmentID,
      department_display_path: configForm.value.department_display_path.trim() || departmentID,
      approver_user_id: approverID,
      enabled: configForm.value.enabled,
    },
  ]
}

async function saveConfigs() {
  if (!canSaveConfigs.value) return
  const version = sourceVersion.value
  savingConfigs.value = true
  message.value = ''
  error.value = ''
  try {
    const verified = await verifySource()
    if (!verified || version !== sourceVersion.value) return
    const res = await saveQuotaResetApproverConfigs(configRowsForSave(), 'replace_all')
    if (version !== sourceVersion.value) return
    if (applyApproverConfigs(res.data.data, true)) message.value = t('quotaResetSettings.configSaved')
  } catch {
    error.value = t('quotaResetSettings.configSaveFailed')
  } finally {
    savingConfigs.value = false
  }
}

function removeConfig(index: number) {
  configs.value = configs.value.filter((_, i) => i !== index)
  configsEdited.value = true
}

async function saveNotification() {
  if (!notification.value || !notificationCurrent() || savingNotification.value) return
  savingNotification.value = true
  message.value = ''
  error.value = ''
  try {
    const payload: QuotaResetNotificationSettings = {
      enabled: notification.value.enabled,
      channel: notification.value.channel,
      url: notification.value.url.trim(),
      auth_type: notification.value.auth_type,
      credential_id: notification.value.auth_type === 'bearer_token' ? notification.value.credential_id ?? null : null,
    }
    const res = await updateQuotaResetNotificationSettings(payload)
    const credentialID = res.data.data?.credential_id ?? payload.credential_id ?? null
    if (credentialID !== savedCredentialID && ownsSession()) settingsResources.invalidateCredentialUsage()
    if (!notificationCurrent()) return
    savedCredentialID = credentialID
    notification.value = {
      enabled: res.data.data?.enabled ?? payload.enabled,
      channel: res.data.data?.channel ?? payload.channel,
      url: res.data.data?.url ?? payload.url,
      auth_type: res.data.data?.auth_type ?? payload.auth_type,
      credential_id: credentialID,
      updated_at: res.data.data?.updated_at,
    }
    message.value = t('quotaResetSettings.notificationSaved')
  } catch {
    if (notificationCurrent()) error.value = t('quotaResetSettings.notificationSaveFailed')
  } finally {
    savingNotification.value = false
  }
}

async function testNotification() {
  if (!notification.value || !notificationCurrent() || testingNotification.value || savingNotification.value) return
  testingNotification.value = true
  message.value = ''
  error.value = ''
  try {
    await testQuotaResetNotificationSettings()
    if (notificationCurrent()) message.value = t('quotaResetSettings.notificationTestSent')
  } catch (err: any) {
    if (notificationCurrent()) error.value = err?.response?.data?.message || err?.message || t('quotaResetSettings.notificationTestFailed')
  } finally {
    testingNotification.value = false
  }
}

function credentialPreview(credential: Credential) {
  if (typeof credential.summary?.preview === 'string') return credential.summary.preview
  if (typeof credential.summary?.username === 'string') return credential.summary.username
  if (typeof credential.summary?.fingerprint === 'string') return credential.summary.fingerprint
  return ''
}

function credentialOptionLabel(credential: Credential) {
  const preview = credentialPreview(credential)
  return preview ? `${credential.name} · ${preview}` : credential.name
}

function approverConfigRowKey(config: QuotaResetApproverConfig) {
  return String(config.id || `${config.department_external_id}-${config.approver_user_id}`)
}
</script>

<template>
  <section class="rounded-lg bg-white p-6 shadow" data-testid="quota-reset-approval-settings">
    <div>
      <h3 class="text-lg font-semibold text-gray-900">{{ t('quotaResetSettings.title') }}</h3>
      <p class="mt-1 text-sm text-gray-500">{{ t('quotaResetSettings.subtitle') }}</p>
    </div>

    <div v-if="loading" class="mt-4 text-sm text-gray-500">{{ t('settings.loading') }}</div>
    <ElAlert v-if="error" class="mt-4" type="error" :title="error" :closable="false" />
    <ElAlert v-if="message" class="mt-4" type="success" :title="message" :closable="false" />

    <div class="mt-5 space-y-4">
      <ElAlert
        v-if="sourceNotice"
        type="warning"
        :closable="false"
        :title="sourceNotice === 'changed' ? t('quotaResetSettings.sourceChanged') : t('quotaResetSettings.loadFailed')"
      >
        <span v-if="sourceNotice === 'unavailable'">{{ t('quotaResetSettings.sourceUnavailable') }}</span>
        <ElButton
          v-if="sourceNotice === 'unavailable'"
          data-testid="quota-reset-reload-source"
          link
          :loading="loading"
          @click="reloadSource"
        >
          {{ t('pagination.retry') }}
        </ElButton>
      </ElAlert>
      <div>
        <h4 class="text-sm font-semibold text-gray-900">{{ t('quotaResetSettings.approvers') }}</h4>
        <div
          v-if="desktopApproverConfigs"
          data-approver-config-list="desktop"
          class="mt-2 rounded-md border border-gray-200"
        >
          <ElTable :data="configs" :row-key="approverConfigRowKey" class="w-full">
            <ElTableColumn :label="t('quotaResetSettings.department')" min-width="260">
              <template #default="{ row: config }">
                <div data-approver-config-row>
                  <div class="font-medium text-slate-800">{{ config.department_display_path || config.department_external_id }}</div>
                  <div class="mt-1 text-xs text-slate-500">{{ config.department_external_id }}</div>
                </div>
              </template>
            </ElTableColumn>
            <ElTableColumn :label="t('quotaResetSettings.approver')" min-width="220">
              <template #default="{ row: config }">
                <div class="font-medium text-slate-800">{{ config.approver_username || `User #${config.approver_user_id}` }}</div>
                <div class="mt-1 text-xs text-slate-500">{{ config.approver_email || `User #${config.approver_user_id}` }}</div>
              </template>
            </ElTableColumn>
            <ElTableColumn :label="t('settings.enabled')" width="100">
              <template #default="{ row: config }">
                <ElSwitch v-model="config.enabled" :disabled="!canEditConfigs" @change="configsEdited = true" />
              </template>
            </ElTableColumn>
            <ElTableColumn :label="t('settings.actions')" width="100" align="right">
              <template #default="{ row: config, $index }">
                <ElButton
                  :data-testid="`quota-reset-config-remove-${config.id}`"
                  :disabled="!canEditConfigs"
                  link
                  type="danger"
                  @click="removeConfig($index)"
                >
                  {{ t('settings.delete') }}
                </ElButton>
              </template>
            </ElTableColumn>
            <template #empty>
              <span v-if="sourceReady && !loading && !error">{{ t('quotaResetSettings.noApprovers') }}</span>
            </template>
          </ElTable>
        </div>
        <div v-else data-approver-config-list="mobile" class="mt-2 space-y-3">
          <ElCard
            v-for="(config, index) in configs"
            :key="config.id || `${config.department_external_id}-${config.approver_user_id}`"
            data-approver-config-row
            shadow="never"
          >
            <dl class="space-y-3 text-sm">
              <div>
                <dt class="text-xs font-medium uppercase text-slate-500">{{ t('quotaResetSettings.department') }}</dt>
                <dd class="mt-1 font-medium text-slate-800">{{ config.department_display_path || config.department_external_id }}</dd>
                <dd class="mt-1 text-xs text-slate-500">{{ config.department_external_id }}</dd>
              </div>
              <div>
                <dt class="text-xs font-medium uppercase text-slate-500">{{ t('quotaResetSettings.approver') }}</dt>
                <dd class="mt-1 font-medium text-slate-800">{{ config.approver_username || `User #${config.approver_user_id}` }}</dd>
                <dd class="mt-1 text-xs text-slate-500">{{ config.approver_email || `User #${config.approver_user_id}` }}</dd>
              </div>
            </dl>
            <div class="mt-4 flex items-center justify-between gap-3 border-t border-slate-100 pt-3">
              <label class="flex items-center gap-2 text-sm text-slate-700">
                <ElSwitch v-model="config.enabled" :disabled="!canEditConfigs" @change="configsEdited = true" />
                {{ t('settings.enabled') }}
              </label>
              <ElButton
                :data-testid="`quota-reset-config-remove-${config.id}`"
                :disabled="!canEditConfigs"
                link
                type="danger"
                @click="removeConfig(index)"
              >
                {{ t('settings.delete') }}
              </ElButton>
            </div>
          </ElCard>
          <div v-if="sourceReady && !loading && !error && configs.length === 0" class="rounded-md border border-gray-200 px-3 py-3 text-sm text-gray-500">
            {{ t('quotaResetSettings.noApprovers') }}
          </div>
        </div>
      </div>

      <div class="grid gap-3 md:grid-cols-[minmax(0,2fr)_minmax(0,1fr)_auto] md:items-start">
        <div class="min-w-0">
          <span :id="departmentLabelID" class="text-sm font-medium text-gray-700">{{ t('quotaResetSettings.departmentSearch') }}</span>
          <AdminDepartmentPicker
            :key="sourceVersion"
            :model-value="sourceReady ? configForm.department_external_id : ''"
            :validate-options="verifyPickerSource"
            data-testid="quota-reset-department-select"
            :labelled-by="departmentLabelID"
            :allow-all="false"
            show-external-id
            :disabled="!canEditConfigs"
            :placeholder="t('quotaResetSettings.departmentSelectPlaceholder')"
            @select="selectDepartment"
          />
        </div>
        <div class="block">
          <span class="text-sm font-medium text-gray-700">{{ t('quotaResetSettings.approverSelect') }}</span>
          <ElSelect
            v-model="configForm.approver_user_id"
            data-testid="quota-reset-approver-select"
            class="mt-1 w-full"
            filterable
            :filter-method="filterApprovers"
            :loading="loadingApproverCandidates"
            :disabled="!canEditConfigs || loadingApproverCandidates || !configForm.department_external_id || approverCandidates.length === 0"
            :placeholder="t('quotaResetSettings.selectApproverPlaceholder')"
            :teleported="false"
            :aria-label="t('quotaResetSettings.approverSelect')"
            @visible-change="handleApproverVisibility"
          >
            <template v-if="selectedApprover" #prefix>
              <span class="truncate text-xs text-slate-600">{{ approverOptionLabel(selectedApprover) }}</span>
            </template>
            <ElOption
              v-for="candidate in filteredApproverCandidates"
              :key="candidate.user_id"
              :value="candidate.user_id"
              :label="approverOptionLabel(candidate)"
              :data-testid="`quota-reset-approver-option-${candidate.user_id}`"
            >
              {{ approverOptionLabel(candidate) }}
            </ElOption>
          </ElSelect>
          <ElAlert
            v-if="sourceReady && candidatesFailed"
            class="mt-2"
            type="error"
            :closable="false"
            :title="t('quotaResetSettings.candidatesFailed')"
          />
          <div v-else-if="sourceReady && configForm.department_external_id && !loadingApproverCandidates && approverCandidates.length === 0 && unmatchedRepresentatives.length === 0" class="mt-2 text-xs text-gray-500">
            {{ t('quotaResetSettings.noApproverCandidates') }}
          </div>
          <ElAlert
            v-else-if="sourceReady && configForm.department_external_id && !loadingApproverCandidates && approverCandidates.length === 0 && unmatchedRepresentatives.length > 0"
            class="mt-2"
            type="warning"
            :closable="false"
            data-testid="quota-reset-unmatched-representatives"
          >
            <div>
              {{ t('quotaResetSettings.unmatchedRepresentatives', { count: unmatchedRepresentatives.length }) }}
            </div>
            <div class="mt-1 space-y-1">
              <div v-for="representative in unmatchedRepresentatives" :key="representative.directory_member_external_id" class="truncate">
                {{ unmatchedRepresentativeLabel(representative) }}
              </div>
            </div>
          </ElAlert>
        </div>
        <ElButton
          data-testid="quota-reset-save-approvers"
          type="primary"
          class="self-start md:mt-6"
          :loading="savingConfigs"
          :disabled="!canSaveConfigs"
          @click="saveConfigs"
        >
          {{ t('quotaResetSettings.saveApprovers') }}
        </ElButton>
      </div>
    </div>

    <div class="mt-6 border-t border-gray-200 pt-5">
      <h4 class="text-sm font-semibold text-gray-900">{{ t('quotaResetSettings.webhook') }}</h4>
      <p v-if="notificationLoading" role="status">{{ t('settings.loading') }}</p>
      <SettingsLoadError
        v-else-if="notificationFailed"
        data-testid="quota-reset-webhook-error"
        :resource="t('quotaResetSettings.webhook')"
        @retry="reloadNotification"
      />
      <div v-else-if="notification" class="mt-3 grid gap-3 md:grid-cols-2">
        <label class="flex items-center gap-2 text-sm text-gray-700">
          <ElSwitch
            v-model="notification.enabled"
            :disabled="savingNotification"
            data-testid="quota-reset-webhook-enabled"
          />
          {{ t('settings.enabled') }}
        </label>
        <div class="block">
          <span class="text-sm font-medium text-gray-700">{{ t('quotaResetSettings.channel') }}</span>
          <ElSelect
            v-model="notification.channel"
            :disabled="savingNotification"
            data-testid="quota-reset-webhook-channel"
            class="mt-1 w-full"
            :teleported="false"
            :aria-label="t('quotaResetSettings.channel')"
          >
            <ElOption data-testid="quota-reset-webhook-channel-option-generic" value="generic_webhook" :label="t('quotaResetSettings.channelGeneric')" />
            <ElOption data-testid="quota-reset-webhook-channel-option-wecom" value="wecom_group_robot" :label="t('quotaResetSettings.channelWeCom')" />
          </ElSelect>
        </div>
        <label class="block md:col-span-2">
          <span class="text-sm font-medium text-gray-700">{{ t('quotaResetSettings.webhookURL') }}</span>
          <ElInput
            v-model="notification.url"
            :disabled="savingNotification"
            data-testid="quota-reset-webhook-url"
            placeholder="https://hooks.example.com/ai-efficiency"
            class="mt-1 w-full"
          />
        </label>
        <div class="block">
          <span class="text-sm font-medium text-gray-700">{{ t('quotaResetSettings.authType') }}</span>
          <ElSelect v-model="notification.auth_type" :disabled="savingNotification" data-testid="quota-reset-webhook-auth-type" class="mt-1 w-full" :teleported="false" :aria-label="t('quotaResetSettings.authType')">
            <ElOption value="none" :label="t('quotaResetSettings.authNone')" />
            <ElOption value="bearer_token" :label="t('quotaResetSettings.authBearer')" />
          </ElSelect>
        </div>
        <div class="block">
          <span class="text-sm font-medium text-gray-700">{{ t('quotaResetSettings.credential') }}</span>
          <ElSelect v-model="notification.credential_id" data-testid="quota-reset-webhook-credential" class="mt-1 w-full" :placeholder="t('settings.selectApiCredential')" :disabled="savingNotification || notification.auth_type !== 'bearer_token'" :teleported="false" :aria-label="t('quotaResetSettings.credential')" clearable>
            <ElOption v-for="credential in bearerCredentials" :key="credential.id" :value="credential.id" :label="credentialOptionLabel(credential)" />
          </ElSelect>
        </div>
      </div>
      <div v-if="notification" class="mt-4 flex flex-wrap justify-end gap-2">
        <ElButton
          :loading="testingNotification"
          :disabled="savingNotification"
          @click="testNotification"
        >
          {{ t('quotaResetSettings.testWebhook') }}
        </ElButton>
        <ElButton
          data-testid="quota-reset-save-notification"
          type="primary"
          :loading="savingNotification"
          @click="saveNotification"
        >
          {{ t('quotaResetSettings.saveWebhook') }}
        </ElButton>
      </div>
    </div>
  </section>
</template>
