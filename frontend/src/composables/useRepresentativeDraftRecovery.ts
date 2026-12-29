import { shallowRef } from 'vue'
import type { RepresentativeRelayGroup, RepresentativeRelayPool } from '@/api/representativeRelayAccounts'

type Reason = 'waiting' | 'readFailed' | 'lost' | 'switched' | 'locked' | 'revision' | 'hidden' | 'restored'
type Recovery = { reason: Reason; restored: number; skipped: number }
type PausedEdits = {
  target: string
  revision: string
  changes: Map<number, boolean>
}

function scopeKey(group: RepresentativeRelayGroup) {
  return JSON.stringify([group.provider_id, group.group_id, group.platform.trim().toLowerCase()])
}

// An account in the selected pool can be visible solely through another
// authorized group on the same provider and platform.
export function narrowedPoolScope(
  current: RepresentativeRelayGroup,
  previous: RepresentativeRelayGroup[],
  next: RepresentativeRelayGroup[],
) {
  const kept = new Set(next.map(scopeKey))
  if (!kept.has(scopeKey(current))) return 'lost'
  const platform = current.platform.trim().toLowerCase()
  return previous.some(group => group.provider_id === current.provider_id
    && group.platform.trim().toLowerCase() === platform && !kept.has(scopeKey(group)))
    ? 'narrowed' : 'same'
}

// Instance-local. Keep only explicit checkbox changes, never the previous
// account list, labels, credentials or the configured selection as a whole.
export function useRepresentativeDraftRecovery() {
  let paused: PausedEdits | undefined
  const notice = shallowRef<Recovery>()

  function finish(reason: Reason, restored = 0) {
    notice.value = { reason, restored, skipped: (paused?.changes.size ?? 0) - restored }
    paused = undefined
  }

  function withdraw(
    group: RepresentativeRelayGroup,
    pool: RepresentativeRelayPool | null,
    selection: number[],
    stillAllowed: boolean,
  ) {
    if (pool?.editable) {
      const checked = new Set(selection)
      const changes = new Map<number, boolean>()
      for (const row of pool.accounts) {
        const wanted = checked.has(row.id)
        if (wanted !== row.desired) changes.set(row.id, wanted)
      }
      paused = { target: scopeKey(group), revision: pool.revision, changes }
    }
    if (!stillAllowed) {
      finish('lost')
      return
    }
    notice.value = { reason: 'waiting', restored: 0, skipped: paused?.changes.size ?? 0 }
  }

  function begin(group: RepresentativeRelayGroup) {
    if (paused && paused.target !== scopeKey(group)) finish('switched')
    else if (!paused) notice.value = undefined
  }

  function readFailed() {
    if (paused) notice.value = { reason: 'readFailed', restored: 0, skipped: paused.changes.size }
  }

  function selectionFor(group: RepresentativeRelayGroup, pool: RepresentativeRelayPool) {
    const defaults = () => pool.accounts.filter(account => account.desired).map(account => account.id)
    if (!paused) return defaults()
    if (paused.target !== scopeKey(group)) finish('switched')
    else if (!pool.editable) finish('locked')
    else if (!paused.revision || paused.revision !== pool.revision) finish('revision')
    else {
      const selected: number[] = []
      let restored = 0
      for (const row of pool.accounts) {
        const edit = paused.changes.get(row.id)
        if (edit !== undefined) restored++
        if (edit ?? row.desired) selected.push(row.id)
      }
      finish(restored === paused.changes.size ? 'restored' : 'hidden', restored)
      return selected
    }
    return defaults()
  }

  function clear() {
    paused = undefined
    notice.value = undefined
  }

  return { notice, withdraw, begin, readFailed, selectionFor, clear }
}
