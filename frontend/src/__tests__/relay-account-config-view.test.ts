import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { ElDialog, ElMessage } from 'element-plus'
import AdminRelayAccountsView from '@/views/admin/AdminRelayAccountsView.vue'

vi.mock('@/api/adminUsers', () => ({
  listAdminUserSubscriptionOptions: vi.fn(),
}))

vi.mock('@/api/relayPlanning', () => ({
  applyRelayAccountConfiguration: vi.fn(),
  listRelayAccountConfigurations: vi.fn(),
}))

const resetCredits = new Map<number, number | null>([
  [11, 3],
  [12, 0],
  [13, 2],
  [14, null],
])

function creditSnapshot(id: number) {
  const available = resetCredits.get(id) ?? null
  return { reset_credits_available: available, reset_credit_expiries: Array(available ?? 0).fill('2099-01-01T00:00:00Z') }
}

const accounts = [
  { id: 11, name: 'Account Alpha', platform: 'openai', type: 'oauth', status: 'active', schedulable: true, group_relationships: [{ group_id: 42, priority: 0 }] },
  { id: 12, name: 'Account Beta', platform: 'openai', type: 'apikey', status: 'active', schedulable: false, group_relationships: [{ group_id: 43, priority: 0 }] },
  { id: 13, name: 'Account Gamma', platform: 'openai', type: 'oauth', status: 'disabled', schedulable: true, group_relationships: [{ group_id: 42, priority: 1 }] },
  { id: 14, name: 'Account Delta', platform: 'openai', type: 'apikey', status: 'active', schedulable: true, group_relationships: [] },
]

const baselinePage = {
  baseline_account_id: 0,
  items: accounts.map((account) => ({ account, configuration: { model_mapping: { 'gpt-4': 'gpt-4' } }, ...creditSnapshot(account.id) })),
  total: accounts.length,
}

const diffPage = {
  baseline_account_id: 11,
  baseline_configuration: { model_mapping: { 'gpt-4': 'gpt-4' }, extra: { privacy_mode: true } },
  items: [
    {
      account: accounts[0],
      configuration: { model_mapping: { 'gpt-4': 'gpt-4' }, extra: { privacy_mode: true } },
      ...creditSnapshot(11),
      diff: { matches: true },
    },
    {
      account: accounts[1],
      configuration: {},
      ...creditSnapshot(12),
      diff: {
        matches: false,
        missing_keys: ['model_mapping'],
        differing_keys: ['extra.privacy_mode'],
        additional_keys: ['extra.legacy_mode'],
      },
    },
    {
      account: accounts[2],
      configuration: { model_mapping: { 'gpt-4': 'gpt-4' }, extra: { privacy_mode: true } },
      ...creditSnapshot(13),
      diff: { matches: true },
    },
    {
      account: accounts[3],
      configuration: { model_mapping: { 'gpt-4': 'gpt-4' } },
      ...creditSnapshot(14),
      diff: { matches: false, differing_keys: ['extra.privacy_mode'] },
    },
  ],
  total: accounts.length,
}

function deferredResponse() {
  let resolve!: (value: any) => void
  let reject!: (reason: Error) => void
  const promise = new Promise<any>((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}

async function mountView() {
  const adminUsers = await import('@/api/adminUsers') as any
  const relayPlanning = await import('@/api/relayPlanning') as any
  adminUsers.listAdminUserSubscriptionOptions.mockResolvedValue({
    data: {
      data: {
        providers: [{
          id: 7,
          name: 'relay',
          display_name: 'Relay',
          groups: [
            { group_id: '42', group_name: 'Group Alpha', platform: 'openai' },
            { group_id: '43', group_name: 'Group Beta', platform: 'anthropic' },
            { group_id: '44', group_name: 'Group Composite', platform: 'composite' },
          ],
        }, { id: 8, name: 'relay-secondary', display_name: 'Relay Secondary', groups: [{ group_id: '44', group_name: 'Group Gamma', platform: 'openai' }] }],
      },
    },
  })
  relayPlanning.listRelayAccountConfigurations.mockImplementation((params: any) => Promise.resolve({
    data: { data: structuredClone(params?.baseline_account_id ? diffPage : baselinePage) },
  }))
  relayPlanning.applyRelayAccountConfiguration.mockResolvedValue({
    data: {
      data: {
        baseline_account_id: 11,
        results: [
          { account_id: 12, applied: true, diff: { matches: true } },
          { account_id: 14, applied: false, error: 'synthetic read-back failure', diff: { matches: false, missing_keys: ['model_mapping'] } },
        ],
      },
    },
  })

  const wrapper = mount(AdminRelayAccountsView, {
    global: {
      stubs: {
        teleport: true,
        AppLayout: { template: '<div><slot /></div>' },
        RelayAccountWorkspace: true,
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
  await flushPromises()
  return { wrapper, relayPlanning }
}

async function choosePlatformAndBaseline(wrapper: ReturnType<typeof mount>) {
  await wrapper.get('[data-testid="platform-select"]').setValue('openai')
  await flushPromises()
  await wrapper.get('[data-testid="set-baseline-11"]').trigger('click')
  await flushPromises()
}

describe('AdminRelayAccountsView', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    vi.resetAllMocks()
  })

  it('P15 distinguishes an unavailable list, retry and a successful empty response', async () => {
    const { wrapper, relayPlanning } = await mountView()
    const first = deferredResponse()
    relayPlanning.listRelayAccountConfigurations.mockReturnValueOnce(first.promise)
    await wrapper.get('[data-testid="platform-select"]').setValue('openai')
    const empty = 'No accounts found for this platform'
    expect.soft(wrapper.text()).not.toContain(empty)
    first.reject(new Error('503'))
    await flushPromises()
    expect(wrapper.find('.el-alert--error').exists()).toBe(true)
    expect.soft(wrapper.text()).not.toContain(empty)
    await wrapper.get('[data-testid="refresh-accounts"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('.el-alert--error').exists()).toBe(false)
    await wrapper.get('[data-testid="set-baseline-11"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="select-target-12"] input').setValue(true)
    await wrapper.get('[data-testid="open-apply-dialog"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="confirm-target-list"]').text()).toContain('Account Beta')
    await wrapper.get('[data-testid="apply-dialog"] .el-dialog__footer button').trigger('click')
    expect(wrapper.getComponent(ElDialog).props('modelValue')).toBe(false)
    expect(relayPlanning.applyRelayAccountConfiguration).not.toHaveBeenCalled()
    relayPlanning.listRelayAccountConfigurations.mockResolvedValueOnce({ data: { data: { items: [], total: 0 } } })
    await wrapper.get('[data-testid="refresh-accounts"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain(empty)
    wrapper.unmount()
  })

  it('loads accounts for the chosen platform without a baseline first', async () => {
    const { wrapper, relayPlanning } = await mountView()

    expect(relayPlanning.listRelayAccountConfigurations).not.toHaveBeenCalled()
    await wrapper.get('[data-testid="platform-select"]').setValue('openai')
    await flushPromises()

    expect(relayPlanning.listRelayAccountConfigurations).toHaveBeenCalledWith({ provider_id: 7, platform: 'openai' })
    expect(wrapper.find('[data-testid="deviation-match-11"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="deviation-diff-12"]').exists()).toBe(false)
  })

  it('shows native platforms and filters by the actual Composite membership', async () => {
    const { wrapper, relayPlanning } = await mountView()
    const adminUsers = await import('@/api/adminUsers')
    expect(adminUsers.listAdminUserSubscriptionOptions).toHaveBeenCalledWith('relay-accounts')
    const page = structuredClone(diffPage)
    page.items[0]!.account!.group_relationships = [{ group_id: 44, priority: 1 }]
    page.items[1]!.account!.platform = 'anthropic'
    page.items[1]!.account!.group_relationships = [{ group_id: 44, priority: 1 }]
    page.items[2]!.account!.group_relationships = [{ group_id: 45, priority: 1 }]
    page.items.splice(3)
    relayPlanning.listRelayAccountConfigurations.mockResolvedValue({ data: { data: page } })
    await wrapper.get('[data-testid="platform-select"]').setValue('composite')
    await flushPromises()
    await wrapper.get('[data-testid="group-filter"]').setValue('44')
    expect(wrapper.get('[data-testid="account-row-11"]').text()).toContain('openai')
    expect(wrapper.get('[data-testid="account-row-12"]').text()).toContain('anthropic')
    expect(wrapper.get('[data-testid="account-row-12"]').text()).toContain('Group Composite')
    expect(wrapper.find('[data-testid="account-row-13"]').exists()).toBe(false)
    expect((wrapper.get('[data-testid="select-target-12"] input').element as HTMLInputElement).disabled).toBe(true)
    expect(wrapper.get('[data-testid="deviation-summary"]').text()).toContain('0 account(s) deviate')
    wrapper.unmount()
  })

  it('reloads with the baseline and marks a matching account as not selectable', async () => {
    const { wrapper, relayPlanning } = await mountView()
    await choosePlatformAndBaseline(wrapper)

    expect(relayPlanning.listRelayAccountConfigurations).toHaveBeenLastCalledWith({
      provider_id: 7,
      platform: 'openai',
      baseline_account_id: 11,
    })
    expect(wrapper.get('[data-testid="deviation-match-11"]').text()).toContain('Matches baseline')
    expect((wrapper.get('[data-testid="select-target-11"] input').element as HTMLInputElement).disabled).toBe(true)
    expect(wrapper.get('[data-testid="deviation-match-13"]').text()).toContain('Matches baseline')
    expect((wrapper.get('[data-testid="select-target-13"] input').element as HTMLInputElement).disabled).toBe(true)
  })

  it('shows a deviating account with counts and viewable key names, and keeps it selectable', async () => {
    const { wrapper } = await mountView()
    await choosePlatformAndBaseline(wrapper)

    expect(wrapper.get('[data-testid="deviation-counts-12"]').text()).toBe('1 missing, 1 different, 1 extra')
    expect(wrapper.find('[data-testid="deviation-keys-12"]').exists()).toBe(false)

    await wrapper.get('[data-testid="toggle-keys-12"]').trigger('click')
    const keys = wrapper.get('[data-testid="deviation-keys-12"]')
    expect(keys.text()).toContain('model_mapping')
    expect(keys.text()).toContain('extra.privacy_mode')
    expect(keys.text()).toContain('extra.legacy_mode')
    expect(keys.text()).toContain('Missing keys')
    expect(keys.text()).toContain('Differing keys')
    expect(keys.text()).toContain('Additional keys')

    expect((wrapper.get('[data-testid="select-target-12"] input').element as HTMLInputElement).disabled).toBe(false)
  })

  it('hides accounts that match the baseline when only-deviating is toggled on', async () => {
    const { wrapper } = await mountView()
    await choosePlatformAndBaseline(wrapper)

    expect(wrapper.find('[data-testid="account-row-11"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="account-row-12"]').exists()).toBe(true)

    await wrapper.get('[data-testid="only-deviating-toggle"] input').setValue(true)
    await flushPromises()

    expect(wrapper.find('[data-testid="account-row-11"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="account-row-13"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="account-row-12"]').exists()).toBe(true)
  })

  it('filters the table by account type and narrows the deviation count with it', async () => {
    const { wrapper } = await mountView()
    await choosePlatformAndBaseline(wrapper)

    await wrapper.get('[data-testid="account-type-filter"]').setValue('apikey')
    await flushPromises()

    expect(wrapper.find('[data-testid="account-row-11"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="account-row-12"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="account-row-13"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="account-row-14"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="deviation-summary"]').text()).toContain('2 account(s) deviate from the baseline')
  })

  it('filters the table by group membership', async () => {
    const { wrapper } = await mountView()
    await choosePlatformAndBaseline(wrapper)

    await wrapper.get('[data-testid="group-filter"]').setValue('42')
    await flushPromises()

    expect(wrapper.find('[data-testid="account-row-11"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="account-row-12"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="account-row-13"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="account-row-14"]').exists()).toBe(false)
  })

  it('keeps the target and comparison when switching between narrow and wide layouts', async () => {
    let resize: ((event: { matches: boolean }) => void) | undefined
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: false,
      addEventListener: (_: string, callback: typeof resize) => {
        if (query === '(min-width: 1280px)') resize = callback
      },
      removeEventListener: vi.fn(),
    }))
    try {
      const { wrapper, relayPlanning } = await mountView()
      await choosePlatformAndBaseline(wrapper)
      const rows = wrapper.get('[data-testid="account-config-rows"]')
      await rows.get('[data-testid="select-target-12"] input').setValue(true)
      await rows.get('[data-testid="toggle-keys-12"]').trigger('click')
      resize?.({ matches: true })
      await flushPromises()
      expect(wrapper.find('[data-testid="account-config-rows"]').exists()).toBe(false)
      const table = wrapper.get('[data-testid="account-config-table"]')
      expect((table.get('[data-testid="select-target-12"] input').element as HTMLInputElement).checked).toBe(true)
      expect(table.get('[data-testid="deviation-keys-12"]').text()).toContain('model_mapping')
      expect(relayPlanning.listRelayAccountConfigurations).toHaveBeenCalledTimes(2)
      wrapper.unmount()
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it('includes group differences only after opt-in and reviews all affected relationships', async () => {
    const { wrapper, relayPlanning } = await mountView()
    await choosePlatformAndBaseline(wrapper)
    const groups = wrapper.get('[data-testid="copy-groups"] input')
    expect((groups.element as HTMLInputElement).checked).toBe(false)
    await wrapper.get('[data-testid="select-target-12"] input').setValue(true)
    await wrapper.get('[data-testid="open-apply-dialog"]').trigger('click')
    const page = structuredClone(diffPage)
    page.items[2]!.account!.group_relationships = [{ group_id: 99, priority: 1 }]
    page.items[2]!.diff = { matches: false, differing_keys: ['group_ids'] }
    relayPlanning.listRelayAccountConfigurations.mockResolvedValueOnce({ data: { data: page } })
    await groups.setValue(true)
    await flushPromises()
    expect(relayPlanning.listRelayAccountConfigurations).toHaveBeenLastCalledWith({
      platform: 'openai', provider_id: 7, baseline_account_id: 11, copy_groups: true,
    })
    expect(wrapper.findComponent(ElDialog).props('modelValue')).toBe(false)
    expect(wrapper.get('[data-testid="deviation-summary"]').text()).toContain('0 target(s) selected')
    await wrapper.get('[data-testid="select-target-13"] input').setValue(true)
    await wrapper.get('[data-testid="open-apply-dialog"]').trigger('click')
    await flushPromises()
    const dialog = wrapper.get('[data-testid="apply-dialog"]')
    expect(dialog.text()).toContain('Replace')
    expect(dialog.text()).toContain('Group Alpha (#42)')
    expect(dialog.text()).toContain('Remove #99')
    expect(relayPlanning.applyRelayAccountConfiguration).not.toHaveBeenCalled()
    await wrapper.get('[data-testid="confirm-apply"]').trigger('click')
    await flushPromises()
    expect(relayPlanning.applyRelayAccountConfiguration).toHaveBeenCalledWith({
      provider_id: 7, platform: 'openai', baseline_account_id: 11, target_account_ids: [13],
      copy_groups: true, expected_group_ids: { 11: [42], 13: [99] },
    })
    wrapper.unmount()
  })

  it('can select just groups and requires a fresh review after a conflict', async () => {
    const { wrapper, relayPlanning } = await mountView()
    await choosePlatformAndBaseline(wrapper)
    await wrapper.get('[data-testid="groups-only"]').trigger('click')
    await flushPromises()
    expect((wrapper.get('[data-testid="include-key-model_mapping"] input').element as HTMLInputElement).checked).toBe(false)
    expect(relayPlanning.listRelayAccountConfigurations).toHaveBeenLastCalledWith(expect.objectContaining({
      copy_groups: true, groups_only: true,
    }))
    await wrapper.get('[data-testid="select-target-14"] input').setValue(true)
    await wrapper.get('[data-testid="open-apply-dialog"]').trigger('click')
    relayPlanning.applyRelayAccountConfiguration.mockRejectedValueOnce({ response: { status: 409 } })
    const before = relayPlanning.listRelayAccountConfigurations.mock.calls.length
    await wrapper.get('[data-testid="confirm-apply"]').trigger('click')
    await flushPromises()
    expect(relayPlanning.applyRelayAccountConfiguration).toHaveBeenCalledTimes(1)
    expect(relayPlanning.applyRelayAccountConfiguration).toHaveBeenCalledWith(expect.objectContaining({
      copy_groups: true, groups_only: true, target_account_ids: [14], expected_group_ids: { 11: [42], 14: [] },
    }))
    expect(relayPlanning.listRelayAccountConfigurations).toHaveBeenCalledTimes(before + 1)
    expect(wrapper.findComponent(ElDialog).props('modelValue')).toBe(false)
    expect(wrapper.get('[data-testid="deviation-summary"]').text()).toContain('0 target(s) selected')
    await wrapper.get('[data-testid="clear-baseline"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="set-baseline-11"]').trigger('click')
    await flushPromises()
    expect((wrapper.get('[data-testid="copy-groups"] input').element as HTMLInputElement).checked).toBe(false)
    wrapper.unmount()
  })

  it.each(['refresh', 'apply'])('recovers a departed Composite baseline on settings-only %s', async (action) => {
    const { wrapper, relayPlanning } = await mountView()
    await wrapper.get('[data-testid="platform-select"]').setValue('composite')
    await flushPromises()
    await wrapper.get('[data-testid="set-baseline-11"]').trigger('click')
    await flushPromises()
    const conflict = { response: { status: 409 } }
    const list = relayPlanning.listRelayAccountConfigurations
    const before = list.mock.calls.length
    if (action === 'refresh') {
      list.mockRejectedValueOnce(conflict)
    } else {
      await wrapper.get('[data-testid="select-target-12"] input').setValue(true)
      await wrapper.get('[data-testid="open-apply-dialog"]').trigger('click')
      relayPlanning.applyRelayAccountConfiguration.mockRejectedValueOnce(conflict)
    }
    list.mockResolvedValueOnce({ data: { data: { ...baselinePage, items: baselinePage.items.slice(1), total: 3 } } })
    await wrapper.get(action === 'refresh' ? '[data-testid="refresh-accounts"]' : '[data-testid="confirm-apply"]').trigger('click')
    await flushPromises()
    expect(list).toHaveBeenCalledTimes(before + (action === 'refresh' ? 2 : 1))
    expect(list).toHaveBeenLastCalledWith({ provider_id: 7, platform: 'composite' })
    expect(relayPlanning.applyRelayAccountConfiguration).toHaveBeenCalledTimes(action === 'refresh' ? 0 : 1)
    expect(wrapper.get('[data-testid="baseline-account"]').text()).toBe('No baseline selected')
    expect(wrapper.find('[data-testid="account-row-11"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="account-row-12"]').text()).toContain('Account Beta')
    expect(wrapper.findComponent(ElDialog).props('modelValue')).toBe(false)
    wrapper.unmount()
  })

  it.each(['combined', 'partial', 'groups-only'])('retains %s choices but drops targets after a failed comparison', async (mode) => {
    const { wrapper, relayPlanning } = await mountView()
    await choosePlatformAndBaseline(wrapper)
    if (mode === 'groups-only') {
      await wrapper.get('[data-testid="groups-only"]').trigger('click')
    } else {
      await wrapper.get('[data-testid="copy-groups"] input').setValue(true)
    }
    await flushPromises()
    if (mode === 'partial') {
      await wrapper.get('[data-testid="include-key-model_mapping"] input').setValue(false)
      await flushPromises()
    }
    await wrapper.get('[data-testid="select-target-12"] input').setValue(true)
    await wrapper.get('[data-testid="open-apply-dialog"]').trigger('click')
    const list = relayPlanning.listRelayAccountConfigurations
    const selection = list.mock.calls.at(-1)![0]
    list.mockRejectedValueOnce({ response: { status: 422, data: { message: 'Comparison unavailable' } } })
    await wrapper.get('[data-testid="refresh-accounts"]').trigger('click')
    await flushPromises()
    expect(wrapper.findComponent(ElDialog).props('modelValue')).toBe(false)
    expect(wrapper.text()).toContain('Comparison unavailable')
    await wrapper.get('[data-testid="refresh-accounts"]').trigger('click')
    await flushPromises()
    expect(list).toHaveBeenLastCalledWith(selection)
    const checked = (name: string) => (wrapper.get(`[data-testid="${name}"] input`).element as HTMLInputElement).checked
    expect(checked('copy-groups')).toBe(true)
    expect(checked('include-key-model_mapping')).toBe(mode === 'combined')
    expect(checked('include-key-extra.privacy_mode')).toBe(mode !== 'groups-only')
    expect(checked('select-target-12')).toBe(false)
    expect(wrapper.get('[data-testid="open-apply-dialog"]').attributes('disabled')).toBeDefined()
    expect(relayPlanning.applyRelayAccountConfiguration).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it.each(['settings', 'combined', 'partial', 'groups-only', 'network'])('rechecks a failed %s submission without reusing its targets', async (mode) => {
    const { wrapper, relayPlanning } = await mountView()
    await wrapper.get('[data-testid="platform-select"]').setValue('composite')
    await flushPromises()
    await wrapper.get('[data-testid="set-baseline-11"]').trigger('click')
    await flushPromises()
    if (mode === 'groups-only') {
      await wrapper.get('[data-testid="groups-only"]').trigger('click')
    } else if (mode !== 'settings') {
      await wrapper.get('[data-testid="copy-groups"] input').setValue(true)
    }
    await flushPromises()
    if (mode === 'partial') {
      await wrapper.get('[data-testid="include-key-model_mapping"] input').setValue(false)
      await flushPromises()
    }
    const list = relayPlanning.listRelayAccountConfigurations
    const apply = relayPlanning.applyRelayAccountConfiguration
    const selection = list.mock.calls.at(-1)![0]
    const before = list.mock.calls.length
    for (const id of [12, 14]) {
      await wrapper.get(`[data-testid="select-target-${id}"] input`).setValue(true)
    }
    await wrapper.get('[data-testid="open-apply-dialog"]').trigger('click')
    const reloaded = structuredClone(diffPage)
    reloaded.items[3]!.account!.platform = 'anthropic'
    list.mockResolvedValue({ data: { data: reloaded } })
    apply.mockRejectedValueOnce(mode === 'network' ? new Error('Connection lost') : {
      response: { status: 422, data: { message: 'Target platform changed' } },
    })
    await wrapper.get('[data-testid="confirm-apply"]').trigger('click')
    await flushPromises()
    expect(apply).toHaveBeenCalledWith(expect.objectContaining({ target_account_ids: [12, 14] }))
    expect(wrapper.findComponent(ElDialog).props('modelValue')).toBe(false)
    expect(list).toHaveBeenCalledTimes(before + 1)
    expect(list).toHaveBeenLastCalledWith(selection)
    expect((wrapper.get('[data-testid="select-target-14"] input').element as HTMLInputElement).disabled).toBe(true)
    await wrapper.get('[data-testid="refresh-accounts"]').trigger('click')
    await flushPromises()
    expect(list).toHaveBeenLastCalledWith(selection)
    expect((wrapper.get('[data-testid="select-target-12"] input').element as HTMLInputElement).checked).toBe(false)
    expect(wrapper.get('[data-testid="open-apply-dialog"]').attributes('disabled')).toBeDefined()
    expect(apply).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('requires new targets if a combined refresh loses every selected setting', async () => {
    const { wrapper, relayPlanning } = await mountView()
    await choosePlatformAndBaseline(wrapper)
    await wrapper.get('[data-testid="copy-groups"] input').setValue(true)
    await flushPromises()
    await wrapper.get('[data-testid="select-target-12"] input').setValue(true)
    const page = structuredClone(diffPage)
    page.items[0]!.configuration = {}
    page.items[1]!.diff = { matches: false, differing_keys: ['group_ids'] }
    relayPlanning.listRelayAccountConfigurations.mockResolvedValueOnce({ data: { data: page } })
    await wrapper.get('[data-testid="refresh-accounts"]').trigger('click')
    await flushPromises()
    expect((wrapper.get('[data-testid="select-target-12"] input').element as HTMLInputElement).checked).toBe(false)
    await wrapper.get('[data-testid="refresh-accounts"]').trigger('click')
    await flushPromises()
    expect(relayPlanning.listRelayAccountConfigurations).toHaveBeenLastCalledWith(expect.objectContaining({
      copy_groups: true, groups_only: true,
    }))
    expect((wrapper.get('[data-testid="include-key-model_mapping"] input').element as HTMLInputElement).checked).toBe(false)
    wrapper.unmount()
  })

  it('keeps the baseline on an unrelated validation error', async () => {
    const { wrapper, relayPlanning } = await mountView()
    await wrapper.get('[data-testid="platform-select"]').setValue('composite')
    await flushPromises()
    await wrapper.get('[data-testid="set-baseline-11"]').trigger('click')
    await flushPromises()
    const list = relayPlanning.listRelayAccountConfigurations
    const before = list.mock.calls.length
    list.mockRejectedValueOnce({ response: { status: 422, data: { message: 'Invalid selection' } } })
    await wrapper.get('[data-testid="refresh-accounts"]').trigger('click')
    await flushPromises()
    expect(list).toHaveBeenCalledTimes(before + 1)
    expect(wrapper.text()).toContain('Invalid selection')
    expect(wrapper.find('[data-testid="clear-baseline"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('shows remaining accounts if the baseline has left Composite before confirmation', async () => {
    const { wrapper, relayPlanning } = await mountView()
    await wrapper.get('[data-testid="platform-select"]').setValue('composite')
    await flushPromises()
    await wrapper.get('[data-testid="set-baseline-11"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="groups-only"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="select-target-12"] input').setValue(true)
    await wrapper.get('[data-testid="open-apply-dialog"]').trigger('click')
    const conflict = { response: { status: 409 } }
    relayPlanning.applyRelayAccountConfiguration.mockRejectedValueOnce(conflict)
    relayPlanning.listRelayAccountConfigurations
      .mockRejectedValueOnce(conflict)
      .mockResolvedValueOnce({ data: { data: { ...baselinePage, items: baselinePage.items.slice(1), total: 3 } } })
    await wrapper.get('[data-testid="confirm-apply"]').trigger('click')
    await flushPromises()
    expect(relayPlanning.applyRelayAccountConfiguration).toHaveBeenCalledTimes(1)
    expect(relayPlanning.listRelayAccountConfigurations).toHaveBeenLastCalledWith({ provider_id: 7, platform: 'composite' })
    expect(wrapper.get('[data-testid="baseline-account"]').text()).toBe('No baseline selected')
    expect(wrapper.find('[data-testid="account-row-11"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="account-row-12"]').text()).toContain('Account Beta')
    expect(wrapper.findComponent(ElDialog).props('modelValue')).toBe(false)
    wrapper.unmount()
  })

  it('keeps settings unchecked after deselecting groups and blocks an empty copy', async () => {
    const { wrapper, relayPlanning } = await mountView()
    await choosePlatformAndBaseline(wrapper)
    await wrapper.get('[data-testid="groups-only"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="open-apply-dialog"]').text()).toBe('Copy groups only')
    await wrapper.get('[data-testid="copy-groups"] input').setValue(false)
    await flushPromises()
    expect((wrapper.get('[data-testid="include-key-model_mapping"] input').element as HTMLInputElement).checked).toBe(false)
    expect(wrapper.text()).toContain('Select at least one setting or group membership')
    expect((wrapper.get('[data-testid="select-target-12"] input').element as HTMLInputElement).disabled).toBe(true)
    await wrapper.get('[data-testid="include-key-model_mapping"] input').setValue(true)
    await flushPromises()
    expect((wrapper.get('[data-testid="select-target-12"] input').element as HTMLInputElement).disabled).toBe(false)
    expect(relayPlanning.listRelayAccountConfigurations).toHaveBeenLastCalledWith({
      provider_id: 7, platform: 'openai', baseline_account_id: 11, ignore_keys: 'extra.privacy_mode',
    })
    expect(relayPlanning.applyRelayAccountConfiguration).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('shows priority-only changes and a group read-back failure on a baseline without settings', async () => {
    const { wrapper, relayPlanning } = await mountView()
    await wrapper.get('[data-testid="platform-select"]').setValue('openai')
    await flushPromises()
    const page = structuredClone(diffPage)
    page.items[0]!.configuration = {}
    page.items[0]!.account!.group_relationships = [{ group_id: 42, priority: 2 }, { group_id: 43, priority: 1 }]
    page.items[1]!.account!.group_relationships = [{ group_id: 42, priority: 1 }, { group_id: 43, priority: 2 }]
    page.items[1]!.diff = { matches: false, differing_keys: ['group_ids'] }
    relayPlanning.listRelayAccountConfigurations.mockResolvedValue({ data: { data: page } })
    relayPlanning.applyRelayAccountConfiguration.mockResolvedValueOnce({ data: { data: {
      results: [{ account_id: 12, applied: false, diff: page.items[1]!.diff }],
    } } })
    await wrapper.get('[data-testid="set-baseline-11"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="copy-groups"] input').setValue(true)
    await flushPromises()
    await wrapper.get('[data-testid="select-target-12"] input').setValue(true)
    await wrapper.get('[data-testid="open-apply-dialog"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="confirm-group-order"]').text()).toBe('Group Beta (#43) → Group Alpha (#42)')
    expect(wrapper.get('[data-testid="confirm-target-list"]').text()).toContain('Reorder groups only')
    await wrapper.get('[data-testid="confirm-apply"]').trigger('click')
    await flushPromises()
    expect(relayPlanning.applyRelayAccountConfiguration).toHaveBeenCalledWith({
      provider_id: 7, platform: 'openai', baseline_account_id: 11, target_account_ids: [12],
      copy_groups: true, groups_only: true, expected_group_ids: { 11: [43, 42], 12: [42, 43] },
    })
    expect(wrapper.get('[data-testid="apply-result-12"]').text()).toContain('Group membership or order still differs')
    wrapper.unmount()
  })

  it('expires configuration credits even if the page stays open', async () => {
    vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout'] })
    vi.setSystemTime(new Date('2098-12-31T23:59:59Z'))
    const { wrapper } = await mountView()
    try {
      await choosePlatformAndBaseline(wrapper)
      expect(wrapper.get('[data-testid="reset-credits-11"]').text()).toBe('3')
      await vi.advanceTimersByTimeAsync(1000)
      expect(wrapper.get('[data-testid="reset-credits-11"]').text()).toBe('0')
      expect(wrapper.get('[data-testid="reset-credits-14"]').text()).toBe('—')
    } finally {
      wrapper.unmount()
      vi.useRealTimers()
    }
  })

  it.each([true, false])('drops expired copy targets only when filtered (filtered: %s)', async filtered => {
    vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout'] })
    vi.setSystemTime(new Date('2098-12-31T23:59:59Z'))
    const { wrapper, relayPlanning } = await mountView()
    try {
      const page = structuredClone(diffPage)
      Object.assign(page.items[1]!, { reset_credits_available: 1, reset_credit_expiries: ['2099-01-01T00:00:00Z'] })
      Object.assign(page.items[3]!, { reset_credits_available: 1, reset_credit_expiries: ['2099-01-02T00:00:00Z'] })
      await choosePlatformAndBaseline(wrapper)
      relayPlanning.listRelayAccountConfigurations.mockResolvedValueOnce({ data: { data: page } })
      await wrapper.get('[data-testid="groups-only"]').trigger('click')
      await flushPromises()
      const filter = wrapper.get('[data-testid="reset-credits-filter"]')
      if (filtered) await filter.setValue('1')
      for (const id of [12, 14]) {
        await wrapper.get(`[data-testid="select-target-${id}"] input`).setValue(true)
      }
      await wrapper.get('[data-testid="open-apply-dialog"]').trigger('click')
      expect(wrapper.findComponent(ElDialog).props('modelValue')).toBe(true)
      const calls = relayPlanning.listRelayAccountConfigurations.mock.calls.length
      await vi.advanceTimersByTimeAsync(1000)
      expect(wrapper.findComponent(ElDialog).props('modelValue')).toBe(!filtered)
      expect(wrapper.get('[data-testid="deviation-summary"]').text()).toContain(filtered ? '1 target(s) selected' : '2 target(s) selected')
      if (filtered) await filter.setValue('')
      const selected = (id: number) => (wrapper.get(`[data-testid="select-target-${id}"] input`).element as HTMLInputElement).checked
      expect(selected(12)).toBe(!filtered)
      expect(selected(14)).toBe(true)
      expect(relayPlanning.listRelayAccountConfigurations).toHaveBeenCalledTimes(calls)
      expect(relayPlanning.applyRelayAccountConfiguration).not.toHaveBeenCalled()
    } finally {
      wrapper.unmount()
      vi.useRealTimers()
    }
  })

  it('shows the cached reset-credit count and marks an unqueried account', async () => {
    const { wrapper } = await mountView()
    await choosePlatformAndBaseline(wrapper)

    expect(wrapper.get('[data-testid="reset-credits-11"]').text()).toBe('3')
    expect(wrapper.get('[data-testid="reset-credits-12"]').text()).toBe('0')
    expect(wrapper.get('[data-testid="reset-credits-13"]').text()).toBe('2')
    expect(wrapper.get('[data-testid="reset-credits-14"]').text()).toBe('—')
    expect(wrapper.get('[data-testid="reset-credits-11"]').attributes('title')).toContain('only unexpired reset credits')
    expect(wrapper.get('[data-testid="reset-credits-14"]').attributes('title')).toBe('Not queried')
  })

  it('filters the table by reset-credit bucket and narrows the working set with it', async () => {
    const { wrapper } = await mountView()
    await choosePlatformAndBaseline(wrapper)

    await wrapper.get('[data-testid="select-target-12"] input').setValue(true)
    await flushPromises()

    await wrapper.get('[data-testid="reset-credits-filter"]').setValue('0')
    await flushPromises()
    expect(wrapper.find('[data-testid="account-row-11"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="account-row-12"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="account-row-13"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="account-row-14"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="deviation-summary"]').text()).toContain('1 account(s) deviate from the baseline')

    // Narrowing away from the selected target drops it from the copy set.
    await wrapper.get('[data-testid="reset-credits-filter"]').setValue('3+')
    await flushPromises()
    expect(wrapper.find('[data-testid="account-row-11"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="account-row-12"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="deviation-summary"]').text()).toContain('0 account(s) deviate from the baseline')
    expect(wrapper.get('[data-testid="deviation-summary"]').text()).toContain('0 target(s) selected')

    await wrapper.get('[data-testid="reset-credits-filter"]').setValue('unknown')
    await flushPromises()
    expect(wrapper.find('[data-testid="account-row-14"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="account-row-11"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="deviation-summary"]').text()).toContain('1 account(s) deviate from the baseline')
  })

  it('keeps the latest baseline when comparison responses arrive in reverse order', async () => {
    const { wrapper, relayPlanning } = await mountView()
    await wrapper.get('[data-testid="platform-select"]').setValue('openai')
    await flushPromises()
    const older = deferredResponse()
    const newer = deferredResponse()
    relayPlanning.listRelayAccountConfigurations
      .mockReturnValueOnce(older.promise)
      .mockReturnValueOnce(newer.promise)

    await wrapper.get('[data-testid="set-baseline-11"]').trigger('click')
    await wrapper.get('[data-testid="set-baseline-13"]').trigger('click')
    newer.resolve({ data: { data: { ...structuredClone(diffPage), baseline_account_id: 13 } } })
    await flushPromises()
    expect(wrapper.get('[data-testid="baseline-account"]').text()).toBe('Account Gamma (#13)')

    older.resolve({ data: { data: structuredClone(diffPage) } })
    await flushPromises()
    expect(wrapper.get('[data-testid="baseline-account"]').text()).toBe('Account Gamma (#13)')
    wrapper.unmount()
  })

  it.each(['success', 'failure'])('ignores an older comparison %s while the latest comparison is pending', async (outcome) => {
    const { wrapper, relayPlanning } = await mountView()
    await wrapper.get('[data-testid="platform-select"]').setValue('openai')
    await flushPromises()
    const older = deferredResponse()
    const newer = deferredResponse()
    relayPlanning.listRelayAccountConfigurations.mockReturnValueOnce(older.promise).mockReturnValueOnce(newer.promise)
    await wrapper.get('[data-testid="set-baseline-11"]').trigger('click')
    await wrapper.get('[data-testid="set-baseline-13"]').trigger('click')

    if (outcome === 'failure') older.reject(new Error('obsolete comparison failed'))
    else older.resolve({ data: { data: structuredClone(diffPage) } })
    await flushPromises()
    expect(wrapper.text()).not.toContain('obsolete comparison failed')
    expect(wrapper.get('[data-testid="refresh-accounts"]').classes()).toContain('is-loading')

    newer.resolve({ data: { data: { ...structuredClone(diffPage), baseline_account_id: 13 } } })
    await flushPromises()
    expect(wrapper.get('[data-testid="baseline-account"]').text()).toBe('Account Gamma (#13)')
    expect(wrapper.get('[data-testid="refresh-accounts"]').classes()).not.toContain('is-loading')
    wrapper.unmount()
  })

  it.each(['success', 'failure'])('invalidates a pending comparison on provider reset without starting another request (%s)', async (outcome) => {
    const { wrapper, relayPlanning } = await mountView()
    await wrapper.get('[data-testid="platform-select"]').setValue('openai')
    await flushPromises()
    const pending = deferredResponse()
    relayPlanning.listRelayAccountConfigurations.mockReturnValueOnce(pending.promise)
    await wrapper.get('[data-testid="set-baseline-11"]').trigger('click')
    const calls = relayPlanning.listRelayAccountConfigurations.mock.calls.length
    await wrapper.get('[data-testid="provider-select"]').setValue('8')
    expect(relayPlanning.listRelayAccountConfigurations).toHaveBeenCalledTimes(calls)

    if (outcome === 'failure') pending.reject(new Error('obsolete provider failed'))
    else pending.resolve({ data: { data: structuredClone(diffPage) } })
    await flushPromises()
    expect(wrapper.text()).not.toContain('obsolete provider failed')
    expect(wrapper.get('[data-testid="refresh-accounts"]').classes()).not.toContain('is-loading')

    relayPlanning.listRelayAccountConfigurations.mockResolvedValueOnce({ data: { data: baselinePage } })
    await wrapper.get('[data-testid="platform-select"]').setValue('openai')
    await flushPromises()
    expect(relayPlanning.listRelayAccountConfigurations).toHaveBeenLastCalledWith({ provider_id: 8, platform: 'openai' })
    wrapper.unmount()
  })

  it('requires a new selection and confirmation after changing excluded keys', async () => {
    const { wrapper, relayPlanning } = await mountView()
    await choosePlatformAndBaseline(wrapper)
    await wrapper.get('[data-testid="select-target-12"] input').setValue(true)
    await wrapper.get('[data-testid="open-apply-dialog"]').trigger('click')
    const pending = deferredResponse()
    relayPlanning.listRelayAccountConfigurations.mockReturnValueOnce(pending.promise)

    await wrapper.get('[data-testid="include-key-model_mapping"] input').setValue(false)
    expect(wrapper.findComponent(ElDialog).props('modelValue')).toBe(false)
    expect(wrapper.get('[data-testid="deviation-summary"]').text()).toContain('0 target(s) selected')
    expect((wrapper.get('[data-testid="open-apply-dialog"]').element as HTMLButtonElement).disabled).toBe(true)
    expect((wrapper.get('[data-testid="select-target-12"] input').element as HTMLInputElement).disabled).toBe(true)
    expect(relayPlanning.applyRelayAccountConfiguration).not.toHaveBeenCalled()

    pending.resolve({ data: { data: structuredClone(diffPage) } })
    await flushPromises()
    await wrapper.get('[data-testid="select-target-12"] input').setValue(true)
    await wrapper.get('[data-testid="open-apply-dialog"]').trigger('click')
    await wrapper.get('[data-testid="confirm-apply"]').trigger('click')
    await flushPromises()
    expect(relayPlanning.applyRelayAccountConfiguration).toHaveBeenCalledWith({ provider_id: 7, platform: 'openai', baseline_account_id: 11, target_account_ids: [12], ignore_keys: ['model_mapping'] })
    wrapper.unmount()
  })

  it.each(['success', 'failure'])('does not publish an earlier copy %s into a new Platform context', async (outcome) => {
    const { wrapper, relayPlanning } = await mountView()
    await choosePlatformAndBaseline(wrapper)
    const pending = deferredResponse()
    const feedback = vi.spyOn(ElMessage, 'error')
    relayPlanning.applyRelayAccountConfiguration.mockReturnValueOnce(pending.promise)
    await wrapper.get('[data-testid="select-target-12"] input').setValue(true)
    await wrapper.get('[data-testid="open-apply-dialog"]').trigger('click')
    await wrapper.get('[data-testid="confirm-apply"]').trigger('click')
    await wrapper.get('[data-testid="platform-select"]').setValue('anthropic')
    await flushPromises()
    const calls = relayPlanning.listRelayAccountConfigurations.mock.calls.length

    if (outcome === 'failure') pending.reject(new Error('obsolete copy failed'))
    else pending.resolve({ data: { data: { baseline_account_id: 11, results: [{ account_id: 12, applied: true, diff: { matches: true } }] } } })
    await flushPromises()
    expect(wrapper.find('[data-testid="apply-results"]').exists()).toBe(false)
    expect(feedback).not.toHaveBeenCalledWith('obsolete copy failed')
    expect(relayPlanning.listRelayAccountConfigurations).toHaveBeenCalledTimes(calls)
    expect(relayPlanning.applyRelayAccountConfiguration).toHaveBeenCalledTimes(1)
    expect(wrapper.get('[data-testid="baseline-account"]').text()).toBe('No baseline selected')
    wrapper.unmount()
  })

  it('does not refresh or publish copy feedback after leaving the page', async () => {
    const { wrapper, relayPlanning } = await mountView()
    await choosePlatformAndBaseline(wrapper)
    const pending = deferredResponse()
    const feedback = vi.spyOn(ElMessage, 'success')
    relayPlanning.applyRelayAccountConfiguration.mockReturnValueOnce(pending.promise)
    await wrapper.get('[data-testid="select-target-12"] input').setValue(true)
    await wrapper.get('[data-testid="open-apply-dialog"]').trigger('click')
    await wrapper.get('[data-testid="confirm-apply"]').trigger('click')
    wrapper.unmount()
    const calls = relayPlanning.listRelayAccountConfigurations.mock.calls.length

    pending.resolve({ data: { data: { results: [{ account_id: 12, applied: true, diff: { matches: true } }] } } })
    await flushPromises()
    expect(relayPlanning.listRelayAccountConfigurations).toHaveBeenCalledTimes(calls)
    expect(feedback).not.toHaveBeenCalled()
  })

  it('keeps a cleared baseline when its earlier comparison finishes later', async () => {
    const { wrapper, relayPlanning } = await mountView()
    await choosePlatformAndBaseline(wrapper)
    const older = deferredResponse()
    relayPlanning.listRelayAccountConfigurations.mockReturnValueOnce(older.promise)
    await wrapper.get('[data-testid="set-baseline-13"]').trigger('click')
    await wrapper.get('[data-testid="clear-baseline"]').trigger('click')
    await flushPromises()
    older.resolve({ data: { data: { ...structuredClone(diffPage), baseline_account_id: 13 } } })
    await flushPromises()
    expect(wrapper.get('[data-testid="baseline-account"]').text()).toBe('No baseline selected')
    expect(wrapper.find('[data-testid="deviation-diff-12"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('copies the current excluded keys after their comparisons finish in reverse order', async () => {
    const { wrapper, relayPlanning } = await mountView()
    await choosePlatformAndBaseline(wrapper)
    const older = deferredResponse()
    const newer = deferredResponse()
    relayPlanning.listRelayAccountConfigurations.mockReturnValueOnce(older.promise).mockReturnValueOnce(newer.promise)
    await wrapper.get('[data-testid="include-key-model_mapping"] input').setValue(false)
    await wrapper.get('[data-testid="include-key-extra.privacy_mode"] input').setValue(false)
    const currentPage = structuredClone(diffPage)
    // Keep an included key in the newer comparison so there is still something to copy.
    Object.assign(currentPage.items[0]!.configuration.extra!, { codex_cli_only: true })
    currentPage.items[1]!.diff = { matches: false, missing_keys: ['extra.codex_cli_only'], differing_keys: [], additional_keys: [] }
    newer.resolve({ data: { data: currentPage } })
    await flushPromises()
    older.resolve({ data: { data: structuredClone(diffPage) } })
    await flushPromises()
    expect(wrapper.get('[data-testid="deviation-counts-12"]').text()).toBe('1 missing, 0 different, 0 extra')
    await wrapper.get('[data-testid="select-target-12"] input').setValue(true)
    await wrapper.get('[data-testid="open-apply-dialog"]').trigger('click')
    await wrapper.get('[data-testid="confirm-apply"]').trigger('click')
    await flushPromises()
    expect(relayPlanning.applyRelayAccountConfiguration).toHaveBeenCalledWith(expect.objectContaining({ ignore_keys: ['model_mapping', 'extra.privacy_mode'] }))
    wrapper.unmount()
  })

  it('ignores a previous copy refresh after the Platform changes', async () => {
    const { wrapper, relayPlanning } = await mountView()
    await choosePlatformAndBaseline(wrapper)
    const refresh = deferredResponse()
    relayPlanning.listRelayAccountConfigurations.mockReturnValueOnce(refresh.promise)
    await wrapper.get('[data-testid="select-target-12"] input').setValue(true)
    await wrapper.get('[data-testid="open-apply-dialog"]').trigger('click')
    await wrapper.get('[data-testid="confirm-apply"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="platform-select"]').setValue('anthropic')
    await flushPromises()
    refresh.resolve({ data: { data: structuredClone(diffPage) } })
    await flushPromises()
    expect(wrapper.get('[data-testid="baseline-account"]').text()).toBe('No baseline selected')
    expect(wrapper.find('[data-testid="deviation-diff-12"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="apply-results"]').exists()).toBe(false)
    expect(relayPlanning.applyRelayAccountConfiguration).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('requires the confirmation dialog before calling the apply API', async () => {
    const { wrapper, relayPlanning } = await mountView()
    await choosePlatformAndBaseline(wrapper)

    await wrapper.get('[data-testid="select-target-12"] input').setValue(true)
    await flushPromises()
    await wrapper.get('[data-testid="open-apply-dialog"]').trigger('click')
    await flushPromises()

    const dialog = wrapper.findComponent(ElDialog)
    expect(dialog.props('modelValue')).toBe(true)
    expect(dialog.props('appendToBody')).toBe(true)
    expect(dialog.props('alignCenter')).toBe(true)
    expect(relayPlanning.applyRelayAccountConfiguration).not.toHaveBeenCalled()

    const dialogText = wrapper.get('[data-testid="apply-dialog"]').text()
    expect(dialogText).toContain('Account Alpha (#11)')
    expect(dialogText).toContain('1 target(s) selected')
    expect(dialogText).toContain('Credential material (tokens) is neither read nor written')
    expect(dialogText).toContain('synchronous and leaves no record')

    await wrapper.get('[data-testid="confirm-apply"]').trigger('click')
    await flushPromises()

    expect(relayPlanning.applyRelayAccountConfiguration).toHaveBeenCalledTimes(1)
    expect(relayPlanning.applyRelayAccountConfiguration).toHaveBeenCalledWith({
      provider_id: 7,
      platform: 'openai',
      baseline_account_id: 11,
      target_account_ids: [12],
    })
  })

  it('excludes a manually ignored key from the comparison and the copy', async () => {
    const { wrapper, relayPlanning } = await mountView()
    await choosePlatformAndBaseline(wrapper)

    const include = wrapper.get('[data-testid="include-key-model_mapping"] input')
    expect((include.element as HTMLInputElement).checked).toBe(true)
    await include.setValue(false)
    await flushPromises()

    expect(relayPlanning.listRelayAccountConfigurations).toHaveBeenLastCalledWith({
      provider_id: 7,
      platform: 'openai',
      baseline_account_id: 11,
      ignore_keys: 'model_mapping',
    })

    await wrapper.get('[data-testid="select-target-12"] input').setValue(true)
    await flushPromises()
    await wrapper.get('[data-testid="open-apply-dialog"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="confirm-ignored-keys"]').text()).toContain('1 setting(s) excluded')

    await wrapper.get('[data-testid="confirm-apply"]').trigger('click')
    await flushPromises()
    expect(relayPlanning.applyRelayAccountConfiguration).toHaveBeenCalledWith({
      provider_id: 7,
      platform: 'openai',
      baseline_account_id: 11,
      target_account_ids: [12],
      ignore_keys: ['model_mapping'],
    })
  })

  it('reports per-target apply results and refreshes the list', async () => {
    const { wrapper, relayPlanning } = await mountView()
    await choosePlatformAndBaseline(wrapper)
    await wrapper.get('[data-testid="select-target-12"] input').setValue(true)
    await wrapper.get('[data-testid="select-target-14"] input').setValue(true)
    await flushPromises()
    await wrapper.get('[data-testid="open-apply-dialog"]').trigger('click')
    await flushPromises()
    const callsBeforeApply = relayPlanning.listRelayAccountConfigurations.mock.calls.length

    await wrapper.get('[data-testid="confirm-apply"]').trigger('click')
    await flushPromises()

    expect(relayPlanning.applyRelayAccountConfiguration).toHaveBeenCalledWith(expect.objectContaining({ target_account_ids: [12, 14] }))
    expect(wrapper.get('[data-testid="apply-result-12"]').text()).toContain('Applied')
    const failed = wrapper.get('[data-testid="apply-result-14"]').text()
    expect(failed).toContain('Failed')
    expect(failed).toContain('synthetic read-back failure')
    expect(relayPlanning.listRelayAccountConfigurations.mock.calls.length).toBeGreaterThan(callsBeforeApply)
    expect(relayPlanning.listRelayAccountConfigurations).toHaveBeenLastCalledWith({
      provider_id: 7,
      platform: 'openai',
      baseline_account_id: 11,
    })
  })
})
