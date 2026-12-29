import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, disposePinia, setActivePinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'
import WorkItemsView from '@/views/WorkItemsView.vue'
import { useAuthStore } from '@/stores/auth'
import { useWorkItemsStore } from '@/stores/workItems'
import { getMe } from '@/api/auth'
import { getWorkItemCounts } from '@/api/workItems'
import { clearBrowserSession } from '@/auth/browserSession'
import { setLocale } from '@/i18n'
import { installAuthNavigationGuards } from '@/router/authGuard'

vi.mock('@/api/auth', () => ({
  login: vi.fn(),
  getMe: vi.fn(),
  devLogin: vi.fn(),
}))

vi.mock('@/api/workItems', () => ({
  getWorkItemCounts: vi.fn(),
}))

function createTestRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/work-items', component: WorkItemsView },
      { path: '/usage/quota-reset', component: { template: '<div>Quota Reset</div>' } },
      { path: '/user', component: { template: '<div>User Setup</div>' } },
      { path: '/admin/directory/offboarding', component: { template: '<div>Offboarding</div>' } },
    ],
  })
}

const cleanups: Array<() => void> = []

async function mountWorkItemsView(role: 'user' | 'admin' = 'user', hydrate = false) {
  const pinia = createPinia()
  setActivePinia(pinia)
  const auth = useAuthStore(pinia)
  const router = createTestRouter()
  const disposeGuard = hydrate ? installAuthNavigationGuards(router) : undefined
  if (hydrate) {
    auth.token = 'test-access-token'
  } else {
    auth.user = { id: role === 'admin' ? 1 : 2, username: role, email: `${role}@example.com`, role, auth_source: 'ldap' }
  }
  await router.push('/work-items')
  await router.isReady()
  const wrapper = mount(WorkItemsView, {
    global: { plugins: [pinia, router] },
  })
  cleanups.push(() => {
    wrapper.unmount()
    disposeGuard?.()
    disposePinia(pinia)
  })
  await flushPromises()
  return wrapper
}

afterEach(() => {
  for (const cleanup of cleanups.splice(0)) cleanup()
  clearBrowserSession()
})

beforeEach(async () => {
  setLocale('en-US')
  vi.clearAllMocks()
  const api = await import('@/api/workItems') as any
  api.getWorkItemCounts.mockResolvedValue({
    data: {
      data: {
        quota_reset_approval_count: 2,
        quota_reset_admin_count: 5,
        ai_access_setup_count: 0,
        offboarding_count: 3,
        total_count: 8,
      },
    },
  })
})

const adminProfile = { data: { data: {
  id: 1, username: 'admin', email: 'admin@example.com', role: 'admin', auth_source: 'ldap',
} } } as Awaited<ReturnType<typeof getMe>>

function onlyAdminApprovals(count: number) {
  return { data: { data: {
    quota_reset_approval_count: 0,
    quota_reset_admin_count: count,
    ai_access_setup_count: 0,
    offboarding_count: 0,
    total_count: count,
  } } } as Awaited<ReturnType<typeof getWorkItemCounts>>
}

describe('WorkItemsView', () => {
  it('keeps the role-specific list and badge pending when counts beat the profile on reload', async () => {
    let resolveProfile!: (response: Awaited<ReturnType<typeof getMe>>) => void
    vi.mocked(getMe).mockReturnValueOnce(new Promise((resolve) => { resolveProfile = resolve }))
    vi.mocked(getWorkItemCounts).mockResolvedValueOnce(onlyAdminApprovals(3))
    const wrapper = await mountWorkItemsView('admin', true)

    expect(wrapper.find('.el-empty').exists()).toBe(false)
    expect(wrapper.find('main a[href^="/usage/quota-reset"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="sidebar-work-items-badge"]').exists()).toBe(false)
    expect(wrapper.find('.el-skeleton').exists()).toBe(true)

    resolveProfile(adminProfile)
    await flushPromises()

    expect(wrapper.get('main a[href="/usage/quota-reset?queue=admin"]').text()).toContain('3')
    expect(wrapper.find('[data-testid="sidebar-work-items-badge"]').exists()).toBe(true)
    expect(getMe).toHaveBeenCalledTimes(1)
    expect(getWorkItemCounts).toHaveBeenCalledTimes(1)
  })

  it.each([3, 0])('retries a failed profile read before displaying a confirmed count of %s', async (count) => {
    vi.mocked(getMe).mockRejectedValueOnce({ response: { status: 503 } }).mockResolvedValueOnce(adminProfile)
    vi.mocked(getWorkItemCounts).mockResolvedValueOnce(onlyAdminApprovals(count))
    const wrapper = await mountWorkItemsView('admin', true)

    expect(wrapper.find('.el-empty').exists()).toBe(false)
    expect(wrapper.find('[data-testid="sidebar-work-items-badge"]').exists()).toBe(false)
    expect(wrapper.get('[role="alert"]').text()).toContain('Could not load your profile')

    await wrapper.get('[role="alert"] button').trigger('click')
    await flushPromises()

    expect(getMe).toHaveBeenCalledTimes(2)
    expect(getWorkItemCounts).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    expect(wrapper.find('.el-empty').exists()).toBe(count === 0)
    expect(wrapper.find('main a[href="/usage/quota-reset?queue=admin"]').exists()).toBe(count > 0)
    expect(wrapper.find('[data-testid="sidebar-work-items-badge"]').exists()).toBe(count > 0)
  })

  it.each(['user', 'admin'] as const)('shows the empty state for a confirmed zero count (%s)', async (role) => {
    vi.mocked(getWorkItemCounts).mockResolvedValueOnce({
      data: { data: {
        quota_reset_approval_count: 0,
        quota_reset_admin_count: 0,
        ai_access_setup_count: 0,
        offboarding_count: 0,
        total_count: 0,
      } },
    } as Awaited<ReturnType<typeof getWorkItemCounts>>)

    const wrapper = await mountWorkItemsView(role)

    expect(wrapper.find('.el-empty').exists()).toBe(true)
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  })

  it.each(['user', 'admin'] as const)('can retry an initial failure without claiming there is no work (%s)', async (role) => {
    vi.mocked(getWorkItemCounts).mockRejectedValueOnce(new Error('unavailable'))
    const wrapper = await mountWorkItemsView(role)

    expect(wrapper.get('[role="alert"]').text()).toContain('Failed to load pending work counts')
    expect(wrapper.find('.el-empty').exists()).toBe(false)

    await wrapper.get('[role="alert"] button').trigger('click')
    await flushPromises()

    expect(getWorkItemCounts).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    expect(wrapper.find(`a[href="/usage/quota-reset?queue=${role === 'admin' ? 'admin' : 'approvals'}"]`).exists()).toBe(true)
  })

  it('keeps the last successful cards on failure but clears them when the session resets', async () => {
    const wrapper = await mountWorkItemsView('admin')
    const store = useWorkItemsStore()
    vi.mocked(getWorkItemCounts).mockRejectedValueOnce(new Error('unavailable'))

    await store.loadCounts({ force: true })
    await flushPromises()

    expect(wrapper.find('[role="alert"]').exists()).toBe(true)
    expect(wrapper.find('main a[href="/admin/directory/offboarding"]').exists()).toBe(true)

    store.resetCounts()
    await flushPromises()

    expect(wrapper.find('main a[href="/admin/directory/offboarding"]').exists()).toBe(false)
    expect(wrapper.find('.el-empty').exists()).toBe(false)
  })

  it('shows an Element Plus loading state while uncached work items are pending', async () => {
    const api = await import('@/api/workItems') as any
    api.getWorkItemCounts.mockReturnValue(new Promise(() => {}))

    const wrapper = await mountWorkItemsView('user')

    expect(wrapper.find('.el-skeleton').exists()).toBe(true)
    expect(wrapper.find('.el-empty').exists()).toBe(false)
  })

  it('shows regular approvers their pending quota approvals', async () => {
    const wrapper = await mountWorkItemsView('user')

    expect(wrapper.text()).toContain('Work Items')
    expect(wrapper.text()).toContain('Quota reset approvals')
    expect(wrapper.text()).toContain('2')
    expect(wrapper.find('a[href="/usage/quota-reset?queue=approvals"]').exists()).toBe(true)
    expect(wrapper.find('a[href="/admin/directory/offboarding"]').exists()).toBe(false)
  })

  it('shows admins quota approval and offboarding work counts', async () => {
    const wrapper = await mountWorkItemsView('admin')

    expect(wrapper.text()).toContain('Quota reset approvals')
    expect(wrapper.text()).toContain('5')
    expect(wrapper.get('main a[href="/usage/quota-reset?queue=admin"]').text()).toContain('5')
    expect(wrapper.text()).toContain('Offboarding review')
    expect(wrapper.text()).toContain('3')
    expect(wrapper.find('a[href="/admin/directory/offboarding"]').exists()).toBe(true)
  })

  it('shows missing AI access setup as a regular work item', async () => {
    const api = await import('@/api/workItems') as any
    api.getWorkItemCounts.mockResolvedValue({
      data: {
        data: {
          quota_reset_approval_count: 0,
          quota_reset_admin_count: 0,
          ai_access_setup_count: 1,
          offboarding_count: 0,
          total_count: 1,
        },
      },
    })

    const wrapper = await mountWorkItemsView('user')

    expect(wrapper.text()).toContain('AI access setup')
    expect(wrapper.text()).toContain('1')
    expect(wrapper.find('a[href="/user"]').exists()).toBe(true)
    expect(wrapper.find('a[href^="/usage/quota-reset"]').exists()).toBe(false)
  })
})
