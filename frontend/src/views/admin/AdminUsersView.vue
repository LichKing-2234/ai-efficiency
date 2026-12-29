<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, useId, watch } from 'vue'
import type { Directive } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '@/components/AppLayout.vue'
import AdminDepartmentPicker from '@/components/admin/AdminDepartmentPicker.vue'
import AdminSubscriptionReview from '@/components/admin/AdminSubscriptionReview.vue'
import AdminSubscriptionResults from '@/components/admin/AdminSubscriptionResults.vue'
import { useAdminSubscriptionJobs } from '@/composables/useAdminSubscriptionJobs'
import { useSubscriptionLabels } from '@/composables/useSubscriptionLabels'
import { useMediaQuery } from '@/composables/useMediaQuery'
import { useAdminUsersWorkflow } from '@/composables/useAdminUsersWorkflow'
import DepartmentTreeToggle from '@/components/DepartmentTreeToggle.vue'
import {
  createAdminOrgAccount,
  disableAdminUserAccess,
  listAdminUserDepartmentChildren,
  listAdminUsers,
  listAdminUserSubscriptionOptions,
  revealAdminUserRelayPassword,
} from '@/api/adminUsers'
import { authSourceLabel, userRoleLabel } from '@/utils/displayLabels'
import { FULL_PAGE_SIZES } from '@/utils/pagination'
import type {
  AdminAssignableSubscriptionProvider,
  AdminDirectoryDepartmentSummary,
  AdminManageSubscriptionsRequest,
  AdminDepartmentOption,
  AdminSubscriptionManageOperation,
  AdminSubscriptionManageScope,
  AdminUser,
  AdminUserAccessStatus,
} from '@/types'

function markAdminUserRow(element: HTMLElement) {
  element.closest('tr')?.setAttribute('data-admin-user-row', '')
}

const vAdminUserRow: Directive<HTMLElement> = {
  mounted: markAdminUserRow,
  updated: markAdminUserRow,
}

function tableAdminUser(row: unknown) {
  return row as AdminUser
}

const { t, locale, operationName, scopeName, userCount } = useSubscriptionLabels()
const route = useRoute()
const router = useRouter()
const departmentFilterLabelID = useId()
const desktopUserRows = useMediaQuery('(min-width: 1440px)')
const desktopPagination = useMediaQuery('(min-width: 768px)')
const subscriptionProviders = ref<AdminAssignableSubscriptionProvider[]>([])
const subscriptionOptionsLoading = ref(false)
const subscriptionOptionsError = ref('')
const plaintextDialog = reactive<{
  open: boolean
  user: AdminUser | null
  loading: boolean
  message: string
  messageType: 'success' | 'error' | ''
}>({
  open: false,
  user: null,
  loading: false,
  message: '',
  messageType: '',
})
const disableAccessDialog = reactive<{
  open: boolean
  user: AdminUser | null
  confirmEmail: string
  loading: boolean
  message: string
  messageType: 'success' | 'error' | ''
}>({
  open: false,
  user: null,
  confirmEmail: '',
  loading: false,
  message: '',
  messageType: '',
})
const disableAccessConfirmInput = ref<{ input?: HTMLInputElement } | null>(null)
const {
  job: subscriptionJob, expanded: subscriptionPanelExpanded, checking, problem: jobError,
  notify: showJobNotice, running, locked: subscriptionLocked, submitting, submitReviewed, checkProgress,
  uncertain, canResume, resumeEditing,
} = useAdminSubscriptionJobs()
const selectedDepartment = ref<AdminDepartmentOption | null>(null)
const reviewOpen = ref(false)
const impact = ref<HTMLElement>()
const resultsPanel = ref<InstanceType<typeof AdminSubscriptionResults>>()
const offscreen = ref(false)
const subscriptionForm = reactive<{
  scope: AdminSubscriptionManageScope
  operation: AdminSubscriptionManageOperation
  provider_id: number | null
  group_id: string
  days: number
}>({
  scope: 'selected',
  operation: 'add',
  provider_id: null,
  group_id: '',
  days: 30,
})
const subscriptionPanelForcedOpen = computed(() => submitting.value || uncertain.value || (running.value && !jobError.value))
const subscriptionToolsVisible = computed(() => subscriptionPanelExpanded.value || subscriptionPanelForcedOpen.value)
const adminUsersWorkflow = useAdminUsersWorkflow({
  route,
  router,
  loadUsers: async (params) => {
    const response = await listAdminUsers(params)
    return response.data.data ?? { items: [], total: 0, page: params.page ?? 1, page_size: params.page_size ?? 20 }
  },
  loadDepartmentChildren: async (params) => {
    const response = await listAdminUserDepartmentChildren(params)
    return response.data.data ?? {
      items: [],
      parent_department_id: params.parent_department_id ?? '',
      total: 0,
      page: params.page ?? 1,
      page_size: params.page_size ?? 25,
    }
  },
  userLoadError: (err: any) => err.response?.data?.message || err.message || t('adminUsers.loadFailed'),
  departmentLoadError: (err: any) => err.response?.data?.message || err.message || t('adminUsers.departmentsLoadFailed'),
})
const {
  rows,
  total,
  loading,
  error,
  filters,
  filteredCount,
  rootDepartments,
  departmentsLoading,
  departmentsError,
  selectedUserIds,
  selectedCount,
  allVisibleSelected,
  visibleSelectionIndeterminate,
  totalPages,
  pageStart,
  pageEnd,
  showUserPagination,
  activeViewLoading,
  visibleDepartmentRows,
  showRootDepartmentPagination,
  setSearchQuery,
  applySearch,
  changeDepartmentFilter,
  changeAccessStatusFilter,
  setView: setAdminUsersView,
  refreshActiveView,
  openDepartmentUsers,
  changePageSize,
  changePage,
  departmentExpanded,
  departmentHasChildren,
  toggleDepartment,
  departmentChildrenLoading,
  departmentChildrenError,
  departmentChildrenEmpty,
  canLoadMoreDepartmentChildren,
  loadMoreDepartmentChildren,
  changeRootDepartmentPage,
  setUserSelected,
  setAllVisibleSelected,
  buildBulkTarget,
} = adminUsersWorkflow

const showMobileUserRows = computed(() => filters.view === 'users' && rows.value.length > 0 && !desktopUserRows.value)
const showDesktopUserRows = computed(() => filters.view === 'users' && rows.value.length > 0 && desktopUserRows.value)
const bulkGroups = computed(() => subscriptionProviders.value.find((provider) => provider.id === subscriptionForm.provider_id)?.groups ?? [])
const bulkUsesDays = computed(() => subscriptionForm.operation === 'add' || subscriptionForm.operation === 'extend')
const dangerous = computed(() => ['reset_quota', 'remove'].includes(subscriptionForm.operation))
const providerName = (id: number | null) => subscriptionProviders.value.find(p => p.id === id)?.display_name || (id ? `#${id}` : '')
const groupName = (providerId: number | null, groupId: string) =>
  subscriptionProviders.value.find(p => p.id === providerId)?.groups.find(g => g.group_id === groupId)?.group_name || (groupId ? `#${groupId}` : '')
const targetGroup = computed(() => groupName(subscriptionForm.provider_id, subscriptionForm.group_id))
const targetCount = computed(() => {
  if (subscriptionForm.scope === 'selected') return selectedCount.value
  if (subscriptionForm.scope === 'current_filter') return filteredCount.value
  return null
})
const countLabel = computed(() => targetCount.value === null
  ? t('adminReview.countLater') : userCount(targetCount.value))
const criteria = computed(() => {
  if (subscriptionForm.scope === 'selected') return [t('adminReview.onlySelected')]
  if (subscriptionForm.scope === 'all_mapped') return [t('adminReview.allMapped')]
  const labels: string[] = []
  if (filters.q.trim()) labels.push(t('adminReview.search', { query: filters.q.trim() }))
  if (filters.department_id) {
    const option = selectedDepartment.value
    const name = option?.external_id === filters.department_id ? option.display_path || option.name : ''
    const department = name ? `${name} (${filters.department_id})` : filters.department_id
    labels.push(t('adminReview.dept', { department }))
  }
  if (filters.access_status) labels.push(accessStatusText(filters.access_status as AdminUserAccessStatus))
  if (!labels.length) labels.push(t('adminReview.noFilters'))
  return [...labels, t('adminReview.allPages')]
})
const reviewHint = computed(() => {
  if (targetCount.value === 0) return t(subscriptionForm.scope === 'selected' ? 'adminReview.needUsers' : 'adminReview.empty')
  if ((targetCount.value ?? 0) > 500) return t('adminReview.tooMany')
  if (!subscriptionForm.provider_id || !subscriptionForm.group_id) return t('adminReview.noGroup')
  if (bulkUsesDays.value && (!Number.isSafeInteger(subscriptionForm.days) || subscriptionForm.days <= 0)) return t('adminReview.invalidDays')
  return ''
})
const reviewPayload = computed<AdminManageSubscriptionsRequest | null>(() => {
  if (filters.view !== 'users' || !subscriptionForm.provider_id || reviewHint.value) return null
  const { scope, operation, provider_id, group_id, days } = subscriptionForm
  return {
    scope, operation, provider_id, group_id, ...buildBulkTarget(scope),
    ...(operation === 'add' ? { validity_days: days } : operation === 'extend' ? { days } : {}),
  }
})
const canReview = computed(() => !!reviewPayload.value && !subscriptionLocked.value && !subscriptionOptionsLoading.value && !loading.value)
watch(reviewPayload, () => { reviewOpen.value = false })
watch(impact, (element, _, cleanup) => {
  offscreen.value = false
  if (!element || typeof IntersectionObserver === 'undefined') return
  const observer = new IntersectionObserver(([entry]) => { offscreen.value = !entry.isIntersecting })
  observer.observe(element)
  cleanup(() => observer.disconnect())
}, { flush: 'post' })
const dockVisible = computed(() => offscreen.value && !reviewOpen.value && (subscriptionToolsVisible.value || showJobNotice.value))
const disableAccessConfirmMatches = computed(() => {
  if (!disableAccessDialog.user) return false
  return disableAccessDialog.confirmEmail.trim().toLowerCase() === disableAccessDialog.user.email.trim().toLowerCase()
})
const disableAccessCompleted = computed(() => disableAccessDialog.messageType === 'success')
async function loadSubscriptionOptions() {
  subscriptionOptionsLoading.value = true
  subscriptionOptionsError.value = ''
  try {
    const res = await listAdminUserSubscriptionOptions()
    subscriptionProviders.value = res.data.data?.providers ?? []
    ensureBulkSubscriptionDefaults()
  } catch (err: any) {
    subscriptionProviders.value = []
    subscriptionOptionsError.value = err.response?.data?.message || err.message || t('adminUsers.loadSubscriptionsFailed')
  } finally {
    subscriptionOptionsLoading.value = false
  }
}

function handleAdminUsersViewChange(view: string | number | boolean | undefined) {
  if (view === 'users' || view === 'departments') void setAdminUsersView(view)
}

function formatDate(value?: string | null) {
  if (!value) return '-'
  return new Date(value).toLocaleString(locale.value)
}

function relayMappingLabel(user: AdminUser) {
  return user.relay_user_id == null ? t('adminUsers.notMapped') : `${t('adminUsers.mapped')} #${user.relay_user_id}`
}

function accessStatusLabel(user: AdminUser) {
  return accessStatusText(adminUserAccessStatus(user))
}

function adminUserAccessStatus(user: AdminUser): AdminUserAccessStatus {
  if (user.access_status === 'disabled' || user.token_valid_after || user.relay_disabled_at || user.offboarding_status === 'succeeded') {
    return 'disabled'
  }
  if (user.access_status === 'configured' || user.relay_auth_password) {
    return 'configured'
  }
  return 'missing_credential'
}

function accessStatusText(status: AdminUserAccessStatus | '') {
  if (status === 'disabled') return t('adminUsers.disabled')
  if (status === 'configured') return t('adminUsers.configured')
  if (status === 'missing_credential') return t('adminUsers.missingRelayCredential')
  return t('adminUsers.allAccessStatuses')
}

function accessStatusTagType(user: AdminUser): 'danger' | 'success' | 'warning' {
  const status = adminUserAccessStatus(user)
  if (status === 'disabled') return 'danger'
  if (status === 'configured') return 'success'
  return 'warning'
}

function canDisableAccess(user: AdminUser) {
  return adminUserAccessStatus(user) !== 'disabled' && user.relay_user_id != null
}

function isDisablingAccess(user: AdminUser) {
  return disableAccessDialog.loading && disableAccessDialog.user?.id === user.id
}

function departmentLabel(user: AdminUser) {
  return user.department?.display_path || user.department?.name || t('adminUsers.unmatchedDepartment')
}

function departmentDisplayLabel(department: AdminDirectoryDepartmentSummary) {
  return department.display_path || department.name || department.external_id
}

function memberCountLabel(count: number) {
  return t(count === 1 ? 'adminUsers.memberCountSingular' : 'adminUsers.memberCountPlural', { count })
}

function matchedUserCountLabel(count: number) {
  return t(count === 1 ? 'adminUsers.matchedUserCountSingular' : 'adminUsers.matchedUserCountPlural', { count })
}

function departmentDepth(depthValue: number) {
  const depth = Number(depthValue)
  return Number.isFinite(depth) && depth > 0 ? Math.min(depth, 8) : 0
}

function departmentIndentStyle(depthValue: number) {
  const depth = departmentDepth(depthValue)
  return { paddingLeft: depth === 0 ? '1rem' : `${depth * 1.25}rem` }
}

function departmentAriaLevel(depthValue: number) {
  return String(departmentDepth(depthValue) + 1)
}

function subtreeMemberCountLabel(department: AdminDirectoryDepartmentSummary) {
  const count = department.subtree_member_count ?? department.member_count
  return t(count === 1 ? 'adminUsers.subtreeMemberCountSingular' : 'adminUsers.subtreeMemberCountPlural', { count })
}

function subtreeMatchedUserCountLabel(department: AdminDirectoryDepartmentSummary) {
  const count = department.subtree_matched_user_count ?? department.matched_user_count
  return t(count === 1 ? 'adminUsers.subtreeMatchedUserCountSingular' : 'adminUsers.subtreeMatchedUserCountPlural', { count })
}

function representativeCountLabel(department: AdminDirectoryDepartmentSummary) {
  return t('adminUsers.representativeMatchedCount', {
    matched: department.matched_representative_count ?? 0,
    total: department.representative_count ?? 0,
  })
}

function defaultSubscriptionProvider() {
  return subscriptionProviders.value.find((provider) => provider.groups.length > 0) ?? subscriptionProviders.value[0] ?? null
}

function ensureBulkSubscriptionDefaults() {
  if (subscriptionProviders.value.length === 0) {
    subscriptionForm.provider_id = null
    subscriptionForm.group_id = ''
    return
  }
  const currentProvider = subscriptionProviders.value.find((provider) => provider.id === subscriptionForm.provider_id)
  const provider = currentProvider?.groups.length ? currentProvider : defaultSubscriptionProvider()
  subscriptionForm.provider_id = provider?.id ?? null
  const currentGroupStillAvailable = provider?.groups.some((group) => group.group_id === subscriptionForm.group_id)
  if (!currentGroupStillAvailable) {
    subscriptionForm.group_id = provider?.groups[0]?.group_id ?? ''
  }
}

function openReview() {
  if (canReview.value) reviewOpen.value = true
}

async function showResults(failures = false) {
  subscriptionPanelExpanded.value = true
  await nextTick()
  await resultsPanel.value?.focusResults(failures)
}

async function startReviewedJob(request: AdminManageSubscriptionsRequest, revision: string) {
  if (subscriptionLocked.value) return
  await submitReviewed(request, revision)
  reviewOpen.value = false
  if (uncertain.value) await showForm()
  else if (subscriptionJob.value) await showResults()
}

async function showForm() {
  subscriptionPanelExpanded.value = true
  await nextTick()
  impact.value?.focus({ preventScroll: true })
  impact.value?.scrollIntoView?.({ block: 'start' })
}

function setBulkProvider(value: string) {
  const parsed = Number(value)
  subscriptionForm.provider_id = Number.isFinite(parsed) && parsed > 0 ? parsed : null
  subscriptionForm.group_id = bulkGroups.value[0]?.group_id ?? ''
}

function setBulkGroup(value: string) {
  subscriptionForm.group_id = value
}

function setBulkDays(value: string) {
  const parsed = Number(value)
  subscriptionForm.days = Number.isFinite(parsed) ? parsed : 0
}

function setSubscriptionScope(value: string) {
  if (value === 'selected' || value === 'current_filter' || value === 'all_mapped') {
    subscriptionForm.scope = value
  }
}

function setSubscriptionOperation(value: string) {
  if (value === 'add' || value === 'extend' || value === 'remove' || value === 'reset_quota') {
    subscriptionForm.operation = value
    if (value === 'add' && subscriptionForm.days <= 0) subscriptionForm.days = 30
    if (value === 'extend' && subscriptionForm.days <= 0) subscriptionForm.days = 7
  }
}

function operationDaysLabel() {
  return subscriptionForm.operation === 'extend' ? t('adminUsers.extensionDays') : t('adminUsers.validityDays')
}

const orgAccountDialog = reactive({
  open: false,
  username: '',
  password: '',
  confirmPassword: '',
  loading: false,
  message: '',
})

function openOrgAccountDialog() {
  ElMessage.closeAll()
  orgAccountDialog.open = true
  orgAccountDialog.username = ''
  orgAccountDialog.password = ''
  orgAccountDialog.confirmPassword = ''
  orgAccountDialog.loading = false
  orgAccountDialog.message = ''
}

async function submitOrgAccount() {
  orgAccountDialog.message = ''
  const username = orgAccountDialog.username.trim()
  if (!username) {
    orgAccountDialog.message = t('adminUsers.orgAccountFailed')
    return
  }
  if (orgAccountDialog.password.length < 8) {
    orgAccountDialog.message = t('adminUsers.orgAccountPasswordTooShort')
    return
  }
  if (orgAccountDialog.password !== orgAccountDialog.confirmPassword) {
    orgAccountDialog.message = t('adminUsers.orgAccountPasswordMismatch')
    return
  }
  orgAccountDialog.loading = true
  try {
    const res = await createAdminOrgAccount({ username, password: orgAccountDialog.password })
    if (res.data?.data) {
      orgAccountDialog.open = false
      ElMessage.success(t('adminUsers.orgAccountCreated'))
      await refreshActiveView()
    }
  } catch (err: any) {
    orgAccountDialog.message = err.response?.data?.message || err.message || t('adminUsers.orgAccountFailed')
  } finally {
    orgAccountDialog.loading = false
  }
}

async function copyEncrypted(user: AdminUser) {
  if (!user.relay_auth_password) {
    ElMessage.error(t('adminUsers.noEncryptedPassword'))
    return
  }
  try {
    await navigator.clipboard.writeText(user.relay_auth_password)
    ElMessage.success(t('adminUsers.copiedEncrypted'))
  } catch (err: any) {
    ElMessage.error(err.message || t('adminUsers.copyFailed'))
  }
}

function requestPlaintextCopy(user: AdminUser) {
  ElMessage.closeAll()
  plaintextDialog.open = true
  plaintextDialog.user = user
  plaintextDialog.loading = false
  plaintextDialog.message = ''
  plaintextDialog.messageType = ''
}

function requestDisableAccess(user: AdminUser) {
  ElMessage.closeAll()
  disableAccessDialog.open = true
  disableAccessDialog.user = user
  disableAccessDialog.confirmEmail = ''
  disableAccessDialog.loading = false
  disableAccessDialog.message = ''
  disableAccessDialog.messageType = ''
  void focusDisableAccessConfirmation()
}

function closePlaintextDialog() {
  if (plaintextDialog.loading) return
  plaintextDialog.open = false
  plaintextDialog.user = null
  plaintextDialog.message = ''
  plaintextDialog.messageType = ''
}

function closeDisableAccessDialog() {
  if (disableAccessDialog.loading) return
  disableAccessDialog.open = false
  disableAccessDialog.user = null
  disableAccessDialog.confirmEmail = ''
  disableAccessDialog.message = ''
  disableAccessDialog.messageType = ''
}

async function focusDisableAccessConfirmation() {
  await nextTick()
  await nextTick()
  await nextTick()
  disableAccessConfirmInput.value?.input?.focus()
}

async function confirmCopyPlaintext() {
  const user = plaintextDialog.user
  if (!user) return
  plaintextDialog.loading = true
  plaintextDialog.message = ''
  plaintextDialog.messageType = ''
  try {
    const res = await revealAdminUserRelayPassword(user.id)
    const password = res.data.data?.password || ''
    if (!password) {
      plaintextDialog.message = t('adminUsers.noPlaintextReturned')
      plaintextDialog.messageType = 'error'
      return
    }
    await navigator.clipboard.writeText(password)
    plaintextDialog.message = t('adminUsers.copiedPlaintext')
    plaintextDialog.messageType = 'success'
  } catch (err: any) {
    plaintextDialog.message = err.response?.data?.message || err.message || t('adminUsers.copyFailed')
    plaintextDialog.messageType = 'error'
  } finally {
    plaintextDialog.loading = false
  }
}

async function confirmDisableAccess() {
  const user = disableAccessDialog.user
  if (!user || !disableAccessConfirmMatches.value) return
  disableAccessDialog.loading = true
  disableAccessDialog.message = ''
  disableAccessDialog.messageType = ''
  try {
    const res = await disableAdminUserAccess(user.id, { confirm_email: disableAccessDialog.confirmEmail.trim() })
    const disabledAt = res.data.data?.relay_disabled_at || new Date().toISOString()
    const index = rows.value.findIndex((row) => row.id === user.id)
    if (index >= 0) {
      rows.value[index] = {
        ...rows.value[index],
        access_status: 'disabled',
        relay_disabled_at: disabledAt,
      }
    }
    disableAccessDialog.message = t('adminUsers.disabledUser', { email: user.email })
    disableAccessDialog.messageType = 'success'
  } catch (err: any) {
    disableAccessDialog.message = err.response?.data?.message || err.message || t('adminUsers.disableAccessFailed')
    disableAccessDialog.messageType = 'error'
  } finally {
    disableAccessDialog.loading = false
  }
}

onMounted(() => {
  void adminUsersWorkflow.start()
  void loadSubscriptionOptions()
})
onBeforeUnmount(() => {
  adminUsersWorkflow.dispose()
})
</script>

<template>
  <AppLayout>
    <div class="flex flex-col gap-5">
      <div class="order-1 flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <h1 class="text-2xl font-bold text-gray-900">{{ t('nav.userManagement') }}</h1>
          <p class="mt-1 text-sm text-gray-500">{{ t('adminUsers.subtitle') }}</p>
        </div>
        <div class="flex shrink-0 gap-2 self-start sm:self-auto">
          <ElButton
            data-testid="admin-users-refresh"
            class="whitespace-nowrap"
            :disabled="activeViewLoading"
            @click="refreshActiveView"
          >
            {{ activeViewLoading ? t('adminUsers.loading') : t('adminUsers.refresh') }}
          </ElButton>
        </div>
      </div>

      <ElRadioGroup class="order-2" :model-value="filters.view" @change="handleAdminUsersViewChange">
        <ElRadioButton
          data-testid="admin-users-view-users"
          value="users"
        >
          {{ t('adminUsers.userView') }}
        </ElRadioButton>
        <ElRadioButton
          data-testid="admin-users-view-departments"
          value="departments"
        >
          {{ t('adminUsers.departmentView') }}
        </ElRadioButton>
      </ElRadioGroup>

      <div v-if="filters.view === 'users'" class="order-3 rounded-lg bg-white p-4 shadow">
        <div data-testid="admin-users-filter-grid" class="grid gap-3 xl:grid-cols-[minmax(0,1fr)_220px_180px_auto]">
          <label data-testid="admin-users-search-field" class="text-xs font-medium uppercase tracking-wide text-gray-500">
            {{ t('adminUsers.search') }}
            <ElInput
              :model-value="filters.q"
              data-testid="admin-users-search"
              class="mt-1 w-full"
              :placeholder="t('adminUsers.searchPlaceholder')"
              @update:model-value="setSearchQuery(String($event))"
              @keyup.enter="applySearch"
            />
          </label>
	          <div class="text-xs font-medium uppercase tracking-wide text-gray-500">
	            <span :id="departmentFilterLabelID" data-testid="admin-users-department-label">{{ t('adminUsers.department') }}</span>
	            <AdminDepartmentPicker
	              :model-value="filters.department_id"
	              :labelled-by="departmentFilterLabelID"
	              @change="changeDepartmentFilter"
                @select="selectedDepartment = $event"
	            />
	          </div>
          <div class="text-xs font-medium uppercase tracking-wide text-gray-500">
            <span>{{ t('adminUsers.accessStatus') }}</span>
            <ElSelect
              :model-value="filters.access_status"
              data-testid="admin-users-access-status-filter"
              class="mt-1 w-full"
              :teleported="false"
              :aria-label="t('adminUsers.accessStatus')"
              @change="changeAccessStatusFilter(String($event))"
            >
              <ElOption data-testid="admin-users-access-status-option-all" value="" :label="t('adminUsers.allAccessStatuses')" />
              <ElOption data-testid="admin-users-access-status-option-configured" value="configured" :label="t('adminUsers.configured')" />
              <ElOption data-testid="admin-users-access-status-option-disabled" value="disabled" :label="t('adminUsers.disabled')" />
              <ElOption data-testid="admin-users-access-status-option-missing-credential" value="missing_credential" :label="t('adminUsers.missingRelayCredential')" />
            </ElSelect>
          </div>
          <div class="flex items-end">
            <ElButton
              data-testid="admin-users-search-button"
              type="primary"
              :disabled="loading"
              @click="applySearch"
            >
              {{ t('adminUsers.search') }}
            </ElButton>
          </div>
        </div>
        <ElAlert v-if="error" class="mt-3" type="error" :closable="false" show-icon :title="error" />
	      </div>

      <div
        v-if="filters.view === 'users'"
        ref="impact"
        data-testid="admin-users-subscription-panel"
        tabindex="-1"
        class="order-5 scroll-mt-16 rounded-lg bg-white p-4 shadow focus-visible:outline-blue-500"
      >
        <div class="flex flex-wrap items-start justify-between gap-2">
          <div>
            <h2 class="text-sm font-semibold uppercase tracking-wide text-gray-900">{{ t('adminUsers.subscriptionManagement') }}</h2>
            <p v-if="!subscriptionToolsVisible" class="mt-1 text-sm text-gray-500">{{ scopeName(subscriptionForm.scope) }} · {{ countLabel }}</p>
            <ElButton
              v-if="subscriptionJob?.failed_count" data-testid="subscription-failures" type="danger" link
              class="mt-1" @click="showResults(true)"
            >
              {{ t('adminReview.failures', { count: subscriptionJob.failed_count }) }}
            </ElButton>
          </div>
          <ElButton
            data-testid="admin-users-subscription-toggle"
            class="shrink-0"
            :disabled="subscriptionPanelForcedOpen"
            :aria-expanded="subscriptionToolsVisible"
            @click="subscriptionPanelExpanded = !subscriptionPanelExpanded"
          >
            {{ subscriptionToolsVisible ? t('user.hide') : t('adminUsers.subscriptionManagement') }}
          </ElButton>
        </div>

        <div
          v-show="subscriptionToolsVisible"
          data-testid="admin-users-subscription-tools"
        >
          <ElAlert v-if="subscriptionOptionsError" class="mt-3" type="error" :closable="false" show-icon :title="subscriptionOptionsError" />

          <div class="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-[150px_150px_minmax(0,1fr)_minmax(0,1fr)_115px]">
            <div class="text-xs font-medium uppercase tracking-wide text-gray-500">
              <span>{{ t('adminUsers.subscriptionScope') }}</span>
              <ElSelect
                data-testid="subscription-scope"
                class="mt-1 w-full"
                :model-value="subscriptionForm.scope"
                :teleported="false"
                :aria-label="t('adminUsers.subscriptionScope')"
                :disabled="subscriptionLocked"
                @change="setSubscriptionScope(String($event))"
              >
                <ElOption data-testid="subscription-scope-option-selected" value="selected" :label="t('adminUsers.scopeSelected')" />
                <ElOption data-testid="subscription-scope-option-current-filter" value="current_filter" :label="t('adminUsers.scopeCurrentFilter')" />
                <ElOption data-testid="subscription-scope-option-all-mapped" value="all_mapped" :label="t('adminUsers.scopeAllMapped')" />
              </ElSelect>
            </div>

            <div class="text-xs font-medium uppercase tracking-wide text-gray-500">
              <span>{{ t('adminUsers.subscriptionOperation') }}</span>
              <ElSelect
                data-testid="subscription-operation"
                class="mt-1 w-full"
                :model-value="subscriptionForm.operation"
                :teleported="false"
                :aria-label="t('adminUsers.subscriptionOperation')"
                :disabled="subscriptionLocked"
                @change="setSubscriptionOperation(String($event))"
              >
                <ElOption data-testid="subscription-operation-option-add" value="add" :label="t('adminUsers.operationAdd')" />
                <ElOption data-testid="subscription-operation-option-extend" value="extend" :label="t('adminUsers.operationExtend')" />
                <ElOption data-testid="subscription-operation-option-remove" value="remove" :label="t('adminUsers.operationRemove')" />
                <ElOption data-testid="subscription-operation-option-reset-quota" value="reset_quota" :label="t('adminUsers.operationResetQuota')" />
              </ElSelect>
            </div>

            <div class="text-xs font-medium uppercase tracking-wide text-gray-500">
              <span>{{ t('adminUsers.selectProvider') }}</span>
              <ElSelect
                data-testid="subscription-provider"
                class="mt-1 w-full"
                :model-value="subscriptionForm.provider_id ?? ''"
                :teleported="false"
                :aria-label="t('adminUsers.selectProvider')"
                :disabled="subscriptionOptionsLoading || subscriptionLocked"
                @change="setBulkProvider(String($event))"
              >
                <ElOption data-testid="subscription-provider-option-empty" value="" :label="t('adminUsers.selectProvider')" />
                <ElOption
                  v-for="provider in subscriptionProviders"
                  :key="provider.id"
                  :data-testid="`subscription-provider-option-${provider.id}`"
                  :value="provider.id"
                  :label="provider.display_name"
                />
              </ElSelect>
            </div>

            <div class="text-xs font-medium uppercase tracking-wide text-gray-500">
              <span>{{ t('adminUsers.selectGroup') }}</span>
              <ElSelect
                data-testid="subscription-group"
                class="mt-1 w-full"
                :model-value="subscriptionForm.group_id"
                :teleported="false"
                :aria-label="t('adminUsers.selectGroup')"
                :disabled="subscriptionOptionsLoading || subscriptionLocked || bulkGroups.length === 0"
                @change="setBulkGroup(String($event))"
              >
                <ElOption data-testid="subscription-group-option-empty" value="" :label="t('adminUsers.selectGroup')" />
                <ElOption
                  v-for="group in bulkGroups"
                  :key="group.group_id"
                  :data-testid="`subscription-group-option-${group.group_id}`"
                  :value="group.group_id"
                  :label="`${group.group_name} · ${group.platform}`"
                />
              </ElSelect>
            </div>

            <label v-if="bulkUsesDays" class="text-xs font-medium uppercase tracking-wide text-gray-500">
              {{ operationDaysLabel() }}
              <ElInput
                data-testid="subscription-days"
                class="mt-1 w-full"
                type="number"
                min="1"
                :model-value="String(subscriptionForm.days)"
                :disabled="subscriptionLocked"
                @input="setBulkDays(String($event))"
              />
            </label>
          </div>

          <section
            data-testid="subscription-impact" class="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border p-3"
            :class="dangerous ? 'border-amber-200 bg-amber-50' : 'border-blue-100 bg-blue-50'"
          >
            <div class="min-w-0 space-y-2 [overflow-wrap:anywhere]">
              <div class="flex flex-wrap items-center gap-2">
                <b class="text-sm text-gray-900">{{ operationName(subscriptionForm.operation) }} · {{ targetGroup || t('adminUsers.selectGroup') }}</b>
                <span v-if="bulkUsesDays && subscriptionForm.days > 0" class="text-xs text-gray-600">{{ t('adminReview.days', { days: subscriptionForm.days }) }}</span>
                <span class="text-sm font-semibold" :class="dangerous ? 'text-amber-800' : 'text-blue-800'">{{ countLabel }}</span>
              </div>
              <div class="flex flex-wrap gap-1.5 text-xs">
                <span class="rounded border border-black/5 bg-white px-2 py-1 font-medium">{{ scopeName(subscriptionForm.scope) }}</span>
                <span v-for="label in criteria" :key="label" class="rounded border border-black/5 bg-white px-2 py-1 text-gray-600">{{ label }}</span>
              </div>
              <p v-if="reviewHint && !running" class="text-xs text-gray-600">{{ reviewHint }}</p>
            </div>
            <ElButton
              data-testid="subscription-review-open" :type="dangerous ? 'danger' : 'primary'"
              :disabled="!canReview" @click="openReview"
            >
              {{ running || submitting ? t('adminUsers.working') : t('adminReview.review') }}
            </ElButton>
          </section>
          <div v-if="jobError" role="alert" class="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-md bg-amber-50 p-3 text-sm text-amber-900">
            <span class="[overflow-wrap:anywhere]">{{ jobError }}</span>
            <div class="flex flex-wrap gap-2">
              <ElButton data-testid="subscription-recheck" :loading="checking" @click="checkProgress()">
                {{ !subscriptionJob || (uncertain && !running) ? t('adminReview.latest') : t('adminReview.recheck') }}
              </ElButton>
              <ElButton v-if="canResume" data-testid="subscription-checked" class="!ml-0" @click="resumeEditing">
                {{ t('adminReview.resume') }}
              </ElButton>
            </div>
          </div>
          <AdminSubscriptionResults
            v-if="subscriptionJob" :key="subscriptionJob.id" ref="resultsPanel" :job="subscriptionJob"
            :group="groupName(subscriptionJob.provider_id, subscriptionJob.group_id)"
            :provider="providerName(subscriptionJob.provider_id)"
          />
        </div>
        <AdminSubscriptionReview
          v-if="reviewOpen && reviewPayload" :request="reviewPayload" :group="targetGroup"
          :provider="providerName(subscriptionForm.provider_id)" :criteria="criteria"
          :start-job="startReviewedJob" :submitting="submitting" @close="reviewOpen = false"
        />
        <Teleport to="body">
          <aside
            v-if="dockVisible" class="fixed inset-x-3 bottom-3 z-20 mx-auto flex max-w-xl items-center justify-between gap-3 rounded-lg border border-gray-200 bg-white px-3 py-2 text-sm shadow-lg md:left-64 md:right-5"
          >
            <template v-if="showJobNotice">
              <div data-testid="subscription-job-dock" role="status" class="min-w-0 flex-1">
                <p v-if="jobError" class="line-clamp-2 text-amber-800">{{ jobError }}</p>
                <template v-else-if="subscriptionJob">
                  <b class="line-clamp-2 [overflow-wrap:anywhere]">{{ t('adminReview.task', { id: subscriptionJob.id }) }} · {{ operationName(subscriptionJob.operation) }} · {{ groupName(subscriptionJob.provider_id, subscriptionJob.group_id) }}</b>
                  <p class="text-xs text-gray-600">
                    {{ subscriptionJob.processed_count }} / {{ subscriptionJob.total_count }} ·
                    {{ t('adminUsers.subscriptionFailedCount', { count: subscriptionJob.failed_count }) }}
                  </p>
                  <ElProgress
                    v-if="running" class="mt-1" :show-text="false"
                    :percentage="Math.round(subscriptionJob.processed_count * 100 / Math.max(1, subscriptionJob.total_count))"
                  />
                </template>
              </div>
              <div class="flex shrink-0 flex-col items-center gap-1 sm:flex-row">
                <ElButton link type="primary" @click="jobError ? showForm() : showResults()">
                  {{ jobError && !subscriptionJob ? t('adminUsers.subscriptionManagement') : running ? t('adminReview.progress') : t('adminReview.results') }}
                </ElButton>
                <ElButton v-if="!running || jobError" class="!ml-0" link @click="showJobNotice = false">{{ t('app.close') }}</ElButton>
              </div>
            </template>
            <template v-else>
              <div data-testid="subscription-scope-dock" class="min-w-0 flex-1">
                <b class="line-clamp-2 [overflow-wrap:anywhere]">{{ operationName(subscriptionForm.operation) }} · {{ targetGroup }}</b>
                <p class="text-xs text-gray-600">{{ scopeName(subscriptionForm.scope) }} · {{ countLabel }}</p>
                <p v-if="subscriptionForm.scope === 'current_filter'" class="line-clamp-2 text-xs text-gray-600 [overflow-wrap:anywhere]" :title="criteria.join(' · ')">{{ criteria.join(' · ') }}</p>
              </div>
              <div class="flex shrink-0 flex-col items-center gap-2 sm:flex-row">
                <ElButton link type="primary" @click="showForm">{{ t('adminReview.change') }}</ElButton>
                <ElButton class="!ml-0" :type="dangerous ? 'danger' : 'primary'" :disabled="!canReview" @click="openReview">{{ t('adminReview.review') }}</ElButton>
              </div>
            </template>
          </aside>
        </Teleport>
      </div>

      <div v-if="filters.view === 'departments'" class="order-4 rounded-lg bg-white p-5 shadow">
        <div class="flex flex-wrap items-center justify-between gap-3">
          <h2 class="text-sm font-semibold uppercase tracking-wide text-gray-900">{{ t('adminUsers.departments') }}</h2>
          <span class="text-xs text-gray-500">{{ rootDepartments?.total ?? 0 }} {{ t('adminUsers.totalSuffix') }}</span>
        </div>
        <ElAlert v-if="departmentsError" class="mt-3" type="error" :closable="false" show-icon :title="departmentsError" />
        <div v-if="departmentsLoading && !rootDepartments" class="mt-3 text-sm text-gray-500">{{ t('adminUsers.loading') }}</div>
        <div v-else-if="visibleDepartmentRows.length === 0" class="mt-3 text-sm text-gray-400">{{ t('adminUsers.noDepartments') }}</div>
		        <div v-else class="mt-3 overflow-hidden rounded-md border border-gray-200" role="tree">
	          <div
	            v-for="visibleRow in visibleDepartmentRows"
	            :key="visibleRow.department.external_id"
	            :data-testid="`admin-users-department-open-${visibleRow.department.external_id}`"
	            role="treeitem"
	            :aria-level="departmentAriaLevel(visibleRow.depth)"
	            :aria-expanded="departmentHasChildren(visibleRow.department) ? departmentExpanded(visibleRow.department) : undefined"
	            :style="departmentIndentStyle(visibleRow.depth)"
	            class="flex w-full cursor-pointer flex-col gap-2 border-b border-gray-100 bg-white py-3 pr-4 text-left last:border-b-0 hover:bg-gray-50 sm:flex-row sm:items-center sm:justify-between"
	            tabindex="0"
	            @click="openDepartmentUsers(visibleRow.department)"
	            @keydown.enter.prevent="openDepartmentUsers(visibleRow.department)"
	            @keydown.space.prevent="openDepartmentUsers(visibleRow.department)"
	          >
	            <div class="min-w-0">
	              <div class="flex items-center gap-2">
	                <DepartmentTreeToggle
	                  v-if="departmentHasChildren(visibleRow.department)"
	                  :data-testid="`admin-users-department-toggle-${visibleRow.department.external_id}`"
	                  :expanded="departmentExpanded(visibleRow.department)"
	                  :expanded-label="t('adminUsers.collapseDepartment')"
	                  :collapsed-label="t('adminUsers.expandDepartment')"
	                  @toggle="toggleDepartment(visibleRow.department)"
	                />
	                <span v-else class="inline-flex h-7 w-7" aria-hidden="true"></span>
	                <span class="truncate font-medium text-gray-900">{{ visibleRow.department.name }}</span>
	              </div>
	              <div class="mt-1 truncate text-xs text-gray-500">{{ departmentDisplayLabel(visibleRow.department) }}</div>
	              <div
	                v-if="departmentExpanded(visibleRow.department) && departmentChildrenLoading(visibleRow.department.external_id)"
	                class="mt-1 text-xs text-gray-500"
	              >
	                {{ t('adminUsers.loading') }}
	              </div>
	              <div
	                v-else-if="departmentExpanded(visibleRow.department) && departmentChildrenError(visibleRow.department.external_id)"
	                :data-testid="`admin-users-department-children-error-${visibleRow.department.external_id}`"
	                class="mt-1 text-xs text-red-700"
	              >
	                {{ departmentChildrenError(visibleRow.department.external_id) }}
	              </div>
	              <div
	                v-else-if="departmentExpanded(visibleRow.department) && departmentChildrenEmpty(visibleRow.department.external_id)"
	                :data-testid="`admin-users-department-children-empty-${visibleRow.department.external_id}`"
	                class="mt-1 text-xs text-gray-400"
		              >
		                {{ t('adminUsers.noDepartments') }}
		              </div>
		            </div>
            <div class="flex shrink-0 flex-wrap items-center gap-2 text-xs text-gray-600">
              <span class="rounded-full bg-gray-100 px-2 py-0.5">{{ memberCountLabel(visibleRow.department.member_count) }}</span>
              <span class="rounded-full bg-slate-50 px-2 py-0.5 text-slate-700">{{ subtreeMemberCountLabel(visibleRow.department) }}</span>
              <span class="rounded-full bg-emerald-50 px-2 py-0.5 text-emerald-700">{{ matchedUserCountLabel(visibleRow.department.matched_user_count) }}</span>
              <span class="rounded-full bg-teal-50 px-2 py-0.5 text-teal-700">{{ subtreeMatchedUserCountLabel(visibleRow.department) }}</span>
              <span
                v-if="visibleRow.department.representative_count > 0"
                class="rounded-full bg-indigo-50 px-2 py-0.5 text-indigo-700"
              >
                {{ representativeCountLabel(visibleRow.department) }}
              </span>
	          <ElButton
	            v-if="departmentExpanded(visibleRow.department) && canLoadMoreDepartmentChildren(visibleRow.department.external_id)"
	            :data-testid="`admin-users-department-load-more-${visibleRow.department.external_id}`"
	            :disabled="departmentChildrenLoading(visibleRow.department.external_id)"
	            @click.stop="loadMoreDepartmentChildren(visibleRow.department.external_id)"
		            @keydown.enter.prevent.stop="loadMoreDepartmentChildren(visibleRow.department.external_id)"
		            @keydown.space.prevent.stop="loadMoreDepartmentChildren(visibleRow.department.external_id)"
	          >
		            {{ t('teamUsage.loadMoreDepartments') }}
	          </ElButton>
			          </div>
			        </div>
        </div>
        <div v-if="showRootDepartmentPagination" class="mt-4 flex justify-end border-t border-slate-200 pt-4">
          <ElPagination
            data-testid="admin-users-department-pagination"
            size="small"
            background
            :layout="desktopPagination ? 'prev, pager, next' : 'prev, slot, next'"
            :pager-count="5"
            :current-page="rootDepartments?.page ?? 1"
            :page-size="rootDepartments?.page_size ?? 25"
            :total="rootDepartments?.total ?? 0"
            :disabled="departmentsLoading"
            @current-change="changeRootDepartmentPage"
          >
            <span v-if="!desktopPagination" class="px-1 text-xs text-gray-500">
              {{ t('pagination.pageOf', {
                page: rootDepartments?.page ?? 1,
                pages: Math.max(1, Math.ceil((rootDepartments?.total ?? 0) / (rootDepartments?.page_size ?? 25))),
              }) }}
            </span>
          </ElPagination>
        </div>
      </div>

      <div v-if="filters.view === 'users'" data-testid="admin-users-list-panel" class="order-4 rounded-lg bg-white p-5 shadow">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <h2 class="text-sm font-semibold uppercase tracking-wide text-gray-900">{{ t('adminUsers.localUsers') }}</h2>
          <div v-if="!subscriptionToolsVisible" class="flex flex-wrap gap-2">
            <ElButton v-if="subscriptionJob?.failed_count" data-testid="subscription-list-failures" type="danger" link @click="showResults(true)">
              {{ t('adminReview.failures', { count: subscriptionJob.failed_count }) }}
            </ElButton>
            <ElButton data-testid="subscription-list-shortcut" type="primary" link class="!ml-0" @click="showForm">
              {{ t('adminUsers.subscriptionManagement') }}<span v-if="selectedCount && subscriptionForm.scope === 'selected'">&nbsp;· {{ countLabel }}</span>
            </ElButton>
          </div>
        </div>

	        <div v-if="showMobileUserRows" data-admin-user-list="mobile" class="mt-3 divide-y divide-slate-200 border-y border-slate-200">
	          <div
	            v-for="row in rows"
	            :key="row.id"
	            data-admin-user-row
	            class="bg-white py-4"
	          >
            <div class="flex items-start justify-between gap-3">
              <label class="flex min-w-0 items-start gap-3">
                <ElCheckbox
                  :data-testid="`select-user-mobile-${row.id}`"
                  class="mt-1"
                  :model-value="selectedUserIds.has(row.id)"
                  :disabled="subscriptionLocked"
                  @change="setUserSelected(row.id, Boolean($event))"
                />
                <span class="min-w-0">
                  <span class="block truncate font-medium text-gray-900">{{ row.username }}</span>
                  <span :data-testid="`admin-user-mobile-email-${row.id}`" class="block break-all text-xs text-gray-500">{{ row.email }}</span>
                  <span class="mt-1 block font-mono text-[11px] text-gray-400">{{ t('adminUsers.localId') }} #{{ row.id }}</span>
                </span>
              </label>
              <ElTag class="shrink-0" :type="accessStatusTagType(row)" effect="light">
                {{ accessStatusLabel(row) }}
              </ElTag>
            </div>
            <dl class="mt-3 grid grid-cols-2 gap-3 text-xs">
              <div>
                <dt class="text-gray-400">{{ t('adminUsers.role') }}</dt>
                <dd class="mt-1 text-gray-800">{{ userRoleLabel(row.role, t) }}</dd>
              </div>
              <div>
                <dt class="text-gray-400">{{ t('adminUsers.authSource') }}</dt>
                <dd class="mt-1 text-gray-800">{{ authSourceLabel(row.auth_source, t) }}</dd>
              </div>
              <div>
                <dt class="text-gray-400">{{ t('adminUsers.department') }}</dt>
                <dd class="mt-1 text-gray-800">{{ departmentLabel(row) }}</dd>
              </div>
              <div>
                <dt class="text-gray-400">{{ t('adminUsers.relayMapping') }}</dt>
                <dd class="mt-1 text-gray-800">{{ relayMappingLabel(row) }}</dd>
              </div>
              <div>
                <dt class="text-gray-400">{{ t('adminUsers.updated') }}</dt>
                <dd class="mt-1 text-gray-800">{{ formatDate(row.updated_at) }}</dd>
              </div>
            </dl>
            <div :data-testid="`admin-user-mobile-actions-${row.id}`" class="mt-3 grid grid-cols-2 gap-2">
              <ElButton
                :data-testid="`copy-encrypted-${row.id}`"
                class="!ml-0 w-full"
                :disabled="!row.relay_auth_password"
                @click="copyEncrypted(row)"
              >
                {{ t('adminUsers.copyEncrypted') }}
              </ElButton>
              <ElButton
                :data-testid="`copy-plaintext-${row.id}`"
                class="!ml-0 w-full"
                :disabled="!row.relay_auth_password"
                @click="requestPlaintextCopy(row)"
              >
                {{ t('adminUsers.copyPlaintext') }}
              </ElButton>
              <ElButton
                v-if="canDisableAccess(row)"
                :data-testid="`disable-access-${row.id}`"
                type="danger"
                plain
                class="!ml-0 col-span-2 w-full"
                :disabled="isDisablingAccess(row)"
                @click="requestDisableAccess(row)"
              >
                {{ t('adminUsers.disableUser') }}
              </ElButton>
            </div>
          </div>
        </div>

        <div v-if="showDesktopUserRows" data-admin-user-list="desktop" class="mt-3">
          <ElTable :data="rows" row-key="id" class="w-full">
            <ElTableColumn width="48" align="center">
              <template #header>
                <ElCheckbox
                  data-testid="select-all-users"
                  :model-value="allVisibleSelected"
                  :indeterminate="visibleSelectionIndeterminate"
                  :disabled="subscriptionLocked"
                  @change="setAllVisibleSelected(Boolean($event))"
                />
              </template>
              <template #default="{ row }">
                <span v-admin-user-row>
                  <ElCheckbox
                    :data-testid="`select-user-${row.id}`"
                    :model-value="selectedUserIds.has(row.id)"
                    :disabled="subscriptionLocked"
                    @change="setUserSelected(row.id, Boolean($event))"
                  />
                </span>
              </template>
            </ElTableColumn>
            <ElTableColumn :label="t('adminUsers.user')" min-width="150">
              <template #default="{ row }">
                <div class="font-medium text-gray-900">{{ row.username }}</div>
                <div class="text-xs text-gray-500">{{ row.email }}</div>
                <div class="mt-1 font-mono text-[11px] text-gray-400">{{ t('adminUsers.localId') }} #{{ row.id }}</div>
              </template>
            </ElTableColumn>
            <ElTableColumn :label="t('adminUsers.role')" min-width="70">
              <template #default="{ row }">{{ userRoleLabel(row.role, t) }}</template>
            </ElTableColumn>
            <ElTableColumn :label="t('adminUsers.authSource')" min-width="115">
              <template #default="{ row }">{{ authSourceLabel(row.auth_source, t) }}</template>
            </ElTableColumn>
            <ElTableColumn :label="t('adminUsers.department')" min-width="125">
              <template #default="{ row }">{{ departmentLabel(tableAdminUser(row)) }}</template>
            </ElTableColumn>
            <ElTableColumn :label="t('adminUsers.relayMapping')" min-width="100">
              <template #default="{ row }">{{ relayMappingLabel(tableAdminUser(row)) }}</template>
            </ElTableColumn>
            <ElTableColumn :label="t('adminUsers.accessStatus')" min-width="115">
              <template #default="{ row }">
                <ElTag
                  class="!h-auto max-w-full !whitespace-normal py-1 text-center !leading-tight"
                  :type="accessStatusTagType(tableAdminUser(row))"
                  effect="light"
                >
                  {{ accessStatusLabel(tableAdminUser(row)) }}
                </ElTag>
              </template>
            </ElTableColumn>
            <ElTableColumn :label="`${t('adminUsers.created')} / ${t('adminUsers.updated')}`" min-width="180">
              <template #default="{ row }">
                <dl :data-testid="`admin-user-timestamps-${row.id}`" class="space-y-1 text-xs">
                  <div>
                    <dt class="text-gray-400">{{ t('adminUsers.created') }}</dt>
                    <dd class="whitespace-nowrap text-gray-700">{{ formatDate(row.created_at) }}</dd>
                  </div>
                  <div>
                    <dt class="text-gray-400">{{ t('adminUsers.updated') }}</dt>
                    <dd class="whitespace-nowrap text-gray-700">{{ formatDate(row.updated_at) }}</dd>
                  </div>
                </dl>
              </template>
            </ElTableColumn>
            <ElTableColumn :label="t('adminUsers.actions')" min-width="150">
              <template #default="{ row }">
                <div :data-testid="`admin-user-desktop-actions-${row.id}`" class="flex flex-col gap-1">
                  <ElButton
                    :data-testid="`copy-encrypted-${row.id}`"
                    class="!ml-0"
                    :disabled="!row.relay_auth_password"
                    @click="copyEncrypted(tableAdminUser(row))"
                  >
                    {{ t('adminUsers.copyEncrypted') }}
                  </ElButton>
                  <ElButton
                    :data-testid="`copy-plaintext-${row.id}`"
                    class="!ml-0"
                    :disabled="!row.relay_auth_password"
                    @click="requestPlaintextCopy(tableAdminUser(row))"
                  >
                    {{ t('adminUsers.copyPlaintext') }}
                  </ElButton>
                  <ElButton
                    v-if="canDisableAccess(tableAdminUser(row))"
                    :data-testid="`disable-access-${row.id}`"
                    type="danger"
                    plain
                    class="!ml-0"
                    :disabled="isDisablingAccess(tableAdminUser(row))"
                    @click="requestDisableAccess(tableAdminUser(row))"
                  >
                    {{ t('adminUsers.disableUser') }}
                  </ElButton>
                </div>
              </template>
            </ElTableColumn>
          </ElTable>
	        </div>
        <p v-if="loading && rows.length === 0" role="status" class="mt-3 text-sm text-gray-500">{{ t('adminUsers.loading') }}</p>
        <ElEmpty v-else-if="!error && rows.length === 0" class="mt-3" :description="t('adminUsers.empty')" />
        <div
          v-if="showUserPagination"
          class="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 pt-4"
        >
          <span
            v-if="desktopPagination"
            data-testid="admin-users-page-range"
            class="text-sm text-slate-500"
          >
            {{ t('pagination.range', { start: pageStart, end: pageEnd, total }) }}
          </span>
          <ElPagination
            data-testid="admin-users-pagination"
            class="ml-auto"
            background
            :current-page="filters.page"
            :page-size="filters.page_size"
            :page-sizes="FULL_PAGE_SIZES"
            :total="total"
            :pager-count="5"
            :disabled="loading"
            :layout="desktopPagination ? 'sizes, prev, pager, next' : 'prev, slot, next'"
            @current-change="changePage"
            @size-change="changePageSize"
          >
            <span v-if="!desktopPagination" class="px-2 text-sm text-slate-600">
              {{ t('pagination.pageOf', { page: filters.page, pages: totalPages }) }}
            </span>
          </ElPagination>
        </div>
      </div>
    </div>

    <ElDialog
      v-if="plaintextDialog.user"
      :model-value="plaintextDialog.open"
      append-to-body
      :show-close="false"
      align-center
      width="min(100%, 28rem)"
      :close-on-click-modal="!plaintextDialog.loading"
      :close-on-press-escape="!plaintextDialog.loading"
      @update:model-value="(value) => { if (!value) closePlaintextDialog() }"
    >
      <template #header>
        <div data-testid="plaintext-dialog" class="flex items-start justify-between gap-4">
          <div class="min-w-0">
            <h2 class="text-base font-semibold text-gray-900">{{ t('adminUsers.copyPlaintext') }}</h2>
            <p class="mt-1 truncate text-sm text-gray-500">{{ plaintextDialog.user.email }}</p>
          </div>
          <ElButton
            data-testid="plaintext-dialog-close"
            class="shrink-0"
            :disabled="plaintextDialog.loading"
            @click="closePlaintextDialog"
          >
            {{ t('adminUsers.closeDialog') }}
          </ElButton>
        </div>
      </template>
      <ElAlert
        type="warning"
        :closable="false"
        show-icon
        :title="t('adminUsers.plaintextWarning')"
      />
      <ElAlert
          v-if="plaintextDialog.message"
          class="mt-3"
          :type="plaintextDialog.messageType === 'error' ? 'error' : 'success'"
          :closable="false"
          show-icon
          :title="plaintextDialog.message"
        />
      <template #footer>
        <div class="flex justify-end gap-2">
          <ElButton
            :disabled="plaintextDialog.loading"
            @click="closePlaintextDialog"
          >
            {{ t('adminUsers.cancelDisableUser') }}
          </ElButton>
          <ElButton
            :data-testid="`confirm-copy-plaintext-${plaintextDialog.user.id}`"
            type="warning"
            :disabled="plaintextDialog.loading"
            @click="confirmCopyPlaintext"
          >
            {{ plaintextDialog.loading ? t('adminUsers.working') : t('adminUsers.confirmRevealAndCopy') }}
          </ElButton>
        </div>
      </template>
    </ElDialog>

    <ElDialog
      v-if="disableAccessDialog.user"
      :model-value="disableAccessDialog.open"
      append-to-body
      :show-close="false"
      align-center
      width="min(100%, 32rem)"
      :close-on-click-modal="!disableAccessDialog.loading"
      :close-on-press-escape="!disableAccessDialog.loading"
      @open="focusDisableAccessConfirmation"
      @opened="focusDisableAccessConfirmation"
      @update:model-value="(value) => { if (!value) closeDisableAccessDialog() }"
    >
      <template #header>
        <div
          data-testid="disable-access-dialog"
          class="flex items-start justify-between gap-4"
          @keydown.esc.stop.prevent="closeDisableAccessDialog"
        >
          <div class="min-w-0">
            <h2 class="text-base font-semibold text-gray-900">{{ t('adminUsers.disableUserConfirmTitle') }}</h2>
            <p class="mt-1 truncate text-sm text-gray-500">{{ disableAccessDialog.user.email }}</p>
          </div>
          <ElButton
            data-testid="disable-access-dialog-close"
            class="shrink-0"
            :disabled="disableAccessDialog.loading"
            @click="closeDisableAccessDialog"
          >
            {{ t('adminUsers.closeDialog') }}
          </ElButton>
        </div>
      </template>
      <ElAlert
        type="error"
        :closable="false"
        show-icon
        :title="t('adminUsers.disableUserWarning')"
      />
        <label class="mt-4 block text-xs font-medium uppercase tracking-wide text-gray-500">
          {{ t('adminUsers.disableUserConfirmHint', { email: disableAccessDialog.user.email }) }}
          <ElInput
            ref="disableAccessConfirmInput"
            v-model="disableAccessDialog.confirmEmail"
            :data-testid="`disable-access-confirm-email-${disableAccessDialog.user.id}`"
            class="mt-1 block w-full"
            autofocus
            :aria-label="t('adminUsers.disableUserConfirmHint', { email: disableAccessDialog.user.email })"
            :placeholder="disableAccessDialog.user.email"
            :disabled="disableAccessDialog.loading || disableAccessCompleted"
          />
        </label>
        <ElAlert
          v-if="disableAccessDialog.message"
          class="mt-3"
          :type="disableAccessDialog.messageType === 'error' ? 'error' : 'success'"
          :closable="false"
          show-icon
          :title="disableAccessDialog.message"
        />
      <template #footer>
        <div class="flex justify-end gap-2">
          <ElButton
            data-testid="disable-access-dialog-cancel"
            :disabled="disableAccessDialog.loading"
            @click="closeDisableAccessDialog"
          >
            {{ disableAccessCompleted ? t('adminUsers.closeDialog') : t('adminUsers.cancelDisableUser') }}
          </ElButton>
          <ElButton
            :data-testid="`confirm-disable-access-${disableAccessDialog.user.id}`"
            type="danger"
            :disabled="!disableAccessConfirmMatches || disableAccessDialog.loading || disableAccessCompleted"
            @click="confirmDisableAccess"
          >
            {{ disableAccessDialog.loading ? t('adminUsers.working') : t('adminUsers.confirmDisableUser') }}
          </ElButton>
        </div>
      </template>
    </ElDialog>
  </AppLayout>
</template>
