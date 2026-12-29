import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'
import { ElDialog } from 'element-plus'
import SettingsView from '@/views/SettingsView.vue'
import { setLocale } from '@/i18n'
import { cleanupTeleportedContent, withTeleportedContent } from './helpers/teleport'

const createDefaultProvidersResponse = () => ({
  data: {
    data: {
      items: [],
      total: 0,
    },
  },
})

const createDefaultRelayProvidersResponse = () => ({
  data: {
    data: [],
  },
})

const createDefaultSystemVersionResponse = () => ({
  data: {
    data: {
      version: { version: 'v0.4.0', commit: 'abc1234', build_time: '2026-04-08T12:00:00Z' },
      check_enabled: true,
      latest_release: { version: 'v0.5.0', url: 'https://example.com/v0.5.0' },
      update_available: false,
    },
  },
})

function installMatchMedia(initialMatches: boolean) {
  const listeners = new Set<(event: { matches: boolean; media: string }) => void>()
  const addEventListener = vi.fn((type: string, listener: (event: { matches: boolean; media: string }) => void) => {
    if (type === 'change') listeners.add(listener)
  })
  const removeEventListener = vi.fn((type: string, listener: (event: { matches: boolean; media: string }) => void) => {
    if (type === 'change') listeners.delete(listener)
  })
  const mediaQuery = {
    matches: initialMatches,
    media: '(min-width: 768px)',
    onchange: null,
    addEventListener,
    removeEventListener,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    dispatchEvent: vi.fn(() => true),
  }
  const matchMedia = vi.fn((_query: string) => mediaQuery)
  Object.defineProperty(window, 'matchMedia', {
    configurable: true,
    value: matchMedia,
  })

  return {
    matchMedia,
    addEventListener,
    removeEventListener,
    change(matches: boolean) {
      mediaQuery.matches = matches
      for (const listener of Array.from(listeners)) {
        listener({ matches, media: mediaQuery.media })
      }
    },
  }
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((done, fail) => {
    resolve = done
    reject = fail
  })
  return { promise, resolve, reject }
}

vi.mock('@/api/scmProvider', () => ({
  listProviders: vi.fn(),
  createProvider: vi.fn(),
  updateProvider: vi.fn(),
  deleteProvider: vi.fn(),
}))

vi.mock('@/api/relayProvider', () => ({
  listRelayProviders: vi.fn(),
  createRelayProvider: vi.fn(),
  updateRelayProvider: vi.fn(),
  deleteRelayProvider: vi.fn(),
}))

vi.mock('@/api/credential', () => ({
  listCredentials: vi.fn(),
  createCredential: vi.fn(),
  updateCredential: vi.fn(),
  deleteCredential: vi.fn(),
}))

vi.mock('@/api/system', () => ({
  getSystemVersion: vi.fn(),
  checkSystemUpdate: vi.fn(),
}))

vi.mock('@/api/client', () => ({
  default: {
    get: vi.fn(),
    put: vi.fn(),
    post: vi.fn(),
  },
}))

vi.mock('@/api/directory', () => ({
  listDirectorySources: vi.fn(),
  listDirectoryDepartments: vi.fn(),
  createDirectorySource: vi.fn(),
  updateDirectorySource: vi.fn(),
  validateDirectorySource: vi.fn(),
  listDirectoryRuns: vi.fn(),
  previewDirectorySource: vi.fn(),
  startDirectoryRun: vi.fn(),
  getDirectoryRun: vi.fn(),
}))

vi.mock('@/api/quotaReset', () => ({
  getQuotaResetApproverConfigs: vi.fn(),
  listQuotaResetApproverCandidates: vi.fn(),
  saveQuotaResetApproverConfigs: vi.fn(),
  getQuotaResetNotificationSettings: vi.fn(),
  updateQuotaResetNotificationSettings: vi.fn(),
  testQuotaResetNotificationSettings: vi.fn(),
}))

vi.mock('@/api/auth', () => ({
  login: vi.fn(),
  getMe: vi.fn(),
  devLogin: vi.fn(),
}))

async function resetApiMocks() {
  const scmProvider = await import('@/api/scmProvider') as any
  scmProvider.listProviders.mockReset().mockResolvedValue(createDefaultProvidersResponse())
  scmProvider.createProvider.mockReset().mockResolvedValue({ data: { data: { id: 1 } } })
  scmProvider.updateProvider.mockReset().mockResolvedValue({ data: { data: { id: 1 } } })
  scmProvider.deleteProvider.mockReset().mockResolvedValue({ data: { data: null } })

  const relayProvider = await import('@/api/relayProvider') as any
  relayProvider.listRelayProviders.mockReset().mockResolvedValue(createDefaultRelayProvidersResponse())
  relayProvider.createRelayProvider.mockReset().mockResolvedValue({ data: { data: { id: 1 } } })
  relayProvider.updateRelayProvider.mockReset().mockResolvedValue({ data: { data: { id: 1 } } })
  relayProvider.deleteRelayProvider.mockReset().mockResolvedValue({ data: { data: null } })

  const credentialApi = await import('@/api/credential') as any
  credentialApi.listCredentials.mockReset().mockResolvedValue({
    data: {
      data: [
        {
          id: 12,
          name: 'GitHub PAT',
          description: '',
          kind: 'secret_text',
          usage_count: 0,
          summary: {},
          created_at: '2026-01-01T00:00:00Z',
          updated_at: '2026-01-01T00:00:00Z',
        },
      ],
    },
  })
  credentialApi.createCredential.mockReset().mockResolvedValue({ data: { data: { id: 11 } } })
  credentialApi.updateCredential.mockReset().mockResolvedValue({ data: { data: { id: 11 } } })
  credentialApi.deleteCredential.mockReset().mockResolvedValue({ data: { data: null } })

  const systemApi = await import('@/api/system') as any
  systemApi.getSystemVersion.mockReset().mockResolvedValue(createDefaultSystemVersionResponse())
  systemApi.checkSystemUpdate.mockReset().mockResolvedValue({
    data: {
      data: {
        version: { version: 'v0.4.0', commit: 'abc1234', build_time: '2026-04-08T12:00:00Z' },
        check_enabled: true,
        checked: true,
        update_available: true,
        latest_release: { version: 'v0.5.0', url: 'https://example.com/v0.5.0' },
      },
    },
  })

  const directoryApi = await import('@/api/directory') as any
  directoryApi.listDirectorySources.mockReset().mockResolvedValue({ data: { data: { items: [] } } })
  directoryApi.listDirectoryDepartments.mockReset().mockResolvedValue({ data: { data: { items: [] } } })
  directoryApi.createDirectorySource.mockReset().mockResolvedValue({ data: { data: { id: 1 } } })
  directoryApi.updateDirectorySource.mockReset().mockResolvedValue({ data: { data: { id: 1 } } })
  directoryApi.validateDirectorySource.mockReset().mockResolvedValue({ data: { data: { valid: true, issues: [] } } })
  directoryApi.listDirectoryRuns.mockReset().mockResolvedValue({
    data: {
      data: {
        items: [],
        total: 0,
        page: 0,
        page_size: 20,
        latest_active_run: null,
      },
    },
  })
  directoryApi.previewDirectorySource.mockReset().mockResolvedValue({ data: { data: { id: 1, status: 'completed' } } })
  directoryApi.startDirectoryRun.mockReset().mockResolvedValue({ data: { data: { id: 2, status: 'completed' } } })
  directoryApi.getDirectoryRun.mockReset().mockResolvedValue({ data: { data: null } })

  const client = (await import('@/api/client')).default as any
  client.get.mockReset().mockResolvedValue({
    data: { data: { url: '', base_dn: '', bind_dn: '', user_filter: '', tls: false } },
  })
  client.put.mockReset().mockResolvedValue({ data: { data: {} } })
  client.post.mockReset().mockResolvedValue({ data: { data: {} } })

  const quotaResetApi = await import('@/api/quotaReset') as any
  quotaResetApi.getQuotaResetApproverConfigs.mockReset().mockResolvedValue({ data: { data: { items: [] } } })
  quotaResetApi.listQuotaResetApproverCandidates.mockReset().mockResolvedValue({ data: { data: { items: [], unmatched_representatives: [] } } })
  quotaResetApi.saveQuotaResetApproverConfigs.mockReset().mockResolvedValue({ data: { data: { items: [] } } })
  quotaResetApi.getQuotaResetNotificationSettings.mockReset().mockResolvedValue({ data: { data: { enabled: false, channel: 'generic_webhook', url: '', auth_type: 'none' } } })
  quotaResetApi.updateQuotaResetNotificationSettings.mockReset().mockResolvedValue({ data: { data: { enabled: false, channel: 'generic_webhook', url: '', auth_type: 'none' } } })
  quotaResetApi.testQuotaResetNotificationSettings.mockReset().mockResolvedValue({ data: { data: { message: 'ok' } } })

  const authApi = await import('@/api/auth') as any
  authApi.login.mockReset().mockResolvedValue({ data: { data: null } })
  authApi.getMe.mockReset().mockResolvedValue({ data: { data: {} } })
  authApi.devLogin.mockReset().mockResolvedValue({ data: { data: null } })

}

function createTestRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: { template: '<div>Home</div>' } },
      { path: '/settings', component: SettingsView },
      { path: '/login', component: { template: '<div>Login</div>' } },
      { path: '/repos', component: { template: '<div>Repos</div>' } },
      { path: '/sessions', component: { template: '<div>Sessions</div>' } },
    ],
  })
}

async function mountSettings(overrides?: { providers?: any[]; relayProviders?: any[]; credentials?: any[]; systemVersion?: any }, path = '/settings') {
  const { listProviders } = await import('@/api/scmProvider')
  const { listRelayProviders } = await import('@/api/relayProvider')
  const { listCredentials } = await import('@/api/credential')
  const { getSystemVersion } = await import('@/api/system')

  if (overrides?.providers) {
    ;(listProviders as any).mockResolvedValue({
      data: { data: { items: overrides.providers, total: overrides.providers.length } },
    })
  }
  if (overrides?.relayProviders) {
    ;(listRelayProviders as any).mockResolvedValue({ data: { data: overrides.relayProviders } })
  }
  if (overrides?.credentials) {
    ;(listCredentials as any).mockResolvedValue({ data: { data: overrides.credentials } })
  }
  if (overrides?.systemVersion) {
    ;(getSystemVersion as any).mockResolvedValue({ data: { data: overrides.systemVersion } })
  }

  const router = createTestRouter()
  await router.push(path)
  await router.isReady()

  const wrapper = withTeleportedContent(mount(SettingsView, {
    global: { plugins: [createPinia(), router] },
  }))

  await vi.dynamicImportSettled()
  await flushPromises()
  await wrapper.vm.$nextTick()

  return wrapper
}

async function openSettingsSection(wrapper: any, section: string) {
  const tab = wrapper.find(`[data-testid="settings-tab-${section}"]`)
  if (tab.exists()) {
    await tab.trigger('click')
  } else {
    const labels: Record<string, string> = {
      'ai-services': 'AI Services',
      'code-platforms': 'Code Platforms',
      'organization-login': 'Organization & Login',
      'deployment-runtime': 'Deployment & Runtime',
      'advanced-credentials': 'Advanced Credentials',
    }
    await selectElementPlusOption(wrapper, 'settings-section-select', labels[section])
  }
  await vi.dynamicImportSettled()
  await flushPromises()
}

async function selectElementPlusOption(wrapper: any, testId: string, label: string) {
  await wrapper.get(`[data-testid="${testId}"] .el-select__wrapper`).trigger('click')
  await flushPromises()
  const teleportedOptions = Array.from(document.body.querySelectorAll<HTMLElement>('.el-select-dropdown__item'))
    .filter((item) => item.textContent === label)
  const option = wrapper.findAll('.el-select-dropdown__item').find((item: any) => item.text() === label)
    ?? teleportedOptions[teleportedOptions.length - 1]
  if (!option) throw new Error(`Element Plus option ${label} was not rendered`)
  if ('trigger' in option) {
    await option.trigger('click')
  } else {
    option.click()
  }
  await flushPromises()
}

describe('SettingsView', () => {
  beforeEach(async () => {
    cleanupTeleportedContent()
    installMatchMedia(true)
    setActivePinia(createPinia())
    setLocale('en-US')
    await resetApiMocks()
  })

  it.each(['ai-services', 'code-platforms', 'advanced-credentials', 'deployment-runtime'])(
    'shows a recoverable read failure instead of configuration facts in %s', async section => {
      const reads = {
        'ai-services': (await import('@/api/relayProvider')).listRelayProviders,
        'code-platforms': (await import('@/api/scmProvider')).listProviders,
        'advanced-credentials': (await import('@/api/credential')).listCredentials,
        'deployment-runtime': (await import('@/api/system')).getSystemVersion,
      }
      const read = vi.mocked(reads[section as keyof typeof reads])
      read.mockRejectedValueOnce({ response: { status: 503 } })
      const wrapper = await mountSettings({ credentials: [] }, '/settings?section=' + section)
      const panel = wrapper.get('#settings-panel-' + section)
      expect.soft(panel.find('.el-empty').exists()).toBe(false)
      if (section === 'deployment-runtime') {
        expect.soft(panel.find('[data-testid="deployment-update-check-status"]').text()).toBe('unknown')
      }
      expect(panel.find('.el-alert--error').exists()).toBe(true)
      await panel.get('.el-alert button').trigger('click')
      await flushPromises()
      expect(read).toHaveBeenCalledTimes(2)
      expect(panel.find('.el-alert--error').exists()).toBe(false)
      expect(panel.find(section === 'deployment-runtime' ? '[data-testid="deployment-update-check-status"]' : '.el-empty').exists()).toBe(true)
    },
  )

  it('resolves same-route section changes, history and late reads without replacing unrelated query keys', async () => {
    const old = deferred<any>()
    const { listRelayProviders } = await import('@/api/relayProvider')
    vi.mocked(listRelayProviders).mockReturnValueOnce(old.promise)
    const wrapper = await mountSettings(undefined, '/settings?ref=test')
    const router = wrapper.vm.$router
    await router.push('/settings?ref=test&section=code-platforms')
    await vi.dynamicImportSettled()
    expect(wrapper.find('#settings-panel-code-platforms').exists()).toBe(true)
    router.back()
    await flushPromises()
    await vi.dynamicImportSettled()
    old.reject({ response: { status: 503 } })
    await flushPromises()
    expect(wrapper.find('[data-testid="settings-empty-ai-services"]').exists()).toBe(true)
    await openSettingsSection(wrapper, 'deployment-runtime')
    expect(router.currentRoute.value.query).toEqual({ ref: 'test', section: 'deployment-runtime' })
    await router.push('/settings?section=constructor')
    await vi.dynamicImportSettled()
    expect(wrapper.find('#settings-panel-ai-services').exists()).toBe(true)
  })

  it('keeps the configuration dialog closed until the credential list is available', async () => {
    const { listCredentials } = await import('@/api/credential')
    vi.mocked(listCredentials).mockRejectedValueOnce({ response: { status: 503 } })
    const wrapper = await mountSettings(undefined, '/settings?section=code-platforms')
    await wrapper.get('[data-testid="settings-empty-add-platform"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="code-platform-dialog"]').exists()).toBe(false)
    await wrapper.get('.el-alert button').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="code-platform-dialog"]').exists()).toBe(true)
  })

  it('does not show an editable blank LDAP configuration when reading it fails', async () => {
    const client = (await import('@/api/client')).default
    let failLDAP = true
    vi.mocked(client.get).mockImplementation(async path => {
      if (path === '/admin/settings/ldap' && failLDAP) {
        failLDAP = false
        throw { response: { status: 503 } }
      }
      return { data: { data: {} } }
    })
    const wrapper = await mountSettings(undefined, '/settings?section=organization-login')
    expect(wrapper.find('#ldap-tls').exists()).toBe(false)
    await wrapper.get('.el-alert--error button').trigger('click')
    await flushPromises()
    expect(wrapper.find('#ldap-tls').exists()).toBe(true)
    expect(client.put).not.toHaveBeenCalled()
  })

  it('keeps a successful write separate from a failed list refresh and retries only the read', async () => {
    const { listRelayProviders, updateRelayProvider } = await import('@/api/relayProvider')
    const wrapper = await mountSettings({
      relayProviders: [{ id: 1, name: 'alpha', display_name: 'Alpha', base_url: 'https://relay.example.com', enabled: true }],
    })
    vi.mocked(listRelayProviders).mockRejectedValueOnce({ response: { status: 503 } })
    await wrapper.get('[data-testid="relay-provider-edit-1"]').trigger('click')
    await flushPromises()
    await wrapper.findAll('button').find(button => button.text() === 'Update Service Endpoint')!.trigger('click')
    await flushPromises()
    expect(wrapper.find('.el-empty').exists()).toBe(false)
    await wrapper.get('.el-alert--error button').trigger('click')
    await flushPromises()
    expect(updateRelayProvider).toHaveBeenCalledTimes(1)
    expect(listRelayProviders).toHaveBeenCalledTimes(3)
  })

  it('does not let a delayed provider save close a new dialog', async () => {
    const { updateRelayProvider } = await import('@/api/relayProvider')
    const saving = deferred<any>()
    vi.mocked(updateRelayProvider).mockReturnValueOnce(saving.promise)
    const wrapper = await mountSettings({
      relayProviders: [1, 2].map(id => ({ id, name: 'relay-' + id, display_name: 'Relay ' + id, base_url: 'https://relay.example.com' })),
    })
    await wrapper.get('[data-testid="relay-provider-edit-1"]').trigger('click')
    await flushPromises()
    await wrapper.findAll('button').find(button => button.text() === 'Update Service Endpoint')!.trigger('click')
    await wrapper.findAll('button').find(button => button.text() === 'Cancel')!.trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="relay-provider-edit-2"]').trigger('click')
    await flushPromises()
    await wrapper.get('input[name="relay-provider-display-name"]').setValue('Beta')
    saving.resolve({ data: { data: { id: 1 } } })
    await flushPromises()
    expect(wrapper.getComponent(ElDialog).props('modelValue')).toBe(true)
    expect((wrapper.get('input[name="relay-provider-display-name"]').element as HTMLInputElement).value).toBe('Beta')
    expect(updateRelayProvider).toHaveBeenCalledTimes(1)
  })

  it('accepts the successful null slice emitted by an empty Relay directory', async () => {
    const { listRelayProviders } = await import('@/api/relayProvider')
    vi.mocked(listRelayProviders).mockResolvedValueOnce({ data: { data: null } } as any)
    const wrapper = await mountSettings()
    expect(wrapper.find('[data-testid="settings-empty-ai-services"]').exists()).toBe(true)
  })

  it('loads only Relay providers for the default section', async () => {
    const { listProviders } = await import('@/api/scmProvider')
    const { listRelayProviders } = await import('@/api/relayProvider')
    const { listCredentials } = await import('@/api/credential')
    const { getSystemVersion } = await import('@/api/system')
    const { listDirectorySources } = await import('@/api/directory')
    const { getQuotaResetApproverConfigs } = await import('@/api/quotaReset')
    const client = (await import('@/api/client')).default as any

    await mountSettings()

    expect(listRelayProviders).toHaveBeenCalledTimes(1)
    expect(listProviders).not.toHaveBeenCalled()
    expect(listCredentials).not.toHaveBeenCalled()
    expect(getSystemVersion).not.toHaveBeenCalled()
    expect(listDirectorySources).not.toHaveBeenCalled()
    expect(getQuotaResetApproverConfigs).not.toHaveBeenCalled()
    expect(client.get).not.toHaveBeenCalledWith('/admin/settings/ldap')
  })

  it('falls back to AI Services for prototype-key section queries', async () => {
    const { listProviders } = await import('@/api/scmProvider')
    const { listRelayProviders } = await import('@/api/relayProvider')

    const wrapper = await mountSettings(undefined, '/settings?section=constructor')

    expect(wrapper.get('[data-testid="settings-tab-ai-services"]').element.closest('[role="tab"]')?.getAttribute('aria-selected')).toBe('true')
    expect(wrapper.text()).toContain('Add Service Endpoint')
    expect(wrapper.text()).not.toContain('Relay Provider')
    expect(wrapper.text()).not.toContain('DB-backed relay')
    expect(listRelayProviders).toHaveBeenCalledTimes(1)
    expect(listProviders).not.toHaveBeenCalled()
  })

  it('loads only the directly linked section and its owned requests', async () => {
    const { listProviders } = await import('@/api/scmProvider')
    const { listRelayProviders } = await import('@/api/relayProvider')
    const { listCredentials } = await import('@/api/credential')
    const { getSystemVersion } = await import('@/api/system')
    const { listDirectorySources } = await import('@/api/directory')
    const { getQuotaResetApproverConfigs, getQuotaResetNotificationSettings } = await import('@/api/quotaReset')
    const client = (await import('@/api/client')).default as any

    await mountSettings(undefined, '/settings?section=code-platforms')
    expect(listProviders).toHaveBeenCalledTimes(1)
    expect(listCredentials).not.toHaveBeenCalled()
    expect(listRelayProviders).not.toHaveBeenCalled()
    expect(getSystemVersion).not.toHaveBeenCalled()

    await resetApiMocks()
    await mountSettings(undefined, '/settings?section=deployment-runtime')
    expect(getSystemVersion).toHaveBeenCalledTimes(1)
    expect(listProviders).not.toHaveBeenCalled()
    expect(listRelayProviders).not.toHaveBeenCalled()
    expect(listCredentials).not.toHaveBeenCalled()

    await resetApiMocks()
    await mountSettings(undefined, '/settings?section=advanced-credentials')
    expect(listCredentials).toHaveBeenCalledTimes(1)
    expect(listProviders).not.toHaveBeenCalled()
    expect(listRelayProviders).not.toHaveBeenCalled()
    expect(getSystemVersion).not.toHaveBeenCalled()

    await resetApiMocks()
    await mountSettings(undefined, '/settings?section=organization-login')
    expect(client.get).toHaveBeenCalledWith('/admin/settings/ldap')
    expect(listCredentials).toHaveBeenCalledTimes(1)
    expect(listDirectorySources).toHaveBeenCalledTimes(1)
    expect(getQuotaResetApproverConfigs).toHaveBeenCalledTimes(1)
    expect(getQuotaResetNotificationSettings).toHaveBeenCalledTimes(1)
    expect(listProviders).not.toHaveBeenCalled()
    expect(listRelayProviders).not.toHaveBeenCalled()
    expect(getSystemVersion).not.toHaveBeenCalled()
  })

  it('loads code platform credentials only when its add dialog opens', async () => {
    const { listCredentials } = await import('@/api/credential')
    const wrapper = await mountSettings(undefined, '/settings?section=code-platforms')

    expect(listCredentials).not.toHaveBeenCalled()
    const addBtn = wrapper.findAll('button').find((button) => button.text() === 'Add Platform')
    await addBtn!.trigger('click')
    await flushPromises()

    expect(listCredentials).toHaveBeenCalledTimes(1)
  })

  it('reuses credentials across Advanced and Organization sections', async () => {
    const { listCredentials } = await import('@/api/credential')
    const wrapper = await mountSettings(undefined, '/settings?section=advanced-credentials')
    expect(listCredentials).toHaveBeenCalledTimes(1)

    await openSettingsSection(wrapper, 'organization-login')
    expect(listCredentials).toHaveBeenCalledTimes(1)
  })

  describe('credential references across settings sections', () => {
    const platform = {
      id: 7, name: 'Code Alpha', type: 'github', base_url: 'https://api.example.com', api_credential_id: 12,
      status: 'active', created_at: '2026-01-01T00:00:00Z',
    }
    const credential = (count: number) => ({
      id: 12, name: 'Test credential', kind: 'secret_text', usage_count: count, summary: {},
    })
    const counts = (count: number) => ({ data: { data: [credential(count)] } }) as any
    const advanced = '#settings-panel-advanced-credentials'

    it('refreshes counts after creation only when shown, while credential selectors reuse their options', async () => {
      const { listCredentials } = await import('@/api/credential')
      const { createProvider } = await import('@/api/scmProvider')
      const media = installMatchMedia(true)
      const wrapper = await mountSettings({ credentials: [credential(0)] }, '/settings?section=code-platforms')
      await wrapper.get('[data-testid="settings-empty-add-platform"]').trigger('click')
      await flushPromises()
      await wrapper.get('input[name="provider-name"]').setValue('Code Alpha')
      await wrapper.findAll('button').find(button => button.text() === 'Create')!.trigger('click')
      await flushPromises()
      expect(createProvider).toHaveBeenCalledWith(expect.objectContaining({ api_credential_id: 12 }))
      vi.mocked(listCredentials).mockResolvedValue(counts(1))
      await openSettingsSection(wrapper, 'organization-login')
      expect(listCredentials).toHaveBeenCalledTimes(1)
      await openSettingsSection(wrapper, 'advanced-credentials')
      expect(listCredentials).toHaveBeenCalledTimes(2)
      expect(wrapper.get(advanced).findAll('tbody td').map(cell => cell.text())).toContain('1')
      media.change(false)
      await wrapper.vm.$nextTick()
      expect(wrapper.get(advanced + ' article .el-tag').text()).toBe('1')
    })

    it.each(['api', 'ssh', 'name'])('refreshes only after a reference changes on a platform edit (%s)', async change => {
      const { listCredentials } = await import('@/api/credential')
      const { updateProvider } = await import('@/api/scmProvider')
      const wrapper = await mountSettings({
        providers: [platform],
        credentials: [
          credential(1),
          { ...credential(0), id: 13, name: 'Replacement' },
          { ...credential(0), id: 14, name: 'Clone', kind: 'ssh_username_with_private_key' },
        ],
      }, '/settings?section=code-platforms')
      await wrapper.get('[data-testid="provider-edit-7"]').trigger('click')
      await flushPromises()
      await wrapper.get('input[name="provider-name"]').setValue('Renamed')
      if (change === 'api') await selectElementPlusOption(wrapper, 'provider-api-credential', 'Replacement (Secret text)')
      if (change === 'ssh') {
        await selectElementPlusOption(wrapper, 'provider-clone-protocol', 'ssh')
        await selectElementPlusOption(wrapper, 'provider-clone-credential', 'Clone')
      }
      await wrapper.findAll('button').find(button => button.text() === 'Update')!.trigger('click')
      await flushPromises()
      expect(updateProvider).toHaveBeenCalledWith(7, expect.objectContaining({
        api_credential_id: change === 'api' ? 13 : 12, clone_credential_id: change === 'ssh' ? 14 : null,
      }))
      expect(listCredentials).toHaveBeenCalledTimes(1)
      await openSettingsSection(wrapper, 'advanced-credentials')
      expect(listCredentials).toHaveBeenCalledTimes(change === 'name' ? 1 : 2)
    })

    it('refreshes the visible list after a late delete and retries only the failed count read', async () => {
      const { listCredentials } = await import('@/api/credential')
      const { deleteProvider } = await import('@/api/scmProvider')
      const removal = deferred<any>()
      vi.mocked(deleteProvider).mockReturnValueOnce(removal.promise)
      const wrapper = await mountSettings({ providers: [platform], credentials: [credential(1)] }, '/settings?section=code-platforms')
      await wrapper.get('[data-testid="provider-delete-7"]').trigger('click')
      await flushPromises()
      await wrapper.get('[data-testid="provider-confirm-delete-7"]').trigger('click')
      await openSettingsSection(wrapper, 'advanced-credentials')
      expect(listCredentials).toHaveBeenCalledTimes(1)
      vi.mocked(listCredentials).mockRejectedValueOnce(new Error('temporary')).mockResolvedValue(counts(0))
      removal.resolve({ data: { data: null } })
      await flushPromises()
      expect(listCredentials).toHaveBeenCalledTimes(2)
      await wrapper.get(advanced + ' .el-alert--error button').trigger('click')
      await flushPromises()
      expect(listCredentials).toHaveBeenCalledTimes(3)
      expect(wrapper.get(advanced).findAll('tbody td').map(cell => cell.text())).toContain('0')
      expect(deleteProvider).toHaveBeenCalledTimes(1)
    })

    it.each(['changed', 'unchanged', 'failed', 'session changed'])('handles a webhook credential save (%s)', async outcome => {
      const { listCredentials } = await import('@/api/credential')
      const { getQuotaResetNotificationSettings, updateQuotaResetNotificationSettings } = await import('@/api/quotaReset')
      const saved = { enabled: true, channel: 'generic_webhook', url: 'https://hooks.example.com/a', auth_type: 'bearer_token', credential_id: 12 }
      vi.mocked(getQuotaResetNotificationSettings).mockResolvedValueOnce({ data: { data: saved } } as any)
      const saving = deferred<any>()
      vi.mocked(updateQuotaResetNotificationSettings).mockReturnValueOnce(saving.promise)
      const wrapper = await mountSettings({ credentials: [credential(1)] }, '/settings?section=organization-login')
      if (outcome !== 'unchanged') await selectElementPlusOption(wrapper, 'quota-reset-webhook-auth-type', 'None')
      await wrapper.get('[data-testid="quota-reset-save-notification"]').trigger('click')
      expect(updateQuotaResetNotificationSettings).toHaveBeenCalledWith(expect.objectContaining({
        credential_id: outcome === 'unchanged' ? 12 : null,
      }))
      await openSettingsSection(wrapper, 'advanced-credentials')
      expect(listCredentials).toHaveBeenCalledTimes(1)
      vi.mocked(listCredentials).mockResolvedValue(counts(0))
      if (outcome === 'session changed') localStorage.setItem('token', 'test-other-session')
      if (outcome === 'failed') saving.reject(new Error('failed'))
      else saving.resolve({ data: { data: vi.mocked(updateQuotaResetNotificationSettings).mock.calls[0][0] } })
      await flushPromises()
      expect(listCredentials).toHaveBeenCalledTimes(outcome === 'changed' ? 2 : 1)
      expect(wrapper.get(advanced).findAll('tbody td').map(cell => cell.text())).toContain(outcome === 'changed' ? '0' : '1')
    })
  })

  it.each(['leave', 'return', 'replace while loading', 'replace while polling'])(
    'only the current organization section follows a shared directory read (%s)', async mode => {
      const { listDirectorySources, listDirectoryRuns, getDirectoryRun, startDirectoryRun } = await import('@/api/directory')
      const client = (await import('@/api/client')).default
      const sources = deferred<any>()
      const active = { id: 9, source_id: 7, mode: 'apply', trigger: 'manual', status: 'running', phase: 'applying' }
      const completed = { ...active, status: 'completed', phase: 'completed' }
      vi.mocked(listDirectorySources).mockReturnValueOnce(sources.promise)
      vi.mocked(listDirectoryRuns).mockImplementation(async () => {
        const finished = vi.mocked(getDirectoryRun).mock.calls.length > 0
        return { data: { data: {
          items: [finished ? completed : active], page: 0, page_size: 20, total: 1,
          latest_active_run: finished ? null : active,
        } } } as any
      })
      vi.mocked(getDirectoryRun).mockResolvedValue({ data: { data: completed } } as any)
      const wrapper = await mountSettings(undefined, '/settings?section=organization-login')
      if (mode === 'leave' || mode === 'return') {
        await openSettingsSection(wrapper, 'code-platforms')
        expect(wrapper.find('[data-testid="directory-run-history"]').exists()).toBe(false)
      }
      if (mode === 'return') await openSettingsSection(wrapper, 'organization-login')
      const counts = () => vi.mocked(client.get).mock.calls.filter(([path]) => path === '/work-items/counts').length
      const initialCounts = counts()
      vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
      try {
        if (mode === 'replace while loading') localStorage.setItem('token', 'test-next-session')
        sources.resolve({ data: { data: { items: [{
          id: 7, name: 'Directory Alpha', scope: 'full_company', enabled: true, dsl: 'version: 1',
          schedule_enabled: false, schedule_interval: 'daily', schedule_timezone: 'UTC',
        }] } } })
        await flushPromises()
        if (mode === 'replace while polling') localStorage.setItem('token', 'test-next-session')
        await vi.advanceTimersByTimeAsync(3000)
        await flushPromises()

        const followed = mode === 'return'
        expect(listDirectorySources).toHaveBeenCalledTimes(1)
        expect(listDirectoryRuns).toHaveBeenCalledTimes(followed ? 2 : mode === 'replace while polling' ? 1 : 0)
        expect(getDirectoryRun).toHaveBeenCalledTimes(followed ? 1 : 0)
        expect(counts() - initialCounts).toBe(followed ? 1 : 0)
        expect(startDirectoryRun).not.toHaveBeenCalled()
        if (followed) expect(wrapper.get('[data-testid="directory-run-now"]').attributes('disabled')).toBeUndefined()
      } finally {
        wrapper.unmount()
        vi.useRealTimers()
      }
    },
  )

  it.each(['leave', 'replace'])('retires directory work after a late save on %s', async mode => {
    const { listDirectorySources, listDirectoryRuns, updateDirectorySource } = await import('@/api/directory')
    const client = (await import('@/api/client')).default
    const source = { id: 7, name: 'Directory Alpha', scope: 'full_company', enabled: true, dsl: 'version: 1' }
    vi.mocked(listDirectorySources).mockResolvedValue({ data: { data: { items: [source] } } } as any)
    const saved = deferred<any>()
    vi.mocked(updateDirectorySource).mockReturnValueOnce(saved.promise)
    const wrapper = await mountSettings(undefined, '/settings?section=organization-login')
    const counts = () => vi.mocked(client.get).mock.calls.filter(([path]) => path === '/work-items/counts').length
    const before = counts()
    await wrapper.get('[data-testid="directory-save"]').trigger('click')
    if (mode === 'leave') await openSettingsSection(wrapper, 'code-platforms')
    else localStorage.setItem('token', 'test-next-session')
    saved.resolve({ data: { data: source } })
    await flushPromises()
    expect(updateDirectorySource).toHaveBeenCalledTimes(1)
    expect(listDirectorySources).toHaveBeenCalledTimes(1)
    expect(listDirectoryRuns).toHaveBeenCalledTimes(1)
    expect(counts() - before).toBe(mode === 'leave' ? 1 : 0)
    if (mode === 'leave') {
      await openSettingsSection(wrapper, 'organization-login')
      expect(listDirectorySources).toHaveBeenCalledTimes(2)
      expect(listDirectoryRuns).toHaveBeenCalledTimes(2)
    }
  })

  describe('directory save completed after returning to settings', () => {
    const organization = 'organization-login'
    const sources = (name: string, dsl = 'version: 1') => ({ data: { data: { items: [{
      id: 41, name, description: 'Test directory', scope: 'full_company', enabled: true, dsl,
      schedule_enabled: false, schedule_interval: 'daily', schedule_timezone: 'UTC',
    }] } } }) as any

    async function setup() {
      const api = await import('@/api/directory')
      const list = vi.mocked(api.listDirectorySources).mockResolvedValue(sources('Directory Alpha'))
      const update = vi.mocked(api.updateDirectorySource)
      const wrapper = await mountSettings(undefined, '/settings?section=' + organization)
      const input = () => wrapper.get<HTMLInputElement>('input[data-testid="directory-source-name"]')
      const save = () => wrapper.get<HTMLButtonElement>('[data-testid="directory-save"]')
      const leave = () => openSettingsSection(wrapper, 'code-platforms')
      const enter = () => openSettingsSection(wrapper, organization)
      async function submitAndReturn(name: string) {
        const receipt = deferred<any>()
        update.mockReturnValueOnce(receipt.promise)
        await input().setValue(name)
        await save().trigger('click')
        await leave()
        await enter()
        return receipt
      }
      return { wrapper, input, save, list, update, leave, enter, submitAndReturn, history: api.listDirectoryRuns }
    }

    it.each(['clean', 'edited', 'editing during read'])('syncs the saved source and preserves the current draft (%s)', async mode => {
      const { wrapper, input, save, list, update, history, submitAndReturn } = await setup()
      const receipt = await submitAndReturn('Directory Beta')
      expect(input().element.value).toBe('Directory Alpha')
      const read = deferred<any>()
      list.mockReturnValueOnce(read.promise)
      if (mode === 'edited') await input().setValue('Directory Gamma')
      receipt.resolve(sources('Directory Beta'))
      await flushPromises()
      expect(list).toHaveBeenCalledTimes(2)
      expect(save().element.disabled).toBe(true)
      if (mode === 'editing during read') await input().setValue('Directory Gamma')
      read.resolve(sources('Directory Beta', 'version: 2'))
      await flushPromises()
      expect(wrapper.text()).toContain('Directory Beta')
      expect(input().element.value).toBe(mode === 'clean' ? 'Directory Beta' : 'Directory Gamma')
      expect(save().element.disabled).toBe(false)
      expect(history).toHaveBeenCalledTimes(2)
      expect(update).toHaveBeenCalledTimes(1)
      await save().trigger('click')
      await flushPromises()
      expect(update).toHaveBeenLastCalledWith(41, expect.objectContaining({
        name: mode === 'clean' ? 'Directory Beta' : 'Directory Gamma', dsl: 'version: 2',
      }))
    })

    it('keeps the draft on read failure and retries only the source read', async () => {
      const { wrapper, input, save, list, update, submitAndReturn } = await setup()
      const receipt = await submitAndReturn('Directory Beta')
      await input().setValue('Directory Gamma')
      list.mockRejectedValueOnce(new Error('source refresh failed')).mockResolvedValue(sources('Directory Beta'))
      receipt.resolve(sources('Directory Beta'))
      await flushPromises()
      expect(input().element.value).toBe('Directory Gamma')
      expect(save().element.disabled).toBe(true)
      expect(wrapper.text()).toContain('source refresh failed')
      await wrapper.get('[data-testid="directory-sources-retry"]').trigger('click')
      await flushPromises()
      expect(save().element.disabled).toBe(false)
      expect(input().element.value).toBe('Directory Gamma')
      expect(wrapper.text()).toContain('Directory Beta')
      expect(update).toHaveBeenCalledTimes(1)
      expect(list).toHaveBeenCalledTimes(3)
    })

    it.each(['older success', 'older error', 'leave'])('applies only the latest of two saves (%s)', async mode => {
      const { wrapper, input, list, update, leave, enter, submitAndReturn } = await setup()
      const first = await submitAndReturn('Directory Beta')
      const second = await submitAndReturn('Directory Delta')
      const previous = deferred<any>()
      list.mockReturnValueOnce(previous.promise).mockResolvedValue(sources('Directory Delta'))
      first.resolve(sources('Directory Beta'))
      await flushPromises()
      expect(list).toHaveBeenCalledTimes(2)
      if (mode === 'leave') await leave()
      second.resolve(sources('Directory Delta'))
      await flushPromises()
      if (mode === 'older error') previous.reject(new Error('obsolete read'))
      else previous.resolve(sources('Directory Beta'))
      await flushPromises()
      if (mode === 'leave') {
        expect(list).toHaveBeenCalledTimes(2)
        await enter()
      }
      expect(input().element.value).toBe('Directory Delta')
      expect(wrapper.text()).not.toContain('obsolete read')
      expect(update).toHaveBeenCalledTimes(2)
      expect(list).toHaveBeenCalledTimes(3)
    })

    it('merges multiple confirmations against the latest server snapshot without promoting a draft', async () => {
      const { wrapper, input, list, submitAndReturn } = await setup()
      const first = await submitAndReturn('Directory Beta')
      const second = await submitAndReturn('Directory Delta')
      await input().setValue('Directory Gamma')
      list.mockResolvedValueOnce(sources('Directory Beta')).mockResolvedValueOnce(sources('Directory Delta'))
      first.resolve(sources('Directory Beta'))
      await flushPromises()
      expect(wrapper.text()).toContain('Directory Beta')
      expect(input().element.value).toBe('Directory Gamma')
      second.resolve(sources('Directory Delta'))
      await flushPromises()
      expect(wrapper.text()).toContain('Directory Delta')
      expect(input().element.value).toBe('Directory Gamma')
      expect(list).toHaveBeenCalledTimes(3)
    })

    it('does not publish a late source recheck after a session replacement', async () => {
      const { wrapper, input, list, submitAndReturn } = await setup()
      const receipt = await submitAndReturn('Directory Beta')
      const read = deferred<any>()
      list.mockReturnValueOnce(read.promise)
      receipt.resolve(sources('Directory Beta'))
      await flushPromises()
      expect(list).toHaveBeenCalledTimes(2)
      localStorage.setItem('token', 'test-next-session')
      read.resolve(sources('Directory Beta'))
      await flushPromises()
      expect(wrapper.text()).not.toContain('Directory Beta')
      expect(input().element.value).not.toBe('Directory Beta')
    })

    it.each(['replacement', 'failed save'])('keeps a new draft independent of a previous %s', async mode => {
      const { input, list, update, submitAndReturn } = await setup()
      const receipt = await submitAndReturn('Directory Beta')
      await input().setValue('Directory Gamma')
      if (mode === 'replacement') {
        localStorage.setItem('token', 'test-next-session')
        receipt.resolve(sources('Directory Beta'))
      } else receipt.reject(new Error('save failed'))
      await flushPromises()
      expect(input().element.value).toBe('Directory Gamma')
      expect(update).toHaveBeenCalledTimes(1)
      expect(list).toHaveBeenCalledTimes(1)
    })
  })

  describe('first directory source created during a later visit', () => {
    const beta = {
      id: 7, name: 'Directory Beta', description: 'Beta', scope: 'full_company', enabled: false, dsl: 'version: 1',
      schedule_enabled: false, schedule_interval: 'daily', schedule_timezone: 'UTC',
    }
    const other = { ...beta, id: 3, name: 'Directory Other', dsl: 'version: 1\n# other' }
    const page = (items: typeof beta[]) => ({ data: { data: { items } } }) as any

    async function returnToDraft() {
      const api = await import('@/api/directory')
      const list = vi.mocked(api.listDirectorySources).mockResolvedValue(page([]))
      const create = vi.mocked(api.createDirectorySource)
      const update = vi.mocked(api.updateDirectorySource)
      const receipt = deferred<any>()
      create.mockReturnValueOnce(receipt.promise)
      const wrapper = await mountSettings(undefined, '/settings?section=organization-login')
      const input = () => wrapper.get<HTMLInputElement>('input[data-testid="directory-source-name"]')
      const dsl = () => wrapper.get<HTMLTextAreaElement>('textarea[data-testid="directory-dsl"]')
      const save = () => wrapper.get<HTMLButtonElement>('[data-testid="directory-save"]')
      const notice = () => wrapper.find('[data-testid="directory-unlinked-draft"]')
      const acknowledge = async () => {
        receipt.resolve({ data: { data: beta } })
        await flushPromises()
      }
      await input().setValue(beta.name)
      await save().trigger('click')
      await openSettingsSection(wrapper, 'code-platforms')
      await openSettingsSection(wrapper, 'organization-login')
      expect(create).toHaveBeenCalledTimes(1)
      expect(list).toHaveBeenCalledTimes(1)
      list.mockResolvedValue(page([other, beta]))
      return { wrapper, input, dsl, save, notice, acknowledge, create, update, list, receipt, history: api.listDirectoryRuns }
    }

    it('selects the acknowledged source by ID for an untouched new form', async () => {
      const { input, save, notice, acknowledge, update, create, history } = await returnToDraft()
      await acknowledge()
      expect(input().element.value).toBe(beta.name)
      expect(notice().exists()).toBe(false)
      expect(history).toHaveBeenCalledWith(beta.id, { limit: 20, offset: 0 })
      await save().trigger('click')
      await flushPromises()
      expect(create).toHaveBeenCalledTimes(1)
      expect(update).toHaveBeenCalledWith(beta.id, expect.objectContaining({ name: beta.name }))
    })

    it.each(['name', 'same name', 'DSL', 'schedule'])('keeps a %s edit unlinked until explicitly reviewed', async field => {
      const { wrapper, input, dsl, save, notice, acknowledge, create, update, history } = await returnToDraft()
      if (field === 'name') await input().setValue('Directory Gamma')
      if (field === 'same name') await input().setValue(beta.name)
      if (field === 'DSL') await dsl().setValue('version: 1\n# local draft')
      if (field === 'schedule') await selectElementPlusOption(wrapper, 'directory-schedule-select', 'Weekly')
      const draft = { name: input().element.value, dsl: dsl().element.value }
      await acknowledge()
      expect(input().element.value).toBe(draft.name)
      expect(dsl().element.value).toBe(draft.dsl)
      expect(notice().text()).toContain(beta.name)
      expect(save().element.disabled).toBe(true)
      await save().trigger('click')
      expect(create).toHaveBeenCalledTimes(1)
      expect(update).not.toHaveBeenCalled()
      expect(history).not.toHaveBeenCalled()

      await wrapper.get('[data-testid="directory-review-draft"]').trigger('click')
      await flushPromises()
      expect(notice().exists()).toBe(false)
      expect(update).not.toHaveBeenCalled()
      expect(history).toHaveBeenCalledWith(beta.id, { limit: 20, offset: 0 })
      await save().trigger('click')
      await flushPromises()
      expect(create).toHaveBeenCalledTimes(1)
      expect(update).toHaveBeenCalledTimes(1)
      expect(update).toHaveBeenCalledWith(beta.id, expect.objectContaining({
        name: field === 'name' ? draft.name : beta.name,
        dsl: field === 'DSL' ? draft.dsl : beta.dsl,
        schedule_interval: field === 'schedule' ? 'weekly' : beta.schedule_interval,
      }))
    })

    it('loads the selected source without attaching the draft to it', async () => {
      const { wrapper, input, dsl, save, notice, acknowledge, update } = await returnToDraft()
      await input().setValue('Directory Gamma')
      await acknowledge()
      expect(save().element.disabled).toBe(true)
      await wrapper.findAll('button').find(button => button.text().includes(other.name))!.trigger('click')
      await flushPromises()
      expect(notice().exists()).toBe(false)
      expect(input().element.value).toBe(other.name)
      expect(dsl().element.value).toBe(other.dsl)
      expect(update).not.toHaveBeenCalled()
      await save().trigger('click')
      expect(update).toHaveBeenCalledWith(other.id, expect.objectContaining({ name: other.name }))
    })

    it('lets the user inspect a source, return to the draft and explicitly create it separately', async () => {
      const { wrapper, input, save, notice, acknowledge, list, create, update } = await returnToDraft()
      await input().setValue('Directory Gamma')
      await acknowledge()
      await setLocale('zh-CN')
      await wrapper.vm.$nextTick()
      expect(notice().text()).toContain('草稿')
      await wrapper.findAll('button').find(button => button.text().includes(other.name))!.trigger('click')
      await flushPromises()
      expect(input().element.value).toBe(other.name)
      await wrapper.get('[data-testid="directory-return-draft"]').trigger('click')
      expect(input().element.value).toBe('Directory Gamma')
      expect(save().element.disabled).toBe(true)
      await wrapper.get('[data-testid="directory-continue-create"]').trigger('click')
      expect(create).toHaveBeenCalledTimes(1)
      expect(update).not.toHaveBeenCalled()
      expect(save().element.disabled).toBe(false)
      expect(save().text()).toContain('创建')
      const gamma = { ...beta, id: 9, name: 'Directory Gamma' }
      list.mockResolvedValue(page([other, beta, gamma]))
      create.mockResolvedValueOnce({ data: { data: gamma } } as any)
      await save().trigger('click')
      await flushPromises()
      expect(create).toHaveBeenCalledTimes(2)
      expect(create).toHaveBeenLastCalledWith(expect.objectContaining({ name: gamma.name }))
      expect(input().element.value).toBe(gamma.name)
      expect(update).not.toHaveBeenCalled()
      await save().trigger('click')
      expect(update).toHaveBeenCalledWith(gamma.id, expect.objectContaining({ name: gamma.name }))
    })

    it('keeps new input made while the returned visit rechecks the created source', async () => {
      const { wrapper, input, save, list, acknowledge, update } = await returnToDraft()
      const read = deferred<any>()
      list.mockReturnValueOnce(read.promise)
      await acknowledge()
      await input().setValue('Directory Gamma')
      read.resolve(page([beta]))
      await flushPromises()
      expect(input().element.value).toBe('Directory Gamma')
      expect(save().element.disabled).toBe(true)
      expect(wrapper.get('[data-testid="directory-review-draft"]').text()).toContain(beta.name)
      expect(update).not.toHaveBeenCalled()
    })

    it('retains a draft across a failed recheck and never retries the creation', async () => {
      const { wrapper, input, list, save, acknowledge, create, update } = await returnToDraft()
      list.mockRejectedValueOnce(new Error('read failed'))
      await input().setValue('Directory Gamma')
      await acknowledge()
      await wrapper.get('[data-testid="directory-sources-retry"]').trigger('click')
      await flushPromises()
      expect(save().element.disabled).toBe(true)
      expect(input().element.value).toBe('Directory Gamma')
      expect(create).toHaveBeenCalledTimes(1)
      expect(update).not.toHaveBeenCalled()
    })

    it('preserves both fields edited after a failed read and before retry', async () => {
      const { wrapper, input, list, save, acknowledge, create, update } = await returnToDraft()
      list.mockRejectedValueOnce(new Error('read failed'))
      await acknowledge()
      await input().setValue('Directory Gamma')
      const dsl = wrapper.get<HTMLTextAreaElement>('textarea[data-testid="directory-dsl"]')
      await dsl.setValue('version: 1\n# draft after read failure')
      await wrapper.get('[data-testid="directory-sources-retry"]').trigger('click')
      await flushPromises()
      expect(save().element.disabled).toBe(true)
      expect(input().element.value).toBe('Directory Gamma')
      expect(dsl.element.value).toBe('version: 1\n# draft after read failure')
      expect(create).toHaveBeenCalledTimes(1)
      expect(update).not.toHaveBeenCalled()
    })

    it('allows an explicit new save after the earlier create failed', async () => {
      const { input, save, list, receipt, create, update } = await returnToDraft()
      await input().setValue('Directory Gamma')
      receipt.reject(new Error('create failed'))
      await flushPromises()
      expect(list).toHaveBeenCalledTimes(1)
      const gamma = { ...beta, id: 8, name: 'Directory Gamma' }
      list.mockResolvedValue(page([gamma]))
      create.mockResolvedValueOnce({ data: { data: gamma } } as any)
      await save().trigger('click')
      await flushPromises()
      expect(create).toHaveBeenCalledTimes(2)
      expect(create).toHaveBeenLastCalledWith(expect.objectContaining({ name: gamma.name }))
      expect(update).not.toHaveBeenCalled()
      expect(input().element.value).toBe(gamma.name)
    })

    it('keeps the target unconfirmed when only another source is returned', async () => {
      const { input, list, save, notice, acknowledge, update, create, history } = await returnToDraft()
      list.mockResolvedValue(page([other]))
      await acknowledge()
      expect(input().element.value).not.toBe(other.name)
      expect(notice().exists()).toBe(true)
      expect(save().element.disabled).toBe(true)
      await save().trigger('click')
      expect(history).not.toHaveBeenCalled()
      expect(create).toHaveBeenCalledTimes(1)
      expect(update).not.toHaveBeenCalled()
    })

    it('does not accept a previous user’s creation', async () => {
      const { input, list, notice, acknowledge, update, history } = await returnToDraft()
      await input().setValue('Directory Gamma')
      localStorage.setItem('token', 'test-next-session')
      await acknowledge()
      expect(input().element.value).toBe('Directory Gamma')
      expect(notice().exists()).toBe(false)
      expect(list).toHaveBeenCalledTimes(1)
      expect(update).not.toHaveBeenCalled()
      expect(history).not.toHaveBeenCalled()
    })
  })

  it('reuses directory sources after the Organization section remounts', async () => {
    const { listDirectorySources } = await import('@/api/directory')
    const wrapper = await mountSettings(undefined, '/settings?section=organization-login')
    expect(listDirectorySources).toHaveBeenCalledTimes(1)

    await openSettingsSection(wrapper, 'ai-services')
    await openSettingsSection(wrapper, 'organization-login')
    expect(listDirectorySources).toHaveBeenCalledTimes(1)
  })

  it('renders code platform, relay provider, and credential sections', async () => {
    const wrapper = await mountSettings()
    expect(wrapper.find('h1').text()).toBe('Admin Console')
    expect(wrapper.text()).toContain('AI Services')
    expect(wrapper.text()).toContain('Code Platforms')
    expect(wrapper.text()).toContain('Organization & Login')
    expect(wrapper.text()).toContain('Deployment & Runtime')
    expect(wrapper.text()).toContain('Advanced Credentials')
    expect(wrapper.text()).toContain('Add Service Endpoint')

    await openSettingsSection(wrapper, 'advanced-credentials')
    expect(wrapper.text()).toContain('Credential store')
    expect(wrapper.text()).toContain('Add Credential')
  })

  it('renders compact label-only settings tabs on wide screens', async () => {
    const wrapper = await mountSettings()
    const tabs = wrapper.getComponent({ name: 'ElTabs' })

    expect(tabs.props('stretch')).toBe(false)
    expect(wrapper.findAllComponents({ name: 'ElTabPane' })).toHaveLength(5)
    expect(wrapper.get('[data-testid="settings-tab-ai-services"]').text()).toBe('AI Services')
    expect(wrapper.get('[data-testid="settings-tab-code-platforms"]').text()).toBe('Code Platforms')
    expect(wrapper.get('[data-testid="settings-tab-advanced-credentials"]').text()).toBe('Advanced Credentials')
  })

  it('uses a mobile section selector without mounting the desktop tabs', async () => {
    const media = installMatchMedia(false)
    const wrapper = await mountSettings()

    expect(wrapper.find('.el-tabs').exists()).toBe(false)
    expect(wrapper.get('[data-testid="settings-section-select"]').classes()).toContain('el-select')
    expect(media.matchMedia).toHaveBeenCalledWith('(min-width: 1280px)')

    await selectElementPlusOption(wrapper, 'settings-section-select', 'Code Platforms')
    await vi.dynamicImportSettled()
    await flushPromises()

    expect((wrapper.vm as any).$route.query.section).toBe('code-platforms')
    expect(wrapper.find('#settings-panel-ai-services').exists()).toBe(false)
    expect(wrapper.get('#settings-panel-code-platforms').text()).toContain('Add Platform')
  })

  it('mounts only the active responsive list for all provider and credential sections', async () => {
    const media = installMatchMedia(true)
    const wrapper = await mountSettings({
      relayProviders: [
        {
          id: 1,
          name: 'relay-main',
          display_name: 'Relay Main',
          base_url: 'https://relay.example.com',
          admin_api_key: '***',
          is_primary: true,
          enabled: true,
        },
      ],
      providers: [
        {
          id: 7,
          name: 'GitHub',
          type: 'github',
          base_url: 'https://api.github.com',
          ssh_host: 'github.com',
          status: 'active',
          created_at: '2026-01-01T00:00:00Z',
        },
      ],
    })

    const assertDesktopOnly = (panel: any) => {
      expect(panel.find('table').exists()).toBe(true)
      expect(panel.find('article').exists()).toBe(false)
    }
    const assertMobileOnly = (panel: any) => {
      expect(panel.find('table').exists()).toBe(false)
      expect(panel.find('article').exists()).toBe(true)
    }

    assertDesktopOnly(wrapper.get('#settings-panel-ai-services'))
    await openSettingsSection(wrapper, 'code-platforms')
    assertDesktopOnly(wrapper.get('#settings-panel-code-platforms'))
    await openSettingsSection(wrapper, 'advanced-credentials')
    assertDesktopOnly(wrapper.get('#settings-panel-advanced-credentials'))

    media.change(false)
    await wrapper.vm.$nextTick()
    assertMobileOnly(wrapper.get('#settings-panel-advanced-credentials'))
    await openSettingsSection(wrapper, 'code-platforms')
    assertMobileOnly(wrapper.get('#settings-panel-code-platforms'))
    await openSettingsSection(wrapper, 'ai-services')
    assertMobileOnly(wrapper.get('#settings-panel-ai-services'))

    expect(media.matchMedia).toHaveBeenCalledWith('(min-width: 1280px)')
    expect(media.matchMedia.mock.calls.filter(([query]) => query === '(min-width: 768px)')).toHaveLength(1)
    expect(media.addEventListener).toHaveBeenCalled()
    wrapper.unmount()
    expect(media.removeEventListener).toHaveBeenCalled()
  })

  it('renders operator-facing code platform and credential metadata', async () => {
    const platforms = await mountSettings({
      providers: [{
        id: 7,
        name: 'Bitbucket',
        type: 'bitbucket_server',
        base_url: 'https://bitbucket.example.com',
        status: 'active',
        created_at: '2026-01-01T00:00:00Z',
      }],
    }, '/settings?section=code-platforms')

    expect(platforms.text()).toContain('Bitbucket Server')
    expect(platforms.text()).toContain('Active')
    expect(platforms.text()).not.toContain('bitbucket_server')

    const credentials = await mountSettings({
      credentials: [
        {
          id: 12,
          name: 'GitHub PAT',
          description: '',
          kind: 'secret_text',
          usage_count: 1,
          summary: { preview: 'gh...gy' },
          created_at: '2026-01-01T00:00:00Z',
          updated_at: '2026-01-01T00:00:00Z',
        },
        {
          id: 13,
          name: 'Deploy account',
          description: '',
          kind: 'username_password',
          usage_count: 1,
          summary: { username: 'alice', password_preview: 'te****rd' },
          created_at: '2026-01-01T00:00:00Z',
          updated_at: '2026-01-01T00:00:00Z',
        },
        {
          id: 14,
          name: 'Deploy key',
          description: '',
          kind: 'ssh_username_with_private_key',
          usage_count: 1,
          summary: { username: 'git', private_key_preview: 'configured', has_passphrase: true },
          created_at: '2026-01-01T00:00:00Z',
          updated_at: '2026-01-01T00:00:00Z',
        },
      ],
    }, '/settings?section=advanced-credentials')

    expect(credentials.text()).toContain('Secret text')
    expect(credentials.text()).toContain('gh...gy')
    expect(credentials.text()).toContain('Username: alice')
    expect(credentials.text()).toContain('Password: te****rd')
    expect(credentials.text()).toContain('Username: git')
    expect(credentials.text()).toContain('Private key configured')
    expect(credentials.text()).toContain('Passphrase configured')
    expect(credentials.text()).not.toContain('secret_text')
    expect(credentials.text()).not.toContain('{"preview"')
  })

  it('uses Element Plus tables for every populated desktop settings list', async () => {
    const wrapper = await mountSettings({
      relayProviders: [{
        id: 1,
        name: 'relay-main',
        display_name: 'Primary service',
        base_url: 'https://relay.example.com',
        admin_api_key: '***',
        is_primary: true,
        enabled: true,
      }],
      providers: [{
        id: 7,
        name: 'Bitbucket',
        type: 'bitbucket_server',
        base_url: 'https://bitbucket.example.com',
        status: 'active',
        created_at: '2026-01-01T00:00:00Z',
      }],
      credentials: [{
        id: 12,
        name: 'GitHub PAT',
        description: '',
        kind: 'secret_text',
        usage_count: 1,
        summary: { preview: 'gh...gy' },
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
      }],
    })

    expect(wrapper.get('#settings-panel-ai-services').findComponent({ name: 'ElTable' }).exists()).toBe(true)

    await openSettingsSection(wrapper, 'code-platforms')
    expect(wrapper.get('#settings-panel-code-platforms').findComponent({ name: 'ElTable' }).exists()).toBe(true)

    await openSettingsSection(wrapper, 'advanced-credentials')
    expect(wrapper.get('#settings-panel-advanced-credentials').findComponent({ name: 'ElTable' }).exists()).toBe(true)
  })

  it('renders directory sync inside organization login settings', async () => {
    const wrapper = await mountSettings()

    await openSettingsSection(wrapper, 'organization-login')

    expect(wrapper.text()).toContain('Quota Reset Approval')
    expect(wrapper.text()).toContain('Directory Sync')
    expect(wrapper.text()).toContain('Departments then members')
    expect(wrapper.text()).toContain('Copy AI Prompt')
  })

  it('renders the LDAP save action with Element Plus', async () => {
    const wrapper = await mountSettings()
    await openSettingsSection(wrapper, 'organization-login')

    const saveButton = wrapper.findAll('button').find((button) => button.text() === 'Save')
    expect(saveButton?.classes()).toContain('el-button')
  })

  it('restores and persists active settings section in the URL query', async () => {
    const wrapper = await mountSettings(undefined, '/settings?section=code-platforms')

    expect(wrapper.text()).toContain('Code Platforms')
    expect(wrapper.get('[data-testid="settings-tab-code-platforms"]').element.closest('[role="tab"]')?.getAttribute('aria-selected')).toBe('true')

    await openSettingsSection(wrapper, 'deployment-runtime')

    expect((wrapper.vm as any).$route.query.section).toBe('deployment-runtime')
  })

  it('switches admin console task zones to Chinese', async () => {
    setLocale('zh-CN')
    const wrapper = await mountSettings()

    expect(wrapper.find('h1').text()).toBe('管理后台')
    expect(wrapper.text()).toContain('AI 服务配置')
    expect(wrapper.text()).toContain('代码平台配置')
    expect(wrapper.text()).toContain('组织与登录')
    expect(wrapper.text()).toContain('部署与运行')
    expect(wrapper.text()).toContain('高级凭据')
    expect(wrapper.text()).toContain('AI 服务入口')
    expect(wrapper.text()).toContain('新增服务入口')
    expect(wrapper.text()).not.toContain('DB relay')
    expect(wrapper.text()).not.toContain('Relay Provider')

    await openSettingsSection(wrapper, 'deployment-runtime')
    expect(wrapper.text()).toContain('当前版本')
    expect(wrapper.text()).toContain('检查更新')

    await openSettingsSection(wrapper, 'ai-services')
    const addRelayBtn = wrapper.findAll('button').find((b) => b.text() === '新增服务入口')
    await addRelayBtn!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('显示名称')
    expect(wrapper.text()).toContain('管理员 API Key')
    expect(wrapper.text()).toContain('加密存储在数据库')
  })

  it('creates a secret text credential', async () => {
    const { createCredential } = await import('@/api/credential')
    const wrapper = await mountSettings()
    await openSettingsSection(wrapper, 'advanced-credentials')

    const addBtn = wrapper.findAll('button').find((b) => b.text().includes('Add Credential'))
    await addBtn!.trigger('click')
    await flushPromises()

    await wrapper.find('input[name="credential-name"]').setValue('GitHub PAT')
    await wrapper.find('textarea[name="credential-secret-text"]').setValue('ghp_test')

    const saveBtn = wrapper.findAll('button').find((b) => b.text().includes('Save Credential'))
    await saveBtn!.trigger('click')
    await flushPromises()

    expect(createCredential).toHaveBeenCalledWith({
      name: 'GitHub PAT',
      description: '',
      kind: 'secret_text',
      payload: { text: 'ghp_test' },
    })
  })

  it('deletes a stored credential through Element Plus confirmation', async () => {
    const { deleteCredential } = await import('@/api/credential')
    const wrapper = await mountSettings(undefined, '/settings?section=advanced-credentials')

    await wrapper.get('[data-testid="credential-delete-12"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('.el-popconfirm').exists()).toBe(true)
    await wrapper.get('[data-testid="credential-confirm-delete-12"]').trigger('click')
    await flushPromises()
    expect(deleteCredential).toHaveBeenCalledWith(12)
  })

  it('sends credential ids when creating a code platform', async () => {
    const { createProvider } = await import('@/api/scmProvider')
    const wrapper = await mountSettings({
      credentials: [
        { id: 12, name: 'GitHub PAT', description: '', kind: 'secret_text', usage_count: 0, summary: {}, created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z' },
        { id: 13, name: 'Bitbucket SSH', description: '', kind: 'ssh_username_with_private_key', usage_count: 0, summary: {}, created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z' },
      ],
    })
    await openSettingsSection(wrapper, 'code-platforms')

    const addBtn = wrapper.findAll('button').find((b) => b.text() === 'Add Platform')
    await addBtn!.trigger('click')
    await flushPromises()

    await wrapper.find('input[name="provider-name"]').setValue('GitHub Extensions')
    await selectElementPlusOption(wrapper, 'provider-api-credential', 'GitHub PAT (Secret text)')
    await selectElementPlusOption(wrapper, 'provider-clone-protocol', 'ssh')
    await selectElementPlusOption(wrapper, 'provider-clone-credential', 'Bitbucket SSH')

    const saveBtn = wrapper.findAll('button').find((b) => b.text() === 'Create')
    await saveBtn!.trigger('click')
    await flushPromises()

    expect(createProvider).toHaveBeenCalledWith({
      name: 'GitHub Extensions',
      type: 'github',
      base_url: 'https://api.github.com',
      ssh_host: 'github.com',
      api_credential_id: 12,
      clone_protocol: 'ssh',
      clone_credential_id: 13,
    })
  })

  it('defaults GitHub code platform ssh host to github.com', async () => {
    const { createProvider } = await import('@/api/scmProvider')
    const wrapper = await mountSettings()
    await openSettingsSection(wrapper, 'code-platforms')

    const addBtn = wrapper.findAll('button').find((b) => b.text() === 'Add Platform')
    await addBtn!.trigger('click')
    await flushPromises()

    const sshHostInput = wrapper.find('input[name="provider-ssh-host"]')
    expect((sshHostInput.element as HTMLInputElement).value).toBe('github.com')

    await wrapper.find('input[name="provider-name"]').setValue('GitHub')
    const saveBtn = wrapper.findAll('button').find((b) => b.text() === 'Create')
    await saveBtn!.trigger('click')
    await flushPromises()

    expect(createProvider).toHaveBeenCalledWith(expect.objectContaining({
      type: 'github',
      base_url: 'https://api.github.com',
      ssh_host: 'github.com',
    }))
  })

  it('sends ssh host when creating a code platform', async () => {
    const { createProvider } = await import('@/api/scmProvider')
    const wrapper = await mountSettings()
    await openSettingsSection(wrapper, 'code-platforms')

    const addBtn = wrapper.findAll('button').find((b) => b.text() === 'Add Platform')
    await addBtn!.trigger('click')
    await flushPromises()

    await wrapper.find('input[name="provider-name"]').setValue('Bitbucket')
    await wrapper.find('input[placeholder="https://api.github.com"]').setValue('https://bitbucket-api.example.com')
    await wrapper.find('input[name="provider-ssh-host"]').setValue('git.example.com')

    const saveBtn = wrapper.findAll('button').find((b) => b.text() === 'Create')
    await saveBtn!.trigger('click')
    await flushPromises()

    expect(createProvider).toHaveBeenCalledWith(expect.objectContaining({
      name: 'Bitbucket',
      base_url: 'https://bitbucket-api.example.com',
      ssh_host: 'git.example.com',
    }))
  })

  it('deletes a code platform through Element Plus confirmation', async () => {
    const { deleteProvider } = await import('@/api/scmProvider')
    const wrapper = await mountSettings({
      providers: [
        {
          id: 7,
          name: 'GitHub',
          type: 'github',
          base_url: 'https://api.github.com',
          ssh_host: 'github.com',
          status: 'active',
          created_at: '2026-01-01T00:00:00Z',
        },
      ],
    }, '/settings?section=code-platforms')

    await wrapper.get('[data-testid="provider-delete-7"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('.el-popconfirm').exists()).toBe(true)
    await wrapper.get('[data-testid="provider-confirm-delete-7"]').trigger('click')
    await flushPromises()
    expect(deleteProvider).toHaveBeenCalledWith(7)
  })

  it('renders relay providers returned from the backend', async () => {
    const wrapper = await mountSettings({
      relayProviders: [
        {
          id: 1,
          name: 'relay-main',
          display_name: 'Relay Main',
          base_url: 'https://relay.example.com',
          admin_api_key: '***',
          is_primary: true,
          enabled: true,
        },
      ],
    })

    expect(wrapper.text()).toContain('Relay Main')
    expect(wrapper.text()).toContain('relay-main')
    expect(wrapper.text()).toContain('https://relay.example.com')
    expect(wrapper.text()).toContain('Primary')
    expect(wrapper.text()).toContain('Enabled')
  })

  it('does not expose relay provider testing from admin settings', async () => {
    const wrapper = await mountSettings({
      relayProviders: [
        {
          id: 1,
          name: 'relay-main',
          display_name: 'Relay Main',
          base_url: 'https://sub2api.example.com',
          admin_api_key: '***',
          is_primary: true,
          enabled: true,
        },
      ],
    })

    expect(wrapper.find('[data-testid="relay-provider-test-1"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Test Relay Provider')
  })

  it('shows relay provider empty state', async () => {
    const wrapper = await mountSettings({ relayProviders: [] })
    expect(wrapper.text()).toContain('No AI service endpoints configured')
  })

  it('renders the Relay provider action with Element Plus', async () => {
    const wrapper = await mountSettings()

    const addButton = wrapper.findAll('button').find((button) => button.text() === 'Add Service Endpoint')
    expect(addButton?.classes()).toContain('el-button')
  })

  it('opens relay provider dialog and creates a relay provider', async () => {
    const { createRelayProvider } = await import('@/api/relayProvider')
    const wrapper = await mountSettings()

    const addBtn = wrapper.findAll('button').find((b) => b.text() === 'Add Service Endpoint')
    await addBtn!.trigger('click')
    await flushPromises()

    const apiKeyControl = wrapper.findAllComponents({ name: 'ElInput' })
      .find((component) => component.find('input[name="relay-provider-admin-api-key"]').exists())
    expect(apiKeyControl).toBeDefined()
    expect(apiKeyControl!.props('showPassword')).not.toBe(true)

    await wrapper.find('input[name="relay-provider-name"]').setValue('relay-main')
    await wrapper.find('input[name="relay-provider-display-name"]').setValue('Relay Main')
    await wrapper.find('input[name="relay-provider-base-url"]').setValue('https://relay.example.com')
    await wrapper.find('input[name="relay-provider-admin-api-key"]').setValue('admin-test-key')

    const saveBtn = wrapper.findAll('button').find((b) => b.text() === 'Create Service Endpoint')
    await saveBtn!.trigger('click')
    await flushPromises()

    expect(createRelayProvider).toHaveBeenCalledWith({
      name: 'relay-main',
      display_name: 'Relay Main',
      base_url: 'https://relay.example.com',
      service_type: 'sub2api',
      admin_api_key: 'admin-test-key',
      is_primary: true,
      enabled: true,
    })
  })

  it('closes relay provider dialog with Escape', async () => {
    const wrapper = await mountSettings()
    const addBtn = wrapper.findAll('button').find((b) => b.text() === 'Add Service Endpoint')
    await addBtn!.trigger('click')
    await flushPromises()

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', code: 'Escape', bubbles: true }))
    await flushPromises()

    expect(wrapper.get('[data-testid="relay-provider-dialog"]').isVisible()).toBe(false)
  })

  it('validates missing relay provider fields', async () => {
    const wrapper = await mountSettings()

    const addBtn = wrapper.findAll('button').find((b) => b.text() === 'Add Service Endpoint')
    await addBtn!.trigger('click')
    await flushPromises()

    const saveBtn = wrapper.findAll('button').find((b) => b.text() === 'Create Service Endpoint')
    await saveBtn!.trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('Name is required')
  })

  it('opens edit dialog for an existing relay provider and updates it', async () => {
    const { updateRelayProvider } = await import('@/api/relayProvider')
    const wrapper = await mountSettings({
      relayProviders: [
        {
          id: 1,
          name: 'relay-main',
          display_name: 'Relay Main',
          base_url: 'https://relay.example.com',
          admin_api_key: '***',
          is_primary: true,
          enabled: true,
        },
      ],
    })

    await wrapper.find('[data-testid="relay-provider-edit-1"]').trigger('click')
    await flushPromises()

    await wrapper.find('input[name="relay-provider-display-name"]').setValue('Relay Secondary')

    const saveBtn = wrapper.findAll('button').find((b) => b.text() === 'Update Service Endpoint')
    await saveBtn!.trigger('click')
    await flushPromises()

    expect(updateRelayProvider).toHaveBeenCalledWith(1, {
      display_name: 'Relay Secondary',
      base_url: 'https://relay.example.com',
      service_type: 'sub2api',
      admin_api_key: undefined,
      is_primary: true,
      enabled: true,
    })
  })

  it('deletes a relay provider after confirmation', async () => {
    const { deleteRelayProvider } = await import('@/api/relayProvider')
    const wrapper = await mountSettings({
      relayProviders: [
        {
          id: 1,
          name: 'relay-main',
          display_name: 'Relay Main',
          base_url: 'https://relay.example.com',
          admin_api_key: '***',
          is_primary: true,
          enabled: true,
        },
      ],
    })

    await wrapper.get('[data-testid="relay-provider-delete-1"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('.el-popconfirm').exists()).toBe(true)
    await wrapper.get('[data-testid="relay-provider-confirm-delete-1"]').trigger('click')
    await flushPromises()

    expect(deleteRelayProvider).toHaveBeenCalledWith(1)
  })

  it('prevents duplicate relay deletes while confirmation is in flight', async () => {
    const { deleteRelayProvider } = await import('@/api/relayProvider')
    const pendingDelete = deferred<{ data: { data: null } }>()
    ;(deleteRelayProvider as any).mockReturnValueOnce(pendingDelete.promise)
    const wrapper = await mountSettings({
      relayProviders: [
        {
          id: 1,
          name: 'relay-main',
          display_name: 'Relay Main',
          base_url: 'https://relay.example.com',
          admin_api_key: '***',
          is_primary: true,
          enabled: true,
        },
      ],
    })

    await wrapper.get('[data-testid="relay-provider-delete-1"]').trigger('click')
    await flushPromises()
    const confirmButton = wrapper.get('[data-testid="relay-provider-confirm-delete-1"]')
    await confirmButton.trigger('click')
    await wrapper.vm.$nextTick()

    expect(deleteRelayProvider).toHaveBeenCalledTimes(1)
    expect(confirmButton.attributes('disabled')).toBeDefined()
    expect(confirmButton.classes()).toContain('is-loading')
    await confirmButton.trigger('click')
    expect(deleteRelayProvider).toHaveBeenCalledTimes(1)

    pendingDelete.resolve({ data: { data: null } })
    await flushPromises()
  })

  it('renders system version and update check without binary upgrade controls', async () => {
    const { checkSystemUpdate } = await import('@/api/system')
    const wrapper = await mountSettings()
    await openSettingsSection(wrapper, 'deployment-runtime')
    expect(wrapper.text()).toContain('Deployment & Runtime')
    expect(wrapper.text()).toContain('v0.4.0')
    expect(wrapper.text()).toContain('v0.5.0')
    expect(wrapper.get('[data-testid="deployment-update-check-status"]').text()).toContain('Update checks enabled')
    expect(wrapper.text()).toContain('Check Updates')
    expect(wrapper.text()).not.toContain('Apply Update')
    expect(wrapper.text()).not.toContain('Rollback')
    expect(wrapper.text()).not.toContain('Restart Service')

    const checkButton = wrapper.findAll('button').find((b) => b.text() === 'Check Updates')
    await checkButton!.trigger('click')
    await flushPromises()

    expect(checkSystemUpdate).toHaveBeenCalled()
    expect(wrapper.text()).toContain('Update available')
  })

  it('replaces empty settings tables with actionable Element Plus empty states', async () => {
    const ai = await mountSettings({ relayProviders: [] }, '/settings?section=ai-services')
    expect(ai.get('[data-testid="settings-empty-ai-services"]').classes()).toContain('el-empty')
    expect(ai.find('table').exists()).toBe(false)
    await ai.get('[data-testid="settings-empty-add-relay"]').trigger('click')
    const aiDialog = ai.findComponent(ElDialog)
    expect(ai.get('[data-testid="relay-provider-dialog"]').isVisible()).toBe(true)
    expect(aiDialog.props('appendToBody')).toBe(true)
    expect(aiDialog.props('alignCenter')).toBe(true)

    const platforms = await mountSettings({ providers: [] }, '/settings?section=code-platforms')
    expect(platforms.get('[data-testid="settings-empty-code-platforms"]').classes()).toContain('el-empty')
    expect(platforms.find('table').exists()).toBe(false)
    await platforms.get('[data-testid="settings-empty-add-platform"]').trigger('click')
    await flushPromises()
    const platformDialog = platforms.findComponent(ElDialog)
    expect(platforms.get('[data-testid="code-platform-dialog"]').isVisible()).toBe(true)
    expect(platformDialog.props('appendToBody')).toBe(true)
    expect(platformDialog.props('alignCenter')).toBe(true)

    const credentials = await mountSettings({ credentials: [] }, '/settings?section=advanced-credentials')
    expect(credentials.get('[data-testid="settings-empty-credentials"]').classes()).toContain('el-empty')
    expect(credentials.find('table').exists()).toBe(false)
    await credentials.get('[data-testid="settings-empty-add-credential"]').trigger('click')
    await flushPromises()
    const credentialDialog = credentials.findComponent(ElDialog)
    expect(credentials.get('[data-testid="credential-dialog"]').isVisible()).toBe(true)
    expect(credentialDialog.props('appendToBody')).toBe(true)
    expect(credentialDialog.props('alignCenter')).toBe(true)
  })

  it('shows version check unavailable when latest-release checks are disabled', async () => {
    const { checkSystemUpdate } = await import('@/api/system')
    const wrapper = await mountSettings({
      systemVersion: {
        version: { version: 'v0.4.0', commit: 'abc1234', build_time: '2026-04-08T12:00:00Z' },
        check_enabled: false,
        update_available: false,
      },
    })
    await openSettingsSection(wrapper, 'deployment-runtime')

    expect(wrapper.text()).toContain('Version check unavailable')
    const checkButton = wrapper.findAll('button').find((b) => b.text() === 'Check Updates')
    expect(checkButton!.attributes('disabled')).toBeDefined()

    await checkButton!.trigger('click')
    await flushPromises()

    expect(checkSystemUpdate).not.toHaveBeenCalled()
  })

  it('shows check errors instead of already current for non-comparable versions', async () => {
    const { checkSystemUpdate } = await import('@/api/system')
    ;(checkSystemUpdate as any).mockResolvedValue({
      data: {
        data: {
          version: { version: 'dev', commit: 'abc1234', build_time: '2026-04-08T12:00:00Z' },
          check_enabled: true,
          checked: true,
          check_error: 'current version is not semver',
          update_available: false,
          latest_release: { version: 'v0.5.0', url: 'https://example.com/v0.5.0' },
        },
      },
    })
    const wrapper = await mountSettings({
      systemVersion: {
        version: { version: 'dev', commit: 'abc1234', build_time: '2026-04-08T12:00:00Z' },
        check_enabled: true,
        update_available: false,
      },
    })
    await openSettingsSection(wrapper, 'deployment-runtime')

    const checkButton = wrapper.findAll('button').find((b) => b.text() === 'Check Updates')
    await checkButton!.trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('current version is not semver')
    expect(wrapper.text()).not.toContain('Already current')
  })

  it('shows loading state when code platforms are still loading', async () => {
    const { listProviders } = await import('@/api/scmProvider')
    ;(listProviders as any).mockReturnValue(new Promise(() => {}))

    const router = createTestRouter()
    await router.push('/settings?section=code-platforms')
    await router.isReady()

    const wrapper = mount(SettingsView, {
      global: { plugins: [createPinia(), router] },
    })

    await vi.dynamicImportSettled()
    await wrapper.vm.$nextTick()

    expect(wrapper.text()).toContain('Loading...')
  })
})
