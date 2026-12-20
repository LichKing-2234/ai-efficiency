<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'
import { ArrowDown, ArrowUp } from '@element-plus/icons-vue'
import { listAdminUserDepartmentOptions } from '@/api/adminUsers'
import { useAdminDepartmentPickerWorkflow } from '@/composables/useAdminUsersWorkflow'
import { useI18n } from '@/i18n'
import type { AdminDepartmentOption } from '@/types'

const props = withDefaults(defineProps<{
  modelValue: string
  labelledBy?: string
  allowAll?: boolean
  disabled?: boolean
  showExternalId?: boolean
  placeholder?: string
  validateOptions?: (isCurrent: () => boolean) => Promise<boolean>
}>(), {
  allowAll: true,
})

const emit = defineEmits<{
  'update:modelValue': [value: string]
  change: [value: string]
  select: [option: AdminDepartmentOption | null]
}>()

const { t } = useI18n()
const pickerID = useId()
const listboxID = `${pickerID}-listbox`
const valueID = `${pickerID}-value`
const allOptionID = `${pickerID}-option-all`
const root = ref<HTMLElement | null>(null)
const trigger = ref<{ ref?: HTMLButtonElement } | null>(null)
const searchInput = ref<{ input?: HTMLInputElement } | null>(null)
const activeOptionIndex = ref(0)
const workflow = useAdminDepartmentPickerWorkflow({
  getModelValue: () => props.modelValue,
  validateOptions: props.validateOptions,
  loadOptions: async (params) => (await listAdminUserDepartmentOptions(params)).data.data ?? {
    items: [],
    selected: null,
    total: 0,
    page: params.page ?? 1,
    page_size: params.page_size ?? 20,
  },
  optionLoadError: (requestError) => {
    const error = requestError as { response?: { data?: { message?: string } }; message?: string }
    return error.response?.data?.message || error.message || t('adminUsers.departmentsLoadFailed')
  },
})
const {
  open,
  loading,
  error,
  searchQuery,
  items,
  selectedOption,
  page,
  pageSize,
  total,
  showPagination,
} = workflow

const selectedLabel = computed(() => {
  if (!props.modelValue) return props.placeholder || t(props.allowAll ? 'adminUsers.allDepartments' : 'adminUsers.department')
  const option = selectedOption.value
  if (option?.external_id !== props.modelValue) return props.modelValue
  return option.display_path || option.name || props.modelValue
})
const optionOffset = computed(() => props.allowAll ? 1 : 0)
const triggerLabelledBy = computed(() => {
  const externalLabel = props.labelledBy?.trim()
  return externalLabel ? `${externalLabel} ${valueID}` : valueID
})
const activeOptionID = computed(() => {
  if (props.allowAll && activeOptionIndex.value === 0) return allOptionID
  return items.value[activeOptionIndex.value - optionOffset.value]
    ? optionID(activeOptionIndex.value)
    : undefined
})

function optionID(index: number) {
  return `${pickerID}-option-${index}`
}

function resetActiveOption() {
  const selectedIndex = items.value.findIndex((item) => item.external_id === props.modelValue)
  activeOptionIndex.value = selectedIndex >= 0 ? selectedIndex + optionOffset.value : 0
}

async function toggleOpen() {
  if (open.value) {
    close()
    return
  }
  void workflow.openPicker()
  await nextTick()
  searchInput.value?.input?.focus()
}

function close(restoreTriggerFocus = false) {
  if (!workflow.closePicker()) {
    if (restoreTriggerFocus) trigger.value?.ref?.focus()
    return
  }
  activeOptionIndex.value = 0
  if (restoreTriggerFocus) void nextTick(() => trigger.value?.ref?.focus())
}

function choose(value: string, option: AdminDepartmentOption | null, restoreTriggerFocus = false) {
  workflow.chooseOption(option)
  emit('update:modelValue', value)
  emit('change', value)
  emit('select', option)
  activeOptionIndex.value = 0
  if (restoreTriggerFocus) void nextTick(() => trigger.value?.ref?.focus())
}

function scheduleSearch(value: string) {
  activeOptionIndex.value = 0
  workflow.setSearchQuery(value)
}

function changePage(page: number) {
  // Disabling the focused pager button would otherwise dismiss the menu.
  searchInput.value?.input?.focus({ preventScroll: true })
  void workflow.changePage(page)
}

function handleDocumentPointerDown(event: Event) {
  if (root.value && event.target instanceof Node && !root.value.contains(event.target)) close()
}

function handleFocusOut(event: FocusEvent) {
  if (!root.value) return
  if (event.relatedTarget instanceof Node && root.value.contains(event.relatedTarget)) return
  close()
}

function moveActiveOption(nextIndex: number) {
  const maxIndex = Math.max(0, items.value.length - 1 + optionOffset.value)
  activeOptionIndex.value = Math.max(0, Math.min(nextIndex, maxIndex))
  if (activeOptionID.value) document.getElementById(activeOptionID.value)?.scrollIntoView?.({ block: 'nearest' })
}

function activateActiveOption() {
  if (loading.value) return
  if (props.allowAll && activeOptionIndex.value === 0) {
    choose('', null, true)
    return
  }
  const option = items.value[activeOptionIndex.value - optionOffset.value]
  if (option) choose(option.external_id, option, true)
}

function handleSearchKeydown(event: Event | KeyboardEvent) {
  const keyboardEvent = event as KeyboardEvent
  if (keyboardEvent.key === 'ArrowDown') {
    keyboardEvent.preventDefault()
    moveActiveOption(activeOptionIndex.value + 1)
  } else if (keyboardEvent.key === 'ArrowUp') {
    keyboardEvent.preventDefault()
    moveActiveOption(activeOptionIndex.value - 1)
  } else if (keyboardEvent.key === 'Home') {
    keyboardEvent.preventDefault()
    moveActiveOption(0)
  } else if (keyboardEvent.key === 'End') {
    keyboardEvent.preventDefault()
    moveActiveOption(items.value.length - 1 + optionOffset.value)
  } else if (keyboardEvent.key === 'Enter') {
    keyboardEvent.preventDefault()
    activateActiveOption()
  } else if (keyboardEvent.key === 'Escape') {
    keyboardEvent.preventDefault()
    keyboardEvent.stopPropagation()
    close(true)
  }
}

watch(
  () => props.modelValue,
  (value) => { void workflow.changeModelValue(value) },
)
watch(items, resetActiveOption)
watch(() => props.disabled, disabled => {
  if (disabled && props.validateOptions) workflow.closePicker({ cancelSelection: true })
})

onMounted(() => {
  document.addEventListener('pointerdown', handleDocumentPointerDown)
  if (props.modelValue.trim()) void workflow.resolveSelection(props.modelValue)
})

onBeforeUnmount(() => {
  workflow.dispose()
  document.removeEventListener('pointerdown', handleDocumentPointerDown)
})
</script>

<template>
  <div ref="root" data-testid="admin-department-picker" class="relative mt-1 min-w-0 w-full" @focusout="handleFocusOut">
    <ElButton
      ref="trigger"
      data-testid="admin-department-picker-trigger"
      class="!ml-0 h-[38px] w-full text-left [&>span]:min-w-0 [&>span]:w-full"
      :disabled="disabled"
      :aria-expanded="open"
      :aria-labelledby="triggerLabelledBy"
      aria-haspopup="listbox"
      :aria-controls="listboxID"
      @click="toggleOpen"
      @keydown.esc.stop.prevent="close(true)"
    >
      <span data-testid="admin-department-picker-trigger-content" class="flex min-w-0 w-full items-center justify-between gap-2">
        <span :id="valueID" data-testid="admin-department-picker-trigger-label" class="min-w-0 truncate" :title="selectedLabel">{{ selectedLabel }}</span>
        <ElIcon class="shrink-0" aria-hidden="true"><ArrowUp v-if="open" /><ArrowDown v-else /></ElIcon>
      </span>
    </ElButton>

    <div
      v-if="open"
      data-testid="admin-department-picker-menu"
      class="absolute left-0 z-30 mt-1 w-full min-w-[16rem] overflow-hidden rounded-md border border-gray-200 bg-white shadow-lg"
      @keydown.esc.stop.prevent="close(true)"
    >
      <div class="border-b border-gray-100 p-2">
        <ElInput
          ref="searchInput"
          v-model="searchQuery"
          data-testid="admin-department-picker-search"
          type="search"
          role="combobox"
          aria-autocomplete="list"
          aria-expanded="true"
          :aria-controls="listboxID"
          :aria-activedescendant="activeOptionID"
          class="w-full"
          :placeholder="t('adminUsers.search')"
          @input="scheduleSearch"
          @keydown="handleSearchKeydown"
        />
      </div>

      <div :id="listboxID" class="max-h-64 overflow-y-auto py-1" role="listbox" :aria-label="t('adminUsers.department')">
        <ElButton
          v-if="allowAll"
          :id="allOptionID"
          text
          data-testid="admin-department-picker-all"
          class="!ml-0 !flex w-full !justify-start px-3 py-2 text-left"
          :class="!modelValue || activeOptionIndex === 0 ? 'bg-gray-50 font-medium text-gray-900' : 'text-gray-700'"
          role="option"
          tabindex="-1"
          :aria-selected="!modelValue"
          @mouseenter="activeOptionIndex = 0"
          @click="choose('', null)"
        >
          {{ t('adminUsers.allDepartments') }}
        </ElButton>
        <p v-if="loading" class="px-3 py-3 text-sm text-gray-500">{{ t('adminUsers.loading') }}</p>
        <ElButton
          v-for="(option, index) in items"
          :key="option.external_id"
          :id="optionID(index + optionOffset)"
          text
          :data-testid="`admin-department-picker-option-${option.external_id}`"
          class="!ml-0 !flex w-full !justify-start px-3 py-2 text-left [&>span]:min-w-0"
          :class="[
            modelValue === option.external_id || activeOptionIndex === index + optionOffset ? 'bg-gray-50 font-medium text-gray-900' : 'text-gray-700',
            { '!h-auto': showExternalId },
          ]"
          :disabled="loading"
          role="option"
          tabindex="-1"
          :aria-selected="modelValue === option.external_id"
          @mouseenter="activeOptionIndex = index + optionOffset"
          @click="choose(option.external_id, option)"
        >
          <span class="block min-w-0 text-left">
            <span class="block truncate" :title="option.display_path || option.name">{{ option.display_path || option.name }}</span>
            <span v-if="showExternalId" class="block truncate text-xs text-slate-500">{{ option.external_id }}</span>
          </span>
        </ElButton>
        <p
          v-if="!loading && !error && items.length === 0"
          data-testid="admin-department-picker-empty"
          class="px-3 py-3 text-sm text-gray-400"
        >
          {{ t('adminUsers.noDepartments') }}
        </p>
        <div v-if="error" data-testid="admin-department-picker-error" class="px-3 py-3">
          <ElAlert :title="error" type="error" :closable="false" show-icon />
        </div>
      </div>

      <div
        v-if="showPagination"
        class="flex justify-end border-t border-gray-100 px-2 py-2"
        @pointerdown.capture.prevent
      >
        <ElPagination
          data-testid="admin-department-picker-pagination"
          size="small"
          background
          layout="prev, slot, next"
          :pager-count="5"
          :current-page="page"
          :page-size="pageSize"
          :total="total"
          :disabled="loading"
          @mousedown.prevent
          @current-change="changePage"
        >
          <span class="px-1 text-xs text-gray-500">
            {{ t('pagination.pageOf', { page, pages: Math.max(1, Math.ceil(total / pageSize)) }) }}
          </span>
        </ElPagination>
      </div>
    </div>
  </div>
</template>
