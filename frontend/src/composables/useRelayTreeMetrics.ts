import { computed, onBeforeUnmount, ref, shallowRef } from 'vue'
import { useQuotaReadings } from './useQuotaReadings'
import { formatBeijingDateTime } from '@/utils/opsMonitoring'
import { listAccountQuotas, type AccountQuotaItem } from '@/api/accountQuota'
import { getOpsMonitoringGroupAccounts, getOpsMonitoringGroups } from '@/api/opsMonitoring'
import type { RelayPlanningMapping } from '@/api/relayPlanning'

export interface TreeAccountMetric {
  current?: number
  max?: number
  used5h?: number
  used7d?: number
  reset?: number
  quotaAt?: string
  resetAt?: string
  capacityAt?: string
  email?: string
  name?: string
}

// Keep room for foreground requests when an assignment contains many groups.
const MAX_GROUP_READS = 3

function validCapacity(value: number | null) {
  return value !== null && Number.isInteger(value) && value >= 0 ? value : undefined
}

export function useRelayTreeMetrics() {
  const capacity = ref<Record<number, TreeAccountMetric>>({})
  const items = shallowRef<AccountQuotaItem[]>([])
  const quotas = useQuotaReadings(() => items.value)
  const accounts = computed(() => {
    const metrics = { ...capacity.value }
    for (const [id, { account, windows, observed, reset, creditTime }] of quotas.value) {
      const row: TreeAccountMetric = {
        ...metrics[id], email: account.email?.trim(), name: account.name?.trim(),
        reset: reset?.available, quotaAt: formatBeijingDateTime(observed), resetAt: formatBeijingDateTime(creditTime),
      }
      for (const window of windows) {
        const remaining = Math.max(0, 100 - window.used_percent)
        if (window.window_seconds === 18000) row.used5h = remaining
        if (window.window_seconds === 604800) row.used7d = remaining
      }
      metrics[id] = row
    }
    return metrics
  })
  const healthAt = ref('')
  const health = shallowRef<Record<number, number>>({})
  const provider = ref<number>()
  const loading = ref(false)
  let controller: AbortController | undefined

  let healthRetry: ReturnType<typeof setTimeout> | undefined

  function clear() {
    clearTimeout(healthRetry)
    controller?.abort()
    controller = undefined
    capacity.value = {}
    items.value = []
    healthAt.value = ''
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
    const observedAt = new Map<number, number>()

    // Each read owns different fields. Publish it as it finishes without
    // delaying the other reads or replacing data that has already arrived.
    loading.value = true
    void listAccountQuotas({ provider_id, platform: 'openai' }, signal).then(({ data }) => {
      if (signal.aborted) return
      const page = data.data
      if (!page || (page.provider_id != null && page.provider_id !== provider_id) || (page.platform && page.platform !== 'openai')) return
      items.value = page.items ?? []
    }).catch(() => {
      // Advisory. Leave quota and reset counts unknown on failure.
    }).finally(() => {
      if (!signal.aborted) loading.value = false
    })

    if (!groups.length) return
    async function readHealth(retry = true) {
      const result = await getOpsMonitoringGroups({ provider_id, window: '1h' }, signal).catch(() => null)
      const page = result?.data.data
      if (signal.aborted || !page || page.provider_id !== provider_id || page.window !== '1h') return
      if (page.refreshing) {
        if (retry) healthRetry = setTimeout(() => void readHealth(false), 3000)
        return
      }
      const stamp = formatBeijingDateTime(page.as_of)
      if (!stamp) return
      const scores: Record<number, number> = {}
      for (const group of page.groups ?? []) {
        const score = group.overview?.health_score
        if (group.status === 'ok' && !group.error && typeof score === 'number' && score >= 0 && score <= 100) scores[group.group_id] = score
      }
      healthAt.value = stamp
      health.value = scores
    }
    void readHealth()

    let next = 0
    async function readCapacity() {
      while (!signal.aborted && next < groups.length) {
        const id = groups[next++]
        const result = await getOpsMonitoringGroupAccounts(id, { provider_id }, signal).catch(() => null)
        const page = result?.data.data
        if (!page || signal.aborted || page.group_id !== id) continue
        for (const account of page.accounts ?? []) {
          const stamp = Date.parse(page.as_of)
          const id = account.account_id
          const previous = observedAt.get(id)
          if (previous !== undefined && (!Number.isFinite(stamp) || stamp < previous)) continue
          if (Number.isFinite(stamp)) observedAt.set(id, stamp)
          capacity.value[id] = {
            current: validCapacity(account.current_concurrency),
            max: validCapacity(account.concurrency),
            capacityAt: formatBeijingDateTime(page.as_of),
          }
        }
      }
    }
    for (let i = 0; i < Math.min(MAX_GROUP_READS, groups.length); i++) void readCapacity()
  }

  return { accounts, health, healthAt, provider, loading, load, clear }
}
