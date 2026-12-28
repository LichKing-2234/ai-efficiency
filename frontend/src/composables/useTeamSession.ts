import { inject, onScopeDispose, provide, ref, type InjectionKey } from 'vue'
import { onBrowserSessionTransition, readBrowserSession } from '@/auth/browserSession'
import type { TeamAccountSummary, TeamUsageScopeResponse } from '@/types'
import { usePageSessionCheck } from '@/composables/usePageSession'
import { useAuthStore } from '@/stores/auth'

type TeamSession = ReturnType<typeof createTeamSession>
const teamSession: InjectionKey<TeamSession> = Symbol('team session')
export const teamAccess: InjectionKey<{
  scope: () => TeamUsageScopeResponse | null
  takeInitialAccounts: () => TeamAccountSummary[] | undefined
  revokeRepresentative: () => void
  empty: () => void
}> = Symbol('team access')

// One route owns the identity check. A child detecting a storage mismatch
// before the browser event must invalidate the overview as well as the cards.
export function useTeamSession(): TeamSession {
  const parent = inject(teamSession, null)
  if (!parent) {
    const session = createTeamSession()
    provide(teamSession, session)
    return session
  }
  let disposed = false
  onScopeDispose(() => { disposed = true })
  return { ...parent, current: expected => !disposed && parent.current(expected) }
}

// Storage can change before its event is delivered. Check it again at each
// response boundary, and accept only rotations observed by this tab.
function createTeamSession() {
  const auth = useAuthStore()
  const pageCheck = usePageSessionCheck()
  let session = readBrowserSession()
  const generation = ref<number | null>(session.generation)
  const external = ref(false)
  let disposed = false

  function current(expected = generation.value) {
    if (disposed || expected == null || expected !== generation.value) return false
    const stored = readBrowserSession()
    if (stored.generation !== session.generation || stored.accessToken !== session.accessToken
      || stored.refreshToken !== session.refreshToken || auth.token !== stored.accessToken) {
      external.value = !pageCheck
      pageCheck?.()
      generation.value = null
      return false
    }
    return true
  }

  const stop = onBrowserSessionTransition(({ kind, previous, current: next }) => {
    if (kind === 'rotate' && (previous.accessToken !== session.accessToken
      || previous.refreshToken !== session.refreshToken || generation.value == null)) {
      external.value = !pageCheck
      pageCheck?.()
      generation.value = null
      return
    }
    external.value = false
    session = next
    generation.value = next.accessToken ? next.generation : null
  })
  const check = () => { current() }
  if (!pageCheck) {
    window.addEventListener('storage', check)
    window.addEventListener('focus', check)
  }
  onScopeDispose(() => {
    disposed = true
    stop()
    if (!pageCheck) {
      window.removeEventListener('storage', check)
      window.removeEventListener('focus', check)
    }
  })
  check()
  return { generation, current, external }
}
