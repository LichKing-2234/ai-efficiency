<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from '@/i18n'
import { usageReadMessages } from '@/locales/usageRead'
import { createFeatureTranslator } from '@/utils/featureI18n'

const props = defineProps<{
  label: string
  asOf?: string | null
  pending: boolean
  stale?: boolean
  failed?: boolean
  retained?: boolean
  partial?: boolean
  action: string
}>()
defineEmits<{ refresh: [] }>()

const { locale, t: baseT } = useI18n()
const t = createFeatureTranslator(locale, baseT, 'usageRead.', usageReadMessages)
const status = computed(() => {
  if (props.pending) return t('usageRead.progress')
  if (props.failed) return props.retained ? t('usageRead.retained') : t('usageRead.failed')
  if (props.partial) return t('usageRead.partial')
  return props.stale ? t('usageRead.stale') : t('usageRead.ready')
})
const timestamp = computed(() => {
  if (!props.asOf) return ''
  const date = new Date(props.asOf)
  if (!Number.isFinite(date.getTime())) return ''
  return date.toLocaleString(locale.value, {
    year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
  })
})
</script>

<template>
  <div class="flex min-w-0 flex-wrap items-center justify-between gap-x-2 gap-y-1 py-2">
    <div aria-live="polite" class="flex min-w-0 flex-1 flex-wrap items-baseline gap-x-3 gap-y-1 leading-5">
      <strong class="text-sm font-medium text-slate-800">{{ label }}</strong>
      <slot />
      <span class="text-xs" :class="pending ? 'text-blue-700' : failed || partial || stale ? 'text-amber-700' : 'text-emerald-700'">
        {{ status }}
      </span>
      <time v-if="timestamp" class="text-xs tabular-nums text-slate-500" :datetime="asOf || undefined">{{ timestamp }}</time>
      <span v-else-if="!pending && !failed" class="text-xs text-slate-500">{{ t('usageRead.unknown') }}</span>
    </div>
    <ElButton class="min-h-11 max-w-full !whitespace-normal md:min-h-8" :type="failed || partial ? 'primary' : 'default'"
      :loading="pending" :disabled="pending" @click="$emit('refresh')">{{ action }}</ElButton>
  </div>
</template>
