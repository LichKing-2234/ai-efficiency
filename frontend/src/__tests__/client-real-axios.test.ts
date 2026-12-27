import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import axios from 'axios'
import type { AxiosAdapter, InternalAxiosRequestConfig } from 'axios'
import client from '@/api/client'
import { adoptCurrentRelayAccounts, applyRelayAccountConfiguration, executeRelayMappingRepair, confirmRelayPlanningRecovery, executeRelayMappingRenewal } from '@/api/relayPlanning'
import {
  clearBrowserSession,
  readBrowserSession,
  replaceBrowserSession,
} from '@/auth/browserSession'

type Deferred<T> = {
  promise: Promise<T>
  resolve: (value: T) => void
}

function deferred<T>(): Deferred<T> {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((resolvePromise) => {
    resolve = resolvePromise
  })
  return { promise, resolve }
}

function refreshResponse(accessToken: string, refreshToken: string) {
  return {
    data: {
      data: {
        tokens: {
          access_token: accessToken,
          refresh_token: refreshToken,
        },
      },
    },
  }
}

function testToken(lifetimeSeconds: number) {
  const payload = btoa(JSON.stringify({ exp: Math.floor(Date.now() / 1000) + lifetimeSeconds }))
    .replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
  return `header.${payload}.test`
}

function ok(config: InternalAxiosRequestConfig) {
  return { status: 200, statusText: 'OK', headers: {}, config, data: { ok: true } }
}

function unauthorized(config: InternalAxiosRequestConfig) {
  return Object.assign(new Error('unauthorized'), {
    config,
    response: {
      status: 401,
      statusText: 'Unauthorized',
      headers: {},
      config,
      data: null,
    },
  })
}

describe('real Axios retry adapter boundary', () => {
  const originalAdapter = client.defaults.adapter
  const requestInterceptors: number[] = []

  beforeEach(() => {
    localStorage.clear()
    clearBrowserSession()
  })

  afterEach(() => {
    while (requestInterceptors.length) {
      client.interceptors.request.eject(requestInterceptors.pop()!)
    }
    client.defaults.adapter = originalAdapter
    vi.restoreAllMocks()
  })

  it('refreshes once before dispatching parallel usage reads and sends a pending write only once', async () => {
    const session = replaceBrowserSession({ accessToken: testToken(-60), refreshToken: 'refresh-a' })
    const refresh = vi.spyOn(axios, 'post').mockResolvedValue(refreshResponse('token-a2', 'refresh-a2'))
    const adapter = vi.fn<AxiosAdapter>(async (config) => {
      if (config.headers.Authorization !== 'Bearer token-a2') throw unauthorized(config)
      return ok(config)
    })
    client.defaults.adapter = adapter
    const reads = ['/auth/me', '/user/usage/dashboard', '/user/team-usage/scope', '/work-items/counts']

    await Promise.all([...reads.map(url => client.get(url)), client.post('/changes', { value: 1 })])

    expect(refresh).toHaveBeenCalledTimes(1)
    expect(adapter).toHaveBeenCalledTimes(reads.length + 1)
    expect(adapter.mock.calls.filter(([req]) => req.method === 'post')).toHaveLength(1)
    expect(readBrowserSession().generation).toBe(session.generation)
  })

  it.each(['renewal/execute', 'accounts/adopt'])('never replays %s after a 401', async action => {
    replaceBrowserSession({ accessToken: testToken(600), refreshToken: 'refresh-a' })
    const refresh = vi.spyOn(axios, 'post').mockResolvedValue(refreshResponse('token-b', 'refresh-b'))
    const adapter = vi.fn<AxiosAdapter>(async config => { throw unauthorized(config) })
    client.defaults.adapter = adapter
    const request = action === 'accounts/adopt' ? adoptCurrentRelayAccounts(1) : executeRelayMappingRenewal(1, {
      renewal_days: 90, members: [{ user_id: 2, target_group_id: 3, planned_action: 'extend' }],
      expected_relationship_fingerprint: 'review', operation_key: 'once', retry: false,
    })
    await expect(request).rejects.toBeDefined()
    expect(adapter).toHaveBeenCalledTimes(1)
    expect(adapter.mock.calls[0][0].url).toBe(`/admin/relay-planning/mappings/1/${action}`)
    expect(refresh).not.toHaveBeenCalled()
  })

  it('never replays confirmed subscription repairs on a server 401', async () => {
    replaceBrowserSession({ accessToken: testToken(600), refreshToken: 'refresh-a' })
    const refresh = vi.spyOn(axios, 'post').mockResolvedValue(refreshResponse('token-b', 'refresh-b'))
    const adapter = vi.fn<AxiosAdapter>(async config => { throw unauthorized(config) })
    client.defaults.adapter = adapter
    await expect(executeRelayMappingRepair(1, {
      expected_relationship_fingerprint: 'review', item_ids: ['25'], operation_key: 'once',
    })).rejects.toBeDefined()
    expect(adapter).toHaveBeenCalledTimes(1)
    expect(adapter.mock.calls[0][0].url).toBe('/admin/relay-planning/mappings/1/repair/execute')
    expect(refresh).not.toHaveBeenCalled()
  })

  it('sends an account copy only once even if the server returns 401', async () => {
    replaceBrowserSession({ accessToken: testToken(600), refreshToken: 'refresh-a' })
    const refresh = vi.spyOn(axios, 'post').mockResolvedValue(refreshResponse('token-b', 'refresh-b'))
    const adapter = vi.fn<AxiosAdapter>(async config => { throw unauthorized(config) })
    client.defaults.adapter = adapter
    await expect(applyRelayAccountConfiguration({
      provider_id: 1, platform: 'composite', baseline_account_id: 11, target_account_ids: [12],
      copy_groups: true, groups_only: true, expected_group_ids: { 11: [42, 41], 12: [43] },
    })).rejects.toBeDefined()
    expect(adapter).toHaveBeenCalledTimes(1)
    expect(adapter.mock.calls[0][0].url).toBe('/admin/relay-planning/account-configurations/apply')
    expect(refresh).not.toHaveBeenCalled()
  })

  it.each([true, false])('avoids a 401 replay only for repair recovery (repair: %s)', async repair => {
    replaceBrowserSession({ accessToken: testToken(600), refreshToken: 'refresh-a' })
    vi.spyOn(axios, 'post').mockResolvedValue(refreshResponse('token-b', 'refresh-b'))
    const adapter = vi.fn<AxiosAdapter>(async config => { throw unauthorized(config) })
    client.defaults.adapter = adapter
    await expect(confirmRelayPlanningRecovery(17, {
      direction: 'resume', expected_baseline_revisions: { '1': 1 }, expected_relationship_fingerprint: 'review',
    }, repair)).rejects.toBeDefined()
    expect(adapter).toHaveBeenCalledTimes(repair ? 1 : 2)
  })

  it('uses the already rotated token for a late 401 without another refresh', async () => {
    replaceBrowserSession({ accessToken: 'token-a', refreshToken: 'refresh-a' })
    const refresh = vi.spyOn(axios, 'post').mockResolvedValue(refreshResponse('token-a2', 'refresh-a2'))
    const delayed = deferred<void>()
    const started = deferred<void>()
    client.defaults.adapter = async (config) => {
      if (config.headers.Authorization === 'Bearer token-a') {
        if (config.url === '/slow') {
          started.resolve()
          await delayed.promise
        }
        throw unauthorized(config)
      }
      return ok(config)
    }
    const slow = client.get('/slow')
    await started.promise
    await client.get('/fast')
    delayed.resolve()
    await slow
    expect(refresh).toHaveBeenCalledTimes(1)
  })

  it.each([
    ['network interruption', { code: 'ERR_NETWORK' }],
    ['timeout', { code: 'ECONNABORTED' }],
    ['server failure', { response: { status: 503 } }],
  ])('retains credentials and holds the write on a refresh %s', async (_, failure) => {
    const session = replaceBrowserSession({ accessToken: testToken(-60), refreshToken: 'refresh-a' })
    vi.spyOn(axios, 'post').mockRejectedValue(failure)
    const adapter = vi.fn<AxiosAdapter>(async config => ok(config))
    client.defaults.adapter = adapter
    await expect(client.post('/changes', {})).rejects.toBeDefined()
    expect(adapter).not.toHaveBeenCalled()
    expect(readBrowserSession()).toEqual(session)
  })

  it('expires rejected credentials before dispatch and does not retry a refreshed request on 401', async () => {
    replaceBrowserSession({ accessToken: testToken(-60), refreshToken: 'refresh-a' })
    const refresh = vi.spyOn(axios, 'post').mockRejectedValueOnce({ response: { status: 401 } })
    const adapter = vi.fn<AxiosAdapter>(async config => { throw unauthorized(config) })
    client.defaults.adapter = adapter
    await expect(client.get('/auth/me')).rejects.toBeDefined()
    expect(readBrowserSession().accessToken).toBeNull()
    expect(adapter).not.toHaveBeenCalled()

    replaceBrowserSession({ accessToken: testToken(-60), refreshToken: 'refresh-b' })
    refresh.mockResolvedValueOnce(refreshResponse('token-b2', 'refresh-b2'))
    await expect(client.post('/changes', {})).rejects.toBeDefined()
    expect(adapter).toHaveBeenCalledTimes(1)
    expect(refresh).toHaveBeenCalledTimes(2)
  })

  it('blocks the initial refreshed write when the session changes just before adapter dispatch', async () => {
    replaceBrowserSession({ accessToken: testToken(-60), refreshToken: 'refresh-a' })
    vi.spyOn(axios, 'post').mockResolvedValue(refreshResponse('token-a2', 'refresh-a2'))
    const adapter = vi.fn<AxiosAdapter>(async config => ok(config))
    await expect(client.post('/changes', {}, {
      adapter,
      transformRequest: () => {
        replaceBrowserSession({ accessToken: 'token-b', refreshToken: 'refresh-b' })
        return '{}'
      },
    })).rejects.toBeDefined()
    expect(adapter).not.toHaveBeenCalled()
    expect(readBrowserSession().accessToken).toBe('token-b')
  })

  it('does not retry a late write under another tab’s subsequently refreshed account', async () => {
    replaceBrowserSession({ accessToken: 'token-a', refreshToken: 'refresh-a' })
    const started = deferred<void>()
    const delayed = deferred<void>()
    const adapter = vi.fn<AxiosAdapter>(async config => {
      if (config.headers.Authorization === 'Bearer token-a') {
        started.resolve()
        await delayed.promise
        throw unauthorized(config)
      }
      return ok(config)
    })
    client.defaults.adapter = adapter
    const write = client.post('/changes', {})
    await started.promise
    localStorage.setItem('token', testToken(-60))
    localStorage.setItem('refresh_token', 'refresh-b')
    vi.spyOn(axios, 'post').mockResolvedValue(refreshResponse('token-b2', 'refresh-b2'))
    await client.get('/auth/me')
    delayed.resolve()
    await expect(write).rejects.toBeDefined()
    expect(adapter).toHaveBeenCalledTimes(2)
    expect(readBrowserSession().accessToken).toBe('token-b2')
  })

  it('does not overwrite credentials replaced in another tab during preflight', async () => {
    replaceBrowserSession({ accessToken: testToken(-60), refreshToken: 'refresh-a' })
    const refresh = deferred<ReturnType<typeof refreshResponse>>()
    vi.spyOn(axios, 'post').mockReturnValue(refresh.promise)
    const adapter = vi.fn<AxiosAdapter>(async config => ok(config))
    const pending = client.post('/changes', {}, { adapter })
    await vi.waitFor(() => expect(axios.post).toHaveBeenCalledTimes(1))
    localStorage.setItem('token', 'token-b')
    localStorage.setItem('refresh_token', 'refresh-b')
    refresh.resolve(refreshResponse('token-a2', 'refresh-a2'))
    await expect(pending).rejects.toBeDefined()
    expect(adapter).not.toHaveBeenCalled()
    expect(readBrowserSession()).toMatchObject({ accessToken: 'token-b', refreshToken: 'refresh-b' })
  })

  it('keeps a cancelled write out of the adapter without cancelling the shared refresh', async () => {
    replaceBrowserSession({ accessToken: testToken(5), refreshToken: 'refresh-a' })
    const refresh = deferred<ReturnType<typeof refreshResponse>>()
    vi.spyOn(axios, 'post').mockReturnValue(refresh.promise)
    const adapter = vi.fn<AxiosAdapter>(async config => ok(config))
    const controller = new AbortController()
    const write = client.post('/changes', {}, { adapter, signal: controller.signal })
    const read = client.get('/scope', { adapter })
    await vi.waitFor(() => expect(axios.post).toHaveBeenCalledTimes(1))
    controller.abort()
    refresh.resolve(refreshResponse('token-a2', 'refresh-a2'))
    await expect(write).rejects.toMatchObject({ code: 'ERR_CANCELED' })
    await expect(read).resolves.toMatchObject({ data: { ok: true } })
    expect(adapter).toHaveBeenCalledTimes(1)
    expect(adapter.mock.calls[0][0].method).toBe('get')
  })

  it('does not pre-refresh public auth calls, fresh JWTs or malformed token payloads', async () => {
    const refresh = vi.spyOn(axios, 'post')
    client.defaults.adapter = async config => ok(config)
    replaceBrowserSession({ accessToken: testToken(-60), refreshToken: 'refresh-a' })
    await client.get('/auth/options')
    await client.post('/auth/login', {})
    for (const accessToken of [testToken(3600), 'token.?.payload']) {
      replaceBrowserSession({ accessToken, refreshToken: 'refresh-b' })
      await client.get('/auth/me')
    }
    expect(refresh).not.toHaveBeenCalled()
  })

  it.each([
    {
      name: 'replacement login B',
      invalidate: () => replaceBrowserSession({ accessToken: 'token-b', refreshToken: 'refresh-b' }),
      expectedToken: 'token-b',
    },
    {
      name: 'logout',
      invalidate: () => clearBrowserSession(),
      expectedToken: null,
    },
  ])('blocks an A retry when $name lands after interceptor validation but before adapter dispatch', async ({
    invalidate,
    expectedToken,
  }) => {
    const refresh = deferred<ReturnType<typeof refreshResponse>>()
    replaceBrowserSession({ accessToken: 'token-a', refreshToken: 'refresh-a' })
    const generationA = readBrowserSession().generation
    const adapter = vi.fn<AxiosAdapter>((config) => {
      if (adapter.mock.calls.length === 1) {
        return Promise.reject(unauthorized(config))
      }
      return Promise.resolve({
        status: 200,
        statusText: 'OK',
        headers: {},
        config,
        data: { ok: true },
      })
    })
    client.defaults.adapter = adapter
    vi.spyOn(axios, 'post').mockReturnValue(refresh.promise as any)
    const interceptor = client.interceptors.request.use((config) => {
      if ((config as InternalAxiosRequestConfig & { _retry?: boolean })._retry) {
        queueMicrotask(() => queueMicrotask(invalidate))
      }
      return config
    })
    requestInterceptors.push(interceptor)

    const request = client.get('/repos')
    await vi.waitFor(() => expect(axios.post).toHaveBeenCalledTimes(1))
    refresh.resolve(refreshResponse('token-a2', 'refresh-a2'))

    const outcome = await request.then(
      (value) => ({ value }),
      (error) => ({ error }),
    )

    expect(outcome).toHaveProperty('error')
    expect(adapter).toHaveBeenCalledTimes(1)
    expect(readBrowserSession().accessToken).toBe(expectedToken)
    expect(readBrowserSession().generation).not.toBe(generationA)
  })

  it('dispatches one legal same-generation A to A2 retry through the custom adapter', async () => {
    replaceBrowserSession({ accessToken: 'token-a', refreshToken: 'refresh-a' })
    const generationA = readBrowserSession().generation
    const adapter = vi.fn<AxiosAdapter>((config) => {
      if (adapter.mock.calls.length === 1) {
        return Promise.reject(unauthorized(config))
      }
      return Promise.resolve({
        status: 200,
        statusText: 'OK',
        headers: {},
        config,
        data: { ok: true },
      })
    })
    client.defaults.adapter = adapter
    vi.spyOn(axios, 'post').mockResolvedValue(refreshResponse('token-a2', 'refresh-a2') as any)

    await expect(client.get('/repos')).resolves.toMatchObject({ data: { ok: true } })

    expect(adapter).toHaveBeenCalledTimes(2)
    const retryConfig = adapter.mock.calls[1][0] as InternalAxiosRequestConfig & { _authGeneration?: number }
    expect(retryConfig._authGeneration).toBe(generationA)
    expect(retryConfig.headers.Authorization).toBe('Bearer token-a2')
    expect(readBrowserSession()).toEqual({
      generation: generationA,
      accessToken: 'token-a2',
      refreshToken: 'refresh-a2',
    })
  })
})
