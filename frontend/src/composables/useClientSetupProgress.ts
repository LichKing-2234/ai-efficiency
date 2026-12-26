import { computed, ref, type Ref } from 'vue'
import type { ManualConfigSnippet } from '@/utils/userSetupReview'

// This records explicit actions on the current configuration. Nothing here
// proves that a local application accepted an import or saved a file.
export function useClientSetupProgress(
  snippets: Readonly<Ref<ManualConfigSnippet[]>>,
  manual: Readonly<Ref<boolean>>,
) {
  const copied = ref(new Set<string>())
  const importRequested = ref(false)
  const confirmed = ref(false)
  const expanded = ref<string | null>(null)
  const copying = ref(false)
  let revision = 0

  const files = computed(() => snippets.value.filter(item => item.render !== 'link' && item.render !== 'steps'))
  const remaining = computed(() => files.value.find(item => !copied.value.has(item.key)))
  const visibleFile = computed(() => expanded.value ?? remaining.value?.key)
  const prepared = computed(() => manual.value
    ? files.value.length > 0 && !remaining.value
    : importRequested.value,
  )

  function reset() {
    revision++
    copied.value = new Set()
    expanded.value = null
    importRequested.value = false
    confirmed.value = false
  }

  async function copy(file: ManualConfigSnippet) {
    if (copying.value || !files.value.some(item => item.key === file.key)) return
    const current = revision
    copying.value = true
    try {
      await navigator.clipboard.writeText(file.body)
      if (current !== revision) return
      copied.value.add(file.key)
      expanded.value = null
      return 'copied'
    } catch {
      if (current === revision) return 'failed'
    } finally {
      copying.value = false
    }
  }

  return { files, copied, copying, remaining, visibleFile, expanded, importRequested, prepared, confirmed, copy, reset }
}
