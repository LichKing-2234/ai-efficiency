<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ArrowLeft } from '@element-plus/icons-vue'
import AppLayout from '@/components/AppLayout.vue'
import AppPageHeader from '@/components/AppPageHeader.vue'
import RepositoryOperationsSection from '@/components/repos/RepositoryOperationsSection.vue'
import { getRepo } from '@/api/repo'
import { useI18n } from '@/i18n'
import type { RepoConfig } from '@/types'

const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const repo = ref<RepoConfig | null>(null)
const loading = ref(true)
const failed = ref(false)
const repoId = computed(() => {
  const value = Number(route.params.id)
  return Number.isInteger(value) && value > 0 ? value : null
})
let requestSequence = 0
onBeforeUnmount(() => { requestSequence++ })

function backToRepos() {
  const { provider, binding, scope, page, page_size } = route.query
  void router.push({ path: '/repos', query: { provider, binding, scope, page, page_size } })
}

async function loadRepository() {
  const sequence = ++requestSequence
  const id = repoId.value
  repo.value = null
  failed.value = false
  loading.value = true
  if (id == null) {
    loading.value = false
    backToRepos()
    return
  }
  try {
    const response = await getRepo(id)
    if (sequence !== requestSequence) return
    if (response.data.data?.id !== id) throw new Error('Unexpected repository')
    repo.value = response.data.data
  } catch {
    if (sequence !== requestSequence) return
    failed.value = true
  } finally {
    if (sequence === requestSequence) loading.value = false
  }
}

watch(repoId, () => void loadRepository(), { immediate: true })
</script>

<template>
  <AppLayout>
    <ElSkeleton v-if="loading" :rows="8" animated />
    <div v-else-if="failed && repoId" class="space-y-4">
      <ElButton type="primary" link :icon="ArrowLeft" @click="backToRepos">{{ t('repoDetail.backToRepos') }}</ElButton>
      <ElAlert type="error" :closable="false" show-icon :title="t('repoDetail.loadFailed', { id: repoId })">
        <ElButton link type="primary" @click="loadRepository">{{ t('pagination.retry') }}</ElButton>
      </ElAlert>
    </div>
    <div v-else-if="repo" class="space-y-5">
      <AppPageHeader :eyebrow="t('nav.adminSection')" :title="repo.name" :description="t('repoDetail.healthHelp')">
        <template #before><ElButton class="mb-2 !ml-0 !p-0" type="primary" link :icon="ArrowLeft" @click="backToRepos">{{ t('repoDetail.backToRepos') }}</ElButton></template>
        <template v-if="repo.clone_url" #after><p class="mt-0.5 break-all font-mono text-xs leading-5 text-slate-500">{{ repo.clone_url }}</p></template>
      </AppPageHeader>
      <RepositoryOperationsSection v-if="repoId" :repo-id="repoId" :repo="repo" @repo-updated="repo = $event" />
    </div>
  </AppLayout>
</template>
