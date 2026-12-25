import { onBeforeUnmount, ref, shallowRef } from 'vue'
import { listAccountQuotas } from '@/api/accountQuota'
import { getOpsMonitoringGroupAccounts, getOpsMonitoringGroups } from '@/api/opsMonitoring'
import type { RelayPlanningMapping } from '@/api/relayPlanning'

export interface TreeAccountMetric {
  current?: number
  max?: number
  used5h?: number
  used7d?: number
  reset?: number
  email?: string
  name?: string
}

// Keep room for foreground requests when an assignment contains many groups.
const MAX_GROUP_READS = 3

export function useRelayTreeMetrics() {
  const accounts = ref<Record<number, TreeAccountMetric>>({})
  const health = shallowRef<Record<number, number>>({})
  const provider = ref<number>()
  const loading = ref(false)
  let controller: AbortController | undefined

  function clear() {
    controller?.abort()
    controller = undefined
    accounts.value = {}
    health.value = {}
    provider.value = undefined
    loading.value = false
  }
  onBeforeUnmount(clear)

  function load(mapping: RelayPlanningMapping) {
    clear()
    const provider_id = mapping.provider_id
    if (!provider_id || mapping.platform.toLowerCase() !== 'openai') return
    controller = new AbortController()
    const { signal } = controller
    provider.value = provider_id
    const groups = [...new Set(mapping.group_ids.filter(id => id > 0))]
    const metrics = accounts.value

    // Each read owns different fields. Publish it as it finishes without
    // delaying the other reads or replacing data that has already arrived.
    loading.value = true
    void listAccountQuotas({ provider_id, platform: 'openai' }, signal).then(({ data }) => {
      if (signal.aborted) return
      for (const { account, observation } of data.data?.items ?? []) {
        const item: TreeAccountMetric = { email: account.email?.trim(), name: account.name?.trim() }
        for (const window of observation?.windows ?? []) {
          if (!Number.isFinite(window.used_percent)) continue
          const remaining = Math.max(0, Math.min(100, 100 - window.used_percent))
          if (window.window_seconds === 18000) item.used5h = remaining
          if (window.window_seconds === 604800) item.used7d = remaining
        }
        const reset = observation?.reset_credits?.available
        if (Number.isFinite(reset)) item.reset = reset
        metrics[account.id] = { ...metrics[account.id], ...item }
      }
    }).catch(() => {
      // Advisory. Leave quota and reset counts unknown on failure.
    }).finally(() => {
      if (!signal.aborted) loading.value = false
    })

    if (!groups.length) return
    void getOpsMonitoringGroups({ provider_id, window: '1h' }, signal).then(({ data }) => {
      if (signal.aborted) return
      const next: Record<number, number> = {}
      for (const group of data.data?.groups ?? []) {
        const score = group.overview?.health_score
        if (typeof score === 'number' && Number.isFinite(score)) next[group.group_id] = score
      }
      health.value = next
    }).catch(() => {
      // A missing health snapshot does not invalidate account observations.
    })

    let next = 0
    async function readCapacity() {
      while (!signal.aborted && next < groups.length) {
        const id = groups[next++]
        const result = await getOpsMonitoringGroupAccounts(id, { provider_id }, signal).catch(() => null)
        const page = result?.data.data
        if (!page || signal.aborted || page.group_id !== id) continue
        for (const account of page.accounts ?? []) {
          const metric: TreeAccountMetric = metrics[account.account_id] ?? {}
          if (Number.isFinite(account.current_concurrency)) metric.current = account.current_concurrency
          if (Number.isFinite(account.concurrency)) metric.max = account.concurrency
          metrics[account.account_id] = metric
        }
      }
    }
    for (let i = 0; i < Math.min(MAX_GROUP_READS, groups.length); i++) void readCapacity()
  }

  return { accounts, health, provider, loading, load, clear }
}
