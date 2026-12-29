<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'
import { ElMessage } from 'element-plus'
import AppLayout from '@/components/AppLayout.vue'
import { narrowedPoolScope, useRepresentativeDraftRecovery } from '@/composables/useRepresentativeDraftRecovery'
import { usePageOwner } from '@/composables/usePageSession'
import {
  createRepresentativeRelayAccount,
  createRepresentativeRelayAccounts,
  confirmRepresentativeRelayRename,
  getRepresentativeRelayPlan,
  getRepresentativeRelayPool,
  getRepresentativeRelayAccountDetail,
  listRepresentativeRelayGroups,
  previewRepresentativeRelayRename,
  saveRepresentativeRelayDraft,
  type RepresentativeAccountCreateResult,
  type RepresentativeRelayGroup,
  type RepresentativeRelayAccountDetail,
  type RepresentativeRelayPool,
  type RepresentativeRelayPlan,
  type RepresentativeRenamePreview,
} from '@/api/representativeRelayAccounts'
import { useI18n } from '@/i18n'
import { useWideContentLayout } from '@/composables/useMediaQuery'

const props = defineProps<{ planning?: boolean }>()
const { t, locale } = useI18n()
const wide = useWideContentLayout()
const saveTargetID = useId()
const refreshHintID = useId()
const ownsPage = usePageOwner()
const copy = computed(() => locale.value === 'zh-CN' ? {
  group: 'Relay 分组',
  plannedMembers: '已保存的规划成员',
  noPlannedMembers: '本组的规划暂未分配成员',
  renameGroup: '修改本组名称',
  newGroupName: '新名称',
  currentGroupName: '现有名称',
  reviewRename: '预览名称变更',
  confirmRename: '确认改名',
  renamed: '分组名称已更新',
  renamePreviewFailed: '无法预览名称变更，请核对名称和分组状态。',
  renameFailed: '未能确认改名结果，请刷新分组后核对。',
  noGroups: '当前没有获准管理的 Relay 分组',
  recheck: '重新核对权限',
  checkFailed: '暂时无法核对分组权限，已保留上次结果和草稿。请重新核对后再提交。',
  pendingChanges: (count: number) => `有 ${count} 项勾选变更待核对。`,
  recoveredChanges: (restored: number, skipped: number) => `已恢复 ${restored} 项勾选变更，${skipped} 项未恢复。`,
  recovery: {
    waiting: '可管理的账号范围已变化，已撤下旧列表。请刷新原组核对。',
    readFailed: '账号列表读取失败，旧列表未恢复。请刷新原组重试。',
    lost: '原组权限已失效，已撤下该组的账号和草稿。',
    switched: '已切换分组，原组的变更不会带入新组。',
    locked: '该组已变为只读，当前显示已保存的选择。',
    revision: '该组的保存版本已变化，当前显示最新的已保存选择。',
    hidden: '部分账号已不在可见列表中。请核对后再保存。',
    restored: '已核对当前可见账号，请确认后再保存。',
  },
  search: '搜索账号名称、ID 或类型',
  account: '账号',
  details: '账号配置',
  create: '新建 API Key 账号',
  addAccount: '再添加一个账号',
  removeAccount: '移除这行',
  batchResult: '本组批量创建结果',
  created: '已创建并核对',
  rejected: 'Relay 拒绝',
  unverified: '结果待核对',
  not_attempted: '未提交',
  accountName: '账号名称',
  apiKey: '上游 API Key',
  apply: '应用到 Relay',
  applied: 'Relay 账号已更新',
  directFailed: '未能验证 Relay 更新，请刷新并核对后再试。',
  schedulable: '可调度',
  resetCredits: '重置券',
  yes: '是',
  no: '否',
  noConfiguration: '暂无可显示的账号配置',
  type: '类型',
  status: '状态',
  attached: '当前挂载',
  draft: '配置草稿',
  refresh: '刷新',
  refreshHint: '刷新会重新核对权限，保留本组仍有效的勾选和取消。',
  discard: '放弃本组勾选变更',
  save: '保存配置草稿',
  saved: '已保存配置草稿',
  unavailable: '无法读取当前分组，请刷新后重试',
  saveFailed: '保存失败，请刷新并核对当前草稿',
  review: '草稿须经管理员在 Relay 规划中确认后才会应用。',
  locked: '当前草稿无法编辑，请联系管理员查看分组映射。',
  inGroup: '本组',
  otherGroup: '其他获准分组',
} : {
  group: 'Relay group',
  plannedMembers: 'Members in the saved plan',
  noPlannedMembers: 'The saved plan has no members assigned to this group.',
  renameGroup: 'Rename this group',
  newGroupName: 'New name',
  currentGroupName: 'Current name',
  reviewRename: 'Review name change',
  confirmRename: 'Confirm rename',
  renamed: 'Group name updated',
  renamePreviewFailed: 'Could not review the name change. Check the name and group status.',
  renameFailed: 'Could not confirm the rename. Refresh the group and check the result.',
  noGroups: 'You do not have any assigned Relay groups.',
  recheck: 'Recheck access',
  checkFailed: 'Could not verify group access. Your previous results and draft are still here. Recheck before submitting.',
  pendingChanges: (count: number) => `${count} selection changes awaiting verification.`,
  recoveredChanges: (restored: number, skipped: number) => `Restored ${restored} selection changes. ${skipped} not restored.`,
  recovery: {
    waiting: 'Account access changed. The previous list is hidden. Refresh this group to check its accounts.',
    readFailed: 'The account list is unavailable. Refresh the original group to try again.',
    lost: 'Group access was removed. The previous accounts and draft have been cleared.',
    switched: 'The group changed. Changes from the previous group cannot be carried over.',
    locked: 'This group is now read-only. The saved selection is shown.',
    revision: 'The saved version changed. The latest saved selection is shown.',
    hidden: 'Some accounts are no longer visible. Review the selection before saving.',
    restored: 'The current accounts have been verified. Review your selection before saving.',
  },
  search: 'Search by account name, ID, or type',
  account: 'Account',
  details: 'Account configuration',
  create: 'Create API key account',
  addAccount: 'Add another account',
  removeAccount: 'Remove row',
  batchResult: 'Account creation results',
  created: 'Created and verified',
  rejected: 'Rejected by Relay',
  unverified: 'Verify the outcome',
  not_attempted: 'Not submitted',
  accountName: 'Account name',
  apiKey: 'Upstream API key',
  apply: 'Apply to Relay',
  applied: 'Relay account updated',
  directFailed: 'Could not verify the Relay change. Refresh and check before trying again.',
  schedulable: 'Schedulable',
  resetCredits: 'Reset credits',
  yes: 'Yes',
  no: 'No',
  noConfiguration: 'No account configuration to display.',
  type: 'Type',
  status: 'Status',
  attached: 'Current group',
  draft: 'Draft selection',
  refresh: 'Refresh',
  refreshHint: 'Refresh rechecks access and keeps valid selections and deselections in this group.',
  discard: 'Discard selection changes',
  save: 'Save account draft',
  saved: 'Account draft saved',
  unavailable: 'Could not load this group. Refresh to try again.',
  saveFailed: 'Could not save the draft. Refresh to review its current state.',
  review: 'An administrator confirms drafts in Relay Planning before they take effect.',
  locked: 'The draft is locked. Ask an administrator to review the group mapping.',
  inGroup: 'This group',
  otherGroup: 'Other assigned groups',
})

const groups = ref<RepresentativeRelayGroup[]>([])
const groupKey = ref('')
const pool = ref<RepresentativeRelayPool | null>(null)
const plannedMembers = ref<RepresentativeRelayPlan['planned_members']>([])
const renameAvailable = ref(false)
const renameOpen = ref(false)
const renameBusy = ref(false)
const renameName = ref('')
const renameError = ref('')
const renameReview = ref<RepresentativeRenamePreview | null>(null)
const search = ref('')
const selected = ref<number[]>([])
const loading = ref(true)
const saving = ref(false)
const error = ref('')
const detailOpen = ref(false)
const detailLoading = ref(false)
const detailError = ref(false)
const detail = ref<RepresentativeRelayAccountDetail | null>(null)
const directOpen = ref(false)
const directSaving = ref(false)
let createRowID = 0
const MaxCreateRows = 10
const createRows = ref<Array<{ id: number; name: string; apiKey: string }>>([])
const batchResults = ref<Array<RepresentativeAccountCreateResult & { name: string }>>([])
let request = 0
let detailRequest = 0
let currentActor: (() => boolean) | undefined
let failedRefreshRequest: number | undefined
const checkingAccess = ref(false)
const accessCheckFailed = ref(false)
const canSubmit = computed(() => !checkingAccess.value && !accessCheckFailed.value)
const recovery = useRepresentativeDraftRecovery()
const scopeNotice = computed(() => {
  if (accessCheckFailed.value) return copy.value.checkFailed
  const notice = recovery.notice.value
  if (!notice || (loading.value && notice.reason === 'waiting')) return ''
  const { restored, skipped, reason } = notice
  const message = copy.value.recovery[reason]
  if (!(restored + skipped)) return message
  const counts = reason === 'waiting' || reason === 'readFailed'
    ? copy.value.pendingChanges(skipped)
    : copy.value.recoveredChanges(restored, skipped)
  return `${message} ${counts}`
})

function groupLabel(item: RepresentativeRelayGroup) {
  const context = `${item.department_name} · ${item.provider_name} · ${item.platform}`
  return wide.value ? `${context} · #${item.group_id}` : `#${item.group_id} · ${context}`
}

const keyFor = (group: RepresentativeRelayGroup) => `${group.provider_id}/${group.group_id}`
const group = computed(() => groups.value.find((item) => keyFor(item) === groupKey.value))
const draftTarget = computed(() => group.value && pool.value ? `#${group.value.group_id} · ${pool.value.group_name}` : '')
const filtered = computed(() => {
  const query = search.value.trim().toLowerCase()
  return (pool.value?.accounts ?? []).filter((item) => `${item.name} ${item.id} ${item.type}`.toLowerCase().includes(query))
})
const hasEdits = computed(() => pool.value?.accounts.some(item => selected.value.includes(item.id) !== item.desired))
const dirty = computed(() => canSubmit.value && hasEdits.value)
const canRefresh = computed(() => !!group.value && canSubmit.value && !loading.value
  && !saving.value && !directSaving.value && !renameBusy.value)

function ownsActor() {
  return ownsPage() && (currentActor?.() ?? true)
}

function ownsRequest(captured: number) {
  return captured === request && ownsActor()
}

function clearPool() {
  detailOpen.value = false
  directOpen.value = false
  renameOpen.value = false
  renameReview.value = null
  ++detailRequest
  detail.value = null
  createRows.value = []
  renameName.value = ''
  pool.value = null
  plannedMembers.value = []
  renameAvailable.value = false
  selected.value = []
  error.value = ''
}

function withdrawPool(target: RepresentativeRelayGroup, stillAllowed: boolean) {
  // Retire late detail and write callbacks without cancelling an issued write.
  request++
  recovery.withdraw(target, saving.value ? null : pool.value, selected.value, stillAllowed)
  clearPool()
  search.value = ''
  batchResults.value = []
  loading.value = false
  if (!stillAllowed) groupKey.value = ''
}

async function loadPool() {
  if (!ownsActor()) return
  const captured = ++request
  const target = group.value
  clearPool()
  if (!target) {
    loading.value = false
    return
  }
  recovery.begin(target)
  loading.value = true
  try {
    const planning = props.planning
    const plan = planning ? await getRepresentativeRelayPlan(target) : null
    const next = planning ? plan : await getRepresentativeRelayPool(target)
    if (!ownsRequest(captured)) return
    if (!next || !Array.isArray(next.accounts)) throw new Error('Missing representative account list')
    pool.value = next
    plannedMembers.value = plan?.planned_members ?? []
    renameAvailable.value = plan?.rename_available ?? false
    selected.value = recovery.selectionFor(target, next)
  } catch (err: any) {
    if (!ownsRequest(captured)) return
    if ([401, 403].includes(err?.response?.status)) {
      groups.value = groups.value.filter(item => keyFor(item) !== keyFor(target))
      withdrawPool(target, false)
      return
    }
    recovery.readFailed()
    error.value = copy.value.unavailable
  } finally {
    if (ownsRequest(captured)) loading.value = false
  }
}

watch([groupKey, () => props.planning], ([nextGroup], [previousGroup]) => {
  // Both routes share the same group options. Preserve the initial lookup
  // if navigation occurs before there is a selected group.
  if (!nextGroup && !previousGroup) return
  batchResults.value = []
  search.value = ''
  void loadPool()
})

async function showDetails(accountID: number) {
  const target = group.value
  if (!target || !ownsActor()) return
  const captured = ++detailRequest
  detail.value = null
  detailError.value = false
  detailLoading.value = true
  detailOpen.value = true
  try {
    const next = await getRepresentativeRelayAccountDetail(target, accountID)
    if (captured === detailRequest && ownsActor()) detail.value = next
  } catch {
    if (captured === detailRequest && ownsActor()) detailError.value = true
  } finally {
    if (captured === detailRequest && ownsActor()) detailLoading.value = false
  }
}

const configurationEntries = computed(() => Object.entries({
  ...(detail.value?.configuration.model_mapping && { model_mapping: detail.value.configuration.model_mapping }),
  ...detail.value?.configuration.extra,
}))

const directValid = computed(() => canSubmit.value && createRows.value.length > 0 && createRows.value.every((row) => row.name.trim() && row.apiKey.trim()))

function appendCreateRow() {
  if (createRows.value.length < MaxCreateRows) {
    createRows.value.push({ id: ++createRowID, name: '', apiKey: '' })
  }
}

function openDirect() {
  createRows.value = []
  appendCreateRow()
  directOpen.value = true
}

async function refreshAfterWrite(captured: number, target: RepresentativeRelayGroup) {
  const key = keyFor(target)
  if (!ownsRequest(captured) || groupKey.value !== key) return false
  const refreshed = loadPool()
  const refreshRequest = request
  await refreshed
  return ownsRequest(refreshRequest) && groupKey.value === key
}

function openRename() {
  if (!canSubmit.value || !renameAvailable.value || !pool.value || !ownsActor()) return
  renameName.value = pool.value.group_name
  renameReview.value = null
  renameError.value = ''
  renameOpen.value = true
}

watch(renameName, () => { renameReview.value = null })

async function reviewRename() {
  const target = group.value
  if (!target || !canSubmit.value || renameBusy.value || !renameName.value.trim() || !ownsActor()) return
  const captured = request
  renameBusy.value = true
  renameError.value = ''
  renameReview.value = null
  try {
    const review = await previewRepresentativeRelayRename(target, renameName.value)
    if (!ownsRequest(captured) || !renameOpen.value) return
    if (review) renameReview.value = review
    else renameError.value = copy.value.renamePreviewFailed
  } catch {
    if (ownsRequest(captured) && renameOpen.value) renameError.value = copy.value.renamePreviewFailed
  } finally {
    renameBusy.value = false
  }
}

async function confirmRename() {
  const target = group.value
  const review = renameReview.value
  if (!target || !review || review.group_id !== target.group_id ||
      review.new_name !== renameName.value.trim() || !canSubmit.value || renameBusy.value || !ownsActor()) return
  const captured = request
  renameBusy.value = true
  renameReview.value = null
  try {
    await confirmRepresentativeRelayRename(target, review, crypto.randomUUID())
    if (await refreshAfterWrite(captured, target) && pool.value) ElMessage.success(copy.value.renamed)
  } catch {
    if (await refreshAfterWrite(captured, target)) error.value = copy.value.renameFailed
  } finally {
    renameBusy.value = false
  }
}

async function applyDirect() {
  const target = group.value
  if (!target || !pool.value?.create_api_key_account || !directValid.value || directSaving.value || !ownsActor()) return
  const captured = request
  directSaving.value = true
  batchResults.value = []
  const accounts = createRows.value.map((row) => ({ name: row.name, api_key: row.apiKey }))
  createRows.value.forEach((row) => { row.apiKey = '' })
  try {
    if (accounts.length === 1 && accounts[0]) {
      await createRepresentativeRelayAccount(target, accounts[0].name, accounts[0].api_key)
      if (await refreshAfterWrite(captured, target) && pool.value) ElMessage.success(copy.value.applied)
      return
    }
    const results = await createRepresentativeRelayAccounts(target, accounts)
    if (!await refreshAfterWrite(captured, target)) return
    batchResults.value = accounts.map((account, index) => ({
      name: account.name,
      status: results[index]?.status ?? 'unverified',
      account_id: results[index]?.account_id,
    }))
  } catch {
    if (await refreshAfterWrite(captured, target)) error.value = copy.value.directFailed
  } finally {
    directSaving.value = false
  }
}

async function save() {
  const target = group.value
  if (!target || !pool.value?.editable || !dirty.value || saving.value || !ownsActor()) return
  const captured = request
  saving.value = true
  try {
    const checked = new Set(selected.value)
    const ids = pool.value.accounts.filter(row => checked.has(row.id)).map(row => row.id)
    await saveRepresentativeRelayDraft(target, pool.value.revision, ids)
    if (await refreshAfterWrite(captured, target) && pool.value) ElMessage.success(copy.value.saved)
  } catch {
    if (await refreshAfterWrite(captured, target)) error.value = copy.value.saveFailed
  } finally {
    saving.value = false
  }
}

function discardChanges() {
  if (!canRefresh.value || !hasEdits.value || !group.value || !pool.value || !ownsActor()) return
  recovery.clear()
  selected.value = recovery.selectionFor(group.value, pool.value)
}

function refreshPool(actor?: () => boolean) {
  if (!canRefresh.value) return
  // A previously withdrawn list already has a checked target and paused edits.
  if (!hasEdits.value) return loadPool()
  return recheckRepresentativeGroups(actor, true)
}

async function recheckRepresentativeGroups(actor = currentActor, refreshDraft = false) {
  // The initial options lookup already covers a drawer opened during it.
  if (!actor?.() || !ownsPage() || checkingAccess.value || (loading.value && !groupKey.value)) return
  currentActor = actor
  const captured = request
  const target = group.value
  const current = () => ownsRequest(captured) && group.value === target
  checkingAccess.value = true
  try {
    const next = await listRepresentativeRelayGroups(current)
    if (!current()) return
    accessCheckFailed.value = false
    const change = target && narrowedPoolScope(target, groups.value, next)
    groups.value = next
    if (!target) error.value = ''
    else if (change === 'lost') withdrawPool(target, false)
    else {
      if (change === 'narrowed') withdrawPool(target, true)
      else if (refreshDraft) recovery.withdraw(target, pool.value, selected.value, true)
      if (refreshDraft) void loadPool()
    }
  } catch (err: any) {
    if (!current()) return
    if (![401, 403].includes(err?.response?.status)) {
      failedRefreshRequest = refreshDraft ? captured : undefined
      accessCheckFailed.value = true
      return
    }
    accessCheckFailed.value = false
    groups.value = []
    if (target) withdrawPool(target, false)
  } finally {
    checkingAccess.value = false
  }
}

async function loadGroups() {
  if (!ownsActor()) return
  const captured = ++request
  loading.value = true
  error.value = ''
  try {
    const options = await listRepresentativeRelayGroups(() => ownsRequest(captured))
    if (ownsRequest(captured)) {
      accessCheckFailed.value = false
      groups.value = options
      groupKey.value = options[0] ? keyFor(options[0]) : ''
    }
  } catch {
    if (ownsRequest(captured)) error.value = copy.value.unavailable
  } finally {
    if (ownsRequest(captured) && !groupKey.value) loading.value = false
  }
}
onMounted(loadGroups)
onBeforeUnmount(() => {
  request++
  detailRequest++
  recovery.clear()
  currentActor = undefined
})
</script>

<template>
  <AppLayout v-slot="{ representativeActor }" :representative-relay-navigation="{ has_groups: groups.length > 0 }"
    @recheck-representative-groups="recheckRepresentativeGroups">
    <section class="mx-auto max-w-5xl space-y-5" v-loading="loading">
      <h1 class="text-2xl font-semibold text-slate-900">{{ t(planning ? 'nav.relayPlanning' : 'nav.relayAccounts') }}</h1>
      <el-alert v-if="scopeNotice" data-testid="representative-scope-notice"
        :title="scopeNotice" type="warning" :closable="false" show-icon>
        <el-button v-if="accessCheckFailed" data-testid="representative-recheck" text type="primary"
          :loading="checkingAccess" @click="recheckRepresentativeGroups(currentActor, failedRefreshRequest === request)">
          {{ copy.recheck }}
        </el-button>
      </el-alert>
      <el-alert v-if="error" :title="error" type="error" :closable="false" />
      <el-button v-if="error && !groups.length" :disabled="loading" @click="loadGroups">{{ copy.refresh }}</el-button>
      <el-empty v-if="!loading && !error && !groups.length" :description="copy.noGroups" />
      <div v-if="groups.length" class="flex flex-wrap items-end gap-3">
        <label class="flex min-w-0 grow basis-full flex-col gap-1 text-sm sm:max-w-xl xl:basis-auto">
          {{ copy.group }}
          <el-select v-model="groupKey" :aria-label="copy.group" :disabled="saving || directSaving || renameBusy"
            :fit-input-width="!wide" class="w-full">
            <el-option
              v-for="item in groups" :key="keyFor(item)" :value="keyFor(item)"
              :label="groupLabel(item)"
              :class="{ '!h-auto !whitespace-normal !py-2 !leading-5 [overflow-wrap:anywhere]': !wide }"
            />
          </el-select>
        </label>
        <el-button :disabled="!canRefresh || (hasEdits && !representativeActor?.())"
          :title="hasEdits ? copy.refreshHint : undefined" :aria-describedby="hasEdits ? refreshHintID : undefined"
          @click="refreshPool(representativeActor)">{{ copy.refresh }}</el-button>
        <el-button v-if="planning && renameAvailable" :disabled="!canSubmit || saving" @click="openRename">{{ copy.renameGroup }}</el-button>
        <el-button v-if="!planning && pool?.create_api_key_account" :disabled="!canSubmit" type="primary" @click="openDirect">{{ copy.create }}</el-button>
      </div>
      <template v-if="pool">
        <div class="space-y-1">
          <h2 class="text-lg font-medium [overflow-wrap:anywhere]">{{ pool.group_name }}</h2>
          <p v-if="!wide && group" data-testid="representative-current-group" class="text-sm text-slate-700 [overflow-wrap:anywhere]">
            {{ groupLabel(group) }}
          </p>
          <p class="text-sm text-slate-600">{{ pool.editable ? copy.review : copy.locked }}</p>
        </div>
        <section v-if="planning" class="space-y-2 rounded-lg border border-slate-200 px-4 py-3">
          <h3 class="font-medium text-slate-900">{{ copy.plannedMembers }}</h3>
          <p v-if="!plannedMembers.length" class="text-sm text-slate-500">{{ copy.noPlannedMembers }}</p>
          <ul v-else class="grid grid-cols-1 gap-2 text-sm sm:grid-cols-2">
            <li v-for="member in plannedMembers" :key="member.user_id">
              {{ member.username }} <span class="text-slate-500">#{{ member.user_id }}</span>
            </li>
          </ul>
        </section>
        <el-input v-model="search" :aria-label="copy.search" :placeholder="copy.search" clearable class="max-w-sm" />
        <el-checkbox-group v-model="selected" :disabled="saving || checkingAccess || !pool.editable" :aria-label="copy.draft">
          <el-table v-if="wide" :data="filtered" row-key="id" stripe>
            <el-table-column :label="copy.account" min-width="180">
              <template #default="{ row }">
                <el-button v-if="row.attached" link type="primary" @click="showDetails(row.id)">{{ row.name }}</el-button>
                <span v-else>{{ row.name }}</span>
                <span class="ml-1 text-slate-500">#{{ row.id }}</span>
              </template>
            </el-table-column>
            <el-table-column :label="copy.attached" min-width="140">
              <template #default="{ row }">{{ row.attached ? copy.inGroup : copy.otherGroup }}</template>
            </el-table-column>
            <el-table-column :label="copy.type" prop="type" min-width="90" />
            <el-table-column :label="copy.status" prop="status" min-width="90" />
            <el-table-column :label="copy.draft" width="120">
              <template #default="{ row }">
                <el-checkbox :value="row.id">
                  <span class="sr-only">{{ copy.draft }} · {{ row.name }} #{{ row.id }}</span>
                </el-checkbox>
              </template>
            </el-table-column>
          </el-table>
          <ul v-else-if="filtered.length" class="divide-y divide-slate-200 border-y border-slate-200 text-sm">
            <li v-for="row in filtered" :key="row.id" :data-testid="`representative-account-${row.id}`"
              class="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-2 py-2 [overflow-wrap:anywhere]">
              <div class="min-w-0 font-medium tabular-nums text-slate-700">{{ copy.account }} #{{ row.id }}</div>
              <el-checkbox :value="row.id" class="!mr-0 min-h-11 [&_input]:scroll-mt-16 md:[&_input]:scroll-mt-2">
                <span class="block w-32 leading-5 sm:w-44">
                  {{ copy.draft }}<span class="sr-only"> · {{ row.name }} #{{ row.id }}</span>
                  <span class="block truncate text-xs text-slate-600" :title="draftTarget">{{ draftTarget }}</span>
                </span>
              </el-checkbox>
              <el-button v-if="row.attached" link type="primary" :aria-label="`${row.name} #${row.id}`"
                class="col-span-2 w-fit max-w-full scroll-mt-16 !h-auto !justify-start !whitespace-normal !text-left md:scroll-mt-2"
                @click="showDetails(row.id)">
                <span class="min-w-0 leading-5 [overflow-wrap:anywhere]">{{ row.name }}</span>
              </el-button>
              <span v-else class="col-span-2 min-w-0">{{ row.name }}</span>
              <p class="col-span-2 text-slate-600 [overflow-wrap:anywhere]">
                {{ row.attached ? copy.inGroup : copy.otherGroup }} · {{ copy.type }} {{ row.type }} · {{ copy.status }} {{ row.status }}
              </p>
            </li>
          </ul>
          <el-empty v-else :image-size="64" />
        </el-checkbox-group>
        <div class="flex items-center gap-3">
          <el-button data-testid="representative-save-draft" type="primary" class="shrink-0 scroll-mt-16 md:scroll-mt-2"
            :aria-describedby="wide ? undefined : saveTargetID" :disabled="!pool.editable || !dirty" :loading="saving" @click="save">
            {{ copy.save }}
          </el-button>
          <span v-if="!wide" :id="saveTargetID" data-testid="representative-save-target"
            class="min-w-0 text-sm text-slate-700 [overflow-wrap:anywhere]">{{ draftTarget }}</span>
        </div>
        <div v-if="hasEdits" class="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-slate-600">
          <span :id="refreshHintID">{{ copy.refreshHint }}</span>
          <el-button text :disabled="!canRefresh" :title="draftTarget" :aria-describedby="wide ? refreshHintID : saveTargetID"
            @click="discardChanges">{{ copy.discard }}</el-button>
        </div>
      </template>
      <section v-if="batchResults.length" class="space-y-2" aria-live="polite">
        <h2 class="text-lg font-medium">{{ copy.batchResult }}</h2>
        <ul class="divide-y divide-slate-200">
          <li v-for="(item, index) in batchResults" :key="index" class="flex justify-between gap-3 py-2 text-sm">
            <span class="min-w-0 break-words">{{ item.name }} <span v-if="item.account_id">#{{ item.account_id }}</span></span>
            <span class="shrink-0 text-slate-600">{{ copy[item.status] }}</span>
          </li>
        </ul>
      </section>
      <el-dialog
        v-if="planning" v-model="renameOpen" :title="copy.renameGroup" width="min(32rem, 92vw)"
        :close-on-click-modal="!renameBusy" :close-on-press-escape="!renameBusy" :show-close="!renameBusy"
      >
        <label class="flex flex-col gap-2">
          {{ copy.newGroupName }}
          <el-input v-model="renameName" :aria-label="copy.newGroupName" :maxlength="100" :disabled="renameBusy" />
        </label>
        <el-alert v-if="renameError" class="mt-3" :title="renameError" type="error" :closable="false" />
        <dl v-if="renameReview" class="mt-4 grid grid-cols-2 gap-2 text-sm">
          <dt>{{ copy.currentGroupName }}</dt><dd class="break-words">{{ renameReview.current_name }}</dd>
          <dt>{{ copy.newGroupName }}</dt><dd class="break-words">{{ renameReview.new_name }}</dd>
        </dl>
        <template #footer>
          <el-button v-if="!renameReview" :loading="renameBusy" :disabled="!canSubmit || !renameName.trim() || renameName.trim() === pool?.group_name" @click="reviewRename">{{ copy.reviewRename }}</el-button>
          <el-button v-else type="primary" :loading="renameBusy" :disabled="!canSubmit" @click="confirmRename">{{ copy.confirmRename }}</el-button>
        </template>
      </el-dialog>
      <el-dialog
        v-model="directOpen" :title="copy.create" width="min(36rem, 92vw)"
        :close-on-click-modal="!directSaving" :close-on-press-escape="!directSaving" :show-close="!directSaving"
        destroy-on-close @closed="createRows = []"
      >
        <div class="max-h-[52vh] space-y-4 overflow-y-auto">
          <div
            v-for="(row, index) in createRows" :key="row.id"
            class="space-y-3" :class="{ 'border-b border-slate-200 pb-3': createRows.length > 1 }"
          >
            <label class="flex flex-col gap-1">
              {{ copy.accountName }}
              <el-input v-model="row.name" :maxlength="100" :disabled="directSaving" />
            </label>
            <label class="flex flex-col gap-1">
              {{ copy.apiKey }}
              <el-input v-model="row.apiKey" type="password" autocomplete="new-password" :disabled="directSaving" />
            </label>
            <el-button v-if="createRows.length > 1" text :disabled="directSaving" @click="createRows.splice(index, 1)">
              {{ copy.removeAccount }}
            </el-button>
          </div>
          <el-button text :disabled="directSaving || createRows.length >= MaxCreateRows" @click="appendCreateRow">
            {{ copy.addAccount }}
          </el-button>
        </div>
        <template #footer>
          <el-button type="primary" :loading="directSaving" :disabled="!directValid" @click="applyDirect">{{ copy.apply }}</el-button>
        </template>
      </el-dialog>
      <el-dialog v-model="detailOpen" :title="detail?.name || copy.details" width="min(36rem, 92vw)" destroy-on-close>
        <div v-loading="detailLoading" class="min-h-16">
          <el-alert v-if="detailError" :title="copy.unavailable" type="error" :closable="false" />
          <dl v-if="detail" class="space-y-2 text-sm">
            <div class="flex justify-between gap-3"><dt>{{ copy.schedulable }}</dt><dd>{{ detail.schedulable ? copy.yes : copy.no }}</dd></div>
            <div class="flex justify-between gap-3"><dt>{{ copy.resetCredits }}</dt><dd>{{ detail.reset_credits_available ?? '—' }}</dd></div>
            <div v-for="[key, value] in configurationEntries" :key="key" class="border-t border-slate-200 pt-2">
              <dt class="break-all font-medium">{{ key }}</dt>
              <dd class="whitespace-pre-wrap break-all">{{ typeof value === 'string' ? value : JSON.stringify(value, null, 2) }}</dd>
            </div>
          </dl>
          <p v-if="detail && !configurationEntries.length" class="mt-2 text-sm text-slate-500">{{ copy.noConfiguration }}</p>
        </div>
      </el-dialog>
    </section>
  </AppLayout>
</template>
