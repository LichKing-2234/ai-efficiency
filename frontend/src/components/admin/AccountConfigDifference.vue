<script setup lang="ts">
import type { RelayPlanningAccountConfigurationDiff } from '@/api/relayPlanning'
import { useI18n } from '@/i18n'
import { relayPlanningMessages } from '@/locales/relayPlanning'
import { createFeatureTranslator } from '@/utils/featureI18n'

defineProps<{
  accountId: number
  diff?: RelayPlanningAccountConfigurationDiff
  differentPlatform: boolean
  expanded: boolean
}>()
const emit = defineEmits<{ toggle: [] }>()
const { t: baseT, locale } = useI18n()
const t = createFeatureTranslator(locale, baseT, 'relayPlanning.', relayPlanningMessages)

function deviationCounts(diff: RelayPlanningAccountConfigurationDiff) {
  return {
    missing: diff.missing_keys?.length ?? 0,
    differing: diff.differing_keys?.length ?? 0,
    additional: diff.additional_keys?.length ?? 0,
  }
}

function deviationText(diff: RelayPlanningAccountConfigurationDiff): string {
  return t('relayPlanning.deviationCounts', deviationCounts(diff))
}

function deviationKeyGroups(diff: RelayPlanningAccountConfigurationDiff) {
  return [
    { label: t('relayPlanning.missingKeys'), keys: diff.missing_keys ?? [] },
    { label: t('relayPlanning.differingKeys'), keys: (diff.differing_keys ?? []).map(key => key === 'group_ids' ? t('relayPlanning.accountGroups') : key) },
    { label: t('relayPlanning.additionalKeys'), keys: diff.additional_keys ?? [] },
  ].filter((group) => group.keys.length > 0)
}
</script>

<template>
  <div v-if="differentPlatform" class="text-xs text-slate-500">{{ t('relayPlanning.differentAccountPlatform') }}</div>
  <div v-else-if="!diff" class="text-xs text-slate-400">-</div>
  <div v-else-if="diff.matches" :data-testid="`deviation-match-${accountId}`">
    <el-tag type="success">{{ t('relayPlanning.matchesBaseline') }}</el-tag>
  </div>
  <div v-else :data-testid="`deviation-diff-${accountId}`">
    <div class="font-medium text-amber-700" :data-testid="`deviation-counts-${accountId}`">{{ deviationText(diff) }}</div>
    <el-button link type="primary" size="small" :data-testid="`toggle-keys-${accountId}`" @click="emit('toggle')">
      {{ expanded ? t('relayPlanning.hideDeviationKeys') : t('relayPlanning.viewDeviationKeys') }}
    </el-button>
    <ul v-if="expanded" class="mt-1 space-y-1 text-xs text-slate-600" :data-testid="`deviation-keys-${accountId}`">
      <li v-for="group in deviationKeyGroups(diff)" :key="group.label">
        <span class="font-medium text-slate-700">{{ group.label }}:</span>
        <span class="break-all">{{ group.keys.join(', ') }}</span>
      </li>
    </ul>
  </div>
</template>
