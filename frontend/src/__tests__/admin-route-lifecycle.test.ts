import { describe, it, expect, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import DirectoryOffboardingView from '@/views/admin/DirectoryOffboardingView.vue'
import RepoListView from '@/views/repos/RepoListView.vue'
import RepoDetailView from '@/views/repos/RepoDetailView.vue'
import { useAuthStore } from '@/stores/auth'

const api = vi.hoisted(() => ({
  candidates: vi.fn(), whitelist: vi.fn(), disabled: vi.fn(), listRepos: vi.fn(), getRepo: vi.fn(),
}))
vi.mock('@/api/directory', () => ({
  listDirectoryOffboardingCandidates: api.candidates,
  listDirectoryOffboardingWhitelist: api.whitelist,
  listDirectoryDisabledOffboarding: api.disabled,
}))
vi.mock('@/api/repo', () => ({
  getRepo: api.getRepo,
  listRepos: api.listRepos,
  getRepoInventory: vi.fn().mockResolvedValue({ data: { data: [] } }),
}))

const nextPage = '/usage/quota-reset?queue=approvals&request_id=2'

describe('Administrator navigation with a delayed response', () => {
  it.each([
    ['/admin/directory/offboarding?q=alice', api.candidates],
    ['/admin/directory/offboarding?tab=whitelist&page=2', api.whitelist],
    ['/admin/directory/offboarding?tab=disabled&page=2', api.disabled],
    ['/repos?scope=alpha', api.listRepos],
    ['/repos/9', api.getRepo],
  ] as const)('keeps the approval link after leaving %s', async (path, request) => {
    let finish!: () => void
    const response = new Promise<unknown>((resolve, reject) => {
      finish = () => request === api.getRepo
        ? reject(new Error('Repository unavailable'))
        : resolve({ data: { data: { items: [], total: 0, page: 1, page_size: 20 } } })
    })
    request.mockReturnValueOnce(response)
    const pinia = createPinia()
    useAuthStore(pinia).user = { id: 99, username: 'admin', email: 'admin@example.com', role: 'admin', auth_source: 'ldap' }
    const router = createRouter({ history: createMemoryHistory(), routes: [
      { path: '/admin/directory/offboarding', component: DirectoryOffboardingView },
      { path: '/repos', component: RepoListView },
      { path: '/repos/:id', component: RepoDetailView },
      { path: '/usage/quota-reset', component: { template: '<main>Approvals</main>' } },
    ] })
    await router.push(path)
    const wrapper = mount(RouterView, {
      global: { plugins: [pinia, router], stubs: { AppLayout: { template: '<main><slot /></main>' } } },
    })
    await flushPromises()
    expect(request).toHaveBeenCalledOnce()
    await router.push(nextPage)
    await flushPromises()
    expect(wrapper.text()).toBe('Approvals')
    finish()
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe(nextPage)
    wrapper.unmount()
  })
})
