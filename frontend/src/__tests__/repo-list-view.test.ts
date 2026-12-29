import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { ElDialog, ElMessage, ElPagination } from 'element-plus'
import WorkItemsView from '@/views/WorkItemsView.vue'
import RepoListView from '@/views/repos/RepoListView.vue'
import { setLocale } from '@/i18n'
import { useAuthStore } from '@/stores/auth'
import { cleanupTeleportedContent, withTeleportedContent } from './helpers/teleport'

const messageError = vi.spyOn(ElMessage, 'error').mockImplementation(() => undefined as any)

async function clickRepoPage(wrapper: ReturnType<typeof mount>, direction: 'prev' | 'next') {
  await wrapper.get(`[data-testid="repo-pagination"] .btn-${direction}`).trigger('click')
  await flushPromises()
}

vi.mock('@/api/workItems', () => ({ getWorkItemCounts: vi.fn().mockResolvedValue({ data: { data: { total_count: 0 } } }) }))

vi.mock('@/api/repo', () => ({
  listRepos: vi.fn().mockResolvedValue({ data: { data: { items: [], total: 0, page: 1, page_size: 20 } } }),
  getRepoInventory: vi.fn().mockResolvedValue({ data: { data: [] } }),
  createRepo: vi.fn(),
  createRepoDirect: vi.fn(),
  deleteRepo: vi.fn(),
  autoBindUnboundRepos: vi.fn(),
  repairFailedWebhooks: vi.fn(),
}))

vi.mock('@/api/scmProvider', () => ({
  listProviders: vi.fn().mockResolvedValue({
    data: { data: [{ id: 1, name: 'GitHub', type: 'github', base_url: 'https://api.github.com', status: 'active' }] },
  }),
}))

vi.mock('@/api/auth', () => ({
  login: vi.fn(),
  getMe: vi.fn(),
  devLogin: vi.fn(),
}))

function createTestRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: { template: '<div>Home</div>' } },
      { path: '/repos', component: RepoListView },
      { path: '/repos/:id', component: { template: '<div>Detail</div>' } },
      { path: '/events', component: { template: '<div>Events</div>' } },
      { path: '/user', component: { template: '<div>User</div>' } },
      { path: '/login', component: { template: '<div>Login</div>' } },
      { path: '/settings', component: { template: '<div>Settings</div>' } },
    ],
  })
}

const sampleRepos = [
  { id: 1, repo_key: 'github.com/org/repo-a', name: 'repo-a', full_name: 'org/repo-a', clone_url: 'https://github.com/org/repo-a.git', default_branch: 'main', status: 'active', binding_state: 'bound', group_id: 0, created_at: '2026-01-01', edges: { scm_provider: { id: 1, name: 'GitHub', type: 'github', base_url: 'https://api.github.com', status: 'active' } } },
  { id: 2, repo_key: 'github.com/org/repo-b', name: 'repo-b', full_name: 'org/repo-b', clone_url: 'https://github.com/org/repo-b.git', default_branch: 'main', status: 'active', binding_state: 'bound', group_id: 0, created_at: '2026-01-01', edges: { scm_provider: { id: 1, name: 'GitHub', type: 'github', base_url: 'https://api.github.com', status: 'active' } } },
  { id: 3, repo_key: 'bb.example.com/team/repo-c', name: 'repo-c', full_name: 'team/repo-c', clone_url: 'https://bb.example.com/scm/team/repo-c.git', default_branch: 'main', status: 'active', binding_state: 'bound', group_id: 0, created_at: '2026-01-01', edges: { scm_provider: { id: 2, name: 'Bitbucket', type: 'bitbucket_server', base_url: 'https://bb.example.com', status: 'active' } } },
]

function buildInventory(repos: any[]) {
  const providers = new Map<string, any>()
  for (const repo of repos) {
    const scm = repo.edges?.scm_provider
    const providerKey = scm ? `scm_provider:${scm.id}` : 'unbound'
    if (!providers.has(providerKey)) {
      providers.set(providerKey, {
        provider_key: providerKey,
        provider_id: scm?.id,
        name: scm?.name ?? 'Needs platform binding',
        type: scm?.type ?? 'unbound',
        base_url: scm?.base_url ?? '',
        total_repos: 0,
        bound_repos: 0,
        unbound_repos: 0,
        active_repos: 0,
        webhook_failed_repos: 0,
        scopes: [],
      })
    }
    const provider = providers.get(providerKey)
    const scopeName = repo.full_name.split('/')[0] || repo.name
    let scope = provider.scopes.find((item: any) => item.scope === scopeName)
    if (!scope) {
      scope = { scope: scopeName, total_repos: 0, bound_repos: 0, unbound_repos: 0, active_repos: 0, webhook_failed_repos: 0 }
      provider.scopes.push(scope)
    }

    provider.total_repos += 1
    scope.total_repos += 1
    if (repo.binding_state === 'bound') {
      provider.bound_repos += 1
      scope.bound_repos += 1
    } else {
      provider.unbound_repos += 1
      scope.unbound_repos += 1
    }
    if (repo.status === 'active') {
      provider.active_repos += 1
      scope.active_repos += 1
    }
    if (repo.status === 'webhook_failed') {
      provider.webhook_failed_repos += 1
      scope.webhook_failed_repos += 1
    }
  }
  return Array.from(providers.values())
}

function filterReposForParams(repos: any[], params: any = {}) {
  const page = params.page ?? 1
  const pageSize = params.pageSize ?? 20
  let effectiveParams = { ...params }
  let selection: any
  if (!params.scmProviderId && !params.scope && !params.bindingState) {
    const inventory = buildInventory(repos).sort((a, b) => {
      const rank = (provider: any) => provider.type === 'github' ? 0 : provider.type === 'bitbucket_server' ? 1 : provider.provider_key === 'unbound' ? 3 : 2
      return rank(a) - rank(b) || a.name.localeCompare(b.name) || a.provider_key.localeCompare(b.provider_key)
    })
    const provider = inventory[0]
    const scope = provider?.scopes.slice().sort((a: any, b: any) => a.scope.localeCompare(b.scope))[0]
    if (provider && scope) {
      selection = {
        provider_key: provider.provider_key,
        provider_id: provider.provider_id,
        provider_name: provider.name,
        provider_type: provider.type,
        scope: scope.scope,
        binding_state: provider.provider_key === 'unbound' ? 'unbound' : 'bound',
      }
      effectiveParams = {
        ...effectiveParams,
        scmProviderId: provider.provider_id,
        scope: scope.scope,
        bindingState: selection.binding_state,
      }
    }
  }
  let items = [...repos]

  if (effectiveParams.scmProviderId) {
    items = items.filter((repo) => repo.edges?.scm_provider?.id === effectiveParams.scmProviderId || repo.scm_provider_id === effectiveParams.scmProviderId)
  }
  if (effectiveParams.scope) {
    items = items.filter((repo) => repo.full_name === effectiveParams.scope || repo.full_name.startsWith(`${effectiveParams.scope}/`))
  }
  if (effectiveParams.bindingState) {
    items = items.filter((repo) => repo.binding_state === effectiveParams.bindingState)
  }

  const total = items.length
  const start = (page - 1) * pageSize
  return { items: items.slice(start, start + pageSize), total, page, page_size: pageSize, ...(selection ? { selection } : {}) }
}

async function mountRepoList(repos?: any[], path = '/repos', options?: { admin?: boolean; useCurrentMocks?: boolean }) {
  const { listRepos, getRepoInventory } = await import('@/api/repo')
  const repoItems = repos ?? []
  if (!options?.useCurrentMocks) {
    ;(getRepoInventory as any).mockResolvedValue({ data: { data: buildInventory(repoItems) } })
    ;(listRepos as any).mockImplementation((params: any = {}) =>
      Promise.resolve({ data: { data: filterReposForParams(repoItems, params) } })
    )
  }

  const router = createTestRouter()
  await router.push(path)
  await router.isReady()

  const pinia = createPinia()
  setActivePinia(pinia)
  const auth = useAuthStore(pinia)
  auth.user = {
    id: 1,
    username: options?.admin ? 'admin' : 'alice',
    email: options?.admin ? 'admin@example.com' : 'alice@example.com',
    role: options?.admin ? 'admin' : 'user',
    auth_source: 'sso',
  }

  const wrapper = withTeleportedContent(mount(RepoListView, {
    global: { plugins: [pinia, router] },
  }))

  await flushPromises()
  await wrapper.vm.$nextTick()

  return { wrapper, router }
}

describe('RepoListView', () => {
  beforeEach(() => {
    cleanupTeleportedContent()
    setActivePinia(createPinia())
    setLocale('en-US')
    vi.clearAllMocks()
  })

  it('renders page title and add button', async () => {
    const { wrapper } = await mountRepoList()
    expect(wrapper.find('h1').text()).toBe('Code Repositories')
    const addBtn = wrapper.findAll('button').find((b) => b.text().includes('Add Repo'))
    expect(addBtn).toBeTruthy()
    expect(addBtn!.classes()).toContain('el-button')
  })

  it('uses an Element Plus binding filter', async () => {
    const { wrapper } = await mountRepoList()

    expect(wrapper.get('[data-testid="repo-binding-filter"]').classes()).toContain('el-select')
  })

  it('keeps repository health commands touchable and stacked on mobile', async () => {
    const { wrapper } = await mountRepoList(sampleRepos, '/repos', { admin: true })

    const actions = wrapper.get('[data-testid="repo-health-actions"]')
    expect(actions.classes()).toContain('grid-cols-1')
    for (const button of actions.findAll('button')) {
      expect(button.classes()).toContain('min-h-11')
      expect(button.classes()).toContain('w-full')
      expect(button.classes()).toContain('sm:w-auto')
    }
  })

  it('starts list and inventory together and renders server-selected rows before inventory', async () => {
    const { listRepos, getRepoInventory } = await import('@/api/repo')
    const { listProviders } = await import('@/api/scmProvider')
    let resolveInventory!: (value: any) => void
    const inventoryPromise = new Promise((resolve) => { resolveInventory = resolve })
    ;(getRepoInventory as any).mockReturnValue(inventoryPromise)
    ;(listRepos as any).mockResolvedValue({
      data: {
        data: {
          items: [sampleRepos[0]],
          total: 1,
          page: 1,
          page_size: 20,
          selection: {
            provider_key: 'scm_provider:1',
            provider_id: 1,
            provider_name: 'GitHub',
            provider_type: 'github',
            scope: 'org',
            binding_state: 'bound',
          },
        },
      },
    })

    const { wrapper } = await mountRepoList(undefined, '/repos', { useCurrentMocks: true })

    expect(listRepos).toHaveBeenCalledTimes(1)
    expect(getRepoInventory).toHaveBeenCalledTimes(1)
    expect(wrapper.findAll('[data-testid="repo-row"]')).toHaveLength(1)
    expect(wrapper.text()).toContain('repo-a')
    expect(listProviders).not.toHaveBeenCalled()

    resolveInventory({ data: { data: buildInventory([sampleRepos[0]]) } })
    await flushPromises()
    expect(listRepos).toHaveBeenCalledTimes(1)
  })

  it('uses an Element Plus loading state while repositories are pending', async () => {
    const { listRepos } = await import('@/api/repo')
    ;(listRepos as any).mockReturnValue(new Promise(() => {}))

    const { wrapper } = await mountRepoList(undefined, '/repos', { useCurrentMocks: true })

    expect(wrapper.find('.el-skeleton').exists()).toBe(true)
  })

  it('shows the initial repository load failure instead of an empty state', async () => {
    const { listRepos, getRepoInventory } = await import('@/api/repo')
    ;(listRepos as any).mockRejectedValue(new Error('repository request failed'))
    ;(getRepoInventory as any).mockResolvedValue({ data: { data: [] } })

    const { wrapper } = await mountRepoList(undefined, '/repos', { useCurrentMocks: true })

    expect(wrapper.get('[data-testid="repo-list-error"]').text()).toContain('Failed to fetch repos')
    expect(wrapper.find('.el-empty').exists()).toBe(false)
  })

  it('sends explicit route selection immediately without waiting for inventory', async () => {
    const { listRepos, getRepoInventory } = await import('@/api/repo')
    ;(getRepoInventory as any).mockReturnValue(new Promise(() => {}))
    ;(listRepos as any).mockResolvedValue({ data: { data: { items: [sampleRepos[2]], total: 1, page: 2, page_size: 20 } } })

    const { wrapper } = await mountRepoList(undefined, '/repos?provider=scm_provider:2&scope=team&binding=bound&page=2&page_size=10', { useCurrentMocks: true })

    expect(listRepos).toHaveBeenCalledWith({
      page: 2,
      pageSize: 20,
      scmProviderId: 2,
      scope: 'team',
      bindingState: 'bound',
    })
    expect(wrapper.text()).toContain('repo-c')
  })

  it('does not display an inferred scope for a binding-only URL', async () => {
    const { listRepos, getRepoInventory } = await import('@/api/repo')
    const unboundRepos = [
      { ...sampleRepos[0], id: 11, name: 'repo-alpha', full_name: 'alpha/repo-alpha', binding_state: 'unbound', edges: {} },
      { ...sampleRepos[0], id: 12, name: 'repo-beta', full_name: 'beta/repo-beta', binding_state: 'unbound', edges: {} },
    ]
    let resolveInventory!: (value: any) => void
    ;(getRepoInventory as any).mockReturnValue(new Promise((resolve) => { resolveInventory = resolve }))
    ;(listRepos as any).mockResolvedValue({
      data: { data: { items: unboundRepos, total: 2, page: 1, page_size: 20 } },
    })

    const { wrapper } = await mountRepoList(undefined, '/repos?binding=unbound', { useCurrentMocks: true })
    expect(wrapper.findAll('[data-testid="repo-row"]')).toHaveLength(2)

    resolveInventory({ data: { data: buildInventory(unboundRepos) } })
    await flushPromises()

    const scopeOptions = wrapper.findAll('[data-testid="repo-scope-option"]')
    expect(scopeOptions).toHaveLength(2)
    expect(scopeOptions.some((option) => option.classes().includes('border-teal-500'))).toBe(false)
    expect(listRepos).toHaveBeenCalledTimes(1)
  })

  it('does not display an inferred scope for a provider-only URL', async () => {
    const { listRepos, getRepoInventory } = await import('@/api/repo')
    const providerRepos = [
      { ...sampleRepos[0], id: 21, name: 'repo-alpha', full_name: 'alpha/repo-alpha' },
      { ...sampleRepos[0], id: 22, name: 'repo-beta', full_name: 'beta/repo-beta' },
    ]
    let resolveInventory!: (value: any) => void
    ;(getRepoInventory as any).mockReturnValue(new Promise((resolve) => { resolveInventory = resolve }))
    ;(listRepos as any).mockResolvedValue({
      data: { data: { items: providerRepos, total: 2, page: 1, page_size: 20 } },
    })

    const { wrapper } = await mountRepoList(undefined, '/repos?provider=scm_provider:1', { useCurrentMocks: true })
    expect(wrapper.findAll('[data-testid="repo-row"]')).toHaveLength(2)

    resolveInventory({ data: { data: buildInventory(providerRepos) } })
    await flushPromises()

    const scopeOptions = wrapper.findAll('[data-testid="repo-scope-option"]')
    expect(scopeOptions).toHaveLength(2)
    expect(scopeOptions.some((option) => option.classes().includes('border-teal-500'))).toBe(false)
    expect(listRepos).toHaveBeenCalledTimes(1)
  })

  it('paginates a binding-only URL without requiring an inferred scope', async () => {
    const { listRepos } = await import('@/api/repo')
    const unboundRepos = Array.from({ length: 25 }, (_, index) => ({
      ...sampleRepos[0],
      id: index + 100,
      name: `repo-${index + 1}`,
      full_name: `${index % 2 === 0 ? 'alpha' : 'beta'}/repo-${index + 1}`,
      binding_state: 'unbound',
      edges: {},
    }))

    const { wrapper } = await mountRepoList(unboundRepos, '/repos?binding=unbound')
    expect(wrapper.findAll('[data-testid="repo-row"]')).toHaveLength(20)

    await clickRepoPage(wrapper, 'next')

    expect(listRepos).toHaveBeenLastCalledWith({
      page: 2,
      pageSize: 20,
      bindingState: 'unbound',
    })
    expect(wrapper.findAll('[data-testid="repo-row"]')).toHaveLength(5)
  })

  it('uses the server-capped page size for pagination and the URL', async () => {
    const { listRepos, getRepoInventory } = await import('@/api/repo')
    ;(getRepoInventory as any).mockReturnValue(new Promise(() => {}))
    ;(listRepos as any).mockImplementation((params: any) => Promise.resolve({
      data: {
        data: {
          items: [{ ...sampleRepos[0], id: params.page }],
          total: 105,
          page: params.page,
          page_size: 100,
          selection: {
            provider_key: 'scm_provider:1',
            provider_id: 1,
            provider_name: 'GitHub',
            provider_type: 'github',
            scope: 'org',
            binding_state: 'bound',
          },
        },
      },
    }))

    const { wrapper, router } = await mountRepoList(undefined, '/repos?page_size=1000000', { useCurrentMocks: true })
    expect(router.currentRoute.value.query.page_size).toBe('100')

    await clickRepoPage(wrapper, 'next')

    expect(listRepos).toHaveBeenLastCalledWith({
      page: 2,
      pageSize: 100,
      scmProviderId: 1,
      scope: 'org',
    })
  })

  it('keeps list rows visible when inventory fails', async () => {
    const { listRepos, getRepoInventory } = await import('@/api/repo')
    ;(getRepoInventory as any).mockRejectedValue(new Error('inventory timeout'))
    ;(listRepos as any).mockResolvedValue({
      data: { data: { items: [sampleRepos[0]], total: 1, page: 1, page_size: 20, selection: { provider_key: 'scm_provider:1', provider_id: 1, provider_name: 'GitHub', provider_type: 'github', scope: 'org', binding_state: 'bound' } } },
    })

    const { wrapper } = await mountRepoList(undefined, '/repos', { useCurrentMocks: true })
    expect(wrapper.findAll('[data-testid="repo-row"]')).toHaveLength(1)
    expect(wrapper.text()).toContain('repo-a')
    expect(wrapper.get('[data-testid="repo-inventory-error"]').text()).toContain('Failed to fetch repo inventory')
  })

  it('shows the initial inventory load failure instead of an empty state', async () => {
    const { listRepos, getRepoInventory } = await import('@/api/repo')
    ;(listRepos as any).mockResolvedValue({
      data: { data: { items: [], total: 0, page: 1, page_size: 20 } },
    })
    ;(getRepoInventory as any).mockRejectedValue(new Error('inventory timeout'))

    const { wrapper } = await mountRepoList(undefined, '/repos', { useCurrentMocks: true })

    expect(wrapper.get('[data-testid="repo-inventory-error"]').text()).toContain('Failed to fetch repo inventory')
    expect(wrapper.find('.el-empty').exists()).toBe(false)
  })

  it('mounts exactly one responsive row subtree per repository', async () => {
    const { wrapper } = await mountRepoList(sampleRepos)
    expect(wrapper.findAll('[data-testid="repo-row"]')).toHaveLength(2)
  })

  it('constrains long repository names inside the list identity column', async () => {
    const { wrapper } = await mountRepoList([{
      ...sampleRepos[0],
      name: 'repository-with-a-name-that-is-longer-than-the-available-identity-column',
    }])

    const nameButton = wrapper.get('[data-testid="repo-row"] .el-button')
    expect(nameButton.classes()).toContain('min-w-0')
    expect(nameButton.classes()).toContain('max-w-full')
    expect(nameButton.get('span.truncate').classes()).toContain('truncate')
  })

  it('keeps the repository filter and primary action on one desktop row', async () => {
    const { wrapper } = await mountRepoList(sampleRepos)

    const actions = wrapper.get('[data-testid="repo-page-actions"]')
    expect(actions.classes()).toContain('repo-page-actions')
    expect(actions.classes()).toContain('sm:w-auto')
  })

  it('switches repository workbench labels to Chinese', async () => {
    setLocale('zh-CN')
    const { wrapper } = await mountRepoList(sampleRepos)

    expect(wrapper.text()).toContain('代码仓库')
    expect(wrapper.text()).toContain('仓库健康度')
    expect(wrapper.text()).toContain('全部绑定状态')
    expect(wrapper.text()).toContain('新增仓库')
    expect(wrapper.text()).toContain('仓库总数')
    expect(wrapper.text()).toContain('已绑定仓库')
    expect(wrapper.text()).toContain('待绑定')
    expect(wrapper.text()).toContain('代码平台')
    expect(wrapper.text()).toContain('组织 / 项目')
    expect(wrapper.text()).toContain('范围内仓库')
    expect(wrapper.text()).not.toContain('Platform')
    expect(wrapper.text()).not.toContain('Org / Project')
    expect(wrapper.text()).not.toContain('scope')

    const addBtn = wrapper.findAll('button').find((b) => b.text().includes('新增仓库'))
    await addBtn!.trigger('click')
    await flushPromises()
    const repoUrlInput = wrapper.find('input[placeholder*="github.com"]')
    await repoUrlInput.setValue('https://github.com/myorg/myrepo')
    await repoUrlInput.trigger('input')
    await wrapper.vm.$nextTick()

    expect(wrapper.text()).toContain('完整名称')
    expect(wrapper.text()).toContain('名称')
  })

  it('shows empty state when no repos', async () => {
    const { wrapper } = await mountRepoList([])
    expect(wrapper.text()).toContain('No repositories found')
  })

  it('uses an Element Plus repository empty state', async () => {
    const { wrapper } = await mountRepoList([])

    expect(wrapper.find('.el-empty').exists()).toBe(true)
  })

  it('shows an unbound row detail and bind action without a duplicate badge', async () => {
    const { wrapper } = await mountRepoList([
      {
        id: 7,
        repo_key: 'github.com/acme/repo-unbound',
        name: 'repo-unbound',
        full_name: 'acme/repo-unbound',
        clone_url: 'https://github.com/acme/repo-unbound.git',
        default_branch: 'main',
        status: 'active',
        binding_state: 'unbound',
        group_id: 0,
        created_at: '2026-01-01T00:00:00Z',
        edges: {},
      },
    ])

    const row = wrapper.get('[data-testid="repo-row"]')
    expect(row.text().match(/Needs binding/g)).toHaveLength(1)
    expect(row.get('dl').text()).toContain('BindingNeeds binding')
    expect(row.text()).toContain('Bind platform')
  })

  it('shows repository health and binding once in the responsive row details', async () => {
    const { wrapper } = await mountRepoList(sampleRepos)
    const row = wrapper.get('[data-testid="repo-row"]')

    expect(row.classes()).toContain('xl:grid')
    expect(row.text().match(/Bound/g)).toHaveLength(1)
    expect(row.get('dl').text()).toContain('StatusActive')
    expect(row.get('dl').text()).toContain('BindingBound')
  })

  it('shows auto-bind action only for admins', async () => {
    const admin = await mountRepoList(sampleRepos, '/repos', { admin: true })
    expect(admin.wrapper.find('[data-testid="repo-auto-bind-button"]').exists()).toBe(true)

    const user = await mountRepoList(sampleRepos, '/repos', { admin: false })
    expect(user.wrapper.find('[data-testid="repo-auto-bind-button"]').exists()).toBe(false)
  })

  it('runs auto-bind and shows a summary', async () => {
    const { autoBindUnboundRepos, listRepos } = await import('@/api/repo')
    ;(autoBindUnboundRepos as any).mockResolvedValue({
      data: {
        data: {
          summary: {
            scanned: 3,
            bound: 1,
            already_bound: 0,
            skipped_no_match: 1,
            skipped_ambiguous: 1,
            webhook_failed: 0,
            errors: 0,
          },
          items: [],
        },
      },
    })

    const { wrapper } = await mountRepoList(sampleRepos, '/repos', { admin: true })
    await wrapper.get('[data-testid="repo-auto-bind-button"]').trigger('click')
    await flushPromises()

    expect(autoBindUnboundRepos).toHaveBeenCalledTimes(1)
    expect(listRepos).toHaveBeenCalled()
    expect(wrapper.text()).toContain('Auto-bind complete')
    expect(wrapper.text()).toContain('1 bound')
    expect(wrapper.text()).toContain('1 no match')
    expect(wrapper.text()).toContain('1 ambiguous')
  })

  it('presents repository operation feedback with Element Plus', async () => {
    const { autoBindUnboundRepos } = await import('@/api/repo')
    ;(autoBindUnboundRepos as any).mockResolvedValue({ data: { data: { summary: { bound: 1, skipped_no_match: 0, skipped_ambiguous: 0, webhook_failed: 0, errors: 0 } } } })
    const { wrapper } = await mountRepoList(sampleRepos, '/repos', { admin: true })

    await wrapper.get('[data-testid="repo-auto-bind-button"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('.el-alert--success').exists()).toBe(true)
  })

  it('shows batch webhook repair only for admins', async () => {
    const repos = [
      {
        id: 11,
        repo_key: 'bitbucket.example.com/PROJ/repo',
        name: 'repo',
        full_name: 'PROJ/repo',
        clone_url: 'https://bitbucket.example.com/scm/proj/repo.git',
        default_branch: 'main',
        status: 'webhook_failed',
        binding_state: 'bound',
        group_id: 0,
        created_at: '2026-06-06T00:00:00Z',
        edges: { scm_provider: { id: 2, name: 'Bitbucket', type: 'bitbucket_server', base_url: 'https://bitbucket.example.com', status: 'active' } },
      },
    ]

    const admin = await mountRepoList(repos, '/repos', { admin: true })
    expect(admin.wrapper.find('[data-testid="repo-repair-webhooks-button"]').exists()).toBe(true)
    expect(admin.wrapper.text()).toContain('Repair failed webhooks')
    expect(admin.wrapper.text()).toContain('Webhook issue')
    expect(admin.wrapper.text()).not.toContain('webhook_failed')

    const user = await mountRepoList(repos, '/repos', { admin: false })
    expect(user.wrapper.find('[data-testid="repo-repair-webhooks-button"]').exists()).toBe(false)
    expect(user.wrapper.text()).not.toContain('Repair failed webhooks')
  })

  it('runs batch webhook repair and refreshes repo list', async () => {
    const { repairFailedWebhooks, listRepos } = await import('@/api/repo')
    ;(repairFailedWebhooks as any).mockResolvedValue({
      data: {
        data: {
          summary: { scanned: 2, repaired: 1, already_registered: 0, failed: 1 },
          items: [],
        },
      },
    })

    const { wrapper } = await mountRepoList(sampleRepos, '/repos', { admin: true })
    await wrapper.get('[data-testid="repo-repair-webhooks-button"]').trigger('click')
    await flushPromises()

    expect(repairFailedWebhooks).toHaveBeenCalledWith({ force: false })
    expect(listRepos).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('Webhook repair complete')
    expect(wrapper.text()).toContain('1 repaired')
  })

  it('opens add dialog on button click', async () => {
    const { wrapper } = await mountRepoList()
    const addBtn = wrapper.findAll('button').find((b) => b.text().includes('Add Repo'))
    await addBtn!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Add Repository')
    expect(wrapper.find('input[placeholder*="github.com"]').exists()).toBe(true)
  })

  it('uses an Element Plus add repository dialog', async () => {
    const { wrapper } = await mountRepoList()

    const addBtn = wrapper.findAll('button').find((button) => button.text().includes('Add Repo'))
    await addBtn!.trigger('click')
    await flushPromises()

    const dialog = wrapper.findComponent(ElDialog)
    expect(wrapper.find('.el-dialog').exists()).toBe(true)
    expect(dialog.props('appendToBody')).toBe(true)
    expect(dialog.props('alignCenter')).toBe(true)
  })

  it('closes add repository dialog with Escape', async () => {
    const { wrapper } = await mountRepoList()
    const addBtn = wrapper.findAll('button').find((b) => b.text().includes('Add Repo'))
    await addBtn!.trigger('click')
    await flushPromises()

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', code: 'Escape', bubbles: true }))
    await vi.waitFor(() => {
      expect(wrapper.get('.el-overlay').attributes('style')).toContain('display: none')
    })

    expect(wrapper.get('.el-overlay').isVisible()).toBe(false)
  })

  it('auto-fills name and clone_url from GitHub URL', async () => {
    const { wrapper } = await mountRepoList()

    const addBtn = wrapper.findAll('button').find((b) => b.text().includes('Add Repo'))
    await addBtn!.trigger('click')
    await flushPromises()

    const repoUrlInput = wrapper.find('input[placeholder*="github.com"]')
    await repoUrlInput.setValue('https://github.com/myorg/myrepo')
    await repoUrlInput.trigger('input')
    await wrapper.vm.$nextTick()

    expect(wrapper.text()).toContain('myorg/myrepo')
    expect(wrapper.text()).toContain('myrepo')
  })

  it('uses an Element Plus repository URL input', async () => {
    const { wrapper } = await mountRepoList()

    const addBtn = wrapper.findAll('button').find((button) => button.text().includes('Add Repo'))
    await addBtn!.trigger('click')
    await flushPromises()

    expect(wrapper.get('input[placeholder*="github.com"]').classes()).toContain('el-input__inner')
  })

  it('uses an Element Plus code platform selector', async () => {
    const { wrapper } = await mountRepoList()

    const addBtn = wrapper.findAll('button').find((button) => button.text().includes('Add Repo'))
    await addBtn!.trigger('click')
    await flushPromises()

    expect(wrapper.findAll('.el-select')).toHaveLength(2)
  })

  it('uses Element Plus for repository command buttons', async () => {
    const { wrapper } = await mountRepoList(sampleRepos, '/repos', { admin: true })

    const addBtn = wrapper.findAll('button').find((button) => button.text().includes('Add Repo'))
    await addBtn!.trigger('click')
    await flushPromises()

    expect(wrapper.findAll('button').every((button) => button.classes().some((name) => name.startsWith('el-')))).toBe(true)
  })

  it('uses an Element Plus scope search input', async () => {
    const { wrapper } = await mountRepoList(sampleRepos)

    expect(wrapper.get('input[type="search"]').classes()).toContain('el-input__inner')
  })

  it('keeps each repository scope option in two full-width rows', async () => {
    const { wrapper } = await mountRepoList(sampleRepos)

    const option = wrapper.get('[data-testid="repo-scope-option"]')
    const content = option.get('[data-testid="repo-scope-option-content"]')
    expect(content.classes()).toEqual(expect.arrayContaining(['flex', 'w-full', 'flex-col']))
    expect(content.find('[data-testid="repo-scope-option-heading"]').exists()).toBe(true)
    expect(content.find('[data-testid="repo-scope-option-summary"]').exists()).toBe(true)
  })

  it('keeps the repository workbench and identity stacked until the wide breakpoint', async () => {
    const { wrapper } = await mountRepoList(sampleRepos)

    const workbench = wrapper.get('[data-testid="repo-workbench"]')
    const row = wrapper.get('[data-testid="repo-row"]')
    expect(workbench.classes()).toContain('xl:grid-cols-[280px_minmax(0,1fr)]')
    expect(workbench.classes()).not.toContain('lg:grid-cols-[280px_minmax(0,1fr)]')
    expect(row.classes()).toContain('xl:grid')
    expect(row.classes()).not.toContain('lg:grid')
  })

  it('auto-fills from Bitbucket Server URL', async () => {
    const { wrapper } = await mountRepoList()

    const addBtn = wrapper.findAll('button').find((b) => b.text().includes('Add Repo'))
    await addBtn!.trigger('click')
    await flushPromises()

    const repoUrlInput = wrapper.find('input[placeholder*="github.com"]')
    await repoUrlInput.setValue('https://bitbucket.example.com/projects/MYPROJ/repos/my-repo/browse')
    await repoUrlInput.trigger('input')
    await wrapper.vm.$nextTick()

    expect(wrapper.text()).toContain('MYPROJ/my-repo')
    expect(wrapper.text()).toContain('my-repo')
  })

  it('closes dialog on cancel', async () => {
    const { wrapper } = await mountRepoList()

    const addBtn = wrapper.findAll('button').find((b) => b.text().includes('Add Repo'))
    await addBtn!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Add Repository')

    const cancelBtn = wrapper.findAll('button').find((b) => b.text() === 'Cancel')
    await cancelBtn!.trigger('click')
    await vi.waitFor(() => {
      expect(wrapper.get('.el-overlay').attributes('style')).toContain('display: none')
    })

    expect(wrapper.get('.el-overlay').isVisible()).toBe(false)
  })

  it('shows validation error when full_name is empty', async () => {
    const { wrapper } = await mountRepoList()

    const addBtn = wrapper.findAll('button').find((b) => b.text().includes('Add Repo'))
    await addBtn!.trigger('click')
    await flushPromises()

    const submitBtn = wrapper.findAll('button').find((b) => b.text() === 'Add')
    await submitBtn!.trigger('click')
    await wrapper.vm.$nextTick()

    expect(wrapper.text()).toContain('Please enter a valid repo URL')
  })

  it('renders platform tabs, scope index, and the selected scope table', async () => {
    const { wrapper } = await mountRepoList(sampleRepos)

    expect(wrapper.text()).toContain('Repository health')
    expect(wrapper.text()).toContain('Total repositories')
    expect(wrapper.text()).toContain('Bound repositories')
    expect(wrapper.text()).toContain('Needs binding')
    expect(wrapper.text()).toContain('Platform')
    expect(wrapper.text()).toContain('Org / Project')
    expect(wrapper.text()).toContain('GitHub')
    expect(wrapper.text()).toContain('Bitbucket')
    expect(wrapper.text()).toContain('org')
    expect(wrapper.text()).toContain('repo-a')
    expect(wrapper.text()).toContain('repo-b')
    expect(wrapper.text()).not.toContain('repo-c')
    expect(wrapper.text()).toContain('Active')
    expect(wrapper.text()).not.toContain('bitbucket_server')
  })

  it('filters repositories by binding state from the health workbench', async () => {
    const { wrapper } = await mountRepoList([
      ...sampleRepos,
      {
        id: 4,
        repo_key: 'github.com/org/repo-unbound',
        name: 'repo-unbound',
        full_name: 'org/repo-unbound',
        clone_url: 'https://github.com/org/repo-unbound.git',
        default_branch: 'main',
        status: 'active',
        binding_state: 'unbound',
        group_id: 0,
        created_at: '2026-01-01',
        edges: {},
      },
    ])

    expect(wrapper.text()).toContain('Auto-discovered repositories need a code platform binding before PR sync can run.')

    await wrapper.get('[data-testid="repo-binding-filter"] .el-select__wrapper').trigger('click')
    await flushPromises()
    const unboundOptions = Array.from(document.body.querySelectorAll<HTMLElement>('[role="option"]'))
      .filter((option) => option.textContent?.trim() === 'Unbound')
    unboundOptions[unboundOptions.length - 1]!.click()
    await flushPromises()

    expect(wrapper.text()).toContain('repo-unbound')
    expect(wrapper.text()).not.toContain('repo-a')
  })

  it('restores and persists the binding filter in the URL query', async () => {
    const { wrapper, router } = await mountRepoList([
      ...sampleRepos,
      {
        id: 4,
        repo_key: 'github.com/org/repo-unbound',
        name: 'repo-unbound',
        full_name: 'org/repo-unbound',
        clone_url: 'https://github.com/org/repo-unbound.git',
        default_branch: 'main',
        status: 'active',
        binding_state: 'unbound',
        group_id: 0,
        created_at: '2026-01-01',
        edges: {},
      },
    ], '/repos?binding=unbound')

    expect(wrapper.text()).toContain('repo-unbound')
    expect(wrapper.text()).not.toContain('repo-a')

    await wrapper.get('[data-testid="repo-binding-filter"] .el-select__wrapper').trigger('click')
    await flushPromises()
    const allOptions = Array.from(document.body.querySelectorAll<HTMLElement>('[role="option"]'))
      .filter((option) => option.textContent?.trim() === 'All Bindings')
    allOptions[allOptions.length - 1]!.click()
    await flushPromises()

    expect(router.currentRoute.value.query.binding).toBeUndefined()
  })

  it('keeps the selected scope and page when opening a repository with Enter', async () => {
    const repos = Array.from({ length: 21 }, (_, index) => ({ ...sampleRepos[0], id: index + 1 }))
    const { wrapper, router } = await mountRepoList(repos, '/repos?provider=scm_provider:1&scope=org&binding=bound', { admin: true })
    await clickRepoPage(wrapper, 'next')
    await wrapper.get('[data-testid="repo-row"]').trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/repos/21')
    expect(router.currentRoute.value.query).toEqual({ provider: 'scm_provider:1', scope: 'org', binding: 'bound', page: '2' })
  })

  it('navigates to repo detail on row click', async () => {
    const { wrapper, router } = await mountRepoList(sampleRepos)

    const rows = wrapper.findAll('[data-testid="repo-row"]')
    expect(rows.length).toBeGreaterThan(0)
    await rows[0].trigger('click')
    await flushPromises()

    expect(router.currentRoute.value.path).toBe('/repos/1')
  })

  it('switches platform tabs without mixing scopes', async () => {
    const { listRepos } = await import('@/api/repo')
    const { wrapper } = await mountRepoList(sampleRepos)

    const bitbucketTab = wrapper.findAll('[data-testid="repo-platform-tab"]').find((button) => button.text().includes('Bitbucket'))
    await bitbucketTab!.trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('team')
    expect(wrapper.text()).toContain('repo-c')
    expect(wrapper.text()).not.toContain('repo-a')
    expect(listRepos).toHaveBeenLastCalledWith({
      page: 1,
      pageSize: 20,
      scmProviderId: 2,
      scope: 'team',
    })
  })

  it('paginates only the selected platform scope', async () => {
    const { listRepos } = await import('@/api/repo')
    const manyOrgRepos = Array.from({ length: 25 }, (_, index) => ({
      id: index + 1,
      repo_key: `github.com/org/repo-${index + 1}`,
      name: `repo-${index + 1}`,
      full_name: `org/repo-${index + 1}`,
      clone_url: `https://github.com/org/repo-${index + 1}.git`,
      default_branch: 'main',
      status: 'active',
      binding_state: 'bound',
      group_id: 0,
      created_at: '2026-01-01',
      edges: { scm_provider: { id: 1, name: 'GitHub', type: 'github', base_url: 'https://api.github.com', status: 'active' } },
    }))

    const { wrapper } = await mountRepoList([
      ...manyOrgRepos,
      { ...sampleRepos[2], id: 99, name: 'repo-outside-scope', full_name: 'team/repo-outside-scope' },
    ])

    expect(wrapper.text()).toContain('repo-1')
    expect(wrapper.text()).not.toContain('repo-25')

    await clickRepoPage(wrapper, 'next')

    expect(listRepos).toHaveBeenLastCalledWith({
      page: 2,
      pageSize: 20,
      scmProviderId: 1,
      scope: 'org',
    })
    expect(wrapper.text()).toContain('repo-25')
    expect(wrapper.text()).not.toContain('repo-outside-scope')
  })

  it('uses the full-page indexed pagination contract', async () => {
    const { listRepos } = await import('@/api/repo')
    const manyRepos = Array.from({ length: 25 }, (_, index) => ({
      ...sampleRepos[0],
      id: index + 1,
      repo_key: `github.com/org/repo-${index + 1}`,
      name: `repo-${index + 1}`,
      full_name: `org/repo-${index + 1}`,
    }))
    const { wrapper, router } = await mountRepoList(manyRepos)

    const pagination = wrapper.getComponent(ElPagination)
    expect(pagination.props('pageSizes')).toEqual([20, 50, 100])
    expect(wrapper.get('[data-testid="repo-page-range"]').text()).toBe('Showing 1-20 of 25')

    pagination.vm.$emit('size-change', 50)
    await flushPromises()

    expect(listRepos).toHaveBeenLastCalledWith(expect.objectContaining({ page: 1, pageSize: 50 }))
    expect(router.currentRoute.value.query.page_size).toBe('50')
  })

  it('R03 withdraws the previous scope on 503 and retries the active selection', async () => {
    const { listRepos } = await import('@/api/repo')
    const { wrapper, router } = await mountRepoList(sampleRepos, '/repos?scope=org', { admin: true })
    expect(wrapper.text()).toContain('org/repo-a')
    vi.mocked(listRepos).mockRejectedValueOnce({ response: { status: 503, data: { message: 'Scope unavailable' } } })
    await router.push('/repos?scope=team')
    await flushPromises()
    expect(wrapper.get('[data-testid="repo-list-error"]').text()).toContain('Scope unavailable')
    expect(wrapper.find('[data-testid="repo-row"]').exists()).toBe(false)
    await wrapper.get('[data-testid="repo-list-retry"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('team/repo-c')
    expect(wrapper.text()).not.toContain('org/repo-a')
  })

  it.each(['same admin', 'other admin'])('R10 ignores creation from a departed scope on return as %s', async identity => {
    const api = await import('@/api/repo')
    let finish!: () => void
    vi.mocked(api.createRepoDirect).mockReturnValueOnce(new Promise(resolve => {
      finish = () => resolve({ data: { data: sampleRepos[0] } } as any)
    }))
    vi.mocked(api.getRepoInventory).mockResolvedValue({ data: { data: buildInventory(sampleRepos) } } as any)
    vi.mocked(api.listRepos).mockImplementation(async params => ({ data: { data: filterReposForParams(sampleRepos, params) } }) as any)
    const pinia = createPinia()
    const auth = useAuthStore(pinia)
    auth.user = { id: 1, username: 'alice', email: 'alice@example.com', role: 'admin', auth_source: 'sso' }
    const router = createRouter({ history: createMemoryHistory(), routes: [
      { path: '/repos', component: RepoListView },
      { path: '/work-items', component: WorkItemsView },
    ] })
    await router.push('/repos?scope=org')
    const wrapper = withTeleportedContent(mount(RouterView, {
      global: { plugins: [pinia, router], stubs: { AppLayout: { template: '<main><slot /></main>' } } },
    }))
    await flushPromises()
    await wrapper.findAll('button').find(button => button.text().includes('Add Repo'))!.trigger('click')
    await flushPromises()
    await wrapper.get('input[placeholder*="github.com"]').setValue('https://scm.example.com/org/new')
    await wrapper.findAll('button').find(button => button.text() === 'Add')!.trigger('click')
    expect(api.createRepoDirect).toHaveBeenCalledOnce()
    await router.push('/work-items')
    await flushPromises()
    expect(wrapper.findComponent(WorkItemsView).exists()).toBe(true)
    if (identity === 'other admin') {
      auth.token = 'fixture-second'
      auth.user = { id: 2, username: 'bob', email: 'bob@example.org', role: 'admin', auth_source: 'sso' }
    }
    await router.push('/repos?scope=team')
    await flushPromises()
    expect(wrapper.text()).toContain('team/repo-c')
    finish()
    await flushPromises()
    expect(router.currentRoute.value.query.scope).toBe('team')
    expect(wrapper.text()).toContain('team/repo-c')
    expect(wrapper.text()).not.toContain('org/repo-a')
    expect(api.listRepos).toHaveBeenCalledTimes(2)
  })

  it('X12 hides page one after page two fails in history, then recovers the requested page', async () => {
    const { listRepos } = await import('@/api/repo')
    const repos = Array.from({ length: 21 }, (_, index) => ({
      ...sampleRepos[0], id: index + 1, name: 'sample-' + index, full_name: 'org/sample-' + index,
    }))
    const { wrapper, router } = await mountRepoList(repos, '/repos?scope=org', { admin: true })
    expect(wrapper.findAll('[data-testid="repo-row"]')).toHaveLength(20)
    vi.mocked(listRepos).mockRejectedValueOnce({ response: { status: 503, data: { message: 'Page unavailable' } } })
    await router.push('/repos?scope=org&page=2')
    await flushPromises()
    expect(wrapper.text()).toContain('Page unavailable')
    expect(wrapper.find('[data-testid="repo-row"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Showing 21-21')
    await wrapper.get('[data-testid="repo-list-retry"]').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('[data-testid="repo-row"]')).toHaveLength(1)
    expect(wrapper.text()).toContain('org/sample-20')
    router.back()
    await flushPromises()
    expect(wrapper.findAll('[data-testid="repo-row"]')).toHaveLength(20)
  })

  it('reloads repository state when browser history restores an earlier query', async () => {
    const { listRepos } = await import('@/api/repo')
    const { router } = await mountRepoList(sampleRepos, '/repos?provider=scm_provider:1&scope=org')

    await router.push('/repos?provider=scm_provider:1&scope=org&binding=bound&page=2&page_size=50')
    await flushPromises()
    expect(listRepos).toHaveBeenLastCalledWith(expect.objectContaining({
      page: 2,
      pageSize: 50,
      scmProviderId: 1,
      scope: 'org',
      bindingState: 'bound',
    }))

    router.back()
    await flushPromises()
    expect(listRepos).toHaveBeenLastCalledWith(expect.objectContaining({
      page: 1,
      pageSize: 20,
      scmProviderId: 1,
      scope: 'org',
    }))
  })

  it('shows delete confirm and deletes repo', async () => {
    const { deleteRepo } = await import('@/api/repo')
    ;(deleteRepo as any).mockResolvedValue({ data: { data: null } })

    const { wrapper } = await mountRepoList(sampleRepos)
    const confirmation = wrapper.findAllComponents({ name: 'ElPopconfirm' })[0]

    expect(confirmation.exists()).toBe(true)
    confirmation.vm.$emit('confirm', new MouseEvent('click'))
    await flushPromises()

    expect(deleteRepo).toHaveBeenCalledWith(1)
  })

  it('submits a repository deletion only once while confirmation is in flight', async () => {
    const { deleteRepo } = await import('@/api/repo')
    let resolveDelete!: (value: unknown) => void
    ;(deleteRepo as any).mockImplementation(() => new Promise((resolve) => {
      resolveDelete = resolve
    }))

    const { wrapper } = await mountRepoList(sampleRepos)
    const confirmation = wrapper.findAllComponents({ name: 'ElPopconfirm' })[0]
    confirmation.vm.$emit('confirm', new MouseEvent('click'))
    confirmation.vm.$emit('confirm', new MouseEvent('click'))

    expect(deleteRepo).toHaveBeenCalledTimes(1)

    resolveDelete({ data: { data: null } })
    await flushPromises()
  })

  it('reports a rejected repository deletion and allows retry', async () => {
    const { deleteRepo } = await import('@/api/repo')
    ;(deleteRepo as any)
      .mockRejectedValueOnce({ response: { data: { message: 'Repository deletion was rejected' } } })
      .mockResolvedValueOnce({ data: { data: null } })

    const { wrapper } = await mountRepoList(sampleRepos)
    const confirmation = wrapper.findAllComponents({ name: 'ElPopconfirm' })[0]

    confirmation.vm.$emit('confirm', new MouseEvent('click'))
    await flushPromises()

    expect(messageError).toHaveBeenCalledWith('Repository deletion was rejected')
    const deleteButton = wrapper.findAll('button').find((button) => button.text() === 'Delete')!
    expect(deleteButton.attributes('disabled')).toBeUndefined()

    confirmation.vm.$emit('confirm', new MouseEvent('click'))
    await flushPromises()
    expect(deleteRepo).toHaveBeenCalledTimes(2)
  })

  it('does not navigate the repository row when delete is activated from the keyboard', async () => {
    const { wrapper, router } = await mountRepoList(sampleRepos)
    const row = wrapper.get('[data-testid="repo-row"]')
    const deleteButton = row.findAll('button').find((button) => button.text() === 'Delete')!

    await deleteButton.trigger('keydown', { key: 'Enter' })
    await flushPromises()

    expect(router.currentRoute.value.path).toBe('/repos')
  })

  it('cancels delete confirm', async () => {
    const { deleteRepo } = await import('@/api/repo')
    const { wrapper } = await mountRepoList(sampleRepos)
    const confirmation = wrapper.findAllComponents({ name: 'ElPopconfirm' })[0]

    confirmation.vm.$emit('cancel', new MouseEvent('click'))
    await wrapper.vm.$nextTick()

    expect(deleteRepo).not.toHaveBeenCalled()
    expect(wrapper.findAll('button').some((button) => button.text() === 'Delete')).toBe(true)
  })

  it.each(['invalid', 'https://scm.example.com/team'])('does not create the previous repository after replacing its URL with %s', async (url) => {
    const { createRepoDirect } = await import('@/api/repo')
    const { wrapper } = await mountRepoList([], '/repos', { admin: true })
    await wrapper.findAll('button').find(button => button.text().includes('Add Repo'))!.trigger('click')
    await flushPromises()
    const input = wrapper.get('input[placeholder*="github.com"]')
    await input.setValue('https://scm.example.com/team/old')
    expect(wrapper.find('[data-testid="repo-clone-url"]').exists()).toBe(true)
    await input.setValue(url)
    await wrapper.findAll('button').find(button => button.text() === 'Add')!.trigger('click')
    await flushPromises()
    expect(createRepoDirect).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="repo-clone-url"]').exists()).toBe(false)
  })

  it('submits the corrected repository only once before the next render', async () => {
    const { createRepoDirect } = await import('@/api/repo')
    const { wrapper } = await mountRepoList([], '/repos', { admin: true })
    await wrapper.findAll('button').find(button => button.text().includes('Add Repo'))!.trigger('click')
    await flushPromises()
    const input = wrapper.get('input[placeholder*="github.com"]')
    await input.setValue('invalid')
    await input.setValue('https://scm.example.com/team/correct')
    const add = wrapper.findAll('button').find(button => button.text() === 'Add')!.element as HTMLButtonElement
    add.click()
    add.click()
    await flushPromises()
    expect(createRepoDirect).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      full_name: 'team/correct', clone_url: 'https://scm.example.com/team/correct.git',
    }))
  })

  it('submits add repo form successfully', async () => {
    const { createRepoDirect, listRepos } = await import('@/api/repo')
    ;(createRepoDirect as any).mockResolvedValue({ data: { data: { id: 10, name: 'new-repo' } } })
    ;(listRepos as any).mockResolvedValue({ data: { data: { items: [], total: 0, page: 1, page_size: 20 } } })

    const { wrapper } = await mountRepoList()

    // Open dialog
    const addBtn = wrapper.findAll('button').find((b) => b.text().includes('Add Repo'))
    await addBtn!.trigger('click')
    await flushPromises()

    // Fill URL
    const repoUrlInput = wrapper.find('input[placeholder*="github.com"]')
    await repoUrlInput.setValue('https://github.com/myorg/myrepo')
    await repoUrlInput.trigger('input')
    await wrapper.vm.$nextTick()

    // Submit
    const submitBtn = wrapper.findAll('button').find((b) => b.text() === 'Add')
    await submitBtn!.trigger('click')
    await flushPromises()

    expect(createRepoDirect).toHaveBeenCalled()
  })

  it('handles add repo error', async () => {
    const { createRepoDirect } = await import('@/api/repo')
    ;(createRepoDirect as any).mockRejectedValue({
      response: { data: { message: 'Repo already exists' } },
    })

    const { wrapper } = await mountRepoList()

    // Open dialog
    const addBtn = wrapper.findAll('button').find((b) => b.text().includes('Add Repo'))
    await addBtn!.trigger('click')
    await flushPromises()

    // Fill URL
    const repoUrlInput = wrapper.find('input[placeholder*="github.com"]')
    await repoUrlInput.setValue('https://github.com/myorg/myrepo')
    await repoUrlInput.trigger('input')
    await wrapper.vm.$nextTick()

    // Submit
    const submitBtn = wrapper.findAll('button').find((b) => b.text() === 'Add')
    await submitBtn!.trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('Repo already exists')
  })

  it('switches clone protocol to SSH for GitHub', async () => {
    const { wrapper } = await mountRepoList()

    const addBtn = wrapper.findAll('button').find((b) => b.text().includes('Add Repo'))
    await addBtn!.trigger('click')
    await flushPromises()

    // Fill GitHub URL
    const repoUrlInput = wrapper.find('input[placeholder*="github.com"]')
    await repoUrlInput.setValue('https://github.com/myorg/myrepo')
    await repoUrlInput.trigger('input')
    await wrapper.vm.$nextTick()

    // Click SSH button
    await wrapper.get('.el-radio-button input[value="ssh"]').setValue()
    await wrapper.vm.$nextTick()

    // Clone URL should be SSH format
    const cloneUrlInput = wrapper.find('[data-testid="repo-clone-url"]')
    expect((cloneUrlInput.element as HTMLInputElement).value).toContain('git@github.com:myorg/myrepo.git')
  })

  it('uses an Element Plus clone protocol control', async () => {
    const { wrapper } = await mountRepoList()

    const addBtn = wrapper.findAll('button').find((button) => button.text().includes('Add Repo'))
    await addBtn!.trigger('click')
    await flushPromises()
    const repoUrlInput = wrapper.get('input[placeholder*="github.com"]')
    await repoUrlInput.setValue('https://github.com/myorg/myrepo')
    await repoUrlInput.trigger('input')

    expect(wrapper.find('.el-radio-group').exists()).toBe(true)
  })

  it('switches clone protocol to HTTP for GitHub', async () => {
    const { wrapper } = await mountRepoList()

    const addBtn = wrapper.findAll('button').find((b) => b.text().includes('Add Repo'))
    await addBtn!.trigger('click')
    await flushPromises()

    // Fill GitHub URL
    const repoUrlInput = wrapper.find('input[placeholder*="github.com"]')
    await repoUrlInput.setValue('https://github.com/myorg/myrepo')
    await repoUrlInput.trigger('input')
    await wrapper.vm.$nextTick()

    // Switch to SSH then back to HTTP
    await wrapper.get('.el-radio-button input[value="ssh"]').setValue()
    await wrapper.vm.$nextTick()

    await wrapper.get('.el-radio-button input[value="http"]').setValue()
    await wrapper.vm.$nextTick()

    const cloneUrlInput = wrapper.find('[data-testid="repo-clone-url"]')
    expect((cloneUrlInput.element as HTMLInputElement).value).toContain('https://github.com/myorg/myrepo.git')
  })

  it('switches clone protocol to SSH for Bitbucket', async () => {
    const { wrapper } = await mountRepoList()

    const addBtn = wrapper.findAll('button').find((b) => b.text().includes('Add Repo'))
    await addBtn!.trigger('click')
    await flushPromises()

    // Fill Bitbucket URL
    const repoUrlInput = wrapper.find('input[placeholder*="github.com"]')
    await repoUrlInput.setValue('https://bitbucket.example.com/projects/PROJ/repos/my-repo/browse')
    await repoUrlInput.trigger('input')
    await wrapper.vm.$nextTick()

    // Click SSH button
    await wrapper.get('.el-radio-button input[value="ssh"]').setValue()
    await wrapper.vm.$nextTick()

    const cloneUrlInput = wrapper.find('[data-testid="repo-clone-url"]')
    expect((cloneUrlInput.element as HTMLInputElement).value).toContain('ssh://git@')
  })

  it('updates SSH host for Bitbucket', async () => {
    const { wrapper } = await mountRepoList()

    const addBtn = wrapper.findAll('button').find((b) => b.text().includes('Add Repo'))
    await addBtn!.trigger('click')
    await flushPromises()

    // Fill Bitbucket URL
    const repoUrlInput = wrapper.find('input[placeholder*="github.com"]')
    await repoUrlInput.setValue('https://bitbucket.example.com/projects/PROJ/repos/my-repo/browse')
    await repoUrlInput.trigger('input')
    await wrapper.vm.$nextTick()

    // Switch to SSH
    await wrapper.get('.el-radio-button input[value="ssh"]').setValue()
    await wrapper.vm.$nextTick()

    // Fill SSH host
    const sshHostInput = wrapper.find('input[placeholder*="SSH host"]')
    await sshHostInput.setValue('git.example.com')
    await sshHostInput.trigger('input')
    await wrapper.vm.$nextTick()

    const cloneUrlInput = wrapper.find('[data-testid="repo-clone-url"]')
    expect((cloneUrlInput.element as HTMLInputElement).value).toContain('git@git.example.com')
  })

  it('handles Bitbucket HTTP clone URL', async () => {
    const { wrapper } = await mountRepoList()

    const addBtn = wrapper.findAll('button').find((b) => b.text().includes('Add Repo'))
    await addBtn!.trigger('click')
    await flushPromises()

    const repoUrlInput = wrapper.find('input[placeholder*="github.com"]')
    await repoUrlInput.setValue('https://bitbucket.example.com/projects/PROJ/repos/my-repo/browse')
    await repoUrlInput.trigger('input')
    await wrapper.vm.$nextTick()

    const cloneUrlInput = wrapper.find('[data-testid="repo-clone-url"]')
    expect((cloneUrlInput.element as HTMLInputElement).value).toContain('/scm/proj/my-repo.git')
  })

  it('clears form when URL is emptied', async () => {
    const { wrapper } = await mountRepoList()

    const addBtn = wrapper.findAll('button').find((b) => b.text().includes('Add Repo'))
    await addBtn!.trigger('click')
    await flushPromises()

    // Fill URL
    const repoUrlInput = wrapper.find('input[placeholder*="github.com"]')
    await repoUrlInput.setValue('https://github.com/myorg/myrepo')
    await repoUrlInput.trigger('input')
    await wrapper.vm.$nextTick()
    expect(wrapper.text()).toContain('myorg/myrepo')

    // Clear URL
    await repoUrlInput.setValue('')
    await repoUrlInput.trigger('input')
    await wrapper.vm.$nextTick()

    // Derived info should be gone
    expect(wrapper.text()).not.toContain('myorg/myrepo')
  })

  it('handles invalid URL gracefully', async () => {
    const { wrapper } = await mountRepoList()

    const addBtn = wrapper.findAll('button').find((b) => b.text().includes('Add Repo'))
    await addBtn!.trigger('click')
    await flushPromises()

    const repoUrlInput = wrapper.find('input[placeholder*="github.com"]')
    await repoUrlInput.setValue('not-a-valid-url')
    await repoUrlInput.trigger('input')
    await wrapper.vm.$nextTick()

    // Should not crash, no parsed info shown
    expect(wrapper.find('[data-testid="repo-clone-url"]').exists()).toBe(false)
  })

  it.each(['automatic', 'explicit'])('X17 updates the %s provider selection when the repository URL changes', async mode => {
    const { createRepoDirect } = await import('@/api/repo')
    const { listProviders } = await import('@/api/scmProvider')
    vi.mocked(listProviders).mockResolvedValueOnce({ data: { data: [
      { id: 3, name: 'Source A', type: 'github', base_url: 'https://a.example.com' },
      { id: 4, name: 'Source B', type: 'github', base_url: 'https://b.example.com' },
    ] } } as any)
    vi.mocked(createRepoDirect).mockResolvedValueOnce({ data: { data: {} } } as any)
    const { wrapper } = await mountRepoList([], '/repos', { admin: true })
    await wrapper.findAll('button').find(b => b.text() === 'Add Repo')!.trigger('click')
    await flushPromises()
    const input = wrapper.get('input[placeholder*="github.com"]')
    await input.setValue('https://b.example.com/org/first')
    expect(wrapper.get('[data-testid="repo-provider-select"]').text()).toContain('Source B')
    if (mode === 'explicit') {
      const select = wrapper.findAllComponents({ name: 'ElSelect' }).find(s => s.attributes('data-testid') === 'repo-provider-select')!
      select.vm.$emit('update:modelValue', 3)
      select.vm.$emit('change', 3)
      await wrapper.vm.$nextTick()
    }
    await input.setValue('https://c.example.com/org/second')
    await wrapper.findAll('button').find(b => b.text() === 'Add')!.trigger('click')
    await flushPromises()
    expect(createRepoDirect).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      scm_provider_id: mode === 'explicit' ? 3 : 0, full_name: 'org/second',
    }))
  })

  it.each(['success', 'failure'])('X18 isolates a reopened add form from a late %s', async outcome => {
    const { createRepoDirect } = await import('@/api/repo')
    let finish!: () => void
    vi.mocked(createRepoDirect).mockReset().mockReturnValueOnce(new Promise((resolve, reject) => {
      finish = () => outcome === 'success' ? resolve({ data: { data: {} } } as any)
        : reject({ response: { data: { message: 'Old create failed' } } })
    })).mockResolvedValueOnce({ data: { data: {} } } as any)
    const { wrapper } = await mountRepoList([], '/repos', { admin: true })
    const click = async (label: string) => {
      await wrapper.findAll('button').find(b => b.text() === label)!.trigger('click')
      await flushPromises()
    }
    const input = () => wrapper.get('input[placeholder*="github.com"]')
    await click('Add Repo')
    await input().setValue('https://a.example.com/org/first')
    await click('Add')
    await click('Cancel')
    await click('Add Repo')
    await input().setValue('https://b.example.com/org/second')
    finish()
    await flushPromises()
    expect(wrapper.getComponent(ElDialog).props('modelValue')).toBe(true)
    expect((input().element as HTMLInputElement).value).toBe('https://b.example.com/org/second')
    expect(wrapper.text()).not.toContain('Old create failed')
    await click('Add')
    expect(createRepoDirect).toHaveBeenCalledTimes(2)
    expect(createRepoDirect).toHaveBeenLastCalledWith(expect.objectContaining({ full_name: 'org/second' }))
  })

  it('auto-selects provider matching URL origin', async () => {
    const { listProviders } = await import('@/api/scmProvider')
    ;(listProviders as any).mockResolvedValue({
      data: {
        data: [
          { id: 1, name: 'GitHub', type: 'github', base_url: 'https://api.github.com', status: 'active' },
          { id: 2, name: 'BB', type: 'bitbucket_server', base_url: 'https://bitbucket.example.com', status: 'active' },
        ],
      },
    })

    const { wrapper } = await mountRepoList()

    const addBtn = wrapper.findAll('button').find((b) => b.text().includes('Add Repo'))
    await addBtn!.trigger('click')
    await flushPromises()

    // Fill Bitbucket URL - should auto-select BB provider
    const repoUrlInput = wrapper.find('input[placeholder*="github.com"]')
    await repoUrlInput.setValue('https://bitbucket.example.com/projects/PROJ/repos/my-repo/browse')
    await repoUrlInput.trigger('input')
    await wrapper.vm.$nextTick()

    expect(wrapper.get('[data-testid="repo-provider-select"]').text()).toContain('BB')
  })

  it('handles listProviders error when opening add dialog', async () => {
    const { listProviders } = await import('@/api/scmProvider')
    ;(listProviders as any).mockRejectedValue(new Error('network error'))

    const { wrapper } = await mountRepoList()

    const addBtn = wrapper.findAll('button').find((b) => b.text().includes('Add Repo'))
    await addBtn!.trigger('click')
    await flushPromises()

    // Dialog should still open
    expect(wrapper.text()).toContain('Add Repository')
    expect(wrapper.text()).toContain('No code platforms found')
  })

  it('renders repo rows without the retired last scan column', async () => {
    const { wrapper } = await mountRepoList(sampleRepos)

    expect(wrapper.text()).not.toContain('Last Scan')
    expect(wrapper.text()).toContain('repo-a')
    expect(wrapper.text()).toContain('repo-b')
  })

  it('handles URL that does not match any pattern', async () => {
    const { wrapper } = await mountRepoList()

    const addBtn = wrapper.findAll('button').find((b) => b.text().includes('Add Repo'))
    await addBtn!.trigger('click')
    await flushPromises()

    const repoUrlInput = wrapper.find('input[placeholder*="github.com"]')
    await repoUrlInput.setValue('https://example.com/some/random/path')
    await repoUrlInput.trigger('input')
    await wrapper.vm.$nextTick()

    // No parsed info should be shown
    expect(wrapper.find('[data-testid="repo-clone-url"]').exists()).toBe(false)
  })

  it('handles providers returned as array directly', async () => {
    const { listProviders } = await import('@/api/scmProvider')
    ;(listProviders as any).mockResolvedValue({
      data: { data: [{ id: 1, name: 'GitHub', type: 'github', base_url: 'https://api.github.com', status: 'active' }] },
    })

    const { wrapper } = await mountRepoList()

    const addBtn = wrapper.findAll('button').find((b) => b.text().includes('Add Repo'))
    await addBtn!.trigger('click')
    await flushPromises()

    // Should have the provider in the select
    expect(wrapper.text()).not.toContain('No code platforms found')
  })
})
