import { onBeforeUnmount, ref } from 'vue'
import { getUserUsageGroupPoolUsage } from '@/api/userUsage'
import type { UserUsageDashboardParams, UserUsageGroupPoolUsageState } from '@/types'

export function usePersonalPool(pageCurrent: () => boolean, handleDenied: (error: unknown) => boolean) {
  const personalPoolUsage = ref<UserUsageGroupPoolUsageState | null>(null)
  const poolLoading = ref(false)
  const poolStale = ref(false)
  const poolDetails = ref<'idle' | 'loading' | 'error'>('idle')
  let controller: AbortController | undefined
  let selection: UserUsageDashboardParams | undefined
  let deferred = false

  function clearPool() {
    controller?.abort()
    controller = selection = undefined
    personalPoolUsage.value = null
    poolLoading.value = poolStale.value = deferred = false
    poolDetails.value = 'idle'
  }
  onBeforeUnmount(clearPool)

  function current(owner: AbortController) {
    return controller === owner && !owner.signal.aborted && pageCurrent()
  }

  async function loadPool(params: UserUsageDashboardParams) {
    // A date change does not change pool identity. Share a pending read.
    if (poolLoading.value || !pageCurrent()) return
    clearPool()
    const owner = new AbortController()
    controller = owner
    selection = params
    poolLoading.value = true
    try {
      for (const view of ['snapshot', 'live'] as const) {
        const { data } = (await getUserUsageGroupPoolUsage(params, owner.signal, view)).data
        if (!current(owner)) return
        personalPoolUsage.value = data?.group_pool_usage ?? null
        const freshness = data?.pool_usage_freshness
        poolStale.value = freshness?.cache_status === 'stale'
        deferred = !!freshness?.details_deferred
        if (!freshness?.live_pending) break
      }
    } catch (error) {
      if (!current(owner) || handleDenied(error)) return
      if (personalPoolUsage.value) {
        personalPoolUsage.value.user_concurrency_unavailable = true
        poolStale.value = true
      }
    } finally {
      if (current(owner)) {
        poolLoading.value = false
        if (poolDetails.value === 'loading') void fetchDetails(owner, params)
      }
    }
  }

  function openPoolDetails() {
    if (!controller || !current(controller) || !selection || !deferred || poolDetails.value === 'loading') return
    poolDetails.value = 'loading'
    if (!poolLoading.value) void fetchDetails(controller, selection)
  }

  async function fetchDetails(owner: AbortController, params: UserUsageDashboardParams) {
    if (!deferred) {
      poolDetails.value = 'idle'
      return
    }
    try {
      const { data } = (await getUserUsageGroupPoolUsage(params, owner.signal, 'details')).data
      if (!current(owner) || !personalPoolUsage.value) return
      const detail = data?.group_pool_usage
      if (!detail || detail.status === 'unavailable') {
        poolDetails.value = 'error'
        return
      }
      // Replace the group set, including removals. The caller's live limit
      // comes from the independent header read, never from account load.
      personalPoolUsage.value = {
        ...detail,
        user_concurrency: personalPoolUsage.value.user_concurrency,
        user_concurrency_unavailable: personalPoolUsage.value.user_concurrency_unavailable,
      }
      poolStale.value = data.pool_usage_freshness?.cache_status === 'stale'
      deferred = false
      poolDetails.value = 'idle'
    } catch (error) {
      if (current(owner) && !handleDenied(error)) poolDetails.value = 'error'
    }
  }

  return { personalPoolUsage, poolLoading, poolStale, poolDetails, loadPool, openPoolDetails, clearPool }
}
