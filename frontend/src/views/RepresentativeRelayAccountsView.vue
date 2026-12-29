<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import AppLayout from '@/components/AppLayout.vue'
import RepresentativeAccountPoolEditor from '@/components/relay/RepresentativeAccountPoolEditor.vue'
import { usePageOwner } from '@/composables/usePageSession'
import { useAuthStore } from '@/stores/auth'
import {
  createRepresentativeRelayAccount,
  createRepresentativeRelayAccounts,
  confirmRepresentativeRelayRename,
  getRepresentativeRelayPlan,
  getRepresentativeRelayPool,
  getRepresentativeRelayAccountDetail,
  getRepresentativePoolOperation,
  listPendingRepresentativePoolOperations,
  listRepresentativeRelayGroups,
  previewRepresentativeRelayRename,
  saveRepresentativeRelayDraft,
  type RepresentativeAccountCreateResult,
  type RepresentativeRelayGroup,
  type RepresentativeRelayAccountDetail,
  type RepresentativeRelayPool,
  type RepresentativeRelayPlan,
  type RepresentativeRenamePreview,
  type PendingRepresentativePoolOperation,
} from '@/api/representativeRelayAccounts'
import { useI18n } from '@/i18n'

const props = defineProps<{ planning?: boolean }>()
const { t, locale } = useI18n()
const ownsPage = usePageOwner()
const auth = useAuthStore()
const verifiedActorId = ref<number>()
const profileFailed = ref(false)
let profileLoading = false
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
  search: '搜索账号名称、ID 或类型',
  account: '账号',
  editPool: '预览账号池变更',
  checkPool: '核对账号池结果',
  pendingPools: '待核对的账号池变更',
  poolUnknown: '暂未核实 Relay 结果。管理员可用原回执核对。',
  poolRejected: 'Relay 已核实这笔变更未提交。',
  pendingPoolsUnavailable: '无法读取待核对的账号池变更。',
  profileUnavailable: '无法读取当前登录资料。',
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
  search: 'Search by account name, ID, or type',
  account: 'Account',
  editPool: 'Preview account pool changes',
  checkPool: 'Check account pool result',
  pendingPools: 'Account pool changes awaiting verification',
  poolUnknown: 'The Relay result is still unverified. An administrator can check the original receipt.',
  poolRejected: 'Relay verified that this change did not commit.',
  pendingPoolsUnavailable: 'Could not load the account pool changes awaiting verification.',
  profileUnavailable: 'Could not load your profile.',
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
const groupsLoaded = ref(false)
const groupKey = ref('')
const pool = ref<RepresentativeRelayPool | null>(null)
const poolEditorOpen = ref(false)
const pendingPools = ref<PendingRepresentativePoolOperation[]>([])
const pendingPoolsLoaded = ref(false)
const pendingPoolsUnavailable = ref(false)
const checkingPool = ref('')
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
let pendingPoolsRequest = 0
let disposed = false

const keyFor = (group: RepresentativeRelayGroup) => `${group.provider_id}/${group.group_id}`
const group = computed(() => groups.value.find((item) => keyFor(item) === groupKey.value))
const actorId = computed(() => {
  const verified = verifiedActorId.value
  return verified !== undefined && verified === auth.user?.id && ownsPage() ? verified : undefined
})
const relayNavigation = computed(() => actorId.value === undefined ? {} : {
  actorId: actorId.value,
  has_groups: groupsLoaded.value ? groups.value.length > 0 : undefined,
  has_pending_operations: pendingPoolsLoaded.value ? pendingPools.value.length > 0 : undefined,
})
const filtered = computed(() => {
  const query = search.value.trim().toLowerCase()
  return (pool.value?.accounts ?? []).filter((item) => `${item.name} ${item.id} ${item.type}`.toLowerCase().includes(query))
})
const dirty = computed(() => pool.value?.accounts.some((item) => selected.value.includes(item.id) !== item.desired))

function ownsRepresentativeData() {
  return !disposed && actorId.value !== undefined && ownsPage()
}

function ownsRequest(captured: number) {
  return captured === request && ownsRepresentativeData()
}

async function loadPool() {
  if (!ownsRepresentativeData()) return
  const captured = ++request
  const target = group.value
  detailOpen.value = false
  directOpen.value = false
  poolEditorOpen.value = false
  renameOpen.value = false
  renameReview.value = null
  ++detailRequest
  pool.value = null
  plannedMembers.value = []
  renameAvailable.value = false
  selected.value = []
  error.value = ''
  if (!target) {
    loading.value = false
    return
  }
  loading.value = true
  try {
    const planning = props.planning
    const plan = planning ? await getRepresentativeRelayPlan(target) : null
    const next = planning ? plan : await getRepresentativeRelayPool(target)
    if (!ownsRequest(captured)) return
    pool.value = next
    plannedMembers.value = plan?.planned_members ?? []
    renameAvailable.value = plan?.rename_available ?? false
    selected.value = next?.accounts.filter((account) => account.desired).map((account) => account.id) ?? []
  } catch {
    if (ownsRequest(captured)) error.value = copy.value.unavailable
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
  if (!target || !ownsRepresentativeData()) return
  const captured = ++detailRequest
  detail.value = null
  detailError.value = false
  detailLoading.value = true
  detailOpen.value = true
  try {
    const next = await getRepresentativeRelayAccountDetail(target, accountID)
    if (captured === detailRequest && ownsRepresentativeData()) detail.value = next
  } catch {
    if (captured === detailRequest && ownsRepresentativeData()) detailError.value = true
  } finally {
    if (captured === detailRequest && ownsRepresentativeData()) detailLoading.value = false
  }
}

const configurationEntries = computed(() => Object.entries({
  ...(detail.value?.configuration.model_mapping && { model_mapping: detail.value.configuration.model_mapping }),
  ...detail.value?.configuration.extra,
}))

const directValid = computed(() => createRows.value.length > 0 && createRows.value.every((row) => row.name.trim() && row.apiKey.trim()))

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

async function finishPoolEdit(key: string) {
  if (!ownsRepresentativeData()) return
  settlePendingPool(key)
  await loadGroups()
  if (ownsRepresentativeData()) ElMessage.success(copy.value.applied)
}

async function loadPendingPools() {
  if (!ownsRepresentativeData()) return
  const captured = ++pendingPoolsRequest
  try {
    const operations = await listPendingRepresentativePoolOperations()
    if (captured === pendingPoolsRequest && ownsRepresentativeData()) {
      pendingPools.value = operations
      pendingPoolsLoaded.value = true
      pendingPoolsUnavailable.value = false
    }
  } catch {
    if (captured === pendingPoolsRequest && ownsRepresentativeData()) pendingPoolsUnavailable.value = true
  }
}

function settlePendingPool(key: string) {
  if (!ownsRepresentativeData()) return
  pendingPools.value = pendingPools.value.filter((item) => item.operation_key !== key)
  // The receipt settles this operation before any older list response can
  // publish again. Refresh the list to pick up other outstanding work.
  void loadPendingPools()
}

async function checkPendingPool(key: string) {
  if (checkingPool.value || !ownsRepresentativeData()) return
  checkingPool.value = key
  try {
    const result = await getRepresentativePoolOperation(key)
    if (!ownsRepresentativeData()) return
    if (result === 'unknown') {
      ElMessage.info(copy.value.poolUnknown)
      return
    }
    settlePendingPool(key)
    if (result === 'committed') ElMessage.success(copy.value.applied)
    else ElMessage.info(copy.value.poolRejected)
    if (group.value) await loadGroups()
  } catch {
    if (ownsRepresentativeData()) ElMessage.info(copy.value.poolUnknown)
  } finally {
    if (ownsRepresentativeData()) checkingPool.value = ''
  }
}

function openRename() {
  if (!renameAvailable.value || !pool.value || !ownsRepresentativeData()) return
  renameName.value = pool.value.group_name
  renameReview.value = null
  renameError.value = ''
  renameOpen.value = true
}

watch(renameName, () => { renameReview.value = null })

async function reviewRename() {
  const target = group.value
  if (!target || renameBusy.value || !renameName.value.trim() || !ownsRepresentativeData()) return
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
      review.new_name !== renameName.value.trim() || renameBusy.value || !ownsRepresentativeData()) return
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
  if (!target || !pool.value?.create_api_key_account || !directValid.value || directSaving.value || !ownsRepresentativeData()) return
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
  if (!target || !pool.value?.editable || !dirty.value || saving.value || !ownsRepresentativeData()) return
  const captured = request
  saving.value = true
  try {
    await saveRepresentativeRelayDraft(target, pool.value.revision, selected.value)
    if (await refreshAfterWrite(captured, target) && pool.value) ElMessage.success(copy.value.saved)
  } catch {
    if (await refreshAfterWrite(captured, target)) error.value = copy.value.saveFailed
  } finally {
    saving.value = false
  }
}

async function loadGroups() {
  if (!ownsRepresentativeData()) return
  const captured = ++request
  loading.value = true
  error.value = ''
  try {
    const options = await listRepresentativeRelayGroups()
    if (ownsRequest(captured)) {
      const previousKey = groupKey.value
      groups.value = options
      groupsLoaded.value = true
      groupKey.value = options.some((option) => keyFor(option) === previousKey)
        ? previousKey
        : options[0] ? keyFor(options[0]) : ''
      if (groupKey.value && groupKey.value === previousKey) await loadPool()
    }
  } catch {
    if (ownsRequest(captured)) error.value = copy.value.unavailable
  } finally {
    if (ownsRequest(captured) && !groupKey.value) loading.value = false
  }
}
async function loadProfile(retry = false) {
  if (disposed || profileLoading || !ownsPage()) return
  profileLoading = true
  profileFailed.value = false
  try {
    const user = auth.user ?? await (retry ? auth.ensureUser() : auth.waitForProfile())
    if (disposed || !ownsPage()) return
    if (!user || auth.user?.id !== user.id) {
      profileFailed.value = true
      return
    }
    verifiedActorId.value = user.id
    void loadGroups()
    void loadPendingPools()
  } finally {
    profileLoading = false
  }
}

onMounted(loadProfile)
onUnmounted(() => {
  disposed = true
  request++
  detailRequest++
  pendingPoolsRequest++
})
</script>

<template>
  <AppLayout :representative-relay-navigation="relayNavigation">
    <section v-if="actorId === undefined" class="mx-auto max-w-5xl space-y-5">
      <h1 class="text-2xl font-semibold text-slate-900">{{ t(planning ? 'nav.relayPlanning' : 'nav.relayAccounts') }}</h1>
      <el-alert v-if="profileFailed" :title="copy.profileUnavailable" type="error" :closable="false">
        <el-button text @click="loadProfile(true)">{{ t('pagination.retry') }}</el-button>
      </el-alert>
      <p v-else role="status">{{ t('settings.loading') }}</p>
    </section>
    <section v-else class="mx-auto max-w-5xl space-y-5" v-loading="loading">
      <h1 class="text-2xl font-semibold text-slate-900">{{ t(planning ? 'nav.relayPlanning' : 'nav.relayAccounts') }}</h1>
      <el-alert v-if="error" :title="error" type="error" :closable="false" />
      <el-alert v-if="pendingPoolsUnavailable" :title="copy.pendingPoolsUnavailable" type="warning" :closable="false">
        <el-button text @click="loadPendingPools">{{ copy.refresh }}</el-button>
      </el-alert>
      <section v-if="pendingPools.length" class="space-y-2 rounded-lg border border-slate-200 px-4 py-3">
        <h2 class="font-medium text-slate-900">{{ copy.pendingPools }}</h2>
        <ul class="flex flex-wrap gap-2">
          <li v-for="item in pendingPools" :key="item.operation_key">
            <el-button :loading="checkingPool === item.operation_key" :disabled="!!checkingPool"
              @click="checkPendingPool(item.operation_key)">{{ copy.checkPool }} · {{ item.operation_key.slice(0, 8) }}</el-button>
          </li>
        </ul>
      </section>
      <el-button v-if="error && !groups.length" :disabled="loading" @click="loadGroups">{{ copy.refresh }}</el-button>
      <el-empty v-if="!loading && !error && !groups.length" :description="copy.noGroups" />
      <div v-if="groups.length" class="flex flex-wrap items-end gap-3">
        <label class="flex min-w-0 grow flex-col gap-1 text-sm sm:max-w-xl">
          {{ copy.group }}
          <el-select v-model="groupKey" :aria-label="copy.group" :disabled="saving || directSaving || renameBusy" class="w-full">
            <el-option
              v-for="item in groups" :key="keyFor(item)" :value="keyFor(item)"
              :label="`${item.department_name} · ${item.provider_name} · ${item.platform} · #${item.group_id}`"
            />
          </el-select>
        </label>
        <el-button :disabled="loading || saving || directSaving || renameBusy" @click="loadPool">{{ copy.refresh }}</el-button>
        <el-button v-if="planning && renameAvailable" :disabled="saving" @click="openRename">{{ copy.renameGroup }}</el-button>
        <el-button v-if="pool?.preview_account_pool" :disabled="saving || directSaving || renameBusy" @click="poolEditorOpen = true">
          {{ copy.editPool }}
        </el-button>
        <el-button v-if="!planning && pool?.create_api_key_account" type="primary" @click="openDirect">{{ copy.create }}</el-button>
      </div>
      <template v-if="pool">
        <div class="space-y-1">
          <h2 class="text-lg font-medium">{{ pool.group_name }}</h2>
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
        <el-checkbox-group v-model="selected" :disabled="saving || !pool.editable">
          <el-table :data="filtered" row-key="id" stripe>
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
                <el-checkbox :value="row.id" :aria-label="`${copy.draft} · ${row.name}`" />
              </template>
            </el-table-column>
          </el-table>
        </el-checkbox-group>
        <el-button type="primary" :disabled="!pool.editable || !dirty" :loading="saving" @click="save">
          {{ copy.save }}
        </el-button>
      </template>
      <RepresentativeAccountPoolEditor
        v-if="poolEditorOpen && group && pool" :anchor="group" :groups="groups" :initial-pool="pool"
        @close="poolEditorOpen = false" @applied="finishPoolEdit" @pending="loadPendingPools" @settled="settlePendingPool"
      />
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
          <el-button v-if="!renameReview" :loading="renameBusy" :disabled="!renameName.trim() || renameName.trim() === pool?.group_name" @click="reviewRename">{{ copy.reviewRename }}</el-button>
          <el-button v-else type="primary" :loading="renameBusy" @click="confirmRename">{{ copy.confirmRename }}</el-button>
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
