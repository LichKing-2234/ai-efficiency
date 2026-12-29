import { describe, it, expect, vi, beforeEach } from 'vitest'

vi.mock('@/api/client', () => ({
  default: {
    get: vi.fn(),
  },
}))

import client from '@/api/client'
import { getUserUsageStats, getUserUsageDashboard, getUserUsageGroupPoolUsage, getUserUsageGroupQuotas } from '@/api/userUsage'

const mockClient = client as unknown as {
  get: ReturnType<typeof vi.fn>
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('user usage API', () => {
  const params = { start_date: '2026-06-01', end_date: '2026-06-06', granularity: 'day', timezone: 'UTC' } as const
  const pending = { data: { data: { available: false, pending: true, stats: null } } }

  it('hints at history preparation on the single recent read without fetching history or a date range', async () => {
    const controller = new AbortController()
    const ready = { data: { data: { available: true, stats: { requests: 2, average_duration_ms: 100 } } } }
    mockClient.get.mockResolvedValueOnce(ready)
    expect(await getUserUsageStats(params, controller.signal, undefined, 'recent')).toBe(ready)
    expect(mockClient.get).toHaveBeenCalledTimes(1)
    expect(mockClient.get).toHaveBeenCalledWith('/user/usage/recent-stats', {
      params: { prepare_history: true },
      signal: controller.signal,
    })
  })

  it('returns a snapshot in one check and keeps the requested generation across manual polls', async () => {
    vi.useFakeTimers()
    try {
      const asOf = '2026-07-15T13:23:17.123456789Z'
      const saved = { data: { data: { available: true, snapshot: { average_duration_ms: 0, as_of: asOf } } } }
      const ready = { data: { data: { available: true, stats: { average_duration_ms: 180 } } } }
      mockClient.get.mockResolvedValueOnce(saved).mockResolvedValueOnce(pending).mockResolvedValueOnce(ready)
      expect(await getUserUsageStats(params)).toBe(saved)
      expect(mockClient.get).toHaveBeenCalledTimes(1)
      expect(mockClient.get.mock.calls[0][1].params.snapshot).toBe(true)
      const read = getUserUsageStats(params, undefined, undefined, 'all', asOf)
      await vi.advanceTimersByTimeAsync(2000)
      expect(await read).toBe(ready)
      const manual = mockClient.get.mock.calls.slice(1).map(call => call[1].params)
      expect(manual).toEqual([
        { ...params, refresh_after: asOf, prefer_previous: true },
        { ...params, refresh_after: asOf },
      ])
    } finally {
      vi.useRealTimers()
    }
  })

  it('continues only pending stats and stops on a final result', async () => {
    vi.useFakeTimers()
    try {
      const controller = new AbortController()
      const ready = { data: { data: { available: true, stats: { rpm: 2 } } } }
      const onPending = vi.fn()
      const previous = { average_duration_ms: 321, as_of: '2026-07-01T00:00:00Z' }
      mockClient.get.mockResolvedValueOnce({ data: { data: { ...pending.data.data, previous } } })
        .mockResolvedValueOnce(pending).mockResolvedValueOnce(ready)
      const result = getUserUsageStats(params, controller.signal, onPending)
      await vi.advanceTimersByTimeAsync(1999)
      expect(mockClient.get).toHaveBeenCalledTimes(1)
      await vi.advanceTimersByTimeAsync(2001)
      expect(await result).toBe(ready)
      expect(onPending).toHaveBeenCalledTimes(2)
      expect(onPending).toHaveBeenNthCalledWith(1, previous)
      expect(onPending).toHaveBeenNthCalledWith(2, undefined)
      expect(mockClient.get).toHaveBeenCalledTimes(3)
      expect(mockClient.get.mock.calls[0]).toEqual([
        '/user/usage/stats', { params: { ...params, prefer_previous: true, snapshot: true }, signal: controller.signal },
      ])
      for (const call of mockClient.get.mock.calls.slice(1)) {
        expect(call).toEqual(['/user/usage/stats', { params, signal: controller.signal }])
      }
    } finally {
      vi.useRealTimers()
    }
  })

  it('cancels a scheduled recheck and never retries a failed or denied stats read', async () => {
    vi.useFakeTimers()
    try {
      const controller = new AbortController()
      const failed = { data: { data: { available: false, error: 'timeout' } } }
      mockClient.get.mockResolvedValueOnce(pending).mockResolvedValueOnce(failed).mockRejectedValueOnce(new Error('denied'))
      const result = getUserUsageStats(params, controller.signal)
      await vi.advanceTimersByTimeAsync(100)
      controller.abort()
      await expect(result).rejects.toMatchObject({ name: 'AbortError' })
      expect(vi.getTimerCount()).toBe(0)
      await expect(getUserUsageStats(params)).resolves.toBe(failed)
      await expect(getUserUsageStats(params)).rejects.toThrow('denied')
      expect(mockClient.get).toHaveBeenCalledTimes(3)
    } finally {
      vi.useRealTimers()
    }
  })

  it('bounds repeated pending replies even if they come back immediately', async () => {
    vi.useFakeTimers()
    try {
      mockClient.get.mockResolvedValue(pending)
      const result = expect(getUserUsageStats(params)).rejects.toThrow('timed out')
      await vi.runAllTimersAsync()
      await result
      expect(mockClient.get).toHaveBeenCalledTimes(25)
    } finally {
      vi.useRealTimers()
    }
  })

  it('calls the usage-only dashboard endpoint with params and an AbortSignal', async () => {
		mockClient.get.mockResolvedValue({ data: { data: { configured: false, trend: [], models: [] } } })
		const controller = new AbortController()
		await getUserUsageDashboard({
      start_date: '2026-06-01',
      end_date: '2026-06-06',
      granularity: 'day',
      timezone: 'Asia/Shanghai',
		}, controller.signal)
		expect(mockClient.get).toHaveBeenCalledWith('/user/usage/dashboard', {
			params: {
        start_date: '2026-06-01',
        end_date: '2026-06-06',
        granularity: 'day',
				timezone: 'Asia/Shanghai',
				include_group_quotas: false,
			},
			signal: controller.signal,
		})
	})

	it('calls the fresh quota endpoint with params and an AbortSignal', async () => {
		mockClient.get.mockResolvedValue({ data: { data: { group_quotas: { status: 'empty', groups: [] } } } })
		const controller = new AbortController()
		await getUserUsageGroupQuotas({
			start_date: '2026-06-01',
			end_date: '2026-06-06',
			granularity: 'day',
			timezone: 'Asia/Shanghai',
		}, controller.signal)
		expect(mockClient.get).toHaveBeenCalledWith('/user/usage/group-quotas', {
			params: {
				start_date: '2026-06-01',
				end_date: '2026-06-06',
				granularity: 'day',
				timezone: 'Asia/Shanghai',
			},
			signal: controller.signal,
		})
	})

	it('calls the OAuth pool usage endpoint with params and an AbortSignal', async () => {
		mockClient.get.mockResolvedValue({ data: { data: { group_pool_usage: { status: 'empty', groups: [] } } } })
		const controller = new AbortController()
		await getUserUsageGroupPoolUsage({
			start_date: '2026-06-01',
			end_date: '2026-06-06',
			granularity: 'day',
			timezone: 'Asia/Shanghai',
		}, controller.signal)
		expect(mockClient.get).toHaveBeenCalledWith('/user/usage/group-pool-usage', {
			params: {
				start_date: '2026-06-01',
				end_date: '2026-06-06',
				granularity: 'day',
				timezone: 'Asia/Shanghai',
			},
			signal: controller.signal,
		})
	})
})
