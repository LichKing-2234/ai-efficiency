import client from './client'
import type {
  ApiResponse,
  UserUsageDashboardParams,
  UserUsageDashboardSnapshot,
  UserUsageGroupPoolUsageResponse,
  UserUsageGroupQuotaResponse,
  UserUsageKiroSnapshot,
  UserUsageStatsResponse,
  UsageStatsScope,
  UserRecentStats,
  PreviousUsageAverage,
} from '@/types'

export function getUserUsageDashboard(params: UserUsageDashboardParams, signal?: AbortSignal) {
  return client.get<ApiResponse<UserUsageDashboardSnapshot>>('/user/usage/dashboard', {
    params: { ...params, include_group_quotas: false },
    signal,
  })
}

function waitForStats(signal?: AbortSignal) {
  return new Promise<void>((resolve) => {
    const timer = setTimeout(finish, 2000)
    function finish() {
      clearTimeout(timer)
      signal?.removeEventListener('abort', finish)
      resolve()
    }
    signal?.addEventListener('abort', finish, { once: true })
  })
}

// Only an explicit pending reply continues the same read. Transport failures,
// denials and terminal section errors keep the normal manual retry behavior.
export async function getUserUsageStats(
  params: UserUsageDashboardParams,
  signal?: AbortSignal,
  onPending?: (previous?: PreviousUsageAverage) => void,
  scope: UsageStatsScope = 'all',
  refreshAfter?: string,
) {
  if (scope === 'recent') {
    signal?.throwIfAborted()
    return client.get<ApiResponse<UserUsageStatsResponse<UserRecentStats>>>('/user/usage/recent-stats', {
      params: { prepare_history: true },
      signal,
    })
  }
  const { start_date, end_date, granularity, timezone } = params
  const deadline = Date.now() + 200_000
  for (let attempt = 0; attempt < 25 && Date.now() < deadline; attempt++) {
    signal?.throwIfAborted()
    const response = await client.get<ApiResponse<UserUsageStatsResponse>>('/user/usage/stats', {
      params: {
        start_date, end_date, granularity, timezone,
        ...(attempt === 0 ? { prefer_previous: true } : {}),
        // Keep the exact timestamp, including sub-millisecond precision, across replicas.
        ...(refreshAfter ? { refresh_after: refreshAfter } : attempt === 0 ? { snapshot: true } : {}),
      },
      signal,
    })
    if (!response.data.data?.pending) return response
    signal?.throwIfAborted()
    onPending?.(response.data.data.previous)
    await waitForStats(signal)
  }
  throw new Error('Usage stats refresh timed out')
}

export function getUserUsageGroupQuotas(params: UserUsageDashboardParams, signal?: AbortSignal) {
  return client.get<ApiResponse<UserUsageGroupQuotaResponse>>('/user/usage/group-quotas', {
    params,
    signal,
  })
}

export function getUserKiroUsage(params: UserUsageDashboardParams, signal?: AbortSignal) {
  return client.get<ApiResponse<UserUsageKiroSnapshot>>('/user/usage/kiro', {
    params: { start_date: params.start_date, end_date: params.end_date, granularity: params.granularity, timezone: params.timezone },
    signal,
  })
}

export function getUserUsageGroupPoolUsage(
  params: UserUsageDashboardParams,
  signal?: AbortSignal,
  view?: 'snapshot' | 'live' | 'details',
) {
  return client.get<ApiResponse<UserUsageGroupPoolUsageResponse>>('/user/usage/group-pool-usage', {
    params: view ? { ...params, view } : params,
    signal,
  })
}
