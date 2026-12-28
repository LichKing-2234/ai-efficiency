<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import AppLayout from '@/components/AppLayout.vue'
import { usePageOwner } from '@/composables/usePageSession'
import {
  createRepresentativeRelayAccount,
  createRepresentativeRelayAccounts,
  getRepresentativeRelayPool,
  getRepresentativeRelayAccountDetail,
  listRepresentativeRelayGroups,
  saveRepresentativeRelayDraft,
  type RepresentativeAccountCreateResult,
  type RepresentativeRelayGroup,
  type RepresentativeRelayAccountDetail,
  type RepresentativeRelayPool,
} from '@/api/representativeRelayAccounts'
import { useI18n } from '@/i18n'

const { t, locale } = useI18n()
const ownsPage = usePageOwner()
const copy = computed(() => locale.value === 'zh-CN' ? {
  group: 'Relay 分组',
  noGroups: '当前没有获准管理的 Relay 分组',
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
  noGroups: 'You do not have any assigned Relay groups.',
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

const keyFor = (group: RepresentativeRelayGroup) => `${group.provider_id}/${group.group_id}`
const group = computed(() => groups.value.find((item) => keyFor(item) === groupKey.value))
const filtered = computed(() => {
  const query = search.value.trim().toLowerCase()
  return (pool.value?.accounts ?? []).filter((item) => `${item.name} ${item.id} ${item.type}`.toLowerCase().includes(query))
})
const dirty = computed(() => pool.value?.accounts.some((item) => selected.value.includes(item.id) !== item.desired))

function ownsRequest(captured: number) {
  return captured === request && ownsPage()
}

async function loadPool() {
  if (!ownsPage()) return
  const captured = ++request
  const target = group.value
  detailOpen.value = false
  directOpen.value = false
  ++detailRequest
  pool.value = null
  selected.value = []
  error.value = ''
  if (!target) {
    loading.value = false
    return
  }
  loading.value = true
  try {
    const next = await getRepresentativeRelayPool(target)
    if (!ownsRequest(captured)) return
    pool.value = next
    selected.value = next?.accounts.filter((account) => account.desired).map((account) => account.id) ?? []
  } catch {
    if (ownsRequest(captured)) error.value = copy.value.unavailable
  } finally {
    if (ownsRequest(captured)) loading.value = false
  }
}

watch(groupKey, () => {
  batchResults.value = []
  search.value = ''
  void loadPool()
})

async function showDetails(accountID: number) {
  const target = group.value
  if (!target || !ownsPage()) return
  const captured = ++detailRequest
  detail.value = null
  detailError.value = false
  detailLoading.value = true
  detailOpen.value = true
  try {
    const next = await getRepresentativeRelayAccountDetail(target, accountID)
    if (captured === detailRequest && ownsPage()) detail.value = next
  } catch {
    if (captured === detailRequest && ownsPage()) detailError.value = true
  } finally {
    if (captured === detailRequest && ownsPage()) detailLoading.value = false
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

async function applyDirect() {
  const target = group.value
  if (!target || !pool.value?.create_api_key_account || !directValid.value || directSaving.value || !ownsPage()) return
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
  if (!target || !pool.value?.editable || !dirty.value || saving.value || !ownsPage()) return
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
  if (!ownsPage()) return
  const captured = ++request
  loading.value = true
  error.value = ''
  try {
    const options = await listRepresentativeRelayGroups()
    if (ownsRequest(captured)) {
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
onUnmounted(() => {
  request++
  detailRequest++
})
</script>

<template>
  <AppLayout>
    <section class="mx-auto max-w-5xl space-y-5" v-loading="loading">
      <h1 class="text-2xl font-semibold text-slate-900">{{ t('nav.relayAccounts') }}</h1>
      <el-alert v-if="error" :title="error" type="error" :closable="false" />
      <el-button v-if="error && !groups.length" :disabled="loading" @click="loadGroups">{{ copy.refresh }}</el-button>
      <el-empty v-if="!loading && !error && !groups.length" :description="copy.noGroups" />
      <div v-if="groups.length" class="flex flex-wrap items-end gap-3">
        <label class="flex min-w-0 grow flex-col gap-1 text-sm sm:max-w-xl">
          {{ copy.group }}
          <el-select v-model="groupKey" :aria-label="copy.group" :disabled="saving || directSaving" class="w-full">
            <el-option
              v-for="item in groups" :key="keyFor(item)" :value="keyFor(item)"
              :label="`${item.department_name} · ${item.provider_name} · ${item.platform} · #${item.group_id}`"
            />
          </el-select>
        </label>
        <el-button :disabled="loading || saving || directSaving" @click="loadPool">{{ copy.refresh }}</el-button>
        <el-button v-if="pool?.create_api_key_account" type="primary" @click="openDirect">{{ copy.create }}</el-button>
      </div>
      <template v-if="pool">
        <div class="space-y-1">
          <h2 class="text-lg font-medium">{{ pool.group_name }}</h2>
          <p class="text-sm text-slate-600">{{ pool.editable ? copy.review : copy.locked }}</p>
        </div>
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
