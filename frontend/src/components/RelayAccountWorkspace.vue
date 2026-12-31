<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import 'element-plus/es/components/message/style/css'
import {
  confirmAccountBinding,
  listAccountWorkspaceAccounts,
  previewAccountBinding,
  type AccountBindingPreview,
  type AccountWorkspaceAccount,
  type AccountWorkspaceGroup,
} from '@/api/accountWorkspace'

const props = withDefaults(defineProps<{ admin?: boolean }>(), { admin: false })

const loading = ref(false)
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
    })
    if (current !== request) return
    accounts.value = page.items
  } catch (err: any) {
    if (current !== request) return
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

async function reviewBinding() {
  if (!selected.value) return
  previewing.value = true
  preview.value = null
  confirmed.value = false
  try {
    preview.value = await previewAccountBinding(props.admin, selected.value.account_id, {
      provider_id: selected.value.provider_id,
      group_ids: selectedGroups.value,
    })
  } catch (err: any) {
    ElMessage.error(err.response?.data?.message || err.message || '无法预览账号绑定')
  } finally {
    previewing.value = false
  }
}

async function confirmBinding() {
  if (!selected.value || !preview.value) return
  confirming.value = true
  try {
    const result = await confirmAccountBinding(props.admin, selected.value.account_id, {
      provider_id: selected.value.provider_id,
      group_ids: selectedGroups.value,
      expected_fingerprint: preview.value.fingerprint,
      expected_revision: preview.value.revision,
    })
    if (!result?.confirmed) throw new Error('Relay 未确认账号关系')
    confirmed.value = true
    ElMessage.success('账号绑定已读回确认')
    await load()
    const nextAccount = accounts.value.find((account) => account.provider_id === result.account.provider_id && account.account_id === result.account.account_id) ?? result.account
    selected.value = nextAccount
    selectedGroups.value = nextAccount.manageable_groups.filter((group) => nextAccount.current_groups.some((current) => current.manageable && current.group_id === group.group_id)).map((group) => group.group_id)
    preview.value = null
  } catch (err: any) {
    ElMessage.warning(err.response?.status === 409 ? '账号或权限已变化，请重新读取并预览' : (err.response?.data?.message || err.message || '账号绑定未确认'))
    await load()
  } finally {
    confirming.value = false
  }
}

watch([query, platform, type, status, providerID], () => { void load() })
onMounted(() => { void load() })
</script>

<template>
  <section class="space-y-4 rounded-lg border border-slate-200 bg-white p-4 shadow-sm" data-testid="relay-account-workspace">
    <div class="flex flex-wrap items-start justify-between gap-3">
      <div>
        <h2 class="text-lg font-semibold text-slate-900">Relay 账号工作台</h2>
        <p class="mt-1 text-sm text-slate-500">账号关系独立于 AE 成员分配。选择分组只修改 Relay Account 的 Group 绑定。</p>
      </div>
      <el-button :loading="loading" @click="load">重新读取</el-button>
    </div>
    <div class="grid gap-3 md:grid-cols-5">
      <el-input v-model="query" clearable placeholder="搜索 ID、名称或显示邮箱" />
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
    <el-alert v-if="error" type="error" :closable="false" :title="error" />
    <el-table v-loading="loading" :data="accounts" row-key="account_id" stripe>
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
      <el-table-column label="操作" width="120" fixed="right"><template #default="scope"><el-button link type="primary" @click="openBindingRow(scope.row)">选择分组</el-button></template></el-table-column>
      <template #empty>没有符合条件的 Relay 账号</template>
    </el-table>

    <el-drawer v-model="drawerOpen" title="预览账号绑定" size="min(100%, 34rem)" destroy-on-close>
      <template v-if="selected">
        <div class="space-y-4">
          <div>
            <div class="font-semibold text-slate-900">{{ selected.name }} <span class="text-xs text-slate-500">#{{ selected.account_id }}</span></div>
            <div class="mt-1 text-xs text-slate-500">{{ selected.provider_name }} · {{ selected.platform }} · {{ selected.type }} · {{ selected.status }}</div>
          </div>
          <label class="text-sm font-medium text-slate-700">可管理 Group</label>
          <el-checkbox-group v-model="selectedGroups" class="flex flex-col gap-2">
            <el-checkbox v-for="group in manageableGroups" :key="group.group_id" :label="group.group_id">{{ groupLabel(group) }} · {{ group.department_name || 'Relay Group' }}</el-checkbox>
          </el-checkbox-group>
          <div v-if="preview" class="space-y-3 rounded-md border border-slate-200 p-3 text-sm">
            <el-alert v-if="preview.risk_status" type="warning" :closable="false" :title="preview.risk_status" />
            <div><span class="text-slate-500">新增绑定</span> {{ preview.added_groups.map(groupLabel).join('、') || '无' }}</div>
            <div><span class="text-slate-500">移除绑定</span> {{ preview.removed_groups.map(groupLabel).join('、') || '无' }}</div>
            <div><span class="text-slate-500">保留其他绑定</span> {{ preview.preserved_groups.map(groupLabel).join('、') || '无' }}</div>
            <el-alert type="info" :closable="false" title="确认时服务端会再次核对 actor scope、Group Mapping、账号关系 fingerprint，并读回 Account ID 与 Group IDs。" />
          </div>
          <div class="flex flex-wrap gap-2">
            <el-button :loading="previewing" @click="reviewBinding">预览绑定</el-button>
            <el-button type="primary" :loading="confirming" :disabled="!preview" @click="confirmBinding">确认绑定</el-button>
            <el-button v-if="confirmed" type="success" disabled>已读回确认</el-button>
          </div>
        </div>
      </template>
    </el-drawer>
  </section>
</template>
