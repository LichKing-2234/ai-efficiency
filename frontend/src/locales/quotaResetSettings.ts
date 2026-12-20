export const quotaResetSettingsMessages = {
  'en-US': {
    'quotaResetSettings.sourceUnavailable': 'Cannot verify the directory source.',
    'quotaResetSettings.sourceChanged': 'Directory source changed. Review the reloaded approvers.',
    'quotaResetSettings.candidatesFailed': 'Failed to load approvers. Select the department again.',
  },
  'zh-CN': {
    'quotaResetSettings.sourceUnavailable': '无法确认当前组织来源。',
    'quotaResetSettings.sourceChanged': '组织来源已变更，请核对重新加载的审批代表配置。',
    'quotaResetSettings.candidatesFailed': '审批人加载失败，请重新选择部门。',
  },
} as const

export type QuotaResetSettingsMessageKey = keyof typeof quotaResetSettingsMessages['en-US']
