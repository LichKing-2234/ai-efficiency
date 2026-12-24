export const quotaResetMessages = {
  'en-US': {
    'quotaReset.adminApprovalNotice': 'This skips the remaining approvals and starts the quota reset immediately.',
  },
  'zh-CN': {
    'quotaReset.adminApprovalNotice': '管理员通过后立即发起重置，无需后续审批。',
  },
} as const

export type QuotaResetMessageKey = keyof typeof quotaResetMessages['en-US']
