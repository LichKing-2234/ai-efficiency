import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import RepositoryOperationsSection from '@/components/repos/RepositoryOperationsSection.vue'
import { setLocale } from '@/i18n'
import { useAuthStore } from '@/stores/auth'

vi.mock('@/api/repo', () => ({
  getRepo: vi.fn(),
  updateRepo: vi.fn(),
  repairWebhook: vi.fn(),
}))

vi.mock('@/api/pr', () => ({
  listPRs: vi.fn(),
  getPR: vi.fn(),
  syncPRs: vi.fn(),
  restartPRSyncJob: vi.fn(),
  getPRSyncJob: vi.fn(),
  getLatestPRSyncJob: vi.fn(),
  refreshPRUsage: vi.fn(),
}))

vi.mock('@/api/scmProvider', () => ({
  listProviders: vi.fn(),
}))

describe('RepositoryOperationsSection', () => {
  beforeEach(async () => {
    setLocale('en-US')
    vi.clearAllMocks()
    const pr = await import('@/api/pr')
    vi.mocked(pr.getLatestPRSyncJob).mockResolvedValue({ data: { data: null } } as any)
    vi.mocked(pr.syncPRs).mockResolvedValue({ data: { data: { job_id: 44, status: 'completed', phase: 'completed' } } } as any)
    vi.mocked(pr.getPRSyncJob).mockResolvedValue({
      data: {
        data: {
          id: 44,
          repo_config_id: 9,
          status: 'completed',
          phase: 'completed',
          current_page: 0,
          page_size: 100,
          fetched_prs: 0,
          total_prs: 0,
          processed_prs: 0,
          created_prs: 0,
          changed_prs: 0,
          unchanged_prs: 0,
          upsert_failed_prs: 0,
          label_failed_prs: 0,
          usage_total_prs: 0,
          usage_refreshed_prs: 0,
          usage_skipped_prs: 0,
          usage_failed_prs: 0,
        },
      },
    } as any)
    const provider = await import('@/api/scmProvider')
    vi.mocked(provider.listProviders).mockResolvedValue({ data: { data: [] } } as any)
  })

  function adminPinia() {
    const pinia = createPinia()
    useAuthStore(pinia).user = { id: 1, username: 'alice', email: 'alice@example.com', role: 'admin', auth_source: 'sso' }
    return pinia
  }

  async function openOperations() {
    const repoApi = await import('@/api/repo')
    const providers = await import('@/api/scmProvider')
    const repo = { id: 9, name: 'alpha', status: 'active', binding_state: 'bound', scm_provider_id: 3, edges: {} }
    vi.mocked(providers.listProviders).mockResolvedValue({ data: { data: [{ id: 3, name: 'Source A' }, { id: 4, name: 'Source B' }] } } as any)
    vi.mocked(repoApi.getRepo).mockResolvedValue({ data: { data: repo } } as any)
    vi.mocked(repoApi.updateRepo).mockResolvedValue({ data: { data: repo } } as any)
    const wrapper = mount(RepositoryOperationsSection, { props: { repoId: 9, repo: repo as any }, global: { plugins: [adminPinia()] } })
    await flushPromises()
    return { wrapper, repoApi }
  }

  it.each([0, 4])('retires the old webhook result after a binding change to provider %s', async provider => {
    const { wrapper, repoApi } = await openOperations()
    const registered = { ...wrapper.props('repo'), webhook_id: '123' }
    vi.mocked(repoApi.repairWebhook).mockResolvedValueOnce({ data: { data: {
      repo_config_id: 9, status: 'active', webhook_status: 'registered', webhook_id: '123',
    } } } as any)
    vi.mocked(repoApi.getRepo).mockResolvedValueOnce({ data: { data: registered } } as any)
      .mockResolvedValueOnce({ data: { data: {
        ...registered, binding_state: provider ? 'bound' : 'unbound', scm_provider_id: provider || null,
      } } } as any)
    await wrapper.findAll('button').find(b => b.text() === 'Repair webhook')!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Webhook repair complete')
    wrapper.getComponent({ name: 'ElSelect' }).vm.$emit('update:modelValue', provider)
    await wrapper.get('[data-testid="repo-save-binding"]').trigger('click')
    await flushPromises()
    expect(repoApi.updateRepo).toHaveBeenCalledExactlyOnceWith(9, provider ? { scm_provider_id: provider } : { clear_scm_provider: true })
    expect(repoApi.repairWebhook).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).not.toContain('Webhook repair complete')
    if (!provider) expect(wrapper.text()).toContain('Bind a code platform before repairing the webhook')
    wrapper.unmount()
  })

  it('ignores an old webhook response after saving a different binding', async () => {
    const { wrapper, repoApi } = await openOperations()
    let finish!: () => void
    vi.mocked(repoApi.repairWebhook).mockImplementationOnce(() => new Promise(resolve => {
      finish = () => resolve({ data: { data: { repo_config_id: 9, status: 'webhook_failed', webhook_status: 'failed' } } } as any)
    }))
    vi.mocked(repoApi.getRepo).mockResolvedValueOnce({ data: { data: {
      ...wrapper.props('repo'), scm_provider_id: null, binding_state: 'unbound',
    } } } as any)
    await wrapper.findAll('button').find(b => b.text() === 'Repair webhook')!.trigger('click')
    wrapper.getComponent({ name: 'ElSelect' }).vm.$emit('update:modelValue', 0)
    await wrapper.get('[data-testid="repo-save-binding"]').trigger('click')
    await flushPromises()
    finish()
    await flushPromises()
    expect(repoApi.getRepo).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('Bind a code platform before repairing the webhook')
    expect(wrapper.text()).not.toContain('Webhook repair failed')
    wrapper.unmount()
  })

  it.each(['en-US', 'zh-CN'] as const)('reports a failed registration inside HTTP 200 and retries only on request (%s)', async locale => {
    await setLocale(locale)
    const { wrapper, repoApi } = await openOperations()
    const repair = () => wrapper.findAll('button').find(b => b.text() === (locale === 'zh-CN' ? '修复 Webhook' : 'Repair webhook'))!
    const readback = { ...wrapper.props('repo'), status: 'webhook_failed' }
    vi.mocked(repoApi.repairWebhook)
      .mockResolvedValueOnce({ data: { data: { repo_config_id: 9, status: 'webhook_failed', webhook_status: 'failed', error: 'Upstream detail' } } } as any)
      .mockResolvedValueOnce({ data: { data: { repo_config_id: 9, status: 'active', webhook_status: 'registered', webhook_id: '123' } } } as any)
    vi.mocked(repoApi.getRepo)
      .mockResolvedValueOnce({ data: { data: readback } } as any)
      .mockResolvedValueOnce({ data: { data: { ...readback, status: 'active', webhook_id: '123' } } } as any)
    await repair().trigger('click')
    await flushPromises()
    expect(repoApi.repairWebhook).toHaveBeenCalledExactlyOnceWith(9, { force: false })
    expect(wrapper.find('.el-alert--success').exists()).toBe(false)
    expect(wrapper.get('.el-alert--error').text()).toContain(locale === 'zh-CN' ? 'Webhook 修复失败' : 'Webhook repair failed')
    expect(wrapper.text()).not.toContain('Upstream detail')
    await repair().trigger('click')
    await flushPromises()
    expect(repoApi.repairWebhook).toHaveBeenCalledTimes(2)
    expect(wrapper.find('.el-alert--error').exists()).toBe(false)
    expect(wrapper.get('.el-alert--success').text()).toContain(locale === 'zh-CN' ? 'Webhook 修复完成' : 'Webhook repair complete')
    expect(repair().attributes('disabled')).toBeDefined()
    wrapper.unmount()
  })

  it('retries only the repository read when a successful registration cannot be confirmed', async () => {
    const { wrapper, repoApi } = await openOperations()
    vi.mocked(repoApi.repairWebhook).mockResolvedValueOnce({ data: { data: {
      repo_config_id: 9, status: 'active', webhook_status: 'registered', webhook_id: '123',
    } } } as any)
    vi.mocked(repoApi.getRepo).mockRejectedValueOnce(new Error('Unavailable'))
      .mockResolvedValueOnce({ data: { data: { ...wrapper.props('repo'), webhook_id: '123' } } } as any)
    const repair = wrapper.findAll('button').find(b => b.text() === 'Repair webhook')!
    await repair.trigger('click')
    await flushPromises()
    expect(wrapper.find('.el-alert--success').exists()).toBe(false)
    expect(repair.attributes('disabled')).toBeDefined()
    await wrapper.get('[role="alert"] button').trigger('click')
    await flushPromises()
    expect(repoApi.getRepo).toHaveBeenCalledTimes(2)
    expect(repoApi.repairWebhook).toHaveBeenCalledTimes(1)
    expect(wrapper.find('.el-alert--warning').exists()).toBe(false)
    expect(wrapper.text()).toContain('123')
    wrapper.unmount()
  })

  it('allows a new explicit repair after checking an unknown result without claiming success', async () => {
    const { wrapper, repoApi } = await openOperations()
    vi.mocked(repoApi.repairWebhook).mockRejectedValueOnce(new Error('Disconnected'))
    const repair = wrapper.findAll('button').find(b => b.text() === 'Repair webhook')!
    await repair.trigger('click')
    await flushPromises()
    expect(repair.attributes('disabled')).toBeDefined()
    await wrapper.get('[role="alert"] button').trigger('click')
    await flushPromises()
    expect(repoApi.getRepo).toHaveBeenCalledTimes(1)
    expect(repoApi.repairWebhook).toHaveBeenCalledTimes(1)
    expect(wrapper.find('.el-alert--success').exists()).toBe(false)
    expect(repair.attributes('disabled')).toBeUndefined()
    wrapper.unmount()
  })

  it('R04 preserves an unsaved provider through sync and saves the reviewed selection', async () => {
    const { wrapper, repoApi } = await openOperations()
    wrapper.getComponent({ name: 'ElSelect' }).vm.$emit('update:modelValue', 4)
    await wrapper.get('[data-testid="repo-sync-prs"]').trigger('click')
    await flushPromises()
    expect(repoApi.getRepo).toHaveBeenCalledWith(9)
    await wrapper.get('[data-testid="repo-save-binding"]').trigger('click')
    expect(repoApi.updateRepo).toHaveBeenCalledExactlyOnceWith(9, { scm_provider_id: 4 })
  })

  it('R05 ignores late recovery errors after an explicit successful sync', async () => {
    const pr = await import('@/api/pr')
    let reject!: (reason: Error) => void
    vi.mocked(pr.getLatestPRSyncJob).mockReturnValueOnce(new Promise((_, fail) => { reject = fail }))
    const { wrapper } = await openOperations()
    await wrapper.get('[data-testid="repo-sync-prs"]').trigger('click')
    await flushPromises()
    reject(new Error('Stale recovery'))
    await flushPromises()
    expect(wrapper.find('.el-alert--success').exists()).toBe(true)
    expect(wrapper.find('.el-alert--error').exists()).toBe(false)
  })

  it.each(['recover', 'start', 'poll'])('R06 never resumes polling after unmount during %s', async stage => {
    const pr = await import('@/api/pr')
    let resolve!: (value: any) => void
    const pending = new Promise<any>(done => { resolve = done })
    const request = stage === 'recover' ? pr.getLatestPRSyncJob : stage === 'start' ? pr.syncPRs : pr.getPRSyncJob
    vi.mocked(request).mockReturnValueOnce(pending)
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    try {
      const { wrapper } = await openOperations()
      if (stage !== 'recover') await wrapper.get('[data-testid="repo-sync-prs"]').trigger('click')
      await flushPromises()
      wrapper.unmount()
      const calls = vi.mocked(pr.getPRSyncJob).mock.calls.length
      resolve({ data: { data: { job_id: 44, id: 44, status: 'running' } } })
      await flushPromises()
      await vi.advanceTimersByTimeAsync(2000)
      expect(pr.getPRSyncJob).toHaveBeenCalledTimes(calls)
    } finally {
      vi.useRealTimers()
    }
  })

  it('owns lazy operations loading and starts PR sync only after an explicit click', async () => {
    const pr = await import('@/api/pr')
    const wrapper = mount(RepositoryOperationsSection, {
      props: {
        repoId: 9,
        repo: {
          id: 9,
          repo_key: 'github.com/org/repo-a',
          name: 'repo-a',
          full_name: 'org/repo-a',
          clone_url: 'https://github.com/org/repo-a.git',
          default_branch: 'main',
          status: 'active',
          binding_state: 'bound',
          group_id: 1,
          created_at: '2026-01-01T00:00:00Z',
          edges: {},
        },
      },
      global: { plugins: [adminPinia()] },
    })
    await flushPromises()

    expect(pr.getLatestPRSyncJob).toHaveBeenCalledWith(9)
    expect(pr.syncPRs).not.toHaveBeenCalled()

    await wrapper.get('[data-testid="repo-sync-prs"]').trigger('click')
    await flushPromises()

    expect(pr.syncPRs).toHaveBeenCalledOnce()
    expect(pr.syncPRs).toHaveBeenCalledWith(9, expect.any(Function))
  })

  it('does not load or render PR usage analytics on the operations page', async () => {
    const wrapper = mount(RepositoryOperationsSection, {
      props: {
        repoId: 9,
        repo: {
          id: 9,
          repo_key: 'github.com/org/repo-a',
          name: 'repo-a',
          full_name: 'org/repo-a',
          clone_url: 'https://github.com/org/repo-a.git',
          default_branch: 'main',
          status: 'active',
          binding_state: 'bound',
          group_id: 1,
          created_at: '2026-01-01T00:00:00Z',
          edges: {},
        },
      },
      global: { plugins: [adminPinia()] },
    })
    await flushPromises()

    const pr = await import('@/api/pr')
    expect(pr.listPRs).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="repo-pr-summary-header"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('PR Usage Summary')
  })

  it('preserves the existing SCM provider when saving without changing the selection', async () => {
    const repoApi = await import('@/api/repo')
    const providerApi = await import('@/api/scmProvider')
    const repo = {
      id: 9,
      repo_key: 'github.com/org/repo-a',
      name: 'repo-a',
      full_name: 'org/repo-a',
      clone_url: 'https://github.com/org/repo-a.git',
      default_branch: 'main',
      status: 'active',
      binding_state: 'bound',
      scm_provider_id: 7,
      group_id: 1,
      created_at: '2026-01-01T00:00:00Z',
      edges: { scm_provider: { id: 7, name: 'GitHub' } },
    }
    vi.mocked(providerApi.listProviders).mockResolvedValue({ data: { data: [{ id: 7, name: 'GitHub' }] } } as any)
    vi.mocked(repoApi.updateRepo).mockResolvedValue({ data: { data: repo } } as any)
    vi.mocked(repoApi.getRepo).mockResolvedValue({ data: { data: repo } } as any)
    const pinia = createPinia()
    const auth = useAuthStore(pinia)
    auth.user = { id: 1, username: 'admin', email: 'admin@example.com', role: 'admin', auth_source: 'sso' }

    const wrapper = mount(RepositoryOperationsSection, {
      props: { repoId: 9, repo: repo as any },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    const providerSelect = wrapper.get('[data-testid="repo-provider-select"]')
    expect(providerSelect.classes()).toContain('el-select')
    expect(providerSelect.text()).toContain('GitHub')
    await wrapper.get('[data-testid="repo-save-binding"]').trigger('click')
    await flushPromises()

    expect(repoApi.updateRepo).toHaveBeenCalledWith(9, { scm_provider_id: 7 })
  })

  it('renders a failed binding save as an Element Plus error alert', async () => {
    const repoApi = await import('@/api/repo')
    const providerApi = await import('@/api/scmProvider')
    const repo = {
      id: 9,
      repo_key: 'github.com/org/repo-a',
      name: 'repo-a',
      full_name: 'org/repo-a',
      clone_url: 'https://github.com/org/repo-a.git',
      default_branch: 'main',
      status: 'active',
      binding_state: 'bound',
      scm_provider_id: 7,
      group_id: 1,
      created_at: '2026-01-01T00:00:00Z',
      edges: { scm_provider: { id: 7, name: 'GitHub' } },
    }
    vi.mocked(providerApi.listProviders).mockResolvedValue({ data: { data: [{ id: 7, name: 'GitHub' }] } } as any)
    vi.mocked(repoApi.updateRepo).mockRejectedValue({ response: { data: { message: 'binding failed' } } })
    const pinia = createPinia()
    const auth = useAuthStore(pinia)
    auth.user = { id: 1, username: 'admin', email: 'admin@example.com', role: 'admin', auth_source: 'sso' }

    const wrapper = mount(RepositoryOperationsSection, {
      props: { repoId: 9, repo: repo as any },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    await wrapper.get('[data-testid="repo-save-binding"]').trigger('click')
    await flushPromises()

    const alert = wrapper.get('.el-alert--error')
    expect(alert.text()).toContain('binding failed')
  })

  it('renders a successful binding save as an Element Plus success alert', async () => {
    const repoApi = await import('@/api/repo')
    const providerApi = await import('@/api/scmProvider')
    const repo = {
      id: 9,
      repo_key: 'github.com/org/repo-a',
      name: 'repo-a',
      full_name: 'org/repo-a',
      clone_url: 'https://github.com/org/repo-a.git',
      default_branch: 'main',
      status: 'active',
      binding_state: 'bound',
      scm_provider_id: 7,
      group_id: 1,
      created_at: '2026-01-01T00:00:00Z',
      edges: { scm_provider: { id: 7, name: 'GitHub' } },
    }
    vi.mocked(providerApi.listProviders).mockResolvedValue({ data: { data: [{ id: 7, name: 'GitHub' }] } } as any)
    vi.mocked(repoApi.updateRepo).mockResolvedValue({ data: { data: repo } } as any)
    vi.mocked(repoApi.getRepo).mockResolvedValue({ data: { data: repo } } as any)
    const pinia = createPinia()
    const auth = useAuthStore(pinia)
    auth.user = { id: 1, username: 'admin', email: 'admin@example.com', role: 'admin', auth_source: 'sso' }

    const wrapper = mount(RepositoryOperationsSection, {
      props: { repoId: 9, repo: repo as any },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    await wrapper.get('[data-testid="repo-save-binding"]').trigger('click')
    await flushPromises()

    const alert = wrapper.get('.el-alert--success')
    expect(alert.text()).toContain('Code platform binding saved')
  })
})
