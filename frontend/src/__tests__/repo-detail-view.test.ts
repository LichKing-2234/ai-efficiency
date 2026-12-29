import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { createPinia } from 'pinia'
import RepoDetailView from '@/views/repos/RepoDetailView.vue'
import { setLocale } from '@/i18n'

vi.mock('@/api/repo', () => ({ getRepo: vi.fn(), updateRepo: vi.fn(), repairWebhook: vi.fn() }))
vi.mock('@/api/pr', () => ({
  listPRs: vi.fn(), syncPRs: vi.fn(), getPRSyncJob: vi.fn(), getLatestPRSyncJob: vi.fn(),
}))
vi.mock('@/api/scmProvider', () => ({ listProviders: vi.fn() }))
vi.mock('@/api/workItems', () => ({
  getWorkItemCounts: vi.fn().mockResolvedValue({ data: { data: { total_count: 0 } } }),
}))

const repo = {
  id: 9, repo_key: 'github.com/example/repo-a', name: 'repo-a', full_name: 'example/repo-a',
  clone_url: 'https://github.com/example/repo-a.git', default_branch: 'main', status: 'active',
  binding_state: 'bound', group_id: 1, scm_provider_id: 3, created_at: '2026-08-01T00:00:00Z', edges: {},
}

describe('Repository administration IA', () => {
  beforeEach(async () => {
    vi.clearAllMocks()
    setLocale('en-US')
    const repoApi = await import('@/api/repo')
    const prApi = await import('@/api/pr')
    const scmApi = await import('@/api/scmProvider')
    vi.mocked(repoApi.getRepo).mockResolvedValue({ data: { data: repo } } as any)
    vi.mocked(prApi.getLatestPRSyncJob).mockResolvedValue({ data: { data: null } } as any)
    vi.mocked(scmApi.listProviders).mockResolvedValue({ data: { data: [{ id: 3, name: 'GitHub' }] } } as any)
  })

  async function openDetail(path = '/repos/9') {
    const router = createRouter({ history: createMemoryHistory(), routes: [
      { path: '/repos/:id', component: RepoDetailView },
      { path: '/repos', component: { template: '<div />' } },
      { path: '/usage', component: { template: '<div />' } },
      { path: '/user', component: { template: '<div />' } },
      { path: '/work-items', component: { template: '<div />' } },
    ] })
    await router.push(path)
    await router.isReady()
    const wrapper = mount(RepoDetailView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()
    return { wrapper, router }
  }

  it('renders integration operations without Activity, PR usage, or Token analysis', async () => {
    const { wrapper } = await openDetail()
    expect(wrapper.get('[data-testid="repo-operations"]').isVisible()).toBe(true)
    expect(wrapper.get('[data-testid="repo-sync-prs"]').isVisible()).toBe(true)
    expect(wrapper.get('[data-testid="repo-provider-select"]').isVisible()).toBe(true)
    expect(wrapper.get('[data-testid="repo-detail-health-metrics"]').isVisible()).toBe(true)
    expect(wrapper.get('[data-testid="repo-operations"]').text()).not.toMatch(/PR Usage Summary|Token analysis|Coding Activity/)
    const prApi = await import('@/api/pr')
    expect(prApi.listPRs).not.toHaveBeenCalled()
  })

  it.each([
    ['unbound', 'active', null, false],
    ['bound', 'active', null, true],
    ['bound', 'active', '12', false],
    ['bound', 'webhook_failed', '12', true],
    ['bound', 'inactive', null, false],
  ] as const)('reports the webhook for %s %s with ID %s', async (binding, status, id, repairable) => {
    const api = await import('@/api/repo')
    vi.mocked(api.getRepo).mockResolvedValueOnce({ data: { data: {
      ...repo, binding_state: binding, status, webhook_id: id, scm_provider_id: binding === 'bound' ? 3 : null,
    } } } as any)
    const { wrapper } = await openDetail()
    expect.soft(wrapper.text().includes('Webhook is missing or failed')).toBe(repairable)
    expect.soft(wrapper.text().match(/Binding, branch, and PR sync readiness/g)).toHaveLength(1)
    const force = wrapper.get('input[type="checkbox"]')
    expect(force.attributes('disabled') === undefined).toBe(repairable)
    if (binding === 'unbound') {
      expect(wrapper.text()).not.toContain('auto-discovered by ae-cli')
      await setLocale('zh-CN')
      await flushPromises()
      expect(wrapper.text()).not.toContain('此已绑定仓库')
      expect(wrapper.text()).toContain('请先绑定代码平台入口')
    }
    expect(api.repairWebhook).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('keeps the same repository and list context across a transient read failure and retry', async () => {
    const api = await import('@/api/repo')
    vi.mocked(api.getRepo).mockRejectedValueOnce({ response: { status: 503 } })
    const { wrapper, router } = await openDetail('/repos/9?provider=scm_provider:3&binding=bound&scope=example&page=2&page_size=50&extra=ignore')
    expect(router.currentRoute.value.path).toBe('/repos/9')
    expect(wrapper.find('[data-testid="repo-operations"]').exists()).toBe(false)
    await wrapper.get('main [role="alert"] button').trigger('click')
    await flushPromises()
    expect(vi.mocked(api.getRepo).mock.calls).toEqual([[9], [9]])
    expect(wrapper.get('h1').text()).toBe(repo.name)
    await wrapper.get('main header button').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/repos')
    expect(router.currentRoute.value.query).toEqual({ provider: 'scm_provider:3', binding: 'bound', scope: 'example', page: '2', page_size: '50' })
    expect(api.updateRepo).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('hides mismatched readback and ignores an older retry after switching repositories', async () => {
    const api = await import('@/api/repo')
    let finish!: () => void
    vi.mocked(api.getRepo)
      .mockResolvedValueOnce({ data: { data: { ...repo, id: 4 } } } as any)
      .mockImplementationOnce(() => new Promise(resolve => { finish = () => resolve({ data: { data: repo } } as any) }))
      .mockResolvedValueOnce({ data: { data: { ...repo, id: 10, name: 'repo-b' } } } as any)
    const { wrapper, router } = await openDetail()
    expect(wrapper.find('[data-testid="repo-operations"]').exists()).toBe(false)
    await wrapper.get('main [role="alert"] button').trigger('click')
    await router.push('/repos/10')
    await flushPromises()
    finish()
    await flushPromises()
    expect(wrapper.get('h1').text()).toBe('repo-b')
    expect(wrapper.find('main [role="alert"]').exists()).toBe(false)
    wrapper.unmount()
  })
})
