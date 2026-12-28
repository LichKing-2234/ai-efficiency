import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import type { InternalAxiosRequestConfig } from 'axios'
import { ElMessageBox, type MessageBoxData } from 'element-plus'
import client from '@/api/client'
import RelayPlanningView from '@/views/admin/RelayPlanningView.vue'

function fixture(id: number, groupCount = 1) {
  const group_ids = Array.from({ length: groupCount }, (_, i) => id * 100 + i)
  const account_pools = group_ids.map((target_group_id, i) => ({
    target_group_id,
    current: [{ id: id * 10 + i, name: 'Example ' + i, platform: 'openai', status: 'active', schedulable: true, priority: 1 }],
    desired: [{ account_id: id * 10 + i, priority: 1 }],
    drift: false,
  }))
  return {
    id, provider_id: 7, department_id: 'dept-' + id, department_name: 'Unit ' + id, platform: 'openai',
    status: 'active', source_group_id: 42, template_group_id: 42, weekly_cost_target: 50,
    member_assignments: { '1': group_ids[0] }, group_ids, account_pools,
    desired_accounts: Object.fromEntries(account_pools.map(p => [p.target_group_id, p.desired])),
    account_management_initialized: true, baseline_revision: 1, updated_at: '2026-01-01T00:00:00Z',
  }
}

function preview(mapping: ReturnType<typeof fixture>) {
  return {
    ...mapping, mapping_id: mapping.id, group_count: mapping.group_ids.length,
    candidates: [{ user_id: 1, username: 'Member', range_cost: 1, week_cost: 0, selected: true }],
    assignments: mapping.account_pools.map((pool, index) => ({
      index, target_group_id: pool.target_group_id, target_group_name: 'Group ' + pool.target_group_id,
      user_ids: index === 0 ? [1] : [], accounts: pool.current, desired_accounts: pool.desired, total_cost: 0,
    })),
    target_summaries: [], unmanaged_members: [], relationship_fingerprint: 'preview-' + mapping.id,
  }
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (err: Error) => void
  const promise = new Promise<T>((ok, fail) => { resolve = ok; reject = fail })
  return { resolve, reject, promise }
}

const originalAdapter = client.defaults.adapter
const requests: InternalAxiosRequestConfig[] = []
const byPath = (suffix: string) => requests.filter(request => request.url?.endsWith(suffix))
let close: (() => void) | undefined
beforeEach(() => {
  requests.length = 0
  window.history.replaceState({}, '', '/?view=tree')
  vi.stubGlobal('matchMedia', () => ({ matches: true, addEventListener() {}, removeEventListener() {} }))
})
afterEach(() => {
  close?.()
  close = undefined
  client.defaults.adapter = originalAdapter
  window.history.replaceState({}, '', '/')
  vi.unstubAllGlobals()
  vi.useRealTimers()
  expect(requests.filter(r => r.method !== 'get' && !r.url?.endsWith('/replan'))).toEqual([])
})

async function openTree(mappings: ReturnType<typeof fixture>[], override: (req: InternalAxiosRequestConfig) => unknown = () => undefined, stubTeleport = true) {
  client.defaults.adapter = async config => {
    requests.push(config)
    const url = config.url!
    const defaults = () => {
      if (url.endsWith('/subscription-options')) return { providers: [{ id: 7, name: 'Test', groups: [] }] }
      if (url.endsWith('/mappings')) return { items: config.params.summary
        ? mappings.map(m => ({ ...m, account_pools: null, alignment: 'unknown' })) : mappings }
      if (url.endsWith('/replan')) return preview(mappings.find(m => url.endsWith('/' + m.id + '/replan'))!)
      if (url.endsWith('/groups')) return { groups: [] }
      if (url.endsWith('/accounts')) return { accounts: [] }
      if (url.endsWith('/week-usage')) return { items: {} }
      return { items: [] }
    }
    const data = await (override(config) ?? defaults())
    return { config, status: 200, statusText: 'OK', headers: {}, data: { data } }
  }
  const wrapper = mount(RelayPlanningView, {
    global: { stubs: { teleport: stubTeleport, ElSelect: true, ElOption: true, ElInputNumber: true, AppLayout: { template: '<div><slot /></div>' } } },
  })
  close = () => wrapper.unmount()
  await flushPromises()
  async function select(id: number) {
    await wrapper.get('[data-testid="tree-group-head-' + id + '-0"]').trigger('click')
    await flushPromises()
  }
  return { wrapper, select }
}

it('shares the in-flight weekly read between opening the page and selecting the same provider', async () => {
  const usage = deferred<unknown>()
  const { wrapper, select } = await openTree([fixture(1, 6)], req => req.url?.endsWith('/week-usage') ? usage.promise : undefined)
  await select(1)
  expect(byPath('/week-usage')).toHaveLength(1)
  expect(byPath('/week-usage')[0].params.key_by).toBe('user_id')
  usage.resolve({ key_by: 'user_id', items: { '1': 12.3 } })
  await flushPromises()
  expect(wrapper.get('[data-testid="tree-member-1"]').text()).toContain('近7天 $12.30')
})

it.each([
  [{ items: { '1': 77 } }, '近7天 —'],
  [{ key_by: 'user_id', items: {} }, '近7天 —'],
  [{ key_by: 'user_id', items: { '1': 0 } }, '近7天 $0.00'],
])('distinguishes missing and observed zero weekly usage (%j)', async (reply, expected) => {
  const { wrapper, select } = await openTree([fixture(1)], req => req.url?.endsWith('/week-usage') ? reply : undefined)
  await select(1)
  expect(wrapper.get('[data-testid="tree-member-1"]').text()).toContain(expected)
})

it('retires a seven-day total at UTC midnight without polling', async () => {
  vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout'] })
  vi.setSystemTime(new Date('2026-01-01T23:59:59Z'))
  const { wrapper, select } = await openTree([fixture(1)], req => req.url?.endsWith('/week-usage')
    ? { key_by: 'user_id', items: { '1': 12 } } : undefined)
  await select(1)
  expect(wrapper.text()).toContain('近7天 $12.00')
  await vi.advanceTimersByTimeAsync(1000)
  expect(wrapper.text()).not.toContain('近7天 $12.00')
  expect(byPath('/week-usage')).toHaveLength(1)
})

it('loads each selected group once and renders concurrency without waiting for health or quota', async () => {
  const quota = deferred<unknown>()
  const health = deferred<unknown>()
  const { wrapper, select } = await openTree([fixture(1, 6)], req => {
    if (req.url?.endsWith('/account-quotas')) return quota.promise
    if (req.url?.endsWith('/groups')) return health.promise
    if (req.url?.endsWith('/100/accounts')) return { group_id: 100, accounts: [{ account_id: 10, concurrency: 8, current_concurrency: 2 }] }
  })
  await select(1)
  expect(byPath('/account-quotas')).toHaveLength(1)
  expect(byPath('/groups')).toHaveLength(1)
  expect(byPath('/accounts')).toHaveLength(6)
  const group = wrapper.get('[data-testid="tree-group-1-0"]')
  expect(group.text()).toContain('并发 2/8')
  expect(group.text()).not.toContain('券 0')
  quota.reject(new Error('quota unavailable'))
  health.resolve({ provider_id: 7, window: '1h', as_of: new Date().toISOString(), groups: [{ group_id: 100, status: 'ok', overview: { health_score: 92 } }] })
  await flushPromises()
  expect(group.text()).toContain('组健康 92')
  expect(group.text()).toContain('并发 2/8')
  expect(byPath('/accounts')).toHaveLength(6)
})


it('does not report outdated sweep credits or expired weekly quota over newer Relay facts', async () => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-12-25T10:00:00Z'))
  const { wrapper, select } = await openTree([fixture(1)], req => {
    if (req.url?.endsWith('/account-quotas')) return { items: [{
      account: { id: 10 },
      snapshot: { usage_updated_at: '2026-12-25T09:30:55Z', reset_credits: { available: 0, expires_at: [] } },
      observation: {
        observed_at: '2026-11-06T23:08:34Z',
        windows: [{ window_seconds: 604800, used_percent: 4, resets_at: '2026-11-13T22:00:00Z' }],
        reset_credits: { available: 2, expires_at: ['2026-11-30T20:08:16Z', '2026-12-01T22:37:59Z'] },
      },
    }] }
  })
  await select(1)
  for (const row of ['tree-account-metrics', 'tree-group-metrics']) {
    const metrics = wrapper.get(`[data-testid="${row}"]`).text()
    expect.soft(metrics).toContain('重置券 0')
    expect.soft(metrics).not.toContain('96%')
  }
  expect(byPath('/account-quotas')).toHaveLength(1)
})

it.each([
  ['2026-12-24', '2026-12-25', 0],
  ['2026-12-25', '2026-12-24', 1],
])('compares sweep %s and Relay usage %s without conflating the balance timestamp', async (sweep, usage, expected) => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-12-25T10:00:00Z'))
  const { wrapper, select } = await openTree([fixture(1)], req => {
    if (req.url?.endsWith('/account-quotas')) return { items: [{
      account: { id: 10 },
      observation: { observed_at: sweep + 'T03:00:00Z', reset_credits: { available: 1, expires_at: ['2026-12-27T00:00:00Z'] } },
      snapshot: { usage_updated_at: usage + 'T03:00:00Z', observed_at: sweep + 'T04:00:00Z', reset_credits: { available: 0 } },
    }] }
  })
  await select(1)
  expect(wrapper.get('[data-testid="tree-account-metrics"]').text()).toContain('重置券 ' + expected)
})

it('ages out credits and usage without fetching again or replacing capacity', async () => {
  vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout'] })
  vi.setSystemTime(new Date('2026-12-25T10:00:00Z'))
  const { wrapper, select } = await openTree([fixture(1)], req => {
    if (req.url?.endsWith('/100/accounts')) return { group_id: 100, accounts: [{ account_id: 10, concurrency: 7, current_concurrency: 1 }] }
    if (req.url?.endsWith('/account-quotas')) return { items: [{
      account: { id: 10 },
      observation: {
        observed_at: '2026-12-25T05:00:01Z',
        windows: [{ window_seconds: 18000, used_percent: 23, resets_at: null }],
        reset_credits: { available: 2, expires_at: ['2026-12-25T10:00:00Z', '2026-12-25T10:00:01Z'] },
      },
    }] }
  })
  await select(1)
  const row = wrapper.get('[data-testid="tree-account-metrics"]')
  expect(row.text()).toContain('重置券 1')
  expect(row.text()).toContain('5h 余 77%')
  await vi.advanceTimersByTimeAsync(1000)
  expect(row.text()).toContain('重置券 0')
  expect(row.text()).not.toContain('77%')
  expect(row.text()).toContain('并发 1/7')
  expect(byPath('/account-quotas')).toHaveLength(1)
})

it.each(['', 'not-a-time'])('keeps unverifiable positive credits unknown (%s)', async expiry => {
  const { wrapper, select } = await openTree([fixture(1)], req => {
    if (req.url?.endsWith('/account-quotas')) return { items: [{
      account: { id: 10 }, snapshot: { reset_credits: { available: 1, expires_at: expiry ? [expiry] : [] } },
    }] }
  })
  await select(1)
  expect(wrapper.get('[data-testid="tree-group-metrics"]').text()).toContain('重置券 —')
})

it('keeps the newest capacity for a shared account and refuses a stale health refresh', async () => {
  const m = fixture(1, 2)
  const earlier = deferred<unknown>()
  const { wrapper, select } = await openTree([m], req => {
    if (req.url?.endsWith('/100/accounts')) return earlier.promise
    if (req.url?.endsWith('/101/accounts')) return { group_id: 101, as_of: '2026-01-02T08:00:05Z',
      accounts: [{ account_id: 10, concurrency: 6, current_concurrency: null }] }
    if (req.url?.endsWith('/groups')) return { provider_id: 7, window: '1h', refreshing: true,
      as_of: '2026-01-02T07:56:00Z', groups: [{ group_id: 100, status: 'ok', overview: { health_score: 91 } }] }
  })
  await select(1)
  earlier.resolve({ group_id: 100, as_of: '2026-01-02T08:00:01Z',
    accounts: [{ account_id: 10, concurrency: 4, current_concurrency: 0 }] })
  await flushPromises()
  const row = wrapper.get('[data-testid="tree-group-1-0"]')
  expect(row.text()).toContain('并发 —/6')
  expect(row.text()).not.toContain('组健康 91')
})

it('never revives a previous positive sweep when a newer snapshot is incomplete', async () => {
  const { wrapper, select } = await openTree([fixture(1)], req => {
    if (req.url?.endsWith('/account-quotas')) return { items: [{
      account: { id: 10 }, snapshot: { usage_updated_at: '2026-01-02T00:00:00Z', reset_credits: null },
      observation: { observed_at: '2026-01-01T00:00:00Z', reset_credits: { available: 1, expires_at: ['2099-01-01T00:00:00Z'] } },
    }] }
  })
  await select(1)
  expect(wrapper.get('[data-testid="tree-account-metrics"]').text()).toContain('重置券 —')
})

it('rejects mismatched and failed monitoring reads and does not sum a missing candidate', async () => {
  const m = fixture(1)
  const { wrapper, select } = await openTree([m], req => {
    if (req.url?.endsWith('/groups')) return { provider_id: 8, window: '24h', groups: [{ group_id: 100, status: 'failed', overview: { health_score: 77 } }] }
    if (req.url?.endsWith('/account-quotas')) return { provider_id: 8, items: [{ account: { id: 10 }, snapshot: { reset_credits: { available: 0 } } }] }
    if (req.url?.endsWith('/replan')) return { ...preview(m), candidates: [] }
  })
  await select(1)
  const text = wrapper.get('[data-testid="tree-group-1-0"]').text()
  expect.soft(text).not.toContain('组健康 77')
  expect.soft(text).not.toContain('重置券 0')
  expect.soft(text).not.toContain('30天 $0')
})

it('never turns a missing account observation into an available quota or a zero group total', async () => {
  const m = fixture(1)
  const pool = m.account_pools[0]
  pool.current.push({ ...pool.current[0], id: 99, name: 'Second' })
  pool.desired.push({ account_id: 99, priority: 1 })
  const { wrapper, select } = await openTree([m], req => {
    if (req.url?.endsWith('/100/accounts')) return { group_id: 100, accounts: [{ account_id: 10, concurrency: 7, current_concurrency: 0 }] }
    if (req.url?.endsWith('/account-quotas')) return {
      items: [{ account: { id: 10 }, observation: { windows: [{ window_seconds: 18000, used_percent: null }], reset_credits: { available: 0 } } }],
    }
  })
  await select(1)
  const group = wrapper.get('[data-testid="tree-group-1-0"]')
  expect(group.text()).not.toContain('余 100%')
  expect(group.get('[data-testid="tree-account-metrics"]').text()).toContain('并发 0/7')
  expect(group.get('[data-testid="tree-account-metrics"]').text()).toContain('券 0')
  expect(group.get('[data-testid="tree-group-metrics"]').text()).not.toContain('并发 0/7')
  expect(group.get('[data-testid="tree-group-metrics"]').text()).not.toContain('券 0')
})


it('warms only the first visible plan, skips a pointer sweep and reuses a deliberate hover', async () => {
  const held = deferred<unknown>()
  const rows = Array.from({ length: 8 }, (_, i) => fixture(i + 1))
  const { wrapper, select } = await openTree(rows, req => req.url?.endsWith('/5/replan') ? held.promise : undefined)
  expect(byPath('/replan').map(req => req.url)).toEqual(['/admin/relay-planning/mappings/1/replan'])
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  for (const m of rows.slice(1)) {
    const row = wrapper.get(`[data-testid="tree-group-${m.id}-0"]`)
    await row.trigger('mouseenter')
    await vi.advanceTimersByTimeAsync(30)
    await row.trigger('mouseleave')
  }
  await vi.advanceTimersByTimeAsync(300)
  expect(byPath('/replan')).toHaveLength(1)
  await wrapper.get('[data-testid="tree-group-5-0"]').trigger('mouseenter')
  await vi.advanceTimersByTimeAsync(300)
  expect(byPath('/5/replan')).toHaveLength(1)
  await select(5)
  held.resolve(preview(rows[4]))
  await flushPromises()
  expect(byPath('/5/replan')).toHaveLength(1)
  expect(wrapper.get('[data-testid="tree-group-5-0"]').element.closest('[data-active=true]')).not.toBeNull()
})

it('never starts a duplicate prefetch when the foreground selection is already in flight', async () => {
  const held = deferred<unknown>()
  const rows = Array.from({ length: 6 }, (_, i) => fixture(i + 1))
  const { wrapper, select } = await openTree(rows, req => req.url?.endsWith('/6/replan') ? held.promise : undefined)
  await select(6)
  expect(byPath('/6/replan')).toHaveLength(1)
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  await wrapper.get('[data-testid="tree-group-6-0"]').trigger('mouseenter')
  await vi.advanceTimersByTimeAsync(300)
  expect(byPath('/6/replan')).toHaveLength(1)
  held.resolve(preview(rows[5]))
  await flushPromises()
})

it('keeps names, weekly spend and metrics with their provider when group and account IDs overlap', async () => {
  const first = fixture(1)
  const second = { ...first, id: 2, department_id: 'b', department_name: 'Second unit', provider_id: 8 }
  const options = [7, 8].map(id => ({ id, name: 'Relay ' + id, groups: [
    { group_id: '100', group_name: 'Provider ' + id + ' only', platform: 'openai' },
  ] }))
  const { wrapper, select } = await openTree([first, second], req => {
    if (req.url?.endsWith('/subscription-options')) return { providers: options }
    if (req.url?.endsWith('/week-usage')) return { key_by: 'user_id', items: { '1': 123.45 } }
    if (req.url?.endsWith('/100/accounts')) return { group_id: 100, accounts: [{ account_id: 10, current_concurrency: 7, concurrency: 12 }] }
  })
  expect(wrapper.get('[data-testid="tree-group-head-2-0"]').text()).toContain('Provider 8 only')
  await select(1)
  const other = wrapper.get('[data-testid="tree-group-2-0"]')
  if (!other.find('[data-testid="tree-member-1"]').exists()) {
    await wrapper.get('[data-testid="tree-group-toggle-2-0"]').trigger('click')
  }
  expect(other.text()).not.toContain('$123.45')
  expect(other.text()).not.toContain('并发 7/12')
  expect(wrapper.get('[data-testid="tree-group-1-0"]').text()).toContain('$123.45')
})


it('does not install an outdated direct preview after a concurrent mapping refresh', async () => {
  const rows = [fixture(1), fixture(2)]
  const held = deferred<unknown>()
  const previous = preview(rows[1])
  let reads = 0
  const { wrapper, select } = await openTree(rows, req => {
    if (req.url?.endsWith('/2/replan') && ++reads === 1) return held.promise
  })
  await select(1)
  await select(2)
  rows[1] = { ...rows[1], baseline_revision: 2, updated_at: '2026-02-01T00:00:00Z' }
  await wrapper.findAll('button').find(button => button.text() === 'Refresh mappings')!.trigger('click')
  await flushPromises()
  held.resolve(previous)
  await flushPromises()
  expect(wrapper.get('[data-testid="tree-group-2-0"]').element.closest('[data-active=true]')).toBeNull()
  expect(wrapper.get('[data-testid="tree-group-1-0"]').element.closest('[data-active=true]')).not.toBeNull()
  await select(2)
  expect(byPath('/2/replan')).toHaveLength(2)
  expect(wrapper.get('[data-testid="tree-group-2-0"]').element.closest('[data-active=true]')).not.toBeNull()
})

it('cancels departed reads and never starts queued capacity calls or displays the previous mapping metrics', async () => {
  const capacity = deferred<unknown>()
  const next = fixture(2)
  next.account_pools[0].current[0].id = 10
  const { wrapper, select } = await openTree([fixture(1, 8), next], req => {
    if (/groups\/1\d\d\/accounts$/.test(req.url!)) return capacity.promise
    if (req.url?.endsWith('/200/accounts')) return { group_id: 200, accounts: [{ account_id: 10, concurrency: 18, current_concurrency: 4 }] }
  })
  await select(1)
  const previous = byPath('/accounts')
  expect(previous).toHaveLength(3)
  await select(2)
  expect(previous.every(req => req.signal?.aborted)).toBe(true)
  capacity.resolve({ group_id: 100, accounts: [{ account_id: 10, current_concurrency: 1, concurrency: 3 }] })
  await flushPromises()
  expect(byPath('/accounts')).toHaveLength(4)
  expect(wrapper.get('[data-testid="tree-group-2-0"]').text()).toContain('并发 4/18')
})

it('reuses a completed same-provider sample briefly, never over UTC midnight, and honors explicit refresh', async () => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-01-01T23:59:56Z'))
  let sum = 7
  const { wrapper, select } = await openTree([fixture(1), fixture(2)], req => req.url?.endsWith('/week-usage')
    ? { key_by: 'user_id', items: { '1': sum++ } } : undefined)
  await select(1)
  expect(byPath('/week-usage')).toHaveLength(1)
  expect(wrapper.get('[data-testid="tree-group-1-0"]').text()).toContain('$7.00')
  vi.setSystemTime(new Date('2026-01-02T00:00:01Z'))
  await select(2)
  expect(wrapper.get('[data-testid="tree-group-2-0"]').text()).toContain('$8.00')
  await wrapper.findAll('button').find(button => button.text() === 'Refresh mappings')!.trigger('click')
  await flushPromises()
  expect(wrapper.get('[data-testid="tree-group-2-0"]').text()).toContain('$9.00')
  vi.setSystemTime(new Date('2026-01-02T00:01:01Z'))
  await select(1)
  expect(wrapper.get('[data-testid="tree-group-1-0"]').text()).toContain('$10.00')
})

it('uses the same scope for summary, details and retry when provider options arrive first', async () => {
  const first = fixture(1)
  const other = { ...fixture(2), provider_id: 8 }
  let failDetail = true
  const { wrapper } = await openTree([first, other], req => {
    if (req.url?.endsWith('/mappings') && !req.params.summary) {
      if (failDetail) return Promise.reject(new Error('details unavailable'))
      return { items: req.params.provider_id ? [first] : [first, other] }
    }
  })
  expect(wrapper.get('[data-testid="relay-tree-inspector"]').text()).not.toContain('状态加载中')
  expect(wrapper.get('[data-testid="tree-group-head-2-0"]').text()).toContain('方案账号 —')
  failDetail = false
  await wrapper.get('[data-testid="tree-details-error"] button').trigger('click')
  await flushPromises()
  expect(byPath('/mappings').map(req => req.params.provider_id)).toEqual([undefined, undefined, undefined])
  expect(wrapper.get('[data-testid="tree-group-head-2-0"]').text()).toContain('方案账号 1')
})

it('drops a completed warm preview after manual refresh even if only upstream bindings changed', async () => {
  const m = { ...fixture(1), account_management_initialized: false }
  const rows = [m]
  const { wrapper, select } = await openTree(rows)
  expect(byPath('/1/replan')).toHaveLength(1)
  const latest = structuredClone(m)
  latest.account_pools[0].current.push({ ...latest.account_pools[0].current[0], id: 88, name: 'New upstream account' })
  rows[0] = latest
  await wrapper.findAll('button').find(button => button.text() === 'Refresh mappings')!.trigger('click')
  await flushPromises()
  await select(1)
  expect(byPath('/1/replan')).toHaveLength(2)
  expect(wrapper.get('[data-testid="tree-group-head-1-0"]').text()).toContain('方案账号 2')
  expect(wrapper.get('[data-testid="tree-account-88"]').text()).toContain('New upstream account')
})

it('retains the summary and retry control when a detail reply lacks the expected collection', async () => {
  const { wrapper } = await openTree([fixture(1)], req => {
    if (req.url?.endsWith('/mappings') && !req.params.summary) return { items: null }
  })
  expect(wrapper.find('[data-testid="tree-details-error"]').exists()).toBe(true)
  // The summary's saved desired pool never stands in for the Relay bindings.
  expect(wrapper.get('[data-testid="tree-group-head-1-0"]').text()).toContain('方案账号 —')
})

it('cancels weekly and monitoring reads on unmount, with no further group requests', async () => {
  const wait = deferred<unknown>()
  const { select } = await openTree([fixture(1, 6)], req => {
    if (/week-usage|account-quotas|ops-monitoring/.test(req.url!)) return wait.promise
  })
  await select(1)
  const inFlight = requests.filter(req => /week-usage|account-quotas|ops-monitoring/.test(req.url!))
  expect(inFlight).toHaveLength(6)
  close?.()
  close = undefined
  expect(inFlight.every(req => req.signal?.aborted)).toBe(true)
  wait.resolve({})
  await flushPromises()
  expect(byPath('/accounts')).toHaveLength(3)
})


it('cancels obsolete speculative work on manual refresh and ignores its delayed response', async () => {
  const old = deferred<unknown>()
  const m = fixture(1)
  let count = 0
  const { wrapper, select } = await openTree([m], req => {
    if (req.url?.endsWith('/1/replan') && ++count === 1) return old.promise
  })
  const previous = byPath('/1/replan')[0]
  await wrapper.findAll('button').find(button => button.text() === 'Refresh mappings')!.trigger('click')
  await flushPromises()
  expect(previous.signal?.aborted).toBe(true)
  const stale = preview(m)
  stale.assignments[0].target_group_name = 'Stale group'
  old.resolve(stale)
  await flushPromises()
  await select(1)
  expect(byPath('/1/replan')).toHaveLength(2)
  expect(wrapper.get('[data-testid="tree-group-head-1-0"]').text()).toContain('Group 100')
  expect(wrapper.text()).not.toContain('Stale group')
})

it('keeps the full tree across explicit refresh when the options default is a single provider', async () => {
  const a = fixture(1)
  const b = { ...fixture(2), provider_id: 8 }
  const { wrapper } = await openTree([a, b], req => {
    if (req.url?.endsWith('/subscription-options')) return { providers: [7, 8].map(id => ({ id, name: 'Provider' + id, groups: [] })) }
    if (req.url?.endsWith('/mappings') && req.params.provider_id === 7) return { items: [a] }
  })
  expect(wrapper.find('[data-testid="tree-group-2-0"]').exists()).toBe(true)
  await wrapper.findAll('button').find(button => button.text() === 'Refresh mappings')!.trigger('click')
  await flushPromises()
  expect(wrapper.find('[data-testid="tree-group-2-0"]').exists()).toBe(true)
})

it('refreshes an opened but untouched plan after external saved account changes', async () => {
  const rows = [fixture(1)]
  const { wrapper, select } = await openTree(rows)
  await select(1)
  expect(wrapper.get('[data-testid="tree-group-head-1-0"]').text()).toContain('方案账号 1')
  const changed = structuredClone(rows[0])
  changed.baseline_revision++
  changed.updated_at = '2026-01-02T00:00:00Z'
  changed.account_pools[0].current.push({ ...changed.account_pools[0].current[0], id: 40, name: 'Account 40' })
  changed.account_pools[0].desired.push({ account_id: 40, priority: 1 })
  rows[0] = changed
  await wrapper.findAll('button').find(button => button.text() === 'Refresh mappings')!.trigger('click')
  await flushPromises()
  expect(wrapper.get('[data-testid="tree-group-head-1-0"]').text()).toContain('方案账号 2')
  expect(wrapper.get('[data-testid="tree-group-head-1-0"]').text()).not.toContain('Relay 关联')
})

it('keeps a conflicting rename until the operator discards it and reloads the new revision', async () => {
  const rows = [fixture(1)]
  const { wrapper, select } = await openTree(rows)
  await select(1)
  const header = () => wrapper.get('[data-testid="tree-group-head-1-0"]')
  await header().get('[data-testid="tree-group-rename-trigger-1-0"]').trigger('click')
  const field = header().get('[data-testid="tree-group-rename-1-0"]')
  await field.setValue('Unsaved rename')
  await field.trigger('blur')
  const refresh = () => wrapper.findAll('button').find(button => button.text() === 'Refresh mappings')!.trigger('click')
  await refresh()
  await flushPromises()
  expect(header().text()).toContain('Unsaved rename')
  expect(wrapper.find('[data-testid="tree-draft-conflict"]').exists()).toBe(false)
  rows[0] = { ...rows[0], baseline_revision: 2 }
  await refresh()
  await flushPromises()
  expect(header().text()).toContain('Unsaved rename')
  expect(wrapper.find('[data-testid="tree-draft-conflict"]').exists()).toBe(true)
  expect(wrapper.findAll('button').find(button => button.text() === '等待刷新方案')!.attributes('disabled')).toBeDefined()
  const confirm = vi.spyOn(ElMessageBox, 'confirm').mockRejectedValueOnce('cancel').mockResolvedValueOnce('confirm' as MessageBoxData)
  try {
    await refresh()
    await flushPromises()
    expect(header().text()).toContain('Unsaved rename')
    await wrapper.get('[data-testid="tree-baseline-retry"]').trigger('click')
    await flushPromises()
    expect(confirm).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="tree-draft-conflict"]').exists()).toBe(false)
    expect(header().text()).toContain('Group 100')
    expect(header().text()).not.toContain('Unsaved rename')
    expect(wrapper.find('[data-testid="tree-undo"]').exists()).toBe(false)
  } finally {
    confirm.mockRestore()
  }
})

it('reconciles a newer revision received in the detail read after a plan opened from the summary', async () => {
  const rows = [fixture(1)]
  const details = deferred<unknown>()
  const { wrapper, select } = await openTree(rows, req => {
    if (req.url?.endsWith('/mappings') && !req.params.summary) return details.promise
  })
  await select(1)
  const changed = structuredClone(rows[0])
  changed.baseline_revision++
  changed.account_pools[0].current = []
  changed.account_pools[0].desired = []
  changed.desired_accounts['100'] = []
  rows[0] = changed
  details.resolve({ items: rows })
  await flushPromises()
  const header = wrapper.get('[data-testid="tree-group-head-1-0"]')
  expect(header.text()).toContain('方案账号 0')
  expect(header.text()).not.toContain('Relay 关联')
  expect(wrapper.find('[data-testid="tree-account-10"]').exists()).toBe(false)
})

it('starts empty and follows explicit headers only, keeping refresh next to drag mode', async () => {
  const { wrapper, select } = await openTree([fixture(2), fixture(1)])
  const card = wrapper.get('[data-testid="relay-tree-inspector"]')
  expect(card.text()).toContain('未选择方案')
  expect(card.text()).not.toContain('Unit 2')
  expect(card.text()).not.toContain('续期')
  expect(wrapper.get('[data-testid="tree-drag-toolbar"] [data-testid="tree-refresh"]').attributes('title')).toBeTruthy()
  expect(wrapper.find('[data-selected="true"]').exists()).toBe(false)
  await wrapper.get('[data-testid="tree-group-toggle-2-0"]').trigger('click')
  expect(card.text()).toContain('未选择方案')
  await select(1)
  expect(card.text()).toContain('Unit 1')
  expect(card.text()).toContain('查看账号绑定')
  await wrapper.get('[data-testid="tree-group-toggle-2-0"]').trigger('click')
  expect(card.text()).toContain('Unit 1')
  await select(2)
  expect(card.text()).toContain('Unit 2')
})

it('places a double subscription on the extra row only and does not select a plan', async () => {
  const m = { ...fixture(1, 2), alignment: 'drifted', alignment_issues: [
    {kind: 'extra', user_id: 1, group_ids: [101], message: 'unexpected subscription'},
  ] }
  const { wrapper } = await openTree([m])
  const row = wrapper.get('[data-testid="tree-group-head-1-1"]')
  expect(row.get('.tree-drift-label').text()).toBe('关系漂移')
  expect(row.get('[data-testid="tree-repair-1-101"]').text()).toBe('修复')
  expect(row.get('button[data-testid="tree-repair-1-101"]').attributes('aria-label')).toContain('1 项')
  expect(wrapper.get('[data-testid="tree-group-head-1-0"]').text()).not.toContain('修复')
  expect(wrapper.get('[data-testid="relay-tree-inspector"]').text()).not.toContain('关系漂移')
})

it('locks refresh until full details finish and keeps selection and expanded rows', async () => {
  const m = fixture(1)
  let hold = false
  const details = deferred<unknown>()
  const {wrapper, select} = await openTree([m], req => {
    if (hold && req.url?.endsWith('/mappings') && !req.params.summary) return details.promise
  })
  await select(1)
  hold = true
  const refresh = wrapper.get('[data-testid="tree-refresh"]')
  await refresh.trigger('click')
  await flushPromises()
  expect(refresh.attributes('aria-busy')).toBe('true')
  expect(refresh.attributes('disabled')).toBeDefined()
  await refresh.trigger('click')
  expect(byPath('/mappings')).toHaveLength(4)
  expect(wrapper.get('[data-testid="tree-group-1-0"]').attributes('data-selected')).toBe('true')
  expect(wrapper.get('[data-testid="tree-group-toggle-1-0"]').attributes('aria-label')).toBe('收起分组')
  details.resolve({items:[m]})
  await flushPromises()
  expect(refresh.attributes('aria-busy')).toBe('false')
})

it('keeps the latest inspected department when an earlier read ends after a locked selection', async () => {
  const held = deferred<unknown>()
  const rows = [fixture(1), fixture(2), { ...fixture(3), alignment: 'operating', active_operation: {
    lifecycle: 'interrupted', supported_directions: ['resume'],
  } }]
  const { wrapper, select } = await openTree(rows, req => req.url?.endsWith('/2/replan') ? held.promise : undefined)
  const card = wrapper.get('[data-testid="relay-tree-inspector"]')
  await select(1)
  await select(2)
  await select(3)
  expect(card.text()).toContain('Unit 3')
  held.resolve(preview(rows[1]))
  await flushPromises()
  expect(card.text()).toContain('Unit 3')
  expect(wrapper.get('[data-testid="tree-group-3-0"]').attributes('data-selected')).toBe('true')
  await select(1)
  expect(card.text()).toContain('Unit 1')
  expect(wrapper.get('[data-testid="tree-group-1-0"]').attributes('data-selected')).toBe('true')
  expect(byPath('/1/replan')).toHaveLength(1)
  expect(byPath('/3/replan')).toHaveLength(0)
})

it('can return directly from an interrupted mapping to an already open group', async () => {
  const locked = { ...fixture(3), alignment: 'operating', active_operation: {
    lifecycle: 'interrupted', supported_directions: ['resume'],
  } }
  const { wrapper, select } = await openTree([fixture(1), locked])
  const card = wrapper.get('[data-testid="relay-tree-inspector"]')
  await select(1)
  await select(3)
  expect(card.text()).toContain('Unit 3')
  await select(1)
  expect(card.text()).toContain('Unit 1')
  expect(byPath('/1/replan')).toHaveLength(1)
})

it('shows shared members separately and locates both saved assignments without opening a repair', async () => {
  const plans = [1, 2].map(id => ({
    ...fixture(id), shared_member_ids: [1], alignment: 'aligned',
    member_labels: { '1': { username: 'Alice', email: 'alice@example.org' } },
  }))
  // The teleport stub recreates the search component each time a row expands.
  const { wrapper, select } = await openTree(plans, undefined, false)
  expect(wrapper.find('.tree-drift-label').exists()).toBe(false)
  expect(wrapper.find('[data-testid^="tree-department-issue-"]').exists()).toBe(false)
  const shared = wrapper.get('[data-testid="tree-shared-members-2"]')
  expect(shared.text()).toContain('多方案成员')
  await shared.trigger('click')
  const details = wrapper.get('[data-testid="tree-shared-details-2"]')
  expect(details.text()).toContain('alice@example.org')
  expect(details.text()).toContain('Unit 1')
  expect(details.text()).toContain('Unit 2')
  await details.get('button').trigger('click')
  await flushPromises()
  expect(wrapper.findAll('[data-search-hit="true"]')).toHaveLength(2)
  expect(wrapper.findAll('[data-testid^="tree-search-location-"]')).toHaveLength(2)
  expect(wrapper.get('[data-testid="tree-search-location-2:0"]').classes()).toContain('bg-blue-50')
  expect(wrapper.get('[data-testid="relay-tree-inspector"]').text()).toContain('未选择方案')
  expect(wrapper.find('[data-testid="tree-issue-dialog"]').exists()).toBe(false)
  expect(byPath('/repair/preview')).toHaveLength(0)
  await select(1)
  expect(wrapper.get('[data-testid="tree-renew"]').attributes('disabled')).toBeUndefined()
  const rebind = wrapper.findAll('button').find(el => el.text() === '修改方案归属')
  expect(rebind?.attributes('disabled')).toBeDefined()
})

it('does not hide a genuine row or department discrepancy when an assignment is shared', async () => {
  const m = { ...fixture(1), shared_member_ids: [1], alignment: 'drifted', alignment_issues: [
    {kind: 'missing', user_id: 1, group_ids: [100], message: 'missing subscription'},
    {kind: 'mapping', group_ids: [], message: 'department unknown'},
  ] }
  const other = { ...fixture(2), shared_member_ids: [1] }
  const { wrapper } = await openTree([m, other])
  expect(wrapper.findAll('.tree-drift-label').map(el => el.text())).toEqual(['关系漂移', '关系漂移'])
  expect(wrapper.get('[data-testid="tree-department-issue-1"]').text()).toBe('修复')
  expect(wrapper.get('[data-testid="tree-repair-1-100"]').text()).toBe('修复')
  expect(wrapper.get('[data-testid="tree-shared-members-1"]').text()).toContain('多方案成员')
})

it('keeps a known missing row actionable while marking only the incomplete member group unknown', async () => {
  const m = { ...fixture(1, 2), member_assignments: { '1': 100, '2': 101 }, alignment: 'drifted',
    unknown_subscription_member_ids: [2],
    alignment_issues: [{ kind: 'missing', group_ids: [100], user_id: 1, message: 'missing' }] }
  const { wrapper } = await openTree([m, fixture(2)])
  expect(wrapper.findAll('.tree-drift-label')).toHaveLength(1)
  expect(wrapper.get('[data-testid="tree-repair-1-100"]').text()).toBe('修复')
  expect(wrapper.get('[data-testid="tree-group-head-1-1"]').text()).toContain('订阅未知')
  expect(wrapper.findAll('[data-testid^="tree-subscription-unknown-"]')).toHaveLength(1)
  expect(wrapper.find('[data-testid="tree-repair-1-101"]').exists()).toBe(false)
  delete (m as Partial<typeof m>).unknown_subscription_member_ids
  await wrapper.get('[data-testid="tree-refresh"]').trigger('click')
  await flushPromises()
  expect(wrapper.find('[data-testid^="tree-subscription-unknown-"]').exists()).toBe(false)
  expect(wrapper.get('[data-testid="tree-repair-1-100"]').text()).toBe('修复')
})
