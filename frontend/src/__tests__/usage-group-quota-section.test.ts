import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import UsageGroupQuotaSection from '@/components/user/usage/UsageGroupQuotaSection.vue'
import { setLocale } from '@/i18n'
import type { UserUsageGroupPoolUsageState, UserUsageGroupQuotaState } from '@/types'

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

  it("shows the caller's own concurrency in the section header", async () => {
    await setLocale('zh-CN')
    const poolUsage: UserUsageGroupPoolUsageState = {
      status: 'ok',
      groups: [{
        group_id: '42',
        status: 'ok',
        average_weekly_utilization: 59,
        valid_oauth_accounts: 1,
        total_active_oauth_accounts: 1,
      }],
      user_concurrency: { current_in_use: 6, max_capacity: 10, load_percentage: 60, waiting_in_queue: 0 },
    }
    const wrapper = mount(UsageGroupQuotaSection, {
      props: { quotas: quotaState(), poolUsage },
    })

    const chip = wrapper.get('[data-testid="usage-user-concurrency"]')
    expect(chip.text()).toContain('你的并发')
    expect(chip.text()).toContain('6 / 10')
    expect(chip.text()).toContain('(60%)')
  })

  it('shows an independent caller measurement when there are no quota rows', async () => {
    const poolUsage = { status: 'empty', groups: [], user_concurrency: { current_in_use: 0, max_capacity: 20 } }
    const wrapper = mount(UsageGroupQuotaSection, {
      props: { quotas: { status: 'empty', groups: [] }, poolUsage },
    })
    expect(wrapper.get('[data-testid="usage-user-concurrency"]').text()).toContain('0 / 20')
    expect(wrapper.find('[data-testid="quota-window-used"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="open-quota-reset-request"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('reusable API keys')
    await wrapper.setProps({ memberRoute: true })
    expect(wrapper.text()).toBe('')
    await wrapper.setProps({ memberRoute: false, poolUsage: { status: 'empty', groups: [] } })
    expect(wrapper.text()).toBe('')
    await wrapper.setProps({ poolUsage: { ...poolUsage, user_concurrency_unavailable: true } })
    expect(wrapper.text()).toBe('')
    wrapper.unmount()
  })

  it('distinguishes a failed concurrency read from no activity', async () => {
    await setLocale('zh-CN')
    const failed = mount(UsageGroupQuotaSection, {
      props: {
        quotas: quotaState(),
        poolUsage: { status: 'ok', groups: [], user_concurrency_unavailable: true },
      },
    })
    expect(failed.get('[data-testid="usage-user-concurrency"]').text()).toContain('暂不可用')

    const idle = mount(UsageGroupQuotaSection, {
      props: { quotas: quotaState(), poolUsage: { status: 'ok', groups: [] } },
    })
    expect(idle.get('[data-testid="usage-user-concurrency"]').text()).toContain('当前无并发活动')
  })

  it('distinguishes missing counts and limits from explicit zeroes', async () => {
    await setLocale('zh-CN')
    const poolUsage: UserUsageGroupPoolUsageState = { status: 'ok', groups: [] }
    const wrapper = mount(UsageGroupQuotaSection, { props: {
      quotas: quotaState(), poolUsage: { ...poolUsage, user_concurrency: { max_capacity: 10 } },
    } })
    const chip = wrapper.get('[data-testid="usage-user-concurrency"]')
    expect(chip.text()).toContain('— / 10')
    expect(chip.text()).not.toContain('0%')

    await wrapper.setProps({ poolUsage: { ...poolUsage, user_concurrency: { current_in_use: 0 } } })
    expect(chip.text()).toContain('0 / —')
    await wrapper.setProps({ poolUsage: { ...poolUsage, user_concurrency: { current_in_use: 0, max_capacity: 0 } } })
    expect(chip.text()).toContain('0 / 0')
    wrapper.unmount()
  })
})
