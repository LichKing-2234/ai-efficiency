<script setup lang="ts">
import { computed, inject, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import TeamAccountDetailDialog from './TeamAccountDetailDialog.vue'
import TeamAccountTransferDialog from './TeamAccountTransferDialog.vue'
import { createTeamAccount, getTeamAccount, listTeamAccounts } from '@/api/teamAccounts'
import { getTeamUsageScope } from '@/api/teamUsage'
import { useTeamAccountReads } from '@/composables/useTeamAccountReads'
import { teamAccess, useTeamSession } from '@/composables/useTeamSession'
import { useTeamAccountLogin } from '@/composables/useTeamAccountLogin'
import { useAuthStore } from '@/stores/auth'
import { useI18n } from '@/i18n'
import { teamAccountsMessages } from '@/locales/teamAccounts'
import { createFeatureTranslator } from '@/utils/featureI18n'
import {
  formatTeamAccountTimestamp,
  isTeamAccountAccessDenied,
  isRepresentativeDenied,
  teamAccountErrorMessage,
  teamAccountStatusLabelKey,
  teamAccountStatusTagType,
} from '@/utils/teamAccounts'
import type { TeamAccountDetail, TeamAccountSummary, TeamUsageScopeResponse } from '@/types'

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
const reads = useTeamAccountReads(session, {
  withdraw: removeDeniedAccount,
  demote: loseOwnership,
  reconcile: apply => {
    replaceAccounts(apply(accounts.value))
    membershipKnown.value = true
  },
  observeOwner(detail) {
    const prior = accounts.value.find(item => item.id === detail.id)
    if (!prior || prior.owner_user_id === detail.owner_user_id) return false
    const { owner_user_id, owner_username, owner_email, owner_disabled } = detail
    replaceMember({ ...prior, owner_user_id, owner_username, owner_email, owner_disabled })
    return true
  },
  update: updateCard,
})
const { loginAs, pendingAccountID, cancelLogin } = useTeamAccountLogin(session, reads.start)
const access = inject(teamAccess, null)
const refreshedDetail = ref<{ data: TeamAccountDetail; latest: () => boolean } | null>(null)
// Dashboard owns the scope for the entire active route. Standalone mounts
// resolve it themselves, without a second lookup inside the dashboard.
const standaloneScope = ref<TeamUsageScopeResponse | null | undefined>()
const scope = computed(() => access ? access.scope() : standaloneScope.value)
const representativeDepartments = computed(() => scope.value?.departments ?? [])
const canCreate = computed(() => scope.value?.is_representative === true)
const membershipKnown = ref(false)
// A pending list or an already submitted creation can still grant access.
const confirmedEmpty = computed(() => (
  membershipKnown.value && !loading.value && !creating.value && accounts.value.length === 0 && !reads.awaitingDetail()
))
watch([scope, confirmedEmpty], ([value, empty]) => {
  if (!session.current()) return
  if (!value?.is_representative) {
    createOpen.value = false
    createForm.departmentExternalId = ''
    createError.value = ''
    if (value?.is_representative === false && empty) access?.empty()
  }
})

let listRequest = 0

function detailSelected(id: number) {
  return detailOpen.value && selectedAccountID.value === id
}

function transferSelected(id: number) {
  return transferOpen.value && transferAccount.value?.id === id
}

function sameAccess(a: TeamAccountSummary, b: TeamAccountSummary) {
  return a.id === b.id && a.owner_user_id === b.owner_user_id && a.status === b.status
}

function replaceAccounts(items: TeamAccountSummary[], revokedOwnerID?: number) {
  const byID = new Map(items.map(item => [item.id, item]))
  const retained = (account: TeamAccountSummary | null) => {
    const next = account && byID.get(account.id)
    return account && account.id !== revokedOwnerID && next && sameAccess(next, account)
  }
  for (const prior of accounts.value) {
    if (retained(prior)) continue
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

function replaceMember(account: TeamAccountSummary) {
  replaceAccounts([...accounts.value.filter(item => item.id !== account.id), account])
  membershipKnown.value = true
}

function removeDeniedAccount(id: number) {
  replaceAccounts(accounts.value.filter(account => account.id !== id))
  membershipKnown.value = true
}

function loseOwnership(id: number) {
  // The owner-only denial confirms membership. Withdraw owner controls
  // immediately and resolve the new owner from the member detail endpoint.
  replaceAccounts(accounts.value.map(item => item.id === id
    ? { ...item, owner_username: undefined, owner_email: undefined } : item), id)
  const account = accounts.value.find(item => item.id === id)
  if (account) void hydrateKeyCounts([account], session.generation.value)
}

watch(session.generation, generation => {
  keyCounts.value = {}
  listRequest++
  membershipKnown.value = false
  replaceAccounts([])
  reads.reset()
  loading.value = false
  creating.value = false
  createOpen.value = false
  error.value = ''
  createError.value = ''
  createForm.departmentExternalId = ''
  standaloneScope.value = undefined
  if (generation == null || !session.current(generation)) return
  void loadAccounts(access?.takeInitialAccounts())
  if (!access) void loadScope(generation)
}, { immediate: true })

async function loadScope(generation: number) {
  try {
    const response = await getTeamUsageScope(() => session.current(generation))
    if (session.current(generation)) standaloneScope.value = response.data.data ?? null
  } catch {
    if (session.current(generation)) standaloneScope.value = null
  }
}

// Members who neither manage an account nor represent a department never see the
// section; showing an empty block would only add noise to their usage page.
const showSection = computed(() => scope.value !== undefined && (
  accounts.value.length > 0 || canCreate.value || Boolean(error.value)
))

const singleRepresentedDepartment = computed(() => (
  representativeDepartments.value.length === 1 ? representativeDepartments.value[0] : null
))

async function loadAccounts(initial?: TeamAccountSummary[]) {
  if (!session.current()) return
  const generation = session.generation.value
  const request = ++listRequest
  const reconcile = reads.startList()
  const current = () => request === listRequest && session.current(generation)
  loading.value = true
  error.value = ''
  try {
    const items = initial ?? (await listTeamAccounts(current)).data.data?.items
    if (!current() || !reconcile.current()) return
    if (!Array.isArray(items)) throw new Error('Missing department accounts')
    replaceAccounts(reconcile.apply(items, accounts.value))
    membershipKnown.value = true
    const listed = new Set(items.map(item => item.id))
    void hydrateKeyCounts(accounts.value.filter(item => listed.has(item.id)), generation, true)
  } catch (e: unknown) {
    if (!current() || !reconcile.current()) return
    // Only a transient failure can retain the previous list.
    if (isTeamAccountAccessDenied(e)) {
      replaceAccounts(reconcile.apply([], accounts.value))
    }
    error.value = teamAccountErrorMessage(e, t('teamAccounts.loadFailed'))
  } finally {
    if (current()) loading.value = false
  }
}

async function hydrateKeyCounts(items: TeamAccountSummary[], generation: number | null, fromList = false) {
  await Promise.allSettled(items.map(async (account) => {
    if (!session.current(generation)) return
    const read = reads.start(account.id, 'detail')
    try {
      const data = (await getTeamAccount(account.id, read.current)).data.data
      if (!data) return
      // While the route hydrates identity, the member list already
      // authorizes this exact row. A background count alone must never
      // grant access, advance membership order or populate a dialog.
      if (fromList && !auth.user && !detailSelected(account.id) && read.current()
        && accounts.value.includes(account) && sameAccess(account, data)) {
        keyCounts.value[account.id] = data.keys?.length ?? 0
        return
      }
      if (!(await read.accept(data)) || !read.latest()) return
      if (detailSelected(account.id)) refreshedDetail.value = { data, latest: read.latest }
    } catch (error) {
      read.fail(error, 'count')
    } finally {
      read.finish()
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
  if (creating.value || !createOpen.value || !canCreate.value || !session.current()) return
  const generation = session.generation.value
  const current = () => session.current(generation)
  const maySubmit = () => current() && canCreate.value && createOpen.value
  const acceptCreated = reads.startCreate()
  creating.value = true
  createError.value = ''
  try {
    // This surface only ever creates the representative account: the server
    // derives the name and grants the Agent group.
    const response = await createTeamAccount({
      department_external_id: createForm.departmentExternalId.trim() || undefined,
    }, maySubmit)
    // Dispatch requires representative scope. A committed result grants
    // membership to this session independently of that scope.
    if (!current()) return
    const created = response.data.data
    const present = maySubmit()
    createOpen.value = false
    if (!created) {
      await loadAccounts()
      return
    }
    if (acceptCreated(created.id)) {
      replaceMember(created)
      if (!present) void hydrateKeyCounts([created], generation)
    }
    // A concurrent list may already have loaded a fresher copy. Complete
    // the normal interaction only if it still confirms the same access.
    const retained = accounts.value.find(item => sameAccess(item, created))
    if (present && retained) {
      ElMessage.success(t('teamAccounts.createSuccess'))
      openDetail(retained)
    }
  } catch (e: unknown) {
    if (!maySubmit()) return
    if (isRepresentativeDenied(e, 'create')) {
      if (access) access.revokeRepresentative()
      else standaloneScope.value = { is_representative: false, departments: [] }
      return
    }
    const message = teamAccountErrorMessage(e, t('teamAccounts.createFailed'))
    if (message.includes('already has a team account')) {
      createError.value = t('teamAccounts.departmentTaken')
    } else if (message.includes('username already exists') || message.includes('email already exists') || message.includes('already exists in relay') || message.includes('reserved by another team account')) {
      createError.value = t('teamAccounts.usernameTaken')
    } else {
      createError.value = message
    }
  } finally {
    if (current()) creating.value = false
  }
}

function openDetail(account: TeamAccountSummary) {
  if (!session.current() || !accounts.value.some(item => sameAccess(item, account))) return
  refreshedDetail.value = null
  selectedAccount.value = account
  selectedAccountID.value = account.id
  detailOpen.value = true
}

function updateCard(detail: TeamAccountDetail, present: boolean) {
  const index = accounts.value.findIndex(account => account.id === detail.id)
  const { keys, managers, available_groups, ...summary } = detail
  if (index < 0) {
    // Only an accepted later member read can restore the card. The old
    // dialog and its operations stay closed.
    if (summary.status !== 'active') return
    replaceMember(summary)
    keyCounts.value[detail.id] = keys?.length ?? 0
    return
  }
  const next = [...accounts.value]
  const prior = accounts.value[index]!
  const { owner_user_id, owner_username, owner_email, owner_disabled } = detail
  // A card-only result must not replace the label or error in a later
  // dialog. Losing owner privileges still invalidates privileged controls.
  next[index] = present ? { ...prior, ...summary } : {
    ...prior, owner_user_id, owner_username, owner_email, owner_disabled,
  }
  if (!sameAccess(prior, next[index]!)) {
    if (!present && detailSelected(detail.id) && prior.owner_user_id !== auth.user?.id) {
      selectedAccount.value = next[index]!
    }
    replaceAccounts(next)
  } else accounts.value = next
  keyCounts.value[detail.id] = keys?.length ?? 0
  if (selectedAccountID.value === detail.id) selectedAccount.value = next[index]!
}

function keyCount(account: TeamAccountSummary) {
  const cached = keyCounts.value[account.id]
  return cached == null ? '—' : String(cached)
}

function openTransfer(account: TeamAccountSummary) {
  if (!session.current() || !detailSelected(account.id) || account.owner_user_id !== auth.user?.id
    || !accounts.value.some(item => sameAccess(item, account))) return
  transferAccount.value = account
  transferOpen.value = true
}

function handleTransferred(account: TeamAccountSummary, target: number) {
  if (account.owner_user_id === auth.user?.id && target !== auth.user.id) {
    reads.mutate(account.id)
    removeDeniedAccount(account.id)
  }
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
          @click="loadAccounts()"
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
      v-if="canCreate"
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
      :refreshed-detail="refreshedDetail"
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
