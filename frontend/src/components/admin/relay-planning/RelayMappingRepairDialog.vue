<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { Loading } from '@element-plus/icons-vue'
import { captureSessionOwner } from '@/auth/browserSession'
import { isNetworkInterruption } from '@/api/client'
import AdminDepartmentPicker from '@/components/admin/AdminDepartmentPicker.vue'
import RelayDepartmentOwnershipPlan from './RelayDepartmentOwnershipPlan.vue'
import RelayMappingRepairItems from './RelayMappingRepairItems.vue'
import {
  executeRelayMappingRepair,
  previewRelayMappingRepair,
  canSelectRelayRepair,
  previewRelayDepartmentOwnership,
  saveRelayDepartmentOwnership,
  type RelayDepartmentOwnershipReview,
  type RelayOwnershipDepartment,
  type RelayMappingRepairPreview,
  type RelayPlanningMapping,
} from '@/api/relayPlanning'

const props = defineProps<{ mapping: RelayPlanningMapping; group?: { id: number; name: string }; draftPending: boolean; unavailable?: boolean; advisories: string[]; departmentIssue?: boolean }>()
const emit = defineEmits<{
  close: []
  finish: [result: 'applied' | 'refresh' | 'repair-unknown', message: string]
  ownershipChanged: [departmentID: string, saved?: RelayPlanningMapping]
}>()
const controller = new AbortController()
const ownsSession = captureSessionOwner()
const preview = shallowRef<RelayMappingRepairPreview | null>(null)
const selected = ref<string[]>([])
const activeRepairCheck = shallowRef<AbortController | null>(null)
const checking = computed(() => activeRepairCheck.value !== null)
const reviewing = ref(false)
const submitting = ref(false)
const error = ref('')
const notice = ref('')
const checkingDepartment = ref(false)
const savingOwnership = ref(false)
const ownership = shallowRef<RelayDepartmentOwnershipReview | null>(null)
const department = shallowRef<RelayOwnershipDepartment | null>(null)
const ownershipOpen = ref(false)
const targetID = ref('')
const ownershipError = ref('')
const ownershipNotice = ref('')
const uncertainTargetID = ref('')
const locked = computed(() => props.draftPending || props.unavailable)
const canSaveOwnership = computed(() => !!ownership.value?.fingerprint && !ownership.value.blocker
  && ownership.value.target?.id === targetID.value && !locked.value && !checkingDepartment.value && !savingOwnership.value)
const blockerMessages = {
  directory_unknown: '暂时无法确认当前目录，请稍后重新检查。',
  source_available: '原部门 ID 已恢复。请重新检查订阅差异。',
  target_missing: '所选部门 ID 当前不可用，请重新选择。',
  target_conflict: '目标部门已有同一 Relay 服务商的方案。请核对现有方案及影响后另行处理。',
  source_busy: '当前方案有未完成的操作或状态已变化，请刷新后核对。',
  shared_members: '当前方案有多方案成员，请先核对受影响的其他方案。',
}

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
const canReview = computed(() => !props.unavailable && !props.draftPending && !checking.value
  && !submitting.value && !uncertainTargetID.value && chosen.value.length > 0)

function cancelRepairCheck() {
  const pending = activeRepairCheck.value
  activeRepairCheck.value = null
  pending?.abort()
}

async function check(afterOwnershipSave = false) {
  if (controller.signal.aborted || !ownsSession() || submitting.value || checking.value
    || (savingOwnership.value && !afterOwnershipSave)) return
  const request = new AbortController()
  const mappingID = props.mapping.id
  activeRepairCheck.value = request
  const isCurrent = () => activeRepairCheck.value === request && !request.signal.aborted
    && ownsSession() && props.mapping.id === mappingID
  preview.value = null
  selected.value = []
  reviewing.value = false
  error.value = ''
  try {
    const data = (await previewRelayMappingRepair(mappingID, request.signal)).data.data
    if (!isCurrent()) return
    if (!data || data.mapping_id !== mappingID || !data.relationship_fingerprint || !Array.isArray(data.items)) {
      throw new Error('未能读取完整的修复清单，请重新检查。')
    }
    preview.value = data
  } catch (err) {
    if (!isCurrent()) return
    const failure = err as { response?: { data?: { message?: string; details?: { error_code?: string } } }; message?: string }
    if (!props.draftPending && failure.response?.data?.details?.error_code === 'active_operation') {
      if (ownershipNotice.value) {
        error.value = '此方案已有未完成的操作，暂时无法检查订阅。请在操作结束后重新检查。'
      } else {
        emit('finish', 'refresh', '此方案已有未完成的操作，正在刷新处理进度。')
      }
      return
    }
    error.value = isNetworkInterruption(err) ? '连接中断，请在网络恢复后重新检查。'
      : failure.response?.data?.message || failure.message || '读取 Relay 失败，请重新检查。'
  } finally {
    if (activeRepairCheck.value === request) activeRepairCheck.value = null
  }
}

async function checkDepartment(destination = '', refreshSubscriptions = true) {
  if (!ownsSession() || checkingDepartment.value || savingOwnership.value) return
  checkingDepartment.value = true
  ownership.value = null
  ownershipError.value = ''
  if (!destination) {
    department.value = null
    ownershipOpen.value = false
    targetID.value = ''
  }
  try {
    const data = (await previewRelayDepartmentOwnership(props.mapping.id, destination, controller.signal)).data.data
    if (controller.signal.aborted || !ownsSession()) return
    const review = data?.department_ownership
    if (data?.mapping_id !== props.mapping.id || !review?.source) {
      ownershipError.value = '部门检查未返回完整结果，请重新检查。'
      return
    }
    department.value = review.source
    if (destination && review.target?.id === destination) ownership.value = review
    const reconciling = !destination && !!uncertainTargetID.value
    if (reconciling) {
      const confirmed = review.source.id === uncertainTargetID.value
      uncertainTargetID.value = ''
      ownershipNotice.value = confirmed
        ? `已读回当前归属 #${review.source.id}。`
        : `当前保存的归属为 #${review.source.id}，请核对后重新预览。`
      emit('ownershipChanged', review.source.id)
    }
    if (review.source.status === 'available') {
      ownershipOpen.value = false
      if (!reconciling && props.departmentIssue) emit('ownershipChanged', review.source.id)
      if (refreshSubscriptions) await check()
    } else if (review.blocker && !ownership.value) {
      ownershipError.value = blockerMessages[review.blocker]
    }
  } catch {
    if (!controller.signal.aborted && ownsSession()) ownershipError.value = '读取部门或方案失败，请重新检查。'
  } finally {
    checkingDepartment.value = false
  }
}

function chooseDepartment(id: string) {
  targetID.value = id
  ownership.value = null
  ownershipError.value = ''
}

async function saveOwnership() {
  const review = ownership.value
  if (!ownsSession() || !canSaveOwnership.value || !review?.target || !review.fingerprint) return
  savingOwnership.value = true
  cancelRepairCheck()
  preview.value = null
  selected.value = []
  reviewing.value = false
  error.value = ''
  ownershipError.value = ''
  const destination = review.target
  ownership.value = null
  try {
    const saved = (await saveRelayDepartmentOwnership(props.mapping.id, destination.id, review.fingerprint)).data.data?.mapping
    if (controller.signal.aborted || !ownsSession()) return
    if (saved?.id !== props.mapping.id || saved.department_id !== destination.id) {
      uncertainTargetID.value = destination.id
      ownershipError.value = '归属保存结果待核对，请重新检查部门。'
      return
    }
    department.value = destination
    ownershipOpen.value = false
    ownershipNotice.value = `归属已保存到 ${destination.path || destination.name}（#${destination.id}）。`
    emit('ownershipChanged', destination.id, saved)
    await check(true)
  } catch (err) {
    if (controller.signal.aborted || !ownsSession()) return
    const { response } = err as { response?: { status: number } }
    if (response?.status === 409) {
      ownershipError.value = '部门、方案或 Relay 关系已变化，归属未保存。请重新预览。'
    } else if (response?.status === 401 || response?.status === 403) {
      ownershipError.value = '当前会话没有保存归属的权限，请重新检查登录状态。'
    } else {
      uncertainTargetID.value = destination.id
      ownershipError.value = '归属保存结果待核对，请重新检查部门。'
    }
  } finally {
    savingOwnership.value = false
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

onMounted(() => {
  void check()
  if (props.departmentIssue) void checkDepartment('', false)
})
onBeforeUnmount(() => {
  controller.abort()
  cancelRepairCheck()
})
</script>

<template>
  <el-dialog
    :model-value="true" data-testid="tree-issue-dialog" append-to-body align-center width="min(94%, 48rem)"
    :title="ownershipOpen ? '更换所属部门' : reviewing ? '确认修复订阅' : '检查订阅差异'"
    :close-on-click-modal="false" :show-close="!submitting && !savingOwnership" :close-on-press-escape="!submitting && !savingOwnership"
    @close="!submitting && !savingOwnership && emit('close')"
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
      <p v-if="ownershipNotice" role="status" class="rounded-md bg-blue-50 px-3 py-2">{{ ownershipNotice }}</p>
      <div v-if="checkingDepartment && !checking" role="status" class="flex items-center gap-2 py-4">
        <el-icon class="is-loading"><Loading /></el-icon>正在重新核对部门与方案…
      </div>
      <p v-if="ownershipError" role="alert" class="text-red-700">{{ ownershipError }}</p>
      <p v-if="department?.status === 'missing'" class="text-amber-900">
        当前目录中没有原部门 {{ department.name }}（#{{ department.id }}）。原目录路径已不可用。
      </p>
      <div v-if="ownershipOpen" class="space-y-3">
        <AdminDepartmentPicker
          :model-value="targetID" :allow-all="false" show-external-id placeholder="选择接收部门"
          :disabled="locked || checkingDepartment || savingOwnership || !!uncertainTargetID"
          @change="chooseDepartment"
        />
        <template v-if="ownership?.target">
          <p>目标部门 {{ ownership.target.path || ownership.target.name }}（#{{ ownership.target.id }}）</p>
          <p v-if="ownership.blocker" role="alert" class="text-amber-900">{{ blockerMessages[ownership.blocker] }}</p>
          <div v-if="ownership.plan.id" class="max-h-[45vh] space-y-3 overflow-auto">
            <RelayDepartmentOwnershipPlan :plan="ownership.plan" :relay-unavailable="ownership.relay_unavailable" />
            <RelayDepartmentOwnershipPlan v-for="conflict in ownership.conflicts" :key="conflict.id" :plan="conflict" conflict :relay-unavailable="ownership.relay_unavailable" />
            <details v-if="ownership.candidate_count">
              <summary>新增目录候选 {{ ownership.candidate_count }} 人</summary>
              <p v-if="ownership.candidate_count > (ownership.candidates?.length ?? 0)">显示前 {{ ownership.candidates?.length }} 人。</p>
              <p>候选成员需另行确认分配。</p>
              <ul class="pl-4">
                <li v-for="member in ownership.candidates" :key="member.id">{{ member.name || '成员' }} #{{ member.id }}</li>
              </ul>
            </details>
          </div>
          <p>保存会更新方案所属部门。现有小组、成员分配、账号和 Relay 订阅继续沿用，后续订阅差异会单独检查。</p>
        </template>
      </div>
      <div v-else-if="checking" role="status" class="flex items-center gap-2 py-4">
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
      <el-button :disabled="submitting || savingOwnership" @click="reviewing ? reviewing = false : ownershipOpen ? ownershipOpen = false : emit('close')">{{ reviewing ? '返回选择' : ownershipOpen ? '返回订阅检查' : preview && !hasSelectable ? '关闭' : '取消' }}</el-button>
      <el-button v-if="(departmentIssue || uncertainTargetID) && !reviewing"
        :disabled="checkingDepartment || checking || savingOwnership || submitting"
        @click="checkDepartment()">重新检查部门</el-button>
      <el-button v-if="!ownershipOpen && !reviewing && department?.status === 'missing' && !uncertainTargetID" type="primary"
        :disabled="locked || checkingDepartment || savingOwnership" @click="ownershipOpen = true">更换所属部门</el-button>
      <template v-if="ownershipOpen">
        <el-button v-if="!ownership?.fingerprint" type="primary"
          :disabled="!targetID || locked || checkingDepartment || savingOwnership || !!uncertainTargetID"
          @click="checkDepartment(targetID)">预览归属变更</el-button>
        <el-button v-else type="primary" :disabled="!canSaveOwnership" @click="saveOwnership">确认保存归属</el-button>
      </template>
      <template v-else>
        <el-button v-if="error || (!preview && !checking)" type="primary" :disabled="savingOwnership || !!uncertainTargetID"
          @click="check()">{{ error && !ownershipNotice ? '重新检查' : '重新检查订阅差异' }}</el-button>
        <el-button v-else-if="reviewing" type="primary" :disabled="!canReview" :loading="submitting" @click="$event.detail < 2 && confirm()">
          <span aria-live="polite">{{ submitting ? '正在修复，等待结果…' : '确认修复' }}</span>
        </el-button>
        <el-button v-else-if="hasSelectable" type="primary" :disabled="!canReview" @click="reviewing = true">开始修复</el-button>
      </template>
    </template>
  </el-dialog>
</template>
