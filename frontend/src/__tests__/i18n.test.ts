import { describe, expect, it, vi } from 'vitest'
import { repoSyncMessages } from '@/locales/repoSync'
import enUS from '@/locales/en-US'
import zhCN from '@/locales/zh-CN'
import { relayPlanningMessages } from '@/locales/relayPlanning'
import { directoryOffboardingMessages } from '@/locales/directoryOffboarding'
import { opsMonitoringMessages } from '@/locales/opsMonitoring'
import { ownerAccountsMessages } from '@/locales/ownerAccounts'
import { poolUsageMessages } from '@/locales/poolUsage'
import { teamAccountsMessages } from '@/locales/teamAccounts'
import { onboardingMessages } from '@/locales/onboarding'
import { usageReadMessages } from '@/locales/usageRead'
import { adminReviewMessages } from '@/locales/adminReview'
import { quotaResetMessages } from '@/locales/quotaReset'
import { createI18nControllerForTest, type Locale } from '@/i18n'
import type { Messages } from '@/locales/en-US'

const EN_MESSAGES = {
  'app.title': 'Synthetic English',
  'nav.languageToggle': 'Chinese',
} as unknown as Messages

const ZH_MESSAGES = {
  'app.title': 'Synthetic Chinese',
  'nav.languageToggle': 'English',
} as unknown as Messages

function deferred<T>() {
  let resolve!: (value: T | PromiseLike<T>) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise
    reject = rejectPromise
  })
  return { promise, resolve, reject }
}

function createMemoryStorage(initial: Record<string, string> = {}) {
  const values = new Map(Object.entries(initial))
  return {
    getItem(key: string) {
      return values.get(key) ?? null
    },
    setItem(key: string, value: string) {
      values.set(key, value)
    },
    value(key: string) {
      return values.get(key) ?? null
    },
  }
}

interface HarnessOptions {
  initialStorage?: Record<string, string>
  browserLanguage?: string
  enLoader?: () => Promise<Messages>
  zhLoader?: () => Promise<Messages>
}

function createHarness(options: HarnessOptions = {}) {
  const storage = createMemoryStorage(options.initialStorage)
  const documentElement = { lang: 'en-US' }
  const enLoader = vi.fn(options.enLoader ?? (() => Promise.resolve(EN_MESSAGES)))
  const zhLoader = vi.fn(options.zhLoader ?? (() => Promise.resolve(ZH_MESSAGES)))
  const controller = createI18nControllerForTest({
    loaders: {
      'en-US': enLoader,
      'zh-CN': zhLoader,
    },
    storage,
    documentElement,
    browserLanguage: () => options.browserLanguage ?? 'en-US',
  })
  return { controller, documentElement, enLoader, storage, zhLoader }
}

describe('i18n locale loading', () => {
  it('loads only the saved locale before bootstrap resolves', async () => {
    const chinese = deferred<Messages>()
    const { controller, documentElement, enLoader, storage, zhLoader } = createHarness({
      initialStorage: { 'ae.locale': 'zh-CN' },
      zhLoader: () => chinese.promise,
    })

    let settled = false
    const initialization = controller.initializeI18n().then(() => {
      settled = true
    })

    expect(enLoader).not.toHaveBeenCalled()
    expect(zhLoader).toHaveBeenCalledTimes(1)
    expect(settled).toBe(false)
    expect(controller.t('app.title')).toBe('app.title')
    expect(documentElement.lang).toBe('en-US')

    chinese.resolve(ZH_MESSAGES)
    await initialization

    expect(controller.t('app.title')).toBe('Synthetic Chinese')
    expect(controller.locale.value).toBe('zh-CN')
    expect(storage.value('ae.locale')).toBe('zh-CN')
    expect(documentElement.lang).toBe('zh-CN')
  })

  it('deduplicates concurrent loads for the same locale', async () => {
    const chinese = deferred<Messages>()
    const { controller, zhLoader } = createHarness({
      zhLoader: () => chinese.promise,
    })

    const first = controller.setLocale('zh-CN')
    const second = controller.setLocale('zh-CN')

    expect(zhLoader).toHaveBeenCalledTimes(1)
    chinese.resolve(ZH_MESSAGES)
    await Promise.all([first, second])

    expect(controller.locale.value).toBe('zh-CN')
    expect(controller.t('app.title')).toBe('Synthetic Chinese')
  })

  it('keeps copy, locale, storage, and document language stable while loading', async () => {
    const chinese = deferred<Messages>()
    const { controller, documentElement, storage } = createHarness({
      zhLoader: () => chinese.promise,
    })
    await controller.setLocale('en-US')

    const switching = controller.setLocale('zh-CN')

    expect(controller.t('app.title')).toBe('Synthetic English')
    expect(controller.locale.value).toBe('en-US')
    expect(storage.value('ae.locale')).toBe('en-US')
    expect(documentElement.lang).toBe('en-US')

    chinese.resolve(ZH_MESSAGES)
    await switching

    expect(controller.t('app.title')).toBe('Synthetic Chinese')
    expect(controller.locale.value).toBe('zh-CN')
    expect(storage.value('ae.locale')).toBe('zh-CN')
    expect(documentElement.lang).toBe('zh-CN')
  })

  it('commits a cached locale synchronously before its promise resolves', async () => {
    const { controller, documentElement, enLoader, storage, zhLoader } = createHarness()
    await controller.setLocale('en-US')
    await controller.setLocale('zh-CN')

    const switching = controller.setLocale('en-US')

    expect(controller.t('app.title')).toBe('Synthetic English')
    expect(controller.locale.value).toBe('en-US')
    expect(storage.value('ae.locale')).toBe('en-US')
    expect(documentElement.lang).toBe('en-US')
    expect(enLoader).toHaveBeenCalledTimes(1)
    expect(zhLoader).toHaveBeenCalledTimes(1)
    await switching
  })

  it('retains current state after failure and retries the locale loader', async () => {
    const retry = deferred<Messages>()
    const zhLoader = vi.fn<() => Promise<Messages>>()
      .mockRejectedValueOnce(new Error('synthetic locale failure'))
      .mockReturnValueOnce(retry.promise)
    const { controller, documentElement, storage } = createHarness({ zhLoader })
    await controller.setLocale('en-US')

    await expect(controller.setLocale('zh-CN')).rejects.toThrow('synthetic locale failure')

    expect(controller.t('app.title')).toBe('Synthetic English')
    expect(controller.locale.value).toBe('en-US')
    expect(storage.value('ae.locale')).toBe('en-US')
    expect(documentElement.lang).toBe('en-US')

    const switching = controller.setLocale('zh-CN')
    expect(zhLoader).toHaveBeenCalledTimes(2)
    retry.resolve(ZH_MESSAGES)
    await switching
    expect(controller.t('app.title')).toBe('Synthetic Chinese')
  })

  it('allows only the latest different-locale request to commit', async () => {
    const english = deferred<Messages>()
    const chinese = deferred<Messages>()
    const { controller, documentElement, storage } = createHarness({
      enLoader: () => english.promise,
      zhLoader: () => chinese.promise,
    })

    const staleChinese = controller.setLocale('zh-CN')
    const latestEnglish = controller.setLocale('en-US')

    chinese.resolve(ZH_MESSAGES)
    await staleChinese
    expect(controller.t('app.title')).toBe('app.title')
    expect(storage.value('ae.locale')).toBeNull()
    expect(documentElement.lang).toBe('en-US')

    english.resolve(EN_MESSAGES)
    await latestEnglish
    expect(controller.t('app.title')).toBe('Synthetic English')
    expect(controller.locale.value).toBe('en-US')
    expect(storage.value('ae.locale')).toBe('en-US')
  })

  it('does not let a superseded rejection disturb a cached latest locale', async () => {
    const chinese = deferred<Messages>()
    const { controller, documentElement, storage } = createHarness({
      zhLoader: () => chinese.promise,
    })
    await controller.setLocale('en-US')

    const staleChinese = controller.setLocale('zh-CN')
    const latestEnglish = controller.setLocale('en-US')
    await latestEnglish
    chinese.reject(new Error('synthetic stale failure'))
    await expect(staleChinese).rejects.toThrow('synthetic stale failure')

    expect(controller.t('app.title')).toBe('Synthetic English')
    expect(controller.locale.value).toBe('en-US')
    expect(storage.value('ae.locale')).toBe('en-US')
    expect(documentElement.lang).toBe('en-US')
  })

  it('keeps both real dictionaries at the same complete key contract', () => {
    const englishKeys = [
      ...Object.keys(enUS),
      ...Object.keys(relayPlanningMessages['en-US']),
      ...Object.keys(directoryOffboardingMessages['en-US']),
      ...Object.keys(opsMonitoringMessages['en-US']),
      ...Object.keys(ownerAccountsMessages['en-US']),
      ...Object.keys(teamAccountsMessages['en-US']),
      ...Object.keys(onboardingMessages['en-US']),
      ...Object.keys(usageReadMessages['en-US']),
      ...Object.keys(adminReviewMessages['en-US']),
      ...Object.keys(quotaResetMessages['en-US']),
      ...Object.keys(repoSyncMessages['en-US']),
      ...Object.keys(poolUsageMessages['en-US']).map(key => 'poolUsage.' + key),
    ].sort()
    const chineseKeys = [
      ...Object.keys(zhCN),
      ...Object.keys(relayPlanningMessages['zh-CN']),
      ...Object.keys(directoryOffboardingMessages['zh-CN']),
      ...Object.keys(opsMonitoringMessages['zh-CN']),
      ...Object.keys(ownerAccountsMessages['zh-CN']),
      ...Object.keys(teamAccountsMessages['zh-CN']),
      ...Object.keys(onboardingMessages['zh-CN']),
      ...Object.keys(usageReadMessages['zh-CN']),
      ...Object.keys(adminReviewMessages['zh-CN']),
      ...Object.keys(quotaResetMessages['zh-CN']),
      ...Object.keys(repoSyncMessages['zh-CN']),
      ...Object.keys(poolUsageMessages['zh-CN']).map(key => 'poolUsage.' + key),
    ].sort()

    expect(englishKeys).toHaveLength(2306)
    expect(chineseKeys).toHaveLength(2306)
    expect(englishKeys).toContain('onboarding.copyNext')
    expect(englishKeys).toContain('usageRead.retryMembers')
    expect(englishKeys).toContain('usageRead.retryStatsBelow')
    expect(englishKeys).toContain('usageRead.historySnapshot')
    expect(englishKeys).toContain('usageRead.snapshotHint')
    expect(englishKeys).toContain('usageRead.refreshHistory')
    expect(englishKeys).toContain('usageDashboard.statsPending')
    expect(englishKeys).toContain('usageDashboard.poolUpdating')
    expect(englishKeys).toContain('usageDashboard.poolPrevious')
    expect(englishKeys).toContain('usageDashboard.poolDetailsLoading')
    expect(englishKeys).toContain('usageDashboard.poolDetailsFailed')
    expect(englishKeys).toContain('workItems.accessLoadFailed')
    expect(englishKeys).toContain('usageDashboard.recentStats')
    expect(englishKeys).toContain('usageDashboard.allStats')
    expect(englishKeys).toContain('usageDashboard.incompleteStats')
    expect(englishKeys).toContain('adminReview.changed')
    expect(englishKeys).toContain('adminReview.latestFailed')
    expect(englishKeys).toContain('quotaReset.backToGroup')
    expect(englishKeys).toContain('quotaReset.requester')
    expect(englishKeys).toContain('quotaReset.commentBlank')
    expect(englishKeys).toContain('repoDetail.loadFailed')
    expect(englishKeys).toContain('repoDetail.webhookRequiresBinding')
    expect(englishKeys).toContain('repoDetail.webhookUnverified')
    expect(englishKeys).toContain('repoDetail.syncCancelled')
    expect(englishKeys).toContain('repoDetail.syncAbandoned')
    expect(englishKeys).toContain('repoDetail.syncFailureCounts')
    expect(englishKeys).toContain('repoDetail.syncFailuresUnknown')
    expect(englishKeys).toContain('ownerAccounts.reviewedUpdate')
    expect(englishKeys).toContain('relayPlanning.renewalBlockedCount')
    expect(englishKeys).toContain('relayPlanning.renewalSummary')
    expect(englishKeys).toContain('relayPlanning.copyAccountGroups')
    expect(chineseKeys).toContain('relayPlanning.groupReviewChanged')
    expect(englishKeys).toContain('poolUsage.tokenShare')
    expect(chineseKeys).toContain('poolUsage.costShare')
    expect(englishKeys).toContain('relayPlanning.operationUnconfirmed')
    expect(englishKeys).toContain('relayPlanning.newPlanAdditional')
    expect(chineseKeys).toContain('relayPlanning.newPlanAdditional')
    expect(englishKeys).toContain('user.relayCorrelationId')
    expect(chineseKeys).toContain('user.relayCorrelationId')
    expect(englishKeys).toContain('user.ccSwitchStep2')
    expect(englishKeys).toContain('user.manualConfigRestartHint')
    expect(englishKeys).toContain('user.ccSwitchSecretHint')
    expect(englishKeys).toContain('user.manualConfigEnvHint')
    expect(englishKeys).toContain('user.ccSwitchTutorialTitle')
    expect(englishKeys).toContain('auth.profileLoadFailed')
    expect(chineseKeys).toContain('auth.profileLoadFailed')
    expect(enUS['workItems.profileLoadFailed']).toBe('Could not load your profile to confirm which work items you can view.')
    expect(zhCN['workItems.profileLoadFailed']).toBe('加载身份资料失败，暂时无法确认你可查看的待办。')
    expect(englishKeys).toContain('auth.oidcLoginRetry')
    expect(chineseKeys).toContain('auth.oidcLoginRetry')
    expect(chineseKeys).toContain('user.ccSwitchStep2')
    expect(chineseKeys).toContain('user.manualConfigRestartHint')
    expect(chineseKeys).toContain('user.ccSwitchSecretHint')
    expect(chineseKeys).toContain('user.manualConfigEnvHint')
    expect(chineseKeys).toContain('user.ccSwitchTutorialTitle')
    expect(englishKeys).toContain('user.groupPausedTitle')
    expect(chineseKeys).toContain('user.groupPausedTitle')
    expect(englishKeys).toContain('user.groupNotAvailable')
    expect(chineseKeys).toContain('user.groupNotAvailable')
    expect(englishKeys.some((key) => key === 'nav.activity' || key.startsWith('activity.'))).toBe(false)
    expect(englishKeys).toContain('pagination.range')
    expect(englishKeys).toContain('pagination.pageOf')
    expect(englishKeys).toContain('directoryOffboarding.effectNotice')
    expect(englishKeys).toContain('relayPlanning.confirmPlan')
    expect(englishKeys).toContain('relayPlanning.stalePlan')
    expect(englishKeys).toContain('relayPlanning.accountChanges')
    expect(englishKeys).toContain('quotaReset.noEligibleGroups')
    expect(englishKeys).toContain('quotaReset.subscriptionLimitRequired')
    expect(englishKeys).toContain('relayPlanning.addSuggestedGroup')
    expect(englishKeys).toContain('relayPlanning.removeSuggestedGroup')
    expect(englishKeys).toContain('relayPlanning.warningAccountDrift')
    expect(englishKeys).toContain('relayPlanning.candidateDepartmentUnknown')
    expect(englishKeys).toContain('relayPlanning.candidateSectionMembers')
    expect(englishKeys).toContain('relayPlanning.candidateSectionCost')
    expect(englishKeys).toContain('relayPlanning.candidateSectionSelected')
    expect(englishKeys).toContain('relayPlanning.requests30d')
    expect(englishKeys).toContain('relayPlanning.rpmPeak')
    expect(englishKeys).toContain('relayPlanning.rpmPeakHelp')
    expect(englishKeys).toContain('relayPlanning.rpmSum')
    expect(englishKeys).toContain('relayPlanning.rpmSumHelp')
    expect(englishKeys).toContain('opsMonitoring.title')
    expect(englishKeys).toContain('opsMonitoring.failedGroups')
    expect(englishKeys).toContain('opsMonitoring.refreshEgressIp')
    expect(englishKeys).toContain('opsMonitoring.concurrency')
    expect(englishKeys).toContain('opsMonitoring.currentConcurrency')
    expect(englishKeys).toContain('opsMonitoring.setConcurrency')
    expect(englishKeys).toContain('opsMonitoring.save')
    expect(englishKeys).toContain('opsMonitoring.cancel')
    expect(englishKeys).toContain('opsMonitoring.concurrencyInvalid')
    expect(englishKeys).toContain('opsMonitoring.concurrencyUpdated')
    expect(englishKeys).toContain('opsMonitoring.concurrencyChanged')
    expect(englishKeys).toContain('opsMonitoring.concurrencyStale')
    expect(englishKeys).toContain('opsMonitoring.concurrencyUpdateFailed')
    expect(englishKeys).toContain('opsMonitoring.concurrencyFilterLabel')
    expect(englishKeys).toContain('opsMonitoring.concurrencyFilterFailed')
    expect(englishKeys).toContain('opsMonitoring.noGroupsForFilter')
    expect(chineseKeys).toEqual(englishKeys)
  })

  it('awaits locale initialization before mounting the application', async () => {
    const initialization = deferred<void>()
    const mount = vi.fn()
    const app = { use: vi.fn(), mount }
    const createApp = vi.fn(() => app)
    const createPinia = vi.fn(() => ({ synthetic: 'pinia' }))
    const router = {
      isReady: vi.fn(() => Promise.resolve()),
      currentRoute: { value: { path: '/' } },
    }
    const startWebVitalsReportingAfterRouterReady = vi.fn(() => Promise.resolve(true))

    vi.resetModules()
    vi.doMock('@/i18n', () => ({ initializeI18n: () => initialization.promise }))
    vi.doMock('vue', () => ({ createApp }))
    vi.doMock('pinia', () => ({ createPinia }))
    vi.doMock('@/App.vue', () => ({ default: { name: 'SyntheticApp' } }))
    vi.doMock('@/router', () => ({ default: router }))
    vi.doMock('@/telemetry/webVitals', () => ({ startWebVitalsReportingAfterRouterReady }))

    try {
      await import('@/main')

      expect(createApp).not.toHaveBeenCalled()
      expect(mount).not.toHaveBeenCalled()
      expect(startWebVitalsReportingAfterRouterReady).not.toHaveBeenCalled()

      initialization.resolve()
      await initialization.promise
      await Promise.resolve()

      expect(createApp).toHaveBeenCalledTimes(1)
      expect(app.use).toHaveBeenCalledTimes(2)
      expect(mount).toHaveBeenCalledTimes(1)
      expect(mount).toHaveBeenCalledWith('#app')
      await vi.waitFor(() => {
        expect(startWebVitalsReportingAfterRouterReady).toHaveBeenCalledTimes(1)
        expect(startWebVitalsReportingAfterRouterReady).toHaveBeenCalledWith(router)
        expect(mount.mock.invocationCallOrder[0]).toBeLessThan(
          startWebVitalsReportingAfterRouterReady.mock.invocationCallOrder[0],
        )
      })
    } finally {
      vi.doUnmock('@/i18n')
      vi.doUnmock('vue')
      vi.doUnmock('pinia')
      vi.doUnmock('@/App.vue')
      vi.doUnmock('@/router')
      vi.doUnmock('@/telemetry/webVitals')
      vi.resetModules()
    }
  })
})
