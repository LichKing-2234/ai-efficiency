import axios from 'axios'
import type { AxiosAdapter, InternalAxiosRequestConfig } from 'axios'
import {
  expireBrowserSession,
  isAccessTokenExpiring,
  onBrowserSessionTransition,
  readBrowserSession,
  rotateBrowserSession,
  sameBrowserSession,
} from '@/auth/browserSession'
import type { BrowserSessionSnapshot } from '@/auth/browserSession'

const apiBaseURL = import.meta.env.VITE_API_URL || '/api/v1'

const client = axios.create({
  baseURL: apiBaseURL,
  timeout: 45000,
  headers: {
    'Content-Type': 'application/json',
  },
})

declare module 'axios' {
  interface AxiosRequestConfig {
    /** Refresh expiring credentials before dispatch, but never resend this request. */
    skipAuthReplay?: boolean
    /** Opt-in operation lifetime, checked before auth, adapter dispatch and retry. */
    isRequestCurrent?: () => boolean
  }
}

type AuthenticatedRequestConfig = InternalAxiosRequestConfig & {
  _authGeneration?: number
  _retry?: boolean
}

type RefreshFlight = {
  session: BrowserSessionSnapshot
  promise: Promise<string | null>
}

let refreshFlight: RefreshFlight | null = null
// Keep the actual dispatched pair out of Axios config and error logging.
const teamRetries = new WeakMap<InternalAxiosRequestConfig, BrowserSessionSnapshot>()
const guardedAdapters = new WeakMap<AxiosAdapter, AxiosAdapter>()
let latestRotation: { from: string | null; to: string | null } | null = null
onBrowserSessionTransition(({ kind, previous, current }) => {
  latestRotation = kind === 'rotate' ? { from: previous.accessToken, to: current.accessToken } : null
})

// The existing transition record is reset on session replacement or exit.
// Consumers only need to know if a cached profile may predate a renewal.
export function hasObservedSessionRotation() {
  return latestRotation !== null
}

function isCredentialAuthEndpoint(url?: string) {
  if (!url) {
    return false
  }
  return url.startsWith('/auth/options') || url.startsWith('/auth/login')
    || url.startsWith('/auth/refresh') || url.startsWith('/auth/dev-login')
}

function assertCurrent(config: AuthenticatedRequestConfig) {
  if (config.isRequestCurrent && !config.isRequestCurrent()) {
    throw new Error('request owner is no longer current')
  }
}

// An owned request can still be waiting between binding and dispatch when
// the session rotates. Only accept the exact transition observed in this tab.
// The owner guard and generation check still apply to every attempt.
function matchesAuthorization(config: AuthenticatedRequestConfig, expected: unknown, session: BrowserSessionSnapshot) {
  return expected === `Bearer ${session.accessToken}` || (
    !!config.isRequestCurrent && !!latestRotation?.from &&
    expected === `Bearer ${latestRotation.from}` && latestRotation.to === session.accessToken
  )
}

function guardAdapter(config: AuthenticatedRequestConfig) {
  const expectedGeneration = config._authGeneration
  const expectedAuthorization = config.headers.Authorization
  // A legitimate 401 retry has a new Authorization header. Wrap the original
  // adapter once for this attempt, never the stale attempt's guard.
  const adapter = (typeof config.adapter === 'function' && guardedAdapters.get(config.adapter))
    || axios.getAdapter(config.adapter)
  const guardedAdapter: AxiosAdapter = (adapterConfig) => {
    assertCurrent(config)
    const session = readBrowserSession()
    if (
      expectedGeneration === undefined
      || session.generation !== expectedGeneration
      || !matchesAuthorization(config, expectedAuthorization, session)
      || !session.accessToken
    ) {
      throw new Error('authenticated retry session is no longer current')
    }
    // As with a pre-dispatch refresh, do not replay a write after adopting
    // the fresh token on its first send.
    if (expectedAuthorization !== `Bearer ${session.accessToken}`) config._retry = true
    adapterConfig.headers.Authorization = `Bearer ${session.accessToken}`
    if (config._retry && config.isRequestCurrent && /^\/user\/(?:team-accounts|team-usage)(?:\/|$)/.test(config.url ?? '')) {
      teamRetries.set(adapterConfig, session)
    }
    return adapter(adapterConfig)
  }
  guardedAdapters.set(guardedAdapter, adapter)
  config.adapter = guardedAdapter
}

async function refreshAccessToken(captured: BrowserSessionSnapshot): Promise<string | null> {
  if (!captured.refreshToken) {
    return null
  }

  const res = await axios.post(
    `${apiBaseURL}/auth/refresh`,
    {
      refresh_token: captured.refreshToken,
    },
    { timeout: 45000 }
  )
  const data = res.data?.data
  const accessToken = data?.tokens?.access_token || data?.token
  if (!accessToken) {
    throw new Error('refresh response missing access token')
  }
  const refreshToken = data?.tokens?.refresh_token || data?.refresh_token || captured.refreshToken
  if (!sameBrowserSession(captured, readBrowserSession())) return null
  const rotated = rotateBrowserSession(captured.generation, { accessToken, refreshToken })
  return rotated?.accessToken ?? null
}

function sharedRefresh(session: BrowserSessionSnapshot) {
  if (refreshFlight && sameBrowserSession(refreshFlight.session, session)) return refreshFlight.promise

  const promise = refreshAccessToken(session).catch((error) => {
    const status = error?.response?.status
    if ((status === 400 || status === 401 || status === 403) && sameBrowserSession(session, readBrowserSession())) {
      expireBrowserSession(session.generation)
    }
    // Do not forward the refresh request (including its credentials) or turn
    // a transport failure into an authentication failure in /auth/me.
    throw new Error('Session refresh failed')
  }).finally(() => {
    if (refreshFlight?.promise === promise) refreshFlight = null
  })
  refreshFlight = { session, promise }
  return promise
}

function afterRefresh(config: AuthenticatedRequestConfig, token: string | null) {
  assertCurrent(config)
  const session = readBrowserSession()
  if (!token || !session.accessToken || config._authGeneration !== session.generation
    || !matchesAuthorization(config, `Bearer ${token}`, session)) {
    throw new Error('authenticated request session is no longer current')
  }
  config._retry = true
  config.headers.Authorization = `Bearer ${session.accessToken}`
  guardAdapter(config)
  return config
}

client.interceptors.request.use((config: AuthenticatedRequestConfig) => {
  assertCurrent(config)
  const session = readBrowserSession()
  if (config._retry) {
    if (!matchesAuthorization(config, config.headers.Authorization, session)) {
      throw new Error('authenticated retry session is no longer current')
    }
    return afterRefresh(config, session.accessToken)
  }

  if (session.accessToken) {
    config.headers.Authorization = `Bearer ${session.accessToken}`
    config._authGeneration = session.generation
    if (session.refreshToken && !isCredentialAuthEndpoint(config.url)
      && (isAccessTokenExpiring(session.accessToken) || (refreshFlight && sameBrowserSession(refreshFlight.session, session)))) {
      return sharedRefresh(session).then(token => afterRefresh(config, token))
    }
  }
  if (config.isRequestCurrent) guardAdapter(config)
  return config
})

client.interceptors.response.use(
  (response) => response,
  async (error) => {
    const originalRequest = error.config as AuthenticatedRequestConfig | undefined
    const capturedGeneration = originalRequest?._authGeneration
    if (
      error.response?.status !== 401
      || !originalRequest
      || capturedGeneration === undefined
      || isCredentialAuthEndpoint(originalRequest.url)
      || originalRequest.skipAuthReplay
    ) {
      return Promise.reject(error)
    }

    if (originalRequest._retry) {
      const dispatched = teamRetries.get(originalRequest)
      if (dispatched) {
        assertCurrent(originalRequest)
        if (!sameBrowserSession(dispatched, readBrowserSession())) {
          // A stale 401 is not evidence that this member lost access.
          throw new Error('authenticated retry session is no longer current')
        }
        const data = error.response.data
        if (data?.code === 401 && data.message === 'invalid or expired token') {
          expireBrowserSession(dispatched.generation)
        }
      }
      return Promise.reject(error)
    }
    assertCurrent(originalRequest)
    const captured = readBrowserSession()
    if (captured.generation !== capturedGeneration || !captured.accessToken) {
      return Promise.reject(error)
    }
    // An earlier concurrent 401 may already have completed a refresh. Only
    // reuse a rotation witnessed by this session, never an unrelated login.
    const sent = originalRequest.headers.Authorization
    const late = sent !== `Bearer ${captured.accessToken}`
    if (late && (latestRotation?.to !== captured.accessToken || sent !== `Bearer ${latestRotation.from}`)) {
      throw new Error('authenticated request session is no longer current')
    }
    if (!captured.refreshToken) {
      expireBrowserSession(capturedGeneration)
      return Promise.reject(error)
    }
    const token = late ? captured.accessToken : await sharedRefresh(captured)
    return client(afterRefresh(originalRequest, token))
  },
)

export default client

// Durable Relay relationship operations keep running after the browser request
// deadline, so a client-side timeout only means the response was abandoned, not
// that the operation failed.
export function isRequestTimeout(error: unknown): boolean {
  const typed = error as { code?: string; message?: string } | null | undefined
  if (!typed) return false
  if (typed.code === 'ECONNABORTED' || typed.code === 'ETIMEDOUT') return true
  return /timeout of \d+ms exceeded/i.test(typed.message ?? '')
}

// A changed connection can drop the response even after the server commits.
export function isNetworkInterruption(error: unknown): boolean {
  const e = error as { response?: unknown; code?: string; message?: string } | null
  return !!e && !e.response && (isRequestTimeout(e) || e.code === 'ERR_NETWORK'
    || /^(?:network error|net::ERR_NETWORK_CHANGED)$/i.test(e.message ?? ''))
}
