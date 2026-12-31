import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { ElMessage } from 'element-plus'
import AccountQuotaPanel from '@/components/admin/AccountQuotaPanel.vue'
import AdminRelayAccountsView from '@/views/admin/AdminRelayAccountsView.vue'
import {
  getLatestAccountQuotaSweep,
  listAccountQuotas,
  startAccountQuotaSweep,
} from '@/api/accountQuota'
import type {
  AccountQuotaAccount,
  AccountQuotaItem,
  AccountQuotaObservation,
  AccountQuotaPage,
  AccountQuotaSnapshot,
  AccountQuotaSweep,
  AccountQuotaSweepResult,
} from '@/api/accountQuota'

vi.mock('@/api/accountQuota', () => ({
  getLatestAccountQuotaSweep: vi.fn(),
  getAccountQuotaSweep: vi.fn(),
  listAccountQuotas: vi.fn(),
  startAccountQuotaSweep: vi.fn(),
}))

vi.mock('@/api/adminUsers', () => ({
  listAdminUserSubscriptionOptions: vi.fn(),
}))

vi.mock('@/api/relayPlanning', () => ({
  applyRelayAccountConfiguration: vi.fn(),
  listRelayAccountConfigurations: vi.fn(),
}))

const mockListAccountQuotas = vi.mocked(listAccountQuotas)
const mockStartSweep = vi.mocked(startAccountQuotaSweep)
const mockLatestSweep = vi.mocked(getLatestAccountQuotaSweep)

function deferredResponse() {
  let resolve!: (value: any) => void
  let reject!: (error: Error) => void
  const promise = new Promise<any>((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}

function makeAccount(overrides: Partial<AccountQuotaAccount> = {}): AccountQuotaAccount {
  return {
    id: 11,
    name: 'Account Alpha',
    email: 'alice@example.com',
    status: 'active',
    schedulable: true,
    shadow: false,
    auto_reset_credit_enabled: false,
    groups: [{ id: 42, name: 'Group Alpha', priority: 0 }],
    ...overrides,
  }
}

function makeItem(options: {
  account?: Partial<AccountQuotaAccount>
  observation?: AccountQuotaObservation | null
  snapshot?: AccountQuotaSnapshot | null
} = {}): AccountQuotaItem {
  return {
    account: makeAccount(options.account),
    observation: options.observation ?? null,
    snapshot: options.snapshot ?? null,
  }
}

function makeSweep(overrides: Partial<AccountQuotaSweep> = {}): AccountQuotaSweep {
  return {
    id: 9,
    status: 'completed',
    scope: 'all',
    include_auto_reset: false,
    total_count: 1,
    processed_count: 1,
    success_count: 1,
    skipped_count: 0,
    failed_count: 0,
    created_at: '2026-01-02T03:00:00Z',
    started_at: '2026-01-02T03:00:01Z',
    finished_at: '2026-01-02T03:00:03Z',
    last_error: null,
    results: [],
    ...overrides,
  }
}

function makeResult(overrides: Partial<AccountQuotaSweepResult> = {}): AccountQuotaSweepResult {
  return {
    account_id: 11,
    status: 'succeeded',
    error_code: '',
    message: '',
    observation: null,
    ...overrides,
  }
}

function makePage(items: AccountQuotaItem[], latestSweep: AccountQuotaSweep | null = null): AccountQuotaPage {
  return { provider_id: 7, platform: 'openai', items, total: items.length, latest_sweep: latestSweep }
}

function resolvePage(page: AccountQuotaPage) {
  mockListAccountQuotas.mockResolvedValue({ data: { data: page } } as any)
}

function mountPanel(platform = 'openai') {
  return mount(AccountQuotaPanel, {
    props: { providerId: 7, platform },
    global: {
      stubs: {
        teleport: true,
        // Element Plus select poppers recurse under a stubbed teleport; the panel
        // only needs the filter option labels, so use a native select in tests.
        ElSelect: {
          props: ['modelValue'],
          emits: ['update:modelValue', 'change'],
          template: '<select :value="modelValue"><slot /></select>',
        },
        ElOption: { props: ['label', 'value'], template: '<option :value="value">{{ label }}</option>' },
      },
    },
  })
}

function fullObservation(): AccountQuotaObservation {
  return {
    sweep_id: 9,
    observed_at: '2026-01-02T03:04:05Z',
    plan_type: 'plus',
    windows: [
      { used_percent: 42, window_seconds: 18000, resets_at: '2026-01-02T08:00:00Z' },
      { used_percent: 91.5, window_seconds: 604800, resets_at: '2026-01-07T08:00:00Z' },
    ],
    credits: { has_credits: true, unlimited: false, balance: '12.50' },
    reset_credits: {
      available: 2,
      expires_at: ['2026-02-01T00:00:00Z', '2026-01-15T00:00:00Z'],
    },
  }
}

function cachedSnapshot(): AccountQuotaSnapshot {
  return {
    observed_at: '2025-12-30T00:00:00Z',
    usage_updated_at: null,
    credits: { has_credits: false, unlimited: false, balance: null },
    reset_credits: { available: 0, expires_at: [] },
  }
}

describe('AccountQuotaPanel', () => {
  beforeEach(() => {
    vi.resetAllMocks()
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
  })

  it('uses newer Relay credit facts and retires expired quota windows', async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-01-08T01:00:00Z'))
    resolvePage(makePage([makeItem({ account: { id: 11 }, observation: fullObservation(),
      snapshot: { ...cachedSnapshot(), usage_updated_at: '2026-01-08T00:59:00Z' } })]))
    const wrapper = mountPanel()
    await flushPromises()
    expect.soft(wrapper.get('[data-testid="quota-window-7d-11"]').text()).toContain('—')
    expect.soft(wrapper.get('[data-testid="quota-reset-credits-11"]').text()).toBe('0')
    wrapper.unmount()
  })

  it('renders observation windows, credits and reset credits, and falls back to the snapshot', async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-01-02T03:05:00Z'))
    resolvePage(makePage([
      makeItem({ account: { id: 11, name: 'Account Alpha' }, observation: fullObservation() }),
      makeItem({
        account: { id: 12, name: 'Account Beta', email: 'bob@example.org', auto_reset_credit_enabled: true },
        snapshot: cachedSnapshot(),
      }),
    ]))
    const wrapper = mountPanel()
    await flushPromises()

    expect(mockListAccountQuotas).toHaveBeenCalledWith({ provider_id: 7, platform: 'openai' })
    expect(wrapper.get('[data-testid="quota-window-5h-11"]').text()).toContain('42%')
    expect(wrapper.get('[data-testid="quota-window-7d-11"]').text()).toContain('91.5%')
    expect(wrapper.get('[data-testid="quota-window-5h-11"]').text()).toContain('2026-01-02')
    expect(wrapper.get('[data-testid="quota-credits-11"]').text()).toContain('12.50')
    expect(wrapper.get('[data-testid="quota-reset-credits-11"]').text()).toContain('2')
    expect(wrapper.get('[data-testid="quota-reset-credits-11"]').text()).toContain('2026-01-15')
    expect(wrapper.get('[data-testid="quota-observed-11"]').text()).toContain('Plan plus')

    // A snapshot-only account keeps the cached credit facts but no usage windows.
    expect(wrapper.get('[data-testid="quota-window-5h-12"]').text()).toContain('—')
    expect(wrapper.get('[data-testid="quota-window-7d-12"]').text()).toContain('—')
    expect(wrapper.get('[data-testid="quota-credits-12"]').text()).toContain('No credits')
    expect(wrapper.get('[data-testid="quota-reset-credits-12"]').text()).toContain('0')
    expect(wrapper.get('[data-testid="quota-no-observation-12"]').text()).toContain('No sweep observation yet')
    expect(wrapper.get('[data-testid="quota-observed-12"]').text()).toContain('Snapshot')

    wrapper.unmount()
  })

  it('opens the refresh-all confirmation with the default eligible count and starts the sweep', async () => {
    const items = [
      makeItem({ account: { id: 11, name: 'Account Alpha' } }),
      makeItem({ account: { id: 12, name: 'Account Beta' } }),
      makeItem({ account: { id: 13, name: 'Account Gamma', auto_reset_credit_enabled: true } }),
    ]
    resolvePage(makePage(items))
    mockStartSweep.mockResolvedValue({
      data: { data: makeSweep({ status: 'queued', total_count: 2, processed_count: 0, success_count: 0 }) },
    } as any)
    const wrapper = mountPanel()
    await flushPromises()

    await wrapper.get('[data-testid="quota-refresh-all"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-testid="quota-confirm-count"]').text()).toBe('2')
    expect(wrapper.get('[data-testid="quota-confirm-scope"]').text()).toContain('Refresh all eligible accounts')
    expect(wrapper.get('[data-testid="quota-confirm-auto-reset-note"]').text()).toContain('1 account(s)')

    await wrapper.get('[data-testid="quota-confirm-start"]').trigger('click')
    await flushPromises()

    expect(mockStartSweep).toHaveBeenCalledWith({ provider_id: 7, platform: 'openai' })
    wrapper.unmount()
  })

  it('shows progress for a running sweep and stops polling when the latest sweep finishes', async () => {
    const runningSweep = makeSweep({
      status: 'running',
      total_count: 3,
      processed_count: 1,
      success_count: 1,
      finished_at: null,
    })
    const completedSweep = makeSweep({ status: 'completed', total_count: 3, processed_count: 3, success_count: 3 })
    mockListAccountQuotas
      .mockResolvedValueOnce({ data: { data: makePage([makeItem()], runningSweep) } } as any)
      .mockResolvedValue({ data: { data: makePage([makeItem()], completedSweep) } } as any)
    mockLatestSweep.mockResolvedValue({ data: { data: completedSweep } } as any)
    const success = vi.spyOn(ElMessage, 'success')
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })

    const wrapper = mountPanel()
    await flushPromises()

    expect(wrapper.find('[data-testid="quota-progress"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="quota-progress-counts"]').text()).toContain('1 / 3')

    vi.advanceTimersByTime(2000)
    await flushPromises()
    await flushPromises()

    expect(mockLatestSweep).toHaveBeenCalledWith({ provider_id: 7 })
    expect(mockListAccountQuotas).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="quota-progress"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="quota-last-sweep"]').text()).toContain('Completed')
    expect(success).toHaveBeenCalledTimes(1)

    // Polling stopped: another interval tick must not read the latest sweep again.
    vi.advanceTimersByTime(4000)
    await flushPromises()
    expect(mockLatestSweep).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it.each(['completed', 'running', 'empty', 'failed'])(
    'keeps a confirmed sweep when an older reload settles (%s)', async mode => {
      vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
      const old = deferredResponse()
      const queued = makeSweep({ id: 6, status: 'queued', total_count: 3, success_count: 0, processed_count: 0, finished_at: null })
      const running = { ...queued, status: 'running', processed_count: 2, success_count: 2 }
      const done = makeSweep({ id: 6, total_count: 3, success_count: 3, processed_count: 3 })
      const accounts = [11, 12, 13].map(id => makeItem({ account: { id } }))
      const page = (sweep: AccountQuotaSweep | null) => ({ data: { data: makePage(accounts, sweep) } }) as any
      mockListAccountQuotas
        .mockResolvedValueOnce(page(mode === 'empty' ? null : makeSweep({ id: 4 })))
        .mockReturnValueOnce(old.promise)
        .mockResolvedValue(page(done))
      mockStartSweep.mockResolvedValueOnce({ data: { data: queued } } as any)
      mockLatestSweep.mockResolvedValueOnce({ data: { data: running } } as any).mockResolvedValue({ data: { data: done } } as any)
      const wrapper = mountPanel()
      try {
        await flushPromises()
        const reload = wrapper.get('[data-testid="quota-reload"]')
        const start = wrapper.get<HTMLButtonElement>('[data-testid="quota-refresh-all"]')
        await reload.trigger('click')
        expect(start.element.disabled).toBe(false)
        await start.trigger('click')
        await flushPromises()
        await wrapper.get('[data-testid="quota-confirm-start"]').trigger('click')
        await flushPromises()
        expect(wrapper.get('[data-testid="quota-progress-counts"]').text()).toContain('0 / 3')

        if (mode === 'failed') old.reject(new Error('old read'))
        else old.resolve(page(mode === 'empty' ? null : makeSweep({
          id: 5, status: mode === 'running' ? 'running' : 'completed', total_count: 2,
        })))
        await flushPromises()
        expect(wrapper.get('[data-testid="quota-progress-counts"]').text()).toContain('0 / 3')
        expect(wrapper.find('[data-testid="quota-error"]').exists()).toBe(false)
        expect(start.element.disabled).toBe(true)
        expect(reload.classes()).not.toContain('is-loading')
        await vi.advanceTimersByTimeAsync(2000)
        expect(wrapper.get('[data-testid="quota-progress-counts"]').text()).toContain('2 / 3')
        await vi.advanceTimersByTimeAsync(4000)
        expect(mockLatestSweep).toHaveBeenCalledTimes(2)
        expect(mockListAccountQuotas).toHaveBeenCalledTimes(3)
        expect(mockStartSweep).toHaveBeenCalledTimes(1)
        expect(start.element.disabled).toBe(false)
      } finally { wrapper.unmount() }
    },
  )

  it.each(['reload', 'poll'])('announces completion once when %s finishes before the other read', async winner => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    const pending = deferredResponse()
    const active = makeSweep({ id: 6, status: 'running', total_count: 3, processed_count: 1, finished_at: null })
    const done = makeSweep({ id: 6, total_count: 3, processed_count: 3, success_count: 3 })
    const activePage = { data: { data: makePage([makeItem()], active) } } as any
    const donePage = { data: { data: makePage([makeItem()], done) } } as any
    mockListAccountQuotas.mockResolvedValueOnce(activePage)
      .mockReturnValueOnce(winner === 'poll' ? pending.promise : Promise.resolve(donePage))
      .mockResolvedValue(donePage)
    mockLatestSweep.mockReturnValueOnce(winner === 'reload' ? pending.promise : Promise.resolve({ data: { data: done } } as any))
    const success = vi.spyOn(ElMessage, 'success')
    const wrapper = mountPanel()
    try {
      await flushPromises()
      const reload = () => wrapper.get('[data-testid="quota-reload"]').trigger('click')
      if (winner === 'poll') await reload()
      await vi.advanceTimersByTimeAsync(2000)
      if (winner === 'reload') await reload()
      await flushPromises()
      pending.resolve(winner === 'poll' ? activePage : { data: { data: active } })
      await flushPromises()
      await vi.advanceTimersByTimeAsync(4000)
      expect(wrapper.get('[data-testid="quota-last-sweep"]').text()).toContain('Completed')
      expect(success).toHaveBeenCalledTimes(1)
      expect(mockLatestSweep).toHaveBeenCalledTimes(1)
      expect(mockListAccountQuotas).toHaveBeenCalledTimes(3)
      expect(mockStartSweep).not.toHaveBeenCalled()
    } finally { wrapper.unmount() }
  })

  it('keeps newer progress and accepts a newer task from a subsequent list', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    const oldList = deferredResponse()
    const progress = (id: number, processed: number) => makeSweep({
      id, status: 'running', total_count: 4, processed_count: processed, success_count: processed, finished_at: null,
    })
    const page = (id: number, processed: number) => ({ data: { data: makePage([makeItem()], progress(id, processed)) } }) as any
    mockListAccountQuotas.mockResolvedValueOnce(page(6, 1)).mockReturnValueOnce(oldList.promise)
      .mockResolvedValueOnce(page(7, 0))
    mockLatestSweep.mockResolvedValueOnce({ data: { data: progress(6, 3) } } as any)
    const wrapper = mountPanel()
    try {
      await flushPromises()
      const label = () => wrapper.get('[data-testid="quota-progress-counts"]').text()
      await wrapper.get('[data-testid="quota-reload"]').trigger('click')
      await vi.advanceTimersByTimeAsync(2000)
      oldList.resolve(page(6, 1))
      await flushPromises()
      expect(label()).toContain('3 / 4')
      await wrapper.get('[data-testid="quota-reload"]').trigger('click')
      await flushPromises()
      expect(label()).toContain('0 / 4')
      expect(mockStartSweep).not.toHaveBeenCalled()
    } finally { wrapper.unmount() }
  })

  it('releases an old platform poll without letting its reply affect a new visit', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    const oldPoll = deferredResponse()
    const active = makeSweep({ id: 7, status: 'running', total_count: 4, processed_count: 1, finished_at: null })
    resolvePage(makePage([makeItem()], active))
    mockLatestSweep.mockReturnValueOnce(oldPoll.promise)
      .mockResolvedValueOnce({ data: { data: { ...active, processed_count: 2, success_count: 2 } } } as any)
    const wrapper = mountPanel()
    try {
      await flushPromises()
      await vi.advanceTimersByTimeAsync(2000)
      await wrapper.setProps({ platform: 'anthropic' })
      await wrapper.setProps({ platform: 'openai' })
      await flushPromises()
      await vi.advanceTimersByTimeAsync(2000)
      expect(mockLatestSweep).toHaveBeenCalledTimes(2)
      oldPoll.resolve({ data: { data: active } })
      await flushPromises()
      expect(wrapper.get('[data-testid="quota-progress-counts"]').text()).toContain('2 / 4')
    } finally { wrapper.unmount() }
  })

  it('keeps a legitimate concurrent reload after a rejected start without retrying the write', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    const reload = deferredResponse()
    mockListAccountQuotas.mockResolvedValueOnce({ data: { data: makePage([makeItem()]) } } as any)
      .mockReturnValueOnce(reload.promise)
    mockStartSweep.mockRejectedValueOnce({ response: { status: 409 } })
    const wrapper = mountPanel()
    try {
      await flushPromises()
      await wrapper.get('[data-testid="quota-reload"]').trigger('click')
      await wrapper.get('[data-testid="quota-refresh-all"]').trigger('click')
      await flushPromises()
      await wrapper.get('[data-testid="quota-confirm-start"]').trigger('click')
      await flushPromises()
      reload.resolve({ data: { data: makePage([makeItem()], makeSweep({
        id: 7, status: 'running', total_count: 2, processed_count: 1, finished_at: null,
      })) } })
      await flushPromises()
      expect(wrapper.get('[data-testid="quota-progress-counts"]').text()).toContain('1 / 2')
      expect(wrapper.get<HTMLButtonElement>('[data-testid="quota-refresh-all"]').element.disabled).toBe(true)
      expect(mockStartSweep).toHaveBeenCalledTimes(1)
    } finally { wrapper.unmount() }
    await vi.advanceTimersByTimeAsync(4000)
    expect(mockLatestSweep).not.toHaveBeenCalled()
  })

  it('renders the sanitized message and reason code of a failed account result', async () => {
    const failedResult = makeResult({
      account_id: 11,
      status: 'failed',
      error_code: 'rate-limited',
      message: 'synthetic upstream failure',
    })
    const unknownResult = makeResult({
      account_id: 12,
      status: 'failed',
      error_code: 'brand-new-reason',
      message: 'opaque failure',
    })
    resolvePage(makePage(
      [
        makeItem({ account: { id: 11, name: 'Account Alpha' } }),
        makeItem({ account: { id: 12, name: 'Account Beta', email: 'bob@example.org' } }),
      ],
      makeSweep({ results: [failedResult, unknownResult] }),
    ))
    const wrapper = mountPanel()
    await flushPromises()

    const first = wrapper.get('[data-testid="quota-result-11"]').text()
    expect(first).toContain('Failed')
    expect(first).toContain('synthetic upstream failure')
    expect(first).toContain('rate-limited')

    const second = wrapper.get('[data-testid="quota-result-12"]').text()
    expect(second).toContain('opaque failure')
    expect(second).toContain('brand-new-reason')

    wrapper.unmount()
  })

  it('skips auto-reset accounts by default and sends the include flag when enabled', async () => {
    resolvePage(makePage([
      makeItem({ account: { id: 11, name: 'Account Alpha', auto_reset_credit_enabled: true } }),
      makeItem({ account: { id: 12, name: 'Account Beta', email: 'bob@example.org' } }),
    ]))
    mockStartSweep.mockResolvedValue({
      data: { data: makeSweep({ scope: 'selected', status: 'queued', total_count: 1, processed_count: 0, success_count: 0 }) },
    } as any)
    const wrapper = mountPanel()
    await flushPromises()

    await wrapper.get('[data-testid="quota-select-11"] input').setValue(true)
    await flushPromises()
    await wrapper.get('[data-testid="quota-refresh-selected"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-testid="quota-confirm-count"]').text()).toBe('0')
    expect((wrapper.get('[data-testid="quota-confirm-start"]').element as HTMLButtonElement).disabled).toBe(true)

    await wrapper.get('[data-testid="quota-include-auto-reset"] input').setValue(true)
    await flushPromises()

    expect(wrapper.get('[data-testid="quota-confirm-count"]').text()).toBe('1')
    await wrapper.get('[data-testid="quota-confirm-start"]').trigger('click')
    await flushPromises()

    expect(mockStartSweep).toHaveBeenCalledWith({
      provider_id: 7,
      platform: 'openai',
      account_ids: [11],
      include_auto_reset: true,
    })
    wrapper.unmount()
  })

  it('shows a neutral hint and hides the actions for a non-openai platform', async () => {
    const wrapper = mountPanel('anthropic')
    await flushPromises()

    expect(wrapper.find('[data-testid="quota-platform-hint"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="quota-refresh-all"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="quota-refresh-selected"]').exists()).toBe(false)
    expect(mockListAccountQuotas).not.toHaveBeenCalled()
    expect(mockLatestSweep).not.toHaveBeenCalled()

    wrapper.unmount()
  })
})

describe('AdminRelayAccountsView quota tab', () => {
  beforeEach(() => {
    vi.resetAllMocks()
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  function mountView() {
    return mount(AdminRelayAccountsView, {
      global: {
        stubs: {
          teleport: true,
          AppLayout: { template: '<div><slot /></div>' },
          ElFormItem: { props: ['label'], template: '<label>{{ label }}<slot /></label>' },
          ElSelect: {
            props: ['modelValue'],
            emits: ['update:modelValue', 'change'],
            methods: {
              change(event: Event) {
                const raw = (event.target as HTMLSelectElement).value
                const value = typeof this.modelValue === 'number' ? Number(raw) : raw
                this.$emit('update:modelValue', value)
                this.$emit('change', value)
              },
            },
            template: '<select :value="modelValue" @change="change"><slot /></select>',
          },
          ElOption: { props: ['label', 'value'], template: '<option :value="value">{{ label }}</option>' },
        },
      },
    })
  }

  it.each([
    { changes: ['anthropic'], expected: ['openai', 'anthropic'] },
    { changes: ['anthropic', 'openai'], expected: ['openai', 'openai'] },
  ])('defers configuration reads until returning from quota after $changes', async ({ changes, expected }) => {
    const adminUsers = await import('@/api/adminUsers') as any
    const relayPlanning = await import('@/api/relayPlanning') as any
    const providers = [7, 8].map(id => ({
      id, name: 'Relay ' + id, display_name: 'Relay ' + id,
      groups: [
        { group_id: '42', group_name: 'Group Alpha', platform: 'openai' },
        { group_id: '43', group_name: 'Group Beta', platform: 'anthropic' },
      ],
    }))
    adminUsers.listAdminUserSubscriptionOptions.mockResolvedValue({ data: { data: { providers } } })
    const comparison = relayPlanning.listRelayAccountConfigurations
    const stale = deferredResponse()
    comparison.mockReturnValueOnce(stale.promise).mockResolvedValue({ data: { data: { items: [], total: 0 } } })
    resolvePage(makePage([makeItem()]))
    const wrapper = mountView()
    const choose = async (platform: string) => {
      await wrapper.get('[data-testid="platform-select"]').setValue(platform)
      await flushPromises()
    }
    const switchTab = async (tab: 'quota' | 'config') => {
      await wrapper.get('#tab-' + tab).trigger('click')
      await flushPromises()
    }
    try {
      await flushPromises()
      await choose('openai')
      await switchTab('quota')
      for (const platform of changes) {
        await choose(platform)
        expect(wrapper.get('#pane-config').isVisible()).toBe(false)
        expect(wrapper.find('[data-testid="quota-platform-hint"]').exists()).toBe(platform !== 'openai')
      }
      stale.reject(new Error('previous platform'))
      await flushPromises()
      expect(wrapper.text()).not.toContain('previous platform')
      expect(comparison).toHaveBeenCalledTimes(1)

      await switchTab('config')
      expect(comparison.mock.calls.map(([params]: [{ platform: string }]) => params.platform)).toEqual(expected)
      await switchTab('quota')
      await switchTab('config')
      expect(comparison).toHaveBeenCalledTimes(2)
      await switchTab('quota')
      await choose('anthropic')
      await wrapper.get('[data-testid="provider-select"]').setValue(8)
      await flushPromises()
      expect(comparison).toHaveBeenCalledTimes(2)
      await choose('openai')
      expect(comparison).toHaveBeenCalledTimes(3)
      expect(comparison).toHaveBeenLastCalledWith({ provider_id: 8, platform: 'openai' })
      expect(wrapper.find('[data-testid="account-quota-panel"]').exists()).toBe(false)
      expect(mockStartSweep).not.toHaveBeenCalled()
      expect(relayPlanning.applyRelayAccountConfiguration).not.toHaveBeenCalled()
    } finally { wrapper.unmount() }
  })

  it('keeps the config tab free of quota calls and lazily mounts the quota panel', async () => {
    const adminUsers = await import('@/api/adminUsers') as any
    const relayPlanning = await import('@/api/relayPlanning') as any
    adminUsers.listAdminUserSubscriptionOptions.mockResolvedValue({
      data: {
        data: {
          providers: [{
            id: 7,
            name: 'relay',
            display_name: 'Relay',
            groups: [{ group_id: '42', group_name: 'Group Alpha', platform: 'openai' }],
          }],
        },
      },
    })
    relayPlanning.listRelayAccountConfigurations.mockResolvedValue({
      data: { data: { baseline_account_id: 0, items: [], total: 0 } },
    })
    resolvePage(makePage([makeItem()]))

    const wrapper = mountView()
    await flushPromises()
    expect(mockListAccountQuotas).not.toHaveBeenCalled()

    await wrapper.get('[data-testid="platform-select"]').setValue('openai')
    await flushPromises()
    expect(wrapper.find('[data-testid="account-quota-panel"]').exists()).toBe(false)
    expect(mockListAccountQuotas).not.toHaveBeenCalled()

    await wrapper.get('#tab-quota').trigger('click')
    await flushPromises()

    expect(mockListAccountQuotas).toHaveBeenCalledWith({ provider_id: 7, platform: 'openai' })
    expect(wrapper.find('[data-testid="account-quota-panel"]').exists()).toBe(true)
    // Element Plus keeps the inactive pane mounted with v-show, so the config
    // content must be hidden rather than absent.
    expect(wrapper.find('[data-testid="baseline-account"]').isVisible()).toBe(false)

    await wrapper.get('#tab-config').trigger('click')
    await flushPromises()
    expect(wrapper.get('#pane-config').attributes('style') ?? '').not.toContain('display: none')
    expect(wrapper.find('[data-testid="account-quota-panel"]').exists()).toBe(false)
    wrapper.unmount()
  })
})
