import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createPinia, disposePinia, setActivePinia } from 'pinia'
import { flushPromises, mount } from '@vue/test-utils'
import { RouterView, createRouter, createMemoryHistory } from 'vue-router'
import axios, { type InternalAxiosRequestConfig } from 'axios'
import client from '@/api/client'
import LoginView from '@/views/LoginView.vue'
import { useAuthStore } from '@/stores/auth'
import { installAuthNavigationGuards } from '@/router/authGuard'
import { clearBrowserSession, onAuthExpiry, readBrowserSession, replaceBrowserSession, rotateBrowserSession } from '@/auth/browserSession'

const adapter = client.defaults.adapter
let pinia: ReturnType<typeof createPinia>
let stop: () => void
const expired = vi.fn()
const alice = { id: 1, username: 'alice', email: 'alice@example.com', role: 'admin', auth_source: 'sso' }

function gate() {
  let release!: () => void
  const wait = new Promise<void>(resolve => { release = resolve })
  return { wait, release }
}
function denied(config: InternalAxiosRequestConfig) {
  return Object.assign(new Error('unauthorized'), { config, response: { status: 401 } })
}
function ok(config: InternalAxiosRequestConfig, data: unknown) {
  return { config, status: 200, statusText: 'OK', headers: {}, data: { data } }
}
function externalLogin() {
  localStorage.setItem('token', 'fixture-b')
  localStorage.setItem('refresh_token', 'refresh-b')
}

beforeEach(() => {
  clearBrowserSession()
  pinia = createPinia()
  setActivePinia(pinia)
  expired.mockClear()
  stop = onAuthExpiry(expired)
})
afterEach(() => {
  stop()
  disposePinia(pinia)
  client.defaults.adapter = adapter
  vi.restoreAllMocks()
})

it.each(['external 401', 'external success', 'current 401', 'current success', 'later rotation', 'refresh only'])(
  'accepts the final identity result only for its own session (%s)', async mode => {
    const initial = replaceBrowserSession({ accessToken: 'fixture-a', refreshToken: 'refresh-a' })
    const auth = useAuthStore()
    const delayed = gate()
    const attempts: string[] = []
    const refresh = vi.spyOn(axios, 'post').mockResolvedValue({ data: { data: {
      tokens: { access_token: 'fixture-a2', refresh_token: 'refresh-a2' },
    } } })
    client.defaults.adapter = async config => {
      attempts.push(config.headers.Authorization === 'Bearer fixture-a2' ? 'rotated' : 'initial')
      if (attempts.length === 1) throw denied(config)
      await delayed.wait
      if (!mode.endsWith('success')) throw denied(config)
      return ok(config, alice)
    }
    const component = { template: '<div />' }
    const router = createRouter({ history: createMemoryHistory(), routes: [
      { path: '/usage/team', name: 'UsageTeam', component },
      { path: '/login', name: 'Login', meta: { public: true }, component },
    ] })
    const dispose = installAuthNavigationGuards(router)
    try {
      await router.push('/usage/team')
      await flushPromises()
      expect(attempts).toEqual(['initial', 'rotated'])
      if (mode.startsWith('external')) externalLogin()
      if (mode === 'refresh only') localStorage.setItem('refresh_token', 'refresh-b')
      if (mode === 'later rotation') rotateBrowserSession(initial.generation, { accessToken: 'fixture-a3', refreshToken: 'refresh-a3' })
      const expected = readBrowserSession()
      delayed.release()
      await flushPromises()
      await flushPromises()
      expect(refresh).toHaveBeenCalledTimes(1)
      expect(attempts).toHaveLength(2)
      expect(expired).toHaveBeenCalledTimes(mode === 'current 401' ? 1 : 0)
      if (mode === 'current 401') expect(readBrowserSession().accessToken).toBeNull()
      else expect(readBrowserSession()).toEqual(expected)
      expect(router.currentRoute.value.name).toBe(mode === 'current 401' ? 'Login' : 'UsageTeam')
      expect(auth.user).toEqual(mode === 'current success' ? alice : null)
    } finally {
      dispose()
    }
  })

it.each(['normal', 'dev', 'oidc'])('drops a stale %s login after external replacement', async method => {
  const auth = useAuthStore()
  const delayed = gate()
  const reply = async () => {
    await delayed.wait
    return { data: { data: { token: 'fixture-a', refresh_token: 'refresh-a' } } }
  }
  vi.spyOn(axios, 'get').mockImplementation(reply)
  client.defaults.adapter = async config => config.url === '/auth/me' ? ok(config, alice) : ok(config, (await reply()).data.data)
  const login = method === 'oidc' ? auth.completeOIDC() : method === 'dev' ? auth.devLogin()
    : auth.login({ username: 'alice', password: 'test-password', source: 'SSO' })
  await flushPromises()
  externalLogin()
  const expected = readBrowserSession()
  delayed.release()
  expect(await login).toBeNull()
  expect(readBrowserSession()).toEqual(expected)
  expect(auth.user).toBeNull()
})

it.each(['normal', 'dev', 'oidc'])('accepts a current %s login, then respects explicit logout', async method => {
  const auth = useAuthStore()
  const reply = { token: 'fixture-a', refresh_token: 'refresh-a' }
  vi.spyOn(axios, 'get').mockResolvedValue({ data: { data: reply } })
  client.defaults.adapter = async config => ok(config, config.url === '/auth/me' ? alice : reply)
  const user = await (method === 'oidc' ? auth.completeOIDC() : method === 'dev' ? auth.devLogin()
    : auth.login({ username: 'alice', password: 'test-password', source: 'SSO' }))
  expect(user).toEqual(alice)
  expect(auth.isAdmin).toBe(true)
  auth.logout()
  expect(auth.user).toBeNull()
  expect(readBrowserSession().accessToken).toBeNull()
  expect(readBrowserSession().refreshToken).toBeNull()
  expect(expired).not.toHaveBeenCalled()
})

it.each(['logout', 'newer login'])('does not reinstall a pending sign-in after %s', async outcome => {
  const auth = useAuthStore()
  const pending = gate()
  const bob = { ...alice, id: 2, role: 'user', username: 'bob', email: 'bob@example.org' }
  client.defaults.adapter = async config => {
    if (config.url === '/auth/me') return ok(config, bob)
    if (config.url === '/auth/dev-login') return ok(config, { token: 'fixture-b' })
    await pending.wait
    return ok(config, { token: 'fixture-a' })
  }
  const first = auth.login({ username: 'alice', password: 'test-password', source: 'SSO' })
  await flushPromises()
  if (outcome === 'logout') auth.logout()
  else await expect(auth.devLogin()).resolves.toEqual(bob)
  pending.release()
  await expect(first).resolves.toBeNull()
  expect(auth.user).toEqual(outcome === 'logout' ? null : bob)
  expect(readBrowserSession().accessToken).toBe(outcome === 'logout' ? null : 'fixture-b')
})

it('starts a new identity read after storage replacement and ignores the older flight', async () => {
  replaceBrowserSession({ accessToken: 'fixture-a', refreshToken: null })
  const auth = useAuthStore()
  const delayed = gate()
  const bob = { ...alice, id: 2, role: 'user', username: 'bob', email: 'bob@example.org' }
  let attempts = 0
  client.defaults.adapter = async config => {
    attempts++
    if (config.headers.Authorization === 'Bearer fixture-a') {
      await delayed.wait
      return ok(config, alice)
    }
    return ok(config, bob)
  }
  const first = auth.ensureUser()
  await flushPromises()
  externalLogin()
  const second = auth.ensureUser()
  await flushPromises()
  delayed.release()
  await expect(first).resolves.toBeNull()
  await expect(second).resolves.toEqual(bob)
  expect(auth.user).toEqual(bob)
  expect(attempts).toBe(2)
})

it.each(['current', 'same tab', 'storage', 'logout', 'left page', 'pending completion', 'left during completion', 'replaced route'])(
  'owns the automatic callback before waiting for options (%s)', async mode => {
    const options = gate(), handoff = gate()
    let optionReads = 0, identityReads = 0
    const completion = vi.spyOn(axios, 'get').mockImplementation(async () => {
      await handoff.wait
      return { data: { data: { tokens: { access_token: 'fixture-a', refresh_token: 'refresh-a' } } } }
    })
    client.defaults.adapter = async config => {
      if (config.url === '/auth/options') {
        optionReads++
        await options.wait
        return ok(config, { oidc_enabled: true })
      }
      if (config.url !== '/auth/me') throw new Error('unexpected request')
      identityReads++
      return ok(config, alice)
    }
    const router = createRouter({ history: createMemoryHistory(), routes: [
      { path: '/login', name: 'Login', meta: { public: true }, component: LoginView },
      { path: '/usage/team', name: 'UsageTeam', component: { template: '<div>Team</div>' } },
      { path: '/other', name: 'Other', meta: { public: true }, component: { template: '<div>Other</div>' } },
    ] })
    const dispose = installAuthNavigationGuards(router)
    await router.push('/login?oidc=complete&redirect=/usage/team')
    const wrapper = mount(RouterView, { global: { plugins: [pinia, router] } })
    try {
      await flushPromises()
      expect(optionReads).toBe(1)
      expect(completion).not.toHaveBeenCalled()
      if (mode === 'same tab') replaceBrowserSession({ accessToken: 'fixture-b', refreshToken: 'refresh-b' })
      if (mode === 'storage') externalLogin()
      if (mode === 'logout') useAuthStore().logout()
      if (mode === 'left page') await router.push('/other')
      if (mode === 'replaced route') await router.replace('/login?oidc=complete&redirect=/other')
      options.release()
      await flushPromises()
      if (mode === 'pending completion') externalLogin()
      if (mode === 'left during completion') await router.push('/other')
      const before = readBrowserSession()
      handoff.release()
      await flushPromises()
      await flushPromises()
      expect(completion).toHaveBeenCalledTimes(['current', 'pending completion', 'left during completion'].includes(mode) ? 1 : 0)
      expect(identityReads).toBe(mode === 'current' ? 1 : 0)
      if (mode !== 'current') expect(readBrowserSession()).toEqual(before)
      else expect(useAuthStore().user).toEqual(alice)
      expect(router.currentRoute.value.name).toBe(mode === 'current' ? 'UsageTeam' : mode.startsWith('left') ? 'Other' : 'Login')
    } finally {
      wrapper.unmount()
      dispose()
    }
  })
