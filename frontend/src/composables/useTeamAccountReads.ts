import { inject, provide, shallowReactive, type InjectionKey } from 'vue'
import { hasObservedSessionRotation } from '@/api/client'
import { listTeamAccounts } from '@/api/teamAccounts'
import { useAuthStore } from '@/stores/auth'
import type { TeamAccountDetail, TeamAccountSummary } from '@/types'
import { isTeamAccountDetailUnavailable, isTeamMembershipLost, isTeamOwnershipLost } from '@/utils/teamAccounts'
import type { useTeamSession } from './useTeamSession'

type Session = ReturnType<typeof useTeamSession>
type AccountRead = {
  current: () => boolean
  confirm: () => boolean
  accept: (data: TeamAccountDetail) => Promise<boolean>
  finish: () => void
  latest: () => boolean
  fail: (error: unknown, source?: 'dialog' | 'count' | 'owner') => boolean
}
const beginRead: InjectionKey<(id: number, kind?: 'detail') => AccountRead> = Symbol('team account read')
export function useAccountRead() {
  return inject(beginRead, undefined)
}

type Reconcile = (existing: TeamAccountSummary[]) => TeamAccountSummary[]
type AccountChanges = {
  withdraw: (id: number) => void
  reconcile: (apply: Reconcile) => void
  observeOwner: (detail: TeamAccountDetail) => boolean
  demote: (id: number) => void
  update: (detail: TeamAccountDetail, present: boolean) => void
}

// Reads keep their start order even when they revoke access. Only a confirmed
// mutation establishes a new fact at completion. A credential read proves
// membership but says nothing about the current owner or displayed key count.
export function useTeamAccountReads(session: Session, changes: AccountChanges) {
  let sequence = 0
  const membership = new Map<number, number>()
  const auth = useAuthStore()
  const summary = shallowReactive(new Map<number, number>())
  const pending = shallowReactive(new Map<number, number>())
  const display = new Map<number, number>()

  let lastList = 0
  const ownerChange = new Map<number, number>()
  const verified = new Map<number, { version: number; owner: number; accepted: number }>()
  const pendingLists = shallowReactive(new Set<number>())
  let verification: { version: number; promise: Promise<void> } | undefined

  // A verification has the same scope as a normal list but must not
  // recursively trigger counts. Concurrent details can share a list
  // started after them. It only validates details with a matching owner.
  function verify(revision: number, generation: number | null) {
    if (verification && verification.version > revision) return verification.promise
    const version = ++sequence
    const current = () => session.current(generation)
    pendingLists.add(version)
    const promise = listTeamAccounts(current).then(response => {
      if (!current() || version < lastList) return
      const items = response.data.data?.items
      if (!Array.isArray(items)) throw new Error('Missing department accounts')
      const proofs = new Map(items.map(item => [item.id, { version, owner: item.owner_user_id, accepted: 0 }]))
      for (const [read, id] of pending) {
        const proof = proofs.get(id)
        if (read < version && read > (summary.get(id) ?? 0) && proof) {
          verified.set(read, proof)
        }
      }
      changes.reconcile(existing => reconcileList(version, items, existing))
    }).finally(() => {
      pendingLists.delete(version)
      if (verification?.version === version) verification = undefined
    })
    verification = { version, promise }
    return promise
  }

  // A denial immediately removes the old card. Keep the route alive only
  // for detail reads that can still establish a subsequent grant.
  function awaitingDetail() {
    for (const version of pendingLists) if (version > lastList) return true
    for (const [revision, id] of pending) {
      if (revision > (summary.get(id) ?? 0)) return true
    }
    return false
  }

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

  function start(id: number, kind?: 'detail'): AccountRead {
    const generation = session.generation.value
    const revision = ++sequence
    const admin = auth.isAdmin
    // A renewal can change the server role without replacing the cached
    // profile. In that case a global read alone cannot prove membership.
    const needsMemberEvidence = () => admin || auth.user?.role !== 'user' || hasObservedSessionRotation()
    if (kind === 'detail') pending.set(revision, id)
    const newerThan = (versions: Map<number, number>) =>
      session.current(generation) && revision > (versions.get(id) ?? 0)
    function confirm() {
      if (needsMemberEvidence() || !newerThan(membership)) return false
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
      finish: () => {
        pending.delete(revision)
        verified.delete(revision)
      },
      async accept(data) {
        if (data.id !== id || !session.current(generation)) return false
        // Admin detail reads can succeed for inactive accounts, but this
        // projection belongs only to the active membership list.
        if (data.status === 'suspended' || data.status === 'orphaned') {
          withdraw()
          return false
        }
        if ((ownerChange.get(id) ?? 0) > revision) return false
        if (newerThan(summary)) {
          const viewer = auth.user
          const unproven = !viewer || (needsMemberEvidence() && data.owner_user_id !== viewer.id
            && !data.managers?.some(manager => manager.user_id === viewer.id))
          if (unproven) {
            // The account row proves an ownership change immediately,
            // even when manager profiles are missing and the list fails.
            if (changes.observeOwner(data)) ownerChange.set(id, revision)
            await verify(revision, generation)
          } else {
            record(id, revision)
          }
        }
        if (!session.current(generation) || (ownerChange.get(id) ?? 0) > revision) return false
        if (summary.get(id) !== revision) {
          // A shared list confirms access, not the ordering of key counts.
          const proof = verified.get(revision)
          if (!proof || proof.version !== summary.get(id) || proof.owner !== data.owner_user_id
            || proof.accepted > revision) return false
          proof.accepted = revision
        }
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
    return {
      current: () => revision > lastList,
      apply: (items: TeamAccountSummary[], existing: TeamAccountSummary[]) =>
        reconcileList(revision, items, existing),
    }
  }

  function reconcileList(revision: number, items: TeamAccountSummary[], existing: TeamAccountSummary[]) {
    lastList = revision
    const byID = new Map(items.map(item => [item.id, item]))
    for (const [id, version] of summary) {
      if (version > revision) byID.delete(id)
      // Record an authoritative omission even for a card already removed
      // by an earlier denial while another detail is still outstanding.
      else if (!byID.has(id) && (membership.get(id) ?? 0) <= revision) record(id, revision)
    }
    for (const account of existing) {
      const id = account.id
      if ((summary.get(id) ?? 0) > revision
        || (byID.has(id) && (ownerChange.get(id) ?? 0) > revision)
        || (!byID.has(id) && (membership.get(id) ?? 0) > revision)) {
        byID.set(id, account)
      }
    }
    for (const id of byID.keys()) {
      if ((summary.get(id) ?? 0) <= revision) record(id, revision)
    }
    return [...byID.values()]
  }

  function reset() {
    verification = undefined
    pendingLists.clear()
    verified.clear()
    ownerChange.clear()
    pending.clear()
    membership.clear()
    summary.clear()
    display.clear()
  }

  provide(beginRead, start)
  return { start, startList, startCreate, mutate, reset, awaitingDetail }
}
