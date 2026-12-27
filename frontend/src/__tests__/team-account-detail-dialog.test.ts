import { beforeEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { setLocale } from '@/i18n'
import { ElMessage, ElMessageBox, type MessageBoxData } from 'element-plus'
import { useAuthStore } from '@/stores/auth'
import TeamAccountDetailDialog from '@/components/team-accounts/TeamAccountDetailDialog.vue'
import TeamAccountUserPicker from '@/components/team-accounts/TeamAccountUserPicker.vue'

vi.mock('@/api/teamAccounts', () => ({
  syncTeamAccountRelayName: vi.fn(),
  getTeamAccount: vi.fn(),
  getTeamAccountUsage: vi.fn(),
  listTeamAccountEvents: vi.fn(),
  revealTeamAccountCredentials: vi.fn(),
  createTeamAccountKey: vi.fn(),
  revokeTeamAccountKey: vi.fn(),
  addTeamAccountManager: vi.fn(),
  removeTeamAccountManager: vi.fn(),
  getAdminTeamAccount: vi.fn(),
  getAdminTeamAccountUsage: vi.fn(),
  listAdminTeamAccountEvents: vi.fn(),
  revealAdminTeamAccountCredentials: vi.fn(),
  createAdminTeamAccountKey: vi.fn(),
  revokeAdminTeamAccountKey: vi.fn(),
  addAdminTeamAccountManager: vi.fn(),
  removeAdminTeamAccountManager: vi.fn(),
}))

const detail = {
  id: 6,
  name: 'test',
  department_external_id: '123',
  department_display_path: 'Example / Platform',
  relay_username: 'team-123',
  relay_email: 'team-123@invalid.account',
  owner_user_id: 447,
  owner_username: 'alice',
  owner_email: 'alice@example.com',
  status: 'active',
  created_at: '2026-11-05T10:00:00Z',
  keys: [],
  managers: [
    { user_id: 447, username: 'alice', email: 'alice@example.com', role: 'owner' },
    { user_id: 448, username: 'bob', email: 'bob@example.com', role: 'manager' },
  ],
  available_groups: [{ id: 10, name: 'Group Alpha', platform: 'composite' }],
}

async function mountAs(userID: number, mode: 'user' | 'admin' = 'user') {
  // Teleported dialogs from earlier tests would otherwise answer the body queries.
  document.body.innerHTML = ''
  const pinia = createPinia()
  setActivePinia(pinia)
  const auth = useAuthStore()
  auth.user = { id: userID, username: 'u', email: 'u@example.com', role: 'user' } as any
  const api = await import('@/api/teamAccounts')
  vi.mocked(api.getTeamAccount).mockResolvedValue({ data: { code: 0, data: detail } } as any)
  vi.mocked(api.getAdminTeamAccount).mockResolvedValue({ data: { code: 0, data: detail } } as any)
  vi.mocked(api.getTeamAccountUsage).mockResolvedValue({ data: { code: 0, data: { total_tokens: 0, total_cost: 0, days: [], keys: [] } } } as any)
  vi.mocked(api.getAdminTeamAccountUsage).mockResolvedValue({ data: { code: 0, data: { total_tokens: 0, total_cost: 0, days: [], keys: [] } } } as any)
  vi.mocked(api.listTeamAccountEvents).mockResolvedValue({ data: { code: 0, data: { items: [] } } } as any)
  vi.mocked(api.listAdminTeamAccountEvents).mockResolvedValue({ data: { code: 0, data: { items: [] } } } as any)
  const wrapper = mount(TeamAccountDetailDialog, {
    props: { modelValue: true, accountId: 6, surface: mode === 'user' ? 'account' : 'admin' },
    global: {
      plugins: [pinia],
      config: { errorHandler: (error: unknown) => { console.error('RENDER ERROR', error) } },
    },
    attachTo: document.body,
  })
  await flushPromises()
  const body = new DOMWrapper(document.body)
  return { wrapper, api, body }
}

describe('TeamAccountDetailDialog permissions', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    void setLocale('zh-CN')
  })

  it.each(['user', 'admin'] as const)('opens and refreshes the %s dialog without fetching hidden usage', async (mode) => {
    const { api, body, wrapper } = await mountAs(mode === 'user' ? 447 : 1, mode)
    const readDetail = mode === 'user' ? api.getTeamAccount : api.getAdminTeamAccount
    expect(readDetail).toHaveBeenCalledTimes(1)
    await body.get('[data-testid="team-account-detail-refresh"]').trigger('click')
    await flushPromises()
    expect(readDetail).toHaveBeenCalledTimes(2)
    expect(api.getTeamAccountUsage).not.toHaveBeenCalled()
    expect(api.getAdminTeamAccountUsage).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('shows managers the account without keys, usage or audit in user mode', async () => {
    const { body } = await mountAs(448)
    expect(body.find('[data-testid="team-account-keys"]').exists()).toBe(false)
    expect(body.find('[data-testid="team-account-usage"]').exists()).toBe(false)
    expect(body.find('[data-testid="team-account-events"]').exists()).toBe(false)
    expect(body.find('[data-testid="team-account-managers"]').exists()).toBe(true)
    expect(body.find('[data-testid="team-account-transfer"]').exists()).toBe(false)
    expect(body.find('[data-testid="team-account-add-manager"]').exists()).toBe(false)
    expect(body.find('[data-testid="team-account-sync-relay-name"]').exists()).toBe(false)
    expect(body.find('[data-testid="team-account-remove-manager-448"]').exists()).toBe(false)
  })

  it('keeps an inactive account readable on the administrator console', async () => {
    const { body, api, wrapper } = await mountAs(1, 'admin')
    vi.mocked(api.getAdminTeamAccount).mockResolvedValueOnce({
      data: { data: { ...detail, status: 'suspended' } },
    } as any)
    await body.get('[data-testid="team-account-detail-refresh"]').trigger('click')
    await flushPromises()
    expect(api.getAdminTeamAccount).toHaveBeenCalledTimes(2)
    expect(body.find('[data-testid="team-account-detail-summary"]').exists()).toBe(true)
    expect(body.find('[data-testid="team-account-transfer"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('shows owner-only controls to the owner', async () => {
    const { body } = await mountAs(447)
    expect(body.find('[data-testid="team-account-transfer"]').exists()).toBe(true)
    expect(body.find('[data-testid="team-account-add-manager"]').exists()).toBe(true)
    expect(body.find('[data-testid="team-account-remove-manager-448"]').exists()).toBe(true)
  })

  it.each(['user', 'admin'] as const)('syncs the Relay name on the %s surface without changing the login', async (mode) => {
    const { api, body } = await mountAs(mode === 'user' ? 447 : 1, mode)
    const confirm = vi.spyOn(ElMessageBox, 'confirm').mockRejectedValueOnce('cancel').mockResolvedValueOnce('confirm' as MessageBoxData)
    vi.mocked(api.syncTeamAccountRelayName).mockResolvedValue({
      data: { code: 0, data: { display_name: 'Example / Platform (team-123)', updated: true } },
    } as any)
    const button = body.get('[data-testid="team-account-sync-relay-name"]')
    await button.trigger('click')
    await flushPromises()
    expect(api.syncTeamAccountRelayName).not.toHaveBeenCalled()
    await button.trigger('click')
    await flushPromises()
    expect(api.syncTeamAccountRelayName).toHaveBeenCalledWith(6, mode === 'user' ? 'account' : 'admin', expect.any(Function))
    expect(body.get('[data-testid="team-account-detail-summary"] code').text()).toBe('team-123')
    expect(body.get('[data-testid="team-account-relay-display-name"]').text()).toContain('Example / Platform (team-123)')
    confirm.mockRestore()
  })

  it('reports that a person is already a manager instead of claiming success', async () => {
    const { wrapper, body, api } = await mountAs(447)
    vi.mocked(api.addTeamAccountManager).mockResolvedValue({ data: { code: 0, data: { added: false } } } as any)
    const success = vi.spyOn(ElMessage, 'success')
    const picker = wrapper.findComponent(TeamAccountUserPicker)
    picker.vm.$emit('update:modelValue', 448)
    await flushPromises()
    await body.get('[data-testid="team-account-add-manager"]').trigger('click')
    await flushPromises()

    expect(api.addTeamAccountManager).toHaveBeenCalledWith(6, 448, expect.any(Function))
    expect(success).toHaveBeenCalledWith('该用户已经是管理员')
    success.mockRestore()
  })

})
