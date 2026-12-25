import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { createPinia } from 'pinia'
import DashboardView from '@/views/DashboardView.vue'
import TeamOverviewView from '@/views/TeamOverviewView.vue'
import PeerUsageOverview from '@/components/team-usage/PeerUsageOverview.vue'
import TeamAccountSection from '@/components/team-accounts/TeamAccountSection.vue'
import client from '@/api/client'
import { setLocale } from '@/i18n'

vi.mock('@/api/client', () => ({ default: { get: vi.fn() } }))
vi.mock('@/components/AppLayout.vue', () => ({
  default: { template: '<main><slot /></main>' },
}))
enableAutoUnmount(afterEach)

const scopePath = '/user/team-usage/scope'
const peersPath = '/user/team-usage/peers'
const creditsPath = peersPath + '/credits'
const ordinary = { is_representative: false, can_view_peers: true, departments: [] }
const alice = { user_id: 11, display_name: 'Alice', is_self: true, total_tokens: 12000 }
const bob = { user_id: 22, display_name: 'Bob', is_self: false, total_tokens: 0 }
const list = '[data-testid="team-overview-ranking-table"]'
const get = vi.mocked(client.get)
const endpoints = new Map<string, () => unknown>()

function deferred() {
  let resolve!: (value: unknown) => void
  let reject!: (reason: unknown) => void
  const promise = new Promise<unknown>((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}

async function openTeam() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{
      path: '/usage', name: 'Usage', component: DashboardView,
      children: [{ path: 'team', name: 'UsageTeam', component: TeamOverviewView }],
    }],
  })
  await router.push('/usage/team')
  await router.isReady()
  const wrapper = mount(RouterView, { global: { plugins: [router, createPinia()], stubs: { teleport: true } } })
  await flushPromises()
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  endpoints.clear()
  endpoints.set(scopePath, () => ordinary)
  endpoints.set('/user/owner-accounts/scope', () => ({ account_count: 0 }))
  endpoints.set('/user/team-accounts', () => ({ items: [] }))
  endpoints.set(peersPath, () => ({ items: [alice, bob, { ...bob, user_id: 33, display_name: 'Carol', total_tokens: null }] }))
  endpoints.set(creditsPath, () => ({ items: [{ user_id: 22, credits: 42 }, { user_id: 11, credits: 0 }] }))
  get.mockReset().mockImplementation(async (url) => {
    const respond = endpoints.get(url)
    if (!respond) throw new Error('Unexpected API ' + url)
    return { data: { data: await respond() } }
  })
})

afterEach(() => vi.unstubAllGlobals())

describe('Team Overview peer access', () => {
  it('waits for scope and only reads the two peer projections, with no privileged controls', async () => {
    const scope = deferred()
    endpoints.set(scopePath, () => scope.promise)
    const wrapper = await openTeam()
    expect(get.mock.calls.map(([url]) => url)).toEqual([scopePath, '/user/owner-accounts/scope'])
    scope.resolve(ordinary)
    await flushPromises()
    await flushPromises()
    expect(wrapper.findComponent(PeerUsageOverview).exists()).toBe(true)
    expect(wrapper.get('[data-testid="usage-center-tabs"]').text()).toContain('Team Overview')
    expect(get.mock.calls.map(([url]) => url).filter(url => url.startsWith('/user/team-usage/'))).toEqual([
      scopePath, peersPath, creditsPath,
    ])
    expect(wrapper.get(list).text()).toContain('AliceYou')
    expect(wrapper.get(list).text()).toContain('12K/0.00')
    expect(wrapper.get(list).text()).toContain('0/42.00')
    expect(wrapper.get(list).text()).toContain('N/A/N/A')
    expect(wrapper.text()).toContain('Tokens cover 2/3')
    expect(wrapper.get(list).find('button, a').exists()).toBe(false)
    expect(wrapper.text()).not.toMatch(/Email|Billed usage|View details|Organization accounts/)
    expect(wrapper.findComponent(TeamAccountSection).exists()).toBe(false)
  })

  it('keeps the account console for non-representative managers even without peer scope', async () => {
    endpoints.set(scopePath, () => ({ ...ordinary, can_view_peers: false }))
    endpoints.set('/user/team-accounts', () => ({ items: [{ id: 1, name: 'Account Alpha', status: 'active' }] }))
    endpoints.set('/user/team-accounts/1', () => ({ keys: [] }))
    const wrapper = await openTeam()
    expect(wrapper.get('[data-testid="team-account-section"]').text()).toContain('Account Alpha')
    expect(wrapper.find('[data-testid="team-account-create-open"]').exists()).toBe(false)
    expect(get.mock.calls.map(([url]) => url).filter(url => url.startsWith('/user/team-usage/') && url !== scopePath)).toEqual([])
  })

  it('preserves the representative page when both capabilities are present', async () => {
    endpoints.set(scopePath, () => ({ ...ordinary, is_representative: true }))
    const wrapper = await openTeam()
    expect(wrapper.findComponent(PeerUsageOverview).exists()).toBe(false)
    const calls = get.mock.calls.map(([url]) => url)
    expect(calls).toContain('/user/team-usage/summary')
    expect(calls).not.toContain(peersPath)
    expect(calls).not.toContain(creditsPath)
  })

  it('ranks, searches and pages the entire loaded roster locally', async () => {
    endpoints.set(peersPath, () => ({
      items: [alice, bob, ...Array.from({ length: 21 }, (_, i) => ({
        ...bob, user_id: 100 + i, display_name: 'Member ' + i, total_tokens: i + 1,
      }))],
    }))
    const wrapper = await openTeam()
    const totalCalls = get.mock.calls.length
    expect(wrapper.get(list).findAll('article')).toHaveLength(20)
    expect(wrapper.text()).toContain('Showing 1-20 of 23')
    await wrapper.get('.btn-next').trigger('click')
    expect(wrapper.text()).toContain('Showing 21-23 of 23')
    await wrapper.get('[data-testid="team-overview-credits-view"] input').setValue()
    expect(wrapper.get(list).findAll('article')[0].text()).toContain('Bob')
    expect(wrapper.text()).toContain('Showing 1-20 of 23')
    await wrapper.get('[data-testid="peer-sort-name"] input').setValue()
    expect(wrapper.get(list).findAll('article')[0].text()).toContain('Alice')
    await wrapper.get('input[placeholder="Search by name"]').setValue(' mEmBER 20 ')
    expect(wrapper.get(list).findAll('article')).toHaveLength(1)
    expect(wrapper.get(list).text()).toContain('Member 20')
    expect(get.mock.calls).toHaveLength(totalCalls)
  })

  it('shows the desktop ranking without rendering a second mobile list', async () => {
    vi.stubGlobal('matchMedia', () => ({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() }))
    await setLocale('zh-CN')
    const wrapper = await openTeam()
    expect(wrapper.get(list).text()).toContain('Alice')
    expect(wrapper.get(list).text()).toContain('暂不可用')
    expect(wrapper.get(list).find('article').exists()).toBe(false)
    expect(wrapper.text()).toContain('团队概览')
    expect(wrapper.text()).not.toMatch(/查看明细|邮箱|费用|组织视图/)
  })

  it('does not mix delayed credits from an earlier range and keeps known credits when tokens are missing', async () => {
    const slow = deferred()
    endpoints.set(creditsPath, () => slow.promise)
    const wrapper = await openTeam()
    expect(wrapper.get(list).text()).toContain('12K/…')
    const first = get.mock.calls.find(([url]) => url === creditsPath)?.[1]
    expect(first?.params.granularity).toBe('day')
    endpoints.set(peersPath, () => ({ items: [{ ...alice, total_tokens: null }] }))
    endpoints.set(creditsPath, () => ({ items: [{ user_id: 11, credits: 21 }] }))
    await wrapper.get('[data-test="range-today"] input').setValue()
    await flushPromises()
    expect(first?.signal?.aborted).toBe(true)
    for (const path of [peersPath, creditsPath]) {
      expect(get).toHaveBeenCalledWith(path, expect.objectContaining({ params: expect.objectContaining({ granularity: 'hour' }) }))
    }
    slow.resolve({ items: [{ user_id: 11, credits: 99 }] })
    await flushPromises()
    expect(wrapper.get(list).text()).toContain('N/A/21.00')
    expect(wrapper.text()).not.toContain('99.00')
  })

  it('rejects a custom window longer than 30 calendar days before calling either endpoint', async () => {
    const wrapper = await openTeam()
    const totalCalls = get.mock.calls.length
    await wrapper.get('[data-test="range-custom-start"]').setValue('2001-01-01')
    await flushPromises()
    expect(wrapper.text()).toContain('up to 30 days')
    expect(wrapper.text()).not.toContain('Alice')
    expect(get.mock.calls).toHaveLength(totalCalls)
    await wrapper.get('[data-test="range-custom-end"]').setValue('2001-01-30')
    await flushPromises()
    expect(wrapper.get(list).text()).toContain('Alice')
    expect(get.mock.calls).toHaveLength(totalCalls + 2)
  })

  it.each([403, 409, 422])('clears the roster if the credits read returns %i', async (status) => {
    const slow = deferred()
    endpoints.set(creditsPath, () => slow.promise)
    const wrapper = await openTeam()
    expect(wrapper.get(list).text()).toContain('Alice')
    slow.reject({ response: { status } })
    await flushPromises()
    expect(wrapper.text()).not.toContain('Alice')
    expect(wrapper.find(list).exists()).toBe(false)
  })

  it('ignores a late roster after revocation and recovers on retry when credits are offline', async () => {
    const slow = deferred()
    endpoints.set(peersPath, () => slow.promise)
    endpoints.set(creditsPath, () => Promise.reject({ response: { status: 403 } }))
    const wrapper = await openTeam()
    slow.resolve({ items: [alice] })
    await flushPromises()
    expect(wrapper.text()).not.toContain('Alice')
    endpoints.set(peersPath, () => ({ items: [bob] }))
    endpoints.set(creditsPath, () => Promise.reject({ response: { status: 503 } }))
    await wrapper.get('.el-alert button').trigger('click')
    await flushPromises()
    expect(wrapper.get(list).text()).toContain('Bob')
    expect(wrapper.get(list).text()).toContain('0/N/A')
  })
})
