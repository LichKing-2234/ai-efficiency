import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import PoolOverviewView from '@/views/PoolOverviewView.vue'
import { setLocale } from '@/i18n'

const requests = vi.hoisted(() => ({ pools: vi.fn(), ranking: vi.fn(), trend: vi.fn() }))
vi.mock('@/api/poolUsage', () => requests)
vi.mock('@/components/charts/LineChartCanvas.vue', () => ({
  __esModule: true,
  default: { props: ['data', 'options'], template: '<div data-testid="plot">{{ JSON.stringify(data) }}</div>' },
}))
const members = [
  { user_id: 7, display_name: 'Alice', is_self: true, total_tokens: 300, actual_cost: 1.5 },
  { user_id: 8, display_name: 'Bob', is_self: false, total_tokens: 100, actual_cost: 3.5 },
  { user_id: 9, display_name: 'Dara', is_self: false, total_tokens: 0, actual_cost: 0 },
]
const ranking = { items: members, total_tokens: 500, actual_cost: 10 }
function open() { return mount(PoolOverviewView) }

describe('pool overview', () => {
  beforeEach(async () => {
    await setLocale('zh-CN')
    vi.resetAllMocks()
    requests.pools.mockResolvedValue([{group_id: 12, name: 'One', platform:'openai'}, {group_id: 13, name: 'Two', platform:'openai'}])
    requests.ranking.mockResolvedValue(ranking)
    requests.trend.mockImplementation(async ({user_id}: { user_id?: number }) => [
      {date:'2026-12-01', total_tokens:user_id ? (user_id === 7 ? 30 : 10) : 60, actual_cost:user_id ? 1 : 4},
      {date:'2026-12-02', total_tokens:0, actual_cost:0},
    ])
  })
  it('ranks everyone in one pool, using the entire pool for both denominators', async () => {
    const view = open()
    await flushPromises()
    expect(requests.ranking.mock.calls[0][0].group_id).toBe(12)
    const rows = () => view.findAll('[data-pool-member]')
    expect(rows().map(r=>r.attributes('data-pool-member'))).toEqual(['7','8','9'])
    expect(rows()[0].text()).toContain('60%')
    expect(rows()[0].text()).toContain('15%')
    await view.get('[data-testid="rank-cost"]').trigger('click')
    expect(rows()[0].text()).toContain('Bob')
    await view.get('[data-testid="pool-search"]').setValue('Alice')
    expect(rows()).toHaveLength(1)
    expect(rows()[0].text()).toContain('60%')
    expect(rows()[0].text()).toContain('2')
    expect(requests.ranking).toHaveBeenCalledTimes(1)
    view.unmount()
  })

  it('switches both shares using pool totals in each bucket without refetching or dividing by zero', async () => {
    const view = open()
    await flushPromises()
    await vi.dynamicImportSettled()
    const values = () => JSON.parse(view.get('[data-testid="plot"]').text()).datasets[0].data
    const calls = requests.trend.mock.calls.length
    expect(calls).toBeGreaterThan(1)
    await view.get('[data-testid="metric-tokenShare"]').trigger('click')
    expect(values()).toEqual([50, null])
    await view.get('[data-testid="metric-costShare"]').trigger('click')
    expect(values()).toEqual([25, null])
    await view.get('[data-testid="metric-cost"]').trigger('click')
    expect(values()).toEqual([1,0])
    expect(requests.trend).toHaveBeenCalledTimes(calls)
    view.unmount()
  })

  it('preserves rankings and retries only the failed trend', async () => {
    requests.trend.mockRejectedValueOnce(new Error('pool timeout'))
    const view = open()
    await flushPromises()
    const calls = requests.trend.mock.calls.length
    expect(view.get('[data-testid="pool-ranking"]').text()).toContain('Bob')
    await view.get('[data-testid="retry-trend"]').trigger('click')
    await flushPromises()
    expect(requests.ranking).toHaveBeenCalledTimes(1)
    expect(requests.trend).toHaveBeenCalledTimes(calls + 1)
    expect(view.find('[data-testid="retry-trend"]').exists()).toBe(false)
    view.unmount()
  })

  it('drops a delayed result from an old pool, even when the upstream ignores cancellation', async () => {
    let finish: (data: unknown) => void = () => {}
    requests.ranking.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const view = open()
    await flushPromises()
    await view.get('[data-testid="pool-selector"]').setValue('13')
    await flushPromises()
    expect(requests.ranking.mock.calls[1]?.[0].group_id).toBe(13)
    expect(requests.ranking.mock.calls[0][1].aborted).toBe(true)
    finish({ ...ranking, items:[{...members[0], display_name:'Old Member'}] })
    await flushPromises()
    expect(view.text()).not.toContain('Old Member')
    expect(view.text()).toContain('Alice')
    view.unmount()
  })

  it('clears names and plots on a revoked trend permission', async () => {
    requests.trend.mockRejectedValueOnce({response:{status:403}})
    const view = open()
    await flushPromises()
    expect(view.text()).not.toContain('Alice')
    expect(view.find('[data-testid="pool-ranking"]').exists()).toBe(false)
    expect(view.find('[data-testid="pool-trends"]').exists()).toBe(false)
    expect(view.get('[role=alert]').text()).toContain('权限')
    view.unmount()
  })

  it('does not display impossible shares from out-of-sync pool and user snapshots', async () => {
    requests.trend.mockImplementation(async ({ user_id }: { user_id?: number }) => [
      { date:'2026-12-01',total_tokens:user_id ? 40 : 100,actual_cost:user_id ? 2 : 1 },
      { date:'2026-12-02',total_tokens:user_id ? 10 : 100,actual_cost:user_id ? 1 : 4 },
    ])
    const view = open()
    await flushPromises()
    await vi.dynamicImportSettled()
    const values = () => JSON.parse(view.get('[data-testid="plot"]').text()).datasets[0].data
    await view.get('[data-testid="metric-tokenShare"]').trigger('click')
    expect(values()).toEqual([null,10])
    expect(view.text()).toContain('暂缺')
    await view.get('[data-testid="metric-costShare"]').trigger('click')
    expect(values()).toEqual([null,25])
    await view.get('[data-testid="metric-cost"]').trigger('click')
    expect(values()).toEqual([2,1])
    view.unmount()
  })
})
