import type { RelayPlanningAccount, RelayPlanningMapping } from '@/api/relayPlanning'

interface TreeAccountPool {
  current?: RelayPlanningAccount[]
  planned?: number
}

// The group list is an upstream snapshot. A reviewed plan can intentionally
// assign a different set. Never infer one count from the other.
export function treeAccountPools(mapping: RelayPlanningMapping) {
  const byGroup = new Map((mapping.account_pools ?? []).map(pool => [Number(pool.target_group_id), pool]))
  const result = new Map<number, TreeAccountPool>()
  for (const id of mapping.group_ids) {
    const pool = byGroup.get(id)
    const saved = mapping.desired_accounts?.[String(id)] ?? pool?.desired
    result.set(id, {
      current: pool?.current ?? undefined,
      planned: mapping.account_management_initialized
        ? saved?.length ?? (pool?.desired === null ? 0 : undefined)
        : undefined,
    })
  }
  return result
}
