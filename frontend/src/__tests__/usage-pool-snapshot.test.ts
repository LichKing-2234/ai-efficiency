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
      { id: 61, name: 'owner@example.com', plan_type: 'pro' },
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

  it('omits the health block when the group ops read failed', async () => {
    await setLocale('zh-CN')
    const wrapper = mount(UsagePoolSnapshot, { props: { item: poolItem(null) } })

    expect(wrapper.text()).toContain('#61 owner@example.com')
    expect(wrapper.text()).not.toContain('分组健康分')
  })
})
