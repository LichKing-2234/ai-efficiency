import { computed, onScopeDispose, ref, watch } from 'vue'
import type { AccountQuotaItem, AccountQuotaUsageWindow } from '@/api/accountQuota'

// Wake once at the next boundary, even on a long-lived page. Never initiate
// an upstream quota refresh (it can trigger automatic credit consumption).
export function useExpiryClock(deadlines: () => number[]) {
  const now = ref(Date.now())
  const boundaries = computed(deadlines)
  let timer: ReturnType<typeof setTimeout> | undefined
  function schedule() {
    clearTimeout(timer)
    now.value = Date.now()
    let next = Infinity
    for (const end of boundaries.value) if (end > now.value) next = Math.min(next, end)
    if (Number.isFinite(next)) timer = setTimeout(schedule, Math.min(next - now.value, 2_147_483_647))
  }
  watch(boundaries, schedule, { immediate: true, flush: 'sync' })
  onScopeDispose(() => clearTimeout(timer))
  return now
}

export function liveCredits(available: number | null | undefined, expiries: string[] | undefined, now: number) {
  if (available === 0) return { available: 0, expires_at: [] }
  if (!available || !Number.isInteger(available) || available < 0 || !Array.isArray(expiries)) return null
  if (expiries.length < available || expiries.some(raw => !Number.isFinite(Date.parse(raw)))) return null
  const live = expiries.filter(raw => Date.parse(raw) > now)
  return { available: Math.min(available, live.length), expires_at: live }
}

function windowEnd(window: AccountQuotaUsageWindow, observed: string) {
  return window.resets_at ? Date.parse(window.resets_at) : Date.parse(observed) + window.window_seconds * 1000
}

// The snapshot's observed_at can belong to the separate points balance.
// usage_updated_at is the Relay directory's usage freshness marker.
export function useQuotaReadings(items: () => AccountQuotaItem[]) {
  const now = useExpiryClock(() => items().flatMap(({ observation, snapshot }) => [
    ...(observation?.windows ?? []).map(w => windowEnd(w, observation!.observed_at)),
    ...(observation?.reset_credits?.expires_at ?? []).map(raw => Date.parse(raw)),
    ...(snapshot?.reset_credits?.expires_at ?? []).map(raw => Date.parse(raw)),
  ]))
  return computed(() => new Map(items().map(({ account, observation, snapshot }) => {
    const observed = observation?.observed_at ?? ''
    const updated = snapshot?.usage_updated_at ?? ''
    const useSnapshot = !!snapshot && (!observation || !Number.isFinite(Date.parse(observed)) ||
      Date.parse(updated) >= Date.parse(observed))
    const credits = useSnapshot ? snapshot.reset_credits : observation?.reset_credits
    const windows = (observation?.windows ?? []).filter(w =>
      Number.isFinite(w.used_percent) && w.used_percent >= 0 && windowEnd(w, observed) > now.value)
    return [account.id, {
      account, windows, observed, creditTime: useSnapshot ? updated : observed,
      reset: liveCredits(credits?.available, credits?.expires_at, now.value),
    }] as const
  })))
}
