import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import UsagePoolSnapshot from '@/components/user/usage/UsagePoolSnapshot.vue'
import { setLocale } from '@/i18n'
import type { UserUsageGroupPoolUsageItem } from '@/types'

function poolItem(
  groupOps: UserUsageGroupPoolUsageItem['group_ops'],
  extra: Partial<UserUsageGroupPoolUsageItem> = {},
): UserUsageGroupPoolUsageItem {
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
    ...extra,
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

  it("shows the caller's own concurrency alongside the pool", async () => {
    await setLocale('zh-CN')
    const wrapper = mount(UsagePoolSnapshot, {
      props: {
        item: poolItem(null, {
          user_concurrency: { current_in_use: 6, max_capacity: 10, load_percentage: 60, waiting_in_queue: 0 },
        }),
      },
    })

    const row = wrapper.get('[data-testid="usage-pool-user-concurrency-42"]')
    expect(row.text()).toContain('你的并发')
    expect(row.text()).toContain('6 / 10')
    expect(row.text()).toContain('(60%)')
  })

  it('distinguishes a failed user concurrency read from no activity', async () => {
    await setLocale('zh-CN')
    const failed = mount(UsagePoolSnapshot, {
      props: { item: poolItem(null, { user_concurrency_unavailable: true }) },
    })
    expect(failed.get('[data-testid="usage-pool-user-concurrency-42"]').text()).toContain('暂不可用')

    const idle = mount(UsagePoolSnapshot, { props: { item: poolItem(null) } })
    expect(idle.get('[data-testid="usage-pool-user-concurrency-42"]').text()).toContain('当前无并发活动')
  })

  it('omits the health block when the group ops read failed', async () => {
    await setLocale('zh-CN')
    const wrapper = mount(UsagePoolSnapshot, { props: { item: poolItem(null) } })

    expect(wrapper.text()).toContain('#61 owner@example.com')
    expect(wrapper.text()).not.toContain('分组健康分')
  })
})
