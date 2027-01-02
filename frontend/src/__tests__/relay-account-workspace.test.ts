import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import RelayAccountWorkspace from '@/components/RelayAccountWorkspace.vue'
import { listAccountWorkspaceAccounts, listPendingAccountBindings } from '@/api/accountWorkspace'

vi.mock('@/api/accountWorkspace', () => ({
  listAccountWorkspaceAccounts: vi.fn(),
  listPendingAccountBindings: vi.fn(),
  previewAccountBinding: vi.fn(),
  confirmAccountBinding: vi.fn(),
  readAccountBindingStatus: vi.fn(),
}))

it('distinguishes a failed workspace search from an empty result after its own retry', async () => {
  const list = vi.mocked(listAccountWorkspaceAccounts)
  let rejectFirst!: (error: Error) => void
  list.mockImplementationOnce(() => new Promise((_resolve, reject) => {
    rejectFirst = reject
  })).mockResolvedValueOnce({ items: [], total: 0, page: 1, page_size: 100 })
  vi.mocked(listPendingAccountBindings).mockResolvedValue([])

  const wrapper = mount(RelayAccountWorkspace, {
    props: { admin: true },
    global: {
      stubs: {
        ElTable: { template: '<div><slot name="empty" /></div>' },
        ElDrawer: true,
      },
    },
  })
  const emptyNotice = '没有符合条件的 Relay 账号'
  expect(wrapper.text()).not.toContain(emptyNotice)
  rejectFirst(new Error('synthetic workspace read unavailable'))
  await flushPromises()
  expect(wrapper.get('[data-testid="workspace-account-list-error"]').text()).toContain('synthetic workspace read unavailable')
  expect(wrapper.text()).not.toContain(emptyNotice)

  await wrapper.get('[data-testid="refresh-workspace-accounts"]').trigger('click')
  await flushPromises()
  expect(list).toHaveBeenCalledTimes(2)
  expect(wrapper.find('[data-testid="workspace-account-list-error"]').exists()).toBe(false)
  expect(wrapper.text()).toContain(emptyNotice)
  wrapper.unmount()
})
