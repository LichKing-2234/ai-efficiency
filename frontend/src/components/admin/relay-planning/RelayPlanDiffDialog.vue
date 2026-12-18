<script setup lang="ts">
import { computed } from 'vue'
import type { RelayPlanningAccount, RelayPlanningMapping, RelayPlanningPlan } from '@/api/relayPlanning'
import type { PendingAccountTransfer, PendingMemberTransfer } from './pendingTransfers'

interface ProviderOption {
  id: number
  name: string
  display_name?: string
  groups: Array<{ group_id: string; group_name: string; platform: string }>
}

interface DiffGroup {
  key: string
  id?: number
  name: string
  left: number[]
  right: number[]
  added: number[]
  removed: number[]
  leftAccounts: RelayPlanningAccount[]
  rightAccounts: RelayPlanningAccount[]
  accountAdded: RelayPlanningAccount[]
  accountRemoved: RelayPlanningAccount[]
}

const props = defineProps<{
  modelValue: boolean
  plan: RelayPlanningPlan
  mapping: RelayPlanningMapping | null
  providers: ProviderOption[]
  pendingTransfers?: PendingMemberTransfer[]
  pendingAccountTransfers?: PendingAccountTransfer[]
  readOnly?: boolean
}>()

const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  confirm: []
  cancel: []
  'remove-pending-transfer': [id: string]
  'remove-pending-account-transfer': [id: string]
}>()

const provider = computed(() => props.providers.find((item) => item.id === props.plan.provider_id) ?? props.providers[0])
const groupNames = computed(() => {
  const map = new Map<number, string>()
  for (const group of provider.value?.groups ?? []) map.set(Number(group.group_id), group.group_name)
  return map
})
const candidates = computed(() => new Map((props.plan.candidates ?? []).map((candidate) => [candidate.user_id, candidate])))

function userName(userID: number): string {
  const candidate = candidates.value.get(userID)
  return candidate?.username || candidate?.email || `用户 #${userID}`
}

function groupName(id: number | undefined, fallback?: string): string {
  if (fallback) return fallback
  if (id) return groupNames.value.get(id) ?? `分组 #${id}`
  return '新分组'
}

function baselineMembers(groupID: number): number[] {
  return Object.entries(props.mapping?.member_assignments ?? {})
    .filter(([, id]) => Number(id) === groupID)
    .map(([userID]) => Number(userID))
}

function baselineAccounts(groupID: number): RelayPlanningAccount[] {
  const pool = (props.mapping?.account_pools ?? []).find((item) => Number(item.target_group_id) === groupID)
  return pool?.current ?? []
}

const groups = computed<DiffGroup[]>(() => {
  const byKey = new Map<string, DiffGroup>()
  const ensure = (key: string, id: number | undefined, name: string) => {
    let group = byKey.get(key)
    if (!group) {
      group = {
        key, id, name,
        left: id ? baselineMembers(id) : [],
        right: [],
        added: [], removed: [],
        leftAccounts: id ? baselineAccounts(id) : [],
        rightAccounts: [], accountAdded: [], accountRemoved: [],
      }
      byKey.set(key, group)
    }
    return group
  }

  for (const id of props.mapping?.group_ids ?? []) {
    ensure(`id:${id}`, id, groupName(id))
  }
  for (const assignment of props.plan.assignments) {
    const key = assignment.target_group_id ? `id:${assignment.target_group_id}` : `proposal:${assignment.index}`
    const group = ensure(key, assignment.target_group_id, groupName(assignment.target_group_id, assignment.target_group_name))
    group.right = [...(assignment.user_ids ?? [])]
    group.rightAccounts = assignment.accounts ?? []
  }

  for (const group of byKey.values()) {
    const left = new Set(group.left)
    const right = new Set(group.right)
    group.added = group.right.filter((id) => !left.has(id))
    group.removed = group.left.filter((id) => !right.has(id))
    const leftAccountIDs = new Set(group.leftAccounts.map((account) => account.id))
    const rightAccountIDs = new Set(group.rightAccounts.map((account) => account.id))
    group.accountAdded = group.rightAccounts.filter((account) => !leftAccountIDs.has(account.id))
    group.accountRemoved = group.leftAccounts.filter((account) => !rightAccountIDs.has(account.id))
  }
  return Array.from(byKey.values())
})

const displayGroups = computed(() => {
  const changed = groups.value.filter((group) => (
    group.added.length || group.removed.length || group.accountAdded.length || group.accountRemoved.length
  ))
  return changed.length ? changed : groups.value
})

const moved = computed(() => {
  const locations = new Map<number, { from: DiffGroup; to: DiffGroup }>()
  for (const group of groups.value) {
    for (const id of group.left) locations.set(id, { from: group, to: group })
  }
  for (const group of groups.value) {
    for (const id of group.right) {
      const current = locations.get(id)
      if (current && current.to.key !== group.key) current.to = group
    }
  }
  return Array.from(locations.entries())
    .filter(([, item]) => item.from.key !== item.to.key)
    .map(([id, item]) => ({ id, from: item.from.name, to: item.to.name }))
})

const addedCount = computed(() => groups.value.reduce((sum, group) => sum + group.added.length, 0))
const removedCount = computed(() => groups.value.reduce((sum, group) => sum + group.removed.length, 0))
const accountChanges = computed(() => groups.value.reduce((sum, group) => sum + group.accountAdded.length + group.accountRemoved.length, 0))
const accountRemovedCount = computed(() => groups.value.reduce((sum, group) => sum + group.accountRemoved.length, 0))
const clearedAccountGroups = computed(() => groups.value.filter((group) => (
  group.leftAccounts.length > 0 && group.rightAccounts.length === 0 && group.accountRemoved.length > 0
)))
const partialAccountRemovalGroups = computed(() => groups.value.filter((group) => (
  group.accountRemoved.length > 0 && group.rightAccounts.length > 0
)))
const affectedGroups = computed(() => groups.value.filter((group) => (
  group.added.length || group.removed.length || group.accountAdded.length || group.accountRemoved.length
)).length)
</script>

<template>
  <Teleport to="body">
    <div v-if="modelValue" class="fixed inset-0 z-[3000] flex items-center justify-center bg-slate-900/45 p-4" data-testid="relay-plan-diff">
      <div class="flex max-h-[92vh] w-full max-w-6xl flex-col overflow-hidden rounded-xl bg-white shadow-2xl">
        <header class="flex items-start gap-3 border-b border-slate-200 px-5 py-4">
          <div>
            <h2 class="text-lg font-semibold text-slate-900">确认调整</h2>
            <p class="mt-1 text-xs text-slate-500">{{ plan.department_name }} · {{ plan.platform }} · 左侧当前，右侧调整后；确认后才写 Relay。</p>
          </div>
          <button type="button" class="ml-auto rounded px-2 py-1 text-sm text-slate-400 hover:bg-slate-100" aria-label="关闭" @click="emit('update:modelValue', false); emit('cancel')">✕</button>
        </header>

        <div v-if="pendingTransfers?.length" class="mx-4 mt-3 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900" data-testid="diff-pending-transfers">
          <div class="font-semibold">跨方案成员改动（{{ pendingTransfers.length }} 项，应用时一并生效）</div>
          <ul class="mt-1 space-y-0.5">
            <li v-for="item in pendingTransfers" :key="item.id" class="flex flex-wrap items-center gap-1.5">
              <span class="rounded bg-white px-1 text-[10px] font-medium ring-1 ring-amber-200">{{ item.mode === 'copy' ? '复制' : '移动' }}</span>
              <span class="font-medium">{{ item.userName }}</span>
              <span>{{ item.sourceMappingName }} / {{ item.sourceGroupName }} → {{ item.targetMappingName }} / {{ item.targetGroupName }}</span>
              <button type="button" class="ml-auto rounded px-1 text-amber-700 hover:bg-amber-100" @click="emit('remove-pending-transfer', item.id)">移除</button>
            </li>
          </ul>
        </div>
        <div v-if="pendingAccountTransfers?.length" class="mx-4 mt-3 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900" data-testid="diff-pending-account-transfers">
          <div class="font-semibold">待应用账号改动（{{ pendingAccountTransfers.length }} 项，应用时一并生效）</div>
          <ul class="mt-1 space-y-0.5">
            <li v-for="item in pendingAccountTransfers" :key="item.id" class="flex flex-wrap items-center gap-1.5">
              <span class="rounded bg-white px-1 text-[10px] font-medium ring-1 ring-amber-200">{{ item.mode === 'copy' ? '复制' : '移动' }}</span>
              <span class="font-medium">{{ item.accountName }}</span>
              <span>{{ item.mappingName }} / {{ item.sourceGroupName }} → {{ item.targetGroupName }}</span>
              <button type="button" class="ml-auto rounded px-1 text-amber-700 hover:bg-amber-100" @click="emit('remove-pending-account-transfer', item.id)">移除</button>
            </li>
          </ul>
        </div>
        <div class="grid min-h-0 flex-1 gap-3 overflow-y-auto p-4 md:grid-cols-2">
          <section class="rounded-lg border border-slate-200">
            <div class="flex items-center gap-2 border-b border-slate-100 bg-slate-50 px-3 py-2">
              <span class="text-sm font-semibold text-slate-900">当前</span>
              <span class="text-[10px] text-slate-500">打开调整时的关系</span>
              <span class="ml-auto rounded bg-slate-200 px-1.5 py-0.5 text-[9px] font-semibold text-slate-600">只读</span>
            </div>
            <div class="space-y-2 p-2">
              <div v-for="group in displayGroups" :key="`left-${group.key}`" class="rounded border border-slate-100" :class="group.removed.length || group.accountRemoved.length ? 'border-red-100' : ''">
                <div class="flex items-center gap-2 bg-slate-50/70 px-2 py-1.5">
                  <span class="text-xs font-semibold text-slate-800">{{ group.name }}</span>
                  <span class="rounded bg-white px-1.5 text-[9px] text-slate-500 ring-1 ring-slate-200">{{ group.left.length }} 人</span>
                  <span class="rounded bg-white px-1.5 text-[9px] text-slate-500 ring-1 ring-slate-200">{{ group.leftAccounts.length }} 账号</span>
                </div>
                <div class="space-y-0.5 p-2">
                  <div v-for="id in group.left" :key="`l-${group.key}-${id}`" class="flex items-center gap-2 rounded px-1 py-0.5 text-[11px]" :class="group.removed.includes(id) ? 'bg-red-50 text-red-700' : 'text-slate-600'">
                    <span class="flex h-4 w-4 items-center justify-center rounded-full bg-slate-200 text-[8px] font-bold">{{ userName(id).slice(0, 1) }}</span>
                    <span>{{ userName(id) }}</span>
                    <span v-if="group.removed.includes(id)" class="ml-auto rounded bg-red-100 px-1 text-[9px]">将移出</span>
                  </div>
                  <div v-if="!group.left.length" class="text-[10px] text-slate-400">空</div>
                  <div class="mt-1 flex flex-wrap gap-1">
                    <span v-for="account in group.leftAccounts" :key="`la-${account.id}`" class="rounded border border-slate-200 px-1 text-[9px]" :class="group.accountRemoved.some((item) => item.id === account.id) ? 'border-red-200 bg-red-50 text-red-700 line-through' : 'text-slate-500'">{{ account.name }}</span>
                  </div>
                </div>
              </div>
            </div>
          </section>

          <section class="rounded-lg border border-blue-200 ring-2 ring-blue-50">
            <div class="flex items-center gap-2 border-b border-blue-100 bg-blue-50/70 px-3 py-2">
              <span class="text-sm font-semibold text-slate-900">调整后</span>
              <span class="text-[10px] text-slate-500">确认后将写入的目标关系</span>
              <span class="ml-auto rounded bg-blue-100 px-1.5 py-0.5 text-[9px] font-semibold text-blue-700">待确认</span>
            </div>
            <div class="space-y-2 p-2">
              <div v-for="group in displayGroups" :key="`right-${group.key}`" class="rounded border border-slate-100" :class="group.added.length || group.accountAdded.length ? 'border-emerald-100' : ''">
                <div class="flex items-center gap-2 bg-blue-50/40 px-2 py-1.5">
                  <span class="text-xs font-semibold text-slate-800">{{ group.name }}</span>
                  <span class="rounded bg-white px-1.5 text-[9px] text-slate-500 ring-1 ring-slate-200">{{ group.right.length }} 人</span>
                  <span class="rounded bg-white px-1.5 text-[9px] text-slate-500 ring-1 ring-slate-200">{{ group.rightAccounts.length }} 账号</span>
                </div>
                <div class="space-y-0.5 p-2">
                  <div v-for="id in group.right" :key="`r-${group.key}-${id}`" class="flex items-center gap-2 rounded px-1 py-0.5 text-[11px]" :class="group.added.includes(id) ? 'bg-emerald-50 text-emerald-700' : 'text-slate-600'">
                    <span class="flex h-4 w-4 items-center justify-center rounded-full bg-slate-200 text-[8px] font-bold">{{ userName(id).slice(0, 1) }}</span>
                    <span>{{ userName(id) }}</span>
                    <span v-if="group.added.includes(id)" class="ml-auto rounded bg-emerald-100 px-1 text-[9px]">新增</span>
                  </div>
                  <div v-if="!group.right.length" class="text-[10px] text-slate-400">空</div>
                  <div class="mt-1 flex flex-wrap gap-1">
                    <span v-for="account in group.rightAccounts" :key="`ra-${account.id}`" class="rounded border px-1 text-[9px]" :class="group.accountAdded.some((item) => item.id === account.id) ? 'border-emerald-200 bg-emerald-50 text-emerald-700' : 'border-slate-200 text-slate-500'">{{ account.name }}</span>
                  </div>
                </div>
              </div>
            </div>
          </section>
        </div>

        <footer class="border-t border-slate-200 bg-slate-50 px-4 py-3">
          <div class="grid gap-2 text-xs text-slate-600 md:grid-cols-3">
            <div><span class="font-semibold text-slate-900">成员：</span>{{ addedCount ? `新增/移入 ${addedCount} 人` : '无新增' }}{{ removedCount ? `，移出 ${removedCount} 人` : '' }}{{ moved.length ? `，移动 ${moved.length} 人` : '' }}</div>
            <div><span class="font-semibold text-slate-900">账号：</span>{{ accountChanges ? `${accountChanges} 处变化` : '无变化' }}</div>
            <div><span class="font-semibold text-slate-900">影响：</span>{{ affectedGroups }} 个分组</div>
          </div>
          <div v-if="moved.length" class="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-[10px] text-slate-500">
            <span v-for="item in moved" :key="`m-${item.id}`">{{ userName(item.id) }}：{{ item.from }} → {{ item.to }}</span>
          </div>
          <div v-if="removedCount" class="mt-2 rounded border border-red-200 bg-red-50 px-2 py-1.5 text-[11px] text-red-700">
            {{ removedCount }} 人将移出当前分组；请在左侧确认去向（回旧组或仅移出），再执行。
          </div>
          <div v-if="clearedAccountGroups.length" class="mt-2 rounded border border-red-300 bg-red-50 px-2 py-1.5 text-[11px] text-red-800" data-testid="account-deactivation-warning">
            ⚠ 账号池将被清空：{{ clearedAccountGroups.map((group) => group.name).join('、') }}。应用后这些分组会被停用（inactive），账号实体不会被删除。
          </div>
          <div v-else-if="accountRemovedCount" class="mt-2 rounded border border-amber-300 bg-amber-50 px-2 py-1.5 text-[11px] text-amber-800" data-testid="account-removal-warning">
            ⚠ 将从 {{ partialAccountRemovalGroups.length }} 个分组移除共 {{ accountRemovedCount }} 个账号关系；账号实体不会被删除。
          </div>
          <div class="mt-2 flex justify-end gap-2">
            <button type="button" class="h-8 rounded border border-slate-300 bg-white px-3 text-xs font-semibold text-slate-700" @click="emit('update:modelValue', false); emit('cancel')">返回调整</button>
            <button type="button" class="h-8 rounded bg-blue-600 px-3 text-xs font-semibold text-white disabled:cursor-not-allowed disabled:bg-slate-300" data-testid="confirm-tree-execution" :disabled="readOnly" @click="emit('confirm')">{{ readOnly ? '只读预览' : '确认执行' }}</button>
          </div>
        </footer>
      </div>
    </div>
  </Teleport>
</template>
