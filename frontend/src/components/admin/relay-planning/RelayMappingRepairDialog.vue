<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { Loading } from '@element-plus/icons-vue'
import { captureSessionOwner } from '@/auth/browserSession'
import { isNetworkInterruption } from '@/api/client'
import RelayMappingRepairItems from './RelayMappingRepairItems.vue'
import {
  executeRelayMappingRepair,
  previewRelayMappingRepair,
  canSelectRelayRepair,
  type RelayMappingRepairPreview,
  type RelayPlanningMapping,
} from '@/api/relayPlanning'

const props = defineProps<{ mapping: RelayPlanningMapping; group?: { id: number; name: string }; draftPending: boolean; unavailable?: boolean; advisories: string[] }>()
const emit = defineEmits<{
  close: []
  finish: [result: 'applied' | 'refresh' | 'repair-unknown', message: string]
}>()
const controller = new AbortController()
const ownsSession = captureSessionOwner()
const preview = shallowRef<RelayMappingRepairPreview | null>(null)
const selected = ref<string[]>([])
const checking = ref(false)
const reviewing = ref(false)
const submitting = ref(false)
const error = ref('')
const notice = ref('')

// Scope the choices only. The server rechecks the original whole-plan fingerprint.
const items = computed(() => {
  const all = preview.value?.items ?? []
  const id = props.group?.id
  if (!id) return all
  // A failed identity check may block a member before Relay can identify
  // a source. Still show the reason on the row that raised the issue.
  const affected = new Set(props.mapping.alignment_issues
    ?.filter(issue => issue.user_id && issue.group_ids?.includes(id))
    .map(issue => issue.user_id))
  return all.filter(item => item.source_group_id === id || (!item.target_active && item.target_group_id === id)
    || (item.action === 'blocked' && !item.source_group_id && affected.has(item.user_id)))
})
const hasSelectable = computed(() => items.value.some(item => canSelectRelayRepair(item)))
const chosen = computed(() => items.value.filter(item => canSelectRelayRepair(item) && selected.value.includes(item.id)))
const visible = computed(() => reviewing.value ? chosen.value : items.value)
const canReview = computed(() => !props.unavailable && !props.draftPending && !checking.value && !submitting.value && chosen.value.length > 0)

async function check() {
  if (!ownsSession() || checking.value || submitting.value) return
  checking.value = true
  preview.value = null
  selected.value = []
  reviewing.value = false
  error.value = ''
  try {
    const data = (await previewRelayMappingRepair(props.mapping.id, controller.signal)).data.data
    if (controller.signal.aborted || !ownsSession()) return
    if (!data || data.mapping_id !== props.mapping.id || !data.relationship_fingerprint || !Array.isArray(data.items)) {
      throw new Error('未能读取完整的修复清单，请重新检查。')
    }
    preview.value = data
  } catch (err) {
    if (controller.signal.aborted || !ownsSession()) return
    const failure = err as { response?: { data?: { message?: string; details?: { error_code?: string } } }; message?: string }
    if (!props.draftPending && failure.response?.data?.details?.error_code === 'active_operation') {
      emit('finish', 'refresh', '此方案已有未完成的操作，正在刷新处理进度。')
      return
    }
    if (controller.signal.aborted || !ownsSession()) return
    error.value = isNetworkInterruption(err) ? '连接中断，请在网络恢复后重新检查。'
      : failure.response?.data?.message || failure.message || '读取 Relay 失败，请重新检查。'
  } finally {
    checking.value = false
  }
}

async function confirm() {
  const plan = preview.value
  if (!ownsSession() || !plan || !reviewing.value || !canReview.value) return
  submitting.value = true
  const ids = chosen.value.map(item => item.id)
  try {
    const result = (await executeRelayMappingRepair(plan.mapping_id, {
      expected_relationship_fingerprint: plan.relationship_fingerprint,
      item_ids: ids,
      operation_key: crypto.randomUUID(),
    })).data.data
    if (controller.signal.aborted || !ownsSession()) return
    if (!result || result.mapping_id !== plan.mapping_id || result.applied !== ids.length) {
      emit('finish', 'repair-unknown', '修复结果尚未确认，正在核对 Relay，请勿重复提交。')
      return
    }
    emit('finish', 'applied', `已修复 ${result.applied} 项，正在刷新分组映射。`)
  } catch (err) {
    if (controller.signal.aborted || !ownsSession()) return
    const { response } = err as { response?: { status: number; data?: { details?: { error_code?: string }; message?: string } } }
    if (response?.status === 409 && response.data?.details?.error_code === 'stale_relay_repair') {
      notice.value = '订阅或方案已变化，未执行修复。'
      submitting.value = false
      await check()
    } else if (response?.status === 401) {
      emit('finish', 'refresh', '登录已失效，未自动重发修复请求。请重新登录后核对订阅。')
    } else if (!response || response.status === 422 || response.status >= 500) {
      emit('finish', 'repair-unknown', '修复结果尚未确认，正在核对 Relay，未自动重复提交。')
    } else {
      emit('finish', 'refresh', response.data?.message || '修复未完成，正在刷新分组映射。')
    }
  }
}

onMounted(check)
onBeforeUnmount(() => controller.abort())
</script>

<template>
  <el-dialog
    :model-value="true" data-testid="tree-issue-dialog" append-to-body align-center width="min(94%, 48rem)"
    :title="reviewing ? '确认修复订阅' : '检查订阅差异'"
    :close-on-click-modal="false" :show-close="!submitting" :close-on-press-escape="!submitting"
    @close="!submitting && emit('close')"
  >
    <div class="space-y-3 text-sm text-slate-600">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <span class="break-words font-medium text-slate-800">{{ group?.name || mapping.department_name }} · {{ mapping.platform.toLowerCase() === 'openai' ? 'OpenAI' : mapping.platform }}</span>
        <span v-if="preview && hasSelectable" class="text-xs">已选 {{ chosen.length }} 项</span>
      </div>
      <p v-if="unavailable" role="alert" class="text-amber-800">方案状态已变化。请关闭后重新核对。</p>
      <p v-if="draftPending" role="alert" class="rounded-md bg-amber-50 px-3 py-2 text-amber-800">当前有未应用的改动。请先应用或撤销草稿，再修复订阅。</p>
      <ul v-if="!reviewing && advisories.length" class="max-h-32 space-y-1 overflow-auto rounded-md bg-amber-50 px-3 py-2 text-xs text-amber-900">
        <li v-for="line in advisories" :key="line">{{ line }}</li>
      </ul>
      <p v-if="notice && !reviewing" role="alert" class="rounded-md bg-amber-50 px-3 py-2 text-amber-800">{{ notice }}{{ hasSelectable ? '请根据最新清单重新选择。' : '' }}</p>
      <div v-if="checking" role="status" class="flex items-center gap-2 py-4">
        <el-icon class="is-loading"><Loading /></el-icon>正在核对 Relay 当前订阅…
      </div>
      <p v-else-if="error" role="alert" class="text-red-700">读取修复清单失败，未执行修复。{{ error }}</p>
      <template v-else-if="preview">
        <p v-if="reviewing">确认后将立即修改 Relay，仅处理下列订阅和 API Key。未选项目保持不变。</p>
        <p v-else-if="hasSelectable">按方案中保存的分组修复。请勾选需要处理的项目，最后确认时才会写入 Relay。</p>
        <p v-else-if="items.length" role="status">以下成员需要先核对，当前无法直接修复。</p>
        <p v-else-if="!advisories.length && !preview.warnings?.length" role="status">重新核对后，当前没有需要修复的订阅差异。</p>
        <div class="max-h-[48vh] space-y-2 overflow-auto">
          <ul v-if="!reviewing && preview.warnings?.length" class="space-y-1 rounded-md bg-amber-50 px-3 py-2 text-xs text-amber-900">
            <li v-if="group" class="font-medium">所属方案的其他提示</li>
            <li v-for="(warning, index) in preview.warnings" :key="index">{{ warning }}</li>
          </ul>
          <RelayMappingRepairItems
            v-if="visible.length" v-model:selected="selected" :items="visible"
            :validity-days="preview.validity_days" :selectable="!reviewing && hasSelectable" :disabled="draftPending || unavailable"
          />
        </div>
      </template>
    </div>
    <template #footer>
      <el-button :disabled="submitting" @click="reviewing ? reviewing = false : emit('close')">{{ reviewing ? '返回选择' : preview && !hasSelectable ? '关闭' : '取消' }}</el-button>
      <el-button v-if="error" type="primary" @click="check">重新检查</el-button>
      <el-button v-else-if="reviewing" type="primary" :disabled="!canReview" :loading="submitting" @click="$event.detail < 2 && confirm()">
        <span aria-live="polite">{{ submitting ? '正在修复，等待结果…' : '确认修复' }}</span>
      </el-button>
      <el-button v-else-if="hasSelectable" type="primary" :disabled="!canReview" @click="reviewing = true">开始修复</el-button>
    </template>
  </el-dialog>
</template>
