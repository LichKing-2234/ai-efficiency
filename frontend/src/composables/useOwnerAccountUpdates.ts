import { computed, onBeforeUnmount, ref } from 'vue'
import type { OwnerAccount } from '@/types'

export type AccountUpdateOutcome = 'updated' | 'review' | 'partial' | 'notUpdated' | 'skippedCooldown' | 'skippedBusy'
type UpdateResult = { id: number; name: string; outcome: AccountUpdateOutcome }
type UpdateOptions = {
  skip: (account: OwnerAccount) => 'skippedCooldown' | 'skippedBusy' | undefined
  query: (account: OwnerAccount, current: () => boolean) => Promise<AccountUpdateOutcome>
  readBack: () => Promise<void>
}

// Freeze the visible page before starting. A successful observation may
// remove the account from the filter, but must not move the remaining queue.
export function useOwnerAccountUpdates(options: UpdateOptions) {
  const active = ref(false)
  const currentName = ref('')
  const results = ref<UpdateResult[]>([])
  const total = ref(0)
  const expanded = ref(false)
  const stopping = ref(false)
  const stopped = ref(false)
  let generation = 0
  const counts = computed(() => {
    const map = new Map<AccountUpdateOutcome, number>()
    for (const row of results.value) map.set(row.outcome, (map.get(row.outcome) ?? 0) + 1)
    return Array.from(map, ([outcome, count]) => ({ outcome, count }))
  })

  function clear() {
    generation++
    active.value = stopping.value = stopped.value = expanded.value = false
    results.value = []
    currentName.value = ''
    total.value = 0
  }

  async function run(accounts: OwnerAccount[]) {
    if (active.value || accounts.length === 0) return
    clear()
    const revision = generation
    const current = () => revision === generation
    const queue = accounts.map(account => ({ account, skip: options.skip(account) }))
    total.value = queue.length
    active.value = true
    let queried = false
    try {
      for (const { account, skip } of queue) {
        if (!current() || stopping.value) break
        const reason = skip || options.skip(account)
        let outcome: AccountUpdateOutcome
        if (reason) {
          outcome = reason
        } else {
          currentName.value = account.name
          queried = true
          outcome = await options.query(account, current)
        }
        if (!current()) return
        results.value.push({ id: account.id, name: account.name, outcome })
      }
      if (!current()) return
      currentName.value = ''
      stopped.value = results.value.length < total.value
      if (queried) await options.readBack()
    } finally {
      if (current()) active.value = stopping.value = false
    }
  }

  onBeforeUnmount(clear)
  return { active, currentName, counts, results, total, expanded, stopping, stopped, run, clear }
}
