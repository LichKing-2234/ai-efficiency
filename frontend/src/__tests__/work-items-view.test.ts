import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'
import WorkItemsView from '@/views/WorkItemsView.vue'
import { useAuthStore } from '@/stores/auth'
import { useWorkItemsStore } from '@/stores/workItems'
import { getWorkItemCounts } from '@/api/workItems'
import { setLocale } from '@/i18n'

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

async function mountWorkItemsView(role: 'user' | 'admin' = 'user') {
  const pinia = createPinia()
  setActivePinia(pinia)
  const auth = useAuthStore(pinia)
  auth.user = { id: role === 'admin' ? 1 : 2, username: role, email: `${role}@example.com`, role, auth_source: 'ldap' }
  const router = createTestRouter()
  await router.push('/work-items')
  await router.isReady()
  const wrapper = mount(WorkItemsView, {
    global: { plugins: [pinia, router] },
  })
  await flushPromises()
  return wrapper
}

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

describe('WorkItemsView', () => {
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
    expect(wrapper.find('a[href="/usage/quota-reset"]').exists()).toBe(true)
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
    expect(wrapper.find('a[href="/usage/quota-reset"]').exists()).toBe(true)
    expect(wrapper.find('a[href="/admin/directory/offboarding"]').exists()).toBe(false)
  })

  it('shows admins quota approval and offboarding work counts', async () => {
    const wrapper = await mountWorkItemsView('admin')

    expect(wrapper.text()).toContain('Quota reset approvals')
    expect(wrapper.text()).toContain('5')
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
    expect(wrapper.find('a[href="/usage/quota-reset"]').exists()).toBe(false)
  })
})
