import { ElMessage } from 'element-plus'
import { afterEach, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, disposePinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import axios, { type InternalAxiosRequestConfig } from 'axios'
import client from '@/api/client'
import { clearBrowserSession, onAuthExpiry, readBrowserSession, replaceBrowserSession, rotateBrowserSession } from '@/auth/browserSession'
import { installAuthNavigationGuards } from '@/router/authGuard'
import DashboardView from '@/views/DashboardView.vue'
import TeamOverviewView from '@/views/TeamOverviewView.vue'
import { cleanupTeleportedContent, withTeleportedContent } from './helpers/teleport'

const adapter = client.defaults.adapter
const card = { id: 71, name: 'Alpha', status: 'active', owner_user_id: 1, owner_username: 'alice',
  department_display_path: 'Engineering', created_at: '2026-01-01T00:00:00Z' }
const owner = { user_id: 1, username: 'alice', role: 'owner' }
const manager = { user_id: 3, username: 'charlie', role: 'manager' }
const detail = (n: number, managers = [owner, manager]) => ({ ...card, managers, keys: Array(n).fill({}) })
const list = '/user/team-accounts'
const account = list + '/71'
const by = (id: string) => '[data-testid="team-account-' + id + '"]'
const dispose: (() => void)[] = []

function gate() {
  let release!: () => void
  const wait = new Promise<void>(resolve => { release = resolve })
  return { wait, release }
}

function reject(config: InternalAxiosRequestConfig, status: number) {
  throw Object.assign(new Error('fixture'), { config, response: { status, data: { code: status, message:
    status === 401 ? 'invalid or expired token' : status === 403 ? 'you do not manage this team account' : 'unavailable' } } })
}

afterEach(() => {
  cleanupTeleportedContent()
  while (dispose.length) dispose.pop()!()
  client.defaults.adapter = adapter
  vi.restoreAllMocks()
})

async function team(representative = false, admin = false, setup?: {
  identity?: (config: InternalAxiosRequestConfig) => Promise<void>
  cards?: (typeof card)[]
}) {
  const initial = replaceBrowserSession({ accessToken: 'fixture-a', refreshToken: 'refresh-a' })
  const pinia = createPinia()
  setActivePinia(pinia)
  const expired = vi.fn()
  dispose.push(() => disposePinia(pinia), onAuthExpiry(expired))
  const handlers = new Map<string, (config: InternalAxiosRequestConfig) => unknown>()
  handlers.set('/auth/me', async config => {
    await setup?.identity?.(config)
    return { id: 3, username: 'charlie', role: admin ? 'admin' : 'user', auth_source: 'ldap' }
  })
  handlers.set('/user/team-usage/scope', () => ({ is_representative: representative, departments: representative ? [{ external_id: 'dept-new', name: 'Gamma', display_path: 'Example' }] : [] }))
  handlers.set('/user/team-usage/summary', () => ({ summary: { member_count: 12, relay_member_count: 11, range_actual_cost: 0, range_total_tokens: 0, today_actual_cost: 0, total_actual_cost: 0, unit_label: 'USD' } }))
  handlers.set('/user/team-usage/trend', () => ({ top_members: [], top_member_trend: { series: [] }, department_trend: { series: [] } }))
  const other = { ...card, id: 72, name: 'Beta' }
  const cards = setup?.cards ?? (representative && !admin ? [card, other] : [card])
  handlers.set(list, () => ({ items: cards }))
  for (const row of cards) handlers.set(list + '/' + row.id, () => ({
    ...detail(row.id === 71 ? 7 : 4, row.owner_user_id === 3
      ? [{ ...manager, role: 'owner' }, { ...owner, role: 'manager' }] : [owner, manager]),
    ...row,
  }))
  client.defaults.adapter = async config => {
    const handle = handlers.get(config.url!)
    const data = handle ? await handle(config) : { items: [], departments: [], account_count: 0 }
    return { config, status: 200, statusText: 'OK', headers: {}, data: { data } }
  }
  const component = { template: '<div />' }
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/usage', name: 'Usage', component: DashboardView, children: [
      { path: 'team', name: 'UsageTeam', component: TeamOverviewView },
      { path: 'pools', name: 'UsagePools', component },
    ] },
    { path: '/login', name: 'Login', meta: { public: true }, component },
    // The real sidebar also resolves links outside the routes under test.
    { path: '/:pathMatch(.*)*', component },
  ] })
  dispose.push(installAuthNavigationGuards(router))
  await router.push('/usage/team')
  const w = withTeleportedContent(mount(RouterView, { global: { plugins: [pinia, router] } }))
  await vi.dynamicImportSettled()
  await flushPromises()
  const click = async (id: string) => { await w.get(by(id)).trigger('click'); await flushPromises() }
  const count = () => w.find(by('card-71') + ' dd').exists() ? w.get(by('card-71') + ' dd').text() : undefined
  const has = (id: string) => w.find(by(id)).exists()
  if (cards.length === 0) expect(has('card-71')).toBe(false)
  else expect(count()).toBe('7')
  return { w, click, has, count, router, handlers, expired, initial }
}

it.each(['denial first', 'success first', 'representative', 'failure', 'newer denial', 'closed', 'left', 'replaced', 'later list', 'both denied'])(
  'orders member detail and count by start (%s)', async mode => {
    const { w, click, has, count, router, handlers } = await team(mode === 'representative' || mode === 'later list')
    const old = gate(), fresh = gate()
    let reads = 0
    handlers.set(account, async config => {
      const first = ++reads === 1
      await (first ? old : fresh).wait
      if (mode === 'newer denial') return first ? detail(5) : reject(config, 403)
      if (first) return reject(config, 403)
      if (mode === 'failure') return reject(config, 503)
      if (mode === 'both denied') return reject(config, 403)
      return detail(3)
    })
    await click('reload')
    await click('card-71')
    expect.soft(reads).toBe(2)
    if (mode === 'closed' || mode === 'later list') {
      const close = w.get(by('detail-refresh')).element.nextElementSibling as HTMLButtonElement
      close.click()
      await flushPromises()
    }
    if (mode === 'left') await router.push('/usage/pools')
    if (mode === 'later list') {
      handlers.set(list, () => ({ items: [] }))
      await click('reload')
    }
    if (mode === 'replaced') localStorage.setItem('token', 'fixture-b')
    const reverse = mode === 'success first' || mode === 'newer denial'
    const [first, last] = reverse ? [fresh, old] as const : [old, fresh] as const
    first.release()
    await flushPromises()
    if (!reverse) expect.soft(has('card-71')).toBe(false)
    last.release()
    await flushPromises()
    await flushPromises()
    if (mode === 'replaced' || mode === 'later list') {
      expect(has('card-71')).toBe(false)
    } else if (['failure', 'newer denial', 'left', 'both denied'].includes(mode)) {
      expect(has('card-71')).toBe(false)
      expect(router.currentRoute.value.name).toBe('UsagePools')
    } else {
      expect(router.currentRoute.value.name).toBe('UsageTeam')
      expect(count()).toBe('3')
      if (!reverse) {
        expect(has('detail-summary')).toBe(false)
        await click('card-71')
        expect(has('reveal-credentials')).toBe(true)
      }
    }
  })

it.each(['retained', 'removed', 'removed on count', 'omitted', 'empty list', 'verification failed'])('checks admin membership on user surface (%s)', async mode => {
  const { click, has, count, handlers } = await team(true, true)
  const pending = gate()
  let lists = 0
  const retained = ['retained', 'omitted'].includes(mode)
  handlers.set(list, async config => {
    if (++lists === 1 && mode === 'empty list') await pending.wait
    if (mode === 'verification failed') return reject(config, 503)
    return { items: retained || mode === 'removed on count' && lists === 1 ? [card] : [] }
  })
  handlers.set(account, () => detail(5, mode === 'retained' ? [owner, manager] : [owner]))
  if (mode === 'empty list') await click('reload')
  await click(mode === 'removed on count' ? 'reload' : 'card-71')
  pending.release()
  await flushPromises()
  expect(has('create-open')).toBe(true)
  expect(has('card-71')).toBe(retained || mode === 'verification failed')
  expect(has('detail-summary')).toBe(retained)
  if (retained) expect(count()).toBe('5')
  if (mode === 'retained') expect(lists).toBe(0)
  if (mode === 'omitted') expect(lists).toBe(1)
})

it.each([
  'current', 'rotated', 'storage', 'refresh only', '503', 'success', 'detail', 'count', 'summary',
  'left', 'refresh denied', 'detail success', 'other 401', 'offline', 'new login', 'same bearer', 'preflight',
])('handles protected team retry (%s)', async mode => {
  const { w, click, has, handlers, initial, expired, router } = await team(true)
  expect(has('create-open') && has('card-71') && has('card-72')).toBe(true)
  const last = gate()
  const refresh = vi.spyOn(axios, 'post').mockResolvedValue({ data: { data: {
    tokens: { access_token: 'fixture-a2', refresh_token: 'refresh-a2' },
  } } })
  if (mode === 'refresh denied') refresh.mockRejectedValueOnce({ response: { status: 401 } })
  const attempts: string[] = []
  const target = mode.startsWith('detail') || mode === 'count' ? account : mode === 'summary' ? '/user/team-usage/summary' : list
  handlers.set(target, async config => {
    attempts.push(config.headers.Authorization === 'Bearer fixture-a2' ? 'rotated' : 'initial')
    if (config.headers.Authorization === 'Bearer fixture-a') return reject(config, 401)
    await last.wait
    if (mode === 'detail success') return detail(5)
    if (mode === 'offline') throw new Error('offline')
    if (mode === 'other 401') throw { config, response: { status: 401, data: { message: 'unrelated' } } }
    return mode === 'success' ? { items: [card] } : reject(config, mode === '503' ? 503 : 401)
  })
  if (mode === 'preflight') {
    rotateBrowserSession(initial.generation, {
      accessToken: 'header.' + btoa(JSON.stringify({ exp: 1 })) + '.test', refreshToken: 'refresh-a',
    })
  }
  if (mode === 'summary') {
    await w.get('[data-testid="team-refresh-all"]').trigger('click')
    await flushPromises()
  } else await click(mode.startsWith('detail') ? 'card-71' : 'reload')
  const expected = mode === 'preflight' ? ['rotated'] : mode === 'refresh denied' ? ['initial'] : ['initial', 'rotated']
  expect.soft(attempts).toEqual(expected)
  if (mode === 'storage') localStorage.setItem('token', 'fixture-b')
  if (mode === 'refresh only') localStorage.setItem('refresh_token', 'refresh-b')
  if (mode === 'new login') {
    handlers.set(list, () => ({ items: [card] }))
    replaceBrowserSession({ accessToken: 'fixture-a2', refreshToken: 'refresh-a2' })
    await flushPromises()
  }
  if (mode === 'same bearer') rotateBrowserSession(initial.generation, { accessToken: 'fixture-a2', refreshToken: 'refresh-a3' })
  if (mode === 'rotated') rotateBrowserSession(initial.generation, { accessToken: 'fixture-a3', refreshToken: 'refresh-a3' })
  if (mode === 'left') await router.push('/usage/pools')
  const before = readBrowserSession()
  last.release()
  await flushPromises()
  await flushPromises()
  expect(refresh).toHaveBeenCalledTimes(1)
  expect.soft(attempts).toEqual(expected)
  const terminal = ['current', 'detail', 'count', 'summary', 'refresh denied', 'preflight'].includes(mode)
  expect(expired).toHaveBeenCalledTimes(terminal ? 1 : 0)
  if (terminal) {
    expect(readBrowserSession().accessToken).toBeNull()
    expect(readBrowserSession().refreshToken).toBeNull()
    expect(router.currentRoute.value.name).toBe('Login')
    expect(has('card-71') || has('card-72') || has('create-open')).toBe(false)
  } else {
    expect(readBrowserSession()).toEqual(before)
    if (mode === 'detail success') expect(has('detail-summary')).toBe(true)
    if (!['storage', 'refresh only', 'left', 'other 401'].includes(mode)) expect(has('card-71') && has('create-open')).toBe(true)
  }
})

it.each(['granted', 'removed', 'owner changed'])('reconciles an admin recheck against newer member evidence (%s)', async mode => {
  const { w, click, handlers, count, has } = await team(true, true)
  const pending = gate()
  let calls = 0
  handlers.set(account, () => detail(9, [owner]))
  handlers.set(list, async () => {
    if (++calls === 1) {
      await pending.wait
      if (mode === 'owner changed') return { items: [{ ...card, owner_user_id: 2, owner_username: 'bob' }] }
      return { items: mode === 'granted' ? [] : [card] }
    }
    return { items: mode === 'granted' ? [card] : [] }
  })
  await click('card-71')
  expect(calls).toBe(1)
  expect(has('detail-summary')).toBe(false)
  if (mode !== 'owner changed') {
    const close = w.get(by('detail-refresh')).element.nextElementSibling as HTMLButtonElement
    close.click()
    await flushPromises()
    handlers.set(account, () => detail(2))
    await click('reload')
  }
  pending.release()
  await flushPromises()
  expect(has('detail-summary')).toBe(false)
  if (mode === 'owner changed') {
    expect(w.get(by('card-71')).text()).toContain('bob')
    expect(count()).toBe('—')
  } else if (mode === 'granted') expect(count()).toBe('2')
  else expect(has('card-71')).toBe(false)
})

const second = { ...card, id: 72, name: 'Beta' }
const owned = { ...card, owner_user_id: 3, owner_username: 'charlie' }

it.each(['pending admin', 'failed', 'pending user', 'granted', 'known user', 'known admin'])(
  'requires membership during background hydration (%s)', async mode => {
    const identity = gate()
    let reads = 0
    const { has, click, handlers, count } = await team(true, !mode.endsWith('user'), {
      identity: async config => {
        reads++
        if (mode === 'failed') return reject(config, 503)
        if (!mode.startsWith('known')) await identity.wait
      },
    })
    const allowed = ['granted', 'known user', 'known admin'].includes(mode)
    const listPending = gate()
    let calls = 0
    handlers.set(list, async () => {
      if (++calls === 1) await listPending.wait
      return { items: allowed ? [card] : [] }
    })
    handlers.set(account, () => detail(5, mode.startsWith('known') ? [owner, manager] : [owner]))
    await click('reload')
    await click('card-71')
    listPending.release()
    await flushPromises()
    identity.release()
    await flushPromises()
    expect(reads).toBe(1)
    expect(has('card-71')).toBe(allowed)
    expect(has('detail-summary')).toBe(allowed)
    expect(has('create-open')).toBe(true)
    if (allowed) expect(count()).toBe('5')
    if (mode.startsWith('known')) expect(calls).toBe(1)
  })

it.each(['empty', 'partial', 'keep target', 'regrant', 'transient'])(
  'applies the full member recheck across cards (%s)', async mode => {
    const { has, click, handlers, router } = await team(false, true, { cards: [card, second] })
    const items = mode === 'partial' ? [second] : mode === 'keep target' ? [card] : []
    handlers.set(list, config => mode === 'transient' ? reject(config, 503) : { items })
    handlers.set(account, () => detail(5, [owner]))
    await click('card-71')
    await flushPromises()
    expect(has('card-71')).toBe(mode === 'keep target' || mode === 'transient')
    expect(has('card-72')).toBe(mode === 'partial' || mode === 'transient')
    expect(has('detail-summary')).toBe(mode === 'keep target')
    expect(router.currentRoute.value.name).toBe(items.length || mode === 'transient' ? 'UsageTeam' : 'UsagePools')
    if (mode === 'regrant') {
      handlers.set(list, () => ({ items: [second] }))
      await router.push('/usage/team')
      await flushPromises()
      await click('card-72')
      expect(has('reveal-credentials')).toBe(true)
    }
  })

it.each(['transfer', 'confirm', 'retained', 'failed read', 'recovered'])(
  'withdraws former owner controls independently of membership verification (%s)', async mode => {
    const { click, handlers, has, w } = await team(true, true, { cards: [owned] })
    await click('card-71')
    expect(has('transfer')).toBe(true)
    const delayed = gate()
    handlers.set(list, async config => { await delayed.wait; return reject(config, 503) })
    handlers.set(account, config => mode === 'failed read' ? reject(config, 503)
      : mode === 'retained' ? { ...detail(3), ...owned } : detail(3, [owner]))
    await click('detail-refresh')
    const former = w.find(by('transfer'))
    if (mode === 'confirm' && has('remove-manager-1')) await click('remove-manager-1')
    if (mode === 'transfer' && former.exists()) await former.trigger('click')
    delayed.release()
    await flushPromises()
    const retained = mode === 'retained' || mode === 'failed read'
    expect(has('transfer')).toBe(retained)
    expect(has('transfer-submit')).toBe(false)
    expect(document.querySelector('.el-message-box')).toBeNull()
    if (mode === 'recovered') {
      handlers.set(list, () => ({ items: [owned] }))
      handlers.set(account, () => ({ ...detail(4), ...owned }))
      await click('reload')
      await click('card-71')
      expect(has('transfer')).toBe(true)
    }
  })

it.each(['empty', 'manager', 'owner', 'failed 502', 'failed 503'])(
  'invalidates old actions before the member snapshot settles (%s)', async mode => {
    const { w, click, has, router, handlers } = await team(false, true, { cards: [owned] })
    await click('card-71')
    expect(has('transfer') && has('add-manager') && has('sync-relay-name')).toBe(true)
    const pending = gate()
    let calls = 0
    handlers.set(account, () => detail(3, [owner]))
    handlers.set(list, async config => {
      calls++
      await pending.wait
      if (mode.startsWith('failed')) return reject(config, mode.endsWith('502') ? 502 : 503)
      return { items: mode === 'empty' ? [] : [mode === 'owner' ? owned : card] }
    })
    const stale = w.get(by('transfer')).element as HTMLButtonElement
    await click('detail-refresh')
    expect.soft(has('transfer') || has('add-manager') || has('sync-relay-name')).toBe(false)
    expect.soft(w.get(by('card-71')).text()).toContain('alice')
    stale.click()
    await flushPromises()
    expect.soft(has('transfer-submit')).toBe(false)
    pending.release()
    await flushPromises()
    await flushPromises()
    expect(calls).toBe(1)
    expect(has('transfer-submit') || has('transfer')).toBe(false)
    expect(has('card-71')).toBe(mode !== 'empty')
    expect(router.currentRoute.value.name).toBe(mode === 'empty' ? 'UsagePools' : 'UsageTeam')
    if (mode === 'manager' || mode === 'owner') {
      handlers.set(account, () => mode === 'owner' ? { ...detail(4), ...owned } : detail(4))
      await click('card-71')
      expect(has('transfer')).toBe(mode === 'owner')
      expect(has('reveal-credentials')).toBe(true)
    }
  })

it.each(['pending', 'me 500', 'me 503', 'confirmed', 'member'])(
  'resolves an admin member snapshot without waiting for the layout (%s)', async mode => {
    const me = gate()
    const { has, handlers, click, router, count } = await team(false, true, {
      identity: async config => {
        if (mode !== 'confirmed') await me.wait
        if (mode.startsWith('me')) return reject(config, mode === 'me 500' ? 500 : 503)
      },
    })
    handlers.set(account, () => detail(9, [owner]))
    handlers.set(list, () => ({ items: mode === 'member' ? [card] : [] }))
    await click('card-71')
    me.release()
    await flushPromises()
    await flushPromises()
    expect(has('card-71')).toBe(mode === 'member')
    expect(has('detail-summary')).toBe(mode === 'member')
    expect(count()).toBe(mode === 'member' ? '9' : undefined)
    expect(router.currentRoute.value.name).toBe(mode === 'member' ? 'UsageTeam' : 'UsagePools')
  })

it.each(['share', 'revoke', 'fresh grant', 'fresh denial', 'replacement'])(
  'orders the whole member snapshot across two pending counts (%s)', async mode => {
    const { w, handlers, click, has } = await team(true, true, { cards: [card, second] })
    let lists = 0
    const pending = gate()
    handlers.set(list, async () => {
      if (++lists === 1) return { items: [card, second] }
      if (lists === 2) {
        await pending.wait
        return { items: mode === 'share' || mode === 'fresh denial' ? [card, second] : [] }
      }
      return { items: mode === 'fresh grant' ? [second] : [] }
    })
    handlers.set(account, () => detail(4, [owner]))
    handlers.set(list + '/72', () => ({ ...detail(8, [owner]), ...second }))
    await click('reload')
    expect.soft(lists).toBe(2)
    if (mode === 'replacement') localStorage.setItem('token', 'fixture-b')
    if (mode.startsWith('fresh')) {
      handlers.set(list + '/72', () => ({ ...detail(2), ...second }))
      await click('reload')
    }
    pending.release()
    await flushPromises()
    expect(has('card-71')).toBe(mode === 'share')
    expect(has('card-72')).toBe(mode === 'share' || mode === 'fresh grant')
    if (mode === 'share') expect(w.get(by('card-71') + ' dd').text()).toBe('4')
    if (has('card-72')) expect(w.get(by('card-72') + ' dd').text()).toBe(mode === 'share' ? '8' : '2')
  })

it.each(['transfer', 'confirmation'])('cancels an open owner action before the member snapshot returns (%s)', async mode => {
  const { click, handlers, has } = await team(false, true, { cards: [owned] })
  await click('card-71')
  const change = gate(), verify = gate()
  handlers.set(account, async () => { await change.wait; return detail(2, [owner]) })
  handlers.set(list, async config => { await verify.wait; return reject(config, 502) })
  const writes = vi.fn()
  handlers.set(account + '/managers/1', writes)
  handlers.set(account + '/transfer', writes)
  await click('detail-refresh')
  await click(mode === 'transfer' ? 'transfer' : 'remove-manager-1')
  const confirm = document.querySelector<HTMLButtonElement>('.el-message-box__btns .el-button--primary')
  if (mode === 'confirmation') expect(confirm).toBeTruthy()
  else expect(has('transfer-submit')).toBe(true)
  change.release()
  await flushPromises()
  expect.soft(has('transfer-submit')).toBe(false)
  expect.soft(document.querySelector('.el-message-box')).toBeNull()
  confirm?.click()
  verify.release()
  await flushPromises()
  expect(writes).not.toHaveBeenCalled()
  expect(has('transfer') || has('add-manager')).toBe(false)
})

it.each(['create', 'detail', 'replacement', 'older list'])('preserves newer facts around a pending member snapshot (%s)', async mode => {
  const { w, handlers, click, has } = await team(true, true, { cards: [card, second] })
  const earlier = gate(), verify = gate()
  const extra = { ...card, id: 99, name: 'Gamma', department_external_id: 'dept-new', owner_user_id: 3, owner_username: 'charlie' }
  let requests = 0
  handlers.set(list, async config => {
    if (config.method === 'post') return extra
    if (++requests === 1 && mode === 'older list') {
      await earlier.wait
      return { items: [card, second, extra] }
    }
    await verify.wait
    return { items: [] }
  })
  if (mode === 'older list') await click('reload')
  handlers.set(account, () => detail(9, [owner]))
  await click('card-71')
  const close = w.get(by('detail-refresh')).element.nextElementSibling as HTMLButtonElement
  close.click()
  await flushPromises()
  if (mode === 'detail') await click('card-72')
  if (mode === 'create') {
    handlers.set(list + '/99', () => ({ ...detail(2), ...extra }))
    await click('create-open')
    await click('create-submit')
    expect(has('card-99')).toBe(true)
  }
  if (mode === 'replacement') replaceBrowserSession({ accessToken: 'fixture-b', refreshToken: null })
  verify.release()
  await flushPromises()
  earlier.release()
  await flushPromises()
  expect(has('card-71')).toBe(false)
  expect(has('card-72')).toBe(mode === 'detail')
  expect(has('card-99')).toBe(mode === 'create')
  expect(has('transfer')).toBe(mode === 'create')
})

it.each([
  'removed', 'already admin', 'renewed earlier', 'reentry', 'retained', 'confirmed', 'owner',
  'ordinary', 'pending profile', 'late profile', 'offline', 'offline removed',
])(
  'checks membership after same-user renewal (%s)', async mode => {
    const profile = gate()
    const { click, handlers, has, router, count, expired } = await team(false, mode === 'already admin', {
      cards: mode === 'owner' ? [owned] : [card],
      identity: async () => { if (mode.endsWith('profile')) await profile.wait },
    })
    const renewed = { id: 3, username: 'charlie', role: mode === 'ordinary' ? 'user' : 'admin' }
    const refresh = vi.spyOn(axios, 'post').mockResolvedValue({ data: { data: {
      tokens: { access_token: 'fixture-a2', refresh_token: 'refresh-a2' }, user: renewed,
    } } })
    let lists = 0, details = 0
    const earlier = mode === 'renewed earlier' || mode === 'reentry'
    const offline = mode.startsWith('offline')
    const positive = ['confirmed', 'ordinary', 'owner'].includes(mode)
    handlers.set(list, config => {
      if (earlier && config.headers.Authorization === 'Bearer fixture-a') return reject(config, 401)
      lists++
      if (offline && lists === 1) throw new Error('offline')
      const visible = mode === 'retained' || mode === 'offline' || (earlier && lists === 1)
        || (mode === 'reentry' && lists === 2)
      return { items: visible ? [card] : [] }
    })
    if (earlier) await click('reload')
    if (mode === 'reentry') {
      await router.push('/usage/pools')
      await router.push('/usage/team')
      await vi.dynamicImportSettled()
      await flushPromises()
    }
    const before = lists
    handlers.set(account, async config => {
      details++
      if (config.headers.Authorization === 'Bearer fixture-a') return reject(config, 401)
      if (mode === 'late profile') {
        profile.release()
        await flushPromises()
      }
      if (mode === 'owner') return { ...detail(4, [{ ...manager, role: 'owner' }]), ...owned }
      return detail(4, positive ? [owner, manager] : [owner])
    })
    await click('card-71')
    profile.release()
    await flushPromises()
    if (offline) {
      expect(has('card-71')).toBe(true)
      expect(has('detail-error')).toBe(true)
      expect(has('reveal-credentials')).toBe(false)
      await click('detail-refresh')
    }
    const retained = positive || mode === 'retained' || mode === 'offline'
    expect(refresh).toHaveBeenCalledTimes(1)
    expect(expired).not.toHaveBeenCalled()
    expect(readBrowserSession().accessToken).toBe('fixture-a2')
    expect(details).toBe(earlier ? 1 : offline ? 3 : 2)
    expect(lists - before).toBe(positive ? 0 : offline ? 2 : 1)
    expect(router.currentRoute.value.name).toBe(retained ? 'UsageTeam' : 'UsagePools')
    expect(has('card-71')).toBe(retained)
    expect(has('reveal-credentials')).toBe(retained)
    expect(has('login-as-71')).toBe(retained)
    expect(has('transfer')).toBe(mode === 'owner')
    if (retained) expect(count()).toBe('4')
  })

it.each(['empty', 'listed', 'retry', 'pending empty', 'pending listed', 'pending retry', 'changed owner'])(
  'verifies ordinary member details without a matching manager (%s)', async mode => {
    const { w, click, handlers, has, count, router } = await team(false, false, {
      cards: mode === 'changed owner' ? [owned] : [card],
    })
    const pending = mode.startsWith('pending')
    const empty = mode.endsWith('empty')
    const retry = mode.endsWith('retry')
    const earlier = gate(), latest = gate()
    let lists = 0
    let details = 0
    const changed = { ...card, owner_user_id: 2, owner_username: 'bob' }
    handlers.set(list, async config => {
      lists++
      if (pending && lists === 1) {
        await earlier.wait
        return { items: empty ? [card] : [] }
      }
      if (mode === 'changed owner') await latest.wait
      if (retry && lists === (pending ? 2 : 1)) return reject(config, 502)
      return { items: empty ? [] : [mode === 'changed owner' ? changed : card] }
    })
    handlers.set(account, () => {
      details++
      return detail(3, [owner])
    })
    if (pending) await click('reload')
    await click('card-71')
    expect(lists).toBe(pending ? 2 : 1)
    if (mode === 'changed owner') {
      expect(w.get(by('card-71')).text()).toContain('alice')
      expect(has('transfer')).toBe(false)
      latest.release()
    }
    if (empty) expect(has('card-71')).toBe(false)
    if (retry) {
      expect(count()).toBe('7')
      expect(has('detail-error')).toBe(true)
      expect(has('reveal-credentials')).toBe(false)
      await click('detail-refresh')
    }
    earlier.release()
    await flushPromises()
    await flushPromises()
    expect(lists).toBe(1 + Number(pending) + Number(retry))
    expect(details).toBe(retry ? 2 : 1)
    expect(router.currentRoute.value.name).toBe(empty ? 'UsagePools' : 'UsageTeam')
    expect(has('card-71')).toBe(!empty)
    expect(has('login-as-71')).toBe(!empty)
    expect(has('transfer')).toBe(false)
    expect(has('detail-summary')).toBe(!empty && mode !== 'changed owner')
    if (mode === 'changed owner') {
      expect(w.get(by('card-71')).text()).toContain('bob')
      expect(count()).toBe('—')
      handlers.set(account, () => ({ ...detail(4, [{ ...owner, user_id: 2, username: 'bob' }, manager]), ...changed }))
      await click('card-71')
      expect(has('reveal-credentials')).toBe(true)
      expect(has('transfer')).toBe(false)
      expect(count()).toBe('4')
      expect(lists).toBe(1)
    } else if (!empty) {
      expect(count()).toBe('3')
      expect(has('reveal-credentials')).toBe(true)
    }
  })

it.each([true, false])('shares one complete verification across ordinary member counts (empty %s)', async empty => {
  const { w, click, handlers, has, count, router } = await team(false, false, { cards: [card, second] })
  let lists = 0
  const check = gate()
  handlers.set(list, async () => {
    if (++lists === 1) return { items: [card, second] }
    await check.wait
    return { items: empty ? [] : [card, second] }
  })
  handlers.set(account, () => detail(2, [owner]))
  handlers.set(list + '/72', () => ({ ...detail(5, [owner]), ...second }))
  await click('reload')
  expect(lists).toBe(2)
  check.release()
  await flushPromises()
  await flushPromises()
  expect(lists).toBe(2)
  expect(has('card-71')).toBe(!empty)
  expect(has('card-72')).toBe(!empty)
  expect(router.currentRoute.value.name).toBe(empty ? 'UsagePools' : 'UsageTeam')
  if (!empty) {
    expect(count()).toBe('2')
    expect(w.get(by('card-72') + ' dd').text()).toBe('5')
  }
})

it.each([
  'success', 'unconfirmed', 'failed', 'new list', 'new detail', 'new page', 'switched', 'logout',
  'failure while open', 'success while open', 'pending grant', 'pending failure',
  'return during refresh', 'return after manager', 'return with verification',
  'return opened', 'return list', 'return count', 'return twice', 'return dialog', 'return conflict', 'return error',
])(
  'settles a submitted transfer when a slower detail closes its dialog (%s)', async mode => {
    const { w, click, handlers, has, count, router } = await team(false, true, { cards: [owned] })
    const slow = gate(), receipt = gate(), verification = gate()
    const success = vi.spyOn(ElMessage, 'success')
    const sent: unknown[] = []
    let lists = 0
    await click('card-71')
    handlers.set(account, async () => {
      await slow.wait
      if (mode === 'failure while open') return { ...detail(7), ...owned }
      if (mode === 'return after manager') return detail(2)
      return detail(2, [owner])
    })
    handlers.set(list, async config => {
      lists++
      if (mode === 'return with verification') return { items: [owned] }
      if (mode.startsWith('pending')) await verification.wait
      return mode === 'new list' || mode === 'pending grant' ? { items: [card] } : reject(config, 503)
    })
    handlers.set(account + '/user-options', () => ({ items: [{ id: 1, username: 'alice', email: 'alice@example.com' }] }))
    handlers.set(account + '/transfer', async config => {
      sent.push([config.method, JSON.parse(config.data)])
      await receipt.wait
      if (mode === 'return conflict') {
        throw Object.assign(new Error('conflict'), { config, response: {
          status: 409, data: { message: 'account ownership changed, reload and retry' },
        } })
      }
      if (mode === 'failed' || mode === 'failure while open' || mode === 'return error') return reject(config, 503)
      return { transferred: mode !== 'unconfirmed' }
    })
    await click('detail-refresh')
    expect(w.get(by('detail-refresh')).classes()).toContain('is-loading')
    expect((w.get(by('transfer')).element as HTMLButtonElement).disabled).toBe(false)
    await click('transfer')
    const input = w.get(by('transfer-owner') + ' input')
    await input.trigger('focus')
    await input.setValue('alice')
    await vi.waitFor(() => expect(w.find('[data-testid="user-option-1"]').exists()).toBe(true))
    await w.get('[data-testid="user-option-1"]').trigger('mousedown')
    await w.get(by('transfer-confirm-input')).setValue('Alpha')
    await click('transfer-submit')
    expect(sent).toEqual([['post', { new_owner_user_id: 1 }]])
    if (mode === 'success while open') {
      receipt.release()
      await flushPromises()
      await flushPromises()
      slow.release()
      await flushPromises()
      expect(success).toHaveBeenCalledTimes(1)
      success.mock.results[0]?.value.close()
      expect(lists).toBe(1)
      expect(has('card-71')).toBe(false)
      expect(router.currentRoute.value.name).toBe('UsagePools')
      return
    }
    if (mode === 'failure while open') {
      receipt.release()
      await flushPromises()
      expect(has('transfer-error')).toBe(true)
      expect(has('card-71')).toBe(true)
      expect(lists).toBe(0)
      expect(success).not.toHaveBeenCalled()
      slow.release()
      await flushPromises()
      return
    }
    slow.release()
    await flushPromises()
    expect(lists).toBe(mode === 'return after manager' ? 0 : 1)
    expect(has('transfer-submit') || has('detail-summary')).toBe(false)
    expect(w.get(by('card-71')).text()).toContain(mode === 'return with verification' ? 'charlie' : 'alice')
    if (mode.startsWith('return ')) {
      const withDetail = mode !== 'return list' && mode !== 'return count'
      const restored = { ...detail(6, [{ ...manager, role: 'owner' }]), ...owned }
      handlers.set(account, config => mode === 'return list' ? reject(config, 503) : restored)
      if (mode === 'return during refresh') {
        handlers.set(list, async () => { await verification.wait; return { items: [owned] } })
        await click('reload')
        receipt.release()
        await flushPromises()
        expect(has('card-71')).toBe(false)
        verification.release()
        await flushPromises()
      } else if (mode !== 'return with verification') {
        handlers.set(list, () => ({ items: [owned] }))
        await click('reload')
      }
      if (mode === 'return twice') {
        handlers.set(list, () => ({ items: [card] }))
        handlers.set(account, () => detail(3))
        await click('reload')
        expect(w.get(by('card-71')).text()).toContain('alice')
        handlers.set(list, () => ({ items: [owned] }))
        handlers.set(account, () => restored)
        await click('reload')
      }
      expect(w.get(by('card-71')).text()).toContain('charlie')
      if (withDetail) {
        await click('card-71')
        expect(has('transfer')).toBe(true)
      }
      if (mode === 'return dialog') {
        await click('transfer')
        await w.get(by('transfer-confirm-input')).setValue('Al')
      }
      const requests = vi.fn()
      client.defaults.adapter = requests
      receipt.release()
      await flushPromises()
      await flushPromises()
      expect(requests).not.toHaveBeenCalled()
      expect(sent).toHaveLength(1)
      expect(success).not.toHaveBeenCalled()
      expect(has('transfer-error')).toBe(false)
      expect(has('card-71') && has('login-as-71')).toBe(true)
      expect(w.get(by('card-71')).text()).toContain('charlie')
      if (mode !== 'return list') expect(count()).toBe('6')
      expect(has('detail-summary')).toBe(withDetail)
      expect(has('transfer')).toBe(withDetail)
      expect(has('transfer-submit')).toBe(mode === 'return dialog')
      if (mode === 'return dialog') {
        expect((w.get(by('transfer-confirm-input')).element as HTMLInputElement).value).toBe('Al')
      }
      expect(router.currentRoute.value.name).toBe('UsageTeam')
      return
    }
    if (mode === 'new detail' || mode === 'new page' || mode === 'switched') {
      handlers.set(account, () => detail(5))
      handlers.set(list, () => ({ items: [card] }))
      if (mode === 'new page') {
        await router.push('/usage/pools')
        await router.push('/usage/team')
        await vi.dynamicImportSettled()
      }
      if (mode === 'switched') replaceBrowserSession({ accessToken: 'fixture-b', refreshToken: null })
      await flushPromises()
      await click('card-71')
      expect(count()).toBe('5')
    }
    if (mode === 'logout') clearBrowserSession()
    await flushPromises()
    const requests = vi.fn()
    client.defaults.adapter = requests
    receipt.release()
    await flushPromises()
    await flushPromises()
    if (mode.startsWith('pending')) {
      expect(has('card-71') || has('login-as-71')).toBe(false)
      verification.release()
      await flushPromises()
      await flushPromises()
    }
    expect(sent).toHaveLength(1)
    expect(success).not.toHaveBeenCalled()
    expect(requests).not.toHaveBeenCalled()
    expect(has('transfer-submit')).toBe(false)
    const retained = !['success', 'logout', 'pending failure'].includes(mode)
    expect(has('card-71')).toBe(retained)
    expect(has('login-as-71')).toBe(retained)
    expect(has('detail-summary')).toBe(['new detail', 'new page', 'switched'].includes(mode))
    if (mode !== 'logout') expect(router.currentRoute.value.name).toBe(retained ? 'UsageTeam' : 'UsagePools')
  })

it.each([
  'count first', 'receipt first', 'new manager', 'late new manager', 'fresh list',
  'conflict', 'conflict first', 'conflict manager', 'conflict unavailable', 'other conflict', 'temporary',
  'conflict late list', 'wrong status', 'same owner',
])('orders a submitted transfer against counts from an earlier list (%s)', async mode => {
  const { w, click, handlers, has, router, count } = await team(false, true, { cards: [owned] })
  const listReply = gate(), countReply = gate(), receipt = gate(), check = gate()
  const success = vi.spyOn(ElMessage, 'success')
  const conflict = mode.startsWith('conflict')
  const retryable = ['other conflict', 'temporary', 'wrong status'].includes(mode)
  const lateList = mode === 'conflict late list'
  const self = mode === 'same owner'
  const grant = mode.endsWith('new manager')
  let lists = 0, counts = 0, writes = 0
  handlers.set(list, async config => {
    if (++lists === 1) {
      await listReply.wait
      return { items: [owned] }
    }
    if (mode === 'fresh list') return { items: [card] }
    if (conflict) return { items: [] }
    return reject(config, 503)
  })
  await click('reload')
  expect(w.get(by('reload')).classes()).toContain('is-loading')
  await click('card-71')
  handlers.set(account, async config => {
    counts++
    if (lateList) return reject(config, 503)
    if (counts === 1) {
      await countReply.wait
      return grant ? detail(4) : { ...detail(9, [{ ...manager, role: 'owner' }]), ...owned }
    }
    await check.wait
    if (mode === 'conflict unavailable') return reject(config, 503)
    return detail(5, mode === 'conflict manager' || mode === 'fresh list' ? [owner, manager] : [owner])
  })
  const target = self ? { id: 3, username: 'charlie' } : { id: 1, username: 'alice' }
  handlers.set(account + '/user-options', () => ({ items: [target] }))
  handlers.set(account + '/transfer', async config => {
    expect(JSON.parse(config.data)).toEqual({ new_owner_user_id: target.id })
    writes++
    await receipt.wait
    if (mode === 'temporary') return reject(config, 503)
    if (conflict || retryable) {
      const status = mode === 'wrong status' ? 503 : 409
      const message = conflict || mode === 'wrong status' ? 'account ownership changed, reload and retry' : 'team account is not active'
      throw Object.assign(new Error('conflict'), { config, response: { status, data: { message } } })
    }
    return { transferred: true }
  })
  await click('transfer')
  const input = w.get(by('transfer-owner') + ' input')
  await input.trigger('focus')
  await input.setValue(target.username)
  const option = '[data-testid="user-option-' + target.id + '"]'
  await vi.waitFor(() => expect(w.find(option).exists()).toBe(true))
  await w.get(option).trigger('mousedown')
  await w.get(by('transfer-confirm-input')).setValue('Alpha')
  await click('transfer-submit')
  expect(writes).toBe(1)
  if (lateList) {
    receipt.release()
    await flushPromises()
    expect(has('transfer-submit') || has('transfer')).toBe(false)
    expect(counts).toBe(1)
    listReply.release()
    await flushPromises()
    expect(counts).toBe(1)
    expect(has('card-71')).toBe(true)
    expect(success).not.toHaveBeenCalled()
    return
  }
  listReply.release()
  await flushPromises()
  expect(counts).toBe(1)
  const earlyReceipt = mode === 'receipt first' || mode === 'late new manager' || mode === 'conflict first'
  if (earlyReceipt) receipt.release()
  else countReply.release()
  await flushPromises()
  if (mode === 'receipt first') expect(has('card-71')).toBe(false)
  if (mode === 'new manager') expect(has('transfer-submit')).toBe(false)
  receipt.release()
  countReply.release()
  await flushPromises()
  if (conflict) {
    expect(has('transfer-submit') || has('transfer')).toBe(false)
    expect(has('card-71')).toBe(true)
    expect(counts).toBe(2)
  }
  check.release()
  await flushPromises()
  await flushPromises()
  const retained = self || grant || retryable || ['fresh list', 'conflict manager', 'conflict unavailable'].includes(mode)
  const notified = !conflict && !retryable && mode !== 'new manager'
  expect(success).toHaveBeenCalledTimes(notified ? 1 : 0)
  success.mock.results[0]?.value.close()
  expect(writes).toBe(1)
  expect(lists).toBe(notified || mode === 'conflict' || mode === 'conflict first' ? 2 : 1)
  if (self) {
    // Self-transfer retains the card and Element Plus hides its mounted dialog.
    expect(w.get(by('transfer-submit')).isVisible()).toBe(false)
  } else expect(has('transfer-submit')).toBe(retryable)
  if (retryable) {
    expect(has('transfer-error')).toBe(true)
    expect((w.get(by('transfer-submit')).element as HTMLButtonElement).disabled).toBe(false)
  }
  expect(has('card-71')).toBe(retained)
  expect(has('login-as-71')).toBe(retained)
  expect(router.currentRoute.value.name).toBe(retained ? 'UsageTeam' : 'UsagePools')
  if (grant || mode === 'fresh list' || mode === 'conflict manager') {
    expect(w.get(by('card-71')).text()).toContain('alice')
    expect(count()).toBe(grant ? '4' : '5')
  }
})

it.each(['pending', 'failed', 'late list', 'late count start', 'empty', 'receipt first', 'manager', 'returned'])(
  'keeps the observed owner across earlier list snapshots (%s)', async mode => {
    const { w, click, handlers, has, count, router } = await team(false, true, { cards: [owned] })
    const listReply = gate(), changed = gate(), snapshot = gate(), verification = gate(), receipt = gate()
    const success = vi.spyOn(ElMessage, 'success')
    let lists = 0, reads = 0, writes = 0
    handlers.set(list, async config => {
      if (++lists === 1) {
        await listReply.wait
        return { items: [owned] }
      }
      await verification.wait
      if (mode === 'empty') return { items: [] }
      if (mode === 'manager') return { items: [card] }
      if (mode === 'returned') return { items: [owned] }
      return reject(config, 503)
    })
    await click('reload')
    await click('card-71')
    handlers.set(account, async () => {
      if (++reads === 1) {
        await changed.wait
        return detail(4, [owner])
      }
      const prior = { ...detail(1, [{ ...manager, role: 'owner' }]), ...owned }
      await snapshot.wait
      return prior
    })
    await click('detail-refresh')
    if (mode !== 'late list' && mode !== 'late count start') {
      listReply.release()
      await flushPromises()
      expect(reads).toBe(2)
    }
    handlers.set(account + '/user-options', () => ({ items: [{ id: 1, username: 'alice' }] }))
    handlers.set(account + '/transfer', async config => {
      expect(JSON.parse(config.data)).toEqual({ new_owner_user_id: 1 })
      writes++
      await receipt.wait
      return { transferred: true }
    })
    await click('transfer')
    const input = w.get(by('transfer-owner') + ' input')
    await input.trigger('focus')
    await input.setValue('alice')
    await vi.waitFor(() => expect(w.find('[data-testid="user-option-1"]').exists()).toBe(true))
    await w.get('[data-testid="user-option-1"]').trigger('mousedown')
    await w.get(by('transfer-confirm-input')).setValue('Alpha')
    await click('transfer-submit')
    expect(writes).toBe(1)
    if (mode === 'late count start') {
      listReply.release()
      await flushPromises()
      expect(reads).toBe(2)
    }
    changed.release()
    await flushPromises()
    expect(lists).toBe(2)
    expect(has('detail-summary') || has('transfer-submit')).toBe(false)
    expect(w.get(by('card-71')).text()).toContain('alice')
    expect(count()).toBe('—')
    if (mode === 'receipt first') receipt.release()
    if (mode === 'failed' || mode === 'empty') verification.release()
    await flushPromises()
    listReply.release()
    snapshot.release()
    await flushPromises()
    expect(reads).toBe(mode === 'late list' ? 1 : 2)
    if (mode === 'empty' || mode === 'receipt first') {
      expect(has('card-71')).toBe(false)
    } else {
      expect(w.get(by('card-71')).text()).toContain('alice')
      expect(count()).toBe('—')
    }
    verification.release()
    await flushPromises()
    receipt.release()
    await flushPromises()
    await flushPromises()
    const retained = mode === 'manager' || mode === 'returned'
    expect(has('card-71')).toBe(retained)
    expect(has('login-as-71')).toBe(retained)
    if (retained) {
      expect(w.get(by('card-71')).text()).toContain(mode === 'manager' ? 'alice' : 'charlie')
      expect(count()).toBe(mode === 'manager' ? '4' : '—')
    }
    expect(router.currentRoute.value.name).toBe(retained ? 'UsageTeam' : 'UsagePools')
    expect(writes).toBe(1)
    expect(lists).toBe(2)
    expect(success).not.toHaveBeenCalled()
  })

it.each([
  // Scenario, final owner, final count. Only a new read can confirm a return.
  ['same count', 'bob', '1'],
  ['different count', 'bob', '2'],
  ['admin', 'bob', '2'],
  ['representative', 'bob', '2'],
  ['late list', 'bob', '2'],
  ['fresh list', 'alice', '3'],
  ['fresh detail', 'alice', '3'],
  ['count first', 'alice', '1'],
  ['same owner', 'alice', '1'],
  ['updated count', 'bob', '5'],
  ['two changes', 'dana', '4'],
  ['two changes with recheck', 'dana', '4'],
  ['lookup failed', 'bob', '—'],
  ['revoked', '', ''],
])('orders manager card snapshots across ownership changes (%s)', async (mode, finalOwner, finalCount) => {
  const { w, click, handlers, count, has, router } = await team(mode === 'representative', mode === 'admin', { cards: [card] })
  const next = { ...card, owner_user_id: 2, owner_username: 'bob' }
  const third = { ...card, owner_user_id: 4, owner_username: 'dana' }
  const snapshot = (item: typeof card, n: number, member = true) => {
    const principal = { ...owner, user_id: item.owner_user_id, username: item.owner_username }
    return { ...detail(n, member ? [principal, manager] : [principal]), ...item }
  }
  const earlier = gate(), refresh = gate(), delayed = gate(), secondChange = gate()
  const twice = mode.startsWith('two changes')
  const unverified = mode === 'lookup failed' || mode === 'two changes with recheck'
  let lists = 0, reads = 0
  handlers.set(list, async config => {
    if (++lists === 1) {
      await earlier.wait
      return { items: [card] }
    }
    return reject(config, 503)
  })
  await click('reload')
  await click('card-71')
  expect(has('transfer')).toBe(false)
  handlers.set(account, async config => {
    const index = ++reads
    if (index === 1) {
      await refresh.wait
      return snapshot(mode === 'same owner' ? card : next, mode === 'same count' ? 1 : 2, !unverified)
    }
    if (twice && index === 2) {
      await secondChange.wait
      return snapshot(third, 4)
    }
    await delayed.wait
    if (mode === 'revoked') return reject(config, 403)
    if (mode === 'updated count') return snapshot(next, 5)
    return snapshot(mode === 'two changes with recheck' ? next : card, 1)
  })
  await click('detail-refresh')
  if (twice) {
    const close = w.get(by('detail-refresh')).element.nextElementSibling as HTMLButtonElement
    close.click()
    await flushPromises()
    await click('card-71')
  }
  if (mode !== 'late list') {
    earlier.release()
    await flushPromises()
    expect(reads).toBe(twice ? 3 : 2)
  }
  if (mode === 'count first') {
    delayed.release()
    await flushPromises()
    expect(count()).toBe('1')
  }
  refresh.release()
  await flushPromises()
  const unchanged = mode === 'same owner' || mode === 'count first'
  expect(w.get(by('card-71')).text()).toContain(unchanged ? 'alice' : 'bob')
  expect(count()).toBe(unverified ? '—' : mode === 'same count' || mode === 'count first' ? '1' : '2')
  if (twice) {
    secondChange.release()
    await flushPromises()
    expect(w.get(by('card-71')).text()).toContain('dana')
    expect(count()).toBe('4')
  }
  const returned = mode === 'fresh list' || mode === 'fresh detail'
  if (returned) {
    handlers.set(list, () => ({ items: [card] }))
    handlers.set(account, () => snapshot(card, 3))
    await click(mode === 'fresh list' ? 'reload' : 'card-71')
    expect(count()).toBe('3')
  }
  earlier.release()
  delayed.release()
  await flushPromises()
  await flushPromises()
  expect(reads).toBe(mode === 'late list' ? 1 : twice ? 3 : 2)
  expect(lists).toBe(unverified ? 2 : 1)
  expect(has('transfer')).toBe(false)
  if (mode === 'revoked') {
    expect(has('card-71') || has('login-as-71')).toBe(false)
    expect(router.currentRoute.value.name).toBe('UsagePools')
    return
  }
  expect(router.currentRoute.value.name).toBe('UsageTeam')
  expect(w.get(by('card-71')).text()).toContain(finalOwner)
  expect(count()).toBe(finalCount)
})

it.each(['waiting', 'manager picker', 'prior first', 'new first', 'late list', 'restored', 'removed', 'temporary', 'other denial'])(
  'honors an owner-only picker response across earlier reads (%s)', async mode => {
    const { w, handlers, click, count, has, router } = await team(false, false, { cards: [owned] })
    const delayedList = gate(), picker = gate(), prior = gate(), latest = gate()
    const ownerDetail = { ...detail(1, [{ ...manager, role: 'owner' }]), ...owned }
    const lateList = mode === 'late list'
    const unchanged = mode === 'temporary' || mode === 'other denial'
    let searching = false, answered = false, oldReads = 0, newReads = 0
    handlers.set(list, async () => { await delayedList.wait; return { items: [owned] } })
    handlers.set(account, async config => {
      if (!searching) return ownerDetail
      if (!answered) {
        oldReads++
        await prior.wait
        return ownerDetail
      }
      newReads++
      await latest.wait
      if (mode === 'removed') return reject(config, 403)
      return mode === 'restored' ? ownerDetail : detail(2)
    })
    handlers.set(account + '/user-options', async config => {
      searching = true
      await picker.wait
      answered = true
      const status = mode === 'temporary' ? 503 : 403
      const message = mode === 'other denial' ? 'unavailable' : 'only the account owner can do this'
      throw Object.assign(new Error(message), { config, response: { status, data: { message } } })
    })
    await click('reload')
    await click('card-71')
    const adding = mode === 'manager picker'
    if (!adding) await click('transfer')
    const input = w.get(by(adding ? 'manager-user-id' : 'transfer-owner') + ' input')
    await input.trigger('focus')
    await input.setValue('alice')
    await vi.waitFor(() => expect(searching).toBe(true))
    if (!lateList) {
      delayedList.release()
      await flushPromises()
      expect(oldReads).toBe(1)
    }
    if (mode === 'prior first') {
      prior.release()
      await flushPromises()
      expect(count()).toBe('1')
    }
    picker.release()
    await flushPromises()
    if (unchanged) {
      prior.release()
      await flushPromises()
      expect(has('transfer-submit') && has('add-manager')).toBe(true)
      expect(newReads).toBe(0)
      expect(count()).toBe('1')
      return
    }
    expect(has('transfer-submit') || has('detail-summary')).toBe(false)
    expect(newReads).toBe(1)
    expect(count()).toBe('—')
    delayedList.release()
    await flushPromises()
    expect(newReads).toBe(1)
    await click('card-71')
    expect(newReads).toBe(2)
    if (mode === 'new first') latest.release()
    prior.release()
    await flushPromises()
    expect(has('transfer') || has('add-manager')).toBe(false)
    expect(has('detail-summary')).toBe(false)
    expect(has('detail-dialog')).toBe(mode !== 'new first')
    expect(w.findAll(by('card-71') + ' dd')[1]!.text()).toBe(mode === 'new first' ? 'alice' : '—')
    expect(count()).toBe(mode === 'new first' ? '2' : '—')
    latest.release()
    await flushPromises()
    const removed = mode === 'removed'
    expect(has('card-71')).toBe(!removed)
    expect(router.currentRoute.value.name).toBe(removed ? 'UsagePools' : 'UsageTeam')
    expect(has('transfer')).toBe(mode === 'restored')
    expect(has('add-manager')).toBe(mode === 'restored')
    if (!removed) expect(count()).toBe(mode === 'restored' ? '1' : '2')
  })

it.each(['failed', 'empty', 'manager', 'return', 'unchanged'])(
  'records the initial owner when creating the first card (%s)', async mode => {
    const { w, handlers, click, has, count } = await team(true, true, { cards: [] })
    const first = gate(), earlier = gate()
    const success = vi.spyOn(ElMessage, 'success')
    let writes = 0, lists = 0, reads = 0
    handlers.set(list, async config => {
      if (config.method === 'post') {
        writes++
        return owned
      }
      if (++lists === 1) {
        await earlier.wait
        return { items: [owned] }
      }
      if (mode === 'empty') return { items: [] }
      if (mode === 'manager') return { items: [card] }
      return reject(config, 503)
    })
    const ownerDetail = { ...detail(3, [{ ...manager, role: 'owner' }]), ...owned }
    handlers.set(account, async config => {
      if (++reads > 1) return mode === 'unchanged' ? ownerDetail : reject(config, 503)
      await first.wait
      return mode === 'unchanged' ? ownerDetail : detail(2, [owner])
    })
    await click('create-open')
    await click('create-submit')
    expect(reads).toBe(1)
    expect(w.get(by('card-71')).text()).toContain('charlie')
    const close = w.get(by('detail-refresh')).element.nextElementSibling as HTMLButtonElement
    close.click()
    await flushPromises()
    await click('reload')
    expect(lists).toBe(1)
    first.release()
    await flushPromises()
    expect(lists).toBe(mode === 'unchanged' ? 1 : 2)
    const check = () => {
      expect(has('detail-summary')).toBe(false)
      expect(has('card-71')).toBe(mode !== 'empty')
      if (mode === 'empty') return
      expect(w.get(by('card-71')).text()).toContain(mode === 'unchanged' ? 'charlie' : 'alice')
      expect(count()).toBe(mode === 'unchanged' ? '3' : mode === 'manager' ? '2' : '—')
    }
    check()
    earlier.release()
    await flushPromises()
    check()
    expect(reads).toBe(mode === 'unchanged' ? 2 : 1)
    if (mode === 'return') {
      handlers.set(list, () => ({ items: [owned] }))
      handlers.set(account, () => ownerDetail)
      await click('reload')
      await click('card-71')
      expect(count()).toBe('3')
      expect(has('transfer') && has('add-manager')).toBe(true)
    }
    expect(writes).toBe(1)
    expect(success).toHaveBeenCalledTimes(1)
    success.mock.results[0]?.value.close()
  })
