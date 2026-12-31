import { onMounted, onScopeDispose, ref } from 'vue'
import { captureSessionOwner } from '@/auth/browserSession'

// A confirmed mutation can still invalidate shared resources after leaving a section.
export function useSettingsOwner() {
  const ownsSession = captureSessionOwner()
  let mounted = true
  const current = () => mounted && ownsSession()
  onScopeDispose(() => { mounted = false })
  return { current, ownsSession }
}

export function useSettingsRead<T>(read: () => Promise<T>, apply: (value: T) => void) {
  const loading = ref(true)
  const failed = ref(false)
  const { current, ownsSession } = useSettingsOwner()
  let request = 0

  async function load() {
    if (!current()) return
    const id = ++request
    loading.value = true
    failed.value = false
    try {
      const value = await read()
      if (id === request && current()) apply(value)
    } catch {
      if (id === request && current()) failed.value = true
    } finally {
      if (id === request && current()) loading.value = false
    }
  }

  onMounted(load)
  return { loading, failed, load, current, ownsSession }
}
