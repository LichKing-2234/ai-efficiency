<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '@/components/AppLayout.vue'
import { useMediaQuery } from '@/composables/useMediaQuery'
import {
  addDirectoryOffboardingWhitelist,
  disableDirectoryRelayUser,
  listDirectoryDisabledOffboarding,
  listDirectoryOffboardingCandidates,
  listDirectoryOffboardingWhitelist,
  removeDirectoryOffboardingWhitelist,
  restoreDirectoryOffboardingCandidate,
} from '@/api/directory'
import { useOffboardingList } from '@/composables/useOffboardingList'
import { usePageOwner } from '@/composables/usePageSession'
import { useI18n } from '@/i18n'
import { directoryOffboardingMessages } from '@/locales/directoryOffboarding'
import { captureSessionOwner } from '@/auth/browserSession'
import { useWorkItemsStore } from '@/stores/workItems'
import type { DirectoryOffboardingCandidate, DirectoryOffboardingDisabledEntry, DirectoryOffboardingWhitelistEntry } from '@/types'
import { authSourceLabel, offboardingReasonLabel, offboardingStatusLabel, offboardingTriggerLabel } from '@/utils/displayLabels'
import { createFeatureTranslator } from '@/utils/featureI18n'
import { FULL_PAGE_SIZES, fullPageSize, positivePage } from '@/utils/pagination'

const pageCurrent = usePageOwner()
const route = useRoute()
const router = useRouter()
const { locale, t: baseT } = useI18n()
const t = createFeatureTranslator(locale, baseT, 'directoryOffboarding.', directoryOffboardingMessages)
const workItems = useWorkItemsStore()
const desktopPagination = useMediaQuery('(min-width: 768px)', true)
const confirmationEmail = ref('')
const disableDialogOpen = ref(false)
const selectedCandidate = ref<DirectoryOffboardingCandidate | null>(null)
const disablingUserID = ref<number | null>(null)
const disableError = ref('')
const message = ref('')

// Pending-review candidates, whitelisted users and already-disabled accounts are
// three views over the same admin decision surface, so they share the page and
// the search URL contract.
type OffboardingTab = 'candidates' | 'whitelist' | 'disabled'
function tabFromQuery(value: unknown): OffboardingTab {
  if (value === 'whitelist') return 'whitelist'
  if (value === 'disabled') return 'disabled'
  return 'candidates'
}
const activeTab = ref<OffboardingTab>(tabFromQuery(route.query.tab))

const whitelistMessage = ref('')
const whitelistDialogOpen = ref(false)
const whitelistCandidate = ref<DirectoryOffboardingCandidate | null>(null)
const whitelistReason = ref('')
// History can dismiss a dialog while its write still owns this person.
const addingToWhitelist = reactive(new Set<number>())
const whitelistSubmitting = computed(() => {
  const candidate = whitelistCandidate.value
  return !!candidate && addingToWhitelist.has(candidate.user_id)
})
const whitelistDialogError = ref('')
const removingWhitelistUserID = ref<number | null>(null)

const disabledMessage = ref('')
const restoreDialogOpen = ref(false)
const restoreTarget = ref<DirectoryOffboardingDisabledEntry | null>(null)
const restoringUserID = ref<number | null>(null)
const restoreError = ref('')

let disposed = false
onBeforeUnmount(() => { disposed = true })

function syncQuery(tab: OffboardingTab, { q, page, page_size }: { q: string; page: number; page_size: number }, push = false) {
  if (disposed || activeTab.value !== tab || route.path !== '/admin/directory/offboarding') return
  const query: Record<string, string> = {}
  if (tab !== 'candidates') query.tab = tab
  if (q) query.q = q
  if (page > 1) query.page = String(page)
  if (page_size !== 20) query.page_size = String(page_size)
  if (push) void router.push({ query })
  else void router.replace({ query })
}

const lists = {
  candidates: useOffboardingList(listDirectoryOffboardingCandidates, () => t('directoryOffboarding.loadFailed'),
    (next, push) => syncQuery('candidates', next, push)),
  whitelist: useOffboardingList(listDirectoryOffboardingWhitelist, () => t('directoryOffboarding.whitelistLoadFailed'),
    (next, push) => syncQuery('whitelist', next, push)),
  disabled: useOffboardingList(listDirectoryDisabledOffboarding, () => t('directoryOffboarding.disabledLoadFailed'),
    (next, push) => syncQuery('disabled', next, push)),
}
const { items: candidates, draft: q, page, pageSize, total, loading, error, pages: totalPages } = lists.candidates
const {
  items: whitelist, draft: whitelistQuery, page: whitelistPage, pageSize: whitelistPageSize,
  total: whitelistTotal, loading: whitelistLoading, error: whitelistError, pages: whitelistTotalPages,
} = lists.whitelist
const {
  items: disabledUsers, draft: disabledQuery, page: disabledPage, pageSize: disabledPageSize,
  total: disabledTotal, loading: disabledLoading, error: disabledError, pages: disabledTotalPages,
} = lists.disabled
const hasDisabled = computed(() => disabledUsers.value.length > 0)
const showDisabledPagination = computed(() => hasDisabled.value && disabledTotal.value > disabledPageSize.value)
const hasWhitelist = computed(() => whitelist.value.length > 0)
const showWhitelistPagination = computed(() => hasWhitelist.value && whitelistTotal.value > whitelistPageSize.value)
const canSubmitWhitelist = computed(() => whitelistReason.value.trim().length > 0 && !whitelistSubmitting.value)

const hasCandidates = computed(() => candidates.value.length > 0)
const pageStart = computed(() => total.value === 0 ? 0 : ((page.value - 1) * pageSize.value) + 1)
const pageEnd = computed(() => Math.min(total.value, page.value * pageSize.value))
const showPagination = computed(() => hasCandidates.value && total.value > pageSize.value)
const disableConfirmationMatches = computed(() => (
  selectedCandidate.value ? confirmed(selectedCandidate.value) : false
))

function selectTab(tab: OffboardingTab) {
  if (activeTab.value === tab) return
  activeTab.value = tab
  message.value = whitelistMessage.value = disabledMessage.value = ''
  restoreError.value = ''
  syncQuery(tab, lists[tab].selection.value)
  void lists[tab].refresh()
}

// Leaving a dialog retires its feedback, but a committed change can also
// invalidate a list re-opened while the write was in flight.
function reconcileChangedLists(...tabs: OffboardingTab[]) {
  if (disposed || route.path !== '/admin/directory/offboarding') return
  for (const tab of tabs) {
    if (activeTab.value === tab) void lists[tab].readAfterChange()
    else lists[tab].invalidate()
  }
}

function operatorLabel(entry: DirectoryOffboardingDisabledEntry) {
  return entry.performed_by_user_id > 0
    ? t('directoryOffboarding.operatorUser', { id: entry.performed_by_user_id })
    : t('directoryOffboarding.operatorSystem')
}

function openRestoreDialog(entry: DirectoryOffboardingDisabledEntry) {
  if (restoringUserID.value !== null) return
  disabledMessage.value = ''
  disabledError.value = ''
  restoreError.value = ''
  restoreTarget.value = entry
  restoreDialogOpen.value = true
}

function closeRestoreDialog() {
  if (restoringUserID.value !== null) return
  restoreDialogOpen.value = false
  restoreTarget.value = null
}

async function confirmRestore(entry: DirectoryOffboardingDisabledEntry) {
  if (!pageCurrent()) return
  if (entry !== restoreTarget.value || restoringUserID.value !== null) return
  restoringUserID.value = entry.user_id
  restoreError.value = ''
  disabledMessage.value = ''
  disabledError.value = ''
  const session = captureSessionOwner()
  const active = () => !disposed && restoreTarget.value === entry
  try {
    await restoreDirectoryOffboardingCandidate(entry.user_id)
    if (!session()) return
    workItems.invalidateCounts()
    const counts = workItems.loadCounts({ force: true })
    if (!active()) return reconcileChangedLists('disabled', 'candidates')
    disabledMessage.value = t('directoryOffboarding.restored', { email: entry.email })
    restoreDialogOpen.value = false
    restoreTarget.value = null
    lists.candidates.invalidate()
    await Promise.all([lists.disabled.refresh(true), counts])
  } catch (e: any) {
    if (!active() || !session()) return
    restoreError.value = e?.response?.data?.message || e?.message || t('directoryOffboarding.restoreFailed')
  } finally {
    restoringUserID.value = null
  }
}

function candidateBusy(candidate: DirectoryOffboardingCandidate) {
  return loading.value || disablingUserID.value !== null || addingToWhitelist.has(candidate.user_id)
}

function openWhitelistDialog(candidate: DirectoryOffboardingCandidate) {
  if (!pageCurrent() || candidateBusy(candidate)) return
  whitelistCandidate.value = candidate
  whitelistReason.value = ''
  whitelistDialogError.value = ''
  whitelistDialogOpen.value = true
}

function closeWhitelistDialog() {
  if (whitelistSubmitting.value) return
  whitelistDialogOpen.value = false
  whitelistCandidate.value = null
}

async function submitWhitelist() {
  if (!pageCurrent()) return
  const candidate = whitelistCandidate.value
  if (!candidate || candidateBusy(candidate) || !canSubmitWhitelist.value) return
  addingToWhitelist.add(candidate.user_id)
  whitelistDialogError.value = ''
  const session = captureSessionOwner()
  const active = () => !disposed && whitelistCandidate.value === candidate
  try {
    await addDirectoryOffboardingWhitelist(candidate.user_id, { reason: whitelistReason.value.trim() })
    if (!session()) return
    workItems.invalidateCounts()
    const counts = workItems.loadCounts({ force: true })
    if (!active()) return reconcileChangedLists('candidates', 'whitelist')
    whitelistDialogOpen.value = false
    whitelistCandidate.value = null
    message.value = t('directoryOffboarding.addedToWhitelist', { email: candidate.email })
    await Promise.all([
      lists.candidates.refresh(true),
      // Refresh the whitelist badge after an addition from the candidate list.
      lists.whitelist.refresh(),
      counts,
    ])
  } catch (e: any) {
    if (!active() || !session()) return
    whitelistDialogError.value = e?.response?.data?.message || e?.message || t('directoryOffboarding.addWhitelistFailed')
  } finally {
    addingToWhitelist.delete(candidate.user_id)
  }
}

async function removeWhitelistEntry(entry: DirectoryOffboardingWhitelistEntry) {
  if (!pageCurrent()) return
  if (removingWhitelistUserID.value !== null) return
  const session = captureSessionOwner()
  const source = lists.whitelist.selection.value
  const active = () => !disposed && activeTab.value === 'whitelist' && !whitelistLoading.value
    && source === lists.whitelist.selection.value
  removingWhitelistUserID.value = entry.user_id
  whitelistError.value = ''
  whitelistMessage.value = ''
  try {
    await removeDirectoryOffboardingWhitelist(entry.user_id)
    if (!session()) return
    workItems.invalidateCounts()
    const counts = workItems.loadCounts({ force: true })
    if (!active()) return reconcileChangedLists('whitelist', 'candidates')
    whitelistMessage.value = t('directoryOffboarding.removedFromWhitelist', { email: entry.email })
    lists.candidates.invalidate()
    await Promise.all([lists.whitelist.refresh(true), counts])
  } catch (e: any) {
    if (!session() || !active()) return
    whitelistError.value = e?.response?.data?.message || e?.message || t('directoryOffboarding.removeWhitelistFailed')
  } finally {
    removingWhitelistUserID.value = null
  }
}

watch(
  [activeTab, () => route.query.q, () => route.query.page, () => route.query.page_size],
  () => {
    // History may move even while a modal is locked for submission.
    disableDialogOpen.value = whitelistDialogOpen.value = restoreDialogOpen.value = false
    selectedCandidate.value = null
    whitelistCandidate.value = null
    restoreTarget.value = null
  },
)

watch(
  () => route.fullPath,
  (_, previousPath) => {
    if (route.path !== '/admin/directory/offboarding') return
    const nextQuery = typeof route.query.q === 'string' ? route.query.q : ''
    const nextPage = positivePage(route.query.page)
    const nextPageSize = fullPageSize(route.query.page_size)
    const nextTab = tabFromQuery(route.query.tab)
    const enteringTab = previousPath === undefined || nextTab !== activeTab.value
    if (enteringTab) {
      activeTab.value = nextTab
      message.value = ''
      error.value = ''
      whitelistMessage.value = ''
      whitelistError.value = ''
      disabledMessage.value = ''
      disabledError.value = ''
      restoreError.value = ''
    }
    void lists[nextTab].restore({ q: nextQuery, page: nextPage, page_size: nextPageSize }, enteringTab)
  },
  { immediate: true },
)

function confirmed(candidate: DirectoryOffboardingCandidate) {
  return confirmationEmail.value.trim().toLowerCase() === candidate.email.trim().toLowerCase()
}

function formatTimestamp(value: string | null | undefined) {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return new Intl.DateTimeFormat(locale.value, {
    dateStyle: 'medium',
    timeStyle: 'short',
  }).format(date)
}

function offboardingStatusType(status: string | null | undefined) {
  if (status === 'succeeded') return 'success'
  if (status === 'running') return 'warning'
  if (status === 'failed' || status === 'partial_failed') return 'danger'
  return 'info'
}

function openDisableDialog(candidate: DirectoryOffboardingCandidate) {
  if (!pageCurrent() || candidateBusy(candidate)) return
  message.value = ''
  error.value = ''
  disableError.value = ''
  confirmationEmail.value = ''
  selectedCandidate.value = candidate
  disableDialogOpen.value = true
}

function closeDisableDialog() {
  if (disablingUserID.value !== null) return
  disableDialogOpen.value = false
  selectedCandidate.value = null
}

async function disableCandidate(candidate: DirectoryOffboardingCandidate) {
  if (!pageCurrent()) return
  if (candidate !== selectedCandidate.value || !confirmed(candidate) || candidateBusy(candidate)) return
  disablingUserID.value = candidate.user_id
  message.value = ''
  error.value = ''
  disableError.value = ''
  const session = captureSessionOwner()
  const active = () => !disposed && selectedCandidate.value === candidate
  try {
    await disableDirectoryRelayUser(candidate.user_id, {
      confirm_email: confirmationEmail.value.trim(),
      reason: 'missing_from_latest_full_company_directory',
    })
    if (!session()) return
    workItems.invalidateCounts()
    const counts = workItems.loadCounts({ force: true })
    if (!active()) return reconcileChangedLists('candidates', 'disabled')
    message.value = t('directoryOffboarding.disabled', { email: candidate.email })
    lists.disabled.invalidate()
    await Promise.all([lists.candidates.refresh(true), counts])
    disableDialogOpen.value = false
    selectedCandidate.value = null
  } catch (e: any) {
    if (!active() || !session()) return
    disableError.value = e?.response?.data?.message || e?.message || t('directoryOffboarding.disableFailed')
  } finally {
    disablingUserID.value = null
  }
}
</script>

<template>
  <AppLayout>
    <div class="space-y-5">
      <div>
        <h1 class="text-2xl font-bold text-gray-900">{{ t('directoryOffboarding.title') }}</h1>
        <p class="text-sm text-gray-500">{{ t('directoryOffboarding.subtitleWithWhitelist') }}</p>
      </div>

      <div class="max-w-5xl border-b border-slate-200">
        <div class="grid grid-cols-3 gap-1 sm:flex">
          <button
            type="button"
            data-testid="offboarding-tab-candidates"
            class="-mb-px flex min-w-0 flex-col items-center justify-center gap-1 rounded-t-md border border-b-0 px-1 py-2 text-sm font-medium [overflow-wrap:anywhere] sm:flex-row sm:gap-2 sm:px-4"
            :class="activeTab === 'candidates'
              ? 'border-slate-200 bg-white text-gray-900'
              : 'border-transparent text-gray-500 hover:text-gray-700'"
            @click="selectTab('candidates')"
          >
            {{ t('directoryOffboarding.tabCandidates') }}
            <span class="rounded-full bg-slate-100 px-2 text-xs font-semibold text-slate-600">{{ lists.candidates.known.value ? total : '—' }}</span>
          </button>
          <button
            type="button"
            data-testid="offboarding-tab-whitelist"
            class="-mb-px flex min-w-0 flex-col items-center justify-center gap-1 rounded-t-md border border-b-0 px-1 py-2 text-sm font-medium [overflow-wrap:anywhere] sm:flex-row sm:gap-2 sm:px-4"
            :class="activeTab === 'whitelist'
              ? 'border-slate-200 bg-white text-gray-900'
              : 'border-transparent text-gray-500 hover:text-gray-700'"
            @click="selectTab('whitelist')"
          >
            {{ t('directoryOffboarding.tabWhitelist') }}
            <span class="rounded-full bg-cyan-50 px-2 text-xs font-semibold text-cyan-700">{{ lists.whitelist.known.value ? whitelistTotal : '—' }}</span>
          </button>
          <button
            type="button"
            data-testid="offboarding-tab-disabled"
            class="-mb-px flex min-w-0 flex-col items-center justify-center gap-1 rounded-t-md border border-b-0 px-1 py-2 text-sm font-medium [overflow-wrap:anywhere] sm:flex-row sm:gap-2 sm:px-4"
            :class="activeTab === 'disabled'
              ? 'border-slate-200 bg-white text-gray-900'
              : 'border-transparent text-gray-500 hover:text-gray-700'"
            @click="selectTab('disabled')"
          >
            {{ t('directoryOffboarding.tabDisabled') }}
            <span class="rounded-full bg-rose-50 px-2 text-xs font-semibold text-rose-700">{{ lists.disabled.known.value ? disabledTotal : '—' }}</span>
          </button>
        </div>
      </div>

      <div v-if="activeTab === 'candidates'" data-testid="offboarding-candidate-view" class="max-w-5xl">
        <ElAlert
          data-testid="offboarding-warning"
          :title="t('directoryOffboarding.warning')"
          type="warning"
          :closable="false"
          show-icon
        />
      </div>

      <p v-if="lists[activeTab].loading.value && lists[activeTab].items.value.length" role="status" class="text-sm text-slate-500">
        {{ baseT('settings.loading') }}
      </p>
      <template v-if="activeTab === 'candidates'">
      <ElAlert
        v-if="message"
        data-testid="offboarding-success"
        :title="message"
        type="success"
        :closable="false"
        show-icon
      />
      <ElAlert
        v-if="error"
        data-testid="offboarding-error"
        :title="error"
        type="error"
        :closable="false"
        show-icon
      >
        <ElButton data-testid="offboarding-page-retry" link type="primary" @click="lists.candidates.retry()">{{ baseT('pagination.retry') }}</ElButton>
      </ElAlert>

      <section data-testid="offboarding-work-surface" class="max-w-5xl overflow-hidden rounded-lg border border-slate-200 bg-white shadow-sm">
        <div class="flex flex-col gap-2 border-b border-slate-200 p-4 sm:flex-row sm:items-center sm:justify-between">
          <div class="flex min-w-0 flex-1 flex-col gap-2 sm:flex-row">
            <ElInput
              v-model="q"
              @keyup.enter="lists.candidates.search()"
              type="search"
              class="w-full sm:max-w-64"
              :placeholder="t('directoryOffboarding.searchPlaceholder')"
            />
            <ElButton data-testid="offboarding-search" class="shrink-0" @click="lists.candidates.search()">
              {{ t('adminUsers.search') }}
            </ElButton>
          </div>
        </div>

        <div class="p-4">
          <ElSkeleton v-if="loading && !hasCandidates" :rows="3" animated />
          <ElEmpty v-else-if="!error && !hasCandidates" :description="t('directoryOffboarding.empty')" />
          <div
            v-else
            data-testid="offboarding-candidate-grid"
            class="grid gap-4"
            :class="candidates.length === 1 ? 'grid-cols-1' : 'lg:grid-cols-2'"
          >
          <ElCard
            v-for="candidate in candidates"
            :key="candidate.user_id"
            :data-testid="`offboarding-candidate-${candidate.user_id}`"
            shadow="never"
            class="min-w-0"
          >
            <template #header>
              <div class="min-w-0">
                <div class="truncate font-medium text-gray-900">{{ candidate.username }}</div>
                <div class="break-all text-sm text-gray-500">{{ candidate.email }}</div>
                <ElTag class="mt-2" effect="plain">{{ authSourceLabel(candidate.auth_source, t) }}</ElTag>
              </div>
            </template>

            <dl class="grid gap-3 text-sm sm:grid-cols-2 xl:grid-cols-3">
              <div>
                <dt class="text-xs font-medium uppercase tracking-wide text-gray-400">{{ t('directoryOffboarding.relay') }}</dt>
                <dd class="mt-1 break-all text-gray-700">{{ candidate.relay_user_id }}</dd>
              </div>
              <div>
                <dt class="text-xs font-medium uppercase tracking-wide text-gray-400">{{ t('directoryOffboarding.reason') }}</dt>
                <dd class="mt-1 break-words text-gray-700">{{ offboardingReasonLabel(candidate.reason, t) }}</dd>
              </div>
              <div>
                <dt class="text-xs font-medium uppercase tracking-wide text-gray-400">{{ t('directoryOffboarding.latestRun') }}</dt>
                <dd class="mt-1 text-gray-700">
                  {{ t('directoryOffboarding.runSummary', { id: candidate.directory_run_id }) }}
                  <span v-if="formatTimestamp(candidate.directory_run_at)" class="text-gray-500"> · {{ formatTimestamp(candidate.directory_run_at) }}</span>
                </dd>
              </div>
              <div>
                <dt class="text-xs font-medium uppercase tracking-wide text-gray-400">{{ t('directoryOffboarding.actionStatus') }}</dt>
                <dd class="mt-1">
                  <ElTag :type="offboardingStatusType(candidate.offboarding_status)" size="small">
                    {{ offboardingStatusLabel(candidate.offboarding_status, t) }}
                  </ElTag>
                </dd>
              </div>
              <div>
                <dt class="text-xs font-medium uppercase tracking-wide text-gray-400">{{ t('directoryOffboarding.tokenAccess') }}</dt>
                <dd class="mt-1 text-gray-700">
                  {{ candidate.token_valid_after
                    ? t('directoryOffboarding.tokenRevoked', { time: formatTimestamp(candidate.token_valid_after) })
                    : t('directoryOffboarding.tokenNotRevoked') }}
                </dd>
              </div>
            </dl>

            <div class="mt-4 flex flex-wrap justify-end gap-2">
              <ElButton
                :data-testid="`add-whitelist-${candidate.user_id}`"
                :loading="addingToWhitelist.has(candidate.user_id)"
                class="w-full sm:w-auto"
                :disabled="candidateBusy(candidate)"
                @click="openWhitelistDialog(candidate)"
              >
                {{ t('directoryOffboarding.addToWhitelist') }}
              </ElButton>
              <ElButton
                :data-testid="`disable-relay-user-${candidate.user_id}`"
                type="danger"
                class="w-full sm:w-auto"
                :disabled="candidateBusy(candidate)"
                @click="openDisableDialog(candidate)"
              >
                {{ t('directoryOffboarding.disableRelayUser') }}
              </ElButton>
            </div>
          </ElCard>
          </div>
        </div>
        <div
          v-if="showPagination"
          class="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 px-4 py-3"
        >
          <span data-testid="offboarding-page-range" class="hidden text-sm text-slate-500 md:block">
            {{ baseT('pagination.range', { start: pageStart, end: pageEnd, total }) }}
          </span>
          <ElPagination
            data-testid="offboarding-pagination"
            class="ml-auto"
            background
            :current-page="page"
            :page-size="pageSize"
            :page-sizes="FULL_PAGE_SIZES"
            :total="total"
            :pager-count="5"
            :disabled="loading"
            :layout="desktopPagination ? 'sizes, prev, pager, next' : 'prev, slot, next'"
            @current-change="lists.candidates.changePage"
            @size-change="lists.candidates.changeSize"
          >
            <span v-if="!desktopPagination" class="px-2 text-sm text-slate-600">
              {{ baseT('pagination.pageOf', { page, pages: totalPages }) }}
            </span>
          </ElPagination>
        </div>
      </section>
      </template>

      <template v-else-if="activeTab === 'disabled'">
        <ElAlert
          data-testid="offboarding-disabled-notice"
          :title="t('directoryOffboarding.disabledSubtitle')"
          type="info"
          :closable="false"
          show-icon
          class="max-w-5xl"
        />
        <ElAlert
          v-if="disabledMessage"
          data-testid="offboarding-disabled-success"
          :title="disabledMessage"
          type="success"
          :closable="false"
          show-icon
          class="max-w-5xl"
        />
        <ElAlert
          v-if="disabledError"
          data-testid="offboarding-disabled-error"
          :title="disabledError"
          type="error"
          :closable="false"
          show-icon
          class="max-w-5xl"
        >
          <ElButton data-testid="offboarding-page-retry" link type="primary" @click="lists.disabled.retry()">{{ baseT('pagination.retry') }}</ElButton>
        </ElAlert>

        <section data-testid="offboarding-disabled-surface" class="max-w-5xl overflow-hidden rounded-lg border border-slate-200 bg-white shadow-sm">
          <div class="flex flex-col gap-2 border-b border-slate-200 p-4 sm:flex-row sm:items-center">
            <div class="flex min-w-0 flex-1 flex-col gap-2 sm:flex-row">
              <ElInput
                v-model="disabledQuery"
                @keyup.enter="lists.disabled.search()"
                type="search"
                class="w-full sm:max-w-64"
                :placeholder="t('directoryOffboarding.disabledSearchPlaceholder')"
              />
              <ElButton data-testid="offboarding-disabled-search" class="shrink-0" @click="lists.disabled.search()">
                {{ t('adminUsers.search') }}
              </ElButton>
            </div>
          </div>

          <div class="p-4">
            <ElSkeleton v-if="disabledLoading && !hasDisabled" :rows="3" animated />
            <ElEmpty v-else-if="!disabledError && !hasDisabled" :description="t('directoryOffboarding.disabledEmpty')" />
            <div
              v-else
              data-testid="offboarding-disabled-grid"
              class="grid gap-4"
              :class="disabledUsers.length === 1 ? 'grid-cols-1' : 'lg:grid-cols-2'"
            >
              <ElCard
                v-for="entry in disabledUsers"
                :key="entry.action_id"
                :data-testid="`offboarding-disabled-${entry.user_id}`"
                shadow="never"
                class="min-w-0"
              >
                <template #header>
                  <div class="min-w-0">
                    <div class="truncate font-medium text-gray-900">{{ entry.username }}</div>
                    <div class="break-all text-sm text-gray-500">{{ entry.email }}</div>
                    <ElTag class="mt-2" effect="plain">{{ authSourceLabel(entry.auth_source, t) }}</ElTag>
                  </div>
                </template>

                <dl class="grid gap-3 text-sm sm:grid-cols-2">
                  <div>
                    <dt class="text-xs font-medium uppercase tracking-wide text-gray-400">{{ t('directoryOffboarding.disabledAt') }}</dt>
                    <dd class="mt-1 text-gray-700">{{ formatTimestamp(entry.disabled_at) || t('display.unknown') }}</dd>
                  </div>
                  <div>
                    <dt class="text-xs font-medium uppercase tracking-wide text-gray-400">{{ t('directoryOffboarding.trigger') }}</dt>
                    <dd class="mt-1 text-gray-700">{{ offboardingTriggerLabel(entry.trigger, t) }}</dd>
                  </div>
                  <div>
                    <dt class="text-xs font-medium uppercase tracking-wide text-gray-400">{{ t('directoryOffboarding.operator') }}</dt>
                    <dd class="mt-1 text-gray-700">{{ operatorLabel(entry) }}</dd>
                  </div>
                  <div>
                    <dt class="text-xs font-medium uppercase tracking-wide text-gray-400">{{ t('directoryOffboarding.relay') }}</dt>
                    <dd class="mt-1 break-all text-gray-700">{{ entry.relay_user_id }}</dd>
                  </div>
                </dl>

                <div class="mt-4 flex justify-end">
                  <ElButton
                    :data-testid="`restore-relay-user-${entry.user_id}`"
                    type="primary"
                    class="w-full sm:w-auto"
                    :disabled="disabledLoading || restoringUserID !== null"
                    @click="openRestoreDialog(entry)"
                  >
                    {{ t('directoryOffboarding.restore') }}
                  </ElButton>
                </div>
              </ElCard>
            </div>
          </div>

          <div
            v-if="showDisabledPagination"
            class="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 px-4 py-3"
          >
            <span class="hidden text-sm text-slate-500 md:block">
              {{ baseT('pagination.range', { start: (disabledPage - 1) * disabledPageSize + 1, end: Math.min(disabledTotal, disabledPage * disabledPageSize), total: disabledTotal }) }}
            </span>
            <ElPagination
              data-testid="offboarding-disabled-pagination"
              class="ml-auto"
              background
              :current-page="disabledPage"
              :page-size="disabledPageSize"
              :page-sizes="FULL_PAGE_SIZES"
              :total="disabledTotal"
              :pager-count="5"
              :disabled="disabledLoading"
              :layout="desktopPagination ? 'sizes, prev, pager, next' : 'prev, slot, next'"
              @current-change="lists.disabled.changePage"
              @size-change="lists.disabled.changeSize"
            >
              <span v-if="!desktopPagination" class="px-2 text-sm text-slate-600">
                {{ baseT('pagination.pageOf', { page: disabledPage, pages: disabledTotalPages }) }}
              </span>
            </ElPagination>
          </div>
        </section>
      </template>

      <template v-else>
        <ElAlert
          data-testid="offboarding-whitelist-notice"
          :title="t('directoryOffboarding.whitelistEffectNotice')"
          type="info"
          :closable="false"
          show-icon
          class="max-w-5xl"
        />
        <ElAlert
          v-if="whitelistMessage"
          data-testid="offboarding-whitelist-success"
          :title="whitelistMessage"
          type="success"
          :closable="false"
          show-icon
          class="max-w-5xl"
        />
        <ElAlert
          v-if="whitelistError"
          data-testid="offboarding-whitelist-error"
          :title="whitelistError"
          type="error"
          :closable="false"
          show-icon
          class="max-w-5xl"
        >
          <ElButton data-testid="offboarding-page-retry" link type="primary" @click="lists.whitelist.retry()">{{ baseT('pagination.retry') }}</ElButton>
        </ElAlert>

        <section data-testid="offboarding-whitelist-surface" class="max-w-5xl overflow-hidden rounded-lg border border-slate-200 bg-white shadow-sm">
          <div class="flex flex-col gap-2 border-b border-slate-200 p-4 sm:flex-row sm:items-center">
            <div class="flex min-w-0 flex-1 flex-col gap-2 sm:flex-row">
              <ElInput
                v-model="whitelistQuery"
                @keyup.enter="lists.whitelist.search()"
                type="search"
                class="w-full sm:max-w-64"
                :placeholder="t('directoryOffboarding.whitelistSearchPlaceholder')"
              />
              <ElButton data-testid="offboarding-whitelist-search" class="shrink-0" @click="lists.whitelist.search()">
                {{ t('adminUsers.search') }}
              </ElButton>
            </div>
          </div>

          <div class="p-4">
            <ElSkeleton v-if="whitelistLoading && !hasWhitelist" :rows="3" animated />
            <ElEmpty v-else-if="!whitelistError && !hasWhitelist" :description="t('directoryOffboarding.whitelistEmpty')" />
            <div
              v-else
              data-testid="offboarding-whitelist-grid"
              class="grid gap-4"
              :class="whitelist.length === 1 ? 'grid-cols-1' : 'lg:grid-cols-2'"
            >
              <ElCard
                v-for="entry in whitelist"
                :key="entry.user_id"
                :data-testid="`offboarding-whitelist-${entry.user_id}`"
                shadow="never"
                class="min-w-0"
              >
                <template #header>
                  <div class="min-w-0">
                    <div class="flex items-center gap-2">
                      <span class="truncate font-medium text-gray-900">{{ entry.username }}</span>
                      <ElTag v-if="entry.in_directory" data-testid="offboarding-whitelist-in-directory" type="success" size="small" effect="plain">
                        {{ t('directoryOffboarding.whitelistInDirectory') }}
                      </ElTag>
                    </div>
                    <div class="break-all text-sm text-gray-500">{{ entry.email }}</div>
                    <ElTag class="mt-2" effect="plain">{{ authSourceLabel(entry.auth_source, t) }}</ElTag>
                  </div>
                </template>

                <dl class="grid gap-3 text-sm sm:grid-cols-2">
                  <div>
                    <dt class="text-xs font-medium uppercase tracking-wide text-gray-400">{{ t('directoryOffboarding.relay') }}</dt>
                    <dd class="mt-1 break-all text-gray-700">{{ entry.relay_user_id }}</dd>
                  </div>
                  <div>
                    <dt class="text-xs font-medium uppercase tracking-wide text-gray-400">{{ t('directoryOffboarding.whitelistReason') }}</dt>
                    <dd class="mt-1 break-words text-gray-700">{{ entry.reason }}</dd>
                  </div>
                  <div class="sm:col-span-2">
                    <dt class="text-xs font-medium uppercase tracking-wide text-gray-400">{{ t('directoryOffboarding.tabWhitelist') }}</dt>
                    <dd class="mt-1 text-gray-700">
                      {{ t('directoryOffboarding.whitelistAddedBy', { id: entry.added_by_user_id, time: formatTimestamp(entry.created_at) }) }}
                    </dd>
                  </div>
                </dl>

                <div class="mt-4 flex justify-end">
                  <ElButton
                    :data-testid="`remove-whitelist-${entry.user_id}`"
                    class="w-full sm:w-auto"
                    :loading="removingWhitelistUserID === entry.user_id"
                    :disabled="whitelistLoading || removingWhitelistUserID !== null"
                    @click="removeWhitelistEntry(entry)"
                  >
                    {{ t('directoryOffboarding.removeFromWhitelist') }}
                  </ElButton>
                </div>
              </ElCard>
            </div>
          </div>

          <div
            v-if="showWhitelistPagination"
            class="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 px-4 py-3"
          >
            <span class="hidden text-sm text-slate-500 md:block">
              {{ baseT('pagination.range', { start: (whitelistPage - 1) * whitelistPageSize + 1, end: Math.min(whitelistTotal, whitelistPage * whitelistPageSize), total: whitelistTotal }) }}
            </span>
            <ElPagination
              data-testid="offboarding-whitelist-pagination"
              class="ml-auto"
              background
              :current-page="whitelistPage"
              :page-size="whitelistPageSize"
              :page-sizes="FULL_PAGE_SIZES"
              :total="whitelistTotal"
              :pager-count="5"
              :disabled="whitelistLoading"
              :layout="desktopPagination ? 'sizes, prev, pager, next' : 'prev, slot, next'"
              @current-change="lists.whitelist.changePage"
              @size-change="lists.whitelist.changeSize"
            >
              <span v-if="!desktopPagination" class="px-2 text-sm text-slate-600">
                {{ baseT('pagination.pageOf', { page: whitelistPage, pages: whitelistTotalPages }) }}
              </span>
            </ElPagination>
          </div>
        </section>
      </template>

      <ElDialog
        v-if="whitelistCandidate"
        :model-value="whitelistDialogOpen"
        append-to-body
        :show-close="false"
        align-center
        width="min(100%, 34rem)"
        :close-on-click-modal="!whitelistSubmitting"
        :close-on-press-escape="!whitelistSubmitting"
        @update:model-value="(value) => { if (!value) closeWhitelistDialog() }"
      >
        <template #header>
          <div data-testid="offboarding-whitelist-dialog" class="flex items-start justify-between gap-4">
            <div class="min-w-0">
              <h2 class="text-base font-semibold text-gray-900">{{ t('directoryOffboarding.addWhitelistTitle') }}</h2>
              <p class="mt-1 break-all text-sm text-gray-500">{{ whitelistCandidate.email }}</p>
            </div>
            <ElButton :disabled="whitelistSubmitting" @click="closeWhitelistDialog">
              {{ t('adminUsers.closeDialog') }}
            </ElButton>
          </div>
        </template>

        <ElAlert
          :title="t('directoryOffboarding.addWhitelistHint')"
          type="info"
          :closable="false"
          show-icon
        />
        <ElAlert
          class="mt-2"
          :title="t('directoryOffboarding.whitelistEffectNotice')"
          type="warning"
          :closable="false"
          show-icon
        />
        <label class="mt-4 block text-xs font-medium uppercase tracking-wide text-gray-500">
          {{ t('directoryOffboarding.whitelistReasonLabel') }}
          <ElInput
            v-model="whitelistReason"
            data-testid="offboarding-whitelist-reason"
            class="mt-1 block w-full"
            type="textarea"
            :rows="2"
            autofocus
            :placeholder="t('directoryOffboarding.whitelistReasonPlaceholder')"
            :disabled="whitelistSubmitting"
          />
        </label>
        <ElAlert
          v-if="whitelistDialogError"
          data-testid="offboarding-whitelist-dialog-error"
          class="mt-3"
          type="error"
          :closable="false"
          show-icon
          :title="whitelistDialogError"
        />

        <template #footer>
          <div class="flex justify-end gap-2">
            <ElButton :disabled="whitelistSubmitting" @click="closeWhitelistDialog">
              {{ t('adminUsers.cancelDisableUser') }}
            </ElButton>
            <ElButton
              data-testid="offboarding-whitelist-submit"
              type="primary"
              :loading="whitelistSubmitting"
              :disabled="!canSubmitWhitelist"
              @click="submitWhitelist"
            >
              {{ t('directoryOffboarding.confirmAddWhitelist') }}
            </ElButton>
          </div>
        </template>
      </ElDialog>

      <ElDialog
        v-if="selectedCandidate"
        :model-value="disableDialogOpen"
        append-to-body
        :show-close="false"
        align-center
        width="min(100%, 32rem)"
        :close-on-click-modal="disablingUserID === null"
        :close-on-press-escape="disablingUserID === null"
        @update:model-value="(value) => { if (!value) closeDisableDialog() }"
      >
        <template #header>
          <div data-testid="offboarding-disable-dialog" class="flex items-start justify-between gap-4">
            <div class="min-w-0">
              <h2 class="text-base font-semibold text-gray-900">{{ t('adminUsers.disableUserConfirmTitle') }}</h2>
              <p class="mt-1 truncate text-sm text-gray-500">{{ selectedCandidate.email }}</p>
            </div>
            <ElButton :disabled="disablingUserID !== null" @click="closeDisableDialog">
              {{ t('adminUsers.closeDialog') }}
            </ElButton>
          </div>
        </template>

        <ElAlert
          type="error"
          :closable="false"
          show-icon
          :title="t('directoryOffboarding.effectNotice')"
        />
        <label class="mt-4 block text-xs font-medium uppercase tracking-wide text-gray-500">
          {{ t('adminUsers.disableUserConfirmHint', { email: selectedCandidate.email }) }}
          <ElInput
            v-model="confirmationEmail"
            :data-testid="`confirm-email-${selectedCandidate.user_id}`"
            class="mt-1 block w-full"
            autofocus
            :placeholder="selectedCandidate.email"
            :disabled="disablingUserID !== null"
          />
        </label>
        <ElAlert
          v-if="disableError"
          data-testid="offboarding-disable-error"
          class="mt-3"
          type="error"
          :closable="false"
          show-icon
          :title="disableError"
        />

        <template #footer>
          <div class="flex justify-end gap-2">
            <ElButton :disabled="disablingUserID !== null" @click="closeDisableDialog">
              {{ t('adminUsers.cancelDisableUser') }}
            </ElButton>
            <ElButton
              :data-testid="`confirm-disable-relay-user-${selectedCandidate.user_id}`"
              type="danger"
              :loading="disablingUserID === selectedCandidate.user_id"
              :disabled="!disableConfirmationMatches || disablingUserID !== null"
              @click="disableCandidate(selectedCandidate)"
            >
              {{ disablingUserID === selectedCandidate.user_id ? t('adminUsers.working') : t('adminUsers.confirmDisableUser') }}
            </ElButton>
          </div>
        </template>
      </ElDialog>

      <ElDialog
        v-if="restoreTarget"
        :model-value="restoreDialogOpen"
        append-to-body
        :show-close="false"
        align-center
        width="min(100%, 32rem)"
        :close-on-click-modal="restoringUserID === null"
        :close-on-press-escape="restoringUserID === null"
        @update:model-value="(value) => { if (!value) closeRestoreDialog() }"
      >
        <template #header>
          <div data-testid="offboarding-restore-dialog" class="flex items-start justify-between gap-4">
            <div class="min-w-0">
              <h2 class="text-base font-semibold text-gray-900">{{ t('directoryOffboarding.restoreTitle') }}</h2>
              <p class="mt-1 break-all text-sm text-gray-500">{{ restoreTarget.email }}</p>
            </div>
            <ElButton :disabled="restoringUserID !== null" @click="closeRestoreDialog">
              {{ t('adminUsers.closeDialog') }}
            </ElButton>
          </div>
        </template>

        <ElAlert
          type="warning"
          :closable="false"
          show-icon
          :title="t('directoryOffboarding.restoreHint')"
        />
        <ElAlert
          v-if="restoreError"
          data-testid="offboarding-restore-error"
          class="mt-3"
          type="error"
          :closable="false"
          show-icon
          :title="restoreError"
        />

        <template #footer>
          <div class="flex justify-end gap-2">
            <ElButton :disabled="restoringUserID !== null" @click="closeRestoreDialog">
              {{ t('directoryOffboarding.cancelRestore') }}
            </ElButton>
            <ElButton
              :data-testid="`confirm-restore-${restoreTarget.user_id}`"
              type="primary"
              :loading="restoringUserID === restoreTarget.user_id"
              :disabled="restoringUserID !== null"
              @click="confirmRestore(restoreTarget)"
            >
              {{ t('directoryOffboarding.confirmRestore') }}
            </ElButton>
          </div>
        </template>
      </ElDialog>
    </div>
  </AppLayout>
</template>
