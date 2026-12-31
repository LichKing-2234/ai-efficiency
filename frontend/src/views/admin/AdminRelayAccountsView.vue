<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { liveCredits, useExpiryClock } from '@/composables/useQuotaReadings'
import { CopyDocument, Odometer, Refresh, Setting } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import 'element-plus/es/components/message/style/css'
import AppLayout from '@/components/AppLayout.vue'
import { useWideContentLayout } from '@/composables/useMediaQuery'
import AccountConfigDifference from '@/components/admin/AccountConfigDifference.vue'
import AccountQuotaPanel from '@/components/admin/AccountQuotaPanel.vue'
import { useI18n } from '@/i18n'
import { accountQuotaMessages } from '@/locales/accountQuota'
import { relayPlanningMessages } from '@/locales/relayPlanning'
import { listAdminUserSubscriptionOptions } from '@/api/adminUsers'
import {
  applyRelayAccountConfiguration,
  listRelayAccountConfigurations,
  type RelayPlanningAccount,
  type RelayPlanningAccountConfigurationApplyResult,
  type RelayPlanningAccountConfigurationItem,
} from '@/api/relayPlanning'
import { createFeatureTranslator } from '@/utils/featureI18n'

const { t: baseT, locale } = useI18n()
const t = createFeatureTranslator(locale, baseT, 'relayPlanning.', relayPlanningMessages)
const tabT = createFeatureTranslator(locale, baseT, 'accountQuota.', accountQuotaMessages)

const wideLayout = useWideContentLayout()
const activeTab = ref<'config' | 'quota'>('config')

const loading = ref(false)
const applying = ref(false)
const error = ref('')
const providers = ref<Array<{ id: number; name: string; display_name: string; groups: Array<{ group_id: string; group_name: string; platform: string }> }>>([])
const items = ref<RelayPlanningAccountConfigurationItem[]>([])
const itemsByID = computed(() => new Map(items.value.map(item => [item.account.id, item])))
const now = useExpiryClock(() => items.value.flatMap(item =>
  (item.reset_credit_expiries ?? []).map(raw => Date.parse(raw))))
const currentItems = computed(() => items.value.map(item => ({
  ...item,
  reset_credits_available: liveCredits(item.reset_credits_available, item.reset_credit_expiries, now.value)?.available ?? null,
})))
const baselineAccountID = ref(0)
const selectedTargetIDs = ref<Set<number>>(new Set())
const expandedDiffIDs = ref<Set<number>>(new Set())
const onlyDeviating = ref(false)
const accountTypeFilter = ref('')
const groupFilter = ref('')
const resetCreditsFilter = ref('')
const applyDialogOpen = ref(false)
const applyResults = ref<RelayPlanningAccountConfigurationApplyResult[] | null>(null)
const ignoredKeys = ref<Set<string>>(new Set())
// Keep the user's choice when a failed comparison temporarily empties the list.
const groupCopyMode = ref<'off' | 'combined' | 'groups-only'>('off')
const copyGroups = computed(() => groupCopyMode.value !== 'off')
const groupsOnly = computed(() => groupCopyMode.value === 'groups-only')
// A refresh supersedes reads; only context changes invalidate an in-flight copy.
let comparisonRequest = 0
let comparisonContext = 0
let platformReadPending = false

const form = reactive({
  provider_id: 0,
  platform: '',
})

const provider = computed(() => providers.value.find((item) => item.id === form.provider_id))
const platforms = computed(() => Array.from(new Set((provider.value?.groups ?? []).map((group) => group.platform).filter(Boolean))))
const hasBaseline = computed(() => baselineAccountID.value > 0)
// The type, group and reset-credit bucket filters narrow the working set, not
// just the rendering: the deviation count, the select-all action, and the copy
// targets all follow the filters so an administrator can work one account type,
// one group, or one reset-credit count class at a time. The reset-credit count is
// a cached upstream observation, and "unknown" (no snapshot observed yet) is its
// own bucket rather than being folded into zero.
const scopedItems = computed(() => currentItems.value.filter((item) => {
  if (accountTypeFilter.value && item.account.type !== accountTypeFilter.value) return false
  if (groupFilter.value) {
    const groups = item.account.group_relationships ?? []
    if (!groups.some((relationship) => String(relationship.group_id) === groupFilter.value)) return false
  }
  if (resetCreditsFilter.value) {
    const available = item.reset_credits_available
    if (resetCreditsFilter.value === 'unknown') {
      if (available != null) return false
    } else if (available == null) {
      return false
    } else if (resetCreditsFilter.value === '3+') {
      if (available < 3) return false
    } else if (available !== Number(resetCreditsFilter.value)) {
      return false
    }
  }
  return true
}))
const accountTypeOptions = computed(() => Array.from(new Set(items.value.map((item) => item.account.type).filter(Boolean))).sort())
const groupOptions = computed(() => (provider.value?.groups ?? []).filter((group) => !form.platform || group.platform === form.platform))
const groupNames = computed(() => new Map((provider.value?.groups ?? []).map(group => [String(group.group_id), group.group_name])))
const deviatingItems = computed(() => scopedItems.value.filter(isDeviating))
const visibleItems = computed(() => (hasBaseline.value && onlyDeviating.value ? deviatingItems.value : scopedItems.value))
const baselineItem = computed(() => itemsByID.value.get(baselineAccountID.value))
const baselineLabel = computed(() => hasBaseline.value ? accountLabel(baselineAccountID.value) : t('relayPlanning.noBaseline'))
const ignoredKeyCount = computed(() => ignoredKeys.value.size)
const baselineConfigurationRows = computed(() => {
  const configuration = baselineItem.value?.configuration
  if (!configuration) return []
  const rows: Array<{ key: string; value: string }> = []
  const mapping = configuration.model_mapping
  if (mapping) {
    rows.push({ key: 'model_mapping', value: t('relayPlanning.mappingEntries', { count: Object.keys(mapping).length }) })
  }
  for (const [key, value] of Object.entries(configuration.extra ?? {})) {
    rows.push({ key: `extra.${key}`, value: typeof value === 'string' ? value : JSON.stringify(value) })
  }
  return rows.sort((left, right) => left.key.localeCompare(right.key))
})
const hasSelectedSettings = computed(() => baselineConfigurationRows.value.some(row => !isIgnoredKey(row.key)))
const groupCopyLabel = computed(() => groupsOnly.value ? t('relayPlanning.groupsOnly') : t('relayPlanning.copySettingsAndGroups'))
const groupCopyOptions = computed(() => copyGroups.value
  ? { copy_groups: true, ...(groupsOnly.value ? { groups_only: true } : {}) }
  : {})
const baselineGroups = computed(() => baselineItem.value ? orderedGroupIDs(baselineItem.value.account) : [])
const selectedItems = computed(() => deviatingItems.value.filter((item) => selectedTargetIDs.value.has(item.account.id)))
// Expiring credits can narrow the working set without a filter change event.
watch(now, () => {
  if (resetCreditsFilter.value && selectedItems.value.length < selectedTargetIDs.value.size) pruneSelection()
})
const confirmationRows = computed(() => selectedItems.value.map(item => {
  const before = orderedGroupIDs(item.account)
  const after = baselineGroups.value
  return {
    id: item.account.id,
    name: accountLabel(item.account.id),
    added: after.filter(id => !before.includes(id)),
    removed: before.filter(id => !after.includes(id)),
    reordered: before.some((id, i) => after[i] !== id),
  }
}))
const allDeviatingSelected = computed(() => deviatingItems.value.length > 0 && deviatingItems.value.every((item) => selectedTargetIDs.value.has(item.account.id)))
const someDeviatingSelected = computed(() => deviatingItems.value.some((item) => selectedTargetIDs.value.has(item.account.id)))
const applyResultRows = computed(() => (applyResults.value ?? []).map((result) => ({
  ...result,
  name: itemsByID.value.get(result.account_id)?.account.name ?? '',
  error: result.diff?.differing_keys?.includes('group_ids') ? t('relayPlanning.groupCopyMismatch') : result.error,
})))

function isIgnoredKey(key: string): boolean {
  return ignoredKeys.value.has(key)
}

// Ignored keys stay per-operation: they are sent with the comparison and the
// copy, never persisted, so a later copy starts from the full baseline again.
async function toggleIgnoreKey(key: string, include: boolean) {
  const next = new Set(ignoredKeys.value)
  if (include) next.delete(key)
  else next.add(key)
  ignoredKeys.value = next
  if (copyGroups.value) updateGroupCopyMode(true)
  invalidateComparison()
  await loadConfigurations()
}

function updateGroupCopyMode(include: boolean) {
  groupCopyMode.value = !include ? 'off' : hasSelectedSettings.value ? 'combined' : 'groups-only'
}

async function toggleGroupCopy(include: boolean, only = false) {
  if (only) ignoredKeys.value = new Set(baselineConfigurationRows.value.map(row => row.key))
  updateGroupCopyMode(include)
  invalidateComparison()
  await loadConfigurations()
}

function orderedGroupIDs(account: RelayPlanningAccount): number[] {
  return [...(account.group_relationships ?? [])]
    .sort((a, b) => a.priority - b.priority)
    .map(group => group.group_id)
}

function groupLabels(ids: number[]): string {
  return ids.map(id => {
    const name = groupNames.value.get(String(id))
    return name ? `${name} (#${id})` : `#${id}`
  }).join(' → ') || t('relayPlanning.ungroupedAccount')
}

function differentPlatform(account: RelayPlanningAccount): boolean {
  return !!baselineItem.value && baselineItem.value.account.platform.trim().toLowerCase() !== account.platform.trim().toLowerCase()
}

function isDeviating(item: RelayPlanningAccountConfigurationItem): boolean {
  if (!copyGroups.value && !hasSelectedSettings.value) return false
  return item.account.id !== baselineAccountID.value && !differentPlatform(item.account) && item.diff?.matches === false
}

function isDeviatingID(accountID: number): boolean {
  const item = itemsByID.value.get(accountID)
  return item ? isDeviating(item) : false
}

// The count is display-only: it comes from Sub2API's cached reset-credit snapshot
// and is never part of the comparison or the copy. An account without a snapshot
// is unknown, shown as a dash rather than as zero.
function resetCreditsLabel(available: number | null | undefined): string {
  return available == null ? '—' : String(available)
}

function resetCreditsTitle(available: number | null | undefined): string {
  return available == null
    ? t('relayPlanning.resetCreditsUnknown')
    : t('relayPlanning.resetCreditsSnapshotHint')
}

function accountLabel(accountID: number): string {
  const item = itemsByID.value.get(accountID)
  return item ? `${item.account.name} (#${item.account.id})` : `#${accountID}`
}

function pruneSelection() {
  applyDialogOpen.value = false
  const selectable = new Set(deviatingItems.value.map((item) => item.account.id))
  selectedTargetIDs.value = new Set(Array.from(selectedTargetIDs.value).filter((id) => selectable.has(id)))
}

function invalidateComparison() {
  ++comparisonContext
  ++comparisonRequest
  loading.value = false
  applyDialogOpen.value = false
  selectedTargetIDs.value = new Set()
  applyResults.value = null
}

function resetBaseline(id: number) {
  invalidateComparison()
  baselineAccountID.value = id
  expandedDiffIDs.value = new Set()
  ignoredKeys.value = new Set()
  groupCopyMode.value = 'off'
}

function resetView() {
  resetBaseline(0)
  accountTypeFilter.value = ''
  groupFilter.value = ''
  resetCreditsFilter.value = ''
  items.value = []
  error.value = ''
}

async function loadOptions() {
  const response = await listAdminUserSubscriptionOptions('relay-accounts')
  providers.value = response.data.data?.providers ?? []
  if (!form.provider_id) form.provider_id = providers.value[0]?.id ?? 0
}

async function loadConfigurations() {
  const request = ++comparisonRequest
  applyDialogOpen.value = false
  if (!form.provider_id || !form.platform) {
    items.value = []
    return
  }
  loading.value = true
  error.value = ''
  const onlyGroups = groupsOnly.value
  try {
    const response = await listRelayAccountConfigurations({
      provider_id: Number(form.provider_id),
      platform: form.platform,
      ...groupCopyOptions.value,
      ...(baselineAccountID.value > 0 ? { baseline_account_id: baselineAccountID.value } : {}),
      ...(ignoredKeys.value.size > 0 ? { ignore_keys: Array.from(ignoredKeys.value).join(',') } : {}),
    })
    if (request !== comparisonRequest) return
    const data = response.data.data
    items.value = data?.items ?? []
    baselineAccountID.value = Number(data?.baseline_account_id || 0)
    // A refresh can reveal new settings. Keep an explicit groups-only review
    // scoped to relationships, even when the baseline gains another key.
    if (onlyGroups) ignoredKeys.value = new Set(baselineConfigurationRows.value.map(row => row.key))
    if (groupCopyMode.value === 'combined' && !hasSelectedSettings.value) {
      groupCopyMode.value = 'groups-only'
      selectedTargetIDs.value = new Set()
    }
    pruneSelection()
  } catch (err: any) {
    if (request !== comparisonRequest) return
    // An account that left Composite cannot serve as the baseline for the
    // refreshed list. Clear it and load the remaining members without a diff.
    if (hasBaseline.value && err.response?.status === 409) {
      if (!applying.value) ElMessage.warning(t('relayPlanning.groupReviewChanged'))
      await clearBaseline()
      return
    }
    items.value = []
    selectedTargetIDs.value = new Set()
    error.value = err.response?.data?.message || err.message || t('relayPlanning.accountConfigLoadFailed')
  } finally {
    if (request === comparisonRequest) loading.value = false
  }
}

function handleProviderChange() {
  platformReadPending = false
  form.platform = ''
  activeTab.value = 'config'
  resetView()
}

function handlePlatformChange() {
  resetView()
  platformReadPending = activeTab.value === 'quota'
  if (!platformReadPending) void loadConfigurations()
}

// Changing tabs alone preserves the current comparison, including an empty result.
watch(activeTab, tab => {
  if (tab !== 'config' || !platformReadPending) return
  platformReadPending = false
  void loadConfigurations()
})

async function setBaseline(accountID: number) {
  if (baselineAccountID.value === accountID) return
  resetBaseline(accountID)
  await loadConfigurations()
}

async function clearBaseline() {
  resetBaseline(0)
  onlyDeviating.value = false
  await loadConfigurations()
}

function isTargetSelected(accountID: number): boolean {
  return selectedTargetIDs.value.has(accountID)
}

// Mirrors the server's MaxAccountConfigurationCopyTargets. The endpoint rejects a
// larger selection outright, so the selection stops here and says why.
const MAX_COPY_TARGETS = 100

function toggleTarget(accountID: number, checked: boolean) {
  if (loading.value || applying.value || !isDeviatingID(accountID)) return
  applyDialogOpen.value = false
  const next = new Set(selectedTargetIDs.value)
  if (checked) {
    if (!next.has(accountID) && next.size >= MAX_COPY_TARGETS) {
      ElMessage.warning(t('relayPlanning.copyTargetLimit', { count: MAX_COPY_TARGETS }))
      return
    }
    next.add(accountID)
  } else {
    next.delete(accountID)
  }
  selectedTargetIDs.value = next
}

function toggleSelectAllDeviating(checked: boolean) {
  if (loading.value || applying.value) return
  applyDialogOpen.value = false
  if (!checked) {
    selectedTargetIDs.value = new Set()
    return
  }
  const selected = deviatingItems.value.slice(0, MAX_COPY_TARGETS).map((item) => item.account.id)
  if (deviatingItems.value.length > MAX_COPY_TARGETS) {
    ElMessage.warning(t('relayPlanning.copyTargetLimit', { count: MAX_COPY_TARGETS }))
  }
  selectedTargetIDs.value = new Set(selected)
}

function toggleDiffKeys(accountID: number) {
  const next = new Set(expandedDiffIDs.value)
  if (next.has(accountID)) next.delete(accountID)
  else next.add(accountID)
  expandedDiffIDs.value = next
}

function openApplyDialog() {
  if (loading.value || applying.value) return
  if (!hasBaseline.value) {
    ElMessage.warning(t('relayPlanning.baselineRequired'))
    return
  }
  if (selectedItems.value.length === 0) {
    ElMessage.warning(t('relayPlanning.targetsRequired'))
    return
  }
  applyDialogOpen.value = true
}

async function confirmApply() {
  if (!applyDialogOpen.value || loading.value || applying.value || !baselineItem.value || selectedItems.value.length === 0) return
  const context = comparisonContext
  applying.value = true
  try {
    const response = await applyRelayAccountConfiguration({
      provider_id: Number(form.provider_id),
      platform: form.platform,
      baseline_account_id: baselineAccountID.value,
      target_account_ids: selectedItems.value.map((item) => item.account.id),
      ...groupCopyOptions.value,
      ...(copyGroups.value ? {
        expected_group_ids: Object.fromEntries([baselineItem.value, ...selectedItems.value].map(item =>
          [item.account.id, orderedGroupIDs(item.account)])),
      } : {}),
      ...(ignoredKeys.value.size > 0 ? { ignore_keys: Array.from(ignoredKeys.value) } : {}),
    })
    if (context !== comparisonContext) return
    const results = response.data.data?.results ?? []
    applyResults.value = results
    applyDialogOpen.value = false
    selectedTargetIDs.value = new Set()
    const applied = results.filter((result) => result.applied).length
    const failed = results.length - applied
    if (failed > 0) ElMessage.warning(t('relayPlanning.copyFinished', { applied, failed }))
    else ElMessage.success(t('relayPlanning.copyFinished', { applied, failed }))
    await loadConfigurations()
  } catch (err: any) {
    if (context !== comparisonContext) return
    if (err.response?.status === 409) {
      ElMessage.warning(t('relayPlanning.groupReviewChanged'))
      // Without a group review the only conflict is a departed Composite baseline.
      if (!copyGroups.value) {
        await clearBaseline()
        return
      }
    } else {
      ElMessage.error(err.response?.data?.message || err.message || t('relayPlanning.copyFailedMessage'))
    }
    // The upstream write may have succeeded before verification failed.
    // Re-read the accounts and require new targets without repeating the write.
    invalidateComparison()
    await loadConfigurations()
  } finally {
    applying.value = false
  }
}

onUnmounted(invalidateComparison)

onMounted(async () => {
  try {
    await loadOptions()
  } catch (err: any) {
    error.value = err.response?.data?.message || err.message || t('relayPlanning.loadFailed')
  }
})
</script>

<template>
  <AppLayout>
    <div class="mx-auto max-w-7xl space-y-6">
      <header class="flex flex-wrap items-start justify-between gap-4">
        <div>
          <div class="flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-blue-700">
            <el-icon><Odometer /></el-icon>
            {{ tabT('accountQuota.pageEyebrow') }}
          </div>
          <h1 class="mt-1 text-2xl font-semibold text-slate-900">{{ tabT('accountQuota.pageTitle') }}</h1>
          <p class="mt-1 text-sm text-slate-500">{{ tabT('accountQuota.pageSubtitle') }}</p>
        </div>
        <el-button v-if="activeTab === 'config'" data-testid="refresh-accounts" :icon="Refresh" :loading="loading" :disabled="!form.platform" @click="loadConfigurations">{{ t('relayPlanning.accountConfigRefresh') }}</el-button>
      </header>

      <section class="rounded-lg border border-slate-200 bg-white p-5 shadow-sm">
        <div class="mb-4 flex items-center gap-2 text-sm font-semibold text-slate-900"><el-icon><Setting /></el-icon> {{ t('relayPlanning.inputs') }}</div>
        <div class="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          <el-form-item :label="t('relayPlanning.provider')" class="!mb-0">
            <el-select v-model="form.provider_id" data-testid="provider-select" class="w-full" :placeholder="t('relayPlanning.selectProvider')" @change="handleProviderChange">
              <el-option v-for="item in providers" :key="item.id" :label="item.display_name || item.name" :value="item.id" />
            </el-select>
          </el-form-item>
          <el-form-item :label="t('relayPlanning.platform')" class="!mb-0">
            <el-select v-model="form.platform" data-testid="platform-select" class="w-full" :placeholder="t('relayPlanning.selectPlatform')" @change="handlePlatformChange">
              <el-option v-for="item in platforms" :key="item" :label="item" :value="item" />
            </el-select>
          </el-form-item>
        </div>
        <el-alert v-if="error" class="mt-4" type="error" :closable="false" :title="error" />
      </section>

      <section v-if="!form.platform" class="rounded-lg border border-slate-200 bg-white p-5 text-sm text-slate-500">
        {{ t('relayPlanning.accountConfigNoPlatform') }}
      </section>

      <el-tabs v-else v-model="activeTab" data-testid="relay-account-tabs">
        <el-tab-pane :label="tabT('accountQuota.tabConfig')" name="config">
          <section class="space-y-4">
            <div class="rounded-lg border border-slate-200 bg-white p-4">
              <div class="flex flex-wrap items-center justify-between gap-3">
                <div class="min-w-0">
                  <div class="text-xs text-slate-500">{{ t('relayPlanning.baselineAccount') }}</div>
                  <div class="mt-1 break-words text-sm font-medium text-slate-900" data-testid="baseline-account">{{ baselineLabel }}</div>
                </div>
                <el-button v-if="hasBaseline" data-testid="clear-baseline" size="small" @click="clearBaseline">{{ t('relayPlanning.clearBaseline') }}</el-button>
              </div>
              <div v-if="baselineItem" class="mt-3 border-t border-slate-100 pt-3">
                <div class="flex flex-wrap items-center gap-x-4 gap-y-1">
                  <el-checkbox data-testid="copy-groups" :model-value="copyGroups" :disabled="loading || applying" @change="value => toggleGroupCopy(value === true)">
                    {{ t('relayPlanning.copyAccountGroups') }}
                  </el-checkbox>
                  <el-button v-if="baselineConfigurationRows.length > 0" data-testid="groups-only" link type="primary" :disabled="loading || applying || groupsOnly" @click="toggleGroupCopy(true, true)">
                    {{ t('relayPlanning.groupsOnly') }}
                  </el-button>
                </div>
                <p class="break-words text-sm text-slate-700" data-testid="baseline-groups">{{ groupLabels(baselineGroups) }}</p>
                <p class="mt-1 text-xs" :class="copyGroups ? 'text-amber-800' : 'text-slate-500'">
                  {{ t('relayPlanning.groupCopyHint') }}
                </p>
                <p v-if="!copyGroups && !hasSelectedSettings" class="mt-1 text-xs text-amber-800">
                  {{ t('relayPlanning.selectCopyFields') }}
                </p>
              </div>
              <div v-if="baselineConfigurationRows.length > 0" class="mt-3 border-t border-slate-100 pt-3" data-testid="baseline-configuration">
                <div class="text-xs text-slate-500">{{ t('relayPlanning.baselineConfiguration') }}</div>
                <div class="mt-1 text-xs text-slate-500">{{ t('relayPlanning.baselineConfigurationHint') }}</div>
                <dl class="mt-2 grid grid-cols-1 gap-x-6 gap-y-1 sm:grid-cols-2">
                  <div v-for="row in baselineConfigurationRows" :key="row.key" class="flex min-w-0 items-center gap-2">
                    <dt class="min-w-0 break-all font-mono text-xs text-slate-500">{{ row.key }}</dt>
                    <dd class="min-w-0 break-words text-xs text-slate-900">{{ row.value }}</dd>
                    <el-checkbox
                      class="ml-auto shrink-0"
                      :data-testid="`include-key-${row.key}`"
                      :model-value="!isIgnoredKey(row.key)"
                      @change="(value) => toggleIgnoreKey(row.key, value === true)"
                    >{{ t('relayPlanning.includeKey') }}</el-checkbox>
                  </div>
                </dl>
              </div>
            </div>

            <div class="rounded-lg border border-slate-200 bg-white p-4">
              <div class="mb-3 flex flex-wrap items-center justify-between gap-3">
                <div class="flex w-full min-w-0 flex-wrap items-center gap-x-4 gap-y-2">
                  <div class="grid w-full min-w-0 gap-2 sm:w-auto sm:grid-cols-3">
                    <el-select v-model="accountTypeFilter" data-testid="account-type-filter" :placeholder="t('relayPlanning.allAccountTypes')" :aria-label="t('relayPlanning.allAccountTypes')" class="!w-full sm:!w-44" @change="pruneSelection">
                      <el-option :label="t('relayPlanning.allAccountTypes')" value="" />
                      <el-option v-for="type in accountTypeOptions" :key="type" :label="type" :value="type" />
                    </el-select>
                    <el-select v-model="groupFilter" data-testid="group-filter" :placeholder="t('relayPlanning.allGroups')" :aria-label="t('relayPlanning.allGroups')" class="!w-full sm:!w-44" @change="pruneSelection">
                      <el-option :label="t('relayPlanning.allGroups')" value="" />
                      <el-option v-for="group in groupOptions" :key="group.group_id" :label="group.group_name" :value="String(group.group_id)" />
                    </el-select>
                    <el-select v-model="resetCreditsFilter" data-testid="reset-credits-filter" :placeholder="t('relayPlanning.allResetCredits')" :aria-label="t('relayPlanning.allResetCredits')" class="!w-full sm:!w-44" @change="pruneSelection">
                      <el-option :label="t('relayPlanning.allResetCredits')" value="" />
                      <el-option :label="t('relayPlanning.resetCreditsNone')" value="0" />
                      <el-option :label="t('relayPlanning.resetCreditsOne')" value="1" />
                      <el-option :label="t('relayPlanning.resetCreditsTwo')" value="2" />
                      <el-option :label="t('relayPlanning.resetCreditsThreePlus')" value="3+" />
                      <el-option :label="t('relayPlanning.resetCreditsUnknown')" value="unknown" />
                    </el-select>
                  </div>
                  <el-checkbox data-testid="only-deviating-toggle" :model-value="onlyDeviating" :disabled="!hasBaseline" @change="(value) => (onlyDeviating = value === true)">{{ t('relayPlanning.onlyDeviating') }}</el-checkbox>
                  <el-checkbox
                    v-if="hasBaseline"
                    data-testid="select-all-deviating"
                    :model-value="allDeviatingSelected"
                    :indeterminate="someDeviatingSelected && !allDeviatingSelected"
                    :disabled="loading || applying || deviatingItems.length === 0"
                    @change="(value) => toggleSelectAllDeviating(value === true)"
                  >
                    {{ t('relayPlanning.selectAllDeviating') }}
                  </el-checkbox>
                </div>
                <div v-if="hasBaseline" class="text-xs text-slate-500" data-testid="deviation-summary">
                  {{ t('relayPlanning.deviatingAccounts', { count: deviatingItems.length }) }} · {{ t('relayPlanning.selectedTargets', { count: selectedTargetIDs.size }) }}
                </div>
              </div>

              <el-skeleton v-if="loading && !visibleItems.length" :rows="3" animated />
              <el-table v-else-if="wideLayout && !error" data-testid="account-config-table" :data="visibleItems" stripe :row-key="(row) => String(row.account.id)">
                <el-table-column :label="t('relayPlanning.baseline')" width="136">
                  <template #default="scope">
                    <el-tag v-if="scope.row.account.id === baselineAccountID" type="warning" data-testid="baseline-tag">{{ t('relayPlanning.baseline') }}</el-tag>
                    <el-button v-else size="small" :data-testid="`set-baseline-${scope.row.account.id}`" @click="setBaseline(scope.row.account.id)">{{ t('relayPlanning.setAsBaseline') }}</el-button>
                  </template>
                </el-table-column>
                <el-table-column :label="t('relayPlanning.accountName')" min-width="200">
                  <template #default="scope">
                    <div :data-testid="`account-row-${scope.row.account.id}`">
                      <div class="break-words font-medium text-slate-900">{{ scope.row.account.name }}</div>
                      <div class="text-xs text-slate-500">#{{ scope.row.account.id }} · {{ scope.row.account.platform }} · {{ scope.row.account.type }}</div>
                      <div class="mt-1 break-words text-xs text-slate-600">{{ groupLabels(orderedGroupIDs(scope.row.account)) }}</div>
                    </div>
                  </template>
                </el-table-column>
                <el-table-column :label="t('relayPlanning.status')" width="90">
                  <template #default="scope">{{ scope.row.account.status }}</template>
                </el-table-column>
                <el-table-column :label="t('relayPlanning.schedulable')" width="140">
                  <template #default="scope">
                    <el-tag :type="scope.row.account.schedulable ? 'success' : 'info'">{{ scope.row.account.schedulable ? t('relayPlanning.schedulableYes') : t('relayPlanning.schedulableNo') }}</el-tag>
                  </template>
                </el-table-column>
                <el-table-column :label="t('relayPlanning.resetCredits')" width="120">
                  <template #default="scope">
                    <span :data-testid="`reset-credits-${scope.row.account.id}`" :title="resetCreditsTitle(scope.row.reset_credits_available)" class="tabular-nums">{{ resetCreditsLabel(scope.row.reset_credits_available) }}</span>
                  </template>
                </el-table-column>
                <el-table-column :label="t('relayPlanning.deviation')" min-width="176">
                  <template #default="scope">
                    <AccountConfigDifference
                      :account-id="scope.row.account.id"
                      :diff="scope.row.diff"
                      :different-platform="differentPlatform(scope.row.account)"
                      :expanded="expandedDiffIDs.has(scope.row.account.id)"
                      @toggle="toggleDiffKeys(scope.row.account.id)"
                    />
                  </template>
                </el-table-column>
                <el-table-column :label="t('relayPlanning.select')" width="76">
                  <template #default="scope">
                    <el-checkbox
                      :data-testid="`select-target-${scope.row.account.id}`"
                      :aria-label="accountLabel(scope.row.account.id)"
                      :model-value="isTargetSelected(scope.row.account.id)"
                      :disabled="loading || applying || !isDeviatingID(scope.row.account.id)"
                      @change="(value) => toggleTarget(scope.row.account.id, value === true)"
                    />
                  </template>
                </el-table-column>
                <template #empty>{{ t('relayPlanning.accountConfigNoAccounts') }}</template>
              </el-table>
              <ul v-else-if="visibleItems.length" data-testid="account-config-rows" class="divide-y divide-slate-200 border-y border-slate-200">
                <li v-for="item in visibleItems" :key="item.account.id" class="space-y-2 py-3 text-sm">
                  <div class="flex items-start justify-between gap-3">
                    <div :data-testid="`account-row-${item.account.id}`" class="min-w-0 space-y-1">
                      <div class="break-all font-medium text-slate-900">{{ item.account.name }}</div>
                      <div class="text-xs text-slate-500">#{{ item.account.id }} · {{ item.account.platform }} · {{ item.account.type }}</div>
                      <div class="break-words text-xs text-slate-700">{{ groupLabels(orderedGroupIDs(item.account)) }}</div>
                    </div>
                    <el-tag v-if="item.account.id === baselineAccountID" type="warning" data-testid="baseline-tag">{{ t('relayPlanning.baseline') }}</el-tag>
                    <el-button v-else size="small" :data-testid="`set-baseline-${item.account.id}`" @click="setBaseline(item.account.id)">{{ t('relayPlanning.setAsBaseline') }}</el-button>
                  </div>
                  <div class="flex flex-wrap gap-x-3 gap-y-1 text-xs text-slate-500">
                    <span>{{ item.account.status }}</span>
                    <span>{{ item.account.schedulable ? t('relayPlanning.schedulableYes') : t('relayPlanning.schedulableNo') }}</span>
                    <span>{{ t('relayPlanning.resetCredits') }} <span :data-testid="`reset-credits-${item.account.id}`" :title="resetCreditsTitle(item.reset_credits_available)" class="tabular-nums">{{ resetCreditsLabel(item.reset_credits_available) }}</span></span>
                  </div>
                  <div v-if="hasBaseline" class="flex items-start justify-between gap-2">
                    <div class="min-w-0">
                      <AccountConfigDifference
                        :account-id="item.account.id"
                        :diff="item.diff"
                        :different-platform="differentPlatform(item.account)"
                        :expanded="expandedDiffIDs.has(item.account.id)"
                        @toggle="toggleDiffKeys(item.account.id)"
                      />
                    </div>
                    <el-checkbox
                      :data-testid="`select-target-${item.account.id}`"
                      :aria-label="accountLabel(item.account.id)"
                      :model-value="isTargetSelected(item.account.id)"
                      :disabled="loading || applying || !isDeviating(item)"
                      @change="value => toggleTarget(item.account.id, value === true)"
                    >{{ t('relayPlanning.select') }}</el-checkbox>
                  </div>
                </li>
              </ul>
              <p v-else-if="!error" class="py-6 text-center text-sm text-slate-500">{{ t('relayPlanning.accountConfigNoAccounts') }}</p>

              <div class="mt-4 flex flex-wrap items-center gap-2">
                <el-button data-testid="open-apply-dialog" type="primary" :icon="CopyDocument" :disabled="loading || applying || !hasBaseline || selectedItems.length === 0" @click="openApplyDialog">{{ copyGroups ? groupCopyLabel : t('relayPlanning.copyBaselineConfig') }}</el-button>
                <span class="text-xs text-slate-500">{{ t('relayPlanning.selectedTargets', { count: selectedTargetIDs.size }) }}</span>
              </div>
            </div>

            <div v-if="applyResults" class="rounded-lg border border-slate-200 bg-white p-4" data-testid="apply-results">
              <div class="text-sm font-semibold text-slate-900">{{ t('relayPlanning.copyConfigResultTitle') }}</div>
              <div class="mt-1 text-xs text-slate-500">{{ t('relayPlanning.copyAdjusted') }}</div>
              <ul class="mt-3 divide-y divide-slate-200">
                <li v-for="result in applyResultRows" :key="result.account_id" class="flex flex-wrap items-center gap-2 py-2 text-sm" :data-testid="`apply-result-${result.account_id}`">
                  <span class="font-medium text-slate-900">{{ result.name ? `${result.name} ` : '' }}#{{ result.account_id }}</span>
                  <el-tag :type="result.applied ? 'success' : 'danger'">{{ result.applied ? t('relayPlanning.copyApplied') : t('relayPlanning.copyFailed') }}</el-tag>
                  <span v-if="!result.applied" class="break-words text-xs text-red-600">{{ result.error || t('relayPlanning.copyFailedMessage') }}</span>
                </li>
              </ul>
            </div>
          </section>
        </el-tab-pane>
        <el-tab-pane :label="tabT('accountQuota.tabQuota')" name="quota" lazy>
          <AccountQuotaPanel v-if="activeTab === 'quota'" :provider-id="form.provider_id" :platform="form.platform" />
        </el-tab-pane>
      </el-tabs>

      <el-dialog
        v-model="applyDialogOpen"
        data-testid="apply-dialog"
        :title="copyGroups ? groupCopyLabel : t('relayPlanning.confirmCopyConfig')"
        append-to-body
        align-center
        width="min(100%, 34rem)"
        :close-on-click-modal="!applying"
        :close-on-press-escape="!applying"
      >
        <el-alert v-if="copyGroups" :type="baselineGroups.length ? 'warning' : 'error'" :closable="false" show-icon
          :title="baselineGroups.length ? t('relayPlanning.replaceAccountGroups') : t('relayPlanning.clearAccountGroups')" />
        <el-alert v-else type="warning" :closable="false" show-icon :title="t('relayPlanning.copyConfigWarning')" />
        <el-alert class="mt-3" type="info" :closable="false" :title="copyGroups
          ? (groupsOnly ? t('relayPlanning.groupsOnlyNotice') : t('relayPlanning.combinedCopyNotice'))
          : t('relayPlanning.copyConfigCredentialNotice')" />
        <dl class="mt-4 grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
          <dt class="text-slate-500">{{ t('relayPlanning.baselineAccount') }}</dt>
          <dd class="min-w-0 break-words font-medium text-slate-900" data-testid="confirm-baseline">{{ baselineLabel }}</dd>
          <template v-if="copyGroups">
            <dt class="text-slate-500">{{ t('relayPlanning.groupsAfterCopy') }}</dt>
            <dd class="min-w-0 break-words font-medium text-slate-900" data-testid="confirm-group-order">{{ groupLabels(baselineGroups) }}</dd>
          </template>
          <dt class="text-slate-500">{{ t('relayPlanning.targetAccounts') }}</dt>
          <dd class="min-w-0 break-words font-medium text-slate-900" data-testid="confirm-target-count">{{ t('relayPlanning.selectedTargets', { count: selectedItems.length }) }}</dd>
          <template v-if="ignoredKeyCount > 0">
            <dt class="text-slate-500">{{ t('relayPlanning.ignoredKeys') }}</dt>
            <dd class="min-w-0 break-words font-medium text-slate-900" data-testid="confirm-ignored-keys">{{ t('relayPlanning.ignoredKeysCount', { count: ignoredKeyCount }) }}</dd>
          </template>
        </dl>
        <ul class="mt-3 max-h-48 space-y-1 overflow-y-auto text-sm text-slate-700" data-testid="confirm-target-list">
          <li v-for="row in confirmationRows" :key="row.id" class="break-words py-1">
            <div class="font-medium">{{ row.name }}</div>
            <template v-if="copyGroups">
              <div v-if="row.added.length" class="text-emerald-700">{{ t('relayPlanning.joinGroups', { groups: groupLabels(row.added) }) }}</div>
              <div v-if="row.removed.length" class="text-red-700">{{ t('relayPlanning.leaveGroups', { groups: groupLabels(row.removed) }) }}</div>
              <div v-if="!row.added.length && !row.removed.length" class="text-slate-500">{{ row.reordered ? t('relayPlanning.reorderGroups') : t('relayPlanning.groupsUnchanged') }}</div>
            </template>
          </li>
        </ul>
        <template #footer>
          <el-button :disabled="applying" @click="applyDialogOpen = false">{{ t('relayPlanning.cancel') }}</el-button>
          <el-button data-testid="confirm-apply" type="primary" :loading="applying" @click="confirmApply">{{ t('relayPlanning.confirm') }}</el-button>
        </template>
      </el-dialog>
    </div>
  </AppLayout>
</template>
