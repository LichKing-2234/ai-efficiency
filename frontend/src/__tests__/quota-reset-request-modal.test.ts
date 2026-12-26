import { afterEach, describe, expect, it } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { ElDialog } from 'element-plus'
import QuotaResetRequestModal from '@/components/quota-reset/QuotaResetRequestModal.vue'
import { setLocale } from '@/i18n'
import type { QuotaResetOptionGroup } from '@/types'
import { cleanupTeleportedContent, withTeleportedContent } from './helpers/teleport'

const groups: QuotaResetOptionGroup[] = [
  {
    group_id: '42',
    group_name: 'Group Alpha',
    platform: 'openai',
    daily_usage_usd: 10,
    weekly_usage_usd: 20,
    monthly_usage_usd: 30,
    daily_limit_usd: 100,
  },
  {
    group_id: '43',
    group_name: 'Group Beta',
    platform: 'anthropic',
    daily_usage_usd: 40,
    weekly_usage_usd: 50,
    monthly_usage_usd: 60,
    weekly_limit_usd: 200,
  },
]

async function mountModal(
  locale: 'en-US' | 'zh-CN' = 'en-US',
  modalGroups = groups,
) {
  await setLocale(locale)
  const wrapper = withTeleportedContent(mount(QuotaResetRequestModal, {
    props: { open: true, groups: modalGroups, submitting: false },
  }))
  await flushPromises()
  return wrapper
}

function selectInput(wrapper: Awaited<ReturnType<typeof mountModal>>) {
  return wrapper.get('[data-testid="quota-reset-group-select"] input[role="combobox"]')
}

async function selectGroup(wrapper: Awaited<ReturnType<typeof mountModal>>, groupID: string) {
  await wrapper.get('[data-testid="quota-reset-group-select"]').trigger('click')
  await flushPromises()
  await wrapper.get(`[data-testid="quota-reset-group-option-${groupID}"]`).trigger('click')
  await flushPromises()
}

afterEach(() => {
  cleanupTeleportedContent()
})

describe('QuotaResetRequestModal', () => {
  it('starts empty and highlights access-group selection as the required first action', async () => {
    const wrapper = await mountModal()
    const dialog = wrapper.findComponent(ElDialog)
    expect(dialog.props('appendToBody')).toBe(true)
    expect(dialog.props('alignCenter')).toBe(true)

    const field = wrapper.get('[data-testid="quota-reset-group-field"]')
    expect(field.classes()).toEqual(expect.arrayContaining(['border-cyan-200', 'ring-1', 'ring-cyan-200']))
    expect(selectInput(wrapper).attributes('aria-label')).toBe('Access group')
    expect(wrapper.get('[data-testid="quota-reset-group-select"]').text()).toContain('Select an access group')
    expect(wrapper.find('[data-testid="quota-reset-current-usage"]').exists()).toBe(false)

    await wrapper.get('button[data-testid="quota-reset-submit"]').trigger('click')
    expect(wrapper.text()).toContain('Access group is required')
    expect(wrapper.emitted('submit')).toBeUndefined()
  })

  it('assigns a prefilled reason to the first limited group and keeps later drafts separate', async () => {
    const wrapper = await mountModal()
    const draft = '  More quota for an integration build  '
    await wrapper.get('textarea').setValue(draft)
    await wrapper.get('[data-testid="quota-reset-submit"]').trigger('click')
    expect(wrapper.text()).toContain('Access group is required')

    await selectGroup(wrapper, '42')
    expect(wrapper.text()).not.toContain('Access group is required')
    expect(wrapper.get('textarea').element.value).toBe(draft)
    await selectGroup(wrapper, '43')
    expect(wrapper.get('textarea').element.value).toBe('')
    await wrapper.get('textarea').setValue('  Beta only  ')
    await wrapper.get('[data-testid="quota-reset-return-42"]').trigger('click')
    expect(wrapper.get('textarea').element.value).toBe(draft)
    expect(wrapper.get('[data-testid="quota-reset-submit"]').text()).toContain('Group Alpha')
    await selectGroup(wrapper, '43')
    expect(wrapper.get('textarea').element.value).toBe('  Beta only  ')
    expect(wrapper.get('[data-testid="quota-reset-submit"]').text()).toContain('Group Beta')
    await wrapper.get('[data-testid="quota-reset-submit"]').trigger('click')
    expect(wrapper.emitted('submit')).toEqual([[{ group_id: '43', reason: 'Beta only' }]])
  })

  it('discards a prefilled draft when the first choice is an unlimited group', async () => {
    const wrapper = await mountModal('en-US', [groups[0], { ...groups[1], weekly_limit_usd: null }])
    await wrapper.get('textarea').setValue('Draft before selecting a group')
    await selectGroup(wrapper, '43')
    expect(wrapper.find('textarea').exists()).toBe(false)
    await selectGroup(wrapper, '42')
    expect(wrapper.get('textarea').element.value).toBe('')
  })

  it('compares limits before selection and shows remaining amounts without blocking a request', async () => {
    const wrapper = await mountModal()
    await wrapper.get('[data-testid="quota-reset-group-select"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="quota-reset-group-option-42"]').text()).toContain('Daily $10.00 / $100.00')
    const option = wrapper.get('[data-testid="quota-reset-group-option-43"]')
    expect(option.text()).toContain('Weekly $50.00 / $200.00')
    await option.trigger('click')
    await flushPromises()

    expect(selectInput(wrapper).attributes('aria-expanded')).toBe('false')
    const current = wrapper.get('[data-testid="quota-reset-current-usage"]').text()
    expect(current).toContain('$50.00 / $200.00')
    expect(current).toContain('$150.00')
    expect(current).toContain('$40.00 / Unlimited')
    expect(current).toContain('$60.00 / Unlimited')
    expect(wrapper.get('[data-testid="quota-reset-sufficient"]').text()).toContain('enough quota')
    await wrapper.get('textarea').setValue('Need reset for a build investigation')
    await wrapper.get('button[data-testid="quota-reset-submit"]').trigger('click')
    expect(wrapper.emitted('submit')?.[0]).toEqual([{ group_id: '43', reason: 'Need reset for a build investigation' }])
  })

  it('checks every limited window and stops suggesting sufficient quota at 80%', async () => {
    const wrapper = await mountModal('zh-CN', [
      groups[0],
      { ...groups[1], daily_limit_usd: 50, monthly_limit_usd: 200 },
      { ...groups[1], group_id: '44', monthly_limit_usd: 30 },
    ])
    await selectGroup(wrapper, '42')
    expect(wrapper.get('[data-testid="quota-reset-sufficient"]').text()).toContain('额度充足')
    await selectGroup(wrapper, '43')
    expect(wrapper.find('[data-testid="quota-reset-sufficient"]').exists()).toBe(false)
    await selectGroup(wrapper, '44')
    expect(wrapper.find('[data-testid="quota-reset-sufficient"]').exists()).toBe(false)
    const current = wrapper.get('[data-testid="quota-reset-current-usage"]').text()
    expect(current).toContain('$60.00 / $30.00')
    expect(current).toContain('已用尽')
  })

  it('distinguishes a fractional 80% boundary from a balance just below it', async () => {
    const wrapper = await mountModal('zh-CN', [
      { ...groups[0], daily_limit_usd: 12, daily_usage_usd: 9.6 },
      { ...groups[0], group_id: '43', daily_limit_usd: 12, daily_usage_usd: 9.59 },
    ])
    await selectGroup(wrapper, '42')
    expect(wrapper.find('[data-testid="quota-reset-sufficient"]').exists()).toBe(false)
    await selectGroup(wrapper, '43')
    expect(wrapper.find('[data-testid="quota-reset-sufficient"]').exists()).toBe(true)
  })

  it('does not infer sufficient quota or a remaining balance when usage is unknown', async () => {
    const wrapper = await mountModal('en-US', [
      { ...groups[0], daily_usage_usd: null },
    ])
    await selectGroup(wrapper, '42')
    expect(wrapper.find('[data-testid="quota-reset-sufficient"]').exists()).toBe(false)
    const daily = wrapper.get('[data-testid="quota-reset-current-usage"] tbody tr:first-child')
    expect(daily.text()).toContain('— / $100.00')
    expect(daily.findAll('td')[1]?.text()).toBe('—')
    expect(wrapper.find('textarea').exists()).toBe(true)
  })

  it('clears group, reason, validation, and usage whenever the modal reopens', async () => {
    const wrapper = await mountModal()
    await selectGroup(wrapper, '42')
    await wrapper.get('textarea').setValue('Temporary reason')
    await wrapper.get('textarea').setValue('')
    await wrapper.get('button[data-testid="quota-reset-submit"]').trigger('click')
    expect(wrapper.text()).toContain('Reason is required')

    await wrapper.setProps({ open: false })
    await wrapper.setProps({ open: true })
    await flushPromises()

    expect(selectInput(wrapper).element).toHaveProperty('value', '')
    expect(wrapper.get('textarea').element).toHaveProperty('value', '')
    expect(wrapper.text()).not.toContain('Reason is required')
    expect(wrapper.find('[data-testid="quota-reset-current-usage"]').exists()).toBe(false)
  })

  it('uses access-group terminology consistently in Chinese', async () => {
    const wrapper = await mountModal('zh-CN')
    expect(wrapper.text()).toContain('接入组')
    expect(wrapper.text()).not.toContain('订阅组')
  })

  it('shows unlimited groups and never submits one even if a reason was already typed', async () => {
    const wrapper = await mountModal('en-US', [
      groups[0],
      {
        ...groups[1],
        daily_limit_usd: null,
        weekly_limit_usd: 0,
        monthly_limit_usd: -1,
      },
    ])

    await selectGroup(wrapper, '42')
    await wrapper.get('textarea').setValue('Only for the first group')
    await wrapper.get('[data-testid="quota-reset-group-select"]').trigger('click')
    await flushPromises()

    const unlimited = wrapper.get('[data-testid="quota-reset-group-option-43"]')
    expect(unlimited.text()).toContain('Unlimited')
    await unlimited.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('No group quota to reset')
    expect(wrapper.find('textarea').exists()).toBe(false)
    expect(wrapper.find('[data-testid="quota-reset-sufficient"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="quota-reset-submit"]').attributes('disabled')).toBeDefined()
    await wrapper.get('[data-testid="quota-reset-submit"]').trigger('click')
    expect(wrapper.emitted('submit')).toBeUndefined()
    await selectGroup(wrapper, '42')
    expect(wrapper.get('textarea').element.value).toBe('Only for the first group')
    await wrapper.setProps({ open: false })
    await wrapper.setProps({ open: true })
    await selectGroup(wrapper, '42')
    expect(wrapper.get('textarea').element.value).toBe('')
  })

  it('distinguishes an empty subscription list from a list of unlimited groups', async () => {
    const wrapper = await mountModal('en-US', [])
    expect(wrapper.text()).toContain('No quota-limited access groups are available for reset.')
    expect(wrapper.get('[data-testid="quota-reset-submit"]').attributes('disabled')).toBeDefined()
    await wrapper.get('[data-testid="quota-reset-submit"]').trigger('click')
    expect(wrapper.emitted('submit')).toBeUndefined()
  })

  it('identifies the owner and directs only the owner to My Accounts for a subscription reset', async () => {
    const wrapper = await mountModal('zh-CN', [{
      ...groups[0], daily_limit_usd: null,
      owner_reset: { enabled: true, owners: [{ name: 'alice', self: true, credits: 'available' }] },
    }, {
      ...groups[0], group_id: '43', daily_limit_usd: null,
      owner_reset: { enabled: true, owners: [{ name: 'bob', self: false, credits: 'available' }] },
    }])
    await selectGroup(wrapper, '42')
    expect(wrapper.text()).toContain('号主')
    expect(wrapper.text()).toContain('alice（本人）')
    expect(wrapper.get('a[href="/usage/accounts"]').text()).toContain('我的账号')
    expect(wrapper.get('[data-testid="quota-reset-submit"]').attributes('disabled')).toBeDefined()
    await selectGroup(wrapper, '43')
    const guide = wrapper.get('[data-testid="quota-reset-owner-guide"]')
    expect(guide.text()).toContain('bob')
    expect(guide.text()).toContain('联系号主')
    expect(guide.text()).toContain('/usage/accounts')
    expect(guide.find('a').exists()).toBe(false)
    expect(wrapper.emitted('submit')).toBeUndefined()
  })

  it('directs a holder without credits to the other owner with credits', async () => {
    const wrapper = await mountModal('zh-CN', [{
      ...groups[0], daily_limit_usd: null,
      owner_reset: { enabled: true, owners: [
        { name: 'alice', self: true, credits: 'none' },
        { name: 'bob', self: false, credits: 'available' },
      ] },
    }])
    await selectGroup(wrapper, '42')
    const guide = wrapper.get('[data-testid="quota-reset-owner-guide"]')
    expect(guide.text()).toContain('alice（本人）')
    expect(guide.text()).toContain('bob')
    expect(guide.text()).toContain('联系号主')
    expect(guide.find('a').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('选择接入组，查看')
  })

  it.each([
    [{ enabled: true, owners: [] }, '未找到有效号主'],
    [{ enabled: false, unavailable: true, owners: null }, '暂时无法确认号主'],
  ] as const)('offers no action for an unresolved owner (%s)', async (guide, hint) => {
    const wrapper = await mountModal('zh-CN', [{
      ...groups[0], daily_limit_usd: null,
      owner_reset: { ...guide, owners: guide.owners ? [] : null },
    }])
    await selectGroup(wrapper, '42')
    expect(wrapper.text()).toContain(hint)
    expect(wrapper.find('a[href="/usage/accounts"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="quota-reset-submit"]').attributes('disabled')).toBeDefined()
  })

  it.each([
    ['none', true, '暂无可用充值券', false],
    ['unknown', true, '充值券状态未知', true],
    ['available', false, '自助重置未开启', false],
  ] as const)('handles %s reset credits when enabled is %s', async (credits, enabled, hint, showLink) => {
    const wrapper = await mountModal('zh-CN', [{
      ...groups[0], daily_limit_usd: 0,
      owner_reset: { enabled, owners: [{ name: 'alice', self: true, credits }] },
    }])
    await selectGroup(wrapper, '42')
    expect(wrapper.text()).toContain(hint)
    expect(wrapper.find('a[href="/usage/accounts"]').exists()).toBe(showLink)
    expect(wrapper.get('[data-testid="quota-reset-submit"]').attributes('disabled')).toBeDefined()
    expect(wrapper.emitted('submit')).toBeUndefined()
  })
})
