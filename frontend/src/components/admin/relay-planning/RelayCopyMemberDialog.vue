<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { RelayPlanningMapping } from '@/api/relayPlanning'

interface ProviderOption {
  id: number
  name: string
  display_name?: string
  groups: Array<{ group_id: string; group_name: string; platform: string }>
}

const props = defineProps<{
  modelValue: boolean
  mappings: RelayPlanningMapping[]
  providers: ProviderOption[]
  sourceMapping: RelayPlanningMapping | null
  userID: number | null
  userName: string
  initialTargetMappingId?: number | null
  initialTargetGroupId?: number | null
  readOnly?: boolean
}>()

const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  confirm: [payload: { mapping: RelayPlanningMapping; groupID: number }]
  cancel: []
}>()

const targetMappingID = ref<number | null>(null)
const targetGroupID = ref<number | null>(null)

const targets = computed(() => props.mappings.filter((mapping) => (
  mapping.id !== props.sourceMapping?.id
  && mapping.provider_id === props.sourceMapping?.provider_id
  && mapping.platform === props.sourceMapping?.platform
)))

const targetMapping = computed(() => targets.value.find((mapping) => mapping.id === targetMappingID.value) ?? null)
const provider = computed(() => props.providers.find((item) => item.id === props.sourceMapping?.provider_id))
const groups = computed(() => {
  if (!targetMapping.value) return []
  const names = new Map((provider.value?.groups ?? []).map((group) => [Number(group.group_id), group.group_name]))
  return targetMapping.value.group_ids.map((id) => ({ id, name: names.get(id) ?? `分组 #${id}` }))
})

watch(() => props.modelValue, (open) => {
  if (!open) return
  const preferred = targets.value.find((mapping) => mapping.id === props.initialTargetMappingId) ?? targets.value[0]
  targetMappingID.value = preferred?.id ?? null
  targetGroupID.value = preferred && props.initialTargetGroupId && preferred.group_ids.includes(Number(props.initialTargetGroupId))
    ? Number(props.initialTargetGroupId)
    : preferred?.group_ids[0] ?? null
}, { immediate: true })

function handleTargetMappingChange(event: Event) {
  const id = Number((event.target as HTMLSelectElement).value)
  const mapping = targets.value.find((item) => item.id === id)
  targetGroupID.value = mapping?.group_ids[0] ?? null
}
</script>

<template>
  <Teleport to="body">
    <div v-if="modelValue" class="fixed inset-0 z-[3000] flex items-center justify-center bg-slate-900/45 p-4" data-testid="relay-copy-member">
      <div class="w-full max-w-lg overflow-hidden rounded-xl bg-white shadow-2xl">
        <header class="flex items-start gap-3 border-b border-slate-200 px-5 py-4">
          <div>
            <h2 class="text-base font-semibold text-slate-900">复制成员到其他方案</h2>
            <p class="mt-1 text-xs text-slate-500">{{ userName }} 保留原组订阅，只新增目标组订阅；不迁移 Key。</p>
          </div>
          <button type="button" class="ml-auto rounded px-2 py-1 text-sm text-slate-400 hover:bg-slate-100" @click="emit('update:modelValue', false); emit('cancel')">✕</button>
        </header>
        <div class="space-y-4 px-5 py-4">
          <div v-if="!targets.length" class="rounded border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
            没有同 Provider、同 Platform 的其他方案可以接收。
          </div>
          <template v-else>
            <label class="block text-xs font-medium text-slate-600">目标方案
              <select v-model.number="targetMappingID" class="mt-1 h-9 w-full rounded border border-slate-300 bg-white px-2 text-sm" @change="handleTargetMappingChange">
                <option v-for="mapping in targets" :key="mapping.id" :value="mapping.id">{{ mapping.department_name || mapping.department_id }} · {{ mapping.platform }}</option>
              </select>
            </label>
            <label class="block text-xs font-medium text-slate-600">目标分组
              <select v-model.number="targetGroupID" class="mt-1 h-9 w-full rounded border border-slate-300 bg-white px-2 text-sm">
                <option v-for="group in groups" :key="group.id" :value="group.id">{{ group.name }}</option>
              </select>
            </label>
            <div class="rounded border border-blue-100 bg-blue-50 px-3 py-2 text-[11px] leading-5 text-blue-800">
              复制会在目标方案里新增一条订阅关系；原方案的组和订阅保持不变。确认后才会写 Relay。
            </div>
          </template>
        </div>
        <footer class="flex justify-end gap-2 border-t border-slate-200 bg-slate-50 px-5 py-3">
          <button type="button" class="h-8 rounded border border-slate-300 bg-white px-3 text-xs font-semibold text-slate-700" @click="emit('update:modelValue', false); emit('cancel')">取消</button>
          <button type="button" class="h-8 rounded bg-blue-600 px-3 text-xs font-semibold text-white disabled:cursor-not-allowed disabled:bg-slate-300" data-testid="confirm-copy-member" :disabled="readOnly || !targetMapping || !targetGroupID" @click="targetMapping && targetGroupID && emit('confirm', { mapping: targetMapping, groupID: targetGroupID })">{{ readOnly ? '只读预览' : '确认复制' }}</button>
        </footer>
      </div>
    </div>
  </Teleport>
</template>
