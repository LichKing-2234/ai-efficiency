import type { LiveConcurrency } from '@/types'

export function concurrencyLabel({ current_in_use, max_capacity }: LiveConcurrency) {
  return `${current_in_use ?? '—'} / ${max_capacity ?? '—'}`
}
