<script setup lang="ts">
import type { RelayOwnershipPlan } from '@/api/relayPlanning'

defineProps<{ plan: RelayOwnershipPlan; conflict?: boolean; relayUnavailable?: boolean }>()

const reviewMessage = {
  unknown: '目录归属未知，需人工确认',
  multiple: '属于多个目录部门，需人工确认',
  outside: '当前目录部门不在所选范围，需人工确认',
  split: '现有成员分属多个目录部门，需人工确认',
}
</script>

<template>
  <section class="space-y-2 rounded-md border border-slate-200 p-3">
    <h3 class="font-medium text-slate-900">
      {{ conflict ? '目标已有方案' : '保留现有方案' }} #{{ plan.id }} · {{ plan.platform }} · {{ plan.groups.length }} 个小组 · {{ plan.members.length }} 名已分配成员
    </h3>
    <p v-if="relayUnavailable" class="text-amber-900">暂时无法读取完整的 Relay 小组、账号和订阅关系。</p>
    <ul class="space-y-2">
      <li v-for="group in plan.groups" :key="group.id" class="rounded bg-slate-50 p-2 break-words">
        <div class="font-medium">{{ group.name || '小组' }} #{{ group.id }}<span v-if="group.status === 'unavailable'"> · Relay 小组不可用</span></div>
        <div v-if="plan.accounts_initialized || group.saved_accounts.length">方案保存的账号（{{ group.saved_accounts.length }}）{{ group.saved_accounts.map(account => `#${account.id}`).join('、') }}</div>
        <div v-else>方案账号配置尚未初始化</div>
        <div v-if="!relayUnavailable">Relay 当前绑定账号（{{ group.accounts.length }}）{{ group.accounts.map(account => `${account.name || '账号'} #${account.id}`).join('、') }}</div>
        <details v-if="!relayUnavailable">
          <summary>当前可见的 Relay 订阅（{{ group.subscriptions.length }}）</summary>
          <ul class="pl-4">
            <li v-for="subscription in group.subscriptions" :key="`${subscription.relay_user_id}:${subscription.id}`">
              Relay 用户 #{{ subscription.relay_user_id }} · 订阅 #{{ subscription.id }} · {{ subscription.status }}
              <span v-if="subscription.expires_at"> · 到期 {{ subscription.expires_at }}</span>
            </li>
          </ul>
        </details>
      </li>
    </ul>
    <ul class="divide-y divide-slate-100">
      <li v-for="member in plan.members" :key="member.id" class="break-words py-1">
        {{ member.name || '成员' }} #{{ member.id }} · 小组 #{{ member.group_id }}
        <span v-if="member.relay_user_id"> · Relay 用户 #{{ member.relay_user_id }}</span>
        <span v-if="member.identity_unverified"> · Relay 身份待核实，订阅未知</span>
        <span v-else-if="member.subscriptions_unknown"> · 订阅未知</span>
        <span v-if="member.review" class="block text-amber-900">{{ reviewMessage[member.review] }}</span>
        <span v-if="member.departments?.length" class="block text-xs">{{ member.departments.map(department => `${department.path || department.name || '目录路径不可用'} (#${department.id})`).join('、') }}</span>
      </li>
    </ul>
  </section>
</template>
