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

interface AdoptedUnmanagedMember {
  relay_user_id: number
  name: string
  target_group_ids: number[]
}

interface DiffGroup {
  key: string
  mappingID: number | null
  mappingName: string
  index: number
  id?: number
  name: string
  leftName: string
  rightName: string
  leftExists: boolean
  rightExists: boolean
  isNew: boolean
  nameChanged: boolean
  adopted: Array<{ relayUserID: number; name: string }>
  left: number[]
  right: number[]
  added: number[]
  removed: number[]
  leftAccounts: RelayPlanningAccount[]
  leftAccountsKnown: boolean
  rightAccounts: RelayPlanningAccount[]
  accountAdded: RelayPlanningAccount[]
  accountRemoved: RelayPlanningAccount[]
  // A pending cross-Mapping change lands on this Group, so only this dialog sees the resulting pool.
  pendingTouched: boolean
  // The owning Mapping manages Accounts and its pools were loaded, so an empty pool is a real state.
  poolsKnown: boolean
}

const props = defineProps<{
  modelValue: boolean
  plan: RelayPlanningPlan
  mapping: RelayPlanningMapping | null
  mappings?: RelayPlanningMapping[]
  providers: ProviderOption[]
  adoptedUnmanagedMembers?: AdoptedUnmanagedMember[]
  pendingTransfers?: PendingMemberTransfer[]
  pendingAccountTransfers?: PendingAccountTransfer[]
  readOnly?: boolean
  // Account and group details are still being read, or the read failed.
  detailsLoading?: boolean
  detailsError?: string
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
const memberLabels = computed(() => {
  const map = new Map<number, { username?: string; email?: string }>()
  for (const mapping of props.mappings ?? (props.mapping ? [props.mapping] : [])) {
    for (const [rawUserID, label] of Object.entries(mapping.member_labels ?? {})) {
      const userID = Number(rawUserID)
      if (userID > 0) map.set(userID, label)
    }
  }
  return map
})

function userName(userID: number): string {
  const candidate = candidates.value.get(userID)
  const label = memberLabels.value.get(userID)
  const pending = props.pendingTransfers?.find((item) => item.userID === userID)?.userName
  return candidate?.username || candidate?.email || label?.username || label?.email || pending || `用户 #${userID}`
}

function groupName(id: number | undefined, fallback?: string): string {
  if (fallback) return fallback
  if (id) return groupNames.value.get(id) ?? `分组 #${id}`
  return '新分组'
}

function mappingName(mapping: RelayPlanningMapping): string {
  return `${mapping.department_name} · ${mapping.platform}`
}

function baselineMembers(mapping: RelayPlanningMapping, groupID: number): number[] {
  return Object.entries(mapping.member_assignments ?? {})
    .filter(([, id]) => Number(id) === groupID)
    .map(([userID]) => Number(userID))
}

function baselineAccounts(mapping: RelayPlanningMapping, groupID: number): RelayPlanningAccount[] {
  const pool = (mapping.account_pools ?? []).find((item) => Number(item.target_group_id) === groupID)
  return pool?.current ?? []
}

// The Relay bindings of a group are unread until the detail collection arrives.
// An unread baseline is unknown, never an empty one.
function baselineAccountsKnown(mapping: RelayPlanningMapping, groupID: number): boolean {
  const pool = (mapping.account_pools ?? []).find((item) => Number(item.target_group_id) === groupID)
  return Array.isArray(pool?.current)
}

interface PreviewGroup {
  key: string
  index: number
  id?: number
  name: string
  members: number[]
  accounts: RelayPlanningAccount[]
  accountsKnown: boolean
}

function clonePreviewGroup(group: PreviewGroup): PreviewGroup {
  return { ...group, members: [...group.members], accounts: group.accounts.map((account) => ({ ...account })) }
}

const groups = computed<DiffGroup[]>(() => {
  const allMappings = props.mappings?.length ? props.mappings : (props.mapping ? [props.mapping] : [])
  const byID = new Map(allMappings.map((mapping) => [mapping.id, mapping]))
  const affectedIDs = new Set<number>()
  if (props.mapping) affectedIDs.add(props.mapping.id)
  for (const item of props.pendingTransfers ?? []) {
    affectedIDs.add(item.sourceMappingID)
    affectedIDs.add(item.targetMappingID)
  }
  for (const item of props.pendingAccountTransfers ?? []) affectedIDs.add(item.mappingID)
  const affected = Array.from(affectedIDs)
    .map((id) => byID.get(id))
    .filter((mapping): mapping is RelayPlanningMapping => Boolean(mapping))
    .sort((left, right) => (left.id === props.mapping?.id ? -1 : right.id === props.mapping?.id ? 1 : left.id - right.id))
  if (!props.mapping && props.plan) {
    // A brand-new plan has no saved mapping baseline yet: every planned group is
    // new, and the right side comes straight from plan.assignments.
    affected.unshift({
      id: 0,
      provider_id: props.plan.provider_id,
      department_id: props.plan.department_id,
      department_name: props.plan.department_name,
      platform: props.plan.platform,
      template_group_id: props.plan.template_group_id,
      template_group_name: props.plan.template_group_name,
      source_group_id: props.plan.source_group_id,
      source_group_name: props.plan.source_group_name,
      group_ids: [],
      status: 'active',
      weekly_cost_target: props.plan.weekly_cost_target,
      member_assignments: {},
      account_pools: [],
      account_management_initialized: false,
      updated_at: '',
    } as unknown as RelayPlanningMapping)
  }

  const result: DiffGroup[] = []
  for (const mapping of affected) {
    const active = (props.mapping ? mapping.id === props.mapping.id : mapping.id === 0) && Boolean(props.plan)
    const baseline = new Map<string, PreviewGroup>()
    mapping.group_ids.forEach((groupID, index) => {
      const activeBaseline = active
        ? props.plan.assignments.find((assignment) => Number(assignment.target_group_id) === Number(groupID))
        : undefined
      baseline.set(`g:${index}`, {
        key: `g:${index}`,
        index,
        id: groupID,
        name: activeBaseline?.current_target_group_name || groupName(groupID),
        members: baselineMembers(mapping, groupID),
        accounts: baselineAccounts(mapping, groupID),
        accountsKnown: baselineAccountsKnown(mapping, groupID),
      })
    })
    const after = new Map<string, PreviewGroup>()
    for (const [key, group] of baseline) after.set(key, clonePreviewGroup(group))
    if (active) {
      for (const assignment of props.plan.assignments) {
        let key = Array.from(after.values()).find((group) => group.id && Number(group.id) === Number(assignment.target_group_id))?.key
        if (!key) key = `g:${assignment.index}`
        const existing = after.get(key)
        const next: PreviewGroup = {
          key,
          index: assignment.index,
          id: assignment.target_group_id,
          name: assignment.target_group_name || existing?.name || groupName(assignment.target_group_id),
          members: [...(assignment.user_ids ?? [])],
          accounts: (assignment.accounts ?? []).map((account) => ({ ...account })),
          accountsKnown: existing?.accountsKnown ?? true,
        }
        after.set(key, next)
      }
    }
    const findGroup = (index: number, groupID?: number) => (
      Array.from(after.values()).find((group) => group.index === index)
      ?? Array.from(after.values()).find((group) => groupID !== undefined && Number(group.id) === Number(groupID))
    )
    const touched = new Set<string>()
    for (const transfer of props.pendingTransfers ?? []) {
      if (transfer.sourceMappingID === mapping.id) {
        const source = findGroup(transfer.sourceGroupIndex)
        if (source && transfer.mode === 'move') source.members = source.members.filter((id) => id !== transfer.userID)
      }
      if (transfer.targetMappingID === mapping.id) {
        const target = findGroup(transfer.targetGroupIndex, transfer.targetGroupID)
        if (target && !target.members.includes(transfer.userID)) target.members = [...target.members, transfer.userID]
        if (target) touched.add(target.key)
      }
    }
    for (const transfer of props.pendingAccountTransfers ?? []) {
      if (transfer.mappingID !== mapping.id) continue
      if (transfer.mode === 'move') {
        const source = findGroup(transfer.sourceGroupIndex)
        if (source) source.accounts = source.accounts.filter((account) => account.id !== transfer.accountID)
        if (source) touched.add(source.key)
      }
      const target = findGroup(transfer.targetGroupIndex, transfer.targetGroupID)
      if (target && !target.accounts.some((account) => account.id === transfer.accountID)) {
        target.accounts = [...target.accounts, { ...transfer.account }]
      }
    }
    const adoptedByGroup = new Map<number, Array<{ relayUserID: number; name: string }>>()
    if (active) {
      for (const member of props.adoptedUnmanagedMembers ?? []) {
        for (const groupID of member.target_group_ids ?? []) {
          const list = adoptedByGroup.get(Number(groupID)) ?? []
          list.push({ relayUserID: member.relay_user_id, name: member.name })
          adoptedByGroup.set(Number(groupID), list)
        }
      }
    }
    const ordered = [
      ...Array.from(baseline.values()).map((group) => group.key),
      ...Array.from(after.keys()).filter((key) => !baseline.has(key)),
    ]
    for (const key of ordered) {
      const leftGroup = baseline.get(key)
      const rightGroup = after.get(key)
      if (!leftGroup && !rightGroup) continue
      const left = leftGroup?.members ?? []
      const right = rightGroup?.members ?? []
      const leftAccounts = leftGroup?.accounts ?? []
      const rightAccounts = rightGroup?.accounts ?? []
      const added = right.filter((id) => !left.includes(id))
      const removed = left.filter((id) => !right.includes(id))
      const leftAccountIDs = new Set(leftAccounts.map((account) => account.id))
      const rightAccountIDs = new Set(rightAccounts.map((account) => account.id))
      const leftAccountsKnown = leftGroup ? leftGroup.accountsKnown : true
      // Without a read baseline nothing can be called added or removed.
      const accountAdded = leftAccountsKnown ? rightAccounts.filter((account) => !leftAccountIDs.has(account.id)) : []
      const accountRemoved = leftAccountsKnown ? leftAccounts.filter((account) => !rightAccountIDs.has(account.id)) : []
      const leftName = leftGroup?.name ?? ''
      const rightName = rightGroup?.name ?? leftName
      const leftExists = Boolean(leftGroup)
      const rightExists = Boolean(rightGroup)
      const isNew = !leftExists && rightExists
      const nameChanged = leftExists && rightExists && leftName !== rightName
      const adopted = adoptedByGroup.get(Number(rightGroup?.id ?? leftGroup?.id)) ?? []
      const changed = added.length || removed.length || accountAdded.length || accountRemoved.length || isNew || nameChanged || adopted.length
      if (!active && !changed) continue
      result.push({
        key: `${mapping.id}:${key}`,
        mappingID: mapping.id,
        mappingName: mappingName(mapping),
        index: rightGroup?.index ?? leftGroup?.index ?? 0,
        id: rightGroup?.id ?? leftGroup?.id,
        name: rightName,
        leftName,
        rightName,
        leftExists,
        rightExists,
        isNew,
        nameChanged,
        adopted,
        left,
        right,
        added,
        removed,
        leftAccounts,
        leftAccountsKnown,
        rightAccounts,
        accountAdded,
        accountRemoved,
        pendingTouched: touched.has(key),
        poolsKnown: mapping.id !== 0 && Boolean(mapping.account_management_initialized) && (mapping.account_pools ?? []).length > 0,
      })
    }
  }
  return result
})

const displayGroups = computed(() => {
  const changed = groups.value.filter((group) => (
    group.added.length || group.removed.length || group.accountAdded.length || group.accountRemoved.length || group.isNew || group.nameChanged || group.adopted.length
  ))
  return changed.length ? changed : groups.value
})
const displayLeftGroups = computed(() => displayGroups.value.filter((group) => group.leftExists))
const displayRightGroups = computed(() => displayGroups.value.filter((group) => group.rightExists))

const moved = computed(() => {
  const leftByUser = new Map<number, DiffGroup[]>()
  const rightByUser = new Map<number, DiffGroup[]>()
  for (const group of groups.value) {
    for (const id of group.left) leftByUser.set(id, [...(leftByUser.get(id) ?? []), group])
    for (const id of group.right) rightByUser.set(id, [...(rightByUser.get(id) ?? []), group])
  }
  const list: Array<{ id: number; from: string; to: string }> = []
  for (const [id, leftGroups] of leftByUser) {
    const rightGroups = rightByUser.get(id) ?? []
    if (!rightGroups.length) continue
    if (leftGroups.some((group) => rightGroups.some((other) => other.key === group.key))) continue
    const from = leftGroups[0]
    const to = rightGroups.map((group) => `${group.mappingName} / ${group.name}`).join('、')
    list.push({ id, from: `${from.mappingName} / ${from.name}`, to })
  }
  return list
})

const removedUserIDs = computed(() => {
  const left = new Set<number>()
  const right = new Set<number>()
  for (const group of groups.value) {
    for (const id of group.left) left.add(id)
    for (const id of group.right) right.add(id)
  }
  return Array.from(left).filter((id) => !right.has(id))
})

const adoptedCount = computed(() => {
  const relayUserIDs = new Set<number>()
  for (const group of groups.value) for (const member of group.adopted) relayUserIDs.add(member.relayUserID)
  return relayUserIDs.size
})
const removalDestinations = computed(() => {
  const seen = new Set<number>()
  const list: Array<{ userID: number; toGroupName: string }> = []
  for (const summary of props.plan.target_summaries ?? []) {
    for (const member of summary.members ?? []) {
      if (member.action !== 'remove' || !member.user_id || !member.to_group_id || seen.has(member.user_id)) continue
      seen.add(member.user_id)
      list.push({ userID: member.user_id, toGroupName: groupNames.value.get(Number(member.to_group_id)) ?? `分组 #${member.to_group_id}` })
    }
  }
  return list
})
const destinationUserIDs = computed(() => new Set(removalDestinations.value.map((item) => item.userID)))
const unassignedRemovedIDs = computed(() => removedUserIDs.value.filter((id) => !destinationUserIDs.value.has(id)))

const addedCount = computed(() => groups.value.reduce((sum, group) => sum + group.added.length, 0))
const removedCount = computed(() => groups.value.reduce((sum, group) => sum + group.removed.length, 0))
const memberAddedCount = computed(() => Math.max(0, addedCount.value - moved.value.length))
const memberRemovedCount = computed(() => Math.max(0, removedCount.value - moved.value.length))
const accountChanges = computed(() => groups.value.reduce((sum, group) => sum + group.accountAdded.length + group.accountRemoved.length, 0))
const accountRemovedCount = computed(() => groups.value.reduce((sum, group) => sum + group.accountRemoved.length, 0))
// A Group that still has members after the plan but no Account cannot be
// confirmed: Confirm would deactivate it under those members. Emptying a pool
// is fine once its members have moved away in the same plan.
const serverBlockedGroupIDs = computed(() => new Set((props.plan.account_pool_blockers ?? []).map((item) => Number(item.target_group_id)).filter((id) => id > 0)))
const blockedPoolGroups = computed(() => groups.value.filter((group) => (
  group.rightExists && group.right.length > 0 && group.rightAccounts.length === 0 && (
    (group.mappingID === props.mapping?.id && serverBlockedGroupIDs.value.has(Number(group.id)))
    || (group.pendingTouched && group.poolsKnown)
  )
)))
const blockedPoolKeys = computed(() => new Set(blockedPoolGroups.value.map((group) => group.key)))
const clearedAccountGroups = computed(() => groups.value.filter((group) => (
  group.leftAccounts.length > 0 && group.rightAccounts.length === 0 && group.accountRemoved.length > 0 && !blockedPoolKeys.value.has(group.key)
)))
const partialAccountRemovalGroups = computed(() => groups.value.filter((group) => (
  group.accountRemoved.length > 0 && group.rightAccounts.length > 0
)))
const accountsUnknown = computed(() => groups.value.some((group) => group.leftExists && !group.leftAccountsKnown))
const unknownAccountsText = computed(() => (props.detailsLoading ? '账号信息加载中…' : '账号信息暂不可用'))
const detailsBlocker = computed(() => {
  if (props.detailsLoading) return '账号与分组详情还在加载，加载完成后才能确认。'
  if (props.detailsError) return `账号与分组详情加载失败：${props.detailsError}。请先刷新页面数据后再确认。`
  return ''
})
const confirmDisabled = computed(() => Boolean(props.readOnly) || Boolean(detailsBlocker.value))
const affectedGroups = computed(() => groups.value.filter((group) => (
  group.added.length || group.removed.length || group.accountAdded.length || group.accountRemoved.length || group.isNew || group.nameChanged || group.adopted.length
)).length)
</script>

<template>
  <Teleport to="body">
    <div v-if="modelValue" class="fixed inset-0 z-[3000] flex items-center justify-center bg-slate-900/45 p-4" data-testid="relay-plan-diff">
      <div class="flex max-h-[92vh] w-full max-w-6xl flex-col overflow-hidden rounded-xl bg-white shadow-2xl">
        <header class="flex items-start gap-3 border-b border-slate-200 px-5 py-4">
          <div>
            <h2 class="text-lg font-semibold text-slate-900">确认调整</h2>
            <p class="mt-1 text-xs text-slate-500">左侧当前，右侧调整后（含跨方案待应用改动）；确认后才写 Relay。</p>
          </div>
          <button type="button" class="ml-auto rounded px-2 py-1 text-sm text-slate-400 hover:bg-slate-100" aria-label="关闭" @click="emit('update:modelValue', false); emit('cancel')">✕</button>
        </header>

        <div v-if="pendingTransfers?.length" class="mx-4 mt-3 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900" data-testid="diff-pending-transfers">
          <div class="font-semibold">跨方案成员改动（{{ pendingTransfers.length }} 项，已计入下方对比）</div>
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
          <div class="font-semibold">待应用账号改动（{{ pendingAccountTransfers.length }} 项，已计入下方对比）</div>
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
              <div v-if="!displayLeftGroups.length" class="rounded border border-dashed border-slate-200 p-3 text-[11px] text-slate-400">新方案，暂无已保存的分组基线。</div>
              <div v-for="group in displayLeftGroups" :key="`left-${group.key}`" class="rounded border border-slate-100" :class="group.removed.length || group.accountRemoved.length ? 'border-red-100' : ''">
                <div class="flex flex-wrap items-center gap-2 bg-slate-50/70 px-2 py-1.5">
                  <span class="text-xs font-semibold text-slate-800">{{ group.leftName || group.name }}</span>
                  <span class="rounded bg-blue-100/70 px-1 text-[9px] text-blue-700">{{ group.mappingName }}</span>
                  <span class="rounded bg-white px-1.5 text-[9px] text-slate-500 ring-1 ring-slate-200">{{ group.left.length }} 人</span>
                  <span v-if="group.leftAccountsKnown" class="rounded bg-white px-1.5 text-[9px] text-slate-500 ring-1 ring-slate-200">{{ group.leftAccounts.length }} 账号</span>
                  <span v-else class="rounded bg-amber-50 px-1.5 text-[9px] text-amber-700 ring-1 ring-amber-200" data-testid="diff-left-accounts-unknown">{{ unknownAccountsText }}</span>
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
              <div v-for="group in displayRightGroups" :key="`right-${group.key}`" class="rounded border border-slate-100" :class="group.added.length || group.adopted.length || group.accountAdded.length ? 'border-emerald-100' : ''">
                <div class="flex flex-wrap items-center gap-2 bg-blue-50/40 px-2 py-1.5">
                  <span class="text-xs font-semibold text-slate-800">{{ group.rightName || group.name }}</span>
                  <span class="rounded bg-blue-100/70 px-1 text-[9px] text-blue-700">{{ group.mappingName }}</span>
                  <span v-if="group.isNew" class="rounded bg-emerald-100 px-1 text-[9px] text-emerald-700">新分组</span>
                  <span v-if="group.nameChanged" class="rounded bg-amber-100 px-1 text-[9px] text-amber-700">改名：{{ group.leftName }} → {{ group.rightName }}</span>
                  <span class="rounded bg-white px-1.5 text-[9px] text-slate-500 ring-1 ring-slate-200">{{ group.right.length + group.adopted.length }} 人</span>
                  <span class="rounded bg-white px-1.5 text-[9px] text-slate-500 ring-1 ring-slate-200">{{ group.rightAccounts.length }} 账号</span>
                </div>
                <div class="space-y-0.5 p-2">
                  <div v-for="id in group.right" :key="`r-${group.key}-${id}`" class="flex items-center gap-2 rounded px-1 py-0.5 text-[11px]" :class="group.added.includes(id) ? 'bg-emerald-50 text-emerald-700' : 'text-slate-600'">
                    <span class="flex h-4 w-4 items-center justify-center rounded-full bg-slate-200 text-[8px] font-bold">{{ userName(id).slice(0, 1) }}</span>
                    <span>{{ userName(id) }}</span>
                    <span v-if="group.added.includes(id)" class="ml-auto rounded bg-emerald-100 px-1 text-[9px]">新增</span>
                  </div>
                  <div v-if="!group.right.length" class="text-[10px] text-slate-400">空</div>
                  <div v-for="member in group.adopted" :key="`adopt-${group.key}-${member.relayUserID}`" class="flex items-center gap-2 rounded bg-emerald-50 px-1 py-0.5 text-[11px] text-emerald-700">
                    <span class="flex h-4 w-4 items-center justify-center rounded-full bg-emerald-100 text-[8px] font-bold">{{ member.name.slice(0, 1) }}</span>
                    <span>{{ member.name }}</span>
                    <span class="ml-auto rounded bg-emerald-100 px-1 text-[9px]">纳管</span>
                  </div>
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
            <div><span class="font-semibold text-slate-900">成员：</span>{{ memberAddedCount ? `新增/移入 ${memberAddedCount} 人` : '无新增' }}{{ memberRemovedCount ? `，移出 ${memberRemovedCount} 人` : '' }}{{ moved.length ? `，移动 ${moved.length} 人` : '' }}{{ adoptedCount ? `，纳管 ${adoptedCount} 人` : '' }}</div>
            <div><span class="font-semibold text-slate-900">账号：</span>{{ accountsUnknown ? `${accountChanges ? `${accountChanges} 处已知变化，` : ''}部分分组的当前账号未读到，无法比较` : accountChanges ? `${accountChanges} 处变化` : '无变化' }}</div>
            <div><span class="font-semibold text-slate-900">影响：</span>{{ affectedGroups }} 个分组</div>
          </div>
          <div v-if="moved.length" class="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-[10px] text-slate-500">
            <span v-for="item in moved" :key="`m-${item.id}`">{{ userName(item.id) }}：{{ item.from }} → {{ item.to }}</span>
          </div>
          <div v-if="removalDestinations.length" class="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-[10px] text-slate-500">
            <span v-for="item in removalDestinations" :key="`dst-${item.userID}`">移出去向：{{ userName(item.userID) }} → {{ item.toGroupName }}</span>
          </div>
          <div v-if="detailsBlocker" class="mt-2 rounded border border-amber-300 bg-amber-50 px-2 py-1.5 text-[11px] text-amber-800" data-testid="diff-details-blocker">{{ detailsBlocker }}</div>
          <div v-if="unassignedRemovedIDs.length" class="mt-2 rounded border border-red-200 bg-red-50 px-2 py-1.5 text-[11px] text-red-700">
            {{ unassignedRemovedIDs.length }} 人将仅从受管组移出，不回到旧组。
          </div>
          <div v-if="blockedPoolGroups.length" class="mt-2 rounded border border-red-400 bg-red-50 px-2 py-1.5 text-[11px] font-semibold text-red-800" data-testid="account-pool-blocked">
            无法确认：{{ blockedPoolGroups.map((group) => group.mappingName + ' / ' + group.name).join('、') }} 仍有成员但没有账号。请为它们添加账号，或把该组成员一并移到其他分组。
          </div>
          <div v-if="clearedAccountGroups.length" class="mt-2 rounded border border-red-300 bg-red-50 px-2 py-1.5 text-[11px] text-red-800" data-testid="account-deactivation-warning">
            ⚠ 账号池将被清空：{{ clearedAccountGroups.map((group) => group.name).join('、') }}。应用后这些分组会被停用（inactive），账号实体不会被删除。
          </div>
          <div v-else-if="partialAccountRemovalGroups.length" class="mt-2 rounded border border-amber-300 bg-amber-50 px-2 py-1.5 text-[11px] text-amber-800" data-testid="account-removal-warning">
            ⚠ 将从 {{ partialAccountRemovalGroups.length }} 个分组移除共 {{ accountRemovedCount }} 个账号关系；账号实体不会被删除。
          </div>
          <div class="mt-2 flex justify-end gap-2">
            <button type="button" class="h-8 rounded border border-slate-300 bg-white px-3 text-xs font-semibold text-slate-700" @click="emit('update:modelValue', false); emit('cancel')">返回调整</button>
            <button type="button" class="h-8 rounded bg-blue-600 px-3 text-xs font-semibold text-white disabled:cursor-not-allowed disabled:bg-slate-300" data-testid="confirm-tree-execution" :disabled="confirmDisabled || blockedPoolGroups.length > 0" @click="emit('confirm')">{{ readOnly ? '只读预览' : '确认执行' }}</button>
          </div>
        </footer>
      </div>
    </div>
  </Teleport>
</template>
