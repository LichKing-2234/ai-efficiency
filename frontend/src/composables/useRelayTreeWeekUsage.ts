import { onBeforeUnmount, ref, shallowRef } from 'vue'
import { getRelayPlanningWeekUsage } from '@/api/relayPlanning'

const DAY_MS = 86_400_000
const REUSE_MS = 10_000

// One page-local, provider-wide read. Usage informs the tree only, never a
// preview request or its relationship fingerprint.
export function useRelayTreeWeekUsage() {
  const usage = shallowRef<Record<number, number>>({})
  const provider = ref<number>()
  const loading = ref(false)
  let controller: AbortController | undefined
  let rollover: ReturnType<typeof setTimeout> | undefined
  let startedAt = 0
  let hasSample = false

  async function load(providerID: number, force = false) {
    if (!providerID) return
    const now = Date.now()
    const sameDay = Math.floor(now / DAY_MS) === Math.floor(startedAt / DAY_MS)
    if (!force && provider.value === providerID && sameDay && now >= startedAt &&
      (controller || (hasSample && now - startedAt < REUSE_MS))) return

    clearTimeout(rollover)
    controller?.abort()
    controller = new AbortController()
    const { signal } = controller
    startedAt = now
    loading.value = true
    provider.value = providerID
    usage.value = {}
    hasSample = false
    try {
      const { data } = await getRelayPlanningWeekUsage(providerID, signal)
      // Legacy replies use Relay IDs, which may belong to other local users.
      if (signal.aborted || data.data?.key_by !== 'user_id') return
      if (Math.floor(Date.now() / DAY_MS) !== Math.floor(now / DAY_MS)) return
      usage.value = data.data.items ?? {}
      hasSample = Object.keys(usage.value).length > 0
      const midnight = (Math.floor(now / DAY_MS) + 1) * DAY_MS
      rollover = setTimeout(() => {
        usage.value = {}
        hasSample = false
      }, Math.max(0, midnight - Date.now()))
    } catch {
      // A failed advisory read leaves the spend unknown and can be retried.
    } finally {
      if (!signal.aborted) {
        controller = undefined
        loading.value = false
      }
    }
  }

  onBeforeUnmount(() => {
    clearTimeout(rollover)
    controller?.abort()
  })
  return { usage, provider, loading, load }
}
