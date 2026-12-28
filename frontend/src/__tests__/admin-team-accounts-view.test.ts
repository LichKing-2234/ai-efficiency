import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { replaceBrowserSession } from '@/auth/browserSession'
import TeamAccountsView from '@/views/admin/TeamAccountsView.vue'
import TeamAccountUserPicker from '@/components/team-accounts/TeamAccountUserPicker.vue'
import { cleanupTeleportedContent, withTeleportedContent } from './helpers/teleport'

const http = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), put: vi.fn() }))
vi.mock('@/api/client', () => ({ default: http }))
vi.mock('@/components/AppLayout.vue', () => ({ default: { template: '<main><slot /></main>' } }))

const base = '/admin/team-accounts'
const accounts = [7, 8].map(id => ({
  id, name: 'Team ' + id, status: 'active', owner_user_id: 1, created_at: '2026-01-01',
}))
const groups = [{ id: 42, name: 'Group Alpha' }, { id: 43, name: 'Group Beta' }]
const response = (data: unknown) => ({ data: { data } })
const options = (owner: number[] = []) => response({
  groups, grantable_group_ids: [42, 43], default_group_ids: [], owner_group_ids: owner,
})
const subscriptions = new Map<number, typeof groups>()
const loadOptions = vi.fn()
const list = vi.fn()
const dialog = '[data-testid="admin-team-account-groups-dialog"]'
const save = '[data-testid="admin-team-account-groups-save"]'
const body = new DOMWrapper(document.body)

function pending() {
  let resolve!: (value: unknown) => void
  let reject!: (reason: unknown) => void
  const promise = new Promise((done, fail) => { resolve = done; reject = fail })
  return { promise, resolve, reject }
}

async function render() {
  const view = withTeleportedContent(mount(TeamAccountsView, {
    global: { plugins: [createPinia()] }, attachTo: document.body,
  }))
  await flushPromises()
  return view
}

async function click(testId: string) {
  await body.get('[data-testid="' + testId + '"]').trigger('click')
  await flushPromises()
}

async function edit(id: number) {
  await click('admin-team-account-view-' + id)
  await click('team-account-edit-groups')
}

async function cancel() {
  await body.get(dialog).findAll('button').find(button => button.text() === 'Cancel')!.trigger('click')
  await flushPromises()
}

function checked() {
  return body.get(dialog).findAll('input:checked').map(input => Number(input.attributes('value')))
}

describe('admin team account actions', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    subscriptions.clear()
    list.mockResolvedValue(response({ items: accounts }))
    loadOptions.mockResolvedValue(options())
    http.get.mockImplementation(async (path: string, config) => {
      if (path === base) return list()
      if (path === base + '/group-options') return loadOptions(config.params?.user_id)
      const account = accounts.find(item => path === base + '/' + item.id)
      if (account) return response({ ...account, available_groups: subscriptions.get(account.id) ?? [groups[account.id - 7]], managers: [], keys: [] })
      return response({ items: [] })
    })
    http.put.mockResolvedValue(response({}))
    http.post.mockResolvedValue(response({}))
  })
  afterEach(cleanupTeleportedContent)

  it('P03 never sends team 7 subscriptions to team 8 after cancel and reopen', async () => {
    const old = pending()
    loadOptions.mockReturnValueOnce(old.promise)
    await render()
    await edit(7)
    await cancel()
    await body.get('[data-testid="team-account-detail-dialog"]').findAll('button')
      .find(button => button.text() === 'Close')!.trigger('click')
    await flushPromises()
    await edit(8)
    expect(checked()).toEqual([43])
    old.resolve(options())
    await flushPromises()
    expect.soft(checked()).toEqual([43])
    await body.get(save).trigger('click')
    expect(http.put.mock.calls).toEqual([[base + '/8/groups', { group_ids: [43] }]])
  })

  it('reads back the changed detail before a second save without closing the account', async () => {
    const write = pending()
    http.put.mockReturnValueOnce(write.promise)
    await render()
    await edit(8)
    await body.get(dialog + ' input[value="42"]').setValue(true)
    await body.get(save).trigger('click')
    await body.get(save).trigger('click')
    expect(http.put.mock.calls).toEqual([[base + '/8/groups', { group_ids: [43, 42] }]])
    subscriptions.set(8, groups)
    write.resolve(response({}))
    await flushPromises()
    await click('team-account-edit-groups')
    expect.soft(checked()).toEqual([42, 43])
    await body.get(save).trigger('click')
    expect(http.put).toHaveBeenLastCalledWith(base + '/8/groups', { group_ids: [42, 43] })
  })

  it.each(['unmount', 'session'])('ignores a late group save after %s', async change => {
    const write = pending()
    http.put.mockReturnValueOnce(write.promise)
    const view = await render()
    await edit(8)
    await body.get(save).trigger('click')
    expect(http.put).toHaveBeenCalledOnce()
    if (change === 'unmount') view.unmount()
    else replaceBrowserSession({ accessToken: 'test-replacement', refreshToken: null })
    await flushPromises()
    const before = http.get.mock.calls.length
    write.resolve(response({}))
    await flushPromises()
    expect(http.get).toHaveBeenCalledTimes(before)
  })

  it('can cancel and retry a failed write without losing the current edit', async () => {
    await render()
    await edit(7)
    await cancel()
    expect(http.put).not.toHaveBeenCalled()
    await click('team-account-edit-groups')
    await body.get(dialog + ' input[value="43"]').setValue(true)
    http.put.mockRejectedValueOnce(new Error('503'))
    await click('admin-team-account-groups-save')
    expect(checked()).toEqual([42, 43])
    await click('admin-team-account-groups-save')
    expect(http.put).toHaveBeenCalledTimes(2)
  })

  it('keeps manual changes across a delayed read from a previous opening for the same account', async () => {
    const old = pending()
    loadOptions.mockReturnValueOnce(old.promise)
    await render()
    await edit(7)
    await cancel()
    await click('team-account-edit-groups')
    await body.get(dialog + ' input[value="43"]').setValue(true)
    old.resolve(options())
    await flushPromises()
    expect(checked()).toEqual([42, 43])
    await body.get(save).trigger('click')
    expect(http.put).toHaveBeenCalledWith(base + '/7/groups', { group_ids: [42, 43] })
  })

  it('P29 clears prior options during load and failure, then retries without a write', async () => {
    const read = pending()
    await render()
    await edit(7)
    expect(checked()).toEqual([42])
    await cancel()
    loadOptions.mockReturnValueOnce(read.promise)
    await click('team-account-edit-groups')
    expect.soft(body.find(dialog + ' input').exists()).toBe(false)
    expect.soft(body.get(save).attributes('disabled')).toBeDefined()
    read.reject(new Error('503'))
    await flushPromises()
    expect.soft(body.find(dialog + ' input').exists()).toBe(false)
    expect(body.get(save).attributes('disabled')).toBeDefined()
    await body.get(dialog + ' .el-alert button').trigger('click')
    await flushPromises()
    expect(checked()).toEqual([42])
    expect(http.put).not.toHaveBeenCalled()
  })

  it('distinguishes a failed list from a successful empty list', async () => {
    list.mockRejectedValueOnce(new Error('503')).mockResolvedValueOnce(response({ items: [] }))
    const view = await render()
    expect(view.find('[data-testid="admin-team-account-error"]').exists()).toBe(true)
    expect(view.find('.el-empty').exists()).toBe(false)
    await view.get('.el-alert button').trigger('click')
    await flushPromises()
    expect(view.find('.el-empty').exists()).toBe(true)
    expect(view.find('.el-alert').exists()).toBe(false)
  })

  it('submits only the current owner prefill, even if defaults and the former owner arrive last', async () => {
    const defaults = pending()
    const former = pending()
    loadOptions.mockReturnValueOnce(defaults.promise).mockReturnValueOnce(former.promise).mockResolvedValueOnce(options([43]))
    const view = await render()
    await click('admin-team-account-create-open')
    await body.get('[data-testid="admin-team-account-create-name"]').setValue('Team Alpha')
    const picker = view.getComponent(TeamAccountUserPicker)
    for (const id of [10, 11]) {
      picker.vm.$emit('update:modelValue', id)
      picker.vm.$emit('select', { id })
      await flushPromises()
    }
    former.resolve(options([42]))
    defaults.resolve(options())
    await flushPromises()
    await click('admin-team-account-create-submit')
    expect(http.post).toHaveBeenCalledWith(base, expect.objectContaining({ owner_user_id: 11, additional_group_ids: [43] }))
  })
})
