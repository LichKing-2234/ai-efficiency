import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import {
  confirmRepresentativeRelayRename,
  createRepresentativeRelayAccount,
  createRepresentativeRelayAccounts,
  getRepresentativeRelayPlan,
  getRepresentativeRelayPool,
  listRepresentativeRelayGroups,
  previewRepresentativeRelayRename,
  saveRepresentativeRelayDraft,
} from '@/api/representativeRelayAccounts'
import { clearBrowserSession, replaceBrowserSession } from '@/auth/browserSession'
import { setLocale } from '@/i18n'
import RepresentativeRelayAccountsView from '@/views/RepresentativeRelayAccountsView.vue'

vi.mock('@/api/representativeRelayAccounts', () => ({
  confirmRepresentativeRelayRename: vi.fn(),
  createRepresentativeRelayAccount: vi.fn(),
  createRepresentativeRelayAccounts: vi.fn(),
  getRepresentativeRelayPlan: vi.fn(),
  getRepresentativeRelayPool: vi.fn(),
  getRepresentativeRelayAccountDetail: vi.fn(),
  listRepresentativeRelayGroups: vi.fn(),
  previewRepresentativeRelayRename: vi.fn(),
  saveRepresentativeRelayDraft: vi.fn(),
}))

const group = {
  provider_id: 2, provider_name: 'Example Relay', group_id: '7', platform: 'openai', department_name: 'Group Alpha',
}
const pool = {
  group_name: 'Group Alpha', revision: '2026-12-23T00:00:00Z', editable: true,
  create_api_key_account: true, accounts: [],
}
const mountView = (planning = false) => mount(RepresentativeRelayAccountsView, {
  props: { planning },
  global: {
    stubs: {
      AppLayout: { template: '<main><slot /></main>' },
      ElSelect: true,
      ElOption: true,
      teleport: true,
    },
  },
})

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
})

it.each([true, false])('keeps narrow account choices with their identities through filtering and resize (planning=%s)', async planning => {
  let resize!: (event: { matches: boolean }) => void
  vi.stubGlobal('matchMedia', vi.fn(() => ({
    matches: false,
    addEventListener: (_name: string, listener: typeof resize) => { resize = listener },
    removeEventListener: vi.fn(),
  })))
  const groups = [group, { ...group, group_id: '8' }]
  const prefix = 'Shared verification account with a long prefix '
  const data = {
    ...pool, accounts: [
      { id: 110, name: prefix + '01', type: 'oauth', status: 'active', attached: true, desired: true },
      { id: 111, name: prefix + '02', type: 'oauth', status: 'active', attached: false, desired: false },
    ],
  }
  vi.mocked(listRepresentativeRelayGroups).mockResolvedValue(groups)
  vi.mocked(getRepresentativeRelayPool).mockResolvedValue(data)
  vi.mocked(getRepresentativeRelayPlan).mockResolvedValue({ ...data, planned_members: [], rename_available: true })
  const load = planning ? getRepresentativeRelayPlan : getRepresentativeRelayPool
  const view = mountView(planning)
  try {
    await flushPromises()
    const groupInfo = () => view.get('[data-testid="representative-current-group"]').text()
    const checks = () => view.findAll<HTMLInputElement>('input[type="checkbox"]')
    expect(groupInfo()).toContain('#7')
    view.getComponent({ name: 'ElSelect' }).vm.$emit('update:modelValue', '2/8')
    await flushPromises()
    expect(groupInfo()).toContain('#8')
    expect(groupInfo()).toContain(group.provider_name)
    const row = view.get('[data-testid="representative-account-111"]')
    expect(row.text()).toContain(prefix + '02')
    expect(row.text()).toContain('#111')
    expect(row.text()).toContain('Other assigned groups')
    expect(row.find('button').exists()).toBe(false)
    expect(view.get('[data-testid="representative-account-110"] button').text()).toContain(prefix + '01')
    expect(checks()).toHaveLength(2)
    expect(checks()[1].element.labels?.[0]?.textContent).toContain('#111')
    await checks()[1].setValue(true)
    const search = view.get('input[placeholder]')
    await search.setValue('111')
    expect(checks()).toHaveLength(1)
    expect(checks()[0].element.checked).toBe(true)
    resize({ matches: true })
    await flushPromises()
    expect(view.find('[data-testid="representative-account-111"]').exists()).toBe(false)
    expect(checks()).toHaveLength(1)
    expect(checks()[0].element.checked).toBe(true)
    expect(load).toHaveBeenCalledTimes(2)
    expect(saveRepresentativeRelayDraft).not.toHaveBeenCalled()
    resize({ matches: false })
    await flushPromises()
    await view.findAll('button').find(b => b.text() === 'Save account draft')!.trigger('click')
    expect(saveRepresentativeRelayDraft).toHaveBeenCalledExactlyOnceWith(groups[1], pool.revision, [110, 111])
  } finally {
    view.unmount()
    vi.unstubAllGlobals()
  }
})

it('keeps an uneditable narrow account draft locked and searchable', async () => {
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
  vi.mocked(getRepresentativeRelayPool).mockResolvedValue({
    ...pool, editable: false,
    accounts: [{ id: 112, name: 'Account Alpha', type: 'oauth', status: 'active', attached: true, desired: true }],
  })
  const view = mountView()
  try {
    await flushPromises()
    const input = view.get('input[placeholder]')
    expect(view.get('input[type="checkbox"]').attributes('disabled')).toBeDefined()
    await input.setValue('not-in-pool')
    expect(view.find('input[type="checkbox"]').exists()).toBe(false)
    expect(view.find('.el-empty').exists()).toBe(true)
    await input.setValue('')
    expect(view.get('input[type="checkbox"]').attributes('disabled')).toBeDefined()
    expect(saveRepresentativeRelayDraft).not.toHaveBeenCalled()
    expect(getRepresentativeRelayPool).toHaveBeenCalledTimes(1)
  } finally {
    view.unmount()
    vi.unstubAllGlobals()
  }
})

it.each([
  [false, 'en-US'], [true, 'en-US'], [false, 'zh-CN'], [true, 'zh-CN'],
] as const)('keeps the draft target with each narrow checkbox and the save action (planning=%s, %s)', async (planning, locale) => {
  await setLocale(locale)
  let resize!: (event: { matches: boolean }) => void
  vi.stubGlobal('matchMedia', () => ({
    matches: false,
    addEventListener: (_: string, listener: typeof resize) => { resize = listener },
    removeEventListener() {},
  }))
  const groups = ['Alpha', 'Beta', 'Gamma'].map((suffix, index) => ({
    ...group, provider_id: index + 3, provider_name: 'Service ' + suffix, group_id: String(index + 101),
    department_name: 'Review team · 独立跨区域项目交付验证组 ' + suffix,
  }))
  const read = (target: typeof group) => ({
    ...pool, group_name: 'Group ' + target.provider_name.slice(8), revision: 'fixture-' + target.group_id,
    editable: target.group_id !== '103', create_api_key_account: false, planned_members: [], rename_available: false,
    accounts: Array.from({ length: 12 }, (_, i) => {
      const id = Number(target.group_id) * 1000 + i + 1
      return { id, name: 'Shared delivery verification account · 同名前缀验收账号 ' + id,
        type: 'oauth', status: 'active', attached: id % 3 !== 0, desired: i === 0 }
    }),
  })
  vi.mocked(listRepresentativeRelayGroups).mockResolvedValue(groups)
  vi.mocked(getRepresentativeRelayPool).mockImplementation(async target => read(target))
  vi.mocked(getRepresentativeRelayPlan).mockImplementation(async target => read(target))
  const load = planning ? getRepresentativeRelayPlan : getRepresentativeRelayPool
  const view = mountView(planning)
  try {
    await flushPromises()
    document.body.appendChild(view.element)
    const select = view.getComponent({ name: 'ElSelect' })
    select.vm.$emit('update:modelValue', '4/102')
    await flushPromises()
    const row = (id: number) => view.get(`[data-testid="representative-account-${id}"]`)
    const check = (id: number) => row(id).get<HTMLInputElement>('input[type="checkbox"]')
    for (const id of [102002, 102007, 102012]) {
      const item = row(id)
      expect(item.text().indexOf('#' + id)).toBeLessThan(item.text().indexOf('Shared delivery'))
      const label = check(id).element.labels![0]
      expect(label.textContent).toContain('Group Beta')
      expect(label.textContent).toContain('#102')
      expect(label.textContent).toContain('#' + id)
    }
    const save = view.get('[data-testid="representative-save-draft"]')
    const savedFor = () => view.get('[data-testid="representative-save-target"]').text()
    expect(savedFor()).toContain('#102')
    expect(savedFor()).toContain('Group Beta')
    expect(save.attributes('aria-describedby')).toBe(view.get('[data-testid="representative-save-target"]').attributes('id'))
    check(102002).element.focus()
    expect(document.activeElement).toBe(check(102002).element)
    check(102002).element.labels![0].click()
    await flushPromises()
    expect(check(102002).element.checked).toBe(true)
    expect(check(102007).element.checked).toBe(false)
    resize({ matches: true })
    await flushPromises()
    expect(view.find('[data-testid="representative-save-target"]').exists()).toBe(false)
    resize({ matches: false })
    await flushPromises()
    expect(check(102002).element.checked).toBe(true)
    expect(load).toHaveBeenCalledTimes(2)
    expect(listRepresentativeRelayGroups).toHaveBeenCalledTimes(1)
    expect(saveRepresentativeRelayDraft).not.toHaveBeenCalled()
    await save.trigger('click')
    expect(saveRepresentativeRelayDraft).toHaveBeenCalledExactlyOnceWith(groups[1], 'fixture-102', [102001, 102002])
    await flushPromises()
    select.vm.$emit('update:modelValue', '5/103')
    await flushPromises()
    expect(savedFor()).toContain('Group Gamma')
    expect(savedFor()).not.toContain('Group Beta')
    expect(check(103007).element.disabled).toBe(true)
  } finally {
    view.element.remove()
    view.unmount()
    vi.unstubAllGlobals()
    await setLocale('en-US')
  }
})

it('does not offer creation when the current group lacks the capability', async () => {
  vi.mocked(getRepresentativeRelayPool).mockResolvedValue({ ...pool, create_api_key_account: false })
  const view = mountView()
  await flushPromises()
  expect(view.text()).not.toContain('Create API key account')
  view.unmount()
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
