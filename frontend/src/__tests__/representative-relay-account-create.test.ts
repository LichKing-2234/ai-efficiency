import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import {
  confirmRepresentativeAccountPool,
  confirmRepresentativeRelayRename,
  createRepresentativeRelayAccount,
  createRepresentativeRelayAccounts,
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
import { createPinia } from 'pinia'

vi.mock('@/api/representativeRelayAccounts', () => ({
  confirmRepresentativeAccountPool: vi.fn(),
  confirmRepresentativeRelayRename: vi.fn(),
  createRepresentativeRelayAccount: vi.fn(),
  createRepresentativeRelayAccounts: vi.fn(),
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
  vi.mocked(listPendingRepresentativePoolOperations).mockResolvedValue([operation])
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
