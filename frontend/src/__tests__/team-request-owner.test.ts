import { afterEach, expect, it, vi } from 'vitest'
import { defineComponent } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import DashboardView from '@/views/DashboardView.vue'
import { useTeamAccountLogin } from '@/composables/useTeamAccountLogin'
import { createPinia } from 'pinia'
import { flushPromises, mount } from '@vue/test-utils'
import { ElMessage } from 'element-plus'
import axios, { type AxiosAdapter } from 'axios'
import client from '@/api/client'
import { transferTeamAccount } from '@/api/teamAccounts'
import { clearBrowserSession, readBrowserSession, replaceBrowserSession, rotateBrowserSession } from '@/auth/browserSession'
import TeamAccountTransferDialog from '@/components/team-accounts/TeamAccountTransferDialog.vue'
import TeamAccountUserPicker from '@/components/team-accounts/TeamAccountUserPicker.vue'
import { cleanupTeleportedContent, withTeleportedContent } from './helpers/teleport'

vi.mock('@/components/AppLayout.vue', () => ({ default: { template: '<main><slot /></main>' } }))

const original = client.defaults.adapter
afterEach(() => {
  cleanupTeleportedContent()
  client.defaults.adapter = original
  vi.restoreAllMocks()
})

it.each(['replace', 'storage', 'dispose', 'rotate', 'stable',
  'dispatch-rotate', 'dispatch-replace', 'dispatch-logout', 'dispatch-storage', 'dispatch-dispose'])('checks the transfer owner at actual Axios dispatch (%s)', async mode => {
  const session = replaceBrowserSession({ accessToken: 'fixture-a', refreshToken: null })
  const success = vi.spyOn(ElMessage, 'success').mockImplementation(() => undefined as any)
  const writes: string[] = []
  const adapter: AxiosAdapter = async config => {
    if (config.method === 'post') {
      expect(config.url).toBe('/user/team-accounts/71/transfer')
      expect(JSON.parse(config.data)).toEqual({ new_owner_user_id: 2 })
      const auth = config.headers.Authorization
      writes.push(auth === 'Bearer fixture-b' ? 'B' : auth === 'Bearer fixture-rotated'
        ? 'rotated A' : auth === 'Bearer fixture-a' ? 'A' : 'unknown')
    }
    return { config, status: 200, statusText: 'OK', headers: {}, data: { data: { transferred: true, items: [] } } }
  }
  client.defaults.adapter = adapter
  const wrapper = withTeleportedContent(mount(TeamAccountTransferDialog, {
    props: { modelValue: true, account: { id: 71, name: 'Alpha', owner_user_id: 1 } as any },
    global: { plugins: [createPinia()] },
  }))
  await flushPromises()
  wrapper.findComponent(TeamAccountUserPicker).vm.$emit('update:modelValue', 2)
  await wrapper.get('[data-testid="team-account-transfer-confirm-input"]').setValue('Alpha')
  const submit = wrapper.get('[data-testid="team-account-transfer-submit"]').element as HTMLButtonElement
  expect(submit.disabled).toBe(false)
  submit.click()
  if (mode === 'replace') replaceBrowserSession({ accessToken: 'fixture-b', refreshToken: null })
  if (mode === 'storage') localStorage.setItem('token', 'fixture-b')
  if (mode === 'dispose') wrapper.unmount()
  // The request interceptor runs before this microtask, the adapter after.
  if (mode.startsWith('dispatch-')) queueMicrotask(() => {
    if (mode === 'dispatch-rotate') rotateBrowserSession(session.generation, { accessToken: 'fixture-rotated', refreshToken: null })
    if (mode === 'dispatch-storage') localStorage.setItem('token', 'fixture-b')
    if (mode === 'dispatch-replace') replaceBrowserSession({ accessToken: 'fixture-b', refreshToken: null })
    if (mode === 'dispatch-logout') clearBrowserSession()
    if (mode === 'dispatch-dispose') wrapper.unmount()
  })
  if (mode === 'rotate') rotateBrowserSession(session.generation, { accessToken: 'fixture-rotated', refreshToken: null })
  await flushPromises()
  const active = mode === 'stable' || mode.endsWith('rotate')
  expect(writes).toEqual(active ? [mode.endsWith('rotate') ? 'rotated A' : 'A'] : [])
  expect(success).toHaveBeenCalledTimes(active ? 1 : 0)
})

it.each(['refresh', 'unmount', 'replace', 'failed refresh'])('binds the single 401 retry to its original owner: %s', async mode => {
  const initial = replaceBrowserSession({ accessToken: 'fixture-a', refreshToken: 'fixture-refresh' })
  let active = true
  const owner = () => active && readBrowserSession().generation === initial.generation
  let finish!: () => void
  const refresh = vi.spyOn(axios, 'post').mockImplementationOnce(async () => {
    await new Promise<void>(resolve => { finish = resolve })
    if (mode === 'failed refresh') throw new Error('offline')
    return { data: { data: { tokens: { access_token: 'fixture-next', refresh_token: 'fixture-next-refresh' } } } }
  })
  const attempts: string[] = []
  client.defaults.adapter = async config => {
    if (!attempts.length) {
      attempts.push(config.headers.Authorization === 'Bearer fixture-a' ? 'A' : 'unexpected')
      throw Object.assign(new Error('unauthorized'), { config, response: { status: 401 } })
    }
    attempts.push(config.headers.Authorization === 'Bearer fixture-next' ? 'rotated A' : 'unexpected')
    return { config, status: 200, statusText: 'OK', headers: {}, data: { data: { transferred: true } } }
  }
  const pending = transferTeamAccount(71, 2, owner)
  await flushPromises()
  expect(refresh).toHaveBeenCalledTimes(1)
  if (mode === 'unmount') active = false
  if (mode === 'replace') replaceBrowserSession({ accessToken: 'fixture-b', refreshToken: null })
  finish()
  if (mode === 'refresh') await expect(pending).resolves.toBeDefined()
  else await expect(pending).rejects.toBeDefined()
  expect(attempts).toEqual(mode === 'refresh' ? ['A', 'rotated A'] : ['A'])
  if (mode === 'replace') expect(readBrowserSession().accessToken === 'fixture-b').toBe(true)
})

it('does not dispatch after the owner changes during request transformation', async () => {
  replaceBrowserSession({ accessToken: 'fixture-a', refreshToken: null })
  let active = true
  const adapter = vi.fn<AxiosAdapter>()
  await expect(client.post('/user/team-accounts/71/transfer', {}, {
    adapter, isRequestCurrent: () => active,
    transformRequest: [data => { active = false; return data }],
  })).rejects.toThrow('owner')
  expect(adapter).not.toHaveBeenCalled()
})

it.each(['stable', 'rotate', 'replace', 'storage', 'unmount'])('binds both dashboard scope requests before the interceptor (%s)', async mode => {
  replaceBrowserSession({ accessToken: 'fixture-a', refreshToken: null })
  const sent: string[] = []
  client.defaults.adapter = async config => {
    const expected = mode === 'rotate' ? 'Bearer rotated' : mode === 'replace' ? 'Bearer fixture-b' : 'Bearer fixture-a'
    sent.push(config.headers.Authorization === expected ? config.url! : 'different identity')
    return { config, status: 200, statusText: 'OK', headers: {},
      data: { data: { is_representative: true, departments: [], account_count: 1 } } }
  }
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/usage', name: 'Usage', component: DashboardView, children: [
      { path: 'team', name: 'UsageTeam', component: { template: '<main>Team</main>' } },
    ] },
  ] })
  await router.push('/usage/team')
  const wrapper = withTeleportedContent(mount(RouterView, { global: { plugins: [createPinia(), router] } }))
  if (mode === 'storage') localStorage.setItem('token', 'fixture-b')
  if (mode === 'rotate') rotateBrowserSession(readBrowserSession().generation, { accessToken: 'rotated', refreshToken: null })
  if (mode === 'replace') replaceBrowserSession({ accessToken: 'fixture-b', refreshToken: null })
  if (mode === 'unmount') wrapper.unmount()
  await flushPromises()
  const pair = ['/user/owner-accounts/scope', '/user/team-usage/scope']
  expect(sent.sort()).toEqual(['stable', 'rotate', 'replace'].includes(mode) ? pair : [])
})

it.each(['before', 'between', 'switch'])('keeps the account sign-in bound during a parallel 401 rotation (%s)', async mode => {
  replaceBrowserSession({ accessToken: 'fixture-a', refreshToken: 'fixture-refresh' })
  const error = vi.spyOn(ElMessage, 'error').mockImplementation(() => undefined as any)
  let start!: () => Promise<void>
  withTeleportedContent(mount(defineComponent({ setup() {
    const { loginAs } = useTeamAccountLogin()
    start = () => loginAs({ id: 71, name: 'Alpha' } as any)
    return () => null
  } }), { global: { plugins: [createPinia()] } }))
  let releaseCredentials!: () => void
  let rotate!: () => void
  const loginHeaders: string[] = []
  client.defaults.adapter = async config => {
    if (config.url === '/background' && config.headers.Authorization === 'Bearer fixture-a') {
      throw Object.assign(new Error('unauthorized'), { config, response: { status: 401 } })
    }
    let data: unknown = {}
    if (config.url?.endsWith('/credentials')) {
      await new Promise<void>(resolve => { releaseCredentials = resolve })
      data = { username: 'alice', password: 'test-password' }
    }
    if (config.url === '/auth/login') {
      loginHeaders.push(config.headers.Authorization === 'Bearer rotated' ? 'rotated' : 'unexpected')
      data = { token: 'fixture-team' }
    }
    return { config, status: 200, statusText: 'OK', headers: {}, data: { data } }
  }
  const refresh = vi.spyOn(axios, 'post').mockImplementationOnce(() => new Promise(resolve => {
    rotate = () => resolve({ data: { data: { tokens: { access_token: 'rotated', refresh_token: 'rotated-refresh' } } } })
  }))
  const post = client.post.bind(client)
  vi.spyOn(client, 'post').mockImplementation((url, ...args) => {
    const response = post(url, ...args)
    if (url === '/auth/login' && mode !== 'before') {
      if (mode === 'switch') replaceBrowserSession({ accessToken: 'fixture-b', refreshToken: null })
      rotate()
    }
    return response
  })
  const action = start()
  await flushPromises()
  const background = client.get('/background').catch(() => null)
  await flushPromises()
  if (mode === 'before') {
    rotate()
    await background
  }
  releaseCredentials()
  await Promise.all([action, background])
  expect(refresh).toHaveBeenCalledTimes(1)
  expect(loginHeaders).toEqual(mode === 'switch' ? [] : ['rotated'])
  expect(readBrowserSession().accessToken === (mode === 'switch' ? 'fixture-b' : 'fixture-team')).toBe(true)
  expect(error).not.toHaveBeenCalled()
})

it.each(['rotate', 'revoke', 'unwitnessed', 'new session'])('never replays a write after adapter-time %s', async mode => {
  const originalSession = replaceBrowserSession({ accessToken: 'fixture-a', refreshToken: 'fixture-refresh' })
  let allowed = true
  const refresh = vi.spyOn(axios, 'post').mockRejectedValue(new Error('unexpected second refresh'))
  const attempts: string[] = []
  const adapter: AxiosAdapter = async config => {
    attempts.push(config.headers.Authorization === 'Bearer rotated' ? 'rotated' : 'unexpected')
    throw Object.assign(new Error('rejected'), { config, response: { status: 401 } })
  }
  const pending = client.post('/user/team-accounts/71/transfer', { new_owner_user_id: 2 }, {
    adapter,
    isRequestCurrent: () => allowed,
    transformRequest: [data => {
      if (mode === 'unwitnessed') localStorage.setItem('token', 'rotated')
      else if (mode === 'new session') replaceBrowserSession({ accessToken: 'fixture-a', refreshToken: null })
      else rotateBrowserSession(originalSession.generation, { accessToken: 'rotated', refreshToken: 'next-refresh' })
      if (mode === 'revoke') allowed = false
      return JSON.stringify(data)
    }],
  })
  await expect(pending).rejects.toBeDefined()
  expect(attempts).toEqual(mode === 'rotate' ? ['rotated'] : [])
  expect(refresh).not.toHaveBeenCalled()
})
