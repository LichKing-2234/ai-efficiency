import { inject, provide, type InjectionKey } from 'vue'
import type { TeamAccountDetail, TeamAccountSummary } from '@/types'
import { isTeamAccountDetailUnavailable, isTeamMembershipLost, isTeamOwnershipLost } from '@/utils/teamAccounts'
import type { useTeamSession } from './useTeamSession'

type Session = ReturnType<typeof useTeamSession>
type AccountRead = {
  current: () => boolean
  confirm: () => boolean
  accept: (data: TeamAccountDetail) => boolean
  latest: () => boolean
  fail: (error: unknown, source?: 'dialog' | 'count' | 'owner') => boolean
}
const beginRead: InjectionKey<(id: number) => AccountRead> = Symbol('team account read')
export function useAccountRead() {
  return inject(beginRead, undefined)
}

type AccountChanges = {
  withdraw: (id: number) => void
  demote: (id: number) => void
  update: (detail: TeamAccountDetail, present: boolean) => void
}

// Reads keep their start order even when they revoke access. Only a confirmed
// mutation establishes a new fact at completion. A credential read proves
// membership but says nothing about the current owner or displayed key count.
export function useTeamAccountReads(session: Session, changes: AccountChanges) {
  let sequence = 0
  const membership = new Map<number, number>()
  const summary = new Map<number, number>()
  const display = new Map<number, number>()

  function record(id: number, revision: number) {
    membership.set(id, Math.max(membership.get(id) ?? 0, revision))
    summary.set(id, revision)
  }

  function mutate(id: number) {
    record(id, ++sequence)
    display.set(id, sequence)
  }

  // A list can already see a committed account while its create response
  // is in flight. Do not overwrite a subsequent grant or revive a denial.
  function startCreate() {
    const revision = ++sequence
    return (id: number) => {
      if ((membership.get(id) ?? 0) > revision) return false
      mutate(id)
      return true
    }
  }

  function start(id: number): AccountRead {
    const generation = session.generation.value
    const revision = ++sequence
    const newerThan = (versions: Map<number, number>) =>
      session.current(generation) && revision > (versions.get(id) ?? 0)
    function confirm() {
      if (!newerThan(membership)) return false
      membership.set(id, revision)
      return true
    }
    function withdraw() {
      if (!newerThan(membership)) return
      record(id, revision)
      display.set(id, Math.max(display.get(id) ?? 0, revision))
      changes.withdraw(id)
    }
    return {
      current: () => newerThan(summary),
      latest: () => session.current(generation) && display.get(id) === revision,
      confirm,
      accept(data) {
        if (data.id !== id || !session.current(generation)) return false
        // Admin detail reads can succeed for inactive accounts, but this
        // projection belongs only to the active membership list.
        if (data.status === 'suspended' || data.status === 'orphaned') {
          withdraw()
          return false
        }
        confirm()
        if (!newerThan(summary)) return false
        record(id, revision)
        // A newer transient error belongs to the dialog. It says nothing
        // about the last confirmed ownership and count on the card.
        const present = newerThan(display)
        if (present) display.set(id, revision)
        changes.update(data, present)
        return present
      },
      fail(error, source) {
        const detail = source === 'dialog' || source === 'count'
        if (detail ? isTeamAccountDetailUnavailable(error) : isTeamMembershipLost(error)) {
          withdraw()
          return false
        }
        if (source === 'owner' && isTeamOwnershipLost(error)) {
          if (newerThan(summary)) {
            record(id, revision)
            changes.demote(id)
          }
          return false
        }
        if (source !== 'dialog') return session.current(generation)
        if (!newerThan(display)) return false
        display.set(id, revision)
        return true
      },
    }
  }

  function startList() {
    const revision = ++sequence
    return (items: TeamAccountSummary[], existing: TeamAccountSummary[]) => {
      const byID = new Map(items.map(item => [item.id, item]))
      for (const [id, version] of summary) {
        if (version > revision) byID.delete(id)
      }
      for (const account of existing) {
        const id = account.id
        if ((summary.get(id) ?? 0) > revision || (!byID.has(id) && (membership.get(id) ?? 0) > revision)) {
          byID.set(id, account)
        } else if (!byID.has(id)) {
          record(id, revision)
        }
      }
      for (const id of byID.keys()) {
        if ((summary.get(id) ?? 0) <= revision) record(id, revision)
      }
      return [...byID.values()]
    }
  }

  function reset() {
    membership.clear()
    summary.clear()
    display.clear()
  }

  provide(beginRead, start)
  return { start, startList, startCreate, mutate, reset }
}
