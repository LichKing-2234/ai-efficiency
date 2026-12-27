import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { clearBrowserSession, replaceBrowserSession } from '@/auth/browserSession'
import client from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import TeamAccountSection from '@/components/team-accounts/TeamAccountSection.vue'
import TeamAccountUserPicker from '@/components/team-accounts/TeamAccountUserPicker.vue'
import DashboardView from '@/views/DashboardView.vue'
import TeamOverviewView from '@/views/TeamOverviewView.vue'
import { cleanupTeleportedContent, withTeleportedContent } from './helpers/teleport'

const originalAdapter = client.defaults.adapter
const api = vi.hoisted(() => ({
  listTeamAccounts: vi.fn(), createTeamAccount: vi.fn(), getTeamAccount: vi.fn(), getTeamAccountUsage: vi.fn(),
  listTeamAccountEvents: vi.fn(), revealTeamAccountCredentials: vi.fn(), removeTeamAccountManager: vi.fn(), addTeamAccountManager: vi.fn(),
  listTeamAccountUserOptions: vi.fn(), listAdminTeamAccountUserOptions: vi.fn(),
  transferTeamAccount: vi.fn(), syncTeamAccountRelayName: vi.fn(),
}))
const credits = vi.hoisted(() => vi.fn())
const summary = vi.hoisted(() => vi.fn())
const scope = vi.hoisted(() => vi.fn())
vi.mock('@/api/teamAccounts', async importOriginal => ({ ...await importOriginal<object>(), ...api }))
vi.mock('@/api/teamAccountList', () => ({ listTeamAccounts: api.listTeamAccounts, USER_BASE: '/user/team-accounts' }))
vi.mock('@/api/teamUsage', () => ({
  getTeamUsageScope: scope,
  getTeamUsageSummary: summary,
  getTeamUsageTrend: async () => ({ data: { data: null } }),
  getTeamUsageCredits: credits,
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
// After transfer, the new owner grants the former owner manager access.
const changedOwner = { ...card, owner_user_id: 2, owner_username: 'bob' }
function keepManagerAccess(count: number) {
  api.listTeamAccounts.mockResolvedValue(list(changedOwner))
  api.getTeamAccount.mockResolvedValue(result({ ...changedOwner, keys: Array(count).fill({}), managers: [
    { role: 'owner', user_id: 2, username: 'bob', email: 'bob@example.org' },
    { role: 'manager', user_id: 1, username: 'alice', email: 'alice@example.com' },
  ] }))
}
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

async function setup(full = false, representative = true, actor = 1, admin = false, initiallyEmpty = false) {
  const pinia = createPinia()
  const auth = useAuthStore(pinia)
  auth.user = { id: actor, username: actor === 1 ? 'alice' : 'charlie', role: admin ? 'admin' : 'user', email: actor === 1 ? 'alice@example.com' : 'charlie@example.com', auth_source: 'ldap' }
  scope.mockResolvedValue(result({ is_representative: representative, departments: representative
    ? [{ external_id: 'dept-new', name: 'New department', display_path: 'Example / New department' }] : [] }))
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
  if (initiallyEmpty) expect(w.find(by('card-71')).exists()).toBe(false)
  else expect(count()).toBe('7')
  const closeDetail = async () => {
    const close = w.get(by('detail-refresh')).element.nextElementSibling as HTMLButtonElement
    close.click()
    await flushPromises()
  }
  return { w, click, count, router, closeDetail }
}

beforeEach(() => {
  vi.resetAllMocks()
  replaceBrowserSession({ accessToken: 'fixture-a', refreshToken: null })
  credits.mockResolvedValue(result(null))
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
  client.defaults.adapter = originalAdapter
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
    expect(api.removeTeamAccountManager).toHaveBeenCalledWith(71, 3, expect.any(Function))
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
    keepManagerAccess(0)
    pending.resolve(list(changedOwner))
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
    expect(api.addTeamAccountManager).toHaveBeenCalledWith(71, 3, expect.any(Function))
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

const inactive = { response: { status: 404, data: { message: 'team account not found' } } }
const revoked = { response: { status: 403, data: { message: 'you do not manage this team account' } } }
const unavailable = { response: { status: 503, data: { message: 'detail unavailable' } } }

describe('scope and account evidence', () => {
  it.each([revoked, inactive, unavailable])('handles account evidence independently of closing a dialog ($response.status)', async error => {
    const { w, click } = await setup()
    const pending = deferred()
    api.getTeamAccount.mockReturnValueOnce(pending.promise)
    await click('card-71')
    const close = w.get(by('detail-refresh')).element.nextElementSibling as HTMLButtonElement
    close.click()
    await flushPromises()
    pending.reject(error)
    await flushPromises()
    expect(w.find(by('login-as-71')).exists()).toBe(error === unavailable)
  })

  it('keeps a hydration denial through an overlapping failed refresh', async () => {
    const { w, click } = await setup()
    const pending = deferred(), later = deferred()
    api.getTeamAccount.mockReturnValueOnce(pending.promise)
    await click('reload')
    api.listTeamAccounts.mockReturnValueOnce(later.promise)
    await click('reload')
    pending.reject(inactive)
    await flushPromises()
    expect(w.find(by('card-71')).exists()).toBe(false)
    later.reject(unavailable)
    await flushPromises()
    expect(w.find(by('login-as-71')).exists()).toBe(false)
    await click('reload')
    expect(w.find(by('card-71')).exists()).toBe(true)
  })

  it.each([revoked, unavailable, { response: { status: 403, data: { message: 'action denied' } } }])(
    'distinguishes membership denial from credential errors ($response.data.message)', async error => {
      const { w, click, router } = await setup(true, false)
      await click('card-71')
      api.revealTeamAccountCredentials.mockRejectedValueOnce(error)
      await click('reveal-credentials')
      await flushPromises()
      expect(w.find(by('login-as-71')).exists()).toBe(error !== revoked)
      expect(router.currentRoute.value.name).toBe(error === revoked ? 'UsagePools' : 'UsageTeam')
    })

  it('honors a membership denial on the card login path', async () => {
    const { w, click } = await setup()
    api.revealTeamAccountCredentials.mockRejectedValueOnce(revoked)
    await click('login-as-71')
    expect(w.find(by('card-71')).exists()).toBe(false)
  })

  it.each(['other', 'self', 'failed'])('uses transfer outcome before refreshing (%s)', async mode => {
    const { w, click, router } = await setup(true, false)
    await click('card-71')
    await click('transfer')
    const target = mode === 'self' ? 1 : 2
    const picker = w.findAllComponents(TeamAccountUserPicker).find(p => p.props('purpose') === 'transfer')!
    api.listTeamAccountUserOptions.mockResolvedValueOnce(result({ items: [{ id: target, username: 'candidate', email: 'candidate@example.com' }] }))
    const input = picker.get('input')
    await input.trigger('focus')
    await input.setValue('candidate')
    await new Promise(resolve => setTimeout(resolve, 250))
    await input.trigger('keydown', { key: 'Enter' })
    await w.get(by('transfer-confirm-input')).setValue('Alpha')
    if (mode === 'failed') api.transferTeamAccount.mockRejectedValueOnce(unavailable)
    else api.transferTeamAccount.mockResolvedValueOnce(result({ transferred: true }))
    api.listTeamAccounts.mockRejectedValueOnce(unavailable)
    await click('transfer-submit')
    await flushPromises()
    expect(api.transferTeamAccount).toHaveBeenCalledTimes(1)
    expect(api.transferTeamAccount.mock.calls[0]?.slice(0, 2)).toEqual([71, target])
    expect(w.find(by('login-as-71')).exists()).toBe(mode !== 'other')
    expect(router.currentRoute.value.name).toBe(mode === 'other' ? 'UsagePools' : 'UsageTeam')
    expect(ElMessage.success).toHaveBeenCalledTimes(mode === 'failed' ? 0 : 1)
  })

  it.each(['not_representative', 'other', 'temporary'])('limits scope withdrawal to confirmed scope loss (%s)', async message => {
    const { w, click } = await setup(true)
    expect(w.find(by('create-open')).exists()).toBe(true)
    summary.mockRejectedValueOnce({ response: { status: message === 'temporary' ? 503 : 403, data: { message } } })
    await w.get('[data-testid="team-refresh-all"]').trigger('click')
    await flushPromises()
    expect(w.find(by('create-open')).exists()).toBe(message !== 'not_representative')
    expect(w.find(by('card-71')).exists()).toBe(true)
    await click('card-71')
    expect(w.find(by('reveal-credentials')).exists()).toBe(true)
  })

  it('uses the route scope even if a redundant lookup would have failed', async () => {
    scope.mockResolvedValueOnce(result({ is_representative: false, departments: [] })).mockRejectedValueOnce(unavailable)
    const { click, router } = await setup(true, false)
    api.listTeamAccounts.mockResolvedValue(list())
    await click('reload')
    await flushPromises()
    expect(router.currentRoute.value.name).toBe('UsagePools')
    expect(scope).toHaveBeenCalledTimes(1)
  })

  it('does not let an earlier count erase a newer explicit failure', async () => {
    const { w, click, count } = await setup()
    const pending = deferred()
    api.getTeamAccount.mockReturnValueOnce(pending.promise).mockRejectedValueOnce(unavailable)
    await click('reload')
    await click('card-71')
    expect(w.text()).toContain('detail unavailable')
    pending.resolve(details(9, { ...card, name: 'Outdated label' }))
    await flushPromises()
    expect(w.text()).toContain('detail unavailable')
    expect(w.text()).not.toContain('Outdated label')
    await click('detail-refresh')
    expect(w.text()).not.toContain('detail unavailable')
    expect(count()).toBe('7')
  })

  it('retains newer owner evidence for a third-party manager throughout list refresh', async () => {
    const { w, click, count } = await setup(false, false, 3)
    const earlier = deferred(), later = deferred()
    const changed = { ...card, owner_user_id: 2, owner_username: 'bob' }
    api.listTeamAccounts.mockReturnValueOnce(earlier.promise)
    await click('reload')
    api.getTeamAccount.mockResolvedValueOnce(details(2, changed)).mockReturnValueOnce(later.promise)
    await click('card-71')
    expect(w.get(by('card-71')).text()).toContain('bob')
    earlier.resolve(list(card))
    await flushPromises()
    expect(w.get(by('card-71')).text()).toContain('bob')
    expect(count()).toBe('2')
    later.resolve(details(2, changed))
    await flushPromises()
    expect(w.get(by('card-71')).text()).toContain('bob')
    expect(w.find(by('transfer')).exists()).toBe(false)
  })
})

it.each(['newer success', 'replacement'])('ignores a superseded denial after %s', async mode => {
  const { click, count } = await setup()
  const pending = deferred()
  api.getTeamAccount.mockReturnValueOnce(pending.promise)
  await click('reload')
  api.getTeamAccount.mockResolvedValue(details(2))
  if (mode === 'replacement') switchUser()
  else await click('card-71')
  await flushPromises()
  expect(count()).toBe('2')
  pending.reject(inactive)
  await flushPromises()
  expect(count()).toBe('2')
})

it('closes a pending create and retains the current manager cards after a representative denial', async () => {
  const { w, click } = await setup(true)
  const pending = deferred()
  summary.mockReturnValueOnce(pending.promise)
  await w.get('[data-testid="team-refresh-all"]').trigger('click')
  await click('create-open')
  expect(w.find(by('create-submit')).exists()).toBe(true)
  pending.reject({ response: { status: 403, data: { message: 'not_representative' } } })
  await flushPromises()
  expect(w.find(by('create-open')).exists()).toBe(false)
  expect(w.find(by('create-submit')).exists()).toBe(false)
  expect(w.find(by('card-71')).exists()).toBe(true)
})

it('uses one scope and one initial account list for direct manager entry', async () => {
  await setup(true, false)
  expect(scope).toHaveBeenCalledTimes(1)
  expect(api.listTeamAccounts).toHaveBeenCalledTimes(1)
})

it('keeps a usable explicit detail if a later background count fails transiently', async () => {
  const { w, click } = await setup()
  const pending = deferred()
  const laterList = deferred()
  api.listTeamAccounts.mockReturnValueOnce(laterList.promise)
  await click('reload')
  api.getTeamAccount.mockReturnValueOnce(pending.promise).mockRejectedValueOnce(unavailable)
  await click('card-71')
  laterList.resolve(list(card))
  await flushPromises()
  pending.resolve(details(4))
  await flushPromises()
  expect(w.find(by('reveal-credentials')).exists()).toBe(true)
})

it('checks a fresh grant on direct re-entry after withdrawal of the last account', async () => {
  const { w, click, router } = await setup(true, false)
  api.listTeamAccounts.mockResolvedValueOnce(list())
  await click('reload')
  await flushPromises()
  expect(router.currentRoute.value.name).toBe('UsagePools')
  await router.push('/usage/team')
  await flushPromises()
  expect(router.currentRoute.value.name).toBe('UsageTeam')
  expect(w.find(by('card-71')).exists()).toBe(true)
})

describe('department re-entry', () => {
  it.each([false, true])('discovers a new or restored representative grant after leaving (formerly representative %s)', async previous => {
    const { w, router } = await setup(true, previous)
    if (previous) {
      summary.mockRejectedValueOnce({ response: { status: 403, data: { message: 'not_representative' } } })
      await w.get('[data-testid="team-refresh-all"]').trigger('click')
      await flushPromises()
    }
    expect(w.find(by('create-open')).exists()).toBe(false)
    expect(w.find(by('card-71')).exists()).toBe(true)
    await router.push('/usage/pools')
    const pending = deferred()
    scope.mockReturnValueOnce(pending.promise)
    const before = summary.mock.calls.length
    await router.push('/usage/team')
    await flushPromises()
    expect(router.currentRoute.value.name).toBe('UsageTeam')
    expect(w.find(by('card-71')).exists()).toBe(false)
    expect(summary).toHaveBeenCalledTimes(before)
    pending.resolve(result({ is_representative: true, departments: [] }))
    await flushPromises()
    expect(w.find(by('create-open')).exists()).toBe(true)
    expect(summary).toHaveBeenCalledTimes(before + 1)
    expect(scope).toHaveBeenCalledTimes(2)
    expect(api.listTeamAccounts).toHaveBeenCalledTimes(2)
  })

  it('withdraws a former representative on re-entry without redirecting a manager during a scope outage', async () => {
    const { w, router } = await setup(true)
    await router.push('/usage/pools')
    scope.mockRejectedValueOnce(unavailable).mockResolvedValue(result({ is_representative: false, departments: [] }))
    await router.push('/usage/team')
    await flushPromises()
    expect(router.currentRoute.value.name).toBe('UsageTeam')
    expect(w.find(by('create-open')).exists()).toBe(false)
    expect(w.find(by('card-71')).exists()).toBe(false)
    await w.get('.el-alert button').trigger('click')
    await flushPromises()
    expect(w.find(by('card-71')).exists()).toBe(true)
    expect(w.find(by('create-open')).exists()).toBe(false)
    expect(summary).toHaveBeenCalledTimes(1)
    expect(api.listTeamAccounts).toHaveBeenCalledTimes(2)
    expect(scope).toHaveBeenCalledTimes(3)
  })

  it('ignores a superseded visit that later returns no accounts', async () => {
    const { w, router } = await setup(true, false)
    const late = deferred()
    await router.push('/usage/pools')
    api.listTeamAccounts.mockReturnValueOnce(late.promise)
    await router.push('/usage/team')
    await flushPromises()
    await router.push('/usage/pools')
    scope.mockResolvedValue(result({ is_representative: true, departments: [] }))
    await router.push('/usage/team')
    await flushPromises()
    late.resolve(list())
    await flushPromises()
    expect(router.currentRoute.value.name).toBe('UsageTeam')
    expect(w.find(by('create-open')).exists()).toBe(true)
    expect(w.find(by('card-71')).exists()).toBe(true)
    expect(scope).toHaveBeenCalledTimes(3)
  })
})

describe('account evidence lifetime', () => {
  const created = { ...card, id: 89, name: 'Gamma', department_external_id: 'dept-new' }
  const repDenied = { response: { status: 403, data: { message: 'not_representative' } } }
  const forbidden = (message: string) => ({ response: { status: 403, data: { message } } })

  it.each(['credits', 'summary', 'create', 'department only'])('applies a representative denial from %s', async source => {
    const { w, click } = await setup(true)
    const first = deferred(), second = deferred()
    if (source === 'credits' || source === 'summary') {
      credits.mockReturnValueOnce(first.promise)
      summary.mockReturnValueOnce(second.promise)
      await w.get('[data-testid="team-refresh-all"]').trigger('click')
      await click('create-open')
      if (source === 'credits') first.reject(forbidden('representative scope is required'))
      else second.reject(repDenied)
      await flushPromises()
      expect(w.find(by('create-open')).exists()).toBe(false)
      if (source === 'credits') second.reject(repDenied)
      else first.reject(forbidden('representative scope is required'))
      await flushPromises()
    } else {
      api.createTeamAccount.mockRejectedValueOnce(forbidden(source === 'create'
        ? 'only a department representative can create a team account' : 'department unavailable'))
      await click('create-open')
      await click('create-submit')
      expect(api.createTeamAccount).toHaveBeenCalledTimes(1)
    }
    expect(w.find(by('create-open')).exists()).toBe(source === 'department only')
    expect(w.find(by('create-submit')).exists()).toBe(source === 'department only')
    expect(w.find(by('card-71')).exists()).toBe(true)
    expect(w.find(by('card-89')).exists()).toBe(false)
  })

  it('does not use a pre-create empty result after scope withdrawal', async () => {
    api.listTeamAccounts.mockResolvedValueOnce(list())
    const { w, click, router, closeDetail } = await setup(true, true, 1, false, true)
    api.createTeamAccount.mockResolvedValueOnce(result(created))
    api.getTeamAccount.mockResolvedValue(details(2, created))
    await click('create-open')
    await click('create-submit')
    expect(w.find(by('transfer')).exists()).toBe(true)
    await closeDetail()
    summary.mockRejectedValueOnce(repDenied)
    await w.get('[data-testid="team-refresh-all"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.name).toBe('UsageTeam')
    expect(w.find(by('create-open')).exists()).toBe(false)
    expect(w.get(by('card-89') + ' dd').text()).toBe('2')
  })

  it.each(['empty', 'denied', 'failed'])('preserves a successful create across an older list (%s)', async mode => {
    const { w, click, closeDetail } = await setup()
    const pending = deferred(), opening = deferred()
    api.listTeamAccounts.mockReturnValueOnce(pending.promise)
    await click('reload')
    api.createTeamAccount.mockResolvedValueOnce(result(created))
    api.getTeamAccount.mockReturnValueOnce(opening.promise)
    await click('create-open')
    await click('create-submit')
    expect(w.find(by('card-89')).exists()).toBe(true)
    if (mode === 'empty') pending.resolve(list())
    else pending.reject(mode === 'denied' ? revoked : unavailable)
    await flushPromises()
    expect(w.find(by('card-89')).exists()).toBe(true)
    opening.resolve(details(2, created))
    await flushPromises()
    expect(w.find(by('reveal-credentials')).exists()).toBe(true)
    expect(w.get(by('card-89') + ' dd').text()).toBe('2')
    expect(api.createTeamAccount).toHaveBeenCalledTimes(1)
    await closeDetail()
    api.listTeamAccounts.mockResolvedValueOnce(list())
    await click('reload')
    expect(w.find(by('card-89')).exists()).toBe(false)
  })

  it.each(['owner', 'member', 'unrelated'])('interprets picker authority at the correct level (%s)', async mode => {
    const { w, click } = await setup()
    await click('card-71')
    await click('transfer')
    api.listTeamAccountUserOptions.mockRejectedValueOnce(mode === 'member' ? revoked :
      forbidden(mode === 'owner' ? 'only the account owner can do this' : 'candidate not eligible'))
    if (mode === 'owner') keepManagerAccess(2)
    const picker = w.findAllComponents(TeamAccountUserPicker).find(p => p.props('purpose') === 'transfer')!
    const input = picker.get('input')
    await input.trigger('focus')
    await input.setValue('bob')
    await vi.waitFor(() => expect(api.listTeamAccountUserOptions).toHaveBeenCalledTimes(1))
    await flushPromises()
    expect(w.find(by('transfer-submit')).exists()).toBe(mode === 'unrelated')
    expect(w.find(by('add-manager')).exists()).toBe(mode === 'unrelated')
    expect(w.find(by('card-71')).exists()).toBe(mode !== 'member')
    if (mode === 'owner') {
      expect(w.get(by('card-71')).text()).toContain('bob')
      await click('card-71')
      expect(w.find(by('transfer')).exists()).toBe(false)
      expect(w.find(by('reveal-credentials')).exists()).toBe(true)
    }
  })

  it.each(['suspended', 'orphaned', 'active'])('limits admin member cards to active details (%s)', async status => {
    const { w, click } = await setup(true, true, 1, true)
    api.getTeamAccount.mockResolvedValueOnce(details(1, { ...card, status }))
    await click('card-71')
    expect(w.find(by('card-71')).exists()).toBe(status === 'active')
    expect(w.find(by('transfer')).exists()).toBe(status === 'active')
  })

  it.each(['denial first', 'list first', 'failed list'])('orders a count denial and a newer list by start (%s)', async order => {
    const { w, click } = await setup()
    const earlier = deferred(), later = deferred()
    api.getTeamAccount.mockReturnValueOnce(earlier.promise).mockResolvedValue(details(4))
    await click('reload')
    api.listTeamAccounts.mockReturnValueOnce(later.promise)
    await click('reload')
    if (order === 'list first') later.resolve(list(card))
    else earlier.reject(inactive)
    await flushPromises()
    expect(w.find(by('card-71')).exists()).toBe(order === 'list first')
    if (order === 'list first') earlier.reject(inactive)
    else if (order === 'failed list') later.reject(unavailable)
    else later.resolve(list(card))
    await flushPromises()
    if (order === 'failed list') expect(w.find(by('card-71')).exists()).toBe(false)
    else expect(w.get(by('card-71') + ' dd').text()).toBe('4')
  })

  it.each([true, false])('retains accepted owner and counts if the dialog closed: %s', async closed => {
    const { w, click, closeDetail, count } = await setup(false, false, 3)
    const pending = deferred(), opening = deferred()
    const updated = { ...card, owner_user_id: 2, owner_username: 'bob' }
    api.listTeamAccounts.mockReturnValueOnce(pending.promise)
    api.getTeamAccount.mockReturnValueOnce(opening.promise).mockRejectedValueOnce(unavailable)
    await click('reload')
    await click('card-71')
    if (closed) await closeDetail()
    opening.resolve(details(3, updated))
    await flushPromises()
    pending.resolve(list(updated))
    await flushPromises()
    expect(w.get(by('card-71')).text()).toContain('bob')
    expect(count()).toBe('3')
    if (closed) expect(w.find(by('reveal-credentials')).exists()).toBe(false)
  })
})

it('keeps a later manager-list recovery pending after an older detail denies membership', async () => {
  const { w, click, router, count } = await setup(true, false)
  const earlier = deferred(), later = deferred()
  api.getTeamAccount.mockReturnValueOnce(earlier.promise).mockResolvedValue(details(3))
  await click('reload')
  api.listTeamAccounts.mockReturnValueOnce(later.promise)
  await click('reload')
  earlier.reject(revoked)
  await flushPromises()
  expect(w.find(by('card-71')).exists()).toBe(false)
  later.resolve(list(card))
  await flushPromises()
  expect(router.currentRoute.value.name).toBe('UsageTeam')
  expect(count()).toBe('3')
})

it('uses one created card even when a concurrent read already saw the committed account', async () => {
  const { w, click } = await setup()
  const listRead = deferred(), mutation = deferred()
  const newAccount = { ...card, id: 89, name: 'Gamma', department_external_id: 'dept-new' }
  api.listTeamAccounts.mockReturnValueOnce(listRead.promise)
  api.createTeamAccount.mockReturnValueOnce(mutation.promise)
  api.getTeamAccount.mockImplementation(async id => details(2, id === 89 ? newAccount : card))
  await click('reload')
  await click('create-open')
  await click('create-submit')
  listRead.resolve(list(card, newAccount))
  await flushPromises()
  mutation.resolve(result(newAccount))
  await flushPromises()
  expect(w.findAll(by('card-89'))).toHaveLength(1)
  expect(ElMessage.success).toHaveBeenCalledTimes(1)
  expect(w.find(by('transfer')).exists()).toBe(true)
  expect(api.createTeamAccount).toHaveBeenCalledTimes(1)
})

it('does not restore a suspended card from an older response after a new list removed it', async () => {
  const { w, click } = await setup()
  const delayed = deferred()
  api.getTeamAccount.mockReturnValueOnce(delayed.promise)
  await click('reload')
  api.listTeamAccounts.mockResolvedValueOnce(list())
  await click('reload')
  delayed.resolve(details(9))
  await flushPromises()
  expect(w.find(by('card-71')).exists()).toBe(false)
})

it('removes an inactive detail from background counts on the member surface', async () => {
  const { w, click } = await setup(true, true, 1, true)
  api.getTeamAccount.mockResolvedValueOnce(details(1, { ...card, status: 'suspended' }))
  await click('reload')
  expect(w.find(by('card-71')).exists()).toBe(false)
  expect(w.find(by('create-open')).exists()).toBe(true)
})

describe('crossing account responses', () => {
  const created = { ...card, id: 99, name: 'Gamma', department_external_id: 'dept-new' }
  const denied = { response: { status: 403, data: { message: 'not_representative' } } }

  it.each(['first', 'another', 'created first', 'failure', 'switched', 'logged out'])(
    'settles a submitted create after scope loss (%s)', async mode => {
      const empty = mode !== 'another'
      if (empty) api.listTeamAccounts.mockResolvedValueOnce(list())
      const { w, click, router } = await setup(true, true, 1, false, empty)
      const refresh = deferred(), create = deferred()
      summary.mockReturnValueOnce(refresh.promise)
      const real = await vi.importActual<typeof import('@/api/teamAccounts')>('@/api/teamAccounts')
      api.createTeamAccount.mockImplementation(real.createTeamAccount)
      const submissions: unknown[] = []
      client.defaults.adapter = async config => {
        submissions.push([config.method, config.url, JSON.parse(config.data)])
        const reply = await create.promise as ReturnType<typeof result>
        return { config, status: 200, statusText: 'OK', headers: {}, data: reply.data }
      }
      api.getTeamAccount.mockResolvedValue(details(2, created))
      await w.get('[data-testid="team-refresh-all"]').trigger('click')
      await click('create-open')
      await click('create-submit')
      expect(api.createTeamAccount).toHaveBeenCalledTimes(1)
      expect(submissions).toEqual([['post', '/user/team-accounts', { department_external_id: 'dept-new' }]])
      if (mode === 'created first') {
        create.resolve(result(created))
        await flushPromises()
      }
      refresh.reject(denied)
      await flushPromises()
      expect(w.find(by('create-open')).exists()).toBe(false)
      expect(w.find(by('create-submit')).exists()).toBe(false)
      expect(w.find('[data-testid="team-refresh-all"]').exists()).toBe(false)
      const stayed = router.currentRoute.value.name
      if (mode === 'switched') {
        api.getTeamAccount.mockResolvedValue(details(7))
        switchUser()
      }
      if (mode === 'logged out') clearBrowserSession()
      if (mode === 'failure') create.reject(unavailable)
      else if (mode !== 'created first') create.resolve(result(created))
      await flushPromises()
      expect(api.createTeamAccount).toHaveBeenCalledTimes(1)
      expect(submissions).toHaveLength(1)
      expect(w.find(by('card-99')).exists()).toBe(['first', 'another', 'created first'].includes(mode))
      if (mode === 'failure') expect(router.currentRoute.value.name).toBe('UsagePools')
      if (mode === 'switched' || mode === 'logged out') {
        expect(ElMessage.success).not.toHaveBeenCalled()
        expect(api.getTeamAccount.mock.calls.some(([id]) => id === 99)).toBe(false)
      }
      if (mode === 'first' || mode === 'another') {
        expect(stayed).toBe('UsageTeam')
        expect(router.currentRoute.value.name).toBe('UsageTeam')
        expect(w.find(by('create-open')).exists()).toBe(false)
        expect(w.find(by('card-71')).exists()).toBe(!empty)
        await click('card-99')
        expect(w.find(by('transfer')).exists()).toBe(true)
      }
    })

  it.each(['reopen', 'same owner', 'count', 'closed', 'newer success', 'denied', 'replacement'])(
    'keeps the card facts separate from a reopened dialog (%s)', async mode => {
      const { w, click, closeDetail, count } = await setup(false, false, 3)
      const old = deferred()
      api.getTeamAccount.mockReturnValueOnce(old.promise)
      if (mode === 'count') await click('reload')
      else {
        await click('card-71')
        await closeDetail()
      }
      if (mode !== 'closed') {
        if (mode === 'newer success') api.getTeamAccount.mockResolvedValueOnce(details(6))
        else api.getTeamAccount.mockRejectedValueOnce(mode === 'denied' ? revoked : unavailable)
        await click('card-71')
      }
      if (mode === 'replacement') {
        switchUser()
        await flushPromises()
      }
      if (mode === 'count' || mode === 'reopen') expect(w.text()).toContain('detail unavailable')
      old.resolve(details(3, mode === 'same owner' ? card : { ...card, owner_user_id: 2, owner_username: 'bob' }))
      await flushPromises()
      if (mode === 'denied') {
        expect(w.find(by('card-71')).exists()).toBe(false)
        return
      }
      if (mode === 'newer success' || mode === 'replacement') {
        expect(w.get(by('card-71')).text()).toContain('alice')
        expect(count()).toBe(mode === 'replacement' ? '7' : '6')
        return
      }
      expect(w.get(by('card-71')).text()).toContain(mode === 'same owner' ? 'alice' : 'bob')
      expect(count()).toBe('3')
      expect(w.find(by('transfer')).exists()).toBe(false)
      if (mode !== 'closed') {
        expect(w.text()).toContain('detail unavailable')
        expect(w.find(by('detail-summary')).exists()).toBe(false)
        api.getTeamAccount.mockResolvedValueOnce(details(6, mode === 'same owner' ? card : { ...card, owner_user_id: 2, owner_username: 'bob' }))
        await click('detail-refresh')
        expect(w.text()).not.toContain('detail unavailable')
        expect(count()).toBe('6')
      }
    })
})

it('blocks a create at dispatch if the pending scope response revokes the representative', async () => {
  const { w, click, router } = await setup(true)
  const refresh = deferred()
  summary.mockReturnValueOnce(refresh.promise)
  await w.get('[data-testid="team-refresh-all"]').trigger('click')
  await click('create-open')
  const real = await vi.importActual<typeof import('@/api/teamAccounts')>('@/api/teamAccounts')
  api.createTeamAccount.mockImplementation(real.createTeamAccount)
  const adapter = vi.fn()
  client.defaults.adapter = adapter
  const submit = w.get(by('create-submit')).element as HTMLButtonElement
  refresh.reject({ response: { status: 403, data: { message: 'not_representative' } } })
  submit.click()
  await flushPromises()
  expect(adapter).not.toHaveBeenCalled()
  expect(w.find(by('create-open')).exists()).toBe(false)
  expect(router.currentRoute.value.name).toBe('UsageTeam')
  expect(w.find(by('card-71')).exists()).toBe(true)
})

it('does not revive a denied membership with an earlier successful create response', async () => {
  const { w, click } = await setup()
  const old = deferred(), pending = deferred()
  const created = { ...card, id: 99, name: 'Gamma', department_external_id: 'dept-new' }
  api.listTeamAccounts.mockReturnValueOnce(old.promise)
  await click('reload')
  api.createTeamAccount.mockReturnValueOnce(pending.promise)
  await click('create-open')
  await click('create-submit')
  api.getTeamAccount.mockImplementation(async id => { if (id === 99) throw revoked; return details(7) })
  old.resolve(list(card, created))
  await flushPromises()
  expect(w.find(by('card-99')).exists()).toBe(false)
  const calls = readCounts()
  api.getTeamAccount.mockResolvedValueOnce(details(2, created))
  pending.resolve(result(created))
  await flushPromises()
  expect(w.find(by('card-99')).exists()).toBe(false)
  expect(readCounts()).toEqual(calls)
  expect(w.find(by('card-71')).exists()).toBe(true)
  expect(api.createTeamAccount).toHaveBeenCalledTimes(1)
})
