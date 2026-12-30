import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { getLatestPRSyncJob, getPRSyncJob, restartPRSyncJob, syncPRs } from '@/api/pr'
import { useAuthStore } from '@/stores/auth'
import type { PRSyncJob, RepoConfig } from '@/types'

type Target = 'latest' | number
type ActiveStatus = 'queued' | 'running'
type Review = {
  repoID: number
  jobID: number
  status: ActiveStatus
  updatedAt: string
  binding: number
  actor: number
}

type View = {
  repo: () => RepoConfig
  savingBinding: () => boolean
  current: () => boolean
  refresh: () => Promise<unknown>
}

function validID(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value > 0
}

function active(job: PRSyncJob): job is PRSyncJob & { status: ActiveStatus } {
  return job.status === 'queued' || job.status === 'running'
}

// Only check syntax here. The server owns age, and nanoseconds must survive the round trip.
function validStamp(value: unknown): value is string {
  if (typeof value !== 'string' || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,9})?Z$/.test(value)) return false
  const seconds = value.slice(0, 19)
  const parsed = new Date(seconds + 'Z')
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 19) === seconds
}

function sameReview(before: Review, after: Review | null) {
  return !!after && before.repoID === after.repoID && before.jobID === after.jobID
    && before.status === after.status && before.updatedAt === after.updatedAt
    && before.binding === after.binding && before.actor === after.actor
}

export function useRepositorySync(view: View) {
  const auth = useAuthStore()
  const job = shallowRef<PRSyncJob | null>(null)
  const busy = ref(false)
  const issue = ref<'repoDetail.syncFailed' | 'repoDetail.refreshFailed' | 'repoSync.changed' | null>(null)
  const retryTarget = ref<Target | null>(null)
  const retryMessage = ref<'repoDetail.syncProgressFailed' | 'repoSync.changed' | 'repoSync.rejected'>('repoDetail.syncProgressFailed')
  const review = shallowRef<Review | null>(null)
  const unconfirmed = ref(false)
  const observation = shallowRef<PRSyncJob | 'empty' | 'error' | null>(null)
  const binding = computed(() => view.repo().edges?.scm_provider?.id ?? view.repo().scm_provider_id ?? 0)
  const allowed = computed(() => auth.isAdmin && view.repo().binding_state === 'bound' && !view.savingBinding())
  const stale = computed(() => !!job.value && active(job.value) && job.value.stale === true)
  const canStart = computed(() => allowed.value && !busy.value && !retryTarget.value && !stale.value
    && !review.value && !unconfirmed.value)
  let generation = 0
  let disposed = false
  let timer: number | undefined

  function current(epoch: number) {
    return !disposed && epoch === generation && auth.isAdmin && view.current()
  }

  function snapshot(value: PRSyncJob | null): Review | null {
    const actor = auth.user?.id
    if (!value || !active(value) || value.stale !== true || !validStamp(value.updated_at)
      || !validID(binding.value) || !validID(actor) || !allowed.value) return null
    return {
      repoID: value.repo_config_id, jobID: value.id, status: value.status,
      updatedAt: value.updated_at, binding: binding.value, actor,
    }
  }

  function reset() {
    generation++
    window.clearTimeout(timer)
    job.value = review.value = observation.value = null
    retryTarget.value = issue.value = null
    busy.value = unconfirmed.value = false
  }
  watch([() => view.repo().id, () => auth.user?.id, () => auth.user?.role], reset, { flush: 'sync' })
  // A change to the saved binding or the start of a save retires any open confirmation.
  let bindingVersion = 0
  watch([binding, () => view.repo().binding_state, view.savingBinding], () => {
    bindingVersion++
    review.value = null
  }, { flush: 'sync' })

  onBeforeUnmount(() => {
    disposed = true
    reset()
  })

  function block(target: Target, message: typeof retryMessage.value) {
    job.value = review.value = null
    issue.value = null
    busy.value = false
    retryMessage.value = message
    retryTarget.value = target
  }

  async function fetchJob(target: Target) {
    const { data } = target === 'latest' ? await getLatestPRSyncJob(view.repo().id) : await getPRSyncJob(target)
    const value = data.data
    if (value == null && target === 'latest') return null
    if (!value || !validID(value.id) || value.repo_config_id !== view.repo().id
      || (target !== 'latest' && value.id !== target)
      || (!active(value) && !['completed', 'failed', 'cancelled', 'abandoned'].includes(value.status))
      || (active(value) && value.stale !== undefined && typeof value.stale !== 'boolean')
      || (active(value) && value.stale === true && !validStamp(value.updated_at))) {
      throw new Error('Unexpected PR sync job')
    }
    return value
  }

  async function read(target: Target, epoch: number, expected?: Review) {
    if (!current(epoch)) return
    const version = bindingVersion
    try {
      const value = await fetchJob(target)
      if (!current(epoch)) return
      if (expected && (!value || version !== bindingVersion)) {
        block('latest', 'repoSync.changed')
        return
      }
      job.value = value
      busy.value = !!value && active(value) && value.stale !== true
      if (expected) {
        const next = snapshot(value)
        if (sameReview(expected, next)) review.value = next
        else issue.value = 'repoSync.changed'
      }
      if (!value) return
      if (busy.value) {
        timer = window.setTimeout(() => void read(value.id, epoch), 1500)
      } else if (value.status === 'completed' && target !== 'latest') {
        try {
          await view.refresh()
        } catch {
          if (current(epoch)) issue.value = 'repoDetail.refreshFailed'
        }
      }
    } catch {
      if (current(epoch)) block(target, 'repoDetail.syncProgressFailed')
    }
  }

  onMounted(() => { void read('latest', ++generation) })

  function retryRead() {
    const target = retryTarget.value
    if (target === null || busy.value || !current(generation)) return
    retryTarget.value = null
    busy.value = true
    void read(target, ++generation)
  }

  function checkJob() {
    if (busy.value || review.value || !current(generation) || !stale.value) return
    const expected = snapshot(job.value)
    if (!expected) return
    issue.value = null
    busy.value = true
    void read('latest', ++generation, expected)
  }

  // A missing POST receipt cannot be reconstructed from the latest record.
  // This read has no path into polling, confirmation, or the success notice.
  async function inspectLatest() {
    if (!unconfirmed.value || busy.value || !current(generation)) return
    const epoch = ++generation
    busy.value = true
    observation.value = null
    try {
      const latest = await fetchJob('latest')
      if (current(epoch)) observation.value = latest ?? 'empty'
    } catch {
      if (current(epoch)) observation.value = 'error'
    } finally {
      if (current(epoch)) busy.value = false
    }
  }

  function unknown() {
    unconfirmed.value = true
    busy.value = false
    job.value = review.value = observation.value = null
  }

  async function submit(previous?: Review) {
    const repoID = view.repo().id
    const epoch = ++generation
    const version = bindingVersion
    const maySend = () => current(epoch) && allowed.value && view.repo().id === repoID && version === bindingVersion
    busy.value = true
    job.value = null
    issue.value = null
    try {
      const response = previous
        ? await restartPRSyncJob(repoID, previous.jobID, previous.updatedAt, maySend)
        : await syncPRs(repoID, maySend)
      if (!current(epoch)) return
      const receipt = response.data?.data
      if (!receipt || !validID(receipt.job_id)
        || (receipt.repo_config_id !== undefined && receipt.repo_config_id !== repoID)
        || (previous && (receipt.repo_config_id !== repoID || receipt.job_id === previous.jobID
          || receipt.reused !== false || receipt.status !== 'queued' || receipt.phase !== 'queued'))) {
        unknown()
        return
      }
      await read(receipt.job_id, epoch)
    } catch (error: unknown) {
      if (!current(epoch)) return
      const status = (error as { response?: { status?: number } })?.response?.status
      if (!status || ![400, 401, 403, 404, 409, 422].includes(status)) {
        unknown()
      } else if (previous) {
        block('latest', status === 409 ? 'repoSync.changed' : 'repoSync.rejected')
      } else {
        busy.value = false
        issue.value = 'repoDetail.syncFailed'
      }
    }
  }

  function start() {
    if (canStart.value && current(generation)) void submit()
  }
  function cancel() { review.value = null }
  function confirm() {
    const ticket = review.value
    if (!ticket || busy.value) return
    review.value = null
    if (current(generation) && sameReview(ticket, snapshot(job.value))) void submit(ticket)
  }

  return {
    job, busy, stale, issue, retryTarget, retryMessage, unconfirmed, observation, review, canStart,
    canCheck: computed(() => !busy.value && !!snapshot(job.value) && !review.value),
    start, retryRead, checkJob, cancel, confirm, inspectLatest,
  }
}
