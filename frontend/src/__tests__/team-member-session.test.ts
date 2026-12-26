import { afterEach, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, disposePinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import axios, { type InternalAxiosRequestConfig } from 'axios'
import client from '@/api/client'
import { onAuthExpiry, readBrowserSession, replaceBrowserSession, rotateBrowserSession } from '@/auth/browserSession'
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

async function team(representative = false, admin = false) {
  const initial = replaceBrowserSession({ accessToken: 'fixture-a', refreshToken: 'refresh-a' })
  const pinia = createPinia()
  setActivePinia(pinia)
  const expired = vi.fn()
  dispose.push(() => disposePinia(pinia), onAuthExpiry(expired))
  const handlers = new Map<string, (config: InternalAxiosRequestConfig) => unknown>()
  handlers.set('/auth/me', () => ({ id: 3, username: 'charlie', role: admin ? 'admin' : 'user', auth_source: 'ldap' }))
  handlers.set('/user/team-usage/scope', () => ({ is_representative: representative, departments: [] }))
  handlers.set('/user/team-usage/summary', () => ({ summary: { member_count: 12, relay_member_count: 11, range_actual_cost: 0, range_total_tokens: 0, today_actual_cost: 0, total_actual_cost: 0, unit_label: 'USD' } }))
  handlers.set('/user/team-usage/trend', () => ({ top_members: [], top_member_trend: { series: [] }, department_trend: { series: [] } }))
  const other = { ...card, id: 72, name: 'Beta' }
  handlers.set(list, () => ({ items: representative && !admin ? [card, other] : [card] }))
  handlers.set(list + '/72', () => ({ ...detail(4), ...other }))
  handlers.set(account, () => detail(7))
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
  expect(count()).toBe('7')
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
