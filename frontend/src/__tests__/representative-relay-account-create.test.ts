import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import {
  confirmRepresentativeAccountPool,
  confirmRepresentativeRelayRename,
  createRepresentativeRelayAccount,
  createRepresentativeRelayAccounts,
  getRepresentativeRelayNavigation,
  getRepresentativeRelayPlan,
  getRepresentativeRelayPool,
  getRepresentativePoolOperation,
  listPendingRepresentativePoolOperations,
  listRepresentativeRelayGroups,
  previewRepresentativeAccountPool,
  previewRepresentativeRelayRename,
} from '@/api/representativeRelayAccounts'
import { clearBrowserSession, replaceBrowserSession } from '@/auth/browserSession'
import RepresentativeRelayAccountsView from '@/views/RepresentativeRelayAccountsView.vue'
import { createPinia, disposePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import AppSidebar from '@/components/AppSidebar.vue'
import App from '@/App.vue'
import { getMe } from '@/api/auth'
import { installAuthNavigationGuards } from '@/router/authGuard'
import { AxiosHeaders, type AxiosResponse } from 'axios'
import type { ApiResponse, User } from '@/types'

vi.mock('@/api/auth', () => ({
  getMe: vi.fn(),
  login: vi.fn(),
  devLogin: vi.fn(),
  completeOIDC: vi.fn(),
}))
import { useAuthStore } from '@/stores/auth'

vi.mock('@/api/representativeRelayAccounts', () => ({
  confirmRepresentativeAccountPool: vi.fn(),
  confirmRepresentativeRelayRename: vi.fn(),
  createRepresentativeRelayAccount: vi.fn(),
  createRepresentativeRelayAccounts: vi.fn(),
  getRepresentativeRelayNavigation: vi.fn(),
  getRepresentativeRelayPlan: vi.fn(),
  getRepresentativeRelayPool: vi.fn(),
  getRepresentativePoolOperation: vi.fn(),
  listPendingRepresentativePoolOperations: vi.fn(),
  getRepresentativeRelayAccountDetail: vi.fn(),
  listRepresentativeRelayGroups: vi.fn(),
  previewRepresentativeAccountPool: vi.fn(),
  previewRepresentativeRelayRename: vi.fn(),
  saveRepresentativeRelayDraft: vi.fn(),
}))

vi.mock('@/api/workItems', () => ({
  getWorkItemCounts: vi.fn().mockResolvedValue({ data: { data: { total_count: 0 } } }),
}))

const group = {
  provider_id: 2, provider_name: 'Example Relay', group_id: '7', platform: 'openai', department_name: 'Group Alpha',
}
const pool = {
  group_name: 'Group Alpha', revision: '2026-12-23T00:00:00Z', editable: true,
  create_api_key_account: true, accounts: [],
}
const receiptActor: User = { id: 2, username: 'alice', email: 'alice@example.com', role: 'user', auth_source: 'ldap' }
const secondReceiptActor: User = { id: 3, username: 'bob', email: 'bob@example.org', role: 'user', auth_source: 'ldap' }

function mountView(planning = false) {
  const pinia = createPinia()
  useAuthStore(pinia).user = receiptActor
  return mount(RepresentativeRelayAccountsView, {
    props: { planning },
    global: {
      plugins: [pinia],
      stubs: {
        AppLayout: { template: '<main><slot /></main>' },
        ElSelect: true,
        ElOption: true,
        teleport: true,
      },
    },
  })
}

function deferProfile() {
  let resolve!: (user: User) => void
  let reject!: (cause: unknown) => void
  const promise = new Promise<AxiosResponse<ApiResponse<User>>>((finish, fail) => {
    reject = fail
    resolve = (user) => finish({
      status: 200, statusText: 'OK', config: { headers: new AxiosHeaders() },
      headers: {}, data: { code: 200, data: user },
    })
  })
  vi.mocked(getMe).mockReturnValueOnce(promise)
  return { resolve, reject }
}

function mountReceiptRoute() {
  const pinia = createPinia()
  useAuthStore(pinia)
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: { template: '<div />' }, meta: { public: true } },
      { path: '/relay-accounts', name: 'RepresentativeRelayAccounts', component: RepresentativeRelayAccountsView },
      ...['/usage', '/user', '/work-items', '/login'].map((path) => ({
        path, component: { template: '<div>Other route</div>' }, meta: { public: path === '/login' },
      })),
    ],
  })
  const disposeGuards = installAuthNavigationGuards(router)
  const view = mount(App, { global: { plugins: [pinia, router] } })
  return {
    router,
    view,
    dispose() {
      view.unmount()
      disposeGuards()
      disposePinia(pinia)
      clearBrowserSession()
    },
  }
}

it('shares receipt navigation when a directly opened route hydrates after mount', async () => {
  replaceBrowserSession({ accessToken: 'receipt-cold-start', refreshToken: null })
  const profile = deferProfile()
  const operation = { operation_key: 'pending-fixture-operation' }
  const other = { operation_key: 'another-fixture-operation' }
  vi.mocked(listRepresentativeRelayGroups).mockResolvedValue([])
  vi.mocked(listPendingRepresentativePoolOperations)
    .mockResolvedValueOnce([operation, other])
    .mockResolvedValueOnce([other])
    .mockResolvedValue([])
  vi.mocked(getRepresentativeRelayNavigation).mockResolvedValue({ has_groups: false, has_pending_operations: true })
  vi.mocked(getRepresentativePoolOperation).mockResolvedValue('committed')
  const { router, view, dispose } = mountReceiptRoute()
  try {
    await router.push('/relay-accounts')
    await flushPromises()
    expect(view.text()).toContain('Relay Accounts')
    expect(getMe).toHaveBeenCalledTimes(1)
    expect(listRepresentativeRelayGroups).not.toHaveBeenCalled()
    expect(listPendingRepresentativePoolOperations).not.toHaveBeenCalled()
    expect(getRepresentativeRelayNavigation).not.toHaveBeenCalled()

    profile.resolve(receiptActor)
    await flushPromises()
    expect(view.get('aside a[href="/relay-accounts"]').text()).toContain('Check account pool results')
    expect(getRepresentativeRelayNavigation).not.toHaveBeenCalled()
    await view.findAll('main button').find((button) => button.text().includes('Check account pool result'))!.trigger('click')
    await flushPromises()
    expect(view.get('aside a[href="/relay-accounts"]').text()).toContain('Check account pool results')
    expect(view.get('main').text()).not.toContain('pending-')
    await view.findAll('main button').find((button) => button.text().includes('another-'))!.trigger('click')
    await flushPromises()
    expect(view.find('aside a[href="/relay-accounts"]').exists()).toBe(false)
    expect(getRepresentativePoolOperation).toHaveBeenNthCalledWith(1, operation.operation_key)
    expect(getRepresentativePoolOperation).toHaveBeenNthCalledWith(2, other.operation_key)
    expect(getRepresentativeRelayNavigation).not.toHaveBeenCalled()
    expect(confirmRepresentativeAccountPool).not.toHaveBeenCalled()
  } finally {
    dispose()
  }
})

it('retries failed profile hydration before requesting representative data', async () => {
  replaceBrowserSession({ accessToken: 'receipt-profile-retry', refreshToken: null })
  const failed = deferProfile()
  const recovered = deferProfile()
  vi.mocked(listRepresentativeRelayGroups).mockResolvedValue([])
  vi.mocked(listPendingRepresentativePoolOperations).mockResolvedValue([{ operation_key: 'recovered-fixture' }])
  const { router, view, dispose } = mountReceiptRoute()
  try {
    await router.push('/relay-accounts')
    failed.reject({ response: { status: 503 } })
    await flushPromises()
    expect(view.get('main').text()).toContain('Could not load your profile.')
    expect(listRepresentativeRelayGroups).not.toHaveBeenCalled()
    expect(listPendingRepresentativePoolOperations).not.toHaveBeenCalled()
    expect(getRepresentativeRelayNavigation).not.toHaveBeenCalled()

    await view.findAll('main button').find(button => button.text() === 'Retry')!.trigger('click')
    await flushPromises()
    expect(getMe).toHaveBeenCalledTimes(2)
    expect(listPendingRepresentativePoolOperations).not.toHaveBeenCalled()
    recovered.resolve(receiptActor)
    await flushPromises()
    expect(view.get('aside a[href="/relay-accounts"]').text()).toContain('Check account pool results')
    expect(view.get('main').text()).toContain('recovere')
    expect(listRepresentativeRelayGroups).toHaveBeenCalledTimes(1)
    expect(listPendingRepresentativePoolOperations).toHaveBeenCalledTimes(1)
    expect(getRepresentativeRelayNavigation).not.toHaveBeenCalled()
  } finally {
    dispose()
  }
})

it.each([
  ['logout', null],
  ['account replacement', secondReceiptActor],
  ['same-account sign-in', receiptActor],
] as const)('retains only the current receipt list after %s', async (transition, nextActor) => {
  replaceBrowserSession({ accessToken: 'receipt-first-token', refreshToken: null })
  const first = deferProfile()
  const second = nextActor ? deferProfile() : null
  const oldList = deferredList()
  vi.mocked(listRepresentativeRelayGroups).mockResolvedValue([])
  vi.mocked(listPendingRepresentativePoolOperations)
    .mockReturnValueOnce(oldList.promise)
    .mockResolvedValue([{ operation_key: 'current-fixture-operation' }])
  const { router, view, dispose } = mountReceiptRoute()
  try {
    await router.push('/relay-accounts')
    first.resolve(receiptActor)
    await flushPromises()
    expect(listPendingRepresentativePoolOperations).toHaveBeenCalledTimes(1)

    if (nextActor) {
      replaceBrowserSession({ accessToken: transition === 'same-account sign-in' ? 'receipt-first-token' : 'receipt-other-token', refreshToken: null })
      await flushPromises()
      expect(listPendingRepresentativePoolOperations).toHaveBeenCalledTimes(1)
      second!.resolve(nextActor)
      await flushPromises()
    } else {
      clearBrowserSession()
      await flushPromises()
    }
    oldList.resolve([{ operation_key: 'previous-fixture-operation' }])
    await flushPromises()
    expect(view.text()).not.toContain('previous')
    if (nextActor) {
      expect(view.get('main').text()).toContain('current-')
      expect(view.get('aside a[href="/relay-accounts"]').text()).toContain('Check account pool results')
      expect(listPendingRepresentativePoolOperations).toHaveBeenCalledTimes(2)
    } else {
      expect(view.find('aside a[href="/relay-accounts"]').exists()).toBe(false)
      expect(listPendingRepresentativePoolOperations).toHaveBeenCalledTimes(1)
    }
    expect(getRepresentativeRelayNavigation).not.toHaveBeenCalled()
    expect(confirmRepresentativeAccountPool).not.toHaveBeenCalled()
  } finally {
    dispose()
  }
})

it('starts a new receipt list on return to the route and discards the list from the page left behind', async () => {
  replaceBrowserSession({ accessToken: 'receipt-route-change', refreshToken: null })
  const profile = deferProfile()
  const oldList = deferredList()
  vi.mocked(listRepresentativeRelayGroups).mockResolvedValue([])
  vi.mocked(listPendingRepresentativePoolOperations).mockReturnValueOnce(oldList.promise).mockResolvedValue([])
  const { router, view, dispose } = mountReceiptRoute()
  try {
    await router.push('/relay-accounts')
    profile.resolve(receiptActor)
    await flushPromises()
    await router.push('/usage')
    await router.push('/relay-accounts')
    await flushPromises()
    oldList.resolve([{ operation_key: 'previous-fixture-operation' }])
    await flushPromises()
    expect(getMe).toHaveBeenCalledTimes(1)
    expect(listPendingRepresentativePoolOperations).toHaveBeenCalledTimes(2)
    expect(view.get('main').text()).not.toContain('previous')
    expect(view.find('aside a[href="/relay-accounts"]').exists()).toBe(false)
    expect(getRepresentativeRelayNavigation).not.toHaveBeenCalled()
  } finally {
    dispose()
  }
})

it('starts no receipt reads if the route was left before profile hydration', async () => {
  replaceBrowserSession({ accessToken: 'receipt-leave-before-profile', refreshToken: null })
  const profile = deferProfile()
  vi.mocked(listRepresentativeRelayGroups).mockResolvedValue([])
  const { router, view, dispose } = mountReceiptRoute()
  try {
    await router.push('/relay-accounts')
    expect(view.get('main').text()).toContain('Relay Accounts')
    await router.push('/usage')
    profile.resolve(receiptActor)
    await flushPromises()
    expect(listRepresentativeRelayGroups).not.toHaveBeenCalled()
    expect(listPendingRepresentativePoolOperations).not.toHaveBeenCalled()
    await router.push('/relay-accounts')
    await flushPromises()
    expect(getMe).toHaveBeenCalledTimes(1)
    expect(listRepresentativeRelayGroups).toHaveBeenCalledTimes(1)
    expect(listPendingRepresentativePoolOperations).toHaveBeenCalledTimes(1)
    expect(getRepresentativeRelayNavigation).not.toHaveBeenCalled()
  } finally {
    dispose()
  }
})

function deferredList() {
  let resolve!: (operations: Array<{ operation_key: string }>) => void
  const promise = new Promise<Array<{ operation_key: string }>>((finish) => { resolve = finish })
  return { promise, resolve }
}

it('reviews a rename before confirming it for the selected group', async () => {
  const renamed = 'Reviewed Group Alpha'
  const review = { group_id: group.group_id, current_name: pool.group_name, new_name: renamed, fingerprint: 'reviewed-group-name' }
  vi.mocked(getRepresentativeRelayPlan)
    .mockResolvedValueOnce({ ...pool, planned_members: [{ user_id: 12, username: 'fixture-member' }], rename_available: true })
    .mockResolvedValue({ ...pool, group_name: renamed, planned_members: [{ user_id: 12, username: 'fixture-member' }], rename_available: true })
  vi.mocked(previewRepresentativeRelayRename).mockResolvedValue(review)

  const view = mountView(true)
  try {
    await flushPromises()
    expect(view.text()).toContain('Members in the saved plan')
    expect(view.text()).toContain('fixture-member')
    expect(view.text()).not.toContain('Create API key account')
    await view.findAll('button').find((button) => button.text() === 'Rename this group')!.trigger('click')
    await view.get('input[aria-label="New name"]').setValue(renamed)
    await view.findAll('button').find((button) => button.text() === 'Review name change')!.trigger('click')
    await flushPromises()
    expect(previewRepresentativeRelayRename).toHaveBeenCalledExactlyOnceWith(group, renamed)
    expect(confirmRepresentativeRelayRename).not.toHaveBeenCalled()
    await view.findAll('button').find((button) => button.text() === 'Confirm rename')!.trigger('click')
    await flushPromises()
    expect(confirmRepresentativeRelayRename).toHaveBeenCalledExactlyOnceWith(group, review, expect.any(String))
    expect(getRepresentativeRelayPlan).toHaveBeenCalledTimes(2)
    expect(view.text()).toContain(renamed)
  } finally {
    view.unmount()
  }
})

it('reloads the selected group when switching from its accounts page to its planning page', async () => {
  vi.mocked(getRepresentativeRelayPool).mockResolvedValue(pool)
  vi.mocked(getRepresentativeRelayPlan).mockResolvedValue({
    ...pool, planned_members: [{ user_id: 12, username: 'fixture-planned-member' }], rename_available: true,
  })
  const view = mountView()
  try {
    await flushPromises()
    expect(getRepresentativeRelayPool).toHaveBeenCalledExactlyOnceWith(group)
    await view.setProps({ planning: true })
    await flushPromises()
    expect(getRepresentativeRelayPlan).toHaveBeenCalledExactlyOnceWith(group)
    expect(view.text()).toContain('fixture-planned-member')
    expect(view.text()).toContain('Rename this group')
    await view.setProps({ planning: false })
    await flushPromises()
    expect(getRepresentativeRelayPool).toHaveBeenCalledTimes(2)
    expect(view.text()).not.toContain('fixture-planned-member')
  } finally {
    view.unmount()
  }
})

it('keeps the pending group options when changing pages before selection', async () => {
  let resolveGroups!: (groups: Array<typeof group>) => void
  vi.mocked(listRepresentativeRelayGroups).mockReturnValueOnce(new Promise((resolve) => { resolveGroups = resolve }))
  vi.mocked(getRepresentativeRelayPlan).mockResolvedValue({ ...pool, planned_members: [], rename_available: true })
  const view = mountView()
  try {
    await view.setProps({ planning: true })
    resolveGroups([group])
    await flushPromises()
    expect(listRepresentativeRelayGroups).toHaveBeenCalledTimes(1)
    expect(getRepresentativeRelayPool).not.toHaveBeenCalled()
    expect(getRepresentativeRelayPlan).toHaveBeenCalledExactlyOnceWith(group)
    expect(view.text()).toContain('Rename this group')
  } finally {
    view.unmount()
  }
})

beforeEach(() => {
  vi.resetAllMocks()
  vi.mocked(listRepresentativeRelayGroups).mockResolvedValue([group])
  vi.mocked(listPendingRepresentativePoolOperations).mockResolvedValue([])
})

it('does not offer creation when the current group lacks the capability', async () => {
  vi.mocked(getRepresentativeRelayPool).mockResolvedValue({ ...pool, create_api_key_account: false })
  const view = mountView()
  await flushPromises()
  expect(view.text()).not.toContain('Create API key account')
  expect(view.text()).not.toContain('Preview account pool changes')
  view.unmount()
})

it('shows the authorized relationship impact and the administrator review requirement', async () => {
  const shared = { id: 25, name: 'Shared account', type: 'oauth', status: 'active', attached: true, desired: true, group_priority: 2 }
  vi.mocked(getRepresentativeRelayPool).mockResolvedValue({ ...pool, preview_account_pool: true, accounts: [shared] })
  const review = {
    operation_key: 'fixture-operation', binding: 'fixture-binding', expires_at: '2026-12-28T10:00:00Z',
    changes: [{ account_id: 25, account_name: shared.name, group_id: group.group_id, group_name: 'Group Alpha', before: 2, after: null }],
  }
  vi.mocked(previewRepresentativeAccountPool).mockResolvedValue(review)
  const view = mountView()
  try {
    await flushPromises()
    await view.findAll('button').find((button) => button.text() === 'Preview account pool changes')!.trigger('click')
    await flushPromises()
    await view.get('[role="dialog"][aria-label="Preview Relay account pool changes"] input[type="checkbox"]').setValue(false)
    await view.findAll('button').find((button) => button.text() === 'Preview changes')!.trigger('click')
    await flushPromises()
    const change = { account_id: shared.id, group_id: group.group_id, priority: null, remove: true }
    expect(previewRepresentativeAccountPool).toHaveBeenCalledExactlyOnceWith(group, [change])
    expect(view.text()).toContain('2 → Unbound')
    expect(view.text()).toContain('Save an account pool draft for administrator review.')
    expect(view.text()).not.toContain('Confirm and apply')
    expect(getRepresentativeRelayPool).toHaveBeenCalledTimes(1)
  } finally {
    view.unmount()
  }
})

it('checks the same operation instead of submitting again after an unknown receipt', async () => {
  const shared = { id: 25, name: 'Shared account', type: 'oauth', status: 'active', attached: true, desired: true, group_priority: 2 }
  vi.mocked(getRepresentativeRelayPool)
    .mockResolvedValueOnce({ ...pool, preview_account_pool: true, accounts: [shared] })
    .mockResolvedValue({ ...pool, preview_account_pool: true, accounts: [] })
  const review = {
    operation_key: 'fixture-operation', binding: 'fixture-binding', expires_at: '2026-12-28T10:00:00Z', can_confirm: true,
    changes: [{ account_id: 25, account_name: shared.name, group_id: group.group_id, group_name: 'Group Alpha', before: 2, after: null }],
  }
  vi.mocked(previewRepresentativeAccountPool).mockResolvedValue(review)
  vi.mocked(confirmRepresentativeAccountPool).mockRejectedValue({
    isAxiosError: true, response: { status: 502, data: { details: { reason: 'unverified' } } },
  })
  vi.mocked(getRepresentativePoolOperation).mockResolvedValue('committed')
  const view = mountView()
  try {
    await flushPromises()
    await view.findAll('button').find((button) => button.text() === 'Preview account pool changes')!.trigger('click')
    await flushPromises()
    await view.get('[role="dialog"][aria-label="Preview Relay account pool changes"] input[type="checkbox"]').setValue(false)
    await view.findAll('button').find((button) => button.text() === 'Preview changes')!.trigger('click')
    await flushPromises()
    await view.findAll('button').find((button) => button.text() === 'Confirm and apply')!.trigger('click')
    await flushPromises()
    expect(view.text()).toContain('The Relay result is pending verification.')
    expect(view.text()).not.toContain('Confirm and apply')
    await view.findAll('button').find((button) => button.text() === 'Check result')!.trigger('click')
    await flushPromises()
    expect(confirmRepresentativeAccountPool).toHaveBeenCalledTimes(1)
    expect(getRepresentativePoolOperation).toHaveBeenCalledExactlyOnceWith(review.operation_key)
    expect(getRepresentativeRelayPool).toHaveBeenCalledTimes(2)
  } finally {
    view.unmount()
  }
})

it('lets the actor check a pending receipt after refresh without a represented group', async () => {
  const operation = { operation_key: 'pending-fixture-operation' }
  vi.mocked(listRepresentativeRelayGroups).mockResolvedValue([])
  vi.mocked(listPendingRepresentativePoolOperations).mockResolvedValueOnce([operation]).mockResolvedValue([])
  vi.mocked(getRepresentativePoolOperation).mockResolvedValueOnce('unknown').mockResolvedValueOnce('committed')
  const view = mountView()
  try {
    await flushPromises()
    expect(view.text()).toContain('You do not have any assigned Relay groups.')
    expect(view.text()).not.toContain('Group Alpha')
    const receiptButton = () => view.findAll('button').find((button) => button.text().includes('Check account pool result'))!
    await receiptButton().trigger('click')
    await flushPromises()
    expect(receiptButton()).toBeDefined()
    await receiptButton().trigger('click')
    await flushPromises()
    expect(getRepresentativePoolOperation).toHaveBeenCalledTimes(2)
    expect(getRepresentativePoolOperation).toHaveBeenLastCalledWith(operation.operation_key)
    expect(view.text()).not.toContain('Check account pool result')
    expect(getRepresentativeRelayPool).not.toHaveBeenCalled()
    expect(confirmRepresentativeAccountPool).not.toHaveBeenCalled()
  } finally {
    view.unmount()
  }
})

it('keeps a settled receipt out of the page and sidebar when an older list arrives', async () => {
  const settled = { operation_key: 'settled-fixture-operation' }
  const other = { operation_key: 'another-fixture-operation' }
  let resolveOldList!: (operations: Array<typeof settled>) => void
  let resolveFreshList!: (operations: Array<typeof settled>) => void
  vi.mocked(listRepresentativeRelayGroups).mockResolvedValue([])
  vi.mocked(getRepresentativeRelayNavigation).mockResolvedValue({ has_groups: false })
  vi.mocked(listPendingRepresentativePoolOperations)
    .mockRejectedValueOnce(new Error('Fixture list unavailable'))
    .mockReturnValueOnce(new Promise((resolve) => { resolveOldList = resolve }))
    .mockResolvedValueOnce([settled])
    .mockReturnValueOnce(new Promise((resolve) => { resolveFreshList = resolve }))
  vi.mocked(getRepresentativePoolOperation).mockResolvedValue('committed')

  const pinia = createPinia()
  useAuthStore(pinia).user = { id: 2, username: 'alice', email: 'alice@example.com', role: 'user', auth_source: 'ldap' }
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/relay-accounts', component: RepresentativeRelayAccountsView },
      ...['/usage', '/user', '/work-items'].map((path) => ({ path, component: { template: '<div />' } })),
    ],
  })
  await router.push('/relay-accounts')
  const view = mount(RepresentativeRelayAccountsView, {
    global: {
      plugins: [pinia, router],
      stubs: {
        AppLayout: {
          props: ['representativeRelayNavigation'],
          components: { AppSidebar },
          template: '<AppSidebar :representative-relay-navigation="representativeRelayNavigation" /><main><slot /></main>',
        },
      },
    },
  })
  try {
    await flushPromises()
    const retry = view.findAll('main button').find((button) => button.text() === 'Refresh')!
    await retry.trigger('click')
    await retry.trigger('click')
    await flushPromises()
    expect(view.get('nav a[href="/relay-accounts"]').text()).toContain('Check account pool results')
    const check = view.findAll('main button').find((button) => button.text().includes('settled-'))!
    await check.trigger('click')
    await flushPromises()
    expect(view.find('nav a[href="/relay-accounts"]').exists()).toBe(false)

    resolveOldList([settled])
    await flushPromises()
    expect(view.get('main').text()).not.toContain('settled-')
    expect(view.find('nav a[href="/relay-accounts"]').exists()).toBe(false)

    resolveFreshList([other])
    await flushPromises()
    expect(view.get('main').text()).toContain('another-')
    expect(view.get('main').text()).not.toContain('settled-')
    expect(view.get('nav a[href="/relay-accounts"]').text()).toContain('Check account pool results')
    expect(getRepresentativePoolOperation).toHaveBeenCalledExactlyOnceWith(settled.operation_key)
    expect(confirmRepresentativeAccountPool).not.toHaveBeenCalled()
  } finally {
    view.unmount()
  }
})

it('keeps other pending receipts on a refresh failure and reloads them on retry', async () => {
  const settled = { operation_key: 'settled-fixture-operation' }
  const other = { operation_key: 'another-fixture-operation' }
  const added = { operation_key: 'new-item-fixture-operation' }
  let resolveRetry!: (operations: Array<typeof settled>) => void
  let resolveAfterSettlement!: (operations: Array<typeof settled>) => void
  vi.mocked(listRepresentativeRelayGroups).mockResolvedValue([])
  vi.mocked(listPendingRepresentativePoolOperations)
    .mockResolvedValueOnce([settled, other])
    .mockRejectedValueOnce(new Error('Fixture list unavailable'))
    .mockReturnValueOnce(new Promise((resolve) => { resolveRetry = resolve }))
    .mockReturnValueOnce(new Promise((resolve) => { resolveAfterSettlement = resolve }))
  vi.mocked(getRepresentativePoolOperation).mockResolvedValueOnce('rejected').mockResolvedValueOnce('committed')
  const view = mountView()
  try {
    await flushPromises()
    await view.findAll('button').find((button) => button.text().includes('settled-'))!.trigger('click')
    await flushPromises()
    expect(view.text()).toContain('Could not load the account pool changes awaiting verification.')
    expect(view.text()).not.toContain('settled-')
    expect(view.text()).toContain('another-')
    await view.findAll('button').find((button) => button.text() === 'Refresh')!.trigger('click')
    await flushPromises()
    await view.findAll('button').find((button) => button.text().includes('another-'))!.trigger('click')
    await flushPromises()
    resolveRetry([other])
    await flushPromises()
    expect(view.text()).not.toContain('another-')
    resolveAfterSettlement([added])
    await flushPromises()
    expect(view.text()).toContain('new-item')
    expect(view.text()).not.toContain('another-')
    expect(view.text()).not.toContain('settled-')
    expect(view.text()).not.toContain('Could not load the account pool changes awaiting verification.')
    expect(getRepresentativePoolOperation).toHaveBeenNthCalledWith(1, settled.operation_key)
    expect(getRepresentativePoolOperation).toHaveBeenNthCalledWith(2, other.operation_key)
    expect(confirmRepresentativeAccountPool).not.toHaveBeenCalled()
  } finally {
    view.unmount()
  }
})

it('does not publish a pending receipt list returned to the previous session', async () => {
  replaceBrowserSession({ accessToken: 'representative-a', refreshToken: null })
  let resolveList!: (operations: Array<{ operation_key: string }>) => void
  vi.mocked(listRepresentativeRelayGroups).mockResolvedValue([])
  vi.mocked(listPendingRepresentativePoolOperations).mockReturnValueOnce(new Promise((resolve) => { resolveList = resolve }))
  const view = mountView()
  try {
    await flushPromises()
    replaceBrowserSession({ accessToken: 'representative-b', refreshToken: null })
    resolveList([{ operation_key: 'previous-fixture-operation' }])
    await flushPromises()
    expect(view.text()).not.toContain('previous')
    expect(view.text()).not.toContain('Check account pool result')
    expect(getRepresentativePoolOperation).not.toHaveBeenCalled()
  } finally {
    view.unmount()
    clearBrowserSession()
  }
})

it('shows a confirmed rollback and the scoped permission reason without offering a repeat submit', async () => {
  const shared = { id: 25, name: 'Shared account', type: 'oauth', status: 'active', attached: true, desired: true, group_priority: 2 }
  vi.mocked(getRepresentativeRelayPool).mockResolvedValue({ ...pool, preview_account_pool: true, accounts: [shared] })
  vi.mocked(previewRepresentativeAccountPool).mockResolvedValueOnce({
    operation_key: 'fixture-operation', binding: 'fixture-binding', expires_at: '2026-12-28T10:00:00Z', can_confirm: true,
    changes: [{ account_id: 25, account_name: shared.name, group_id: group.group_id, group_name: group.department_name, before: 2, after: null }],
  }).mockRejectedValueOnce({
    isAxiosError: true, response: { status: 403, data: { details: { reason: 'group_scope', group_ids: ['7'] } } },
  })
  vi.mocked(confirmRepresentativeAccountPool).mockRejectedValue({
    isAxiosError: true, response: { status: 503, data: { details: { reason: 'not_committed' } } },
  })
  const view = mountView()
  try {
    await flushPromises()
    const click = (label: string) => view.findAll('button').find((button) => button.text() === label)!.trigger('click')
    await click('Preview account pool changes')
    await flushPromises()
    await view.get('[role="dialog"][aria-label="Preview Relay account pool changes"] input[type="checkbox"]').setValue(false)
    await click('Preview changes')
    await flushPromises()
    await click('Confirm and apply')
    await flushPromises()
    expect(view.text()).toContain('Relay confirmed that the change was not submitted.')
    expect(view.text()).not.toContain('Confirm and apply')
    expect(view.text()).not.toContain('Check result')
    await click('Preview changes')
    await flushPromises()
    expect(view.text()).toContain('You need representative access to these groups: #7.')
    expect(confirmRepresentativeAccountPool).toHaveBeenCalledTimes(1)
  } finally {
    view.unmount()
  }
})

it('creates within the selected group and refreshes the scoped pool', async () => {
  vi.mocked(getRepresentativeRelayPool)
    .mockResolvedValueOnce(pool)
    .mockResolvedValue({
      ...pool,
      accounts: [{ id: 90, name: 'Fixture account', type: 'apikey', status: 'active', attached: true, desired: false }],
    })
  vi.mocked(createRepresentativeRelayAccount).mockResolvedValue({ data: {} } as Awaited<ReturnType<typeof createRepresentativeRelayAccount>>)

  const view = mountView()
  await flushPromises()
  await view.findAll('button').find((button) => button.text() === 'Create API key account')!.trigger('click')
  await flushPromises()
  await view.get('label:has(input[type="text"]) input').setValue('Fixture account')
  await view.get('input[type="password"]').setValue('fixture-upstream-key')
  await view.findAll('button').find((button) => button.text() === 'Apply to Relay')!.trigger('click')
  await flushPromises()

  expect(createRepresentativeRelayAccount).toHaveBeenCalledExactlyOnceWith(group, 'Fixture account', 'fixture-upstream-key')
  expect(getRepresentativeRelayPool).toHaveBeenCalledTimes(2)
  expect(view.text()).toContain('Fixture account')
  expect(view.html()).not.toContain('fixture-upstream-key')
  view.unmount()
})

it('submits one selected group and renders per-row batch results without keys', async () => {
  vi.mocked(getRepresentativeRelayPool).mockResolvedValue(pool)
  vi.mocked(createRepresentativeRelayAccounts).mockResolvedValue([
    { status: 'created', account_id: 91 },
    { status: 'unverified' },
  ])
  const view = mountView()
  await flushPromises()
  await view.findAll('button').find((button) => button.text() === 'Create API key account')!.trigger('click')
  await view.findAll('button').find((button) => button.text() === 'Add another account')!.trigger('click')
  await flushPromises()
  const names = view.findAll('label:has(input[type="text"]) input')
  const keys = view.findAll('input[type="password"]')
  await names[names.length - 2]!.setValue('First fixture')
  await names[names.length - 1]!.setValue('Second fixture')
  await keys[0]!.setValue('fixture-key-one')
  await keys[1]!.setValue('fixture-key-two')
  await view.findAll('button').find((button) => button.text() === 'Apply to Relay')!.trigger('click')
  await flushPromises()

  expect(createRepresentativeRelayAccounts).toHaveBeenCalledExactlyOnceWith(group, [
    { name: 'First fixture', api_key: 'fixture-key-one' },
    { name: 'Second fixture', api_key: 'fixture-key-two' },
  ])
  expect(createRepresentativeRelayAccount).not.toHaveBeenCalled()
  expect(view.text()).toContain('First fixture #91')
  expect(view.text()).toContain('Second fixture')
  expect(view.text()).toContain('Verify the outcome')
  expect(view.html()).not.toContain('fixture-key-')
  view.unmount()
})

it('offers a retry after the first group request fails', async () => {
  vi.mocked(listRepresentativeRelayGroups).mockRejectedValueOnce(new Error('temporarily unavailable'))
  vi.mocked(getRepresentativeRelayPool).mockResolvedValue(pool)
  const view = mountView()
  try {
    await flushPromises()
    expect(view.text()).toContain('Could not load this group')
    const refresh = view.findAll('button').find((button) => button.text() === 'Refresh')
    expect(refresh).toBeDefined()
    await refresh!.trigger('click')
    await flushPromises()
    expect(listRepresentativeRelayGroups).toHaveBeenCalledTimes(2)
    expect(view.text()).toContain('Group Alpha')
  } finally {
    view.unmount()
  }
})

it('does not refresh the pool in response to the previous session’s late write result', async () => {
  replaceBrowserSession({ accessToken: 'representative-a', refreshToken: null })
  let rejectWrite!: (error: Error) => void
  vi.mocked(createRepresentativeRelayAccount).mockReturnValueOnce(new Promise((_, reject) => {
    rejectWrite = reject
  }))
  vi.mocked(getRepresentativeRelayPool).mockResolvedValue(pool)
  const view = mountView()
  try {
    await flushPromises()
    await view.findAll('button').find((button) => button.text() === 'Create API key account')!.trigger('click')
    await view.get('label:has(input[type="text"]) input').setValue('Fixture account')
    await view.get('input[type="password"]').setValue('fixture-upstream-key')
    await view.findAll('button').find((button) => button.text() === 'Apply to Relay')!.trigger('click')
    expect(createRepresentativeRelayAccount).toHaveBeenCalledTimes(1)
    replaceBrowserSession({ accessToken: 'representative-b', refreshToken: null })
    rejectWrite(new Error('late result'))
    await flushPromises()
    expect(getRepresentativeRelayPool).toHaveBeenCalledTimes(1)
    expect(view.text()).not.toContain('Could not verify the Relay change')
  } finally {
    view.unmount()
    clearBrowserSession()
  }
})
