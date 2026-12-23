import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import {
  createRepresentativeRelayAccount,
  getRepresentativeRelayPool,
  listRepresentativeRelayGroups,
} from '@/api/representativeRelayAccounts'
import RepresentativeRelayAccountsView from '@/views/RepresentativeRelayAccountsView.vue'

vi.mock('@/api/representativeRelayAccounts', () => ({
  createRepresentativeRelayAccount: vi.fn(),
  getRepresentativeRelayPool: vi.fn(),
  getRepresentativeRelayAccountDetail: vi.fn(),
  listRepresentativeRelayGroups: vi.fn(),
  saveRepresentativeRelayDraft: vi.fn(),
}))

const group = {
  provider_id: 2, provider_name: 'Example Relay', group_id: '7', platform: 'openai', department_name: 'Group Alpha',
}
const pool = {
  group_name: 'Group Alpha', revision: '2026-12-23T00:00:00Z', editable: true,
  create_api_key_account: true, accounts: [],
}
const mountView = () => mount(RepresentativeRelayAccountsView, {
  global: {
    stubs: {
      AppLayout: { template: '<main><slot /></main>' },
      ElSelect: true,
      ElOption: true,
      teleport: true,
    },
  },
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
