import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'
import { ElMessage } from 'element-plus'
import { AxiosHeaders, type AxiosResponse } from 'axios'
import { useAuthStore } from '@/stores/auth'
import DashboardView from '@/views/DashboardView.vue'
import { setLocale } from '@/i18n'
import { getUserUsageDashboard, getUserUsageGroupPoolUsage, getUserUsageGroupQuotas, getUserUsageStats } from '@/api/userUsage'
import { getTeamUsageScope } from '@/api/teamUsage'
import { withTeleportedContent } from './helpers/teleport'
import type { ApiResponse } from '@/types'

vi.mock('@/api/user', () => ({
  getUserProviders: vi.fn(),
}))

vi.mock('@/api/userUsage', () => ({
  getUserUsageDashboard: vi.fn(() => Promise.resolve({
    data: {
      data: {
        configured: false,
        range: { start_date: '2026-06-01', end_date: '2026-06-06', granularity: 'day', timezone: 'Asia/Shanghai' },
        stats: null,
        trend: [],
        models: [],
      },
    },
  })),
  getUserUsageStats: vi.fn(() => Promise.resolve({
    data: { data: { stats: null, available: false, error: 'unavailable' } },
  })),
  getUserUsageGroupQuotas: vi.fn(() => Promise.resolve({
    data: {
      data: {
        group_quotas: { status: 'empty', unit_label: 'USD', groups: [] },
        quota_freshness: { as_of: '2026-07-15T08:00:00Z', cache_status: 'uncached', source_status: 'ok' },
      },
    },
  })),
  getUserUsageGroupPoolUsage: vi.fn(() => Promise.resolve({
    data: {
      data: {
        group_pool_usage: { status: 'empty', groups: [] },
        pool_usage_freshness: { as_of: null, cache_status: 'uncached', source_status: 'ok' },
      },
    },
  })),
  getUserKiroUsage: vi.fn(() => Promise.resolve({ data: { data: null } })),
}))

vi.mock('@/api/ownerAccounts', () => ({
  getOwnerAccountScope: vi.fn(() => Promise.resolve({ data: { data: { account_count: 0, mutations_enabled: false } } })),
}))

vi.mock('@/api/teamUsage', () => ({
  getTeamUsageScope: vi.fn(() => Promise.resolve({
    data: {
      data: {
        is_representative: true,
        departments: [{ external_id: 'department-alpha', name: 'Department Alpha', display_path: 'Department Alpha', subtree_member_count: 2, matched_user_count: 2 }],
      },
    },
  })),
  listTeamUsageSubjects: vi.fn(() => Promise.resolve({
    data: {
      data: {
        page: 1,
        page_size: 50,
        total: 1,
        subjects: [
          { subject_type: 'self', user_id: 100, display_name: 'Me', email: 'alice@example.com', selectable: true },
        ],
      },
    },
  })),
  getTeamUsageSubjectDashboard: vi.fn(),
  getTeamUsageSubjectCredits: vi.fn(() => Promise.resolve({ data: { data: null } })),
  getTeamUsageAudit: vi.fn(() => Promise.resolve({
    data: { data: { items: [], page: 1, page_size: 20, total: 0 } },
  })),
  updateTeamUsageRateMultiplier: vi.fn(),
}))

vi.mock('@/api/workItems', () => ({
  getWorkItemCounts: vi.fn().mockResolvedValue({ data: { data: {} } }),
}))

vi.mock('@/api/quotaReset', () => ({
  getQuotaResetOptions: vi.fn(),
  createQuotaResetRequest: vi.fn(),
}))

vi.mock('@/api/auth', () => ({
  login: vi.fn(),
  getMe: vi.fn(),
  devLogin: vi.fn(),
}))

vi.mock('@/components/charts/LineChartCanvas.vue', () => ({
  __esModule: true,
  default: {
    props: ['data', 'options'],
    template: '<div data-test="line-chart" :data-chart="JSON.stringify(data)" :data-options="JSON.stringify(options)" />',
  },
}))

vi.mock('@/components/charts/DoughnutChartCanvas.vue', () => ({
  __esModule: true,
  default: {
    props: ['data', 'options'],
    template: '<div data-test="doughnut-chart" :data-chart="JSON.stringify(data)" :data-options="JSON.stringify(options)" />',
  },
}))

const usageSnapshot = {
  configured: true,
  range: { start_date: '2026-06-01', end_date: '2026-06-06', granularity: 'day', timezone: 'Asia/Shanghai' },
  stats: {
    total_requests: 100,
    total_input_tokens: 10000,
    total_output_tokens: 5000,
    total_cache_creation_tokens: 200,
    total_cache_read_tokens: 300,
    total_tokens: 15500,
    total_cost: 2.5,
    total_actual_cost: 2,
    today_requests: 12,
    today_input_tokens: 1000,
    today_output_tokens: 500,
    today_cache_creation_tokens: 20,
    today_cache_read_tokens: 30,
    today_tokens: 1550,
    today_cost: 0.25,
    today_actual_cost: 0.2,
    average_duration_ms: 850,
    rpm: 2,
    tpm: 3000,
  },
  trend: [{ date: '2026-06-06', requests: 12, input_tokens: 1000, output_tokens: 500, cache_creation_tokens: 20, cache_read_tokens: 30, total_tokens: 1550, cost: 0.25, actual_cost: 0.2 }],
  models: [{ model: 'example-model', requests: 12, input_tokens: 1000, output_tokens: 500, cache_creation_tokens: 20, cache_read_tokens: 30, total_tokens: 1550, cost: 0.25, actual_cost: 0.2 }],
  group_quotas: { status: 'empty', unit_label: 'USD', message: '', groups: [] },
  usage_freshness: {
    as_of: '2026-07-15T08:00:00Z',
    fresh_until: '2026-07-15T08:00:27Z',
    stale_until: '2026-07-15T08:01:48Z',
    cache_status: 'miss',
    source_status: 'ok',
  },
}

const usageSnapshotWithQuotas = {
  ...usageSnapshot,
  group_quotas: {
    status: 'ok',
    unit_label: 'USD',
    message: '',
    groups: [
      { group_id: '42', group_name: 'Group Alpha', platform: 'openai', used_amount: 32.4, quota_amount: 100, is_unlimited: false, quota_source: 'api_key' },
      { group_id: '43', group_name: 'Group Beta', platform: 'anthropic', used_amount: 18.2, quota_amount: null, is_unlimited: true, quota_source: '' },
    ],
  },
}

function quotaResponse(groupQuotas: any) {
  return {
    data: {
      data: {
        group_quotas: groupQuotas,
        quota_freshness: { as_of: '2026-07-15T08:00:00Z', cache_status: 'uncached', source_status: 'ok' },
      },
    },
  }
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

function createTestRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: DashboardView },
      { path: '/usage', name: 'Usage', component: DashboardView },
      { path: '/usage/members/:user_id', name: 'UsageMember', component: DashboardView },
      { path: '/usage/team', name: 'UsageTeam', component: { template: '<div>Team Usage</div>' } },
      { path: '/usage/quota-reset', name: 'UsageQuotaReset', component: { template: '<div>Quota Reset</div>' } },
      { path: '/work-items', name: 'WorkItems', component: { template: '<div>Work Items</div>' } },
      { path: '/login', component: { template: '<div>Login</div>' } },
      { path: '/repos', component: { template: '<div>Repos</div>' } },
      { path: '/user', component: { template: '<div>User</div>' } },
      { path: '/settings', component: { template: '<div>Settings</div>' } },
    ],
  })
}

enableAutoUnmount(afterEach)

describe('compact personal usage summary', () => {
  const summary = '[data-testid="compact-usage-summary"]'
  const requests = '[data-testid="usage-range-requests"]'
  const duration = '[data-testid="usage-stats-duration"]'
  const requestsSlot = '[data-testid="compact-usage-requests-slot"]'
  const recentSlot = '[data-testid="compact-usage-recent-slot"]'
  const requestsState = '[data-testid="compact-usage-requests-state"]'
  const recentState = '[data-testid="compact-usage-recent-state"]'
  const statsStatus = '[data-testid="personal-stats-status"]'
  const reset = '[data-testid="open-quota-reset-request"]'
  const pool = '[data-testid="usage-group-quotas"]'
  const dashboard = vi.mocked(getUserUsageDashboard)
  const stats = vi.mocked(getUserUsageStats)
  const quota = vi.mocked(getUserUsageGroupQuotas)
  function response<T>(data: T): AxiosResponse<ApiResponse<T>> {
    return { data: { code: 0, data }, status: 200, statusText: 'OK', headers: {}, config: { headers: new AxiosHeaders() } }
  }
  const rangeResponse = (requests: number) => response({
    ...usageSnapshot, trend: [{ ...usageSnapshot.trend[0]!, requests }],
  })
  const recentResponse = (count = 5, average: number | null = 345) => response({
    available: true, stats: { requests: count, average_duration_ms: average,
      duration_samples: average === null ? 0 : count, rpm: count > 0 ? 1 : 0, tpm: count > 0 ? 100 : 0 },
  })

  function viewport(initial: number) {
    type Listener = (event: { matches: boolean }) => void
    let width = initial
    const queries = new Map<Listener, number>()
    vi.stubGlobal('matchMedia', (query: string) => {
      const minimum = Number(query.match(/min-width: (\d+)px/)?.[1] ?? Infinity)
      return {
        get matches() { return width >= minimum },
        addEventListener(_event: string, listener: Listener) { queries.set(listener, minimum) },
        removeEventListener(_event: string, listener: Listener) { queries.delete(listener) },
      }
    })
    return async (next: number) => {
      width = next
      for (const [listener, minimum] of queries) listener({ matches: next >= minimum })
      await settle()
    }
  }

  async function settle() {
    await flushPromises()
    await vi.dynamicImportSettled()
    await flushPromises()
  }

  async function open(path = '/usage') {
    const router = createTestRouter()
    await router.push(path)
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await settle()
    return wrapper
  }

  beforeEach(async () => {
    viewport(390)
    localStorage.setItem('ae.usage.window', '30d')
    await setLocale('en-US')
    vi.clearAllMocks()
    dashboard.mockReset().mockResolvedValue(rangeResponse(720))
    stats.mockReset().mockResolvedValue(recentResponse())
    quota.mockReset().mockResolvedValue(response(quotaResponse(usageSnapshotWithQuotas.group_quotas).data.data))
  })

  afterEach(async () => {
    vi.unstubAllGlobals()
    localStorage.removeItem('ae.usage.window')
    stats.mockReset().mockResolvedValue(response({ stats: null, available: false, error: 'unavailable' }))
    await setLocale('en-US')
  })

  it.each(['range', 'recent'] as const)('keeps both slots and the quota action mounted when %s completes first', async first => {
    const range = deferred<Awaited<ReturnType<typeof getUserUsageDashboard>>>()
    const recent = deferred<Awaited<ReturnType<typeof getUserUsageStats>>>()
    dashboard.mockReturnValueOnce(range.promise)
    stats.mockReturnValueOnce(recent.promise)
    const page = await open()
    const top = page.get(summary)
    const firstSlot = top.get(requestsSlot).element
    const secondSlot = top.get(recentSlot).element
    const resetAction = page.get(reset).element
    expect(top.get(requestsState).text()).toContain('Updating')
    expect(top.get(recentState).text()).toContain('Updating')
    expect(top.find('section').exists()).toBe(false)
    if (first === 'range') range.resolve(rangeResponse(720))
    else recent.resolve(recentResponse())
    await settle()
    expect(top.get(requestsSlot).element).toBe(firstSlot)
    expect(top.get(recentSlot).element).toBe(secondSlot)
    expect(page.get(reset).element).toBe(resetAction)
    expect(top.get(first === 'range' ? recentState : requestsState).text()).toContain('Updating')
    expect(top.find(first === 'range' ? requestsState : recentState).exists()).toBe(false)
    expect(top.find(requests).exists()).toBe(first === 'range')
    expect(top.find(duration).exists()).toBe(first === 'recent')
    range.resolve(rangeResponse(720))
    recent.resolve(recentResponse())
    await settle()
    expect(top.get(requestsSlot).element).toBe(firstSlot)
    expect(top.get(recentSlot).element).toBe(secondSlot)
    expect(page.get(reset).element).toBe(resetAction)
    expect(top.find(requestsState).exists()).toBe(false)
    expect(top.find(recentState).exists()).toBe(false)
    expect(top.get(requests).text()).toContain('720')
    expect(top.get(duration).text()).toContain('Last 5 min')
    expect(top.get(duration).text()).toContain('345ms')
    expect(page.findAll(requests)).toHaveLength(1)
    expect(page.findAll(duration)).toHaveLength(1)
    expect(top.find('[role="status"], [aria-live]').exists()).toBe(false)
    expect(top.find('button, input, a[href], [tabindex]').exists()).toBe(false)
    expect(page.get('[data-test="range-custom-start"]').attributes('aria-label')).toBe('From')
    expect(page.get('[data-test="range-custom-end"]').element.compareDocumentPosition(top.element)
      & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(top.element.compareDocumentPosition(page.get(pool).element) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(page.get(reset).text()).toBeTruthy()
    expect([dashboard.mock.calls.length, stats.mock.calls.length, quota.mock.calls.length]).toEqual([1, 1, 1])
  })

  it('reuses the same readouts across 767 and 768 pixels', async () => {
    const resize = viewport(767)
    const page = await open()
    const top = page.get(summary)
    const range = top.get(requests).element
    const average = top.get(duration).element
    await resize(768)
    expect(top.find('section').exists()).toBe(false)
    expect(page.get(requests).element).toBe(range)
    expect(page.get(duration).element).toBe(average)
    await resize(767)
    expect(top.get(requests).element).toBe(range)
    expect(top.get(duration).element).toBe(average)
    expect([dashboard.mock.calls.length, stats.mock.calls.length]).toEqual([1, 1])
  })

  it('does not carry either the 30-day total or the late 7-day total into Today', async () => {
    const seven = deferred<Awaited<ReturnType<typeof getUserUsageDashboard>>>()
    const today = deferred<Awaited<ReturnType<typeof getUserUsageDashboard>>>()
    const page = await open()
    dashboard.mockReturnValueOnce(seven.promise).mockReturnValueOnce(today.promise)
    await page.get('[data-test="range-7d"]').trigger('click')
    await settle()
    const top = page.get(summary)
    expect(top.find(requests).exists()).toBe(false)
    expect(top.get(requestsState).text()).toContain('7 Days Requests')
    expect(top.get(requestsState).text()).toContain('Updating')
    expect(top.get(requestsState).text()).not.toContain('720')
    expect(top.get(duration).text()).toContain('345ms')
    await page.get('[data-test="range-today"]').trigger('click')
    today.resolve(rangeResponse(9))
    await settle()
    seven.resolve(rangeResponse(79))
    await settle()
    expect(top.get(requests).text()).toMatch(/Today Requests\s*9$/)
    expect(top.get(duration).text()).toContain('Last 5 min')
    expect(dashboard).toHaveBeenCalledTimes(3)
    expect(stats).toHaveBeenCalledTimes(1)
  })

  it('shows the completed 7-day total under its selected range in Chinese', async () => {
    await setLocale('zh-CN')
    try {
      const page = await open()
      dashboard.mockResolvedValueOnce(rangeResponse(70))
      await page.get('[data-test="range-7d"]').trigger('click')
      await settle()
      const top = page.get(summary)
      expect(top.get(requests).text()).toMatch(/7 天请求\s*70$/)
      expect(top.get(duration).text()).toContain('近 5 分钟')
      expect(top.get(duration).text()).toContain('345ms')
      expect(stats).toHaveBeenCalledTimes(1)
    } finally {
      await setLocale('en-US')
    }
  })

  it.each([[0, 'No requests'], [3, 'No timing data']] as const)(
    'distinguishes an empty range and an empty recent timing sample (%s requests)', async (count, message) => {
      dashboard.mockResolvedValueOnce(response({ ...usageSnapshot, trend: [] }))
      stats.mockResolvedValueOnce(recentResponse(count, null))
      const top = (await open()).get(summary)
      expect(top.get(requests).get('p:nth-child(2)').text()).toBe('No requests')
      expect(top.get(duration).text()).toContain(message)
      expect(top.get(duration).text()).not.toContain('0ms')
    },
  )

  it.each([
    ['E1', 'zh-CN', true, '暂无请求', '暂无请求'],
    ['E2', 'en-US', true, 'No requests', 'No requests'],
    ['Z1', 'zh-CN', false, '0', '0ms'],
    ['Z2', 'en-US', false, '0', '0ms'],
  ] as const)('%s differentiates a successful empty trend from a returned zero', async (_case, locale, empty, total, timing) => {
    await setLocale(locale)
    const zero = { date: usageSnapshot.trend[0]!.date, requests: 0, input_tokens: 0, output_tokens: 0,
      cache_creation_tokens: 0, cache_read_tokens: 0, total_tokens: 0, cost: 0, actual_cost: 0 }
    dashboard.mockResolvedValueOnce(response({ ...usageSnapshot, stats: null, models: [], trend: empty ? [] : [zero] }))
    stats.mockResolvedValueOnce(recentResponse(empty ? 0 : 20, empty ? null : 0))
    const page = await open()
    const top = page.get(summary)
    expect(top.get(requests).get('p:nth-child(2)').text()).toBe(total)
    expect(top.get(duration).get('p:nth-child(2)').text()).toBe(timing)
    expect(page.findAll(requests)).toHaveLength(1)
    expect(top.find(requestsState).exists()).toBe(false)
    expect([dashboard.mock.calls.length, stats.mock.calls.length]).toEqual([1, 1])
  })

  it.each([
    ['P1', 'zh-CN', 390, '在下方响应统计中重试', '暂不可用', '只重试统计'],
    ['P2', 'en-US', 390, 'Retry under Response stats', 'Unavailable', 'Retry stats'],
  ] as const)('%s keeps one recent failure announcement and recovers in the original slot', async (_case, locale, width, hint, unavailable, retryLabel) => {
    await setLocale(locale)
    viewport(width)
    const retryResult = deferred<Awaited<ReturnType<typeof getUserUsageStats>>>()
    stats.mockRejectedValueOnce({ response: { status: 503 } }).mockReturnValueOnce(retryResult.promise)
    const page = await open()
    const top = page.get(summary)
    const slot = top.get(recentSlot).element
    const status = page.get(statsStatus)
    const retry = status.get('button')
    expect(top.get(requests).text()).toContain('720')
    expect(top.get(recentState).text()).toContain(hint)
    expect(top.get(recentState).text()).not.toContain(unavailable)
    expect(top.find('[aria-live], [role="status"]').exists()).toBe(false)
    expect(status.get('[aria-live="polite"]').text()).toContain(unavailable)
    expect(page.find(duration).exists()).toBe(false)
    expect(retry.text()).toBe(retryLabel)
    expect(stats).toHaveBeenCalledTimes(1)

    await retry.trigger('click')
    await settle()
    expect(top.get(recentSlot).element).toBe(slot)
    expect(top.find(duration).exists()).toBe(false)
    expect(top.get(recentState).text()).not.toContain(hint)
    expect(retry.attributes('disabled')).toBeDefined()
    retryResult.resolve(recentResponse())
    await settle()
    expect(top.get(recentSlot).element).toBe(slot)
    expect(top.get(duration).text()).toContain('345ms')
    expect(top.find(recentState).exists()).toBe(false)
    expect(status.get('button').element).toBe(retry.element)
    expect(status.get('[aria-live="polite"]').text()).not.toContain(unavailable)
    expect([dashboard.mock.calls.length, stats.mock.calls.length]).toEqual([1, 2])
  })

  it('preserves a specific incomplete-window explanation alongside the retry', async () => {
    stats.mockResolvedValueOnce(response({ available: false, error: 'incomplete', stats: null }))
    const page = await open()
    expect(page.get(recentState).text()).toContain('Retry under Response stats')
    expect(page.get(duration).text()).toContain('Incomplete 5-minute window')
    expect(page.get(statsStatus).get('button').text()).toBe('Retry stats')
  })

  it('preserves the desktop empty total and its original stats error card', async () => {
    viewport(768)
    dashboard.mockResolvedValueOnce(response({ ...usageSnapshot, trend: [] }))
    stats.mockRejectedValueOnce({ response: { status: 503 } })
    const page = await open()
    const top = page.get(summary)
    expect(top.find('section').exists()).toBe(false)
    expect(top.find(recentState).exists()).toBe(false)
    expect(page.get(requests).get('p:nth-child(2)').text()).toBe('0')
    expect(page.get(duration).text()).toContain('Stats are unavailable')
  })

  it('leaves failed and pending reads in their original status and promotes their successful retries', async () => {
    dashboard.mockResolvedValueOnce(response({ ...usageSnapshot, trend: [], section_errors: { trend: 'unavailable' } }))
    stats.mockRejectedValueOnce(new Error('Synthetic timeout'))
    const page = await open()
    const top = page.get(summary)
    expect(top.find('section').exists()).toBe(false)
    expect(top.get(requestsState).text()).toContain('Unavailable')
    expect(top.get(recentState).text()).toContain('Retry under Response stats')
    expect(top.text()).not.toContain('Updating')
    expect(page.find(duration).exists()).toBe(false)
    expect(page.get(statsStatus).get('[aria-live="polite"]').text()).toContain('Unavailable')
    expect(page.find(pool).exists()).toBe(true)
    const retry = deferred<Awaited<ReturnType<typeof getUserUsageDashboard>>>()
    dashboard.mockReturnValueOnce(retry.promise)
    await page.get('[data-testid="personal-trend-status"] button').trigger('click')
    await settle()
    expect(top.find(requests).exists()).toBe(false)
    expect(top.get(requestsState).text()).toContain('Updating')
    retry.resolve(rangeResponse(720))
    await settle()
    expect(top.get(requests).text()).toContain('720')
    expect(top.find(duration).exists()).toBe(false)
    await page.get('[data-testid="personal-stats-status"] button').trigger('click')
    await settle()
    expect(top.get(duration).text()).toContain('345ms')
  })

  it('does not present retained failed or stale data as a compact current reading', async () => {
    const page = await open()
    const top = page.get(summary)
    dashboard.mockResolvedValueOnce(response({ ...usageSnapshot,
      usage_freshness: { ...usageSnapshot.usage_freshness, cache_status: 'stale' } }))
    stats.mockRejectedValueOnce(new Error('Synthetic timeout'))
    await page.get('[data-testid="personal-trend-status"] button').trigger('click')
    await page.get('[data-testid="personal-stats-status"] button').trigger('click')
    await settle()
    expect(top.find('section').exists()).toBe(false)
    expect(top.get(requestsState).text()).toContain('Unavailable')
    expect(top.get(recentState).text()).toContain('Retry under Response stats')
    expect(top.text()).not.toContain('345ms')
    expect(page.find('[data-testid="usage-stale-marker"]').exists()).toBe(true)
    expect(page.get(duration).text()).toContain('345ms')
    expect(page.get('[data-testid="personal-stats-status"]').text()).toContain('Update failed')
  })

  it('keeps all-time data in the original card and restores the recent reading when selected again', async () => {
    const page = await open()
    const top = page.get(summary)
    const scope = () => page.get('[data-testid="personal-stats-scope"]')
    stats.mockResolvedValueOnce(recentResponse(12, 876))
    await scope().findAll('input[type="radio"]')[1]!.setValue()
    await settle()
    expect(top.get(requests).text()).toContain('720')
    expect(top.find(duration).exists()).toBe(false)
    expect(top.find(recentState).exists()).toBe(false)
    expect(page.get(duration).text()).toContain('All time')
    expect(page.get(duration).text()).toContain('876ms')
    await scope().findAll('input[type="radio"]')[0]!.setValue()
    await settle()
    expect(top.get(duration).text()).toContain('345ms')
    expect(stats).toHaveBeenCalledTimes(3)
  })

  it('retains the distinct member scope and never issues a personal recent read there', async () => {
    const { getTeamUsageSubjectDashboard } = await import('@/api/teamUsage')
    vi.mocked(getTeamUsageSubjectDashboard).mockResolvedValueOnce(response({
      ...usageSnapshot,
      subject: { user_id: 225, subject_type: 'member', display_name: 'Pat', email: 'pat@example.com', selectable: true },
      subject_subscription_groups: [],
    }))
    const page = await open('/usage/members/225')
    expect(page.find(summary).exists()).toBe(false)
    expect(page.get(duration).text()).toContain('850ms')
    expect(page.get(duration).text()).not.toContain('Last 5 min')
    expect(page.find('[data-testid="open-quota-reset-request"]').exists()).toBe(false)
    expect(stats).not.toHaveBeenCalled()
  })
})

describe('DashboardView', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    setLocale('en-US')
    vi.clearAllMocks()
    ;(getUserUsageDashboard as any).mockReset().mockResolvedValue({ data: { data: usageSnapshot } })
    ;(getUserUsageGroupQuotas as any).mockReset().mockResolvedValue({
      data: {
        data: {
          group_quotas: { status: 'empty', unit_label: 'USD', groups: [] },
          quota_freshness: { as_of: '2026-07-15T08:00:00Z', cache_status: 'uncached', source_status: 'ok' },
        },
      },
    })
    ;(getUserUsageGroupPoolUsage as any).mockReset().mockResolvedValue({
      data: {
        data: {
          group_pool_usage: { status: 'empty', groups: [] },
          pool_usage_freshness: { as_of: null, cache_status: 'uncached', source_status: 'ok' },
        },
      },
    })
    ;(getTeamUsageScope as any).mockReset().mockResolvedValue({
      data: { data: { is_representative: true, departments: [] } },
    })
  })

  it('renders usage before representative scope and quota finish loading', async () => {
    const { getUserUsageDashboard, getUserUsageGroupQuotas } = await import('@/api/userUsage')
    const { getTeamUsageScope } = await import('@/api/teamUsage')
    const quota = deferred<any>()
    const scope = deferred<any>()
    ;(getUserUsageDashboard as any).mockResolvedValue({ data: { data: usageSnapshot } })
    ;(getUserUsageGroupQuotas as any).mockReturnValue(quota.promise)
    ;(getTeamUsageScope as any).mockReturnValue(scope.promise)

    const router = createTestRouter()
    await router.push('/usage')
    await router.isReady()
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()
    await vi.dynamicImportSettled()
    await flushPromises()

    expect(wrapper.text()).toContain('30 Days Requests')
    expect(wrapper.text()).toContain('1.55K')
    expect(wrapper.find('a[href="/usage/team"]').exists()).toBe(false)
    expect(getUserUsageGroupQuotas).toHaveBeenCalledTimes(1)
  })

  it('shows successful quota cards while the personal snapshot is pending or fails with a 502', async () => {
    const usage = deferred<any>()
    ;(getUserUsageDashboard as any).mockReturnValueOnce(usage.promise)
    ;(getUserUsageGroupQuotas as any).mockResolvedValueOnce(quotaResponse(usageSnapshotWithQuotas.group_quotas))

    const router = createTestRouter()
    await router.push('/usage')
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await vi.dynamicImportSettled()
    await flushPromises()
    expect(wrapper.text()).toContain('Group Alpha')

    usage.reject({ response: { status: 502 } })
    await flushPromises()
    expect(wrapper.text()).toContain('Usage service is temporarily busy')
    expect(wrapper.text()).toContain('Group Alpha')
    expect(wrapper.find('[data-testid="usage-error-retry"]').exists()).toBe(true)
  })

  it('does not mix 30-day results with a new 7-day selection after failure', async () => {
    const router = createTestRouter()
    await router.push('/usage')
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await vi.dynamicImportSettled()
    await flushPromises()
    expect(wrapper.text()).toContain('1.55K')
    ;(getUserUsageDashboard as any).mockRejectedValueOnce({ response: { status: 502 } })

    await wrapper.get('[data-test="range-7d"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Usage service is temporarily busy')
    expect(wrapper.text()).not.toContain('1.55K')
    expect(wrapper.text()).not.toContain('example-model')
  })

  it('retains the dated all-time snapshot through manual refresh, timeout and retry', async () => {
    const change = deferred<any>()
    const asOf = '2026-07-15T10:00:00.123456789Z'
    const stats = vi.mocked(getUserUsageStats)
    const saved = { average_duration_ms: 1250, as_of: asOf, rpm: 7, tpm: 500, rates_as_of: '2026-07-15T12:00:00Z' }
    ;(stats as any).mockResolvedValueOnce({ data: { data: { available: true, stats: { average_duration_ms: 120, rpm: 2, tpm: 80 } } } })
      .mockResolvedValueOnce({ data: { data: { available: true, stats: null, snapshot: saved, as_of: asOf, cache_status: 'snapshot' } } })
      .mockImplementationOnce((_: unknown, _signal: AbortSignal, pending: () => void) => {
        pending()
        return change.promise
      })
      .mockResolvedValueOnce({ data: { data: { available: true, stats: usageSnapshot.stats, as_of: '2026-07-15T12:01:00Z' } } })
    const router = createTestRouter()
    await router.push('/usage')
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await vi.dynamicImportSettled()
    await flushPromises()
    const status = () => wrapper.get('[data-testid="personal-stats-status"]')
    const card = () => wrapper.get('[data-testid="usage-stats-duration"]').text()
    expect(card()).toContain('120ms')
    await status().findAll('input[type="radio"]')[1].setValue()
    await flushPromises()
    expect(card()).toContain('1.25s')
    expect(card()).toContain('RPM 7')
    expect(status().text()).toContain('snapshot')
    expect(status().get('time').attributes('datetime')).toBe(asOf)
    expect(status().get('button').attributes('disabled')).toBeUndefined()
    await status().get('button').trigger('click')
    expect(stats.mock.calls[2][4]).toBe(asOf)
    expect(card()).toContain('1.25s')
    expect(status().get('button').attributes('disabled')).toBeDefined()
    change.resolve({ data: { data: { available: false, error: 'timeout' } } })
    await flushPromises()
    expect(status().text()).toContain('Update failed')
    expect(status().get('time').attributes('datetime')).toBe(asOf)
    expect(card()).toContain('1.25s')
    await status().get('button').trigger('click')
    await flushPromises()
    expect(stats.mock.calls[3][4]).toBe(asOf)
    expect(card()).toContain('850ms')
    expect(status().get('time').attributes('datetime')).toBe('2026-07-15T12:01:00Z')
    wrapper.unmount()
  })

  it('collects an older snapshot once, keeps the range independent and clears the result on denial', async () => {
    const router = createTestRouter()
    await router.push('/usage')
    const stats = vi.mocked(getUserUsageStats)
    const snapshot = (average: number) => ({
      data: { data: { available: true, stats: null, snapshot: {
        average_duration_ms: average, as_of: '2026-07-15T10:00:00Z', rpm: 2, tpm: 50, rates_as_of: '2026-07-15T11:00:00Z',
      } } },
    })
    ;(stats as any).mockResolvedValueOnce({ data: { data: { available: true, stats: { average_duration_ms: 120, rpm: 2, tpm: 80 } } } })
      .mockResolvedValueOnce(snapshot(0))
      .mockResolvedValueOnce(snapshot(560))
      .mockRejectedValueOnce({ response: { status: 403 } })
    vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout'] })
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    try {
      await vi.dynamicImportSettled()
      await flushPromises()
      const status = () => wrapper.get('[data-testid="personal-stats-status"]')
      await status().findAll('input[type="radio"]')[1].setValue()
      await flushPromises()
      expect(wrapper.get('[data-testid="usage-stats-duration"]').text()).toContain('0ms')
      await vi.advanceTimersByTimeAsync(195_000)
      expect(wrapper.get('[data-testid="usage-stats-duration"]').text()).toContain('560ms')
      await vi.advanceTimersByTimeAsync(195_000)
      expect(stats).toHaveBeenCalledTimes(3)
      expect(getUserUsageDashboard).toHaveBeenCalledTimes(1)
      await status().get('button').trigger('click')
      await flushPromises()
      expect(wrapper.text()).not.toContain('560ms')
      await vi.advanceTimersByTimeAsync(3600_000)
      expect(stats).toHaveBeenCalledTimes(4)
    } finally {
      wrapper.unmount()
      vi.useRealTimers()
    }
  })

  it('keeps the hourly history check when the wall clock slips after snapshot collection', async () => {
    const router = createTestRouter()
    await router.push('/usage')
    const stats = vi.mocked(getUserUsageStats)
    ;(stats as any).mockResolvedValueOnce({ data: { data: { available: true, stats: { average_duration_ms: 120, rpm: 2, tpm: 80 } } } })
      .mockResolvedValue({ data: { data: { available: true, stats: null, snapshot: {
        average_duration_ms: 560, as_of: '2026-07-15T10:00:00Z', rpm: 2, tpm: 50, rates_as_of: '2026-07-15T11:00:00Z',
      } } } })
    vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout'] })
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    try {
      await vi.dynamicImportSettled()
      await flushPromises()
      await wrapper.get('[data-testid="personal-stats-scope"]').findAll('input[type="radio"]')[1].setValue()
      await flushPromises()
      await vi.advanceTimersByTimeAsync(195_000)
      expect(stats).toHaveBeenCalledTimes(3)
      vi.setSystemTime(Date.now() - 12)
      await vi.advanceTimersByTimeAsync(3600_000 - 195_000)
      expect(stats.mock.calls.map(args => args[3])).toEqual(['recent', 'all', 'all', 'all'])
      await vi.advanceTimersByTimeAsync(195_000)
      expect(stats).toHaveBeenCalledTimes(5)
      expect(getUserUsageDashboard).toHaveBeenCalledTimes(1)
    } finally {
      wrapper.unmount()
      vi.useRealTimers()
      stats.mockReset()
    }
  })

  it('checks hourly only on a visible personal page, resumes once, and stops on unmount', async () => {
    const router = createTestRouter()
    await router.push('/usage')
    const stats = vi.mocked(getUserUsageStats)
    ;(stats as any).mockResolvedValue({ data: { data: { available: true, stats: { average_duration_ms: 120, rpm: 2, tpm: 80 } } } })
    vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout'] })
    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(false)
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    try {
      await flushPromises()
      expect(stats).toHaveBeenCalledTimes(1)
      await vi.advanceTimersByTimeAsync(3600_000)
      expect(stats).toHaveBeenCalledTimes(2)
      hidden.mockReturnValue(true)
      await vi.advanceTimersByTimeAsync(2 * 3600_000)
      expect(stats).toHaveBeenCalledTimes(2)
      hidden.mockReturnValue(false)
      document.dispatchEvent(new Event('visibilitychange'))
      document.dispatchEvent(new Event('visibilitychange'))
      await flushPromises()
      expect(stats.mock.calls.map(args => args[3])).toEqual(['recent', 'recent', 'recent'])
      wrapper.unmount()
      await vi.advanceTimersByTimeAsync(3600_000)
      expect(stats).toHaveBeenCalledTimes(3)
    } finally {
      if (wrapper.exists()) wrapper.unmount()
      hidden.mockRestore()
      vi.useRealTimers()
      stats.mockReset()
    }
  })

  it('shows the timestamped previous all-time average while refreshing without reviving old rates', async () => {
    const history = deferred<any>()
    ;(getUserUsageStats as any).mockResolvedValueOnce({ data: { data: { available: true, stats: { average_duration_ms: 120, rpm: 2, tpm: 80 } } } })
      .mockImplementationOnce((_: unknown, _signal: AbortSignal, pending: (value: unknown) => void) => {
        pending({ average_duration_ms: 1250, as_of: '2026-07-15T10:00:00Z' })
        return history.promise
      })
    const router = createTestRouter()
    await router.push('/usage')
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await vi.dynamicImportSettled()
    await flushPromises()
    const status = () => wrapper.get('[data-testid="personal-stats-status"]')
    const card = () => wrapper.get('[data-testid="usage-stats-duration"]').text()
    await status().findAll('input[type="radio"]')[1].setValue()
    await flushPromises()
    expect(card()).toContain('1.25s')
    expect(card()).toContain('Previous result')
    expect(card()).not.toContain('RPM')
    expect(status().get('time').attributes('datetime')).toBe('2026-07-15T10:00:00Z')
    expect(status().get('button').attributes('disabled')).toBeDefined()
    history.resolve({ data: { data: { available: true, stats: usageSnapshot.stats, as_of: '2026-07-15T12:00:00Z' } } })
    await flushPromises()
    expect(card()).toContain('850ms')
    expect(card()).toContain('RPM')
    expect(card()).not.toContain('Previous result')
    expect(status().get('time').attributes('datetime')).toBe('2026-07-15T12:00:00Z')
    wrapper.unmount()
  })

  it('shows recent stats while the range is pending and ignores a late all-time result after switching back', async () => {
    const range = deferred<any>()
    const history = deferred<any>()
    const recent = { requests: 6, duration_samples: 5, average_duration_ms: 123, rpm: 1, tpm: 500 }
    const result = { data: { data: { available: true, stats: recent, as_of: '2026-07-15T12:00:00Z' } } }
    ;(getUserUsageDashboard as any).mockReturnValueOnce(range.promise)
    ;(getUserUsageStats as any).mockResolvedValueOnce(result)
      .mockImplementationOnce((_: unknown, _signal: AbortSignal, pending: () => void) => {
        pending()
        return history.promise
      })
      .mockResolvedValueOnce(result)
    const router = createTestRouter()
    await router.push('/usage')
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await vi.dynamicImportSettled()
    await flushPromises()
    const card = () => wrapper.get('[data-testid="usage-stats-duration"]').text()
    const status = () => wrapper.get('[data-testid="personal-stats-status"]')
    const choice = (index: number) => status().findAll('input[type="radio"]')[index].setValue()
    expect(wrapper.find('[data-testid="usage-stats-loading"]').exists()).toBe(true)
    expect(card()).toContain('123ms')
    expect(card()).toContain('Last 5 min')
    expect(getUserUsageStats).toHaveBeenCalledTimes(1)
    expect(vi.mocked(getUserUsageStats).mock.calls[0][3]).toBe('recent')
    await choice(1)
    await flushPromises()
    expect(card()).toContain('All time')
    expect(card()).toContain('Stats will appear automatically')
    expect(card()).not.toContain('123ms')
    expect(status().find('time').exists()).toBe(false)
    const old = vi.mocked(getUserUsageStats).mock.calls[1]
    expect(old[3]).toBe('all')
    await choice(0)
    expect(old[1]?.aborted).toBe(true)
    history.resolve({ data: { data: { available: true, stats: usageSnapshot.stats } } })
    range.resolve({ data: { data: usageSnapshot } })
    await flushPromises()
    expect(card()).toContain('123ms')
    expect(card()).not.toContain('850ms')
    expect(status().get('time').attributes('datetime')).toBe('2026-07-15T12:00:00Z')
    expect(getUserUsageDashboard).toHaveBeenCalledTimes(1)
    expect(getUserUsageGroupQuotas).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it.each([[0, 'No requests'], [2, 'No timing data']] as const)('never invents a zero duration for %s recent requests', async (requests, text) => {
    ;(getUserUsageStats as any).mockResolvedValueOnce({ data: { data: {
      available: true, stats: { requests, duration_samples: 0, average_duration_ms: null, rpm: 0, tpm: 0 },
    } } })
    const router = createTestRouter()
    await router.push('/usage')
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await vi.dynamicImportSettled()
    await flushPromises()
    const card = wrapper.get('[data-testid="usage-stats-duration"]').text()
    expect(card).toContain(text)
    expect(card).not.toContain('0ms')
    expect(card).not.toContain('850ms')
    expect(card).toContain('RPM 0')
    wrapper.unmount()
  })

  it('keeps the all-time result when the chart range changes and only refreshes it on request', async () => {
    const stats = vi.mocked(getUserUsageStats)
    ;(stats as any).mockResolvedValueOnce({ data: { data: { available: false, error: 'incomplete' } } })
      .mockResolvedValueOnce({ data: { data: { available: true, stats: usageSnapshot.stats } } })
      .mockResolvedValueOnce({ data: { data: { available: false, error: 'timeout' } } })
    const router = createTestRouter()
    await router.push('/usage')
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await vi.dynamicImportSettled()
    await flushPromises()
    const card = () => wrapper.get('[data-testid="usage-stats-duration"]').text()
    expect(card()).toContain('Incomplete 5-minute window')
    expect(card()).not.toContain('850ms')
    await wrapper.get('[data-testid="personal-stats-scope"]').findAll('input[type="radio"]')[1].setValue()
    await flushPromises()
    expect(card()).toContain('850ms')
    expect(card()).toContain('All time')
    expect(card()).toContain('Last 5 min')
    await wrapper.get('[data-test="range-7d"]').trigger('click')
    await flushPromises()
    expect(getUserUsageDashboard).toHaveBeenCalledTimes(2)
    expect(stats.mock.calls.map(args => args[3])).toEqual(['recent', 'all'])
    expect(card()).toContain('850ms')
    await wrapper.get('[data-testid="personal-stats-status"] button').trigger('click')
    await flushPromises()
    expect(stats.mock.calls.map(args => args[3])).toEqual(['recent', 'all', 'all'])
    expect(card()).toContain('850ms')
    wrapper.unmount()
  })

  it('shows the range while a slow stats read completes automatically', async () => {
    const next = deferred<any>()
    ;(getUserUsageDashboard as any).mockResolvedValueOnce({ data: { data: { ...usageSnapshot, stats: null } } })
    ;(getUserUsageStats as any).mockImplementationOnce((_: unknown, signal: AbortSignal, pending: () => void) => {
      expect(signal.aborted).toBe(false)
      pending()
      return next.promise
    })
    const router = createTestRouter()
    await router.push('/usage')
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await vi.dynamicImportSettled()
    await flushPromises()
    const card = () => wrapper.get('[data-testid="usage-stats-duration"]').text()
    expect(card()).toContain('Stats will appear automatically')
    expect(card()).not.toContain('unavailable')
    expect(wrapper.get('[data-testid="personal-stats-status"] button').attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('1.55K')
    next.resolve({ data: { data: { available: true, stats: usageSnapshot.stats } } })
    await flushPromises()
    expect(card()).toContain('850ms')
    expect(card()).not.toContain('automatically')
    expect(getUserUsageDashboard).toHaveBeenCalledTimes(1)
    expect(getUserUsageGroupQuotas).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('retries all-time stats without changing the dated snapshot or quota, and refreshes the range independently', async () => {
    const next = deferred<any>()
    const old = { ...usageSnapshot.usage_freshness, cache_status: 'stale' }
    ;(getUserUsageDashboard as any).mockResolvedValueOnce({ data: { data: { ...usageSnapshot, stats: null, usage_freshness: old } } })
      .mockReturnValueOnce(next.promise)
    ;(getUserUsageStats as any).mockResolvedValueOnce({ data: { data: { available: false, error: 'timeout' } } })
      .mockResolvedValueOnce({ data: { data: { available: true, stats: usageSnapshot.stats, as_of: '2026-07-15T09:00:00Z' } } })
    const router = createTestRouter()
    await router.push('/usage')
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await vi.dynamicImportSettled()
    await flushPromises()

    const trend = () => wrapper.get('[data-testid="personal-trend-status"]')
    const stats = () => wrapper.get('[data-testid="personal-stats-status"]')
    expect(trend().get('time').attributes('datetime')).toBe(old.as_of)
    expect(trend().text()).toContain('Snapshot')
    expect(stats().text()).toContain('Retry stats')
    await stats().get('button').trigger('click')
    await flushPromises()
    expect(getUserUsageDashboard).toHaveBeenCalledTimes(1)
    expect(getUserUsageStats).toHaveBeenCalledTimes(2)
    expect(stats().get('time').attributes('datetime')).toBe('2026-07-15T09:00:00Z')
    expect(trend().text()).toContain('Snapshot')
    expect(wrapper.get('[data-testid="usage-stats-duration"]').text()).toContain('850ms')

    await trend().get('button').trigger('click')
    expect(trend().get('button').attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('1.55K')
    expect(wrapper.find('[data-testid="usage-stats-loading"]').exists()).toBe(false)
    next.resolve({ data: { data: { ...usageSnapshot, usage_freshness: { ...old, cache_status: 'fresh', as_of: '2026-07-15T09:12:00Z' } } } })
    await flushPromises()
    expect(trend().get('time').attributes('datetime')).toBe('2026-07-15T09:12:00Z')
    expect(stats().get('time').attributes('datetime')).toBe('2026-07-15T09:00:00Z')
    expect(getUserUsageDashboard).toHaveBeenCalledTimes(2)
    expect(getUserUsageStats).toHaveBeenCalledTimes(2)
    expect(getUserUsageGroupQuotas).toHaveBeenCalledTimes(1)
    expect(getUserUsageGroupPoolUsage).toHaveBeenCalledTimes(1)
  })

  it('keeps the previous stats visibly dated on transient failure, then clears all data on a denied side read', async () => {
    ;(getUserUsageStats as any).mockResolvedValueOnce({
      data: { data: { available: true, stats: usageSnapshot.stats, as_of: '2026-07-15T09:00:00Z' } },
    }).mockRejectedValueOnce({ response: { status: 502 } }).mockRejectedValueOnce({ response: { status: 403 } })
    ;(getUserUsageGroupQuotas as any).mockResolvedValueOnce(quotaResponse(usageSnapshotWithQuotas.group_quotas))
    const router = createTestRouter()
    await router.push('/usage')
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await vi.dynamicImportSettled()
    await flushPromises()
    const stats = () => wrapper.get('[data-testid="personal-stats-status"]')
    await stats().get('button').trigger('click')
    await flushPromises()
    expect(stats().get('time').attributes('datetime')).toBe('2026-07-15T09:00:00Z')
    expect(stats().text()).toContain('Previous data')
    expect(wrapper.text()).toContain('850ms')
    expect(wrapper.text()).toContain('Group Alpha')
    await stats().get('button').trigger('click')
    await flushPromises()
    expect(wrapper.text()).not.toContain('850ms')
    expect(wrapper.text()).not.toContain('1.55K')
    expect(wrapper.text()).not.toContain('Group Alpha')
    expect(wrapper.find('[data-testid="personal-stats-status"]').exists()).toBe(false)
  })

  it('paints the pool snapshot before live reads and loads member details on demand only', async () => {
    const live = deferred<any>()
    const detail = deferred<any>()
    const pool = (percentage: number, extra: object, freshness: object) => ({
      data: { data: {
        group_pool_usage: {
          status: 'ok', groups: [{ group_id: '42', average_weekly_utilization: percentage, valid_oauth_accounts: 2, total_active_oauth_accounts: 2 }],
          ...extra,
        },
        pool_usage_freshness: { cache_status: 'fresh', details_deferred: true, ...freshness },
      } },
    })
    ;(getUserUsageGroupQuotas as any).mockResolvedValue(quotaResponse(usageSnapshotWithQuotas.group_quotas))
    const getPool = vi.mocked(getUserUsageGroupPoolUsage)
    getPool.mockResolvedValueOnce(pool(25, {}, { cache_status: 'stale', live_pending: true }) as any)
      .mockReturnValueOnce(live.promise).mockReturnValueOnce(detail.promise)
    const router = createTestRouter()
    await router.push('/usage')
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await vi.dynamicImportSettled()
    await flushPromises()
    const badge = () => wrapper.get('[data-testid="usage-pool-42"]')
    const concurrency = () => wrapper.get('[data-testid="usage-user-concurrency"]')
    expect(badge().text()).toContain('25.0%')
    expect(concurrency().text()).toContain('Loading')
    expect(wrapper.find('[data-testid="pool-snapshot-status"]').exists()).toBe(true)
    expect(getPool).toHaveBeenCalledTimes(2)
    live.resolve(pool(30, { user_concurrency: { current_in_use: 3, max_capacity: 8 } }, {}))
    await flushPromises()
    expect(badge().text()).toContain('30.0%')
    expect(concurrency().text()).toContain('3 / 8')
    expect(wrapper.find('[data-testid="pool-snapshot-status"]').exists()).toBe(false)
    expect(getPool).toHaveBeenCalledTimes(2)
    await badge().trigger('focus')
    await badge().trigger('click')
    expect(getPool).toHaveBeenCalledTimes(3)
    const updated = pool(30, {}, { details_deferred: false })
    Object.assign(updated.data.data.group_pool_usage.groups[0], { members: ['alice@example.com'] })
    detail.resolve(updated)
    await flushPromises()
    expect(wrapper.text()).toContain('alice@example.com')
    expect(concurrency().text()).toContain('3 / 8')
    expect(getPool.mock.calls.map(call => Array.from(call)[2])).toEqual(['snapshot', 'live', 'details'])
  })

  it('retains a failed refresh as previous and ignores delayed pool details after a denial', async () => {
    const live = deferred<any>()
    const detail = deferred<any>()
    const item = { group_id: '42', average_weekly_utilization: 18, valid_oauth_accounts: 1, total_active_oauth_accounts: 2 }
    ;(getUserUsageGroupQuotas as any).mockResolvedValue(quotaResponse(usageSnapshotWithQuotas.group_quotas))
    ;(getUserUsageGroupPoolUsage as any).mockResolvedValueOnce({
      data: { data: {
        group_pool_usage: { status: 'ok', groups: [item] },
        pool_usage_freshness: { cache_status: 'stale', details_deferred: true, live_pending: true },
      } },
    }).mockReturnValueOnce(live.promise).mockReturnValueOnce(detail.promise)
    ;(getUserUsageStats as any).mockResolvedValueOnce({
      data: { data: { stats: usageSnapshot.stats, available: true } },
    }).mockRejectedValueOnce({ response: { status: 403 } })
    const router = createTestRouter()
    await router.push('/usage')
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await vi.dynamicImportSettled()
    await flushPromises()
    await wrapper.get('[data-testid="usage-pool-42"]').trigger('mouseenter')
    expect(getUserUsageGroupPoolUsage).toHaveBeenCalledTimes(2)
    live.reject({ response: { status: 503 } })
    await flushPromises()
    expect(wrapper.get('[data-testid="pool-snapshot-status"]').text()).toContain('previous')
    expect(wrapper.get('[data-testid="usage-pool-42"]').text()).toContain('18.0%')
    expect(getUserUsageGroupPoolUsage).toHaveBeenCalledTimes(3)
    await wrapper.get('[data-testid="personal-stats-status"] button').trigger('click')
    await flushPromises()
    detail.resolve({ data: { data: { group_pool_usage: { status: 'ok', groups: [{ ...item, members: ['alice@example.org'] }] } } } })
    await flushPromises()
    expect(wrapper.text()).not.toContain('alice@example.org')
    expect(wrapper.find('[data-testid="usage-pool-42"]').exists()).toBe(false)
  })

  it('shows range totals even while standalone stats are pending and reuses in-flight side reads', async () => {
    const stats = deferred<any>()
    const pool = deferred<any>()
    ;(getUserUsageDashboard as any).mockResolvedValue({ data: { data: { ...usageSnapshot, stats: null } } })
    ;(getUserUsageStats as any).mockReturnValueOnce(stats.promise)
    ;(getUserUsageGroupPoolUsage as any).mockReturnValueOnce(pool.promise)
    ;(getUserUsageGroupQuotas as any).mockResolvedValue(quotaResponse(usageSnapshotWithQuotas.group_quotas))
    const router = createTestRouter()
    await router.push('/usage')
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await vi.dynamicImportSettled()
    await flushPromises()
    expect(wrapper.text()).toContain('1.55K')
    expect(wrapper.get('[data-testid="usage-user-concurrency"]').text()).toContain('Loading')
    await wrapper.get('[data-test="range-7d"]').trigger('click')
    await flushPromises()
    expect(getUserUsageStats).toHaveBeenCalledTimes(1)
    expect(getUserUsageGroupPoolUsage).toHaveBeenCalledTimes(1)
    stats.resolve({ data: { data: { stats: usageSnapshot.stats, available: true } } })
    pool.resolve({ data: { data: { group_pool_usage: { status: 'ok', groups: [], user_concurrency: { current_in_use: 3, max_capacity: 8 } } } } })
    await flushPromises()
    expect(wrapper.get('[data-testid="usage-stats-duration"]').text()).toContain('850ms')
    expect(wrapper.get('[data-testid="usage-user-concurrency"]').text()).toContain('3 / 8')
  })

  it.each(['trend', 'models'])('does not show a failed %s section as zero or empty', async (section) => {
    const snapshot = { ...usageSnapshot, [section]: [], section_errors: { [section]: 'unavailable' } }
    ;(getUserUsageDashboard as any).mockResolvedValueOnce({ data: { data: snapshot } })
    const router = createTestRouter()
    await router.push('/usage')
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await vi.dynamicImportSettled()
    await flushPromises()
    if (section === 'trend') {
      expect(wrapper.text()).toContain('Selected range usage is unavailable')
      expect(wrapper.text()).not.toContain('No trend data available')
      const requestsState = wrapper.get('[data-testid="compact-usage-requests-state"]')
      expect(requestsState.get('p:first-child').text()).toBe('30 Days Requests')
      expect(requestsState.get('p:last-child').text()).toBe('Unavailable')
      expect(wrapper.find('[data-testid="usage-range-requests"]').exists()).toBe(false)
      expect(wrapper.text()).toContain('example-model')
    } else {
      expect(wrapper.text()).toContain('Model usage is temporarily unavailable')
      expect(wrapper.text()).not.toContain('No model data available')
      expect(wrapper.text()).toContain('1.55K')
    }
  })

  it('renders the usage date range as one radio mode group', async () => {
    const router = createTestRouter()
    await router.push('/usage')
    await router.isReady()
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    const thirtyDays = wrapper.get('[data-test="range-30d"]')
    expect(thirtyDays.classes()).toContain('el-radio-button')
    expect((thirtyDays.get('input[type="radio"]').element as HTMLInputElement).checked).toBe(true)
  })

  it('restores the saved 7-day window before the first personal usage requests', async () => {
    localStorage.setItem('ae.usage.window', '7d')
    const router = createTestRouter()
    await router.push('/usage')
    await router.isReady()

    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    const params = (getUserUsageDashboard as any).mock.calls[0][0]
    const start = new Date(`${params.start_date}T00:00:00Z`)
    const end = new Date(`${params.end_date}T00:00:00Z`)
    expect(Math.round((end.getTime() - start.getTime()) / 86_400_000) + 1).toBe(7)
    expect((getUserUsageGroupQuotas as any).mock.calls[0][0]).toEqual(params)
    expect((getUserUsageGroupPoolUsage as any).mock.calls[0][0]).toEqual(params)
    expect((wrapper.get('[data-test="range-7d"] input').element as HTMLInputElement).checked).toBe(true)
  })

  it('requests the picked custom date range with the span-derived quota window', async () => {
    localStorage.setItem('ae.usage.window', '30d')
    const router = createTestRouter()
    await router.push('/usage')
    await router.isReady()
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()
    ;(getUserUsageDashboard as any).mockClear()

    const startInput = wrapper.get('[data-test="range-custom-start"]')
    const endInput = wrapper.get('[data-test="range-custom-end"]')
    await startInput.setValue('2026-06-01')
    await endInput.setValue('2026-06-03')
    await endInput.trigger('change')
    await flushPromises()

    const params = (getUserUsageDashboard as any).mock.calls.at(-1)[0]
    expect(params.start_date).toBe('2026-06-01')
    expect(params.end_date).toBe('2026-06-03')
    expect(params.granularity).toBe('day')
    expect((getUserUsageGroupQuotas as any).mock.calls.at(-1)[0]).toEqual(params)
    expect(localStorage.getItem('ae.usage.window')).toBe('30d')
  })

  it('keeps an explicit window preference when the new personal request fails', async () => {
    const router = createTestRouter()
    await router.push('/usage')
    await router.isReady()
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()
    ;(getUserUsageDashboard as any).mockRejectedValueOnce(new Error('synthetic usage outage'))

    await wrapper.get('[data-test="range-7d"]').trigger('click')

    expect(localStorage.getItem('ae.usage.window')).toBe('7d')
    await flushPromises()
    expect(localStorage.getItem('ae.usage.window')).toBe('7d')
  })

  it('keeps usage visible when the independent quota request fails', async () => {
    const { getUserUsageDashboard, getUserUsageGroupQuotas } = await import('@/api/userUsage')
    ;(getUserUsageDashboard as any).mockResolvedValue({ data: { data: usageSnapshot } })
    ;(getUserUsageGroupQuotas as any).mockRejectedValue(new Error('synthetic quota outage'))

    const router = createTestRouter()
    await router.push('/usage')
    await router.isReady()
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    expect(wrapper.text()).toContain('30 Days Requests')
    await vi.waitFor(() => {
      expect(wrapper.text()).toContain('Group quotas are temporarily unavailable.')
      expect(wrapper.text()).not.toContain('Usage dashboard is temporarily unavailable')
    })
  })

  it('renders a localized marker only for stale usage', async () => {
    const { getUserUsageDashboard } = await import('@/api/userUsage')
    ;(getUserUsageDashboard as any).mockResolvedValue({
      data: {
        data: {
          ...usageSnapshot,
          usage_freshness: { ...usageSnapshot.usage_freshness, cache_status: 'stale', source_status: 'error' },
        },
      },
    })

    const router = createTestRouter()
    await router.push('/usage')
    await router.isReady()
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    const staleAlert = wrapper.findAllComponents({ name: 'ElAlert' })
      .find((component) => component.text().includes('recent snapshot'))
    expect(staleAlert).toBeDefined()
    expect(staleAlert!.props('type')).toBe('warning')
  })

  it('aborts superseded personal requests and ignores out-of-order responses', async () => {
    const { getUserUsageDashboard, getUserUsageGroupQuotas } = await import('@/api/userUsage')
    const usageRequests = [deferred<any>(), deferred<any>(), deferred<any>()]
    const quotaRequests = [deferred<any>(), deferred<any>(), deferred<any>()]
    ;(getUserUsageDashboard as any)
      .mockReturnValueOnce(usageRequests[0].promise)
      .mockReturnValueOnce(usageRequests[1].promise)
      .mockReturnValueOnce(usageRequests[2].promise)
    ;(getUserUsageGroupQuotas as any)
      .mockReturnValueOnce(quotaRequests[0].promise)
      .mockReturnValueOnce(quotaRequests[1].promise)
      .mockReturnValueOnce(quotaRequests[2].promise)

    const router = createTestRouter()
    await router.push('/usage')
    await router.isReady()
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    await wrapper.get('[data-test="range-7d"]').trigger('click')
    await wrapper.get('[data-test="range-today"]').trigger('click')
    expect((getUserUsageDashboard as any).mock.calls[0][1].aborted).toBe(true)
    expect((getUserUsageGroupQuotas as any).mock.calls[0][1].aborted).toBe(true)
    expect((getUserUsageDashboard as any).mock.calls[1][1].aborted).toBe(true)
    expect((getUserUsageGroupQuotas as any).mock.calls[1][1].aborted).toBe(true)

    usageRequests[2].resolve({ data: { data: { ...usageSnapshot, models: [{ ...usageSnapshot.models[0], model: 'latest-model' }] } } })
    quotaRequests[2].resolve({ data: { data: { group_quotas: { ...usageSnapshotWithQuotas.group_quotas, groups: [{ ...usageSnapshotWithQuotas.group_quotas.groups[0], group_name: 'Latest Group' }] }, quota_freshness: { as_of: '2026-07-15T08:00:02Z', cache_status: 'uncached', source_status: 'ok' } } } })
    await flushPromises()
    usageRequests[1].resolve({ data: { data: { ...usageSnapshot, models: [{ ...usageSnapshot.models[0], model: 'older-model' }] } } })
    quotaRequests[1].resolve({ data: { data: { group_quotas: { status: 'empty', groups: [] }, quota_freshness: { as_of: '2026-07-15T08:00:01Z', cache_status: 'uncached', source_status: 'ok' } } } })
    usageRequests[0].resolve({ data: { data: usageSnapshot } })
    quotaRequests[0].resolve({ data: { data: { group_quotas: { status: 'empty', groups: [] }, quota_freshness: { as_of: '2026-07-15T08:00:00Z', cache_status: 'uncached', source_status: 'ok' } } } })
    await flushPromises()

    await vi.waitFor(() => expect(wrapper.text()).toContain('latest-model'))
    expect(wrapper.text()).toContain('Latest Group')
    expect(wrapper.text()).not.toContain('older-model')
  })

  it('withdraws the old quota window and stops pending member reads on date changes and exit', async () => {
    const { getTeamUsageSubjectDashboard, getTeamUsageSubjectCredits } = await import('@/api/teamUsage')
    const dashboard = vi.mocked(getTeamUsageSubjectDashboard)
    const credits = vi.mocked(getTeamUsageSubjectCredits)
    const monthly = deferred<any>()
    const daily = deferred<any>()
    const weekly = deferred<any>()
    dashboard.mockResolvedValueOnce({ data: { data: {
      ...usageSnapshotWithQuotas, subject: { user_id: 101, email: 'alice@example.com' },
    } } } as any).mockReturnValueOnce(daily.promise).mockReturnValueOnce(weekly.promise)
    credits.mockReturnValueOnce(monthly.promise)

    const router = createTestRouter()
    await router.push('/usage/members/101')
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await vi.dynamicImportSettled()
    await flushPromises()
    expect(wrapper.get('[data-testid="quota-window-used"]').text()).toContain('Monthly quota used')
    await wrapper.get('[data-test="range-today"]').trigger('click')
    expect(wrapper.find('[data-testid="quota-window-used"]').exists()).toBe(false)
    expect(credits.mock.calls[0][2]?.signal.aborted).toBe(true)
    expect(dashboard.mock.calls[1][2]?.signal.aborted).toBe(false)
    await wrapper.get('[data-test="range-7d"]').trigger('click')
    expect(dashboard.mock.calls[1][2]?.signal.aborted).toBe(true)
    daily.resolve({ data: { data: usageSnapshotWithQuotas } })
    monthly.resolve({ data: { data: { users: [{ user_id: 101, key_found: true, credits: 99 }] } } })
    await flushPromises()
    expect(wrapper.find('[data-testid="quota-window-used"]').exists()).toBe(false)
    expect(credits).toHaveBeenCalledTimes(1)
    wrapper.unmount()
    expect(dashboard.mock.calls[2][2]?.signal.aborted).toBe(true)
    weekly.resolve({ data: { data: usageSnapshotWithQuotas } })
    await flushPromises()
    expect(credits).toHaveBeenCalledTimes(1)
  })

  it('only pairs the requested member’s Credits with the selected window', async () => {
    const { getTeamUsageSubjectDashboard, getTeamUsageSubjectCredits } = await import('@/api/teamUsage')
    vi.mocked(getTeamUsageSubjectDashboard).mockResolvedValueOnce({ data: { data: {
      ...usageSnapshot, subject: { user_id: 101, email: 'alice@example.com' },
    } } } as any)
    vi.mocked(getTeamUsageSubjectCredits).mockResolvedValueOnce({ data: { data: { users: [
      { user_id: 102, key_found: true, credits: 99 },
      { user_id: 101, key_found: true, credits: 0 },
    ] } } } as any)
    const router = createTestRouter()
    await router.push('/usage/members/101')
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await vi.dynamicImportSettled()
    await flushPromises()
    expect(wrapper.get('[data-testid="usage-token-credits"]').text()).toBe('1.55K/0.00')
    expect(vi.mocked(getTeamUsageSubjectCredits).mock.calls[0]).toEqual(vi.mocked(getTeamUsageSubjectDashboard).mock.calls[0])
    wrapper.unmount()
  })

  it.each([401, 403, 503])('handles a current member Credits response of %i after showing usage', async status => {
    const { getTeamUsageSubjectDashboard, getTeamUsageSubjectCredits } = await import('@/api/teamUsage')
    const pending = deferred<any>()
    vi.mocked(getTeamUsageSubjectDashboard).mockResolvedValueOnce({ data: { data: {
      ...usageSnapshotWithQuotas,
      subject: { subject_type: 'member', user_id: 101, email: 'alice@example.com' },
      subject_subscription_groups: [{ group_id: '42', group_name: 'Group Alpha', editable: true }],
    } } } as any)
    vi.mocked(getTeamUsageSubjectCredits).mockReturnValueOnce(pending.promise)
    const router = createTestRouter()
    await router.push('/usage/members/101')
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await vi.dynamicImportSettled()
    await flushPromises()
    expect(wrapper.text()).toContain('alice@example.com')
    expect(wrapper.find('[data-testid="edit-multiplier-42"]').exists()).toBe(true)
    pending.reject({ response: { status } })
    await flushPromises()
    const keepUsage = status === 503
    expect(wrapper.text().includes('Usage access denied')).toBe(!keepUsage)
    expect(wrapper.text().includes('alice@example.com')).toBe(keepUsage)
    for (const id of ['edit-multiplier-42', 'usage-token-credits', 'quota-window-used']) {
      expect(wrapper.find('[data-testid="' + id + '"]').exists()).toBe(keepUsage)
    }
    wrapper.unmount()
  })

  it('keeps authorized team account usage without asking for personal member Credits', async () => {
    const { getTeamUsageSubjectDashboard, getTeamUsageSubjectCredits } = await import('@/api/teamUsage')
    vi.mocked(getTeamUsageSubjectDashboard).mockResolvedValueOnce({ data: { data: {
      ...usageSnapshotWithQuotas, subject: { subject_type: 'team_account', user_id: 101 },
    } } } as any)
    const router = createTestRouter()
    await router.push('/usage/members/101')
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await vi.dynamicImportSettled()
    await flushPromises()
    expect(getTeamUsageSubjectCredits).not.toHaveBeenCalled()
    expect(wrapper.get('[data-testid="usage-token-credits"]').text()).toContain('1.55K')
    expect(wrapper.find('[data-testid="quota-window-used"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('ignores an old Credits denial after a newer date selection succeeds', async () => {
    const { getTeamUsageSubjectDashboard, getTeamUsageSubjectCredits } = await import('@/api/teamUsage')
    const pending = deferred<any>()
    const response = { data: { data: { ...usageSnapshotWithQuotas, subject: { subject_type: 'member', user_id: 101 } } } } as any
    vi.mocked(getTeamUsageSubjectDashboard).mockResolvedValueOnce(response).mockResolvedValueOnce(response)
    vi.mocked(getTeamUsageSubjectCredits).mockReturnValueOnce(pending.promise)
      .mockResolvedValueOnce({ data: { data: { users: [{ user_id: 101, key_found: true, credits: 3 }] } } } as any)
    const router = createTestRouter()
    await router.push('/usage/members/101')
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await vi.dynamicImportSettled()
    await wrapper.get('[data-test="range-today"]').trigger('click')
    await flushPromises()
    pending.reject({ response: { status: 403 } })
    await flushPromises()
    expect(wrapper.get('[data-testid="usage-token-credits"]').text()).toBe('1.55K/3.00')
    expect(wrapper.text()).not.toContain('Usage access denied')
    wrapper.unmount()
  })

  it.each(['range', 'refresh', 'denied', 'failed', 'member'])('keeps monthly subscription rows read-only while rechecking the same member (%s)', async mode => {
    const { getTeamUsageSubjectDashboard } = await import('@/api/teamUsage')
    const pending = deferred<any>()
    const member = {
      ...usageSnapshotWithQuotas,
      subject: { subject_type: 'member', user_id: 101, email: 'alice@example.com' },
      subject_subscription_groups: [{
        group_id: '42', group_name: 'Group Alpha', subscription_status: 'active', editable: true,
        effective_multiplier: 1, monthly_display_used_usd: 60, monthly_effective_allowance_usd: 300,
      }],
    }
    vi.mocked(getTeamUsageSubjectDashboard).mockResolvedValueOnce({ data: { data: member } } as any)
      .mockReturnValueOnce(pending.promise)
    const router = createTestRouter()
    await router.push('/usage/members/101')
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await vi.dynamicImportSettled()
    await flushPromises()
    const edit = '[data-testid="edit-multiplier-42"]'
    const previous = wrapper.get('[data-subscription-list]').element
    if (mode === 'member') {
      await router.push('/usage/members/102')
      await flushPromises()
      expect(wrapper.find('[data-subscription-list]').exists()).toBe(false)
      expect(wrapper.text()).not.toContain('alice@example.com')
      pending.reject({ response: { status: 403 } })
    } else {
      if (mode === 'refresh') await wrapper.findAll('button').find(button => button.text() === 'Refresh')!.trigger('click')
      else await wrapper.get('[data-test="range-today"]').trigger('click')
      await flushPromises()
      expect(wrapper.get('[data-subscription-list]').element).toBe(previous)
      expect(wrapper.get(edit).attributes('disabled')).toBeDefined()
      expect(wrapper.get('[data-testid="member-subscription-progress"]').text()).toContain('Updating')
      expect(wrapper.text()).toContain('Monthly usage / quota')
      expect(wrapper.text()).toContain('$60.00 / $300.00')
      if (mode !== 'refresh') expect(wrapper.find('[data-testid="quota-window-used"]').exists()).toBe(false)
      if (mode === 'denied' || mode === 'failed') pending.reject({ response: { status: mode === 'denied' ? 403 : 503 } })
      else pending.resolve({ data: { data: member } })
    }
    await flushPromises()
    expect(wrapper.find('[data-testid="member-subscription-progress"]').exists()).toBe(false)
    if (mode === 'range' || mode === 'refresh') {
      expect(wrapper.get(edit).attributes('disabled')).toBeUndefined()
      expect(wrapper.get('[data-subscription-list]').element).toBe(previous)
      expect(wrapper.get('[data-testid="quota-window-used"]').text()).toContain(mode === 'range' ? 'Daily' : 'Monthly')
    } else {
      expect(wrapper.find(edit).exists()).toBe(false)
      expect(wrapper.text()).not.toContain('$60.00 / $300.00')
    }
    wrapper.unmount()
  })

  it('renders member tokens before credits and clears them when switching members', async () => {
    const { getTeamUsageSubjectDashboard, getTeamUsageSubjectCredits } = await import('@/api/teamUsage')
    const credits = deferred<any>()
    const nextMember = deferred<any>()
    ;(getTeamUsageSubjectDashboard as any)
      .mockResolvedValueOnce({ data: { data: { ...usageSnapshot, subject: { user_id: 225, email: 'pat@example.org' } } } })
      .mockReturnValueOnce(nextMember.promise)
    ;(getTeamUsageSubjectCredits as any).mockReturnValueOnce(credits.promise)
    const router = createTestRouter()
    await router.push('/usage/members/225')
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await vi.dynamicImportSettled()
    await flushPromises()
    expect(wrapper.text()).toContain('1.55K')
    await router.push('/usage/members/226')
    credits.resolve({ data: { data: { users: [{ key_found: true, credits: 99 }] } } })
    await flushPromises()
    expect(getTeamUsageSubjectDashboard).toHaveBeenLastCalledWith(226, expect.anything(), expect.objectContaining({ signal: expect.any(AbortSignal) }))
    expect(wrapper.text()).not.toContain('pat@example.org')
    expect(wrapper.text()).not.toContain('1.55K')
    nextMember.reject({ response: { status: 403 } })
    await flushPromises()
    expect(wrapper.text()).toContain('Usage access denied')
  })

  it('drops a previously visible member after a same-range out-of-scope response', async () => {
    const { getTeamUsageSubjectDashboard } = await import('@/api/teamUsage')
    ;(getTeamUsageSubjectDashboard as any)
      .mockResolvedValueOnce({ data: { data: { ...usageSnapshot, subject: { user_id: 225, email: 'pat@example.org' } } } })
      .mockRejectedValueOnce({ response: { status: 404 } })

    const router = createTestRouter()
    await router.push('/usage/members/225')
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await vi.dynamicImportSettled()
    await flushPromises()
    expect(wrapper.text()).toContain('1.55K')
    await wrapper.findAll('button').find(button => button.text() === 'Refresh')!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).not.toContain('1.55K')
    expect(wrapper.text()).not.toContain('example-model')
    expect(wrapper.find('[data-testid="usage-partial-error"]').exists()).toBe(false)
  })

  it('does not call personal usage or quota endpoints on a member route', async () => {
    const { getUserUsageDashboard, getUserUsageGroupQuotas } = await import('@/api/userUsage')
    const { getTeamUsageSubjectDashboard } = await import('@/api/teamUsage')
    ;(getTeamUsageSubjectDashboard as any).mockResolvedValue({
      data: { data: { ...usageSnapshot, subject: { user_id: 225, display_name: 'Pat', selectable: true }, subject_subscription_groups: [] } },
    })
    localStorage.setItem('ae.usage.window', 'today')

    const router = createTestRouter()
    await router.push('/usage/members/225')
    await router.isReady()
    mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    expect(getTeamUsageSubjectDashboard).toHaveBeenCalledWith(225, expect.objectContaining({ granularity: 'hour' }), expect.objectContaining({ signal: expect.any(AbortSignal) }))
    expect(getUserUsageDashboard).not.toHaveBeenCalled()
    expect(getUserUsageGroupQuotas).not.toHaveBeenCalled()
  })

  it('renders personal AI usage title', async () => {
    const { getUserProviders } = await import('@/api/user')
    const { getUserUsageDashboard } = await import('@/api/userUsage')
    ;(getUserProviders as any).mockResolvedValue({ data: { data: { providers: [] } } })
    ;(getUserUsageDashboard as any).mockResolvedValue({ data: { data: usageSnapshot } })

    const router = createTestRouter()
    await router.push('/')
    await router.isReady()

    const wrapper = mount(DashboardView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    expect(getUserProviders).not.toHaveBeenCalled()
    expect(wrapper.find('h1').exists()).toBe(false)
    expect(wrapper.find('[data-testid="usage-center-tabs"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Platform Signals')
  })

  it('displays loading state initially', async () => {
    const { getUserUsageDashboard } = await import('@/api/userUsage')
    // Never resolve to keep loading state
    ;(getUserUsageDashboard as any).mockReturnValue(new Promise(() => {}))

    const router = createTestRouter()
    await router.push('/')
    await router.isReady()

    const wrapper = mount(DashboardView, {
      global: { plugins: [createPinia(), router] },
    })

    expect(wrapper.text()).toContain('Loading usage dashboard')
  })

  it('requests the 30 day snapshot on first homepage load', async () => {
    const { getUserProviders } = await import('@/api/user')
    const { getUserUsageDashboard } = await import('@/api/userUsage')
    ;(getUserProviders as any).mockResolvedValue({ data: { data: { providers: [] } } })
    ;(getUserUsageDashboard as any).mockResolvedValue({ data: { data: usageSnapshotWithQuotas } })

    const router = createTestRouter()
    await router.push('/')
    await router.isReady()

    mount(DashboardView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    expect(getUserProviders).not.toHaveBeenCalled()
    expect((getUserUsageDashboard as any).mock.calls[0][0]).toMatchObject({
      granularity: 'day',
      start_date: expect.any(String),
      end_date: expect.any(String),
    })
  })

  it('displays dashboard data after loading', async () => {
    const { getUserProviders } = await import('@/api/user')
    const { getUserUsageDashboard } = await import('@/api/userUsage')
    ;(getUserProviders as any).mockResolvedValue({ data: { data: { providers: [] } } })
    ;(getUserUsageDashboard as any).mockResolvedValue({
      data: {
        data: {
          configured: false,
          range: { start_date: '2026-06-01', end_date: '2026-06-06', granularity: 'day', timezone: 'Asia/Shanghai' },
          stats: null,
          trend: [],
          models: [],
        },
      },
    })

    const router = createTestRouter()
    await router.push('/')
    await router.isReady()

    const wrapper = mount(DashboardView, {
      global: { plugins: [createPinia(), router] },
    })

    await flushPromises()

    expect(wrapper.text()).not.toContain('Complete AI setup first')
    expect(wrapper.text()).not.toContain('Complete AI service configuration')
    expect(wrapper.text()).not.toContain('Go to AI Setup & Configuration')
    expect(wrapper.text()).not.toContain('Check recent records')
    expect(wrapper.text()).not.toContain('Connect a repository')
    expect(wrapper.text()).not.toContain('I am an engineer')
    expect(wrapper.text()).not.toContain('Platform Signals')
  })

  it('does not load provider credentials to classify homepage setup state', async () => {
    const { getUserProviders } = await import('@/api/user')
    const { getUserUsageDashboard } = await import('@/api/userUsage')
    ;(getUserProviders as any).mockResolvedValue({
      data: {
        data: {
          providers: [
            {
              id: 1,
              name: 'prod',
              display_name: 'Production',
              base_url: 'https://relay.example.com',
              default_model: 'claude-sonnet',
              is_primary: true,
              groups: [
                { group_id: '1', group_name: 'Group Alpha', platform: 'anthropic', credential: { state: 'existing_hidden' } },
                { group_id: '2', group_name: 'Group Beta', platform: 'openai', credential: { state: 'missing' } },
                { group_id: '3', group_name: 'Group Gamma', platform: 'anthropic', credential: { state: 'existing_hidden' } },
              ],
            },
          ],
        },
      },
    })
    ;(getUserUsageDashboard as any).mockResolvedValue({
      data: {
        data: {
          configured: true,
          range: { start_date: '2026-06-01', end_date: '2026-06-06', granularity: 'day', timezone: 'Asia/Shanghai' },
          stats: {
            total_requests: 0,
            total_input_tokens: 0,
            total_output_tokens: 0,
            total_cache_creation_tokens: 0,
            total_cache_read_tokens: 0,
            total_tokens: 0,
            total_cost: 0,
            total_actual_cost: 0,
            today_requests: 0,
            today_input_tokens: 0,
            today_output_tokens: 0,
            today_cache_creation_tokens: 0,
            today_cache_read_tokens: 0,
            today_tokens: 0,
            today_cost: 0,
            today_actual_cost: 0,
            average_duration_ms: 0,
            rpm: 0,
            tpm: 0,
          },
          trend: [],
          models: [],
        },
      },
    })

    const router = createTestRouter()
    await router.push('/')
    await router.isReady()

    const wrapper = mount(DashboardView, {
      global: { plugins: [createPinia(), router] },
    })

    await flushPromises()

    expect(getUserProviders).not.toHaveBeenCalled()
    expect(wrapper.text()).not.toContain('AI setup is ready, start your first usage')
    expect(wrapper.text()).not.toContain('AI setup')
    expect(wrapper.text()).not.toContain('Done')
    expect(wrapper.text()).not.toContain('Code association')
  })

  it('shows placeholder values when API fails', async () => {
    const { getUserProviders } = await import('@/api/user')
    const { getUserUsageDashboard } = await import('@/api/userUsage')
    ;(getUserProviders as any).mockRejectedValue(new Error('Network error'))
    ;(getUserUsageDashboard as any).mockRejectedValue(new Error('Network error'))

    const router = createTestRouter()
    await router.push('/')
    await router.isReady()

    const wrapper = mount(DashboardView, {
      global: { plugins: [createPinia(), router] },
    })

    await flushPromises()

    expect(getUserProviders).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('Usage dashboard is temporarily unavailable')
    const unavailableAlert = wrapper.findAllComponents({ name: 'ElAlert' })
      .find((component) => component.text().includes('Usage dashboard is temporarily unavailable'))
    expect(unavailableAlert).toBeDefined()
    expect(unavailableAlert!.props('type')).toBe('error')
    expect(wrapper.text()).not.toContain('Go to AI Setup & Configuration')
  })

  it('renders the embedded usage dashboard without cost cards', async () => {
    const { getUserProviders } = await import('@/api/user')
    const { getUserUsageDashboard } = await import('@/api/userUsage')
    ;(getUserProviders as any).mockResolvedValue({
      data: {
        data: {
          providers: [
            {
              id: 1,
              name: 'prod',
              display_name: 'Production',
              base_url: 'https://relay.example.com',
              default_model: 'gpt-5.4',
              is_primary: true,
              groups: [{ group_id: '42', group_name: 'Group Alpha', platform: 'openai', credential: { state: 'existing_hidden' } }],
            },
          ],
        },
      },
    })
    ;(getUserUsageDashboard as any).mockResolvedValue({ data: { data: usageSnapshot } })

    const router = createTestRouter()
    await router.push('/')
    await router.isReady()

    const wrapper = mount(DashboardView, {
      global: { plugins: [createPinia(), router] },
    })

    await flushPromises()

    await vi.waitFor(() => expect(wrapper.text()).toContain('Usage trend'))
    expect(wrapper.text()).toContain('Model Distribution')
    expect(wrapper.text()).not.toContain('7 Days Cost')
    expect(wrapper.text()).not.toContain('$0.2000')
  })

  it('renders the relay usage dashboard inside the home page', async () => {
    const { getUserProviders } = await import('@/api/user')
    const { getUserUsageDashboard } = await import('@/api/userUsage')
    ;(getUserProviders as any).mockResolvedValue({
      data: {
        data: {
          providers: [
            {
              id: 1,
              name: 'prod',
              display_name: 'Production',
              base_url: 'https://relay.example.com',
              default_model: 'gpt-5.4',
              is_primary: true,
              groups: [{ group_id: '42', group_name: 'Group Alpha', platform: 'openai', credential: { state: 'existing_hidden' } }],
            },
          ],
        },
      },
    })
    ;(getUserUsageDashboard as any).mockResolvedValue({ data: { data: usageSnapshot } })

    const router = createTestRouter()
    await router.push('/')
    await router.isReady()

    const wrapper = mount(DashboardView, {
      global: { plugins: [createPinia(), router] },
    })

    await flushPromises()

    expect(getUserUsageDashboard).toHaveBeenCalledTimes(1)
    await vi.waitFor(() => expect(wrapper.text()).toContain('Usage trend'))
    expect(wrapper.text()).toContain('Model Distribution')
    expect(wrapper.text()).toContain('example-model')
    expect(wrapper.find('[data-test="line-chart"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="doughnut-chart"]').exists()).toBe(true)
  })

  it('keeps personal usage isolated from representative member selection', async () => {
    const { getUserProviders } = await import('@/api/user')
    const { getUserUsageDashboard } = await import('@/api/userUsage')
    const { listTeamUsageSubjects, getTeamUsageSubjectDashboard } = await import('@/api/teamUsage')
    ;(getUserProviders as any).mockResolvedValue({
      data: {
        data: {
          providers: [
            {
              id: 1,
              name: 'prod',
              display_name: 'Production',
              base_url: 'https://relay.example.com',
              default_model: 'gpt-5.4',
              is_primary: true,
              groups: [{ group_id: '42', group_name: 'Group Alpha', platform: 'openai', credential: { state: 'existing_hidden' } }],
            },
          ],
        },
      },
    })
    ;(getUserUsageDashboard as any).mockResolvedValue({ data: { data: usageSnapshot } })
    ;(listTeamUsageSubjects as any).mockResolvedValue({
      data: {
        data: {
          page: 1,
          page_size: 50,
          total: 1,
          subjects: [
            {
              subject_type: 'member',
              user_id: 101,
              display_name: 'Alice',
              email: 'alice@example.com',
              department_display_path: 'Department Alpha',
              selectable: true,
            },
          ],
        },
      },
    })
    ;(getTeamUsageSubjectDashboard as any).mockResolvedValue({
      data: {
        data: {
          ...usageSnapshot,
          subject: {
            subject_type: 'member',
            user_id: 101,
            display_name: 'Alice',
            email: 'alice@example.com',
            selectable: true,
          },
          subject_subscription_groups: [],
        },
      },
    })

    const router = createTestRouter()
    await router.push('/')
    await router.isReady()
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    expect(wrapper.find('[data-testid="usage-subject-selector"]').exists()).toBe(false)
    expect(listTeamUsageSubjects).not.toHaveBeenCalled()
    expect(getUserUsageDashboard).toHaveBeenCalledTimes(1)
    expect(getTeamUsageSubjectDashboard).not.toHaveBeenCalled()
  })

  it('opens member usage from the canonical member route after subjects load', async () => {
    const { getUserProviders } = await import('@/api/user')
    const { getUserUsageDashboard } = await import('@/api/userUsage')
    const { listTeamUsageSubjects, getTeamUsageSubjectDashboard } = await import('@/api/teamUsage')
    ;(getUserProviders as any).mockResolvedValue({
      data: {
        data: {
          providers: [
            {
              id: 1,
              name: 'prod',
              display_name: 'Production',
              base_url: 'https://relay.example.com',
              default_model: 'gpt-5.4',
              is_primary: true,
              groups: [{ group_id: '42', group_name: 'Group Alpha', platform: 'openai', credential: { state: 'existing_hidden' } }],
            },
          ],
        },
      },
    })
    ;(getUserUsageDashboard as any).mockResolvedValue({ data: { data: usageSnapshot } })
    ;(listTeamUsageSubjects as any).mockResolvedValue({
      data: {
        data: {
          page: 1,
          page_size: 50,
          total: 1,
          subjects: [
            {
              subject_type: 'member',
              user_id: 101,
              display_name: 'Alice',
              email: 'alice@example.com',
              department_display_path: 'Department Alpha',
              selectable: true,
            },
          ],
        },
      },
    })
    ;(getTeamUsageSubjectDashboard as any).mockResolvedValue({
      data: {
        data: {
          ...usageSnapshot,
          subject: {
            subject_type: 'member',
            user_id: 101,
            display_name: 'Alice',
            email: 'alice@example.com',
            selectable: true,
          },
          subject_subscription_groups: [],
        },
      },
    })

    const router = createTestRouter()
    await router.push('/usage/members/101')
    await router.isReady()
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    expect(getTeamUsageSubjectDashboard).toHaveBeenCalledWith(101, expect.objectContaining({ granularity: 'day' }), expect.objectContaining({ signal: expect.any(AbortSignal) }))
    expect(getUserUsageDashboard).not.toHaveBeenCalled()
    expect(listTeamUsageSubjects).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="usage-subject-selector"]').exists()).toBe(false)
  })

  it('renders canonical member route as an independent member page without usage center tabs or subject selector', async () => {
    const { getUserProviders } = await import('@/api/user')
    const { getUserUsageDashboard } = await import('@/api/userUsage')
    const { listTeamUsageSubjects, getTeamUsageSubjectDashboard } = await import('@/api/teamUsage')
    ;(getUserProviders as any).mockResolvedValue({
      data: {
        data: {
          providers: [
            {
              id: 1,
              name: 'prod',
              display_name: 'Production',
              base_url: 'https://relay.example.com',
              default_model: 'gpt-5.4',
              is_primary: true,
              groups: [{ group_id: '42', group_name: 'Group Alpha', platform: 'openai', credential: { state: 'existing_hidden' } }],
            },
          ],
        },
      },
    })
    ;(getUserUsageDashboard as any).mockResolvedValue({ data: { data: usageSnapshot } })
    ;(listTeamUsageSubjects as any).mockResolvedValue({
      data: {
        data: {
          page: 1,
          page_size: 50,
          total: 1,
          subjects: [
            {
              subject_type: 'member',
              user_id: 101,
              display_name: 'Alice',
              email: 'alice@example.com',
              department_display_path: 'Department Alpha',
              selectable: true,
            },
          ],
        },
      },
    })
    ;(getTeamUsageSubjectDashboard as any).mockResolvedValue({
      data: {
        data: {
          ...usageSnapshot,
          subject: {
            subject_type: 'member',
            user_id: 101,
            display_name: 'Alice',
            email: 'alice@example.com',
            department_display_path: 'Department Alpha',
            selectable: true,
          },
          subject_subscription_groups: [],
        },
      },
    })

    const router = createTestRouter()
    await router.push('/usage/members/101')
    await router.isReady()
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    expect(wrapper.get('h1').text()).toBe('Member Usage')
    expect(wrapper.text()).toContain('Member Usage')
    expect(wrapper.text()).toContain('alice@example.com')
    expect(wrapper.text()).toContain('Department Management')
    expect(wrapper.text().match(/Member Usage/g) ?? []).toHaveLength(1)
    expect(wrapper.find('[data-testid="usage-center-tabs"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="usage-subject-selector"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('AI setup completed')
    expect(wrapper.text()).not.toContain('My Usage')
  })

  it('wraps member usage controls on mobile and keeps them on one row from sm', async () => {
    const { getUserProviders } = await import('@/api/user')
    const { getUserUsageDashboard } = await import('@/api/userUsage')
    const { getTeamUsageSubjectDashboard } = await import('@/api/teamUsage')
    ;(getUserProviders as any).mockResolvedValue({ data: { data: { providers: [] } } })
    ;(getUserUsageDashboard as any).mockResolvedValue({ data: { data: usageSnapshot } })
    ;(getTeamUsageSubjectDashboard as any).mockResolvedValue({
      data: {
        data: {
          ...usageSnapshot,
          subject: {
            subject_type: 'member',
            user_id: 101,
            display_name: 'Alice',
            email: 'alice@example.com',
            department_display_path: 'Department Alpha / Department Beta / Department Gamma / Department Delta',
            selectable: true,
          },
          subject_subscription_groups: [],
        },
      },
    })

    const router = createTestRouter()
    await router.push('/usage/members/101')
    await router.isReady()
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    const controls = wrapper.get('[data-test="range-today"]').element.parentElement as HTMLElement
    expect(controls.className).toContain('flex-wrap')
    expect(controls.className).toContain('sm:flex-nowrap')
    expect(controls.className).toContain('sm:overflow-x-auto')
    expect(controls.className).toContain('shrink-0')
  })

  it('shows an explicit department management return link on canonical member route', async () => {
    const { getUserProviders } = await import('@/api/user')
    const { getUserUsageDashboard } = await import('@/api/userUsage')
    const { listTeamUsageSubjects, getTeamUsageSubjectDashboard } = await import('@/api/teamUsage')
    ;(getUserProviders as any).mockResolvedValue({ data: { data: { providers: [] } } })
    ;(getUserUsageDashboard as any).mockResolvedValue({ data: { data: usageSnapshot } })
    ;(listTeamUsageSubjects as any).mockResolvedValue({ data: { data: { page: 1, page_size: 20, total: 0, subjects: [] } } })
    ;(getTeamUsageSubjectDashboard as any).mockResolvedValue({
      data: {
        data: {
          ...usageSnapshot,
          subject: {
            subject_type: 'member',
            user_id: 101,
            display_name: 'Alice',
            email: 'alice@example.com',
            department_display_path: 'Department Alpha',
            selectable: true,
          },
          subject_subscription_groups: [],
        },
      },
    })

    const router = createTestRouter()
    await router.push('/usage/members/101')
    await router.isReady()
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    const backLink = wrapper.get('[data-testid="member-usage-back"]')
    expect(backLink.text()).toContain('Back to Department Management')
    expect(backLink.attributes('href')).toBe('/usage/team')
    const returnAreaText = backLink.element.parentElement?.textContent ?? ''
    expect(returnAreaText).not.toContain('AI Usage Center')
    expect(wrapper.text()).toContain('Department Management')
    expect(wrapper.text().match(/Member Usage/g) ?? []).toHaveLength(1)
  })

  it('keeps member email in subtitle without duplicating it when the display name is the email', async () => {
    const { getUserProviders } = await import('@/api/user')
    const { getUserUsageDashboard } = await import('@/api/userUsage')
    const { listTeamUsageSubjects, getTeamUsageSubjectDashboard } = await import('@/api/teamUsage')
    ;(getUserProviders as any).mockResolvedValue({ data: { data: { providers: [] } } })
    ;(getUserUsageDashboard as any).mockResolvedValue({ data: { data: usageSnapshot } })
    ;(listTeamUsageSubjects as any).mockResolvedValue({ data: { data: { page: 1, page_size: 20, total: 0, subjects: [] } } })
    ;(getTeamUsageSubjectDashboard as any).mockResolvedValue({
      data: {
        data: {
          ...usageSnapshot,
          subject: {
            subject_type: 'member',
            user_id: 101,
            display_name: 'alice@example.com',
            email: 'alice@example.com',
            department_display_path: 'Department Alpha',
            selectable: true,
          },
          subject_subscription_groups: [],
        },
      },
    })

    const router = createTestRouter()
    await router.push('/usage/members/101')
    await router.isReady()
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    expect(wrapper.text().match(/alice@example\.com/g) ?? []).toHaveLength(1)
    expect(wrapper.text()).toContain('Department Alpha')
    expect(wrapper.text().match(/Member Usage/g) ?? []).toHaveLength(1)
  })

  it('renders selected member subscription groups before quotas', async () => {
    const { getUserProviders } = await import('@/api/user')
    const { getUserUsageDashboard } = await import('@/api/userUsage')
    const { listTeamUsageSubjects, getTeamUsageSubjectDashboard } = await import('@/api/teamUsage')
    ;(getUserProviders as any).mockResolvedValue({ data: { data: { providers: [] } } })
    ;(getUserUsageDashboard as any).mockResolvedValue({ data: { data: usageSnapshot } })
    ;(listTeamUsageSubjects as any).mockResolvedValue({ data: { data: { page: 1, page_size: 20, total: 0, subjects: [] } } })
    ;(getTeamUsageSubjectDashboard as any).mockResolvedValue({
      data: {
        data: {
          ...usageSnapshotWithQuotas,
          subject: {
            subject_type: 'member',
            user_id: 101,
            display_name: 'Alice',
            email: 'alice@example.com',
            department_display_path: 'Department Alpha',
            selectable: true,
          },
          subject_subscription_groups: [
            {
              group_id: '42',
              group_name: 'Group Alpha',
              platform: 'openai',
              subscription_status: 'active',
              inherited_default_multiplier: 1,
              system_default_multiplier: 1,
              user_multiplier: null,
              effective_multiplier: 1,
              multiplier_source: 'group',
              daily_display_used_usd: 0,
              weekly_display_used_usd: 0,
              monthly_display_used_usd: 32.4,
              daily_usage_usd: 0,
              weekly_usage_usd: 0,
              monthly_usage_usd: 32.4,
              monthly_effective_allowance_usd: 100,
              usage_value_basis: 'raw_actual_cost',
              quota_window_basis: 'sub2api_enforcement_window',
              editable: true,
            },
          ],
        },
      },
    })

    const router = createTestRouter()
    await router.push('/usage/members/101')
    await router.isReady()
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()
    await vi.dynamicImportSettled()
    await flushPromises()

    const subscriptionIndex = wrapper.text().indexOf('Subscription groups')
    const quotaIndex = wrapper.text().indexOf('Monthly quota used')
    expect(subscriptionIndex).toBeGreaterThanOrEqual(0)
    expect(quotaIndex).toBeGreaterThanOrEqual(0)
    expect(subscriptionIndex).toBeLessThan(quotaIndex)
    expect(wrapper.find('[data-testid="usage-user-concurrency"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Primary-provider groups with reusable API keys.')
    expect(getUserUsageGroupPoolUsage).not.toHaveBeenCalled()
  })

  it('loads canonical member route directly without paging representative subjects', async () => {
    const { getUserProviders } = await import('@/api/user')
    const { getUserUsageDashboard } = await import('@/api/userUsage')
    const { listTeamUsageSubjects, getTeamUsageSubjectDashboard } = await import('@/api/teamUsage')
    ;(getUserProviders as any).mockResolvedValue({
      data: {
        data: {
          providers: [
            {
              id: 1,
              name: 'prod',
              display_name: 'Production',
              base_url: 'https://relay.example.com',
              default_model: 'gpt-5.4',
              is_primary: true,
              groups: [{ group_id: '42', group_name: 'Group Alpha', platform: 'openai', credential: { state: 'existing_hidden' } }],
            },
          ],
        },
      },
    })
    ;(getUserUsageDashboard as any).mockResolvedValue({ data: { data: usageSnapshot } })
    ;(listTeamUsageSubjects as any).mockRejectedValue(new Error('subjects should not be loaded for direct member route'))
    ;(getTeamUsageSubjectDashboard as any).mockResolvedValue({
      data: {
        data: {
          ...usageSnapshot,
          subject: {
            subject_type: 'member',
            user_id: 225,
            display_name: 'Pat',
            email: 'pat@example.com',
            selectable: true,
          },
          subject_subscription_groups: [],
        },
      },
    })

    const router = createTestRouter()
    await router.push('/usage/members/225')
    await router.isReady()
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    expect(listTeamUsageSubjects).not.toHaveBeenCalled()
    expect(getUserUsageDashboard).not.toHaveBeenCalled()
    expect(getTeamUsageSubjectDashboard).toHaveBeenCalledWith(225, expect.objectContaining({ granularity: 'day' }), expect.objectContaining({ signal: expect.any(AbortSignal) }))
    expect(wrapper.find('[data-testid="usage-subject-selector"]').exists()).toBe(false)
    expect(wrapper.get('h1').text()).toBe('Member Usage')
    expect(wrapper.text()).toContain('pat@example.com')
  })

  it('does not request or render audit entries from personal usage', async () => {
    const { getUserProviders } = await import('@/api/user')
    const { getUserUsageDashboard } = await import('@/api/userUsage')
    const { listTeamUsageSubjects, getTeamUsageSubjectDashboard, getTeamUsageAudit } = await import('@/api/teamUsage')
    ;(getUserProviders as any).mockResolvedValue({
      data: {
        data: {
          providers: [
            {
              id: 1,
              name: 'prod',
              display_name: 'Production',
              base_url: 'https://relay.example.com',
              default_model: 'gpt-5.4',
              is_primary: true,
              groups: [{ group_id: '42', group_name: 'Group Alpha', platform: 'openai', credential: { state: 'existing_hidden' } }],
            },
          ],
        },
      },
    })
    ;(getUserUsageDashboard as any).mockResolvedValue({ data: { data: usageSnapshot } })
    ;(listTeamUsageSubjects as any).mockResolvedValue({
      data: {
        data: {
          page: 1,
          page_size: 50,
          total: 2,
          subjects: [
            { subject_type: 'member', user_id: 101, display_name: 'Alice', email: 'alice@example.com', selectable: true },
            { subject_type: 'member', user_id: 102, display_name: 'Bob', email: 'bob@example.org', selectable: true },
          ],
        },
      },
    })
    ;(getTeamUsageSubjectDashboard as any).mockResolvedValue({ data: { data: usageSnapshot } })
    ;(getTeamUsageAudit as any).mockResolvedValue({
      data: {
        data: {
          items: [
            {
              id: 2,
              actor_user_id: 100,
              group_id: '43',
              group_name: 'Group Beta',
              action: 'set_rate_multiplier',
              status: 'succeeded',
              changed: true,
              old_multiplier: 1,
              new_multiplier: 2,
              reason: 'Hidden audit reason',
              created_at: '2026-06-26T00:01:00Z',
              updated_at: '2026-06-26T00:01:00Z',
            },
          ],
          page: 1,
          page_size: 20,
          total: 1,
        },
      },
    })

    const router = createTestRouter()
    await router.push('/')
    await router.isReady()
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    expect(wrapper.find('[data-testid="usage-subject-selector"]').exists()).toBe(false)
    expect(listTeamUsageSubjects).not.toHaveBeenCalled()
    expect(getTeamUsageSubjectDashboard).not.toHaveBeenCalled()
    expect(getTeamUsageAudit).not.toHaveBeenCalled()
    expect(wrapper.text()).not.toContain('Audit')
    expect(wrapper.text()).not.toContain('Hidden audit reason')
  })

  it('does not render member-scoped quota rows on personal usage', async () => {
    const { getUserProviders } = await import('@/api/user')
    const { getUserUsageDashboard } = await import('@/api/userUsage')
    const { listTeamUsageSubjects, getTeamUsageSubjectDashboard, getTeamUsageAudit } = await import('@/api/teamUsage')
    ;(getUserProviders as any).mockResolvedValue({
      data: {
        data: {
          providers: [
            {
              id: 1,
              name: 'prod',
              display_name: 'Production',
              base_url: 'https://relay.example.com',
              default_model: 'gpt-5.4',
              is_primary: true,
              groups: [{ group_id: '42', group_name: 'Group Alpha', platform: 'openai', credential: { state: 'existing_hidden' } }],
            },
          ],
        },
      },
    })
    ;(getUserUsageDashboard as any).mockResolvedValue({
      data: {
        data: {
          ...usageSnapshot,
          subject_subscription_groups: [
            {
              group_id: '42',
              group_name: 'Group Alpha',
              platform: 'openai',
              subscription_status: 'active',
              inherited_default_multiplier: 1,
              system_default_multiplier: 1,
              user_multiplier: null,
              effective_multiplier: 1,
              multiplier_source: 'group',
              daily_display_used_usd: 0,
              weekly_display_used_usd: 0,
              monthly_display_used_usd: 80,
              daily_usage_usd: 0,
              weekly_usage_usd: 0,
              monthly_usage_usd: 80,
              monthly_effective_allowance_usd: 500,
              usage_value_basis: 'raw_actual_cost',
              quota_window_basis: 'sub2api_enforcement_window',
              editable: true,
            },
          ],
        },
      },
    })
    ;(listTeamUsageSubjects as any).mockResolvedValue({
      data: {
        data: {
          page: 1,
          page_size: 50,
          total: 2,
          subjects: [
            { subject_type: 'member', user_id: 101, display_name: 'Alice', email: 'alice@example.com', selectable: true },
            { subject_type: 'member', user_id: 102, display_name: 'Bob', email: 'bob@example.org', selectable: true },
          ],
        },
      },
    })
    ;(getTeamUsageSubjectDashboard as any).mockResolvedValue({ data: { data: usageSnapshot } })
    ;(getTeamUsageAudit as any).mockResolvedValue({
      data: { data: { items: [], page: 1, page_size: 20, total: 0 } },
    })

    const router = createTestRouter()
    await router.push('/')
    await router.isReady()
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    expect(wrapper.find('[data-testid="usage-subject-selector"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Subscription groups')
    expect(wrapper.find('[data-testid="edit-multiplier-42"]').exists()).toBe(false)
    expect(listTeamUsageSubjects).not.toHaveBeenCalled()
    expect(getTeamUsageSubjectDashboard).not.toHaveBeenCalled()
    expect(getTeamUsageAudit).not.toHaveBeenCalled()
  })

  it('renders homepage group quota cards above the usage stats', async () => {
    const { getUserProviders } = await import('@/api/user')
    const { getUserUsageDashboard, getUserUsageGroupQuotas } = await import('@/api/userUsage')
    ;(getUserProviders as any).mockResolvedValue({
      data: {
        data: {
          providers: [
            {
              id: 1,
              name: 'prod',
              display_name: 'Production',
              base_url: 'https://relay.example.com',
              default_model: 'gpt-5.4',
              is_primary: true,
              groups: [{ group_id: '42', group_name: 'Group Alpha', platform: 'openai', credential: { state: 'existing_hidden' } }],
            },
          ],
        },
      },
    })
    ;(getUserUsageDashboard as any).mockResolvedValue({ data: { data: usageSnapshotWithQuotas } })
    ;(getUserUsageGroupQuotas as any).mockResolvedValue(quotaResponse(usageSnapshotWithQuotas.group_quotas))

    const router = createTestRouter()
    await router.push('/')
    await router.isReady()
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    expect(wrapper.text()).toContain('Monthly quota used')
    expect(wrapper.text()).toContain('Group Alpha')
    expect(wrapper.text()).toContain('$32.40 / $100.00')
    expect(wrapper.text()).toContain('$18.20 / ∞')
  })

  it('renders the selected subscription reset and OAuth pool snapshot per group', async () => {
    const { getUserProviders } = await import('@/api/user')
    ;(getUserProviders as any).mockResolvedValue({
      data: {
        data: {
          providers: [{
            id: 1,
            name: 'prod',
            display_name: 'Production',
            base_url: 'https://relay.example.com',
            default_model: 'gpt-5.4',
            is_primary: true,
            groups: [{ group_id: '42', group_name: 'Group Alpha', platform: 'openai', credential: { state: 'existing_hidden' } }],
          }],
        },
      },
    })
    ;(getUserUsageDashboard as any).mockResolvedValue({ data: { data: usageSnapshotWithQuotas } })
    ;(getUserUsageGroupQuotas as any).mockResolvedValue(quotaResponse({
      ...usageSnapshotWithQuotas.group_quotas,
      groups: [{ ...usageSnapshotWithQuotas.group_quotas.groups[0], reset_at: '2099-07-22T00:00:00Z' }],
    }))
    ;(getUserUsageGroupPoolUsage as any).mockResolvedValue({
      data: {
        data: {
          group_pool_usage: {
            status: 'ok',
            groups: [{
              group_id: '42',
              status: 'partial',
              average_weekly_utilization: 37.5,
              valid_oauth_accounts: 3,
              total_active_oauth_accounts: 4,
              next_reset_at: '2099-07-23T00:00:00Z',
              as_of: '2099-07-15T00:00:00Z',
              accounts: [{ id: 107, name: 'upstream@example.com', plan_type: 'pro', priority: 1 }],
              members: ['alice@example.com', 'bob@example.org'],
            }],
          },
          pool_usage_freshness: { as_of: '2099-07-15T00:00:00Z', cache_status: 'uncached', source_status: 'ok' },
        },
      },
    })

    const router = createTestRouter()
    await router.push('/usage')
    await router.isReady()
    const wrapper = withTeleportedContent(mount(DashboardView, { global: { plugins: [createPinia(), router] } }))
    await flushPromises()

    expect(wrapper.find('[data-testid="usage-subscription-reset-42"]').exists()).toBe(true)
    await vi.waitFor(() => {
      const pool = wrapper.find('[data-testid="usage-pool-42"]')
      expect(pool.exists()).toBe(true)
      expect(pool.text()).toContain('OAuth pool')
      expect(pool.text()).toContain('37.5%')
      expect(pool.text()).not.toContain('3 / 4')
    })

    await wrapper.get('[data-testid="usage-pool-42"]').trigger('focus')
    await vi.waitFor(() => {
      const details = wrapper.get('[data-testid="usage-pool-details-42"]')
      expect(details.isVisible()).toBe(true)
      expect(details.text()).toContain('3 / 4')
      expect(details.text()).toContain('not your personal Used / Quota')
      expect(details.text()).toContain('Next pool reset')
      expect(details.text()).toContain('Snapshot as of')
      expect(details.text()).toContain('Upstream accounts')
      expect(details.text()).toContain('#107 upstream@example.com')
      expect(details.text()).toContain('Pro 20x')
      expect(details.text()).toContain('Pool members (2)')
      expect(details.text()).toContain('alice@example.com')
      expect(details.text()).toContain('bob@example.org')
    })
    wrapper.unmount()
  })

  it('constrains a single quota card to an intentional readable width', async () => {
    const { getUserUsageDashboard, getUserUsageGroupQuotas } = await import('@/api/userUsage')
    const singleGroupQuotas = {
      ...usageSnapshotWithQuotas.group_quotas,
      groups: [usageSnapshotWithQuotas.group_quotas.groups[0]],
    }
    ;(getUserUsageDashboard as any).mockResolvedValue({
      data: { data: { ...usageSnapshotWithQuotas, group_quotas: singleGroupQuotas } },
    })
    ;(getUserUsageGroupQuotas as any).mockResolvedValue(quotaResponse(singleGroupQuotas))

    const router = createTestRouter()
    await router.push('/usage')
    await router.isReady()
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    const quotaGrid = wrapper.get('.max-w-xl')
    expect(quotaGrid.classes()).toContain('max-w-xl')
    expect(quotaGrid.findAll('article')).toHaveLength(1)
  })

  it('opens quota reset request modal from group quota cards and submits a request', async () => {
    const { getUserProviders } = await import('@/api/user')
    const { getUserUsageDashboard, getUserUsageGroupQuotas } = await import('@/api/userUsage')
    const { getQuotaResetOptions, createQuotaResetRequest } = await import('@/api/quotaReset')
    ;(getUserProviders as any).mockResolvedValue({
      data: {
        data: {
          providers: [
            {
              id: 1,
              name: 'prod',
              display_name: 'Production',
              base_url: 'https://relay.example.com',
              default_model: 'gpt-5.4',
              is_primary: true,
              groups: [{ group_id: '42', group_name: 'Group Alpha', platform: 'openai', credential: { state: 'existing_hidden' } }],
            },
          ],
        },
      },
    })
    ;(getUserUsageDashboard as any).mockResolvedValue({ data: { data: usageSnapshotWithQuotas } })
    ;(getUserUsageGroupQuotas as any).mockResolvedValue(quotaResponse(usageSnapshotWithQuotas.group_quotas))
    ;(getQuotaResetOptions as any).mockResolvedValue({
      data: {
        data: {
          provider_id: 1,
          groups: [
            {
              group_id: '42',
              group_name: 'Group Alpha',
              platform: 'openai',
              daily_usage_usd: 10,
              weekly_usage_usd: 20,
              monthly_usage_usd: 30,
              daily_limit_usd: 100,
            },
          ],
        },
      },
    })
    ;(createQuotaResetRequest as any).mockResolvedValue({ data: { data: { id: 9, status: 'pending' } } })

    const router = createTestRouter()
    await router.push('/')
    await router.isReady()
    const pinia = createPinia()
    useAuthStore(pinia).user = { id: 10, username: 'alice', email: 'alice@example.com', role: 'user', auth_source: 'ldap' }
    const wrapper = withTeleportedContent(mount(DashboardView, { global: { plugins: [pinia, router] } }))
    await flushPromises()
    await vi.dynamicImportSettled()
    await flushPromises()

    await wrapper.get('[data-testid="open-quota-reset-request"]').trigger('click')
    await flushPromises()
    await vi.dynamicImportSettled()
    await flushPromises()
    await wrapper.get('[data-testid="quota-reset-group-select"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="quota-reset-group-option-42"]').trigger('click')
    await flushPromises()
    await wrapper.get('textarea').setValue('Need reset for a build investigation')
    await wrapper.get('[data-testid="quota-reset-submit"]').trigger('click')
    await flushPromises()

    expect(getQuotaResetOptions).toHaveBeenCalled()
    expect(createQuotaResetRequest).toHaveBeenCalledWith({
      group_id: '42',
      reason: 'Need reset for a build investigation',
    })
  })

  it('shows a separate error when quota reset options cannot be loaded', async () => {
    const { getUserProviders } = await import('@/api/user')
    const { getUserUsageDashboard, getUserUsageGroupQuotas } = await import('@/api/userUsage')
    const { getQuotaResetOptions } = await import('@/api/quotaReset')
    ;(getUserProviders as any).mockResolvedValue({
      data: {
        data: {
          providers: [{
            id: 1,
            name: 'prod',
            display_name: 'Production',
            base_url: 'https://relay.example.com',
            default_model: 'gpt-5.4',
            is_primary: true,
            groups: [{ group_id: '42', group_name: 'Group Alpha', platform: 'openai', credential: { state: 'existing_hidden' } }],
          }],
        },
      },
    })
    ;(getUserUsageDashboard as any).mockResolvedValue({ data: { data: usageSnapshotWithQuotas } })
    ;(getUserUsageGroupQuotas as any).mockResolvedValue(quotaResponse(usageSnapshotWithQuotas.group_quotas))
    ;(getQuotaResetOptions as any).mockRejectedValue(new Error('synthetic options outage'))

    const messageError = vi.spyOn(ElMessage, 'error').mockImplementation(() => undefined as any)
    const router = createTestRouter()
    await router.push('/')
    await router.isReady()
    const pinia = createPinia()
    useAuthStore(pinia).user = { id: 10, username: 'alice', email: 'alice@example.com', role: 'user', auth_source: 'ldap' }
    const wrapper = withTeleportedContent(mount(DashboardView, { global: { plugins: [pinia, router] } }))
    await flushPromises()
    await vi.dynamicImportSettled()
    await flushPromises()

    await wrapper.get('[data-testid="open-quota-reset-request"]').trigger('click')
    await flushPromises()

    expect(messageError).toHaveBeenCalledWith('Failed to load access groups')
    messageError.mockRestore()
  })

  it('shows a specific message when the selected group loses its positive limit', async () => {
    const { getUserProviders } = await import('@/api/user')
    const { getUserUsageDashboard, getUserUsageGroupQuotas } = await import('@/api/userUsage')
    const { getQuotaResetOptions, createQuotaResetRequest } = await import('@/api/quotaReset')
    ;(getUserProviders as any).mockResolvedValue({
      data: {
        data: {
          providers: [{
            id: 1,
            name: 'prod',
            display_name: 'Production',
            base_url: 'https://relay.example.com',
            default_model: 'gpt-5.4',
            is_primary: true,
            groups: [{ group_id: '42', group_name: 'Group Alpha', platform: 'openai', credential: { state: 'existing_hidden' } }],
          }],
        },
      },
    })
    ;(getUserUsageDashboard as any).mockResolvedValue({ data: { data: usageSnapshotWithQuotas } })
    ;(getUserUsageGroupQuotas as any).mockResolvedValue(quotaResponse(usageSnapshotWithQuotas.group_quotas))
    ;(getQuotaResetOptions as any).mockResolvedValue({
      data: {
        data: {
          provider_id: 1,
          groups: [{
            group_id: '42',
            group_name: 'Group Alpha',
            platform: 'openai',
            daily_usage_usd: 10,
            weekly_usage_usd: 20,
            monthly_usage_usd: 30,
            daily_limit_usd: 100,
          }],
        },
      },
    })
    ;(createQuotaResetRequest as any).mockRejectedValue({
      response: { data: { message: 'subscription_limit_required' } },
    })

    const messageError = vi.spyOn(ElMessage, 'error').mockImplementation(() => undefined as any)
    const router = createTestRouter()
    await router.push('/')
    await router.isReady()
    const pinia = createPinia()
    useAuthStore(pinia).user = { id: 10, username: 'alice', email: 'alice@example.com', role: 'user', auth_source: 'ldap' }
    const wrapper = withTeleportedContent(mount(DashboardView, { global: { plugins: [pinia, router] } }))
    await flushPromises()
    await vi.dynamicImportSettled()
    await flushPromises()

    await wrapper.get('[data-testid="open-quota-reset-request"]').trigger('click')
    await flushPromises()
    await vi.dynamicImportSettled()
    await flushPromises()
    await wrapper.get('[data-testid="quota-reset-group-select"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="quota-reset-group-option-42"]').trigger('click')
    await wrapper.get('textarea').setValue('Need reset for a build investigation')
    await wrapper.get('[data-testid="quota-reset-submit"]').trigger('click')
    await flushPromises()

    expect(messageError).toHaveBeenCalledWith('This access group has no configured positive quota and cannot be reset.')
    expect(wrapper.find('[data-testid="quota-reset-submit"]').exists()).toBe(false)
    messageError.mockRestore()
  })

  it('hides the quota section when the snapshot reports empty quotas', async () => {
    const { getUserProviders } = await import('@/api/user')
    const { getUserUsageDashboard } = await import('@/api/userUsage')
    ;(getUserProviders as any).mockResolvedValue({ data: { data: { providers: [] } } })
    ;(getUserUsageDashboard as any).mockResolvedValue({ data: { data: usageSnapshot } })

    const router = createTestRouter()
    await router.push('/')
    await router.isReady()
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    expect(wrapper.text()).not.toContain('Group Quotas')
  })

  it('shows a lightweight unavailable message when quota loading degrades', async () => {
    const { getUserProviders } = await import('@/api/user')
    const { getUserUsageDashboard, getUserUsageGroupQuotas } = await import('@/api/userUsage')
    ;(getUserProviders as any).mockResolvedValue({ data: { data: { providers: [] } } })
    ;(getUserUsageDashboard as any).mockResolvedValue({
      data: {
        data: {
          ...usageSnapshot,
          group_quotas: { status: 'unavailable', unit_label: 'USD', message: 'Group quotas are temporarily unavailable.', groups: [] },
        },
      },
    })
    ;(getUserUsageGroupQuotas as any).mockResolvedValue(quotaResponse({
      status: 'unavailable',
      unit_label: 'USD',
      message: 'Group quotas are temporarily unavailable.',
      groups: [],
    }))

    const router = createTestRouter()
    await router.push('/')
    await router.isReady()
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    expect(wrapper.text()).toContain('Group usage & quota')
    expect(wrapper.text()).toContain('temporarily unavailable')
    expect(wrapper.text()).toContain('Usage trend')
    expect(wrapper.text()).toContain('Model Distribution')
  })

  it('shows quota skeleton loading while range refresh is in flight', async () => {
    const { getUserProviders } = await import('@/api/user')
    const { getUserUsageDashboard, getUserUsageGroupQuotas } = await import('@/api/userUsage')
    const refresh = deferred<{ data: { data: typeof usageSnapshotWithQuotas } }>()
    const quotaRefresh = deferred<any>()
    ;(getUserProviders as any).mockResolvedValue({
      data: {
        data: {
          providers: [
            {
              id: 1,
              name: 'prod',
              display_name: 'Production',
              base_url: 'https://relay.example.com',
              default_model: 'gpt-5.4',
              is_primary: true,
              groups: [{ group_id: '42', group_name: 'Group Alpha', platform: 'openai', credential: { state: 'existing_hidden' } }],
            },
          ],
        },
      },
    })
    ;(getUserUsageDashboard as any)
      .mockResolvedValueOnce({ data: { data: usageSnapshotWithQuotas } })
      .mockReturnValueOnce(refresh.promise)
    ;(getUserUsageGroupQuotas as any)
      .mockResolvedValueOnce(quotaResponse(usageSnapshotWithQuotas.group_quotas))
      .mockReturnValueOnce(quotaRefresh.promise)

    const router = createTestRouter()
    await router.push('/')
    await router.isReady()
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    expect(wrapper.text()).toContain('$32.40 / $100.00')

    await wrapper.get('[data-test="range-30d"]').trigger('click')
    wrapper.get('[data-testid="usage-group-quotas-loading"]')

    refresh.resolve({ data: { data: usageSnapshotWithQuotas } })
    quotaRefresh.resolve(quotaResponse(usageSnapshotWithQuotas.group_quotas))
    await flushPromises()
    expect(wrapper.find('[data-testid="usage-group-quotas-loading"]').exists()).toBe(false)
  })

  it('does not render a homepage guide card for users without reusable AI access', async () => {
    const { getUserProviders } = await import('@/api/user')
    const { getUserUsageDashboard } = await import('@/api/userUsage')
    ;(getUserProviders as any).mockResolvedValue({
      data: {
        data: {
          providers: [
            {
              id: 1,
              name: 'prod',
              display_name: 'Production',
              base_url: 'https://relay.example.com',
              default_model: 'gpt-5.4',
              is_primary: true,
              groups: [{ group_id: '42', group_name: 'Group Alpha', platform: 'openai', credential: { state: 'missing' } }],
            },
          ],
        },
      },
    })
    ;(getUserUsageDashboard as any).mockResolvedValue({
      data: {
        data: {
          configured: false,
          range: { start_date: '2026-06-09', end_date: '2026-06-15', granularity: 'day', timezone: 'Asia/Shanghai' },
          stats: null,
          trend: [],
          models: [],
        },
      },
    })
    const router = createTestRouter()
    await router.push('/')
    await router.isReady()
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    expect(getUserProviders).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid^="home-guide-"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Complete AI setup first')
    expect(wrapper.text()).not.toContain('Complete AI service configuration')
    expect(wrapper.text()).not.toContain('Go to AI Setup & Configuration')
    expect(wrapper.text()).not.toContain('Platform Signals')
  })

  it('keeps missing AI access reminders out of the home page', async () => {
    const { getUserProviders } = await import('@/api/user')
    const { getUserUsageDashboard } = await import('@/api/userUsage')
    ;(getUserProviders as any).mockResolvedValue({
      data: {
        data: {
          providers: [
            {
              id: 1,
              name: 'prod',
              display_name: 'Production',
              base_url: 'https://relay.example.com',
              default_model: 'gpt-5.4',
              is_primary: true,
              groups: [{ group_id: '42', group_name: 'Group Alpha', platform: 'openai', credential: { state: 'missing' } }],
            },
          ],
        },
      },
    })
    ;(getUserUsageDashboard as any).mockResolvedValue({
      data: {
        data: {
          configured: false,
          range: { start_date: '2026-06-09', end_date: '2026-06-15', granularity: 'day', timezone: 'Asia/Shanghai' },
          stats: null,
          trend: [],
          models: [],
        },
      },
    })

    const router = createTestRouter()
    await router.push('/')
    await router.isReady()
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    expect(wrapper.find('[data-testid^="home-guide-"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Complete AI setup first')
    expect(wrapper.text()).not.toContain('Complete AI service configuration')
    expect(wrapper.text()).not.toContain('Go to AI Setup & Configuration')
  })

  it('keeps users with access but no effective usage on the usage dashboard', async () => {
    const { getUserProviders } = await import('@/api/user')
    const { getUserUsageDashboard } = await import('@/api/userUsage')
    ;(getUserProviders as any).mockResolvedValue({
      data: {
        data: {
          providers: [
            {
              id: 1,
              name: 'prod',
              display_name: 'Production',
              base_url: 'https://relay.example.com',
              default_model: 'gpt-5.4',
              is_primary: true,
              groups: [{ group_id: '42', group_name: 'Group Alpha', platform: 'openai', credential: { state: 'existing_hidden' } }],
            },
          ],
        },
      },
    })
    ;(getUserUsageDashboard as any).mockResolvedValue({
      data: {
        data: {
          configured: true,
          range: { start_date: '2026-06-09', end_date: '2026-06-15', granularity: 'day', timezone: 'Asia/Shanghai' },
          stats: {
            total_requests: 0,
            total_input_tokens: 0,
            total_output_tokens: 0,
            total_cache_creation_tokens: 0,
            total_cache_read_tokens: 0,
            total_tokens: 0,
            total_cost: 0,
            total_actual_cost: 0,
            today_requests: 0,
            today_input_tokens: 0,
            today_output_tokens: 0,
            today_cache_creation_tokens: 0,
            today_cache_read_tokens: 0,
            today_tokens: 0,
            today_cost: 0,
            today_actual_cost: 0,
            average_duration_ms: 0,
            rpm: 0,
            tpm: 0,
          },
          trend: [],
          models: [],
        },
      },
    })
    const router = createTestRouter()
    await router.push('/')
    await router.isReady()
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    expect(getUserProviders).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid^="home-guide-"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('AI setup is ready, start your first usage')
    expect(wrapper.text()).not.toContain('Go to AI Setup & Configuration')
  })

  it('shows usage without a setup guide for established users', async () => {
    const { getUserProviders } = await import('@/api/user')
    const { getUserUsageDashboard } = await import('@/api/userUsage')
    ;(getUserProviders as any).mockResolvedValue({
      data: {
        data: {
          providers: [
            {
              id: 1,
              name: 'prod',
              display_name: 'Production',
              base_url: 'https://relay.example.com',
              default_model: 'gpt-5.4',
              is_primary: true,
              groups: [{ group_id: '42', group_name: 'Group Alpha', platform: 'openai', credential: { state: 'existing_hidden' } }],
            },
          ],
        },
      },
    })
    ;(getUserUsageDashboard as any).mockResolvedValue({ data: { data: usageSnapshot } })

    const router = createTestRouter()
    await router.push('/')
    await router.isReady()
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    expect(getUserProviders).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid^="home-guide-"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('AI setup completed')
    expect(wrapper.text()).not.toContain('View setup guidance')
    expect(wrapper.text()).not.toContain('Check recent records')
    expect(wrapper.text()).not.toContain('Connect a repository')
    expect(wrapper.text()).not.toContain('I am an engineer')
    expect(wrapper.text()).not.toContain('7 Days Cost')
    expect(wrapper.text()).not.toContain('$0.6000')
  })

  it('does not render the developer helper toggle or cards on the home page', async () => {
    const { getUserProviders } = await import('@/api/user')
    const { getUserUsageDashboard } = await import('@/api/userUsage')
    ;(getUserProviders as any).mockResolvedValue({
      data: {
        data: {
          providers: [
            {
              id: 1,
              name: 'prod',
              display_name: 'Production',
              base_url: 'https://relay.example.com',
              default_model: 'gpt-5.4',
              is_primary: true,
              groups: [{ group_id: '42', group_name: 'Group Alpha', platform: 'openai', credential: { state: 'existing_hidden' } }],
            },
          ],
        },
      },
    })
    ;(getUserUsageDashboard as any).mockResolvedValue({ data: { data: usageSnapshot } })

    const router = createTestRouter()
    await router.push('/')
    await router.isReady()
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    expect(wrapper.text()).not.toContain('Check recent records')
    expect(wrapper.text()).not.toContain('Connect a repository')
    expect(wrapper.find('[data-testid="home-developer-toggle"]').exists()).toBe(false)
  })

  it('shows a usage unavailable state instead of setup guidance when homepage data fails', async () => {
    const { getUserProviders } = await import('@/api/user')
    const { getUserUsageDashboard } = await import('@/api/userUsage')
    ;(getUserProviders as any).mockRejectedValue(new Error('provider network error'))
    ;(getUserUsageDashboard as any).mockRejectedValue(new Error('usage network error'))

    const router = createTestRouter()
    await router.push('/')
    await router.isReady()
    const wrapper = mount(DashboardView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    expect(getUserProviders).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('Usage dashboard is temporarily unavailable')
    expect(wrapper.text()).not.toContain('Complete AI setup first')
    expect(wrapper.text()).not.toContain('Go to AI Setup & Configuration')
  })
})

describe('DashboardView decoupled stats', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    setLocale('en-US')
    vi.clearAllMocks()
    ;(getTeamUsageScope as any).mockResolvedValue({
      data: { data: { is_representative: false, departments: null } },
    })
  })

  function mountDashboard() {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', name: 'Dashboard', component: DashboardView },
        { path: '/user', name: 'User', component: { template: '<div />' } },
      ],
    })
    return router.push('/').then(() => mount(DashboardView, { global: { plugins: [createPinia(), router] } }))
  }

  it('renders trend and models even when the standalone stats read fails', async () => {
    const snapshot = {
      ...usageSnapshot,
      stats: null,
      section_errors: { stats: 'unavailable' },
    }
    ;(getUserUsageDashboard as any).mockResolvedValue({ data: { data: snapshot } })
    ;(getUserUsageStats as any).mockResolvedValue({
      data: { data: { stats: null, available: false, error: 'timeout' } },
    })
    ;(getUserUsageGroupQuotas as any).mockResolvedValue({
      data: { data: { group_quotas: { status: 'empty', unit_label: 'USD', groups: [] }, quota_freshness: { as_of: null, cache_status: 'miss', source_status: 'ok' } } },
    })
    ;(getUserUsageGroupPoolUsage as any).mockResolvedValue({
      data: { data: { group_pool_usage: { status: 'empty', groups: [] }, pool_usage_freshness: { as_of: null, cache_status: 'miss', source_status: 'ok' } } },
    })

    const wrapper = await mountDashboard()
    await flushPromises()

    // The page keeps the charts and says the stats section is unavailable
    // instead of blanking the whole usage view.
    expect(wrapper.text()).not.toContain('Usage service is busy')
    expect(wrapper.get('[data-testid="usage-stats-duration"]').text()).toContain('--')
    expect(wrapper.get('[data-testid="usage-stats-duration"]').text()).toContain('Stats are unavailable')
    expect(wrapper.get('[data-testid="usage-stats-duration"]').text()).not.toContain('rest of the data')
    expect(wrapper.text()).toContain('30 Days Requests')
  })

  it('fills the stats cards from the standalone stats read', async () => {
    ;(getUserUsageDashboard as any).mockResolvedValue({
      data: { data: { ...usageSnapshot, stats: null } },
    })
    ;(getUserUsageStats as any).mockResolvedValue({
      data: { data: { stats: usageSnapshot.stats, available: true, cache_status: 'miss' } },
    })
    ;(getUserUsageGroupQuotas as any).mockResolvedValue({
      data: { data: { group_quotas: { status: 'empty', unit_label: 'USD', groups: [] }, quota_freshness: { as_of: null, cache_status: 'miss', source_status: 'ok' } } },
    })
    ;(getUserUsageGroupPoolUsage as any).mockResolvedValue({
      data: { data: { group_pool_usage: { status: 'empty', groups: [] }, pool_usage_freshness: { as_of: null, cache_status: 'miss', source_status: 'ok' } } },
    })

    const wrapper = await mountDashboard()
    await flushPromises()

    expect(wrapper.get('[data-testid="usage-stats-duration"]').text()).toContain('ms')
    expect(wrapper.get('[data-testid="usage-stats-duration"]').text()).not.toContain('Stats are unavailable')
  })
})
