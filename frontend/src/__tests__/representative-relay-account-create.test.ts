import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { beforeEach, expect, it, vi } from 'vitest'
import {
  confirmRepresentativeRelayRename,
  createRepresentativeRelayAccount,
  createRepresentativeRelayAccounts,
  getRepresentativeRelayPlan,
  getRepresentativeRelayPool,
  listRepresentativeRelayGroups,
  previewRepresentativeRelayRename,
} from '@/api/representativeRelayAccounts'
import { confirmFirstJoin, firstJoinReceipt, previewFirstJoin } from '@/api/representativeFirstJoin'
import { clearBrowserSession, replaceBrowserSession } from '@/auth/browserSession'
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

vi.mock('@/api/representativeFirstJoin', () => ({
  confirmFirstJoin: vi.fn(),
  firstJoinReceipt: vi.fn(),
  previewFirstJoin: vi.fn(),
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
    plugins: [createPinia()],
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
    ...pool, planned_members: [{ user_id: 12, username: 'fixture-planned-member' }], rename_available: true, first_join_available: true,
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
    expect(view.find('input[placeholder="Exact AE email or local user ID"]').exists()).toBe(true)
    await view.setProps({ planning: false })
    await flushPromises()
    expect(getRepresentativeRelayPool).toHaveBeenCalledTimes(2)
    expect(view.text()).not.toContain('fixture-planned-member')
    expect(view.find('input[placeholder="Exact AE email or local user ID"]').exists()).toBe(false)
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

it('continues the same first-join intent after a lost request and missing receipt', async () => {
  vi.mocked(getRepresentativeRelayPlan).mockResolvedValue({
    ...pool, planned_members: [], rename_available: true, first_join_available: true,
  })
  vi.mocked(previewFirstJoin).mockResolvedValue({
    user_id: 12, username: 'fixture-member', group_name: group.department_name, subscription: 'reuse', fingerprint: 'reviewed-member',
    operation_key: 'b3c7ce19-0a0d-415a-b3aa-34535407e395',
  })
  vi.mocked(confirmFirstJoin).mockRejectedValueOnce(new Error('connection lost'))
  vi.mocked(firstJoinReceipt).mockRejectedValueOnce({ isAxiosError: true, response: { status: 404 } })
  const view = mountView(true)
  const button = (text: string) => view.findAll('button').find((element) => element.text() === text)
  try {
    await flushPromises()
    await view.get('input[placeholder="Exact AE email or local user ID"]').setValue('12')
    await view.get('form').trigger('submit')
    await flushPromises()
    await button('Join this group only')!.trigger('click')
    await flushPromises()
    const original = vi.mocked(confirmFirstJoin).mock.calls[0]![1]
    expect(button('Verify subscription and save')).toBeUndefined()
    expect(view.text()).not.toContain('Joined this group')
    await button('Check original operation')!.trigger('click')
    await flushPromises()
    expect(firstJoinReceipt).toHaveBeenCalledExactlyOnceWith(group, original.operation_key)
    expect(view.text()).toContain('No admission found yet')
    vi.mocked(confirmFirstJoin).mockRejectedValueOnce({ isAxiosError: true, response: { status: 409 } })
    await button('Verify subscription and save')!.trigger('click')
    await flushPromises()
    expect(confirmFirstJoin).toHaveBeenLastCalledWith(group, original)
    expect(view.text()).toContain('Outcome pending')
    expect((view.get('input[placeholder="Exact AE email or local user ID"]').element as HTMLInputElement).disabled).toBe(true)
    vi.mocked(firstJoinReceipt).mockRejectedValueOnce({ isAxiosError: true, response: { status: 404 } })
    await button('Check original operation')!.trigger('click')
    await flushPromises()
    vi.mocked(confirmFirstJoin).mockResolvedValueOnce({ operation_key: original.operation_key, status: 'not_admitted' })
    await button('Verify subscription and save')!.trigger('click')
    await flushPromises()
    expect(confirmFirstJoin).toHaveBeenLastCalledWith(group, original)
    expect(view.text()).toContain('The original request was not admitted')
    expect((view.get('input[placeholder="Exact AE email or local user ID"]').element as HTMLInputElement).disabled).toBe(false)
    expect(view.text()).not.toContain('Joined this group')
  } finally {
    view.unmount()
    sessionStorage.removeItem('ae-first-join::2:7')
  }
})

beforeEach(() => {
  vi.resetAllMocks()
  vi.mocked(listRepresentativeRelayGroups).mockResolvedValue([group])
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
