import { afterEach, expect, it } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { createPinia, disposePinia, setActivePinia } from 'pinia'
import { clearBrowserSession, replaceBrowserSession, rotateBrowserSession } from '@/auth/browserSession'
import client from '@/api/client'
import { listRepresentativeRelayGroups } from '@/api/representativeRelayAccounts'
import { useAuthStore } from '@/stores/auth'
import WorkItemsView from '@/views/WorkItemsView.vue'
import RepresentativeRelayAccountsView from '@/views/RepresentativeRelayAccountsView.vue'
import { cleanupTeleportedContent, withTeleportedContent } from './helpers/teleport'

const original = client.defaults.adapter
const options = '/user/relay-accounts/options'
const group = { provider_id: 7, provider_name: 'Provider Alpha', group_id: '42', platform: 'openai', department_name: 'Group Alpha' }
function hold() {
  let release!: () => void
  const promise = new Promise<void>(resolve => { release = resolve })
  return { promise, release }
}

afterEach(() => {
  cleanupTeleportedContent()
  clearBrowserSession()
  client.defaults.adapter = original
})

it.each([false, true])('shares pending options with navigation and keeps explicit retries independent (planning: %s)', async planning => {
  const initial = replaceBrowserSession({ accessToken: 'fixture-alice', refreshToken: null })
  const pinia = createPinia()
  setActivePinia(pinia)
  useAuthStore(pinia).user = { id: 1, username: 'alice', email: 'alice@example.com', role: 'user', auth_source: 'ldap' }
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/:pathMatch(.*)*', component: RepresentativeRelayAccountsView },
  ] })
  await router.push(planning ? '/relay-planning' : '/relay-accounts')
  const pending = hold()
  const reads: string[] = []
  let offline = true
  client.defaults.adapter = async config => {
    const url = config.url!
    reads.push(url)
    let data: unknown = []
    if (url === options) {
      await pending.promise
      if (offline) throw new Error('offline')
      data = [group]
    } else if (url.includes('/groups/42')) {
      data = { group_name: 'Group Alpha', revision: 'fixture', accounts: [], planned_members: [] }
    }
    return { config, status: 200, statusText: 'OK', headers: {}, data: { data } }
  }
  const wrapper = withTeleportedContent(mount(RepresentativeRelayAccountsView, {
    props: { planning }, global: { plugins: [pinia, router] },
  }))
  try {
    await flushPromises()
    rotateBrowserSession(initial.generation, { accessToken: 'fixture-rotated', refreshToken: null })
    await wrapper.get('[aria-controls="mobile-navigation"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('#mobile-navigation').exists()).toBe(true)
    const initialCount = reads.filter(url => url === options).length
    pending.release()
    await flushPromises()
    expect(initialCount).toBe(1)
    const links = () => ['/relay-accounts', '/relay-planning'].map(path =>
      wrapper.findAll('aside a[href="' + path + '"]').length)
    expect(links()).toEqual([0, 0])
    offline = false
    const refresh = () => wrapper.findAll('main button').find(button => button.text() === 'Refresh')!.trigger('click')
    await refresh()
    await flushPromises()
    expect(wrapper.text()).toContain('Group Alpha')
    expect(links()).toEqual([2, 2])
    await refresh()
    await flushPromises()
    expect(reads.filter(url => url === options)).toHaveLength(2)
    expect(reads.filter(url => url.includes('/groups/42'))).toHaveLength(2)
    expect(links()).toEqual([2, 2])
    replaceBrowserSession({ accessToken: 'fixture-bob', refreshToken: null })
    await flushPromises()
    expect(links()).toEqual([0, 0])
  } finally {
    pending.release()
    wrapper.unmount()
    disposePinia(pinia)
  }
})

it.each(['login', 'storage'])('isolates pending options after session replacement before old replies settle (%s)', async mode => {
  replaceBrowserSession({ accessToken: 'fixture-alice', refreshToken: null })
  const old = hold(), current = hold()
  const sent: string[] = []
  client.defaults.adapter = async config => {
    const first = config.headers.Authorization === 'Bearer fixture-alice'
    sent.push(first ? 'first' : 'new')
    await (first ? old : current).promise
    return { config, status: 200, statusText: 'OK', headers: {}, data: { data: first ? [group] : [] } }
  }
  const previous = listRepresentativeRelayGroups()
  await flushPromises()
  if (mode === 'login') replaceBrowserSession({ accessToken: 'fixture-bob', refreshToken: null })
  else localStorage.setItem('token', 'fixture-bob')
  const active = listRepresentativeRelayGroups()
  await flushPromises()
  const settled = Promise.allSettled([previous])
  old.release()
  const [result] = await settled
  const joined = listRepresentativeRelayGroups()
  current.release()
  expect(await Promise.all([active, joined])).toEqual([[], []])
  expect(result.status).toBe('rejected')
  expect(sent).toEqual(['first', 'new'])
  await listRepresentativeRelayGroups()
  expect(sent).toEqual(['first', 'new', 'new'])
})

it.each(['granted', 'empty', 'denied'])('gates page-owned navigation on confirmed identity and group options (%s)', async outcome => {
  replaceBrowserSession({ accessToken: 'fixture-alice', refreshToken: null })
  const pinia = createPinia()
  setActivePinia(pinia)
  const auth = useAuthStore(pinia)
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/:pathMatch(.*)*', component: RepresentativeRelayAccountsView },
  ] })
  await router.push('/relay-accounts')
  let reads = 0
  client.defaults.adapter = async config => {
    let data: unknown = []
    if (config.url === options) {
      reads++
      if (outcome === 'denied') throw Object.assign(new Error('Denied'), { config, response: { status: 403 } })
      data = outcome === 'granted' ? [group] : []
    } else if (config.url?.includes('/groups/42')) {
      data = { group_name: 'Group Alpha', revision: 'fixture', accounts: [] }
    }
    return { config, status: 200, statusText: 'OK', headers: {}, data: { data } }
  }
  const wrapper = withTeleportedContent(mount(RepresentativeRelayAccountsView, { global: { plugins: [pinia, router] } }))
  try {
    await flushPromises()
    const links = () => wrapper.findAll('aside a[href="/relay-accounts"], aside a[href="/relay-planning"]')
    expect(links()).toHaveLength(0)
    auth.user = { id: 1, username: 'alice', email: 'alice@example.com', role: 'user', auth_source: 'ldap' }
    await flushPromises()
    expect(links()).toHaveLength(outcome === 'granted' ? 2 : 0)
    expect(reads).toBe(1)
    await wrapper.get('[aria-controls="mobile-navigation"]').trigger('click')
    await flushPromises()
    expect(links()).toHaveLength(outcome === 'granted' ? 4 : 0)
    // Opening after the initial read settled checks current grants once.
    expect(reads).toBe(2)
    auth.user = { id: 2, username: 'bob', email: 'bob@example.org', role: 'user', auth_source: 'ldap' }
    await flushPromises()
    expect(links()).toHaveLength(0)
  } finally {
    wrapper.unmount()
    disposePinia(pinia)
  }
})

it.each(['return', 'from-sidebar', 'to-sidebar', 'late-failure'])('does not reuse departed options after a grant changes (%s)', async mode => {
  replaceBrowserSession({ accessToken: 'fixture-alice', refreshToken: null })
  const pinia = createPinia()
  setActivePinia(pinia)
  useAuthStore(pinia).user = { id: 1, username: 'alice', email: 'alice@example.com', role: 'user', auth_source: 'ldap' }
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/relay-accounts', component: RepresentativeRelayAccountsView },
    { path: '/work-items', component: WorkItemsView },
    { path: '/:pathMatch(.*)*', component: { template: '<main />' } },
  ] })
  await router.push(mode === 'from-sidebar' ? '/work-items' : '/relay-accounts')
  const old = hold()
  let optionReads = 0
  let details = 0
  client.defaults.adapter = async config => {
    let data: unknown = []
    if (config.url === options && ++optionReads === 1) {
      await old.promise
      if (mode === 'late-failure') throw new Error('offline')
      data = [group]
    }
    if (config.url?.includes('/groups/42')) {
      details++
      throw Object.assign(new Error('Denied'), { config, response: { status: 403 } })
    }
    return { config, status: 200, statusText: 'OK', headers: {}, data: { data } }
  }
  const wrapper = mount(RouterView, { global: { plugins: [pinia, router] } })
  try {
    await flushPromises()
    expect(optionReads).toBe(1)
    if (mode === 'return' || mode === 'late-failure') await router.push('/other')
    await router.push(mode === 'to-sidebar' ? '/work-items' : '/relay-accounts')
    await flushPromises()
    const beforeOldReply = optionReads
    old.release()
    await flushPromises()
    expect(beforeOldReply).toBe(2)
    expect(optionReads).toBe(2)
    expect(details).toBe(0)
    expect(wrapper.find('aside a[href="/relay-accounts"]').exists()).toBe(false)
    expect(wrapper.find('aside a[href="/relay-planning"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Group Alpha')
    expect(wrapper.text()).not.toContain('Could not load this group')
  } finally {
    old.release()
    wrapper.unmount()
    disposePinia(pinia)
  }
})
