import { useI18n } from '@/i18n'
import { adminReviewMessages } from '@/locales/adminReview'
import { createFeatureTranslator } from '@/utils/featureI18n'
import type { AdminSubscriptionManageOperation, AdminSubscriptionManageScope, AdminSubscriptionTarget } from '@/types'

export function useSubscriptionLabels() {
  const { t: baseT, locale } = useI18n()
  const t = createFeatureTranslator(locale, baseT, 'adminReview.', adminReviewMessages)
  function operationName(operation: AdminSubscriptionManageOperation) {
    const keys = {
      add: 'adminUsers.operationAdd', extend: 'adminUsers.operationExtend',
      remove: 'adminUsers.operationRemove', reset_quota: 'adminUsers.operationResetQuota',
    } as const
    return t(keys[operation])
  }
  function scopeName(scope: AdminSubscriptionManageScope) {
    const keys = {
      selected: 'adminUsers.scopeSelected', current_filter: 'adminUsers.scopeCurrentFilter', all_mapped: 'adminUsers.scopeAllMapped',
    } as const
    return t(keys[scope])
  }
  function userCount(count: number) {
    return count === 1 ? t('adminReview.oneUser') : t('adminReview.count', { count })
  }
  return { t, locale, operationName, scopeName, userCount }
}

export function matchesSubscriptionTarget(row: AdminSubscriptionTarget, search: string) {
  const query = search.trim().toLowerCase()
  return !query || [row.username, row.email, row.user_id, row.relay_user_id]
    .some(value => value != null && String(value).toLowerCase().includes(query))
}
