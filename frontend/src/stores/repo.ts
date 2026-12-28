import { defineStore } from 'pinia'
import { ref } from 'vue'
import { registerSessionResourceReset } from '@/stores/sessionResources'
import { listRepos, getRepoInventory, createRepo as apiCreateRepo, deleteRepo as apiDeleteRepo } from '@/api/repo'
import type { RepoConfig, RepoInventoryProviderSummary, RepoListParams, RepoListSelection } from '@/types'

export const useRepoStore = defineStore('repo', () => {
  const repos = ref<RepoConfig[]>([])
  const currentRepo = ref<RepoConfig | null>(null)
  const loading = ref(false)
  const loaded = ref(false)
  const inventoryLoading = ref(false)
  const inventoryLoaded = ref(false)
  const error = ref<string | null>(null)
  const inventoryError = ref<string | null>(null)
  const total = ref(0)
  const page = ref(1)
  const pageSize = ref(20)
  const inventory = ref<RepoInventoryProviderSummary[]>([])
  const selection = ref<RepoListSelection | null>(null)
  let listRequestGeneration = 0
  let inventoryRequestGeneration = 0

  registerSessionResourceReset('repo', () => {
    listRequestGeneration++
    inventoryRequestGeneration++
    repos.value = []
    inventory.value = []
    currentRepo.value = null
    selection.value = null
    total.value = 0
    page.value = 1
    pageSize.value = 20
    error.value = inventoryError.value = null
    loading.value = loaded.value = inventoryLoading.value = inventoryLoaded.value = false
  })

  async function fetchRepos(params: RepoListParams = {}) {
    const requestGeneration = ++listRequestGeneration
    loading.value = true
    error.value = null
    const requestParams = {
      ...params,
      page: params.page ?? 1,
      pageSize: params.pageSize ?? 20,
    }
    try {
      const res = await listRepos(requestParams)
      if (requestGeneration !== listRequestGeneration) return false
      const data = res.data.data
      repos.value = data?.items ?? []
      total.value = data?.total ?? repos.value.length
      page.value = data?.page ?? requestParams.page
      pageSize.value = data?.page_size ?? requestParams.pageSize
      selection.value = data?.selection ?? null
      return true
    } catch (e: any) {
      if (requestGeneration !== listRequestGeneration) return false
      error.value = e.response?.data?.message || 'Failed to fetch repos'
      return false
    } finally {
      if (requestGeneration === listRequestGeneration) {
        loading.value = false
        loaded.value = true
      }
    }
  }

  async function fetchInventory() {
    const generation = ++inventoryRequestGeneration
    inventoryLoading.value = true
    inventoryError.value = null
    try {
      const res = await getRepoInventory()
      if (generation !== inventoryRequestGeneration) return
      inventory.value = res.data.data ?? []
    } catch (e: any) {
      if (generation !== inventoryRequestGeneration) return
      inventoryError.value = e.response?.data?.message || 'Failed to fetch repo inventory'
    } finally {
      if (generation === inventoryRequestGeneration) {
        inventoryLoading.value = false
        inventoryLoaded.value = true
      }
    }
  }

  async function createRepo(data: Partial<RepoConfig>) {
    const generation = listRequestGeneration
    const res = await apiCreateRepo(data)
    if (generation === listRequestGeneration && res.data.data) {
      repos.value.push(res.data.data)
    }
  }

  async function deleteRepo(id: number) {
    const generation = listRequestGeneration
    await apiDeleteRepo(id)
    if (generation !== listRequestGeneration) return
    repos.value = repos.value.filter((r) => r.id !== id)
    total.value = Math.max(0, total.value - 1)
  }

  return {
    repos,
    currentRepo,
    loading,
    loaded,
    inventoryLoading,
    inventoryLoaded,
    error,
    inventoryError,
    total,
    page,
    pageSize,
    inventory,
    selection,
    fetchRepos,
    fetchInventory,
    createRepo,
    deleteRepo,
  }
})
