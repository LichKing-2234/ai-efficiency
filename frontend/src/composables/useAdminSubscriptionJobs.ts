import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { getAdminUserSubscriptionJob, getLatestAdminUserSubscriptionJob, startAdminUserSubscriptionJob } from '@/api/adminUsers'
import type { AdminManageSubscriptionsRequest, AdminSubscriptionJob } from '@/types'
import { useSubscriptionLabels } from './useSubscriptionLabels'

function active(job: AdminSubscriptionJob | null) {
  return job?.status === 'queued' || job?.status === 'running'
}

// The job is independent of the editable form. Never repeat a write to recover progress.
export function useAdminSubscriptionJobs() {
  const { t } = useSubscriptionLabels()
  const job = shallowRef<AdminSubscriptionJob | null>(null)
  const expanded = ref(false)
  const checking = ref(false)
  const submitting = ref(false)
  const readError = ref('')
  const uncertain = ref(false)
  const latestChecked = ref(false)
  const notify = ref(false)
  const running = computed(() => active(job.value))
  const locked = computed(() => submitting.value || running.value || checking.value || uncertain.value)
  const problem = computed(() => {
    if (!uncertain.value && !job.value && readError.value) return t('adminReview.latestFailed')
    if (!uncertain.value) return readError.value
    const noTask = latestChecked.value && !job.value
    return [t('adminReview.unknown'), readError.value || (noTask ? t('adminReview.noLatest') : '')].filter(Boolean).join(' ')
  })
  const canResume = computed(() => uncertain.value && latestChecked.value && !running.value && !checking.value)
  let timer: number | undefined
  let disposed = false

  function acceptJob(next: AdminSubscriptionJob, initial = false) {
    if (disposed) return
    window.clearTimeout(timer)
    job.value = next
    if (!initial || active(next)) {
      expanded.value = true
      notify.value = true
    }
    readError.value = ''
    if (active(next)) timer = window.setTimeout(() => void checkProgress(), 1500)
  }

  function lostResponse() {
    // A previous completed task cannot stand in for the missing receipt.
    window.clearTimeout(timer)
    job.value = null
    uncertain.value = true
    latestChecked.value = false
    expanded.value = true
    notify.value = true
    readError.value = ''
  }

  function resumeEditing() {
    if (!canResume.value) return
    uncertain.value = false
    notify.value = false
    job.value = null
  }

  // A change to the list URL can unmount the review before the POST returns.
  // Keep the lock and the receipt with the page that owns the job.
  async function submitReviewed(request: AdminManageSubscriptionsRequest, revision: string) {
    if (locked.value || disposed) return
    submitting.value = true
    try {
      const { data } = await startAdminUserSubscriptionJob({ ...request, reviewed_revision: revision })
      if (disposed) return
      if (data.data?.id) acceptJob(data.data)
      else lostResponse()
    } catch (err: any) {
      if (disposed) return
      const status = err.response?.status
      if (status && status !== 408 && status < 500) throw err
      lostResponse()
    } finally {
      submitting.value = false
    }
  }

  async function checkProgress(initial = false) {
    if (checking.value || submitting.value || disposed) return
    checking.value = true
    const id = uncertain.value && !running.value ? undefined : job.value?.id
    if (uncertain.value) latestChecked.value = false
    try {
      const response = id ? await getAdminUserSubscriptionJob(id) : await getLatestAdminUserSubscriptionJob()
      if (disposed) return
      const next = response.data.data
      if ((id && next?.id !== id) || (next && !next.id)) throw new Error(t('adminReview.readFailed'))
      if (uncertain.value) latestChecked.value = true
      if (next) {
        acceptJob(next, initial)
      } else {
        job.value = null
        readError.value = ''
        if (!uncertain.value) notify.value = false
      }
    } catch (err: any) {
      if (disposed) return
      // No job ID means the initial lookup itself failed. Offer a manual
      // latest-task read without treating this as a lost submission receipt.
      if (!id && !uncertain.value) notify.value = true
      readError.value = err.response?.data?.message || err.message || t('adminReview.readFailed')
      expanded.value = true
    } finally {
      checking.value = false
    }
  }

  onMounted(() => void checkProgress(true))
  onBeforeUnmount(() => {
    disposed = true
    window.clearTimeout(timer)
  })
  return {
    job, expanded, checking, problem, notify, running, locked, uncertain, canResume,
    submitting, submitReviewed, checkProgress, resumeEditing,
  }
}
