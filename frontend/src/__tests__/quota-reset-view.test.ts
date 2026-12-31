import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, disposePinia, setActivePinia } from 'pinia'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { ElDialog } from 'element-plus'
import { readBrowserSession, rotateBrowserSession } from '@/auth/browserSession'
import { installAuthNavigationGuards } from '@/router/authGuard'
import QuotaResetView from '@/views/QuotaResetView.vue'
import { useAuthStore } from '@/stores/auth'
import { useWorkItemsStore } from '@/stores/workItems'
import { setLocale } from '@/i18n'
import type { QuotaResetWorkflowDecision, QuotaResetWorkflowStep } from '@/types'
import { cleanupTeleportedContent, withTeleportedContent } from './helpers/teleport'

type ExactKeys<T, Keys extends PropertyKey> = Exclude<keyof T, Keys> extends never
  ? Exclude<Keys, keyof T> extends never ? true : false
  : false

const publicWorkflowTypeContract = [
  true satisfies ExactKeys<QuotaResetWorkflowDecision, 'actor_user_id' | 'actor_display_name' | 'comment' | 'decided_at'>,
  true satisfies ExactKeys<QuotaResetWorkflowStep, 'step_number' | 'label' | 'admin_fallback' | 'status' | 'decision' | 'satisfied_by_step_number'>,
]
void publicWorkflowTypeContract

vi.mock('@/api/auth', () => ({
  login: vi.fn(),
  getMe: vi.fn(),
  devLogin: vi.fn(),
}))

vi.mock('@/api/quotaReset', () => ({
  getQuotaResetOptions: vi.fn(),
  createQuotaResetRequest: vi.fn(),
  listMyQuotaResetRequests: vi.fn(),
  listQuotaResetApprovals: vi.fn(),
  listAdminQuotaResetRequests: vi.fn(),
  cancelQuotaResetRequest: vi.fn(),
  approveQuotaResetRequest: vi.fn(),
  rejectQuotaResetRequest: vi.fn(),
  retryQuotaResetRequest: vi.fn(),
  adminApproveQuotaResetRequest: vi.fn(),
  adminRejectQuotaResetRequest: vi.fn(),
  adminRetryQuotaResetRequest: vi.fn(),
}))

vi.mock('@/api/workItems', () => ({
  getWorkItemCounts: vi.fn(),
}))

vi.mock('@/api/teamUsage', () => ({
  getTeamUsageScope: vi.fn(),
}))

const mineRequest = {
  id: 1,
  requester_user_id: 10,
  requester_display_name: 'alice',
  requester_email: 'alice@example.com',
  provider_id: 1,
  group_id: '42',
  group_name: 'Group Alpha',
  group_platform: 'openai',
  reason: 'Need reset for a build investigation',
  status: 'pending',
  resolved_approver_user_ids: [20],
  matched_department_paths: [],
  created_at: '2026-07-07T01:00:00Z',
  updated_at: '2026-07-07T01:00:00Z',
}

const approvalRequest = {
  ...mineRequest,
  id: 2,
  requester_display_name: 'bob',
  requester_email: 'bob@example.org',
  group_name: 'Group Beta',
  reason: 'Need reset for release validation',
  workflow_version: 2,
  current_step: 0,
  workflow_steps: [
    {
      step_number: 1,
      label: 'Company / Group Beta',
      admin_fallback: false,
      status: 'active',
    },
    {
      step_number: 2,
      label: 'Company / Security',
      admin_fallback: false,
      status: 'queued',
    },
  ],
}

const failedApprovalRequest = {
  ...approvalRequest,
  status: 'approved_reset_failed',
  reset_error: 'Synthetic reset failure',
}

function countsResponse(approvalCount: number, adminCount = 0) {
  return {
    data: {
      data: {
        quota_reset_approval_count: approvalCount,
        quota_reset_admin_count: adminCount,
        ai_access_setup_count: 0,
        offboarding_count: 0,
        total_count: Math.max(approvalCount, adminCount),
      },
    },
  }
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

function createTestRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/login', name: 'Login', component: { template: '<main>Sign in</main>' }, meta: { public: true } },
      { path: '/usage/quota-reset', name: 'UsageQuotaReset', component: QuotaResetView },
      { path: '/usage', component: { template: '<div>Usage</div>' } },
      { path: '/usage/team', component: { template: '<div>Team</div>' } },
    ],
  })
}

async function mountQuotaResetView(
  role: 'user' | 'admin' = 'user',
  initialPath = '/usage/quota-reset',
) {
  const pinia = createPinia()
  setActivePinia(pinia)
  const auth = useAuthStore()
  auth.user = { id: role === 'admin' ? 99 : 20, username: role, email: `${role}@example.com`, role, auth_source: 'ldap' }
  const router = createTestRouter()
  await router.push(initialPath)
  await router.isReady()
  const wrapper = withTeleportedContent(mount(QuotaResetView, {
    global: { plugins: [pinia, router] },
  }))
  await flushPromises()
  return wrapper
}

beforeEach(async () => {
  cleanupTeleportedContent()
  await setLocale('en-US')
  vi.clearAllMocks()
  const api = await import('@/api/quotaReset') as any
  const workItemsApi = await import('@/api/workItems') as any
  const teamUsageApi = await import('@/api/teamUsage') as any
  api.listMyQuotaResetRequests.mockResolvedValue({ data: { data: { items: [mineRequest], page: 1, page_size: 20, total: 1 } } })
  api.listQuotaResetApprovals.mockResolvedValue({ data: { data: { items: [approvalRequest], page: 1, page_size: 20, total: 7 } } })
  api.listAdminQuotaResetRequests.mockResolvedValue({ data: { data: { items: [], page: 1, page_size: 20, total: 0 } } })
  api.cancelQuotaResetRequest.mockResolvedValue({ data: { data: { ...mineRequest, status: 'cancelled' } } })
  api.approveQuotaResetRequest.mockResolvedValue({ data: { data: { ...approvalRequest, status: 'approved_reset_succeeded' } } })
  api.rejectQuotaResetRequest.mockResolvedValue({ data: { data: { ...approvalRequest, status: 'rejected' } } })
  api.retryQuotaResetRequest.mockResolvedValue({ data: { data: { ...failedApprovalRequest, status: 'approved_reset_succeeded' } } })
  api.adminApproveQuotaResetRequest.mockResolvedValue({ data: { data: { ...approvalRequest, status: 'approved_reset_succeeded' } } })
  api.adminRejectQuotaResetRequest.mockResolvedValue({ data: { data: { ...approvalRequest, status: 'rejected' } } })
  api.adminRetryQuotaResetRequest.mockResolvedValue({ data: { data: { ...failedApprovalRequest, status: 'approved_reset_succeeded' } } })
  workItemsApi.getWorkItemCounts.mockResolvedValue(countsResponse(2, 3))
})

describe('QuotaResetView', () => {
  it.each(['approve', 'reject'] as const)('explains why %s needs a non-blank comment in both languages', async action => {
    const api = await import('@/api/quotaReset') as any
    const wrapper = await mountQuotaResetView('user', '/usage/quota-reset?queue=approvals')
    await wrapper.get(`[data-testid="quota-reset-${action}-2"]`).trigger('click')
    const form = wrapper.get('form[role="dialog"]')
    const comment = form.get('textarea')
    const submit = form.get('[data-testid="quota-reset-decision-confirm"]')
    expect(form.text()).toContain('Approval comment (required)')
    expect(comment.attributes('required')).toBeDefined()
    expect(submit.attributes('disabled')).toBeDefined()
    await comment.setValue('  \n　')
    await form.trigger('submit')
    expect(form.text()).toContain('Spaces alone')
    expect(comment.attributes('aria-invalid')).toBe('true')
    expect(comment.attributes('aria-describedby')).toBe(form.get('[role="alert"]').attributes('id'))
    expect(api[action + 'QuotaResetRequest']).not.toHaveBeenCalled()
    await setLocale('zh-CN')
    await flushPromises()
    expect(form.text()).toContain('审批意见（必填）')
    expect(form.text()).toContain('不能只填空白')
    await comment.setValue('  已核对  ')
    expect(submit.attributes('disabled')).toBeUndefined()
    expect(comment.attributes('aria-invalid')).toBeUndefined()
    expect(form.text()).not.toContain('不能只填空白')
    await form.trigger('submit')
    await flushPromises()
    expect(api[action + 'QuotaResetRequest']).toHaveBeenCalledExactlyOnceWith(2, { decision_reason: '已核对' })
  })

  it.each(['approve', 'reject'] as const)('identifies the selected request before %s and submits only that request', async action => {
    const api = await import('@/api/quotaReset') as any
    const other = { ...approvalRequest, id: 3, requester_user_id: 31, requester_display_name: 'carol',
      requester_email: 'carol@example.org', reason: 'Test environment' }
    api.listQuotaResetApprovals.mockResolvedValue({ data: { data: { items: [other, approvalRequest], total: 2 } } })
    const wrapper = await mountQuotaResetView('user', '/usage/quota-reset?queue=approvals')
    await wrapper.get(`[data-testid="quota-reset-${action}-2"]`).trigger('click')
    const dialog = wrapper.get('form[role="dialog"]')
    expect(dialog.text()).toContain('bob@example.org')
    expect(dialog.text()).toContain('Group Beta')
    expect(dialog.text()).toContain(approvalRequest.reason)
    expect(dialog.text()).not.toContain('carol@example.org')
    await wrapper.get('textarea').setValue('Reviewed')
    await setLocale('zh-CN')
    await flushPromises()
    expect(dialog.text()).toContain('申请人')
    expect(dialog.text()).toContain('接入组')
    await dialog.trigger('submit')
    await flushPromises()
    expect(api[action + 'QuotaResetRequest']).toHaveBeenCalledExactlyOnceWith(2, { decision_reason: 'Reviewed' })
  })

  it('identifies an administrator decision even if the requester profile and group name are missing', async () => {
    const api = await import('@/api/quotaReset') as any
    const item = { ...approvalRequest, requester_display_name: '', requester_email: '', group_name: '' }
    api.listAdminQuotaResetRequests.mockResolvedValue({ data: { data: { items: [item], total: 1 } } })
    const wrapper = await mountQuotaResetView('admin', '/usage/quota-reset?queue=admin')
    await wrapper.get('[data-testid="quota-reset-approve-2"]').trigger('click')
    const dialog = wrapper.get('form[role="dialog"]')
    expect(dialog.text()).toContain('#10')
    expect(dialog.text()).toContain('#42')
    expect(dialog.text()).toContain('skips the remaining approvals')
  })

  it('offers retry to assigned legacy approvers and only the final approver for multi-step failures', async () => {
    const api = await import('@/api/quotaReset') as any
    const legacy = { ...failedApprovalRequest, workflow_version: 1, workflow_steps: undefined, approved_by_user_id: 30 }
    const items = [legacy, { ...failedApprovalRequest, id: 3, approved_by_user_id: 30 },
      { ...legacy, id: 4, requester_user_id: 20 }, { ...legacy, id: 5, resolved_approver_user_ids: [30] }]
    api.listQuotaResetApprovals.mockResolvedValue({ data: { data: { items, total: items.length } } })
    const wrapper = await mountQuotaResetView('user', '/usage/quota-reset?queue=approvals')
    expect(wrapper.findAll('[data-testid^="quota-reset-retry-"]').map(button => button.attributes('data-testid')))
      .toEqual(['quota-reset-retry-2'])
    await wrapper.get('[data-testid="quota-reset-retry-2"]').trigger('click')
    await flushPromises()
    expect(api.retryQuotaResetRequest).toHaveBeenCalledExactlyOnceWith(2)
  })

  it('opens the application on demand and shows the created request in My requests', async () => {
    const api = await import('@/api/quotaReset')
    const counts = await import('@/api/workItems')
    vi.mocked(api.getQuotaResetOptions).mockResolvedValue({ data: { data: {
      provider_id: 1,
      groups: [{
        group_id: '42', group_name: 'Group Alpha', platform: 'openai',
        daily_usage_usd: 12, weekly_usage_usd: 100, monthly_usage_usd: 150, weekly_limit_usd: 100,
      }],
    } } } as any)
    const pendingRequest = deferred<any>()
    vi.mocked(api.createQuotaResetRequest).mockReturnValueOnce(pendingRequest.promise)
    vi.mocked(api.listMyQuotaResetRequests).mockResolvedValueOnce({ data: { data: { items: [], total: 0 } } } as any)
    const wrapper = await mountQuotaResetView()
    expect(api.getQuotaResetOptions).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="quota-reset-row-1"]').exists()).toBe(false)
    await wrapper.get('[data-testid="open-quota-reset-request"]').trigger('click')
    await vi.dynamicImportSettled()
    await flushPromises()
    await wrapper.get('[data-testid="quota-reset-group-select"]').trigger('click')
    await wrapper.get('[data-testid="quota-reset-group-option-42"]').trigger('click')
    await wrapper.get('textarea').setValue('  Need quota for a build  ')
    await wrapper.get('[data-testid="quota-reset-submit"]').trigger('click')
    expect(wrapper.get('[data-testid="quota-reset-submit"]').attributes('disabled')).toBeDefined()
    await wrapper.get('[data-testid="quota-reset-submit"]').trigger('click')
    pendingRequest.resolve({ data: { data: mineRequest } })
    await flushPromises()
    expect(api.createQuotaResetRequest).toHaveBeenCalledExactlyOnceWith({ group_id: '42', reason: 'Need quota for a build' })
    expect(wrapper.find('[data-testid="quota-reset-submit"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="quota-reset-row-1"]').text()).toContain('Group Alpha')
    expect(api.listQuotaResetApprovals).not.toHaveBeenCalled()
    expect(api.listAdminQuotaResetRequests).not.toHaveBeenCalled()
    expect(counts.getWorkItemCounts).toHaveBeenCalledTimes(2)
  })

  it('follows an approval deep link and Back while the workbench remains mounted', async () => {
    const wrapper = await mountQuotaResetView()
    const router = wrapper.vm.$router
    await router.push('/usage/quota-reset?queue=approvals&request_id=2')
    await flushPromises()
    expect(wrapper.find('[data-testid="quota-reset-workflow-timeline"]').exists()).toBe(true)
    await wrapper.get('[data-testid="quota-reset-approve-2"]').trigger('click')
    router.back()
    await flushPromises()
    expect(wrapper.text()).toContain('Group Alpha')
    expect(wrapper.find('[data-testid="quota-reset-decision-dialog"]').exists()).toBe(false)
  })

  it('drops the old admin history after switching to an ordinary requester during a delayed read', async () => {
    const api = await import('@/api/quotaReset') as any
    const pending = deferred<any>()
    api.listAdminQuotaResetRequests.mockReturnValueOnce(pending.promise)
    const wrapper = await mountQuotaResetView('admin', '/usage/quota-reset?queue=admin')
    const auth = useAuthStore()
    auth.token = 'fixture-requester'
    auth.user = { id: 10, username: 'alice', email: 'alice@example.com', role: 'user', auth_source: 'ldap' }
    await flushPromises()
    pending.resolve({ data: { data: { items: [approvalRequest], page: 1, total: 1 } } })
    await flushPromises()
    expect(wrapper.text()).not.toContain('Group Beta')
    expect(wrapper.text()).toContain('Group Alpha')
    expect(api.listMyQuotaResetRequests).toHaveBeenCalledOnce()
  })

  it('closes the previous approver comment and reloads history when the user changes', async () => {
    const api = await import('@/api/quotaReset') as any
    const wrapper = await mountQuotaResetView('user', '/usage/quota-reset?queue=approvals')
    await wrapper.get('[data-testid="quota-reset-approve-2"]').trigger('click')
    await wrapper.get('[data-testid="quota-reset-decision-comment"]').setValue('Previous reviewer draft')
    api.listQuotaResetApprovals.mockResolvedValue({ data: { data: { items: [], total: 0 } } })
    useAuthStore().user = { id: 30, username: 'carol', email: 'carol@example.com', role: 'user', auth_source: 'ldap' }
    await flushPromises()
    expect(wrapper.find('[data-testid="quota-reset-decision-comment"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Group Beta')
    expect(api.approveQuotaResetRequest).not.toHaveBeenCalled()
    expect(api.listQuotaResetApprovals).toHaveBeenCalledTimes(2)
  })

  it('stops loading further pages after leaving the queue route', async () => {
    const api = await import('@/api/quotaReset') as any
    const pending = deferred<any>()
    api.listMyQuotaResetRequests.mockReturnValueOnce(pending.promise)
    const wrapper = await mountQuotaResetView()
    wrapper.unmount()
    pending.resolve({ data: { data: { items: Array.from({ length: 100 }, (_, id) => ({ ...mineRequest, id: id + 1 })), total: 101 } } })
    await flushPromises()
    expect(api.listMyQuotaResetRequests).toHaveBeenCalledOnce()
  })

  it('accepts one cancellation before repaint and ignores its completion after a change of requester', async () => {
    const api = await import('@/api/quotaReset') as any
    const pending = deferred<any>()
    api.cancelQuotaResetRequest.mockReturnValue(pending.promise)
    const wrapper = await mountQuotaResetView()
    const cancel = wrapper.get('[data-testid="quota-reset-cancel-1"]').element as HTMLButtonElement
    cancel.click()
    cancel.click()
    await flushPromises()
    expect(api.cancelQuotaResetRequest).toHaveBeenCalledTimes(1)
    expect(api.cancelQuotaResetRequest).toHaveBeenCalledWith(1)
    api.listMyQuotaResetRequests.mockResolvedValue({ data: { data: { items: [], total: 0 } } })
    useAuthStore().user = { id: 30, username: 'carol', email: 'carol@example.com', role: 'user', auth_source: 'ldap' }
    await flushPromises()
    expect(api.listMyQuotaResetRequests).toHaveBeenCalledTimes(2)
    pending.resolve({ data: { data: { ...mineRequest, status: 'cancelled' } } })
    await flushPromises()
    expect(api.listMyQuotaResetRequests).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).not.toContain('Group Alpha')
  })

  it('opens the admin link after guarded profile hydration and drops the dialog on logout before navigation', async () => {
    const api = await import('@/api/quotaReset') as any
    const account = await import('@/api/auth') as any
    const profile = deferred<any>()
    account.getMe.mockReturnValueOnce(profile.promise)
    api.listAdminQuotaResetRequests.mockResolvedValue({ data: { data: { items: [approvalRequest], total: 1 } } })
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore(pinia)
    auth.token = 'fixture-admin'
    const router = createTestRouter()
    const removeGuards = installAuthNavigationGuards(router)
    await router.push('/usage/quota-reset?queue=admin&request_id=2')
    const wrapper = withTeleportedContent(mount(RouterView, { global: { plugins: [pinia, router] } }))
    try {
      expect(account.getMe).toHaveBeenCalledOnce()
      expect(api.listAdminQuotaResetRequests).not.toHaveBeenCalled()
      profile.resolve({ data: { data: { id: 99, username: 'admin', email: 'admin@example.com', role: 'admin', auth_source: 'ldap' } } })
      await flushPromises()
      expect(api.listAdminQuotaResetRequests).toHaveBeenCalledOnce()
      expect(api.listMyQuotaResetRequests).not.toHaveBeenCalled()
      expect(wrapper.find('[data-testid="quota-reset-workflow-timeline"]').exists()).toBe(true)
      await wrapper.get('[data-testid="quota-reset-approve-2"]').trigger('click')
      await wrapper.get('[data-testid="quota-reset-decision-comment"]').setValue('Release check')
      auth.logout()
      await wrapper.vm.$nextTick()
      expect(wrapper.find('[data-testid="quota-reset-decision-comment"]').exists()).toBe(false)
      expect(wrapper.text()).not.toContain('Group Beta')
      await router.push('/login')
      await flushPromises()
      expect(wrapper.text()).toContain('Sign in')
      expect(api.adminApproveQuotaResetRequest).not.toHaveBeenCalled()
    } finally {
      wrapper.unmount()
      removeGuards()
      disposePinia(pinia)
    }
  })

  it('preserves the selected approval and comment across a local rotation and same-user profile refresh', async () => {
    const api = await import('@/api/quotaReset') as any
    const account = await import('@/api/auth') as any
    localStorage.setItem('token', 'fixture-reviewer')
    const wrapper = await mountQuotaResetView('user', '/usage/quota-reset?queue=approvals&request_id=2')
    const auth = useAuthStore()
    account.getMe.mockResolvedValueOnce({ data: { data: { ...auth.user } } })
    await wrapper.get('[data-testid="quota-reset-approve-2"]').trigger('click')
    const comment = '[data-testid="quota-reset-decision-comment"]'
    await wrapper.get(comment).setValue('Build verified')
    expect(rotateBrowserSession(readBrowserSession().generation, { accessToken: 'fixture-rotation', refreshToken: null })).not.toBeNull()
    await auth.fetchMe()
    await flushPromises()
    expect((wrapper.get(comment).element as HTMLTextAreaElement).value).toBe('Build verified')
    expect(wrapper.find('[data-testid="quota-reset-workflow-timeline"]').exists()).toBe(true)
    expect(api.listQuotaResetApprovals).toHaveBeenCalledOnce()
  })

  it('opens approval deep links in the approval queue and selects the request', async () => {
    const wrapper = await mountQuotaResetView(
      'user',
      '/usage/quota-reset?queue=approvals&request_id=2',
    )

    const approvals = wrapper.get('[data-testid="quota-reset-tab-approvals"]')
    expect(approvals.classes()).toContain('el-radio-button')
    expect((approvals.get('input[type="radio"]').element as HTMLInputElement).checked).toBe(true)
    expect(wrapper.find('[data-testid="quota-reset-workflow-timeline"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('Group Beta')
  })

  it('falls back to my requests for invalid deep-link parameters', async () => {
    const wrapper = await mountQuotaResetView(
      'user',
      '/usage/quota-reset?queue=unknown&request_id=invalid',
    )

    expect((wrapper.get('[data-testid="quota-reset-tab-mine"] input[type="radio"]').element as HTMLInputElement).checked).toBe(true)
    expect(wrapper.text()).toContain('Group Alpha')
  })

  it('loads the active mine queue and work-item counts on mount', async () => {
    const api = await import('@/api/quotaReset') as any
    const workItemsApi = await import('@/api/workItems') as any
    const wrapper = await mountQuotaResetView()

    expect(api.listMyQuotaResetRequests).toHaveBeenCalledTimes(1)
    expect(api.listQuotaResetApprovals).not.toHaveBeenCalled()
    expect(api.listAdminQuotaResetRequests).not.toHaveBeenCalled()
    expect(workItemsApi.getWorkItemCounts).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-testid="quota-reset-tab-admin"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('Group Alpha')
    expect(wrapper.text()).toContain('Need reset for a build investigation')
  })


  it('loads approvals on first selection and reuses them on repeated visits', async () => {
    const api = await import('@/api/quotaReset') as any
    const wrapper = await mountQuotaResetView()

    await wrapper.get('[data-testid="quota-reset-tab-approvals"]').trigger('click')
    await flushPromises()

    expect(api.listQuotaResetApprovals).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('Group Beta')

    await wrapper.get('[data-testid="quota-reset-tab-mine"]').trigger('click')
    await wrapper.get('[data-testid="quota-reset-tab-approvals"]').trigger('click')
    await flushPromises()

    expect(api.listQuotaResetApprovals).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('Group Beta')
  })

  it('loads the admin queue only after an administrator selects it', async () => {
    const api = await import('@/api/quotaReset') as any
    api.listAdminQuotaResetRequests.mockResolvedValue({ data: { data: { items: [approvalRequest], page: 1, page_size: 20, total: 1 } } })
    const wrapper = await mountQuotaResetView('admin')

    expect(wrapper.find('[data-testid="quota-reset-tab-admin"]').exists()).toBe(true)
    expect(api.listAdminQuotaResetRequests).not.toHaveBeenCalled()

    await wrapper.get('[data-testid="quota-reset-tab-admin"]').trigger('click')
    await flushPromises()

    expect(api.listAdminQuotaResetRequests).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('Group Beta')
  })

  it('deduplicates a delayed approval load and keeps the visible mine queue available', async () => {
    const api = await import('@/api/quotaReset') as any
    const pendingApprovals = deferred<any>()
    api.listQuotaResetApprovals.mockReturnValue(pendingApprovals.promise)
    const wrapper = await mountQuotaResetView()

    await wrapper.get('[data-testid="quota-reset-tab-approvals"]').trigger('click')
    await wrapper.get('[data-testid="quota-reset-tab-mine"]').trigger('click')

    expect(wrapper.text()).toContain('Group Alpha')
    expect(wrapper.text()).not.toContain('Loading...')

    await wrapper.get('[data-testid="quota-reset-tab-approvals"]').trigger('click')
    await wrapper.get('[data-testid="quota-reset-tab-mine"]').trigger('click')
    expect(api.listQuotaResetApprovals).toHaveBeenCalledTimes(1)

    pendingApprovals.resolve({ data: { data: { items: [approvalRequest], page: 1, page_size: 20, total: 1 } } })
    await flushPromises()
    await wrapper.get('[data-testid="quota-reset-tab-approvals"]').trigger('click')

    expect(api.listQuotaResetApprovals).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('Group Beta')
  })

  it('contains a hidden queue failure until that queue is selected again', async () => {
    const api = await import('@/api/quotaReset') as any
    const pendingApprovals = deferred<any>()
    api.listQuotaResetApprovals.mockReturnValue(pendingApprovals.promise)
    const wrapper = await mountQuotaResetView()

    await wrapper.get('[data-testid="quota-reset-tab-approvals"]').trigger('click')
    await wrapper.get('[data-testid="quota-reset-tab-mine"]').trigger('click')
    pendingApprovals.reject(new Error('approvals unavailable'))
    await flushPromises()

    expect(wrapper.text()).toContain('Group Alpha')
    expect(wrapper.text()).not.toContain('Failed to load quota reset requests')

    await wrapper.get('[data-testid="quota-reset-tab-approvals"]').trigger('click')
    expect(wrapper.text()).toContain('Failed to load quota reset requests')
    expect(wrapper.text()).not.toContain('Group Alpha')
  })

  it('refreshes only the active queue and never serves its old rows after failure', async () => {
    const api = await import('@/api/quotaReset') as any
    const pendingMine = deferred<any>()
    const wrapper = await mountQuotaResetView('admin')
    api.listMyQuotaResetRequests.mockReturnValueOnce(pendingMine.promise)

    await wrapper.get('[data-testid="quota-reset-refresh"]').trigger('click')

    expect(api.listMyQuotaResetRequests).toHaveBeenCalledTimes(2)
    expect(api.listQuotaResetApprovals).not.toHaveBeenCalled()
    expect(api.listAdminQuotaResetRequests).not.toHaveBeenCalled()
    expect(wrapper.text()).not.toContain('Group Alpha')
    expect(wrapper.text()).toContain('Loading...')

    pendingMine.reject(new Error('mine unavailable'))
    await flushPromises()

    expect(wrapper.text()).toContain('Failed to load quota reset requests')
    expect(wrapper.text()).not.toContain('Group Alpha')
  })

  it('shows a queue load failure without a contradictory empty state and retries in place', async () => {
    const api = await import('@/api/quotaReset') as any
    api.listMyQuotaResetRequests.mockRejectedValueOnce(new Error('mine unavailable'))
    const wrapper = await mountQuotaResetView()

    expect(wrapper.text()).toContain('Failed to load quota reset requests')
    expect(wrapper.text()).not.toContain('No quota reset requests yet.')

    await wrapper.get('[data-testid="quota-reset-refresh"]').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('Group Alpha')
    expect(wrapper.text()).not.toContain('Failed to load quota reset requests')
  })

  it('refreshes invalidated counts without blocking refreshed queue history', async () => {
    const api = await import('@/api/quotaReset') as any
    const workItemsApi = await import('@/api/workItems') as any
    const initialCounts = deferred<any>()
    const freshCounts = deferred<any>()
    workItemsApi.getWorkItemCounts
      .mockReturnValueOnce(initialCounts.promise)
      .mockReturnValueOnce(freshCounts.promise)
    const wrapper = await mountQuotaResetView()
    const workItems = useWorkItemsStore()
    await wrapper.get('[data-testid="quota-reset-tab-approvals"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="quota-reset-approve-2"]').trigger('click')
    expect(wrapper.get('form[role="dialog"]').text()).not.toContain('skips the remaining approvals')
    await wrapper.get('[data-testid="quota-reset-decision-comment"]').setValue('Approved after review')
    await wrapper.get('form[role="dialog"]').trigger('submit')
    await flushPromises()

    expect(api.approveQuotaResetRequest).toHaveBeenCalledWith(2, { decision_reason: 'Approved after review' })
    expect(api.listQuotaResetApprovals).toHaveBeenCalledTimes(2)
    expect(workItemsApi.getWorkItemCounts).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('Group Beta')
    expect(wrapper.text()).not.toContain('Loading...')

    initialCounts.resolve(countsResponse(9))
    await flushPromises()

    expect(workItems.totalCount).toBe(0)
    expect(workItems.loading).toBe(true)
    expect(wrapper.text()).toContain('Group Beta')
    expect(wrapper.text()).not.toContain('Loading...')

    freshCounts.resolve(countsResponse(0))
    await flushPromises()

    expect(workItemsApi.getWorkItemCounts).toHaveBeenCalledTimes(2)
    expect(workItems.totalCount).toBe(0)
    expect(workItems.loading).toBe(false)
    expect(wrapper.text()).not.toContain('Loading...')
    expect(wrapper.find('[data-testid="quota-reset-tab-approvals-count"]').exists()).toBe(false)
  })

  it.each([
    {
      name: 'cancel',
      role: 'user' as const,
      queue: 'mine',
      selector: '[data-testid="quota-reset-cancel-1"]',
      apiName: 'cancelQuotaResetRequest',
      expectedArgs: [1],
      status: 'pending',
    },
    {
      name: 'reject',
      role: 'user' as const,
      queue: 'approvals',
      selector: '[data-testid="quota-reset-reject-2"]',
      apiName: 'rejectQuotaResetRequest',
      expectedArgs: [2, { decision_reason: 'Synthetic decision' }],
      status: 'pending',
    },
    {
      name: 'retry',
      role: 'user' as const,
      queue: 'approvals',
      selector: '[data-testid="quota-reset-retry-2"]',
      apiName: 'retryQuotaResetRequest',
      expectedArgs: [2],
      status: 'approved_reset_failed',
    },
    {
      name: 'assigned admin approve',
      role: 'admin' as const,
      queue: 'approvals',
      selector: '[data-testid="quota-reset-approve-2"]',
      apiName: 'approveQuotaResetRequest',
      expectedArgs: [2, { decision_reason: 'Synthetic decision' }],
      status: 'pending',
    },
    {
      name: 'admin approve',
      role: 'admin' as const,
      queue: 'admin',
      selector: '[data-testid="quota-reset-approve-2"]',
      apiName: 'adminApproveQuotaResetRequest',
      expectedArgs: [2, { decision_reason: 'Synthetic decision' }],
      status: 'pending',
    },
    {
      name: 'admin reject',
      role: 'admin' as const,
      queue: 'admin',
      selector: '[data-testid="quota-reset-reject-2"]',
      apiName: 'adminRejectQuotaResetRequest',
      expectedArgs: [2, { decision_reason: 'Synthetic decision' }],
      status: 'pending',
    },
    {
      name: 'admin retry',
      role: 'admin' as const,
      queue: 'admin',
      selector: '[data-testid="quota-reset-retry-2"]',
      apiName: 'adminRetryQuotaResetRequest',
      expectedArgs: [2],
      status: 'approved_reset_failed',
    },
  ])('refreshes only the source queue and counts after $name succeeds', async ({ name, role, queue, selector, apiName, expectedArgs, status }) => {
    const api = await import('@/api/quotaReset') as any
    const workItemsApi = await import('@/api/workItems') as any
    const queueItem = {
      ...approvalRequest,
      status,
      resolved_approver_user_ids: queue === 'approvals' && role === 'admin' ? [99] : [20],
      approved_by_user_id: status === 'approved_reset_failed' ? 20 : undefined,
    }
    api.listQuotaResetApprovals.mockResolvedValue({ data: { data: { items: [queueItem], page: 1, page_size: 20, total: 1 } } })
    if (role === 'admin') {
      api.listAdminQuotaResetRequests.mockResolvedValue({ data: { data: { items: [queueItem], page: 1, page_size: 20, total: 1 } } })
    }
    const wrapper = await mountQuotaResetView(role)

    if (queue === 'approvals') {
      await wrapper.get('[data-testid="quota-reset-tab-approvals"]').trigger('click')
    } else if (queue === 'admin') {
      await wrapper.get('[data-testid="quota-reset-tab-admin"]').trigger('click')
    }
    await flushPromises()
    await wrapper.get(selector).trigger('click')
    if (name.includes('approve') || name.includes('reject')) {
      const dialog = wrapper.findComponent(ElDialog)
      expect(wrapper.find('[data-testid="quota-reset-decision-dialog"]').exists()).toBe(true)
      expect(dialog.props('appendToBody')).toBe(true)
      expect(dialog.props('alignCenter')).toBe(true)
      expect(wrapper.get('form[role="dialog"]').text().includes('skips the remaining approvals'))
        .toBe(role === 'admin' && name.includes('approve'))
      await wrapper.get('[data-testid="quota-reset-decision-comment"]').setValue('Synthetic decision')
      await wrapper.get('form[role="dialog"]').trigger('submit')
    }
    await flushPromises()

    expect(api[apiName]).toHaveBeenCalledWith(...expectedArgs)
    expect(api.listMyQuotaResetRequests).toHaveBeenCalledTimes(queue === 'mine' ? 2 : 1)
    expect(api.listQuotaResetApprovals).toHaveBeenCalledTimes(queue === 'approvals' ? 2 : 0)
    expect(api.listAdminQuotaResetRequests).toHaveBeenCalledTimes(queue === 'admin' ? 2 : 0)
    expect(workItemsApi.getWorkItemCounts).toHaveBeenCalledTimes(2)
  })

  it('invalidates only the overlapping admin queue after cancellation', async () => {
    const api = await import('@/api/quotaReset') as any
    api.listAdminQuotaResetRequests.mockResolvedValue({ data: { data: { items: [approvalRequest], page: 1, page_size: 20, total: 1 } } })
    const wrapper = await mountQuotaResetView('admin')

    await wrapper.get('[data-testid="quota-reset-tab-approvals"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="quota-reset-tab-admin"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="quota-reset-tab-mine"]').trigger('click')
    await wrapper.get('[data-testid="quota-reset-cancel-1"]').trigger('click')
    await flushPromises()

    expect(api.listMyQuotaResetRequests).toHaveBeenCalledTimes(2)
    expect(api.listQuotaResetApprovals).toHaveBeenCalledTimes(1)
    expect(api.listAdminQuotaResetRequests).toHaveBeenCalledTimes(1)

    await wrapper.get('[data-testid="quota-reset-tab-approvals"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="quota-reset-tab-admin"]').trigger('click')
    await flushPromises()

    expect(api.listQuotaResetApprovals).toHaveBeenCalledTimes(1)
    expect(api.listAdminQuotaResetRequests).toHaveBeenCalledTimes(2)
  })

  it('does not let a hidden mutation action block the newly visible queue', async () => {
    const api = await import('@/api/quotaReset') as any
    const pendingAction = deferred<any>()
    api.approveQuotaResetRequest.mockReturnValue(pendingAction.promise)
    const wrapper = await mountQuotaResetView()

    await wrapper.get('[data-testid="quota-reset-tab-approvals"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="quota-reset-approve-2"]').trigger('click')
    await wrapper.get('[data-testid="quota-reset-tab-mine"]').trigger('click')

    expect(wrapper.text()).toContain('Group Alpha')
    expect(wrapper.text()).not.toContain('Loading...')

    pendingAction.resolve({ data: { data: { ...approvalRequest, status: 'approved_reset_succeeded' } } })
    await flushPromises()

    expect(wrapper.text()).toContain('Group Alpha')
    expect(wrapper.text()).not.toContain('Loading...')
  })

  it('does not show decision actions to an earlier approver after the workflow advances', async () => {
    const api = await import('@/api/quotaReset') as any
    api.listQuotaResetApprovals.mockResolvedValue({
      data: {
        data: {
          items: [{
            ...approvalRequest,
            current_step: 1,
            resolved_approver_user_ids: [30],
            workflow_steps: [
              {
                ...approvalRequest.workflow_steps[0],
                status: 'approved',
                decision: {
                  actor_user_id: 20,
                  actor_display_name: 'user',
                  comment: 'Approved first step',
                  decided_at: '2026-07-15T01:00:00Z',
                },
              },
              { ...approvalRequest.workflow_steps[1], status: 'active' },
            ],
          }],
          page: 1,
          page_size: 20,
          total: 1,
        },
      },
    })

    const wrapper = await mountQuotaResetView()
    await wrapper.get('[data-testid="quota-reset-tab-approvals"]').trigger('click')

    expect(wrapper.find('[data-testid="quota-reset-approve-2"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="quota-reset-reject-2"]').exists()).toBe(false)
    await wrapper.get('[data-testid="quota-reset-row-2"]').trigger('click')
    expect(wrapper.text()).toContain('Approved first step')
  })

  it('updates the administrator notice when the dialog language changes', async () => {
    const api = await import('@/api/quotaReset') as any
    api.listAdminQuotaResetRequests.mockResolvedValue({ data: { data: { items: [approvalRequest], page: 1, page_size: 20, total: 1 } } })
    const wrapper = await mountQuotaResetView('admin', '/usage/quota-reset?queue=admin')
    await wrapper.get('[data-testid="quota-reset-approve-2"]').trigger('click')
    const dialog = wrapper.get('form[role="dialog"]')
    expect(dialog.text()).toContain('skips the remaining approvals')
    await setLocale('zh-CN')
    await flushPromises()
    expect(dialog.text()).toContain('管理员通过后立即发起重置，无需后续审批。')
  })

  it('shows no pending admin fallback after an administrator finishes the workflow', async () => {
    const api = await import('@/api/quotaReset') as any
    const completed = {
      ...approvalRequest,
      status: 'approved_reset_succeeded',
      current_step: 2,
      resolved_approver_user_ids: [],
      workflow_steps: [
        {
          ...approvalRequest.workflow_steps[0],
          status: 'approved',
          decision: { actor_user_id: 99, actor_display_name: 'admin', comment: 'Approved', decided_at: approvalRequest.updated_at },
        },
        { ...approvalRequest.workflow_steps[1], admin_fallback: true, status: 'satisfied_by_prior_approval', satisfied_by_step_number: 1 },
      ],
    }
    api.listAdminQuotaResetRequests.mockResolvedValue({ data: { data: { items: [completed], page: 1, page_size: 20, total: 1 } } })
    const wrapper = await mountQuotaResetView('admin', '/usage/quota-reset?queue=admin&request_id=2')
    const timeline = wrapper.get('[data-testid="quota-reset-workflow-timeline"]')
    expect(timeline.text()).toContain('Already satisfied')
    expect(timeline.text()).not.toContain('Admin fallback')
    expect(wrapper.find('[data-testid="quota-reset-approve-2"]').exists()).toBe(false)
  })

  it('loads processed approval history beyond the first API page', async () => {
    const api = await import('@/api/quotaReset') as any
    const firstPage = Array.from({ length: 100 }, (_, index) => ({
      ...approvalRequest,
      id: 1000 + index,
    }))
    const archivedRequest = {
      ...approvalRequest,
      id: 1100,
      group_name: 'Archived Group',
      status: 'approved_reset_succeeded',
    }
    api.listQuotaResetApprovals.mockImplementation((params?: { page?: number }) => Promise.resolve({
      data: {
        data: params?.page === 2
          ? { items: [archivedRequest], page: 2, page_size: 100, total: 101 }
          : { items: firstPage, page: 1, page_size: 100, total: 101 },
      },
    }))

    const wrapper = await mountQuotaResetView()
    await wrapper.get('[data-testid="quota-reset-tab-approvals"]').trigger('click')
    wrapper.findComponent({ name: 'ElSelect' }).vm.$emit('update:modelValue', 'processed')
    await flushPromises()

    expect(api.listQuotaResetApprovals).toHaveBeenCalledWith({ page: 2, page_size: 100 })
    expect(wrapper.text()).toContain('Archived Group')
  })

  it('shows actionable counts only for approval queues', async () => {
    const api = await import('@/api/quotaReset') as any
    api.listMyQuotaResetRequests.mockResolvedValue({ data: { data: { items: [mineRequest], page: 1, page_size: 20, total: 4 } } })
    api.listQuotaResetApprovals.mockResolvedValue({ data: { data: { items: [approvalRequest], page: 1, page_size: 20, total: 7 } } })
    api.listAdminQuotaResetRequests.mockResolvedValue({ data: { data: { items: [approvalRequest], page: 1, page_size: 20, total: 12 } } })

    const wrapper = await mountQuotaResetView('admin')

    expect(wrapper.find('[data-testid="quota-reset-tab-mine-count"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="quota-reset-tab-approvals-count"]').text()).toBe('2')
    expect(wrapper.get('[data-testid="quota-reset-tab-admin-count"]').text()).toBe('3')
  })

  it('expands workflow details inline from a compact approval row', async () => {
    const wrapper = await mountQuotaResetView()

    await wrapper.get('[data-testid="quota-reset-tab-approvals"]').trigger('click')
    const row = wrapper.get('[data-testid="quota-reset-row-2"]')
    expect(row.classes()).toContain('p-3')
    const layout = row.get('[data-testid="quota-reset-row-layout-2"]')
    expect(layout.classes()).toContain('xl:grid-cols-[minmax(0,1fr)_auto]')
    expect(layout.classes()).not.toContain('md:grid-cols-[minmax(0,1fr)_auto]')
    expect(row.get('[data-testid="quota-reset-reason-2"]').classes()).not.toContain('line-clamp-1')

    await row.trigger('click')
    expect(row.attributes('aria-expanded')).toBe('true')
    expect(row.classes()).toContain('bg-cyan-50')
    expect(row.find('[data-testid="quota-reset-inline-workflow-2"]').exists()).toBe(true)

    await row.trigger('click')
    expect(row.attributes('aria-expanded')).toBe('false')
    expect(row.find('[data-testid="quota-reset-inline-workflow-2"]').exists()).toBe(false)
  })

  it('shows a workflow toggle that expands and collapses from the keyboard', async () => {
    const wrapper = await mountQuotaResetView()

    await wrapper.get('[data-testid="quota-reset-tab-approvals"]').trigger('click')
    const row = wrapper.get('[data-testid="quota-reset-row-2"]')
    const toggle = row.get('[data-testid="quota-reset-workflow-toggle-2"]')
    expect(toggle.element.tagName).toBe('BUTTON')
    expect(toggle.attributes('type')).toBe('button')
    expect(toggle.text()).toBe('Approval progress')
    expect(toggle.attributes('aria-expanded')).toBe('false')

    await toggle.trigger('keydown', { key: 'Enter' })
    await toggle.trigger('keyup', { key: 'Enter' })
    toggle.element.dispatchEvent(new MouseEvent('click', { bubbles: true, detail: 0 }))
    await flushPromises()
    expect(toggle.attributes('aria-expanded')).toBe('true')
    expect(row.find('[data-testid="quota-reset-inline-workflow-2"]').exists()).toBe(true)

    await toggle.trigger('keydown', { key: ' ' })
    await toggle.trigger('keyup', { key: ' ' })
    toggle.element.dispatchEvent(new MouseEvent('click', { bubbles: true, detail: 0 }))
    await flushPromises()
    expect(toggle.attributes('aria-expanded')).toBe('false')
    expect(row.find('[data-testid="quota-reset-inline-workflow-2"]').exists()).toBe(false)
  })

  it('does not show approval badges for completed history when actionable counts are zero', async () => {
    const api = await import('@/api/quotaReset') as any
    const workItemsApi = await import('@/api/workItems') as any
    const succeededRequest = {
      ...mineRequest,
      requester_user_id: 99,
      requester_display_name: 'admin',
      requester_email: 'admin@example.com',
      status: 'approved_reset_succeeded',
    }
    api.listMyQuotaResetRequests.mockResolvedValue({ data: { data: { items: [succeededRequest], page: 1, page_size: 20, total: 1 } } })
    api.listQuotaResetApprovals.mockResolvedValue({ data: { data: { items: [succeededRequest], page: 1, page_size: 20, total: 1 } } })
    api.listAdminQuotaResetRequests.mockResolvedValue({ data: { data: { items: [succeededRequest], page: 1, page_size: 20, total: 1 } } })
    workItemsApi.getWorkItemCounts.mockResolvedValue({
      data: {
        data: {
          quota_reset_approval_count: 0,
          quota_reset_admin_count: 0,
          ai_access_setup_count: 0,
          offboarding_count: 0,
          total_count: 0,
        },
      },
    })

    const wrapper = await mountQuotaResetView('admin')

    expect(wrapper.find('[data-testid="quota-reset-tab-mine-count"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="quota-reset-tab-approvals-count"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="quota-reset-tab-admin-count"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('Group Alpha')

    await wrapper.get('[data-testid="quota-reset-tab-admin"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Group Alpha')
  })

  it('renders queue history without waiting for actionable counts', async () => {
    const workItemsApi = await import('@/api/workItems') as any
    const pendingCounts = deferred<any>()
    workItemsApi.getWorkItemCounts.mockReturnValue(pendingCounts.promise)

    const wrapper = await mountQuotaResetView('admin')

    expect(wrapper.text()).toContain('Group Alpha')

    pendingCounts.resolve({
      data: {
        data: {
          quota_reset_approval_count: 0,
          quota_reset_admin_count: 0,
          ai_access_setup_count: 0,
          offboarding_count: 0,
          total_count: 0,
        },
      },
    })
    await flushPromises()
  })

  it('keeps queue history available when actionable counts fail to load', async () => {
    const workItemsApi = await import('@/api/workItems') as any
    workItemsApi.getWorkItemCounts.mockRejectedValue(new Error('counts unavailable'))

    const wrapper = await mountQuotaResetView('admin')

    expect(wrapper.text()).toContain('Group Alpha')
    expect(wrapper.find('[data-testid="quota-reset-tab-approvals-count"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="quota-reset-tab-admin-count"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Failed to load quota reset requests')
  })

  it('separates queue switching from lighter status filters', async () => {
    const wrapper = await mountQuotaResetView('admin')

    expect(wrapper.find('[data-testid="usage-center-tabs"]').exists()).toBe(false)

    const queueSelector = wrapper.get('[data-testid="quota-reset-queue-selector"]')
    expect(queueSelector.classes()).toContain('min-w-0')
    expect(queueSelector.classes()).toContain('el-radio-group')
    expect(queueSelector.classes()).toContain('sm:!inline-grid')
    expect(queueSelector.classes()).not.toContain('sm:!inline-flex')
    expect(queueSelector.classes()).toContain('sm:w-80')
    expect(queueSelector.classes()).toContain('grid-cols-3')
    expect(wrapper.get('[data-testid="quota-reset-tab-approvals-count"]').classes()).not.toContain('!hidden')
    expect(wrapper.get('[data-testid="quota-reset-tab-admin-count"]').classes()).not.toContain('!hidden')
    for (const queue of ['mine', 'approvals', 'admin']) {
      const option = wrapper.get(`[data-testid="quota-reset-tab-${queue}"]`)
      expect(option.classes()).toContain('w-full')
      expect(option.classes()).toContain('quota-reset-queue-option')
    }
    expect((queueSelector.get('[data-testid="quota-reset-tab-mine"] input').element as HTMLInputElement).checked).toBe(true)

    const statusFilter = wrapper.get('[data-testid="quota-reset-status-filter"]')
    expect(statusFilter.classes()).toContain('el-select')
    expect(statusFilter.classes()).toContain('flex-1')
    expect(statusFilter.attributes('data-testid')).toBe('quota-reset-status-filter')
    expect(wrapper.text()).toContain('Status')
  })

  it('requires a decision comment and shows workflow history', async () => {
    const api = await import('@/api/quotaReset') as any
    const historicalRequest = {
      ...approvalRequest,
      current_step: 1,
      workflow_steps: [
        {
          ...approvalRequest.workflow_steps[0],
          status: 'approved',
          decision: {
            actor_user_id: 21,
            actor_display_name: 'Team Lead',
            comment: 'Initial department approved',
            decided_at: '2026-07-15T01:00:00Z',
          },
        },
        { ...approvalRequest.workflow_steps[1], status: 'active' },
      ],
    }
    api.listQuotaResetApprovals.mockResolvedValue({ data: { data: { items: [historicalRequest], page: 1, page_size: 20, total: 1 } } })
    const wrapper = await mountQuotaResetView()

    await wrapper.get('[data-testid="quota-reset-tab-approvals"]').trigger('click')
    await wrapper.get('[data-testid="quota-reset-row-2"]').trigger('click')
    expect(wrapper.find('[data-testid="quota-reset-workflow-timeline"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('Initial department approved')
    expect(wrapper.text()).toContain('Company / Security')

    await wrapper.get('[data-testid="quota-reset-approve-2"]').trigger('click')
    expect(wrapper.get('[data-testid="quota-reset-decision-confirm"]').attributes('disabled')).toBeDefined()
    expect(api.approveQuotaResetRequest).not.toHaveBeenCalled()
  })
})
