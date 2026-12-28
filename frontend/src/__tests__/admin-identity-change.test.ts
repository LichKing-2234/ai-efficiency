import { afterEach, beforeEach, expect, it } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, disposePinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import App from '@/App.vue'
import client from '@/api/client'
import { clearBrowserSession, replaceBrowserSession, readBrowserSession, rotateBrowserSession } from '@/auth/browserSession'
import { installAuthNavigationGuards } from '@/router/authGuard'
import DashboardView from '@/views/DashboardView.vue'
import WorkItemsView from '@/views/WorkItemsView.vue'
import RepoDetailView from '@/views/repos/RepoDetailView.vue'
import DirectoryOffboardingView from '@/views/admin/DirectoryOffboardingView.vue'
import { cleanupTeleportedContent, withTeleportedContent } from './helpers/teleport'

const original = client.defaults.adapter
const reads: string[] = []
const writes: string[] = []
const dispose: (() => void)[] = []
const directory = '/admin/directory/offboarding'
const provider = '[data-testid="repo-provider-select"]'
const confirmation = '[data-testid="confirm-email-7"]'
const sidebar = 'aside p[title]'
let demoted = false
let delayedDetail: Promise<void> | undefined

beforeEach(() => {
  delayedDetail = undefined
  demoted = false
  reads.length = writes.length = 0
  replaceBrowserSession({ accessToken: 'fixture-a', refreshToken: null })
  client.defaults.adapter = async config => {
    const actor = config.headers.Authorization === 'Bearer fixture-b' ? 'bob' : 'alice'
    const url = config.url!
    if (config.method === 'get') reads.push(actor + ' ' + url)
    else writes.push(actor + ' ' + config.method + ' ' + url)
    let data: unknown = { items: [], total_count: 0 }
    if (url === '/auth/me') data = { id: actor === 'bob' ? 2 : 1, username: actor, role: demoted ? 'user' : 'admin', email: actor + '@example.com', auth_source: 'ldap' }
    if (url === '/repos/9' && actor === 'alice') await delayedDetail
    if (url === '/repos/9') data = { id: 9, name: 'Example ' + actor, status: 'active', binding_state: 'bound', scm_provider_id: 3, edges: {} }
    if (url === '/scm-providers') data = { items: [{ id: 3, name: 'Source A' }, { id: 4, name: 'Source B' }] }
    if (url.endsWith('/pr-sync-job/latest')) data = null
    if (url.endsWith('/offboarding-candidates')) data = {
      items: [{ user_id: 7, username: 'carol', email: 'carol@example.org', relay_user_id: 17, reason: 'missing_from_latest_full_company_directory' }],
      page: 1, page_size: 20, total: 1,
    }
    return { config, status: 200, statusText: 'OK', headers: {}, data: { data } }
  }
})
afterEach(() => {
  cleanupTeleportedContent()
  while (dispose.length) dispose.pop()!()
  client.defaults.adapter = original
  clearBrowserSession()
})

async function open(path: string) {
  const pinia = createPinia()
  setActivePinia(pinia)
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/repos/:id', name: 'RepoDetail', component: RepoDetailView, meta: { requireAdmin: true } },
    { path: directory, component: DirectoryOffboardingView, meta: { requireAdmin: true } },
    { path: '/work-items', component: WorkItemsView },
    { path: '/', redirect: '/usage' },
    { path: '/usage', name: 'Usage', component: DashboardView },
    { path: '/:other(.*)*', component: { template: '<div />' } },
  ] })
  dispose.push(() => disposePinia(pinia), installAuthNavigationGuards(router))
  await router.push(path)
  const wrapper = withTeleportedContent(mount(App, { global: { plugins: [router, pinia] } }))
  await flushPromises()
  expect(wrapper.get(sidebar).text()).toBe('alice')
  if (delayedDetail) return { wrapper, router }
  if (path === directory) {
    await wrapper.get('[data-testid="disable-relay-user-7"]').trigger('click')
    await flushPromises()
    await wrapper.get(confirmation).setValue('carol@example.org')
  } else {
    wrapper.getComponent({ name: 'ElSelect' }).vm.$emit('update:modelValue', 4)
    await flushPromises()
    expect(wrapper.get(provider).text()).toContain('Source B')
  }
  return { wrapper, router }
}

it.each(['/repos/9', directory])('resets only the old administrator draft after an identity change on %s', async path => {
  const { wrapper, router } = await open(path)
  const before = [...reads]
  rotateBrowserSession(readBrowserSession().generation, { accessToken: 'fixture-rotation', refreshToken: null })
  window.dispatchEvent(new Event('focus'))
  await flushPromises()
  expect(reads).toEqual(before)
  if (path === directory) expect((wrapper.get(confirmation).element as HTMLInputElement).value).toBe('carol@example.org')
  else expect(wrapper.get(provider).text()).toContain('Source B')
  localStorage.setItem('token', 'fixture-b')
  window.dispatchEvent(new Event('storage'))
  window.dispatchEvent(new Event('focus'))
  await flushPromises()
  expect(wrapper.get(sidebar).text()).toBe('bob')
  if (path === directory) expect(wrapper.find(confirmation).exists()).toBe(false)
  else {
    expect(reads.filter(read => read === 'bob /repos/9')).toHaveLength(1)
    expect(wrapper.text()).toContain('Example bob')
    expect(wrapper.get(provider).text()).toContain('Source A')
  }
  await router.push('/work-items')
  await flushPromises()
  expect(wrapper.get(sidebar).text()).toBe('bob')
  expect(reads.filter(read => read === 'bob /auth/me')).toHaveLength(1)
  expect(writes).toEqual([])
})

it.each(['/repos/9', directory])('rejects the old administrator intent before a storage event on %s', async path => {
  const { wrapper } = await open(path)
  localStorage.setItem('token', 'fixture-b')
  await wrapper.get(path === directory ? '[data-testid="confirm-disable-relay-user-7"]' : '[data-testid="repo-save-binding"]').trigger('click')
  await flushPromises()
  expect(writes).toEqual([])
  expect(wrapper.get(sidebar).text()).toBe('bob')
})

it('does not reopen an administrator page under an ordinary profile', async () => {
  const { router } = await open('/repos/9')
  demoted = true
  localStorage.setItem('token', 'fixture-b')
  window.dispatchEvent(new Event('focus'))
  await flushPromises()
  expect(router.currentRoute.value.path).toBe('/usage')
  expect(reads).not.toContain('bob /repos/9')
  expect(writes).toEqual([])
})


it('keeps the successor detail when the previous administrator response finishes last', async () => {
  let release!: () => void
  delayedDetail = new Promise<void>(resolve => { release = resolve })
  const { wrapper } = await open('/repos/9')
  localStorage.setItem('token', 'fixture-b')
  window.dispatchEvent(new Event('storage'))
  await flushPromises()
  expect(wrapper.text()).toContain('Example bob')
  const before = [...reads]
  release()
  await flushPromises()
  expect(wrapper.text()).toContain('Example bob')
  expect(wrapper.text()).not.toContain('Example alice')
  expect(reads).toEqual(before)
  expect(writes).toEqual([])
})

it('keeps saving an unchanged verified provider an explicit action of the new administrator', async () => {
  const { wrapper } = await open('/repos/9')
  localStorage.setItem('token', 'fixture-b')
  window.dispatchEvent(new Event('storage'))
  await flushPromises()
  expect(writes).toEqual([])
  expect(wrapper.get(provider).text()).toContain('Source A')
  await wrapper.get('[data-testid="repo-save-binding"]').trigger('click')
  await flushPromises()
  expect(writes).toEqual(['bob put /repos/9'])
})
