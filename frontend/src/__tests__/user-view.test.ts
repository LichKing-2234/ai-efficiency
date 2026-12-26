import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'
import { ElMessage } from 'element-plus'
import { useAuthStore } from '@/stores/auth'
import UserView from '@/views/UserView.vue'
import { setLocale } from '@/i18n'
import { cleanupTeleportedContent, withTeleportedContent } from './helpers/teleport'

afterEach(cleanupTeleportedContent)

const messageSuccess = vi.spyOn(ElMessage, 'success').mockImplementation(() => undefined as any)
const messageError = vi.spyOn(ElMessage, 'error').mockImplementation(() => undefined as any)

vi.mock('@/api/user', () => ({
  getUserProviders: vi.fn(),
  createGroupCredential: vi.fn(),
  regenerateGroupCredential: vi.fn(),
  getUserProviderModels: vi.fn(),
  testUserProvider: vi.fn(),
}))
vi.mock('@/api/attribution', () => ({
	getReportingReadiness: vi.fn(),
}))

Object.assign(navigator, {
  clipboard: {
    writeText: vi.fn(),
  },
})

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((done) => {
    resolve = done
  })
  return { promise, resolve }
}

function decodeCCSwitchConfig(link: string) {
  const url = new URL(link)
  const config = url.searchParams.get('config')
  if (!config) {
    throw new Error('missing config parameter')
  }
  return JSON.parse(Buffer.from(config, 'base64').toString('utf8'))
}

function createTestRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: { template: '<div>Dashboard</div>' } },
      { path: '/user', component: UserView },
      { path: '/login', component: { template: '<div>Login</div>' } },
    ],
  })
}

async function mountUserView(reportingCapabilities?: { setup_available: boolean; readiness_available: boolean }) {
  const { getUserProviders, getUserProviderModels } = await import('@/api/user')
  const providers = [
    {
      id: 1,
      name: 'staging',
      display_name: 'Staging',
      base_url: 'https://staging.example.com',
      default_model: 'claude-sonnet',
      is_primary: false,
      groups: [
        {
          group_id: '42',
          group_name: 'OpenAI-Staging',
          platform: 'openai',
          supported_protocols: ['responses', 'chat_completions'],
          recommended_protocol: 'responses',
          credential: { state: 'missing' },
        },
      ],
    },
    {
      id: 2,
      name: 'prod',
      display_name: 'Production',
      base_url: 'https://prod.example.com',
      default_model: 'claude-sonnet',
      is_primary: true,
      groups: [
        {
          group_id: '43',
          group_name: 'Group Beta',
          platform: 'anthropic',
          supported_protocols: ['messages', 'responses', 'chat_completions'],
          recommended_protocol: 'messages',
          credential: { state: 'existing_hidden', api_key_id: 22, name: 'alice', status: 'active', key: 'sk-existing-claude-123456' },
        },
        {
          group_id: '42',
          group_name: 'Group Alpha',
          platform: 'openai',
          supported_protocols: ['responses', 'chat_completions'],
          recommended_protocol: 'responses',
          credential: { state: 'missing' },
        },
        {
          group_id: '44',
          group_name: 'Group Gamma',
          platform: 'openai',
          supported_protocols: ['responses', 'chat_completions', 'messages'],
          recommended_protocol: 'responses',
          credential: { state: 'existing_hidden', api_key_id: 23, name: 'alice', status: 'active', key: 'sk-existing-openai-123456' },
        },
        {
          group_id: '45',
          group_name: 'Group Delta',
          platform: 'gemini',
          supported_protocols: ['generate_content', 'chat_completions'],
          recommended_protocol: 'generate_content',
          credential: { state: 'existing_hidden', api_key_id: 24, name: 'alice', status: 'active', key: 'sk-existing-gemini-123456' },
        },
        {
          group_id: '46',
          group_name: 'Agentopenai',
          platform: 'openai',
          supported_protocols: ['responses', 'chat_completions'],
          recommended_protocol: 'responses',
          credential: { state: 'existing_hidden', api_key_id: 25, name: 'alice', status: 'active', key: 'sk-existing-agent-openai-123456' },
        },
        {
          group_id: '47',
          group_name: 'Agentanthropic',
          platform: 'anthropic',
          supported_protocols: ['messages', 'responses', 'chat_completions'],
          recommended_protocol: 'messages',
          credential: { state: 'existing_hidden', api_key_id: 26, name: 'alice', status: 'active', key: 'sk-existing-agent-anthropic-123456' },
        },
        {
          group_id: '48',
          group_name: 'Agentgemini',
          platform: 'gemini',
          supported_protocols: ['generate_content', 'chat_completions'],
          recommended_protocol: 'generate_content',
          credential: { state: 'existing_hidden', api_key_id: 27, name: 'alice', status: 'active', key: 'sk-existing-agent-gemini-123456' },
        },
        {
          group_id: '49',
          group_name: 'Group Antigravity',
          platform: 'antigravity',
          supported_protocols: ['messages', 'antigravity_generate_content'],
          recommended_protocol: 'messages',
          credential: { state: 'existing_hidden', api_key_id: 28, name: 'alice', status: 'active', key: 'sk-existing-antigravity-123456' },
        },
        {
          group_id: '50',
          group_name: 'Group Grok',
          platform: 'grok',
          supported_protocols: ['responses', 'chat_completions', 'messages'],
          recommended_protocol: 'responses',
          credential: { state: 'existing_hidden', api_key_id: 29, name: 'alice', status: 'active', key: 'sk-existing-grok-123456' },
        },
      ],
    },
  ]
  ;(getUserProviders as any).mockResolvedValue({
    data: {
      data: {
        providers,
        message: '',
      },
    },
  })
  ;(getUserProviderModels as any).mockImplementation((_providerId: number, _groupId: string, platform: string) => {
    const models = platform === 'gemini'
      ? [
          { id: 'gemini-3.1-pro-preview', display_name: 'Gemini 3.1 Pro Preview' },
        ]
      : platform === 'openai'
      ? [
          { id: 'gpt-5.4', display_name: 'GPT-5.4' },
          { id: 'gpt-5.5', display_name: 'GPT-5.5' },
        ]
      : [
          { id: 'claude-sonnet-4-6', display_name: 'Claude Sonnet 4.6' },
          { id: 'claude-opus-4-6', display_name: 'Claude Opus 4.6' },
        ]
    return Promise.resolve({ data: { data: { models } } })
  })

  const pinia = createPinia()
  setActivePinia(pinia)
  const auth = useAuthStore(pinia)
  auth.token = 'token'
  auth.user = { id: 1, username: 'alice', email: 'alice@example.com', role: 'user', auth_source: 'relay_sso', reporting_capabilities: reportingCapabilities, guides: {
      ccswitch: { label: 'Illustrated guides', url: 'https://confluence.example.com/ccswitch-guide' },
      dsh: { label: 'DSH guide', url: 'https://guides.example.com/dsh' },
      qoder: { label: 'Qoder', url: 'https://downloads.example.com/qoder' },
      ccswitch_download: { url: 'https://ccswitch.io/download' },
    } }

  const router = createTestRouter()
  await router.push('/user')
  await router.isReady()

  const wrapper = mount(UserView, {
    global: {
      plugins: [pinia, router],
      stubs: {
        AppLayout: {
          template: '<div><slot /></div>',
        },
      },
    },
  })
  await flushPromises()
  return { wrapper: withTeleportedContent(wrapper), router, auth }
}

async function mountUserViewWithProviders(providers: any[]) {
  const { getUserProviders, getUserProviderModels } = await import('@/api/user')
  ;(getUserProviders as any).mockResolvedValue({
    data: {
      data: {
        providers,
        message: '',
      },
    },
  })
  ;(getUserProviderModels as any).mockResolvedValue({ data: { data: { models: [] } } })

  const pinia = createPinia()
  setActivePinia(pinia)
  const auth = useAuthStore(pinia)
  auth.token = 'token'
  auth.user = { id: 1, username: 'alice', email: 'alice@example.com', role: 'user', auth_source: 'relay_sso' }

  const router = createTestRouter()
  await router.push('/user')
  await router.isReady()

  const wrapper = mount(UserView, {
    global: {
      plugins: [pinia, router],
      stubs: {
        AppLayout: {
          template: '<div><slot /></div>',
        },
      },
    },
  })
  await flushPromises()
  return { wrapper: withTeleportedContent(wrapper), router }
}

async function selectProviderModel(wrapper: any, label: string, value = label) {
  const select = wrapper.get('[data-testid="user-provider-test-model"]')
  if (select.element.tagName === 'INPUT') {
    await select.setValue(value)
    return
  }
  expect(select.text()).toContain(label)
  const component = wrapper.findAllComponents({ name: 'ElSelect' })
    .find((candidate: any) => candidate.attributes('data-testid') === 'user-provider-test-model')
  expect(component).toBeTruthy()
  component!.vm.$emit('update:modelValue', value)
  component!.vm.$emit('change', value)
  await flushPromises()
}

async function openOnboardingStep(wrapper: any, step: 0 | 1 | 2) {
  await wrapper.get(`[data-testid="onboarding-step-button-${step}"]`).trigger('click')
  await flushPromises()
}

async function selectAccessGroup(wrapper: any, groupID: string) {
  await openOnboardingStep(wrapper, 0)
  await wrapper.get(`[data-testid="group-${groupID}"]`).trigger('click')
  await flushPromises()
}

async function openConfigurationMethods(wrapper: any) {
  await openOnboardingStep(wrapper, 2)
  return wrapper.get('[data-testid="configuration-methods"]')
}

async function reviewedImport(wrapper: Awaited<ReturnType<typeof mountUserView>>['wrapper'], target: string) {
  const trigger = wrapper.get(`[data-testid="ccswitch-import-${target}"]`)
  expect(trigger.attributes('href')).toBeUndefined()
  await trigger.trigger('click')
  await flushPromises()
  const href = wrapper.get('[data-testid="confirm-client-import"]').attributes('href') ?? ''
  await wrapper.get('[data-testid="cancel-setup-action"]').trigger('click')
  await flushPromises()
  return href
}

describe('UserView', () => {
  beforeEach(() => {
    setLocale('en-US')
    vi.clearAllMocks()
    vi.stubGlobal('confirm', vi.fn(() => true))
  })

  it('does not mount reporting setup or call readiness when the capability is off', async () => {
    const attributionApi = await import('@/api/attribution')
    const { wrapper } = await mountUserView()
    expect(wrapper.find('[data-testid="reporting-full-guide"]').exists()).toBe(false)
    expect(attributionApi.getReportingReadiness).not.toHaveBeenCalled()
  })

  it('keeps v2 Activity reporting separate with the normal path and collapsed advanced commands', async () => {
    const attributionApi = await import('@/api/attribution')
    vi.mocked(attributionApi.getReportingReadiness).mockResolvedValue({
      data: { data: { state: 'waiting_for_data', retryable: false } },
    } as any)

    const { wrapper } = await mountUserView({ setup_available: true, readiness_available: true })
    const guide = wrapper.get('[data-testid="reporting-full-guide"]')
    expect(guide.classes()).toContain('w-full')
    expect(guide.text()).toContain('AI Coding Activity reporting')
    expect(guide.text()).toContain('Codex HTTP reporting')
    expect(guide.text()).toContain('Waiting for the first accepted commit')
    const normal = guide.get('[data-testid="reporting-normal-commands"]')
    expect(normal.text()).toContain('ae-cli login')
    expect(normal.text()).toContain('ae-cli discover')
    expect(normal.text()).not.toContain('ae-cli attribution enable')
    expect(normal.text()).not.toContain('OTel')

    const advanced = guide.get('[data-testid="reporting-advanced"]')
    expect(advanced.classes()).toContain('el-collapse')
    expect(advanced.classes()).not.toContain('px-4')
    expect(advanced.get('[data-testid="reporting-advanced-title"]').classes()).toContain('px-4')
    expect(advanced.get('[data-testid="reporting-advanced-content"]').classes()).toContain('px-4')
    const trigger = advanced.get('.el-collapse-item__header')
    expect(trigger.attributes('aria-expanded')).toBe('false')
    expect(guide.text()).toContain('Advanced command reference')

    await trigger.trigger('click')
    await flushPromises()
    expect(trigger.attributes('aria-expanded')).toBe('true')
    expect(advanced.text()).toContain('ae-cli attribution status')
    expect(advanced.text()).toContain('ae-cli doctor')
    expect(advanced.text()).toContain('ae-cli sync')
    expect(advanced.text()).toContain('ae-cli hooks status --uploads')
    expect(advanced.text()).toContain('ae-cli init --hooks repo')
    expect(advanced.text()).toContain('Use repo-local init only when managed global hooks are unavailable')
    expect(advanced.text()).not.toContain('ae-cli attribution enable')
    expect(guide.text()).not.toMatch(/Claude|Gemini|Kiro|WebSocket|OTel/)
  })

  it('shows setup without requesting readiness when only setup is available', async () => {
    const attributionApi = await import('@/api/attribution')
    const { wrapper } = await mountUserView({ setup_available: true, readiness_available: false })
    expect(wrapper.get('[data-testid="reporting-full-guide"]').text()).toContain('AI Coding Activity reporting')
    expect(attributionApi.getReportingReadiness).not.toHaveBeenCalled()
  })

  it('renders the reporting guide in Chinese without changing command semantics', async () => {
    setLocale('zh-CN')
    const attributionApi = await import('@/api/attribution')
    vi.mocked(attributionApi.getReportingReadiness).mockResolvedValue({
      data: { data: { state: 'active', retryable: false, latest_accepted_at: '2026-08-10T09:30:00Z' } },
    } as any)
    const { wrapper } = await mountUserView({ setup_available: true, readiness_available: true })
    const guide = wrapper.get('[data-testid="reporting-full-guide"]')
    expect(guide.text()).toContain('AI 开发动态上报')
    expect(guide.text()).toContain('Codex 开发动态上报正常')
    expect(guide.text()).toContain('ae-cli discover')
    expect(guide.text()).not.toContain('ae-cli attribution enable')
  })

  it('loads profile and provider data, selects primary provider by default, and renders group info', async () => {
    const { wrapper } = await mountUserView()
    const refresh = wrapper.findAll('button').find((button) => button.text() === 'Refresh')
    expect(refresh?.classes()).toContain('el-button')
    expect(wrapper.text()).toContain('AI setup and configuration')
    expect(wrapper.text()).toContain('Choose an access group, create an API key')
    expect(wrapper.text()).toContain('Finish setup in 3 steps')
    expect(wrapper.text()).toContain('alice@example.com')
    expect(wrapper.text()).toContain('Production')
    expect(wrapper.text()).not.toContain('Advanced command reference')
    expect(wrapper.text()).not.toContain('Manual backfill / recovery')
    expect(wrapper.text()).not.toContain('ae-cli sync')
    expect(wrapper.text()).not.toContain('ae-cli hooks status --uploads')
    expect(wrapper.text()).not.toContain('Create or manage my API key')
    expect(wrapper.text()).not.toContain("I'm a developer")
    expect(wrapper.text()).not.toContain("I'm not a developer")
    await openOnboardingStep(wrapper, 0)
    expect(wrapper.text()).toContain('Group Beta')
    expect(wrapper.text()).toContain('Platform: anthropic')
    expect(wrapper.text()).not.toContain('default_model')
  })

  it('keeps reachable step titles as keyboard-accessible review navigation', async () => {
    const { wrapper } = await mountUserView()

    const stepButtons = [0, 1, 2].map((step) => wrapper.get(`[data-testid="onboarding-step-button-${step}"]`))
    expect(stepButtons.every((button) => button.classes().includes('el-button'))).toBe(true)
    expect(stepButtons.every((button) => button.element.tagName === 'BUTTON')).toBe(true)
    expect(stepButtons[0]!.text()).toContain('Access & key')
    expect(stepButtons[1]!.text()).toContain('Test connection')
    expect(stepButtons[2]!.text()).toContain('Configure tools')

    await stepButtons[1].trigger('click')
    expect(wrapper.find('[data-testid="onboarding-step-1"]').exists()).toBe(true)

    await stepButtons[2].trigger('click')
    expect(wrapper.find('[data-testid="configuration-methods"]').exists()).toBe(true)
  })

  it('uses bordered Element Plus radio options for access-provider selection', async () => {
    const { wrapper } = await mountUserView()

    const providerOptions = wrapper.findAllComponents({ name: 'ElRadio' })
      .filter((component) => component.attributes('data-testid')?.startsWith('provider-'))
    expect(providerOptions).toHaveLength(2)
    expect(providerOptions.every((component) => component.props('border') === true)).toBe(true)
  })

  it('renders access groups as radio choices without primary-command styling', async () => {
    const { wrapper } = await mountUserView()
    await openOnboardingStep(wrapper, 0)

    const groupOptions = wrapper.findAllComponents({ name: 'ElRadio' })
      .filter((component) => component.attributes('data-testid')?.startsWith('group-'))
    expect(groupOptions).toHaveLength(9)
    expect(groupOptions.every((option) => option.props('border'))).toBe(true)
    expect(wrapper.get('[data-testid="group-43"]').attributes('data-selected')).toBe('true')
    expect(wrapper.get('[data-testid="group-42"]').attributes('data-selected')).toBe('false')
    expect(wrapper.get('[data-testid="group-43"] input').element).toHaveProperty('checked', true)
    expect(wrapper.get('[data-testid="group-42"] input').element).toHaveProperty('checked', false)
  })

  it('keeps existing-key onboarding on access-group selection until the key step is explicitly opened', async () => {
    const { wrapper } = await mountUserView()

    expect(wrapper.find('[data-testid="onboarding-step-0"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="onboarding-step-1"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('sk-exi...3456')

    const continueButton = wrapper.get('[data-testid="primary-onboarding-action"]')
    expect(continueButton.text()).toBe('Next: Connection test')
    await continueButton.trigger('click')

    expect(wrapper.find('[data-testid="onboarding-step-1"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('sk-exi...3456')
  })

  it('keeps the stepper current marker aligned with the visible onboarding panel', async () => {
    const { testUserProvider } = await import('@/api/user')
    ;(testUserProvider as any).mockResolvedValue({
      data: { data: { success: true, message: 'Connection successful', response: 'pong' } },
    })

    const { wrapper } = await mountUserView()
    const currentStep = () => wrapper
      .findAll('[data-testid^="onboarding-step-button-"]')
      .findIndex((step) => step.attributes('aria-current') === 'step')

    expect(wrapper.find('[data-testid="onboarding-step-0"]').exists()).toBe(true)
    expect(currentStep()).toBe(0)

    await wrapper.get('[data-testid="primary-onboarding-action"]').trigger('click')
    expect(wrapper.find('[data-testid="onboarding-step-1"]').exists()).toBe(true)
    expect(currentStep()).toBe(1)

    await selectProviderModel(wrapper, 'Claude Sonnet 4.6', 'claude-sonnet-4-6')
    await wrapper.get('[data-testid="user-provider-test-run"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="onboarding-step-1"]').exists()).toBe(true)
    expect(currentStep()).toBe(1)

    await wrapper.get('[data-testid="onboarding-next-configuration"]').trigger('click')
    expect(wrapper.find('[data-testid="configuration-methods"]').exists()).toBe(true)
    expect(currentStep()).toBe(2)
  })

  it('does not mark skipped onboarding steps successful when configuration is opened before testing', async () => {
    const { wrapper } = await mountUserView()

    await openConfigurationMethods(wrapper)

    expect(wrapper.find('[data-testid="configuration-methods"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="onboarding-step-button-1"]').attributes('data-complete')).toBe('false')
  })

  it('does not mark onboarding steps successful after a failed test while reviewing configuration or earlier steps', async () => {
    const { testUserProvider } = await import('@/api/user')
    ;(testUserProvider as any).mockRejectedValue({ response: { data: { message: 'Connection failed' } } })

    const { wrapper } = await mountUserView()
    await openOnboardingStep(wrapper, 1)
    await selectProviderModel(wrapper, 'Claude Sonnet 4.6', 'claude-sonnet-4-6')
    await wrapper.get('[data-testid="user-provider-test-run"]').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('Connection failed')
    await openConfigurationMethods(wrapper)
    expect(wrapper.get('[data-testid="onboarding-step-button-1"]').attributes('data-complete')).toBe('false')

    await openOnboardingStep(wrapper, 1)
    expect(wrapper.find('[data-testid="onboarding-step-1"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="onboarding-step-button-1"]').attributes('data-complete')).toBe('false')
  })

  it('keeps the summary and primary action stacked until the wide-content breakpoint', async () => {
    const { wrapper } = await mountUserView()
    await selectAccessGroup(wrapper, '42')

    const pageGrid = wrapper.get('[data-testid="user-page-grid"]')
    const summaryColumn = wrapper.get('[data-testid="user-summary-column"]')
    const onboardingColumn = wrapper.get('[data-testid="user-onboarding-column"]')
    const stepHeader = wrapper.get('[data-testid="onboarding-step-header"]')
    const primaryAction = wrapper.get('[data-testid="primary-onboarding-action"]')

    expect(pageGrid.classes()).toContain('xl:grid-cols-[minmax(0,1fr)_300px]')
    expect(pageGrid.classes()).not.toContain('lg:grid-cols-[320px_minmax(0,1fr)]')
    expect(summaryColumn.classes()).toContain('order-2')
    expect(onboardingColumn.classes()).toContain('order-1')
    expect(stepHeader.classes()).toContain('xl:flex-row')
    expect(primaryAction.classes()).toContain('w-full')
    expect(primaryAction.classes()).toContain('xl:w-auto')
  })

  it('shows one compact progress row with the current access context, never marking a skipped test passed', async () => {
    const { wrapper } = await mountUserView()
    expect(wrapper.get('[data-testid="onboarding-steps"]').classes()).toContain('grid-cols-3')
    expect(wrapper.get('[data-testid="onboarding-step-0"]').text()).toContain('Production')
    expect(wrapper.get('[data-testid="group-43"]').text()).toContain('anthropic')
    expect(wrapper.get('[data-testid="group-42"]').text()).toContain('Needs setup')
    await wrapper.get('[data-testid="skip-connection-test"]').trigger('click')
    expect(wrapper.get('[data-testid="onboarding-step-button-1"]').text()).toContain('Skipped')
    expect(wrapper.get('[data-testid="setup-summary"]').text()).toContain('Group Beta')
    expect(wrapper.get('[data-testid="setup-summary"]').text()).toContain('Skipped')
    await wrapper.get('[data-testid="change-access-group"]').trigger('click')
    await selectAccessGroup(wrapper, '42')
    expect(wrapper.find('[data-testid="skip-connection-test"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="onboarding-step-button-1"]').text()).toContain('Not tested')
  })

  it('reviews the destination before importing, distinguishes a request from user confirmation and resets on change', async () => {
    const { wrapper } = await mountUserView()
    await openConfigurationMethods(wrapper)
    expect(wrapper.find('a[href^="ccswitch:"]').exists()).toBe(false)
    await wrapper.get('[data-testid="start-client-import"]').trigger('click')
    await flushPromises()
    const review = wrapper.get('[data-testid="setup-action-review"]')
    expect(review.text()).toContain('Group Beta')
    expect(review.text()).toContain('Claude')
    expect(review.text()).not.toContain('sk-existing')
    expect(wrapper.get('[data-testid="confirm-client-import"]').attributes('href')).toContain('app=claude')
    const confirm = wrapper.get('[data-testid="confirm-client-import"]')
    confirm.element.addEventListener('click', event => event.preventDefault(), { once: true })
    await confirm.trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="setup-summary"]').text()).toContain('Check in client')
    expect(wrapper.get('[data-testid="onboarding-step-button-2"]').attributes('data-complete')).toBe('false')
    await wrapper.get('[data-testid="confirm-local-setup"]').trigger('click')
    expect(wrapper.get('[data-testid="onboarding-step-button-2"]').attributes('data-complete')).toBe('true')
    expect(wrapper.get('[data-testid="setup-summary"]').text()).toContain('Confirmed by you')
    await wrapper.get('[data-testid="config-method-manual"]').trigger('click')
    expect(wrapper.get('[data-testid="onboarding-step-button-2"]').attributes('data-complete')).toBe('false')
  })

  it('advances only after successful copies and cancels a secret file without copying it', async () => {
    const { wrapper } = await mountUserView()
    await selectAccessGroup(wrapper, '44')
    await openConfigurationMethods(wrapper)
    await wrapper.get('[data-testid="config-method-manual"]').trigger('click')
    const next = () => wrapper.get('[data-testid="copy-next-snippet"]')
    expect(next().text()).toContain('1 / 2')
    vi.mocked(navigator.clipboard.writeText).mockRejectedValueOnce(new Error('denied'))
    await next().trigger('click')
    await flushPromises()
    expect(next().text()).toContain('1 / 2')
    await next().trigger('click')
    await flushPromises()
    expect(next().text()).toContain('2 / 2')
    await next().trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="setup-action-review"]').text()).toContain('auth.json')
    expect(wrapper.text()).not.toContain('sk-existing-openai-123456')
    await wrapper.get('[data-testid="cancel-setup-action"]').trigger('click')
    expect(navigator.clipboard.writeText).toHaveBeenCalledTimes(2)
    await next().trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="confirm-manual-config-copy"]').trigger('click')
    await flushPromises()
    expect(navigator.clipboard.writeText).toHaveBeenLastCalledWith(expect.stringContaining('sk-existing-openai-123456'))
    expect(wrapper.find('[data-testid="confirm-local-setup"]').exists()).toBe(true)
    await openOnboardingStep(wrapper, 1)
    await selectProviderModel(wrapper, 'GPT-5.4', 'gpt-other')
    await openConfigurationMethods(wrapper)
    expect(next().text()).toContain('1 / 2')
  })

  it('uses bordered Element Plus radio options for configuration-method selection', async () => {
    const { wrapper } = await mountUserView()
    await openConfigurationMethods(wrapper)
    const manualMethod = wrapper.findAllComponents({ name: 'ElRadio' })
      .find((component) => component.attributes('data-testid') === 'config-method-manual')

    expect(manualMethod).toBeDefined()
    expect(manualMethod!.props('border')).toBe(true)
    await manualMethod!.trigger('click')
    expect(wrapper.text()).toContain('Manual configuration values')
  })

  it('tracks keyboard changes emitted by the method radio group in both directions', async () => {
    const { wrapper } = await mountUserView()
    await openConfigurationMethods(wrapper)
    const group = wrapper.findAllComponents({ name: 'ElRadioGroup' })
      .find(component => component.find('[data-testid="config-method-manual"]').exists())!
    group.vm.$emit('update:modelValue', 'manual')
    await flushPromises()
    expect(wrapper.text()).toContain('Manual configuration values')
    group.vm.$emit('update:modelValue', 'ccswitch')
    await flushPromises()
    expect(wrapper.find('[data-testid="ccswitch-download"]').exists()).toBe(true)
    expect(wrapper.text()).not.toContain('Manual configuration values')
  })

  it('keeps configuration methods equal-height and recommends CC Switch by default', async () => {
    const { wrapper } = await mountUserView()
    await openConfigurationMethods(wrapper)

    const methodGroup = wrapper.findAllComponents({ name: 'ElRadioGroup' })
      .find((component) => component.classes().includes('lg:grid-cols-3'))
    const methodOptions = wrapper.findAllComponents({ name: 'ElRadio' })
      .filter((component) => component.attributes('data-testid')?.startsWith('config-method-'))

    expect(methodGroup).toBeDefined()
    expect(methodGroup!.classes()).toContain('!items-stretch')
    expect(methodGroup!.props('modelValue')).toBe('ccswitch')
    expect(methodOptions).toHaveLength(2)
    expect(methodOptions.every((component) => component.classes().includes('!h-full'))).toBe(true)
    expect(wrapper.get('[data-testid="config-method-recommended"]').text()).toBe('Recommended')
  })

  it('uses user-facing setup labels instead of raw credential labels', async () => {
    const { wrapper } = await mountUserView()

    expect(wrapper.text()).toContain('Your account')
    expect(wrapper.text()).toContain('Relay SSO')
    expect(wrapper.text()).toContain('AI access')
    expect(wrapper.text()).toContain('Access & key')
    expect(wrapper.text()).toContain('Ready to use')
    expect(wrapper.text()).toContain('Test connection')
    expect(wrapper.text()).toContain('Configure tools')
    await openOnboardingStep(wrapper, 1)
    expect(wrapper.text()).toContain('Connection test')
    expect(wrapper.text()).not.toContain('Profile Summary')
    expect(wrapper.text()).not.toContain('Provider & Group Credential')
    expect(wrapper.text()).not.toContain('Credential state')
    expect(wrapper.text()).not.toContain('Current Secret')
    expect(wrapper.text()).not.toContain('relay_sso')
    expect(wrapper.text()).not.toContain('relay response')
  })

  it('shows create and continue as the primary action when the selected group has no key', async () => {
    const { wrapper } = await mountUserView()

    await selectAccessGroup(wrapper, '42')

    expect(wrapper.get('[data-testid="primary-onboarding-action"]').text()).toBe('Create API key and continue')
    expect(wrapper.find('[data-testid="configuration-methods"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain("I'm a developer")
    expect(wrapper.text()).not.toContain("I'm not a developer")
  })

  it('keeps configuration reachable with a key and continues explicitly after a successful test', async () => {
    const { createGroupCredential, testUserProvider } = await import('@/api/user')
    ;(createGroupCredential as any).mockResolvedValue({
      data: { data: { api_key_id: 7, name: 'alice', status: 'active', secret: 'sk-openai' } },
    })
    ;(testUserProvider as any).mockResolvedValue({
      data: { data: { success: true, message: 'Connection successful', response: 'pong' } },
    })

    const { wrapper } = await mountUserView()
    await selectAccessGroup(wrapper, '42')
    await wrapper.get('[data-testid="primary-onboarding-action"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="onboarding-step-1"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="user-provider-test-run"]').text()).toBe('Run connection test')
    const methods = await openConfigurationMethods(wrapper)
    expect(methods.text()).toContain('Manual configuration')
    expect(methods.text()).toContain('CC Switch configuration')

    await openOnboardingStep(wrapper, 1)
    await selectProviderModel(wrapper, 'GPT-5.4', 'gpt-5.4')
    await wrapper.get('[data-testid="user-provider-test-run"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="onboarding-step-1"]').exists()).toBe(true)
    expect((testUserProvider as any).mock.calls).toHaveLength(1)
    expect(wrapper.text()).toContain('Connection successful')
    expect(wrapper.find('[data-testid="configuration-methods"]').exists()).toBe(false)

    const continueButton = wrapper.get('[data-testid="onboarding-next-configuration"]')
    expect(continueButton.text()).toBe('Next: Configure tools')
    await continueButton.trigger('click')

    expect(wrapper.find('[data-testid="configuration-methods"]').exists()).toBe(true)
    await openOnboardingStep(wrapper, 1)
    await wrapper.get('[data-testid="user-provider-test-run"]').trigger('click')
    await flushPromises()
    expect((testUserProvider as any).mock.calls).toHaveLength(2)
  })

  it('shows a clear empty state when no access groups are available', async () => {
    const { wrapper } = await mountUserViewWithProviders([
      {
        id: 9,
        name: 'empty',
        display_name: 'Empty',
        base_url: 'https://empty.example.com',
        default_model: 'claude-sonnet',
        is_primary: true,
        groups: [],
      },
    ])

    expect(wrapper.text()).toContain('No access group available yet')
    expect(wrapper.text()).toContain('Ask an admin to grant an access group before continuing')
    expect(wrapper.find('[data-testid="create-key"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="configuration-methods"]').exists()).toBe(false)
  })

  it('prefers the first provider with groups when the primary provider has none', async () => {
    const { wrapper } = await mountUserViewWithProviders([
      {
        id: 9,
        name: 'empty',
        display_name: 'Empty',
        base_url: 'https://empty.example.com',
        default_model: 'claude-sonnet',
        is_primary: true,
        groups: [],
      },
      {
        id: 10,
        name: 'usable',
        display_name: 'Usable',
        base_url: 'https://usable.example.com',
        default_model: 'claude-sonnet',
        is_primary: false,
        groups: [
          {
            group_id: '77',
            group_name: 'Usable Group',
            platform: 'anthropic',
            credential: { state: 'existing_hidden', api_key_id: 31, name: 'alice', status: 'active', key: 'sk-usable' },
          },
        ],
      },
    ])

    await openOnboardingStep(wrapper, 0)
    expect(wrapper.text()).toContain('Usable Group')
    expect(wrapper.text()).not.toContain('This access source has no groups available')
  })

  it('clears the successful test state when switching groups or regenerating the key', async () => {
    const { testUserProvider, regenerateGroupCredential } = await import('@/api/user')
    ;(testUserProvider as any).mockResolvedValue({
      data: { data: { success: true, message: 'Connection successful', response: 'pong' } },
    })
    ;(regenerateGroupCredential as any).mockResolvedValue({
      data: { data: { api_key_id: 99, name: 'alice', status: 'active', secret: 'sk-regenerated' } },
    })

    const { wrapper } = await mountUserView()
    await openOnboardingStep(wrapper, 1)
    await selectProviderModel(wrapper, 'Claude Sonnet 4.6', 'claude-sonnet-4-6')
    await wrapper.get('[data-testid="user-provider-test-run"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="onboarding-step-1"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('Connection successful')
    await wrapper.get('[data-testid="copy-key"]').trigger('click')
    expect(wrapper.text()).toContain('Confirm copy API key')

    await selectAccessGroup(wrapper, '44')
    expect(wrapper.find('[data-testid="onboarding-step-0"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="configuration-methods"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Connection successful')
    expect(wrapper.text()).not.toContain('Confirm copy API key')

    await wrapper.get('[data-testid="provider-1"]').trigger('click')
    expect(wrapper.find('[data-testid="onboarding-step-0"]').exists()).toBe(true)

    await wrapper.get('[data-testid="provider-2"]').trigger('click')
    await selectAccessGroup(wrapper, '43')
    await openOnboardingStep(wrapper, 1)
    await wrapper.get('[data-testid="regenerate-key"]').trigger('click')
    await wrapper.get('[data-testid="confirm-secret-action"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="onboarding-step-1"]').exists()).toBe(true)
    expect(wrapper.text()).not.toContain('Connection successful')
  })

  it('shows only the matching CC Switch import target for the selected group platform', async () => {
    const { wrapper } = await mountUserView()

    const methods = (await openConfigurationMethods(wrapper)).text()
    expect(methods).toContain('CC Switch configuration')
    expect(methods).toContain('Import to Claude')
    expect(methods).not.toContain('Import to Codex')
    expect(methods).not.toContain('Import to Gemini')
    expect(methods).toContain('Download CC Switch')
  })

  it('routes a DeepSeek access group through the OpenAI tool-configuration path', async () => {
    const { wrapper } = await mountUserViewWithProviders([
      {
        id: 2,
        name: 'example',
        display_name: 'Example AI',
        base_url: 'https://api.example.com',
        default_model: 'deepseek-chat',
        is_primary: true,
        groups: [
          {
            group_id: '52',
            group_name: 'Group Alpha',
            platform: 'deepseek',
            supported_protocols: ['responses', 'chat_completions'],
            recommended_protocol: 'responses',
            credential: {
              state: 'existing_hidden',
              api_key_id: 31,
              name: 'alice',
              status: 'active',
              key: 'sk-existing-deepseek-123456',
            },
          },
        ],
      },
    ])

    await openConfigurationMethods(wrapper)

    const methodGroup = wrapper.findAllComponents({ name: 'ElRadioGroup' })
      .find((component) => component.classes().includes('lg:grid-cols-3'))
    const methodOptions = wrapper.findAllComponents({ name: 'ElRadio' })
      .filter((component) => component.attributes('data-testid')?.startsWith('config-method-'))
    expect(methodOptions).toHaveLength(2)
    expect(methodGroup!.props('modelValue')).toBe('ccswitch')
    expect(await reviewedImport(wrapper, 'codex')).toContain('app=codex')

    await wrapper.get('[data-testid="config-method-manual"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('~/.codex/config.toml')
    expect(wrapper.text()).toContain('~/.codex/auth.json')
  })

  it('documents the confirm-dialog switch and the restart the import link cannot do', async () => {
    const { wrapper } = await mountUserView()

    await openConfigurationMethods(wrapper)
    await wrapper.get('[data-testid="config-method-ccswitch"]').trigger('click')

    const steps = wrapper.get('[data-testid="ccswitch-steps"]')
    expect(steps.findAll('li')).toHaveLength(2)
    const text = steps.text()
    expect(text).toContain('Switch to this provider after import')
    expect(text).toContain('Restart the client')
    expect(wrapper.get('[data-testid="ccswitch-fallback"]').text()).toContain('choose "Open"')
    expect(wrapper.get('[data-testid="ccswitch-codex-warning-hint"]').text()).toContain('unrecognized configuration setting')
    const download = wrapper.get('[data-testid="ccswitch-download"]')
    expect(download.findAll('a')).toHaveLength(1)
    const official = wrapper.get('[data-testid="ccswitch-download-link"]')
    expect(official.text()).toBe('Download CC Switch')
    expect(official.attributes('href')).toBe('https://ccswitch.io/download')
  })

  it('links the internal screenshot walkthrough next to the import buttons', async () => {
    const { wrapper } = await mountUserView()

    await openConfigurationMethods(wrapper)
    await wrapper.get('[data-testid="config-method-ccswitch"]').trigger('click')

    const tutorial = wrapper.get('[data-testid="ccswitch-tutorial"]')
    const links = tutorial.findAll('a')
    expect(links).toHaveLength(1)
    expect(links[0]!.attributes('href')).toBe('https://confluence.example.com/ccswitch-guide')
    expect(links[0]!.text()).toBe('Illustrated guides')
  })

  it('hides the walkthrough link when the deployment configures no guide', async () => {
    const { wrapper, auth } = await mountUserView()

    await openConfigurationMethods(wrapper)
    await wrapper.get('[data-testid="config-method-ccswitch"]').trigger('click')
    expect(wrapper.find('[data-testid="ccswitch-tutorial"]').exists()).toBe(true)

    auth.user = { ...auth.user!, guides: undefined }
    await flushPromises()

    expect(wrapper.find('[data-testid="ccswitch-tutorial"]').exists()).toBe(false)
  })

  it('does not map the selected connection-test model in the Claude CC Switch import link', async () => {
    const { wrapper } = await mountUserView()

    await openConfigurationMethods(wrapper)
    await wrapper.get('[data-testid="config-method-ccswitch"]').trigger('click')
    const href = await reviewedImport(wrapper, 'claude')
    expect(href).toContain('app=claude')
    expect(href).toContain('configFormat=json')
    expect(href).not.toContain('model=claude-sonnet-4-6')

    expect(decodeCCSwitchConfig(href)).toEqual({
      env: {
        ANTHROPIC_BASE_URL: 'https://prod.example.com',
        ANTHROPIC_AUTH_TOKEN: 'sk-existing-claude-123456',
        CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC: '1',
      },
    })
  })

  it('passes an explicit Codex model in the OpenAI CC Switch import link', async () => {
    const { createGroupCredential } = await import('@/api/user')
    ;(createGroupCredential as any).mockResolvedValue({
      data: { data: { api_key_id: 7, name: 'alice', status: 'active', secret: 'sk-openai' } },
    })

    const { wrapper } = await mountUserView()
    await selectAccessGroup(wrapper, '42')
    await wrapper.get('[data-testid="primary-onboarding-action"]').trigger('click')
    await flushPromises()

    await openConfigurationMethods(wrapper)
    await wrapper.get('[data-testid="config-method-ccswitch"]').trigger('click')
    const href = await reviewedImport(wrapper, 'codex')
    expect(href).toContain('app=codex')
    expect(href).toContain('configFormat=json')
    expect(href).not.toContain('model=gpt-5.4')

    expect(decodeCCSwitchConfig(href)).toEqual({
      auth: {
        OPENAI_API_KEY: 'sk-openai',
      },
      config: [
        'model_provider = "custom"',
        'model = "gpt-5.4"',
        'review_model = "gpt-5.4"',
        '',
        '[model_providers.custom]',
        'name = "Production / Group Alpha"',
        'base_url = "https://prod.example.com/v1"',
        'model_catalog_url = "https://prod.example.com/v1/models"',
        'wire_api = "responses"',
        'requires_openai_auth = true',
        '',
        '[features]',
        'api_key_model_discovery = true',
        'goals = true',
      ].join('\n'),
    })
  })

  it('passes the selected Gemini model in the CC Switch import link', async () => {
    const { wrapper } = await mountUserView()

    await selectAccessGroup(wrapper, '45')

    await openConfigurationMethods(wrapper)
    await wrapper.get('[data-testid="config-method-ccswitch"]').trigger('click')
    const href = await reviewedImport(wrapper, 'gemini')
    expect(href).toContain('app=gemini')
    expect(href).toContain('configFormat=json')
    expect(href).not.toContain('model=gemini-3.1-pro-preview')

    expect(decodeCCSwitchConfig(href)).toEqual({
      GEMINI_API_KEY: 'sk-existing-gemini-123456',
      GOOGLE_GEMINI_BASE_URL: 'https://prod.example.com',
      GEMINI_MODEL: 'gemini-3.1-pro-preview',
    })
  })

  it('offers a client selector and Kiro CLI configuration for Claude groups', async () => {
    const { wrapper } = await mountUserView()

    await selectAccessGroup(wrapper, '43')
    await openConfigurationMethods(wrapper)

    expect(wrapper.get('[data-testid="client-option-claude"]').text()).toContain('Claude Code')
    expect(wrapper.get('[data-testid="client-option-kiro"]').text()).toContain('Kiro CLI')

    await wrapper.get('[data-testid="client-option-kiro"] input').setValue(true)
    await wrapper.get('[data-testid="config-method-manual"]').trigger('click')
    await flushPromises()

    const manualText = wrapper.text()
    expect(manualText).toContain('Kiro CLI config')
    expect(manualText).toContain('~/.kiro/settings/cli.json')
    expect(manualText).toContain('https://prod.example.com/kiro')
    expect(manualText).not.toContain('KIRO_API_KEY')
    await wrapper.get('[data-testid="preview-kiro-cli-env"]').trigger('click')
    expect(wrapper.text()).toContain('KIRO_API_KEY')
    expect(manualText).not.toContain('~/.claude/settings.json')
    expect(wrapper.find('[data-testid="manual-config-copy-kiro-cli-config"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="manual-config-copy-kiro-cli-env"]').exists()).toBe(true)
  })

  it('shows a single-client selector for single-client access groups', async () => {
    const { wrapper } = await mountUserView()

    await selectAccessGroup(wrapper, '44')
    await openConfigurationMethods(wrapper)

    expect(wrapper.get('[data-testid="client-option-codex"]').text()).toContain('Codex')
    expect(wrapper.find('[data-testid="client-option-claude"]').exists()).toBe(false)
  })

  it('shows Agent-only configuration methods and manual snippets for Agent groups', async () => {
    const { wrapper } = await mountUserView()

    await selectAccessGroup(wrapper, '46')

    const methods = (await openConfigurationMethods(wrapper)).text()
    expect(methods).toContain('Manual configuration')
    expect(methods).toContain('App import')
    expect(methods).not.toContain('Automatic configuration')
    expect(wrapper.find('[data-testid="config-method-automatic"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="config-method-ccswitch"]').exists()).toBe(true)

    await wrapper.get('[data-testid="config-method-manual"]').trigger('click')
    const manualText = wrapper.text()
    expect(manualText).toContain('Hermes Agent')
    expect(manualText).toContain('OpenClaw')
    expect(manualText).toContain('Custom Agent')
    expect(manualText).not.toContain('Codex config')
    expect(manualText).not.toContain('Codex auth')
    expect(manualText).not.toContain('Claude settings')
    expect(manualText).not.toContain('Gemini env')
  })

  it('shows only Hermes and OpenClaw imports for Agent groups', async () => {
    const { wrapper } = await mountUserView()

    await selectAccessGroup(wrapper, '46')
    await openConfigurationMethods(wrapper)
    await wrapper.get('[data-testid="config-method-ccswitch"]').trigger('click')

    const panelText = wrapper.text()
    expect(panelText).toContain('Import to Hermes Agent')
    expect(panelText).toContain('Import to OpenClaw')
    expect(panelText).not.toContain('Import to Codex')
    expect(panelText).not.toContain('Import to Claude')
    expect(panelText).not.toContain('Import to Gemini')

    const hermesHref = await reviewedImport(wrapper, 'hermes')
    const openclawHref = await reviewedImport(wrapper, 'openclaw')
    expect(hermesHref).toContain('app=hermes')
    expect(hermesHref).toContain('endpoint=https%3A%2F%2Fprod.example.com%2Fv1')
    expect(hermesHref).toContain('apiKey=sk-existing-agent-openai-123456')
    expect(hermesHref).not.toContain('configFormat=json')
    expect(openclawHref).toContain('app=openclaw')
    expect(openclawHref).toContain('endpoint=https%3A%2F%2Fprod.example.com%2Fv1')
    expect(openclawHref).toContain('apiKey=sk-existing-agent-openai-123456')
    expect(openclawHref).not.toContain('configFormat=json')
  })

  it('explains Agent imports use OpenAI-compatible v1 endpoints', async () => {
    const { wrapper } = await mountUserView()

    await selectAccessGroup(wrapper, '47')
    await openConfigurationMethods(wrapper)
    await wrapper.get('[data-testid="config-method-ccswitch"]').trigger('click')
    expect(wrapper.text()).toContain('Agent imports use the OpenAI-compatible /v1 endpoint')
    expect(wrapper.text()).toContain('Hermes Agent and OpenClaw use Chat Completions providers')
    expect(wrapper.find('[data-testid="agent-import-v1-notice"]').exists()).toBe(true)

    await selectAccessGroup(wrapper, '48')
    await openConfigurationMethods(wrapper)
    await wrapper.get('[data-testid="config-method-ccswitch"]').trigger('click')
    expect(wrapper.text()).toContain('Agent imports use the OpenAI-compatible /v1 endpoint')
    expect(wrapper.find('[data-testid="agent-import-v1-notice"]').exists()).toBe(true)
  })

  it('shows audience guidance on each configuration method card', async () => {
    const { wrapper } = await mountUserView()

    const methods = (await openConfigurationMethods(wrapper)).text()
    expect(methods).toContain('Best for non-developers, independent agents')
    expect(methods).toContain('Best for non-developers who prefer a desktop app to manage tool configuration')
  })

  it('switches providers and updates the discover command and group list', async () => {
    const { wrapper } = await mountUserView()
    await wrapper.get('[data-testid="provider-1"]').trigger('click')
    expect(wrapper.text()).toContain('https://staging.example.com')
    expect(wrapper.text()).toContain('Finish setup in 3 steps')
    expect(wrapper.text()).toContain('OpenAI-Staging')
  })

  it('calls createGroupCredential for the selected provider and group', async () => {
    const { createGroupCredential, getUserProviderModels } = await import('@/api/user')
    ;(createGroupCredential as any).mockResolvedValue({
      data: { data: { api_key_id: 7, name: 'alice', status: 'active', secret: 'sk-new' } },
    })

    const { wrapper } = await mountUserView()
    await selectAccessGroup(wrapper, '42')
    await wrapper.get('[data-testid="primary-onboarding-action"]').trigger('click')
    await flushPromises()

    expect(createGroupCredential).toHaveBeenCalledWith(2, '42')
    expect(getUserProviderModels).toHaveBeenCalledWith(2, '42', 'openai')
  })

  it('disables create key while the request is in flight', async () => {
    const { createGroupCredential } = await import('@/api/user')
    let resolveCreate: (value: any) => void = () => {}
    ;(createGroupCredential as any).mockImplementation(() => new Promise((resolve) => {
      resolveCreate = resolve
    }))

    const { wrapper } = await mountUserView()
    await selectAccessGroup(wrapper, '42')

    const button = wrapper.get('[data-testid="primary-onboarding-action"]')
    await button.trigger('click')
    await flushPromises()

    expect(createGroupCredential).toHaveBeenCalledTimes(1)
    expect(wrapper.get('[data-testid="primary-onboarding-action"]').attributes('disabled')).toBeDefined()

    await wrapper.get('[data-testid="primary-onboarding-action"]').trigger('click')
    expect(createGroupCredential).toHaveBeenCalledTimes(1)

    resolveCreate({
      data: { data: { api_key_id: 7, name: 'alice', status: 'active', secret: 'sk-new' } },
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="primary-onboarding-action"]').exists()).toBe(false)
  })

  it('retains separate in-memory secrets per provider and group', async () => {
    const { createGroupCredential, regenerateGroupCredential } = await import('@/api/user')
    ;(createGroupCredential as any).mockResolvedValue({
      data: { data: { api_key_id: 7, name: 'alice', status: 'active', secret: 'sk-openai' } },
    })
    ;(regenerateGroupCredential as any).mockResolvedValue({
      data: { data: { api_key_id: 8, name: 'alice', status: 'active', secret: 'sk-claude' } },
    })

    const { wrapper } = await mountUserView()

    await selectAccessGroup(wrapper, '42')
    await wrapper.get('[data-testid="primary-onboarding-action"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="reveal-key"]').trigger('click')
    expect(wrapper.text()).toContain('Confirm reveal API key')
    expect(wrapper.text()).not.toContain('sk-openai')
    await wrapper.get('[data-testid="confirm-secret-action"]').trigger('click')
    expect(wrapper.text()).toContain('sk-openai')

    await selectAccessGroup(wrapper, '43')
    await openOnboardingStep(wrapper, 1)
    await wrapper.get('[data-testid="regenerate-key"]').trigger('click')
    expect(wrapper.text()).toContain('Confirm regenerate API key')
    expect(regenerateGroupCredential).not.toHaveBeenCalled()
    await wrapper.get('[data-testid="confirm-secret-action"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).not.toContain('sk-claude')
    expect(wrapper.text()).toContain('sk-c***')
    expect(wrapper.get('[data-testid="reveal-key"]').text()).toContain('Reveal')

    await selectAccessGroup(wrapper, '42')
    await openOnboardingStep(wrapper, 1)
    expect(wrapper.text()).toContain('sk-openai')
    expect(wrapper.text()).not.toContain('sk-claude')
  })

  it('shows an existing key partially and copies the full key', async () => {
    const { wrapper } = await mountUserView()
    await openOnboardingStep(wrapper, 1)

    expect(wrapper.text()).toContain('sk-exi...3456')
    expect(wrapper.text()).not.toContain('sk-existing-claude-123456')

    await wrapper.get('[data-testid="copy-key"]').trigger('click')
    expect(wrapper.text()).toContain('Confirm copy API key')
    expect(navigator.clipboard.writeText).not.toHaveBeenCalled()
    await wrapper.get('[data-testid="confirm-secret-action"]').trigger('click')
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith('sk-existing-claude-123456')
    expect(messageSuccess).toHaveBeenCalledWith('Copied')
  })

  it('shows Element Plus feedback when copying a key fails', async () => {
    ;(navigator.clipboard.writeText as any).mockRejectedValueOnce(new Error('clipboard unavailable'))
    const { wrapper } = await mountUserView()
    await openOnboardingStep(wrapper, 1)

    await wrapper.get('[data-testid="copy-key"]').trigger('click')
    await wrapper.get('[data-testid="confirm-secret-action"]').trigger('click')
    await flushPromises()

    expect(messageError).toHaveBeenCalledWith('Copy failed')
  })

  it('tests the selected provider with the current group platform', async () => {
    const { testUserProvider } = await import('@/api/user')
    const correlationId = '08de2fbe-9826-416a-8e29-e031989fa890'
    ;(testUserProvider as any).mockResolvedValue({
      data: { data: { success: true, message: 'Connection successful', response: 'pong', relay_client_request_id: correlationId } },
    })

    const { wrapper } = await mountUserView()
    await openOnboardingStep(wrapper, 1)
    await selectProviderModel(wrapper, 'Claude Sonnet 4.6', 'claude-sonnet-4-6')
    expect(wrapper.find('[data-testid="user-provider-test-prompt"]').exists()).toBe(false)
    await wrapper.get('[data-testid="user-provider-test-run"]').trigger('click')
    await flushPromises()

    expect(testUserProvider).toHaveBeenCalledWith(2, {
      platform: 'anthropic',
      group_id: '43',
      model: 'claude-sonnet-4-6',
      protocol: 'messages',
    })
    expect(wrapper.text()).toContain('Connection successful')
    expect(wrapper.text()).toContain('pong')
    expect(wrapper.get('[data-testid="user-provider-test-relay-id"]').text()).toContain(correlationId)
  })

  it('keeps long upstream diagnostics readable inside the result alert', async () => {
    const { testUserProvider } = await import('@/api/user')
    const diagnostic = `relay: ${'x'.repeat(1024)}`
    ;(testUserProvider as any).mockRejectedValue({ response: { data: { message: diagnostic } } })

    const { wrapper } = await mountUserView()
    await openOnboardingStep(wrapper, 1)
    await selectProviderModel(wrapper, 'Claude Sonnet 4.6', 'claude-sonnet-4-6')
    await wrapper.get('[data-testid="user-provider-test-run"]').trigger('click')
    await flushPromises()

    const message = wrapper.get('[data-testid="user-provider-test-message"]')
    expect(message.text()).toBe(diagnostic)
    expect(wrapper.get('[data-testid="onboarding-step-header"]').text()).toContain(diagnostic)
    expect(wrapper.find('[data-testid="user-provider-test-relay-id"]').exists()).toBe(false)
    expect(message.classes()).toEqual(expect.arrayContaining(['max-h-64', 'overflow-y-auto', 'break-all', 'whitespace-pre-wrap']))
    expect(wrapper.find('[data-testid="onboarding-step-1"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="user-provider-test-run"]').text()).toBe('Retry connection test')
  })

  it('defaults OpenAI compatibility tests to the recommended protocol', async () => {
    const { testUserProvider } = await import('@/api/user')
    ;(testUserProvider as any).mockResolvedValue({
      data: { data: { success: true, message: 'Connection successful', response: 'pong' } },
    })

    const { wrapper } = await mountUserView()
    await selectAccessGroup(wrapper, '44')
    await openOnboardingStep(wrapper, 1)

    const protocolSelect = wrapper.get('[data-testid="user-provider-test-protocol"]')
    expect(protocolSelect.text()).toContain('Responses')
    expect(protocolSelect.text()).toContain('Recommended')
    expect(protocolSelect.text()).toContain('Chat Completions')
    expect(protocolSelect.text()).toContain('Messages')

    await selectProviderModel(wrapper, 'GPT-5.4', 'gpt-5.4')
    await wrapper.get('[data-testid="user-provider-test-run"]').trigger('click')
    await flushPromises()

    expect(testUserProvider).toHaveBeenCalledWith(2, {
      platform: 'openai',
      group_id: '44',
      model: 'gpt-5.4',
      protocol: 'responses',
    })
  })

  it('renders only the stable protocol matrix declared for each platform', async () => {
    const { wrapper } = await mountUserView()
    const cases = [
      { groupID: '43', expected: ['Messages - Recommended', 'Responses - Compatibility conversion', 'Chat Completions - Compatibility conversion'], excluded: ['GenerateContent'] },
      { groupID: '45', expected: ['GenerateContent - Recommended', 'Chat Completions - Compatibility conversion'], excluded: ['Responses', 'Messages'] },
      { groupID: '49', expected: ['Messages - Recommended', 'Antigravity GenerateContent - Compatibility conversion'], excluded: ['Responses', 'Chat Completions'] },
      { groupID: '50', expected: ['Responses - Recommended', 'Chat Completions - Compatibility conversion', 'Messages - Compatibility conversion'], excluded: ['GenerateContent'] },
    ]

    for (const testCase of cases) {
      await selectAccessGroup(wrapper, testCase.groupID)
      await openOnboardingStep(wrapper, 1)
      const text = wrapper.get('[data-testid="user-provider-test-protocol"]').text()
      for (const expected of testCase.expected) expect(text).toContain(expected)
      for (const excluded of testCase.excluded) expect(text).not.toContain(excluded)
    }
  })

  it.each([
    {
      context: 'provider',
      switchContext: async (wrapper: any) => {
        await wrapper.get('[data-testid="change-access-group"]').trigger('click')
        await wrapper.get('[data-testid="provider-1"]').trigger('click')
        await flushPromises()
      },
    },
    {
      context: 'access group',
      switchContext: async (wrapper: any) => {
        await openOnboardingStep(wrapper, 0)
        await wrapper.get('[data-testid="group-44"]').trigger('click')
        await flushPromises()
      },
    },
  ])('ignores a connection result after the user switches $context', async ({ switchContext }) => {
    const { testUserProvider } = await import('@/api/user')
    const pendingTest = deferred<any>()
    ;(testUserProvider as any).mockReturnValue(pendingTest.promise)

    const { wrapper } = await mountUserView()
    await wrapper.get('[data-testid="primary-onboarding-action"]').trigger('click')
    await selectProviderModel(wrapper, 'Claude Sonnet 4.6', 'claude-sonnet-4-6')
    await wrapper.get('[data-testid="user-provider-test-run"]').trigger('click')
    await flushPromises()

    await switchContext(wrapper)
    pendingTest.resolve({
      data: { data: { success: true, message: 'Stale connection result', response: 'stale' } },
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="onboarding-step-0"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="onboarding-next-configuration"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Stale connection result')
    expect(wrapper.get('[data-testid="onboarding-step-button-0"]').attributes('aria-current')).toBe('step')
  })

  it('loads model choices for the selected group platform', async () => {
    const { getUserProviderModels } = await import('@/api/user')
    const { wrapper } = await mountUserView()
    await openOnboardingStep(wrapper, 1)

    const modelSelect = wrapper.get('[data-testid="user-provider-test-model"]')
    expect(modelSelect.classes()).toContain('el-select')
    expect(modelSelect.text()).toContain('Claude Sonnet 4.6')
    expect(getUserProviderModels).toHaveBeenCalledWith(2, '43', 'anthropic')

    await selectAccessGroup(wrapper, '44')
    await openOnboardingStep(wrapper, 1)

    expect(getUserProviderModels).toHaveBeenCalledWith(2, '44', 'openai')
    const refreshedSelect = wrapper.get('[data-testid="user-provider-test-model"]')
    expect(refreshedSelect.text()).toContain('GPT-5.4')
  })

  it('does not show the promoted test action when the selected group has no API key', async () => {
    const { testUserProvider } = await import('@/api/user')
    const { wrapper } = await mountUserView()

    await selectAccessGroup(wrapper, '42')

    expect(wrapper.find('[data-testid="user-provider-test-run"]').exists()).toBe(false)
    expect(testUserProvider).not.toHaveBeenCalled()
  })
})

describe('UserView paused access groups', () => {
  beforeEach(() => {
    setLocale('en-US')
  })

  const pausedProviders = [
    {
      id: 2,
      name: 'prod',
      display_name: 'Production',
      base_url: 'https://prod.example.com',
      default_model: 'claude-sonnet',
      is_primary: true,
      groups: [
        {
          group_id: '90',
          group_name: 'Group Seasonal',
          platform: 'composite',
          supported_protocols: ['chat_completions'],
          recommended_protocol: 'chat_completions',
          availability: 'inactive',
          credential: { state: 'missing' },
        },
        {
          group_id: '42',
          group_name: 'Group Alpha',
          platform: 'openai',
          supported_protocols: ['responses', 'chat_completions'],
          recommended_protocol: 'responses',
          availability: 'active',
          credential: { state: 'missing' },
        },
      ],
    },
  ]

  it('lists a group whose subscription is valid but which is switched off, with an inactive badge', async () => {
    const { wrapper } = await mountUserViewWithProviders(pausedProviders)

    const pausedCard = wrapper.get('[data-testid="group-90"]')
    expect(pausedCard.attributes('data-availability')).toBe('inactive')
    expect(wrapper.get('[data-testid="group-paused-badge-90"]').text()).toContain('Not open yet')
    expect(wrapper.find('[data-testid="group-paused-badge-42"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="group-42"]').attributes('data-availability')).toBe('active')
  })

  it('prefers a usable group over a paused one as the default selection', async () => {
    const { wrapper } = await mountUserViewWithProviders(pausedProviders)

    expect(wrapper.get('[data-testid="group-42"]').attributes('data-selected')).toBe('true')
    expect(wrapper.find('[data-testid="group-paused-notice"]').exists()).toBe(false)
  })

  it('explains the paused group and blocks key creation when it is selected', async () => {
    const { wrapper } = await mountUserViewWithProviders(pausedProviders)
    const { createGroupCredential } = await import('@/api/user')

    await selectAccessGroup(wrapper, '90')

    const notice = wrapper.get('[data-testid="group-paused-notice"]')
    expect(notice.text()).toContain('Not open yet')
    const primaryAction = wrapper.get('[data-testid="primary-onboarding-action"]')
    expect(primaryAction.attributes('disabled')).toBeDefined()

    await primaryAction.trigger('click')
    await flushPromises()
    expect(createGroupCredential).not.toHaveBeenCalled()
  })
})
