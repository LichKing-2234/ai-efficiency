import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import UsagePoolSnapshot from '@/components/user/usage/UsagePoolSnapshot.vue'
import { setLocale } from '@/i18n'
import type { UserUsageGroupPoolUsageItem } from '@/types'

function poolItem(groupOps: UserUsageGroupPoolUsageItem['group_ops']): UserUsageGroupPoolUsageItem {
  return {
    group_id: '42',
    status: 'ok',
    average_weekly_utilization: 59,
    valid_oauth_accounts: 2,
    total_active_oauth_accounts: 2,
    accounts: [
      {
        id: 61,
        name: 'owner@example.com',
        plan_type: 'pro',
        concurrency: { account_id: 61, current_in_use: 7, max_capacity: 20, load_percentage: 35, waiting_in_queue: 0 },
      },
      { id: 62, name: 'second@example.com' },
    ],
    group_ops: groupOps,
  }
}

describe('UsagePoolSnapshot group health', () => {
  it('shows the Sub2API group health score verbatim', async () => {
    await setLocale('zh-CN')
    const wrapper = mount(UsagePoolSnapshot, {
      props: {
        item: poolItem({ group_id: 42, health_score: 63, upstream_error_rate: 0.0017, ttft_p99_ms: 82077 }),
      },
    })

    const text = wrapper.text()
    expect(text).toContain('分组健康分（近 1 小时）')
    expect(text).toContain('63')
    expect(text).toContain('上游错误率 0.17%')
    expect(text).toContain('TTFT p99 82077 ms')
    // The score is group-scoped, not repeated per account.
    expect(text).not.toContain('健康分 63')
  })

  it('shows each account live concurrency inside the upstream account row', async () => {
    await setLocale('zh-CN')
    const wrapper = mount(UsagePoolSnapshot, {
      props: { item: poolItem({ group_id: 42, health_score: 63 }) },
    })

    const row = wrapper.get('[data-testid="usage-pool-concurrency-61"]')
    expect(row.text()).toContain('当前并发')
    expect(row.text()).toContain('7 / 20')
    expect(row.text()).toContain('(35%)')
    // An account with no upstream activity has no concurrency row.
    expect(wrapper.find('[data-testid="usage-pool-concurrency-62"]').exists()).toBe(false)
  })

  it('omits the health block when the group ops read failed', async () => {
    await setLocale('zh-CN')
    const wrapper = mount(UsagePoolSnapshot, { props: { item: poolItem(null) } })

    expect(wrapper.text()).toContain('#61 owner@example.com')
    expect(wrapper.text()).not.toContain('分组健康分')
  })
})
