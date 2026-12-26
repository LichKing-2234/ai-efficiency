import { computed, ref, type Ref } from 'vue'

export interface OrganizationBranchRequest {
  parentID: string | null
  departmentCursor?: string
  memberCursor?: string
}

export interface OrganizationBranchPage<Department, Member> {
  departments: Department[]
  members: Member[]
  nextDepartmentCursor?: string
  nextMemberCursor?: string
}

export type OrganizationBranchLoadMode = 'replace' | 'departments' | 'members' | 'refresh'

export interface OrganizationBranchState<Department, Member> {
  parentID: string | null
  departments: Department[]
  members: Member[]
  nextDepartmentCursor?: string
  nextMemberCursor?: string
  loading: boolean
  departmentLoading: boolean
  memberLoading: boolean
  loaded: boolean
  error: boolean
  failedMode?: OrganizationBranchLoadMode
  requestSequence: number
  departmentPages: number
  memberPages: number
}

export interface OrganizationBranchOptions<Context, Department, Member> {
  load: (context: Context, request: OrganizationBranchRequest) => Promise<OrganizationBranchPage<Department, Member>>
  departmentKey: (department: Department) => string
  memberKey: (member: Member) => string
  sortMembers?: (left: Member, right: Member) => number
  snapshotExpired?: (error: unknown) => boolean
  onError?: (error: unknown) => void
}

const ROOT_KEY = '__root__'

function keyFor(parentID: string | null) {
  return parentID ?? ROOT_KEY
}

function defaultSnapshotExpired(error: unknown) {
  if (typeof error !== 'object' || error == null) return false
  const response = (error as { response?: { status?: number; data?: { message?: string } } }).response
  return response?.status === 409 && response.data?.message === 'snapshot_expired'
}

export function useOrganizationBranches<Context, Department, Member>(
  options: OrganizationBranchOptions<Context, Department, Member>,
) {
  const branches = ref({}) as Ref<Record<string, OrganizationBranchState<Department, Member>>>
  const invalidatedDepartmentIDs = ref<string[]>([])
  const resetVersion = ref(0)
  let context: Context | null = null
  let generation = 0
  let requestSequence = 0

  const rootBranch = computed(() => branches.value[ROOT_KEY])

  function branchFor(parentID: string) {
    return branches.value[keyFor(parentID)]
  }

  function emptyBranch(parentID: string | null): OrganizationBranchState<Department, Member> {
    return {
      parentID,
      departments: [],
      members: [],
      loading: false,
      departmentLoading: false,
      memberLoading: false,
      loaded: false,
      error: false,
      requestSequence: 0,
      departmentPages: 1,
      memberPages: 1,
    }
  }

  function writeBranch(key: string, branch: OrganizationBranchState<Department, Member>) {
    branches.value = { ...branches.value, [key]: branch }
  }

  function merge<T>(current: T[], incoming: T[], itemKey: (item: T) => string) {
    const items = new Map(current.map((item) => [itemKey(item), item]))
    for (const item of incoming) items.set(itemKey(item), item)
    return Array.from(items.values())
  }

  function mergeMembers(current: Member[], incoming: Member[]) {
    const result = merge(current, incoming, options.memberKey)
    return options.sortMembers ? result.sort(options.sortMembers) : result
  }

  function invalidateDescendants(parentID: string | null, retained = new Set<string>()) {
    const parent = branches.value[keyFor(parentID)]
    if (!parent) return
    const descendants: string[] = []
    const seen = new Set(parentID == null ? [] : [parentID])
    const pending = parent.departments.map(options.departmentKey).filter(id => !retained.has(id))
    while (pending.length > 0) {
      const departmentID = pending.pop()
      if (!departmentID || seen.has(departmentID)) continue
      seen.add(departmentID)
      descendants.push(departmentID)
      const child = branches.value[keyFor(departmentID)]
      if (child) pending.push(...child.departments.map(options.departmentKey))
    }
    if (descendants.length === 0) return
    const remaining = { ...branches.value }
    for (const departmentID of descendants) delete remaining[keyFor(departmentID)]
    branches.value = remaining
    invalidatedDepartmentIDs.value = descendants
  }

  async function loadBranch(
    parentID: string | null,
    mode: OrganizationBranchLoadMode,
    recoverSnapshot = true,
    expectedGeneration = generation,
  ): Promise<void> {
    if (context == null || expectedGeneration !== generation) return
    const key = keyFor(parentID)
    const current = branches.value[key] ?? emptyBranch(parentID)
    const sequence = ++requestSequence
    const next: OrganizationBranchState<Department, Member> = {
      ...current,
      requestSequence: sequence,
      error: false,
      failedMode: undefined,
      loading: mode === 'replace' || mode === 'refresh',
      departmentLoading: mode === 'departments',
      memberLoading: mode === 'members',
    }
    if (mode === 'replace') {
      next.departments = []
      next.members = []
      next.nextDepartmentCursor = undefined
      next.nextMemberCursor = undefined
      next.loaded = false
      next.departmentPages = next.memberPages = 1
    }
    writeBranch(key, next)

    const isCurrent = () => expectedGeneration === generation && branches.value[key]?.requestSequence === sequence
    const requestedContext = context
    try {
      const first = await options.load(requestedContext, {
        parentID,
        departmentCursor: mode === 'departments' ? current.nextDepartmentCursor : undefined,
        memberCursor: mode === 'members' ? current.nextMemberCursor : undefined,
      })
      if (!isCurrent()) return
      const page = { ...first }
      const latest = branches.value[key] ?? next
      if (mode === 'departments') {
        writeBranch(key, {
          ...latest,
          departmentPages: latest.departmentPages + 1,
          departments: merge(latest.departments, page.departments, options.departmentKey),
          nextDepartmentCursor: page.nextDepartmentCursor,
          departmentLoading: false,
          loaded: true,
        })
      } else if (mode === 'members') {
        writeBranch(key, {
          ...latest,
          memberPages: latest.memberPages + 1,
          members: mergeMembers(latest.members, page.members),
          nextMemberCursor: page.nextMemberCursor,
          memberLoading: false,
          loaded: true,
        })
      } else {
        // A refresh starts a new cursor chain. Rebuild only the pages the
        // user opened, then publish the whole branch in one update.
        let departmentPages = 1
        let memberPages = 1
        if (mode === 'refresh') {
          while (departmentPages < current.departmentPages && page.nextDepartmentCursor) {
            const more = await options.load(requestedContext, { parentID, departmentCursor: page.nextDepartmentCursor })
            if (!isCurrent()) return
            page.departments = merge(page.departments, more.departments, options.departmentKey)
            page.nextDepartmentCursor = more.nextDepartmentCursor
            departmentPages++
          }
          while (memberPages < current.memberPages && page.nextMemberCursor) {
            const more = await options.load(requestedContext, { parentID, memberCursor: page.nextMemberCursor })
            if (!isCurrent()) return
            page.members = mergeMembers(page.members, more.members)
            page.nextMemberCursor = more.nextMemberCursor
            memberPages++
          }
          invalidateDescendants(parentID, new Set(page.departments.map(options.departmentKey)))
        }
        writeBranch(key, {
          ...latest,
          departmentPages,
          memberPages,
          departments: page.departments,
          members: options.sortMembers ? [...page.members].sort(options.sortMembers) : page.members,
          nextDepartmentCursor: page.nextDepartmentCursor,
          nextMemberCursor: page.nextMemberCursor,
          loading: false,
          loaded: true,
        })
      }
    } catch (error) {
      if (expectedGeneration !== generation || branches.value[key]?.requestSequence !== sequence) return
      const snapshotExpired = options.snapshotExpired ?? defaultSnapshotExpired
      if (recoverSnapshot && mode !== 'replace' && snapshotExpired(error)) {
        invalidateDescendants(parentID)
        return loadBranch(parentID, 'replace', false, expectedGeneration)
      }
      const latest = branches.value[key] ?? next
      writeBranch(key, {
        ...latest,
        loading: false,
        departmentLoading: false,
        memberLoading: false,
        error: true,
        failedMode: mode,
      })
      options.onError?.(error)
    } finally {
      const latest = branches.value[key]
      if (expectedGeneration === generation && latest?.requestSequence === sequence) {
        writeBranch(key, {
          ...latest,
          loading: false,
          departmentLoading: false,
          memberLoading: false,
        })
      }
    }
  }

  function clear() {
    generation += 1
    resetVersion.value += 1
    context = null
    branches.value = {}
    invalidatedDepartmentIDs.value = []
  }

  function reset(nextContext: Context) {
    clear()
    context = nextContext
    void loadBranch(null, 'replace', true, generation)
  }

  function ensureBranch(parentID: string) {
    const branch = branchFor(parentID)
    if (branch?.loaded || branch?.loading) return
    void loadBranch(parentID, 'replace')
  }

  function loadMoreDepartments(parentID: string | null) {
    const branch = branches.value[keyFor(parentID)]
    if (!branch?.nextDepartmentCursor || branch.loading || branch.departmentLoading || branch.memberLoading) return
    void loadBranch(parentID, 'departments')
  }

  function loadMoreMembers(parentID: string | null) {
    const branch = branches.value[keyFor(parentID)]
    if (!branch?.nextMemberCursor || branch.loading || branch.departmentLoading || branch.memberLoading) return
    void loadBranch(parentID, 'members')
  }

  function refreshBranch(parentID: string | null) {
    const branch = branches.value[keyFor(parentID)]
    if (!branch || branch.loading || branch.departmentLoading || branch.memberLoading) return
    return loadBranch(parentID, 'refresh')
  }

  function retryBranch(parentID: string | null) {
    const branch = branches.value[keyFor(parentID)]
    if (!branch?.error || !branch.failedMode || branch.loading || branch.departmentLoading || branch.memberLoading) return
    return loadBranch(parentID, branch.failedMode)
  }

  return {
    branches,
    rootBranch,
    invalidatedDepartmentIDs,
    resetVersion,
    branchFor,
    clear,
    reset,
    ensureBranch,
    loadMoreDepartments,
    loadMoreMembers,
    retryBranch,
    refreshBranch,
  }
}
