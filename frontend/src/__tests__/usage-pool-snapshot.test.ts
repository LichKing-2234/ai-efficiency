import { afterEach, describe, expect, it } from 'vitest'
import { enableAutoUnmount, mount } from '@vue/test-utils'
import UsagePoolSnapshot from '@/components/user/usage/UsagePoolSnapshot.vue'
import { setLocale } from '@/i18n'
import type { UserUsageGroupPoolUsageItem } from '@/types'

enableAutoUnmount(afterEach)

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

describe('UsagePoolSnapshot', () => {
  it.each([
    ['zh-CN', '近 1 小时', '上游错误率 0.17%'],
    ['en-US', 'last hour', 'Upstream error rate 0.17%'],
  ] as const)('keeps the pool details without the group score in %s', async (locale, period, errorRate) => {
    await setLocale(locale)
    const wrapper = mount(UsagePoolSnapshot, {
      attachTo: document.body,
      props: {
        item: {
          ...poolItem({ group_id: 42, health_score: 63, upstream_error_rate: 0.0017, ttft_p99_ms: 82077 }),
          members: ['member@example.org'],
        },
      },
    })

    const button = wrapper.get('button')
    await button.trigger('mouseenter')
    const tooltip = wrapper.get('[role="tooltip"]')
    expect(button.attributes('aria-expanded')).toBe('true')
    expect(tooltip.isVisible()).toBe(true)
    const text = tooltip.text()
    expect(text).not.toMatch(/健康分|health score|63/i)
    expect(text).toContain(period)
    expect(text).toContain(errorRate)
    expect(text).toContain('TTFT p99 82077 ms')
    expect(text).toContain('59.0%')
    expect(text).toContain('#61 owner@example.com')
    expect(text).toContain('7 / 20')
    expect(text).toContain('member@example.org')
    await button.trigger('keydown', { key: 'Escape' })
    expect(button.attributes('aria-expanded')).toBe('false')
    expect(tooltip.isVisible()).toBe(false)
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

  it('distinguishes a failed account read, an idle account, and a partial measurement', async () => {
    await setLocale('zh-CN')
    const item = poolItem(null)
    item.accounts = [
      { id: 61, name: 'Account Alpha', concurrency_unavailable: true },
      { id: 62, name: 'Account Beta' },
      { id: 63, name: 'Account Gamma', concurrency: { max_capacity: 20, waiting_in_queue: 1 } },
    ]
    const wrapper = mount(UsagePoolSnapshot, { props: { item } })
    const [failed, idle, partial] = wrapper.findAll('li')
    expect(failed.text()).toContain('暂不可用')
    expect(idle.text()).toContain('当前无并发活动')
    expect(partial.text()).toContain('— / 20')
    expect(partial.text()).toContain('排队 1')

    await wrapper.setProps({ item: {
      ...item,
      accounts: [{ id: 61, name: 'Account Alpha', concurrency: { current_in_use: 0, max_capacity: 20 } }],
    } })
    expect(wrapper.get('[data-testid="usage-pool-concurrency-61"]').text()).toContain('0 / 20')
    expect(wrapper.text()).not.toContain('暂不可用')
  })

  it('omits group metrics when the group ops read failed', async () => {
    await setLocale('zh-CN')
    const wrapper = mount(UsagePoolSnapshot, { props: { item: poolItem(null) } })

    expect(wrapper.text()).toContain('#61 owner@example.com')
    expect(wrapper.text()).not.toMatch(/健康分|上游错误率|TTFT/)
  })

  it('distinguishes unavailable metrics from measured zeroes', async () => {
    await setLocale('zh-CN')
    const wrapper = mount(UsagePoolSnapshot, { props: { item: poolItem({ group_id: 42, health_score: 63 }) } })
    expect(wrapper.text()).toContain('上游错误率 —')
    expect(wrapper.text()).toContain('TTFT p99 — ms')
    expect(wrapper.text()).not.toContain('63')
    await wrapper.setProps({ item: poolItem({ group_id: 42, upstream_error_rate: 0, ttft_p99_ms: 0 }) })
    expect(wrapper.text()).toContain('上游错误率 0.00%')
    expect(wrapper.text()).toContain('TTFT p99 0 ms')
  })
})
