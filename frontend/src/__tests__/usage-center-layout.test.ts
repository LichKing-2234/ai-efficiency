import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { createPinia } from 'pinia'
import DashboardView from '@/views/DashboardView.vue'
import { getTeamUsageScope } from '@/api/teamUsage'
import { listTeamAccounts } from '@/api/teamAccountList'
import { replaceBrowserSession } from '@/auth/browserSession'
import { setLocale } from '@/i18n'

vi.mock('@/api/ownerAccounts', () => ({
  getOwnerAccountScope: vi.fn(() => Promise.resolve({ data: { data: { account_count: 0, mutations_enabled: false } } })),
}))

vi.mock('@/api/teamAccountList', () => ({ listTeamAccounts: vi.fn() }))
vi.mock('@/api/teamUsage', () => ({ getTeamUsageScope: vi.fn() }))
vi.mock('@/components/AppLayout.vue', () => ({
  default: { template: '<main><slot /></main>' },
}))

function createHarness(initialPath = '/usage') {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      {
        path: '/usage',
        name: 'Usage',
        component: DashboardView,
        children: [
          { path: 'pools', name: 'UsagePools', component: { template: '<div data-testid="pool-content">Pools</div>' } },
          { path: 'team', name: 'UsageTeam', component: { template: '<div data-testid="team-content">Team</div>' } },
          { path: 'quota-reset', name: 'UsageQuotaReset', component: { template: '<div data-testid="reset-content">Reset</div>' } },
        ],
      },
      { path: '/usage/members/:user_id', name: 'UsageMember', component: { template: '<div data-testid="member-content">Member</div>' } },
    ],
  })
  return router.push(initialPath).then(() => router.isReady()).then(() => ({
    router,
    wrapper: mount({ template: '<RouterView />', components: { RouterView } }, { global: { plugins: [router, createPinia()] } }),
  }))
}

describe('UsageCenterLayout', () => {
  beforeEach(() => {
    setLocale('en-US')
    vi.clearAllMocks()
    vi.mocked(listTeamAccounts).mockResolvedValue({ data: { data: { items: [] } } } as any)
    vi.mocked(getTeamUsageScope).mockReset().mockResolvedValue({ data: { data: { is_representative: true } } } as any)
  })

  it('does not restore department access when a previous representative scope arrives late', async () => {
    replaceBrowserSession({ accessToken: 'fixture-a', refreshToken: null })
    let finish!: (value: any) => void
    vi.mocked(getTeamUsageScope).mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
      .mockResolvedValueOnce({ data: { data: { is_representative: false } } } as any)
    const { router, wrapper } = await createHarness('/usage/team')
    try {
      replaceBrowserSession({ accessToken: 'fixture-b', refreshToken: null })
      await flushPromises()
      finish({ data: { data: { is_representative: true } } })
      await flushPromises()
      expect(router.currentRoute.value.path).toBe('/usage/pools')
      expect(wrapper.text()).not.toContain('Department Management')
      expect(listTeamAccounts).toHaveBeenCalledTimes(1)
    } finally {
      wrapper.unmount()
    }
  })

  it('lets members use the pool tab without waiting for department access discovery', async () => {
    vi.mocked(getTeamUsageScope).mockReturnValueOnce(new Promise(() => {}))
    const { router, wrapper } = await createHarness('/usage/quota-reset')
    await flushPromises()
    const tabs = wrapper.get('[data-testid="usage-center-tabs"]')
    expect(tabs.findAll('span').map(tab => tab.text())).toEqual(['My Usage', 'Pool Overview', 'Reset Requests'])
    await tabs.findAll('input')[1]!.setValue()
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/usage/pools')
    expect(wrapper.get('[data-testid="pool-content"]').text()).toBe('Pools')
    expect(listTeamAccounts).not.toHaveBeenCalled()
  })

  it('keeps one banner and one scope discovery while switching child pages', async () => {
    const { router, wrapper } = await createHarness()
    await flushPromises()

    expect(wrapper.findAll('[data-testid="usage-center-banner"]')).toHaveLength(1)
    expect(wrapper.text()).toContain('AI Usage Center')
    expect(wrapper.text()).toContain('My Usage')
    expect(wrapper.get('[data-testid="usage-center-tabs"]').findAll('span').map(tab => tab.text()))
      .toEqual(['My Usage', 'Pool Overview', 'Department Management', 'Reset Requests'])
    expect(wrapper.text()).toContain('Reset Requests')

    const banner = wrapper.get('[data-testid="usage-center-banner"]').element
    await router.push('/usage/team')
    await flushPromises()
    expect(wrapper.get('[data-testid="usage-center-banner"]').element).toBe(banner)
    await router.push('/usage/quota-reset')
    await flushPromises()

    expect(wrapper.findAll('[data-testid="usage-center-banner"]')).toHaveLength(1)
    expect(getTeamUsageScope).toHaveBeenCalledTimes(1)
  })

  it('fails closed for team navigation without representative scope', async () => {
    vi.mocked(getTeamUsageScope).mockResolvedValue({ data: { data: { is_representative: false } } } as any)
    const { wrapper } = await createHarness()
    await flushPromises()

    expect(wrapper.text()).toContain('My Usage')
    expect(wrapper.text()).toContain('Reset Requests')
    expect(wrapper.text()).toContain('Pool Overview')
    expect(wrapper.text()).not.toContain('Department Management')
    expect(wrapper.text()).not.toContain('Team Overview')
  })

  it('redirects a member’s old team bookmark after checking account permissions', async () => {
    await setLocale('zh-CN')
    vi.mocked(getTeamUsageScope).mockResolvedValue({ data: { data: { is_representative: false } } } as any)
    const { router, wrapper } = await createHarness('/usage/team')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/usage/pools')
    expect(wrapper.find('[data-testid="team-content"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="pool-content"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="usage-center-tabs"]').findAll('span').map(tab => tab.text()))
      .toEqual(['我的用量', '号池概览', '重置申请'])
  })

  it('allows leaving an old bookmark for pool usage even if department discovery fails', async () => {
    vi.mocked(getTeamUsageScope).mockRejectedValueOnce(new Error('offline'))
    const { router, wrapper } = await createHarness('/usage/team')
    await flushPromises()
    expect(wrapper.find('[data-testid="team-content"]').exists()).toBe(false)
    const pools = wrapper.get('[data-testid="usage-center-tabs"]').findAll('input')[1]!
    expect((pools.element as HTMLInputElement).checked).toBe(false)
    await pools.setValue()
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/usage/pools')
  })

  it('keeps member usage outside the shared banner and scope lifecycle', async () => {
    const { wrapper } = await createHarness('/usage/members/42')
    await flushPromises()

    expect(wrapper.find('[data-testid="member-content"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="usage-center-banner"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="usage-center-tabs"]').exists()).toBe(false)
    expect(getTeamUsageScope).not.toHaveBeenCalled()
  })
})
