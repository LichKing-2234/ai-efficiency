import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { replaceBrowserSession } from '@/auth/browserSession'
import { useAuthStore } from '@/stores/auth'
import TeamAccountSection from '@/components/team-accounts/TeamAccountSection.vue'
import TeamAccountUserPicker from '@/components/team-accounts/TeamAccountUserPicker.vue'
import DashboardView from '@/views/DashboardView.vue'
import TeamOverviewView from '@/views/TeamOverviewView.vue'
import { cleanupTeleportedContent, withTeleportedContent } from './helpers/teleport'

const api = vi.hoisted(() => ({
  listTeamAccounts: vi.fn(), getTeamAccount: vi.fn(), getTeamAccountUsage: vi.fn(),
  listTeamAccountEvents: vi.fn(), removeTeamAccountManager: vi.fn(), addTeamAccountManager: vi.fn(),
  listTeamAccountUserOptions: vi.fn(), listAdminTeamAccountUserOptions: vi.fn(),
  transferTeamAccount: vi.fn(), syncTeamAccountRelayName: vi.fn(),
}))
const summary = vi.hoisted(() => vi.fn())
const scope = vi.hoisted(() => vi.fn())
vi.mock('@/api/teamAccounts', async importOriginal => ({ ...await importOriginal<object>(), ...api }))
vi.mock('@/api/teamAccountList', () => ({ listTeamAccounts: api.listTeamAccounts, USER_BASE: '/user/team-accounts' }))
vi.mock('@/api/teamUsage', () => ({
  getTeamUsageScope: scope,
  getTeamUsageSummary: summary,
  getTeamUsageTrend: async () => ({ data: { data: null } }),
  getTeamUsageCredits: async () => ({ data: { data: null } }),
  getTeamUsageMembers: async () => ({ data: { data: { items: [] } } }),
  getTeamUsageOrganization: async () => ({ data: { data: { departments: [], members: [] } } }),
}))
vi.mock('@/api/ownerAccounts', () => ({ getOwnerAccountScope: async () => ({ data: { data: {} } }) }))
vi.mock('@/components/AppLayout.vue', () => ({ default: { template: '<main><slot /></main>' } }))

const result = (data: unknown) => ({ data: { data } })
const card = { id: 71, name: 'Alpha', status: 'active', owner_user_id: 1, owner_username: 'alice',
  department_display_path: 'Engineering', created_at: '2026-01-01T00:00:00Z' }
const list = (...items: typeof card[]) => result({ items })
const details = (n: number, item = card) => result({ ...item, keys: Array(n).fill({}),
  managers: [{ role: 'manager', user_id: 3, username: 'charlie', email: 'charlie@example.com' }] })
function deferred() {
  let resolve!: (v: unknown) => void
  let reject!: (e: unknown) => void
  const promise = new Promise((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}
const by = (id: string) => '[data-testid="team-account-' + id + '"]'
const readCounts = () => [api.getTeamAccount, api.getTeamAccountUsage, api.listTeamAccountEvents].map(f => f.mock.calls.length)
const switchUser = () => replaceBrowserSession({ accessToken: 'fixture-b', refreshToken: null })
const replaceStorage = () => localStorage.setItem('token', 'fixture-b')

async function setup(full = false, representative = true) {
  const pinia = createPinia()
  const auth = useAuthStore(pinia)
  auth.user = { id: 1, username: 'alice', role: 'user', email: 'alice@example.com', auth_source: 'ldap' }
  scope.mockResolvedValue(result({ is_representative: representative, departments: [] }))
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/usage', name: 'Usage', component: DashboardView, children: [
      { path: 'team', name: 'UsageTeam', component: TeamOverviewView },
      { path: 'pools', name: 'UsagePools', component: { template: '<div>Pool</div>' } },
    ] },
  ] })
  await router.push('/usage/team')
  const w = withTeleportedContent(mount(full ? RouterView : TeamAccountSection, { global: { plugins: [pinia, router] } }))
  await vi.dynamicImportSettled()
  await flushPromises()
  const click = async (id: string) => { await w.get(by(id)).trigger('click'); await flushPromises() }
  const count = () => w.get(by('card-71') + ' dd').text()
  expect(count()).toBe('7')
  return { w, click, count, router }
}

beforeEach(() => {
  vi.resetAllMocks()
  replaceBrowserSession({ accessToken: 'fixture-a', refreshToken: null })
  summary.mockResolvedValue(result({ summary: { member_count: 812, relay_member_count: 311 } }))
  api.listTeamAccounts.mockResolvedValue(list(card))
  api.getTeamAccount.mockResolvedValue(details(7))
  api.listTeamAccountEvents.mockResolvedValue(result({ items: [] }))
  api.getTeamAccountUsage.mockResolvedValue(result(null))
  api.listTeamAccountUserOptions.mockResolvedValue(result({ items: [] }))
  api.listAdminTeamAccountUserOptions.mockResolvedValue(result({ items: [] }))
  vi.spyOn(ElMessage, 'success').mockImplementation(() => undefined as any)
  vi.spyOn(ElMessage, 'error').mockImplementation(() => undefined as any)
})
afterEach(async () => {
  document.querySelectorAll<HTMLElement>('.el-message-box__btns button:first-child').forEach(btn => btn.click())
  cleanupTeleportedContent()
  await flushPromises()
  vi.restoreAllMocks()
})

describe('team session boundaries', () => {
  it('1 removes only its own confirmation at the first update', async () => {
    const { click, count } = await setup()
    await click('card-71')
    await click('remove-manager-3')
    const confirm = document.querySelector<HTMLElement>('.el-message-box__btns .el-button--primary')!
    expect(confirm).toBeTruthy()
    expect(document.querySelector('.el-message-box')?.textContent).toContain('charlie')
    void ElMessageBox.confirm('Other task').catch(() => {})
    await nextTick()
    api.getTeamAccount.mockResolvedValue(details(2))
    switchUser()
    await nextTick()
    expect(document.body.textContent).not.toContain('charlie')
    expect(document.body.textContent).toContain('Other task')
    confirm.click()
    await flushPromises()
    expect(api.removeTeamAccountManager).not.toHaveBeenCalled()
    expect(count()).toBe('2')
  })

  it.each(['success', 'failure', 'current'])('2 owns removal follow-ups on %s', async mode => {
    const { click, count } = await setup()
    const removal = deferred()
    api.removeTeamAccountManager.mockReturnValueOnce(removal.promise)
    await click('card-71')
    await click('remove-manager-3')
    document.querySelector<HTMLElement>('.el-message-box__btns .el-button--primary')!.click()
    await flushPromises()
    expect(api.removeTeamAccountManager).toHaveBeenCalledWith(71, 3)
    api.getTeamAccount.mockResolvedValue(details(2))
    if (mode !== 'current') switchUser()
    await flushPromises()
    const before = readCounts()
    if (mode === 'failure') removal.reject(new Error('old operation'))
    else removal.resolve(result({}))
    await flushPromises()
    expect(readCounts().map((n, i) => n - before[i]!)).toEqual(mode === 'current' ? [1, 0, 1] : [0, 0, 0])
    expect(ElMessage.success).toHaveBeenCalledTimes(mode === 'current' ? 1 : 0)
    expect(ElMessage.error).not.toHaveBeenCalled()
    expect(count()).toBe('2')
  })

  it('3 withdraws the whole overview when a child detects changed storage first', async () => {
    const { w, click } = await setup(true)
    const pending = deferred()
    api.listTeamAccounts.mockReturnValueOnce(pending.promise)
    await click('reload')
    expect(w.text()).toContain('812')
    replaceStorage()
    pending.resolve(list(card))
    await flushPromises()
    expect(w.find(by('card-71')).exists()).toBe(false)
    expect(w.find('[data-testid="team-refresh-all"]').exists()).toBe(false)
    expect(w.text()).not.toContain('812')
    expect(w.text()).not.toContain('Department Management')
  })

  it('4 checks storage before opening the old card or issuing reads', async () => {
    const { w, click } = await setup()
    const before = readCounts()
    const pending = deferred()
    api.getTeamAccount.mockReturnValue(pending.promise)
    api.getTeamAccountUsage.mockReturnValue(pending.promise)
    api.listTeamAccountEvents.mockReturnValue(pending.promise)
    replaceStorage()
    await click('card-71')
    expect(readCounts()).toEqual(before)
    expect(w.text()).not.toContain('Alpha')
  })

  it.each(['team account not found', 'key not found'])('5 interprets detail 404 precisely: %s', async message => {
    const { w, click } = await setup()
    await click('card-71')
    api.getTeamAccount.mockRejectedValueOnce({ response: { status: 404, data: { message } } })
    await click('detail-refresh')
    expect(w.find(by('login-as-71')).exists()).toBe(message === 'key not found')
    expect(w.find(by('transfer')).exists()).toBe(message === 'key not found')
  })

  it('6 rejects revival by an older list but allows a later retry', async () => {
    const { w, click, count } = await setup()
    const old = deferred()
    api.listTeamAccounts.mockReturnValueOnce(old.promise)
    await click('reload')
    api.getTeamAccount.mockRejectedValueOnce({ response: { status: 403 } })
    await click('card-71')
    expect(w.find(by('card-71')).exists()).toBe(false)
    const before = readCounts()
    old.resolve(list(card))
    await flushPromises()
    expect(readCounts()).toEqual(before)
    expect(w.find(by('card-71')).exists()).toBe(false)
    await click('reload')
    expect(count()).toBe('7')
  })

  it('7 removes owner actions when a refresh keeps manager access', async () => {
    const { w, click, count } = await setup()
    const pending = deferred()
    api.listTeamAccounts.mockReturnValueOnce(pending.promise)
    await click('reload')
    await click('card-71')
    expect(w.find(by('transfer')).exists()).toBe(true)
    const changed = { ...card, owner_user_id: 2, owner_username: 'bob' }
    api.getTeamAccount.mockResolvedValue(details(0, changed))
    pending.resolve(list(changed))
    await flushPromises()
    expect(count()).toBe('0')
    expect(w.find(by('transfer')).exists()).toBe(false)
    await click('card-71')
    expect(w.find(by('reveal-credentials')).exists()).toBe(true)
    expect(w.find(by('add-manager')).exists()).toBe(false)
  })

  it.each([false, true])('8 withdraws a last-account route only for managers (representative %s)', async representative => {
    const { click, router } = await setup(true, representative)
    api.listTeamAccounts.mockRejectedValueOnce(new Error('offline'))
    await click('reload')
    expect(router.currentRoute.value.name).toBe('UsageTeam')
    api.listTeamAccounts.mockResolvedValue(list())
    await click('reload')
    await flushPromises()
    expect(router.currentRoute.value.name).toBe(representative ? 'UsageTeam' : 'UsagePools')
  })

  it.each([true, false])('9 orders detail and list counts (list started first %s)', async listFirst => {
    const { click, count } = await setup()
    const pending = deferred()
    const older = deferred()
    api.listTeamAccounts.mockReturnValueOnce(pending.promise)
    if (listFirst) await click('reload')
    else await click('card-71')
    api.getTeamAccount.mockReturnValueOnce(older.promise).mockResolvedValue(details(2))
    await click(listFirst ? 'card-71' : 'detail-refresh')
    if (!listFirst) await click('reload')
    pending.resolve(list(card))
    await flushPromises()
    expect(count()).toBe('2')
    older.resolve(details(9))
    await flushPromises()
    expect(count()).toBe('2')
    api.getTeamAccount.mockResolvedValueOnce(details(3))
    await click('detail-refresh')
    expect(count()).toBe('3')
  })

  it('does not continue adding managers after the dialog loses its session', async () => {
    const { w, click } = await setup()
    await click('card-71')
    const pending = deferred()
    api.addTeamAccountManager.mockReturnValueOnce(pending.promise)
    w.findComponent(TeamAccountUserPicker).vm.$emit('update:modelValue', 3)
    await click('add-manager')
    expect(api.addTeamAccountManager).toHaveBeenCalledWith(71, 3)
    switchUser()
    await flushPromises()
    const before = readCounts()
    pending.resolve(result({ added: true }))
    await flushPromises()
    expect(readCounts()).toEqual(before)
    expect(ElMessage.success).not.toHaveBeenCalled()
  })

  it('withdraws the route before a representative refresh when storage changed silently', async () => {
    const { w } = await setup(true)
    const before = summary.mock.calls.length
    replaceStorage()
    await w.get('[data-testid="team-refresh-all"]').trigger('click')
    await flushPromises()
    expect(summary).toHaveBeenCalledTimes(before)
    expect(w.text()).not.toContain('812')
  })

  it('checks ownership before dispatching a pending user search', async () => {
    const { w, click } = await setup()
    await click('card-71')
    await w.get(by('user-input')).setValue('ali')
    switchUser()
    await new Promise(resolve => setTimeout(resolve, 250))
    expect(api.listTeamAccountUserOptions).not.toHaveBeenCalled()
  })

  it.each(['late', 'storage', 'current'])('guards transfer actions (%s)', async mode => {
    const { w, click } = await setup()
    const pending = deferred()
    api.transferTeamAccount.mockReturnValueOnce(pending.promise)
    await click('card-71')
    await click('transfer')
    const pickers = w.findAllComponents(TeamAccountUserPicker)
    pickers.find(p => p.props('purpose') === 'transfer')!.vm.$emit('update:modelValue', 3)
    await flushPromises()
    await w.get(by('transfer-confirm-input')).setValue('Alpha')
    if (mode === 'storage') replaceStorage()
    await click('transfer-submit')
    expect(api.transferTeamAccount).toHaveBeenCalledTimes(mode === 'storage' ? 0 : 1)
    if (mode === 'late') switchUser()
    await flushPromises()
    const before = api.listTeamAccounts.mock.calls.length
    pending.resolve(result({ transferred: true }))
    await flushPromises()
    expect(ElMessage.success).toHaveBeenCalledTimes(mode === 'current' ? 1 : 0)
    expect(api.listTeamAccounts).toHaveBeenCalledTimes(before + (mode === 'current' ? 1 : 0))
  })

  it('keeps a newer dialog success when an older hydration later denies access', async () => {
    const { click, count } = await setup()
    const pending = deferred()
    api.getTeamAccount.mockReturnValueOnce(pending.promise).mockResolvedValue(details(4))
    await click('reload')
    await click('card-71')
    pending.reject({ response: { status: 403 } })
    await flushPromises()
    expect(count()).toBe('4')
  })

  it('does not show a stale dialog error after the newer hydration succeeded', async () => {
    const { w, click, count } = await setup()
    const pending = deferred()
    api.getTeamAccount.mockReturnValueOnce(pending.promise).mockResolvedValue(details(4))
    await click('card-71')
    await click('reload')
    pending.reject({ response: { status: 503, data: { message: 'old transient' } } })
    await flushPromises()
    expect(count()).toBe('4')
    expect(w.text()).not.toContain('old transient')
  })

  it('does not clear a manager route while its current role discovery is pending', async () => {
    const { w, click, router } = await setup(true, false)
    const next = deferred()
    scope.mockReturnValueOnce(next.promise)
    switchUser()
    await flushPromises()
    expect(router.currentRoute.value.name).toBe('UsageTeam')
    expect(w.find(by('card-71')).exists()).toBe(false)
    next.resolve(result({ is_representative: true, departments: [] }))
    scope.mockResolvedValue(result({ is_representative: true, departments: [] }))
    await flushPromises()
    expect(w.find(by('card-71')).exists()).toBe(true)
    await click('card-71')
    expect(w.find(by('reveal-credentials')).exists()).toBe(true)
  })
})
