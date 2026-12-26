<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Check } from '@element-plus/icons-vue'
import { useClientSetupProgress } from '@/composables/useClientSetupProgress'
import { createFeatureTranslator } from '@/utils/featureI18n'
import { onboardingMessages } from '@/locales/onboarding'
import AppLayout from '@/components/AppLayout.vue'
import ReportingReadinessGuide from '@/components/activity/ReportingReadinessGuide.vue'
import { createGroupCredential, getUserProviderModels, getUserProviders, regenerateGroupCredential, testUserProvider } from '@/api/user'
import {
  isGroupAvailable,
  useUserOnboardingWorkflow,
  type UserOnboardingStep,
  type UserOnboardingMessageKey,
} from '@/composables/useUserOnboardingWorkflow'
import { useAuthStore } from '@/stores/auth'
import { useI18n, type MessageKey } from '@/i18n'
import { authSourceLabel, userRoleLabel } from '@/utils/displayLabels'
import type {
  UserGroupCredentialSummary,
  UserProviderModel,
  UserProviderProtocol,
} from '@/types'
import {
  buildCCSwitchProviderImportLink,
  buildLinkSegments,
  buildManualConfigSnippets,
  buildDshEndpoint,
  resolveCCSwitchAppsForGroup,
  isAgentAccessGroup,
  getAvailableClients,
  getClientDefinition,
  clientForSnippetKey,
} from '@/utils/userSetupReview'
import type { ClientId, ManualConfigSnippet } from '@/utils/userSetupReview'

const auth = useAuthStore()
const { locale, t: baseT } = useI18n()
const t = createFeatureTranslator(locale, baseT, 'onboarding.', onboardingMessages)
const onboardingFlowElement = ref<HTMLElement | null>(null)
const taskHeader = ref<HTMLElement | null>(null)
const guide = ref<HTMLElement | null>(null)
const skipped = ref(false)
const importKey = ref('')
const manualConfigConfirmKey = ref('')
type SecretAction = 'reveal' | 'copy' | 'regenerate'
const secretConfirmAction = ref<SecretAction | null>(null)

const workflowMessageKeys: Record<UserOnboardingMessageKey, MessageKey> = {
  loadFailed: 'user.loadFailed',
  createKeyFailed: 'user.createKeyFailed',
  regenerateKeyFailed: 'user.regenerateKeyFailed',
  createKeyBeforeModelList: 'user.createKeyBeforeModelList',
  noModelsAvailable: 'user.noModelsAvailable',
  modelLoadFailed: 'user.modelLoadFailed',
  createKeyBeforeTesting: 'user.createKeyBeforeTesting',
  modelRequired: 'user.modelRequired',
  groupNotAvailable: 'user.groupNotAvailable',
  requestFailed: 'user.requestFailed',
}

function workflowMessage(key: UserOnboardingMessageKey) {
  return t(workflowMessageKeys[key])
}

function workflowErrorMessage(requestError: unknown, fallbackKey: UserOnboardingMessageKey) {
  const request = requestError as { response?: { data?: { message?: string } }; message?: string }
  return request.response?.data?.message || request.message || workflowMessage(fallbackKey)
}

const onboardingWorkflow = useUserOnboardingWorkflow({
  loadProviders: async () => (await getUserProviders()).data.data ?? null,
  createCredential: async (providerID, groupID) => (await createGroupCredential(providerID, groupID)).data.data ?? null,
  regenerateCredential: async (providerID, groupID) => (await regenerateGroupCredential(providerID, groupID)).data.data ?? null,
  loadModels: async (providerID, groupID, platform) => (
    await getUserProviderModels(providerID, groupID, platform)
  ).data.data ?? null,
  testConnection: async (providerID, request) => (await testUserProvider(providerID, request)).data.data ?? null,
  message: workflowMessage,
  errorMessage: workflowErrorMessage,
})

const {
  loading,
  error,
  providers,
  selectedMessage,
  selectedProviderID: selectedProviderId,
  selectedGroupID: selectedGroupId,
  selectedProvider,
  selectedGroup,
  selectedGroupAvailable: selectedGroupUsable,
  selectedKeyValue,
  keyRevealed: isSecretRevealed,
  visibleStep: onboardingVisibleStep,
  reachableStep: onboardingReachableStep,
  onboardingState,
  protocol: providerTestProtocol,
  credentialLoading: credentialMutationLoading,
  models: providerModelOptions,
  model: providerTestModel,
  modelsLoading: providerModelsLoading,
  modelsMessage: providerModelsMessage,
  connectionLoading: providerTestLoading,
  connectionResult: providerTestResult,
  canTestConnection: canTestProvider,
  selectedConfigMethod,
  load: loadOnboardingWorkflow,
  selectProvider: selectWorkflowProvider,
  selectGroup: selectWorkflowGroup,
  goToStep: selectOnboardingStep,
  continueFromAccess: continueOnboardingFromAccess,
  setModel: setProviderTestModel,
  setProtocol: setProviderTestProtocol,
  setConfigMethod,
  setKeyRevealed,
  regenerateCredential: regenerateWorkflowCredential,
  testConnection: testWorkflowConnection,
  dispose: disposeOnboardingWorkflow,
} = onboardingWorkflow

const reportingCapabilities = computed(() => auth.user?.reporting_capabilities)
const selectedIsAgentGroup = computed(() => isAgentAccessGroup(selectedGroup.value?.group_name))
const ccSwitchMethodTitle = computed(() => selectedIsAgentGroup.value ? t('user.appImportMethodTitle') : t('user.ccSwitchConfigMethodTitle'))
const ccSwitchMethodHelp = computed(() => selectedIsAgentGroup.value ? t('user.appImportMethodHelp') : t('user.ccSwitchConfigMethodHelp'))
const ccSwitchMethodAudience = computed(() => selectedIsAgentGroup.value ? t('user.appImportMethodAudience') : t('user.ccSwitchConfigMethodAudience'))
// The walkthrough lives outside the binary: deployments point at their own page
// through guides.ccswitch_url, and an unset value simply hides the link.
const guideLinks = computed(() => auth.user?.guides)
const ccSwitchDownloadUrl = computed(() => guideLinks.value?.ccswitch_download?.url || t('user.ccSwitchDownloadUrl'))
const ccSwitchGuide = computed(() => {
  const guide = guideLinks.value?.ccswitch
  return guide?.url ? { label: guide.label || t('user.ccSwitchTutorialTitle'), href: guide.url } : null
})
const readyAccessGroupCount = computed(() =>
  providers.value.reduce(
    (count, provider) => count + provider.groups.filter((group) => isGroupAvailable(group) && group.credential.key).length,
    0
  )
)
const totalAccessGroupCount = computed(() =>
  providers.value.reduce((count, provider) => count + provider.groups.length, 0)
)
const hasAnyAccessGroups = computed(() => providers.value.some((provider) => provider.groups.length > 0))
const selectedProviderHasGroups = computed(() => !!selectedProvider.value?.groups.length)
const primaryOnboardingActionLabel = computed(() => {
  if (!selectedGroupUsable.value) return t('user.groupPausedBadge')
  if (onboardingState.value === 'group_selected_without_key') return t('user.createKeyAndContinue')
  if (selectedKeyValue.value) {
    return t('user.nextConnectionTest')
  }
  return ''
})
const connectionTestActionLabel = computed(() =>
  providerTestResult.value && !providerTestResult.value.success
    ? t('user.retryConnectionTest')
    : t('user.runConnectionTest')
)
const showConfigurationMethods = computed(() => !!selectedKeyValue.value)

const ccSwitchImports = computed(() => {
  const provider = selectedProvider.value
  const group = selectedGroup.value
  const apiKey = selectedKeyValue.value
  if (!provider || !group || !apiKey) return []
  const apps = resolveCCSwitchAppsForGroup(group.platform, group.group_name)
  const selectedModel = providerTestModel.value.trim()
  return apps.map((app) => ({
    key: app,
    label:
      app === 'codex' ? t('user.importToCodex')
        : app === 'claude' ? t('user.importToClaude')
          : app === 'gemini' ? t('user.importToGemini')
            : app === 'hermes' ? t('user.importToHermes')
              : t('user.importToOpenClaw'),
    href: buildCCSwitchProviderImportLink({
      app,
      name: `${provider.display_name} / ${group.group_name}`,
      endpoint: provider.base_url,
      apiKey,
      model: selectedModel || (app === 'codex' ? providerModelOptions.value[0]?.id || 'gpt-5.4' : undefined),
    }),
  }))
})

function clientLabel(client: ClientId) {
  const definition = getClientDefinition(client)
  return definition ? t(definition.labelKey as MessageKey) : client
}

const availableClients = computed<ClientId[]>(() =>
  getAvailableClients(selectedGroup.value?.platform ?? '', selectedGroup.value?.group_name),
)
const showClientSelector = computed(() => availableClients.value.length > 0)
const selectedClient = ref<ClientId>('codex')
watch(
  selectedGroup,
  () => {
    if (!availableClients.value.includes(selectedClient.value)) {
      selectedClient.value = availableClients.value[0] ?? 'codex'
    }
  },
  { immediate: true },
)
const clientSnippets = computed(() => {
  const snippets = showClientSelector.value
    ? manualConfigDisplaySnippets.value.filter((snippet) => clientForSnippetKey(snippet.key) === selectedClient.value)
    : manualConfigDisplaySnippets.value
  // A guide link carries no copyable body; hide the card when the deployment
  // has not configured one instead of rendering an empty anchor.
  return snippets.filter((snippet) => snippet.render !== 'link' || snippet.body.trim() !== '')
})
const clientCcSwitchImports = computed(() => {
  if (!showClientSelector.value) return ccSwitchImports.value
  const app = getClientDefinition(selectedClient.value)?.ccswitchApp ?? null
  return app ? ccSwitchImports.value.filter((item) => item.key === app) : []
})
watch(clientCcSwitchImports, (imports) => {
  if (selectedConfigMethod.value === 'ccswitch' && imports.length === 0) {
    setConfigMethod('manual')
  }
})
watch(selectedClient, () => {
  if (selectedConfigMethod.value === 'ccswitch' && clientCcSwitchImports.value.length === 0) {
    setConfigMethod('manual')
  }
})

function groupAvailability(group: UserGroupCredentialSummary) {
  return isGroupAvailable(group) ? 'active' : 'inactive'
}

function credentialStatusLabel(state: string) {
  return state === 'existing_hidden' ? t('user.readyToUse') : t('user.needsSetup')
}

function credentialStatusHelp(state: string, hasKey?: boolean) {
  if (state !== 'existing_hidden') return t('user.missingKey')
  return hasKey ? t('user.readyWithKey') : t('user.readyNoKey')
}

const canReveal = computed(() => !!selectedKeyValue.value)
const displayedSecret = computed(() => {
  if (!selectedKeyValue.value) return ''
  return isSecretRevealed.value ? selectedKeyValue.value : maskApiKey(selectedKeyValue.value)
})
const manualConfigDisplayApiKey = computed(() => {
  if (!selectedKeyValue.value) return t('user.manualConfigMissingKeyPlaceholder')
  return t('user.manualConfigHiddenKeyPlaceholder')
})
const manualConfigDisplaySnippets = computed(() => buildSelectedManualConfigSnippets(manualConfigDisplayApiKey.value))
const manualConfigCopySnippets = computed(() =>
  buildSelectedManualConfigSnippets(selectedKeyValue.value || t('user.manualConfigMissingKeyPlaceholder'))
)
const pendingManualConfigSnippet = computed(() =>
  manualConfigCopySnippets.value.find((snippet) => snippet.key === manualConfigConfirmKey.value) ?? null
)

function providerModelLabel(model: UserProviderModel) {
  const displayName = model.display_name?.trim()
  if (!displayName || displayName === model.id) return model.id
  return `${displayName} (${model.id})`
}

const protocolNames: Record<UserProviderProtocol, string> = {
  responses: 'Responses',
  chat_completions: 'Chat Completions',
  messages: 'Messages',
  generate_content: 'GenerateContent',
  antigravity_generate_content: 'Antigravity GenerateContent',
}

function providerProtocolLabel(protocol: UserProviderProtocol) {
  const kind = protocol === selectedGroup.value?.recommended_protocol
    ? t('user.protocolRecommended')
    : t('user.protocolCompatibility')
  return `${protocolNames[protocol]} - ${kind}`
}

function clearPendingViewActions() {
  importKey.value = ''
  secretConfirmAction.value = null
  manualConfigConfirmKey.value = ''
}

function selectProvider(providerID: number) {
  if (navigationLocked.value || providerID === selectedProviderId.value) return
  clearPendingViewActions()
  selectWorkflowProvider(providerID)
}

function selectGroup(groupID: string) {
  if (navigationLocked.value || groupID === selectedGroupId.value) return
  clearPendingViewActions()
  selectWorkflowGroup(groupID)
  if ((taskHeader.value?.getBoundingClientRect().top ?? 60) < 60) focusTask()
}

async function loadProviders() {
  if (busy.value) return
  resetProgress()
  skipped.value = false
  clearPendingViewActions()
  await loadOnboardingWorkflow()
}

function maskApiKey(key: string) {
  if (!key) return ''
  if (key.length <= 12) return `${key.slice(0, 4)}***`
  return `${key.slice(0, 6)}...${key.slice(-4)}`
}

function buildSelectedManualConfigSnippets(apiKey: string) {
  if (!selectedProvider.value || !selectedGroup.value) return []
  return buildManualConfigSnippets({
    providerName: selectedProvider.value.name,
    baseUrl: selectedProvider.value.base_url,
    platform: selectedGroup.value.platform,
    apiKey,
    groupName: selectedGroup.value.group_name,
    model: providerTestModel.value.trim(),
    models: providerModelOptions.value.map((item) => item.id),
    guides: { dsh: guideLinks.value?.dsh?.url, qoder: guideLinks.value?.qoder?.url },
  })
}

const manualConfigIsDsh = computed(() => showClientSelector.value && selectedClient.value === 'dsh')
const manualConfigDisplayEndpoint = computed(() => {
  const raw = selectedProvider.value?.base_url?.trim() ?? ''
  return manualConfigIsDsh.value ? buildDshEndpoint(raw) : raw
})

const manualConfigLinkSkipHrefs = computed(() => {
  const raw = selectedProvider.value?.base_url?.trim()
  if (!raw) return []
  const trimmed = raw.replace(/\/+$/, '')
  return /\/v\d+$/i.test(trimmed) ? [trimmed] : [trimmed, `${trimmed}/v1`]
})

const manualConfigNoticeLines = computed(() => {
  if (showClientSelector.value && (selectedClient.value === 'qoder' || selectedClient.value === 'dsh')) {
    return []
  }
  return [t('user.manualConfigRestartHint'), t('user.manualConfigEnvHint')]
})

function manualConfigSteps(snippet: ManualConfigSnippet) {
  const steps: { title: string; lines: string[] }[] = []
  for (const raw of snippet.body.split('\n')) {
    const line = raw.replace(/\s+$/, '')
    if (!line.trim()) continue
    const match = line.match(/^\s*(\d+)\.\s+(.*)$/)
    if (match) {
      steps.push({ title: match[2], lines: [] })
    } else if (steps.length > 0) {
      steps[steps.length - 1].lines.push(line.trim())
    } else {
      steps.push({ title: line.trim(), lines: [] })
    }
  }
  return steps
}

function manualConfigSnippetTitle(snippet: ManualConfigSnippet) {
  switch (snippet.key) {
    case 'codex-config':
      return t('user.manualConfigCodexConfig')
    case 'codex-auth':
      return t('user.manualConfigCodexAuth')
    case 'codex-env':
      return t('user.manualConfigCodexEnv')
    case 'claude-settings':
      return t('user.manualConfigClaudeSettings')
    case 'kiro-cli-config':
      return t('user.manualConfigKiroCliConfig')
    case 'kiro-cli-env':
      return t('user.manualConfigKiroCliEnv')
    case 'gemini-env':
      return t('user.manualConfigGeminiEnv')
    case 'gemini-reload':
      return t('user.manualConfigGeminiReload')
    case 'gemini-model':
      return t('user.manualConfigGeminiModel')
    case 'hermes-agent':
      return t('user.manualConfigHermesAgent')
    case 'openclaw-agent':
      return t('user.manualConfigOpenClaw')
    case 'custom-agent-env':
      return t('user.manualConfigCustomAgentEnv')
    case 'custom-agent-json':
      return t('user.manualConfigCustomAgentJson')
    case 'dsh-guide':
      return t('user.manualConfigDshGuide')
    case 'qoder-steps':
      return t('user.manualConfigQoderSteps')
    default:
      return snippet.path
  }
}

const manual = computed(() => selectedConfigMethod.value === 'manual')
const {
  files, copied, copying, remaining, expanded, visibleFile, importRequested,
  prepared, confirmed, copy: writeFile, reset: resetProgress,
} = useClientSetupProgress(clientSnippets, manual)
const currentClient = computed(() => showClientSelector.value ? clientLabel(selectedClient.value) : ccSwitchMethodTitle.value)
const importTarget = computed(() => clientCcSwitchImports.value.find(item => item.key === importKey.value))
const navigationLocked = computed(() => loading.value || credentialMutationLoading.value || copying.value)
const busy = computed(() => navigationLocked.value || providerTestLoading.value)
const ready = computed(() => Boolean(selectedGroup.value && selectedGroupUsable.value && selectedKeyValue.value))
const keyStatus = computed(() => {
  if (!selectedGroup.value) return '—'
  if (!selectedGroupUsable.value) return t('user.groupPausedBadge')
  return ready.value ? t('onboarding.ready') : t('onboarding.missing')
})
const testStatus = computed(() => {
  if (providerTestLoading.value) return t('user.testing')
  if (providerTestResult.value) return providerTestResult.value.success ? t('onboarding.passed') : t('onboarding.failed')
  return skipped.value ? t('onboarding.skipped') : t('onboarding.untested')
})
const localStatus = computed(() => {
  if (confirmed.value) return t('onboarding.confirmed')
  return prepared.value ? t('onboarding.verify') : t('onboarding.pending')
})
const steps = computed(() => [
  { step: 0, title: t('onboarding.access'), status: keyStatus.value, done: ready.value },
  { step: 1, title: t('onboarding.test'), status: testStatus.value, done: Boolean(providerTestResult.value?.success) },
  { step: 2, title: t('onboarding.configure'), status: localStatus.value, done: confirmed.value },
] as const)
const task = computed(() => {
  const group = selectedGroup.value?.group_name
  if (onboardingVisibleStep.value === 0) {
    if (loading.value) return { title: t('user.loading'), help: '' }
    if (!group || !selectedGroupUsable.value) return { title: t('onboarding.select'), help: t('user.accessGroupHelp') }
    return ready.value
      ? { title: t('onboarding.keyReady', { group }), help: t('onboarding.readyHint') }
      : { title: t('onboarding.create', { group }), help: t('onboarding.createHint') }
  }
  if (onboardingVisibleStep.value === 1) {
    if (!providerTestProtocol.value) return { title: t('onboarding.test'), help: t('onboarding.noProtocol') }
    const model = [group, providerTestModel.value || providerModelsMessage.value].filter(Boolean).join(' · ')
    if (providerTestResult.value?.success) return { title: t('onboarding.passedTitle'), help: model }
    if (providerTestResult.value) return { title: t('onboarding.failedTitle'), help: t('onboarding.retryHint') }
    return { title: providerTestLoading.value ? t('user.testing') : t('onboarding.test'), help: model || t('onboarding.testHint') }
  }
  if (confirmed.value) return { title: t('onboarding.confirmed'), help: t('onboarding.confirmedHint') }
  const title = showClientSelector.value ? t('onboarding.setupClient', { client: currentClient.value }) : t('onboarding.configure')
  if (prepared.value) return { title, help: manual.value ? t('onboarding.preparedHint') : t('onboarding.handoffHint') }
  return { title, help: manual.value
    ? (remaining.value?.path || t('onboarding.manualHint'))
    : t('onboarding.importHint') }
})

const reviewTitle = computed(() => {
  if (importTarget.value) return t('onboarding.review')
  if (pendingManualConfigSnippet.value) return t('user.confirmCopyConfigSnippet')
  if (secretConfirmAction.value === 'reveal') return t('user.confirmRevealKey')
  if (secretConfirmAction.value === 'regenerate') return t('user.confirmRegenerateKey')
  if (secretConfirmAction.value === 'copy') return t('user.confirmCopyKey')
  return ''
})

watch([selectedProviderId, selectedGroupId, selectedKeyValue, providerTestProtocol, providerTestModel,
  selectedClient, selectedConfigMethod], () => {
  clearPendingViewActions()
  resetProgress()
})
watch([selectedProviderId, selectedGroupId, selectedKeyValue], () => { skipped.value = false })

// A successful copy can disable the trigger or replace the next-file button
// before the dialog releases focus. Restore it once the write also settles.
let reviewTrigger: HTMLElement | null = null
let awaitingFocus = false
watch(reviewTitle, (title, previous) => {
  if (!title || previous) return
  reviewTrigger = document.activeElement instanceof HTMLElement ? document.activeElement : null
  awaitingFocus = false
})
function restoreReviewFocus() {
  if (reviewTitle.value) return
  awaitingFocus = busy.value
  if (awaitingFocus) return
  const trigger = reviewTrigger
  reviewTrigger = null
  if (document.activeElement !== document.body && document.activeElement !== trigger) return
  if (trigger && trigger !== document.body && trigger.isConnected && !trigger.matches(':disabled')) {
    trigger.focus({ preventScroll: true })
    if (trigger.getBoundingClientRect().top < 56 || trigger.getBoundingClientRect().bottom > window.innerHeight) {
      trigger.scrollIntoView?.({ block: 'center' })
    }
  } else {
    focusTask()
  }
}
watch(busy, value => {
  if (!value && awaitingFocus) restoreReviewFocus()
}, { flush: 'post' })

function focusTask() {
  void nextTick(() => {
    const header = taskHeader.value
    if (!header || reviewTitle.value) return
    const target = header.querySelector<HTMLElement>('button.el-button--primary:not(:disabled)') ?? header
    target.focus({ preventScroll: true })
    const box = header.getBoundingClientRect()
    if (box.top < 60 || box.bottom > window.innerHeight - 64) {
      onboardingFlowElement.value?.scrollIntoView?.({ block: 'start' })
    }
  })
}

function goToStep(step: UserOnboardingStep) {
  if (navigationLocked.value || step > onboardingReachableStep.value || (step > 0 && !ready.value)) return
  clearPendingViewActions()
  if (step === 2) skipped.value = !providerTestResult.value
  if (step === 1) skipped.value = false
  selectOnboardingStep(step)
  focusTask()
}

async function handlePrimaryOnboardingAction() {
  if (busy.value || !selectedGroupUsable.value) return
  skipped.value = false
  await continueOnboardingFromAccess()
  if (onboardingVisibleStep.value === 1) focusTask()
}

async function handleTestProvider() {
  if (busy.value || !canTestProvider.value) return
  await testWorkflowConnection()
  if (onboardingVisibleStep.value !== 1 || !providerTestResult.value) return
  if (!providerTestResult.value.success) confirmed.value = false
  focusTask()
}

function requestSecretAction(action: SecretAction) {
  if (!busy.value && ready.value) secretConfirmAction.value = action
}

async function confirmSecretAction() {
  const action = secretConfirmAction.value
  if (!action || busy.value || !ready.value) return
  secretConfirmAction.value = null
  if (action === 'reveal') {
    setKeyRevealed(true)
  } else if (action === 'regenerate') {
    await regenerateWorkflowCredential()
  } else {
    try {
      await navigator.clipboard.writeText(selectedKeyValue.value)
      ElMessage.success(t('user.copied'))
    } catch {
      ElMessage.error(t('user.copyFailed'))
    }
  }
}

async function copyManualConfigSnippet(snippet: ManualConfigSnippet, reviewed = false) {
  const file = manualConfigCopySnippets.value.find(item => item.key === snippet.key)
  if (!file || busy.value || !ready.value || !manual.value) return
  expanded.value = file.key
  if (file.containsSecret && !reviewed) {
    manualConfigConfirmKey.value = file.key
    return
  }
  manualConfigConfirmKey.value = ''
  const result = await writeFile(file)
  if (result === 'copied') ElMessage.success(t('user.copied'))
  if (result === 'failed') ElMessage.error(t('user.copyFailed'))
}

function confirmImport() {
  if (!importTarget.value) return
  importRequested.value = true
  confirmed.value = false
  importKey.value = ''
}

function openGuide() {
  guide.value?.focus()
  guide.value?.scrollIntoView?.({ block: 'start' })
}

onMounted(loadProviders)
onBeforeUnmount(disposeOnboardingWorkflow)
</script>

<template>
  <AppLayout>
    <div class="space-y-6">
      <div class="flex items-start justify-between gap-3">
        <div>
          <h1 class="text-3xl font-semibold tracking-tight text-gray-900">{{ t('user.title') }}</h1>
          <p class="mt-2 hidden max-w-3xl text-sm text-gray-500 sm:block">{{ t('user.subtitle') }}</p>
        </div>
        <ElButton
          class="shrink-0" :loading="loading" :disabled="busy"
          @click="loadProviders"
        >
          {{ t('user.refresh') }}
        </ElButton>
      </div>

      <div data-testid="user-page-grid" class="grid min-w-0 gap-6 xl:grid-cols-[minmax(0,1fr)_300px]">
        <div data-testid="user-summary-column" class="order-2 min-w-0 space-y-6">
          <section data-testid="setup-summary" class="setup-summary rounded-lg border border-gray-200 bg-white p-5">
            <h2 class="text-sm font-semibold text-gray-900">{{ t('onboarding.current') }}</h2>
            <dl class="mt-4 grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-3 text-sm text-slate-500">
              <dt>{{ t('onboarding.source') }}</dt><dd>{{ selectedProvider?.display_name || '—' }}</dd>
              <dt>{{ t('user.group') }}</dt><dd>{{ selectedGroup?.group_name || '—' }}</dd>
              <dt>{{ t('user.apiKeyTitle') }}</dt><dd>{{ keyStatus }}</dd>
              <dt>{{ t('user.testTitle') }}</dt>
              <dd :class="providerTestResult && (providerTestResult.success ? 'text-emerald-700' : 'text-red-700')">{{ testStatus }}</dd>
              <dt>{{ t('onboarding.local') }}</dt><dd>{{ localStatus }}</dd>
            </dl>
            <p class="mt-4 border-t border-slate-100 pt-3 text-xs leading-5 text-slate-500">{{ t('onboarding.localNote') }}</p>
          </section>

          <section class="rounded-lg border border-gray-200 bg-white p-5">
            <h2 class="text-sm font-semibold uppercase tracking-wide text-gray-900">{{ t('user.accountTitle') }}</h2>
            <dl class="mt-4 space-y-3 text-sm">
              <div class="flex flex-col gap-1 sm:flex-row sm:justify-between sm:gap-4"><dt class="text-gray-500">{{ t('user.username') }}</dt><dd class="break-all font-medium text-gray-900">{{ auth.user?.username ?? '—' }}</dd></div>
              <div class="flex flex-col gap-1 sm:flex-row sm:justify-between sm:gap-4"><dt class="text-gray-500">{{ t('user.email') }}</dt><dd class="break-all font-medium text-gray-900">{{ auth.user?.email ?? '—' }}</dd></div>
              <div class="flex flex-col gap-1 sm:flex-row sm:justify-between sm:gap-4"><dt class="text-gray-500">{{ t('user.role') }}</dt><dd class="break-all font-medium text-gray-900">{{ userRoleLabel(auth.user?.role, t) }}</dd></div>
              <div class="flex flex-col gap-1 sm:flex-row sm:justify-between sm:gap-4"><dt class="text-gray-500">{{ t('user.authSource') }}</dt><dd class="break-all font-medium text-gray-900">{{ authSourceLabel(auth.user?.auth_source, t) }}</dd></div>
            </dl>
          </section>
        </div>

        <div data-testid="user-onboarding-column" class="order-1 min-w-0 space-y-6">
          <section ref="onboardingFlowElement" data-testid="primary-onboarding-flow" class="setup-flow scroll-mt-16 rounded-lg border border-gray-200 bg-white px-3 pb-4 shadow-sm sm:px-5">
            <h2 class="sr-only">{{ t('user.setupFlowTitle') }}</h2>
            <nav data-testid="onboarding-steps" :aria-label="t('user.setupFlowTitle')" class="grid grid-cols-3 border-b border-slate-200">
              <ElButton
                v-for="item in steps" :key="item.step"
                :data-testid="`onboarding-step-button-${item.step}`"
                :data-complete="item.done"
                :aria-current="onboardingVisibleStep === item.step ? 'step' : undefined"
                :disabled="navigationLocked || (item.step > 0 && !ready)"
                :class="onboardingVisibleStep === item.step ? '!border-b-blue-500 !bg-blue-50 !text-blue-700' : '!border-transparent'"
                class="!m-0 !h-auto min-h-16 min-w-0 !whitespace-normal !rounded-none !border-b-2 !px-1 !py-3"
                text
                @click="goToStep(item.step)"
              >
                <span class="flex min-w-0 flex-col items-center gap-1 sm:flex-row sm:gap-2">
                  <span
                    class="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full border text-xs"
                    :class="onboardingVisibleStep === item.step ? 'border-blue-600 bg-blue-600 text-white' : item.done ? 'border-emerald-100 bg-emerald-50 text-emerald-700' : 'border-slate-300'"
                  >
                    <ElIcon v-if="item.done"><Check /></ElIcon><template v-else>{{ item.step + 1 }}</template>
                  </span>
                  <span class="min-w-0 break-words text-xs leading-5 sm:text-left sm:text-sm">
                    <span class="block font-semibold">{{ item.title }}</span>
                    <span class="block text-xs font-normal leading-4 text-slate-500">{{ item.status }}</span>
                  </span>
                </span>
              </ElButton>
            </nav>
            <div ref="taskHeader" tabindex="-1" data-testid="onboarding-step-header"
              class="flex flex-col gap-3 border-b border-slate-100 py-4 outline-none xl:flex-row xl:items-center xl:justify-between">
              <div data-testid="onboarding-step-copy" aria-live="polite" class="min-w-0 [overflow-wrap:anywhere]">
                <div class="text-xs text-slate-500">{{ t('onboarding.accessStatus', { index: onboardingVisibleStep + 1 }) }}</div>
                <h3 class="mt-1 text-lg font-semibold" :class="onboardingVisibleStep === 1 && providerTestResult ? providerTestResult.success ? 'text-emerald-700' : 'text-red-700' : 'text-slate-900'">
                  {{ task.title }}
                </h3>
                <p class="mt-1 text-sm text-slate-600">{{ task.help }}</p>
                <ElAlert
                  v-if="onboardingVisibleStep === 1 && providerTestResult"
                  class="mt-2 min-w-0 max-w-full" :type="providerTestResult.success ? 'success' : 'error'" :closable="false"
                >
                  <template #title>
                    <div data-testid="user-provider-test-message" class="max-h-64 overflow-y-auto break-all whitespace-pre-wrap">
                      {{ providerTestResult.message }}
                    </div>
                  </template>
                </ElAlert>
              </div>
              <div v-if="selectedGroup" class="setup-actions flex w-full min-w-0 flex-col items-center xl:w-auto xl:max-w-[52%] xl:shrink-0">
                <ElButton
                  v-if="onboardingVisibleStep === 0" data-testid="primary-onboarding-action"
                  class="w-full xl:w-auto" type="primary"
                  :loading="credentialMutationLoading" :disabled="busy || !selectedGroupUsable"
                  @click="handlePrimaryOnboardingAction"
                >
                  {{ credentialMutationLoading ? t('user.creatingKey') : primaryOnboardingActionLabel }}
                </ElButton>
                <template v-else-if="onboardingVisibleStep === 1">
                  <ElButton v-if="providerTestResult?.success" class="w-full xl:w-auto" type="primary"
                    data-testid="onboarding-next-configuration" :disabled="busy" @click="goToStep(2)">
                    {{ t('user.nextConfigureTools') }}
                  </ElButton>
                  <ElButton
                    data-testid="user-provider-test-run" class="!ml-0 w-full xl:w-auto"
                    :type="providerTestResult?.success ? 'default' : 'primary'" :text="!!providerTestResult?.success"
                    :loading="providerTestLoading" :disabled="busy || !canTestProvider || providerModelsLoading"
                    @click="handleTestProvider"
                  >
                    {{ providerTestLoading ? t('user.testing') : connectionTestActionLabel }}
                  </ElButton>
                </template>
                <template v-else>
                  <ElButton v-if="confirmed" type="primary" :disabled="busy" @click="goToStep(0)">
                    {{ t('onboarding.again') }}
                  </ElButton>
                  <ElButton v-else-if="prepared" type="primary" data-testid="confirm-local-setup" :disabled="busy"
                    @click="confirmed = true">
                    {{ t('onboarding.ack') }}
                  </ElButton>
                  <ElButton v-else-if="manual && remaining" type="primary" data-testid="copy-next-snippet"
                    :disabled="busy" :loading="copying" @click="copyManualConfigSnippet(remaining)">
                    {{ t('onboarding.copyNext', { index: files.indexOf(remaining) + 1, count: files.length }) }}
                  </ElButton>
                  <ElButton v-else-if="!manual && clientCcSwitchImports.length === 1" type="primary"
                    data-testid="start-client-import" :disabled="busy || providerModelsLoading"
                    @click="importKey = clientCcSwitchImports[0]!.key">
                    {{ clientCcSwitchImports[0]!.label }}
                  </ElButton>
                  <ElButton v-else-if="clientSnippets.length || clientCcSwitchImports.length" type="primary"
                    :disabled="busy" @click="openGuide">{{ t('onboarding.guide') }}</ElButton>
                  <ElButton text class="!ml-0" :disabled="busy" @click="goToStep(1)">{{ t('onboarding.back') }}</ElButton>
                </template>
                <ElButton v-if="ready && onboardingVisibleStep < 2 && !providerTestResult?.success"
                  text class="!ml-0" data-testid="skip-connection-test" :disabled="busy" @click="goToStep(2)">
                  {{ t('onboarding.skip') }}
                </ElButton>
              </div>
            </div>
            <div v-if="onboardingVisibleStep === 1 && providerTestResult && (providerTestResult.response || providerTestResult.relay_client_request_id)" class="mt-3 space-y-2">
              <div v-if="providerTestResult.response" class="break-all rounded-md bg-gray-50 p-3 text-sm text-gray-700">
                {{ providerTestResult.response }}
              </div>
              <p v-if="providerTestResult.relay_client_request_id" data-testid="user-provider-test-relay-id" class="break-all text-xs text-gray-600">
                {{ t('user.relayCorrelationId') }} <code>{{ providerTestResult.relay_client_request_id }}</code>
              </p>
            </div>
            <ElAlert v-if="selectedMessage" class="mt-3" type="info" :closable="false" :title="selectedMessage" />
            <ElAlert v-if="error" class="mt-3" type="error" :closable="false" :title="error" />
            <div v-if="onboardingVisibleStep > 0" class="mt-3 flex flex-wrap items-center gap-x-3 text-sm text-slate-600">
              <span class="min-w-0 [overflow-wrap:anywhere]">{{ selectedProvider?.display_name }} · {{ selectedGroup?.group_name }} · {{ selectedGroup?.platform }}</span>
              <ElButton data-testid="change-access-group" type="primary" link :disabled="navigationLocked" @click="goToStep(0)">
                {{ t('onboarding.change') }}
              </ElButton>
            </div>

            <div class="mt-4">
              <section v-if="onboardingVisibleStep === 0" data-testid="onboarding-step-0">
                <h3 class="text-sm font-medium text-gray-900">{{ t('onboarding.source') }}</h3>
                <ElRadioGroup
                  :model-value="selectedProviderId ?? undefined"
                  :aria-label="t('onboarding.source')" :disabled="navigationLocked"
                  class="mt-2 !grid w-full gap-2 sm:grid-cols-2"
                  @update:model-value="value => selectProvider(Number(value))"
                >
                  <ElRadio
                    v-for="provider in providers"
                    :key="provider.id"
                    :data-testid="`provider-${provider.id}`"
                    border
                    class="!m-0 !h-auto min-w-0 !p-3"
                    :value="provider.id"
                    @click="selectProvider(provider.id)"
                  >
                    <div class="flex min-w-0 flex-wrap items-center gap-2 whitespace-normal [overflow-wrap:anywhere]">
                      <div class="min-w-0">
                        <div class="break-words font-medium">{{ provider.display_name }}</div>
                        <div class="break-words text-xs text-gray-500">{{ provider.name }}</div>
                      </div>
                      <ElTag
                        v-if="provider.is_primary"
                        :data-testid="`provider-primary-tag-${provider.id}`"
                        class="shrink-0"
                        type="info"
                        size="small"
                      >
                        {{ t('user.primary') }}
                      </ElTag>
                    </div>
                  </ElRadio>
                </ElRadioGroup>
                <p v-if="selectedProvider" class="mt-2 break-all text-xs text-slate-500">{{ selectedProvider.base_url }}</p>

                <div v-if="selectedProvider" class="mt-4 space-y-4">
                  <div class="flex flex-wrap items-center justify-between gap-2">
                    <h3 class="text-sm font-medium text-gray-900">{{ t('user.aiAccessTitle') }}</h3>
                    <span class="text-xs text-slate-500">{{ readyAccessGroupCount }} / {{ totalAccessGroupCount }} {{ t('user.readyToUse') }}</span>
                  </div>
                  <ElRadioGroup
                    :model-value="selectedGroupId ?? undefined" :aria-label="t('user.group')" :disabled="navigationLocked"
                    class="!grid w-full gap-2 sm:grid-cols-2"
                    @update:model-value="value => selectGroup(String(value))"
                  >
                    <ElRadio
                      v-for="group in selectedProvider.groups" :key="group.group_id"
                      :data-testid="`group-${group.group_id}`"
                      :data-selected="selectedGroupId === group.group_id"
                      :data-availability="groupAvailability(group)"
                      :value="group.group_id" border
                      class="!m-0 !h-auto min-w-0 !p-3" :class="selectedGroupId === group.group_id && 'bg-blue-50'"
                      @click="selectGroup(group.group_id)"
                    >
                      <span class="block whitespace-normal font-medium leading-5 [overflow-wrap:anywhere]">{{ group.group_name }}</span>
                      <span class="mt-1 flex flex-wrap gap-x-2 whitespace-normal text-xs leading-5 text-slate-500">
                        <span>{{ group.platform }}</span>
                        <span v-if="!isGroupAvailable(group)" :data-testid="`group-paused-badge-${group.group_id}`" class="text-amber-700">
                          {{ t('user.groupPausedBadge') }}
                        </span>
                        <span v-else :class="group.credential.key && 'text-emerald-700'">{{ credentialStatusLabel(group.credential.state) }}</span>
                      </span>
                    </ElRadio>
                  </ElRadioGroup>

                  <div
                    v-if="selectedGroup && !selectedGroupUsable"
                    data-testid="group-paused-notice"
                    class="rounded-md border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900"
                  >
                    <div class="font-medium">{{ t('user.groupPausedTitle') }}</div>
                    <div class="mt-2">{{ t('user.group') }}: {{ selectedGroup.group_name }}</div>
                    <div class="mt-1">{{ t('user.platform') }}: {{ selectedGroup.platform }}</div>
                    <p class="mt-2">{{ t('user.groupPausedHelp') }}</p>
                  </div>
                  <div v-else-if="selectedGroup" class="rounded-md bg-gray-50 p-4 text-sm text-gray-700">
                    <div class="font-medium text-gray-900">{{ credentialStatusLabel(selectedGroup.credential.state) }}</div>
                    <div class="mt-2">{{ t('user.group') }}: {{ selectedGroup.group_name }}</div>
                    <div class="mt-1">{{ t('user.platform') }}: {{ selectedGroup.platform }}</div>
                    <div class="mt-2">{{ credentialStatusHelp(selectedGroup.credential.state, !!selectedGroup.credential.key) }}</div>
                  </div>
                  <div v-else class="rounded-md border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900">
                    <div class="font-medium">{{ t('user.noAccessGroupTitle') }}</div>
                    <p class="mt-2">{{ hasAnyAccessGroups ? t('user.noAccessGroupOnProviderHelp') : t('user.noAccessGroupHelp') }}</p>
                  </div>
                </div>
              </section>

              <section v-else-if="onboardingVisibleStep === 1" data-testid="onboarding-step-1" class="py-1">
                <div v-if="selectedGroup" class="mt-4 space-y-4">
                  <div class="rounded-md border border-gray-200 p-4">
                    <div class="font-medium text-gray-900">{{ t('user.testTitle') }}</div>
                    <p class="mt-1 text-xs text-gray-500">
                      {{ t('user.testHelp') }}
                    </p>
                    <div class="mt-3 grid min-w-0 gap-3 sm:grid-cols-3">
                      <div class="hidden sm:block">
                        <label class="block text-xs font-medium uppercase tracking-wide text-gray-500">{{ t('user.platform') }}</label>
                        <ElInput
                          :value="selectedGroup.platform"
                          disabled
                          class="mt-1 w-full"
                        />
                      </div>
                      <div>
                        <label class="block text-xs font-medium uppercase tracking-wide text-gray-500">{{ t('user.protocol') }}</label>
                        <ElSelect
                          :model-value="providerTestProtocol"
                          data-testid="user-provider-test-protocol"
                          :teleported="false"
                          :aria-label="t('user.protocol')"
                          class="mt-1 w-full"
                          @update:model-value="(value) => setProviderTestProtocol(value as UserProviderProtocol)"
                        >
                          <ElOption
                            v-for="protocol in selectedGroup.supported_protocols || []"
                            :key="protocol"
                            :label="providerProtocolLabel(protocol)"
                            :value="protocol"
                          />
                        </ElSelect>
                      </div>
                      <div>
                        <label class="block text-xs font-medium uppercase tracking-wide text-gray-500">{{ t('user.model') }}</label>
                        <ElSelect
                          v-if="providerModelOptions.length > 0"
                          :model-value="providerTestModel"
                          data-testid="user-provider-test-model"
                          :teleported="false"
                          :aria-label="t('user.model')"
                          class="mt-1 w-full"
                          @update:model-value="(value) => setProviderTestModel(String(value || ''))"
                        >
                          <ElOption
                            v-for="model in providerModelOptions"
                            :key="model.id"
                            :label="providerModelLabel(model)"
                            :value="model.id"
                          />
                        </ElSelect>
                        <ElInput
                          v-else
                          :model-value="providerTestModel"
                          data-testid="user-provider-test-model"
                          type="text"
                          :placeholder="providerModelsLoading ? t('user.loadingModels') : 'gpt-5.4'"
                          class="mt-1 w-full"
                          @update:model-value="(value) => setProviderTestModel(String(value || ''))"
                        />
                        <p v-if="providerModelsLoading" class="mt-1 text-xs text-gray-500">{{ t('user.loadingModels') }}</p>
                        <p v-else-if="providerModelsMessage" class="mt-1 text-xs text-gray-500">{{ providerModelsMessage }}</p>
                      </div>
                    </div>
                  </div>
                  <div class="rounded-md border border-dashed border-gray-300 p-4">
                    <div class="text-xs uppercase tracking-wide text-gray-400">{{ t('user.apiKeyTitle') }}</div>
                    <div class="mt-2 break-all rounded-md bg-gray-950 px-3 py-2 font-mono text-sm text-green-300">
                      {{ displayedSecret || '••••••••••••••••' }}
                    </div>
                    <div class="mt-3 flex flex-wrap gap-2">
                      <ElButton
                        v-if="selectedGroup.credential.state === 'existing_hidden'"
                        data-testid="regenerate-key"
                        type="warning"
                        plain
                        :loading="credentialMutationLoading"
                        :disabled="busy"
                        @click="requestSecretAction('regenerate')"
                      >
                        {{ credentialMutationLoading ? t('user.regenerating') : t('user.regenerate') }}
                      </ElButton>
                      <ElButton
                        v-if="canReveal"
                        data-testid="reveal-key" :disabled="busy && !isSecretRevealed"
                        @click="isSecretRevealed ? setKeyRevealed(false) : requestSecretAction('reveal')"
                      >
                        {{ isSecretRevealed ? t('user.hide') : t('user.reveal') }}
                      </ElButton>
                      <ElButton
                        v-if="canReveal"
                        data-testid="copy-key" :disabled="busy"
                        @click="requestSecretAction('copy')"
                      >
                        {{ t('user.copy') }}
                      </ElButton>
                    </div>
                  </div>
                </div>
                <div v-else class="mt-4 rounded-md border border-gray-200 bg-gray-50 p-4 text-sm text-gray-600">
                  {{ hasAnyAccessGroups && !selectedProviderHasGroups ? t('user.noAccessGroupOnProviderApiKeyHelp') : t('user.noAccessGroupApiKeyHelp') }}
                </div>
              </section>

              <section
                v-else-if="onboardingVisibleStep === 2 && showConfigurationMethods"
                ref="guide" tabindex="-1" data-testid="configuration-methods"
                class="scroll-mt-16 py-1 outline-none"
              >
                <div v-if="showClientSelector">
                  <div class="text-sm font-medium text-gray-900">{{ t('user.selectClientTitle') }}</div>
                  <ElRadioGroup v-model="selectedClient" class="mt-2" :aria-label="t('user.selectClientTitle')" :disabled="busy">
                    <ElRadioButton
                      v-for="client in availableClients"
                      :key="client"
                      :value="client"
                      :data-testid="`client-option-${client}`"
                    >
                      {{ clientLabel(client) }}
                    </ElRadioButton>
                  </ElRadioGroup>
                </div>

                <ElRadioGroup
                  :model-value="selectedConfigMethod ?? undefined"
                  :aria-label="t('user.configurationMethodsTitle')"
                  :disabled="busy"
                  class="mt-4 !grid w-full !items-stretch gap-3 lg:grid-cols-3"
                  @update:model-value="value => { if (value === 'manual' || value === 'ccswitch') setConfigMethod(value) }"
                >
                  <ElRadio
                    data-testid="config-method-manual"
                    border
                    class="!mx-0 !h-full w-full !items-start !p-4"
                    value="manual"
                    @click="!busy && setConfigMethod('manual')"
                  >
                    <div class="whitespace-normal">
                      <div class="font-medium text-gray-900">{{ t('user.manualConfigMethodTitle') }}</div>
                      <p class="mt-1 text-sm text-gray-600">{{ t('user.manualConfigMethodHelp') }}</p>
                      <p class="mt-3 text-xs text-gray-500">{{ t('user.manualConfigMethodAudience') }}</p>
                    </div>
                  </ElRadio>
                  <ElRadio
                    v-if="clientCcSwitchImports.length > 0"
                    data-testid="config-method-ccswitch"
                    border
                    class="!mx-0 !h-full w-full !items-start !p-4"
                    value="ccswitch"
                    @click="!busy && setConfigMethod('ccswitch')"
                  >
                    <div class="whitespace-normal">
                      <div class="flex flex-wrap items-center gap-2">
                        <div class="font-medium text-gray-900">{{ ccSwitchMethodTitle }}</div>
                        <ElTag
                          data-testid="config-method-recommended"
                          class="shrink-0"
                          type="success"
                          effect="light"
                          size="small"
                        >
                          {{ t('user.recommended') }}
                        </ElTag>
                      </div>
                      <p class="mt-1 text-sm text-gray-600">{{ ccSwitchMethodHelp }}</p>
                      <p class="mt-3 text-xs text-gray-500">{{ ccSwitchMethodAudience }}</p>
                    </div>
                  </ElRadio>
                </ElRadioGroup>

                <div v-if="selectedConfigMethod === 'manual'" class="mt-4 rounded-lg border border-gray-200 p-4">
                  <div class="font-medium text-gray-900">{{ t('user.manualConfigDetailsTitle') }}</div>
                  <dl class="mt-3 grid gap-2 sm:grid-cols-[120px_minmax(0,1fr)]">
                    <dt class="text-xs font-medium uppercase tracking-wide text-slate-500">
                      {{ manualConfigIsDsh ? t('user.manualConfigDshApiAddress') : t('user.manualConfigProviderUrl') }}
                    </dt>
                    <dd class="break-all font-mono text-xs text-slate-900">{{ manualConfigDisplayEndpoint || '—' }}</dd>
                    <dt class="text-xs font-medium uppercase tracking-wide text-slate-500">{{ t('user.manualConfigPlatform') }}</dt>
                    <dd class="break-all font-mono text-xs text-slate-900">{{ selectedGroup?.platform || '—' }}</dd>
                    <dt class="text-xs font-medium uppercase tracking-wide text-slate-500">{{ t('user.manualConfigGroup') }}</dt>
                    <dd class="break-all text-xs text-slate-900">{{ selectedGroup?.group_name || '—' }}</dd>
                    <dt class="text-xs font-medium uppercase tracking-wide text-slate-500">{{ t('user.manualConfigApiKey') }}</dt>
                    <dd class="text-xs text-slate-900">{{ t('user.manualConfigApiKeyHelp') }}</dd>
                  </dl>

                  <p
                    v-if="clientSnippets.length > 1"
                    class="mt-3 text-xs text-gray-600"
                    data-testid="manual-multi-client-hint"
                  >
                    {{ t('user.manualConfigMultiClientHint') }}
                  </p>

                  <div v-if="manualConfigDisplaySnippets.length > 0" class="mt-4 space-y-3">
                    <div
                      v-for="snippet in clientSnippets"
                      :key="snippet.key"
                      class="rounded-md border border-slate-200 bg-white p-3"
                    >
                      <div class="flex flex-wrap items-start justify-between gap-3">
                        <div class="min-w-0">
                          <div class="font-medium text-slate-900">
                            {{ manualConfigSnippetTitle(snippet) }}
                            <span v-if="copied.has(snippet.key)" class="ml-2 text-xs text-emerald-700">{{ t('onboarding.afterCopy') }}</span>
                          </div>
                          <div v-if="snippet.path" class="mt-1 break-all font-mono text-xs text-slate-500">{{ snippet.path }}</div>
                        </div>
                        <ElButton
                          v-if="snippet.render !== 'steps' && snippet.render !== 'link'"
                          :data-testid="`preview-${snippet.key}`" class="ml-auto shrink-0" text :aria-expanded="visibleFile === snippet.key"
                          @click="expanded = visibleFile === snippet.key ? '' : snippet.key"
                        >
                          {{ visibleFile === snippet.key ? t('onboarding.collapse') : t('onboarding.expand') }}
                        </ElButton>
                        <ElButton
                          v-if="snippet.render !== 'steps' && snippet.render !== 'link'" :disabled="busy"
                          class="!ml-0 shrink-0"
                          link
                          type="primary"
                          :data-testid="`manual-config-copy-${snippet.key}`"
                          @click="copyManualConfigSnippet(snippet)"
                        >
                          {{ t('user.copyConfigSnippet') }}
                        </ElButton>
                      </div>
                      <p v-if="snippet.render === 'link'" class="mt-2 break-all text-sm">
                        <a :href="snippet.body" target="_blank" rel="noreferrer noopener" class="text-blue-600 underline">{{ snippet.body }}</a>
                      </p>
                      <ol v-else-if="snippet.render === 'steps'" class="mt-3 space-y-4">
                        <li
                          v-for="(step, index) in manualConfigSteps(snippet)"
                          :key="index"
                          class="flex gap-3"
                        >
                          <span class="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-blue-50 text-xs font-semibold text-blue-600">
                            {{ index + 1 }}
                          </span>
                          <div class="min-w-0">
                            <div class="text-sm font-medium text-slate-900">
                              <template v-for="(segment, segmentIndex) in buildLinkSegments(step.title, { skipHrefs: manualConfigLinkSkipHrefs })" :key="segmentIndex">
                                <a
                                  v-if="segment.href"
                                  :href="segment.href"
                                  target="_blank"
                                  rel="noreferrer noopener"
                                  class="text-blue-600 underline"
                                >{{ segment.text }}</a>
                                <template v-else>{{ segment.text }}</template>
                              </template>
                            </div>
                            <div
                              v-for="(line, lineIndex) in step.lines"
                              :key="lineIndex"
                              class="mt-1 whitespace-pre-wrap break-all font-mono text-xs text-slate-600"
                            >
                              <template v-for="(segment, segmentIndex) in buildLinkSegments(line, { skipHrefs: manualConfigLinkSkipHrefs })" :key="segmentIndex">
                                <a
                                  v-if="segment.href"
                                  :href="segment.href"
                                  target="_blank"
                                  rel="noreferrer noopener"
                                  class="text-blue-600 underline"
                                >{{ segment.text }}</a>
                                <template v-else>{{ segment.text }}</template>
                              </template>
                            </div>
                          </div>
                        </li>
                      </ol>
                      <pre v-else-if="visibleFile === snippet.key" class="mt-3 overflow-x-auto rounded-md bg-gray-950 px-3 py-2 text-xs text-green-300">{{ snippet.body }}</pre>
                    </div>
                    <div
                      v-if="manualConfigNoticeLines.length > 0"
                      class="rounded-md border border-slate-200 bg-slate-50 p-3"
                      data-testid="manual-config-notice"
                    >
                      <div class="text-xs font-medium text-gray-900">{{ t('user.manualConfigNoticeTitle') }}</div>
                      <ul class="mt-1 list-disc space-y-1 pl-4 text-xs text-gray-600">
                        <li v-for="line in manualConfigNoticeLines" :key="line">{{ line }}</li>
                      </ul>
                    </div>
                  </div>
                  <p v-else class="mt-4 rounded-md border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
                    {{ t('user.manualConfigUnsupportedPlatform') }}
                  </p>
                </div>

                <div v-if="selectedConfigMethod === 'ccswitch'" class="mt-4 rounded-lg border border-gray-200 p-4">
                  <div class="font-medium text-gray-900">{{ ccSwitchMethodTitle }}</div>
                  <p class="mt-1 text-sm text-gray-600">{{ ccSwitchMethodHelp }}</p>
                  <div class="mt-3 text-sm" data-testid="ccswitch-download">
                    <ElLink
                      :href="ccSwitchDownloadUrl"
                      target="_blank"
                      rel="noreferrer noopener"
                      type="primary"
                      data-testid="ccswitch-download-link"
                    >
                      {{ t('user.ccSwitchDownload') }}
                    </ElLink>
                  </div>
                  <div class="mt-4 flex flex-wrap gap-2">
                    <ElButton
                      v-for="item in clientCcSwitchImports"
                      :key="item.key"
                      :data-testid="`ccswitch-import-${item.key}`"
                      :disabled="busy || providerModelsLoading"
                      @click="importKey = item.key"
                    >
                      {{ item.label }}
                    </ElButton>
                  </div>
                  <p
                    v-if="selectedIsAgentGroup"
                    class="mt-3 rounded-md border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900"
                  >
                    {{ t('user.agentImportHermesVersionWarning') }}
                  </p>
                  <p
                    v-if="selectedIsAgentGroup"
                    data-testid="agent-import-v1-notice"
                    class="mt-3 rounded-md border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900"
                  >
                    {{ t('user.agentImportV1EndpointNotice') }}
                  </p>
                  <p class="mt-3 text-xs text-gray-500" data-testid="ccswitch-fallback">
                    {{ t('user.ccSwitchFallback') }}
                  </p>
                  <details v-if="!selectedIsAgentGroup" class="mt-3">
                    <summary class="cursor-pointer text-sm text-blue-700">{{ t('onboarding.howTo') }}</summary>
                    <ol
                      class="mt-3 list-decimal space-y-1 pl-5 text-sm text-gray-600"
                      data-testid="ccswitch-steps"
                    >
                      <li>{{ t('user.ccSwitchStep1') }}</li>
                      <li>{{ t('user.ccSwitchStep2') }}</li>
                    </ol>
                    <p
                      class="mt-2 pl-5 text-xs text-gray-500"
                      data-testid="ccswitch-codex-warning-hint"
                    >
                      {{ t('user.ccSwitchCodexWarningHint') }}
                    </p>
                  </details>
                  <p
                    v-if="!selectedIsAgentGroup && ccSwitchGuide"
                    class="mt-3 text-sm"
                    data-testid="ccswitch-tutorial"
                  >
                    <ElLink
                      :href="ccSwitchGuide.href"
                      target="_blank"
                      rel="noreferrer noopener"
                      type="primary"
                    >
                      {{ ccSwitchGuide.label }}
                    </ElLink>
                  </p>
                  <p
                    v-if="!selectedIsAgentGroup"
                    class="mt-3 text-xs text-amber-700"
                    data-testid="ccswitch-secret-hint"
                  >
                    {{ t('user.ccSwitchSecretHint') }}
                  </p>
                </div>
              </section>
            </div>
          </section>

        </div>
      </div>

      <ElDialog :model-value="!!reviewTitle" :title="reviewTitle" append-to-body align-center destroy-on-close
        width="min(29rem, calc(100vw - 2rem))" :close-on-click-modal="false" @close="clearPendingViewActions" @closed="restoreReviewFocus">
        <div v-if="reviewTitle" data-testid="setup-action-review" class="space-y-3 text-sm [overflow-wrap:anywhere]">
          <strong class="text-slate-900">{{ selectedProvider?.display_name }} · {{ selectedGroup?.group_name }}</strong>
          <p v-if="pendingManualConfigSnippet">{{ manualConfigSnippetTitle(pendingManualConfigSnippet) }} · {{ pendingManualConfigSnippet.path }}</p>
          <template v-if="importTarget">
            <p>{{ importTarget.label }} · CC Switch</p>
            <p>{{ t('onboarding.testModel') }} · {{ providerTestModel || '—' }} · {{ testStatus }}</p>
          </template>
          <ElAlert type="warning" :closable="false" show-icon
            :title="importTarget ? t('onboarding.reviewWarning') : secretConfirmAction === 'regenerate' ? t('onboarding.revoke') : t('user.secretRiskText')" />
        </div>
        <template #footer>
          <div v-if="reviewTitle" class="flex flex-wrap justify-end gap-2">
            <ElButton data-testid="cancel-setup-action" @click="clearPendingViewActions">{{ t('user.cancel') }}</ElButton>
            <ElButton v-if="importTarget" tag="a" :href="importTarget.href" data-testid="confirm-client-import"
              type="primary" @click="confirmImport">{{ t('onboarding.open') }}</ElButton>
            <ElButton v-else-if="pendingManualConfigSnippet" type="primary" data-testid="confirm-manual-config-copy"
              :disabled="busy" @click="copyManualConfigSnippet(pendingManualConfigSnippet, true)">{{ t('user.copyConfigSnippet') }}</ElButton>
            <ElButton v-else data-testid="confirm-secret-action" :type="secretConfirmAction === 'regenerate' ? 'danger' : 'primary'"
              :disabled="busy" @click="confirmSecretAction">
              {{ secretConfirmAction === 'regenerate' ? t('user.regenerate') : secretConfirmAction === 'copy' ? t('user.copy') : t('user.reveal') }}
            </ElButton>
          </div>
        </template>
      </ElDialog>

      <ReportingReadinessGuide
        v-if="reportingCapabilities?.setup_available"
        variant="full"
        :readiness-available="reportingCapabilities.readiness_available"
      />
    </div>
  </AppLayout>
</template>

<style scoped>
.setup-summary dd {
  text-align: right;
  font-weight: 500;
  overflow-wrap: anywhere;
}
.setup-flow .el-button {
  max-width: 100%;
  height: auto;
  min-height: 40px;
  white-space: normal;
  line-height: 1.4;
}
@media (max-width: 767px) {
  .setup-flow .el-button { min-height: 44px; }
  .setup-actions .el-button--primary { width: 100%; }
}
</style>
