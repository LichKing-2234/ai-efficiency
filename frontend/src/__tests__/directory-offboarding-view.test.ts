import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'
import { ElDialog, ElPagination } from 'element-plus'
import DirectoryOffboardingView from '@/views/admin/DirectoryOffboardingView.vue'
import { setLocale } from '@/i18n'
import { useWorkItemsStore } from '@/stores/workItems'
import { clearBrowserSession, replaceBrowserSession } from '@/auth/browserSession'
import { cleanupTeleportedContent, withTeleportedContent } from './helpers/teleport'

vi.mock('@/api/directory', () => ({
  listDirectoryOffboardingCandidates: vi.fn(),
  disableDirectoryRelayUser: vi.fn(),
  listDirectoryOffboardingWhitelist: vi.fn(),
  addDirectoryOffboardingWhitelist: vi.fn(),
  removeDirectoryOffboardingWhitelist: vi.fn(),
  listDirectoryDisabledOffboarding: vi.fn(),
  restoreDirectoryOffboardingCandidate: vi.fn(),
}))

vi.mock('@/api/workItems', () => ({
  getWorkItemCounts: vi.fn(),
}))

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((done) => {
    resolve = done
  })
  return { promise, resolve }
}

async function clickOffboardingPage(wrapper: ReturnType<typeof mount>, direction: 'prev' | 'next') {
  await offboardingPageButton(wrapper, direction).trigger('click')
  await flushPromises()
}

function offboardingPageButton(wrapper: ReturnType<typeof mount>, direction: 'prev' | 'next') {
  const label = direction === 'prev' ? 'Go to previous page' : 'Go to next page'
  return wrapper.get(`[data-testid="offboarding-pagination"] button[aria-label="${label}"]`)
}

function candidate(userID: number, username: string, email: string) {
  return {
    user_id: userID,
    username,
    email,
    auth_source: 'relay_sso',
    relay_user_id: userID + 90,
    reason: 'missing_from_latest_full_company_directory',
    directory_run_id: 3,
    directory_run_at: '2026-08-08T09:30:00Z',
    token_valid_after: '2026-08-08T10:00:00Z',
    offboarding_status: 'partial_failed',
  }
}

function candidatePage(items: ReturnType<typeof candidate>[], page = 1, total = items.length, pageSize = 20) {
  return {
    data: {
      data: {
        items,
        page,
        page_size: pageSize,
        total,
      },
    },
  }
}

function whitelistEntry(userID: number, username: string, email: string) {
  return {
    user_id: userID,
    username,
    email,
    auth_source: 'relay_sso',
    relay_user_id: userID + 90,
    reason: 'external advisor without a directory record',
    added_by_user_id: 1,
    created_at: '2026-11-20T08:00:00Z',
    in_directory: false,
  }
}

function whitelistPage(items: ReturnType<typeof whitelistEntry>[], page = 1, total = items.length, pageSize = 20) {
  return {
    data: {
      data: {
        items,
        page,
        page_size: pageSize,
        total,
      },
    },
  }
}

function disabledEntry(userID: number, username: string, email: string) {
  return {
    action_id: 30 + userID,
    user_id: userID,
    username,
    email,
    auth_source: 'relay_sso',
    relay_user_id: userID + 90,
    source_id: 3,
    trigger: 'manual' as 'manual' | 'automatic',
    performed_by_user_id: 1,
    disabled_at: '2026-11-21T08:00:00Z',
    restored_at: null,
  }
}

function disabledPage(items: ReturnType<typeof disabledEntry>[], page = 1, total = items.length, pageSize = 20) {
  return {
    data: {
      data: {
        items,
        page,
        page_size: pageSize,
        total,
      },
    },
  }
}

function countsResponse(total: number) {
  return {
    data: {
      data: {
        quota_reset_approval_count: 0,
        quota_reset_admin_count: 0,
        ai_access_setup_count: 0,
        offboarding_count: total,
        total_count: total,
      },
    },
  }
}

function createRouterForOffboarding() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: { template: '<div>Home</div>' } },
      { path: '/admin/directory/offboarding', component: DirectoryOffboardingView },
    ],
  })
}

async function mountOffboarding(configureMocks?: (api: any) => void, path = '/admin/directory/offboarding') {
  const api = await import('@/api/directory') as any
  api.listDirectoryOffboardingCandidates.mockResolvedValue(candidatePage([
    candidate(7, 'bob', 'bob@example.org'),
  ]))
  api.disableDirectoryRelayUser.mockResolvedValue({ data: { data: { id: 8, status: 'succeeded' } } })
  api.listDirectoryOffboardingWhitelist.mockResolvedValue(whitelistPage([whitelistEntry(11, 'carol', 'carol@example.com')]))
  api.addDirectoryOffboardingWhitelist.mockResolvedValue({ data: { data: { user_id: 7 } } })
  api.removeDirectoryOffboardingWhitelist.mockResolvedValue({ data: { data: { removed: true } } })
  api.listDirectoryDisabledOffboarding.mockResolvedValue(disabledPage([disabledEntry(9, 'dave', 'dave@example.org')]))
  api.restoreDirectoryOffboardingCandidate.mockResolvedValue({ data: { data: { id: 39, status: 'superseded' } } })
  configureMocks?.(api)

  const pinia = createPinia()
  setActivePinia(pinia)
  const router = createRouterForOffboarding()
  await router.push(path)
  await router.isReady()
  const wrapper = withTeleportedContent(mount(DirectoryOffboardingView, {
    global: {
      plugins: [pinia, router],
      stubs: {
        AppLayout: { template: '<div><slot /></div>' },
      },
    },
  }))
  await flushPromises()
  return { wrapper, api, router, workItems: useWorkItemsStore(pinia) }
}

describe('DirectoryOffboardingView', () => {
  beforeEach(() => {
    cleanupTeleportedContent()
    vi.resetAllMocks()
    setLocale('en-US')
  })

  it('renders the candidate search with Element Plus', async () => {
    const { wrapper } = await mountOffboarding()

    expect(wrapper.find('.el-input').exists()).toBe(true)
  })

  it.each([
    ['candidates', 'listDirectoryOffboardingCandidates', 'disable-relay-user-7'],
    ['whitelist', 'listDirectoryOffboardingWhitelist', 'remove-whitelist-7'],
    ['disabled', 'listDirectoryDisabledOffboarding', 'restore-relay-user-7'],
  ])('keeps the displayed %s page accurate and retries the failed destination', async (tab, read, action) => {
    const pending = deferred<void>()
    const entry = tab === 'whitelist' ? whitelistEntry : tab === 'disabled' ? disabledEntry : candidate
    const { wrapper, api, router } = await mountOffboarding(api => {
      api[read].mockImplementation(({ page }: { page: number }) => Promise.resolve({
        data: { data: { items: [entry(page + 6, 'user', 'user' + page + '@example.org')], total: 21, page, page_size: 20 } },
      }))
    }, '/admin/directory/offboarding?tab=' + tab)
    const pager = wrapper.getComponent(ElPagination)
    api[read].mockImplementationOnce(async () => { await pending.promise; throw new Error('Unavailable') })
    await pager.get('button[aria-label="Go to next page"]').trigger('click')
    await flushPromises()
    expect.soft(pager.props('currentPage')).toBe(1)
    expect.soft(pager.props('disabled')).toBe(true)
    expect.soft(wrapper.text()).toContain('Showing 1-20 of 21')
    expect.soft(wrapper.get(`[data-testid="${action}"]`).attributes('disabled')).toBeDefined()
    pending.resolve()
    await flushPromises()
    expect(wrapper.text()).toContain('user1@example.org')
    expect(router.currentRoute.value.query.page).toBeUndefined()
    await wrapper.get('[data-testid="offboarding-page-retry"]').trigger('click')
    await flushPromises()
    expect(api[read].mock.calls.map(([params]: [{ page: number }]) => params.page)).toEqual([1, 2, 2])
    expect(wrapper.text()).toContain('user2@example.org')
    expect(router.currentRoute.value.query.page).toBe('2')
    router.back()
    await flushPromises()
    expect(wrapper.text()).toContain('user1@example.org')
  })

  it.each([
    ['candidates', 'listDirectoryOffboardingCandidates'],
    ['whitelist', 'listDirectoryOffboardingWhitelist'],
    ['disabled', 'listDirectoryDisabledOffboarding'],
  ])('uses the submitted %s search for both results and URL while a new draft is typed', async (tab, read) => {
    const { api, wrapper, router } = await mountOffboarding(undefined, '/admin/directory/offboarding?tab=' + tab)
    const result = deferred<any>()
    api[read].mockReturnValueOnce(result.promise)
    const input = wrapper.get('input[type="search"]')
    await input.setValue('alice')
    await input.trigger('keyup', { key: 'Enter' })
    expect(api[read]).toHaveBeenLastCalledWith({ q: 'alice', page: 1, page_size: 20 })
    await input.setValue('bob')
    result.resolve(candidatePage([]))
    await flushPromises()
    expect(router.currentRoute.value.query.q).toBe('alice')
    expect((input.element as HTMLInputElement).value).toBe('bob')
    expect(api[read]).toHaveBeenCalledTimes(2)
  })

  it('distinguishes unknown and failed tab totals from a confirmed zero', async () => {
    const { wrapper, api } = await mountOffboarding(api => {
      api.listDirectoryOffboardingCandidates.mockResolvedValue(candidatePage([]))
      api.listDirectoryOffboardingWhitelist.mockRejectedValue(new Error('Unavailable'))
    })
    const tab = (name: string) => wrapper.get(`[data-testid="offboarding-tab-${name}"]`)
    expect(tab('candidates').text()).toContain('0')
    expect(tab('whitelist').text()).not.toContain('0')
    expect(tab('disabled').text()).not.toContain('0')
    await tab('whitelist').trigger('click')
    await flushPromises()
    expect(tab('whitelist').text()).not.toContain('0')
    expect(api.listDirectoryDisabledOffboarding).not.toHaveBeenCalled()
  })

  it.each([
    ['whitelist', 'listDirectoryOffboardingWhitelist'],
    ['disabled', 'listDirectoryDisabledOffboarding'],
  ])('restores size after a failed %s size change and drops a late page after search', async (tab, read) => {
    const entry = tab === 'whitelist' ? whitelistEntry : disabledEntry
    const { wrapper, api, router } = await mountOffboarding(api => {
      api[read].mockImplementation(({ page, page_size, q }: { page: number; page_size: number; q: string }) => Promise.resolve({
        data: { data: { items: [entry(9, 'alice', 'alice@example.org')], total: q ? 1 : 120, page, page_size } },
      }))
    }, '/admin/directory/offboarding?tab=' + tab + '&page=2')
    const pager = wrapper.getComponent(ElPagination)
    expect(pager.props('layout')).toContain('sizes')
    api[read].mockRejectedValueOnce(new Error('Unavailable'))
    pager.vm.$emit('size-change', 50)
    await flushPromises()
    expect(pager.props('pageSize')).toBe(20)
    expect(pager.props('currentPage')).toBe(2)
    await wrapper.get('[data-testid="offboarding-page-retry"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ tab, page_size: '50' })
    const slow = deferred<any>()
    api[read].mockReturnValueOnce(slow.promise)
    pager.vm.$emit('current-change', 2)
    await wrapper.get('input[type="search"]').setValue('alice')
    await wrapper.get(`[data-testid="offboarding-${tab}-search"]`).trigger('click')
    await flushPromises()
    slow.resolve({ data: { data: { items: [entry(10, 'bob', 'bob@example.org')], total: 120, page: 2, page_size: 50 } } })
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ tab, q: 'alice', page_size: '50' })
    expect(wrapper.text()).not.toContain('bob@example.org')
    expect(wrapper.text()).toContain('alice@example.org')
    expect(wrapper.findComponent(ElPagination).exists()).toBe(false)
  })

  it('withdraws a removed whitelist entry even if readback fails and retries only the read', async () => {
    const { wrapper, api } = await mountOffboarding(undefined, '/admin/directory/offboarding?tab=whitelist')
    api.listDirectoryOffboardingWhitelist.mockRejectedValueOnce(new Error('Offline')).mockResolvedValueOnce(whitelistPage([]))
    await wrapper.get('[data-testid="remove-whitelist-11"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="remove-whitelist-11"]').exists()).toBe(false)
    await wrapper.get('[data-testid="offboarding-page-retry"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('.el-empty').exists()).toBe(true)
    expect(api.removeDirectoryOffboardingWhitelist).toHaveBeenCalledTimes(1)
    expect(api.listDirectoryOffboardingWhitelist).toHaveBeenCalledTimes(3)
  })

  it('rechecks the current whitelist after returning before a removal completes', async () => {
    const removed = deferred<void>()
    const { wrapper, api } = await mountOffboarding(api => {
      api.removeDirectoryOffboardingWhitelist.mockReturnValueOnce(removed.promise)
    }, '/admin/directory/offboarding?tab=whitelist')
    await wrapper.get('[data-testid="remove-whitelist-11"]').trigger('click')
    await wrapper.get('[data-testid="offboarding-tab-candidates"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="offboarding-tab-whitelist"]').trigger('click')
    await flushPromises()
    expect(api.listDirectoryOffboardingWhitelist).toHaveBeenCalledTimes(2)
    expect(wrapper.get('[data-testid="remove-whitelist-11"]').attributes('disabled')).toBeDefined()
    api.listDirectoryOffboardingWhitelist.mockResolvedValueOnce(whitelistPage([]))
    removed.resolve()
    await flushPromises()
    expect(wrapper.find('[data-testid="remove-whitelist-11"]').exists()).toBe(false)
    expect(api.listDirectoryOffboardingWhitelist).toHaveBeenCalledTimes(3)
    expect(api.removeDirectoryOffboardingWhitelist).toHaveBeenCalledTimes(1)
  })

  async function returnDuringWhitelistAdd(fail = false) {
    const pending = deferred<void>()
    let removed = false
    const { api, wrapper, router, workItems } = await mountOffboarding(api => {
      api.listDirectoryOffboardingCandidates.mockImplementation(({ page }: { page: number }) => {
        const user = page === 2 ? 521 : 501
        const items = removed && page === 2 ? [] : [candidate(user, 'user' + user, 'user' + user + '@example.org')]
        return Promise.resolve(candidatePage(items, page, removed ? 20 : 21))
      })
      api.addDirectoryOffboardingWhitelist.mockImplementationOnce(async () => {
        await pending.promise
        if (fail) throw new Error('Synthetic rejection')
        removed = true
      })
    })
    await clickOffboardingPage(wrapper, 'next')
    await wrapper.get('[data-testid="add-whitelist-521"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="offboarding-whitelist-reason"]').setValue('External advisor')
    await wrapper.get('[data-testid="offboarding-whitelist-submit"]').trigger('click')
    expect(api.addDirectoryOffboardingWhitelist).toHaveBeenCalledExactlyOnceWith(521, { reason: 'External advisor' })
    router.back()
    await flushPromises()
    expect(wrapper.find('[data-testid="offboarding-whitelist-dialog"]').exists()).toBe(false)
    await wrapper.get('[data-testid="offboarding-tab-whitelist"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="offboarding-tab-candidates"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="disable-relay-user-501"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.get('[data-testid="add-whitelist-501"]').attributes('disabled')).toBeUndefined()
    await clickOffboardingPage(wrapper, 'next')
    return { api, wrapper, router, workItems, pending }
  }

  it.each(['add', 'disable'])('blocks a conflicting %s on the same user after returning during a whitelist write', async action => {
    const { api, wrapper, router, pending } = await returnDuringWhitelistAdd()
    const button = wrapper.get(action === 'add' ? '[data-testid="add-whitelist-521"]' : '[data-testid="disable-relay-user-521"]')
    expect.soft(button.attributes('disabled')).toBeDefined()
    await button.trigger('click')
    await flushPromises()
    const confirmation = wrapper.find('[data-testid="confirm-email-521"]')
    expect.soft(confirmation.exists()).toBe(false)
    if (confirmation.exists()) {
      await confirmation.setValue('user521@example.org')
      await wrapper.get('[data-testid="confirm-disable-relay-user-521"]').trigger('click')
      await flushPromises()
    }
    expect.soft(wrapper.find('[data-testid="offboarding-whitelist-dialog"]').exists()).toBe(false)
    expect.soft(api.disableDirectoryRelayUser).not.toHaveBeenCalled()
    pending.resolve()
    await flushPromises()
    expect(api.addDirectoryOffboardingWhitelist).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-testid="add-whitelist-521"]').exists()).toBe(false)
    expect(router.currentRoute.value.query.page).toBeUndefined()
  })

  it('releases the correct whitelist target on rejection without reusing the dismissed reason', async () => {
    const { wrapper, api, pending } = await returnDuringWhitelistAdd(true)
    expect.soft(wrapper.get('[data-testid="disable-relay-user-521"]').attributes('disabled')).toBeDefined()
    pending.resolve()
    await flushPromises()
    expect(wrapper.get('[data-testid="disable-relay-user-521"]').attributes('disabled')).toBeUndefined()
    await wrapper.get('[data-testid="add-whitelist-521"]').trigger('click')
    await flushPromises()
    expect(wrapper.get<HTMLTextAreaElement>('[data-testid="offboarding-whitelist-reason"]').element.value).toBe('')
    expect(wrapper.get('[data-testid="offboarding-whitelist-submit"]').attributes('disabled')).toBeDefined()
    expect(api.addDirectoryOffboardingWhitelist).toHaveBeenCalledTimes(1)
  })

  it('keeps a different candidate editable without adopting the first person’s pending reason or error', async () => {
    const { wrapper, api, pending, router } = await returnDuringWhitelistAdd(true)
    router.back()
    await flushPromises()
    await wrapper.get('[data-testid="add-whitelist-501"]').trigger('click')
    await flushPromises()
    const reason = wrapper.get<HTMLTextAreaElement>('[data-testid="offboarding-whitelist-reason"]')
    expect(reason.element.value).toBe('')
    expect(reason.attributes('disabled')).toBeUndefined()
    await reason.setValue('Independent review')
    pending.resolve()
    await flushPromises()
    expect(wrapper.get('[data-testid="offboarding-whitelist-dialog"]').text()).toContain('user501@example.org')
    expect(reason.element.value).toBe('Independent review')
    expect(wrapper.text()).not.toContain('Synthetic rejection')
    await wrapper.get('[data-testid="offboarding-whitelist-submit"]').trigger('click')
    await flushPromises()
    expect(api.addDirectoryOffboardingWhitelist).toHaveBeenLastCalledWith(501, { reason: 'Independent review' })
  })

  it('does not retain a whitelist lock or refresh the new operator after login replacement', async () => {
    replaceBrowserSession({ accessToken: 'fixture-first', refreshToken: null })
    try {
      const { pending, wrapper, workItems } = await returnDuringWhitelistAdd()
      const invalidate = vi.spyOn(workItems, 'invalidateCounts')
      wrapper.unmount()
      replaceBrowserSession({ accessToken: 'fixture-second', refreshToken: null })
      const next = await mountOffboarding(api => {
        api.listDirectoryOffboardingCandidates.mockClear()
        api.listDirectoryOffboardingCandidates.mockResolvedValue(candidatePage([candidate(521, 'alice', 'alice@example.org')]))
      })
      await next.wrapper.get('[data-testid="add-whitelist-521"]').trigger('click')
      await flushPromises()
      pending.resolve()
      await flushPromises()
      expect(invalidate).not.toHaveBeenCalled()
      expect(next.wrapper.get('[data-testid="offboarding-whitelist-dialog"]').text()).toContain('alice@example.org')
      expect(next.api.listDirectoryOffboardingCandidates).toHaveBeenCalledTimes(1)
    } finally {
      clearBrowserSession()
    }
  })

  it.each([
    ['disable', 'listDirectoryOffboardingCandidates', 'disableDirectoryRelayUser', 'disable-relay-user-7', 'confirm-disable-relay-user-7'],
    ['add', 'listDirectoryOffboardingCandidates', 'addDirectoryOffboardingWhitelist', 'add-whitelist-7', 'offboarding-whitelist-submit'],
    ['restore', 'listDirectoryDisabledOffboarding', 'restoreDirectoryOffboardingCandidate', 'restore-relay-user-9', 'confirm-restore-9'],
  ])('retires stale actions when %s finishes after navigating back', async (action, read, write, start, confirm) => {
    const done = deferred<void>()
    const path = '/admin/directory/offboarding' + (action === 'restore' ? '?tab=disabled' : '')
    const { wrapper, router, api } = await mountOffboarding(api => {
      api[write].mockReturnValueOnce(done.promise)
    }, path)
    await wrapper.get(`[data-testid="${start}"]`).trigger('click')
    await flushPromises()
    if (action === 'disable') await wrapper.get('[data-testid="confirm-email-7"]').setValue('bob@example.org')
    if (action === 'add') await wrapper.get('[data-testid="offboarding-whitelist-reason"]').setValue('External advisor')
    await wrapper.get(`[data-testid="${confirm}"]`).trigger('click')
    await router.push({ query: { tab: 'whitelist' } })
    await flushPromises()
    router.back()
    await flushPromises()
    expect(api[read]).toHaveBeenCalledTimes(2)
    api[read].mockResolvedValueOnce(candidatePage([]))
    done.resolve()
    await flushPromises()
    expect(api[read]).toHaveBeenCalledTimes(3)
    expect(api[write]).toHaveBeenCalledTimes(1)
    expect(wrapper.find(`[data-testid="${start}"]`).exists()).toBe(false)
    expect(wrapper.find(`[data-testid="${confirm}"]`).exists()).toBe(false)
  })

  it.each(['search', 'page'])('keeps the next whitelist %s when an earlier removal finishes', async mode => {
    const removed = deferred<void>()
    const stale = deferred<any>()
    const { wrapper, router, api } = await mountOffboarding(api => {
      api.listDirectoryOffboardingWhitelist.mockResolvedValueOnce(whitelistPage([whitelistEntry(11, 'carol', 'carol@example.com')], 1, 22))
        .mockReturnValueOnce(stale.promise)
      api.removeDirectoryOffboardingWhitelist.mockReturnValueOnce(removed.promise)
    }, '/admin/directory/offboarding?tab=whitelist')
    await wrapper.get('[data-testid="remove-whitelist-11"]').trigger('click')
    if (mode === 'page') {
      await wrapper.getComponent(ElPagination).get('button[aria-label="Go to next page"]').trigger('click')
    } else {
      await wrapper.get('input[type="search"]').setValue('alice')
      await wrapper.get('[data-testid="offboarding-whitelist-search"]').trigger('click')
    }
    const page = mode === 'page' ? 2 : 1
    api.listDirectoryOffboardingWhitelist.mockResolvedValueOnce(whitelistPage([whitelistEntry(12, 'alice', 'alice@example.org')], page, 21))
    removed.resolve()
    await flushPromises()
    stale.resolve(whitelistPage([whitelistEntry(11, 'carol', 'carol@example.com')], page, 22))
    await flushPromises()
    expect(api.listDirectoryOffboardingWhitelist).toHaveBeenLastCalledWith({ q: mode === 'page' ? '' : 'alice', page, page_size: 20 })
    expect(wrapper.find('[data-testid="remove-whitelist-11"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="remove-whitelist-12"]').exists()).toBe(true)
    expect(router.currentRoute.value.query).toEqual(mode === 'page' ? { tab: 'whitelist', page: '2' } : { tab: 'whitelist', q: 'alice' })
    expect(api.removeDirectoryOffboardingWhitelist).toHaveBeenCalledTimes(1)
  })

  it('renders the search action with Element Plus', async () => {
    const { wrapper } = await mountOffboarding()

    expect(wrapper.get('[data-testid="offboarding-search"]').classes()).toContain('el-button')
  })

  it('renders the offboarding warning with Element Plus feedback', async () => {
    const { wrapper } = await mountOffboarding()

    expect(wrapper.get('[data-testid="offboarding-warning"]').find('.el-alert').exists()).toBe(true)
  })

  it('attaches search, candidates, and pagination to one work surface', async () => {
    const { wrapper } = await mountOffboarding((api) => {
      api.listDirectoryOffboardingCandidates.mockResolvedValue(candidatePage([
        candidate(7, 'bob', 'bob@example.org'),
      ], 1, 21))
    })

    const surface = wrapper.get('[data-testid="offboarding-work-surface"]')
    expect(surface.classes()).toContain('max-w-5xl')
    expect(surface.find('[data-testid="offboarding-search"]').exists()).toBe(true)
    expect(surface.find('[data-testid="offboarding-candidate-7"]').exists()).toBe(true)
    expect(surface.find('[data-testid="offboarding-pagination"]').exists()).toBe(true)
    expect(surface.get('[data-testid="offboarding-candidate-grid"]').classes()).not.toContain('max-w-2xl')
  })

  it('renders candidate failures with Element Plus feedback', async () => {
    const { wrapper } = await mountOffboarding((api) => {
      api.listDirectoryOffboardingCandidates.mockRejectedValue(new Error('load failed'))
    })

    expect(wrapper.get('[data-testid="offboarding-error"]').find('.el-alert').exists()).toBe(true)
    expect(wrapper.find('.el-empty').exists()).toBe(false)
  })

  it('renders an empty candidate result with Element Plus', async () => {
    const { wrapper } = await mountOffboarding((api) => {
      api.listDirectoryOffboardingCandidates.mockResolvedValue(candidatePage([]))
    })

    expect(wrapper.find('.el-empty').exists()).toBe(true)
  })

  it('renders candidate loading with Element Plus', async () => {
    const pending = deferred<any>()
    const { wrapper } = await mountOffboarding((api) => {
      api.listDirectoryOffboardingCandidates.mockReturnValue(pending.promise)
    })

    expect(wrapper.find('.el-skeleton').exists()).toBe(true)
  })

  it('renders candidates as responsive Element Plus cards', async () => {
    const { wrapper } = await mountOffboarding()

    expect(wrapper.find('.el-card').exists()).toBe(true)
  })

  it('renders operator-facing candidate state and keeps confirmation in the dialog', async () => {
    const { wrapper } = await mountOffboarding()

    const card = wrapper.get('[data-testid="offboarding-candidate-7"]')
    expect(card.text()).toContain('Relay SSO')
    expect(card.text()).toContain('Missing from the latest company directory')
    expect(card.text()).toContain('Run #3')
    expect(card.text()).toContain('Needs attention')
    expect(card.text()).toContain('Revoked')
    expect(card.text()).not.toContain('relay_sso')
    expect(card.text()).not.toContain('missing_from_latest_full_company_directory')
    expect(card.text()).not.toContain('Enter bob@example.org to confirm')
  })

  it('requires fresh confirmation when reopening a cancelled disable for the same person', async () => {
    const { wrapper, api } = await mountOffboarding()
    const open = async () => {
      await wrapper.get('[data-testid="disable-relay-user-7"]').trigger('click')
      await flushPromises()
    }
    await open()
    await wrapper.get('[data-testid="confirm-email-7"]').setValue('bob@example.org')
    await wrapper.get('.el-dialog__footer button:first-child').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="confirm-email-7"]').exists()).toBe(false)
    expect(api.disableDirectoryRelayUser).not.toHaveBeenCalled()
    await open()
    expect(wrapper.get('[data-testid="confirm-disable-relay-user-7"]').attributes('disabled')).toBeDefined()
  })

  it.each(['disabled', 'whitelist'])('restores the %s link on first load and loads candidates on history entry', async (tab) => {
    const { api, router } = await mountOffboarding(undefined, `/admin/directory/offboarding?tab=${tab}&q=alice&page=2&page_size=50`)
    const read = tab === 'disabled' ? api.listDirectoryDisabledOffboarding : api.listDirectoryOffboardingWhitelist
    expect(read).toHaveBeenCalledWith({ q: 'alice', page: 2, page_size: 50 })
    expect(api.listDirectoryOffboardingCandidates).not.toHaveBeenCalled()
    await router.push('/admin/directory/offboarding')
    await flushPromises()
    expect(api.listDirectoryOffboardingCandidates).toHaveBeenCalledWith({ q: '', page: 1, page_size: 20 })
  })

  it.each(['disabled', 'whitelist'])('reads the %s tab when only the history tab changes', async (tab) => {
    const { api, router } = await mountOffboarding()
    await router.push({ query: { tab } })
    await flushPromises()
    const read = tab === 'disabled' ? api.listDirectoryDisabledOffboarding : api.listDirectoryOffboardingWhitelist
    expect(read).toHaveBeenCalledOnce()
    router.back()
    await flushPromises()
    expect(api.listDirectoryOffboardingCandidates).toHaveBeenCalledTimes(2)
  })

  it.each(['disabled', 'whitelist'])('updates the %s URL when a mutation removes the last page', async (tab) => {
    const { api, router, wrapper } = await mountOffboarding((api) => {
      api.listDirectoryDisabledOffboarding.mockResolvedValueOnce(disabledPage([disabledEntry(9, 'dave', 'dave@example.org')], 2, 21))
      api.listDirectoryOffboardingWhitelist.mockResolvedValueOnce(whitelistPage([whitelistEntry(11, 'carol', 'carol@example.com')], 2, 21))
    }, `/admin/directory/offboarding?tab=${tab}&page=2`)
    if (tab === 'disabled') {
      await wrapper.get('[data-testid="restore-relay-user-9"]').trigger('click')
      await flushPromises()
      await wrapper.get('[data-testid="confirm-restore-9"]').trigger('click')
      expect(api.restoreDirectoryOffboardingCandidate).toHaveBeenCalledWith(9)
    } else {
      await wrapper.get('[data-testid="remove-whitelist-11"]').trigger('click')
      expect(api.removeDirectoryOffboardingWhitelist).toHaveBeenCalledWith(11)
    }
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ tab })
  })

  it.each(['whitelist', 'disabled'])('retains the %s search across a round trip to candidates', async (tab) => {
    const { wrapper, router } = await mountOffboarding()
    const switchTo = async (name: string) => {
      await wrapper.get(`[data-testid="offboarding-tab-${name}"]`).trigger('click')
      await flushPromises()
    }
    await switchTo(tab)
    await wrapper.get('input[type="search"]').setValue('alice')
    await wrapper.get(`[data-testid="offboarding-${tab}-search"]`).trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query.q).toBe('alice')
    await switchTo('candidates')
    expect(router.currentRoute.value.query.q).toBeUndefined()
    await switchTo(tab)
    expect(router.currentRoute.value.query.q).toBe('alice')
  })

  it.each(['disable', 'whitelist'])('D02 dismisses the previous %s target on Back and Forward', async action => {
    const { wrapper, api, router } = await mountOffboarding((api) => {
      api.listDirectoryOffboardingCandidates.mockImplementation(({ q }: { q: string }) =>
        Promise.resolve(candidatePage([candidate(q === 'alice' ? 8 : 7, q, q + '@example.com')])))
    }, '/admin/directory/offboarding?q=alice')
    await wrapper.get('input[type="search"]').setValue('bob')
    await wrapper.get('[data-testid="offboarding-search"]').trigger('click')
    await flushPromises()
    const disable = action === 'disable'
    await wrapper.get(disable ? '[data-testid="disable-relay-user-7"]' : '[data-testid="add-whitelist-7"]').trigger('click')
    await flushPromises()
    const field = disable ? '[data-testid="confirm-email-7"]' : '[data-testid="offboarding-whitelist-reason"]'
    await wrapper.get(field).setValue(disable ? 'bob@example.com' : 'Advisor')
    router.back()
    await flushPromises()
    expect(wrapper.find('[data-testid="offboarding-candidate-8"]').exists()).toBe(true)
    const button = wrapper.find(disable ? '[data-testid="confirm-disable-relay-user-7"]' : '[data-testid="offboarding-whitelist-submit"]')
    if (button.exists()) await button.trigger('click')
    expect(api.disableDirectoryRelayUser).not.toHaveBeenCalled()
    expect(api.addDirectoryOffboardingWhitelist).not.toHaveBeenCalled()
    expect(wrapper.find(field).exists()).toBe(false)
    router.forward()
    await flushPromises()
    expect(wrapper.find('[data-testid="offboarding-candidate-7"]').exists()).toBe(true)
    expect(wrapper.find(field).exists()).toBe(false)
  })

  it('D02 closes restore on history navigation out of the disabled tab', async () => {
    const { wrapper, router, api } = await mountOffboarding()
    await router.push({ query: { tab: 'disabled' } })
    await flushPromises()
    await wrapper.get('[data-testid="restore-relay-user-9"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="confirm-restore-9"]').exists()).toBe(true)
    router.back()
    await flushPromises()
    expect(wrapper.find('[data-testid="confirm-restore-9"]').exists()).toBe(false)
    expect(api.restoreDirectoryOffboardingCandidate).not.toHaveBeenCalled()
  })

  it.each([
    ['candidates', 'listDirectoryOffboardingCandidates', 'disable-relay-user-7', 'offboarding-search'],
    ['whitelist', 'listDirectoryOffboardingWhitelist', 'remove-whitelist-11', 'offboarding-whitelist-search'],
    ['disabled', 'listDirectoryDisabledOffboarding', 'restore-relay-user-9', 'offboarding-disabled-search'],
  ])('D03 removes obsolete %s actions after a failed new query and supports retry', async (tab, read, button, search) => {
    const { wrapper, api } = await mountOffboarding(undefined, '/admin/directory/offboarding?tab=' + tab)
    const action = () => wrapper.find(`[data-testid="${button}"]`)
    expect(action().exists()).toBe(true)
    api[read].mockRejectedValueOnce({ response: { status: 503, data: { message: 'Unavailable' } } })
    await wrapper.get('input[type="search"]').setValue('new')
    await wrapper.get(`[data-testid="${search}"]`).trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Unavailable')
    expect(action().exists()).toBe(false)
    await wrapper.get(`[data-testid="${search}"]`).trigger('click')
    await flushPromises()
    expect(action().exists()).toBe(true)
    expect(api[read]).toHaveBeenLastCalledWith({ q: 'new', page: 1, page_size: 20 })
  })

  it.each(['failed', 'succeeded'])('X08 detaches an in-flight disable on Back without reviving it after %s', async outcome => {
    const pending = deferred<void>()
    const { wrapper, api, router, workItems } = await mountOffboarding((api) => {
      api.listDirectoryOffboardingCandidates.mockImplementation(({ q }: { q: string }) =>
        Promise.resolve(candidatePage([candidate(q === 'alice' ? 8 : 7, q, q + '@example.com')])))
      api.disableDirectoryRelayUser.mockImplementationOnce(async () => {
        await pending.promise
        if (outcome === 'failed') throw new Error('Old disable failed')
      })
    }, '/admin/directory/offboarding?q=alice')
    const invalidate = vi.spyOn(workItems, 'invalidateCounts')
    await router.push({ query: { q: 'bob' } })
    await flushPromises()
    await wrapper.get('[data-testid="disable-relay-user-7"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="confirm-email-7"]').setValue('bob@example.com')
    await wrapper.get('[data-testid="confirm-disable-relay-user-7"]').trigger('click')
    router.back()
    await flushPromises()
    expect(wrapper.find('[data-testid="offboarding-candidate-8"]').exists()).toBe(true)
    expect.soft(wrapper.find('[data-testid="confirm-disable-relay-user-7"]').exists()).toBe(false)
    pending.resolve()
    await flushPromises()
    const stale = wrapper.find('[data-testid="confirm-disable-relay-user-7"]')
    if (stale.exists()) await stale.trigger('click')
    expect(api.disableDirectoryRelayUser).toHaveBeenCalledTimes(1)
    expect(invalidate).toHaveBeenCalledTimes(outcome === 'succeeded' ? 1 : 0)
    expect(wrapper.text()).not.toContain('bob@example.com')
    expect(wrapper.text()).not.toContain('Old disable failed')
    await wrapper.get('[data-testid="disable-relay-user-8"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="confirm-disable-relay-user-8"]').attributes('disabled')).toBeDefined()
  })

  it.each([
    ['candidates', 'listDirectoryOffboardingCandidates', 'disable-relay-user-7'],
    ['whitelist', 'listDirectoryOffboardingWhitelist', 'remove-whitelist-7'],
    ['disabled', 'listDirectoryDisabledOffboarding', 'restore-relay-user-7'],
  ])('X09 withdraws stale actions on failed %s history pagination and retries page two', async (tab, read, oldAction) => {
    const { wrapper, api, router } = await mountOffboarding((api) => {
      api[read].mockImplementation(({ page }: { page: number }) => {
        const entry = tab === 'whitelist' ? whitelistEntry : tab === 'disabled' ? disabledEntry : candidate
        return Promise.resolve({ data: { data: { items: [entry(page + 6, 'user-' + page, 'user-' + page + '@example.org')], total: 21, page, page_size: 20 } } })
      })
    }, '/admin/directory/offboarding?tab=' + tab + '&q=user')
    expect(wrapper.find(`[data-testid="${oldAction}"]`).exists()).toBe(true)
    api[read].mockRejectedValueOnce({ response: { status: 503, data: { message: 'Page unavailable' } } })
    await router.push({ query: { tab, q: 'user', page: '2' } })
    await flushPromises()
    expect(wrapper.text()).toContain('Page unavailable')
    expect(wrapper.text()).not.toContain('Showing 21-21')
    expect(wrapper.find(`[data-testid="${oldAction}"]`).exists()).toBe(false)
    await wrapper.get('[data-testid="offboarding-page-retry"]').trigger('click')
    await flushPromises()
    expect(api[read]).toHaveBeenLastCalledWith({ q: 'user', page: 2, page_size: 20 })
    expect(wrapper.text()).toContain('user-2@example.org')
    router.back()
    await flushPromises()
    expect(wrapper.find(`[data-testid="${oldAction}"]`).exists()).toBe(true)
  })

  it('requires email confirmation before disabling relay user', async () => {
    const { wrapper, api } = await mountOffboarding()

    expect(api.listDirectoryOffboardingCandidates).toHaveBeenCalledWith({ q: '', page: 1, page_size: 20 })
    expect(wrapper.text()).toContain('Directory Offboarding')
    expect(wrapper.text()).toContain('bob@example.org')
    expect(wrapper.text()).toContain('After disabling, this user will no longer be able to access AI services')
    expect(wrapper.find('input[type="number"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="disable-relay-user-7"]').classes()).toContain('el-button')
    expect(api.disableDirectoryRelayUser).not.toHaveBeenCalled()

    await wrapper.get('[data-testid="disable-relay-user-7"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('.el-dialog').exists()).toBe(true)
    expect(wrapper.findComponent(ElDialog).props('appendToBody')).toBe(true)
    expect(wrapper.text()).toContain('Existing subscriptions are not removed automatically')
    expect(wrapper.get('[data-testid="confirm-email-7"]').element.closest('.el-input')).not.toBeNull()
    expect(wrapper.get('[data-testid="confirm-disable-relay-user-7"]').attributes('disabled')).toBeDefined()

    await wrapper.get('[data-testid="confirm-email-7"]').setValue('bob@example.org')
    await wrapper.get('[data-testid="confirm-disable-relay-user-7"]').trigger('click')
    await flushPromises()

    expect(api.disableDirectoryRelayUser).toHaveBeenCalledWith(7, {
      confirm_email: 'bob@example.org',
      reason: 'missing_from_latest_full_company_directory',
    })
    expect(wrapper.get('[data-testid="offboarding-success"]').find('.el-alert').exists()).toBe(true)
  })

  it('uses total-aware pagination and resets to page one on search', async () => {
    const firstPage = candidate(7, 'bob', 'bob@example.org')
    const secondPage = candidate(8, 'carol', 'carol@example.com')
    const searchResult = candidate(9, 'alice', 'alice@example.com')
    const { wrapper, api } = await mountOffboarding((api) => {
      api.listDirectoryOffboardingCandidates.mockImplementation(({ q, page }: { q: string; page: number }) => {
        if (q === 'alice') return Promise.resolve(candidatePage([searchResult], 1, 1))
        if (page === 2) return Promise.resolve(candidatePage([secondPage], 2, 21))
        return Promise.resolve(candidatePage([firstPage], 1, 21))
      })
    })

    expect(offboardingPageButton(wrapper, 'prev').attributes('disabled')).toBeDefined()
    expect(offboardingPageButton(wrapper, 'next').attributes('disabled')).toBeUndefined()
    expect(wrapper.get('[data-testid="offboarding-page-range"]').text()).toBe('Showing 1-20 of 21')

    await clickOffboardingPage(wrapper, 'next')

    expect(api.listDirectoryOffboardingCandidates).toHaveBeenLastCalledWith({ q: '', page: 2, page_size: 20 })
    expect(offboardingPageButton(wrapper, 'prev').attributes('disabled')).toBeUndefined()
    expect(offboardingPageButton(wrapper, 'next').attributes('disabled')).toBeDefined()

    await wrapper.get('input[type="search"]').setValue(' alice ')
    await wrapper.get('[data-testid="offboarding-search"]').trigger('click')
    await flushPromises()

    expect(api.listDirectoryOffboardingCandidates).toHaveBeenLastCalledWith({ q: 'alice', page: 1, page_size: 20 })
    expect(wrapper.find('[data-testid="offboarding-pagination"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('alice@example.com')
  })

  it('uses the full-page indexed pagination contract', async () => {
    const { wrapper, api, router } = await mountOffboarding((api) => {
      api.listDirectoryOffboardingCandidates.mockImplementation(({ page, page_size }: { page: number; page_size: number }) =>
        Promise.resolve(candidatePage([candidate(7, 'bob', 'bob@example.org')], page, 120, page_size)))
    }, '/admin/directory/offboarding?page_size=50')

    const pagination = wrapper.getComponent(ElPagination)
    expect(pagination.props('pageSizes')).toEqual([20, 50, 100])
    expect(wrapper.get('[data-testid="offboarding-page-range"]').text()).toBe('Showing 1-50 of 120')
    expect(api.listDirectoryOffboardingCandidates).toHaveBeenCalledWith({ q: '', page: 1, page_size: 50 })
    expect(router.currentRoute.value.query.page_size).toBe('50')
  })

  it('reloads candidates when browser history restores an earlier query', async () => {
    const { api, router } = await mountOffboarding((api) => {
      api.listDirectoryOffboardingCandidates.mockImplementation(({ page, page_size }: { page: number; page_size: number }) =>
        Promise.resolve(candidatePage([candidate(page, `user-${page}`, `user-${page}@example.com`)], page, 120, page_size)))
    }, '/admin/directory/offboarding?q=alice')

    await router.push('/admin/directory/offboarding?q=bob&page=2&page_size=50')
    await flushPromises()
    expect(api.listDirectoryOffboardingCandidates).toHaveBeenLastCalledWith({ q: 'bob', page: 2, page_size: 50 })

    router.back()
    await flushPromises()
    expect(api.listDirectoryOffboardingCandidates).toHaveBeenLastCalledWith({ q: 'alice', page: 1, page_size: 20 })
  })

  it('clamps the last page and waits for candidates independently of the count refresh after disable', async () => {
    const firstPage = candidate(7, 'bob', 'bob@example.org')
    const lastCandidate = candidate(8, 'carol', 'carol@example.com')
    const reloadedPage = deferred<any>()
    const previousCounts = deferred<any>()
    const freshCounts = deferred<any>()
    const workItemsApi = await import('@/api/workItems') as any
    workItemsApi.getWorkItemCounts
      .mockResolvedValueOnce(countsResponse(1))
      .mockReturnValueOnce(previousCounts.promise)
      .mockReturnValueOnce(freshCounts.promise)
    const { wrapper, api, workItems } = await mountOffboarding((api) => {
      api.listDirectoryOffboardingCandidates
        .mockResolvedValueOnce(candidatePage([firstPage], 1, 21))
        .mockResolvedValueOnce(candidatePage([lastCandidate], 2, 21))
        .mockReturnValueOnce(reloadedPage.promise)
    })

    await workItems.loadCounts()
    const previousLoad = workItems.loadCounts({ force: true })
    await clickOffboardingPage(wrapper, 'next')
    await wrapper.get('[data-testid="disable-relay-user-8"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="confirm-email-8"]').setValue('  CAROL@example.com ')
    await wrapper.get('[data-testid="confirm-disable-relay-user-8"]').trigger('click')
    await flushPromises()

    expect(api.disableDirectoryRelayUser).toHaveBeenCalledWith(8, {
      confirm_email: 'CAROL@example.com',
      reason: 'missing_from_latest_full_company_directory',
    })
    expect(api.listDirectoryOffboardingCandidates).toHaveBeenLastCalledWith({ q: '', page: 1, page_size: 20 })
    expect(workItemsApi.getWorkItemCounts).toHaveBeenCalledTimes(3)

    previousCounts.resolve(countsResponse(9))
    await previousLoad
    expect(workItems.totalCount).toBe(1)
    expect(workItems.loading).toBe(true)
    expect(wrapper.get('[data-testid="confirm-disable-relay-user-8"]').attributes('disabled')).toBeDefined()

    reloadedPage.resolve(candidatePage([firstPage], 1, 20))
    await flushPromises()
    expect(wrapper.text()).toContain('bob@example.org')
    expect(workItems.loading).toBe(true)
    expect(wrapper.find('[data-testid="offboarding-disable-dialog"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="disable-relay-user-7"]').attributes('disabled')).toBeUndefined()
    expect(api.disableDirectoryRelayUser).toHaveBeenCalledTimes(1)

    freshCounts.resolve(countsResponse(0))
    await flushPromises()

    expect(workItemsApi.getWorkItemCounts).toHaveBeenCalledTimes(3)
    expect(workItems.totalCount).toBe(0)
    expect(workItems.loading).toBe(false)
  })

  it.each(['remove', 'restore'])('waits for the %s list but never holds another row for the badge', async action => {
    const { getWorkItemCounts } = await import('@/api/workItems')
    const badge = deferred<any>()
    const readback = deferred<any>()
    vi.mocked(getWorkItemCounts).mockReturnValueOnce(badge.promise)
    const removing = action === 'remove'
    const tab = removing ? 'whitelist' : 'disabled'
    const button = removing ? 'remove-whitelist-' : 'restore-relay-user-'
    const { wrapper, api, workItems } = await mountOffboarding(undefined, '/admin/directory/offboarding?tab=' + tab)
    const list = removing ? api.listDirectoryOffboardingWhitelist : api.listDirectoryDisabledOffboarding
    const write = removing ? api.removeDirectoryOffboardingWhitelist : api.restoreDirectoryOffboardingCandidate
    list.mockReturnValueOnce(readback.promise)
    await wrapper.get('[data-testid="' + button + (removing ? 11 : 9) + '"]').trigger('click')
    await flushPromises()
    if (!removing) await wrapper.get('[data-testid="confirm-restore-9"]').trigger('click')
    await flushPromises()
    expect(write).toHaveBeenCalledTimes(1)
    expect(list).toHaveBeenCalledTimes(2)
    expect(getWorkItemCounts).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-testid="' + button + '8"]').exists()).toBe(false)
    readback.resolve(removing
      ? whitelistPage([whitelistEntry(8, 'alice', 'alice@example.com')])
      : disabledPage([disabledEntry(8, 'alice', 'alice@example.com')]))
    await flushPromises()
    expect(workItems.loading).toBe(true)
    expect(wrapper.get('[data-testid="' + button + '8"]').attributes('disabled')).toBeUndefined()
    badge.resolve(countsResponse(1))
    await flushPromises()
    expect(workItems.loading).toBe(false)
    expect(write).toHaveBeenCalledTimes(1)
    expect(list).toHaveBeenCalledTimes(2)
  })

  it('allows the same person after whitelist removal without letting an old badge unlock a new submission', async () => {
    const { getWorkItemCounts } = await import('@/api/workItems')
    const firstBadge = deferred<any>()
    const secondWrite = deferred<any>()
    vi.mocked(getWorkItemCounts).mockReturnValueOnce(firstBadge.promise).mockResolvedValue(countsResponse(1) as any)
    let listed = false
    const { wrapper, api, router } = await mountOffboarding(api => {
      api.listDirectoryOffboardingCandidates.mockImplementation(async () =>
        candidatePage(listed ? [] : [candidate(7, 'bob', 'bob@example.org')]))
      api.listDirectoryOffboardingWhitelist.mockImplementation(async () =>
        whitelistPage(listed ? [whitelistEntry(7, 'bob', 'bob@example.org')] : []))
      api.addDirectoryOffboardingWhitelist.mockImplementationOnce(async () => { listed = true })
        .mockReturnValueOnce(secondWrite.promise)
      api.removeDirectoryOffboardingWhitelist.mockImplementationOnce(async () => { listed = false })
    })
    async function submit(reason: string) {
      await wrapper.get('[data-testid="add-whitelist-7"]').trigger('click')
      await flushPromises()
      await wrapper.get('[data-testid="offboarding-whitelist-reason"]').setValue(reason)
      await wrapper.get('[data-testid="offboarding-whitelist-submit"]').trigger('click')
      await flushPromises()
    }
    await submit('First exception')
    await router.push({ query: { tab: 'whitelist' } })
    await flushPromises()
    await wrapper.get('[data-testid="remove-whitelist-7"]').trigger('click')
    await flushPromises()
    await router.push({ query: {} })
    await flushPromises()
    expect(api.removeDirectoryOffboardingWhitelist).toHaveBeenCalledTimes(1)
    expect(wrapper.get('[data-testid="add-whitelist-7"]').attributes('disabled')).toBeUndefined()
    await submit('Second exception')
    firstBadge.resolve(countsResponse(9))
    await flushPromises()
    const confirm = wrapper.get('[data-testid="offboarding-whitelist-submit"]')
    expect(confirm.attributes('disabled')).toBeDefined()
    await confirm.trigger('click')
    expect(api.addDirectoryOffboardingWhitelist).toHaveBeenCalledTimes(2)
    listed = true
    secondWrite.resolve({ data: { data: { user_id: 7 } } })
    await flushPromises()
    expect(getWorkItemCounts).toHaveBeenCalledTimes(3)
    expect(api.disableDirectoryRelayUser).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="add-whitelist-7"]').exists()).toBe(false)
  })

  it('prevents duplicate offboarding actions while disable is in flight', async () => {
    const pending = deferred<any>()
    const { wrapper, api } = await mountOffboarding((api) => {
      api.disableDirectoryRelayUser.mockReturnValue(pending.promise)
    })

    await wrapper.get('[data-testid="disable-relay-user-7"]').trigger('click')
    await wrapper.get('[data-testid="confirm-email-7"]').setValue('bob@example.org')
    const confirm = wrapper.get('[data-testid="confirm-disable-relay-user-7"]')
    await confirm.trigger('click')
    await confirm.trigger('click')

    expect(api.disableDirectoryRelayUser).toHaveBeenCalledTimes(1)
    expect(wrapper.get('[data-testid="confirm-disable-relay-user-7"]').classes()).toContain('is-loading')
  })

  it('keeps a failed disable result visible inside the active dialog', async () => {
    const { wrapper } = await mountOffboarding((api) => {
      api.disableDirectoryRelayUser.mockRejectedValue(new Error('synthetic disable failure'))
    })

    await wrapper.get('[data-testid="disable-relay-user-7"]').trigger('click')
    await wrapper.get('[data-testid="confirm-email-7"]').setValue('bob@example.org')
    await wrapper.get('[data-testid="confirm-disable-relay-user-7"]').trigger('click')
    await flushPromises()

    const dialog = wrapper.get('[data-testid="offboarding-disable-dialog"]').element.closest('.el-dialog')
    expect(dialog?.textContent).toContain('synthetic disable failure')
    expect(dialog?.querySelector('[data-testid="offboarding-disable-error"] .el-alert--error')).not.toBeNull()
  })

  it('switches offboarding copy to Chinese', async () => {
    setLocale('zh-CN')
    const { wrapper } = await mountOffboarding()

    expect(wrapper.text()).toContain('组织架构离职处理')
    expect(wrapper.text()).toContain('禁用后，该用户将无法继续使用 AI 接入')
    expect(wrapper.text()).toContain('禁用 AI 接入')

    await wrapper.get('[data-testid="disable-relay-user-7"]').trigger('click')
    expect(wrapper.text()).toContain('不会自动移除现有订阅')
  })
  it('keeps whitelisted users out of the candidate view and on their own tab', async () => {
    const { wrapper, api } = await mountOffboarding()

    expect(wrapper.find('[data-testid="offboarding-tab-candidates"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="offboarding-tab-candidates"]').text()).toContain('Pending review')
    expect(api.listDirectoryOffboardingWhitelist).not.toHaveBeenCalled()

    await wrapper.get('[data-testid="offboarding-tab-whitelist"]').trigger('click')
    await flushPromises()

    expect(api.listDirectoryOffboardingWhitelist).toHaveBeenCalledWith({ q: '', page: 1, page_size: 20 })
    expect(wrapper.find('[data-testid="offboarding-work-surface"]').exists()).toBe(false)
    const surface = wrapper.get('[data-testid="offboarding-whitelist-surface"]')
    expect(surface.find('[data-testid="offboarding-whitelist-11"]').exists()).toBe(true)
    expect(surface.find('[data-testid="disable-relay-user-11"]').exists()).toBe(false)
    expect(surface.text()).toContain('external advisor without a directory record')
    expect(wrapper.get('[data-testid="offboarding-whitelist-notice"]').text())
      .toContain('neither disables nor grants upstream AI access')
  })

  it('flags whitelist entries that are back in the directory', async () => {
    const { wrapper } = await mountOffboarding((api) => {
      api.listDirectoryOffboardingWhitelist.mockResolvedValue(whitelistPage([
        { ...whitelistEntry(11, 'carol', 'carol@example.com'), in_directory: true },
      ]))
    }, '/admin/directory/offboarding?tab=whitelist')

    expect(wrapper.get('[data-testid="offboarding-whitelist-in-directory"]').text()).toBe('Back in the directory')
  })

  it('adds a candidate to the whitelist with a required audited reason', async () => {
    const { wrapper, api, workItems } = await mountOffboarding()
    const invalidate = vi.spyOn(workItems, 'invalidateCounts')

    await wrapper.get('[data-testid="add-whitelist-7"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="offboarding-whitelist-dialog"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="offboarding-whitelist-submit"]').attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('neither disables nor grants upstream AI access')

    await wrapper.get('[data-testid="offboarding-whitelist-reason"]').setValue('  external advisor  ')
    await wrapper.get('[data-testid="offboarding-whitelist-submit"]').trigger('click')
    await flushPromises()

    expect(api.addDirectoryOffboardingWhitelist).toHaveBeenCalledWith(7, { reason: 'external advisor' })
    expect(invalidate).toHaveBeenCalled()
    // Both tab badges stay accurate without a manual refresh.
    expect(api.listDirectoryOffboardingWhitelist).toHaveBeenCalled()
    expect(wrapper.get('[data-testid="offboarding-success"]').text()).toContain('bob@example.org')
    expect(api.disableDirectoryRelayUser).not.toHaveBeenCalled()
  })

  it('surfaces whitelist submission failures inside the dialog', async () => {
    const { wrapper } = await mountOffboarding((api) => {
      api.addDirectoryOffboardingWhitelist.mockRejectedValue({ response: { data: { message: 'already whitelisted' } } })
    })

    await wrapper.get('[data-testid="add-whitelist-7"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="offboarding-whitelist-reason"]').setValue('reason')
    await wrapper.get('[data-testid="offboarding-whitelist-submit"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-testid="offboarding-whitelist-dialog-error"]').text()).toContain('already whitelisted')
  })

  it('removes a whitelist entry and refreshes the work item count', async () => {
    const { wrapper, api, workItems } = await mountOffboarding((api) => {
      api.listDirectoryOffboardingWhitelist
        .mockResolvedValueOnce(whitelistPage([whitelistEntry(11, 'carol', 'carol@example.com')]))
        .mockResolvedValueOnce(whitelistPage([]))
    }, '/admin/directory/offboarding?tab=whitelist')
    const invalidate = vi.spyOn(workItems, 'invalidateCounts')

    await wrapper.get('[data-testid="remove-whitelist-11"]').trigger('click')
    await flushPromises()

    expect(api.removeDirectoryOffboardingWhitelist).toHaveBeenCalledWith(11)
    expect(invalidate).toHaveBeenCalled()
    expect(wrapper.get('[data-testid="offboarding-whitelist-success"]').text()).toContain('carol@example.com')
    expect(api.disableDirectoryRelayUser).not.toHaveBeenCalled()
  })
  it('keeps the whitelist search and page in the URL and reloads on history navigation', async () => {
    const { wrapper, api, router } = await mountOffboarding((api) => {
      api.listDirectoryOffboardingWhitelist.mockImplementation(({ q, page }: { q: string; page: number }) =>
        Promise.resolve(whitelistPage([whitelistEntry(11, `wl-${q || 'all'}-${page}`, 'wl@example.com')], page, 42)))
    }, '/admin/directory/offboarding?tab=whitelist')

    expect(api.listDirectoryOffboardingWhitelist).toHaveBeenCalledWith({ q: '', page: 1, page_size: 20 })

    await wrapper.get('input[type="search"]').setValue(' advisor ')
    await wrapper.get('[data-testid="offboarding-whitelist-search"]').trigger('click')
    await flushPromises()

    expect(api.listDirectoryOffboardingWhitelist).toHaveBeenLastCalledWith({ q: 'advisor', page: 1, page_size: 20 })
    expect(router.currentRoute.value.query.tab).toBe('whitelist')
    expect(router.currentRoute.value.query.q).toBe('advisor')

    await router.push('/admin/directory/offboarding?tab=whitelist&q=intern&page=2')
    await flushPromises()
    expect(api.listDirectoryOffboardingWhitelist).toHaveBeenLastCalledWith({ q: 'intern', page: 2, page_size: 20 })

    router.back()
    await flushPromises()
    expect(api.listDirectoryOffboardingWhitelist).toHaveBeenLastCalledWith({ q: 'advisor', page: 1, page_size: 20 })
  })

  it('does not reload candidates when switching to the whitelist tab', async () => {
    const { wrapper, api } = await mountOffboarding()
    const candidateCalls = api.listDirectoryOffboardingCandidates.mock.calls.length

    await wrapper.get('[data-testid="offboarding-tab-whitelist"]').trigger('click')
    await flushPromises()

    expect(api.listDirectoryOffboardingCandidates.mock.calls.length).toBe(candidateCalls)
    expect(api.listDirectoryOffboardingWhitelist).toHaveBeenCalledTimes(1)
  })

  it('renders an empty whitelist with Element Plus', async () => {
    const { wrapper } = await mountOffboarding((api) => {
      api.listDirectoryOffboardingWhitelist.mockResolvedValue(whitelistPage([]))
    }, '/admin/directory/offboarding?tab=whitelist')

    expect(wrapper.find('.el-empty').exists()).toBe(true)
    expect(wrapper.get('[data-testid="offboarding-whitelist-surface"]').text()).toContain('No whitelisted users')
  })

  it('surfaces whitelist load failures without showing the empty state', async () => {
    const { wrapper } = await mountOffboarding((api) => {
      api.listDirectoryOffboardingWhitelist.mockRejectedValue(new Error('whitelist down'))
    }, '/admin/directory/offboarding?tab=whitelist')

    expect(wrapper.get('[data-testid="offboarding-whitelist-error"]').text()).toContain('whitelist down')
    expect(wrapper.find('.el-empty').exists()).toBe(false)
  })

  it('lists disabled accounts with disabled time, trigger and operator', async () => {
    const { wrapper, api } = await mountOffboarding((api) => {
      api.listDirectoryDisabledOffboarding.mockResolvedValue(disabledPage([
        disabledEntry(9, 'dave', 'dave@example.org'),
        { ...disabledEntry(10, 'erin', 'erin@example.org'), trigger: 'automatic', performed_by_user_id: 0 },
      ]))
    }, '/admin/directory/offboarding?tab=disabled')

    expect(api.listDirectoryDisabledOffboarding).toHaveBeenCalledWith({ q: '', page: 1, page_size: 20 })
    const dave = wrapper.get('[data-testid="offboarding-disabled-9"]')
    expect(dave.text()).toContain('Disabled at')
    expect(dave.text()).toContain('Manual')
    expect(dave.text()).toContain('User 1')
    expect(dave.text()).not.toContain('relay_sso')
    const erin = wrapper.get('[data-testid="offboarding-disabled-10"]')
    expect(erin.text()).toContain('Automatic')
    expect(erin.text()).toContain('System')
  })

  it('restores a disabled account with one click after confirmation', async () => {
    const { wrapper, api, workItems } = await mountOffboarding(undefined, '/admin/directory/offboarding?tab=disabled')
    const invalidate = vi.spyOn(workItems, 'invalidateCounts')

    await wrapper.get('[data-testid="restore-relay-user-9"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="offboarding-restore-dialog"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('re-enables the upstream Relay user')

    await wrapper.get('[data-testid="confirm-restore-9"]').trigger('click')
    await flushPromises()

    expect(api.restoreDirectoryOffboardingCandidate).toHaveBeenCalledWith(9)
    expect(invalidate).toHaveBeenCalled()
    expect(api.listDirectoryDisabledOffboarding).toHaveBeenCalledTimes(2)
    expect(wrapper.get('[data-testid="offboarding-disabled-success"]').text()).toContain('dave@example.org')
    expect(api.disableDirectoryRelayUser).not.toHaveBeenCalled()
  })

  it('surfaces restore failures inside the restore dialog', async () => {
    const { wrapper } = await mountOffboarding((api) => {
      api.restoreDirectoryOffboardingCandidate.mockRejectedValue(new Error('restore failed'))
    }, '/admin/directory/offboarding?tab=disabled')

    await wrapper.get('[data-testid="restore-relay-user-9"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="confirm-restore-9"]').trigger('click')
    await flushPromises()

    const dialog = wrapper.get('[data-testid="offboarding-restore-dialog"]').element.closest('.el-dialog')
    expect(dialog?.textContent).toContain('restore failed')
    expect(wrapper.find('[data-testid="offboarding-restore-error"] .el-alert--error').exists()).toBe(true)
  })
})
