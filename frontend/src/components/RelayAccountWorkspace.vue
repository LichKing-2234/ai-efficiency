<script setup lang="ts">
import { computed, onMounted, onScopeDispose, ref, watch } from 'vue'
import { usePageOwner } from '@/composables/usePageSession'
import { ElMessage } from 'element-plus'
import 'element-plus/es/components/message/style/css'
import {
  confirmAccountBinding,
  listAccountWorkspaceAccounts,
  listPendingAccountBindings,
  readAccountBindingStatus,
  previewAccountBinding,
  type AccountBindingPreview,
  type AccountWorkspaceAccount,
  type AccountWorkspaceGroup,
} from '@/api/accountWorkspace'

const props = withDefaults(defineProps<{ admin?: boolean }>(), { admin: false })

const ownsPage = usePageOwner()
let disposed = false
onScopeDispose(() => { disposed = true })
const isRequestCurrent = () => !disposed && ownsPage()

const loading = ref(true)
const error = ref('')
const accounts = ref<AccountWorkspaceAccount[]>([])
const query = ref('')
const platform = ref('')
const type = ref('')
const status = ref('')
const providerID = ref(0)
const selected = ref<AccountWorkspaceAccount | null>(null)
const selectedGroups = ref<number[]>([])
const drawerOpen = ref(false)
const preview = ref<AccountBindingPreview | null>(null)
const previewing = ref(false)
const confirming = ref(false)
const confirmed = ref(false)
const pendingKeys = ref<string[]>([])
const recoveryKey = ref('')
const checkingKey = ref('')
const pendingReadFailed = ref(false)
const reviewSequence = ref(0)
let request = 0

const providerOptions = computed(() => Array.from(new Map(accounts.value.map((account) => [account.provider_id, account.provider_name])).entries()).map(([id, name]) => ({ id, name })))
const platformOptions = computed(() => Array.from(new Set(accounts.value.map((account) => account.platform).filter(Boolean))).sort())
const typeOptions = computed(() => Array.from(new Set(accounts.value.map((account) => account.type).filter(Boolean))).sort())
const statusOptions = computed(() => Array.from(new Set(accounts.value.map((account) => account.status).filter(Boolean))).sort())
const manageableGroups = computed<AccountWorkspaceGroup[]>(() => selected.value?.manageable_groups ?? [])
const currentGroupIDs = computed(() => new Set((selected.value?.current_groups ?? []).filter((group) => group.manageable).map((group) => group.group_id)))

function groupLabel(group: AccountWorkspaceGroup) {
  return `${group.name || `Group #${group.group_id}`} (#${group.group_id})`
}

function bindingLabel(statusValue: string) {
  if (statusValue === 'managed') return '已纳管'
  if (statusValue === 'bound_elsewhere') return '已绑定其他分组'
  return '未绑定'
}

async function load() {
  if (!isRequestCurrent()) return
  const current = ++request
  loading.value = true
  error.value = ''
  try {
    const page = await listAccountWorkspaceAccounts(props.admin, {
      ...(providerID.value > 0 ? { provider_id: providerID.value } : {}),
      ...(platform.value ? { platform: platform.value } : {}),
      ...(type.value ? { type: type.value } : {}),
      ...(status.value ? { status: status.value } : {}),
      ...(query.value.trim() ? { q: query.value.trim() } : {}),
      page: 1, page_size: 100,
    }, isRequestCurrent)
    if (current !== request || !isRequestCurrent()) return
    accounts.value = page.items
  } catch (err: any) {
    if (current !== request || !isRequestCurrent()) return
    error.value = err.response?.data?.message || err.message || '无法读取 Relay 账号'
    accounts.value = []
  } finally {
    if (current === request) loading.value = false
  }
}

function openBinding(account: AccountWorkspaceAccount) {
  selected.value = account
  selectedGroups.value = account.manageable_groups.filter((group) => currentGroupIDs.value.has(group.group_id)).map((group) => group.group_id)
  preview.value = null
  confirmed.value = false
  drawerOpen.value = true
}

function openBindingRow(row: unknown) {
  openBinding(row as AccountWorkspaceAccount)
}

const unavailableMessages: Record<string, string> = {
  requires_bound_group: '需要保留至少一个绑定分组。',
  requires_authorized_anchor: '该账号尚无可管理的已绑定分组，当前 Relay 未开放首次纳管。',
  relationships_unverified: '无法核实账号的现有分组及优先级。',
  authority_unverified: '无法确认 Relay 读取与提交使用同一数据源。',
  scoped_writer_unavailable: '当前分组的受限 Relay 写入尚未就绪。',
}

async function loadPending() {
  if (!isRequestCurrent()) return
  try {
    const keys = await listPendingAccountBindings(props.admin, isRequestCurrent)
    if (!isRequestCurrent()) return
    pendingKeys.value = [...new Set([...pendingKeys.value, ...keys])]
    pendingReadFailed.value = false
  } catch {
    if (isRequestCurrent()) pendingReadFailed.value = true
  }
}

async function reviewBinding() {
  if (!selected.value || previewing.value || confirming.value || !isRequestCurrent()) return
  const row = selected.value
  const sequence = ++reviewSequence.value
  const groups = [...selectedGroups.value]
  previewing.value = true
  preview.value = null
  confirmed.value = false
  try {
    const result = await previewAccountBinding(props.admin, row.account_id, {
      provider_id: row.provider_id,
      group_ids: groups,
    }, isRequestCurrent)
    if (isRequestCurrent() && drawerOpen.value && selected.value === row && sequence === reviewSequence.value) preview.value = result
  } catch {
    if (isRequestCurrent() && drawerOpen.value && selected.value === row) ElMessage.warning('无法预览账号绑定。请重新读取后再试。')
  } finally {
    previewing.value = false
  }
}

async function confirmBinding() {
  const row = selected.value
  const review = preview.value
  if (!row || !review?.can_confirm || !review.operation_key || confirming.value || !isRequestCurrent()) return
  const key = review.operation_key
  confirming.value = true
  preview.value = null
  try {
    const result = await confirmAccountBinding(props.admin, row.account_id, {
      provider_id: row.provider_id,
      group_ids: [...selectedGroups.value],
      expected_fingerprint: review.fingerprint,
      expected_revision: review.revision,
      operation_key: key,
      expires_at: review.expires_at,
    }, isRequestCurrent)
    if (!isRequestCurrent()) return
    if (result?.status === 'committed' || result?.status === 'unchanged') {
      confirmed.value = true
      ElMessage.success(result.status === 'committed' ? '已核实 Relay 提交回执' : '已核实当前绑定，无需更改')
      await load()
      if (!isRequestCurrent()) return
      const latest = accounts.value.find(account => account.provider_id === row.provider_id && account.account_id === row.account_id)
      if (latest) {
        selected.value = latest
        selectedGroups.value = latest.current_groups.filter(group => group.manageable).map(group => group.group_id)
      } else {
        drawerOpen.value = false
      }
    } else if (result?.status === 'rejected') {
      ElMessage.warning('Relay 已确认本次未提交。请重新读取后预览。')
      await load()
    } else {
      rememberUnknown(key)
    }
  } catch (err: any) {
    if (!isRequestCurrent()) return
    const statusCode = err.response?.status
    if ([400, 401, 403, 409, 422].includes(statusCode)) {
      ElMessage.warning(statusCode === 409 ? '本次确认已停止。请核对待确认操作，再重新读取或预览。' : '本次请求未获准，请重新读取权限。')
      await loadPending()
    } else {
      rememberUnknown(key)
    }
  } finally {
    confirming.value = false
  }
}

function rememberUnknown(key: string) {
  pendingKeys.value = [...new Set([...pendingKeys.value, key])]
  ElMessage.warning('Relay 提交结果待确认，请查询原操作。')
}

async function checkBinding(key: string) {
  if (checkingKey.value || !isRequestCurrent()) return
  checkingKey.value = key
  try {
    const result = await readAccountBindingStatus(props.admin, key, isRequestCurrent)
    if (!isRequestCurrent()) return
    if (result?.status === 'committed' || result?.status === 'rejected') {
      pendingKeys.value = pendingKeys.value.filter(item => item !== key)
      ElMessage.info(result.status === 'committed' ? '原操作已提交' : '原操作未提交')
      await load()
    } else {
      ElMessage.warning(props.admin ? '尚无可核实的终态回执。' : '尚无终态回执，请由管理员使用原操作号核对。')
    }
  } catch {
    if (isRequestCurrent()) ElMessage.warning(props.admin ? '尚无可核实的终态回执。' : '尚无终态回执，请由管理员使用原操作号核对。')
  } finally {
    checkingKey.value = ''
  }
}

watch(selectedGroups, () => {
  reviewSequence.value++
  preview.value = null
}, { flush: 'sync' })
watch([query, platform, type, status, providerID], () => { void load() })
onMounted(() => { void load(); void loadPending() })
</script>

<template>
  <section class="space-y-4 rounded-lg border border-slate-200 bg-white p-4 shadow-sm" data-testid="relay-account-workspace">
    <div class="flex flex-wrap items-start justify-between gap-3">
      <div>
        <h2 class="text-lg font-semibold text-slate-900">Relay 账号工作台</h2>
        <p class="mt-1 text-sm text-slate-500">账号关系独立于 AE 成员分配。选择分组只修改 Relay Account 的 Group 绑定。</p>
      </div>
      <el-button data-testid="refresh-workspace-accounts" :loading="loading" @click="() => { void load(); void loadPending() }">重新读取</el-button>
    </div>
    <el-alert v-if="pendingReadFailed" type="warning" :closable="false" title="暂时无法读取待确认操作，请重新读取。" />
    <section v-if="pendingKeys.length" aria-label="待确认操作" class="space-y-2">
      <h3 class="font-medium">待确认操作</h3>
      <div v-for="key in pendingKeys" :key="key" class="flex flex-wrap items-center gap-2 text-sm">
        <code>{{ key }}</code>
        <el-button :loading="checkingKey === key" :disabled="!!checkingKey" @click="checkBinding(key)">核对原操作</el-button>
      </div>
    </section>
    <div v-if="admin" class="flex flex-wrap items-center gap-2">
      <el-input v-model="recoveryKey" clearable class="!w-72" aria-label="原操作号" placeholder="输入原操作号" />
      <el-button :disabled="!recoveryKey.trim() || !!checkingKey" @click="checkBinding(recoveryKey.trim())">核对持久回执</el-button>
    </div>
    <div class="grid gap-3 md:grid-cols-5">
      <el-input v-model="query" clearable :placeholder="admin ? '搜索 ID、名称或显示邮箱' : '搜索 ID 或名称'" />
      <el-select v-model="providerID" clearable placeholder="Provider">
        <el-option label="全部 Provider" :value="0" />
        <el-option v-for="item in providerOptions" :key="item.id" :label="item.name" :value="item.id" />
      </el-select>
      <el-select v-model="platform" clearable placeholder="platform">
        <el-option v-for="item in platformOptions" :key="item" :label="item" :value="item" />
      </el-select>
      <el-select v-model="type" clearable placeholder="type">
        <el-option v-for="item in typeOptions" :key="item" :label="item" :value="item" />
      </el-select>
      <el-select v-model="status" clearable placeholder="status">
        <el-option v-for="item in statusOptions" :key="item" :label="item" :value="item" />
      </el-select>
    </div>
    <el-alert v-if="error" data-testid="workspace-account-list-error" type="error" :closable="false" :title="error" />
    <el-skeleton v-else-if="loading && !accounts.length" :rows="3" animated />
    <el-table v-else v-loading="loading" :data="accounts" row-key="account_id" stripe>
      <el-table-column label="Account ID" width="120"><template #default="scope">#{{ scope.row.account_id }}</template></el-table-column>
      <el-table-column label="账号" min-width="210">
        <template #default="scope">
          <div class="font-medium">{{ scope.row.name }}</div>
          <div v-if="scope.row.display_email" class="text-xs text-slate-500">{{ scope.row.display_email }}</div>
        </template>
      </el-table-column>
      <el-table-column label="Provider / platform" min-width="170"><template #default="scope">{{ scope.row.provider_name }} · {{ scope.row.platform }}</template></el-table-column>
      <el-table-column label="type" width="110" prop="type" />
      <el-table-column label="status" width="120" prop="status" />
      <el-table-column label="当前 Group" min-width="240">
        <template #default="scope">
          <div class="flex flex-wrap gap-1">
            <el-tag v-for="group in scope.row.current_groups" :key="group.group_id" size="small">{{ groupLabel(group) }}</el-tag>
            <span v-if="!scope.row.current_groups.length" class="text-xs text-slate-400">未绑定</span>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="可管理范围" min-width="210"><template #default="scope"><span class="text-xs text-slate-600">{{ scope.row.manageable_groups.length }} 个 Group · {{ bindingLabel(scope.row.binding_status) }}</span></template></el-table-column>
      <el-table-column label="操作" width="120" fixed="right"><template #default="scope"><el-button link type="primary" :disabled="confirming" @click="openBindingRow(scope.row)">选择分组</el-button></template></el-table-column>
      <template #empty>没有符合条件的 Relay 账号</template>
    </el-table>

    <el-drawer v-model="drawerOpen" title="预览账号绑定" size="min(100%, 34rem)" :close-on-click-modal="!confirming" :close-on-press-escape="!confirming" :show-close="!confirming" destroy-on-close>
      <template v-if="selected">
        <div class="space-y-4">
          <div>
            <div class="font-semibold text-slate-900">{{ selected.name }} <span class="text-xs text-slate-500">#{{ selected.account_id }}</span></div>
            <div class="mt-1 text-xs text-slate-500">{{ selected.provider_name }} · {{ selected.platform }} · {{ selected.type }} · {{ selected.status }}</div>
          </div>
          <label class="text-sm font-medium text-slate-700">可管理 Group</label>
          <el-checkbox-group v-model="selectedGroups" :disabled="confirming || previewing" class="flex flex-col gap-2">
            <el-checkbox v-for="group in manageableGroups" :key="group.group_id" :value="group.group_id">{{ groupLabel(group) }} · {{ group.department_name || 'Relay Group' }}</el-checkbox>
          </el-checkbox-group>
          <div v-if="preview" class="space-y-3 rounded-md border border-slate-200 p-3 text-sm">
            <el-alert v-if="preview.risk_status" type="warning" :closable="false" :title="preview.risk_status" />
            <div><span class="text-slate-500">新增绑定</span> {{ preview.added_groups.map(groupLabel).join('、') || '无' }}</div>
            <div><span class="text-slate-500">移除绑定</span> {{ preview.removed_groups.map(groupLabel).join('、') || '无' }}</div>
            <div><span class="text-slate-500">保留其他绑定</span> {{ preview.preserved_groups.map(groupLabel).join('、') || '无' }}</div>
            <el-alert v-if="!preview.can_confirm" type="warning" :closable="false"
              :title="unavailableMessages[preview.unavailable_reason ?? ''] || '当前绑定不可提交。'" />
          </div>
          <div class="flex flex-wrap gap-2">
            <el-button :loading="previewing" :disabled="confirming" @click="reviewBinding">预览绑定</el-button>
            <el-button type="primary" :loading="confirming" :disabled="!preview?.can_confirm || previewing || confirming" @click="confirmBinding">确认绑定</el-button>
            <el-button v-if="confirmed" type="success" disabled>已核实</el-button>
          </div>
        </div>
      </template>
    </el-drawer>
  </section>
</template>
