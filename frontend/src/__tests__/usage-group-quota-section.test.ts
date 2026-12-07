import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import UsageGroupQuotaSection from '@/components/user/usage/UsageGroupQuotaSection.vue'
import { setLocale } from '@/i18n'
import type { UserUsageGroupQuotaState } from '@/types'

function quotaState(overrides: Partial<UserUsageGroupQuotaState['groups'][number]> = {}, status: UserUsageGroupQuotaState['status'] = 'ok'): UserUsageGroupQuotaState {
  return {
    status,
    unit_label: 'USD',
    groups: [{
      group_id: '42',
      group_name: 'Group Alpha',
      platform: 'openai',
      used_amount: 842.94,
      quota_amount: null,
      is_unlimited: true,
      quota_source: 'group_subscription_unlimited',
      reset_at: null,
      range_used_amount: 361.4,
      window_start: '2026-12-04T09:19:04.419931Z',
      ...overrides,
    }],
  }
}

describe('UsageGroupQuotaSection range usage and quota window', () => {
  it('shows the selected range usage and labels the weekly quota window with its start', async () => {
    await setLocale('zh-CN')
    const wrapper = mount(UsageGroupQuotaSection, {
      props: { quotas: quotaState(), window: 'weekly' },
    })

    expect(wrapper.text()).toContain('所选范围用量')
    expect(wrapper.text()).toContain('$361.40')
    expect(wrapper.text()).toContain('本周配额已用')
    expect(wrapper.text()).toContain('$842.94 / ∞')
    const windowStart = new Intl.DateTimeFormat(undefined, {
      month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false,
    }).format(new Date('2026-12-04T09:19:04.419931Z'))
    expect(wrapper.text()).toContain(windowStart)
  })

  it('labels the daily window when the range spans one day', async () => {
    await setLocale('zh-CN')
    const wrapper = mount(UsageGroupQuotaSection, {
      props: { quotas: quotaState(), window: 'daily' },
    })

    expect(wrapper.text()).toContain('今日配额已用')
    expect(wrapper.text()).toContain('$361.40')
  })

  it('marks an unavailable range read without hiding the quota window values', async () => {
    await setLocale('zh-CN')
    const wrapper = mount(UsageGroupQuotaSection, {
      props: { quotas: quotaState({ range_used_amount: null }), window: 'weekly' },
    })

    expect(wrapper.text()).toContain('所选范围用量暂不可用')
    expect(wrapper.text()).toContain('本周配额已用')
    expect(wrapper.text()).toContain('$842.94 / ∞')
  })
})
