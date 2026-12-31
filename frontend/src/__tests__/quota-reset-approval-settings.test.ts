import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import QuotaResetApprovalSettings from '@/components/settings/QuotaResetApprovalSettings.vue'
import { setLocale } from '@/i18n'
import { listDirectoryDepartments, listDirectorySources } from '@/api/directory'
import type { AdminDepartmentOption } from '@/types'

const listOptions = vi.hoisted(() => vi.fn())
vi.mock('@/api/adminUsers', () => ({ listAdminUserDepartmentOptions: listOptions }))

const api = vi.hoisted(() => ({
  getQuotaResetApproverConfigs: vi.fn(),
  listQuotaResetApproverCandidates: vi.fn(),
  saveQuotaResetApproverConfigs: vi.fn(),
  getQuotaResetNotificationSettings: vi.fn(),
  updateQuotaResetNotificationSettings: vi.fn(),
  testQuotaResetNotificationSettings: vi.fn(),
}))
vi.mock('@/api/quotaReset', () => api)

vi.mock('@/api/directory', () => ({
  listDirectorySources: vi.fn(),
  listDirectoryDepartments: vi.fn(),
}))

const alpha: AdminDepartmentOption = { external_id: 'dept-alpha', name: 'Platform', display_path: 'Department Alpha / Platform' }
const beta: AdminDepartmentOption = { external_id: 'dept-beta', name: 'Platform', display_path: 'Department Beta / Platform' }
const replacement = { ...alpha, display_path: 'New Directory / Platform' }
const savedRow = {
  id: 8, directory_source_id: 2, department_external_id: replacement.external_id,
  department_display_path: replacement.display_path, approver_user_id: 19, enabled: false,
}
const newSource = { data: { data: { current_directory_source_id: 2, items: [savedRow] } } }

function departmentPage(items: AdminDepartmentOption[], page = 1, total = items.length) {
  return { data: { data: { items, page, page_size: 20, total, selected: null } } }
}

function unmatched(name: string) {
  return { data: { data: {
    items: [],
    unmatched_representatives: [{ directory_member_external_id: 'member-1', display_name: name }],
  } } }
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

async function openDepartments(wrapper: VueWrapper) {
  await wrapper.get('[data-testid="admin-department-picker-trigger"]').trigger('click')
  await flushPromises()
}

async function chooseDepartment(wrapper: VueWrapper, department: AdminDepartmentOption) {
  await openDepartments(wrapper)
  await wrapper.get(`[data-testid="admin-department-picker-option-${department.external_id}"]`).trigger('click')
  await flushPromises()
}

async function chooseApprover(wrapper: VueWrapper) {
  await chooseDepartment(wrapper, alpha)
  await openElementPlusSelect(wrapper, 'quota-reset-approver-select')
  await wrapper.get('[data-testid="quota-reset-approver-option-12"]').trigger('click')
  await flushPromises()
}

async function saveApprovers(wrapper: VueWrapper) {
  await wrapper.get('[data-testid="quota-reset-save-approvers"]').trigger('click')
  await flushPromises()
}

async function openElementPlusSelect(wrapper: ReturnType<typeof mount>, testId: string) {
  await wrapper.get(`[data-testid="${testId}"] .el-select__wrapper`).trigger('click')
  await flushPromises()
}

function elementPlusSelectInput(wrapper: ReturnType<typeof mount>, testId: string) {
  return wrapper.get(`[data-testid="${testId}"] input[role="combobox"]`)
}

function installMatchMedia(initialMatches: boolean) {
  const listeners = new Set<(event: { matches: boolean; media: string }) => void>()
  const mediaQuery = {
    matches: initialMatches,
    media: '(min-width: 1280px)',
    onchange: null,
    addEventListener: vi.fn((type: string, listener: (event: { matches: boolean; media: string }) => void) => {
      if (type === 'change') listeners.add(listener)
    }),
    removeEventListener: vi.fn((type: string, listener: (event: { matches: boolean; media: string }) => void) => {
      if (type === 'change') listeners.delete(listener)
    }),
    addListener: vi.fn(),
    removeListener: vi.fn(),
    dispatchEvent: vi.fn(() => true),
  }
  const matchMedia = vi.fn(() => mediaQuery)
  Object.defineProperty(window, 'matchMedia', { configurable: true, value: matchMedia })

  return {
    mediaQuery,
    matchMedia,
    change(matches: boolean) {
      mediaQuery.matches = matches
      for (const listener of listeners) listener({ matches, media: mediaQuery.media })
    },
  }
}

let matchMediaController: ReturnType<typeof installMatchMedia>

enableAutoUnmount(afterEach)
afterEach(() => { vi.useRealTimers() })

beforeEach(() => {
  setActivePinia(createPinia())
  setLocale('en-US')
  vi.resetAllMocks()
  listOptions.mockResolvedValue(departmentPage([alpha, beta]))
  matchMediaController = installMatchMedia(true)
  api.getQuotaResetApproverConfigs.mockResolvedValue({ data: { data: { current_directory_source_id: 1, items: [] } } })
  api.listQuotaResetApproverCandidates.mockResolvedValue({
    data: {
      data: {
        items: [
          {
            user_id: 12,
            username: 'lead-alpha',
            email: 'lead-alpha@example.com',
            display_name: 'Lead Alpha',
            directory_member_external_id: 'member-alpha-lead',
          },
        ],
      },
    },
  })
  api.saveQuotaResetApproverConfigs.mockResolvedValue({ data: { data: { current_directory_source_id: 1, items: [] } } })
  api.getQuotaResetNotificationSettings.mockResolvedValue({ data: { data: { enabled: false, channel: 'generic_webhook', url: '', auth_type: 'none' } } })
  api.updateQuotaResetNotificationSettings.mockResolvedValue({
    data: { data: { enabled: true, channel: 'wecom_group_robot', url: 'https://hooks.example.com/ai-efficiency', auth_type: 'none' } },
  })
  api.testQuotaResetNotificationSettings.mockResolvedValue({ data: { data: { message: 'ok' } } })
})

describe('QuotaResetApprovalSettings', () => {
  it('renders quota-reset policy actions with Element Plus controls', async () => {
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()

    expect(wrapper.get('[data-testid="quota-reset-save-approvers"]').classes()).toContain('el-button')
  })

  it('only reads a bounded first page on open and requires a real department', async () => {
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()

    expect(listOptions).not.toHaveBeenCalled()
    await openDepartments(wrapper)
    expect(listDirectoryDepartments).not.toHaveBeenCalled()
    expect(listDirectorySources).not.toHaveBeenCalled()
    expect(listOptions.mock.calls).toEqual([[{ page: 1, page_size: 20 }]])
    expect(wrapper.find('[data-testid="admin-department-picker-all"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="admin-department-picker-option-dept-alpha"]').text()).toContain(alpha.display_path)
    expect(wrapper.get('[data-testid="quota-reset-approver-select"]').classes()).toContain('el-select')
  })

  it('selects row 101 by ID and saves its full path alongside unchanged configs only on explicit save', async () => {
    const existing = {
      department_external_id: 'dept-other', department_display_path: 'Other / Finance',
      approver_user_id: 19, enabled: false,
    }
    const added = {
      department_external_id: beta.external_id, department_display_path: beta.display_path,
      approver_user_id: 12, enabled: true,
    }
    const current = { id: 7, ...existing }
    api.getQuotaResetApproverConfigs.mockResolvedValue({
      data: { data: { current_directory_source_id: 1, items: [current] } },
    })
    api.saveQuotaResetApproverConfigs.mockResolvedValueOnce({
      data: { data: { current_directory_source_id: 1, items: [current, { id: 8, ...added }] } },
    })
    const departments = Array.from({ length: 99 }, (_, i) => ({
      external_id: `dept-${i}`, name: `Group ${i}`, display_path: `Company / Group ${i}`,
    })).concat(alpha, beta)
    listOptions.mockImplementation(({ page }) => departmentPage(departments.slice(20 * (page - 1), 20 * page), page, 101))
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()
    await openDepartments(wrapper)
    expect(wrapper.get('[data-testid="quota-reset-department-select"]').findAll('[role="option"]')).toHaveLength(20)
    for (let page = 2; page <= 6; page++) {
      await wrapper.get('[data-testid="admin-department-picker-pagination"] button[aria-label="Go to next page"]').trigger('click')
      await flushPromises()
      expect(listOptions).toHaveBeenNthCalledWith(page, { page, page_size: 20 })
    }
    expect(api.listQuotaResetApproverCandidates).not.toHaveBeenCalled()
    const target = wrapper.get('[data-testid="admin-department-picker-option-dept-beta"]')
    expect(target.text()).toContain(beta.external_id)
    await target.trigger('click')
    await flushPromises()
    expect(listOptions).toHaveBeenCalledTimes(6)
    expect(api.listQuotaResetApproverCandidates.mock.calls).toEqual([[{
      source_id: 1, department_external_id: beta.external_id,
    }]])
    await openDepartments(wrapper)
    expect(wrapper.get('[data-testid="admin-department-picker-trigger"]').text()).toBe(beta.display_path)
    expect(wrapper.find('[data-testid="admin-department-picker-option-dept-beta"]').exists()).toBe(false)
    await wrapper.get('[data-testid="admin-department-picker-search"]').trigger('keydown', { key: 'Escape' })
    await openElementPlusSelect(wrapper, 'quota-reset-approver-select')
    await wrapper.get('[data-testid="quota-reset-approver-option-12"]').trigger('click')
    expect(api.saveQuotaResetApproverConfigs).not.toHaveBeenCalled()

    await wrapper.get('[data-testid="quota-reset-save-approvers"]').trigger('click')
    await flushPromises()
    expect(api.saveQuotaResetApproverConfigs.mock.calls).toEqual([[[existing, added], 'replace_all']])
    expect(wrapper.findAll('[data-approver-config-row]').map(row => row.text())).toEqual([
      expect.stringContaining(existing.department_display_path),
      expect.stringContaining(beta.display_path),
    ])
    expect(api.updateQuotaResetNotificationSettings).not.toHaveBeenCalled()
    expect(api.testQuotaResetNotificationSettings).not.toHaveBeenCalled()
    expect(listDirectoryDepartments).not.toHaveBeenCalled()
  })

  it('shows a settings load failure without a contradictory no-approvers state', async () => {
    api.getQuotaResetApproverConfigs.mockRejectedValueOnce(new Error('configs unavailable'))
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()

    expect(wrapper.text()).toContain('Failed to load quota reset approval settings')
    expect(wrapper.text()).not.toContain('No approver configs yet.')
    await saveApprovers(wrapper)
    expect(api.saveQuotaResetApproverConfigs).not.toHaveBeenCalled()
    await wrapper.get('[data-testid="quota-reset-reload-source"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="admin-department-picker-trigger"]').attributes('disabled')).toBeUndefined()
  })

  it('removes existing approver rows with explicit full replacement save', async () => {
    api.getQuotaResetApproverConfigs.mockResolvedValue({
      data: {
        data: {
          current_directory_source_id: 1,
          items: [
            {
              id: 7,
              directory_source_id: 1,
              department_external_id: 'dept-alpha',
              department_display_path: 'Department Alpha',
              approver_user_id: 12,
              approver_username: 'lead',
              approver_email: 'lead@example.com',
              enabled: true,
              created_at: '',
              updated_at: '',
            },
          ],
        },
      },
    })
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()

    expect(wrapper.text()).toContain('Department Alpha')
    expect(wrapper.find('input[aria-label="Display path"]').exists()).toBe(false)
    await wrapper.find('[data-testid="quota-reset-config-remove-7"]').trigger('click')
    await saveApprovers(wrapper)
    expect(api.getQuotaResetApproverConfigs).toHaveBeenCalledTimes(2)
    expect(api.saveQuotaResetApproverConfigs.mock.calls).toEqual([[[], 'replace_all']])
    await saveApprovers(wrapper)
    expect(api.saveQuotaResetApproverConfigs).toHaveBeenCalledTimes(1)
  })

  it('mounts one responsive approver-config representation without horizontal scrolling', async () => {
    api.getQuotaResetApproverConfigs.mockResolvedValueOnce({
      data: {
        data: {
          current_directory_source_id: 1,
          items: [
            {
              id: 7,
              directory_source_id: 1,
              department_external_id: 'dept-alpha',
              department_display_path: 'Department Alpha',
              approver_user_id: 12,
              approver_username: 'lead',
              approver_email: 'lead@example.com',
              enabled: true,
              created_at: '',
              updated_at: '',
            },
          ],
        },
      },
    })
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()

    expect(wrapper.find('[data-approver-config-list="desktop"]').exists()).toBe(true)
    expect(wrapper.find('[data-approver-config-list="mobile"]').exists()).toBe(false)
    expect(wrapper.get('[data-approver-config-list="desktop"]').findComponent({ name: 'ElTable' }).exists()).toBe(true)
    expect(wrapper.findAll('[data-approver-config-row]')).toHaveLength(1)
    expect(matchMediaController.matchMedia).toHaveBeenCalledWith('(min-width: 1280px)')

    matchMediaController.change(false)
    await wrapper.vm.$nextTick()

    expect(wrapper.find('[data-approver-config-list="desktop"]').exists()).toBe(false)
    expect(wrapper.find('[data-approver-config-list="mobile"]').exists()).toBe(true)
    expect(wrapper.findAll('[data-approver-config-row]')).toHaveLength(1)
    expect(wrapper.find('[data-approver-config-list="mobile"]').classes()).not.toContain('overflow-x-auto')
  })

  it('keeps webhook actions unavailable until a successful read and retries only that read', async () => {
    const pending = deferred<unknown>()
    api.getQuotaResetNotificationSettings.mockReturnValueOnce(pending.promise)
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()

    const save = '[data-testid="quota-reset-save-notification"]'
    expect(wrapper.find(save).exists()).toBe(false)
    expect(wrapper.find('[data-testid="quota-reset-webhook-enabled"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="admin-department-picker-trigger"]').attributes('disabled')).toBeUndefined()

    pending.reject(new Error('unavailable'))
    await flushPromises()
    expect(wrapper.find(save).exists()).toBe(false)
    expect(wrapper.text()).toContain('Failed to load Webhook notification')
    expect(wrapper.text()).not.toContain('Test webhook')
    expect(api.updateQuotaResetNotificationSettings).not.toHaveBeenCalled()

    await wrapper.get('[data-testid="quota-reset-webhook-error"] button').trigger('click')
    await flushPromises()
    expect(api.getQuotaResetNotificationSettings).toHaveBeenCalledTimes(2)
    expect(api.getQuotaResetApproverConfigs).toHaveBeenCalledTimes(1)
    expect(api.updateQuotaResetNotificationSettings).not.toHaveBeenCalled()
    expect(api.testQuotaResetNotificationSettings).not.toHaveBeenCalled()
    expect(wrapper.find(save).exists()).toBe(true)
    expect(wrapper.find('[data-testid="quota-reset-webhook-error"]').exists()).toBe(false)
  })

  it.each([
    null,
    {},
    { enabled: false, auth_type: 'none', channel: 'generic_webhook' },
    { enabled: true, auth_type: 'bearer_token', channel: 'generic_webhook', url: 'https://hooks.example.com/a' },
  ])(
    'does not turn a missing or partial webhook response into an editable disabled configuration (%j)',
    async (data) => {
      api.getQuotaResetNotificationSettings.mockResolvedValueOnce({ data: { data } })
      const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
      await flushPromises()
      expect(wrapper.find('[data-testid="quota-reset-save-notification"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="quota-reset-webhook-error"]').exists()).toBe(true)
    },
  )

  it('applies the saved webhook independently of a slow directory read and allows an explicit disable', async () => {
    const source = deferred<unknown>()
    api.getQuotaResetApproverConfigs.mockReturnValueOnce(source.promise)
    const saved = { enabled: true, channel: 'wecom_group_robot', url: 'https://hooks.example.com/a', auth_type: 'none' }
    api.getQuotaResetNotificationSettings.mockResolvedValueOnce({ data: { data: saved } })
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()

    const input = wrapper.get('input[data-testid="quota-reset-webhook-url"]')
    expect((input.element as HTMLInputElement).value).toBe(saved.url)
    await wrapper.get('[data-testid="quota-reset-webhook-enabled"]').trigger('click')
    await input.setValue('https://hooks.example.com/b')
    source.resolve(newSource)
    await flushPromises()
    await wrapper.get('[data-testid="quota-reset-save-notification"]').trigger('click')
    await flushPromises()
    expect(api.updateQuotaResetNotificationSettings).toHaveBeenCalledWith({
      ...saved, enabled: false, url: 'https://hooks.example.com/b', credential_id: null,
    })
  })

  it('ignores a pending webhook read after a session change', async () => {
    const pending = deferred<unknown>()
    api.getQuotaResetNotificationSettings.mockReturnValueOnce(pending.promise)
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()
    localStorage.setItem('token', 'test-other-session')
    pending.resolve({ data: { data: { enabled: true, channel: 'generic_webhook', url: 'https://hooks.example.com/a', auth_type: 'none' } } })
    await flushPromises()
    expect(wrapper.find('[data-testid="quota-reset-save-notification"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="quota-reset-webhook-url"]').exists()).toBe(false)
  })

  it('keeps save and test bound to the session that loaded the webhook', async () => {
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()
    localStorage.setItem('token', 'test-other-session')
    await wrapper.get('[data-testid="quota-reset-save-notification"]').trigger('click')
    await wrapper.findAll('button').find(button => button.text() === 'Test webhook')!.trigger('click')
    expect(api.updateQuotaResetNotificationSettings).not.toHaveBeenCalled()
    expect(api.testQuotaResetNotificationSettings).not.toHaveBeenCalled()
  })

  it.each(['success', 'failure'])('locks only the submitted webhook draft until save settles with %s', async result => {
    const pending = deferred<unknown>()
    api.updateQuotaResetNotificationSettings.mockReturnValueOnce(pending.promise)
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()
    const url = wrapper.get<HTMLInputElement>('input[data-testid="quota-reset-webhook-url"]')
    await url.setValue('https://hooks.example.com/draft')
    const save = wrapper.get('[data-testid="quota-reset-save-notification"]')
    await save.trigger('click')
    expect(url.element.disabled).toBe(true)
    expect(wrapper.get('[data-testid="quota-reset-webhook-enabled"]').classes()).toContain('is-disabled')
    expect(wrapper.get('[data-testid="admin-department-picker-trigger"]').attributes('disabled')).toBeUndefined()
    await save.trigger('click')
    expect(api.updateQuotaResetNotificationSettings).toHaveBeenCalledTimes(1)
    if (result === 'failure') pending.reject(new Error('failed'))
    else pending.resolve({ data: { data: api.updateQuotaResetNotificationSettings.mock.calls[0][0] } })
    await flushPromises()
    expect(url.element.disabled).toBe(false)
    expect(url.element.value).toBe('https://hooks.example.com/draft')
    await url.setValue('https://hooks.example.com/next')
    expect(url.element.value).toBe('https://hooks.example.com/next')
  })

  it('saves webhook settings without exposing credential secrets', async () => {
    const wrapper = mount(QuotaResetApprovalSettings, {
      props: {
        credentials: [
          {
            id: 1,
            name: 'Webhook token',
            description: '',
            kind: 'secret_text',
            usage_count: 0,
            summary: { preview: 'tes****oken' },
            created_at: '',
            updated_at: '',
          },
        ],
      },
    })
    await flushPromises()

    await wrapper.get('[data-testid="quota-reset-webhook-enabled"]').trigger('click')
    await wrapper.find('input[data-testid="quota-reset-webhook-url"]').setValue('https://hooks.example.com/ai-efficiency')
    await wrapper.find('button[data-testid="quota-reset-save-notification"]').trigger('click')
    await flushPromises()

    expect(api.updateQuotaResetNotificationSettings).toHaveBeenCalledWith(expect.objectContaining({
      enabled: true,
      channel: 'generic_webhook',
      url: 'https://hooks.example.com/ai-efficiency',
    }))
    expect(wrapper.text()).toContain('Webhook token')
    expect(wrapper.text()).toContain('tes****oken')
    expect(wrapper.text()).not.toContain('test-token')
  })

  it('does not render subscription group approval chain settings', async () => {
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()

    expect(wrapper.find('[data-testid="quota-reset-chain-group"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="quota-reset-chain-save"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Subscription group approval chains')
  })

  it('keeps audited non-teleported selectors outside native labels with accessible names', async () => {
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()

    const picker = wrapper.get('[data-testid="quota-reset-department-select"]')
    const trigger = picker.get('[data-testid="admin-department-picker-trigger"]')
    expect(picker.element.closest('label')).toBeNull()
    const labelID = trigger.attributes('aria-labelledby')?.split(' ')[0]
    expect(wrapper.get(`[id="${labelID}"]`).text()).toBe('Department')

    const auditedSelects = [
      ['quota-reset-webhook-channel', 'Channel'],
      ['quota-reset-webhook-auth-type', 'Auth type'],
      ['quota-reset-webhook-credential', 'Credential'],
    ] as const
    for (const [testID, accessibleName] of auditedSelects) {
      const select = wrapper.get(`[data-testid="${testID}"]`)
      expect(select.element.closest('label')).toBeNull()
      expect(select.get('input[role="combobox"]').attributes('aria-label')).toBe(accessibleName)
    }

    await openElementPlusSelect(wrapper, 'quota-reset-webhook-channel')
    await wrapper.get('[data-testid="quota-reset-webhook-channel-option-wecom"]').trigger('click')
    expect(elementPlusSelectInput(wrapper, 'quota-reset-webhook-channel').attributes('aria-expanded')).toBe('false')
  })

  it('shows backend webhook test failure reason', async () => {
    api.testQuotaResetNotificationSettings.mockRejectedValueOnce({
      response: {
        data: {
          message: 'webhook returned errcode 40008: invalid message type',
        },
      },
    })
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()

    const testButton = wrapper.findAll('button').find((button) => button.text() === 'Test webhook')
    expect(testButton).toBeTruthy()
    await testButton!.trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('webhook returned errcode 40008: invalid message type')
  })

  it('keeps the selected approver visible while filtering the opened picker', async () => {
    api.listQuotaResetApproverCandidates.mockResolvedValueOnce({
      data: {
        data: {
          items: [
            {
              user_id: 12,
              username: 'lead-alpha',
              email: 'lead-alpha@example.com',
              display_name: 'Lead Alpha',
              directory_member_external_id: 'member-alpha-lead',
              representative: true,
            },
            {
              user_id: 13,
              username: 'reviewer-beta',
              email: 'reviewer-beta@example.com',
              display_name: 'Reviewer Beta',
              directory_member_external_id: 'member-beta-reviewer',
              representative: false,
            },
          ],
        },
      },
    })
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()

    await chooseDepartment(wrapper, alpha)
    expect(wrapper.find('[data-testid="quota-reset-approver-ids"]').exists()).toBe(false)

    const picker = wrapper.get('[data-testid="quota-reset-approver-select"]')
    await openElementPlusSelect(wrapper, 'quota-reset-approver-select')
    await wrapper.get('[data-testid="quota-reset-approver-option-12"]').trigger('click')

    expect(elementPlusSelectInput(wrapper, 'quota-reset-approver-select').attributes('aria-expanded')).toBe('false')
    expect(picker.text()).toContain('Lead Alpha')
    expect(picker.text()).toContain('lead-alpha@example.com')
    expect(picker.text()).toContain('Representative')

    await openElementPlusSelect(wrapper, 'quota-reset-approver-select')
    await elementPlusSelectInput(wrapper, 'quota-reset-approver-select').setValue('beta')
    await flushPromises()
    expect(wrapper.find('[data-testid="quota-reset-approver-option-12"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="quota-reset-approver-option-13"]').exists()).toBe(true)
    expect(picker.text()).toContain('Lead Alpha')
    expect(picker.text()).toContain('Representative')

    await wrapper.find('[data-testid="quota-reset-save-approvers"]').trigger('click')
    await flushPromises()

    expect(api.listQuotaResetApproverCandidates).toHaveBeenCalledWith({
      source_id: 1,
      department_external_id: 'dept-alpha',
    })
    expect(api.saveQuotaResetApproverConfigs).toHaveBeenCalledWith([
      {
        department_external_id: 'dept-alpha',
        department_display_path: 'Department Alpha / Platform',
        approver_user_id: 12,
        enabled: true,
      },
    ], 'replace_all')
  })

  it('uses the backend-selected current directory source for candidates', async () => {
    api.getQuotaResetApproverConfigs.mockResolvedValue({
      data: { data: { current_directory_source_id: 2, items: [] } },
    })

    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()
    await chooseDepartment(wrapper, beta)

    expect(api.listQuotaResetApproverCandidates).toHaveBeenCalledWith({
      source_id: 2, department_external_id: beta.external_id,
    })
    expect(listDirectorySources).not.toHaveBeenCalled()
  })

  describe.each(['A → B', 'A → B → A'])('candidate changes for %s', (sequence) => {
    async function switchDepartment() {
      const first = deferred<ReturnType<typeof unmatched>>()
      api.listQuotaResetApproverCandidates.mockReturnValueOnce(first.promise)
      if (sequence === 'A → B → A') {
        api.listQuotaResetApproverCandidates.mockResolvedValueOnce(unmatched('Intermediate representative'))
      }
      const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
      await flushPromises()
      await chooseDepartment(wrapper, alpha)
      await chooseDepartment(wrapper, beta)
      if (sequence === 'A → B → A') await chooseDepartment(wrapper, alpha)
      return { wrapper, first }
    }

    it('keeps the latest eligible member when the first selection succeeds late', async () => {
      const { wrapper, first } = await switchDepartment()
      first.resolve(unmatched('Obsolete representative'))
      await flushPromises()
      await openElementPlusSelect(wrapper, 'quota-reset-approver-select')
      expect(wrapper.get('[data-testid="quota-reset-approver-option-12"]').text()).toContain('Lead Alpha')
      expect(wrapper.find('[data-testid="quota-reset-unmatched-representatives"]').exists()).toBe(false)
    })

    it('keeps the latest diagnostics when the first selection fails late', async () => {
      api.listQuotaResetApproverCandidates.mockResolvedValue(unmatched('Current representative'))
      const { wrapper, first } = await switchDepartment()
      first.reject(new Error('Obsolete failure'))
      await flushPromises()
      expect(wrapper.get('[data-testid="quota-reset-unmatched-representatives"]').text()).toContain('Current representative')
    })

    it('keeps loading until the current request settles', async () => {
      const current = deferred<ReturnType<typeof unmatched>>()
      api.listQuotaResetApproverCandidates.mockReturnValue(current.promise)
      const { wrapper, first } = await switchDepartment()
      first.resolve(unmatched('Obsolete representative'))
      await flushPromises()
      expect(wrapper.find('[data-testid="quota-reset-unmatched-representatives"]').exists()).toBe(false)
      expect(wrapper.text()).not.toContain('No active matched members')
      expect(elementPlusSelectInput(wrapper, 'quota-reset-approver-select').attributes('disabled')).toBeDefined()

      current.resolve(unmatched('Current representative'))
      await flushPromises()
      expect(wrapper.get('[data-testid="quota-reset-unmatched-representatives"]').text()).toContain('Current representative')
    })
  })

  it('disables browsing without a current source', async () => {
    api.getQuotaResetApproverConfigs.mockResolvedValueOnce({ data: { data: { items: [] } } })
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()
    expect(wrapper.get('[data-testid="admin-department-picker-trigger"]').attributes('disabled')).toBeDefined()
    await openDepartments(wrapper)
    expect(listOptions).not.toHaveBeenCalled()
    expect(api.listQuotaResetApproverCandidates).not.toHaveBeenCalled()
    await saveApprovers(wrapper)
    expect(api.saveQuotaResetApproverConfigs).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('Cannot verify the directory source')
    await setLocale('zh-CN')
    expect(wrapper.text()).toContain('无法确认当前组织来源')
  })

  it('clears the previous member on candidate failure and lets the same department retry', async () => {
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()
    await chooseDepartment(wrapper, alpha)
    await openElementPlusSelect(wrapper, 'quota-reset-approver-select')
    await wrapper.get('[data-testid="quota-reset-approver-option-12"]').trigger('click')

    api.listQuotaResetApproverCandidates.mockRejectedValueOnce(new Error('unavailable'))
    await chooseDepartment(wrapper, beta)
    expect(wrapper.text()).toContain('Failed to load approvers')
    expect(wrapper.text()).not.toContain('No active matched members')
    expect(wrapper.text()).not.toContain('Lead Alpha')
    expect(elementPlusSelectInput(wrapper, 'quota-reset-approver-select').attributes('disabled')).toBeDefined()

    await chooseDepartment(wrapper, beta)
    expect(api.listQuotaResetApproverCandidates).toHaveBeenCalledTimes(3)
    expect(wrapper.text()).not.toContain('Failed to load approvers')
    expect(elementPlusSelectInput(wrapper, 'quota-reset-approver-select').attributes('disabled')).toBeUndefined()
    expect(api.saveQuotaResetApproverConfigs).not.toHaveBeenCalled()
  })

  it('only reports no matches for a successful empty candidate list', async () => {
    api.listQuotaResetApproverCandidates
      .mockResolvedValueOnce({ data: {} })
      .mockResolvedValueOnce({ data: { data: { items: [] } } })
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()
    await chooseDepartment(wrapper, alpha)
    expect(wrapper.text()).toContain('Failed to load approvers')
    expect(wrapper.text()).not.toContain('No active matched members')
    await chooseDepartment(wrapper, alpha)
    expect(wrapper.text()).toContain('No active matched members')
    expect(wrapper.text()).not.toContain('Failed to load approvers')
  })

  it('discards a page from a new source before opening it over an empty configuration', async () => {
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()
    api.getQuotaResetApproverConfigs.mockResolvedValue(newSource)
    listOptions.mockResolvedValue(departmentPage([replacement]))
    await openDepartments(wrapper)
    await saveApprovers(wrapper)
    expect(api.saveQuotaResetApproverConfigs).not.toHaveBeenCalled()
    expect(api.listQuotaResetApproverCandidates).not.toHaveBeenCalled()
    expect(wrapper.get('[data-approver-config-row]').text()).toContain(replacement.display_path)
    expect(wrapper.text()).toContain('Directory source changed')
    expect(wrapper.find('[data-testid="admin-department-picker-menu"]').exists()).toBe(false)
    expect(listOptions).toHaveBeenCalledTimes(1)
  })

  it('invalidates a pending candidate and a page when the source changes during paging', async () => {
    const previous = deferred<ReturnType<typeof unmatched>>()
    const oldPage = deferred<ReturnType<typeof departmentPage>>()
    api.listQuotaResetApproverCandidates.mockReturnValueOnce(previous.promise)
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()
    await chooseDepartment(wrapper, alpha)
    listOptions.mockResolvedValueOnce(departmentPage([alpha], 1, 21)).mockReturnValueOnce(oldPage.promise)
    await openDepartments(wrapper)
    await wrapper.get('[data-testid="admin-department-picker-pagination"] button[aria-label="Go to next page"]').trigger('click')
    await flushPromises()
    api.getQuotaResetApproverConfigs.mockResolvedValue(newSource)
    oldPage.resolve(departmentPage([beta], 2, 21))
    await flushPromises()
    expect(wrapper.get('[data-testid="admin-department-picker-trigger"]').text()).toBe('Select department')
    expect(wrapper.find('[data-testid="admin-department-picker-menu"]').exists()).toBe(false)
    expect(listOptions).toHaveBeenCalledTimes(3)

    listOptions.mockResolvedValueOnce(departmentPage([replacement]))
    await chooseDepartment(wrapper, replacement)
    previous.resolve(unmatched('Obsolete representative'))
    await flushPromises()
    expect(api.listQuotaResetApproverCandidates).toHaveBeenLastCalledWith({
      source_id: 2, department_external_id: alpha.external_id,
    })
    expect(wrapper.get('[data-testid="admin-department-picker-trigger"]').text()).toBe(replacement.display_path)
    expect(wrapper.text()).not.toContain('Obsolete representative')
    expect(elementPlusSelectInput(wrapper, 'quota-reset-approver-select').attributes('disabled')).toBeUndefined()
  })

  it('rechecks the source after displaying an option and before requesting its candidates', async () => {
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()
    await openDepartments(wrapper)
    api.getQuotaResetApproverConfigs.mockResolvedValue(newSource)
    await wrapper.get('[data-testid="admin-department-picker-option-dept-alpha"]').trigger('click')
    await flushPromises()
    expect(api.listQuotaResetApproverCandidates).not.toHaveBeenCalled()
    expect(wrapper.get('[data-testid="admin-department-picker-trigger"]').text()).toBe('Select department')
    expect(wrapper.get('[data-approver-config-row]').text()).toContain(replacement.display_path)
  })

  it('recovers a source change rejected by the candidate endpoint without reporting no matches', async () => {
    const pending = deferred<ReturnType<typeof unmatched>>()
    api.listQuotaResetApproverCandidates.mockReturnValueOnce(pending.promise)
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()
    await chooseDepartment(wrapper, alpha)
    api.getQuotaResetApproverConfigs.mockResolvedValue(newSource)
    pending.reject({ response: { status: 422 } })
    await flushPromises()
    await saveApprovers(wrapper)
    expect(wrapper.text()).not.toContain('No active matched members')
    expect(wrapper.text()).toContain('Directory source changed')
    expect(api.saveQuotaResetApproverConfigs).not.toHaveBeenCalled()
  })

  it('blocks replace_all if the source has changed after selection', async () => {
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()
    await chooseApprover(wrapper)
    api.getQuotaResetApproverConfigs.mockResolvedValue(newSource)
    await saveApprovers(wrapper)
    expect(api.saveQuotaResetApproverConfigs).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('Directory source changed')
    expect(wrapper.get('[data-approver-config-row]').text()).toContain(replacement.display_path)
    expect(wrapper.text()).not.toContain('Lead Alpha')
  })

  it('keeps local changes to existing approvers across same-source reads', async () => {
    api.getQuotaResetApproverConfigs.mockImplementation(async () => ({
      data: { data: { current_directory_source_id: 2, items: [{ ...savedRow }] } },
    }))
    api.saveQuotaResetApproverConfigs.mockResolvedValueOnce(newSource)
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()
    await wrapper.get('[data-approver-config-list="desktop"] .el-switch').trigger('click')
    await openDepartments(wrapper)
    await wrapper.get('[data-testid="admin-department-picker-search"]').trigger('keydown', { key: 'Escape' })
    await saveApprovers(wrapper)
    expect(api.saveQuotaResetApproverConfigs.mock.calls).toEqual([[[{
      department_external_id: replacement.external_id, department_display_path: replacement.display_path,
      approver_user_id: 19, enabled: true,
    }], 'replace_all']])
  })

  it('does not issue a pending save after leaving the settings panel', async () => {
    const pending = deferred<typeof newSource>()
    api.getQuotaResetApproverConfigs.mockResolvedValue(newSource)
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()
    await wrapper.get('[data-testid="quota-reset-config-remove-8"]').trigger('click')
    api.getQuotaResetApproverConfigs.mockReturnValueOnce(pending.promise)
    await saveApprovers(wrapper)
    expect(api.saveQuotaResetApproverConfigs).not.toHaveBeenCalled()
    wrapper.unmount()
    pending.resolve(newSource)
    await flushPromises()
    expect(api.saveQuotaResetApproverConfigs).not.toHaveBeenCalled()
  })

  it('never writes after a failed source check and preserves same-source edits on retry', async () => {
    api.getQuotaResetApproverConfigs.mockResolvedValue(newSource)
    const restored = { data: { data: { ...departmentPage([]).data.data, selected: replacement } } }
    const pending = deferred<typeof restored>()
    listOptions.mockResolvedValueOnce(departmentPage([replacement])).mockReturnValueOnce(pending.promise)
    api.saveQuotaResetApproverConfigs.mockResolvedValueOnce(newSource)
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()
    await wrapper.get('[data-testid="quota-reset-config-remove-8"]').trigger('click')
    await chooseApprover(wrapper)
    api.getQuotaResetApproverConfigs.mockRejectedValueOnce(new Error('source unavailable'))
    await saveApprovers(wrapper)
    expect(api.saveQuotaResetApproverConfigs).not.toHaveBeenCalled()
    expect(wrapper.get('[data-testid="quota-reset-save-approvers"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-testid="admin-department-picker-trigger"]').attributes('disabled')).toBeDefined()
    await wrapper.get('[data-testid="quota-reset-reload-source"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-approver-config-row]').exists()).toBe(false)
    expect(listOptions).toHaveBeenLastCalledWith({ selected_id: alpha.external_id, page: 1, page_size: 20 })
    await openDepartments(wrapper)
    await wrapper.get('[data-testid="admin-department-picker-search"]').trigger('keydown', { key: 'Escape' })
    pending.resolve(restored)
    await flushPromises()
    expect(listOptions).toHaveBeenCalledTimes(2)
    expect(wrapper.get('[data-testid="admin-department-picker-trigger"]').text()).toBe(replacement.display_path)
    expect(api.saveQuotaResetApproverConfigs).not.toHaveBeenCalled()
    await saveApprovers(wrapper)
    expect(api.saveQuotaResetApproverConfigs.mock.calls).toEqual([[[{
      department_external_id: alpha.external_id, department_display_path: replacement.display_path,
      approver_user_id: 12, enabled: true,
    }], 'replace_all']])
    expect(api.getQuotaResetNotificationSettings).toHaveBeenCalledTimes(1)
  })

  describe('source checks while restoring a selected department', () => {
    const row = { ...savedRow, id: 9, approver_user_id: 12, enabled: true }
    const saved = { data: { data: { current_directory_source_id: 2, items: [row] } } }
    const otherSource = { data: { data: { current_directory_source_id: 1, items: [] } } }
    const restored = { data: { data: { ...departmentPage([]).data.data, selected: replacement } } }
    const save = '[data-testid="quota-reset-save-approvers"]'
    const retry = '[data-testid="quota-reset-reload-source"]'
    const trigger = '[data-testid="admin-department-picker-trigger"]'

    async function failFirstSave() {
      api.getQuotaResetApproverConfigs.mockResolvedValue(newSource)
      listOptions.mockResolvedValue(departmentPage([replacement]))
      const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
      await flushPromises()
      await wrapper.get('[data-testid="quota-reset-config-remove-8"]').trigger('click')
      await chooseApprover(wrapper)
      api.getQuotaResetApproverConfigs.mockRejectedValueOnce(new Error('offline'))
      await saveApprovers(wrapper)
      expect(api.saveQuotaResetApproverConfigs).not.toHaveBeenCalled()
      expect(wrapper.get(save).attributes('disabled')).toBeDefined()
      return wrapper
    }

    async function retryEditedDraft() {
      const wrapper = await failFirstSave()
      const check = deferred<typeof newSource>()
      listOptions.mockResolvedValueOnce(restored)
      api.getQuotaResetApproverConfigs.mockResolvedValueOnce(newSource).mockReturnValueOnce(check.promise)
      await wrapper.get(retry).trigger('click')
      await flushPromises()
      expect(listOptions).toHaveBeenLastCalledWith({ selected_id: replacement.external_id, page: 1, page_size: 20 })
      expect(api.getQuotaResetApproverConfigs).toHaveBeenCalledTimes(6)
      expect(wrapper.get(save).attributes('disabled')).toBeUndefined()
      return { wrapper, check }
    }

    it.each(['failure', 'different source', 'missing source', 'same source', 'failure after PUT'])(
      'keeps a newer save authoritative when an old label check settles with %s', async outcome => {
        const { wrapper, check } = await retryEditedDraft()
        const put = deferred<typeof saved>()
        api.saveQuotaResetApproverConfigs.mockReturnValueOnce(put.promise)
        await saveApprovers(wrapper)
        expect(api.saveQuotaResetApproverConfigs.mock.calls).toEqual([[[{
          department_external_id: replacement.external_id, department_display_path: replacement.display_path,
          approver_user_id: 12, enabled: true,
        }], 'replace_all']])
        if (outcome === 'failure after PUT') {
          put.resolve(saved)
          await flushPromises()
        }
        if (outcome === 'different source') check.resolve(otherSource)
        else if (outcome === 'same source') check.resolve(newSource)
        else if (outcome === 'missing source') check.resolve({ data: { data: { current_directory_source_id: 0, items: [] } } })
        else check.reject(new Error('late label check'))
        await flushPromises()
        if (outcome !== 'failure after PUT') {
          expect(wrapper.get(trigger).text()).not.toBe(replacement.display_path)
          expect(wrapper.get(save).attributes('disabled')).toBeDefined()
          put.resolve(saved)
          await flushPromises()
        }
        expect(wrapper.find(retry).exists()).toBe(false)
        expect(wrapper.text()).toContain('Approver configs saved')
        expect(wrapper.get('[data-approver-config-row]').text()).toContain(replacement.display_path)
        expect(wrapper.text()).toContain('User #12')
        expect(wrapper.get(trigger).text()).toBe('Select department')
        expect(wrapper.get(save).attributes('disabled')).toBeDefined()
        expect(api.getQuotaResetApproverConfigs).toHaveBeenCalledTimes(7)
        expect(listOptions).toHaveBeenCalledTimes(2)
        await chooseDepartment(wrapper, replacement)
        expect(wrapper.get(save).attributes('disabled')).toBeDefined()
        await saveApprovers(wrapper)
        expect(api.saveQuotaResetApproverConfigs).toHaveBeenCalledTimes(1)
      },
    )

    it('reserves the save even when an old check has queued its completion before the next render', async () => {
      const { wrapper, check } = await retryEditedDraft()
      api.saveQuotaResetApproverConfigs.mockResolvedValueOnce(saved)
      check.reject(new Error('old offline'))
      await Promise.resolve()
      await saveApprovers(wrapper)
      expect(api.saveQuotaResetApproverConfigs).toHaveBeenCalledTimes(1)
      expect(wrapper.find(retry).exists()).toBe(false)
      expect(wrapper.text()).toContain('User #12')
    })

    it('allows only the pending save check to decide whether the source changed', async () => {
      const { wrapper, check } = await retryEditedDraft()
      const current = deferred<typeof newSource>()
      api.getQuotaResetApproverConfigs.mockReturnValueOnce(current.promise)
      await saveApprovers(wrapper)
      check.reject(new Error('old offline'))
      await flushPromises()
      expect(wrapper.find(retry).exists()).toBe(false)
      expect(wrapper.get(save).attributes('disabled')).toBeDefined()
      current.resolve(otherSource)
      await flushPromises()
      expect(wrapper.text()).toContain('Directory source changed')
      expect(wrapper.get(trigger).text()).toBe('Select department')
      expect(api.saveQuotaResetApproverConfigs).not.toHaveBeenCalled()
    })

    it('stays blocked after a new check fails until an explicit retry, even if the old check succeeds', async () => {
      const { wrapper, check } = await retryEditedDraft()
      api.getQuotaResetApproverConfigs.mockResolvedValueOnce({ data: {} })
      await saveApprovers(wrapper)
      check.resolve(newSource)
      await flushPromises()
      expect(wrapper.get(save).attributes('disabled')).toBeDefined()
      listOptions.mockResolvedValueOnce(restored)
      await wrapper.get(retry).trigger('click')
      await flushPromises()
      expect(wrapper.get(trigger).text()).toBe(replacement.display_path)
      expect(wrapper.get(save).attributes('disabled')).toBeUndefined()
      expect(api.saveQuotaResetApproverConfigs).not.toHaveBeenCalled()
    })

    it('keeps the draft after a failed PUT without reviving a late label check', async () => {
      const { wrapper, check } = await retryEditedDraft()
      api.saveQuotaResetApproverConfigs.mockRejectedValueOnce(new Error('save unavailable'))
      await saveApprovers(wrapper)
      check.resolve(otherSource)
      await flushPromises()
      expect(wrapper.text()).not.toContain('Directory source changed')
      expect(wrapper.get(save).attributes('disabled')).toBeUndefined()
      expect(api.saveQuotaResetApproverConfigs).toHaveBeenCalledTimes(1)
      api.saveQuotaResetApproverConfigs.mockResolvedValueOnce(saved)
      await saveApprovers(wrapper)
      expect(api.saveQuotaResetApproverConfigs.mock.calls[1]).toEqual(api.saveQuotaResetApproverConfigs.mock.calls[0])
      expect(wrapper.text()).toContain('User #12')
      expect(wrapper.get(save).attributes('disabled')).toBeDefined()
    })

    it('discards an option response that arrives during the PUT before it can start another source read', async () => {
      const wrapper = await failFirstSave()
      const page = deferred<typeof restored>()
      const put = deferred<typeof saved>()
      listOptions.mockReturnValueOnce(page.promise)
      await wrapper.get(retry).trigger('click')
      await flushPromises()
      api.saveQuotaResetApproverConfigs.mockReturnValueOnce(put.promise)
      await saveApprovers(wrapper)
      expect(api.saveQuotaResetApproverConfigs).toHaveBeenCalledTimes(1)
      expect(api.getQuotaResetApproverConfigs).toHaveBeenCalledTimes(6)
      page.resolve(restored)
      await flushPromises()
      expect(api.getQuotaResetApproverConfigs).toHaveBeenCalledTimes(6)
      put.resolve(saved)
      await flushPromises()
      expect(wrapper.text()).toContain('User #12')
      expect(wrapper.get(save).attributes('disabled')).toBeDefined()
    })

    it.each([0, 300])('keeps a new search loading when a label check fails %i ms after input', async delay => {
      const { wrapper, check } = await retryEditedDraft()
      vi.useFakeTimers()
      await openDepartments(wrapper)
      const search = wrapper.get('[data-testid="admin-department-picker-search"]')
      const page = deferred<ReturnType<typeof departmentPage>>()
      listOptions.mockReturnValueOnce(page.promise)
      await search.setValue('beta')
      await vi.advanceTimersByTimeAsync(delay)
      check.reject(new Error('obsolete label check'))
      await flushPromises()
      expect(wrapper.find(retry).exists()).toBe(false)
      expect(wrapper.find('[data-testid="admin-department-picker-empty"]').exists()).toBe(false)
      await vi.advanceTimersByTimeAsync(300 - delay)
      expect(listOptions).toHaveBeenCalledTimes(3)
      expect(listOptions).toHaveBeenLastCalledWith({ q: 'beta', page: 1, page_size: 20 })
      page.resolve(departmentPage([beta]))
      await flushPromises()
      await wrapper.get('[data-testid="admin-department-picker-option-dept-beta"]').trigger('click')
      await flushPromises()
      expect(wrapper.get(trigger).text()).toBe(beta.display_path)
      expect(api.listQuotaResetApproverCandidates).toHaveBeenLastCalledWith({ source_id: 2, department_external_id: beta.external_id })
      expect(api.saveQuotaResetApproverConfigs).not.toHaveBeenCalled()
    })

    it.each(['failure', 'different source', 'success'])(
      'does not let a late label check (%s) change the new search or its cache', async outcome => {
        const { wrapper, check } = await retryEditedDraft()
        vi.useFakeTimers()
        await openDepartments(wrapper)
        const search = wrapper.get('[data-testid="admin-department-picker-search"]')
        const fresh = { ...replacement, display_path: 'Updated / Platform' }
        listOptions.mockResolvedValueOnce(departmentPage([fresh]))
        await search.setValue('updated')
        await vi.advanceTimersByTimeAsync(300)
        const option = '[data-testid="admin-department-picker-option-dept-alpha"]'
        expect(wrapper.get(option).text()).toContain(fresh.display_path)
        if (outcome === 'failure') check.reject(new Error('old offline'))
        else check.resolve(outcome === 'success' ? newSource : otherSource)
        await flushPromises()
        expect(wrapper.find(retry).exists()).toBe(false)
        expect(wrapper.get(option).text()).toContain(fresh.display_path)
        expect(wrapper.get(trigger).text()).toBe(fresh.display_path)
        expect(api.getQuotaResetApproverConfigs).toHaveBeenCalledTimes(7)
        await wrapper.get(option).trigger('click')
        await flushPromises()
        expect(wrapper.get(trigger).text()).toBe(fresh.display_path)
        expect(api.listQuotaResetApproverCandidates).toHaveBeenCalledTimes(2)
        expect(api.saveQuotaResetApproverConfigs).not.toHaveBeenCalled()
      },
    )
  })

  it('does not accept or cache the selected option when the source check fails', async () => {
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()
    await openDepartments(wrapper)
    api.getQuotaResetApproverConfigs.mockRejectedValueOnce(new Error('source unavailable'))
    await wrapper.get('[data-testid="admin-department-picker-option-dept-alpha"]').trigger('click')
    await flushPromises()
    expect(api.listQuotaResetApproverCandidates).not.toHaveBeenCalled()
    expect(wrapper.get('[data-testid="admin-department-picker-trigger"]').text()).toBe('Select department')
    expect(wrapper.find('[data-testid="quota-reset-reload-source"]').exists()).toBe(true)
    expect(wrapper.text()).not.toContain('No active matched members')
  })

  it('invalidates in-flight candidates on a failed page check without inventing an empty result on retry', async () => {
    const pending = deferred<ReturnType<typeof unmatched>>()
    api.listQuotaResetApproverCandidates.mockReturnValueOnce(pending.promise)
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()
    await chooseDepartment(wrapper, alpha)
    api.getQuotaResetApproverConfigs.mockRejectedValueOnce(new Error('offline'))
    await openDepartments(wrapper)
    expect(wrapper.find('[data-testid="admin-department-picker-menu"]').exists()).toBe(false)
    await wrapper.get('[data-testid="quota-reset-reload-source"]').trigger('click')
    await flushPromises()
    pending.resolve(unmatched('Obsolete representative'))
    await flushPromises()
    expect(wrapper.text()).not.toContain('Obsolete representative')
    expect(wrapper.text()).not.toContain('No active matched members')
    expect(wrapper.get('[data-testid="admin-department-picker-trigger"]').text()).toBe('Select department')
    await chooseDepartment(wrapper, beta)
    expect(elementPlusSelectInput(wrapper, 'quota-reset-approver-select').attributes('disabled')).toBeUndefined()
  })

  it('does not publish a stale source check after a newer department choice', async () => {
    const check = deferred<typeof newSource>()
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()
    await openDepartments(wrapper)
    api.getQuotaResetApproverConfigs.mockReturnValueOnce(check.promise)
    await wrapper.get('[data-testid="admin-department-picker-option-dept-alpha"]').trigger('click')
    await chooseDepartment(wrapper, beta)
    check.resolve(newSource)
    await flushPromises()
    expect(api.listQuotaResetApproverCandidates.mock.calls).toEqual([[{
      source_id: 1, department_external_id: beta.external_id,
    }]])
    expect(wrapper.get('[data-testid="admin-department-picker-trigger"]').text()).toBe(beta.display_path)
  })

  it.each([
    { current_directory_source_id: 1 },
    { current_directory_source_id: 1, items: newSource.data.data.items },
  ])('rejects missing or mixed-source approver rows during save validation', async (data) => {
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()
    await chooseApprover(wrapper)
    api.getQuotaResetApproverConfigs.mockResolvedValueOnce({ data: { data } })
    await saveApprovers(wrapper)
    expect(api.saveQuotaResetApproverConfigs).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="quota-reset-reload-source"]').exists()).toBe(true)
  })

  it('does not apply a stale source check from a previous query', async () => {
    vi.useFakeTimers()
    const pending = deferred<typeof newSource>()
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()
    api.getQuotaResetApproverConfigs.mockReturnValueOnce(pending.promise)
    await openDepartments(wrapper)
    expect(wrapper.find('[data-testid="admin-department-picker-option-dept-alpha"]').exists()).toBe(false)
    await wrapper.get('[data-testid="admin-department-picker-search"]').setValue('Platform')
    await vi.advanceTimersByTimeAsync(300)
    pending.resolve(newSource)
    await flushPromises()
    expect(wrapper.find('[data-testid="admin-department-picker-option-dept-alpha"]').exists()).toBe(true)
    expect(wrapper.text()).not.toContain('Directory source changed')
  })

  it('invalidates drafts and cached paths when the save readback reports a new source', async () => {
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()
    await chooseApprover(wrapper)
    api.saveQuotaResetApproverConfigs.mockResolvedValueOnce(newSource)
    await saveApprovers(wrapper)
    expect(api.saveQuotaResetApproverConfigs).toHaveBeenCalledTimes(1)
    expect(wrapper.get('[data-testid="admin-department-picker-trigger"]').text()).toBe('Select department')
    expect(wrapper.text()).toContain('Directory source changed')
    expect(wrapper.text()).not.toContain('Approver configs saved')
    expect(wrapper.get('[data-approver-config-row]').text()).toContain(replacement.display_path)
  })

  it('filters member picker options after opening the dropdown', async () => {
    api.listQuotaResetApproverCandidates.mockResolvedValueOnce({
      data: {
        data: {
          items: [
            {
              user_id: 12,
              username: 'lead-alpha',
              email: 'lead-alpha@example.com',
              display_name: 'Lead Alpha',
              directory_member_external_id: 'member-alpha-lead',
              representative: true,
            },
            {
              user_id: 13,
              username: 'reviewer-beta',
              email: 'reviewer-beta@example.com',
              display_name: 'Reviewer Beta',
              directory_member_external_id: 'member-beta-reviewer',
              representative: false,
            },
          ],
        },
      },
    })
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()
    await chooseDepartment(wrapper, alpha)
    await openElementPlusSelect(wrapper, 'quota-reset-approver-select')
    await elementPlusSelectInput(wrapper, 'quota-reset-approver-select').setValue('beta')
    await flushPromises()

    expect(wrapper.find('[data-testid="quota-reset-approver-option-12"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="quota-reset-approver-option-13"]').exists()).toBe(true)
  })

  it('keeps the latest filtered departments when the initial unfiltered request resolves later', async () => {
    vi.useFakeTimers()
    const unfiltered = deferred<ReturnType<typeof departmentPage>>()
    listOptions.mockReturnValueOnce(unfiltered.promise).mockResolvedValueOnce(departmentPage([beta]))
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()

    await openDepartments(wrapper)
    await wrapper.get('[data-testid="admin-department-picker-search"]').setValue('Platform')
    await vi.advanceTimersByTimeAsync(300)
    expect(listOptions).toHaveBeenLastCalledWith({ q: 'Platform', page: 1, page_size: 20 })
    expect(wrapper.find('[data-testid="admin-department-picker-option-dept-beta"]').exists()).toBe(true)

    unfiltered.resolve(departmentPage([alpha]))
    await flushPromises()
    expect(wrapper.find('[data-testid="admin-department-picker-option-dept-beta"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="admin-department-picker-option-dept-alpha"]').exists()).toBe(false)
  })

  it('explains when directory representatives are not matched to local users', async () => {
    api.listQuotaResetApproverCandidates.mockResolvedValueOnce({
      data: {
        data: {
          items: [],
          unmatched_representatives: [
            {
              directory_member_external_id: 'member-alpha-lead',
              display_name: 'Lead Alpha',
              email: 'lead-alpha@example.com',
            },
          ],
        },
      },
    })
    const wrapper = mount(QuotaResetApprovalSettings, { props: { credentials: [] } })
    await flushPromises()

    await chooseDepartment(wrapper, alpha)
    expect(wrapper.text()).toContain('Directory representatives not matched to local login users: 1')
    expect(wrapper.text()).toContain('Lead Alpha')
    expect(wrapper.text()).toContain('lead-alpha@example.com')
  })
})
