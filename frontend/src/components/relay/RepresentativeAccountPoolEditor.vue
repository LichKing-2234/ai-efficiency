<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { isAxiosError } from 'axios'
import {
  confirmRepresentativeAccountPool,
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
const emit = defineEmits<{ close: []; refresh: [verified: boolean] }>()
const { locale } = useI18n()
const copy = computed(() => locale.value === 'zh-CN' ? {
  title: '直接修改 Relay 账号池', group: '编辑分组', account: '账号', attached: '绑定', priority: '分组内优先级',
  review: '预览变更', confirm: '确认并应用', back: '继续编辑', changes: (n: number) => `${n} 项待确认`,
  missing: (ids: string[]) => `缺少这些分组的代表权限：${ids.join('、')}。`,
  scope: '当前代表权限无法覆盖此账号池变更。',
  impact: '无法确认变更的影响范围。请刷新并核对分组和账号。',
  last: '仍有成员的分组必须保留至少一个账号。',
  stale: '预览已失效或 Relay 状态已变化。请刷新后重新预览。',
  unavailable: '当前分组未提供直接修改账号池的能力。',
  failed: '未能确认 Relay 写入结果。请刷新并核对当前账号池。',
  unbound: '未绑定', cancel: '取消',
} : {
  title: 'Edit Relay account pools', group: 'Group to edit', account: 'Account', attached: 'Bound', priority: 'Group priority',
  review: 'Preview changes', confirm: 'Confirm and apply', back: 'Continue editing', changes: (n: number) => `${n} pending changes`,
  missing: (ids: string[]) => `You need representative access to these groups: ${ids.join(', ')}.`,
  scope: 'Your current representative grants do not cover this account pool change.',
  impact: 'The effect of this change could not be verified. Refresh and review the groups and accounts.',
  last: 'A group with members must keep at least one account.',
  stale: 'The review expired or the Relay state changed. Refresh and preview again.',
  unavailable: 'This group does not support direct account pool changes.',
  failed: 'The Relay result could not be verified. Refresh and check the current account pool.',
  unbound: 'Unbound', cancel: 'Cancel',
})

const groupID = ref(props.anchor.group_id)
const pool = ref<RepresentativeRelayPool | null>(props.initialPool)
const changes = ref<Record<string, RepresentativePoolChange>>({})
const preview = ref<RepresentativePoolPreview | null>(null)
const previewChanges = ref<RepresentativePoolChange[]>([])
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
    if (result?.apply_account_pool) pool.value = result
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
    case 'impact': return copy.value.impact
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
  if (busy.value || !preview.value) return
  busy.value = true
  error.value = ''
  try {
    await confirmRepresentativeAccountPool(props.anchor, previewChanges.value, preview.value)
    if (active) emit('refresh', true)
  } catch (cause) {
    if (!active) return
    preview.value = null
    if (!isAxiosError(cause) || !cause.response ||
        cause.response.status >= 500 && cause.response.data?.details?.reason !== 'unavailable') {
      emit('refresh', false)
      return
    }
    error.value = changeError(cause)
  } finally {
    if (active) busy.value = false
  }
}
</script>

<template>
  <el-dialog :model-value="true" :title="copy.title" width="min(44rem, 94vw)" append-to-body align-center
    :close-on-click-modal="false" :close-on-press-escape="!busy" :show-close="!busy" @close="emit('close')">
    <el-alert v-if="error" :title="error" class="mb-3" type="error" :closable="false" />
    <div v-if="preview" class="max-h-[55vh] overflow-y-auto">
      <ul class="divide-y divide-slate-200">
        <li v-for="edit in preview.changes" :key="`${edit.group_id}/${edit.account_id}`" class="space-y-1 py-2">
          <p>{{ edit.group_name }} · {{ edit.account_name }}</p>
          <p class="text-sm text-slate-600">{{ edit.before ?? copy.unbound }} → {{ edit.after ?? copy.unbound }}</p>
        </li>
      </ul>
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
      <el-button v-if="preview" :disabled="busy" @click="preview = null">{{ copy.back }}</el-button>
      <el-button v-else :disabled="busy" @click="emit('close')">{{ copy.cancel }}</el-button>
      <el-button v-if="preview" type="primary" :loading="busy" @click="confirm">{{ copy.confirm }}</el-button>
      <el-button v-else type="primary" :loading="busy" :disabled="loading || !allChanges.length" @click="review">{{ copy.review }}</el-button>
    </template>
  </el-dialog>
</template>
