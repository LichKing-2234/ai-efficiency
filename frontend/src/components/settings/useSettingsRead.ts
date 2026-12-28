import { onMounted, onScopeDispose, ref } from 'vue'
import { captureSessionOwner } from '@/auth/browserSession'

// A section can be replaced while its initial read or a mutation refresh is pending.
export function useSettingsRead<T>(read: () => Promise<T>, apply: (value: T) => void) {
  const loading = ref(true)
  const failed = ref(false)
  const ownsSession = captureSessionOwner()
  let mounted = true
  let request = 0
  const current = () => mounted && ownsSession()
  onScopeDispose(() => { mounted = false })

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
  return { loading, failed, load, current }
}
