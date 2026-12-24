import type { RelayPlanningAccount, RelayPlanningMapping } from '@/api/relayPlanning'

interface TreeAccountPool {
  current?: RelayPlanningAccount[]
}

// Relay owns the Account relationships, so a group's plan Accounts are the
// Accounts Relay binds to it, including unschedulable ones. The pool stays
// unknown until the Relay details load; never count an unknown pool as zero.
export function treeAccountPools(mapping: RelayPlanningMapping) {
  const byGroup = new Map((mapping.account_pools ?? []).map(pool => [Number(pool.target_group_id), pool]))
  const result = new Map<number, TreeAccountPool>()
  for (const id of mapping.group_ids) {
    result.set(id, { current: byGroup.get(id)?.current ?? undefined })
  }
  return result
}
