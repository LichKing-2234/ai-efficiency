import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, disposePinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import client from '@/api/client'
import { clearBrowserSession, readBrowserSession, replaceBrowserSession, rotateBrowserSession } from '@/auth/browserSession'
import { installAuthNavigationGuards } from '@/router/authGuard'
import App from '@/App.vue'
import WorkItemsView from '@/views/WorkItemsView.vue'
import DashboardView from '@/views/DashboardView.vue'
import QuotaResetView from '@/views/QuotaResetView.vue'
import { cleanupTeleportedContent, withTeleportedContent } from './helpers/teleport'

const adapter = client.defaults.adapter
const cleanup: (() => void)[] = []
const calls: string[] = []
const writes: string[] = []
const profile = '/auth/me'
const quota = '/user/usage/group-quotas'
const dashboard = '/user/usage/dashboard'
const recent = '/user/usage/recent-stats'
const options = '/user/quota-reset/options'
const openAction = '[data-testid="open-quota-reset-request"]'
const selector = '[data-testid="quota-reset-group-select"]'
const name = 'aside p[title]'
const card = '[data-testid="usage-group-quotas"]'
const pending = new Map<string, Promise<void>>()
let countsFail = false
let profileFails = false
let compactFixture = false

function hold(read: string) {
  let finish!: () => void
  pending.set(read, new Promise<void>(done => { finish = done }))
  return finish
}

function switchTab(actor: string | null, event = 'storage') {
  if (actor) localStorage.setItem('token', 'fixture-' + actor)
  else localStorage.removeItem('token')
  window.dispatchEvent(new Event(event))
}

async function settle() {
  await flushPromises()
  await vi.dynamicImportSettled()
  await flushPromises()
}

beforeEach(() => {
  calls.length = writes.length = 0
  profileFails = countsFail = false
  compactFixture = false
  pending.clear()
  replaceBrowserSession({ accessToken: 'fixture-alice', refreshToken: null })
  client.defaults.adapter = async config => {
    const actor = config.headers.Authorization === 'Bearer fixture-bob' ? 'bob'
      : config.headers.Authorization === 'Bearer fixture-alice' || config.headers.Authorization === 'Bearer fixture-rotation' ? 'alice' : 'unknown'
    const url = config.url!
    const read = actor + ' ' + url
    calls.push(read)
    if (config.method !== 'get') writes.push(read)
    if (pending.has(read)) await pending.get(read)
    const alice = actor === 'alice'
    const group = { group_id: alice ? '42' : '43', group_name: alice ? 'Group Alpha' : 'Group Beta',
      platform: 'openai', daily_limit_usd: 100, daily_usage_usd: 95 }
    let data: unknown = { items: [], total_count: 0, account_count: 0, is_representative: false }
    if (url === '/work-items/counts') {
      if (countsFail) throw Object.assign(new Error('Offline'), { config, response: { status: 503 } })
      data = alice ? { total_count: 3, quota_reset_admin_count: 2, offboarding_count: 1 }
        : { total_count: 1, quota_reset_approval_count: 1 }
    }
    if (url === profile) {
      if (profileFails) throw Object.assign(new Error('Offline'), { config, response: { status: 503 } })
      data = { id: alice ? 1 : 2, username: actor, email: actor + '@example.com', role: alice ? 'admin' : 'user', auth_source: 'ldap' }
    }
    if (url === quota) data = { group_quotas: { status: 'ok', unit_label: 'USD', groups: [{ ...group, used_amount: alice ? 12 : 34, quota_amount: 100 }] } }
    if (url === dashboard) data = { configured: true, range: {}, trend: [], models: [], stats: {} }
    if (compactFixture && url === dashboard) data = {
      configured: true, range: {}, models: [], stats: null,
      trend: [{ date: '2026-12-29', requests: alice ? 720 : 24, input_tokens: 100, output_tokens: 200,
        cache_creation_tokens: 0, cache_read_tokens: 0, total_tokens: 300, cost: 0, actual_cost: 0 }],
    }
    if (compactFixture && url === recent) data = { available: true, stats: {
      requests: 5, duration_samples: 5, average_duration_ms: alice ? 345 : 82, rpm: 1, tpm: 60,
    } }
    if (url === options) data = { provider_id: 1, groups: [group] }
    return { config, status: 200, statusText: 'OK', headers: {}, data: { data } }
  }
})

afterEach(() => {
  cleanupTeleportedContent()
  while (cleanup.length) cleanup.pop()!()
  client.defaults.adapter = adapter
  clearBrowserSession()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

async function open(path = '/usage') {
  const pinia = createPinia()
  setActivePinia(pinia)
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/work-items', component: WorkItemsView },
    { path: '/usage', name: 'Usage', component: DashboardView, children: [
      { path: 'quota-reset', name: 'UsageQuotaReset', component: QuotaResetView },
    ] },
    { path: '/:other(.*)*', component: { template: '<div />' } },
  ] })
  cleanup.push(() => disposePinia(pinia), installAuthNavigationGuards(router))
  await router.push(path)
  const wrapper = withTeleportedContent(mount(App, { global: { plugins: [pinia, router] } }))
  await settle()
  if (!profileFails) expect(wrapper.get(name).text()).toBe('alice')
  return { wrapper, router }
}

async function openDraft() {
  const { wrapper } = await open()
  expect(wrapper.get(card).text()).toContain('Group Alpha')
  await wrapper.get(openAction).trigger('click')
  await settle()
  await wrapper.get(selector).trigger('click')
  await wrapper.get('[data-testid="quota-reset-group-option-42"]').trigger('click')
  await wrapper.get('textarea').setValue('Pending review')
  return wrapper
}

it.each(['storage', 'focus'])('replaces the sidebar, personal card and application options together on %s', async event => {
  const wrapper = await openDraft()
  const finish = hold('bob ' + profile)
  switchTab('bob', event)
  window.dispatchEvent(new Event('focus'))
  await settle()
  expect(wrapper.find('textarea').exists()).toBe(false)
  expect(wrapper.text()).not.toContain('Group Alpha')
  expect(wrapper.text()).not.toContain('alice')
  expect(calls.filter(read => read.startsWith('bob '))).toEqual(['bob ' + profile])
  finish()
  await settle()
  expect(wrapper.get(name).text()).toBe('bob')
  expect(wrapper.get(card).text()).toContain('Group Beta')
  expect(wrapper.find('aside a[href="/admin/users"]').exists()).toBe(false)
  await wrapper.get(openAction).trigger('click')
  await settle()
  await wrapper.get(selector).trigger('click')
  expect(wrapper.get('[data-testid="quota-reset-group-option-43"]').text()).toContain('Group Beta')
  expect(wrapper.text()).not.toContain('Group Alpha')
  for (const url of [profile, quota, dashboard, options, '/user/team-usage/scope', '/user/owner-accounts/scope']) {
    expect(calls.filter(read => read === 'bob ' + url)).toHaveLength(1)
  }
  expect(writes).toEqual([])
})

it('survives another tab signing out and back in, ignoring late old quota and dashboard replies', async () => {
  const finishQuota = hold('alice ' + quota)
  const finishUsage = hold('alice ' + dashboard)
  const { wrapper } = await open()
  switchTab(null)
  await settle()
  expect(wrapper.text()).not.toContain('alice')
  switchTab('bob')
  await settle()
  expect(wrapper.get(name).text()).toBe('bob')
  expect(wrapper.get(card).text()).toContain('Group Beta')
  finishUsage()
  finishQuota()
  await settle()
  expect(wrapper.get(card).text()).toContain('Group Beta')
  expect(wrapper.text()).not.toContain('Group Alpha')
  expect(calls.some(read => read.startsWith('unknown '))).toBe(false)
})

it('withdraws both compact readings on session replacement and ignores the previous recent response', async () => {
  compactFixture = true
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
  const top = '[data-testid="compact-usage-summary"]'
  const { wrapper } = await open()
  expect(wrapper.get(top).text()).toContain('720')
  expect(wrapper.get(top).text()).toContain('345ms')
  const oldRecent = hold('alice ' + recent)
  await wrapper.get('[data-testid="personal-stats-status"] button').trigger('click')
  await settle()
  expect(calls.filter(call => call === 'alice ' + recent)).toHaveLength(2)
  const nextProfile = hold('bob ' + profile)
  switchTab('bob')
  await settle()
  expect(wrapper.find(top).exists()).toBe(false)
  nextProfile()
  await settle()
  expect(wrapper.get(top).text()).toContain('24')
  expect(wrapper.get(top).text()).toContain('82ms')
  oldRecent()
  await settle()
  expect(wrapper.get(top).text()).not.toContain('720')
  expect(wrapper.get(top).text()).not.toContain('345ms')
  expect(wrapper.get(top).text()).toContain('82ms')
  expect(calls.filter(call => call === 'bob ' + recent)).toHaveLength(1)
  expect(writes).toEqual([])
})

it('rejects an old quota reply before storage notification and rechecks only once', async () => {
  const finish = hold('alice ' + quota)
  const { wrapper } = await open()
  localStorage.setItem('token', 'fixture-bob')
  finish()
  await settle()
  expect(wrapper.text()).not.toContain('Group Alpha')
  window.dispatchEvent(new Event('storage'))
  await settle()
  expect(wrapper.get(card).text()).toContain('Group Beta')
  expect(calls.filter(read => read === 'bob ' + profile)).toHaveLength(1)
})

it('keeps the previous card withdrawn on profile failure and retries the new identity in place', async () => {
  const { wrapper } = await open()
  profileFails = true
  switchTab('bob')
  await settle()
  expect(wrapper.text()).not.toContain('Group Alpha')
  expect(calls).not.toContain('bob ' + quota)
  profileFails = false
  await wrapper.get('[data-testid="page-identity-retry"]').trigger('click')
  await settle()
  expect(wrapper.get(name).text()).toBe('bob')
  expect(wrapper.get(card).text()).toContain('Group Beta')
})

it('preserves a draft and performs no extra reads on refocus, unrelated storage and local rotation', async () => {
  const wrapper = await openDraft()
  const before = [...calls]
  window.dispatchEvent(new Event('focus'))
  window.dispatchEvent(new Event('storage'))
  rotateBrowserSession(readBrowserSession().generation, { accessToken: 'fixture-rotation', refreshToken: null })
  window.dispatchEvent(new Event('focus'))
  await settle()
  expect((wrapper.get('textarea').element as HTMLTextAreaElement).value).toBe('Pending review')
  expect(wrapper.get(name).text()).toBe('alice')
  expect(calls).toEqual(before)
})

it('keeps a single storage listener across usage tabs and releases it on exit', async () => {
  const add = vi.spyOn(window, 'addEventListener')
  const remove = vi.spyOn(window, 'removeEventListener')
  const { router, wrapper } = await open()
  await router.push('/usage/quota-reset')
  await settle()
  const listeners = add.mock.calls.filter(([event]) => event === 'storage')
  expect(listeners).toHaveLength(1)
  wrapper.unmount()
  expect(remove).toHaveBeenCalledWith('storage', listeners[0][1])
})


it.each(['normal', 'profile failure', 'count failure', 'late count'])('restores the new role, badge and work after %s on Work Items', async mode => {
  profileFails = mode === 'profile failure'
  countsFail = mode === 'count failure'
  const finish = mode === 'late count' ? hold('alice /work-items/counts') : null
  const { wrapper } = await open('/work-items')
  const adminCard = 'main a[href="/admin/directory/offboarding"]'
  const badge = '[data-testid="sidebar-work-items-badge"]'
  if (mode === 'normal') {
    expect(wrapper.find(adminCard).exists()).toBe(true)
    expect(wrapper.get(badge).text()).toContain('3')
  }
  switchTab(null)
  await settle()
  expect(wrapper.find(adminCard).exists()).toBe(false)
  expect(wrapper.find(badge).exists()).toBe(false)
  profileFails = countsFail = false
  switchTab('bob')
  await settle()
  finish?.()
  await settle()
  expect(wrapper.get(name).text()).toBe('bob')
  expect(wrapper.get(badge).text()).toContain('1')
  expect(wrapper.find(adminCard).exists()).toBe(false)
  expect(wrapper.find('aside a[href="/repos"]').exists()).toBe(false)
  expect(wrapper.find('main a[href="/usage/quota-reset?queue=approvals"]').exists()).toBe(true)
  expect(calls.filter(read => read === 'bob /work-items/counts')).toHaveLength(1)
  expect(writes).toEqual([])
})
