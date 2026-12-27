export interface BrowserTokenPair {
  accessToken: string
  refreshToken: string | null
}

export interface BrowserSessionSnapshot {
  generation: number
  accessToken: string | null
  refreshToken: string | null
}

export type BrowserSessionTransitionKind = 'replace' | 'rotate' | 'clear' | 'expire'

export interface BrowserSessionTransition {
  kind: BrowserSessionTransitionKind
  previous: BrowserSessionSnapshot
  current: BrowserSessionSnapshot
}

export interface AuthExpiryEvent {
  expiredGeneration: number
  clearedGeneration: number
}

const TOKEN_KEY = 'token'
const REFRESH_TOKEN_KEY = 'refresh_token'

let generation = 0
let latestAuthExpiry: AuthExpiryEvent | null = null
const transitionListeners = new Set<(event: BrowserSessionTransition) => void>()
const expiryListeners = new Set<(event: AuthExpiryEvent) => void>()

// A different tab may replace storage without advancing our generation.
// Preserve an operation's owner only through rotations witnessed locally
// from the exact pair it owned. No token is decoded or written here.
let observed: { session: BrowserSessionSnapshot } | undefined

export function sameBrowserSession(a: BrowserSessionSnapshot, b: BrowserSessionSnapshot) {
  return a.generation === b.generation && a.accessToken === b.accessToken && a.refreshToken === b.refreshToken
}

function currentOwner() {
  const session = readBrowserSession()
  if (!observed || !sameBrowserSession(observed.session, session)) observed = { session }
  return observed
}

export function captureSessionOwner() {
  const owner = currentOwner()
  return () => owner === currentOwner()
}

function copySnapshot(snapshot: BrowserSessionSnapshot): BrowserSessionSnapshot {
  return { ...snapshot }
}

function persist(snapshot: BrowserSessionSnapshot) {
  if (snapshot.accessToken) {
    localStorage.setItem(TOKEN_KEY, snapshot.accessToken)
  } else {
    localStorage.removeItem(TOKEN_KEY)
  }

  if (snapshot.refreshToken) {
    localStorage.setItem(REFRESH_TOKEN_KEY, snapshot.refreshToken)
  } else {
    localStorage.removeItem(REFRESH_TOKEN_KEY)
  }
}

function transition(
  kind: BrowserSessionTransitionKind,
  previous: BrowserSessionSnapshot,
  current: BrowserSessionSnapshot,
) {
  persist(current)
  if (kind === 'rotate' && observed && sameBrowserSession(observed.session, previous)) {
    observed.session = current
  } else {
    observed = undefined
  }
  for (const listener of transitionListeners) {
    listener({
      kind,
      previous: copySnapshot(previous),
      current: copySnapshot(current),
    })
  }
}

// The unverified expiry only guides request scheduling. The server still validates every request.
export function isAccessTokenExpiring(token: string) {
  const parts = token.split('.')
  if (parts.length !== 3) return false
  try {
    const payload = JSON.parse(atob(parts[1].replace(/-/g, '+').replace(/_/g, '/')))
    return Number.isFinite(payload?.exp) && payload.exp * 1000 <= Date.now() + 15_000
  } catch {
    return false
  }
}

export function readBrowserSession(): BrowserSessionSnapshot {
  return {
    generation,
    accessToken: localStorage.getItem(TOKEN_KEY),
    refreshToken: localStorage.getItem(REFRESH_TOKEN_KEY),
  }
}

export function replaceBrowserSession(tokens: BrowserTokenPair): BrowserSessionSnapshot {
  const previous = readBrowserSession()
  generation += 1
  const current: BrowserSessionSnapshot = {
    generation,
    accessToken: tokens.accessToken,
    refreshToken: tokens.refreshToken,
  }
  transition('replace', previous, current)
  return copySnapshot(current)
}

export function rotateBrowserSession(
  expectedGeneration: number,
  tokens: BrowserTokenPair,
): BrowserSessionSnapshot | null {
  const previous = readBrowserSession()
  if (previous.generation !== expectedGeneration) {
    return null
  }

  const current: BrowserSessionSnapshot = {
    generation: previous.generation,
    accessToken: tokens.accessToken,
    refreshToken: tokens.refreshToken,
  }
  transition('rotate', previous, current)
  return copySnapshot(current)
}

export function clearBrowserSession(): BrowserSessionSnapshot {
  const previous = readBrowserSession()
  generation += 1
  const current: BrowserSessionSnapshot = {
    generation,
    accessToken: null,
    refreshToken: null,
  }
  transition('clear', previous, current)
  return copySnapshot(current)
}

export function expireBrowserSession(expectedGeneration: number): AuthExpiryEvent | null {
  const previous = readBrowserSession()
  if (previous.generation !== expectedGeneration) {
    return null
  }

  generation += 1
  const current: BrowserSessionSnapshot = {
    generation,
    accessToken: null,
    refreshToken: null,
  }
  transition('expire', previous, current)

  const event: AuthExpiryEvent = {
    expiredGeneration: previous.generation,
    clearedGeneration: current.generation,
  }
  latestAuthExpiry = { ...event }
  for (const listener of expiryListeners) {
    listener({ ...event })
  }
  return { ...event }
}

export function readLatestAuthExpiry(): AuthExpiryEvent | null {
  return latestAuthExpiry ? { ...latestAuthExpiry } : null
}

export function onBrowserSessionTransition(
  listener: (event: BrowserSessionTransition) => void,
): () => void {
  transitionListeners.add(listener)
  return () => transitionListeners.delete(listener)
}

export function onAuthExpiry(listener: (event: AuthExpiryEvent) => void): () => void {
  expiryListeners.add(listener)
  return () => expiryListeners.delete(listener)
}
