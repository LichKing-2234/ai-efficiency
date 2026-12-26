import { inject, provide, type InjectionKey } from 'vue'
import type { TeamAccountSummary } from '@/types'
import { isTeamAccountDetailUnavailable, isTeamMembershipLost } from '@/utils/teamAccounts'
import type { useTeamSession } from './useTeamSession'

type Session = ReturnType<typeof useTeamSession>
type AccountRead = {
  current: () => boolean
  confirm: () => boolean
  accept: () => boolean
  latest: () => boolean
  fail: (error: unknown, source?: 'dialog' | 'count') => boolean
}
const beginRead: InjectionKey<(id: number) => AccountRead> = Symbol('team account read')
export function useAccountRead() {
  return inject(beginRead, undefined)
}

// The section owns membership, even after a requesting dialog closes.
// A transient detail error advances presentation order only. It cannot
// establish membership or suppress an older definitive denial.
export function useTeamAccountReads(session: Session, withdraw: (id: number) => void) {
  let sequence = 0
  const access = new Map<number, number>()
  const display = new Map<number, number>()

  function invalidate(id: number) {
    const revision = ++sequence
    access.set(id, revision)
    display.set(id, revision)
  }

  function start(id: number): AccountRead {
    const generation = session.generation.value
    const revision = ++sequence
    const newerThan = (versions: Map<number, number>) =>
      session.current(generation) && revision > (versions.get(id) ?? 0)
    function confirm() {
      if (!newerThan(access)) return false
      access.set(id, revision)
      return true
    }
    return {
      current: () => newerThan(access),
      latest: () => session.current(generation) && display.get(id) === revision,
      confirm,
      accept() {
        if (!confirm()) return false
        if (!newerThan(display)) return false
        display.set(id, revision)
        return true
      },
      fail(error, source) {
        const denied = source ? isTeamAccountDetailUnavailable(error) : isTeamMembershipLost(error)
        if (denied && newerThan(access)) {
          invalidate(id)
          withdraw(id)
        }
        if (denied) return false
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
      for (const [id, version] of access) {
        if (version > revision) byID.delete(id)
      }
      for (const account of existing) {
        if ((access.get(account.id) ?? 0) > revision) byID.set(account.id, account)
      }
      for (const id of byID.keys()) {
        if ((access.get(id) ?? 0) <= revision) access.set(id, revision)
      }
      return [...byID.values()]
    }
  }

  provide(beginRead, start)
  function reset() {
    access.clear()
    display.clear()
  }

  return { start, startList, invalidate, reset }
}
