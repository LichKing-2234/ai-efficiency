import { afterEach, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { createPinia, disposePinia, setActivePinia } from 'pinia'
import { clearBrowserSession, replaceBrowserSession, rotateBrowserSession } from '@/auth/browserSession'
import { installAuthNavigationGuards } from '@/router/authGuard'
import { setLocale } from '@/i18n'
import client from '@/api/client'
import App from '@/App.vue'
import RepresentativeRelayAccountsView from '@/views/RepresentativeRelayAccountsView.vue'
import { cleanupTeleportedContent, withTeleportedContent } from './helpers/teleport'

const adapter = client.defaults.adapter
const cleanups: Array<() => void> = []
const options = '/user/relay-accounts/options'
const pool = '/user/relay-accounts/groups/42'
const alpha = { provider_id: 7, provider_name: 'Provider Alpha', group_id: '42', platform: 'openai', department_name: 'Group Alpha' }
const beta = { ...alpha, group_id: '43', department_name: 'Group Beta' }
const notice = '[data-testid="representative-scope-notice"]'
const drawer = '[aria-controls="mobile-navigation"]'
function hold() {
  let release!: () => void
  const pending = new Promise<void>(resolve => { release = resolve })
  return { pending, release }
}
async function settle() {
  await flushPromises()
  await vi.dynamicImportSettled()
  await flushPromises()
}

afterEach(() => {
  cleanupTeleportedContent()
  while (cleanups.length) cleanups.pop()!()
  client.defaults.adapter = adapter
  clearBrowserSession()
  vi.unstubAllGlobals()
})

async function visit(mode: string, planning = false, wide = false) {
  type Resize = (event: { matches: boolean }) => void
  const listeners = new Set<Resize>()
  vi.stubGlobal('matchMedia', (media: string) => ({
    matches: wide, media,
    addEventListener(_: string, listener: Resize) { listeners.add(listener) },
    removeEventListener(_: string, listener: Resize) { listeners.delete(listener) },
  }))
  const resize = async (matches: boolean) => {
    wide = matches
    for (const listener of listeners) listener({ matches })
    await settle()
  }
  const login = replaceBrowserSession({ accessToken: 'fixture-first', refreshToken: null })
  const pinia = createPinia()
  setActivePinia(pinia)
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/relay-accounts', component: RepresentativeRelayAccountsView },
    { path: '/relay-planning', component: RepresentativeRelayAccountsView, props: { planning: true } },
    { path: '/:pathMatch(.*)*', component: { template: '<main>Other</main>' } },
  ] })
  cleanups.push(() => disposePinia(pinia), installAuthNavigationGuards(router))
  const check = hold(), detail = hold()
  const reads: string[] = []
  const writes: unknown[] = []
  const detailURL = pool + (planning ? '/plan' : '')
  let selected = [102, 104]
  const initialGroups = [alpha, mode === 'other-platform' ? { ...beta, platform: 'anthropic' } : beta]
  const count = (url: string) => reads.filter(row => row === url).length
  client.defaults.adapter = async config => {
    const url = config.url!
    const fail = (status: number): never => {
      throw Object.assign(new Error('Synthetic failure'), { config, response: { status } })
    }
    const newer = config.headers.Authorization === 'Bearer fixture-new'
    let data: unknown = {}
    if (config.method === 'get') reads.push(url)
    else {
      const payload = JSON.parse(config.data)
      writes.push({ url, method: config.method, provider: config.params.provider_id, payload })
      selected = payload.account_ids
    }
    if (url === '/auth/me') {
      data = { id: newer && mode === 'other-user' ? 2 : 1, role: 'user', username: newer && mode === 'other-user' ? 'bob' : 'alice', auth_source: 'ldap' }
    } else if (url === options) {
      const round = count(url)
      if (round === 1 && mode === 'initial') await check.pending
      if (round === 2) await check.pending
      if (round === 2 && mode === 'temporary') fail(503)
      if (round === 2 && mode === 'denied') fail(403)
      if (round === 2 && mode === 'malformed') data = null
      else if (round === 1 || ['same', 'temporary', 'malformed'].includes(mode)) data = initialGroups
      else if (mode === 'empty' || mode === 'pending-detail') data = []
      else if (mode === 'lost-target') data = [beta]
      else if (mode === 'moved') data = [{ ...alpha, platform: 'anthropic' }]
      else data = [alpha]
    } else if (url === detailURL || url === '/user/relay-accounts/groups/43') {
      const first = count(detailURL) === 1 && url === detailURL
      if (first && mode === 'pending-detail') await detail.pending
      if (!first && count(detailURL) === 2 && mode === 'read-error') fail(503)
      if (!first && count(detailURL) === 2 && mode === 'detail-denied') fail(403)
      if (!first && !newer && ['relogin', 'other-user'].includes(mode)) await detail.pending
      const ids = first && mode !== 'other-platform' ? [101, 102, 103, 104] : [101, 102, 104]
      data = {
        group_name: url.endsWith('/43') ? 'Pool Beta' : 'Pool Alpha',
        revision: !first && mode === 'revision' ? 'v2' : 'v1',
        editable: first || mode !== 'locked',
        accounts: ids.map(id => ({
          id, name: id === 103 ? 'Only via Beta' : 'Account ' + id, type: 'oauth', status: 'active',
          attached: id !== 103, desired: selected.includes(id),
        })),
        planned_members: [],
      }
    }
    return { config, status: 200, statusText: 'OK', headers: {}, data: { data } }
  }
  await router.push(planning ? '/relay-planning' : '/relay-accounts')
  const view = withTeleportedContent(mount(App, { global: { plugins: [pinia, router] } }))
  await settle()
  const checks = () => view.findAll<HTMLInputElement>('main input[type="checkbox"]')
  const checked = () => checks().map(row => row.element.checked)
  const button = (name: string) => view.findAll('main button').find(b => b.text() === name)!
  const save = () => button('Save account draft')
  const refresh = async () => { await button('Refresh').trigger('click'); await settle() }
  const open = async () => {
    await view.get(drawer).trigger('click')
    await settle()
    expect(view.find('#mobile-navigation').exists()).toBe(true)
  }
  const close = async () => {
    document.querySelector<HTMLButtonElement>('.el-drawer__header button')!.click()
    await settle()
  }
  const change = async () => {
    await checks()[0]!.setValue(true)
    await checks()[1]!.setValue(false)
    if (checks().length === 4) await checks()[2]!.setValue(true)
    await settle()
    expect(save().attributes('disabled')).toBeUndefined()
  }
  return { login, check, detail, view, count, writes, detailURL, checked, button, save, refresh, open, close, change, resize }
}

it.each([[false, true], [true, true], [false, false], [true, false]] as const)(
  'rechecks edits with visible Refresh without a drawer (planning %s, wide %s)', async (planning, wide) => {
    const page = await visit('mixed', planning, wide)
    await page.change()
    await page.refresh()
    expect(page.count(options)).toBe(2)
    expect(page.count(page.detailURL)).toBe(1)
    expect(page.save().attributes('disabled')).toBeDefined()
    await page.refresh()
    await page.save().trigger('click')
    page.check.release()
    await settle()
    expect(page.count(options)).toBe(2)
    expect(page.count(page.detailURL)).toBe(2)
    expect(page.checked()).toEqual([true, false, true])
    expect(page.view.text()).not.toContain('Only via Beta')
    expect(page.view.get(notice).text()).toContain('Restored 2 selection changes. 1 not restored.')
    expect(page.writes).toEqual([])
    await page.save().trigger('click')
    await settle()
    expect(page.writes).toEqual([{ url: pool + '/draft', method: 'put', provider: 7, payload: { revision: 'v1', account_ids: [101, 104] } }])
    expect(page.count(options)).toBe(2)
    expect(page.count(page.detailURL)).toBe(3)
  },
)

it.each([false, true])('discards only local selection edits and keeps plain Refresh independent (planning %s)', async planning => {
  const page = await visit('same', planning, true)
  expect(page.button('Discard selection changes')).toBeUndefined()
  await page.change()
  const hint = page.button('Refresh').attributes('aria-describedby')
  expect(page.view.get('#' + hint).text()).toContain('Refresh rechecks access')
  await page.resize(false)
  try {
    await setLocale('zh-CN')
    await settle()
    expect(page.view.get('#' + hint).text()).toContain('重新核对权限')
    expect(page.button('刷新').attributes('aria-describedby')).toBe(hint)
    await page.button('放弃本组勾选变更').trigger('click')
    expect(page.checked()).toEqual([false, true, false, true])
    expect(page.button('放弃本组勾选变更')).toBeUndefined()
  } finally {
    await setLocale('en-US')
    await settle()
  }
  expect(page.count(page.detailURL)).toBe(1)
  await page.refresh()
  expect(page.count(options)).toBe(1)
  expect(page.count(page.detailURL)).toBe(2)
  expect(page.writes).toEqual([])
})

it.each(['temporary', 'malformed'])('resumes an explicit refresh only after an access retry (%s)', async mode => {
  const page = await visit(mode, false, true)
  await page.change()
  const edited = page.checked()
  await page.refresh()
  page.check.release()
  await settle()
  expect(page.checked()).toEqual(edited)
  expect(page.count(page.detailURL)).toBe(1)
  expect(page.save().attributes('disabled')).toBeDefined()
  await page.view.get('[data-testid="representative-recheck"]').trigger('click')
  await settle()
  expect(page.count(options)).toBe(3)
  expect(page.count(page.detailURL)).toBe(2)
  expect(page.checked()).toEqual([true, false, true])
  expect(page.writes).toEqual([])
})

it.each(['denied', 'lost-target', 'moved'])('never reloads or substitutes a removed refresh target (%s)', async mode => {
  const page = await visit(mode, true, true)
  await page.change()
  await page.refresh()
  page.check.release()
  await settle()
  expect(page.count(page.detailURL)).toBe(1)
  expect(page.count('/user/relay-accounts/groups/43/plan')).toBe(0)
  expect(page.checked()).toEqual([])
  expect(page.view.text()).not.toContain('Pool Alpha')
  expect(page.view.get(notice).text()).toContain('3 not restored')
  expect(page.writes).toEqual([])
})

it('retires a pending refresh when the user switches groups', async () => {
  const page = await visit('mixed', false, true)
  await page.change()
  await page.refresh()
  page.view.getComponent({ name: 'ElSelect' }).vm.$emit('update:modelValue', '7/43')
  await settle()
  page.check.release()
  await settle()
  expect(page.count(page.detailURL)).toBe(1)
  expect(page.count('/user/relay-accounts/groups/43')).toBe(1)
  expect(page.view.text()).toContain('Pool Beta')
  expect(page.checked()).toEqual([false, true, true])
  expect(page.writes).toEqual([])
})

it.each(['revision', 'locked', 'detail-denied'])('rejects stale edits on a changed pool during Refresh (%s)', async mode => {
  const page = await visit(mode, false, true)
  await page.change()
  await page.refresh()
  page.check.release()
  await settle()
  expect(page.view.get(notice).text()).toContain('Restored 0 selection changes. 3 not restored.')
  expect(page.checked()).toEqual(mode === 'detail-denied' ? [] : [false, true, true])
  expect(page.writes).toEqual([])
})

it.each(['relogin', 'other-user'])('does not resume the previous login’s refresh after %s', async mode => {
  const page = await visit(mode, false, true)
  await page.change()
  await page.refresh()
  replaceBrowserSession({ accessToken: 'fixture-new', refreshToken: null })
  await settle()
  page.check.release()
  await settle()
  expect(page.checked()).toEqual([false, true, true])
  expect(page.count(page.detailURL)).toBe(2)
  expect(page.view.find(notice).exists()).toBe(false)
  expect(page.writes).toEqual([])
})

it('keeps the rechecked draft through a resize and a failed pool read without checking grants twice', async () => {
  const page = await visit('read-error')
  await page.change()
  await page.refresh()
  await page.resize(true)
  page.check.release()
  await settle()
  expect(page.checked()).toEqual([])
  expect(page.view.get(notice).text()).toContain('3 selection changes awaiting verification')
  await page.refresh()
  expect(page.checked()).toEqual([true, false, true])
  expect(page.count(options)).toBe(2)
  expect(page.count(page.detailURL)).toBe(3)
  expect(page.writes).toEqual([])
})

it.each([[false, false], [false, true], [true, false]] as const)(
  'rechecks the original group before recovering additions and removals (planning %s, wide %s)', async (planning, wide) => {
    const page = await visit('mixed', planning, wide)
    const { view, writes, checked, count } = page
    await page.change()
    expect(checked()).toEqual([true, false, true, true])
    const storage = [localStorage.length, sessionStorage.length]
    await page.open()
    expect(count(options)).toBe(2)
    expect(page.save().attributes('disabled')).toBeDefined()
    page.check.release()
    await settle()
    expect(view.text()).not.toContain('Only via Beta')
    expect(view.text()).not.toContain('Pool Alpha')
    expect(checked()).toEqual([])
    expect(view.get(notice).text()).toContain('3')
    expect(count(page.detailURL)).toBe(1)
    await page.close()
    rotateBrowserSession(page.login.generation, { accessToken: 'fixture-rotated', refreshToken: null })
    await page.refresh()
    expect(checked()).toEqual([true, false, true])
    expect(count(options)).toBe(2)
    expect(view.get(notice).text()).toContain('Restored 2')
    expect(view.get(notice).text()).toContain('1 not restored')
    expect(view.get(notice).text()).toContain('no longer visible')
    expect([localStorage.length, sessionStorage.length]).toEqual(storage)
    expect(writes).toEqual([])
    await page.save().trigger('click')
    await settle()
    expect(writes).toEqual([{ url: pool + '/draft', method: 'put', provider: 7, payload: { revision: 'v1', account_ids: [101, 104] } }])
    expect(count(page.detailURL)).toBe(3)
    expect(checked()).toEqual([true, false, true])
    expect(page.save().attributes('disabled')).toBeDefined()
  },
)

it.each(['same', 'other-platform', 'temporary', 'malformed'])('keeps unsaved choices on %s without reading another pool', async mode => {
  const page = await visit(mode)
  await page.change()
  const previous = page.checked()
  await page.open()
  page.check.release()
  await settle()
  await page.close()
  if (mode === 'temporary' || mode === 'malformed') {
    expect(page.view.get(notice).text()).toContain('Could not verify')
    expect(page.save().attributes('disabled')).toBeDefined()
    await page.save().trigger('click')
    await page.view.get('[data-testid="representative-recheck"]').trigger('click')
    await settle()
    expect(page.count(options)).toBe(3)
  } else expect(page.count(options)).toBe(2)
  expect(page.checked()).toEqual(previous)
  expect(page.count(page.detailURL)).toBe(1)
  expect(page.save().attributes('disabled')).toBeUndefined()
  expect(page.writes).toEqual([])
})

it.each(['revision', 'locked', 'read-error', 'detail-denied'])('requires an editable fresh pool with the same version (%s)', async mode => {
  const page = await visit(mode)
  await page.change()
  await page.open()
  page.check.release()
  await settle()
  await page.close()
  await page.refresh()
  const message = () => page.view.get(notice).text()
  if (mode === 'read-error') {
    expect(page.checked()).toEqual([])
    expect(message()).toContain('3')
    await page.refresh()
    expect(page.checked()).toEqual([true, false, true])
    expect(message()).toContain('Restored 2')
  } else {
    expect(message()).toContain('Restored 0')
    expect(message()).toContain('3 not restored')
    expect(message()).toContain(mode === 'revision' ? 'version' : mode === 'locked' ? 'read-only' : 'access')
    expect(page.checked()).toEqual(mode === 'detail-denied' ? [] : [false, true, true])
  }
  expect(page.writes).toEqual([])
})

it.each(['empty', 'denied', 'lost-target', 'pending-detail'])('withdraws a removed target and does not select or save another group (%s)', async mode => {
  const page = await visit(mode)
  if (mode !== 'pending-detail') await page.change()
  await page.open()
  page.check.release()
  await settle()
  page.detail.release()
  await settle()
  expect(page.checked()).toEqual([])
  expect(page.view.text()).not.toContain('Pool Alpha')
  expect(page.view.text()).not.toContain('Only via Beta')
  expect(page.view.get(notice).text()).toContain('access')
  expect(page.view.findAll('aside a[href="/relay-accounts"]')).toHaveLength(mode === 'lost-target' ? 2 : 0)
  expect(page.count('/user/relay-accounts/groups/43')).toBe(0)
  expect(page.writes).toEqual([])
})

it.each(['relogin', 'other-user'])('drops recovery state on %s even when the old pool succeeds late', async mode => {
  const page = await visit(mode)
  await page.change()
  await page.open()
  page.check.release()
  await settle()
  await page.close()
  await page.refresh()
  replaceBrowserSession({ accessToken: 'fixture-new', refreshToken: null })
  await settle()
  page.detail.release()
  await settle()
  expect(page.checked()).toEqual([false, true, true])
  expect(page.view.find(notice).exists()).toBe(false)
  expect(page.writes).toEqual([])
})

it('opens immediately without restarting the initial in-flight lookup', async () => {
  const page = await visit('initial')
  await page.open()
  expect(page.count(options)).toBe(1)
  page.check.release()
  await settle()
  expect(page.count(options)).toBe(1)
  expect(page.count(page.detailURL)).toBe(1)
  expect(page.writes).toEqual([])
})
