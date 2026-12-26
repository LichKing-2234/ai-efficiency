<script lang="ts">
export interface TreeSearchMember {
  id: number
  name: string
  email: string
  missingProfile?: { provider_id: number; platform: string }
  locations: { key: string; label: string }[]
}
</script>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { searchRelayPlanningUsers } from '@/api/relayPlanning'

const props = defineProps<{ members: Map<number, TreeSearchMember> }>()
const emit = defineEmits<{
  locate: [member: TreeSearchMember | null, key?: string]
  profile: [id: number, username: string, email: string]
}>()

const input = ref<HTMLInputElement>()
const query = ref('')
const open = ref(false)
const index = ref(0)
const pickedID = ref<number>()
const current = ref('')
const picked = computed(() => props.members.get(pickedID.value ?? 0))
const needle = computed(() => query.value.trim().toLowerCase())
const results = computed(() => {
  if (!needle.value || !open.value) return []
  return Array.from(props.members.values()).filter(member =>
    [member.name, member.email, `#${member.id}`].some(value => value.toLowerCase().includes(needle.value)),
  )
})

// Summaries normally contain all member labels. A partial summary can omit
// names. Look up only those identities, never importing outside assignments.
const lookupMessage = ref('')
watch([needle, open], ([q, visible], _, onCleanup) => {
  lookupMessage.value = ''
  if (!visible || !q || /^#?\d+$/.test(q)) return
  const scopes = new Map<string, NonNullable<TreeSearchMember['missingProfile']>>()
  for (const { missingProfile: scope } of props.members.values()) {
    if (scope) scopes.set(`${scope.provider_id}:${scope.platform}`, scope)
  }
  if (!scopes.size) return

  let cancelled = false
  lookupMessage.value = '正在查找缺少姓名的成员…'
  const timer = setTimeout(async () => {
    let partial = false
    for (const scope of scopes.values()) {
      if (cancelled) return
      try {
        const { data } = await searchRelayPlanningUsers({ ...scope, q, page: 1, page_size: 20 })
        if (cancelled) return
        const page = data.data
        if (!page || page.total > page.items.length) partial = true
        for (const item of page?.items ?? []) {
          const missing = props.members.get(item.user_id)?.missingProfile
          if (missing?.provider_id === scope.provider_id && missing.platform === scope.platform) {
            emit('profile', item.user_id, item.username, item.email)
          }
        }
      } catch {
        partial = true
      }
    }
    if (!cancelled) lookupMessage.value = partial ? '部分成员姓名未能核对，可尝试输入完整姓名或用户 ID。' : ''
  }, 250)
  onCleanup(() => {
    clearTimeout(timer)
    cancelled = true
  })
})

function select(member: TreeSearchMember, location = member.locations[0]) {
  if (!location) return
  pickedID.value = member.id
  current.value = location.key
  query.value = member.name
  open.value = false
  emit('locate', member, location.key)
}

// Selecting from the shared roster must update both the search box and
// the highlighted tree locations, just like selecting a search result.
function locateInMapping(id: number, mappingID: number) {
  const member = props.members.get(id)
  if (member) select(member, member.locations.find(location => location.key.startsWith(mappingID + ':')))
}
defineExpose({ locateInMapping })

function edit() {
  if (pickedID.value !== undefined) emit('locate', null)
  pickedID.value = undefined
  index.value = 0
  open.value = true
}

function clear() {
  query.value = ''
  edit()
  input.value?.focus()
}

function navigate(event: KeyboardEvent) {
  if (event.isComposing) return
  if (event.key === 'Escape') {
    open.value = false
    return
  }
  if (event.key === 'Enter') {
    const match = results.value[index.value]
    if (match) {
      event.preventDefault()
      select(match)
    }
    return
  }
  if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
  event.preventDefault()
  const wasOpen = open.value
  open.value = true
  const count = results.value.length
  if (!wasOpen) index.value = event.key === 'ArrowDown' ? -1 : 0
  if (count) index.value = (index.value + (event.key === 'ArrowDown' ? 1 : -1) + count) % count
}

watch(results, matches => {
  if (!matches[index.value]) index.value = 0
})

watch(index, () => {
  if (open.value) document.getElementById(`tree-member-option-${index.value}`)?.scrollIntoView?.({ block: 'nearest' })
}, { flush: 'post' })
</script>

<template>
  <div class="space-y-1.5">
    <label for="tree-member-query" class="block text-xs font-medium text-slate-700">搜索成员</label>
    <div class="relative">
      <input
        id="tree-member-query" ref="input" v-model="query" type="text" role="combobox"
        class="w-full rounded-md border border-slate-300 bg-white py-2 pl-3 pr-8 text-sm outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-100"
        data-testid="tree-member-search" placeholder="姓名、邮箱或用户 ID" autocomplete="off" aria-autocomplete="list"
        :aria-expanded="open && !!needle" aria-controls="tree-member-results"
        :aria-activedescendant="results[index] ? `tree-member-option-${index}` : undefined"
        @input="edit" @focus="open = true" @click="open = true" @blur="open = false" @keydown.stop="navigate"
      >
      <button v-if="query" type="button" class="absolute inset-y-0 right-0 w-8 text-slate-400 hover:text-slate-700"
        aria-label="清空成员搜索" data-testid="tree-search-clear" @click="clear">×</button>
    </div>
    <div v-if="open && needle" class="rounded-md border border-slate-200 bg-white shadow-sm">
      <div id="tree-member-results" role="listbox" aria-label="成员搜索结果" class="max-h-52 overflow-y-auto">
        <button v-for="(member, i) in results" :id="`tree-member-option-${i}`" :key="member.id"
          type="button" role="option" tabindex="-1" :aria-selected="i === index"
          :data-testid="`tree-search-option-${member.id}`" class="block w-full px-3 py-2 text-left hover:bg-blue-50"
          :class="{ 'bg-blue-50': i === index }" @mousedown.prevent @click="select(member)">
          <span class="flex items-center gap-2 text-xs font-medium text-slate-800">
            <span class="min-w-0 truncate">{{ member.name }}</span>
            <span class="ml-auto shrink-0 text-slate-500">{{ member.locations.length }} 处</span>
          </span>
          <span class="block truncate text-[11px] text-slate-500">#{{ member.id }} {{ member.email }}</span>
        </button>
      </div>
      <p v-if="lookupMessage" role="status" class="p-2 text-xs text-slate-500">{{ lookupMessage }}</p>
      <p v-else-if="!results.length" role="status" class="p-2 text-xs text-slate-500">分组树中没有匹配成员</p>
    </div>
    <div v-if="picked && !open" class="space-y-1">
      <div v-if="picked.locations.length > 1" class="text-xs text-slate-500">已展开 {{ picked.locations.length }} 处，点击定位</div>
      <button v-for="location in picked.locations" :key="location.key" type="button"
        :data-testid="`tree-search-location-${location.key}`" :title="location.label"
        class="block w-full truncate rounded px-2 py-1 text-left text-xs hover:bg-blue-50"
        :class="location.key === current ? 'bg-blue-50 text-blue-700' : 'text-slate-600'"
        @click="select(picked, location)">{{ location.label }}</button>
    </div>
  </div>
</template>
