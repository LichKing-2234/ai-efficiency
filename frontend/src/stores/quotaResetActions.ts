import { defineStore } from 'pinia'
import { shallowReactive, shallowRef } from 'vue'
import { captureSessionOwner } from '@/auth/browserSession'
import { useAuthStore } from './auth'
import { registerSessionResourceReset } from './sessionResources'
import { useWorkItemsStore } from './workItems'

export type QueueMode = 'mine' | 'approvals' | 'admin'

// Only in-flight ownership and invalidation cross route mounts. Queue rows
// and drafts remain local to the workbench that loaded them.
export const useQuotaResetActions = defineStore('quotaResetActions', () => {
  const auth = useAuthStore()
  const workItems = useWorkItemsStore()
  const pending = shallowReactive(new Map<number, symbol>())
  const applied = shallowRef<{ source: QueueMode } | null>(null)

  registerSessionResourceReset('quotaResetActions', () => {
    pending.clear()
    applied.value = null
  })

  async function perform(id: number, source: QueueMode, action: () => Promise<unknown>) {
    if (pending.has(id) || !auth.user) return false
    const actor = auth.user.id
    const operation = Symbol()
    const current = captureSessionOwner()
    pending.set(id, operation)
    try {
      await action()
      if (!current() || auth.user?.id !== actor || pending.get(id) !== operation) return false
      workItems.invalidateCounts()
      void workItems.loadCounts({ force: true })
      applied.value = { source }
      return true
    } finally {
      if (pending.get(id) === operation) pending.delete(id)
    }
  }

  return { pending, applied, perform }
})
