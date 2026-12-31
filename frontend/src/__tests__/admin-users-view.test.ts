import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, flushPromises, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'
import { ElDialog, ElMessage, ElPagination } from 'element-plus'
import { useAuthStore } from '@/stores/auth'
import AdminUsersView from '@/views/admin/AdminUsersView.vue'
import { setLocale } from '@/i18n'
import { withTeleportedContent } from './helpers/teleport'

const messageSuccess = vi.spyOn(ElMessage, 'success').mockImplementation(() => undefined as any)
const messageError = vi.spyOn(ElMessage, 'error').mockImplementation(() => undefined as any)

vi.mock('@/api/adminUsers', () => ({
  assignAdminUserSubscription: vi.fn(),
  disableAdminUserAccess: vi.fn(),
  getAdminUserSubscriptionJob: vi.fn(),
  getLatestAdminUserSubscriptionJob: vi.fn(),
  listAdminUserDepartmentChildren: vi.fn(),
  listAdminUserDepartmentOptions: vi.fn(),
  listAdminUserDepartments: vi.fn(),
  listAdminUsers: vi.fn(),
  listAdminUserSubscriptionOptions: vi.fn(),
  manageAdminUserSubscriptions: vi.fn(),
  revealAdminUserRelayPassword: vi.fn(),
  previewAdminUserSubscriptionJob: vi.fn(),
  startAdminUserSubscriptionJob: vi.fn(),
}))

Object.assign(navigator, {
  clipboard: {
    writeText: vi.fn(),
  },
})

type MatchMediaController = ReturnType<typeof installMatchMedia>

function installMatchMedia(initialMatches: boolean) {
  const listeners = new Set<(event: { matches: boolean; media: string }) => void>()
  const addEventListener = vi.fn((type: string, listener: (event: { matches: boolean; media: string }) => void) => {
    if (type === 'change') listeners.add(listener)
  })
  const removeEventListener = vi.fn((type: string, listener: (event: { matches: boolean; media: string }) => void) => {
    if (type === 'change') listeners.delete(listener)
  })
  const mediaQuery = {
    matches: initialMatches,
    media: '',
    onchange: null,
    addEventListener,
    removeEventListener,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    dispatchEvent: vi.fn(() => true),
  }
  const matchMedia = vi.fn((query: string) => {
    mediaQuery.media = query
    return mediaQuery
  })
  Object.defineProperty(window, 'matchMedia', {
    configurable: true,
    value: matchMedia,
  })

  return {
    mediaQuery,
    matchMedia,
    addEventListener,
    removeEventListener,
    change(matches: boolean) {
      mediaQuery.matches = matches
      const event = { matches, media: mediaQuery.media }
      for (const listener of Array.from(listeners)) listener(event)
    },
  }
}

let matchMediaController: MatchMediaController
const mountedWrappers = new Set<VueWrapper>()

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((done, fail) => {
    resolve = done
    reject = fail
  })
  return { promise, resolve, reject }
}

async function selectElementOption(wrapper: VueWrapper, selectTestID: string, optionTestID: string) {
  await wrapper.get(`[data-testid="${selectTestID}"]`).trigger('click')
  await flushPromises()
  await wrapper.get(`[data-testid="${optionTestID}"]`).trigger('click')
  await flushPromises()
}

async function setElementCheckbox(wrapper: VueWrapper, checkboxTestID: string, checked = true) {
  await wrapper.get(`[data-testid="${checkboxTestID}"]`).get('input').setValue(checked)
  await flushPromises()
}

async function selectElementRadio(wrapper: VueWrapper, radioTestID: string) {
  const control = wrapper.get(`[data-testid="${radioTestID}"]`)
  const input = control.element instanceof HTMLInputElement
    ? control
    : control.get('input[type="radio"]')
  await input.setValue()
  await flushPromises()
}

async function changeAdminUsersPageSize(wrapper: VueWrapper, pageSize: number) {
  wrapper.getComponent(ElPagination).vm.$emit('size-change', pageSize)
  await flushPromises()
}

async function clickAdminUsersPage(wrapper: VueWrapper, direction: 'prev' | 'next') {
  await paginationButton(wrapper, 'admin-users-pagination', direction).trigger('click')
  await flushPromises()
}

function paginationButton(wrapper: VueWrapper, testID: string, direction: 'prev' | 'next') {
  const label = direction === 'prev' ? 'Go to previous page' : 'Go to next page'
  return wrapper.get(`[data-testid="${testID}"] button[aria-label="${label}"]`)
}

function userRow(id: number, username: string) {
  return {
    id,
    username,
    email: `${username}@example.com`,
    role: 'user',
    auth_source: 'ldap',
    relay_user_id: id + 1000,
    relay_auth_password: '',
    created_at: '2026-05-26T00:00:00Z',
    updated_at: '2026-05-26T01:00:00Z',
  }
}

const rootDepartments = [
  {
    external_id: 'dept-alpha',
    name: 'Department Alpha',
    path: '1.781448',
    display_path: 'Department Alpha',
    depth: 0,
    child_count: 1,
    has_children: true,
    member_count: 1,
    matched_user_count: 1,
    subtree_member_count: 2,
    subtree_matched_user_count: 2,
    representative_count: 0,
    matched_representative_count: 0,
  },
  {
    external_id: 'dept-beta',
    name: 'Department Beta',
    path: '1.1178135',
    display_path: 'Department Beta',
    depth: 0,
    child_count: 0,
    has_children: false,
    member_count: 2,
    matched_user_count: 1,
    subtree_member_count: 2,
    subtree_matched_user_count: 1,
    representative_count: 0,
    matched_representative_count: 0,
  },
  {
    external_id: 'dept-gamma',
    parent_external_id: 'dept-missing',
    name: 'Department Gamma',
    path: '1.999999',
    display_path: 'Department Gamma',
    depth: 0,
    child_count: 0,
    has_children: false,
    member_count: 1,
    matched_user_count: 1,
    subtree_member_count: 1,
    subtree_matched_user_count: 1,
    representative_count: 0,
    matched_representative_count: 0,
  },
  {
    external_id: 'dept-cycle-a',
    parent_external_id: 'dept-cycle-c',
    name: 'Cycle A',
    path: 'cycle.a',
    display_path: 'Cycle A',
    depth: 0,
    child_count: 1,
    has_children: true,
    member_count: 1,
    matched_user_count: 1,
    subtree_member_count: 3,
    subtree_matched_user_count: 3,
    representative_count: 0,
    matched_representative_count: 0,
  },
]

const childDepartments: Record<string, any[]> = {
  'dept-alpha': [
    {
      external_id: 'dept-alpha-team-one',
      parent_external_id: 'dept-alpha',
      name: 'Team One',
      path: '1.781448.1683962',
      display_path: 'Department Alpha / Team One',
      depth: 1,
      child_count: 0,
      has_children: false,
      member_count: 1,
      matched_user_count: 1,
      subtree_member_count: 1,
      subtree_matched_user_count: 1,
      representative_count: 2,
      matched_representative_count: 1,
    },
  ],
  'dept-cycle-a': [
    {
      external_id: 'dept-cycle-b',
      parent_external_id: 'dept-cycle-a',
      name: 'Cycle B',
      path: 'cycle.b',
      display_path: 'Cycle A / Cycle B',
      depth: 1,
      child_count: 1,
      has_children: true,
      member_count: 1,
      matched_user_count: 1,
      subtree_member_count: 2,
      subtree_matched_user_count: 2,
      representative_count: 0,
      matched_representative_count: 0,
    },
  ],
  'dept-cycle-b': [
    {
      external_id: 'dept-cycle-c',
      parent_external_id: 'dept-cycle-b',
      name: 'Cycle C',
      path: 'cycle.c',
      display_path: 'Cycle A / Cycle B / Cycle C',
      depth: 2,
      child_count: 0,
      has_children: false,
      member_count: 1,
      matched_user_count: 1,
      subtree_member_count: 1,
      subtree_matched_user_count: 1,
      representative_count: 0,
      matched_representative_count: 0,
    },
  ],
  'dept-cycle-c': [],
}

function createTestRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: { template: '<div>Dashboard</div>' } },
      { path: '/admin/users', component: AdminUsersView },
      { path: '/login', component: { template: '<div>Login</div>' } },
    ],
  })
}

async function mountAdminUsersView(
  path = '/admin/users',
  userListFactory?: (params: any) => {
    items: any[]
    total?: number
    page?: number
    page_size?: number
  } | Promise<{
    items: any[]
    total?: number
    page?: number
    page_size?: number
  }>,
  attachToDocument = false,
	departmentChildrenFactory?: (params: any) => {
	  items: any[]
	  total?: number
	  page?: number
	  page_size?: number
	  parent_department_id?: string
	},
) {
  const {
    getLatestAdminUserSubscriptionJob,
    listAdminUserDepartmentChildren,
    listAdminUserDepartmentOptions,
    listAdminUserDepartments,
    listAdminUsers,
    listAdminUserSubscriptionOptions,
  } = await import('@/api/adminUsers')
  ;(listAdminUsers as any).mockImplementation(async (params: any) => ({
    data: {
      data: userListFactory ? await userListFactory(params) : {
        items: [
          {
            id: 7,
            username: 'alice',
            email: 'alice@example.com',
            role: 'user',
            auth_source: 'ldap',
            relay_user_id: 42,
	            relay_auth_password: 'encrypted-relay-password-ciphertext',
		            department: {
		              external_id: 'dept-alpha',
		              name: 'Department Alpha',
		              path: '1.781448',
		              display_path: 'Department Alpha',
		            },
	            created_at: '2026-05-26T00:00:00Z',
            updated_at: '2026-05-26T01:00:00Z',
          },
          {
            id: 8,
            username: 'bob',
            email: 'bob@example.org',
            role: 'user',
            auth_source: 'ldap',
            relay_user_id: 99,
            relay_auth_password: '',
            created_at: '2026-05-26T00:00:00Z',
            updated_at: '2026-05-26T01:00:00Z',
          },
        ],
        total: 120,
        page: params?.page ?? 1,
        page_size: params?.page_size ?? 20,
      },
	    },
  }))
  ;(listAdminUserDepartments as any).mockResolvedValue({
    data: {
      data: {
        items: Array.from({ length: 120 }, (_, index) => ({
          external_id: `legacy-dept-${index + 1}`,
          name: `Legacy Department ${index + 1}`,
          member_count: 0,
          matched_user_count: 0,
        })),
      },
    },
  })
  ;(listAdminUserDepartmentOptions as any).mockImplementation((params: any) => {
    const items = rootDepartments.map(({ external_id, name, display_path }) => ({ external_id, name, display_path }))
    const selected = params?.selected_id
      ? items.find((item) => item.external_id === params.selected_id) ?? {
          external_id: params.selected_id,
          name: params.selected_id,
          display_path: params.selected_id,
        }
      : null
    return Promise.resolve({
      data: {
        data: {
          items,
          selected,
          total: items.length,
          page: params?.page ?? 1,
          page_size: params?.page_size ?? 20,
        },
      },
    })
  })
  ;(listAdminUserDepartmentChildren as any).mockImplementation((params: any) => {
    const fallbackItems = params?.parent_department_id
      ? (childDepartments[params.parent_department_id] ?? [])
      : rootDepartments
    const result = departmentChildrenFactory?.(params) ?? {
      items: fallbackItems,
      total: fallbackItems.length,
      page: params?.page ?? 1,
      page_size: params?.page_size ?? 25,
      parent_department_id: params?.parent_department_id ?? '',
    }
    return Promise.resolve({ data: { data: result } })
  })
  ;(listAdminUserSubscriptionOptions as any).mockResolvedValue({
    data: {
      data: {
        providers: [
          {
            id: 3,
            name: 'sub2api',
            display_name: 'Sub2API',
            groups: [
              {
                group_id: '42',
                group_name: 'Group Alpha',
                platform: 'openai',
                subscription_type: 'subscription',
              },
            ],
          },
        ],
      },
    },
  })
  if (!(getLatestAdminUserSubscriptionJob as any).getMockImplementation()) {
    ;(getLatestAdminUserSubscriptionJob as any).mockResolvedValue({ data: { data: null } })
  }

  const pinia = createPinia()
  setActivePinia(pinia)
  const auth = useAuthStore(pinia)
  auth.token = 'token'
  auth.user = { id: 1, username: 'admin', email: 'admin@example.com', role: 'admin', auth_source: 'relay_sso' }

  const router = createTestRouter()
  await router.push(path)
  await router.isReady()

  const wrapper = withTeleportedContent(mount(AdminUsersView, {
    attachTo: attachToDocument ? document.body : undefined,
    global: {
      plugins: [pinia, router],
      stubs: {
        AppLayout: {
          template: '<div><slot /></div>',
        },
      },
    },
  }))
  mountedWrappers.add(wrapper)
  await flushPromises()
  return {
    wrapper,
    router,
    getLatestAdminUserSubscriptionJob,
    listAdminUserDepartmentChildren,
    listAdminUserDepartmentOptions,
    listAdminUserDepartments,
    listAdminUsers,
    listAdminUserSubscriptionOptions,
  }
}

async function openSubscriptionReview(wrapper: VueWrapper) {
  await wrapper.get('[data-testid="subscription-review-open"]').trigger('click')
  await flushPromises()
}

function subscriptionJob(overrides: Record<string, any> = {}) {
  return {
    id: 12,
    status: 'queued',
    phase: 'queued',
    scope: 'selected',
    operation: 'add',
    provider_id: 3,
    group_id: '42',
    total_count: 1,
    processed_count: 0,
    success_count: 0,
    skipped_count: 0,
    failed_count: 0,
    results: [],
    ...overrides,
  }
}

describe('AdminUsersView', () => {
  beforeEach(async () => {
    setLocale('en-US')
    vi.resetAllMocks()
    const { previewAdminUserSubscriptionJob } = await import('@/api/adminUsers')
    ;(previewAdminUserSubscriptionJob as any).mockImplementation(async ({ user_ids = [7] }) => ({
      data: { data: {
        targets: user_ids.map((id: number) => ({ user_id: id, username: 'user-' + id, relay_user_id: id + 1000 })),
        revision: 'review-v1',
      } },
    }))
    messageSuccess.mockImplementation(() => undefined as any)
    messageError.mockImplementation(() => undefined as any)
    matchMediaController = installMatchMedia(true)
  })

  afterEach(() => {
    for (const wrapper of mountedWrappers) {
      if (wrapper.exists()) wrapper.unmount()
    }
    mountedWrappers.clear()
    vi.useRealTimers()
    document.body.innerHTML = ''
  })

  it('loads only the default user dependencies and never the 120-row legacy or bounded department routes', async () => {
    const {
      wrapper,
      getLatestAdminUserSubscriptionJob,
      listAdminUserDepartmentChildren,
      listAdminUserDepartmentOptions,
      listAdminUserDepartments,
      listAdminUsers,
      listAdminUserSubscriptionOptions,
    } = await mountAdminUsersView()

    expect(listAdminUsers).toHaveBeenCalledWith({ q: '', page: 1, page_size: 20 })
    expect(listAdminUsers).toHaveBeenCalledTimes(1)
    expect(listAdminUserSubscriptionOptions).toHaveBeenCalledTimes(1)
    expect(getLatestAdminUserSubscriptionJob).toHaveBeenCalledTimes(1)
    expect(listAdminUserDepartments).not.toHaveBeenCalled()
    expect(listAdminUserDepartmentOptions).not.toHaveBeenCalled()
    expect(listAdminUserDepartmentChildren).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('Users & Access')
    expect(wrapper.text()).toContain('Relay mapping')
	    expect(wrapper.text()).toContain('Access status')
	    expect(wrapper.text()).toContain('Department')
	    expect(wrapper.text()).toContain('Department Alpha')
	    expect(wrapper.text()).toContain('alice')
    expect(wrapper.text()).toContain('alice@example.com')
    expect(wrapper.text()).toContain('LDAP')
    expect(wrapper.text()).not.toContain('ldap')
    expect(wrapper.text()).toContain('42')
	    expect(wrapper.text()).toContain('Configured')
    expect(wrapper.get('[data-admin-user-list="desktop"]').find('.el-table').exists()).toBe(true)
    expect(wrapper.find('.el-tag').exists()).toBe(true)
    expect(wrapper.text()).not.toContain('encrypted-relay-password-ciphertext')
    expect(wrapper.get('[data-testid="admin-users-page-range"]').text()).toBe('Showing 1-20 of 120')
	  })

  it('puts the user list before collapsed subscription tools in the visual workflow', async () => {
    const { wrapper } = await mountAdminUsersView()

    expect(wrapper.get('[data-testid="admin-users-list-panel"]').classes()).toContain('order-4')
    expect(wrapper.get('[data-testid="admin-users-subscription-panel"]').classes()).toContain('order-5')
    expect(wrapper.get('[data-testid="admin-users-subscription-tools"]').attributes('style')).toContain('display: none')

    await wrapper.get('[data-testid="admin-users-subscription-toggle"]').trigger('click')

    expect(wrapper.get('[data-testid="admin-users-subscription-tools"]').attributes('style')).toBe('')
  })

  it('opens the subscription form directly from the list without losing the selection', async () => {
    const { wrapper } = await mountAdminUsersView()
    await setElementCheckbox(wrapper, 'select-user-7')
    const shortcut = wrapper.get('[data-testid="subscription-list-shortcut"]')
    expect(shortcut.text()).toContain('1 user')
    await shortcut.trigger('click')
    expect(wrapper.get('[data-testid="admin-users-subscription-tools"]').attributes('style')).toBe('')
    expect(wrapper.get('[data-testid="subscription-review-open"]').attributes('disabled')).toBeUndefined()
  })

  it('groups desktop user timestamps into one scannable cell', async () => {
    const { wrapper } = await mountAdminUsersView()

    const timestamps = wrapper.get('[data-testid="admin-user-timestamps-7"]')
    expect(timestamps.text()).toContain('Created')
    expect(timestamps.text()).toContain('Updated')
    expect(timestamps.text()).toContain(
      new Date('2026-05-26T00:00:00Z').toLocaleString('en-US'),
    )
    expect(timestamps.text()).toContain(
      new Date('2026-05-26T01:00:00Z').toLocaleString('en-US'),
    )
  })

  it('renders user-list failures with Element Plus feedback', async () => {
    const { wrapper } = await mountAdminUsersView('/admin/users', async () => {
      throw new Error('synthetic user list failure')
    })

    expect(wrapper.text()).toContain('synthetic user list failure')
    expect(wrapper.find('.el-alert--error').exists()).toBe(true)
    expect(wrapper.find('.el-empty').exists()).toBe(false)
  })

  it('programmatically associates the visible department label with the picker value', async () => {
    const { wrapper } = await mountAdminUsersView()
    const label = wrapper.get('[data-testid="admin-users-department-label"]')
    const trigger = wrapper.get('[data-testid="admin-department-picker-trigger"]')
    const labelledBy = (trigger.attributes('aria-labelledby') ?? '').split(' ')

    expect(label.attributes('id')).toBeTruthy()
    expect(labelledBy[0]).toBe(label.attributes('id'))
    expect(labelledBy).toHaveLength(2)
    expect(wrapper.get(`[id="${labelledBy[1]}"]`).text()).toContain('All departments')
  })

  it('filters and clears users through the bounded picker with one list reload per change', async () => {
    const { wrapper, router, listAdminUserDepartmentOptions, listAdminUsers } = await mountAdminUsersView()

    await wrapper.get('[data-testid="admin-department-picker-trigger"]').trigger('click')
    await flushPromises()
    expect(listAdminUserDepartmentOptions).toHaveBeenCalledWith({ page: 1, page_size: 20 })

    await wrapper.get('[data-testid="admin-department-picker-option-dept-alpha"]').trigger('click')
    await flushPromises()

    expect((listAdminUsers as any).mock.calls.at(-1)[0]).toEqual({
      q: '',
      department_id: 'dept-alpha',
      page: 1,
      page_size: 20,
    })
    expect(listAdminUsers).toHaveBeenCalledTimes(2)
    expect(router.currentRoute.value.query.department_id).toBe('dept-alpha')

    await wrapper.get('[data-testid="admin-department-picker-trigger"]').trigger('click')
    await wrapper.get('[data-testid="admin-department-picker-all"]').trigger('click')
    await flushPromises()

    expect(listAdminUsers).toHaveBeenCalledTimes(3)
    expect((listAdminUsers as any).mock.calls.at(-1)[0]).toEqual({ q: '', page: 1, page_size: 20 })
    expect(router.currentRoute.value.query.department_id).toBeUndefined()
  })

  it('resolves a deep-linked department label with one selected_id request and no tree request', async () => {
    const { listAdminUserDepartmentChildren, listAdminUserDepartmentOptions } = await mountAdminUsersView(
      '/admin/users?department_id=dept-alpha',
    )

    expect(listAdminUserDepartmentOptions).toHaveBeenCalledTimes(1)
    expect(listAdminUserDepartmentOptions).toHaveBeenCalledWith({
      selected_id: 'dept-alpha',
      page: 1,
      page_size: 20,
    })
    expect(listAdminUserDepartmentChildren).not.toHaveBeenCalled()
  })

  it('filters users by access status and keeps the filter in the URL', async () => {
    const { wrapper, router, listAdminUsers } = await mountAdminUsersView()

    const auditedSelects = [
      ['admin-users-access-status-filter', 'Access status'],
      ['subscription-scope', 'Scope'],
      ['subscription-operation', 'Operation'],
      ['subscription-provider', 'Select provider'],
      ['subscription-group', 'Select group'],
    ] as const
    for (const [testID, accessibleName] of auditedSelects) {
      const select = wrapper.get(`[data-testid="${testID}"]`)
      expect(select.element.closest('label')).toBeNull()
      expect(select.get('input[role="combobox"]').attributes('aria-label')).toBe(accessibleName)
    }

    const callsBeforeSelection = (listAdminUsers as any).mock.calls.length

    await selectElementOption(wrapper, 'admin-users-access-status-filter', 'admin-users-access-status-option-disabled')
    await flushPromises()

    expect(wrapper.get('[data-testid="admin-users-access-status-filter"] input[role="combobox"]').attributes('aria-expanded')).toBe('false')
    expect((listAdminUsers as any).mock.calls.length).toBe(callsBeforeSelection + 1)
    expect((listAdminUsers as any).mock.calls.at(-1)[0]).toEqual({
      q: '',
      access_status: 'disabled',
      page: 1,
      page_size: 20,
    })
    expect(router.currentRoute.value.query.access_status).toBe('disabled')
  })

  it('renders disabled access status in Chinese', async () => {
    setLocale('zh-CN')

    const { wrapper } = await mountAdminUsersView('/admin/users', (params) => ({
      items: [
        {
          id: 9,
          username: 'carol',
          email: 'carol@example.net',
          role: 'user',
          auth_source: 'ldap',
          relay_user_id: 77,
          relay_auth_password: 'encrypted-disabled-password-ciphertext',
          access_status: 'disabled',
          token_valid_after: '2026-06-26T09:00:00Z',
          offboarding_status: 'succeeded',
          created_at: '2026-05-26T00:00:00Z',
          updated_at: '2026-06-26T09:00:00Z',
        },
      ],
      total: 1,
      page: params?.page ?? 1,
      page_size: params?.page_size ?? 20,
    }))

    expect(wrapper.text()).toContain('已禁用')
    expect(wrapper.text()).not.toContain('encrypted-disabled-password-ciphertext')
  })

  it('keeps the user page and its rows together across the department tab', async () => {
    const { wrapper, router, listAdminUsers } = await mountAdminUsersView('/admin/users?page=2', params => ({
      items: [userRow(21, 'alice')], total: 21, page: params.page, page_size: params.page_size,
    }))
    await selectElementRadio(wrapper, 'admin-users-view-departments')
    await selectElementRadio(wrapper, 'admin-users-view-users')
    expect(router.currentRoute.value.query.page).toBe('2')
    expect(wrapper.get('[data-testid="admin-users-page-range"]').text()).toBe('Showing 21-21 of 21')
    expect(wrapper.text()).toContain('alice@example.com')
    expect(listAdminUsers).toHaveBeenCalledTimes(1)
  })

  it('restores the list matching browser history after visiting a department', async () => {
    const restored = deferred<any>()
    let visits = 0
    const { wrapper, router, listAdminUsers } = await mountAdminUsersView('/admin/users?view=departments&page=2', params => {
      if (params.department_id) return { items: [userRow(1, 'bob')], total: 1, page: 1 }
      if (++visits > 1) return restored.promise
      return { items: [userRow(21, 'alice')], total: 21, page: 2 }
    })
    await wrapper.get('[data-testid="admin-users-department-open-dept-alpha"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('bob@example.com')
    router.back()
    await flushPromises()
    await selectElementRadio(wrapper, 'admin-users-view-users')
    expect(listAdminUsers).toHaveBeenLastCalledWith({ q: '', page: 2, page_size: 20 })
    expect(wrapper.text()).not.toContain('bob@example.com')
    expect(wrapper.find('[data-testid="admin-users-list-panel"] .el-empty').exists()).toBe(false)
    restored.resolve({ items: [userRow(21, 'alice')], total: 21, page: 2 })
    await flushPromises()
    expect(wrapper.text()).toContain('alice@example.com')
    expect(router.currentRoute.value.query.department_id).toBeUndefined()
    expect(router.currentRoute.value.query.page).toBe('2')
  })

  it('ends a superseded user load when history returns to departments', async () => {
    const late = deferred<any>()
    const { wrapper, router } = await mountAdminUsersView('/admin/users?view=departments', params =>
      params.department_id ? late.promise : { items: [userRow(1, 'alice')], total: 1, page: 1 })
    await router.push('/admin/users?department_id=dept-alpha')
    await flushPromises()
    router.back()
    await flushPromises()
    await selectElementRadio(wrapper, 'admin-users-view-users')
    late.resolve({ items: [userRow(2, 'bob')], total: 1, page: 1 })
    await flushPromises()
    expect(wrapper.get('[data-testid="admin-users-refresh"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.text()).toContain('alice@example.com')
    expect(wrapper.text()).not.toContain('bob@example.com')
  })

  it('loads root page 1/25 only on department view entry and drills into the user filter', async () => {
    const {
      wrapper,
      router,
      listAdminUserDepartmentChildren,
      listAdminUserDepartments,
      listAdminUsers,
    } = await mountAdminUsersView()

    expect(listAdminUserDepartmentChildren).not.toHaveBeenCalled()
    expect(wrapper.get('[data-testid="admin-users-view-departments"]').element.closest('.el-radio-button')).not.toBeNull()
    await selectElementRadio(wrapper, 'admin-users-view-departments')
    await flushPromises()

    expect(listAdminUserDepartments).not.toHaveBeenCalled()
    expect(listAdminUserDepartmentChildren).toHaveBeenCalledTimes(1)
    expect(listAdminUserDepartmentChildren).toHaveBeenCalledWith({ page: 1, page_size: 25 })
    expect(wrapper.text()).toContain('Departments')
    expect(wrapper.text()).toContain('Department Alpha')
    expect(wrapper.text()).toContain('1 member')
    expect(wrapper.text()).toContain('1 matched user')

    await wrapper.get('[data-testid="admin-users-department-open-dept-alpha"]').trigger('click')
    await flushPromises()

    expect(router.currentRoute.value.query.view).toBeUndefined()
    expect(router.currentRoute.value.query.department_id).toBe('dept-alpha')
    expect((listAdminUsers as any).mock.calls.at(-1)[0]).toEqual({
      q: '',
      department_id: 'dept-alpha',
      page: 1,
      page_size: 20,
    })
    expect(listAdminUserDepartmentChildren).toHaveBeenCalledTimes(1)

    router.back()
    await flushPromises()
    expect(router.currentRoute.value.query.view).toBe('departments')
    expect(router.currentRoute.value.query.department_id).toBeUndefined()
  })

  it('loads only one parent immediate page and renders hierarchy and subtree counts', async () => {
    const { wrapper, listAdminUserDepartmentChildren } = await mountAdminUsersView()

    await selectElementRadio(wrapper, 'admin-users-view-departments')
    await flushPromises()
    expect(wrapper.find('[data-testid="admin-users-department-open-dept-alpha-team-one"]').exists()).toBe(false)

    const alphaToggle = wrapper.get('[data-testid="admin-users-department-toggle-dept-alpha"]')
    expect(alphaToggle.attributes('aria-label')).toBe('Expand department')
    await alphaToggle.trigger('click')
    await flushPromises()

    expect(listAdminUserDepartmentChildren).toHaveBeenLastCalledWith({
      parent_department_id: 'dept-alpha',
      page: 1,
      page_size: 25,
    })
    expect(listAdminUserDepartmentChildren).toHaveBeenCalledTimes(2)
    const alpha = wrapper.get('[data-testid="admin-users-department-open-dept-alpha"]')
    const child = wrapper.get('[data-testid="admin-users-department-open-dept-alpha-team-one"]')
    const beta = wrapper.get('[data-testid="admin-users-department-open-dept-beta"]')
    expect(alpha.attributes('aria-level')).toBe('1')
    expect(child.attributes('aria-level')).toBe('2')
    expect(beta.attributes('aria-level')).toBe('1')
    expect(child.attributes('style')).toContain('padding-left: 1.25rem')
    expect(alpha.text()).toContain('2 total members')
    expect(alpha.text()).toContain('2 total matched')
    expect(child.text()).toContain('1 total member')
    expect(child.text()).toContain('1 / 2 representatives matched')
    expect(alphaToggle.attributes('aria-label')).toBe('Collapse department')
    expect(alphaToggle.classes()).toContain('h-7')
    expect(alphaToggle.classes()).toContain('w-7')
    expect(alphaToggle.classes()).toContain('is-circle')
  })

  it('hides raw source paths from expanded department labels', async () => {
    const { wrapper } = await mountAdminUsersView()

    expect(wrapper.html()).toContain('Department Alpha')
    expect(wrapper.html()).not.toContain('1.781448')

    await selectElementRadio(wrapper, 'admin-users-view-departments')
    await flushPromises()
    expect(wrapper.find('[data-testid="admin-users-department-open-dept-gamma"]').exists()).toBe(true)

    await wrapper.get('[data-testid="admin-users-department-toggle-dept-alpha"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="admin-users-department-open-dept-alpha-team-one"]').exists()).toBe(true)
    expect(wrapper.html()).toContain('Department Alpha / Team One')
    expect(wrapper.html()).toContain('Department Gamma')
    expect(wrapper.html()).not.toContain('1.781448.1683962')

  })

  it('keeps keyboard activation on the department toggle scoped to expansion', async () => {
    const { wrapper, router, listAdminUsers } = await mountAdminUsersView()

    await selectElementRadio(wrapper, 'admin-users-view-departments')
    await flushPromises()

    const alphaToggle = wrapper.get('[data-testid="admin-users-department-toggle-dept-alpha"]')
    expect(alphaToggle.attributes('aria-label')).toBe('Expand department')
    expect(wrapper.find('[data-testid="admin-users-department-open-dept-alpha-team-one"]').exists()).toBe(false)

    await alphaToggle.trigger('keydown', { key: 'Enter' })
    await flushPromises()

    expect(router.currentRoute.value.query.department_id).toBeUndefined()
    expect(listAdminUsers).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-testid="admin-users-department-open-dept-alpha-team-one"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="admin-users-department-toggle-dept-alpha"]').attributes('aria-label')).toBe('Collapse department')

    await wrapper.get('[data-testid="admin-users-department-toggle-dept-alpha"]').trigger('keydown', { key: ' ' })
    await flushPromises()

    expect(router.currentRoute.value.query.department_id).toBeUndefined()
    expect(listAdminUsers).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-testid="admin-users-department-open-dept-alpha-team-one"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="admin-users-department-toggle-dept-alpha"]').attributes('aria-label')).toBe('Expand department')
  })

  it('loads root children on an initial department route and mounts no hidden user-row tree', async () => {
    const { wrapper, listAdminUserDepartmentChildren } = await mountAdminUsersView('/admin/users?view=departments')

    expect(listAdminUserDepartmentChildren).toHaveBeenCalledTimes(1)
    expect(listAdminUserDepartmentChildren).toHaveBeenCalledWith({ page: 1, page_size: 25 })
    expect(wrapper.findAll('[data-admin-user-row]')).toHaveLength(0)
    expect(wrapper.find('[data-admin-user-list="mobile"]').exists()).toBe(false)
    expect(wrapper.find('[data-admin-user-list="desktop"]').exists()).toBe(false)
  })

  it('uses compact indexed pagination for root departments', async () => {
    const { wrapper } = await mountAdminUsersView(
      '/admin/users?view=departments',
      undefined,
      false,
      () => ({ items: [rootDepartments[0]], total: 26, page: 1, page_size: 25, parent_department_id: '' }),
    )

    const pagination = wrapper.getComponent(ElPagination)
    expect(pagination.attributes('data-testid')).toBe('admin-users-department-pagination')
    expect(pagination.props('pageSize')).toBe(25)
    expect(pagination.props('total')).toBe(26)
    expect(pagination.props('layout')).toBe('prev, pager, next')
  })

  it('renders stable empty state for an unknown parent child page', async () => {
    const unknownParent = {
      ...rootDepartments[0],
      external_id: 'dept-unknown-parent',
      name: 'Unknown Parent',
      display_path: 'Unknown Parent',
    }
    const { wrapper } = await mountAdminUsersView(
      '/admin/users?view=departments',
      undefined,
      false,
      (params) => params.parent_department_id
        ? {
            items: [],
            total: 0,
            page: 1,
            page_size: 25,
            parent_department_id: params.parent_department_id,
          }
        : { items: [unknownParent], total: 1, page: 1, page_size: 25, parent_department_id: '' },
    )

    await wrapper.get('[data-testid="admin-users-department-toggle-dept-unknown-parent"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="admin-users-department-children-empty-dept-unknown-parent"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('No departments in the latest directory snapshot.')
  })

  it('drills into cycle non-anchor B and renders only the mocked B/C user scope', async () => {
    const cycleUser = (id: number, suffix: string) => ({
      id,
      username: `cycle-${suffix}`,
      email: `cycle-${suffix}@example.com`,
      role: 'user',
      auth_source: 'ldap',
      relay_user_id: id + 1000,
      relay_auth_password: '',
      created_at: '2026-05-26T00:00:00Z',
      updated_at: '2026-05-26T01:00:00Z',
    })
    const { wrapper, listAdminUsers } = await mountAdminUsersView('/admin/users', (params) => ({
      items: params.department_id === 'dept-cycle-b'
        ? [cycleUser(102, 'b'), cycleUser(103, 'c')]
        : [cycleUser(101, 'a'), cycleUser(102, 'b'), cycleUser(103, 'c')],
      total: params.department_id === 'dept-cycle-b' ? 2 : 3,
      page: 1,
      page_size: 20,
    }))

    await selectElementRadio(wrapper, 'admin-users-view-departments')
    await flushPromises()
    await wrapper.get('[data-testid="admin-users-department-toggle-dept-cycle-a"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="admin-users-department-toggle-dept-cycle-b"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="admin-users-department-open-dept-cycle-b"]').trigger('click')
    await flushPromises()

    expect((listAdminUsers as any).mock.calls.at(-1)[0]).toEqual({
      q: '',
      department_id: 'dept-cycle-b',
      page: 1,
      page_size: 20,
    })
    const rowText = wrapper.findAll('[data-admin-user-row]').map((row) => row.text()).join(' ')
    expect(rowText).toContain('cycle-b')
    expect(rowText).toContain('cycle-c')
    expect(rowText).not.toContain('cycle-a')
  })

  it('mounts only the active viewport tree for a 100-row page', async () => {
    const users = Array.from({ length: 100 }, (_, index) => userRow(index + 1, `user-${index + 1}`))
    const { wrapper, listAdminUsers } = await mountAdminUsersView('/admin/users', () => ({
      items: users,
      total: 100,
      page: 1,
      page_size: 100,
    }))

    expect(matchMediaController.matchMedia).toHaveBeenCalledTimes(2)
    expect(matchMediaController.matchMedia).toHaveBeenCalledWith('(min-width: 1440px)')
    expect(matchMediaController.matchMedia).toHaveBeenCalledWith('(min-width: 768px)')
    expect(matchMediaController.addEventListener).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-admin-user-list="desktop"]').exists()).toBe(true)
    expect(wrapper.find('[data-admin-user-list="mobile"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-admin-user-row]')).toHaveLength(100)
    expect(listAdminUsers).toHaveBeenCalledTimes(1)
  })

  it('groups mobile user actions into two stable command columns', async () => {
    const { wrapper } = await mountAdminUsersView()

    matchMediaController.change(false)
    await wrapper.vm.$nextTick()

    const email = wrapper.get('[data-testid="admin-user-mobile-email-7"]')
    expect(email.classes()).toContain('break-all')
    expect(email.classes()).not.toContain('truncate')

    const actions = wrapper.get('[data-testid="admin-user-mobile-actions-7"]')
    expect(actions.classes()).toEqual(expect.arrayContaining(['grid', 'grid-cols-2']))
    expect(wrapper.get('[data-testid="copy-encrypted-7"]').classes()).toEqual(
      expect.arrayContaining(['!ml-0', 'w-full']),
    )
    expect(wrapper.get('[data-testid="copy-plaintext-7"]').classes()).toEqual(
      expect.arrayContaining(['!ml-0', 'w-full']),
    )
    expect(wrapper.get('[data-testid="disable-access-7"]').classes()).toEqual(
      expect.arrayContaining(['!ml-0', 'col-span-2', 'w-full']),
    )
  })

  it('keeps the user filters stacked until the wide-content breakpoint', async () => {
    const { wrapper } = await mountAdminUsersView()

    const filters = wrapper.get('[data-testid="admin-users-filter-grid"]')
    expect(filters.classes()).toContain('xl:grid-cols-[minmax(0,1fr)_220px_180px_auto]')
    expect(filters.classes()).not.toContain('lg:grid-cols-[minmax(0,1fr)_220px_180px_auto]')
  })

  it('swaps viewports without reloading or duplicating selection and removes the exact listener', async () => {
    const users = [userRow(1, 'user-1'), userRow(2, 'user-2')]
    const { wrapper, listAdminUsers } = await mountAdminUsersView('/admin/users', () => ({
      items: users,
      total: users.length,
      page: 1,
      page_size: 100,
    }))
    const listeners = matchMediaController.addEventListener.mock.calls.map((call) => call[1])

    await setElementCheckbox(wrapper, 'select-user-1')
    matchMediaController.change(false)
    await wrapper.vm.$nextTick()

    expect(listAdminUsers).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-admin-user-list="desktop"]').exists()).toBe(false)
    expect(wrapper.find('[data-admin-user-list="mobile"]').exists()).toBe(true)
    expect(wrapper.findAll('[data-admin-user-row]')).toHaveLength(users.length)
    expect((wrapper.get('[data-testid="select-user-mobile-1"]').get('input').element as HTMLInputElement).checked).toBe(true)

    matchMediaController.change(true)
    await wrapper.vm.$nextTick()
    await flushPromises()
    const remountedDesktopSelectAll = wrapper.get('[data-testid="select-all-users"]')
    expect((remountedDesktopSelectAll.get('input').element as HTMLInputElement).indeterminate).toBe(true)
    expect(remountedDesktopSelectAll.attributes('aria-checked')).toBe('mixed')

    await selectElementRadio(wrapper, 'admin-users-view-departments')
    await flushPromises()
    await selectElementRadio(wrapper, 'admin-users-view-users')
    await wrapper.vm.$nextTick()
    const viewRoundTripSelectAll = wrapper.get('[data-testid="select-all-users"]')
    expect((viewRoundTripSelectAll.get('input').element as HTMLInputElement).indeterminate).toBe(true)
    expect(viewRoundTripSelectAll.attributes('aria-checked')).toBe('mixed')

    wrapper.unmount()
    expect(matchMediaController.removeEventListener).toHaveBeenCalledTimes(2)
    for (const listener of listeners) {
      expect(matchMediaController.removeEventListener).toHaveBeenCalledWith('change', listener)
    }
  })

	  it('renders the primary admin users workflow in Chinese', async () => {
    setLocale('zh-CN')

    const { wrapper } = await mountAdminUsersView()

    expect(wrapper.text()).toContain('用户与接入')
    expect(wrapper.text()).toContain('管理平台用户、AI 服务身份映射和凭据访问风险')
    expect(wrapper.text()).toContain('搜索')
    expect(wrapper.text()).toContain('本地用户')
    expect(wrapper.text()).toContain('复制明文')
  })

  it('searches from page one when the search button is clicked', async () => {
    const { wrapper, listAdminUsers } = await mountAdminUsersView()

    expect(wrapper.get('[data-testid="admin-users-search"]').classes()).toContain('el-input__inner')
    expect(wrapper.get('[data-testid="admin-users-search-button"]').classes()).toContain('el-button')
    await wrapper.get('[data-testid="admin-users-search"]').setValue('alice@example.com')
    await wrapper.get('[data-testid="admin-users-search-button"]').trigger('click')
    await flushPromises()

    expect((listAdminUsers as any).mock.calls.at(-1)[0]).toEqual({ q: 'alice@example.com', page: 1, page_size: 20 })
  })

  it('renders the approved full-page indexed pagination contract', async () => {
    const { wrapper } = await mountAdminUsersView('/admin/users', (params) => ({
      items: [userRow(1, 'user-1')],
      total: 45,
      page: params?.page ?? 1,
      page_size: params?.page_size ?? 20,
    }))

    const pagination = wrapper.getComponent(ElPagination)
    expect(pagination.props('pageSizes')).toEqual([20, 50, 100])
    expect(pagination.props('total')).toBe(45)
    expect(wrapper.get('[data-testid="admin-users-page-range"]').text()).toBe('Showing 1-20 of 45')
  })

  it('copies encrypted ciphertext without calling reveal', async () => {
    const { wrapper } = await mountAdminUsersView()
    const { revealAdminUserRelayPassword } = await import('@/api/adminUsers')

    await wrapper.get('[data-testid="copy-encrypted-7"]').trigger('click')
    await flushPromises()

    expect(revealAdminUserRelayPassword).not.toHaveBeenCalled()
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith('encrypted-relay-password-ciphertext')
    expect(messageSuccess).toHaveBeenCalledWith('Copied encrypted')
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
  })

  it('requires explicit confirmation before copying plaintext from reveal', async () => {
    const { revealAdminUserRelayPassword } = await import('@/api/adminUsers')
    ;(revealAdminUserRelayPassword as any).mockResolvedValue({
      data: { data: { password: 'test-password' } },
    })

    const { wrapper } = await mountAdminUsersView('/admin/users', undefined, true)
    await wrapper.get('[data-testid="copy-plaintext-7"]').trigger('click')
    await flushPromises()

    expect(revealAdminUserRelayPassword).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('Plaintext relay passwords are sensitive')
    expect(wrapper.findComponent(ElDialog).props('appendToBody')).toBe(true)

    await wrapper.get('[data-testid="confirm-copy-plaintext-7"]').trigger('click')
    await flushPromises()

    expect(revealAdminUserRelayPassword).toHaveBeenCalledWith(7)
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith('test-password')
    expect(wrapper.text()).toContain('Copied plaintext')
    expect(wrapper.text()).not.toContain('test-password')
  })

  it('moves focus into admin dialogs and closes them with Escape', async () => {
    const { wrapper } = await mountAdminUsersView('/admin/users', undefined, true)
    const trigger = wrapper.get('[data-testid="disable-access-7"]')
    ;(trigger.element as HTMLButtonElement).focus()

    await trigger.trigger('click')
    await flushPromises()

    const input = wrapper.get('[data-testid="disable-access-confirm-email-7"]')
    expect(document.activeElement).toBe(input.element)

    await wrapper.get('[data-testid="disable-access-dialog"]').trigger('keydown', { key: 'Escape' })
    await flushPromises()

    expect(wrapper.find('[data-testid="disable-access-dialog"]').exists()).toBe(false)
    expect(document.activeElement).toBe(trigger.element)
  })

  it('traps focus inside admin dialogs', async () => {
    const { wrapper } = await mountAdminUsersView('/admin/users', undefined, true)

    await wrapper.get('[data-testid="disable-access-7"]').trigger('click')
    await flushPromises()

    const closeButton = wrapper.get('[data-testid="disable-access-dialog-close"]')
    const cancelButton = wrapper.get('[data-testid="disable-access-dialog-cancel"]')
    ;(closeButton.element as HTMLButtonElement).focus()

    await wrapper.get('[data-testid="disable-access-dialog"]').trigger('keydown', { key: 'Tab', shiftKey: true })
    await flushPromises()

    expect(document.activeElement).toBe(cancelButton.element)
  })

  it('requires email confirmation before disabling user access', async () => {
    const { disableAdminUserAccess } = await import('@/api/adminUsers')
    ;(disableAdminUserAccess as any).mockResolvedValue({
      data: {
        data: {
          status: 'disabled',
          relay_user_id: 42,
          relay_disabled_at: '2026-07-01T12:00:00Z',
        },
      },
    })

    const { wrapper } = await mountAdminUsersView()
    await wrapper.get('[data-testid="disable-access-7"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('.el-dialog').exists()).toBe(true)
    expect(wrapper.findComponent(ElDialog).props('appendToBody')).toBe(true)
    expect(disableAdminUserAccess).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('After disabling, this user will no longer be able to access AI services')

    await wrapper.get('[data-testid="disable-access-confirm-email-7"]').setValue('alice@example.com')
    await wrapper.get('[data-testid="confirm-disable-access-7"]').trigger('click')
    await flushPromises()

    expect(disableAdminUserAccess).toHaveBeenCalledWith(7, { confirm_email: 'alice@example.com' })
    expect(wrapper.text()).toContain('Disabled alice@example.com')
  })

  it('does not offer the disable action for already disabled users', async () => {
    const { wrapper } = await mountAdminUsersView('/admin/users', (params) => ({
      items: [
        {
          id: 7,
          username: 'alice',
          email: 'alice@example.com',
          role: 'user',
          auth_source: 'ldap',
          relay_user_id: 42,
          relay_auth_password: 'encrypted-relay-password-ciphertext',
          access_status: 'disabled',
          token_valid_after: '2026-07-01T12:00:00Z',
          created_at: '2026-05-26T00:00:00Z',
          updated_at: '2026-05-26T01:00:00Z',
        },
      ],
      total: 1,
      page: params?.page ?? 1,
      page_size: params?.page_size ?? 20,
    }))

    expect(wrapper.find('[data-testid="disable-access-7"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('Disabled')
  })

  it('adds a subscription for one selected local user through a polled job workflow', async () => {
    vi.useFakeTimers()
    const { getAdminUserSubscriptionJob, manageAdminUserSubscriptions, startAdminUserSubscriptionJob } = await import('@/api/adminUsers')
    ;(startAdminUserSubscriptionJob as any).mockResolvedValue({
      data: { data: subscriptionJob({ status: 'running', phase: 'processing', total_count: 1, processed_count: 0 }) },
    })
    ;(getAdminUserSubscriptionJob as any).mockResolvedValue({
      data: {
        data: subscriptionJob({
          status: 'completed',
          phase: 'completed',
          total_count: 1,
          processed_count: 1,
          success_count: 1,
          results: [{ user_id: 7, username: 'alice', email: 'alice@example.com', status: 'success' }],
        }),
      },
    })

    const { wrapper } = await mountAdminUsersView()

    expect(wrapper.text()).toContain('Subscription management')
    await setElementCheckbox(wrapper, 'select-user-7')
    expect(wrapper.get('[data-testid="subscription-provider"]').classes()).toContain('el-select')
    await selectElementOption(wrapper, 'subscription-provider', 'subscription-provider-option-3')
    await selectElementOption(wrapper, 'subscription-group', 'subscription-group-option-42')
    await wrapper.get('[data-testid="subscription-days"]').setValue('60')
    await openSubscriptionReview(wrapper)
    await wrapper.get('[data-testid="manage-subscriptions-submit"]').trigger('click')
    await flushPromises()

	    expect(startAdminUserSubscriptionJob).toHaveBeenCalledWith({
      reviewed_revision: 'review-v1',
	      scope: 'selected',
	      user_ids: [7],
	      operation: 'add',
	      provider_id: 3,
	      group_id: '42',
	      validity_days: 60,
	    })
	    expect(manageAdminUserSubscriptions).not.toHaveBeenCalled()
	    expect(wrapper.text()).toContain('Processing: 0 / 1')

    await vi.advanceTimersByTimeAsync(1500)
    await flushPromises()

    expect(getAdminUserSubscriptionJob).toHaveBeenCalledWith(12)
	    expect(wrapper.text()).toContain('Completed: 1 succeeded, 0 skipped, 0 failed')
	    expect(wrapper.text()).toContain('alice')
	    expect(wrapper.get('[data-testid="subscription-result-7"]').text()).toContain('Succeeded')
	  })

	  it('passes department filters to current-filter subscription jobs', async () => {
	    const { startAdminUserSubscriptionJob } = await import('@/api/adminUsers')
	    ;(startAdminUserSubscriptionJob as any).mockResolvedValue({
	      data: { data: subscriptionJob({ status: 'completed', phase: 'completed', scope: 'current_filter', total_count: 1, processed_count: 1, success_count: 1 }) },
		    })

		    const { wrapper } = await mountAdminUsersView()
		    await wrapper.get('[data-testid="admin-department-picker-trigger"]').trigger('click')
		    await flushPromises()
		    await wrapper.get('[data-testid="admin-department-picker-option-dept-alpha"]').trigger('click')
		    await flushPromises()
	    await selectElementOption(wrapper, 'subscription-scope', 'subscription-scope-option-current-filter')
	    await selectElementOption(wrapper, 'subscription-provider', 'subscription-provider-option-3')
	    await selectElementOption(wrapper, 'subscription-group', 'subscription-group-option-42')
	    await openSubscriptionReview(wrapper)
    await wrapper.get('[data-testid="manage-subscriptions-submit"]').trigger('click')
	    await flushPromises()

	    expect(startAdminUserSubscriptionJob).toHaveBeenCalledWith({
      reviewed_revision: 'review-v1',
	      scope: 'current_filter',
	      filters: { q: '', department_id: 'dept-alpha', access_status: '' },
	      operation: 'add',
	      provider_id: 3,
	      group_id: '42',
	      validity_days: 30,
	    })
	  })

  it('shows a real indeterminate select-all checkbox for partial visible selection', async () => {
    const { wrapper } = await mountAdminUsersView()
    const selectAllControl = wrapper.get('[data-testid="select-all-users"]')
    expect(selectAllControl.classes()).toContain('el-checkbox')
    const selectAll = selectAllControl.get('input').element as HTMLInputElement

    expect(selectAll.indeterminate).toBe(false)

    await setElementCheckbox(wrapper, 'select-user-7')

    expect(selectAll.checked).toBe(false)
    expect(selectAll.indeterminate).toBe(true)
    expect(selectAllControl.attributes('aria-checked')).toBe('mixed')

    await setElementCheckbox(wrapper, 'select-user-8')

    expect(selectAll.checked).toBe(true)
    expect(selectAll.indeterminate).toBe(false)
  })

  it('extends subscriptions for multiple selected local users', async () => {
    const { startAdminUserSubscriptionJob } = await import('@/api/adminUsers')
    ;(startAdminUserSubscriptionJob as any).mockResolvedValue({
      data: { data: subscriptionJob({ status: 'completed', phase: 'completed', total_count: 2, processed_count: 2, success_count: 2 }) },
    })

    const { wrapper } = await mountAdminUsersView()

    await setElementCheckbox(wrapper, 'select-user-7')
    await setElementCheckbox(wrapper, 'select-user-8')
    await selectElementOption(wrapper, 'subscription-operation', 'subscription-operation-option-extend')
    await selectElementOption(wrapper, 'subscription-provider', 'subscription-provider-option-3')
    await selectElementOption(wrapper, 'subscription-group', 'subscription-group-option-42')
    await wrapper.get('[data-testid="subscription-days"]').setValue('14')
    await openSubscriptionReview(wrapper)
    await wrapper.get('[data-testid="manage-subscriptions-submit"]').trigger('click')
    await flushPromises()

    expect(startAdminUserSubscriptionJob).toHaveBeenCalledWith({
      reviewed_revision: 'review-v1',
      scope: 'selected',
      user_ids: [7, 8],
      operation: 'extend',
      provider_id: 3,
      group_id: '42',
      days: 14,
    })
  })

  it('preserves selected users across pagination before submitting selected scope', async () => {
    const { startAdminUserSubscriptionJob } = await import('@/api/adminUsers')
    ;(startAdminUserSubscriptionJob as any).mockResolvedValue({
      data: { data: subscriptionJob({ status: 'completed', phase: 'completed', total_count: 2, processed_count: 2, success_count: 2 }) },
    })

    const { wrapper } = await mountAdminUsersView('/admin/users', (params: any) => ({
      items: params?.page === 2
        ? [
            {
              id: 9,
              username: 'carol',
              email: 'carol@example.net',
              role: 'user',
              auth_source: 'ldap',
              relay_user_id: 101,
              relay_auth_password: '',
              created_at: '2026-05-26T00:00:00Z',
              updated_at: '2026-05-26T01:00:00Z',
            },
          ]
        : [
            {
              id: 7,
              username: 'alice',
              email: 'alice@example.com',
              role: 'user',
              auth_source: 'ldap',
              relay_user_id: 42,
              relay_auth_password: 'encrypted-relay-password-ciphertext',
              created_at: '2026-05-26T00:00:00Z',
              updated_at: '2026-05-26T01:00:00Z',
            },
          ],
      total: 40,
      page: params?.page ?? 1,
      page_size: params?.page_size ?? 20,
    }))

    await clickAdminUsersPage(wrapper, 'next')
    await setElementCheckbox(wrapper, 'select-user-9')
    await clickAdminUsersPage(wrapper, 'prev')
    await setElementCheckbox(wrapper, 'select-user-7')
    await selectElementOption(wrapper, 'subscription-provider', 'subscription-provider-option-3')
    await selectElementOption(wrapper, 'subscription-group', 'subscription-group-option-42')
    await openSubscriptionReview(wrapper)
    await wrapper.get('[data-testid="manage-subscriptions-submit"]').trigger('click')
    await flushPromises()

    expect(startAdminUserSubscriptionJob).toHaveBeenCalledWith({
      reviewed_revision: 'review-v1',
      scope: 'selected',
      user_ids: [9, 7],
      operation: 'add',
      provider_id: 3,
      group_id: '42',
      validity_days: 30,
    })
  })

  it('removes subscriptions for all mapped users only after explicit confirmation', async () => {
    const { startAdminUserSubscriptionJob } = await import('@/api/adminUsers')
    ;(startAdminUserSubscriptionJob as any).mockResolvedValue({
      data: { data: subscriptionJob({ status: 'completed', phase: 'completed', scope: 'all_mapped', operation: 'remove', total_count: 120, processed_count: 120, success_count: 120 }) },
    })

    const { wrapper } = await mountAdminUsersView()

    await selectElementOption(wrapper, 'subscription-scope', 'subscription-scope-option-all-mapped')
    await selectElementOption(wrapper, 'subscription-operation', 'subscription-operation-option-remove')
    await selectElementOption(wrapper, 'subscription-provider', 'subscription-provider-option-3')
    await selectElementOption(wrapper, 'subscription-group', 'subscription-group-option-42')
    await openSubscriptionReview(wrapper)
    expect((wrapper.get('[data-testid="manage-subscriptions-submit"]').element as HTMLButtonElement).disabled).toBe(true)

    await setElementCheckbox(wrapper, 'confirm-remove-subscription')
    await wrapper.get('[data-testid="manage-subscriptions-submit"]').trigger('click')
    await flushPromises()

    expect(startAdminUserSubscriptionJob).toHaveBeenCalledWith({
      reviewed_revision: 'review-v1',
      scope: 'all_mapped',
      operation: 'remove',
      provider_id: 3,
      group_id: '42',
    })
  })

  it('resets subscription quota for all mapped users only after explicit confirmation', async () => {
    const { startAdminUserSubscriptionJob } = await import('@/api/adminUsers')
    ;(startAdminUserSubscriptionJob as any).mockResolvedValue({
      data: { data: subscriptionJob({ status: 'completed', phase: 'completed', scope: 'all_mapped', operation: 'reset_quota', total_count: 120, processed_count: 120, success_count: 120 }) },
    })

    const { wrapper } = await mountAdminUsersView()

    await selectElementOption(wrapper, 'subscription-scope', 'subscription-scope-option-all-mapped')
    await selectElementOption(wrapper, 'subscription-operation', 'subscription-operation-option-reset-quota')
    await selectElementOption(wrapper, 'subscription-provider', 'subscription-provider-option-3')
    await selectElementOption(wrapper, 'subscription-group', 'subscription-group-option-42')
    await openSubscriptionReview(wrapper)
    expect((wrapper.get('[data-testid="manage-subscriptions-submit"]').element as HTMLButtonElement).disabled).toBe(true)

    await setElementCheckbox(wrapper, 'confirm-reset-subscription-quota')
    await wrapper.get('[data-testid="manage-subscriptions-submit"]').trigger('click')
    await flushPromises()

    expect(startAdminUserSubscriptionJob).toHaveBeenCalledWith({
      reviewed_revision: 'review-v1',
      scope: 'all_mapped',
      operation: 'reset_quota',
      provider_id: 3,
      group_id: '42',
    })
  })

  it('resets subscription quota for one selected user', async () => {
    const { startAdminUserSubscriptionJob } = await import('@/api/adminUsers')
    ;(startAdminUserSubscriptionJob as any).mockResolvedValue({
      data: { data: subscriptionJob({ status: 'completed', phase: 'completed', operation: 'reset_quota', total_count: 1, processed_count: 1, success_count: 1 }) },
    })

    const { wrapper } = await mountAdminUsersView()

    await setElementCheckbox(wrapper, 'select-user-7')
    await selectElementOption(wrapper, 'subscription-operation', 'subscription-operation-option-reset-quota')
    await selectElementOption(wrapper, 'subscription-provider', 'subscription-provider-option-3')
    await selectElementOption(wrapper, 'subscription-group', 'subscription-group-option-42')
    await openSubscriptionReview(wrapper)
    await setElementCheckbox(wrapper, 'confirm-reset-subscription-quota')
    await wrapper.get('[data-testid="manage-subscriptions-submit"]').trigger('click')
    await flushPromises()

    expect(startAdminUserSubscriptionJob).toHaveBeenCalledWith({
      reviewed_revision: 'review-v1',
      scope: 'selected',
      user_ids: [7],
      operation: 'reset_quota',
      provider_id: 3,
      group_id: '42',
    })
  })

  it('requires a fresh reset quota confirmation after the target scope changes', async () => {
    const { wrapper } = await mountAdminUsersView()

    await setElementCheckbox(wrapper, 'select-user-7')
    await selectElementOption(wrapper, 'subscription-operation', 'subscription-operation-option-reset-quota')
    await selectElementOption(wrapper, 'subscription-provider', 'subscription-provider-option-3')
    await selectElementOption(wrapper, 'subscription-group', 'subscription-group-option-42')
    await openSubscriptionReview(wrapper)
    await setElementCheckbox(wrapper, 'confirm-reset-subscription-quota')
    expect((wrapper.get('[data-testid="manage-subscriptions-submit"]').element as HTMLButtonElement).disabled).toBe(false)

    await selectElementOption(wrapper, 'subscription-scope', 'subscription-scope-option-all-mapped')
    await flushPromises()

    expect(wrapper.find('[data-testid="confirm-reset-subscription-quota"]').exists()).toBe(false)
    await openSubscriptionReview(wrapper)
    expect((wrapper.get('[data-testid="confirm-reset-subscription-quota"]').get('input').element as HTMLInputElement).checked).toBe(false)
    expect((wrapper.get('[data-testid="manage-subscriptions-submit"]').element as HTMLButtonElement).disabled).toBe(true)
  })

  it('reviews the entire filtered roster, including skipped and missing users, without starting a job', async () => {
    const { previewAdminUserSubscriptionJob, startAdminUserSubscriptionJob } = await import('@/api/adminUsers')
    const targets = Array.from({ length: 24 }, (_, index) => ({
      user_id: index + 1, username: 'member-' + (index + 1), relay_user_id: index < 22 ? index + 71 : null, missing: index === 23,
    }))
    ;(previewAdminUserSubscriptionJob as any).mockResolvedValue({ data: { data: { targets, revision: 'v2' } } })
    const { wrapper } = await mountAdminUsersView('/admin/users?department_id=dept-alpha&access_status=configured&q=member')
    await selectElementOption(wrapper, 'subscription-scope', 'subscription-scope-option-current-filter')
    const summary = wrapper.get('[data-testid="subscription-impact"]').text()
    expect(summary).toContain('dept-alpha')
    expect(summary).toContain('Configured')
    expect(summary).toContain('member')
    await openSubscriptionReview(wrapper)
    expect(previewAdminUserSubscriptionJob).toHaveBeenCalledWith({
      scope: 'current_filter', filters: { q: 'member', department_id: 'dept-alpha', access_status: 'configured' },
      provider_id: 3, group_id: '42', operation: 'add', validity_days: 30,
    })
    const review = wrapper.get('[data-testid="subscription-review"]')
    expect(review.text()).toContain('Group Alpha')
    expect(review.text()).toContain('24 users')
    expect(review.text()).toContain('22 linked')
    expect(review.text()).toContain('1 will be skipped')
    expect(review.text()).toContain('1 missing')
    await wrapper.get('[data-testid="subscription-review-roster"]').trigger('click')
    await flushPromises()
    await paginationButton(wrapper, 'subscription-roster-pagination', 'next').trigger('click')
    expect(review.text()).toContain('member-11')
    await wrapper.get('[data-testid="subscription-roster-search"]').setValue('member-23')
    expect(review.text()).toContain('member-23')
    await wrapper.get('[data-testid="subscription-review-back"]').trigger('click')
    await flushPromises()
    expect(startAdminUserSubscriptionJob).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="subscription-review"]').exists()).toBe(false)
  })

  it.each(['received', 'lost'])('tracks a %s receipt after history navigation dismisses the review', async result => {
    const { startAdminUserSubscriptionJob } = await import('@/api/adminUsers')
    const pending = deferred<any>()
    ;(startAdminUserSubscriptionJob as any).mockImplementationOnce(() => pending.promise)
    const { wrapper, router } = await mountAdminUsersView('/admin/users?q=previous')
    await router.push('/admin/users?q=current')
    await flushPromises()
    await selectElementOption(wrapper, 'subscription-scope', 'subscription-scope-option-current-filter')
    await openSubscriptionReview(wrapper)
    await wrapper.get('[data-testid="manage-subscriptions-submit"]').trigger('click')
    router.back()
    await flushPromises()
    expect(router.currentRoute.value.query.q).toBe('previous')
    expect(wrapper.find('[data-testid="subscription-review"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="subscription-review-open"]').attributes('disabled')).toBeDefined()
    await openSubscriptionReview(wrapper)
    expect(wrapper.find('[data-testid="subscription-review"]').exists()).toBe(false)
    expect(startAdminUserSubscriptionJob).toHaveBeenCalledWith(expect.objectContaining({
      filters: expect.objectContaining({ q: 'current' }), reviewed_revision: 'review-v1',
    }))
    if (result === 'lost') pending.reject(new Error('Lost response'))
    else pending.resolve({ data: { data: subscriptionJob({ id: 97, status: 'running' }) } })
    await flushPromises()
    expect(wrapper.text()).toContain(result === 'lost' ? 'Submission status is unknown' : 'Task #97')
    expect(wrapper.get('[data-testid="subscription-review-open"]').attributes('disabled')).toBeDefined()
    expect(startAdminUserSubscriptionJob).toHaveBeenCalledTimes(1)
  })

  it('warns when two users in a renewal share a binding, even across roster pages', async () => {
    const { previewAdminUserSubscriptionJob } = await import('@/api/adminUsers')
    const targets = Array.from({ length: 12 }, (_, index) => ({
      user_id: index + 1, relay_user_id: index === 11 ? 721 : index + 721,
    }))
    ;(previewAdminUserSubscriptionJob as any).mockResolvedValueOnce({ data: { data: { targets, revision: 'shared' } } })
    const { wrapper } = await mountAdminUsersView()
    await selectElementOption(wrapper, 'subscription-scope', 'subscription-scope-option-current-filter')
    await selectElementOption(wrapper, 'subscription-operation', 'subscription-operation-option-extend')
    await openSubscriptionReview(wrapper)
    const warning = wrapper.get('[data-testid="subscription-shared-bindings"]')
    expect(warning.text()).toContain('#721')
    expect(warning.text()).not.toContain('#722')
    expect(warning.text()).toContain('more than once')
  })

  it('requires a new roster and acknowledgement after a conflict and ignores duplicate confirmations', async () => {
    const { previewAdminUserSubscriptionJob, startAdminUserSubscriptionJob } = await import('@/api/adminUsers')
    const pending = deferred<any>()
    ;(startAdminUserSubscriptionJob as any).mockImplementationOnce(() => pending.promise)
    const { wrapper } = await mountAdminUsersView()
    await selectElementOption(wrapper, 'subscription-scope', 'subscription-scope-option-all-mapped')
    await selectElementOption(wrapper, 'subscription-operation', 'subscription-operation-option-remove')
    await openSubscriptionReview(wrapper)
    await setElementCheckbox(wrapper, 'confirm-remove-subscription')
    const submit = wrapper.get('[data-testid="manage-subscriptions-submit"]')
    await Promise.all([submit.trigger('click'), submit.trigger('click')])
    expect(startAdminUserSubscriptionJob).toHaveBeenCalledTimes(1)
    pending.reject({ response: { status: 409 } })
    await flushPromises()
    expect(wrapper.get('[data-testid="subscription-review"]').text()).toContain('changed')
    expect(wrapper.find('[data-testid="confirm-remove-subscription"]').exists()).toBe(false)
    ;(previewAdminUserSubscriptionJob as any).mockResolvedValueOnce({ data: { data: {
      targets: [{ user_id: 8, relay_user_id: 105 }], revision: 'review-v2',
    } } })
    await wrapper.get('[data-testid="subscription-review-reload"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="manage-subscriptions-submit"]').attributes('disabled')).toBeDefined()
    expect(startAdminUserSubscriptionJob).toHaveBeenCalledTimes(1)
    ;(startAdminUserSubscriptionJob as any).mockResolvedValueOnce({
      data: { data: subscriptionJob({ status: 'completed', total_count: 1, processed_count: 1, success_count: 1 }) },
    })
    await setElementCheckbox(wrapper, 'confirm-remove-subscription')
    await wrapper.get('[data-testid="manage-subscriptions-submit"]').trigger('click')
    await flushPromises()
    expect(startAdminUserSubscriptionJob).toHaveBeenLastCalledWith(expect.objectContaining({ reviewed_revision: 'review-v2' }))
  })

  it('never starts a job from an empty or expired preview', async () => {
    const { previewAdminUserSubscriptionJob, startAdminUserSubscriptionJob } = await import('@/api/adminUsers')
    const pending = deferred<any>()
    ;(previewAdminUserSubscriptionJob as any).mockImplementationOnce(() => pending.promise)
      .mockResolvedValueOnce({ data: { data: { targets: [], revision: 'v2' } } })
    const { wrapper } = await mountAdminUsersView()
    await selectElementOption(wrapper, 'subscription-scope', 'subscription-scope-option-all-mapped')
    await openSubscriptionReview(wrapper)
    await wrapper.get('[data-testid="subscription-review-back"]').trigger('click')
    await openSubscriptionReview(wrapper)
    pending.resolve({ data: { data: { targets: [{ user_id: 7, relay_user_id: 14 }], revision: 'v1' } } })
    await flushPromises()
    expect(wrapper.get('[data-testid="manage-subscriptions-submit"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-testid="subscription-review"]').text()).toContain('0 users')
    expect(startAdminUserSubscriptionJob).not.toHaveBeenCalled()
  })

  it('searches and pages past the sixth failure, retaining context after looking at a user', async () => {
    const { getLatestAdminUserSubscriptionJob } = await import('@/api/adminUsers')
    const results = Array.from({ length: 14 }, (_, index) => ({
      user_id: index + 1, username: index === 9 ? 'sarah' : 'member-' + index,
      email: 'member-' + index + '@example.com', status: index < 10 ? 'failed' : 'success', message: 'Details ' + index,
    }))
    ;(getLatestAdminUserSubscriptionJob as any).mockResolvedValue({ data: { data: subscriptionJob({
      results, total_count: 14, processed_count: 14, success_count: 4, failed_count: 10, status: 'completed',
    }) } })
    const { wrapper } = await mountAdminUsersView()
    await wrapper.get('[data-testid="subscription-failures"]').trigger('click')
    await flushPromises()
    await paginationButton(wrapper, 'subscription-results-pagination', 'next').trigger('click')
    expect(wrapper.find('[data-testid="subscription-result-11"]').exists()).toBe(false)
    await wrapper.get('[data-testid="subscription-result-10"] button').trigger('click')
    await flushPromises()
    const detail = wrapper.get('[data-testid="subscription-result-detail"]')
    expect(detail.text()).toContain('sarah')
    expect(detail.text()).toContain('Details 9')
    expect(detail.text()).toContain('Group Alpha')
    await wrapper.get('[data-testid="subscription-results-back"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="subscription-result-10"]').text()).toContain('sarah')
    await wrapper.get('[data-testid="subscription-results-search"]').setValue('SARAH')
    expect(wrapper.get('[data-testid="subscription-result-10"]').text()).toContain('sarah')
    expect(wrapper.find('[data-testid="subscription-result-8"]').exists()).toBe(false)
    await wrapper.get('[data-testid="subscription-results-search"]').setValue('member-12@')
    expect(wrapper.find('[data-testid="subscription-result-13"]').exists()).toBe(false)
    await selectElementOption(wrapper, 'subscription-results-status', 'subscription-status-success')
    expect(wrapper.get('[data-testid="subscription-result-13"]').text()).toContain('member-12')
  })

  it('does not mistake an earlier task or an empty lookup for a lost submission receipt', async () => {
    const { getLatestAdminUserSubscriptionJob, startAdminUserSubscriptionJob } = await import('@/api/adminUsers')
    const previous = subscriptionJob({ id: 43, status: 'completed', processed_count: 1, success_count: 1 })
    ;(getLatestAdminUserSubscriptionJob as any).mockResolvedValue({ data: { data: previous } })
    ;(startAdminUserSubscriptionJob as any).mockRejectedValueOnce(new Error('Connection lost'))
    const { wrapper } = await mountAdminUsersView()
    await setElementCheckbox(wrapper, 'select-user-7')
    await openSubscriptionReview(wrapper)
    await wrapper.get('[data-testid="manage-subscriptions-submit"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="subscription-job"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="subscription-checked"]').exists()).toBe(false)
    const check = async () => {
      await wrapper.get('[data-testid="subscription-recheck"]').trigger('click')
      await flushPromises()
      expect(wrapper.text()).toContain('Submission status is unknown')
      expect(wrapper.get('[data-testid="subscription-review-open"]').attributes('disabled')).toBeDefined()
    }
    await check()
    expect(wrapper.get('[data-testid="subscription-job"]').text()).toContain('Task #43')
    ;(getLatestAdminUserSubscriptionJob as any).mockResolvedValueOnce({ data: { data: null } })
    await check()
    expect(wrapper.text()).toContain('No task was found')
    expect(wrapper.find('[data-testid="subscription-job"]').exists()).toBe(false)
    await wrapper.get('[data-testid="subscription-checked"]').trigger('click')
    expect(wrapper.get('[data-testid="subscription-review-open"]').attributes('disabled')).toBeUndefined()
    expect(startAdminUserSubscriptionJob).toHaveBeenCalledTimes(1)
    expect(getLatestAdminUserSubscriptionJob).toHaveBeenCalledTimes(3)
  })

  it.each(['empty', 'running', 'completed'])('rechecks a failed initial job lookup without resubmitting (%s)', async status => {
    vi.useFakeTimers()
    const { getLatestAdminUserSubscriptionJob, getAdminUserSubscriptionJob, startAdminUserSubscriptionJob,
      previewAdminUserSubscriptionJob } = await import('@/api/adminUsers')
    const retry = deferred<any>()
    vi.mocked(getLatestAdminUserSubscriptionJob)
      .mockRejectedValueOnce(new Error('Offline'))
      .mockReturnValueOnce(retry.promise)
    const { wrapper, listAdminUsers } = await mountAdminUsersView()
    await vi.advanceTimersByTimeAsync(3000)
    expect(getLatestAdminUserSubscriptionJob).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('Could not check the latest subscription task')
    expect(wrapper.text()).not.toContain('Submission status is unknown')
    expect(wrapper.find('[data-testid="subscription-job"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="admin-users-subscription-toggle"]').attributes('aria-expanded')).toBe('true')
    await selectElementOption(wrapper, 'admin-users-access-status-filter', 'admin-users-access-status-option-disabled')
    expect(listAdminUsers).toHaveBeenLastCalledWith(expect.objectContaining({ access_status: 'disabled' }))
    await setElementCheckbox(wrapper, 'select-user-7')
    expect(wrapper.get('[data-testid="subscription-review-open"]').attributes('disabled')).toBeUndefined()

    const recheck = wrapper.get('[data-testid="subscription-recheck"]')
    expect(recheck.text()).toBe('Check latest task')
    await recheck.trigger('click')
    await recheck.trigger('click')
    expect(getLatestAdminUserSubscriptionJob).toHaveBeenCalledTimes(2)
    const task = status === 'empty' ? null : subscriptionJob({ id: 74, status, total_count: 3 })
    retry.resolve({ data: { data: task } })
    await flushPromises()
    expect(wrapper.find('[data-testid="subscription-recheck"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Could not check the latest subscription task')
    expect(wrapper.find('[data-testid="subscription-job"]').exists()).toBe(status !== 'empty')
    expect(wrapper.get('[data-testid="subscription-review-open"]').attributes('disabled') !== undefined).toBe(status === 'running')
    vi.mocked(getAdminUserSubscriptionJob).mockResolvedValueOnce({
      data: { data: subscriptionJob({ id: 74, status: 'completed', total_count: 3, processed_count: 3 }) },
    } as any)
    await vi.advanceTimersByTimeAsync(1500)
    if (status === 'running') expect(getAdminUserSubscriptionJob).toHaveBeenCalledExactlyOnceWith(74)
    else expect(getAdminUserSubscriptionJob).not.toHaveBeenCalled()
    expect(getLatestAdminUserSubscriptionJob).toHaveBeenCalledTimes(2)
    expect(startAdminUserSubscriptionJob).not.toHaveBeenCalled()
    expect(previewAdminUserSubscriptionJob).not.toHaveBeenCalled()
  })

  it('keeps latest lookup errors retryable and distinguishes a confirmed empty response', async () => {
    const { getLatestAdminUserSubscriptionJob, startAdminUserSubscriptionJob } = await import('@/api/adminUsers')
    vi.mocked(getLatestAdminUserSubscriptionJob)
      .mockRejectedValueOnce(new Error('network'))
      .mockRejectedValueOnce(new Error('network'))
      .mockResolvedValueOnce({ data: { data: null } } as any)
    const { wrapper } = await mountAdminUsersView()
    const recheck = () => wrapper.get('[data-testid="subscription-recheck"]')
    await recheck().trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Could not check the latest subscription task')
    await recheck().trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="subscription-recheck"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="subscription-checked"]').exists()).toBe(false)
    expect(getLatestAdminUserSubscriptionJob).toHaveBeenCalledTimes(3)
    expect(startAdminUserSubscriptionJob).not.toHaveBeenCalled()
  })

  it('rechecks progress by job id after a polling failure even if the user changes filters', async () => {
    vi.useFakeTimers()
    const { getAdminUserSubscriptionJob, getLatestAdminUserSubscriptionJob, startAdminUserSubscriptionJob } = await import('@/api/adminUsers')
    ;(getLatestAdminUserSubscriptionJob as any).mockResolvedValue({
      data: { data: subscriptionJob({ id: 73, status: 'running', total_count: 3, processed_count: 1 }) },
    })
    ;(getAdminUserSubscriptionJob as any).mockRejectedValueOnce(new Error('Read unavailable')).mockResolvedValueOnce({
      data: { data: subscriptionJob({ id: 73, status: 'completed', total_count: 3, processed_count: 3, success_count: 3 }) },
    })
    const { wrapper } = await mountAdminUsersView()
    await selectElementOption(wrapper, 'admin-users-access-status-filter', 'admin-users-access-status-option-disabled')
    await vi.advanceTimersByTimeAsync(1500)
    await flushPromises()
    expect(wrapper.text()).toContain('Read unavailable')
    await wrapper.get('[data-testid="subscription-recheck"]').trigger('click')
    await flushPromises()
    expect(getAdminUserSubscriptionJob).toHaveBeenNthCalledWith(2, 73)
    expect(wrapper.text()).toContain('Completed: 3 succeeded')
    expect(startAdminUserSubscriptionJob).not.toHaveBeenCalled()
  })

  it('recovers the latest running subscription job on mount and keeps polling it', async () => {
    vi.useFakeTimers()
    const { getAdminUserSubscriptionJob, getLatestAdminUserSubscriptionJob } = await import('@/api/adminUsers')
    ;(getLatestAdminUserSubscriptionJob as any).mockResolvedValue({
      data: { data: subscriptionJob({ id: 44, status: 'running', phase: 'processing', total_count: 3, processed_count: 1 }) },
    })
    ;(getAdminUserSubscriptionJob as any).mockResolvedValue({
      data: { data: subscriptionJob({ id: 44, status: 'completed', phase: 'completed', total_count: 3, processed_count: 3, success_count: 2, skipped_count: 1 }) },
    })

    const { wrapper } = await mountAdminUsersView()

    expect(wrapper.text()).toContain('Processing: 1 / 3')

    await vi.advanceTimersByTimeAsync(1500)
    await flushPromises()

    expect(getAdminUserSubscriptionJob).toHaveBeenCalledWith(44)
    expect(wrapper.text()).toContain('Completed: 2 succeeded, 1 skipped, 0 failed')
  })

  it('keeps a polling error visible without permanently locking the subscription panel open', async () => {
    vi.useFakeTimers()
    const { getAdminUserSubscriptionJob, getLatestAdminUserSubscriptionJob } = await import('@/api/adminUsers')
    ;(getLatestAdminUserSubscriptionJob as any).mockResolvedValue({
      data: { data: subscriptionJob({ id: 47, status: 'running', phase: 'processing', total_count: 3, processed_count: 1 }) },
    })
    ;(getAdminUserSubscriptionJob as any).mockRejectedValue(new Error('subscription polling unavailable'))

    const { wrapper } = await mountAdminUsersView()

    expect(wrapper.get('[data-testid="admin-users-subscription-toggle"]').attributes('disabled')).toBeDefined()

    await vi.advanceTimersByTimeAsync(1500)
    await flushPromises()

    expect(wrapper.text()).toContain('subscription polling unavailable')
    expect(wrapper.get('[data-testid="admin-users-subscription-tools"]').attributes('style')).toBe('')
    expect(wrapper.get('[data-testid="admin-users-subscription-toggle"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.get('[data-testid="admin-users-subscription-toggle"]').text()).toBe('Hide')

    await wrapper.get('[data-testid="admin-users-subscription-toggle"]').trigger('click')
    expect(wrapper.get('[data-testid="admin-users-subscription-tools"]').attributes('style')).toContain('display: none')
  })

  it('shows the latest completed subscription job on mount without polling it', async () => {
    vi.useFakeTimers()
    const { getAdminUserSubscriptionJob, getLatestAdminUserSubscriptionJob } = await import('@/api/adminUsers')
    ;(getLatestAdminUserSubscriptionJob as any).mockResolvedValue({
      data: { data: subscriptionJob({ id: 46, status: 'completed', phase: 'completed', total_count: 2, processed_count: 2, success_count: 2 }) },
    })

    const { wrapper } = await mountAdminUsersView()

    expect(wrapper.text()).toContain('Completed: 2 succeeded, 0 skipped, 0 failed')
    expect(wrapper.text()).toContain('2 / 2')
    expect(wrapper.get('[data-testid="admin-users-subscription-tools"]').attributes('style')).toContain('display: none')
    expect(wrapper.get('[data-testid="admin-users-subscription-toggle"]').text()).toBe('Subscription management')

    await wrapper.get('[data-testid="admin-users-subscription-toggle"]').trigger('click')
    expect(wrapper.get('[data-testid="admin-users-subscription-tools"]').attributes('style')).toBe('')
    expect(wrapper.get('[data-testid="admin-users-subscription-toggle"]').text()).toBe('Hide')

    await wrapper.get('[data-testid="admin-users-subscription-toggle"]').trigger('click')
    expect(wrapper.get('[data-testid="admin-users-subscription-tools"]').attributes('style')).toContain('display: none')

    await vi.advanceTimersByTimeAsync(1500)
    await flushPromises()

    expect(getAdminUserSubscriptionJob).not.toHaveBeenCalled()
  })

  it('shows failed subscription results first on the initial six-row page', async () => {
    const { getLatestAdminUserSubscriptionJob } = await import('@/api/adminUsers')
    ;(getLatestAdminUserSubscriptionJob as any).mockResolvedValue({
      data: {
        data: subscriptionJob({
          status: 'completed',
          phase: 'completed',
          total_count: 8,
          processed_count: 8,
          success_count: 7,
          failed_count: 1,
          results: [
            ...Array.from({ length: 7 }, (_, index) => ({
              user_id: index + 1,
              username: `success-${index + 1}`,
              status: 'success',
            })),
            { user_id: 8, username: 'failed-8', status: 'failed', message: 'assignment failed' },
          ],
        }),
      },
    })

    const { wrapper } = await mountAdminUsersView()
    const results = wrapper.findAll('[data-testid^="subscription-result-"]')

    expect(results).toHaveLength(6)
    expect(results.map((result) => result.attributes('data-testid'))).toEqual([
      'subscription-result-8',
      'subscription-result-1',
      'subscription-result-2',
      'subscription-result-3',
      'subscription-result-4',
      'subscription-result-5',
    ])
    expect(results[0].text()).toContain('assignment failed')
  })

  it('disables selection controls while a subscription job is active and keeps polling', async () => {
    vi.useFakeTimers()
    const { getAdminUserSubscriptionJob, getLatestAdminUserSubscriptionJob } = await import('@/api/adminUsers')
    ;(getLatestAdminUserSubscriptionJob as any).mockResolvedValue({
      data: { data: subscriptionJob({ id: 45, status: 'running', phase: 'processing', total_count: 2, processed_count: 1 }) },
    })
    ;(getAdminUserSubscriptionJob as any).mockResolvedValue({
      data: { data: subscriptionJob({ id: 45, status: 'running', phase: 'processing', total_count: 2, processed_count: 1 }) },
    })

    const { wrapper } = await mountAdminUsersView()

    expect(wrapper.get('[data-testid="admin-users-subscription-tools"]').attributes('style')).toBe('')
    expect(wrapper.get('[data-testid="admin-users-subscription-toggle"]').text()).toBe('Hide')

    expect((wrapper.get('[data-testid="select-user-7"]').get('input').element as HTMLInputElement).disabled).toBe(true)
    expect((wrapper.get('[data-testid="select-all-users"]').get('input').element as HTMLInputElement).disabled).toBe(true)

    await vi.advanceTimersByTimeAsync(1500)
    await flushPromises()

    expect(getAdminUserSubscriptionJob).toHaveBeenCalledWith(45)
    expect(wrapper.text()).toContain('Processing: 1 / 2')
  })
})
