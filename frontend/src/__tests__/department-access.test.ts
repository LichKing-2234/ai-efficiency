import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { createPinia } from 'pinia'
import DashboardView from '@/views/DashboardView.vue'
import TeamOverviewView from '@/views/TeamOverviewView.vue'
import client from '@/api/client'

vi.mock('@/api/client', () => ({ default: { get: vi.fn() } }))
vi.mock('@/components/AppLayout.vue', () => ({
  default: { template: '<main><slot /></main>' },
}))
enableAutoUnmount(afterEach)

const scopePath = '/user/team-usage/scope'
const ordinary = { is_representative: false, departments: [] }
const get = vi.mocked(client.get)
const endpoints = new Map<string, () => unknown>()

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
  await vi.dynamicImportSettled()
  return wrapper
}

beforeEach(() => {
  endpoints.clear()
  endpoints.set(scopePath, () => ordinary)
  endpoints.set('/user/owner-accounts/scope', () => ({ account_count: 0 }))
  endpoints.set('/user/team-accounts', () => ({ items: [] }))
  get.mockReset().mockImplementation(async (url) => {
    const respond = endpoints.get(url)
    if (!respond) throw new Error('Unexpected API ' + url)
    return { data: { data: await respond() } }
  })
})

describe('Department management access', () => {
  it('keeps the account console for non-representative managers', async () => {
    endpoints.set('/user/team-accounts', () => ({ items: [{ id: 1, name: 'Account Alpha', status: 'active' }] }))
    endpoints.set('/user/team-accounts/1', () => ({ keys: [] }))
    const wrapper = await openTeam()
    expect(wrapper.get('[data-testid="team-account-section"]').text()).toContain('Account Alpha')
    expect(wrapper.find('[data-testid="team-account-create-open"]').exists()).toBe(false)
    expect(get.mock.calls.map(([url]) => url).filter(url => url.startsWith('/user/team-usage/') && url !== scopePath)).toEqual([])
  })

  it('keeps representative reads separate from pool usage', async () => {
    endpoints.set(scopePath, () => ({ ...ordinary, is_representative: true }))
    const wrapper = await openTeam()
    expect(wrapper.get('[data-testid="usage-center-tabs"]').text()).toContain('Department Management')
    const calls = get.mock.calls.map(([url]) => url)
    expect(calls).toContain('/user/team-usage/summary')
    expect(calls.some(url => url.startsWith('/user/pool-usage/'))).toBe(false)
  })
})
