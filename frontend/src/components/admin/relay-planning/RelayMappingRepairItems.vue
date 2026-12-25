<script setup lang="ts">
import { canSelectRelayRepair, type RelayMappingRepairItem } from '@/api/relayPlanning'

defineProps<{
  items: RelayMappingRepairItem[]
  validityDays?: number
  selectable?: boolean
  disabled?: boolean
}>()
const selected = defineModel<string[]>('selected', { default: () => [] })
const label = (name: string, id: number) => name ? `${name}（#${id}）` : `分组 #${id}`
const target = (item: RelayMappingRepairItem) => label(item.target_group_name, item.target_group_id)
const source = (item: RelayMappingRepairItem) => label(item.source_group_name, item.source_group_id)
</script>

<template>
  <table class="w-full table-fixed text-left text-xs leading-5" data-testid="tree-issue-table">
    <thead class="sticky top-0 bg-slate-50 text-slate-500">
      <tr>
        <th v-if="selectable" scope="col" class="w-9 p-2"><span class="sr-only">选择</span></th>
        <th scope="col" class="w-[35%] p-2 font-medium">成员</th>
        <th scope="col" class="p-2 font-medium">处理内容</th>
      </tr>
    </thead>
    <tbody>
      <tr v-for="item in items" :key="item.id" class="border-t border-slate-100 align-top" :class="{ 'bg-blue-50/50': selectable && selected.includes(item.id) }">
        <td v-if="selectable" class="p-2">
          <input v-model="selected" type="checkbox" :value="item.id" :disabled="disabled || !canSelectRelayRepair(item)"
            :aria-label="`选择 ${item.member || item.user_id} ${item.source_group_id ? source(item) : target(item)}`"
            class="mt-1 h-4 w-4 cursor-pointer accent-blue-600 disabled:cursor-not-allowed">
        </td>
        <td class="break-all p-2 font-medium text-slate-800">
          {{ item.member }}<div class="text-[11px] font-normal text-slate-500">#{{ item.user_id }}</div>
        </td>
        <td class="break-words p-2">
          <template v-if="!canSelectRelayRepair(item)">
            <p>{{ item.source_group_id ? source(item) + ' → ' : '' }}{{ target(item) }}</p>
            <p class="text-amber-800">{{ item.reason || '无法自动修复，请核对成员和分组。' }}</p>
          </template>
          <template v-else>
            <p class="font-medium text-slate-800">{{ item.target_active ? '保留' : '补开' }} {{ target(item) }}{{ item.target_active || !validityDays ? '' : ` · ${validityDays} 天` }}</p>
            <p v-if="item.api_key_ids?.length">将 API Key {{ item.api_key_ids.map(id => '#' + id).join('、') }} 从 {{ source(item) }} 移至 {{ target(item) }}</p>
            <p v-else>不移动 API Key</p>
            <p v-if="item.action !== 'add'" class="text-red-700">取消 {{ source(item) }} 的{{ item.target_active ? '额外' : '' }}订阅 #{{ item.subscription_id }}</p>
          </template>
        </td>
      </tr>
    </tbody>
  </table>
</template>
