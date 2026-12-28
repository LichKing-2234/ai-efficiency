import { inject, onScopeDispose, provide, ref, watch, type InjectionKey } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { captureSessionOwner, onBrowserSessionTransition, readBrowserSession } from '@/auth/browserSession'
import { useAuthStore } from '@/stores/auth'

const pageOwner: InjectionKey<() => boolean> = Symbol('page owner')

// Components can notice a change before the browser delivers its storage event.
// A previous component must not borrow the identity of its replacement.
export function usePageOwner() {
  const check = usePageSessionCheck()
  const owner = captureSessionOwner()
  return () => (check?.() ?? true) && owner()
}

export function usePageSession() {
  const auth = useAuthStore()
  const router = useRouter()
  const route = useRoute()
  const state = ref<'ready' | 'checking' | 'signed-out' | 'failed'>('ready')
  const version = ref(0)
  let owner = captureSessionOwner()
  let disposed = false

  async function verify() {
    const attempt = ++version.value
    owner = captureSessionOwner()
    state.value = 'checking'
    const user = await auth.ensureUser()
    if (disposed || attempt !== version.value || route.meta.public) return
    if (!owner()) {
      void verify()
      return
    }
    if (!user) {
      state.value = auth.isAuthenticated ? 'failed' : 'signed-out'
      return
    }
    if (route.meta.requireAdmin && !auth.isAdmin) {
      await router.replace('/usage')
      if (disposed || attempt !== version.value || !owner() || route.meta.requireAdmin) return
    }
    state.value = 'ready'
  }

  function check() {
    if (disposed) return false
    if (route.meta.public) return true
    if (!owner() || auth.token !== readBrowserSession().accessToken) {
      void verify()
      return false
    }
    return state.value === 'ready'
  }

  // A click or submit can arrive before focus/storage. A changed identity
  // needs a fresh action after the new page has mounted.
  function beforeIntent(event: Event) {
    if (state.value !== 'ready' || check()) return
    event.preventDefault()
    event.stopImmediatePropagation()
  }

  const stop = onBrowserSessionTransition(({ kind }) => {
    if (kind === 'rotate') return
    owner = captureSessionOwner()
    if (route.meta.public) return
    if (kind === 'replace') void verify()
    else {
      version.value++
      state.value = 'signed-out'
    }
  })
  watch(() => route.fullPath, () => {
    if (route.meta.public) {
      state.value = 'ready'
      return
    }
    check()
  })
  provide(pageOwner, check)
  window.addEventListener('storage', check)
  window.addEventListener('focus', check)
  window.addEventListener('click', beforeIntent, true)
  window.addEventListener('submit', beforeIntent, true)
  onScopeDispose(() => {
    disposed = true
    stop()
    window.removeEventListener('storage', check)
    window.removeEventListener('focus', check)
    window.removeEventListener('click', beforeIntent, true)
    window.removeEventListener('submit', beforeIntent, true)
  })
  check()
  return { state, version, verify }
}

export function usePageSessionCheck() {
  return inject(pageOwner, null)
}
