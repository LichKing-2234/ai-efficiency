import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'
import AppSidebar from '@/components/AppSidebar.vue'
import { setLocale } from '@/i18n'
import { useAuthStore } from '@/stores/auth'
import { useWorkItemsStore } from '@/stores/workItems'
import { getRepresentativeRelayNavigation } from '@/api/representativeRelayAccounts'

vi.mock('@/api/auth', () => ({
  login: vi.fn(),
  getMe: vi.fn(),
  devLogin: vi.fn(),
}))

vi.mock('@/api/workItems', () => ({
  getWorkItemCounts: vi.fn(),
}))

vi.mock('@/api/representativeRelayAccounts', () => ({
  getRepresentativeRelayNavigation: vi.fn(),
}))

function createTestRouter(initialPath = '/') {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: { template: '<div>Dashboard</div>' } },
      { path: '/work-items', component: { template: '<div>Work Items</div>' } },
      { path: '/repos', component: { template: '<div>Repos</div>' } },
      { path: '/user', component: { template: '<div>User</div>' } },
      { path: '/usage', component: { template: '<div>Usage</div>' } },
      { path: '/usage/team', component: { template: '<div>Team Usage</div>' } },
      { path: '/relay-accounts', component: { template: '<div>Relay Accounts</div>' } },
      { path: '/relay-planning', component: { template: '<div>Relay Planning</div>' } },
      { path: '/sessions', component: { template: '<div>Sessions</div>' } },
      { path: '/admin/users', component: { template: '<div>Admin Users</div>' } },
      { path: '/admin/directory/offboarding', component: { template: '<div>Offboarding</div>' } },
      { path: '/admin/relay-planning', component: { template: '<div>Relay Planning</div>' } },
      { path: '/admin/ops-monitoring', component: { template: '<div>Ops Monitoring</div>' } },
      { path: '/admin/relay-accounts', component: { template: '<div>Relay Accounts</div>' } },
      { path: '/settings', component: { template: '<div>Settings</div>' } },
      { path: '/login', component: { template: '<div>Login</div>' } },
    ],
  })
  return router
}

describe('AppSidebar', () => {
  beforeEach(async () => {
    setActivePinia(createPinia())
    setLocale('en-US')
    vi.clearAllMocks()
    vi.mocked(getRepresentativeRelayNavigation).mockResolvedValue({ has_groups: false })
    const api = await import('@/api/workItems') as any
    api.getWorkItemCounts.mockResolvedValue({
      data: {
        data: {
          quota_reset_approval_count: 0,
          quota_reset_admin_count: 0,
          ai_access_setup_count: 0,
          offboarding_count: 0,
          total_count: 0,
        },
      },
    })
  })

  it.each([false, true])('opens the receipt view without a Relay assignment and hides the link after resolution (mobile: %s)', async (mobile) => {
    const router = createTestRouter()
    await router.push('/usage')
    await router.isReady()
    const pinia = createPinia()
    useAuthStore(pinia).user = { id: 2, username: 'alice', email: 'alice@example.com', role: 'user', auth_source: 'ldap' }
    vi.mocked(getRepresentativeRelayNavigation).mockResolvedValueOnce({ has_groups: false, has_pending_operations: true })
    const wrapper = mount(AppSidebar, { props: { mobile }, global: { plugins: [pinia, router] } })
    try {
      await flushPromises()
      const link = wrapper.get('a[href="/relay-accounts"]')
      expect(link.text()).toContain('Check account pool results')
      expect(wrapper.find('a[href="/relay-planning"]').exists()).toBe(false)
      await link.trigger('click')
      await flushPromises()
      expect(router.currentRoute.value.path).toBe('/relay-accounts')

      await wrapper.setProps({ representativeRelayNavigation: { actorId: 2, has_groups: false, has_pending_operations: false } })
      expect(wrapper.find('a[href="/relay-accounts"]').exists()).toBe(false)
      expect(getRepresentativeRelayNavigation).toHaveBeenCalledTimes(1)
    } finally {
      wrapper.unmount()
    }
  })

  it('discards a pending navigation response and a page hint from a previous user', async () => {
    const router = createTestRouter()
    await router.push('/usage')
    await router.isReady()
    const pinia = createPinia()
    const auth = useAuthStore(pinia)
    auth.user = { id: 2, username: 'alice', email: 'alice@example.com', role: 'user', auth_source: 'ldap' }
    let respond!: (value: { has_groups: boolean; has_pending_operations: boolean }) => void
    vi.mocked(getRepresentativeRelayNavigation).mockReturnValueOnce(new Promise((resolve) => { respond = resolve }))
    const wrapper = mount(AppSidebar, {
      props: { representativeRelayNavigation: { actorId: 2, has_groups: false, has_pending_operations: true } },
      global: { plugins: [pinia, router] },
    })
    try {
      expect(wrapper.get('a[href="/relay-accounts"]').text()).toContain('Check account pool results')
      auth.user = { id: 3, username: 'bob', email: 'bob@example.org', role: 'user', auth_source: 'ldap' }
      respond({ has_groups: true, has_pending_operations: true })
      await flushPromises()
      expect(wrapper.find('a[href="/relay-accounts"]').exists()).toBe(false)
      expect(wrapper.find('a[href="/relay-planning"]').exists()).toBe(false)
    } finally {
      wrapper.unmount()
    }
  })

  it('renders app title', async () => {
    const router = createTestRouter()
    await router.push('/')
    await router.isReady()

    const wrapper = mount(AppSidebar, {
      global: { plugins: [createPinia(), router] },
    })

    expect(wrapper.text()).toContain('AI Efficiency')
  })

  it('uses semantic route navigation with Element Plus actions and badges', async () => {
    const api = await import('@/api/workItems') as any
    api.getWorkItemCounts.mockResolvedValueOnce({
      data: {
        data: {
          quota_reset_approval_count: 2,
          quota_reset_admin_count: 0,
          ai_access_setup_count: 0,
          offboarding_count: 0,
          total_count: 2,
        },
      },
    })
    const router = createTestRouter()
    await router.push('/')
    await router.isReady()
    const pinia = createPinia()
    useAuthStore(pinia).user = { id: 2, username: 'alice', email: 'alice@example.com', role: 'user', auth_source: 'ldap' }

    const wrapper = mount(AppSidebar, {
      global: { plugins: [pinia, router] },
    })
    await flushPromises()

    expect(wrapper.find('nav').exists()).toBe(true)
    expect(wrapper.get('.h-14 button').classes()).toContain('el-button')
    const badge = wrapper.getComponent({ name: 'ElBadge' })
    expect(badge.props('badgeStyle')).toEqual({ position: 'static', transform: 'none' })
  })

  it.each([false, true])('keeps Work Items navigation without showing an unconfirmed identity count (mobile: %s)', async (mobile) => {
    const api = await import('@/api/workItems') as any
    api.getWorkItemCounts.mockResolvedValueOnce({ data: { data: { quota_reset_admin_count: 3, total_count: 3 } } })
    const router = createTestRouter()
    await router.push('/work-items')
    await router.isReady()
    const pinia = createPinia()
    const auth = useAuthStore(pinia)
    auth.token = 'sidebar-test-admin'
    const wrapper = mount(AppSidebar, { props: { mobile }, global: { plugins: [pinia, router] } })
    const badge = '[data-testid="sidebar-work-items-badge"]'
    await flushPromises()

    expect(wrapper.get('nav a[href="/work-items"]').text()).toContain('Work Items')
    expect(wrapper.find(badge).exists()).toBe(false)

    auth.user = { id: 1, username: 'admin', email: 'admin@example.com', role: 'admin', auth_source: 'ldap' }
    await flushPromises()
    expect(wrapper.get(badge).text()).toBe('3')

    auth.token = 'sidebar-test-member'
    await flushPromises()
    expect(wrapper.find(badge).exists()).toBe(false)
    expect(wrapper.find('nav a[href="/admin/users"]').exists()).toBe(false)

    api.getWorkItemCounts.mockResolvedValueOnce({ data: { data: { quota_reset_approval_count: 1, total_count: 1 } } })
    auth.user = { id: 2, username: 'member', email: 'member@example.com', role: 'user', auth_source: 'ldap' }
    await useWorkItemsStore(pinia).loadCounts()
    await flushPromises()
    expect(wrapper.get(badge).text()).toBe('1')
    auth.logout()
    wrapper.unmount()
  })

  it('places the language toggle in the sidebar header, away from the account footer', async () => {
    const router = createTestRouter()
    await router.push('/')
    await router.isReady()

    const wrapper = mount(AppSidebar, {
      global: { plugins: [createPinia(), router] },
    })

    const header = wrapper.get('.h-14')
    const footer = wrapper.get('div.border-t.p-4')

    expect(header.find('button').exists()).toBe(true)
    expect(footer.find('button[title="Logout"]').exists()).toBe(true)
    expect(footer.find(':scope > div > div').exists()).toBe(true)
  })

  it('omits the desktop brand controls from the mobile navigation surface', async () => {
    const router = createTestRouter()
    await router.push('/')
    await router.isReady()

    const wrapper = mount(AppSidebar, {
      props: { mobile: true },
      global: { plugins: [createPinia(), router] },
    })

    expect(wrapper.find('.h-14').exists()).toBe(false)
    expect(wrapper.findAll('button')).toHaveLength(1)
    expect(wrapper.text()).not.toContain('AI Efficiency')
  })

  it('renders mobile navigation as a compact light surface', async () => {
    const router = createTestRouter()
    await router.push('/usage')
    await router.isReady()

    const wrapper = mount(AppSidebar, {
      props: { mobile: true },
      global: { plugins: [createPinia(), router] },
    })

    const sidebar = wrapper.get('aside')
    expect(sidebar.classes()).toContain('w-full')
    expect(sidebar.classes()).toContain('bg-white')
    expect(sidebar.classes()).toContain('text-slate-700')
    expect(sidebar.classes()).not.toContain('bg-gray-900')

    expect(wrapper.find('a[href^="/activity"]').exists()).toBe(false)
    const navigation = wrapper.get('nav')
    expect(navigation.classes()).toContain('flex-none')
    expect(navigation.classes()).not.toContain('flex-1')

    const activeLink = wrapper.get('a[href="/usage"]')
    expect(activeLink.classes()).toContain('min-h-11')
    expect(activeLink.classes()).toContain('bg-blue-50')
    expect(activeLink.classes()).toContain('text-blue-700')

    expect(wrapper.get('div.border-t.p-4').classes()).toContain('border-slate-200')
  })

  it.each([false, true])('uses the Usage Center heading in Chinese navigation (mobile: %s)', async (mobile) => {
    await setLocale('zh-CN')
    const router = createTestRouter()
    await router.push('/usage')
    await router.isReady()
    const wrapper = mount(AppSidebar, { props: { mobile }, global: { plugins: [createPinia(), router] } })

    expect(wrapper.get('nav a[href="/usage"]').text()).toBe('AI 用量中心')
    wrapper.unmount()
  })

  it('renders friendly navigation links for regular users', async () => {
    const router = createTestRouter()
    await router.push('/')
    await router.isReady()

    const wrapper = mount(AppSidebar, {
      global: { plugins: [createPinia(), router] },
    })

    const links = wrapper.findAll('a')
    const linkTexts = links.map((l) => l.text())

    expect(linkTexts).toContain('AI Usage Center')
    expect(linkTexts).toContain('Work Items')
    expect(linkTexts).not.toContain('AI Coding Activity')
    expect(linkTexts).not.toContain('Usage Records')
    expect(linkTexts).not.toContain('Code Repositories')
    expect(linkTexts).toContain('AI Setup & Configuration')
    expect(linkTexts).not.toContain('Team Usage')
    expect(linkTexts).not.toContain('My Usage')
    expect(links.map((l) => l.attributes('href'))).toContain('/usage')
    expect(links.map((l) => l.attributes('href'))).toContain('/work-items')
    expect(links.map((l) => l.attributes('href'))).not.toContain('/activity')
    expect(links.map((l) => l.attributes('href'))).not.toContain('/events')
    expect(links.map((l) => l.attributes('href'))).not.toContain('/user/usage')
    expect(links.map((l) => l.attributes('href'))).not.toContain('/team-usage')
    expect(links.map((l) => l.attributes('href'))).not.toContain('/usage/team')
    const setupIndex = links.findIndex((link) => link.attributes('href') === '/user')
    const workItemsIndex = links.findIndex((link) => link.attributes('href') === '/work-items')
    expect(setupIndex).toBeGreaterThanOrEqual(0)
    expect(workItemsIndex).toBeGreaterThan(setupIndex)
    expect(wrapper.text()).toContain('My Work')
    expect(wrapper.text()).not.toContain('Code & PR')
    expect(wrapper.text()).not.toContain('Administration')
    expect(linkTexts).not.toContain('Sessions')
    expect(linkTexts).not.toContain('Admin Console')
  })

  it('shows the Work Items badge when there is pending work', async () => {
    const api = await import('@/api/workItems') as any
    api.getWorkItemCounts.mockResolvedValueOnce({
      data: {
        data: {
          quota_reset_approval_count: 2,
          quota_reset_admin_count: 0,
          ai_access_setup_count: 0,
          offboarding_count: 0,
          total_count: 2,
        },
      },
    })
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createTestRouter()
    await router.push('/')
    await router.isReady()
    const { useAuthStore } = await import('@/stores/auth')
    const auth = useAuthStore(pinia)
    auth.user = { id: 2, username: 'alice', email: 'alice@example.com', role: 'user', auth_source: 'ldap' }

    const wrapper = mount(AppSidebar, {
      global: { plugins: [pinia, router] },
    })
    await flushPromises()

    const badge = wrapper.get('[data-testid="sidebar-work-items-badge"]')
    expect(badge.text()).toBe('2')
  })

  it('hides the Work Items badge when the total is zero', async () => {
    const router = createTestRouter()
    await router.push('/')
    await router.isReady()

    const wrapper = mount(AppSidebar, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="sidebar-work-items-badge"]').exists()).toBe(false)
  })

  it('renders Admin Console link for admin users', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)

    const router = createTestRouter()
    await router.push('/')
    await router.isReady()

    const { useAuthStore } = await import('@/stores/auth')
    const auth = useAuthStore(pinia)
    auth.user = { id: 1, username: 'admin', email: 'admin@example.com', role: 'admin', auth_source: 'sso' }

    const wrapper = mount(AppSidebar, {
      global: { plugins: [pinia, router] },
    })

    const links = wrapper.findAll('a')
    const linkTexts = links.map((l) => l.text())
    expect(linkTexts).toContain('Admin Console')
  })

  it('renders Users & Access link for admin users', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)

    const router = createTestRouter()
    await router.push('/')
    await router.isReady()

    const { useAuthStore } = await import('@/stores/auth')
    const auth = useAuthStore(pinia)
    auth.user = { id: 1, username: 'admin', email: 'admin@example.com', role: 'admin', auth_source: 'relay_sso' }

    const wrapper = mount(AppSidebar, {
      global: { plugins: [pinia, router] },
    })

    const linkTexts = wrapper.findAll('a').map((l) => l.text())
    expect(wrapper.text()).toContain('Administration')
    expect(linkTexts).toContain('Users & Access')
  })

  it('renders maintenance links for admin users', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)

    const router = createTestRouter()
    await router.push('/')
    await router.isReady()

    const { useAuthStore } = await import('@/stores/auth')
    const auth = useAuthStore(pinia)
    auth.user = { id: 1, username: 'admin', email: 'admin@example.com', role: 'admin', auth_source: 'relay_sso' }

    const wrapper = mount(AppSidebar, {
      global: { plugins: [pinia, router] },
    })

    const links = wrapper.findAll('a')
    const offboardingLink = links.find((l) => l.text() === 'Offboarding Review')
    const relayPlanningLink = links.find((l) => l.text() === 'Relay Planning')
    const opsMonitoringLink = links.find((l) => l.text() === 'Relay Monitoring')
    expect(offboardingLink?.attributes('href')).toBe('/admin/directory/offboarding')
    expect(relayPlanningLink?.attributes('href')).toBe('/admin/relay-planning')
    expect(opsMonitoringLink?.attributes('href')).toBe('/admin/ops-monitoring')
  })

  it('hides Users & Access link for regular users', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)

    const router = createTestRouter()
    await router.push('/')
    await router.isReady()

    const { useAuthStore } = await import('@/stores/auth')
    const auth = useAuthStore(pinia)
    auth.user = { id: 2, username: 'alice', email: 'alice@example.com', role: 'user', auth_source: 'ldap' }

    const wrapper = mount(AppSidebar, {
      global: { plugins: [pinia, router] },
    })

    const linkTexts = wrapper.findAll('a').map((l) => l.text())
    expect(linkTexts).not.toContain('Users & Access')
    expect(linkTexts).not.toContain('Offboarding Review')
    expect(linkTexts).not.toContain('Relay Planning')
  })

  it('applies active class to current route link', async () => {
    const router = createTestRouter()
    await router.push('/repos')
    await router.isReady()

    const pinia = createPinia()
    const auth = useAuthStore(pinia)
    auth.user = { id: 1, username: 'admin', email: 'admin@example.com', role: 'admin', auth_source: 'sso' }
    const wrapper = mount(AppSidebar, {
      global: { plugins: [pinia, router] },
    })

    const reposLink = wrapper.findAll('a').find((a) => a.text() === 'Code Repositories')
    expect(reposLink).toBeTruthy()
    expect(reposLink!.classes()).toContain('bg-gray-800')
  })

  it('does not apply active class to non-current route links', async () => {
    const router = createTestRouter()
    await router.push('/repos')
    await router.isReady()

    const wrapper = mount(AppSidebar, {
      global: { plugins: [createPinia(), router] },
    })

    const dashboardLink = wrapper.findAll('a').find((a) => a.text() === 'AI Usage Center')
    expect(dashboardLink).toBeTruthy()
    expect(dashboardLink!.classes()).not.toContain('bg-gray-800')
  })

  it('keeps AI Usage Center active for nested usage routes', async () => {
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(AppSidebar, {
      global: { plugins: [createPinia(), router] },
    })

    const usageLink = wrapper.findAll('a').find((a) => a.text() === 'AI Usage Center')
    expect(usageLink).toBeTruthy()
    expect(usageLink!.classes()).toContain('bg-gray-800')
  })

  it('renders logout button', async () => {
    const router = createTestRouter()
    await router.push('/')
    await router.isReady()

    const wrapper = mount(AppSidebar, {
      global: { plugins: [createPinia(), router] },
    })

    const logoutBtn = wrapper.find('button[title="Logout"]')
    expect(logoutBtn.exists()).toBe(true)
  })

  it('displays only the username in the compact account summary', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)

    const router = createTestRouter()
    await router.push('/')
    await router.isReady()

    const { useAuthStore } = await import('@/stores/auth')
    const auth = useAuthStore(pinia)
    auth.user = { id: 1, username: 'testuser', email: 'test@example.com', role: 'admin', auth_source: 'sso' }

    const wrapper = mount(AppSidebar, {
      global: { plugins: [pinia, router] },
    })

    expect(wrapper.get('.min-w-0.flex-1.px-1.py-1.text-sm').text()).toBe('testuser')
  })

  it('truncates long account identity text in the footer', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)

    const router = createTestRouter()
    await router.push('/')
    await router.isReady()

    const { useAuthStore } = await import('@/stores/auth')
    const auth = useAuthStore(pinia)
    auth.user = {
      id: 1,
      username: 'very-long-admin-account@example.com',
      email: 'alice@example.com',
      role: 'admin',
      auth_source: 'sso',
    }

    const wrapper = mount(AppSidebar, {
      global: { plugins: [pinia, router] },
    })

    const accountLines = wrapper.get('.min-w-0.flex-1.px-1.py-1.text-sm').findAll('p')
    expect(accountLines).toHaveLength(1)
    expect(accountLines[0].classes()).toContain('truncate')
    expect(accountLines[0].attributes('title')).toBe('very-long-admin-account@example.com')
  })

  it('keeps the footer account identity separate from setup navigation', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)

    const router = createTestRouter()
    await router.push('/')
    await router.isReady()

    const { useAuthStore } = await import('@/stores/auth')
    const auth = useAuthStore(pinia)
    auth.user = { id: 1, username: 'testuser', email: 'test@example.com', role: 'user', auth_source: 'sso' }

    const wrapper = mount(AppSidebar, {
      global: { plugins: [pinia, router] },
    })

    const setupLinks = wrapper.findAll('a').filter((link) => link.text() === 'AI Setup & Configuration')
    expect(setupLinks).toHaveLength(1)
    expect(setupLinks[0].attributes('href')).toBe('/user')

    expect(wrapper.find('[data-testid="sidebar-account-link"]').exists()).toBe(false)
    const accountSummary = wrapper.get('.min-w-0.flex-1.px-1.py-1.text-sm')
    expect(accountSummary.element.tagName).toBe('DIV')
    expect(accountSummary.attributes('href')).toBeUndefined()
    expect(accountSummary.text()).toBe('testuser')

    await accountSummary.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/')
  })

  // --- New tests for uncovered lines (handleLogout) ---

  it('logout clears auth and redirects to /login', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)

    const router = createTestRouter()
    await router.push('/')
    await router.isReady()

    const { useAuthStore } = await import('@/stores/auth')
    const auth = useAuthStore(pinia)
    auth.user = { id: 1, username: 'testuser', email: 'test@example.com', role: 'admin', auth_source: 'sso' }
    auth.token = 'some-token'

    const wrapper = mount(AppSidebar, {
      global: { plugins: [pinia, router] },
    })

    const logoutBtn = wrapper.find('button[title="Logout"]')
    await logoutBtn.trigger('click')
    await flushPromises()

    expect(auth.token).toBeNull()
    expect(auth.user).toBeNull()
    expect(router.currentRoute.value.path).toBe('/login')
  })

  it('displays default User when no user is set', async () => {
    const router = createTestRouter()
    await router.push('/')
    await router.isReady()

    const wrapper = mount(AppSidebar, {
      global: { plugins: [createPinia(), router] },
    })

    expect(wrapper.text()).toContain('User')
  })

  it('applies active class to Admin Console when on settings route', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)

    const router = createTestRouter()
    await router.push('/settings')
    await router.isReady()

    const { useAuthStore } = await import('@/stores/auth')
    const auth = useAuthStore(pinia)
    auth.user = { id: 1, username: 'admin', email: 'admin@example.com', role: 'admin', auth_source: 'sso' }

    const wrapper = mount(AppSidebar, {
      global: { plugins: [pinia, router] },
    })

    const settingsLink = wrapper.findAll('a').find((a) => a.text() === 'Admin Console')
    expect(settingsLink).toBeTruthy()
    expect(settingsLink!.classes()).toContain('bg-gray-800')
  })

  it('groups the Relay account surfaces under one heading', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)

    const router = createTestRouter()
    await router.push('/')
    await router.isReady()

    const { useAuthStore } = await import('@/stores/auth')
    const auth = useAuthStore(pinia)
    auth.user = { id: 1, username: 'admin', email: 'admin@example.com', role: 'admin', auth_source: 'relay_sso' }

    const wrapper = mount(AppSidebar, {
      global: { plugins: [pinia, router] },
    })

    const heading = wrapper.get('[data-testid="nav-relay-account-management"]')
    expect(heading.text()).toBe('Relay Management')

    const following = Array.from((wrapper.element as HTMLElement).querySelectorAll('a')).filter(
      (link) => heading.element.compareDocumentPosition(link) & Node.DOCUMENT_POSITION_FOLLOWING,
    )
    expect(following.map((link) => link.textContent?.trim())).toEqual([
      'Relay Planning',
      'Relay Monitoring',
      'Relay Accounts',
    ])
    expect(following.map((link) => link.getAttribute('href'))).toEqual([
      '/admin/relay-planning',
      '/admin/ops-monitoring',
      '/admin/relay-accounts',
    ])

    setLocale('zh-CN')
    await flushPromises()
    expect(heading.text()).toBe('Relay 管理')
    expect(following.map((link) => link.textContent?.trim())).toEqual([
      'Relay 分组规划',
      'Relay 监控',
      'Relay 账号',
    ])
  })

  it('switches navigation labels to Chinese for review', async () => {
    const router = createTestRouter()
    await router.push('/')
    await router.isReady()

    const wrapper = mount(AppSidebar, {
      global: { plugins: [createPinia(), router] },
    })

    await wrapper.get('.h-14 button').trigger('click')

    const linkTexts = wrapper.findAll('a').map((l) => l.text())
    expect(wrapper.text()).toContain('我的工作')
    expect(wrapper.text()).not.toContain('代码与 PR')
    expect(linkTexts).toContain('AI 用量中心')
    expect(linkTexts).toContain('AI 接入与配置')
    expect(linkTexts).not.toContain('我的用量')
    expect(linkTexts).not.toContain('AI 开发动态')
    expect(linkTexts).not.toContain('使用记录')
    expect(linkTexts).not.toContain('团队用量')
    expect(linkTexts).not.toContain('代码仓库')
  })
})
