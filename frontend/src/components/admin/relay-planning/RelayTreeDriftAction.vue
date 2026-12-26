<script setup lang="ts">
defineProps<{ testId: string; label: string; disabled?: boolean }>()
defineEmits<{ repair: [] }>()
</script>

<template>
  <span class="inline-flex shrink-0 items-center gap-2 whitespace-nowrap text-xs font-medium" @click.stop>
    <span class="tree-drift-label text-red-600">关系漂移</span>
    <button type="button" :data-testid="testId" :aria-label="label" :disabled="disabled"
      title="检查差异，确认后才会写入 Relay"
      class="rounded border border-slate-300 bg-white px-2 py-0.5 leading-4 text-slate-700 hover:border-blue-400 hover:text-blue-700 focus-visible:outline-blue-600 disabled:cursor-wait disabled:opacity-60"
      @click="$emit('repair')">修复</button>
  </span>
</template>
