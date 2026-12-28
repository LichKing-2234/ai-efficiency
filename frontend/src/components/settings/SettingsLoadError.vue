<script setup lang="ts">
import { useI18n } from '@/i18n'

defineProps<{ resource: string }>()
defineEmits<{ retry: [] }>()
const { t, locale } = useI18n()
</script>

<template>
  <ElAlert type="error" :closable="false" show-icon
    :title="locale === 'zh-CN' ? `加载${resource}失败` : `Failed to load ${resource}`">
    <ElButton size="small" @click="$emit('retry')">{{ t('pagination.retry') }}</ElButton>
  </ElAlert>
</template>
