<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { relayPlanningContainment } from '@/api/relayPlanning'
import { treeAccountPools } from './treeAccountPools'
import RelayTreeGroupMetrics from './RelayTreeGroupMetrics.vue'
import RelayTreeDriftAction from './RelayTreeDriftAction.vue'
import RelayTreeMemberSearch, { type TreeSearchMember } from './RelayTreeMemberSearch.vue'
import type { TreeAccountMetric } from '@/composables/useRelayTreeMetrics'
import type {
  RelayPlanningAccount,
  RelayPlanningCandidate,
  RelayPlanningMapping,
  RelayPlanningPlan,
} from '@/api/relayPlanning'
import type { PendingAccountRetarget, PendingAccountTransfer, PendingAccountTransferPayload, PendingMemberRetarget, PendingMemberTransfer, PendingMemberTransferPayload } from './pendingTransfers'
import type { MappingLoadState } from './mappingLoad'

interface ProviderOption {
  id: number
  name: string
  display_name?: string
  groups: Array<{ group_id: string; group_name: string; platform: string }>
}

interface GroupMember {
  id: number
  name: string
  email: string
  weekCost?: number
  pendingTransfer?: PendingMemberTransfer
}

type TreeAccount = RelayPlanningAccount & { pendingAccountTransfer?: PendingAccountTransfer }

interface TreeGroup {
  index: number
  targetGroupID?: number
  name: string
  members: GroupMember[]
  accounts: TreeAccount[]
  accountsKnown: boolean
  hasPendingAccounts?: boolean
}

interface TreePlatform {
  key: string
  platform: string
  mapping: RelayPlanningMapping | null
  active: boolean
  groups: TreeGroup[]
}

interface TreeDepartment {
  key: string
  name: string
  platforms: TreePlatform[]
}

interface TreeSelection {
  kind: 'account' | 'member'
  id: number
  platformKey: string
  groupIndex: number
  name: string
}

interface TreeClipboard extends TreeSelection {
  mode: 'copy' | 'cut'
  sourceMappingID: number | null
}

const props = defineProps<{
  mappings: RelayPlanningMapping[]
  providers: ProviderOption[]
  plan: RelayPlanningPlan | null
  activeMappingId: number | null
  inspectedMappingId?: number
  selectedUserIds: Set<number>
  removedUserIds: Set<number>
  removalSources: Record<string, number | null>
  selectedUnmanagedRelayIds: Set<number>
  reviewLocked: boolean
  loading: boolean
  accountMetrics?: Record<number, TreeAccountMetric>
  metricsProviderId?: number
  groupHealth?: Record<number, number>
  healthAt?: string
  canUndo?: boolean
  planLoading?: boolean
  detailsLoading?: boolean
  hideIssues?: boolean
  repairBusy?: boolean
  accountMetricsLoading?: boolean
  weekUsageLoading?: boolean
  weekUsage?: Record<number, number>
  weekUsageProviderId?: number
  pendingTransfers?: PendingMemberTransfer[]
  pendingAccountTransfers?: PendingAccountTransfer[]
  // Read state of mappings that are warmed while a member is dragged over them.
  mappingLoadStates?: Record<number, MappingLoadState>
  // Why every drop is refused right now (a mapping is opening, a batch is applying...).
  draftBusyText?: string
  // The open plan holds edits that opening another mapping would replace.
  activeDraftDirty?: boolean
}>()

const emit = defineEmits<{
  'repair': [mapping: RelayPlanningMapping, group?: { id: number; name: string }]
  'select-mapping': [mapping: RelayPlanningMapping]
  'preload-mapping': [mapping: RelayPlanningMapping]
  'drop-member-unloaded': [payload: { mappingID: number; userID: number; targetGroupID: number }]
  'focus-mapping': [mapping: RelayPlanningMapping]
  'prefetch-mapping': [mapping: RelayPlanningMapping]
  'add-group': []
  'confirm': []
  'drop-member': [payload: { userID: number; assignmentIndex: number; copy: boolean }]
  'drop-account': [payload: { accountID: number; assignmentIndex: number; sourceAssignmentIndex?: number; copy: boolean }]
  'copy-member-mapping': [payload: { userID: number; mappingID: number; groupID: number; sourceMappingID?: number; userName?: string }]
  'transfer-member': [payload: PendingMemberTransferPayload]
  'retarget-member-transfer': [payload: PendingMemberRetarget]
  'transfer-account': [payload: PendingAccountTransferPayload]
  'retarget-account-transfer': [payload: PendingAccountRetarget]
  'rename-group': [payload: { mappingId: number | null; index: number; name: string }]
  'remove-account': [payload: { accountID: number; assignmentIndex: number }]
  'remove-member': [userID: number]
  'set-removal-source': [userID: number, groupID: number]
  'toggle-unmanaged': [relayUserID: number, selected: boolean]
  'notify': [message: string]
  'undo': []
}>()

const activeTab = ref<'unassigned' | 'removed' | 'unmanaged'>('unassigned')
const treeRoot = ref<HTMLElement | null>(null)
const trayHost = shallowRef<HTMLElement | null>(null)
const toolsHost = shallowRef<HTMLElement | null>(null)
onMounted(() => {
  toolsHost.value = document.getElementById('relay-tree-tools')
  trayHost.value = document.getElementById('relay-tree-trays') ?? toolsHost.value
})
const selectedEntity = ref<TreeSelection | null>(null)
const entityClipboard = ref<TreeClipboard | null>(null)
const dragCopyLatched = ref(false)
const dragExpandTimer = ref<number | null>(null)
const dragExpandKey = ref<string | null>(null)
const copyKey = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform) ? '⌘' : 'Ctrl'
const expandedGroups = ref<Set<string>>(new Set())
const expansionInitialized = ref(false)
const dragOverGroup = ref<string | null>(null)
const draggingUserID = ref<number | null>(null)
const draggingAccountID = ref<number | null>(null)
const selectedGroupKey = ref<string | null>(null)
const draggingAccountSourceKey = ref<string | null>(null)
const draggingAccountSourceIndex = ref<number | null>(null)
const draggingUserSourceKey = ref<string | null>(null)
const draggingUserSourceMappingID = ref<number | null>(null)
const draggingUserSourceName = ref('')
const draggingUserSourceIndex = ref<number | null>(null)
const draggingPendingTransferID = ref<string | null>(null)
const pendingAccountDrag = ref<{ account: RelayPlanningAccount; sourceMappingID: number; sourceGroupIndex: number; transferID: string | null } | null>(null)
const dragMode = ref<'move' | 'copy'>('move')
const dragCopy = ref(false)
const editingGroup = ref<{ key: string; name: string; targetGroupID?: number } | null>(null)
const renameInputs = ref<HTMLInputElement[]>([])
const pendingExpandIndex = ref<number | null>(null)
const pendingPlatformKey = ref<string | null>(null)

const provider = computed(() => props.providers.find((item) => item.id === props.plan?.provider_id) ?? props.providers[0])
const groupNames = computed(() => new Map(props.providers.map(item => [
  item.id, new Map((item.groups ?? []).map(group => [Number(group.group_id), group.group_name])),
])))

const candidateByID = computed(() => {
  const map = new Map<number, RelayPlanningCandidate>()
  for (const candidate of props.plan?.candidates ?? []) map.set(candidate.user_id, candidate)
  return map
})

const resolvedProfiles = ref(new Map<number, { username: string; email: string }>())
function resolveProfile(id: number, username: string, email: string) {
  resolvedProfiles.value.set(id, { username, email })
}
const memberProfiles = computed(() => {
  const profiles = new Map<number, { username?: string; email?: string }>(resolvedProfiles.value)
  for (const mapping of props.mappings) {
    for (const [rawUserID, profile] of Object.entries(mapping.member_labels ?? {})) {
      const userID = Number(rawUserID)
      if (userID > 0 && (profile.username || profile.email)) profiles.set(userID, profile)
    }
  }
  return profiles
})

function memberName(userID: number): string {
  const candidate = candidateByID.value.get(userID)
  const profile = memberProfiles.value.get(userID)
  return candidate?.username || profile?.username || candidate?.email || profile?.email || `用户 #${userID}`
}

function memberEmail(userID: number): string {
  return candidateByID.value.get(userID)?.email || memberProfiles.value.get(userID)?.email || ''
}

function memberIdentityPending(userID: number): boolean {
  return Boolean(props.detailsLoading)
    && !candidateByID.value.has(userID)
    && !memberProfiles.value.has(userID)
}

function accountIdentityPending(account: RelayPlanningAccount, platform: TreePlatform): boolean {
  if (!props.accountMetricsLoading) return false
  const metric = metricFor(account.id, platform)
  if (metric?.email || metric?.name && !/^\d+$/.test(String(metric.name).trim())) return false
  return /^账号 #/.test(accountLabel(account, platform))
}

function memberCost(userID: number, providerID?: number): number | undefined {
  if (props.weekUsageProviderId !== undefined && props.weekUsageProviderId !== providerID) return undefined
  const cost = props.weekUsage === undefined ? candidateByID.value.get(userID)?.week_cost : props.weekUsage[userID]
  return typeof cost === 'number' && Number.isFinite(cost) ? cost : undefined
}

// Preserve the distinguishing part of names such as “…-openai-03” even
// when the department and its translation do not fit the available width.
function groupNameParts(name: string) {
  const tail = name.match(/-(?:[a-z][a-z0-9_]{0,15}-)?[0-9]{1,6}$/i)
  return tail?.index ? [name.slice(0, tail.index), tail[0]] : [name]
}

function selectionKey(platform: TreePlatform, group: TreeGroup): string {
  return `${platform.key}:${group.index}`
}

function openingPlan(platform: TreePlatform) {
  return props.planLoading && !platform.active && pendingPlatformKey.value === platform.key
}

function isSelected(platform: TreePlatform, group: TreeGroup): boolean {
  if (selectedGroupKey.value === null) return platform.active && group.index === 0
  return selectedGroupKey.value === selectionKey(platform, group)
}

function focusTree() {
  treeRoot.value?.focus({ preventScroll: true })
}

function expandGroup(platform: TreePlatform, group: TreeGroup) {
  const key = selectionKey(platform, group)
  if (expandedGroups.value.has(key)) return
  const next = new Set(expandedGroups.value)
  next.add(key)
  expandedGroups.value = next
}

function selectGroup(platform: TreePlatform, group: TreeGroup) {
  cancelHover()
  selectedGroupKey.value = selectionKey(platform, group)
  focusTree()
  if (!platform.active && platform.mapping) {
    pendingExpandIndex.value = group.index
    pendingPlatformKey.value = platform.key
    expandGroup(platform, group)
    emit('select-mapping', platform.mapping)
  } else if (props.planLoading && platform.mapping) {
    emit('select-mapping', platform.mapping)
  } else if (platform.mapping && platform.mapping.id !== props.inspectedMappingId) {
    emit('focus-mapping', platform.mapping)
  }
}

let hoverTimer: ReturnType<typeof setTimeout> | undefined

function cancelHover() {
  clearTimeout(hoverTimer)
  hoverTimer = undefined
}

function scheduleHover(platform: TreePlatform) {
  cancelHover()
  const mapping = platform.mapping
  if (!mapping || platform.active) return
  hoverTimer = setTimeout(() => emit('prefetch-mapping', mapping), 180)
}
onBeforeUnmount(cancelHover)

// The source row normally receives dragend (Esc, a drop outside the window). If
// that row was re-rendered mid-drag the event never reaches it, so the document
// clears the drag state as a fallback.
function documentDragEnd() {
  if (draggingUserID.value !== null || draggingAccountID.value !== null) clearDragState()
}
function documentDragLeave(event: DragEvent) {
  // Leaving the window: the pointer ends on or beyond the viewport edge.
  const outside = event.clientX <= 0 || event.clientY <= 0 || event.clientX >= window.innerWidth || event.clientY >= window.innerHeight
  if (outside) dragOverGroup.value = null
}
if (typeof document !== 'undefined') {
  document.addEventListener('dragend', documentDragEnd, true)
  document.addEventListener('drop', documentDragEnd)
  document.addEventListener('dragleave', documentDragLeave)
  onBeforeUnmount(() => {
    document.removeEventListener('dragend', documentDragEnd, true)
    document.removeEventListener('drop', documentDragEnd)
    document.removeEventListener('dragleave', documentDragLeave)
  })
}

function clickGroupHeader(platform: TreePlatform, group: TreeGroup) {
  selectGroup(platform, group)
  if (platform.active) expandGroup(platform, group)
}

function accountLabel(account: RelayPlanningAccount, platform: TreePlatform): string {
  const metric = metricFor(account.id, platform)
  const name = String(metric?.name || account.name || '').trim()
  if (name) return /^\d+$/.test(name) ? `账号 #${name}` : name
  const email = String(metric?.email || '').trim()
  if (email) return email
  return `账号 #${account.id}`
}

function platformLabel(value: string): string {
  return value.toLowerCase() === 'openai' ? 'OpenAI' : value
}

function metricFor(accountID: number, platform: TreePlatform) {
  const providerID = platform.mapping?.provider_id ?? props.plan?.provider_id
  if (props.metricsProviderId !== undefined && props.metricsProviderId !== providerID) return undefined
  return props.accountMetrics?.[accountID]
}

function groupWeekCost(group: TreeGroup): string | undefined {
  if (!group.members.length) return undefined
  let total = 0
  for (const member of group.members) {
    if (member.weekCost === undefined) return undefined
    total += member.weekCost
  }
  return total.toFixed(2)
}

function groupTotalCost(group: TreeGroup, platform: TreePlatform): number | undefined {
  if (!platform.active || !props.plan) return undefined
  const assignment = props.plan.assignments.find((item) => item.index === group.index)
  if (!assignment || !Number.isFinite(assignment.total_cost)) return undefined
  // The reviewed total is only valid for the exact displayed roster.
  const ids = new Set(assignment.user_ids ?? [])
  if (group.members.length !== ids.size || group.members.some(({ id }) => {
    const candidate = candidateByID.value.get(id)
    return !ids.has(id) || !candidate?.usage_known || !Number.isFinite(candidate.range_cost)
  })) return undefined
  if (props.plan.unmanaged_members?.some(member => member.target_group_ids?.includes(group.targetGroupID ?? 0)
    && (member.cost_unknown || !Number.isFinite(member.range_cost)))) return undefined
  return assignment.total_cost
}

function groupDisplayName(providerID: number, id: number | undefined, fallback?: string): string {
  if (fallback) return fallback
  if (id) return groupNames.value.get(providerID)?.get(id) ?? `分组 #${id}`
  return '新分组'
}

function withPendingMembers(members: GroupMember[], mapping: RelayPlanningMapping, groupIndex: number): GroupMember[] {
  const mappingID = mapping.id
  if (!props.pendingTransfers?.length) return members
  let list = [...members]
  // A pending move behaves like moving a file: the row leaves its source and
  // lives in the target until the operation is applied or moved elsewhere.
  for (const transfer of props.pendingTransfers ?? []) {
    if (transfer.mode === 'move' && transfer.sourceMappingID === mappingID && transfer.sourceGroupIndex === groupIndex) {
      list = list.filter((member) => member.id !== transfer.userID)
    }
  }
  for (const transfer of props.pendingTransfers ?? []) {
    if (transfer.targetMappingID === mappingID && transfer.targetGroupIndex === groupIndex && !list.some((member) => member.id === transfer.userID && !member.pendingTransfer)) {
      list.push({
        id: transfer.userID,
        name: memberName(transfer.userID),
        email: memberEmail(transfer.userID),
        weekCost: memberCost(transfer.userID, mapping.provider_id),
        pendingTransfer: transfer,
      })
    }
  }
  return list
}

function withPendingAccounts(accounts: TreeAccount[], mappingID: number, groupIndex: number): TreeAccount[] {
  if (!props.pendingAccountTransfers?.length) return accounts
  let list = [...accounts]
  for (const transfer of props.pendingAccountTransfers ?? []) {
    if (transfer.mode === 'move' && transfer.mappingID === mappingID && transfer.sourceGroupIndex === groupIndex) {
      list = list.filter((account) => account.id !== transfer.accountID)
    }
  }
  for (const transfer of props.pendingAccountTransfers ?? []) {
    if (transfer.targetGroupIndex === groupIndex && transfer.mappingID === mappingID && !list.some((account) => account.id === transfer.accountID && !account.pendingAccountTransfer)) {
      list.push({ ...transfer.account, pendingAccountTransfer: transfer })
    }
  }
  return list
}

function mappingGroupInfo(mappingID: number, groupIndex: number): { mappingName: string; groupName: string } {
  for (const department of departments.value) {
    for (const platform of department.platforms) {
      if (platform.mapping?.id !== mappingID) continue
      const group = platform.groups.find((item) => item.index === groupIndex)
      return {
        mappingName: `${platform.mapping.department_name} · ${platformLabel(platform.mapping.platform)}`,
        groupName: group?.name ?? `分组 #${groupIndex + 1}`,
      }
    }
  }
  const mapping = props.mappings.find((item) => item.id === mappingID)
  return {
    mappingName: mapping ? `${mapping.department_name} · ${platformLabel(mapping.platform)}` : `方案 #${mappingID}`,
    groupName: `分组 #${groupIndex + 1}`,
  }
}

function emitMemberTransfer(
  userID: number,
  mode: 'copy' | 'move',
  sourceMappingID: number | null,
  sourceGroupIndex: number | null,
  targetPlatform: TreePlatform,
  targetGroup: TreeGroup,
  userName: string,
) {
  const targetMapping = targetPlatform.mapping
  if (!targetMapping || targetGroup.targetGroupID === undefined) {
    emit('notify', '目标分组不存在或不支持跨方案转移。')
    return
  }
  if (!sourceMappingID || sourceGroupIndex === null) {
    emit('notify', '请先打开源方案再操作。')
    return
  }
  const sourceMapping = props.mappings.find((mapping) => mapping.id === sourceMappingID)
  if (!sourceMapping) {
    emit('notify', '没有找到源方案，请重新打开源方案后再试。')
    return
  }
  if (sourceMapping.provider_id !== targetMapping.provider_id || sourceMapping.platform !== targetMapping.platform) {
    emit('notify', '只能在同 Provider、同平台的方案之间转移成员。')
    return
  }
  const targetAssignments = targetMapping.id === props.activeMappingId && props.plan
    ? Object.fromEntries(props.plan.assignments.flatMap((assignment) => (assignment.user_ids ?? []).map((id) => [String(id), Number(assignment.target_group_id || 0)])))
    : (targetMapping.member_assignments ?? {})
  if (Object.keys(targetAssignments).some((rawID) => Number(rawID) === userID)) {
    emit('notify', '该成员已经在目标方案里。')
    return
  }
  if (props.pendingTransfers?.some((transfer) => transfer.userID === userID && transfer.targetMappingID === targetMapping.id)) {
    emit('notify', '该成员已经有一个待应用到目标方案的改动。')
    return
  }
  const sourceInfo = mappingGroupInfo(sourceMappingID, sourceGroupIndex)
  const targetInfo = mappingGroupInfo(targetMapping.id, targetGroup.index)
  emit('transfer-member', {
    mode,
    userID,
    userName: userName || memberName(userID),
    sourceMappingID,
    sourceMappingName: sourceInfo.mappingName,
    sourceGroupIndex,
    sourceGroupName: sourceInfo.groupName,
    targetMappingID: targetMapping.id,
    targetMappingName: targetInfo.mappingName,
    targetGroupIndex: targetGroup.index,
    targetGroupID: Number(targetGroup.targetGroupID),
    targetGroupName: targetInfo.groupName,
  })
}

function treeMember(id: number, providerID: number): GroupMember {
  return { id, name: memberName(id), email: memberEmail(id), weekCost: memberCost(id, providerID) }
}

function planGroups(plan: RelayPlanningPlan): TreeGroup[] {
  return plan.assignments.map(assignment => ({
    index: assignment.index,
    targetGroupID: assignment.target_group_id,
    name: groupDisplayName(plan.provider_id, assignment.target_group_id, assignment.target_group_name),
    members: (assignment.user_ids ?? []).map(id => treeMember(id, plan.provider_id)),
    accounts: assignment.accounts ?? [],
    accountsKnown: Array.isArray(assignment.accounts),
  }))
}

function groupsFor(mapping: RelayPlanningMapping): TreeGroup[] {
  if (mapping.id === props.activeMappingId && props.plan) return planGroups(props.plan)
  const pools = treeAccountPools(mapping)

  const membersByGroup = new Map<number, GroupMember[]>()
  for (const [userID, groupID] of Object.entries(mapping.member_assignments ?? {})) {
    const members = membersByGroup.get(Number(groupID)) ?? []
    members.push(treeMember(Number(userID), mapping.provider_id))
    membersByGroup.set(Number(groupID), members)
  }
  return mapping.group_ids.map((id, index) => {
    const pool = pools.get(id)
    return {
      index,
      targetGroupID: id,
      name: groupDisplayName(mapping.provider_id, id),
      members: membersByGroup.get(id) ?? [],
      accounts: pool?.current ?? [],
      accountsKnown: Array.isArray(pool?.current),
    }
  })
}

const departments = computed<TreeDepartment[]>(() => {
  if (props.plan && !props.activeMappingId) {
    return [{
      key: `new:${props.plan.department_id}`,
      name: props.plan.department_name || props.plan.department_id,
      platforms: [{
        key: 'new',
        platform: props.plan.platform,
        mapping: null,
        active: true,
        groups: planGroups(props.plan),
      }],
    }]
  }
  const byDepartment = new Map<string, TreeDepartment>()
  for (const mapping of props.mappings) {
    const departmentKey = mapping.department_id || mapping.department_name
    let department = byDepartment.get(departmentKey)
    if (!department) {
      department = { key: departmentKey, name: mapping.department_name || mapping.department_id, platforms: [] }
      byDepartment.set(departmentKey, department)
    }
    department.platforms.push({
      key: `${mapping.id}`,
      platform: mapping.platform,
      mapping,
      active: mapping.id === props.activeMappingId,
      groups: groupsFor(mapping).map((group) => ({
        ...group,
        members: withPendingMembers(group.members, mapping, group.index),
        accounts: withPendingAccounts(group.accounts, mapping.id, group.index),
        hasPendingAccounts: props.pendingAccountTransfers?.some(item => item.mappingID === mapping.id &&
          (item.targetGroupIndex === group.index || (item.mode === 'move' && item.sourceGroupIndex === group.index))),
      })),
    })
  }
  return Array.from(byDepartment.values())
    .map((department) => ({
      ...department,
      platforms: department.platforms.filter((platform) => platform.platform.toLowerCase() === 'openai'),
    }))
    .filter((department) => department.platforms.length > 0)
    .sort((a, b) => a.name.localeCompare(b.name, 'zh-CN'))
})

// Use stable Relay IDs even when a draft reorders groups. Differences that
// cannot be assigned to a visible row stay on their department.
const issues = computed(() => {
  const rows = new Map<string, number>()
  const departments = new Set<number>()
  const unknown = new Set<string>()
  if (!props.hideIssues) for (const mapping of props.mappings) {
    for (const uid of mapping.unknown_subscription_member_ids ?? []) {
      const id = mapping.member_assignments?.[String(uid)]
      if (id) unknown.add(mapping.id + ':' + id)
    }
    if (mapping.alignment !== 'drifted') continue
    if (!mapping.alignment_issues?.length) departments.add(mapping.id)
    for (const issue of mapping.alignment_issues ?? []) {
      const ids = issue.group_ids?.filter(id => mapping.group_ids.includes(id)) ?? []
      if (!ids.length) departments.add(mapping.id)
      for (const id of new Set(ids)) {
        const key = String(mapping.id) + ':' + id
        rows.set(key, (rows.get(key) ?? 0) + 1)
      }
    }
  }
  return { rows, departments, unknown }
})

function issueCount(platform: TreePlatform, group: TreeGroup) {
  return issues.value.rows.get(platform.key + ':' + group.targetGroupID)
}

// Multiple saved assignments can be intentional. Keep their labels separate
// from draft rosters and the live subscription differences used by Repair.
const memberSearch = ref<InstanceType<typeof RelayTreeMemberSearch>>()
const sharedOpen = ref<number>()
const sharedRoster = computed(() => {
  const mapping = props.mappings.find(item => item.id === sharedOpen.value)
  if (!mapping?.shared_member_ids?.length || props.hideIssues) return []
  const peers = props.mappings.filter(item => item.provider_id === mapping.provider_id
    && item.platform.trim().toLowerCase() === mapping.platform.trim().toLowerCase())
  return mapping.shared_member_ids.map(id => ({
    id, name: memberEmail(id) || memberName(id),
    locations: peers.flatMap(item => {
      const groupID = item.member_assignments?.[String(id)]
      if (!groupID) return []
      const dept = item.department_name || item.department_id
      const group = groupDisplayName(item.provider_id, groupID)
      return [{ id: item.id, text: group.startsWith(dept) ? group : dept + ' · ' + group }]
    }),
  }))
})

function locateSharedMember(id: number) {
  if (sharedOpen.value == null) return
  memberSearch.value?.locateInMapping(id, sharedOpen.value)
  sharedOpen.value = undefined
}

// Share the exact post-drag rows with the inspector, including pending
// cross-plan copies, without maintaining a second transfer algorithm.
function countsFor(mappingID: number | null) {
  const groups = departments.value.flatMap(d => d.platforms)
    .find(p => (p.mapping?.id ?? null) === mappingID)?.groups
  if (!groups) return undefined
  return {
    groups: groups.length,
    members: groups.reduce((n, g) => n + g.members.length, 0),
    planned: groups.every(g => g.accountsKnown) ? groups.reduce((n, g) => n + g.accounts.length, 0) : undefined,
  }
}
defineExpose({ countsFor })

// The rendered rosters already include draft edits, pending transfers and
// unopened Mapping summaries. Locating a member must never install a plan.
const searchMembers = computed(() => {
  const members = new Map<number, TreeSearchMember>()
  for (const department of departments.value) {
    for (const platform of department.platforms) {
      for (const group of platform.groups) {
        const location = { key: selectionKey(platform, group), label: `${department.name} · ${group.name}` }
        for (const { id, name, email } of group.members) {
          const member = members.get(id)
          if (member) member.locations.push(location)
          else {
            const missingProfile = platform.mapping && !email && name === `用户 #${id}`
              ? { provider_id: platform.mapping.provider_id, platform: platform.platform }
              : undefined
            members.set(id, { id, name, email, locations: [location], missingProfile })
          }
        }
      }
    }
  }
  return members
})
const locatedUserID = ref<number>()

async function locateMember(member: TreeSearchMember | null, key?: string) {
  locatedUserID.value = member?.id
  if (!member || !key) return
  const next = new Set(expandedGroups.value)
  for (const location of member.locations) next.add(location.key)
  expandedGroups.value = next
  await nextTick()
  treeRoot.value?.querySelector<HTMLElement>(`[data-tree-member="${key}:${member.id}"]`)?.scrollIntoView?.({ block: 'center' })
}

const activeMapping = computed(() => props.mappings.find((mapping) => mapping.id === props.activeMappingId) ?? null)
const unassigned = computed(() => (props.plan?.candidates ?? []).filter((candidate) => (
  candidate.can_add && !props.selectedUserIds.has(candidate.user_id) && !props.removedUserIds.has(candidate.user_id)
)))
const removedMembers = computed(() => Array.from(props.removedUserIds).map((userID) => ({
  id: userID,
  name: memberName(userID),
  email: memberEmail(userID),
  source: props.removalSources[String(userID)] ?? null,
})))
const unmanagedMembers = computed(() => props.plan?.unmanaged_members ?? [])
const sourceGroups = computed(() => {
  const platform = props.plan?.platform || activeMapping.value?.platform
  const excluded = new Set<number>()
  for (const groupID of activeMapping.value?.group_ids ?? []) excluded.add(Number(groupID))
  for (const assignment of props.plan?.assignments ?? []) {
    const groupID = Number(assignment.target_group_id || 0)
    if (groupID) excluded.add(groupID)
  }
  for (const groupID of [props.plan?.template_group_id, activeMapping.value?.template_group_id]) {
    if (groupID) excluded.add(Number(groupID))
  }
  return (provider.value?.groups ?? []).filter((group) => (
    (!platform || group.platform === platform) && !excluded.has(Number(group.group_id))
  ))
})

function mappingPlanLocked(mapping: RelayPlanningMapping | null | undefined): boolean {
  if (!mapping) return false
  return !!mapping.shared_member_ids?.length
    || relayPlanningContainment(mapping).mode !== 'none'
    || mapping.alignment === 'operating'
    || mapping.alignment === 'drifted'
}

function groupKey(platform: TreePlatform, group: TreeGroup): string {
  return `${platform.key}:${group.index}:${group.targetGroupID ?? 0}`
}

function isCrossSchemeMemberTarget(platform: TreePlatform): boolean {
  const sourceMappingID = draggingUserSourceMappingID.value
  const targetMappingID = platform.mapping?.id ?? null
  return draggingUserID.value !== null
    && sourceMappingID !== null
    && targetMappingID !== null
    && targetMappingID !== sourceMappingID
}

function isDragOverCrossSchemeMemberTarget(): boolean {
  if (draggingUserID.value === null || draggingUserSourceMappingID.value === null) return false
  const key = dragOverGroup.value
  if (!key) return false
  const platformKey = key.split(':')[0] ?? ''
  return platformKey !== 'new' && Number(platformKey) !== draggingUserSourceMappingID.value
}

function isExpanded(platform: TreePlatform, group: TreeGroup): boolean {
  return expandedGroups.value.has(`${platform.key}:${group.index}`)
}

// A poll can discover an unavailable group while the draft is still open.
const unavailableTargets = computed(() => {
  const ids = new Set<number>()
  for (const item of props.plan?.assignments ?? []) {
    if (item.target_unavailable && item.target_group_id) ids.add(item.target_group_id)
  }
  const mapping = props.mappings.find(item => item.id === props.activeMappingId)
  for (const issue of mapping?.alignment_issues ?? []) {
    if (issue.kind === 'group_unavailable') for (const id of issue.group_ids ?? []) ids.add(id)
  }
  return ids
})

watch(unavailableTargets, ids => {
  const id = editingGroup.value?.targetGroupID
  if (id && ids.has(id)) editingGroup.value = null
})

function canRename(platform: TreePlatform, group: TreeGroup) {
  return platform.active && !props.reviewLocked && (!group.targetGroupID || !unavailableTargets.value.has(group.targetGroupID))
}

async function beginRename(platform: TreePlatform, group: TreeGroup) {
  if (!canRename(platform, group)) return
  const key = groupKey(platform, group)
  editingGroup.value = { key, name: group.name, targetGroupID: group.targetGroupID }
  await nextTick()
  if (editingGroup.value?.key === key) renameInputs.value[0]?.focus()
}

function commitRename(platform: TreePlatform, group: TreeGroup) {
  const edit = editingGroup.value
  if (!edit || edit.key !== groupKey(platform, group)) return
  editingGroup.value = null
  const name = edit.name.trim()
  if (name && canRename(platform, group)) {
    emit('rename-group', { mappingId: platform.mapping?.id ?? null, index: group.index, name })
  }
}

function toggleGroup(platform: TreePlatform, group: TreeGroup) {
  const key = selectionKey(platform, group)
  const next = new Set(expandedGroups.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  expandedGroups.value = next
  focusTree()
}
function entityKindLabel(kind: 'account' | 'member'): string {
  return kind === 'account' ? '账号' : '成员'
}

function isSelectedEntity(kind: 'account' | 'member', platform: TreePlatform, group: TreeGroup, id: number): boolean {
  const current = selectedEntity.value
  return Boolean(current
    && current.kind === kind
    && current.id === id
    && current.platformKey === platform.key
    && current.groupIndex === group.index)
}

function selectEntity(kind: 'account' | 'member', platform: TreePlatform, group: TreeGroup, id: number, name: string) {
  const current = selectedEntity.value
  if (!current || current.kind !== kind || current.id !== id || current.platformKey !== platform.key || current.groupIndex !== group.index) {
    entityClipboard.value = null
  }
  selectedEntity.value = { kind, id, platformKey: platform.key, groupIndex: group.index, name }
  focusTree()
}

function selectAccount(platform: TreePlatform, group: TreeGroup, account: RelayPlanningAccount) {
  if ((account as TreeAccount).pendingAccountTransfer) return
  selectEntity('account', platform, group, account.id, accountLabel(account, platform))
}

function selectMember(platform: TreePlatform, group: TreeGroup, member: GroupMember) {
  if (member.pendingTransfer) return
  selectEntity('member', platform, group, member.id, member.name || member.email)
}

function entityRowClass(kind: 'account' | 'member', platform: TreePlatform, group: TreeGroup, id: number): string {
  if (!isSelectedEntity(kind, platform, group, id)) return 'bg-white hover:bg-slate-50'
  const clipboard = entityClipboard.value
  const cut = clipboard
    && clipboard.kind === kind
    && clipboard.id === id
    && clipboard.platformKey === platform.key
    && clipboard.groupIndex === group.index
    && clipboard.mode === 'cut'
  return cut ? 'bg-amber-50 ring-1 ring-amber-300' : 'bg-blue-50 ring-1 ring-blue-300'
}

function accountRowClass(platform: TreePlatform, group: TreeGroup, account: RelayPlanningAccount): string[] {
  const classes = [entityRowClass('account', platform, group, account.id)]
  if (draggingAccountID.value === account.id && draggingAccountSourceKey.value === groupKey(platform, group)) {
    classes.push(dragCopy.value ? 'opacity-100' : 'opacity-0')
  }
  return classes
}

function memberRowClass(platform: TreePlatform, group: TreeGroup, member: GroupMember): string[] {
  const classes = [entityRowClass('member', platform, group, member.id)]
  if (draggingUserID.value === member.id && draggingUserSourceKey.value === groupKey(platform, group)) {
    classes.push(dragCopy.value || isDragOverCrossSchemeMemberTarget() ? 'opacity-100' : 'opacity-0')
  }
  return classes
}

function findAccountInGroup(platformKey: string, groupIndex: number, accountID: number): { platform: TreePlatform; group: TreeGroup; account: RelayPlanningAccount } | null {
  for (const department of departments.value) {
    for (const platform of department.platforms) {
      if (platform.key !== platformKey) continue
      const group = platform.groups.find((item) => item.index === groupIndex)
      const account = group?.accounts.find((item) => item.id === accountID)
      if (group && account) return { platform, group, account }
    }
  }
  return null
}

function findMemberInGroup(platformKey: string, groupIndex: number, memberID: number): { platform: TreePlatform; group: TreeGroup; member: GroupMember } | null {
  for (const department of departments.value) {
    for (const platform of department.platforms) {
      if (platform.key !== platformKey) continue
      const group = platform.groups.find((item) => item.index === groupIndex)
      const member = group?.members.find((item) => item.id === memberID)
      if (group && member) return { platform, group, member }
    }
  }
  return null
}

function selectedTarget(): { platform: TreePlatform; group: TreeGroup } | null {
  const key = selectedGroupKey.value
  if (!key) return null
  const [platformKey, rawIndex] = key.split(':')
  const groupIndex = Number(rawIndex)
  for (const department of departments.value) {
    for (const platform of department.platforms) {
      if (platform.key !== platformKey) continue
      const group = platform.groups.find((item) => item.index === groupIndex)
      if (group) return { platform, group }
    }
  }
  return null
}

function clearEntityClipboard() {
  entityClipboard.value = null
  selectedEntity.value = null
}

function copySelectedEntity(mode: 'copy' | 'cut') {
  if (props.reviewLocked) {
    emit('notify', '当前方案已锁定，暂不能调整账号或成员。')
    return
  }
  const selected = selectedEntity.value
  if (!selected) return
  if (selected.kind === 'account') {
    const found = findAccountInGroup(selected.platformKey, selected.groupIndex, selected.id)
    if (!found) {
      clearEntityClipboard()
      emit('notify', '这个账号已经不在当前方案里，请重新选择。')
      return
    }
    const name = accountLabel(found.account, found.platform)
    entityClipboard.value = {
      kind: 'account',
      id: selected.id,
      platformKey: selected.platformKey,
      groupIndex: selected.groupIndex,
      name,
      mode,
      sourceMappingID: found.platform.mapping?.id ?? null,
    }
    emit('notify', mode === 'copy'
      ? `已复制账号 ${name}，选择分组后按 ${copyKey}V 粘贴`
      : `已剪切账号 ${name}，选择分组后按 ${copyKey}V 移动`)
    return
  }
  const found = findMemberInGroup(selected.platformKey, selected.groupIndex, selected.id)
  if (!found) {
    clearEntityClipboard()
    emit('notify', '这个成员已经不在当前方案里，请重新选择。')
    return
  }
  const name = found.member.name || found.member.email
  entityClipboard.value = {
    kind: 'member',
    id: selected.id,
    platformKey: selected.platformKey,
    groupIndex: selected.groupIndex,
    name,
    mode,
    sourceMappingID: found.platform.mapping?.id ?? null,
  }
  emit('notify', mode === 'copy'
    ? `已复制成员 ${name}；同方案内只能移动，复制请选择其他方案的分组后按 ${copyKey}V`
    : `已剪切成员 ${name}，选择分组后按 ${copyKey}V 移动`)
}

function pasteEntityClipboard() {
  const clipboard = entityClipboard.value
  if (!clipboard) return
  if (props.reviewLocked) {
    emit('notify', '当前方案已锁定，暂不能调整账号或成员。')
    return
  }
  const target = selectedTarget()
  if (!target) {
    emit('notify', `请先选择一个目标分组，再按 ${copyKey}V。`)
    return
  }
  if (clipboard.kind === 'account') {
    if (target.platform.key !== clipboard.platformKey) {
      emit('notify', '账号暂不支持跨方案复制或移动。')
      return
    }
    if (!target.platform.active) {
      emit('notify', '目标方案还在加载，请稍后再试。')
      return
    }
    const source = findAccountInGroup(clipboard.platformKey, clipboard.groupIndex, clipboard.id)
    if (!source) {
      clearEntityClipboard()
      emit('notify', '源账号已经不在当前方案里，请重新复制。')
      return
    }
    if (target.group.index === clipboard.groupIndex) {
      emit('notify', '已经在这个分组里了。')
      return
    }
    if (target.group.accounts.some((account) => account.id === clipboard.id)) {
      emit('notify', '目标分组已经有这个账号，没有重复添加。')
      return
    }
    expandGroup(target.platform, target.group)
    emit('drop-account', {
      accountID: clipboard.id,
      assignmentIndex: target.group.index,
      sourceAssignmentIndex: clipboard.groupIndex,
      copy: clipboard.mode === 'copy',
    })
    if (clipboard.mode === 'cut') clearEntityClipboard()
    return
  }
  const source = findMemberInGroup(clipboard.platformKey, clipboard.groupIndex, clipboard.id)
  if (!source) {
    clearEntityClipboard()
    emit('notify', '源成员已经不在当前方案里，请重新复制。')
    return
  }
  if (target.platform.key === clipboard.platformKey) {
    if (clipboard.mode === 'copy') {
      emit('notify', '同一方案内成员只能移动，不能复制。')
      return
    }
    if (!target.platform.active) {
      emit('notify', '目标方案还在加载，请稍后再试。')
      return
    }
    if (target.group.index === clipboard.groupIndex) {
      emit('notify', '已经在这个分组里了。')
      return
    }
    if (target.group.members.some((member) => member.id === clipboard.id)) {
      emit('notify', '目标分组已经有这个成员。')
      return
    }
    expandGroup(target.platform, target.group)
    emit('drop-member', {
      userID: clipboard.id,
      assignmentIndex: target.group.index,
      copy: false,
    })
    clearEntityClipboard()
    return
  }
  emitMemberTransfer(
    clipboard.id,
    clipboard.mode === 'cut' ? 'move' : 'copy',
    clipboard.sourceMappingID,
    clipboard.groupIndex,
    target.platform,
    target.group,
    clipboard.name,
  )
  clearEntityClipboard()
}

function removeSelectedEntity() {
  if (props.reviewLocked) {
    emit('notify', '当前方案已锁定，暂不能调整账号或成员。')
    return
  }
  const selected = selectedEntity.value
  if (!selected) return
  if (selected.kind === 'account') {
    const found = findAccountInGroup(selected.platformKey, selected.groupIndex, selected.id)
    if (!found) {
      clearEntityClipboard()
      emit('notify', '这个账号已经不在当前方案里。')
      return
    }
    if (!found.platform.active) {
      emit('notify', '请先点开这个方案再移除账号。')
      return
    }
    emit('remove-account', { accountID: selected.id, assignmentIndex: selected.groupIndex })
    emit('notify', `已从分组移除账号 ${accountLabel(found.account, found.platform)}（待确认）`)
    clearEntityClipboard()
    return
  }
  const found = findMemberInGroup(selected.platformKey, selected.groupIndex, selected.id)
  if (!found) {
    clearEntityClipboard()
    emit('notify', '这个成员已经不在当前方案里。')
    return
  }
  if (!found.platform.active) {
    emit('notify', '请先点开这个方案再移出成员。')
    return
  }
  emit('remove-member', selected.id)
  activeTab.value = 'removed'
  emit('notify', `已从分组移出成员 ${found.member.name || found.member.email}（待确认）`)
  clearEntityClipboard()
}

function handleTreeKeydown(event: KeyboardEvent) {
  const target = event.target as HTMLElement | null
  if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT' || target.isContentEditable)) return
  if (event.defaultPrevented) return
  if (draggingAccountID.value !== null || draggingUserID.value !== null) return
  if ((event.key === 'Delete' || event.key === 'Backspace') && !event.metaKey && !event.ctrlKey && !event.altKey && !event.shiftKey) {
    if (!selectedEntity.value) return
    event.preventDefault()
    removeSelectedEntity()
    return
  }
  if (!event.metaKey && !event.ctrlKey) return
  if (event.altKey || event.shiftKey) return
  if (event.repeat) return
  const key = event.key.toLowerCase()
  const isCopy = key === 'c' || event.code === 'KeyC'
  const isCut = key === 'x' || event.code === 'KeyX'
  const isPaste = key === 'v' || event.code === 'KeyV'
  if (isCopy) {
    if (!selectedEntity.value) return
    event.preventDefault()
    copySelectedEntity('copy')
    return
  }
  if (isCut) {
    if (!selectedEntity.value) return
    event.preventDefault()
    copySelectedEntity('cut')
    return
  }
  if (isPaste) {
    if (!entityClipboard.value) return
    event.preventDefault()
    pasteEntityClipboard()
  }
}

let lastActiveGroupKey: string | null = null
watch([selectedGroupKey, () => props.activeMappingId, () => props.reviewLocked], () => {
  const activeKey = props.activeMappingId ?? 'new'
  if (selectedGroupKey.value?.startsWith(`${activeKey}:`)) lastActiveGroupKey = selectedGroupKey.value
  editingGroup.value = null
})

watch(() => props.planLoading, (loading) => {
  if (loading || !pendingPlatformKey.value) return
  const activeKey = props.activeMappingId ?? (props.plan ? 'new' : null)
  if (String(props.inspectedMappingId) !== pendingPlatformKey.value) {
    selectedGroupKey.value = activeKey === null ? null
      : lastActiveGroupKey?.startsWith(`${activeKey}:`) ? lastActiveGroupKey : `${activeKey}:0`
  }
  pendingExpandIndex.value = null
  pendingPlatformKey.value = null
})

watch(() => props.activeMappingId, () => {
  const platformKey = props.activeMappingId ? String(props.activeMappingId) : null
  const groupIndex = pendingPlatformKey.value === platformKey ? pendingExpandIndex.value ?? 0 : 0
  if (platformKey) {
    const key = `${platformKey}:${groupIndex}`
    const hasActiveExpansion = Array.from(expandedGroups.value).some((item) => item.startsWith(`${platformKey}:`))
    if (pendingExpandIndex.value !== null || !hasActiveExpansion) {
      const next = new Set(expandedGroups.value)
      next.add(key)
      expandedGroups.value = next
    }
    selectedGroupKey.value = key
  } else {
    selectedGroupKey.value = null
  }
  pendingExpandIndex.value = null
  pendingPlatformKey.value = null
  activeTab.value = 'unassigned'
})

watch(() => props.plan, (plan) => {
  if (plan && !props.activeMappingId) {
    const next = new Set(expandedGroups.value)
    next.add('new:0')
    expandedGroups.value = next
    selectedGroupKey.value = 'new:0'
  }
}, { immediate: true })

watch(() => props.mappings, (list) => {
  if (expansionInitialized.value || !list.length) return
  expansionInitialized.value = true
  const active = list.find((mapping) => mapping.id === props.activeMappingId)
  if (!active) return
  expandedGroups.value = new Set([`${active.id}:0`])
}, { immediate: true, deep: false })

function startDrag(event: DragEvent, userID: number, sourceKey: string | null = null, sourceMappingID: number | null = null, sourceName = '') {
  if (!event.dataTransfer) return
  event.dataTransfer.effectAllowed = 'move'
  event.dataTransfer.setData('text/plain', `user:${userID}`)
  draggingUserID.value = userID
  draggingUserSourceKey.value = sourceKey
  draggingUserSourceMappingID.value = sourceMappingID
  draggingUserSourceName.value = sourceName
  const sourceParts = sourceKey?.split(':') ?? []
  draggingUserSourceIndex.value = sourceParts.length > 1 ? Number(sourceParts[1]) : null
  dragCopyLatched.value = dragMode.value === 'copy'
  dragCopy.value = dragCopyLatched.value
  // Warm the source mapping so a same-mapping drop does not wait for a first read.
  const sourceMapping = sourceMappingID !== null && sourceMappingID !== props.activeMappingId
    ? props.mappings.find((mapping) => mapping.id === sourceMappingID)
    : undefined
  if (sourceMapping) emit('preload-mapping', sourceMapping)
}

function startAccountDrag(event: DragEvent, accountID: number, sourceKey: string, sourceIndex: number) {
  if (!event.dataTransfer) return
  event.dataTransfer.effectAllowed = 'copyMove'
  event.dataTransfer.setData('text/plain', `account:${accountID}`)
  draggingAccountID.value = accountID
  draggingAccountSourceKey.value = sourceKey
  draggingAccountSourceIndex.value = sourceIndex
  dragCopyLatched.value = dragMode.value === 'copy'
  dragCopy.value = dragCopyLatched.value
}

function startPendingTransferDrag(event: DragEvent, transfer: PendingMemberTransfer) {
  if (!event.dataTransfer) return
  event.dataTransfer.effectAllowed = 'move'
  event.dataTransfer.setData('text/plain', `user:${transfer.userID}`)
  draggingPendingTransferID.value = transfer.id
  draggingUserID.value = transfer.userID
  draggingUserSourceMappingID.value = transfer.sourceMappingID
  draggingUserSourceIndex.value = transfer.sourceGroupIndex
  draggingUserSourceName.value = transfer.userName
  draggingUserSourceKey.value = null
  dragCopyLatched.value = transfer.mode === 'copy'
  dragCopy.value = dragCopyLatched.value
}

function startPendingAccountDrag(event: DragEvent, platform: TreePlatform, group: TreeGroup, account: RelayPlanningAccount) {
  if (!event.dataTransfer) return
  event.dataTransfer.effectAllowed = 'copyMove'
  event.dataTransfer.setData('text/plain', `account:${account.id}`)
  pendingAccountDrag.value = {
    account,
    sourceMappingID: platform.mapping?.id ?? 0,
    sourceGroupIndex: group.index,
    transferID: null,
  }
  draggingAccountID.value = account.id
  draggingAccountSourceKey.value = groupKey(platform, group)
  draggingAccountSourceIndex.value = group.index
  dragCopyLatched.value = dragMode.value === 'copy'
  dragCopy.value = dragCopyLatched.value
}

function startPendingAccountTransferDrag(event: DragEvent, transfer: PendingAccountTransfer) {
  if (!event.dataTransfer) return
  event.dataTransfer.effectAllowed = 'copyMove'
  event.dataTransfer.setData('text/plain', `account:${transfer.accountID}`)
  pendingAccountDrag.value = {
    account: transfer.account,
    sourceMappingID: transfer.mappingID,
    sourceGroupIndex: transfer.sourceGroupIndex,
    transferID: transfer.id,
  }
  draggingAccountID.value = transfer.accountID
  draggingAccountSourceKey.value = null
  draggingAccountSourceIndex.value = null
  dragCopyLatched.value = transfer.mode === 'copy'
  dragCopy.value = dragCopyLatched.value
}

function pendingAccountDrop(platform: TreePlatform, group: TreeGroup): { valid: boolean; cancel?: boolean; message: string; tone: string; textTone: string } | null {
  const drag = pendingAccountDrag.value
  if (!drag) return null
  const invalid = (message: string) => ({ valid: false, message, tone: 'border-red-300 bg-red-50/70', textTone: 'text-red-700' })
  const targetMapping = platform.mapping
  if (!targetMapping) return invalid('新方案暂不支持账号转移')
  if (targetMapping.id !== drag.sourceMappingID) return invalid('账号暂不支持跨方案拖拽')
  const transfer = drag.transferID ? props.pendingAccountTransfers?.find((item) => item.id === drag.transferID) ?? null : null
  const mode = transfer?.mode ?? (dragCopy.value ? 'copy' : 'move')
  const valid = (message: string, cancel = false) => ({
    valid: true,
    cancel,
    message,
    tone: mode === 'copy' ? 'border-amber-400 bg-amber-50/80' : 'border-emerald-400 bg-emerald-50/80',
    textTone: mode === 'copy' ? 'text-amber-800' : 'text-emerald-800',
  })
  if (transfer) {
    if (group.index === transfer.targetGroupIndex) return invalid('已经在这个分组里了')
    if (group.index === transfer.sourceGroupIndex) {
      return valid(mode === 'copy' ? '取消复制，回到原组' : '移回原组，取消待应用', true)
    }
  } else if (group.index === drag.sourceGroupIndex) {
    return invalid('已经在这个分组里了')
  }
  if (mappingPlanLocked(targetMapping)) return invalid('当前方案已锁定，暂不能调整')
  if (platform.active && props.reviewLocked) return invalid('当前方案已锁定，暂不能调整')
  if (group.accounts.some((account) => account.id === drag.account.id && account.pendingAccountTransfer?.id !== transfer?.id)) {
    return invalid('该组已有这个账号')
  }
  if (props.pendingAccountTransfers?.some((item) => item.id !== transfer?.id && item.accountID === drag.account.id && item.targetGroupIndex === group.index)) {
    return invalid('该账号已有待应用到目标组的改动')
  }
  return valid(mode === 'copy' ? '复制至该组（待应用）' : '移动至该组（待应用）')
}

function draggingPendingTransfer(): PendingMemberTransfer | null {
  return props.pendingTransfers?.find((transfer) => transfer.id === draggingPendingTransferID.value) ?? null
}

function pendingTransferDrop(platform: TreePlatform, group: TreeGroup): { valid: boolean; cancel?: boolean; message: string; tone: string; textTone: string } | null {
  const transfer = draggingPendingTransfer()
  if (!transfer) return null
  const invalid = (message: string) => ({ valid: false, message, tone: 'border-red-300 bg-red-50/70', textTone: 'text-red-700' })
  const valid = (message: string, cancel = false) => ({
    valid: true,
    cancel,
    message,
    tone: transfer.mode === 'copy' ? 'border-amber-400 bg-amber-50/80' : 'border-emerald-400 bg-emerald-50/80',
    textTone: transfer.mode === 'copy' ? 'text-amber-800' : 'text-emerald-800',
  })
  const targetMapping = platform.mapping
  if (!targetMapping) return invalid('新方案暂不支持成员转移')
  if (targetMapping.id === transfer.targetMappingID && group.index === transfer.targetGroupIndex) return invalid('已经在这个分组里了')
  if (targetMapping.id === transfer.sourceMappingID && group.index === transfer.sourceGroupIndex) {
    return valid(transfer.mode === 'copy' ? '取消复制，回到原组' : '移回原组，取消待应用', true)
  }
  const sourceMapping = props.mappings.find((mapping) => mapping.id === transfer.sourceMappingID)
  if (!sourceMapping) return invalid('找不到源方案')
  if (targetMapping.id === sourceMapping.id) return invalid('同一方案内请直接拖动原成员')
  if (sourceMapping.provider_id !== targetMapping.provider_id || sourceMapping.platform !== targetMapping.platform) {
    return invalid('只能在同 Provider、同平台的方案之间转移')
  }
  if (mappingPlanLocked(targetMapping) || mappingPlanLocked(sourceMapping)) return invalid('源方案或目标方案已锁定')
  if (platform.active && props.reviewLocked) return invalid('当前方案已锁定')
  const targetAssignments = targetMapping.id === props.activeMappingId && props.plan
    ? Object.fromEntries(props.plan.assignments.flatMap((assignment) => (assignment.user_ids ?? []).map((id) => [String(id), Number(assignment.target_group_id || 0)])))
    : (targetMapping.member_assignments ?? {})
  if (Object.keys(targetAssignments).some((rawID) => Number(rawID) === transfer.userID)) return invalid('该成员已经在目标方案里')
  if (props.pendingTransfers?.some((item) => item.id !== transfer.id && item.userID === transfer.userID && item.targetMappingID === targetMapping.id)) {
    return invalid('该成员已有待应用到目标方案的改动')
  }
  if (group.members.some((member) => member.id === transfer.userID && !member.pendingTransfer)) return invalid('该组已有这个成员')
  return valid(transfer.mode === 'copy' ? '复制到该组（待应用）' : '移动到该组（待应用）')
}

function leaveGroup(event: DragEvent, platform: TreePlatform, group: TreeGroup) {
  const current = event.currentTarget as HTMLElement | null
  const next = event.relatedTarget as Node | null
  if (current && next && current.contains(next)) return
  if (dragOverGroup.value === groupKey(platform, group)) dragOverGroup.value = null
  if (dragExpandKey.value === selectionKey(platform, group)) clearDragExpandTimer()
}

function memberTransferBlockReason(platform: TreePlatform, group: TreeGroup, userID: number, sourceMappingID: number | null): string | null {
  const targetMapping = platform.mapping
  if (!targetMapping) return '新方案暂不支持跨方案拖入成员'
  if (sourceMappingID === null) return '请先打开源方案'
  const sourceMapping = props.mappings.find((mapping) => mapping.id === sourceMappingID)
  if (!sourceMapping) return '找不到源方案'
  if (targetMapping.id === sourceMapping.id) return '同一方案内请直接拖动成员'
  if (sourceMapping.provider_id !== targetMapping.provider_id || sourceMapping.platform !== targetMapping.platform) return '只能在同 Provider、同平台的方案之间转移'
  if (mappingPlanLocked(targetMapping) || mappingPlanLocked(sourceMapping)) return '源方案或目标方案已锁定'
  if (platform.active && props.reviewLocked) return '当前方案已锁定，暂不能调整'
  const targetAssignments = targetMapping.id === props.activeMappingId && props.plan
    ? Object.fromEntries(props.plan.assignments.flatMap((assignment) => (assignment.user_ids ?? []).map((id) => [String(id), Number(assignment.target_group_id || 0)])))
    : (targetMapping.member_assignments ?? {})
  if (Object.keys(targetAssignments).some((rawID) => Number(rawID) === userID)) return '该成员已经在目标方案里'
  if (props.pendingTransfers?.some((item) => item.userID === userID && item.targetMappingID === targetMapping.id)) return '该成员已有待应用到目标方案的改动'
  if (group.members.some((member) => member.id === userID && !member.pendingTransfer)) return '该组已有这个成员'
  return null
}

const redTone = { tone: 'border-red-300 bg-red-50/70', textTone: 'text-red-700' }

// A member dragged inside a mapping that is not the open plan. The plan is only
// read while hovering and installed when the member lands on a ready frame.
function isUnloadedSameMappingMemberDrag(platform: TreePlatform): boolean {
  const mappingID = platform.mapping?.id ?? null
  return !platform.active
    && mappingID !== null
    && draggingUserID.value !== null
    && draggingUserSourceKey.value !== null
    && draggingPendingTransferID.value === null
    && draggingUserSourceMappingID.value === mappingID
}

function failedLoadText(state: MappingLoadState): string {
  return `方案加载失败：${state.message || '未知错误'}。移出后再移入，或在此松手重试`
}

interface DropHint {
  text: string
  tone: string
  textTone: string
  loading?: boolean
}

function unloadedMemberDrop(platform: TreePlatform, group: TreeGroup): DropHint & { ready: boolean } {
  const state = platform.mapping ? props.mappingLoadStates?.[platform.mapping.id] : undefined
  const red = (text: string) => ({ ready: false, text, ...redTone })
  if (!state || state.status === 'loading') return { ...red('正在加载方案…'), loading: true }
  if (state.status === 'failed') return red(failedLoadText(state))
  if (state.status === 'blocked') return red(state.message || '这个方案暂时不能打开')
  if (props.activeDraftDirty) return red('当前方案有未应用改动，先应用或撤销后再操作其他方案')
  if (dragCopy.value) return red('同一方案内只能移动；拖到其他方案可复制')
  if (group.members.some((member) => member.id === draggingUserID.value)) return red('该组已有这个成员')
  return { ready: true, text: '移动至该组', tone: 'border-emerald-400 bg-emerald-50/80', textTone: 'text-emerald-800' }
}

function dropHint(platform: TreePlatform, group: TreeGroup): DropHint | null {
  if (dragOverGroup.value !== groupKey(platform, group)) return null
  if (!draggingAccountID.value && !draggingUserID.value) return null
  if (props.draftBusyText) return { text: props.draftBusyText, ...redTone }
  const pendingDrop = pendingTransferDrop(platform, group)
  if (pendingDrop) return { text: pendingDrop.message, tone: pendingDrop.tone, textTone: pendingDrop.textTone }
  const pendingAccount = pendingAccountDrop(platform, group)
  if (pendingAccount) return { text: pendingAccount.message, tone: pendingAccount.tone, textTone: pendingAccount.textTone }
  const draggingMember = draggingUserID.value !== null
  const sourceMappingID = draggingUserSourceMappingID.value
  const targetMappingID = platform.mapping?.id ?? null

  // Cross-scheme member drops become pending local transfers. The drag-mode
  // switch above the tree decides move vs copy; nothing is written until the
  // final "apply changes" step.
  if (draggingMember && sourceMappingID !== null && targetMappingID !== null && targetMappingID !== sourceMappingID) {
    if (platform.active && props.reviewLocked) {
      return { text: '当前方案已锁定，暂不能调整', tone: 'border-red-300 bg-red-50/70', textTone: 'text-red-700' }
    }
    const reason = memberTransferBlockReason(platform, group, draggingUserID.value ?? 0, sourceMappingID)
    if (reason) return { text: reason, tone: 'border-red-300 bg-red-50/70', textTone: 'text-red-700' }
    if (dragCopy.value) {
      return { text: '复制到其他方案（待应用）', tone: 'border-amber-400 bg-amber-50/80', textTone: 'text-amber-800' }
    }
    return { text: '移动到其他方案（待应用）', tone: 'border-emerald-400 bg-emerald-50/80', textTone: 'text-emerald-800' }
  }
  if (draggingMember && sourceMappingID !== null && targetMappingID === null) {
    return { text: '新方案暂不支持从其他方案拖入成员', tone: 'border-red-300 bg-red-50/70', textTone: 'text-red-700' }
  }
  if (draggingMember && sourceMappingID === null && draggingUserSourceKey.value !== null && platform.mapping) {
    return { text: '新方案成员暂不支持跨方案拖入已有方案', tone: 'border-red-300 bg-red-50/70', textTone: 'text-red-700' }
  }
  if (draggingMember && isUnloadedSameMappingMemberDrag(platform)) {
    return unloadedMemberDrop(platform, group)
  }
  if (!platform.active) {
    if (draggingMember) {
      if (sourceMappingID !== null && targetMappingID === sourceMappingID) {
        return { text: '请先点分组加载后再移动成员', tone: 'border-red-300 bg-red-50/70', textTone: 'text-red-700' }
      }
      return { text: '请先点分组加载后再添加成员', tone: 'border-red-300 bg-red-50/70', textTone: 'text-red-700' }
    }
    return { text: '账号暂不支持跨方案拖拽', tone: 'border-red-300 bg-red-50/70', textTone: 'text-red-700' }
  }
  if (props.reviewLocked) return { text: '当前方案已锁定，暂不能调整', tone: 'border-red-300 bg-red-50/70', textTone: 'text-red-700' }
  const copy = dragCopy.value
  if (draggingAccountID.value) {
    if (group.accounts.some((account) => account.id === draggingAccountID.value)) {
      return { text: '该组已有这个账号', tone: 'border-red-300 bg-red-50/70', textTone: 'text-red-700' }
    }
    if (copy) return { text: '复制至该组', tone: 'border-amber-400 bg-amber-50/80', textTone: 'text-amber-800' }
    return { text: '移动至该组', tone: 'border-emerald-400 bg-emerald-50/80', textTone: 'text-emerald-800' }
  }
  if (copy) return { text: '同一方案内只能移动；拖到其他方案可复制', tone: 'border-red-300 bg-red-50/70', textTone: 'text-red-700' }
  if (group.members.some((member) => member.id === draggingUserID.value)) {
    return { text: '该组已有这个成员', tone: 'border-red-300 bg-red-50/70', textTone: 'text-red-700' }
  }
  return { text: '移动至该组', tone: 'border-emerald-400 bg-emerald-50/80', textTone: 'text-emerald-800' }
}

function updateDragCopy() {
  if (draggingPendingTransferID.value) return
  dragCopyLatched.value = dragMode.value === 'copy'
  dragCopy.value = dragCopyLatched.value
}
function clearDragExpandTimer() {
  if (dragExpandTimer.value !== null) {
    window.clearTimeout(dragExpandTimer.value)
    dragExpandTimer.value = null
  }
  dragExpandKey.value = null
}

function scheduleGroupExpand(platform: TreePlatform, group: TreeGroup) {
  if (!draggingUserID.value && !draggingAccountID.value) return
  if (isExpanded(platform, group)) return
  const key = selectionKey(platform, group)
  if (dragExpandKey.value === key) return
  clearDragExpandTimer()
  dragExpandKey.value = key
  dragExpandTimer.value = window.setTimeout(() => {
    dragExpandTimer.value = null
    dragExpandKey.value = null
    if (!draggingUserID.value && !draggingAccountID.value) return
    if (dragOverGroup.value !== groupKey(platform, group)) return
    expandGroup(platform, group)
  }, 350)
}

// Start reading a mapping the dragged member could move inside. A read that
// was discarded (refresh, failure retried on drop) restarts on the next hover.
function preloadUnderDrag(platform: TreePlatform) {
  if (!isUnloadedSameMappingMemberDrag(platform) || !platform.mapping) return
  if (props.mappingLoadStates?.[platform.mapping.id] === undefined) emit('preload-mapping', platform.mapping)
}

function overGroup(platform: TreePlatform, group: TreeGroup) {
  dragOverGroup.value = groupKey(platform, group)
  updateDragCopy()
  preloadUnderDrag(platform)
}

function enterGroup(event: DragEvent, platform: TreePlatform, group: TreeGroup) {
  // dragenter also fires when the pointer crosses child elements of the same
  // group. Only a fresh entry counts as a retry.
  const reentered = dragOverGroup.value !== groupKey(platform, group)
  dragOverGroup.value = groupKey(platform, group)
  updateDragCopy()
  if (reentered && isUnloadedSameMappingMemberDrag(platform) && platform.mapping) {
    const status = props.mappingLoadStates?.[platform.mapping.id]?.status
    // Entering again after a failure is the retry.
    if (status !== 'loading' && status !== 'ready') emit('preload-mapping', platform.mapping)
  }
  const canAcceptDrag = platform.active || isCrossSchemeMemberTarget(platform)
  if (canAcceptDrag) scheduleGroupExpand(platform, group)
}

function clearDragState() {
  clearDragExpandTimer()
  dragOverGroup.value = null
  draggingUserID.value = null
  draggingUserSourceKey.value = null
  draggingAccountID.value = null
  draggingAccountSourceKey.value = null
  draggingAccountSourceIndex.value = null
  draggingUserSourceMappingID.value = null
  draggingUserSourceName.value = ''
  draggingUserSourceIndex.value = null
  draggingPendingTransferID.value = null
  pendingAccountDrag.value = null
  dragCopy.value = false
  dragCopyLatched.value = false
}

function dropOnGroup(event: DragEvent, platform: TreePlatform, group: TreeGroup) {
  event.preventDefault()
  dragOverGroup.value = null
  const copy = dragCopy.value
  const raw = event.dataTransfer?.getData('text/plain') || ''
  const [kind, rawID] = raw.split(':')
  const targetID = Number(rawID)
  if (!targetID) {
    clearDragState()
    return
  }
  if (props.draftBusyText) {
    emit('notify', props.draftBusyText)
    clearDragState()
    return
  }
  if (draggingPendingTransferID.value) {
    const pendingDrop = pendingTransferDrop(platform, group)
    const transfer = draggingPendingTransfer()
    if (!pendingDrop || !transfer) {
      clearDragState()
      return
    }
    if (!pendingDrop.valid) {
      emit('notify', pendingDrop.message)
      clearDragState()
      return
    }
    if (pendingDrop.cancel) {
      emit('retarget-member-transfer', { id: transfer.id, cancel: true })
      clearDragState()
      return
    }
    if (!platform.mapping || group.targetGroupID === undefined) {
      emit('notify', '目标分组不存在或不支持转移。')
      clearDragState()
      return
    }
    expandGroup(platform, group)
    const targetInfo = mappingGroupInfo(platform.mapping.id, group.index)
    emit('retarget-member-transfer', {
      id: transfer.id,
      targetMappingID: platform.mapping.id,
      targetMappingName: targetInfo.mappingName,
      targetGroupIndex: group.index,
      targetGroupID: Number(group.targetGroupID),
      targetGroupName: targetInfo.groupName,
    })
    clearDragState()
    return
  }
  if (pendingAccountDrag.value) {
    const drag = pendingAccountDrag.value
    const pendingAccount = pendingAccountDrop(platform, group)
    const transfer = drag.transferID ? props.pendingAccountTransfers?.find((item) => item.id === drag.transferID) ?? null : null
    if (!pendingAccount) {
      clearDragState()
      return
    }
    if (!pendingAccount.valid) {
      emit('notify', pendingAccount.message)
      clearDragState()
      return
    }
    if (pendingAccount.cancel && transfer) {
      emit('retarget-account-transfer', { id: transfer.id, cancel: true })
      clearDragState()
      return
    }
    const targetMapping = platform.mapping
    if (!targetMapping || group.targetGroupID === undefined) {
      emit('notify', '目标分组不存在或不支持转移。')
      clearDragState()
      return
    }
    if (transfer) {
      emit('retarget-account-transfer', {
        id: transfer.id,
        targetGroupIndex: group.index,
        targetGroupID: Number(group.targetGroupID),
        targetGroupName: mappingGroupInfo(targetMapping.id, group.index).groupName,
      })
    } else {
      const sourceInfo = mappingGroupInfo(drag.sourceMappingID, drag.sourceGroupIndex)
      const targetInfo = mappingGroupInfo(targetMapping.id, group.index)
      emit('transfer-account', {
        mode: dragCopy.value ? 'copy' : 'move',
        accountID: drag.account.id,
        accountName: accountLabel(drag.account, platform),
        account: drag.account,
        mappingID: targetMapping.id,
        mappingName: targetInfo.mappingName,
        sourceGroupIndex: drag.sourceGroupIndex,
        sourceGroupName: sourceInfo.groupName,
        targetGroupIndex: group.index,
        targetGroupID: Number(group.targetGroupID),
        targetGroupName: targetInfo.groupName,
      })
    }
    expandGroup(platform, group)
    clearDragState()
    return
  }
  const draggingMember = kind === 'user' && draggingUserID.value !== null
  const sourceMappingID = draggingUserSourceMappingID.value
  const targetMappingID = platform.mapping?.id ?? null
  const targetGroupID = group.targetGroupID

  // Cross-scheme member drops are staged locally and applied with the final
  // confirmation. No target plan has to be loaded and no copy dialog opens.
  if (draggingMember && sourceMappingID !== null && targetMappingID !== null && targetMappingID !== sourceMappingID) {
    if (platform.active && props.reviewLocked) {
      emit('notify', '当前方案已锁定，暂时不能调整成员或账号。')
      clearDragState()
      return
    }
    if (!platform.mapping || targetGroupID === undefined) {
      emit('notify', '目标分组不存在或不支持跨方案转移。')
      clearDragState()
      return
    }
    const transferBlock = memberTransferBlockReason(platform, group, targetID, sourceMappingID)
    if (transferBlock) {
      emit('notify', transferBlock)
      clearDragState()
      return
    }
    expandGroup(platform, group)
    emitMemberTransfer(
      targetID,
      copy ? 'copy' : 'move',
      sourceMappingID,
      draggingUserSourceIndex.value,
      platform,
      group,
      draggingUserSourceName.value,
    )
    clearDragState()
    return
  }
  if (draggingMember && sourceMappingID !== null && targetMappingID === null) {
    emit('notify', '新方案暂不支持从其他方案拖入成员。')
    clearDragState()
    return
  }
  if (draggingMember && sourceMappingID === null && draggingUserSourceKey.value !== null && platform.mapping) {
    emit('notify', '新方案成员暂不支持跨方案拖入已有方案。')
    clearDragState()
    return
  }
  if (draggingMember && isUnloadedSameMappingMemberDrag(platform) && platform.mapping) {
    const state = props.mappingLoadStates?.[platform.mapping.id]
    const drop = unloadedMemberDrop(platform, group)
    if (!drop.ready) {
      if (!state || state.status === 'loading') emit('notify', '方案还在加载，变绿后再放下')
      else if (state.status === 'failed') {
        emit('notify', `${failedLoadText(state)}。已重新开始加载，变绿后再放下`)
        emit('preload-mapping', platform.mapping)
      } else emit('notify', drop.text)
      clearDragState()
      return
    }
    if (targetGroupID === undefined) {
      emit('notify', '目标分组不存在，请刷新后重试。')
      clearDragState()
      return
    }
    expandGroup(platform, group)
    emit('drop-member-unloaded', { mappingID: platform.mapping.id, userID: targetID, targetGroupID: Number(targetGroupID) })
    clearDragState()
    return
  }
  if (!platform.active) {
    if (draggingMember) {
      emit('notify', sourceMappingID !== null && targetMappingID === sourceMappingID
        ? '请先点开这个分组所在方案加载后再移动成员。'
        : '请先点分组加载后再添加成员。')
    } else {
      emit('notify', '账号暂不支持跨方案拖拽。')
    }
    clearDragState()
    return
  }
  if (props.reviewLocked) {
    emit('notify', '当前方案已锁定，暂时不能调整成员或账号。')
    clearDragState()
    return
  }
  selectedGroupKey.value = `${groupKey(platform, group).split(':').slice(0, 2).join(':')}`
  expandGroup(platform, group)
  if (kind === 'account') {
    emit('drop-account', {
      accountID: targetID,
      assignmentIndex: group.index,
      sourceAssignmentIndex: draggingAccountSourceIndex.value ?? undefined,
      copy,
    })
    clearDragState()
    return
  }
  emit('drop-member', {
    userID: targetID,
    assignmentIndex: group.index,
    copy,
  })
  clearDragState()
}

function dropOnRemoved(event: DragEvent) {
  event.preventDefault()
  if (pendingAccountDrag.value) {
    if (pendingAccountDrag.value.transferID) {
      emit('retarget-account-transfer', { id: pendingAccountDrag.value.transferID, cancel: true })
    } else {
      emit('notify', '不能把账号拖到「待移出」。')
    }
    clearDragState()
    return
  }
  if (draggingPendingTransferID.value) {
    emit('retarget-member-transfer', { id: draggingPendingTransferID.value, cancel: true })
    clearDragState()
    return
  }
  const raw = event.dataTransfer?.getData('text/plain') || ''
  const [kind, rawID] = raw.split(':')
  const userID = Number(rawID)
  if (!userID || kind === 'account') {
    clearDragState()
    return
  }
  const sourceMappingID = draggingUserSourceMappingID.value
  if (draggingUserSourceKey.value !== null && sourceMappingID !== null && sourceMappingID !== props.activeMappingId) {
    emit('notify', '请先点开这个分组所在方案加载后再移出成员。')
    clearDragState()
    return
  }
  emit('remove-member', userID)
  activeTab.value = 'removed'
  clearDragState()
}

function startUnassignedDrag(event: DragEvent, userID: number) {
  startDrag(event, userID)
}

function setRemovalSource(userID: number, value: string) {
  emit('set-removal-source', userID, Number(value || 0))
}

function reviewLockedMessage() {
  emit('notify', '当前方案有待继续的操作，成员调整已锁定；请先处理未完成的操作。')
}
</script>

<template>
  <section ref="treeRoot" tabindex="-1" class="min-w-0 outline-none" data-testid="relay-tree-workbench" @keydown="handleTreeKeydown">
    <Teleport :to="toolsHost ?? 'body'" :disabled="!toolsHost">
      <div class="rounded-lg border border-slate-200 bg-white p-3 shadow-sm">
        <RelayTreeMemberSearch ref="memberSearch" :members="searchMembers" @locate="locateMember" @profile="resolveProfile" />
      </div>
    </Teleport>
    <div class="sticky top-0 z-20 mb-2 flex flex-wrap items-center gap-2 bg-slate-50 py-1.5 md:-top-6 lg:-top-8" data-testid="tree-drag-toolbar">
      <span class="text-xs font-medium text-slate-600">拖拽</span>
      <div role="group" aria-label="拖拽方式" class="flex gap-0.5 rounded-md bg-slate-200/80 p-0.5 text-xs" data-testid="tree-drag-mode">
        <button type="button" class="rounded px-3 py-1" :aria-pressed="dragMode === 'move'" :class="dragMode === 'move' ? 'bg-white font-semibold text-emerald-700 shadow-sm' : 'text-slate-600'" @click.stop="dragMode = 'move'">移动</button>
        <button type="button" class="rounded px-3 py-1" :aria-pressed="dragMode === 'copy'" :class="dragMode === 'copy' ? 'bg-white font-semibold text-amber-700 shadow-sm' : 'text-slate-600'" @click.stop="dragMode = 'copy'">复制</button>
      </div>
      <button v-if="canUndo" type="button" class="rounded border border-slate-200 bg-white px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100" data-testid="tree-undo" @click="emit('undo')">撤销</button>
      <div class="ml-auto flex items-center"><slot name="refresh" /></div>
    </div>
    <div v-if="entityClipboard" class="flex flex-wrap items-center gap-x-2 gap-y-1 border-b border-blue-100 bg-blue-50 px-4 py-1.5 text-[10px] text-blue-700" data-testid="tree-clipboard-hint">
      <span class="font-medium">已{{ entityClipboard.mode === 'copy' ? '复制' : '剪切' }}{{ entityKindLabel(entityClipboard.kind) }} {{ entityClipboard.name }}</span>
      <span class="text-blue-600/80">选择分组后按 {{ copyKey }}V {{ entityClipboard.mode === 'copy' ? '复制' : '移动' }}</span>
      <span v-if="entityClipboard.kind === 'member' && entityClipboard.mode === 'copy'" class="text-amber-600">成员复制仅支持其他方案</span>
      <button type="button" class="ml-auto rounded px-1 text-blue-500 hover:bg-blue-100" @click="clearEntityClipboard">取消</button>
    </div>
    <div v-else-if="selectedEntity" class="flex flex-wrap items-center gap-x-2 gap-y-1 border-b border-slate-100 bg-slate-50 px-4 py-1.5 text-[10px] text-slate-500" data-testid="tree-selection-hint">
      <span class="font-medium text-slate-700">已选{{ entityKindLabel(selectedEntity.kind) }} {{ selectedEntity.name }}</span>
      <span>{{ copyKey }}C 复制 · {{ copyKey }}X 剪切 · Delete 移除；再选目标分组按 {{ copyKey }}V</span>
      <button type="button" class="ml-auto rounded px-1 text-slate-400 hover:bg-slate-100" @click="clearEntityClipboard">取消</button>
    </div>

    <div v-if="loading" class="px-4 py-10 text-center text-sm text-slate-400">加载中…</div>
    <div v-else-if="!departments.length" class="px-4 py-10 text-center text-sm text-slate-400">
      还没有分组方案。点「新建方案」开始。
    </div>

    <div v-else class="space-y-3">
      <div v-for="department in departments" :key="department.key" class="space-y-1">
        <div class="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-md px-2 py-1.5 text-[13px] font-semibold text-slate-900">
          <span class="flex h-5 w-5 items-center justify-center rounded bg-blue-100 text-[9px] font-bold text-blue-700">部</span>
          <span class="min-w-0 flex-1 basis-24 truncate" :title="department.name">{{ department.name }}</span>
          <span class="ml-auto shrink-0 whitespace-nowrap text-[11px] font-normal text-slate-500">{{ department.platforms.reduce((sum, platform) => sum + platform.groups.length, 0) }} 组 · {{ department.platforms.reduce((sum, platform) => sum + platform.groups.reduce((total, group) => total + group.members.length, 0), 0) }} 人</span>
          <template v-for="platform in department.platforms" :key="platform.key">
            <button v-if="!hideIssues && platform.mapping?.shared_member_ids?.length" type="button"
              :data-testid="'tree-shared-members-' + platform.key" :aria-expanded="sharedOpen === platform.mapping.id"
              class="inline-flex shrink-0 items-center gap-1 rounded px-1.5 py-1 text-xs font-medium text-slate-600 hover:bg-slate-100 hover:text-blue-700"
              @click="sharedOpen = sharedOpen === platform.mapping.id ? undefined : platform.mapping.id">
              多方案成员 {{ platform.mapping.shared_member_ids.length }}
              <svg aria-hidden="true" width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6"
                :class="{ 'rotate-180': sharedOpen === platform.mapping.id }"><path d="m4 6 4 4 4-4" /></svg>
            </button>
            <button v-if="platform.mapping?.active_operation?.lifecycle === 'interrupted' && !hideIssues"
              type="button" class="tree-repair" :disabled="repairBusy" :data-testid="'tree-recovery-' + platform.key"
              @click.stop="emit('repair', platform.mapping)">查看未完成操作</button>
            <span v-else-if="platform.mapping?.active_operation?.lifecycle === 'blocked_external'" class="shrink-0 text-xs text-amber-800">需人工核对</span>
            <RelayTreeDriftAction v-else-if="platform.mapping && issues.departments.has(platform.mapping.id)"
              :test-id="'tree-department-issue-' + platform.key" :label="'修复' + department.name + '的方案关系漂移'"
              :disabled="repairBusy" @repair="emit('repair', platform.mapping)" />
          </template>
        </div>

        <div v-for="platform in department.platforms" :key="platform.key" class="space-y-1">
          <section v-if="platform.mapping && sharedOpen === platform.mapping.id && sharedRoster.length"
            :data-testid="'tree-shared-details-' + platform.key" class="ml-1 rounded-md border border-slate-200 bg-white px-3 py-2 text-xs">
            <p class="mb-1 text-slate-500">这些成员在多个方案中有分组。多方案分配本身无需修复，续期时会跳过这些成员。</p>
            <ul class="max-h-60 divide-y divide-slate-100 overflow-auto">
              <li v-for="member in sharedRoster" :key="member.id" class="flex items-center justify-between gap-3 py-2">
                <div class="min-w-0 space-y-1 break-words">
                  <div class="font-medium text-slate-800">{{ member.name }}</div>
                  <div v-for="location in member.locations" :key="location.id" class="text-slate-600">{{ location.text }}</div>
                </div>
                <button type="button" class="shrink-0 rounded px-2 py-1 text-blue-700 hover:bg-blue-50 disabled:text-slate-400"
                  :aria-label="'在分组树中定位 ' + member.name" :disabled="!searchMembers.has(member.id)"
                  @click="locateSharedMember(member.id)">定位成员</button>
              </li>
            </ul>
          </section>
          <div class="tree-targets space-y-1 pl-1" :data-active="platform.active ? 'true' : undefined">
            <div
              v-for="group in platform.groups"
              :key="group.index"
              class="relative overflow-hidden rounded-md border bg-slate-50/40"
              :class="dragOverGroup === groupKey(platform, group) && platform.active ? 'border-blue-400 bg-blue-100/70 ring-2 ring-blue-300' : isSelected(platform, group) ? 'border-blue-300 bg-blue-50/50 ring-1 ring-blue-200' : 'border-slate-100'"
              :data-selected="isSelected(platform, group) ? 'true' : undefined"
              :data-drag-over="dragOverGroup === groupKey(platform, group) && platform.active ? 'true' : undefined"
              @click="selectGroup(platform, group)"
              @mouseenter="scheduleHover(platform)"
              @mouseleave="cancelHover"
              :data-testid="`tree-group-${platform.mapping?.id ?? 'new'}-${group.index}`"
              @dragenter.prevent="enterGroup($event, platform, group)"
              @dragover.prevent="overGroup(platform, group)"
              @dragleave="leaveGroup($event, platform, group)"
              @drop="dropOnGroup($event, platform, group)"
            >
              <div class="tree-group-header flex cursor-pointer select-none items-center gap-x-2 gap-y-1.5 px-2 py-1.5" :data-testid="`tree-group-head-${platform.mapping?.id ?? 'new'}-${group.index}`" @click.stop="clickGroupHeader(platform, group)">
                <div class="tree-group-title flex min-w-0 items-center gap-2">
                  <button type="button" class="flex h-5 w-4 shrink-0 items-center justify-center rounded text-[9px] text-slate-400 hover:bg-slate-100 hover:text-slate-600" :aria-label="isExpanded(platform, group) ? '收起分组' : '展开分组'" :data-testid="`tree-group-toggle-${platform.mapping?.id ?? 'new'}-${group.index}`" @click.stop="toggleGroup(platform, group)">{{ isExpanded(platform, group) ? '▼' : '▶' }}</button>
                  <span class="flex h-5 w-5 shrink-0 items-center justify-center rounded bg-emerald-50 text-emerald-700" aria-hidden="true">
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round">
                      <circle cx="9" cy="8" r="3" /><path d="M3 19v-1a6 4 0 0 1 12 0v1m0-14a3 3 0 0 1 0 6m3 3a4 4 0 0 1 3 4v1" />
                    </svg>
                  </span>
                  <template v-if="editingGroup && editingGroup.key === groupKey(platform, group)">
                    <input
                      ref="renameInputs"
                      v-model="editingGroup.name"
                      class="min-w-0 flex-1 rounded border border-blue-300 px-1 py-0.5 text-xs text-slate-800 outline-none"
                      :data-testid="`tree-group-rename-${platform.mapping?.id ?? 'new'}-${group.index}`"
                      @click.stop
                      @keydown.enter.stop.prevent="commitRename(platform, group)"
                      @keydown.esc.stop.prevent="editingGroup = null"
                      @blur="commitRename(platform, group)"
                    />
                  </template>
                  <template v-else>
                    <span class="flex min-w-0 text-xs font-semibold text-slate-800" :title="group.name">
                      <span v-for="(part, index) in groupNameParts(group.name)" :key="index"
                        :class="index === 0 ? 'truncate' : 'tree-group-suffix max-w-[70%] shrink-0 truncate'">{{ part }}</span>
                    </span>
                    <button v-if="canRename(platform, group) && isSelected(platform, group)" type="button" class="shrink-0 rounded px-1 text-[11px] text-blue-600 hover:bg-blue-50" :data-testid="`tree-group-rename-trigger-${platform.mapping?.id ?? 'new'}-${group.index}`" title="重命名" @click.stop="beginRename(platform, group)">✎ 重命名</button>
                  </template>
                </div>
                <div class="tree-group-facts flex shrink-0 flex-wrap items-center gap-2">
                  <span v-if="openingPlan(platform) && pendingExpandIndex === group.index" class="rounded bg-blue-50 px-1.5 py-0.5 text-[10px] text-blue-600">加载中…</span>
                  <span class="whitespace-nowrap rounded bg-white px-1.5 py-0.5 text-[10px] text-slate-500 ring-1 ring-slate-200">{{ group.members.length }} 人</span>
                  <span v-if="group.targetGroupID || group.accountsKnown" class="whitespace-nowrap rounded bg-white px-1.5 py-0.5 text-[10px] text-slate-600 ring-1 ring-slate-200" :data-testid="`tree-group-plan-accounts-${platform.mapping?.id ?? 'new'}-${group.index}`" title="方案账号即 Relay 当前绑定到该分组的账号，包含不可调度账号；已打开的方案还包含尚未确认的改动">
                    {{ group.accountsKnown ? `方案账号 ${group.accounts.length}` : (detailsLoading ? '方案账号 加载中…' : '方案账号 —') }}
                  </span>
                  <span v-if="groupWeekCost(group) !== undefined" class="whitespace-nowrap rounded bg-white px-1.5 py-0.5 text-[10px] text-slate-500 ring-1 ring-slate-200" title="所列成员在该服务商所有平台近 7 个 UTC 日的实付费用合计">近7天 ${{ groupWeekCost(group) }}</span>
                </div>
                <span v-if="issues.unknown.has(platform.key + ':' + group.targetGroupID)"
                  :data-testid="'tree-subscription-unknown-' + platform.key + '-' + group.targetGroupID"
                  class="text-xs text-amber-700" title="部分成员未返回订阅列表，请刷新后核对。">订阅未知</span>
                <RelayTreeDriftAction v-if="platform.mapping && group.targetGroupID && issueCount(platform, group)"
                  class="ml-auto" :disabled="repairBusy" :test-id="'tree-repair-' + platform.key + '-' + group.targetGroupID"
                  :label="'修复' + group.name + '的 ' + issueCount(platform, group) + ' 项关系漂移'"
                  @repair="emit('repair', platform.mapping, { id: group.targetGroupID, name: group.name })" />
              </div>
              <RelayTreeGroupMetrics
                v-if="platform.active"
                :accounts="group.accounts"
                :metrics="metricsProviderId == null || metricsProviderId === plan?.provider_id ? accountMetrics : undefined"
                :health-at="healthAt"
                :generated-at="plan?.generated_at"
                :health="group.targetGroupID && (metricsProviderId == null || metricsProviderId === plan?.provider_id) ? groupHealth?.[group.targetGroupID] : undefined"
                :cost="groupTotalCost(group, platform)"
                :target="plan?.weekly_cost_target"
              />

              <div v-if="isExpanded(platform, group)" class="border-t border-slate-100 bg-white px-2 py-1.5">
                <div v-if="openingPlan(platform)" role="status" class="mb-2 py-1 text-[10px] text-slate-500">方案账号明细加载中…</div>
                <template v-else>
                  <div class="mb-1 flex flex-wrap items-center gap-1.5 text-[10px] font-semibold text-slate-500">
                    <span class="shrink-0 whitespace-nowrap">上游账号 · {{ group.hasPendingAccounts ? '含待应用改动' : '方案账号' }}</span><span class="shrink-0 rounded bg-slate-100 px-1 text-[9px]">{{ group.accountsKnown ? group.accounts.length : (detailsLoading ? '…' : '—') }}</span>
                    <span v-if="!platform.active" class="ml-auto w-full text-right font-normal text-slate-400 sm:w-auto">点击分组加载方案详情</span>
                  </div>
                  <div v-if="group.accountsKnown && group.accounts.length" class="mb-2 space-y-0.5">
                    <div v-for="account in group.accounts" :key="account.id" class="rounded px-1 py-0.5" @click="selectAccount(platform, group, account)">
                      <div class="flex select-none items-center gap-2 rounded px-1 text-[11px] transition-opacity" :class="accountRowClass(platform, group, account)" :draggable="!reviewLocked && (platform.active || Boolean(platform.mapping))" :data-testid="`tree-account-${account.id}`" @dragstart="account.pendingAccountTransfer ? startPendingAccountTransferDrag($event, account.pendingAccountTransfer) : platform.active ? startAccountDrag($event, account.id, groupKey(platform, group), group.index) : startPendingAccountDrag($event, platform, group, account)" @dragend="clearDragState()">
                        <span v-if="!reviewLocked && (platform.active || Boolean(platform.mapping))" class="cursor-grab text-[10px] text-slate-300">⠿</span>
                        <span v-else class="w-2.5"></span>
                        <span class="flex h-4 w-4 items-center justify-center rounded bg-amber-100 text-[8px] font-bold text-amber-700">A</span>
                        <span class="min-w-0 truncate font-medium text-slate-700">{{ accountLabel(account, platform) }}</span>
                        <span v-if="accountIdentityPending(account, platform)" class="shrink-0 rounded bg-slate-100 px-1 text-[9px] text-slate-400">加载中</span>
                        <span class="shrink-0 whitespace-nowrap text-slate-400">{{ account.type }} · {{ account.status }}</span>
                        <span class="ml-auto shrink-0 whitespace-nowrap text-[10px]" :class="account.schedulable ? 'text-emerald-600' : 'text-amber-600'">{{ account.schedulable ? '可调度' : '不可调度' }}</span>
                      </div>
                      <div v-if="metricFor(account.id, platform)" class="ml-6 flex flex-wrap gap-2 text-[9px] text-slate-400" data-testid="tree-account-metrics">
                        <span :title="'并发快照 · ' + (metricFor(account.id, platform)?.capacityAt || '时间未知')">并发 {{ metricFor(account.id, platform)?.current ?? '—' }}/{{ metricFor(account.id, platform)?.max ?? '—' }}</span>
                        <span v-if="metricFor(account.id, platform)?.used7d !== undefined" :title="'巡检时间 · ' + metricFor(account.id, platform)?.quotaAt">7d 余 {{ metricFor(account.id, platform)?.used7d }}%</span>
                        <span v-if="metricFor(account.id, platform)?.used5h !== undefined" :title="'巡检时间 · ' + metricFor(account.id, platform)?.quotaAt">5h 余 {{ metricFor(account.id, platform)?.used5h }}%</span>
                        <span :title="'已核实未过期的重置券 · ' + (metricFor(account.id, platform)?.resetAt || '时间未知')">重置券 {{ metricFor(account.id, platform)?.reset ?? '—' }}</span>
                      </div>
                    </div>
                  </div>
                  <div v-else class="mb-2 flex items-center gap-1.5 text-[10px] text-slate-400">
                    <span v-if="!group.accountsKnown && detailsLoading" class="inline-block h-1.5 w-1.5 animate-pulse rounded-full bg-slate-300"></span>
                    {{ group.accountsKnown ? '还没有账号' : (detailsLoading ? '账号信息加载中…' : '账号信息暂不可用') }}
                  </div>
                </template>

                <div class="mb-1 flex flex-wrap items-center gap-1.5 text-[10px] font-semibold text-slate-500">
                  <span class="shrink-0 whitespace-nowrap">成员</span><span class="shrink-0 rounded bg-slate-100 px-1 text-[9px]">{{ group.members.length }}</span>
                  <span class="ml-auto w-full text-right font-normal text-slate-400 sm:w-auto">{{ platform.active ? '拖动可调整分组，拖到「待移出」可移除成员' : '拖动成员时，等待目标分组变绿再松手' }}</span>
                </div>
                <div v-if="group.members.length" class="space-y-0.5">
                  <div
                    v-for="member in group.members"
                    :key="member.id"
                    class="flex select-none items-center gap-2 rounded px-1 py-1 text-[11px] transition-opacity"
                    :class="memberRowClass(platform, group, member)"
                    :draggable="!reviewLocked && (platform.active || Boolean(platform.mapping))"
                    :data-testid="`tree-member-${member.id}`"
                    :data-tree-member="`${selectionKey(platform, group)}:${member.id}`"
                    :data-search-hit="locatedUserID === member.id ? 'true' : undefined"
                    @dragstart="member.pendingTransfer ? startPendingTransferDrag($event, member.pendingTransfer) : startDrag($event, member.id, groupKey(platform, group), platform.mapping?.id ?? null, member.name)"
                    @dragend="clearDragState()"
                    @click="selectMember(platform, group, member)"
                  >
                    <span v-if="!reviewLocked && (platform.active || Boolean(platform.mapping))" class="cursor-grab text-[10px] text-slate-300" :title="platform.active ? '拖动成员' : '拖到其他方案可复制成员'">⠿</span>
                    <span v-else class="w-2.5"></span>
                    <span class="flex h-4 w-4 items-center justify-center rounded-full bg-indigo-100 text-[8px] font-bold text-indigo-700">{{ member.name.slice(0, 1) }}</span>
                    <span class="font-medium text-slate-700">{{ member.name }}</span>
                    <span v-if="memberIdentityPending(member.id)" class="rounded bg-slate-100 px-1 text-[9px] text-slate-400">加载中</span>
                    <span v-if="member.email && member.email !== member.name" class="truncate text-[9px] text-slate-400">{{ member.email }}</span>
                    <span class="ml-auto text-[9px] text-slate-400" title="该成员在此 Relay 服务商下所有平台近 7 个 UTC 日的实付费用">近7天 {{ member.weekCost !== undefined ? `$${member.weekCost.toFixed(2)}` : (weekUsageLoading ? '加载中…' : '—') }}</span>
                  </div>
                </div>
                <div v-else class="text-[10px] text-slate-400">还没有成员</div>
              </div>
              <div v-if="dropHint(platform, group)" role="status" class="pointer-events-none absolute inset-0 z-10 flex items-center justify-center rounded-md border-2" :class="dropHint(platform, group)!.tone">
                <span class="inline-flex items-center gap-1.5 text-xs font-semibold drop-shadow-sm" :class="dropHint(platform, group)!.textTone">
                  <span v-if="dropHint(platform, group)!.loading" aria-hidden="true" class="h-3.5 w-3.5 animate-spin rounded-full border-2 border-current border-r-transparent motion-reduce:animate-none"></span>
                  {{ dropHint(platform, group)!.text }}
                </span>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>


    <Teleport :to="trayHost ?? 'body'" :disabled="!trayHost">
      <div v-if="activeMapping || plan" data-testid="tree-member-trays" class="rounded-lg bg-slate-50 p-2">
        <div class="flex gap-1">
          <button type="button" class="rounded-t px-2 py-1 text-[11px] font-semibold" :class="activeTab === 'unassigned' ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-500'" @click="activeTab = 'unassigned'">
            未分配 <span class="rounded bg-slate-100 px-1 text-[10px]">{{ unassigned.length }}</span>
          </button>
          <button type="button" @dragover.prevent @drop="dropOnRemoved" class="rounded-t px-2 py-1 text-[11px] font-semibold" :class="activeTab === 'removed' ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-500'" @click="activeTab = 'removed'">
            待移出 <span class="rounded bg-slate-100 px-1 text-[10px]">{{ removedMembers.length }}</span>
          </button>
          <button type="button" class="rounded-t px-2 py-1 text-[11px] font-semibold" :class="activeTab === 'unmanaged' ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-500'" @click="activeTab = 'unmanaged'">
            未纳管 <span class="rounded bg-slate-100 px-1 text-[10px]">{{ unmanagedMembers.length }}</span>
          </button>
        </div>

        <div class="max-h-44 overflow-y-auto rounded-b border border-slate-100 bg-white p-2">
          <div v-if="activeTab === 'unassigned'">
            <div v-if="unassigned.length" class="mb-1 text-[11px] text-slate-500">将成员拖到目标分组即可加入。</div>
            <div class="flex flex-wrap gap-1">
              <span
                v-for="candidate in unassigned"
                :key="candidate.user_id"
                class="cursor-grab rounded-full border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] text-slate-600"
                draggable="true"
                @dragstart="startUnassignedDrag($event, candidate.user_id)"
                @dragend="clearDragState()"
              >{{ candidate.username || candidate.email }}</span>
              <span v-if="!unassigned.length" class="text-[11px] text-slate-400">没有未分配成员</span>
            </div>
          </div>

          <div v-else-if="activeTab === 'removed'" data-testid="tree-removed-tray" @dragover.prevent @drop="dropOnRemoved">
            <div class="mb-1 text-[11px] text-slate-500">将成员拖到这里移出分组，再选择去向。</div>
            <div v-if="removedMembers.length" class="space-y-1">
              <div v-for="member in removedMembers" :key="member.id" class="flex items-center gap-2 rounded border border-red-100 bg-red-50/60 px-2 py-1 text-[11px]">
                <span class="flex h-4 w-4 items-center justify-center rounded-full bg-red-100 text-[8px] font-bold text-red-700">{{ member.name.slice(0, 1) }}</span>
                <span class="min-w-0 truncate font-medium text-slate-700" :title="member.name">{{ member.name }}</span>
                <select class="ml-auto h-6 max-w-[65%] rounded border border-red-200 bg-white px-1 text-[11px] text-red-700" :value="member.source ?? ''" @change="setRemovalSource(member.id, ($event.target as HTMLSelectElement).value)">
                  <option value="">选择去向</option>
                  <option :value="0">仅移出（不回旧组）</option>
                  <option v-for="group in sourceGroups" :key="group.group_id" :value="Number(group.group_id)">回「{{ group.group_name }}」</option>
                </select>
              </div>
            </div>
            <div v-else class="text-[11px] text-slate-400">还没有移出成员</div>
          </div>

          <div v-else data-testid="tree-unmanaged-tray">
            <div v-if="unmanagedMembers.length" class="mb-1 text-[11px] text-slate-500">这些成员已有分组订阅。确认纳管后，AE 将记录现有关系。</div>
            <div v-if="unmanagedMembers.length" class="space-y-1">
              <label v-for="member in unmanagedMembers" :key="member.relay_user_id" class="flex items-center gap-2 rounded border border-amber-100 bg-amber-50/50 px-2 py-1 text-[11px]">
                <input type="checkbox" :checked="selectedUnmanagedRelayIds.has(member.relay_user_id)" @change="emit('toggle-unmanaged', member.relay_user_id, ($event.target as HTMLInputElement).checked)" />
                <span class="font-medium text-slate-700">{{ member.username || member.email || `Relay #${member.relay_user_id}` }}</span>
                <span class="truncate text-[10px] text-slate-400">{{ member.email }}</span>
                <span class="ml-auto text-[10px] text-slate-400">{{ member.cost_unknown ? '—' : '$' + member.range_cost.toFixed(2) }}</span>
              </label>
            </div>
            <div v-else class="text-[11px] text-slate-400">没有未纳管成员</div>
          </div>
        </div>
      </div>
    </Teleport>
  </section>
</template>

<style scoped>
.tree-repair {
  display: inline-flex;
  align-items: center;
  flex-shrink: 0;
  gap: 4px;
  border-radius: 5px;
  padding: 3px 8px;
  font-size: 12px;
  line-height: 18px;
  font-weight: 500;
  color: #92400e;
  background: #fffbeb;
  box-shadow: inset 0 0 0 1px #fde68a;
}
.tree-repair:hover:enabled { background: #fef3c7; }
.tree-repair:disabled { cursor: wait; opacity: .65; }
.tree-targets { container-type: inline-size; }
@container (max-width: 640px) {
  .tree-group-header { flex-wrap: wrap; }
  .tree-group-title { flex: 1 1 0; }
  .tree-group-facts { order: 1; flex-basis: 100%; padding-left: 3.25rem; }
}

[data-search-hit] {
  background-color: #fef3c7;
  box-shadow: inset 3px 0 0 #d97706;
}
</style>
