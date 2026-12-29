<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, ref } from 'vue'
import { getRepo, repairWebhook, updateRepo } from '@/api/repo'
import { getLatestPRSyncJob, getPRSyncJob, syncPRs } from '@/api/pr'
import { listProviders } from '@/api/scmProvider'
import { usePageOwner } from '@/composables/usePageSession'
import { useI18n } from '@/i18n'
import type { PRSyncJob, RepoConfig, RepoWebhookRepairItem, SCMProvider } from '@/types'
import { repositoryStatusLabel } from '@/utils/displayLabels'

const pageCurrent = usePageOwner()
const props = defineProps<{ repoId: number; repo: RepoConfig }>()
const emit = defineEmits<{ repoUpdated: [RepoConfig] }>()
const { t } = useI18n()
const repo = ref(props.repo)
const providers = ref<SCMProvider[]>([])
const providersLoading = ref(false)
const providersError = ref('')
const selectedProviderId = ref<number>(props.repo.edges?.scm_provider?.id ?? props.repo.scm_provider_id ?? 0)
const bindingSaving = ref(false)
const bindingMessage = ref('')
const bindingError = ref('')
const syncing = ref(false)
const syncJob = ref<PRSyncJob | null>(null)
const syncError = ref('')
const retryTarget = ref<number | 'latest' | null>(null)
const syncFailures = computed(() => {
  const job = syncJob.value
  if (job?.status !== 'completed') return null
  // Older servers omit some counts. Several stages may fail on the same PR.
  const counts = [job.upsert_failed_prs, job.label_failed_prs, job.usage_failed_prs]
    .map(value => typeof value === 'number' && Number.isSafeInteger(value) && value >= 0 ? value : null)
  if (counts.every(value => value === 0)) return null
  return {
    partial: counts.some(value => value !== null && value > 0),
    missing: counts.includes(null),
    text: t('repoDetail.syncFailureCounts', {
      upsert: counts[0] ?? '—', label: counts[1] ?? '—', usage: counts[2] ?? '—',
    }),
  }
})

const syncNotice = computed(() => {
  const job = syncJob.value
  if (!job) return null
  switch (job.status) {
    case 'queued': return { type: 'info', title: t('repoDetail.phaseQueued') } as const
    case 'running': return { type: 'info', title: t('repoDetail.syncing') } as const
    case 'cancelled': return { type: 'warning', title: t('repoDetail.syncCancelled') } as const
    case 'abandoned': return { type: 'warning', title: t('repoDetail.syncAbandoned') } as const
    case 'failed': return { type: 'error', title: job.last_error || t('repoDetail.syncFailed') } as const
    case 'completed': {
      const type = syncFailures.value?.partial ? 'warning' : syncFailures.value?.missing ? 'info' : 'success'
      return { type, title: t('repoDetail.syncCompleted', {
        created: job.created_prs, changed: job.changed_prs, unchanged: job.unchanged_prs,
      }) } as const
    }
    default: return null
  }
})
const webhookRepairing = ref(false)
const webhookForce = ref(false)
const webhookOutcome = ref<'idle' | 'confirmed' | 'failed' | 'unverified'>('idle')
let repairResult: RepoWebhookRepairItem | undefined
let bindingRevision = 0
let syncPollTimer: number | undefined
let syncGeneration = 0
let refreshGeneration = 0
let disposed = false

const isUnbound = computed(() => repo.value.binding_state === 'unbound')
const webhookMissing = computed(() => !repo.value.webhook_id)
const canRepairWebhook = computed(() => !isUnbound.value && repo.value.status !== 'inactive' && (repo.value.status === 'webhook_failed' || webhookMissing.value))

onMounted(() => {
  void loadProviders()
  void readSyncJob('latest', ++syncGeneration)
})
onBeforeUnmount(() => {
  disposed = true
  syncGeneration++
  refreshGeneration++
  if (syncPollTimer != null) window.clearTimeout(syncPollTimer)
})

async function loadProviders() {
  providersLoading.value = true
  providersError.value = ''
  try {
    const response = await listProviders()
    const data = response.data.data
    providers.value = Array.isArray(data) ? data : (data as { items?: SCMProvider[] } | null)?.items ?? []
  } catch (error: any) {
    providersError.value = error?.response?.data?.message || error?.message || t('repos.noScmProviders')
  } finally { providersLoading.value = false }
}

async function refreshRepo(savedProvider?: number) {
  if (disposed) return
  const generation = ++refreshGeneration
  const response = await getRepo(props.repoId)
  const value = response.data.data
  if (!value || value.id !== props.repoId || generation !== refreshGeneration) return
  const previous = repo.value.edges?.scm_provider?.id ?? repo.value.scm_provider_id ?? 0
  const provider = value.edges?.scm_provider?.id ?? value.scm_provider_id ?? 0
  if (value.binding_state !== repo.value.binding_state || previous !== provider) {
    bindingRevision++
    webhookOutcome.value = 'idle'
    webhookForce.value = false
    repairResult = undefined
  }
  repo.value = value
  if (selectedProviderId.value === (savedProvider ?? previous)) {
    selectedProviderId.value = provider
  }
  emit('repoUpdated', value)
  return value
}

async function saveBinding() {
  if (!pageCurrent()) return
  if (disposed || bindingSaving.value) return
  const provider = selectedProviderId.value
  bindingSaving.value = true
  bindingMessage.value = ''
  bindingError.value = ''
  try {
    await updateRepo(props.repoId, provider
      ? { scm_provider_id: provider }
      : { clear_scm_provider: true } as any)
    await refreshRepo(provider)
    bindingMessage.value = t('repoDetail.bindingSaved')
  } catch (error: any) {
    bindingError.value = error?.response?.data?.message || error?.message || t('repoDetail.bindingSaveFailed')
  } finally { bindingSaving.value = false }
}

// Initial recovery and subsequent reads must agree on which jobs are active.
async function readSyncJob(target: number | 'latest', generation: number) {
  const current = () => !disposed && generation === syncGeneration && pageCurrent()
  if (!current()) return
  try {
    const { data } = target === 'latest' ? await getLatestPRSyncJob(props.repoId) : await getPRSyncJob(target)
    if (!current()) return
    const job = data.data
    if (!job && target === 'latest') {
      syncJob.value = null
      syncing.value = false
      return
    }
    if (!job || !Number.isSafeInteger(job.id) || job.id < 1 || job.repo_config_id !== props.repoId
      || (target !== 'latest' && job.id !== target)) {
      throw new Error('Unexpected sync job')
    }
    const active = job.status === 'queued' || job.status === 'running'
    if (!active && !['completed', 'failed', 'cancelled', 'abandoned'].includes(job.status)) {
      throw new Error('Unknown sync state')
    }
    syncJob.value = job
    syncing.value = active
    if (active) {
      syncPollTimer = window.setTimeout(() => void readSyncJob(job.id, generation), 1500)
    } else if (job.status === 'completed' && target !== 'latest') {
      try {
        await refreshRepo()
      } catch {
        if (current()) syncError.value = t('repoDetail.refreshFailed')
      }
    }
  } catch {
    if (!current()) return
    syncing.value = false
    syncJob.value = null
    retryTarget.value = target
  }
}

function retrySyncRead() {
  const target = retryTarget.value
  if (target === null || disposed || !pageCurrent()) return
  retryTarget.value = null
  syncing.value = true
  void readSyncJob(target, ++syncGeneration)
}

async function startSync() {
  if (disposed || syncing.value || retryTarget.value !== null || isUnbound.value || !pageCurrent()) return
  const generation = ++syncGeneration
  syncing.value = true
  syncJob.value = null
  syncError.value = ''
  try {
    const response = await syncPRs(props.repoId)
    if (disposed || generation !== syncGeneration || !pageCurrent()) return
    const id = response.data.data?.job_id
    if (!id || !Number.isSafeInteger(id) || id < 1) throw new Error(t('repoDetail.prSyncJobMissing'))
    await readSyncJob(id, generation)
  } catch (error: any) {
    if (generation !== syncGeneration) return
    syncing.value = false
    syncError.value = error?.response?.data?.message || error?.message || t('repoDetail.syncFailed')
  }
}

async function verifyRepair() {
  if (disposed || !pageCurrent() || webhookRepairing.value) return
  const revision = bindingRevision
  const rechecking = webhookOutcome.value === 'unverified'
  webhookRepairing.value = true
  try {
    const updated = await refreshRepo()
    if (disposed || revision !== bindingRevision || !pageCurrent()) return
    const result = repairResult
    if (!updated) {
      webhookOutcome.value = 'unverified'
    } else if (result?.repo_config_id === props.repoId && result.webhook_status === 'failed') {
      webhookOutcome.value = 'failed'
    } else if (result?.repo_config_id === props.repoId && result.status === 'active'
      && (result.webhook_status === 'registered' || result.webhook_status === 'already_registered')
      && updated.status === 'active' && updated.binding_state === 'bound'
      && result.webhook_id && result.webhook_id === updated.webhook_id) {
      webhookOutcome.value = 'confirmed'
      webhookForce.value = false
    } else {
      // A later read can restore the current controls even when no response
      // established the outcome of the original write. Never claim success.
      webhookOutcome.value = rechecking ? 'idle' : 'unverified'
    }
  } catch {
    if (revision === bindingRevision) webhookOutcome.value = 'unverified'
  } finally { webhookRepairing.value = false }
}

async function repair() {
  if (!pageCurrent() || disposed || !canRepairWebhook.value || webhookRepairing.value || webhookOutcome.value === 'unverified') return
  const revision = bindingRevision
  webhookRepairing.value = true
  webhookOutcome.value = 'idle'
  repairResult = undefined
  try {
    const response = await repairWebhook(props.repoId, { force: webhookForce.value })
    if (disposed || revision !== bindingRevision || !pageCurrent()) return
    repairResult = response.data.data
  } catch (error: any) {
    if (disposed || revision !== bindingRevision) return
    webhookOutcome.value = [404, 409, 422].includes(error?.response?.status) ? 'failed' : 'unverified'
    return
  } finally { webhookRepairing.value = false }
  await verifyRepair()
}

function formatDate(value?: string | null) {
  return value ? new Date(value).toLocaleString() : '—'
}
</script>

<template>
  <section class="space-y-5" data-testid="repo-operations">
    <div class="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
      <h2 class="text-lg font-semibold text-slate-950">{{ t('repos.operationsTab') }}</h2>
      <ElButton data-testid="repo-sync-prs" :loading="syncing" :disabled="isUnbound || retryTarget !== null" @click="startSync">{{ t('repoDetail.syncPrs') }}</ElButton>
    </div>

    <ElAlert v-if="syncNotice" :type="syncNotice.type" :closable="false" show-icon :title="syncNotice.title">
      <template v-if="syncFailures">
        <p>{{ syncFailures.text }}</p>
        <p v-if="syncFailures.missing">{{ t('repoDetail.syncFailuresUnknown') }}</p>
      </template>
    </ElAlert>
    <ElAlert v-if="retryTarget !== null" type="warning" :closable="false" show-icon :title="t('repoDetail.syncProgressFailed')">
      <ElButton link type="primary" @click="retrySyncRead">{{ t('pagination.retry') }}</ElButton>
    </ElAlert>
    <ElAlert v-if="syncError" type="error" :closable="false" show-icon :title="syncError" />

    <div class="rounded-xl border border-slate-200 bg-white p-5">
      <h3 class="font-semibold text-slate-950">{{ t('repos.health') }}</h3>
      <div data-testid="repo-detail-health-metrics" class="mt-4 grid grid-cols-2 gap-3 xl:grid-cols-4">
        <div class="rounded-lg bg-slate-50 p-3"><p class="text-xs uppercase tracking-wide text-slate-500">{{ t('repos.defaultBranch') }}</p><p class="mt-1 font-medium text-slate-900">{{ repo.default_branch || '—' }}</p></div>
        <div class="rounded-lg bg-slate-50 p-3"><p class="text-xs uppercase tracking-wide text-slate-500">{{ t('repoDetail.repositoryStatus') }}</p><p class="mt-1 font-medium text-slate-900">{{ repositoryStatusLabel(repo.status, t) }}</p></div>
        <div class="rounded-lg bg-slate-50 p-3"><p class="text-xs uppercase tracking-wide text-slate-500">{{ t('repoDetail.created') }}</p><p class="mt-1 font-medium text-slate-900">{{ formatDate(repo.created_at) }}</p></div>
        <div class="rounded-lg bg-slate-50 p-3"><p class="text-xs uppercase tracking-wide text-slate-500">Webhook</p><p class="mt-1 font-medium text-slate-900">{{ repo.webhook_id || '—' }}</p></div>
      </div>
    </div>

    <div class="rounded-xl border border-slate-200 bg-white p-5">
      <h3 class="font-semibold text-slate-950">{{ t('repoDetail.scmBinding') }}</h3>
      <p class="mt-1 text-sm text-slate-600">{{ isUnbound ? t('repoDetail.bindingUnboundHelp') : t('repoDetail.bindingBoundHelp') }}</p>
      <div class="mt-4 flex flex-col gap-3 sm:flex-row sm:items-center">
        <ElSelect v-model="selectedProviderId" class="w-full sm:max-w-sm" :loading="providersLoading" data-testid="repo-provider-select">
          <ElOption :label="t('repoDetail.unbound')" :value="0" />
          <ElOption v-for="provider in providers" :key="provider.id" :label="provider.name" :value="provider.id" />
        </ElSelect>
        <ElButton type="primary" class="!ml-0" data-testid="repo-save-binding" :loading="bindingSaving" @click="saveBinding">{{ t('repoDetail.saveBinding') }}</ElButton>
      </div>
      <ElAlert v-if="providersError || bindingError" class="mt-4" type="error" :closable="false" :title="providersError || bindingError" />
      <ElAlert v-if="bindingMessage" class="mt-4" type="success" :closable="false" :title="bindingMessage" />
    </div>

    <div class="rounded-xl border border-slate-200 bg-white p-5">
      <h3 class="font-semibold text-slate-950">Webhook</h3>
      <p v-if="isUnbound" class="mt-1 text-sm text-slate-600">{{ t('repoDetail.webhookRequiresBinding') }}</p>
      <p v-else-if="canRepairWebhook" class="mt-1 text-sm text-slate-600">{{ t('repoDetail.webhookRepairNeeded') }}</p>
      <p v-else-if="repo.status === 'inactive'" class="mt-1 text-sm text-slate-600">{{ repositoryStatusLabel(repo.status, t) }}</p>
      <p v-else class="mt-1 break-all text-sm text-slate-600">Webhook ID · {{ repo.webhook_id }}</p>
      <div class="mt-4 flex flex-col gap-3 sm:flex-row sm:items-center">
        <ElCheckbox v-model="webhookForce" :disabled="!canRepairWebhook || webhookRepairing || webhookOutcome === 'unverified'">{{ t('repoDetail.forceReplaceWebhook') }}</ElCheckbox>
        <ElButton class="!ml-0" :disabled="!canRepairWebhook || webhookOutcome === 'unverified'" :loading="webhookRepairing" @click="repair">{{ t('repoDetail.repairWebhook') }}</ElButton>
      </div>
      <ElAlert v-if="webhookOutcome === 'failed'" class="mt-4" type="error" :closable="false" :title="t('repoDetail.webhookRepairFailed')" />
      <ElAlert v-else-if="webhookOutcome === 'confirmed'" class="mt-4" type="success" :closable="false" :title="t('repoDetail.webhookRepairComplete')" />
      <ElAlert v-else-if="webhookOutcome === 'unverified'" class="mt-4" type="warning" :closable="false" :title="t('repoDetail.webhookUnverified')">
        <ElButton link type="primary" :disabled="webhookRepairing" @click="verifyRepair">{{ t('pagination.retry') }}</ElButton>
      </ElAlert>
    </div>
  </section>
</template>
