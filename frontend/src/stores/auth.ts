import { defineStore } from 'pinia'
import { computed, onScopeDispose, ref } from 'vue'
import { completeOIDC as apiCompleteOIDC, devLogin as apiDevLogin, getMe, login as apiLogin } from '@/api/auth'
import { resetSessionResources } from '@/stores/sessionResources'
import {
  captureSessionOwner,
  clearBrowserSession,
  expireBrowserSession,
  onBrowserSessionTransition,
  readBrowserSession,
  replaceBrowserSession,
} from '@/auth/browserSession'
import { clearImpersonationReturn } from '@/auth/impersonation'
import type { AuthTokenPayload } from '@/api/auth'
import type { User, LoginRequest } from '@/types'

export class LoginProfileError extends Error {}

export const useAuthStore = defineStore('auth', () => {
  const user = ref<User | null>(null)
  const tokenValue = ref<string | null>(readBrowserSession().accessToken)
  let currentUserRequest: CurrentUserRequest | null = null
  let latestProfileRead: Promise<User | null> | null = null
  let identityCurrent = captureSessionOwner()
  let loginAttempt = 0

  const stopSessionTransition = onBrowserSessionTransition((event) => {
    tokenValue.value = event.current.accessToken
    if (event.kind !== 'rotate' || !identityCurrent()) {
      identityCurrent = captureSessionOwner()
      user.value = null
      currentUserRequest = null
      latestProfileRead = null
      resetSessionResources()
    }
  })
  onScopeDispose(stopSessionTransition)

  const token = computed<string | null>({
    get: () => tokenValue.value,
    set: (value) => {
      if (value) {
        replaceBrowserSession({ accessToken: value, refreshToken: null })
      } else {
        clearBrowserSession()
      }
    },
  })

  const isAuthenticated = computed(() => !!token.value)
  const isAdmin = computed(() => user.value?.role === 'admin')

  async function installLoginPayload(payload: AuthTokenPayload, attempt: number, formActive?: () => boolean): Promise<User | null> {
    const accessToken = payload.tokens?.access_token || payload.token
    const refreshToken = payload.tokens?.refresh_token || payload.refresh_token || null
    if (!accessToken) {
      throw new Error('login response missing access token')
    }

    // A normal sign-in starts clean; a leftover impersonation link must not
    // survive across accounts.
    clearImpersonationReturn()
    replaceBrowserSession({ accessToken, refreshToken })
    const installed = identityCurrent
    const current = () => installed() && attempt === loginAttempt && (!formActive || formActive())
    const user = formActive ? await requestIdentity(current) : await ensureUser()
    if (!current()) return null
    if (formActive && !user) throw new LoginProfileError()
    if (user) {
      localStorage.removeItem('oidc_logout_requested')
    }
    return user
  }

  async function signIn(
    load: () => Promise<AuthTokenPayload | null | undefined>,
    { oidcCurrent, formActive }: { oidcCurrent?: () => boolean; formActive?: () => boolean } = {},
  ) {
    // A new explicit attempt supersedes an unfinished one. A suppressed
    // OIDC handoff is not a new sign-in attempt.
    const allowed = () => (!formActive || formActive())
      && (!oidcCurrent || (oidcCurrent() && localStorage.getItem('oidc_logout_requested') !== '1'))
    if (!allowed()) return null
    const attempt = ++loginAttempt
    const owner = captureSessionOwner()
    const current = () => attempt === loginAttempt && owner() && allowed()
    try {
      const payload = await load()
      if (!current() || !payload) return null
      return installLoginPayload(payload, attempt, formActive)
    } catch (error) {
      if (current()) throw error
      return null
    }
  }

  function login(req: LoginRequest, formActive = () => true) {
    return signIn(async () => (await apiLogin(req)).data.data, { formActive })
  }

  function devLogin() {
    return signIn(async () => (await apiDevLogin()).data.data)
  }

  function completeOIDC(active = () => true) {
    return signIn(async () => (await apiCompleteOIDC()).data.data, { oidcCurrent: active })
  }

  // Never reuse a cached user or an in-flight /me from a previous tab identity.
  function syncIdentity() {
    if (identityCurrent()) return
    identityCurrent = captureSessionOwner()
    tokenValue.value = readBrowserSession().accessToken
    user.value = null
    currentUserRequest = null
    latestProfileRead = null
    resetSessionResources()
  }

  function fetchMe() {
    return requestIdentity()
  }

  function requestIdentity(formCurrent?: () => boolean): Promise<User | null> {
    syncIdentity()
    const owner = formCurrent ?? identityCurrent
    const captured = readBrowserSession()
    if (!captured.accessToken) {
      user.value = null
      return Promise.resolve(null)
    }
    if (currentUserRequest) {
      return currentUserRequest.promise
    }

    let request!: CurrentUserRequest
    const promise = (async (): Promise<User | null> => {
      try {
        // Only an interactive form login retries transient profile errors.
        // Share both reads in this flight. Never repeat the credential POST.
        const res = await getMe(owner).catch(error => {
          if (formCurrent && owner() && [500, 502, 503, 504].includes(error?.response?.status)) {
            return getMe(owner)
          }
          throw error
        })
        if (!owner()) {
          return null
        }
        const currentUser = res.data.data ?? null
        user.value = currentUser
        return currentUser
      } catch (error: any) {
        if (!owner()) {
          return null
        }
        // A terminal retry can finish after another legitimate rotation.
        // Only its actual bearer may invalidate the still-current identity.
        const sent = error?.config?.headers?.Authorization
        if (sent && sent !== `Bearer ${readBrowserSession().accessToken}`) return null
        user.value = null
        if (error?.response?.status === 401) {
          expireBrowserSession(captured.generation)
        }
        return null
      } finally {
        if (currentUserRequest === request) {
          currentUserRequest = null
        }
      }
    })()
    request = { promise }
    currentUserRequest = request
    latestProfileRead = promise
    return promise
  }

  function ensureUser(): Promise<User | null> {
    syncIdentity()
    if (user.value) {
      return Promise.resolve(user.value)
    }
    if (!readBrowserSession().accessToken) {
      return Promise.resolve(null)
    }
    return fetchMe()
  }

  // A protected view can observe the router's initial attempt even if it
  // finished before the view mounted. An explicit retry uses ensureUser.
  function waitForProfile(): Promise<User | null> {
    syncIdentity()
    return latestProfileRead ?? ensureUser()
  }

  function logout() {
    localStorage.setItem('oidc_logout_requested', '1')
    // Logging out must also drop any impersonated session link so the next
    // sign-in starts clean instead of offering to restore an organization
    // account.
    clearImpersonationReturn()
    clearBrowserSession()
  }

  return { user, token, isAuthenticated, isAdmin, login, devLogin, completeOIDC, logout, fetchMe, ensureUser, waitForProfile }
})

type CurrentUserRequest = {
  promise: Promise<User | null>
}
