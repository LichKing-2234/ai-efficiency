<script setup lang="ts">
import { computed, inject, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import TeamAccountDetailDialog from './TeamAccountDetailDialog.vue'
import TeamAccountTransferDialog from './TeamAccountTransferDialog.vue'
import { createTeamAccount, getTeamAccount, listTeamAccounts } from '@/api/teamAccounts'
import { getTeamUsageScope } from '@/api/teamUsage'
import { onTeamAccountsEmpty, useTeamSession } from '@/composables/useTeamSession'
import { useTeamAccountLogin } from '@/composables/useTeamAccountLogin'
import { useAuthStore } from '@/stores/auth'
import { useI18n } from '@/i18n'
import { teamAccountsMessages } from '@/locales/teamAccounts'
import { createFeatureTranslator } from '@/utils/featureI18n'
import {
  formatTeamAccountTimestamp,
  isTeamAccountAccessDenied,
  isTeamAccountDetailUnavailable,
  teamAccountErrorMessage,
  teamAccountStatusLabelKey,
  teamAccountStatusTagType,
} from '@/utils/teamAccounts'
import type { TeamAccountDetail, TeamAccountSummary } from '@/types'

const auth = useAuthStore()
const currentUsername = computed(() => auth.user?.username ?? auth.user?.email ?? '')
const { t: baseT, locale } = useI18n()
const t = createFeatureTranslator(locale, baseT, 'teamAccounts.', teamAccountsMessages)
const accounts = ref<TeamAccountSummary[]>([])
const loading = ref(false)
const error = ref('')
const createOpen = ref(false)
const createForm = reactive({ departmentExternalId: '' })
const creating = ref(false)
const createError = ref('')
const detailOpen = ref(false)
const selectedAccountID = ref<number | null>(null)
const selectedAccount = ref<TeamAccountSummary | null>(null)
const transferOpen = ref(false)
const transferAccount = ref<TeamAccountSummary | null>(null)
const keyCounts = ref<Record<number, number>>({})
const session = useTeamSession()
const { loginAs, pendingAccountID, cancelLogin } = useTeamAccountLogin(session)
const notifyEmpty = inject(onTeamAccountsEmpty, undefined)
const refreshedDetail = ref<TeamAccountDetail | null>(null)
const isRepresentative = ref(false)
const representativeDepartments = ref<{ external_id: string; name: string; display_path: string }[]>([])
const scopeLoaded = ref(false)
const knownManagerOnly = ref(false)
const confirmedEmpty = ref(false)
watch([knownManagerOnly, confirmedEmpty], ([manager, empty]) => {
  if (manager && empty && session.current()) notifyEmpty?.()
})

let listRequest = 0
const deniedDuringList = new Set<number>()
let detailRead = 0
const acceptedReads = new Map<number, number>()

// Both key-count hydration and the open dialog read the same endpoint.
// A later successful read or definitive denial supersedes an older response.
// A transient failure does not prevent a still-pending success from rendering.
function beginDetailRead(id: number) {
  const request = ++detailRead
  return (commit = true) => {
    if (request <= (acceptedReads.get(id) ?? 0)) return false
    if (commit) acceptedReads.set(id, request)
    return true
  }
}

function detailSelected(id: number) {
  return detailOpen.value && selectedAccountID.value === id
}

function transferSelected(id: number) {
  return transferOpen.value && transferAccount.value?.id === id
}

function sameAccess(a: TeamAccountSummary, b: TeamAccountSummary) {
  return a.id === b.id && a.owner_user_id === b.owner_user_id && a.status === b.status
}

function replaceAccounts(items: TeamAccountSummary[]) {
  const byID = new Map(items.map(item => [item.id, item]))
  const retained = (account: TeamAccountSummary | null) => {
    const next = account && byID.get(account.id)
    return account && next && sameAccess(next, account)
  }
  for (const prior of accounts.value) {
    if (retained(prior)) continue
    acceptedReads.set(prior.id, ++detailRead)
    cancelLogin(prior.id)
    delete keyCounts.value[prior.id]
  }
  accounts.value = items
  if (!retained(selectedAccount.value)) {
    detailOpen.value = false
    selectedAccount.value = null
    selectedAccountID.value = null
    refreshedDetail.value = null
  }
  if (!retained(transferAccount.value)) {
    transferOpen.value = false
    transferAccount.value = null
  }
}

function removeDeniedAccount(id: number) {
  deniedDuringList.add(id)
  replaceAccounts(accounts.value.filter(account => account.id !== id))
  confirmedEmpty.value = accounts.value.length === 0
}

watch(session.generation, generation => {
  keyCounts.value = {}
  listRequest++
  knownManagerOnly.value = false
  confirmedEmpty.value = false
  replaceAccounts([])
  acceptedReads.clear()
  deniedDuringList.clear()
  loading.value = false
  creating.value = false
  createOpen.value = false
  error.value = ''
  createError.value = ''
  createForm.departmentExternalId = ''
  isRepresentative.value = false
  scopeLoaded.value = false
  representativeDepartments.value = []
  if (generation == null) return
  void loadAccounts()
  void loadScope(generation)
}, { immediate: true })

async function loadScope(generation: number) {
  try {
    const response = await getTeamUsageScope()
    if (!session.current(generation)) return
    const scope = response.data.data
    knownManagerOnly.value = scope?.is_representative === false
    isRepresentative.value = scope?.is_representative ?? false
    representativeDepartments.value = (scope?.departments ?? []).map((department) => ({
      external_id: department.external_id,
      name: department.name,
      display_path: department.display_path,
    }))
  } catch {
    if (!session.current(generation)) return
    isRepresentative.value = false
    representativeDepartments.value = []
  } finally {
    if (session.current(generation)) scopeLoaded.value = true
  }
}

const canCreate = computed(() => isRepresentative.value)

// Members who neither manage an account nor represent a department never see the
// section; showing an empty block would only add noise to their usage page.
const showSection = computed(() => scopeLoaded.value && (
  accounts.value.length > 0 || isRepresentative.value || Boolean(error.value)
))

const singleRepresentedDepartment = computed(() => (
  representativeDepartments.value.length === 1 ? representativeDepartments.value[0] : null
))

async function loadAccounts() {
  if (!session.current()) return
  const generation = session.generation.value
  const request = ++listRequest
  confirmedEmpty.value = false
  deniedDuringList.clear()
  const current = () => request === listRequest && session.current(generation)
  loading.value = true
  error.value = ''
  try {
    const response = await listTeamAccounts()
    if (!current()) return
    keyCounts.value = {}
    const items = response.data.data?.items ?? []
    replaceAccounts(items.filter(account => !deniedDuringList.has(account.id)))
    confirmedEmpty.value = accounts.value.length === 0
    void hydrateKeyCounts(accounts.value, current)
  } catch (e: unknown) {
    if (!current()) return
    // Only a transient failure can retain the previous list.
    if (isTeamAccountAccessDenied(e)) {
      replaceAccounts([])
      keyCounts.value = {}
    }
    error.value = teamAccountErrorMessage(e, t('teamAccounts.loadFailed'))
  } finally {
    if (current()) loading.value = false
  }
}

async function hydrateKeyCounts(items: TeamAccountSummary[], current: () => boolean) {
  await Promise.allSettled(items.map(async (account) => {
    if (!current()) return
    const accept = beginDetailRead(account.id)
    try {
      const response = await getTeamAccount(account.id)
      const data = response.data.data
      if (!current() || !data || data.id !== account.id || !accept()) return
      updateCard(data)
      if (detailSelected(account.id)) refreshedDetail.value = data
    } catch (error) {
      if (current() && isTeamAccountDetailUnavailable(error) && accept()) {
        removeDeniedAccount(account.id)
      }
    }
  }))
}

function openCreate() {
  if (!canCreate.value || !session.current()) return
  createForm.departmentExternalId = singleRepresentedDepartment.value?.external_id ?? ''
  createError.value = ''
  createOpen.value = true
}

function closeCreate() {
  if (creating.value) return
  createOpen.value = false
}

async function submitCreate() {
  if (creating.value || !session.current()) return
  const generation = session.generation.value
  creating.value = true
  createError.value = ''
  try {
    // This surface only ever creates the representative account: the server
    // derives the name and grants the Agent group.
    const response = await createTeamAccount({
      department_external_id: createForm.departmentExternalId.trim() || undefined,
    })
    if (!session.current(generation)) return
    const created = response.data.data
    ElMessage.success(t('teamAccounts.createSuccess'))
    createOpen.value = false
    if (created) {
      accounts.value = [...accounts.value, created]
      openDetail(created)
    } else {
      await loadAccounts()
    }
  } catch (e: unknown) {
    if (!session.current(generation)) return
    const message = teamAccountErrorMessage(e, t('teamAccounts.createFailed'))
    if (message.includes('already has a team account')) {
      createError.value = t('teamAccounts.departmentTaken')
    } else if (message.includes('username already exists') || message.includes('email already exists') || message.includes('already exists in relay') || message.includes('reserved by another team account')) {
      createError.value = t('teamAccounts.usernameTaken')
    } else {
      createError.value = message
    }
  } finally {
    if (session.current(generation)) creating.value = false
  }
}

function openDetail(account: TeamAccountSummary) {
  if (!session.current() || !accounts.value.some(item => sameAccess(item, account))) return
  refreshedDetail.value = null
  selectedAccount.value = account
  selectedAccountID.value = account.id
  detailOpen.value = true
}

function handleDetailUpdated(detail: TeamAccountDetail) {
  if (!session.current() || !detailSelected(detail.id)) return
  updateCard(detail)
}

function updateCard(detail: TeamAccountDetail) {
  const index = accounts.value.findIndex(account => account.id === detail.id)
  if (index < 0) return
  const next = [...accounts.value]
  const { keys, managers, available_groups, ...summary } = detail
  next[index] = { ...next[index], ...summary }
  if (!sameAccess(accounts.value[index]!, next[index]!)) replaceAccounts(next)
  else accounts.value = next
  keyCounts.value[detail.id] = keys?.length ?? 0
  if (selectedAccountID.value === detail.id) selectedAccount.value = next[index]!
}

function keyCount(account: TeamAccountSummary) {
  const cached = keyCounts.value[account.id]
  return cached == null ? '—' : String(cached)
}

function openTransfer(account: TeamAccountSummary) {
  if (!session.current() || !detailSelected(account.id)) return
  transferAccount.value = account
  transferOpen.value = true
}

function handleTransferred() {
  detailOpen.value = false
  transferOpen.value = false
  void loadAccounts()
}
</script>

<template>
  <section
    v-if="showSection"
    data-testid="team-account-section"
    class="space-y-3 rounded-xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5"
  >
    <div class="flex flex-wrap items-start justify-between gap-3">
      <div class="min-w-0">
        <h2 class="text-lg font-semibold text-slate-950">{{ t('teamAccounts.title') }}</h2>
        <p class="mt-1 text-sm text-slate-500">{{ t('teamAccounts.subtitle') }}</p>
      </div>
      <div class="flex flex-wrap gap-2">
        <ElButton
          data-testid="team-account-reload"
          :loading="loading"
          @click="loadAccounts"
        >
          {{ t('teamAccounts.refreshAccounts') }}
        </ElButton>
        <ElButton v-if="canCreate" data-testid="team-account-create-open" class="!ml-0" type="primary" plain @click="openCreate">
          {{ t('teamAccounts.create') }}
        </ElButton>
      </div>
    </div>

    <ElAlert
      v-if="error"
      data-testid="team-account-load-error"
      type="error"
      :closable="false"
      show-icon
      :title="error"
    />

    <ElSkeleton v-if="loading && accounts.length === 0" :rows="3" animated />

    <p v-else-if="accounts.length === 0 && !error" class="text-sm text-slate-500">
      {{ t('teamAccounts.empty') }}
    </p>

    <div v-else-if="accounts.length > 0" data-testid="team-account-grid" class="grid gap-3 md:grid-cols-2">
      <ElCard
        v-for="account in accounts"
        :key="account.id"
        :data-testid="`team-account-card-${account.id}`"
        shadow="hover"
        class="min-w-0 cursor-pointer transition hover:border-blue-300 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500"
        tabindex="0"
        role="button"
        @click="openDetail(account)"
        @keydown.enter.prevent="openDetail(account)"
      >
        <template #header>
          <div class="flex items-start justify-between gap-3">
            <div class="min-w-0">
              <div class="truncate font-medium text-gray-900">{{ account.name }}</div>
              <div class="mt-1 break-words text-sm text-gray-500">
                {{ account.department_display_path || account.department_external_id || '—' }}
              </div>
            </div>
            <ElTag :type="teamAccountStatusTagType(account.status)" size="small" effect="plain">
              {{ t(teamAccountStatusLabelKey(account.status)) }}
            </ElTag>
          </div>
        </template>

        <dl class="grid gap-3 text-sm sm:grid-cols-2">
          <div>
            <dt class="text-xs font-medium uppercase tracking-wide text-gray-400">{{ t('teamAccounts.keyCount') }}</dt>
            <dd class="mt-1 tabular-nums text-gray-700">{{ keyCount(account) }}</dd>
          </div>
          <div>
            <dt class="text-xs font-medium uppercase tracking-wide text-gray-400">{{ t('teamAccounts.owner') }}</dt>
            <dd class="mt-1 break-all text-gray-700">{{ account.owner_username || '—' }}</dd>
          </div>
          <div class="min-w-0">
            <dt class="text-xs font-medium uppercase tracking-wide text-gray-400">{{ t('teamAccounts.relayUsername') }}</dt>
            <dd class="mt-1 break-all text-gray-700">{{ account.relay_username || '—' }}</dd>
          </div>
          <div>
            <dt class="text-xs font-medium uppercase tracking-wide text-gray-400">{{ t('teamAccounts.createdAt') }}</dt>
            <dd class="mt-1 text-gray-700">{{ formatTeamAccountTimestamp(account.created_at, locale) }}</dd>
          </div>
        </dl>

        <div class="mt-4 flex flex-wrap justify-end gap-2">
          <ElButton size="small" @click.stop="openDetail(account)">
            {{ t('teamAccounts.viewDetail') }}
          </ElButton>
          <ElButton
            v-if="account.status === 'active'"
            :data-testid="`team-account-login-as-${account.id}`"
            size="small"
            type="primary"
            plain
            :loading="pendingAccountID === account.id"
            @click.stop="loginAs(account)"
          >
            {{ t('teamAccounts.loginAs') }}
          </ElButton>
        </div>
      </ElCard>
    </div>

    <ElDialog
      :model-value="createOpen"
      data-testid="team-account-create-dialog"
      append-to-body
      align-center
      :show-close="false"
      width="min(100%, 44rem)"
      :close-on-click-modal="!creating"
      :close-on-press-escape="!creating"
      @update:model-value="(value) => { if (!value) closeCreate() }"
    >
      <template #header>
        <div class="flex items-start justify-between gap-4">
          <div class="min-w-0">
            <h2 class="text-base font-semibold text-gray-900">{{ t('teamAccounts.createTitle') }}</h2>
            <p class="mt-1 text-sm text-gray-500">{{ t('teamAccounts.createHelp') }}</p>
          </div>
          <ElButton :disabled="creating" @click="closeCreate">{{ t('teamAccounts.close') }}</ElButton>
        </div>
      </template>

      <div class="space-y-4">
        <ElAlert
          data-testid="team-account-create-agent-only"
          type="info"
          :closable="false"
          show-icon
          :title="t('teamAccounts.agentOnlyNotice')"
        />
        <label class="block text-sm">
          <span class="font-medium text-gray-700">{{ t('teamAccounts.admin.departmentSelect') }}</span>
          <ElInput
            v-if="singleRepresentedDepartment"
            :model-value="singleRepresentedDepartment.display_path || singleRepresentedDepartment.name"
            data-testid="team-account-create-department-locked"
            class="mt-1"
            disabled
          />
          <ElSelect
            v-else
            v-model="createForm.departmentExternalId"
            data-testid="team-account-create-department"
            class="mt-1 w-full"
            :placeholder="t('teamAccounts.admin.departmentPlaceholder')"
            :disabled="creating"
          >
            <ElOption
              v-for="department in representativeDepartments"
              :key="department.external_id"
              :label="department.display_path || department.name"
              :value="department.external_id"
            />
          </ElSelect>
        </label>

        <label class="block text-sm">
          <span class="font-medium text-gray-700">{{ t('teamAccounts.ownerUserId') }}</span>
          <ElInput
            :model-value="currentUsername"
            data-testid="team-account-create-owner"
            class="mt-1"
            disabled
          />
        </label>
        <ElAlert
          v-if="createError"
          data-testid="team-account-create-error"
          type="error"
          :closable="false"
          show-icon
          :title="createError"
        />
      </div>

      <template #footer>
        <div class="flex justify-end gap-2">
          <ElButton :disabled="creating" @click="closeCreate">{{ t('teamAccounts.cancel') }}</ElButton>
          <ElButton
            data-testid="team-account-create-submit"
            type="primary"
            :loading="creating"
            :disabled="creating"
            @click="submitCreate"
          >
            {{ creating ? t('teamAccounts.creating') : t('teamAccounts.create') }}
          </ElButton>
        </div>
      </template>
    </ElDialog>

    <TeamAccountDetailDialog
      v-if="selectedAccountID != null"
      :key="selectedAccountID"
      v-model="detailOpen"
      :account-id="selectedAccountID"
      :account="selectedAccount"
      :is-selected="detailSelected"
      :begin-detail-read="beginDetailRead"
      :refreshed-detail="refreshedDetail"
      @access-denied="removeDeniedAccount"
      @updated="handleDetailUpdated"
      @transfer-requested="openTransfer"
    />

    <TeamAccountTransferDialog
      v-if="transferAccount"
      :key="transferAccount.id"
      v-model="transferOpen"
      :account="transferAccount"
      :is-selected="transferSelected"
      @transferred="handleTransferred"
    />
  </section>
</template>
