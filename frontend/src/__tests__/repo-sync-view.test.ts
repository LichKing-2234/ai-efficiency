import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, disposePinia } from 'pinia'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import client from '@/api/client'
import { clearBrowserSession, replaceBrowserSession } from '@/auth/browserSession'
import { setLocale } from '@/i18n'
import { useAuthStore } from '@/stores/auth'
import { withTeleportedContent, cleanupTeleportedContent } from './helpers/teleport'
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
  cleanupTeleportedContent()
  vi.useRealTimers()
  clearBrowserSession()
  client.defaults.adapter = originalAdapter
})

async function openRepository(reply: (url: string) => unknown) {
  const calls: string[] = []
  const writes: Array<{ url: string; body: unknown; skip?: boolean }> = []
  client.defaults.adapter = async config => {
    const url = config.url!
    calls.push(config.method + ' ' + url)
    if (config.method !== 'get') writes.push({
      url, body: config.data ? JSON.parse(config.data) : null, skip: config.skipAuthReplay,
    })
    const data = url === '/repos/9'
      ? { id: 9, name: 'alpha', binding_state: 'bound', scm_provider_id: 3, status: 'active', webhook_id: '123' }
      : url === '/scm-providers' ? { items: [] } : await reply(url)
    return { config, status: 200, statusText: 'OK', headers: {}, data: { code: 0, data } }
  }
  const pinia = createPinia()
  const auth = useAuthStore(pinia)
  auth.user = { id: 1, username: 'alice', email: 'alice@example.com', role: 'admin', auth_source: 'sso' }
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/repos/:id', component: RepoDetailView },
    { path: '/repos', component: { template: '<main>Inventory</main>' } },
  ] })
  await router.push('/repos/9')
  const wrapper = withTeleportedContent(mount(RouterView, { global: { plugins: [pinia, router] } }))
  cleanup.push(() => disposePinia(pinia), () => wrapper.unmount())
  await flushPromises()
  expect(wrapper.get('h1').text()).toBe('alpha')
  expect(calls).toContain('get ' + latest)
  return { calls, wrapper, router, writes, auth }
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

const staleBanner = '[data-testid="repo-sync-stale"]'
const recheck = '[data-testid="repo-sync-check-job"]'
const confirm = '[data-testid="repo-sync-restart-confirm"]'
const cancel = '[data-testid="repo-sync-restart-cancel"]'
const dialog = '[data-testid="repo-sync-restart-dialog"]'
const unknown = '[data-testid="repo-sync-unknown"]'
const observe = '[data-testid="repo-sync-check-latest"]'
const observed = '[data-testid="repo-sync-latest-observation"]'
const restart = '/repos/9/pr-sync-job/restart'
const updated = '2026-01-02T03:04:05.123456789Z'
const stopped = { ...job, status: 'running', phase: 'upserting_prs', stale: true, updated_at: updated }
const started = { job_id: 45, repo_config_id: 9, status: 'queued', phase: 'queued', reused: false }

function delayed<T>() {
  let finish!: (value: T) => void
  const waiting = new Promise<T>(resolve => { finish = resolve })
  return { waiting, finish }
}

it.each(['queued', 'running'])('rechecks the exact %s job before one explicit replacement', async status => {
  const response = delayed<typeof started>()
  const { calls, wrapper, writes } = await openRepository(url => {
    if (url === latest) return { ...stopped, status }
    if (url === restart) return response.waiting
    if (url === '/pr-sync-jobs/45') return { ...job, id: 45, stale: false }
    throw new Error('Unexpected request')
  })
  await vi.advanceTimersByTimeAsync(6000)
  expect(calls).not.toContain('get ' + progress)
  expect(wrapper.get(staleBanner).text()).toContain('may still be running')
  expect(wrapper.get(sync).attributes('disabled')).toBeDefined()
  await wrapper.get(recheck).trigger('click')
  await flushPromises()
  expect(calls.filter(c => c === 'get ' + latest)).toHaveLength(2)
  expect(writes).toEqual([])
  const review = wrapper.get(dialog)
  expect(review.text()).toContain('alpha')
  expect(review.text()).toContain('#44')
  expect(review.text()).toContain(updated)
  await wrapper.get(cancel).trigger('click')
  await flushPromises()
  expect(wrapper.find(dialog).exists()).toBe(false)
  expect(writes).toEqual([])
  await setLocale('zh-CN')
  await wrapper.get(recheck).trigger('click')
  await flushPromises()
  expect(calls.filter(c => c === 'get ' + latest)).toHaveLength(3)
  expect(wrapper.get(dialog).text()).toContain('仍在运行')
  const submit = wrapper.get(confirm)
  await Promise.all([submit.trigger('click'), submit.trigger('click')])
  await flushPromises()
  expect(writes).toEqual([{ url: restart, body: { job_id: 44, expected_updated_at: updated, confirm: true }, skip: true }])
  expect(calls).not.toContain('get /pr-sync-jobs/45')
  response.finish(started)
  await flushPromises()
  expect(calls).toContain('get /pr-sync-jobs/45')
  expect(wrapper.find(staleBanner).exists()).toBe(false)
  expect(wrapper.find(dialog).exists()).toBe(false)
  expect(writes).toHaveLength(1)
})

it('stops after the server changes a polled job to stale, even when the browser clock differs', async () => {
  const { calls, wrapper } = await openRepository(url => url === latest
    ? { ...stopped, stale: false } : stopped)
  await vi.advanceTimersByTimeAsync(6000)
  await flushPromises()
  expect(calls.filter(x => x === 'get ' + progress)).toHaveLength(1)
  expect(wrapper.find(staleBanner).exists()).toBe(true)
  expect(wrapper.find(dialog).exists()).toBe(false)
  expect(calls.filter(c => c.startsWith('post '))).toEqual([])
})

it.each([
  ['no latest record', null],
  ['other repository', { ...stopped, repo_config_id: 10 }],
  ['other job', { ...stopped, id: 45 }],
  ['new progress', { ...stopped, stale: false }],
  ['same millisecond, different nanoseconds', { ...stopped, updated_at: '2026-01-02T03:04:05.123456788Z' }],
  ['different state', { ...stopped, status: 'queued' }],
  ['terminal state', job],
  ['missing stamp', { ...stopped, updated_at: undefined }],
  ['malformed stamp', { ...stopped, updated_at: 'yesterday' }],
  ['missing flag', { ...stopped, stale: undefined }],
  ['lookup failure', new Error('Offline')],
] as const)('does not authorize a replacement on %s', async (_case, next) => {
  let first = true
  const { wrapper, writes } = await openRepository(() => {
    if (first) { first = false; return stopped }
    if (next instanceof Error) throw next
    return next
  })
  await wrapper.get(recheck).trigger('click')
  await flushPromises()
  expect(wrapper.find(dialog).exists()).toBe(false)
  expect(writes).toEqual([])
})

it('cannot infer eligibility from an old time on an unmarked response', async () => {
  const { wrapper, calls, writes } = await openRepository(() => ({ ...stopped, stale: undefined }))
  await vi.advanceTimersByTimeAsync(3000)
  await flushPromises()
  expect(calls).toContain('get ' + progress)
  expect(wrapper.find(recheck).exists()).toBe(false)
  expect(writes).toEqual([])
})

it.each(['role', 'replacement', 'leave'])('invalidates a pending review after %s', async action => {
  const pending = delayed<typeof stopped>()
  let first = true
  const { wrapper, router, auth, writes } = await openRepository(() => {
    if (!first) return pending.waiting
    first = false
    return stopped
  })
  await wrapper.get(recheck).trigger('click')
  await flushPromises()
  if (action === 'role') auth.user = { ...auth.user!, role: 'user' }
  if (action === 'replacement') replaceBrowserSession({ accessToken: 'fixture-other', refreshToken: null })
  if (action === 'leave') await router.push('/repos')
  pending.finish(stopped)
  await flushPromises()
  expect(wrapper.find(confirm).exists()).toBe(false)
  expect(writes).toEqual([])
})

it('cannot submit a checked job after losing the administrator role', async () => {
  const { wrapper, auth, writes } = await openRepository(() => stopped)
  await wrapper.get(recheck).trigger('click')
  await flushPromises()
  const staleButton = wrapper.get(confirm)
  auth.user = { ...auth.user!, role: 'user' }
  await staleButton.trigger('click')
  await flushPromises()
  expect(wrapper.find(dialog).exists()).toBe(false)
  expect(writes).toEqual([])
})

it.each([400, 401, 403, 404, 409])('requires another read after restart rejection %i and never falls back to start', async status => {
  const { wrapper, calls, writes } = await openRepository(url => {
    if (url === restart) throw Object.assign(new Error('Rejected'), { response: { status } })
    return stopped
  })
  await wrapper.get(recheck).trigger('click')
  await flushPromises()
  await wrapper.get(confirm).trigger('click')
  await flushPromises()
  await vi.advanceTimersByTimeAsync(3000)
  expect(wrapper.find(confirm).exists()).toBe(false)
  expect(wrapper.get(sync).attributes('disabled')).toBeDefined()
  expect(wrapper.find(unknown).exists()).toBe(false)
  await wrapper.get('[data-testid="repo-sync-retry-read"]').trigger('click')
  await flushPromises()
  expect(calls[calls.length - 1]).toBe('get ' + latest)
  expect(wrapper.find(confirm).exists()).toBe(false)
  expect(writes.map(w => w.url)).toEqual([restart])
})

it.each(['lost', 'no-id', 'other-repo', 'invalid-id', 'server-error'])('keeps %s startup receipt unconfirmed during latest lookups', async mode => {
  let reads = 0
  const { wrapper, calls, writes } = await openRepository(url => {
    if (url === latest) {
      reads++
      if (reads === 1) return null
      if (reads === 2) throw new Error('Read unavailable')
      if (reads === 3) return null
      if (reads === 4) return { ...stopped, repo_config_id: 10 }
      if (reads === 5) return stopped
      return job
    }
    if (url === start) {
      if (mode === 'lost') throw new Error('Lost POST response')
      if (mode === 'server-error') throw Object.assign(new Error('Unknown'), { response: { status: 503 } })
      if (mode === 'other-repo') return { ...started, repo_config_id: 10 }
      return mode === 'no-id' ? {} : { job_id: -2 }
    }
    throw new Error('Unexpected poll')
  })
  await wrapper.get(sync).trigger('click')
  await flushPromises()
  await vi.advanceTimersByTimeAsync(4500)
  expect(reads).toBe(1)
  expect(wrapper.get(unknown).text()).toContain('could not confirm')
  expect(wrapper.get(sync).attributes('disabled')).toBeDefined()
  expect(writes).toEqual([{ url: start, body: null, skip: true }])
  for (const message of ['Failed to load', 'No task', 'Failed to load', 'Running', 'Completed']) {
    await wrapper.get(observe).trigger('click')
    await flushPromises()
    expect(wrapper.get(observed).text()).toContain(message)
    expect(wrapper.find('.el-alert--success').exists()).toBe(false)
    expect(wrapper.find(recheck).exists()).toBe(false)
    expect(wrapper.find(confirm).exists()).toBe(false)
  }
  await vi.advanceTimersByTimeAsync(4500)
  expect(calls).not.toContain('get ' + progress)
  expect(reads).toBe(6)
  expect(writes).toHaveLength(1)
  await setLocale('zh-CN')
  await flushPromises()
  expect(wrapper.get(unknown).text()).toContain('其他请求')
})

it.each(['timeout','same job','wrong repo','reused','missing ID'])('does not attach a restart with %s to another job', async mode => {
  const { wrapper, calls, writes } = await openRepository(url => {
    if (url !== restart) return stopped
    if (mode === 'timeout') throw new Error('Response timeout')
    if (mode === 'same job') return { ...started, job_id: 44 }
    if (mode === 'wrong repo') return { ...started, repo_config_id: 19 }
    if (mode === 'reused') return { ...started, reused: true }
    return {}
  })
  await wrapper.get(recheck).trigger('click')
  await flushPromises()
  await wrapper.get(confirm).trigger('click')
  await flushPromises()
  expect(wrapper.find(unknown).exists()).toBe(true)
  await wrapper.get(observe).trigger('click')
  await flushPromises()
  expect(wrapper.find(confirm).exists()).toBe(false)
  expect(calls).not.toContain('get /pr-sync-jobs/45')
  expect(writes.map(w => w.url)).toEqual([restart])
})

it('keeps a definite start rejection separate from a lost response', async () => {
  const { wrapper, writes } = await openRepository(url => {
    if (url === latest) return null
    throw Object.assign(new Error('Rejected'), { response: { status: 409 } })
  })
  await wrapper.get(sync).trigger('click')
  await flushPromises()
  expect(wrapper.find(unknown).exists()).toBe(false)
  expect(wrapper.find('.el-alert--error').exists()).toBe(true)
  expect(writes).toHaveLength(1)
})
