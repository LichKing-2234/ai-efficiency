<script setup lang="ts">
import { computed, onUnmounted, ref } from 'vue'
import { isAxiosError } from 'axios'
import { firstJoinReceipt, confirmFirstJoin, previewFirstJoin, type FirstJoinConfirmation, type FirstJoinPreview, type FirstJoinReceipt } from '@/api/representativeFirstJoin'
import type { RepresentativeRelayGroup } from '@/api/representativeRelayAccounts'
import { usePageOwner } from '@/composables/usePageSession'
import { useI18n } from '@/i18n'
import { useAuthStore } from '@/stores/auth'

const props = defineProps<{ group: RepresentativeRelayGroup }>()
const emit = defineEmits<{ completed: [] }>()
const { locale } = useI18n()
const auth = useAuthStore()
const ownsPage = usePageOwner()
const copy = computed(() => locale.value === 'zh-CN' ? {
  label: '未分配人员', input: '完整 AE 邮箱或本地用户 ID', search: '查找',
  reuse: '复用本组现有有效订阅，保存 AE 名单。',
  missing: '本组未查到订阅。365 天开通待接入服务支持，目前无法确认加入。',
  inactive: '本组已有失效订阅，无法按首次加入确认。',
  confirm: '仅加入本组', verify: '查原操作', continue: '核验订阅并保存',
  pending: '结果待核。可查询原操作。',
  not_received: '尚未查到受理记录。可以核对原操作或用同一操作继续。',
  not_admitted: '原操作未受理。请重新核对人员与组权限。',
  rejected: '本次加入已拒绝，请重新核对人员与组权限。',
  error: '无法核对该人员及本组订阅，请核对身份、分配和权限。',
  completed: '已加入本组',
} : {
  label: 'Unassigned employee', input: 'Exact AE email or local user ID', search: 'Find',
  reuse: 'Reuse the active subscription and save the AE roster.',
  missing: 'No target subscription was found. Creating a 365-day subscription requires Relay support.',
  inactive: 'This group has an inactive subscription. First assignment is unavailable.',
  confirm: 'Join this group only', verify: 'Check original operation', continue: 'Verify subscription and save',
  pending: 'Outcome pending. Check the original operation.',
  not_received: 'No admission found yet. Check again or continue with the original operation.',
  not_admitted: 'The original request was not admitted. Review the employee and group permissions.',
  rejected: 'The assignment was rejected. Review the employee and group permissions.',
  error: 'Could not verify this employee and subscription. Check identity, assignments, and permissions.',
  completed: 'Joined this group',
})

const input = ref('')
const preview = ref<FirstJoinPreview>()
const busy = ref(false)
const error = ref('')
const status = ref<FirstJoinReceipt['status'] | 'not_received'>()
const canContinue = ref(false)
const storageKey = ['ae-first-join', auth.user?.id, props.group.provider_id, props.group.group_id].join(':')
let active = true
onUnmounted(() => { active = false })
function canDisplay() { return active && ownsPage() }

function readPending(): FirstJoinConfirmation | undefined {
  try {
    const saved = JSON.parse(sessionStorage.getItem(storageKey) ?? 'null')
    if (saved && typeof saved.operation_key === 'string' && Number.isSafeInteger(saved.user_id) &&
        typeof saved.fingerprint === 'string') return saved
  } catch {
    // A browser may restrict session storage.
  }
}

const pending = ref(readPending())
if (pending.value) status.value = 'pending'

function remember(confirmation?: FirstJoinConfirmation) {
  pending.value = confirmation
  try {
    if (confirmation) sessionStorage.setItem(storageKey, JSON.stringify(confirmation))
    else sessionStorage.removeItem(storageKey)
  } catch {
    // Keep the receipt in the open panel when session storage is unavailable.
  }
}

async function search() {
  if (!canDisplay() || !input.value.trim() || busy.value || pending.value) return
  busy.value = true
  preview.value = undefined
  status.value = undefined
  error.value = ''
  try {
    const found = await previewFirstJoin(props.group, input.value.trim())
    if (canDisplay()) preview.value = found
  } catch {
    if (canDisplay()) error.value = copy.value.error
  } finally {
    busy.value = false
  }
}

function applyStatus(result: FirstJoinReceipt['status']) {
  status.value = result
  canContinue.value = result === 'pending'
  if (result !== 'pending') {
    remember()
    preview.value = undefined
    if (result === 'completed') emit('completed')
  }
}

async function save(confirmation: FirstJoinConfirmation) {
  if (!canDisplay() || busy.value) return
  remember(confirmation)
  busy.value = true
  error.value = ''
  status.value = 'pending'
  canContinue.value = false
  try {
    const result = await confirmFirstJoin(props.group, confirmation)
    if (canDisplay() && result?.operation_key === confirmation.operation_key) applyStatus(result.status)
  } catch {
    // A transport or unstructured HTTP error does not settle the original request.
  } finally {
    busy.value = false
  }
}

function confirm() {
  const review = preview.value
  if (!review?.fingerprint || !review.operation_key || review.subscription !== 'reuse' || pending.value) return
  void save({ user_id: review.user_id, fingerprint: review.fingerprint, operation_key: review.operation_key })
}

async function verify() {
  const original = pending.value
  if (!original || !canDisplay() || busy.value) return
  busy.value = true
  try {
    const result = await firstJoinReceipt(props.group, original.operation_key)
    if (canDisplay() && result?.operation_key === original.operation_key) applyStatus(result.status)
  } catch (cause) {
    if (!canDisplay()) return
    const notReceived = isAxiosError(cause) && cause.response?.status === 404
    status.value = notReceived ? 'not_received' : 'pending'
    canContinue.value = notReceived
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="space-y-2 border-t border-slate-200 pt-3">
    <form class="flex flex-wrap items-end gap-2" @submit.prevent="search">
      <label class="flex min-w-0 grow flex-col gap-1 text-sm sm:max-w-md">
        {{ copy.label }}
        <el-input
          v-model="input" :placeholder="copy.input" maxlength="254" :disabled="busy || Boolean(pending)"
          @input="preview = undefined"
        />
      </label>
      <el-button native-type="submit" :disabled="busy || !input.trim() || Boolean(pending)">{{ copy.search }}</el-button>
    </form>
    <el-alert v-if="error" type="error" :title="error" :closable="false" />
    <template v-if="preview && !pending">
      <p class="text-sm">{{ preview.username }} · #{{ preview.user_id }} → {{ preview.group_name }}</p>
      <p class="text-sm text-slate-600">{{ copy[preview.subscription] }}</p>
      <el-button v-if="preview.subscription === 'reuse'" type="primary" :disabled="busy" @click="confirm">{{ copy.confirm }}</el-button>
    </template>
    <el-alert
      v-if="status" :type="status === 'completed' ? 'success' : status === 'rejected' || status === 'not_admitted' ? 'error' : 'warning'"
      :title="copy[status]" :closable="false"
    />
    <template v-if="pending">
      <el-button :disabled="busy" @click="verify">{{ copy.verify }}</el-button>
      <el-button v-if="canContinue" :disabled="busy" @click="save(pending)">{{ copy.continue }}</el-button>
    </template>
  </div>
</template>
