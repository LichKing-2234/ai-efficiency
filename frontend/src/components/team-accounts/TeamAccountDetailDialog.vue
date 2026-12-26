<script setup lang="ts">
import { computed, onScopeDispose, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
// These helpers are imported as JS, not resolved from templates, so their
// Element Plus styles are not pulled in automatically.
import 'element-plus/es/components/message/style/css'
import 'element-plus/es/components/message-box/style/css'
import {
  addAdminTeamAccountManager,
  addTeamAccountManager,
  createAdminTeamAccountKey,
  createTeamAccountKey,
  getAdminTeamAccount,
  getAdminTeamAccountUsage,
  getTeamAccount,
  getTeamAccountUsage,
  listAdminTeamAccountEvents,
  listTeamAccountEvents,
  removeAdminTeamAccountManager,
  removeTeamAccountManager,
  revealAdminTeamAccountCredentials,
  revealTeamAccountCredentials,
  revokeAdminTeamAccountKey,
  revokeTeamAccountKey,
  syncTeamAccountRelayName,
} from '@/api/teamAccounts'
import TeamAccountUserPicker from './TeamAccountUserPicker.vue'
import { useAuthStore } from '@/stores/auth'
import { useI18n } from '@/i18n'
import { teamAccountsMessages } from '@/locales/teamAccounts'
import { createFeatureTranslator } from '@/utils/featureI18n'
import { formatTokenCount } from '@/utils/formatters'
import {
  formatTeamAccountCost,
  formatTeamAccountNumber,
  formatTeamAccountTimestamp,
  isTeamAccountAccessDenied,
  teamAccountErrorMessage,
  teamAccountEventLabelKey,
  teamAccountKeyStatusLabelKey,
  teamAccountKeyStatusTagType,
  teamAccountRoleLabelKey,
  teamAccountStatusLabelKey,
  teamAccountStatusTagType,
} from '@/utils/teamAccounts'
import type {
  TeamAccountAvailableGroup,
  TeamAccountCredentials,
  TeamAccountDetail,
  TeamAccountEvent,
  TeamAccountSummary,
  TeamAccountUsage,
} from '@/types'

type UsageRange = 'today' | '7d' | '30d'

const props = withDefaults(defineProps<{
  modelValue: boolean
  accountId: number | null
  account?: TeamAccountSummary | null
  surface?: 'account' | 'admin'
  isCurrent?: () => boolean
}>(), {
  account: null,
  surface: 'account',
})

const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  updated: [detail: TeamAccountDetail]
  'access-denied': [id: number]
  'transfer-requested': [account: TeamAccountSummary]
}>()

const auth = useAuthStore()
const { t: baseT, locale } = useI18n()
const t = createFeatureTranslator(locale, baseT, 'teamAccounts.', teamAccountsMessages)
const detail = ref<TeamAccountDetail | null>(null)
const detailLoading = ref(false)
const detailError = ref('')
const credentials = ref<TeamAccountCredentials | null>(null)
const credentialsLoading = ref(false)
const credentialsError = ref('')
const keyForm = reactive<{ groupId: number | ''; name: string }>({ groupId: '', name: '' })
const keyCreating = ref(false)
const keyError = ref('')
const createdKey = ref<{ name: string; secret: string } | null>(null)
const syncingName = ref(false)
const syncedName = ref('')
const managerUserID = ref<number | null>(null)
const managerAdding = ref(false)
const managerError = ref('')
const usageRange = ref<UsageRange>('7d')
const usage = ref<TeamAccountUsage | null>(null)
const usageLoading = ref(false)
const usageError = ref('')
const events = ref<TeamAccountEvent[]>([])
const eventsLoading = ref(false)
const eventsError = ref('')
let credentialsRequestSeq = 0
let detailRequestSeq = 0
let usageRequestSeq = 0
let eventsRequestSeq = 0
let disposed = false
onScopeDispose(() => { disposed = true })

function stillOpen() {
  return !disposed && props.modelValue && (props.isCurrent?.() ?? true)
}

const api = computed(() => props.surface === 'admin'
  ? {
      get: getAdminTeamAccount,
      credentials: revealAdminTeamAccountCredentials,
      createKey: createAdminTeamAccountKey,
      revokeKey: revokeAdminTeamAccountKey,
      addManager: addAdminTeamAccountManager,
      removeManager: removeAdminTeamAccountManager,
      usage: getAdminTeamAccountUsage,
      events: listAdminTeamAccountEvents,
    }
  : {
      get: getTeamAccount,
      credentials: revealTeamAccountCredentials,
      createKey: createTeamAccountKey,
      revokeKey: revokeTeamAccountKey,
      addManager: addTeamAccountManager,
      removeManager: removeTeamAccountManager,
      usage: getTeamAccountUsage,
      events: listTeamAccountEvents,
    })
const summary = computed<TeamAccountSummary | null>(() => detail.value ?? props.account)
const keys = computed(() => detail.value?.keys ?? [])
const managers = computed(() => detail.value?.managers ?? [])
const ownerLabel = computed(() => {
  const current = detail.value
  if (!current) return ''
  if (current.owner_username) return current.owner_username
  const owner = (current.managers ?? []).find((manager) => manager.role === 'owner')
  if (owner) return owner.username || owner.email
  return '—'
})

const canCreateKey = computed(() => (
  typeof keyForm.groupId === 'number'
  && keyForm.groupId > 0
  && keyForm.name.trim().length > 0
  && !keyCreating.value
))
const availableGroups = computed(() => detail.value?.available_groups ?? [])
// Only the owner (or an administrator) may hand over the account or change its
// managers; managers keep day-to-day key work.
const isOwner = computed(() => props.surface === 'admin' || (detail.value?.owner_user_id != null && detail.value.owner_user_id === auth.user?.id))
function groupName(groupID: number | string) {
  const match = availableGroups.value.find((group) => group.id === Number(groupID))
  return match?.name || '—'
}
const canAddManager = computed(() => (
  managerUserID.value !== null
  && managerUserID.value > 0
  && !managerAdding.value
))

watch(
  () => [props.modelValue, props.accountId] as const,
  ([open, accountID]) => {
    if (!open) {
      credentialsRequestSeq += 1
      detailRequestSeq += 1
      usageRequestSeq += 1
      eventsRequestSeq += 1
      detail.value = null
      createdKey.value = null
      usage.value = null
      events.value = []
      return
    }
    if (accountID == null) return
    if (detail.value && detail.value.id !== accountID) {
      detail.value = null
      createdKey.value = null
      usage.value = null
      events.value = []
    }
    void loadAll(accountID)
  },
  { immediate: true },
)

// A status change from the dialog's own action updates the summary in the list;
// reload the detail so the header/button never contradict the backend.
watch(
  () => props.account?.status,
  (next, previous) => {
    if (!props.modelValue || !next || next === previous || props.accountId == null) return
    void loadDetail(props.accountId)
  },
)

function resetTransientState() {
  credentialsRequestSeq++
  credentialsLoading.value = false
  credentials.value = null
  credentialsError.value = ''
  keyForm.groupId = detail.value?.available_groups?.[0]?.id ?? ''
  keyForm.name = ''
  keyError.value = ''
  syncedName.value = ''
  managerUserID.value = null
  managerError.value = ''
  usageRange.value = '7d'
  usageError.value = ''
  eventsError.value = ''
}

async function loadAll(accountID: number) {
  resetTransientState()
  await Promise.all([
    loadDetail(accountID),
    loadUsage(accountID),
    loadEvents(accountID),
  ])
}

async function loadDetail(accountID: number) {
  const requestSeq = ++detailRequestSeq
  detailLoading.value = true
  detailError.value = ''
  try {
    const response = await api.value.get(accountID)
    if (requestSeq !== detailRequestSeq || !stillOpen()) return
    const data = response.data.data
    if (!data) {
      detail.value = null
      return
    }
    // The backend omits empty key/manager collections.
    detail.value = {
      ...data,
      keys: data.keys ?? [],
      managers: data.managers ?? [],
    }
    if (!keyForm.groupId && detail.value.available_groups?.length) {
      keyForm.groupId = detail.value.available_groups[0].id
    }
    emit('updated', detail.value)
  } catch (error: unknown) {
    if (requestSeq !== detailRequestSeq || !stillOpen()) return
    if (isTeamAccountAccessDenied(error)) {
      detail.value = null
      resetTransientState()
      emit('access-denied', accountID)
    }
    // Keep the last good snapshot: a transient refresh failure must not wipe the
    // one-time key secret that was just revealed.
    detailError.value = teamAccountErrorMessage(error, t('teamAccounts.detailLoadFailed'))
  } finally {
    if (requestSeq === detailRequestSeq && stillOpen()) {
      detailLoading.value = false
    }
  }
}

function usageParams(range: UsageRange) {
  const to = new Date()
  const from = new Date(to)
  if (range === '7d') from.setDate(to.getDate() - 6)
  if (range === '30d') from.setDate(to.getDate() - 29)
  return { from: formatDate(from), to: formatDate(to) }
}

function formatDate(date: Date) {
  const year = date.getFullYear()
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  return `${year}-${month}-${day}`
}

async function loadUsage(accountID: number | null = props.accountId) {
  if (accountID == null) return
  const requestSeq = ++usageRequestSeq
  usageLoading.value = true
  usageError.value = ''
  try {
    const response = await api.value.usage(accountID, usageParams(usageRange.value))
    if (requestSeq !== usageRequestSeq || !stillOpen()) return
    usage.value = response.data.data ?? null
  } catch (error: unknown) {
    if (requestSeq !== usageRequestSeq || !stillOpen()) return
    usage.value = null
    usageError.value = teamAccountErrorMessage(error, t('teamAccounts.usage.loadFailed'))
  } finally {
    if (requestSeq === usageRequestSeq && stillOpen()) {
      usageLoading.value = false
    }
  }
}

async function loadEvents(accountID: number) {
  const requestSeq = ++eventsRequestSeq
  eventsLoading.value = true
  eventsError.value = ''
  try {
    const response = await api.value.events(accountID, 100)
    if (requestSeq !== eventsRequestSeq || !stillOpen()) return
    events.value = response.data.data?.items ?? []
  } catch (error: unknown) {
    if (requestSeq !== eventsRequestSeq || !stillOpen()) return
    events.value = []
    eventsError.value = teamAccountErrorMessage(error, t('teamAccounts.events.loadFailed'))
  } finally {
    if (requestSeq === eventsRequestSeq && stillOpen()) {
      eventsLoading.value = false
    }
  }
}

function handleUsageRangeChange(value: string | number | boolean | undefined) {
  if (value !== 'today' && value !== '7d' && value !== '30d') return
  usageRange.value = value
  void loadUsage()
}

function close() {
  emit('update:modelValue', false)
}

async function copyValue(value: string) {
  try {
    if (!navigator.clipboard?.writeText) throw new Error('clipboard unavailable')
    await navigator.clipboard.writeText(value)
    ElMessage.success(t('teamAccounts.copied'))
  } catch {
    ElMessage.error(t('teamAccounts.copyFailed'))
  }
}

async function revealCredentials() {
  if (props.accountId == null) return
  if (credentials.value) {
    credentials.value = null
    return
  }
  const request = ++credentialsRequestSeq
  const current = () => request === credentialsRequestSeq && stillOpen()
  credentialsLoading.value = true
  credentialsError.value = ''
  try {
    const response = await api.value.credentials(props.accountId)
    if (current()) credentials.value = response.data.data ?? null
  } catch (error: unknown) {
    if (current()) credentialsError.value = teamAccountErrorMessage(error, t('teamAccounts.credentials.loadFailed'))
  } finally {
    if (current()) credentialsLoading.value = false
  }
}

async function createKey() {
  if (props.accountId == null) return
  if (!canCreateKey.value) {
    keyError.value = t('teamAccounts.keys.fieldsRequired')
    return
  }
  keyCreating.value = true
  keyError.value = ''
  try {
    const response = await api.value.createKey(props.accountId, {
      relay_group_id: Number(keyForm.groupId),
      name: keyForm.name.trim(),
    })
    const data = response.data.data
    if (data) {
      createdKey.value = { name: data.key.name, secret: data.secret }
    }
    keyForm.groupId = ''
    keyForm.name = ''
    ElMessage.success(t('teamAccounts.keys.created'))
    await loadDetail(props.accountId)
    await loadEvents(props.accountId)
  } catch (error: unknown) {
    keyError.value = teamAccountErrorMessage(error, t('teamAccounts.keys.createFailed'))
  } finally {
    keyCreating.value = false
  }
}

async function revokeKey(keyID: number, name: string) {
  if (props.accountId == null) return
  try {
    await ElMessageBox.confirm(
      t('teamAccounts.keys.revokeConfirm', { name }),
      t('teamAccounts.keys.revokeTitle'),
      {
        type: 'warning',
        confirmButtonText: t('teamAccounts.confirm'),
        cancelButtonText: t('teamAccounts.cancel'),
      },
    )
  } catch {
    return
  }
  try {
    if (!stillOpen()) return
    await api.value.revokeKey(props.accountId, keyID)
    ElMessage.success(t('teamAccounts.keys.revoked'))
    await loadDetail(props.accountId)
    await loadEvents(props.accountId)
  } catch (error: unknown) {
    ElMessage.error(teamAccountErrorMessage(error, t('teamAccounts.keys.revokeFailed')))
  }
}

async function syncRelayName() {
  const account = detail.value
  if (!account || !isOwner.value || syncingName.value) return
  const surface = props.surface
  const current = () => stillOpen() && props.accountId === account.id && props.surface === surface
  syncingName.value = true
  try {
    await ElMessageBox.confirm(
      t('teamAccounts.relayName.confirm', { department: account.department_display_path, login: account.relay_username }),
      t('teamAccounts.relayName.sync'),
      { confirmButtonText: t('teamAccounts.confirm'), cancelButtonText: t('teamAccounts.cancel') },
    )
  } catch {
    syncingName.value = false
    return
  }
  try {
    if (!current()) return
    const response = await syncTeamAccountRelayName(account.id, surface)
    if (!current()) return
    const result = response.data.data
    if (!result?.display_name) throw new Error()
    syncedName.value = result.display_name
    ElMessage.success(t(result.updated ? 'teamAccounts.relayName.updated' : 'teamAccounts.relayName.unchanged'))
  } catch (error) {
    if (!current()) return
    const status = (error as { response?: { status?: number } })?.response?.status
    ElMessage.error(t(status === 409 ? 'teamAccounts.relayName.conflict' : 'teamAccounts.relayName.failed'))
  } finally {
    syncingName.value = false
  }
}

async function addManager() {
  if (props.accountId == null) return
  if (!canAddManager.value) {
    managerError.value = t('teamAccounts.managers.userIdRequired')
    return
  }
  managerAdding.value = true
  managerError.value = ''
  try {
    const response = await api.value.addManager(props.accountId, managerUserID.value as number)
    managerUserID.value = null
    const added = response.data.data?.added ?? true
    ElMessage.success(added ? t('teamAccounts.managers.added') : t('teamAccounts.managers.already'))
    await loadDetail(props.accountId)
    await loadEvents(props.accountId)
  } catch (error: unknown) {
    managerError.value = teamAccountErrorMessage(error, t('teamAccounts.managers.addFailed'))
  } finally {
    managerAdding.value = false
  }
}

async function removeManager(userID: number, username: string) {
  if (props.accountId == null) return
  try {
    await ElMessageBox.confirm(
      t('teamAccounts.managers.removeConfirm', { username }),
      t('teamAccounts.managers.removeTitle'),
      {
        type: 'warning',
        confirmButtonText: t('teamAccounts.confirm'),
        cancelButtonText: t('teamAccounts.cancel'),
      },
    )
  } catch {
    return
  }
  try {
    if (!stillOpen()) return
    await api.value.removeManager(props.accountId, userID)
    ElMessage.success(t('teamAccounts.managers.removed'))
    await loadDetail(props.accountId)
    await loadEvents(props.accountId)
  } catch (error: unknown) {
    ElMessage.error(teamAccountErrorMessage(error, t('teamAccounts.managers.removeFailed')))
  }
}

function requestTransfer() {
  const current = summary.value
  if (!current) return
  emit('transfer-requested', current)
}
</script>

<template>
  <ElDialog
    :model-value="props.modelValue"
    data-testid="team-account-detail-dialog"
    append-to-body
    align-center
    :show-close="false"
    width="min(100%, 60rem)"
    @update:model-value="(value) => { if (!value) close() }"
  >
    <template #header>
      <div class="flex items-start justify-between gap-4">
        <div class="min-w-0">
          <div class="flex flex-wrap items-center gap-2">
            <h2 class="break-words text-base font-semibold text-gray-900">
              {{ summary?.name || t('teamAccounts.loading') }}
            </h2>
            <ElTag v-if="summary" :type="teamAccountStatusTagType(summary.status)" size="small" effect="plain">
              {{ t(teamAccountStatusLabelKey(summary.status)) }}
            </ElTag>
          </div>
          <p v-if="summary?.department_display_path" class="mt-1 break-words text-sm text-gray-500">
            {{ summary.department_display_path }}
          </p>
        </div>
        <div class="flex shrink-0 items-center gap-2">
          <ElButton
            data-testid="team-account-detail-refresh"
            :loading="detailLoading"
            @click="props.accountId != null && loadAll(props.accountId)"
          >
            {{ t('teamAccounts.refresh') }}
          </ElButton>
          <ElButton @click="close">{{ t('teamAccounts.close') }}</ElButton>
        </div>
      </div>
    </template>

    <div class="max-h-[72vh] space-y-5 overflow-y-auto pr-1">
      <ElSkeleton v-if="detailLoading && !detail" :rows="4" animated />

      <ElAlert
        v-else-if="detailError && !detail"
        data-testid="team-account-detail-error"
        type="error"
        :closable="false"
        show-icon
        :title="detailError"
      />

      <template v-else-if="detail">
        <ElAlert
          v-if="detailError"
          data-testid="team-account-detail-refresh-error"
          type="warning"
          :closable="false"
          show-icon
          :title="detailError"
        />
        <section data-testid="team-account-detail-summary" class="rounded-lg border border-slate-200 bg-slate-50 p-4">
          <dl class="grid gap-3 text-sm sm:grid-cols-2 lg:grid-cols-4">
            <div>
              <dt class="text-xs font-medium uppercase tracking-wide text-gray-400">{{ t('teamAccounts.owner') }}</dt>
              <dd class="mt-1 break-all text-gray-700">{{ ownerLabel }}</dd>
            </div>
            <div>
              <dt class="text-xs font-medium uppercase tracking-wide text-gray-400">{{ t('teamAccounts.createdAt') }}</dt>
              <dd class="mt-1 text-gray-700">{{ formatTeamAccountTimestamp(detail.created_at, locale) }}</dd>
            </div>
            <div class="sm:col-span-2">
              <dt class="text-xs font-medium uppercase tracking-wide text-gray-400">{{ t('teamAccounts.relayUsername') }}</dt>
              <dd class="mt-1 flex flex-wrap items-center gap-2">
                <code class="break-all rounded bg-white px-2 py-1 text-xs text-gray-800 ring-1 ring-slate-200">
                  {{ detail.relay_username }}
                </code>
                <ElButton
                  data-testid="team-account-copy-username"
                  link
                  type="primary"
                  @click="copyValue(detail.relay_username)"
                >
                  {{ t('teamAccounts.copy') }}
                </ElButton>
                <ElButton
                  v-if="isOwner && !detail.department_missing && !syncedName"
                  data-testid="team-account-sync-relay-name"
                  link
                  type="primary"
                  :loading="syncingName"
                  @click="syncRelayName"
                >
                  {{ t('teamAccounts.relayName.sync') }}
                </ElButton>
              </dd>
              <dd v-if="syncedName" class="mt-1 break-words text-xs text-slate-600" data-testid="team-account-relay-display-name">
                {{ t('teamAccounts.relayName.verified', { name: syncedName }) }}
              </dd>
            </div>
          </dl>
          <div class="mt-4 flex flex-wrap items-center justify-between gap-3">
            <div class="flex flex-wrap gap-2">
              <ElButton
                data-testid="team-account-reveal-credentials"
                type="primary"
                plain
                :loading="credentialsLoading"
                @click="revealCredentials"
              >
                {{ credentials ? t('teamAccounts.credentials.hide') : t('teamAccounts.credentials.reveal') }}
              </ElButton>
              <slot name="surface-actions" :account="summary" />
            </div>
            <div class="flex flex-wrap gap-2">
              <ElButton v-if="isOwner" data-testid="team-account-transfer" @click="requestTransfer">
                {{ t('teamAccounts.transfer.button') }}
              </ElButton>
              <slot name="surface-actions-end" :account="summary" />
            </div>
          </div>

          <ElAlert
            v-if="credentialsError"
            data-testid="team-account-credentials-error"
            class="mt-3"
            type="error"
            :closable="false"
            show-icon
            :title="credentialsError"
          />
          <div
            v-if="credentials"
            data-testid="team-account-credentials"
            class="mt-3 rounded-lg border border-amber-200 bg-amber-50 p-3"
          >
            <p class="text-xs font-medium text-amber-800">{{ t('teamAccounts.credentials.warning') }}</p>
            <dl class="mt-2 grid gap-2 text-sm sm:grid-cols-2">
              <div>
                <dt class="text-xs font-medium uppercase tracking-wide text-amber-700">{{ t('teamAccounts.credentials.username') }}</dt>
                <dd class="mt-1 flex flex-wrap items-center gap-2">
                  <code data-testid="team-account-username" class="break-all">{{ credentials.username }}</code>
                  <ElButton data-testid="team-account-copy-relay-username" link type="primary" @click="copyValue(credentials.username)">
                    {{ t('teamAccounts.copy') }}
                  </ElButton>
                </dd>
              </div>
              <div>
                <dt class="text-xs font-medium uppercase tracking-wide text-amber-700">{{ t('teamAccounts.credentials.password') }}</dt>
                <dd class="mt-1 flex flex-wrap items-center gap-2">
                  <code data-testid="team-account-password" class="break-all">{{ credentials.password }}</code>
                  <ElButton data-testid="team-account-copy-password" link type="primary" @click="copyValue(credentials.password)">
                    {{ t('teamAccounts.copy') }}
                  </ElButton>
                </dd>
              </div>
            </dl>
          </div>
        </section>

        
        <ElAlert
          v-if="detail.department_missing"
          type="error"
          :closable="false"
          show-icon
          :title="t('teamAccounts.departmentMissingHint')"
        />
        <ElAlert
          v-if="detail.owner_disabled"
          type="warning"
          :closable="false"
          show-icon
          :title="t('teamAccounts.ownerDisabledHint')"
        />

        <section data-testid="team-account-managers" class="space-y-3">
          <div>
            <h3 class="text-sm font-semibold text-gray-900">{{ t('teamAccounts.managers.title') }}</h3>
            <p class="text-xs text-gray-500">{{ t('teamAccounts.managers.help') }}</p>
          </div>

          <div v-if="isOwner" class="flex flex-col gap-2 sm:flex-row sm:items-end">
            <label class="block text-sm sm:w-64">
              <span class="font-medium text-gray-700">{{ t('teamAccounts.managers.userId') }}</span>
              <TeamAccountUserPicker
                v-model="managerUserID"
                data-testid="team-account-manager-user-id"
                class="mt-1"
                :disabled="managerAdding"
                :mode="props.surface === 'admin' ? 'admin' : 'account'"
                :account-id="props.accountId"
              />
            </label>
            <ElButton
              data-testid="team-account-add-manager"
              type="primary"
              :loading="managerAdding"
              :disabled="managerAdding"
              @click="addManager"
            >
              {{ managerAdding ? t('teamAccounts.managers.adding') : t('teamAccounts.managers.add') }}
            </ElButton>
          </div>

          <ElAlert
            v-if="managerError"
            data-testid="team-account-manager-error"
            type="error"
            :closable="false"
            show-icon
            :title="managerError"
          />

          <ElTable v-if="managers.length > 0" :data="managers" size="small" class="w-full">
            <ElTableColumn prop="username" :label="t('teamAccounts.managers.username')" min-width="120" />
            <ElTableColumn prop="email" :label="t('teamAccounts.managers.email')" min-width="180" />
            <ElTableColumn :label="t('teamAccounts.managers.role')" width="110">
              <template #default="{ row }">
                <ElTag size="small" effect="plain">{{ t(teamAccountRoleLabelKey(row.role)) }}</ElTag>
              </template>
            </ElTableColumn>
            <ElTableColumn :label="t('teamAccounts.actions')" width="100" fixed="right">
              <template #default="{ row }">
                <ElButton
                  v-if="isOwner"
                  :data-testid="`team-account-remove-manager-${row.user_id}`"
                  link
                  type="danger"
                  :disabled="row.role === 'owner'"
                  @click="removeManager(row.user_id, row.username)"
                >
                  {{ t('teamAccounts.managers.remove') }}
                </ElButton>
              </template>
            </ElTableColumn>
          </ElTable>
          <ElEmpty v-else :description="t('teamAccounts.managers.empty')" :image-size="48" />
        </section>

        
              </template>
    </div>
  </ElDialog>

</template>
