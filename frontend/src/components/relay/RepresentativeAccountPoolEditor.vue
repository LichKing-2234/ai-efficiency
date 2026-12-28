<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { isAxiosError } from 'axios'
import {
  confirmRepresentativeAccountPool,
  getRepresentativePoolOperation,
  getRepresentativeRelayPool,
  previewRepresentativeAccountPool,
  type RepresentativePoolChange,
  type RepresentativePoolPreview,
  type RepresentativeRelayGroup,
  type RepresentativeRelayPool,
} from '@/api/representativeRelayAccounts'
import { useI18n } from '@/i18n'

const props = defineProps<{
  anchor: RepresentativeRelayGroup
  groups: RepresentativeRelayGroup[]
  initialPool: RepresentativeRelayPool
}>()
const emit = defineEmits<{ close: []; applied: [operationKey: string]; pending: []; settled: [operationKey: string] }>()
const { locale } = useI18n()
const copy = computed(() => locale.value === 'zh-CN' ? {
  title: '预览 Relay 账号池变更', group: '编辑分组', account: '账号', attached: '绑定', priority: '分组内优先级',
  review: '预览变更', back: '继续编辑', changes: (n: number) => `${n} 项待预览`,
  administratorReview: '请通过账号池草稿交由管理员审阅。',
  confirm: '确认并应用', check: '核对结果', pending: 'Relay 尚未确认结果。可以查询状态，勿重复提交。',
  rejected: 'Relay 拒绝了此变更，请刷新后重新预览。',
  notCommitted: 'Relay 已确认未提交变更。请刷新后重新预览。',
  missing: (ids: string[]) => `缺少这些分组的代表权限：${ids.join('、')}。`,
  scope: '当前代表权限无法覆盖此账号池变更。',
  session: '登录会话已经失效，请重新登录后再预览。',
  impact: '无法确认变更的影响范围。请刷新并核对分组和账号。',
  authority: '无法核实 Relay 读写来自同一数据源。请刷新后重试。',
  last: '仍有成员的分组必须保留至少一个账号。',
  stale: '预览已失效或 Relay 状态已变化。请刷新后重新预览。',
  unavailable: '当前分组未提供账号池预览。',
  failed: '无法预览账号池变更。请刷新后再试。',
  unbound: '未绑定', cancel: '取消',
} : {
  title: 'Preview Relay account pool changes', group: 'Group to edit', account: 'Account', attached: 'Bound', priority: 'Group priority',
  review: 'Preview changes', back: 'Continue editing', changes: (n: number) => `${n} changes to preview`,
  administratorReview: 'Save an account pool draft for administrator review.',
  confirm: 'Confirm and apply', check: 'Check result', pending: 'The Relay result is pending verification. Check its status before making another change.',
  rejected: 'Relay rejected the change. Refresh and preview again.',
  notCommitted: 'Relay confirmed that the change was not submitted. Refresh and preview again.',
  missing: (ids: string[]) => `You need representative access to these groups: ${ids.join(', ')}.`,
  scope: 'Your current representative grants do not cover this account pool change.',
  session: 'Your session is no longer valid. Sign in again and preview the change.',
  impact: 'The effect of this change could not be verified. Refresh and review the groups and accounts.',
  authority: 'Relay reads and writes could not be verified against the same data source. Refresh and try again.',
  last: 'A group with members must keep at least one account.',
  stale: 'The review expired or the Relay state changed. Refresh and preview again.',
  unavailable: 'This group does not support account pool previews.',
  failed: 'The account pool changes could not be previewed. Refresh and try again.',
  unbound: 'Unbound', cancel: 'Cancel',
})

const groupID = ref(props.anchor.group_id)
const pool = ref<RepresentativeRelayPool | null>(props.initialPool)
const changes = ref<Record<string, RepresentativePoolChange>>({})
const preview = ref<RepresentativePoolPreview | null>(null)
const previewChanges = ref<RepresentativePoolChange[]>([])
const pending = ref(props.initialPool.pending_pool_operation ?? '')
const busy = ref(false)
const loading = ref(false)
const error = ref('')
const options = computed(() => props.groups.filter((group) =>
  group.provider_id === props.anchor.provider_id && group.platform === props.anchor.platform))
const allChanges = computed(() => Object.values(changes.value))
let request = 0
let active = true

onUnmounted(() => { active = false })

watch(groupID, async (id) => {
  const captured = ++request
  const group = options.value.find((entry) => entry.group_id === id)
  pool.value = null
  error.value = ''
  if (!group) return
  loading.value = true
  try {
    const result = await getRepresentativeRelayPool(group)
    if (!active || captured !== request) return
    if (result?.preview_account_pool) pool.value = result
    else error.value = copy.value.unavailable
  } catch {
    if (active && captured === request) error.value = copy.value.scope
  } finally {
    if (active && captured === request) loading.value = false
  }
})

const changeKey = (id: number) => `${groupID.value}/${id}`

function desiredPriority(accountID: number, existingPriority?: number) {
  const staged = changes.value[changeKey(accountID)]
  if (staged) return staged.priority
  return existingPriority ?? null
}

function setPriority(accountID: number, existingPriority: number | undefined, priority: number | null) {
  error.value = ''
  const key = changeKey(accountID)
  if (priority === (existingPriority ?? null)) {
    delete changes.value[key]
    return
  }
  changes.value[key] = {
    group_id: groupID.value, account_id: accountID, priority, ...(priority === null ? { remove: true } : {}),
  }
}

function changeError(cause: unknown) {
  const details = isAxiosError(cause) ? cause.response?.data?.details : undefined
  switch (details?.reason) {
    case 'group_scope': {
      const ids: string[] = details.group_ids ?? []
      return copy.value.missing(ids.map((id) => `#${id}`))
    }
    case 'scope': return copy.value.scope
    case 'session_revoked': return copy.value.session
    case 'impact': return copy.value.impact
    case 'authority': return copy.value.authority
    case 'not_committed': return copy.value.notCommitted
    case 'last_account': return copy.value.last
    case 'stale': return copy.value.stale
    case 'unavailable': return copy.value.unavailable
    default: return copy.value.failed
  }
}

async function review() {
  if (busy.value || loading.value || !allChanges.value.length) return
  busy.value = true
  error.value = ''
  const captured = allChanges.value.slice()
  try {
    const result = await previewRepresentativeAccountPool(props.anchor, captured)
    if (!active) return
    preview.value = result
    previewChanges.value = captured
    if (!result) error.value = copy.value.impact
  } catch (cause) {
    if (active) error.value = changeError(cause)
  } finally {
    if (active) busy.value = false
  }
}

async function confirm() {
  if (busy.value || !preview.value?.can_confirm) return
  busy.value = true
  error.value = ''
  const review = preview.value
  try {
    await confirmRepresentativeAccountPool(props.anchor, previewChanges.value, review)
    if (active) emit('applied', review.operation_key)
  } catch (cause) {
    if (!active) return
    const response = isAxiosError(cause) ? cause.response : undefined
    const reason = response?.data?.details?.reason
    if (!response || reason === 'pending' || reason === 'unverified' ||
        response.status >= 500 && reason !== 'unavailable' && reason !== 'authority' &&
        reason !== 'administrator_review_required' && reason !== 'not_committed') {
      pending.value = review.operation_key
      emit('pending')
    } else {
      preview.value = null
      error.value = reason === 'administrator_review_required' ? copy.value.administratorReview : changeError(cause)
      if (reason === 'not_committed') emit('settled', review.operation_key)
    }
  } finally {
    if (active) busy.value = false
  }
}

async function check() {
  if (busy.value || !pending.value) return
  busy.value = true
  error.value = ''
  try {
    const key = pending.value
    const result = await getRepresentativePoolOperation(key)
    if (!active) return
    if (result === 'committed') emit('applied', key)
    if (result === 'rejected') {
      pending.value = ''
      preview.value = null
      error.value = copy.value.rejected
      emit('settled', key)
    }
  } catch {
    if (active) error.value = copy.value.pending
  } finally {
    if (active) busy.value = false
  }
}

</script>

<template>
  <el-dialog :model-value="true" :title="copy.title" width="min(44rem, 94vw)" append-to-body align-center
    :close-on-click-modal="false" :close-on-press-escape="!busy" :show-close="!busy" @close="emit('close')">
    <el-alert v-if="error" :title="error" class="mb-3" type="error" :closable="false" />
    <p v-if="pending" aria-live="polite">{{ copy.pending }}</p>
    <div v-else-if="preview" class="max-h-[55vh] overflow-y-auto">
      <ul class="divide-y divide-slate-200">
        <li v-for="edit in preview.changes" :key="`${edit.group_id}/${edit.account_id}`" class="space-y-1 py-2">
          <p>{{ edit.group_name }} · {{ edit.account_name }}</p>
          <p class="text-sm text-slate-600">{{ edit.before ?? copy.unbound }} → {{ edit.after ?? copy.unbound }}</p>
        </li>
      </ul>
      <p v-if="!preview.can_confirm" class="mt-2 text-sm text-slate-600">{{ copy.administratorReview }}</p>
    </div>
    <div v-else v-loading="loading" class="space-y-3">
      <label class="flex flex-col gap-1">
        {{ copy.group }}
        <el-select v-model="groupID" :aria-label="copy.group" :disabled="busy">
          <el-option v-for="option in options" :key="option.group_id" :value="option.group_id"
            :label="`${option.department_name} #${option.group_id}`" />
        </el-select>
      </label>
      <el-table v-if="pool" :data="pool.accounts" row-key="id" max-height="360">
        <el-table-column :label="copy.account" prop="name" min-width="145" />
        <el-table-column :label="copy.attached" width="90">
          <template #default="{ row }">
            <el-checkbox :model-value="desiredPriority(row.id, row.group_priority) !== null || row.attached && row.group_priority === undefined"
              :aria-label="`${copy.attached} · ${row.name}`"
              :disabled="busy || row.attached && row.group_priority === undefined"
              @change="setPriority(row.id, row.group_priority, $event ? 1 : null)" />
          </template>
        </el-table-column>
        <el-table-column :label="copy.priority" min-width="140">
          <template #default="{ row }">
            <el-input-number v-if="desiredPriority(row.id, row.group_priority) !== null" :model-value="desiredPriority(row.id, row.group_priority) ?? undefined"
              :aria-label="`${copy.priority} · ${row.name}`" :min="1" :max="2147483647" :precision="0"
              :disabled="busy" controls-position="right" size="small"
              @change="($event) => $event !== undefined && setPriority(row.id, row.group_priority, $event)" />
          </template>
        </el-table-column>
      </el-table>
      <p v-if="allChanges.length" aria-live="polite" class="text-sm text-slate-600">{{ copy.changes(allChanges.length) }}</p>
    </div>
    <template #footer>
      <el-button :disabled="busy" @click="emit('close')">{{ copy.cancel }}</el-button>
      <el-button v-if="pending" type="primary" :loading="busy" @click="check">{{ copy.check }}</el-button>
      <template v-else-if="preview">
        <el-button :disabled="busy" @click="preview = null">{{ copy.back }}</el-button>
        <el-button v-if="preview.can_confirm" type="primary" :loading="busy" @click="confirm">{{ copy.confirm }}</el-button>
      </template>
      <el-button v-else type="primary" :loading="busy" :disabled="loading || !allChanges.length" @click="review">{{ copy.review }}</el-button>
    </template>
  </el-dialog>
</template>
