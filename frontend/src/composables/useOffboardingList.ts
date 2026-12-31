import { computed, onScopeDispose, ref, shallowRef } from 'vue'
import { captureSessionOwner } from '@/auth/browserSession'
import type { ApiResponse, PagedResponse } from '@/types'
import { fullPageSize } from '@/utils/pagination'

type Selection = { q: string; page: number; page_size: number }
type ListReader<T> = (params: Selection) => Promise<{ data: ApiResponse<PagedResponse<T>> }>

export function useOffboardingList<T>(
  read: ListReader<T>,
  fallback: () => string,
  sync: (selection: Selection, push: boolean) => void,
) {
  const ownsSession = captureSessionOwner()
  const items = shallowRef<T[]>([])
  const draft = ref('')
  const selection = ref<Selection>({ q: '', page: 1, page_size: 20 })
  const total = ref(0)
  const known = ref(false)
  const loading = ref(false)
  const error = ref('')
  const pages = computed(() => Math.max(1, Math.ceil(total.value / selection.value.page_size)))
  let generation = 0
  let disposed = false
  // The destination survives a failed read and may differ from the displayed
  // page when a mutation completes while the user is already paging elsewhere.
  let destination: { target: Selection; push: boolean } | undefined

  function clear() {
    items.value = []
    total.value = 0
    known.value = false
  }

  function invalidate() {
    generation++
    loading.value = false
    destination = undefined
    error.value = ''
    clear()
  }

  onScopeDispose(() => {
    disposed = true
    generation++
  })

  // Keep the last successful page and range together until a page change
  // succeeds. Search and history changes must withdraw the old people first.
  async function load(target: Selection, push = false, clamp = true): Promise<void> {
    if (disposed || !ownsSession()) return
    const request = ++generation
    const current = () => request === generation && ownsSession()
    loading.value = true
    error.value = ''
    destination = { target, push }
    try {
      const result = (await read(target)).data.data
      if (!current()) return
      if (!result || !Array.isArray(result.items)) throw new Error(fallback())
      const size = result.page_size ?? target.page_size
      const page = result.page ?? target.page
      const count = result.total ?? result.items.length
      const last = Math.max(1, Math.ceil(count / size))
      if (clamp && page > last) return load({ ...target, page: last }, push, false)
      items.value = result.items
      total.value = count
      known.value = true
      destination = undefined
      selection.value = { q: target.q, page, page_size: size }
      sync(selection.value, push)
    } catch (cause: any) {
      if (!current()) return
      error.value = cause?.response?.data?.message || cause?.message || fallback()
    } finally {
      if (current()) loading.value = false
    }
  }

  function restore(next: Selection, entering: boolean) {
    const previous = selection.value
    if (!entering && next.page === previous.page && next.page_size === previous.page_size && next.q === previous.q) return
    clear()
    draft.value = next.q
    selection.value = next
    return load(next)
  }

  function search() {
    const target = { ...selection.value, page: 1, q: draft.value.trim() }
    if (target.q !== selection.value.q) {
      clear()
      selection.value = target
    }
    return load(target, true)
  }

  function changePage(page: number) {
    if (loading.value || page < 1 || page > pages.value || page === selection.value.page) return
    return load({ ...selection.value, page }, true)
  }

  function changeSize(size: number) {
    if (loading.value || size === selection.value.page_size) return
    return load({ ...selection.value, page: 1, page_size: fullPageSize(size) }, true)
  }

  function retry() {
    if (destination) return load(destination.target, destination.push)
    return load(selection.value)
  }

  function readAfterChange() {
    clear()
    return retry()
  }

  function refresh(removed = false) {
    const next = { ...selection.value }
    if (removed) {
      next.page = Math.min(next.page, Math.max(1, Math.ceil((total.value - 1) / next.page_size)))
      clear()
    }
    return load(next)
  }

  return {
    items, draft, selection, total, known, loading, error, pages,
    page: computed(() => selection.value.page),
    pageSize: computed(() => selection.value.page_size),
    restore, search, changePage, changeSize, retry, refresh, invalidate, readAfterChange,
  }
}
