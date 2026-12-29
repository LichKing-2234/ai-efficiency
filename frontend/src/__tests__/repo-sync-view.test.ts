import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, disposePinia } from 'pinia'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import client from '@/api/client'
import { clearBrowserSession, replaceBrowserSession } from '@/auth/browserSession'
import { setLocale } from '@/i18n'
import RepoDetailView from '@/views/repos/RepoDetailView.vue'

vi.mock('@/components/AppLayout.vue', () => ({ default: { template: '<main><slot /></main>' } }))

const originalAdapter = client.defaults.adapter
const latest = '/repos/9/pr-sync-job/latest'
const progress = '/pr-sync-jobs/44'
const start = '/repos/9/sync-prs'
const sync = '[data-testid="repo-sync-prs"]'
const cleanup: Array<() => void> = []
const job = {
  id: 44, repo_config_id: 9, phase: 'completed', status: 'completed',
  fetched_prs: 2, processed_prs: 2, total_prs: 2, created_prs: 1, changed_prs: 0, unchanged_prs: 1,
  usage_total_prs: 2, usage_failed_prs: 0, usage_refreshed_prs: 2, usage_skipped_prs: 0,
}

beforeEach(async () => {
  await setLocale('en-US')
  replaceBrowserSession({ accessToken: 'fixture-admin', refreshToken: null })
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
})

afterEach(() => {
  while (cleanup.length) cleanup.pop()!()
  vi.useRealTimers()
  clearBrowserSession()
  client.defaults.adapter = originalAdapter
})

async function openRepository(reply: (url: string) => unknown) {
  const calls: string[] = []
  client.defaults.adapter = async config => {
    const url = config.url!
    calls.push(config.method + ' ' + url)
    const data = url === '/repos/9'
      ? { id: 9, name: 'alpha', binding_state: 'bound', scm_provider_id: 3, status: 'active', webhook_id: '123' }
      : url === '/scm-providers' ? { items: [] } : await reply(url)
    return { config, status: 200, statusText: 'OK', headers: {}, data: { code: 0, data } }
  }
  const pinia = createPinia()
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/repos/:id', component: RepoDetailView },
    { path: '/repos', component: { template: '<main>Inventory</main>' } },
  ] })
  await router.push('/repos/9')
  const wrapper = mount(RouterView, { global: { plugins: [pinia, router] } })
  cleanup.push(() => disposePinia(pinia), () => wrapper.unmount())
  await flushPromises()
  expect(wrapper.get('h1').text()).toBe('alpha')
  expect(calls).toContain('get ' + latest)
  return { calls, wrapper, router }
}

it.each(['queued', 'running'])('stops polling after %s becomes abandoned and permits one manual restart', async status => {
  let restarted = false
  const { calls, wrapper } = await openRepository(url => {
    if (url === latest) return { ...job, status, phase: status === 'queued' ? 'queued' : 'fetching_prs' }
    if (url === start) {
      restarted = true
      return { job_id: 45, status: 'queued' }
    }
    if (url === '/pr-sync-jobs/45') return { ...job, id: 45 }
    return { ...job, status: 'abandoned', phase: 'failed' }
  })
  await vi.advanceTimersByTimeAsync(6000)
  await flushPromises()
  expect(calls.filter(call => call === 'get ' + progress)).toHaveLength(1)
  expect(restarted).toBe(false)
  expect(wrapper.get('[role="alert"]').text()).toContain('no progress')
  await setLocale('zh-CN')
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('未记录进度')
  await wrapper.get(sync).trigger('click')
  await flushPromises()
  expect(calls.filter(call => call.startsWith('post '))).toEqual(['post ' + start])
  expect(calls).toContain('get /pr-sync-jobs/45')
  expect(wrapper.text()).not.toContain('未记录进度')
})

it.each(['failed', 'cancelled', 'abandoned'])('displays a recovered %s job without starting or polling', async status => {
  const { calls, wrapper } = await openRepository(() => ({ ...job, status, phase: 'failed' }))
  await vi.advanceTimersByTimeAsync(4500)
  expect(calls).not.toContain('get ' + progress)
  expect(calls).not.toContain('post ' + start)
  expect(wrapper.find('[role="alert"]').exists()).toBe(true)
  expect(wrapper.get(sync).attributes('disabled')).toBeUndefined()
})

it('rechecks a failed initial lookup and stops watching when the repository closes', async () => {
  let unavailable = true
  const { calls, wrapper, router } = await openRepository(() => {
    if (unavailable) throw new Error('Offline')
    return { ...job, status: 'running' }
  })
  expect(wrapper.get(sync).attributes('disabled')).toBeDefined()
  unavailable = false
  await wrapper.get('[role="alert"] button').trigger('click')
  await flushPromises()
  expect(calls.filter(call => call === 'get ' + latest)).toHaveLength(2)
  expect(wrapper.get('[role="alert"]').text()).toContain('Syncing')
  await router.push('/repos')
  await vi.advanceTimersByTimeAsync(4500)
  expect(calls).not.toContain('get ' + progress)
  expect(calls).not.toContain('post ' + start)
})

it('does not poll the previous account after a browser session is replaced', async () => {
  const { calls } = await openRepository(() => ({ ...job, status: 'running' }))
  replaceBrowserSession({ accessToken: 'fixture-other', refreshToken: null })
  await vi.advanceTimersByTimeAsync(4500)
  expect(calls).not.toContain('get ' + progress)
  expect(calls).not.toContain('post ' + start)
})

it.each(['error', 'unknown', 'other repository', 'other job'])('rechecks a progress read after %s without replaying sync', async outcome => {
  let recovered = false
  const { calls, wrapper } = await openRepository(url => {
    if (url === latest) return null
    if (url === start) return { job_id: job.id }
    if (recovered) return job
    if (outcome === 'error') throw new Error('Offline')
    if (outcome === 'unknown') return { ...job, status: 'future' }
    return outcome === 'other repository' ? { ...job, repo_config_id: 10 } : { ...job, id: 45 }
  })
  await wrapper.get(sync).trigger('click')
  await flushPromises()
  await vi.advanceTimersByTimeAsync(4500)
  expect(calls.filter(call => call === 'get ' + progress)).toHaveLength(1)
  expect(wrapper.find('.el-alert--success').exists()).toBe(false)
  recovered = true
  await wrapper.get('[role="alert"] button').trigger('click')
  await flushPromises()
  expect(calls.filter(call => call === 'get ' + progress)).toHaveLength(2)
  expect(calls.filter(call => call.startsWith('post '))).toEqual(['post ' + start])
  expect(wrapper.text()).toContain('1 created')
})

it.each(['latest', 'poll'])('reports separate PR failures from %s including overlapping stages', async source => {
  const partial = { ...job, fetched_prs: 4, processed_prs: 4, total_prs: 4, created_prs: 3, unchanged_prs: 0,
    upsert_failed_prs: 1, label_failed_prs: 3, usage_failed_prs: 2, usage_refreshed_prs: 1, usage_total_prs: 3 }
  const { wrapper, calls } = await openRepository(url => {
    if (url === latest) return source === 'latest' ? partial : null
    return url === start ? { job_id: job.id } : partial
  })
  if (source === 'poll') await wrapper.get(sync).trigger('click')
  await flushPromises()
  const warning = wrapper.get('.el-alert--warning')
  expect(warning.text()).toContain('3 created')
  expect(warning.text()).toContain('PR updates failed 1')
  expect(warning.text()).toContain('Labeling failed 3')
  expect(warning.text()).toContain('Usage refresh failed 2')
  expect(warning.text()).not.toContain('6 PR')
  expect(wrapper.find('.el-alert--success').exists()).toBe(false)
  await setLocale('zh-CN')
  await flushPromises()
  expect(warning.text()).toContain('写入失败 1')
  expect(warning.text()).toContain('标记失败 3')
  expect(warning.text()).toContain('用量刷新失败 2')
  expect(calls.filter(call => call.startsWith('post '))).toHaveLength(source === 'latest' ? 0 : 1)
})

it.each([0, 1])('does not present omitted failure counts as zero in older responses (%s usage failures)', async usage => {
  const { wrapper } = await openRepository(url => url === latest ? null : url === start
    ? { job_id: job.id } : { ...job, usage_failed_prs: usage, usage_refreshed_prs: 2 - usage })
  await wrapper.get(sync).trigger('click')
  await flushPromises()
  const message = wrapper.get(usage ? '.el-alert--warning' : '.el-alert--info').text()
  expect(message).toContain('PR updates failed —')
  expect(message).toContain('Labeling failed —')
  expect(message).toContain('Usage refresh failed ' + usage)
  expect(wrapper.find('.el-alert--success').exists()).toBe(false)
})

it('keeps an explicit all-zero result distinct from a response without counts', async () => {
  const { wrapper } = await openRepository(url => url === latest ? null : url === start
    ? { job_id: job.id } : { ...job, upsert_failed_prs: 0, label_failed_prs: 0 })
  await wrapper.get(sync).trigger('click')
  await flushPromises()
  expect(wrapper.get('.el-alert--success').text()).toContain('1 created')
  expect(wrapper.find('.el-alert--warning').exists()).toBe(false)
})
