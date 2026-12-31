import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, disposePinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import WorkItemsView from '@/views/WorkItemsView.vue'
import client from '@/api/client'
import { createQuotaResetRequest, approveQuotaResetRequest } from '@/api/quotaReset'
import { clearBrowserSession, readBrowserSession, replaceBrowserSession, rotateBrowserSession } from '@/auth/browserSession'
import { installAuthNavigationGuards } from '@/router/authGuard'
import App from '@/App.vue'
import DashboardView from '@/views/DashboardView.vue'
import QuotaResetView from '@/views/QuotaResetView.vue'
import { cleanupTeleportedContent, withTeleportedContent } from './helpers/teleport'

vi.mock('@/components/AppLayout.vue', () => ({ default: { template: '<main><slot /></main>' } }))

const original = client.defaults.adapter
const group = { group_id: '42', group_name: 'Group Alpha', platform: 'openai', daily_limit_usd: 100, daily_usage_usd: 90 }
const writes: { url: string; actor: string; data: unknown }[] = []
const reads: string[] = []
const teardown: (() => void)[] = []
let unavailable = false
let approval = 2
let decisionGate: Promise<void> | undefined
let rejected = false
let profileGate: Promise<void> | undefined
let createGate: Promise<void> | undefined
let optionsGate: Promise<void> | undefined
let admin = false
let count = 0

function gate() {
  let finish!: () => void
  let fail!: (reason: Error) => void
  const promise = new Promise<void>((resolve, reject) => { finish = resolve; fail = reject })
  return { promise, finish, fail }
}

beforeEach(() => {
  unavailable = admin = false
  profileGate = createGate = decisionGate = optionsGate = undefined
  rejected = false
  count = 0
  approval = 2
  writes.length = reads.length = 0
  replaceBrowserSession({ accessToken: 'fixture-a', refreshToken: null })
  client.defaults.adapter = async config => {
    const url = config.url!
    const alice = config.headers.Authorization === 'Bearer fixture-a' || config.headers.Authorization === 'Bearer fixture-rotation'
    const actor = alice ? 'alice' : 'bob'
    if (config.method !== 'get') writes.push({ url, actor, data: JSON.parse(config.data || 'null') })
    else reads.push(url)
    let data: unknown = { items: [], is_representative: false, account_count: 0, total_count: 0, configured: false }
    if (url === '/work-items/counts') {
      data = { quota_reset_admin_count: admin ? count : 0, quota_reset_approval_count: admin ? 0 : count, total_count: count }
    } else if (url === '/auth/me') {
      if (profileGate) await profileGate
      if (unavailable) throw Object.assign(new Error('Profile unavailable'), { config, response: { status: 503 } })
      data = { id: alice ? 10 : 20, username: actor, email: actor + '@example.com', role: admin && alice ? 'admin' : 'user', auth_source: 'ldap' }
    } else if (url.endsWith('/quota-reset/options')) {
      if (optionsGate) await optionsGate
      data = { provider_id: 1, groups: [group] }
    } else if (url.endsWith('/usage/dashboard')) {
      data = { configured: true, range: {}, stats: {}, trend: [], models: [] }
    } else if (url.endsWith('/usage/group-quotas')) {
      data = { group_quotas: { status: 'ok', unit_label: 'USD', groups: [{ ...group, used_amount: 90, quota_amount: 100 }] } }
    } else if (url.endsWith('/approvals/2/reject')) {
      await decisionGate
      rejected = true
      data = { id: 2, status: 'rejected' }
    } else if (url.endsWith('/quota-reset/requests') || url.endsWith('/quota-reset/approvals')) {
      if (config.method === 'post' && createGate) await createGate
      const mine = url === '/user/quota-reset/requests'
      data = { total: 1, items: [{
        ...group, id: mine ? 1 : approval, requester_user_id: mine ? 10 : 20, status: !mine && rejected && alice ? 'rejected' : 'pending',
        resolved_approver_user_ids: [10], workflow_version: 2, current_step: 0,
        workflow_steps: [{ step_number: 1, label: 'Review', status: 'active', admin_fallback: false }],
      }] }
    }
    return { config, status: 200, statusText: 'OK', headers: {}, data: { data } }
  }
})

afterEach(() => {
  vi.restoreAllMocks()
  cleanupTeleportedContent()
  while (teardown.length) teardown.pop()!()
  clearBrowserSession()
  client.defaults.adapter = original
})

async function open(path: string, afterHydration = false, attachTo?: HTMLElement) {
  const pinia = createPinia()
  setActivePinia(pinia)
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/work-items', component: WorkItemsView },
    { path: '/usage', name: 'Usage', component: DashboardView, children: [
      { path: 'quota-reset', name: 'UsageQuotaReset', component: QuotaResetView },
    ] },
  ] })
  teardown.push(() => disposePinia(pinia), installAuthNavigationGuards(router))
  await router.push(path)
  if (afterHydration) await flushPromises()
  const wrapper = withTeleportedContent(mount(App, {
    attachTo,
    global: { plugins: [pinia, router], stubs: attachTo ? { transition: false } : undefined },
  }))
  await vi.dynamicImportSettled()
  await flushPromises()
  return { wrapper, router }
}

const workbench = '/usage/quota-reset'
const notice = (id: number) => workbench + '?queue=approvals&request_id=' + id
const launch = '[data-testid="open-quota-reset-request"]'
const submit = '[data-testid="quota-reset-submit"]'

async function openForFocus(activation: 'keyboard' | 'mouse') {
  const options = gate()
  optionsGate = options.promise
  const { wrapper, router } = await open('/usage', false, document.body)
  const button = wrapper.get<HTMLButtonElement>(launch).element
  if (activation === 'keyboard') button.focus()
  // jsdom does not synthesize the activation click from Enter. detail: 0
  // uses the same click event that a native keyboard activation delivers.
  button.dispatchEvent(new MouseEvent('click', { bubbles: true, detail: activation === 'keyboard' ? 0 : 1 }))
  await flushPromises()
  expect(button.disabled).toBe(true)
  // jsdom keeps the disabled button focused. Move focus to a temporary
  // element and remove it to reproduce Chrome's BODY before trap activation.
  const temporary = document.createElement('div')
  temporary.tabIndex = -1
  document.body.append(temporary)
  temporary.focus()
  temporary.remove()
  expect(document.activeElement).toBe(document.body)
  options.finish()
  await flushPromises()
  const dialog = wrapper.get<HTMLElement>('[role="dialog"]').element
  expect(dialog.contains(document.activeElement)).toBe(true)
  return { wrapper, router, button, dialog }
}

function dismiss(dialog: HTMLElement, dismissal: 'escape' | 'cancel', activation: 'keyboard' | 'mouse') {
  if (dismissal === 'escape') {
    dialog.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', code: 'Escape', bubbles: true }))
    return
  }
  const cancel = dialog.querySelector<HTMLButtonElement>('.el-dialog__footer button')!
  if (activation === 'keyboard') cancel.focus()
  cancel.dispatchEvent(new MouseEvent('click', { bubbles: true, detail: activation === 'keyboard' ? 0 : 1 }))
}

it.each([
  ['keyboard', 'escape'], ['keyboard', 'cancel'], ['mouse', 'escape'], ['mouse', 'cancel'],
] as const)('returns focus to the quota trigger after %s activation and %s dismissal', async (activation, dismissal) => {
  const { wrapper, button, dialog } = await openForFocus(activation)
  dismiss(dialog, dismissal, activation)
  await vi.waitFor(() => expect(wrapper.find('[role="dialog"]').exists()).toBe(false), { timeout: 1200, interval: 20 })
  expect(document.activeElement).toBe(button)
  expect(reads.filter(url => url.endsWith('/quota-reset/options'))).toHaveLength(1)
  expect(writes).toEqual([])
})

it.each(['disabled trigger', 'changed route', 'replaced session'] as const)(
  'does not focus the original quota trigger after a %s', async (invalidated) => {
    const { button, dialog, router } = await openForFocus('keyboard')
    const focus = vi.spyOn(button, 'focus')
    if (invalidated === 'disabled trigger') button.disabled = true
    if (invalidated === 'changed route') {
      await router.push('/usage?focus=other')
      expect(button.isConnected).toBe(true)
    }
    dismiss(dialog, 'cancel', 'keyboard')
    if (invalidated === 'replaced session') replaceBrowserSession({ accessToken: 'fixture-b', refreshToken: null })
    await flushPromises()
    expect(focus).not.toHaveBeenCalled()
    expect(document.activeElement).not.toBe(button)
    expect(writes).toEqual([])
  },
)

it.each([
  [false, 'approvals', '/user/quota-reset/approvals'],
  [true, 'admin', '/admin/quota-reset/requests'],
] as const)('opens the counted approval queue from Work Items (admin=%s)', async (isAdmin, queue, endpoint) => {
  admin = isAdmin
  count = 1
  const { wrapper, router } = await open('/work-items')
  await wrapper.get('a[href^="/usage/quota-reset"]').trigger('click')
  await flushPromises()
  expect(reads.filter(url => url.includes('/quota-reset/'))).toEqual([endpoint])
  expect(router.currentRoute.value.query.queue).toBe(queue)
  expect(wrapper.find('[data-testid="quota-reset-approve-2"]').exists()).toBe(true)
  router.back()
  await flushPromises()
  expect(wrapper.findComponent(WorkItemsView).exists()).toBe(true)
  expect(writes).toEqual([])
})

async function draft(path: string) {
  const { wrapper } = await open(path)
  await wrapper.get(launch).trigger('click')
  await flushPromises()
  await wrapper.get('[data-testid="quota-reset-group-select"]').trigger('click')
  await wrapper.get('[data-testid="quota-reset-group-option-42"]').trigger('click')
  await wrapper.get('textarea').setValue('Build investigation')
  expect(wrapper.get(submit).attributes('disabled')).toBeUndefined()
  return wrapper
}

it.each([workbench, '/usage'])('Q22 blocks a changed owner before the storage event on %s', async path => {
  const wrapper = await draft(path)
  localStorage.setItem('token', 'fixture-b')
  await wrapper.get(submit).trigger('click')
  await flushPromises()
  expect(writes).toEqual([])
  expect(wrapper.find(submit).exists()).toBe(false)
})

it.each([workbench, '/usage'])('Q28 discards the previous application on storage and focus on %s', async path => {
  const wrapper = await draft(path)
  localStorage.setItem('token', 'fixture-b')
  window.dispatchEvent(new Event('storage'))
  window.dispatchEvent(new Event('focus'))
  await flushPromises()
  if (wrapper.find(submit).exists()) await wrapper.get(submit).trigger('click')
  await flushPromises()
  expect(writes).toEqual([])
  expect(wrapper.find(submit).exists()).toBe(false)
})

it.each([workbench, '/usage'])('preserves an application through same-session rotation on %s', async path => {
  const wrapper = await draft(path)
  rotateBrowserSession(readBrowserSession().generation, { accessToken: 'fixture-rotation', refreshToken: null })
  window.dispatchEvent(new Event('focus'))
  await wrapper.get(submit).trigger('click')
  await flushPromises()
  expect(writes).toEqual([{ url: '/user/quota-reset/requests', actor: 'alice', data: { group_id: '42', reason: 'Build investigation' } }])
})

it.each(['application', 'approval'])('Q22 checks ownership again before Axios dispatch for %s', async mode => {
  const result = mode === 'application'
    ? createQuotaResetRequest({ group_id: '42', reason: 'Build' })
    : approveQuotaResetRequest(2, { decision_reason: 'Reviewed' })
  localStorage.setItem('token', 'fixture-b')
  await Promise.allSettled([result])
  expect(writes).toEqual([])
})

it.each([['Q21', notice(2), 'approvals', 2], ['Q27', workbench, 'requests', 1]] as const)(
  '%s retries profile failure and restores the requested queue', async (_, path, queue, id) => {
    unavailable = true
    const { wrapper } = await open(path)
    expect(wrapper.find('.el-empty').exists()).toBe(false)
    expect(wrapper.find('.el-alert--error').exists()).toBe(true)
    expect(reads.filter(url => url.includes('/quota-reset/'))).toEqual([])
    unavailable = false
    await wrapper.get('[data-testid="quota-reset-refresh"]').trigger('click')
    await flushPromises()
    expect(reads.filter(url => url.includes('/quota-reset/'))).toEqual(['/user/quota-reset/' + queue])
    expect(wrapper.find(`[data-testid="quota-reset-row-${id}"]`).exists()).toBe(true)
    expect(wrapper.find(launch).exists()).toBe(true)
    if (id === 2) expect(wrapper.find('[data-testid="quota-reset-inline-workflow-2"]').exists()).toBe(true)
  },
)

it('Q25 refetches a missing notification target after returning from requester history', async () => {
  const { wrapper, router } = await open(notice(2))
  expect(wrapper.find('[data-testid="quota-reset-inline-workflow-2"]').exists()).toBe(true)
  await router.push(workbench)
  await flushPromises()
  approval = 3
  await router.push(notice(3))
  await flushPromises()
  expect(reads.filter(url => url.endsWith('/approvals'))).toHaveLength(2)
  expect(wrapper.find('[data-testid="quota-reset-inline-workflow-3"]').exists()).toBe(true)
  expect(wrapper.find('[data-testid="quota-reset-row-2"]').exists()).toBe(false)
})


it('X02 keeps an explicit approval selection while the initial profile is pending', async () => {
  const profile = gate()
  profileGate = profile.promise
  const { wrapper } = await open(workbench)
  await wrapper.get('[data-testid="quota-reset-tab-approvals"]').trigger('click')
  expect(reads.some(url => url.includes('/quota-reset/'))).toBe(false)
  profile.finish()
  await flushPromises()
  expect(reads.filter(url => url.includes('/quota-reset/'))).toEqual(['/user/quota-reset/approvals'])
  expect(wrapper.find('[data-testid="quota-reset-row-2"]').exists()).toBe(true)
})

it('X03 distinguishes profile failure from option failure on the personal card and permits retry', async () => {
  const error = vi.spyOn(ElMessage, 'error').mockImplementation(() => undefined as any)
  unavailable = true
  const { wrapper } = await open('/usage')
  await wrapper.get(launch).trigger('click')
  await flushPromises()
  expect(error).toHaveBeenCalledWith(expect.stringContaining('profile'))
  expect(reads).not.toContain('/user/quota-reset/options')
  unavailable = false
  await wrapper.get(launch).trigger('click')
  await flushPromises()
  expect(wrapper.find('[data-testid="quota-reset-group-select"]').exists()).toBe(true)
  expect(writes).toEqual([])
})

it.each(['same', 'rotated', 'failed', 'switched'])('X04 refreshes Work Items after leaving only for the initiating user on success (%s)', async outcome => {
  admin = true
  const pending = gate()
  createGate = pending.promise
  const wrapper = await draft(workbench)
  await wrapper.get(submit).trigger('click')
  await flushPromises()
  expect(writes).toHaveLength(1)
  const router = wrapper.vm.$router
  await router.push('/work-items')
  await flushPromises()
  expect(wrapper.findComponent(WorkItemsView).exists()).toBe(true)
  const counts = () => reads.filter(url => url === '/work-items/counts').length
  if (outcome === 'switched') {
    const previous = counts()
    replaceBrowserSession({ accessToken: 'fixture-b', refreshToken: null })
    await flushPromises()
    // The new actor owns a fresh read. The old POST must not trigger another.
    expect(counts()).toBe(previous + 1)
  }
  const before = counts()
  if (outcome === 'rotated') rotateBrowserSession(readBrowserSession().generation, { accessToken: 'fixture-rotation', refreshToken: null })
  count = 1
  if (outcome === 'failed') pending.fail(new Error('Unavailable'))
  else pending.finish()
  await flushPromises()
  const refresh = outcome === 'same' || outcome === 'rotated'
  expect(counts()).toBe(before + Number(refresh))
  expect(wrapper.find('a[href="/usage/quota-reset?queue=admin"]').exists()).toBe(refresh)
  expect(router.currentRoute.value.path).toBe('/work-items')
})


it('reuses a failed initial profile read that settled before the component mounted', async () => {
  unavailable = true
  const { wrapper } = await open(notice(2), true)
  expect(wrapper.find('.el-alert--error').exists()).toBe(true)
  expect(reads.filter(url => url === '/auth/me')).toHaveLength(1)
  expect(reads).not.toContain('/user/quota-reset/approvals')
  unavailable = false
  await wrapper.get('[data-testid="quota-reset-refresh"]').trigger('click')
  await flushPromises()
  expect(reads.filter(url => url === '/auth/me')).toHaveLength(2)
  expect(wrapper.find('[data-testid="quota-reset-reject-2"]').exists()).toBe(true)
})

it.each(['success', 'failed', 'switched', 'rotated'])('owns a decision across Back and Forward (%s)', async outcome => {
  const pending = gate()
  decisionGate = pending.promise
  const { wrapper, router } = await open('/work-items')
  await router.push(notice(2))
  await flushPromises()
  const reject = '[data-testid="quota-reset-reject-2"]'
  const decide = async () => {
    await wrapper.get(reject).trigger('click')
    await wrapper.get('[data-testid="quota-reset-decision-comment"]').setValue('Needs review')
    await wrapper.get('form[role="dialog"]').trigger('submit')
    await flushPromises()
  }
  await decide()
  expect(writes).toHaveLength(1)
  router.back()
  await flushPromises()
  expect(wrapper.findComponent(WorkItemsView).exists()).toBe(true)
  router.forward()
  await flushPromises()
  expect(router.currentRoute.value.path).toBe(workbench)
  expect(wrapper.find('[data-testid="quota-reset-row-2"]').exists()).toBe(true)
  expect(wrapper.find(reject).exists()).toBe(false)
  if (outcome === 'switched') replaceBrowserSession({ accessToken: 'fixture-b', refreshToken: null })
  if (outcome === 'rotated') rotateBrowserSession(readBrowserSession().generation, { accessToken: 'fixture-rotation', refreshToken: null })
  await flushPromises()
  const before = reads.length
  if (outcome === 'failed') pending.fail(new Error('Temporary failure'))
  else pending.finish()
  await flushPromises()
  const after = reads.slice(before)
  expect(writes).toHaveLength(1)
  if (outcome === 'failed') {
    expect(after).toEqual([])
    expect(wrapper.find(reject).exists()).toBe(true)
    decisionGate = undefined
    await decide()
    expect(writes).toHaveLength(2)
    expect(wrapper.find(reject).exists()).toBe(false)
  } else if (outcome === 'switched') {
    expect(after).toEqual([])
    expect(wrapper.text()).not.toContain('Rejected')
  } else {
    expect(wrapper.find(reject).exists()).toBe(false)
    expect(wrapper.text()).toContain('Rejected')
    expect(after.sort()).toEqual(['/user/quota-reset/approvals', '/work-items/counts'])
  }
})
