<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from '@/i18n'
import { quotaResetMessages } from '@/locales/quotaReset'
import { createFeatureTranslator } from '@/utils/featureI18n'
import type { QuotaResetOptionGroup } from '@/types'
import QuotaResetOwnerGuide from './QuotaResetOwnerGuide.vue'

const props = defineProps<{
  open: boolean
  groups: QuotaResetOptionGroup[]
  submitting?: boolean
}>()

const emit = defineEmits<{
  close: []
  submit: [{ group_id: string; reason: string }]
}>()

const { t: baseT, locale } = useI18n()
const t = createFeatureTranslator(locale, baseT, 'quotaReset.', quotaResetMessages)
const selectedGroupID = ref('')
const drafts = ref(new Map<string, string>())
const reason = computed({
  get: () => drafts.value.get(selectedGroupID.value) ?? '',
  set: (value: string) => drafts.value.set(selectedGroupID.value, value),
})
const error = ref('')

const periods = ['daily', 'weekly', 'monthly'] as const
const nearLimit = 0.8

function amount(value: number) {
  return Number.isFinite(value) ? `$${value.toFixed(2)}` : '—'
}

const options = computed(() => props.groups.map(group => {
  const windows = periods.map(period => {
    const used = group[`${period}_usage_usd`]
    const limit = group[`${period}_limit_usd`]
    const limited = limit != null && Number.isFinite(limit) && limit > 0
    const hasUsage = used != null && Number.isFinite(used) && used >= 0
    const remaining = limited && hasUsage ? Math.max(0, limit - used) : null
    const ratio = limited && hasUsage ? used / limit : null
    // Decimal amounts exactly at 80% can divide to one ULP below it (9.6 / 12).
    const sufficient = ratio !== null && nearLimit - ratio > Number.EPSILON
    return {
      period,
      limited,
      label: t(`quotaReset.${period}`),
      amounts: `${hasUsage ? amount(used) : '—'} / ${limited ? amount(limit) : t('quotaReset.unlimited')}`,
      remaining: remaining == null ? '—' : remaining === 0 ? t('quotaReset.exhausted') : amount(remaining),
      sufficient,
      color: remaining === 0 ? 'text-red-600' : ratio !== null && !sufficient ? 'text-amber-700' : '',
    }
  })
  return { ...group, windows, limits: windows.filter(window => window.limited) }
}))
const selectedGroup = computed(() => options.value.find(group => group.group_id === selectedGroupID.value))
const savedGroups = computed(() => options.value.filter(group =>
  group.group_id !== selectedGroupID.value && group.limits.length && drafts.value.get(group.group_id)?.trim(),
))
const showApplication = computed(() => selectedGroup.value
  ? selectedGroup.value.limits.length > 0
  : options.value.some(group => group.limits.length > 0))
const sufficient = computed(() => showApplication.value && selectedGroup.value?.limits.every(window => window.sufficient))
const help = computed(() => {
  if (!selectedGroup.value) return t('quotaReset.selectHelp')
  return t(showApplication.value ? 'quotaReset.modalHelp' : 'quotaReset.noLimit')
})

watch(selectedGroupID, (id, previous) => {
  error.value = ''
  if (!previous && id) {
    const unassigned = drafts.value.get('')
    if (unassigned && selectedGroup.value?.limits.length) reason.value = unassigned
    drafts.value.delete('')
  }
})

watch(
  () => props.open,
  () => {
    selectedGroupID.value = ''
    drafts.value.clear()
    error.value = ''
  },
  { immediate: true },
)

function submit() {
  if (props.submitting) return
  error.value = ''
  if (!selectedGroupID.value || !selectedGroup.value) {
    error.value = t('quotaReset.groupRequired')
    return
  }
  if (selectedGroup.value.limits.length === 0) return
  const trimmedReason = reason.value.trim()
  if (!trimmedReason) {
    error.value = t('quotaReset.reasonRequired')
    return
  }
  emit('submit', { group_id: selectedGroupID.value, reason: trimmedReason })
}
</script>

<template>
  <ElDialog
    :model-value="props.open"
    append-to-body
    align-center
    width="min(36rem, calc(100vw - 2rem))"
    :title="t('quotaReset.requestReset')"
    :show-close="!submitting"
    :close-on-click-modal="!submitting"
    :close-on-press-escape="!submitting"
    @close="emit('close')"
  >
      <p v-if="options.length" class="text-sm text-slate-600">
        {{ help }}
      </p>

      <div class="mt-5 space-y-4">
        <ElAlert
          v-if="options.length === 0"
          data-testid="quota-reset-no-eligible-groups"
          type="warning"
          :closable="false"
          :title="t('quotaReset.noEligibleGroups')"
        />

        <div
          v-else
          data-testid="quota-reset-group-field"
          class="rounded-lg border p-3"
          :class="selectedGroupID ? 'border-slate-200 bg-white' : 'border-cyan-200 bg-cyan-50 ring-1 ring-inset ring-cyan-200'"
        >
          <span class="text-sm font-semibold text-slate-800">
            {{ t('quotaReset.subscriptionGroup') }}
            <span class="text-red-600" aria-hidden="true">*</span>
          </span>
          <ElSelect
            v-model="selectedGroupID"
            data-testid="quota-reset-group-select"
            class="mt-1 w-full"
            :teleported="false"
            fit-input-width
            :aria-label="t('quotaReset.subscriptionGroup')"
            aria-required="true"
            :placeholder="t('quotaReset.groupPlaceholder')"
            :disabled="props.submitting"
          >
            <ElOption
              v-for="group in options"
              :key="group.group_id"
              :data-testid="`quota-reset-group-option-${group.group_id}`"
              :value="group.group_id"
              :label="`${group.group_name} · ${group.platform}`"
              class="!h-auto !whitespace-normal !py-2 !leading-5"
            >
              <span class="block break-words font-medium">{{ group.group_name }} · {{ group.platform }}</span>
              <span class="flex flex-wrap gap-x-4 text-xs tabular-nums text-slate-600">
                <span v-if="!group.limits.length">
                  {{ t('quotaReset.unlimited') }}
                  <template v-if="group.owner_reset && !group.owner_reset.unavailable"> · {{ t('quotaReset.subscriptionAccount') }}</template>
                </span>
                <span v-for="window in group.limits" :key="window.period">
                  {{ window.label }} {{ window.amounts }}
                </span>
              </span>
            </ElOption>
          </ElSelect>
        </div>

        <div v-if="savedGroups.length" class="flex flex-wrap items-center gap-2 text-xs text-slate-600">
          <span>{{ t('quotaReset.drafts') }}</span>
          <ElButton
            v-for="group in savedGroups"
            :key="group.group_id"
            :data-testid="`quota-reset-return-${group.group_id}`"
            class="!ml-0 !h-auto max-w-full !whitespace-normal break-all"
            link
            type="primary"
            :disabled="props.submitting"
            @click="selectedGroupID = group.group_id"
          >{{ t('quotaReset.backToGroup', { name: group.group_name }) }}</ElButton>
        </div>

        <div v-if="selectedGroup" data-testid="quota-reset-current-usage" class="rounded-lg bg-slate-50 px-3 py-2">
          <table class="w-full text-right text-xs tabular-nums text-slate-800 sm:text-sm">
            <thead class="text-slate-500">
              <tr>
                <th class="py-1 text-left font-medium" scope="col">{{ t('quotaReset.period') }}</th>
                <th class="font-medium" scope="col">{{ t('usageDashboard.usedOverQuota') }}</th>
                <th class="pl-2 font-medium" scope="col">{{ t('quotaReset.remaining') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="window in selectedGroup.windows" :key="window.period" class="border-t border-slate-200">
                <th class="py-1.5 text-left font-medium" scope="row">{{ window.label }}</th>
                <td class="break-words pl-2">{{ window.amounts }}</td>
                <td class="pl-2 font-medium" :class="window.color">
                  {{ window.remaining }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <ElAlert
          v-if="sufficient"
          data-testid="quota-reset-sufficient"
          type="info"
          show-icon
          :closable="false"
        >
          <template #title><span class="text-slate-700">{{ t('quotaReset.sufficient') }}</span></template>
        </ElAlert>

        <QuotaResetOwnerGuide v-if="selectedGroup?.owner_reset && !showApplication" :guide="selectedGroup.owner_reset" />
        <label v-if="showApplication" class="block">
          <span class="text-sm font-medium text-slate-700">{{ t('quotaReset.reason') }}</span>
          <ElInput
            v-model="reason"
            class="mt-1 w-full"
            type="textarea"
            :rows="4"
            :placeholder="t('quotaReset.reasonPlaceholder')"
            :disabled="props.submitting"
          />
        </label>

        <ElAlert v-if="error" type="error" :closable="false" :title="error" />
      </div>

      <template #footer>
        <ElButton
          :disabled="props.submitting"
          @click="emit('close')"
        >
          {{ t('settings.cancel') }}
        </ElButton>
        <ElButton
          data-testid="quota-reset-submit"
          class="!h-auto max-w-full !whitespace-normal break-all"
          type="primary"
          :loading="props.submitting"
          :disabled="props.submitting || !showApplication"
          @click="submit"
        >
          {{ props.submitting ? t('settings.saving') : selectedGroup?.limits.length
            ? t('quotaReset.submitFor', { name: selectedGroup.group_name })
            : t('quotaReset.submitRequest') }}
        </ElButton>
      </template>
  </ElDialog>
</template>
