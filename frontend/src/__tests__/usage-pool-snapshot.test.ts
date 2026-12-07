import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import UsagePoolSnapshot from '@/components/user/usage/UsagePoolSnapshot.vue'
import { setLocale } from '@/i18n'
import type { UserUsageGroupPoolUsageAccount, UserUsageGroupPoolUsageItem } from '@/types'

function poolItem(accounts: UserUsageGroupPoolUsageAccount[]): UserUsageGroupPoolUsageItem {
  return {
    group_id: '42',
    status: 'ok',
    average_weekly_utilization: 59,
    valid_oauth_accounts: accounts.length,
    total_active_oauth_accounts: accounts.length,
    accounts,
  }
}

describe('UsagePoolSnapshot account health', () => {
  it('renders the current upstream error rate and health for each account', async () => {
    await setLocale('zh-CN')
    const wrapper = mount(UsagePoolSnapshot, {
      props: {
        item: poolItem([
          { id: 61, name: 'owner@example.com', plan_type: 'pro', upstream_error_rate: 0.1234, health: 87.7 },
        ]),
      },
    })

    expect(wrapper.text()).toContain('#61 owner@example.com')
    expect(wrapper.text()).toContain('上游错误率 12.3%')
    expect(wrapper.text()).toContain('健康度 87.7')
  })

  it('shows the no-request state instead of a fabricated zero', async () => {
    await setLocale('zh-CN')
    const wrapper = mount(UsagePoolSnapshot, {
      props: { item: poolItem([{ id: 61, name: 'owner@example.com' }]) },
    })

    expect(wrapper.text()).toContain('近 1 小时暂无请求')
    expect(wrapper.text()).not.toContain('健康度 100.0')
  })

  it('distinguishes an unavailable health read from no requests', async () => {
    await setLocale('zh-CN')
    const wrapper = mount(UsagePoolSnapshot, {
      props: {
        item: poolItem([{ id: 61, name: 'owner@example.com', health_status: 'unavailable' }]),
      },
    })

    expect(wrapper.text()).toContain('近 1 小时数据暂不可用')
    expect(wrapper.text()).not.toContain('近 1 小时暂无请求')
  })
})
