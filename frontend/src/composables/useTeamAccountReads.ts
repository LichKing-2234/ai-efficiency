import { inject, provide, shallowReactive, type InjectionKey } from 'vue'
import { listTeamAccounts } from '@/api/teamAccounts'
import { useAuthStore } from '@/stores/auth'
import type { TeamAccountDetail, TeamAccountSummary } from '@/types'
import { isTeamAccountDetailUnavailable, isTeamMembershipLost, isTeamOwnershipLost, isTransferOwnershipConflict } from '@/utils/teamAccounts'
import type { useTeamSession } from './useTeamSession'

type Session = ReturnType<typeof useTeamSession>
type AccountRead = {
  current: () => boolean
  accept: (data: TeamAccountDetail) => Promise<boolean>
  transferred: (ownerID: number, target: number) => boolean
  finish: () => void
  latest: () => boolean
  fail: (error: unknown, source?: 'dialog' | 'count' | 'owner' | 'transfer') => boolean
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
// mutation establishes a new fact at completion. A successful operation
// with no member information does not establish a new grant.
export function useTeamAccountReads(session: Session, changes: AccountChanges) {
  let sequence = 0
  const auth = useAuthStore()
  const summary = shallowReactive(new Map<number, { version: number; owner?: number }>())
  const versionOf = (id: number) => summary.get(id)?.version ?? 0
  const ownership = new Map<number, { current?: number; retired: Map<number, number> }>()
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
        if (read < version && read > versionOf(id) && proof) {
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
      if (revision > versionOf(id)) return true
    }
    return false
  }

  function ownershipOf(id: number) {
    let state = ownership.get(id)
    if (!state) {
      state = { retired: new Map() }
      ownership.set(id, state)
    }
    return state
  }

  // Ownership is visible even while membership verification is pending.
  // Keep each former owner's cutoff: several changes can precede a slow
  // response, and a later read can confirm a transfer back.
  function observeOwner(id: number, owner: number) {
    const state = ownershipOf(id)
    if (state.current != null && state.current !== owner) state.retired.set(state.current, sequence)
    state.current = owner
  }

  function record(id: number, version: number, owner?: number) {
    if (owner != null) observeOwner(id, owner)
    summary.set(id, { version, owner })
  }

  function obsoleteOwner(id: number, owner: number, revision: number) {
    return revision <= (ownership.get(id)?.retired.get(owner) ?? 0)
  }

  // A list can already see a committed account while its create response
  // is in flight. Do not overwrite a subsequent grant or revive a denial.
  function startCreate() {
    const revision = ++sequence
    return (created: TeamAccountSummary) => {
      if (versionOf(created.id) > revision) return false
      record(created.id, ++sequence, created.owner_user_id)
      display.set(created.id, sequence)
      return true
    }
  }

  function start(id: number, kind?: 'detail'): AccountRead {
    const generation = session.generation.value
    const revision = ++sequence
    const actorID = auth.user?.id
    if (kind === 'detail') pending.set(revision, id)
    const current = () => session.current(generation) && revision > versionOf(id)
    const canDisplay = () => session.current(generation) && revision > (display.get(id) ?? 0)

    // A count spawned by an older list can start after submission but read
    // the former owner before commit. Only that ownership is superseded
    // through settlement. A new manager grant remains independent.
    function canSettle(owner: number) {
      if (!session.current(generation)) return false
      const last = summary.get(id)
      if (!last || last.version <= revision) return true
      const departure = ownership.get(id)?.retired.get(owner) ?? 0
      return last.owner === owner && (departure < revision || last.version <= departure)
    }
    function retireOwner(owner: number) {
      if (!canSettle(owner)) return false
      // Do not move an observed boundary past a refresh started after it.
      const state = ownershipOf(id)
      if (!obsoleteOwner(id, owner, revision)) state.retired.set(owner, ++sequence)
      if (state.current === owner) state.current = undefined
      const version = Math.max(revision, versionOf(id))
      record(id, version)
      display.set(id, Math.max(display.get(id) ?? 0, version))
      return true
    }
    function withdraw() {
      if (!current()) return
      record(id, revision)
      display.set(id, Math.max(display.get(id) ?? 0, revision))
      changes.withdraw(id)
    }
    return {
      current,
      transferred(ownerID, target) {
        // The section owns a submitted transfer after its dialog closes.
        // A later confirmed membership takes precedence over a late receipt.
        if (actorID !== ownerID || target === ownerID) return canSettle(ownerID)
        if (!retireOwner(ownerID)) return false
        changes.withdraw(id)
        return true
      },
      latest: () => session.current(generation) && display.get(id) === revision,
      finish: () => {
        pending.delete(revision)
        verified.delete(revision)
      },
      async accept(data) {
        if (data.id !== id || !session.current(generation) || obsoleteOwner(id, data.owner_user_id, revision)) return false
        // Admin detail reads can succeed for inactive accounts, but this
        // projection belongs only to the active membership list.
        if (data.status === 'suspended' || data.status === 'orphaned') {
          withdraw()
          return false
        }
        if ((ownerChange.get(id) ?? 0) > revision) return false
        if (current()) {
          const viewer = auth.user
          // A profile role cannot establish the scope of this response.
          const member = viewer && (data.owner_user_id === viewer.id
            || data.managers?.some(manager => manager.user_id === viewer.id))
          if (!member) {
            // The account row proves an ownership change immediately,
            // even when manager profiles are missing and the list fails.
            if (changes.observeOwner(data)) {
              observeOwner(id, data.owner_user_id)
              ownerChange.set(id, revision)
            }
            await verify(revision, generation)
          } else {
            record(id, revision, data.owner_user_id)
          }
        }
        if (!session.current(generation) || obsoleteOwner(id, data.owner_user_id, revision)
          || (ownerChange.get(id) ?? 0) > revision) return false
        if (versionOf(id) !== revision) {
          // A shared list confirms access, not the ordering of key counts.
          const proof = verified.get(revision)
          if (!proof || proof.version !== versionOf(id) || proof.owner !== data.owner_user_id
            || proof.accepted > revision) return false
          proof.accepted = revision
        }
        // A newer transient error belongs to the dialog. It says nothing
        // about the last confirmed ownership and count on the card.
        const present = canDisplay()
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
        // Every explicit loss of ownership invalidates the former owner's
        // in-flight snapshots, even when the new owner is not yet known.
        const ownerAction = source === 'owner' || source === 'transfer'
        if ((ownerAction && isTeamOwnershipLost(error))
          || (source === 'transfer' && isTransferOwnershipConflict(error))) {
          if (actorID != null && retireOwner(actorID)) changes.demote(id)
          return false
        }
        if (source !== 'dialog') return session.current(generation)
        if (!canDisplay()) return false
        display.set(id, revision)
        return true
      },
    }
  }

  function startList() {
    const revision = ++sequence
    return {
      current: () => revision > lastList,
      // A superseded row cannot start a fresh count after a handover.
      canHydrate: (item: TeamAccountSummary) => !obsoleteOwner(item.id, item.owner_user_id, revision),
      apply: (items: TeamAccountSummary[], existing: TeamAccountSummary[]) =>
        reconcileList(revision, items, existing),
    }
  }

  function reconcileList(revision: number, items: TeamAccountSummary[], existing: TeamAccountSummary[]) {
    lastList = revision
    const byID = new Map<number, TeamAccountSummary>()
    const stale = new Set<number>()
    for (const item of items) {
      if (obsoleteOwner(item.id, item.owner_user_id, revision)) stale.add(item.id)
      else byID.set(item.id, item)
    }
    for (const [id, { version }] of summary) {
      if (stale.has(id)) continue
      if (version > revision) byID.delete(id)
      // Record an authoritative omission even for a card already removed
      // by an earlier denial while another detail is still outstanding.
      else if (!byID.has(id)) record(id, revision)
    }
    for (const account of existing) {
      const id = account.id
      if (versionOf(id) > revision || stale.has(id)
        || (byID.has(id) && (ownerChange.get(id) ?? 0) > revision)) {
        byID.set(id, account)
      }
    }
    for (const [id, item] of byID) {
      if (versionOf(id) <= revision && !stale.has(id)) record(id, revision, item.owner_user_id)
    }
    return [...byID.values()]
  }

  function reset() {
    verification = undefined
    pendingLists.clear()
    verified.clear()
    ownership.clear()
    ownerChange.clear()
    pending.clear()
    summary.clear()
    display.clear()
  }

  provide(beginRead, start)
  return { start, startList, startCreate, reset, awaitingDetail }
}
