import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import * as relayPlanning from '@/api/relayPlanning'
import RelayTreeWorkbench from '@/components/admin/relay-planning/RelayTreeWorkbench.vue'
import RelayPlanDiffDialog from '@/components/admin/relay-planning/RelayPlanDiffDialog.vue'

const providers = [{
  id: 7,
  name: 'relay',
  display_name: 'Relay',
  groups: [
    { group_id: '101', group_name: '基础资源-01', platform: 'openai' },
    { group_id: '102', group_name: '基础资源-02', platform: 'openai' },
  ],
}]

const accounts = [
  { id: 11, name: 'Account-A', platform: 'openai', type: 'Plus', status: 'active', schedulable: true, priority: 1 },
  { id: 12, name: 'Account-B', platform: 'openai', type: 'Team', status: 'active', schedulable: false, priority: 1 },
]

const mapping = {
  id: 9,
  provider_id: 7,
  department_id: 'dept-alpha',
  department_name: '基础资源',
  platform: 'openai',
  template_group_id: 42,
  template_group_name: 'Template Alpha',
  source_group_id: 42,
  source_group_name: 'Old Group',
  group_ids: [101],
  status: 'active',
  weekly_cost_target: 500,
  member_assignments: { '1': 101, '2': 101 },
  member_sources: {},
  account_management_initialized: true,
  desired_accounts: {},
  account_pools: [{ target_group_id: 101, current: accounts, desired: [] }],
  alignment: 'aligned' as const,
  updated_at: '2026-12-16T00:00:00Z',
}

const plan = {
  provider_id: 7,
  department_id: 'dept-alpha',
  department_name: '基础资源',
  platform: 'openai',
  template_group_id: 42,
  template_group_name: 'Template Alpha',
  source_group_id: 42,
  source_group_name: 'Old Group',
  weekly_cost_target: 500,
  recommended_group_count: 1,
  group_count: 1,
  candidates: [
    { user_id: 1, relay_user_id: 101, username: '张三', email: 'zhang@example.com', range_cost: 9.8, week_cost: 2.5, range_tokens: 10, range_requests: 20, peak_hour_requests: 3, rpm_peak: 4, usage_known: true, global_token_rank: 10, migratable_key_count: 1, source_member: true, can_add: true, selected: true, eligible: true, can_retain: false, disposition: 'migration' as const },
    { user_id: 2, relay_user_id: 102, username: '李四', email: 'li@example.com', range_cost: 7.2, range_tokens: 8, range_requests: 16, peak_hour_requests: 2, rpm_peak: 3, usage_known: true, global_token_rank: 12, migratable_key_count: 1, source_member: true, can_add: true, selected: true, eligible: true, can_retain: false, disposition: 'migration' as const },
    { user_id: 3, relay_user_id: 103, username: '王五', email: 'wang@example.com', range_cost: 4.2, range_tokens: 5, range_requests: 9, peak_hour_requests: 1, rpm_peak: 2, usage_known: true, global_token_rank: 20, migratable_key_count: 0, source_member: false, can_add: true, selected: false, eligible: true, can_retain: false, disposition: 'available' as const },
  ],
  assignments: [{
    index: 0,
    total_cost: 17,
    peak_rpm_sum: 0,
    user_ids: [1, 2],
    target_group_id: 101,
    target_group_name: '基础资源-01',
    desired_accounts: [],
    accounts,
  }],
  unmanaged_members: [{ relay_user_id: 201, username: '陈十三', email: 'chen@example.com', target_group_ids: [101], range_cost: 4 }],
  target_summaries: [],
  relationship_fingerprint: 'v2:test',
  accounts_reviewed: true,
  template_accounts: accounts,
  generated_at: '2026-12-16T00:00:00Z',
}

describe('RelayTreeWorkbench', () => {
  it('resolves an unlabeled member through read-only search and never inserts people missing from the tree', async () => {
    const search = vi.spyOn(relayPlanning, 'searchRelayPlanningUsers').mockResolvedValue({
      data: { data: { items: [
        { user_id: 7, username: '林七', email: 'seven@example.com', selectable: false },
        { user_id: 8, username: '林八', email: 'eight@example.com', selectable: true },
      ] } },
    } as Awaited<ReturnType<typeof relayPlanning.searchRelayPlanningUsers>>)
    vi.useFakeTimers()
    const wrapper = mount(RelayTreeWorkbench, {
      props: {
        providers, mappings: [{ ...mapping, member_assignments: { '7': 101 } }], plan: null, activeMappingId: null,
        selectedUserIds: new Set<number>(), removedUserIds: new Set<number>(), removalSources: {},
        selectedUnmanagedRelayIds: new Set<number>(), reviewLocked: false, loading: false,
      },
    })
    try {
      const field = wrapper.get('[role="combobox"]')
      await field.setValue('林')
      await vi.advanceTimersByTimeAsync(350)
      expect(search).toHaveBeenCalledWith(expect.objectContaining({ q: '林', provider_id: 7, platform: 'openai' }))
      expect(wrapper.findAll('[role="option"]')).toHaveLength(1)
      await field.trigger('keydown', { key: 'Enter' })
      expect(wrapper.get('[data-search-hit="true"]').text()).toContain('林七')
      expect(wrapper.emitted('select-mapping')).toBeUndefined()
    } finally {
      wrapper.unmount()
      vi.useRealTimers()
      search.mockRestore()
    }
  })

  it('ignores a late name lookup when the operator has selected a different member', async () => {
    type Lookup = Awaited<ReturnType<typeof relayPlanning.searchRelayPlanningUsers>>
    let resolve!: (value: Lookup) => void
    const search = vi.spyOn(relayPlanning, 'searchRelayPlanningUsers').mockReturnValue(new Promise<Lookup>(done => { resolve = done }))
    vi.useFakeTimers()
    const wrapper = mount(RelayTreeWorkbench, {
      props: {
        providers, mappings: [{ ...mapping, member_labels: { '1': { username: '张三' } } }], plan: null, activeMappingId: null,
        selectedUserIds: new Set<number>(), removedUserIds: new Set<number>(), removalSources: {},
        selectedUnmanagedRelayIds: new Set<number>(), reviewLocked: false, loading: false,
      },
    })
    try {
      const field = wrapper.get('[role="combobox"]')
      await field.setValue('赵')
      await vi.advanceTimersByTimeAsync(350)
      expect(search).toHaveBeenCalledTimes(1)
      await field.setValue('#1')
      await field.trigger('keydown', { key: 'Enter' })
      resolve({ data: { data: { items: [{ user_id: 2, username: '赵六', email: 'zhao@example.com', selectable: true }] } } } as Lookup)
      await vi.advanceTimersByTimeAsync(350)
      expect(search).toHaveBeenCalledTimes(1)
      expect(wrapper.find('[role="listbox"]').exists()).toBe(false)
      expect(wrapper.get('[data-search-hit]').text()).toContain('张三')
      expect(wrapper.text()).not.toContain('赵六')
    } finally {
      wrapper.unmount()
      vi.useRealTimers()
      search.mockRestore()
    }
  })

  it('searches the current draft destinations of a pending move or copy without loading the plans', async () => {
    const lookup = vi.spyOn(relayPlanning, 'searchRelayPlanningUsers')
    const move = {
      id: 'move-1', mode: 'move' as const, userID: 1, userName: '张三',
      sourceMappingID: 9, sourceMappingName: '基础资源', sourceGroupIndex: 0, sourceGroupName: '基础资源-01',
      targetMappingID: 10, targetMappingName: '目标部门', targetGroupIndex: 0, targetGroupID: 102, targetGroupName: '目标-01',
    }
    const wrapper = mount(RelayTreeWorkbench, {
      props: {
        providers, mappings: [mapping, { ...mapping, id: 10, group_ids: [102], member_assignments: {} }],
        plan, activeMappingId: 9, pendingTransfers: [move],
        selectedUserIds: new Set<number>([1, 2]), removedUserIds: new Set<number>(), removalSources: {},
        selectedUnmanagedRelayIds: new Set<number>(), reviewLocked: false, loading: false,
      },
    })
    try {
      const field = wrapper.get('[role="combobox"]')
      expect(wrapper.vm.countsFor(9)?.members).toBe(1)
      expect(wrapper.vm.countsFor(10)?.members).toBe(1)
      expect(wrapper.get('[data-testid="tree-group-9-0"]').text()).not.toContain('30天 $')
      await field.setValue('ZHANG@')
      expect(wrapper.get('[role="option"]').text()).toContain('1 处')
      await field.trigger('keydown', { key: 'Enter' })
      expect(wrapper.get('[data-search-hit]').attributes('data-tree-member')).toBe('10:0:1')
      await wrapper.setProps({ pendingTransfers: [{ ...move, mode: 'copy' }] })
      expect(wrapper.vm.countsFor(9)?.members).toBe(2)
      expect(wrapper.vm.countsFor(10)?.members).toBe(1)
      await field.setValue('张')
      expect(wrapper.get('[role="option"]').text()).toContain('2 处')
      await field.trigger('keydown', { key: 'Enter' })
      expect(wrapper.findAll('[data-search-hit]')).toHaveLength(2)
      expect(wrapper.emitted('select-mapping')).toBeUndefined()
      expect(lookup).not.toHaveBeenCalled()
    } finally {
      wrapper.unmount()
      lookup.mockRestore()
    }
  })

  it('locates all occurrences of one member without confusing names or replacing a dirty plan', async () => {
    const scroll = vi.fn()
    const original = HTMLElement.prototype.scrollIntoView
    HTMLElement.prototype.scrollIntoView = scroll
    const wrapper = mount(RelayTreeWorkbench, {
      props: {
        providers, activeMappingId: 9, plan, activeDraftDirty: true,
        mappings: [
          mapping,
          { ...mapping, id: 10, group_ids: [102], member_assignments: { '1': 102, '4': 102 },
            member_labels: { '4': { username: '张三', email: 'other@example.com' } } },
        ],
        selectedUserIds: new Set<number>([1, 2]), removedUserIds: new Set<number>(), removalSources: {},
        selectedUnmanagedRelayIds: new Set<number>(), reviewLocked: false, loading: false,
      },
    })
    try {
      await wrapper.get('[data-testid="tree-group-toggle-9-0"]').trigger('click')
      expect(wrapper.find('[data-testid="tree-member-1"]').exists()).toBe(false)
      await wrapper.get('[role="combobox"]').setValue('张三')
      expect(wrapper.findAll('[role="option"]')).toHaveLength(2)
      await wrapper.get('[data-testid="tree-search-option-1"]').trigger('click')
      await flushPromises()
      const hits = wrapper.findAll('[data-search-hit="true"]')
      expect(hits.map(row => row.attributes('data-testid'))).toEqual(['tree-member-1', 'tree-member-1'])
      expect(scroll.mock.contexts[0]).toBe(hits[0].element)
      await wrapper.get('[data-testid="tree-search-location-10:0"]').trigger('click')
      await flushPromises()
      expect(scroll.mock.contexts[1]).toBe(hits[1].element)
      expect(wrapper.emitted('select-mapping')).toBeUndefined()
      expect(wrapper.emitted('focus-mapping')).toBeUndefined()
      await wrapper.get('[data-testid="tree-search-clear"]').trigger('click')
      expect(wrapper.find('[data-search-hit]').exists()).toBe(false)
      expect(wrapper.findAll('[data-testid="tree-member-1"]')).toHaveLength(2)
    } finally {
      wrapper.unmount()
      HTMLElement.prototype.scrollIntoView = original
    }
  })

  it('keeps the drag switch above the scrolling tree and search in the sidebar', async () => {
    const tools = document.createElement('aside')
    tools.id = 'relay-tree-tools'
    document.body.append(tools)
    const wrapper = mount(RelayTreeWorkbench, {
      props: {
        providers, mappings: [mapping], activeMappingId: 9, plan, canUndo: true,
        selectedUserIds: new Set<number>([1, 2]), removedUserIds: new Set<number>(), removalSources: {},
        selectedUnmanagedRelayIds: new Set<number>(), reviewLocked: false, loading: false,
      },
    })
    try {
      await flushPromises()
      expect(tools.querySelector('[data-testid="tree-member-search"]')).not.toBeNull()
      expect(tools.querySelector('[data-testid="tree-drag-mode"]')).toBeNull()
      expect(tools.textContent).toContain('未分配')
      const bar = wrapper.get('[data-testid="tree-drag-toolbar"]')
      expect(bar.classes()).toContain('sticky')
      expect(bar.get('[data-testid="tree-drag-mode"]').text()).toContain('移动复制')
      await bar.get('[data-testid="tree-undo"]').trigger('click')
      expect(wrapper.emitted('undo')).toHaveLength(1)
      expect(wrapper.find('[data-testid="tree-member-1"]').exists()).toBe(true)
      expect(wrapper.find('.overflow-y-auto').exists()).toBe(false)
      expect(wrapper.classes()).not.toContain('border')
    } finally {
      wrapper.unmount()
      tools.remove()
    }
  })

  it('animates a pending drop until the unopened plan is ready', async () => {
    const wrapper = mount(RelayTreeWorkbench, {
      props: {
        providers, mappings: [{ ...mapping, group_ids: [101, 102] }], activeMappingId: null, plan: null,
        selectedUserIds: new Set<number>(), removedUserIds: new Set<number>(), removalSources: {},
        selectedUnmanagedRelayIds: new Set<number>(), reviewLocked: false, loading: false,
      },
    })
    await wrapper.get('[data-testid="tree-group-toggle-9-0"]').trigger('click')
    await wrapper.get('[data-testid="tree-member-1"]').trigger('dragstart', { dataTransfer: { setData: () => {} } })
    const target = wrapper.get('[data-testid="tree-group-9-1"]')
    await target.trigger('dragenter')
    await wrapper.setProps({ mappingLoadStates: { 9: { status: 'loading' } } })
    expect(target.get('[role="status"]').text()).toContain('正在加载方案')
    expect(target.find('.animate-spin').exists()).toBe(true)
    await wrapper.setProps({ mappingLoadStates: { 9: { status: 'ready' } } })
    expect(target.text()).toContain('移动至该组')
    expect(target.find('.animate-spin').exists()).toBe(false)
    wrapper.unmount()
  })

  it('shows the Relay bindings as one plan Account count across a delayed selection', async () => {
    const current = Array.from({ length: 13 }, (_, i) => ({ ...accounts[0], id: 11 + i, name: 'Account-' + (11 + i) }))
    const desired = [{ account_id: 11, priority: 1 }]
    const saved = {
      ...mapping,
      desired_accounts: { '101': desired },
      account_pools: [{ target_group_id: 101, current, desired }],
    }
    const wrapper = mount(RelayTreeWorkbench, {
      props: {
        mappings: [saved], providers, plan: null, activeMappingId: null,
        selectedUserIds: new Set<number>([1, 2]), removedUserIds: new Set<number>(), removalSources: {},
        selectedUnmanagedRelayIds: new Set<number>(), reviewLocked: false, loading: false,
      },
    })
    const header = () => wrapper.get('[data-testid="tree-group-head-9-0"]')
    await header().trigger('click')
    await wrapper.setProps({ planLoading: true })
    expect(header().text()).toContain('加载中')
    expect(header().text()).toContain('2 人')
    // A stale saved pool never shows: the plan Accounts are the Relay bindings.
    expect(header().text()).toContain('方案账号 13')
    expect(header().text()).not.toContain('Relay 关联')
    expect(wrapper.get('[data-testid="tree-group-plan-accounts-9-0"]').attributes('title')).toContain('Relay 当前绑定')
    expect(wrapper.get('[data-testid="tree-group-9-0"]').text()).toContain('方案账号明细加载中')
    expect(wrapper.find('[data-testid="tree-account-12"]').exists()).toBe(false)
    const preview = { ...plan, assignments: [{ ...plan.assignments[0], accounts: current, desired_accounts: current.map(account => ({ account_id: account.id, priority: 1 })) }] }
    await wrapper.setProps({ plan: preview, activeMappingId: 9, planLoading: false })
    expect(header().text()).toContain('方案账号 13')
    expect(header().text()).not.toContain('Relay 关联')
    expect(wrapper.get('[data-testid="tree-group-9-0"]').text()).toContain('上游账号 · 方案账号')
    expect(wrapper.findAll('[data-testid^="tree-account-"]').filter(row => /tree-account-\d+$/.test(row.attributes('data-testid')!))).toHaveLength(13)
    expect(wrapper.emitted('confirm')).toBeUndefined()
    expect(wrapper.emitted('remove-account')).toBeUndefined()
    wrapper.unmount()
  })

  it('renders department, platform, group, accounts, members and trays', () => {
    const wrapper = mount(RelayTreeWorkbench, {
      props: {
        mappings: [mapping],
        providers,
        plan,
        activeMappingId: 9,
        selectedUserIds: new Set<number>([1, 2]),
        removedUserIds: new Set<number>(),
        removalSources: {},
        selectedUnmanagedRelayIds: new Set<number>(),
        reviewLocked: false,
        loading: false,
      },
    })
    expect(wrapper.text()).toContain('基础资源')
    expect(wrapper.text()).not.toContain('tree-platform')
    expect(wrapper.text()).toContain('基础资源-01')
    expect(wrapper.get('.tree-group-suffix').text()).toBe('-01')
    expect(wrapper.text()).toContain('Account-A')
    expect(wrapper.text()).toContain('张三')
    expect(wrapper.text()).toContain('近7天 $2.50')
    expect(wrapper.text()).toContain('未分配')
    expect(wrapper.text()).toContain('待移出')
    expect(wrapper.text()).toContain('未纳管')
  })

  it('emits select-mapping for another platform and drop-member for a dragged member', async () => {
    const secondMapping = { ...mapping, id: 10, group_ids: [102], member_assignments: { '2': 102 } }
    const wrapper = mount(RelayTreeWorkbench, {
      props: {
        mappings: [mapping, secondMapping],
        providers,
        plan,
        activeMappingId: 9,
        selectedUserIds: new Set<number>([1, 2]),
        removedUserIds: new Set<number>(),
        removalSources: {},
        selectedUnmanagedRelayIds: new Set<number>(),
        reviewLocked: false,
        loading: false,
      },
    })
    await wrapper.find('[data-testid="tree-group-head-10-0"]').trigger('click')
    expect(wrapper.emitted('select-mapping')?.[0]?.[0]).toMatchObject({ id: 10 })

    const group = wrapper.find('[data-testid="tree-group-9-0"]')
    await group.trigger('drop', { dataTransfer: { getData: () => 'user:3', effectAllowed: 'move' }, altKey: false })
    expect(wrapper.emitted('drop-member')?.[0]?.[0]).toMatchObject({ userID: 3, assignmentIndex: 0, copy: false })
  })

  it('stages a cross-scheme member copy in copy drag mode as a local pending transfer', async () => {
    const secondMapping = { ...mapping, id: 10, group_ids: [102], member_assignments: { '2': 102 } }
    const wrapper = mount(RelayTreeWorkbench, {
      props: {
        mappings: [mapping, secondMapping],
        providers,
        plan,
        activeMappingId: 9,
        selectedUserIds: new Set<number>([1, 2]),
        removedUserIds: new Set<number>(),
        removalSources: {},
        selectedUnmanagedRelayIds: new Set<number>(),
        reviewLocked: false,
        loading: false,
      },
    })
    await wrapper.get('[data-testid="tree-drag-mode"]').findAll('button')[1].trigger('click')
    await wrapper.find('[data-testid="tree-member-1"]').trigger('dragstart', { dataTransfer: { setData: () => {}, effectAllowed: 'move' } })
    await wrapper.find('[data-testid="tree-group-10-0"]').trigger('dragenter', { dataTransfer: { getData: () => 'user:1' } })
    expect(wrapper.find('[data-testid="tree-group-10-0"]').text()).toContain('复制到其他方案（待应用）')
    await wrapper.find('[data-testid="tree-group-10-0"]').trigger('drop', { dataTransfer: { getData: () => 'user:1' } })
    expect(wrapper.emitted('transfer-member')?.[0]?.[0]).toMatchObject({
      userID: 1, mode: 'copy', sourceMappingID: 9, targetMappingID: 10, targetGroupID: 102, targetGroupIndex: 0,
    })
    expect(wrapper.emitted('drop-member')).toBeUndefined()
    expect(wrapper.emitted('copy-member-mapping')).toBeUndefined()
  })

  it('rejects a pending cross-scheme member drop into a locked mapping', async () => {
    const locked = {
      ...mapping,
      id: 10,
      group_ids: [102],
      member_assignments: {},
      alignment: 'operating' as const,
    }
    const wrapper = mount(RelayTreeWorkbench, {
      props: {
        mappings: [mapping, locked], providers, plan, activeMappingId: 9,
        selectedUserIds: new Set<number>([1, 2]), removedUserIds: new Set<number>(), removalSources: {},
        selectedUnmanagedRelayIds: new Set<number>(), reviewLocked: false, loading: false,
      },
    })
    await wrapper.get('[data-testid="tree-member-1"]').trigger('dragstart', { dataTransfer: { setData: () => {}, effectAllowed: 'move' } })
    await wrapper.get('[data-testid="tree-group-10-0"]').trigger('dragenter', { dataTransfer: { getData: () => 'user:1' } })
    expect(wrapper.get('[data-testid="tree-group-10-0"]').text()).toContain('已锁定')
    await wrapper.get('[data-testid="tree-group-10-0"]').trigger('drop', { dataTransfer: { getData: () => 'user:1' } })
    expect(wrapper.emitted('transfer-member')).toBeUndefined()
  })

  it('lets an unloaded mapping member drag to another scheme as a pending move, without loading it', async () => {
    const secondMapping = {
      ...mapping,
      id: 10,
      group_ids: [102],
      member_assignments: { '4': 102 },
      member_labels: { '4': { username: '赵六', email: 'zhao@example.com' } },
    }
    const wrapper = mount(RelayTreeWorkbench, {
      props: {
        mappings: [mapping, secondMapping],
        providers,
        plan,
        activeMappingId: 9,
        selectedUserIds: new Set<number>([1, 2]),
        removedUserIds: new Set<number>(),
        removalSources: {},
        selectedUnmanagedRelayIds: new Set<number>(),
        reviewLocked: false,
        loading: false,
      },
    })
    await wrapper.get('[data-testid="tree-group-toggle-10-0"]').trigger('click')
    await wrapper.get('[data-testid="tree-member-4"]').trigger('dragstart', { dataTransfer: { setData: () => {}, effectAllowed: 'move' } })
    await wrapper.get('[data-testid="tree-group-9-0"]').trigger('drop', { dataTransfer: { getData: () => 'user:4' } })
    expect(wrapper.emitted('transfer-member')?.[0]?.[0]).toMatchObject({ userID: 4, mode: 'move', sourceMappingID: 10, targetMappingID: 9, targetGroupID: 101, targetGroupIndex: 0 })
    expect(wrapper.emitted('drop-member')).toBeUndefined()
  })

  it('emits removal source and unmanaged adoption from the bottom tray', async () => {
    const wrapper = mount(RelayTreeWorkbench, {
      props: {
        mappings: [mapping],
        providers,
        plan,
        activeMappingId: 9,
        selectedUserIds: new Set<number>([1, 2]),
        removedUserIds: new Set<number>([2]),
        removalSources: { '2': null },
        selectedUnmanagedRelayIds: new Set<number>([201]),
        reviewLocked: false,
        loading: false,
      },
    })
    const tabs = wrapper.findAll('button').filter((button) => button.text().includes('待移出'))
    await tabs[0].trigger('click')
    const select = wrapper.find('[data-testid="tree-removed-tray"] select')
    const optionValues = select.findAll('option').map((option) => option.attributes('value'))
    expect(optionValues).toContain('102')
    expect(optionValues).not.toContain('101')
    await select.setValue('0')
    expect(wrapper.emitted('set-removal-source')?.[0]).toEqual([2, 0])

    const unmanagedTab = wrapper.findAll('button').filter((button) => button.text().includes('未纳管'))[0]
    await unmanagedTab.trigger('click')
    const checkbox = wrapper.find('[data-testid="tree-unmanaged-tray"] input[type="checkbox"]')
    await checkbox.setValue(false)
    expect(wrapper.emitted('toggle-unmanaged')?.[0]).toEqual([201, false])
  })
  it('locks the dialog while checking the result', () => {
    const wrapper = mount(RelayPlanDiffDialog, {
      props: { modelValue: true, plan, mapping, providers, busyText: '正在应用，等待结果…' },
      global: { stubs: { teleport: true } },
    })
    const button = wrapper.get('[data-testid="confirm-tree-execution"]')
    expect(button.attributes('disabled')).toBeDefined()
    expect(button.text()).toContain('等待结果')
    expect(button.attributes('aria-busy')).toBe('true')
    expect(button.find('[role="status"]').exists()).toBe(true)
    expect(wrapper.get('[aria-label="关闭"]').attributes('disabled')).toBeDefined()
  })

  it('counts pending copies and moves in unopened groups and inspector totals', async () => {
    const second = { ...mapping, id: 10, group_ids: [101, 102],
      account_pools: [...mapping.account_pools, { target_group_id: 102, current: [], desired: [] }] }
    const transfer = { id: 'draft', account: accounts[0], accountID: 11, mappingID: 10, sourceGroupIndex: 0,
      targetGroupIndex: 1, targetGroupID: 102, mappingName: 'Beta', accountName: 'Example',
      sourceGroupName: 'Source', targetGroupName: 'Target', mode: 'copy' as const }
    const wrapper = mount(RelayTreeWorkbench, { props: {
      providers, plan, activeMappingId: 9, mappings: [mapping, second], pendingAccountTransfers: [transfer],
      selectedUserIds: new Set<number>(), removedUserIds: new Set<number>(), removalSources: {},
      selectedUnmanagedRelayIds: new Set<number>(), reviewLocked: false, loading: false,
    } })
    expect(wrapper.vm.countsFor(10)?.planned).toBe(3)
    expect(wrapper.get('[data-testid="tree-group-plan-accounts-10-1"]').text()).toBe('方案账号 1')
    await wrapper.setProps({ pendingAccountTransfers: [{ ...transfer, mode: 'move' }] })
    expect(wrapper.vm.countsFor(10)?.planned).toBe(2)
    expect(wrapper.get('[data-testid="tree-group-plan-accounts-10-0"]').text()).toBe('方案账号 1')
    wrapper.unmount()
  })

  it('renders account quota, concurrency and group health when metrics are available', () => {
    const wrapper = mount(RelayTreeWorkbench, {
      props: {
        mappings: [mapping],
        providers,
        plan,
        activeMappingId: 9,
        selectedUserIds: new Set<number>([1, 2]),
        removedUserIds: new Set<number>(),
        removalSources: {},
        selectedUnmanagedRelayIds: new Set<number>(),
        reviewLocked: false,
        loading: false,
        accountMetrics: { 11: { current: 3, max: 10, used7d: 24, used5h: 61, reset: 2 } },
        groupHealth: { 101: 92 },
      },
    })
    expect(wrapper.find('[data-testid="tree-account-metrics"]').text()).toContain('7d 余 24%')
    expect(wrapper.find('[data-testid="tree-account-metrics"]').text()).toContain('5h 余 61%')
    expect(wrapper.find('[data-testid="tree-group-metrics"]').text()).toContain('组健康 92')
  })

  it('emits drop-account when an account is dragged to another group', async () => {
    const twoGroups = {
      ...plan,
      group_count: 2,
      assignments: [
        plan.assignments[0],
        { ...plan.assignments[0], index: 1, target_group_id: 102, target_group_name: '基础资源-02', user_ids: [], accounts: [], total_cost: 0 },
      ],
    }
    const wrapper = mount(RelayTreeWorkbench, {
      props: {
        mappings: [mapping],
        providers,
        plan: twoGroups as typeof plan,
        activeMappingId: 9,
        selectedUserIds: new Set<number>([1, 2]),
        removedUserIds: new Set<number>(),
        removalSources: {},
        selectedUnmanagedRelayIds: new Set<number>(),
        reviewLocked: false,
        loading: false,
      },
    })
    await wrapper.find('[data-testid="tree-account-11"]').trigger('dragstart', { dataTransfer: { setData: () => {}, effectAllowed: 'move' } })
    await wrapper.find('[data-testid="tree-group-9-1"]').trigger('drop', { dataTransfer: { getData: () => 'account:11' }, altKey: false })
    expect(wrapper.emitted('drop-account')?.[0]?.[0]).toMatchObject({ accountID: 11, assignmentIndex: 1, copy: false })
  })

  it('keeps expanded groups when another mapping becomes active', async () => {
    const sourceMapping = { ...mapping, group_ids: [101, 102], member_assignments: { '1': 101, '2': 102 } }
    const secondMapping = { ...mapping, id: 10, group_ids: [103], member_assignments: { '2': 103 }, account_pools: [{ target_group_id: 103, current: [], desired: [] }] }
    const twoGroups = {
      ...plan,
      group_count: 2,
      assignments: [
        plan.assignments[0],
        { ...plan.assignments[0], index: 1, target_group_id: 102, target_group_name: '基础资源-02', user_ids: [], accounts: [], total_cost: 0 },
      ],
    }
    const wrapper = mount(RelayTreeWorkbench, {
      props: {
        mappings: [sourceMapping, secondMapping], providers, plan: twoGroups, activeMappingId: 9,
        selectedUserIds: new Set<number>([1, 2]), removedUserIds: new Set<number>(), removalSources: {},
        selectedUnmanagedRelayIds: new Set<number>(), reviewLocked: false, loading: false,
      },
    })
    await wrapper.get('[data-testid="tree-group-head-9-1"]').trigger('click')
    expect(wrapper.get('[data-testid="tree-group-9-1"]').text()).toContain('上游账号')
    await wrapper.get('[data-testid="tree-group-head-10-0"]').trigger('click')
    await wrapper.setProps({ activeMappingId: 10 })
    await flushPromises()
    expect(wrapper.get('[data-testid="tree-group-9-1"]').text()).toContain('上游账号')
  })

  it('renders member labels from the summary and marks identities that are still loading', async () => {
    const summaryMapping = {
      ...mapping,
      id: 11,
      member_labels: { '1': { username: '张三', email: 'zhang@example.com' } },
      member_assignments: { '1': 101, '3': 101 },
      account_pools: undefined as any,
    }
    const wrapper = mount(RelayTreeWorkbench, {
      props: {
        mappings: [summaryMapping], providers, plan: null, activeMappingId: null,
        selectedUserIds: new Set<number>(), removedUserIds: new Set<number>(), removalSources: {},
        selectedUnmanagedRelayIds: new Set<number>(), reviewLocked: false, loading: false,
        detailsLoading: true, accountMetricsLoading: true,
      },
    })
    await wrapper.get('[data-testid="tree-group-toggle-11-0"]').trigger('click')
    expect(wrapper.text()).toContain('张三')
    expect(wrapper.text()).toContain('账号 加载中')
    expect(wrapper.find('[data-testid="tree-member-1"]').text()).toContain('zhang@example.com')
    expect(wrapper.find('[data-testid="tree-member-3"]').text()).toContain('加载中')
  })

  it('keeps expanded groups open when selecting a group header and toggles only via the arrow', async () => {
    const wrapper = mount(RelayTreeWorkbench, {
      props: {
        mappings: [mapping], providers, plan, activeMappingId: 9,
        selectedUserIds: new Set<number>([1, 2]), removedUserIds: new Set<number>(), removalSources: {},
        selectedUnmanagedRelayIds: new Set<number>(), reviewLocked: false, loading: false,
      },
    })
    expect(wrapper.find('[data-testid="tree-member-1"]').exists()).toBe(true)
    await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
    expect(wrapper.find('[data-testid="tree-member-1"]').exists()).toBe(true)
    await wrapper.get('[data-testid="tree-group-toggle-9-0"]').trigger('click')
    expect(wrapper.find('[data-testid="tree-member-1"]').exists()).toBe(false)
  })

  it('copies and moves an account with the keyboard after selecting a target group', async () => {
    const twoGroups = {
      ...plan,
      group_count: 2,
      assignments: [
        plan.assignments[0],
        { ...plan.assignments[0], index: 1, target_group_id: 102, target_group_name: '基础资源-02', user_ids: [], accounts: [], total_cost: 0 },
      ],
    }
    const wrapper = mount(RelayTreeWorkbench, {
      props: {
        mappings: [mapping], providers, plan: twoGroups, activeMappingId: 9,
        selectedUserIds: new Set<number>([1, 2]), removedUserIds: new Set<number>(), removalSources: {},
        selectedUnmanagedRelayIds: new Set<number>(), reviewLocked: false, loading: false,
      },
    })
    await wrapper.get('[data-testid="tree-account-11"]').trigger('click')
    expect(wrapper.get('[data-testid="tree-account-11"]').classes()).toContain('bg-blue-50')
    expect(wrapper.find('[data-testid="tree-selection-hint"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="tree-group-9-1"]').exists()).toBe(true)
    await wrapper.get('[data-testid="tree-group-head-9-1"]').trigger('click')
    await wrapper.get('[data-testid="relay-tree-workbench"]').trigger('keydown', { key: 'c', ctrlKey: true })
    expect(wrapper.find('[data-testid="tree-clipboard-hint"]').text()).toContain('已复制账号')
    await wrapper.get('[data-testid="relay-tree-workbench"]').trigger('keydown', { key: 'v', ctrlKey: true })
    {
      const emitted = wrapper.emitted('drop-account') ?? []
      expect(emitted[emitted.length - 1]?.[0]).toMatchObject({ accountID: 11, assignmentIndex: 1, sourceAssignmentIndex: 0, copy: true })
    }
    await wrapper.get('[data-testid="relay-tree-workbench"]').trigger('keydown', { key: 'x', ctrlKey: true })
    expect(wrapper.find('[data-testid="tree-clipboard-hint"]').text()).toContain('已剪切账号')
    await wrapper.get('[data-testid="relay-tree-workbench"]').trigger('keydown', { key: 'v', ctrlKey: true })
    {
      const emitted = wrapper.emitted('drop-account') ?? []
      expect(emitted[emitted.length - 1]?.[0]).toMatchObject({ accountID: 11, assignmentIndex: 1, sourceAssignmentIndex: 0, copy: false })
    }
  })

  it('copies an account from an unloaded mapping without waiting for its plan', async () => {
    const inactiveAccount = { ...accounts[0], id: 21, name: 'Account-C' }
    const secondMapping = {
      ...mapping,
      id: 10,
      group_ids: [102],
      member_assignments: {},
      account_pools: [{ target_group_id: 102, current: [inactiveAccount], desired: [] }],
    }
    const wrapper = mount(RelayTreeWorkbench, {
      props: {
        mappings: [mapping, secondMapping], providers, plan, activeMappingId: 9,
        selectedUserIds: new Set<number>([1, 2]), removedUserIds: new Set<number>(), removalSources: {},
        selectedUnmanagedRelayIds: new Set<number>(), reviewLocked: false, loading: false,
      },
    })
    await wrapper.get('[data-testid="tree-group-toggle-10-0"]').trigger('click')
    await wrapper.get('[data-testid="tree-account-21"]').trigger('click')
    await wrapper.get('[data-testid="relay-tree-workbench"]').trigger('keydown', { key: 'c', ctrlKey: true })
    expect(wrapper.find('[data-testid="tree-clipboard-hint"]').text()).toContain('已复制账号')
    const notes = wrapper.emitted('notify') ?? []
    expect(notes[notes.length - 1]?.[0]).not.toContain('请先等')
  })

  it('expands a collapsed group after hovering it while dragging an account', async () => {
    vi.useFakeTimers()
    try {
      const twoGroups = {
        ...plan,
        group_count: 2,
        assignments: [
          plan.assignments[0],
          { ...plan.assignments[0], index: 1, target_group_id: 102, target_group_name: '基础资源-02', user_ids: [], accounts: [], total_cost: 0 },
        ],
      }
      const wrapper = mount(RelayTreeWorkbench, {
        props: {
          mappings: [mapping], providers, plan: twoGroups, activeMappingId: 9,
          selectedUserIds: new Set<number>([1, 2]), removedUserIds: new Set<number>(), removalSources: {},
          selectedUnmanagedRelayIds: new Set<number>(), reviewLocked: false, loading: false,
        },
      })
      await wrapper.get('[data-testid="tree-account-11"]').trigger('dragstart', { dataTransfer: { setData: () => {}, effectAllowed: 'move' } })
      await wrapper.get('[data-testid="tree-group-9-1"]').trigger('dragenter', { dataTransfer: { getData: () => 'account:11' } })
      expect(wrapper.get('[data-testid="tree-group-9-1"]').text()).not.toContain('上游账号')
      vi.advanceTimersByTime(500)
      await flushPromises()
      expect(wrapper.get('[data-testid="tree-group-9-1"]').text()).toContain('上游账号')
    } finally {
      vi.useRealTimers()
    }
  })

  it('copies an account in copy drag mode', async () => {
    const twoGroups = {
      ...plan,
      group_count: 2,
      assignments: [
        plan.assignments[0],
        { ...plan.assignments[0], index: 1, target_group_id: 102, target_group_name: '基础资源-02', user_ids: [], accounts: [], total_cost: 0 },
      ],
    }
    const wrapper = mount(RelayTreeWorkbench, {
      props: {
        mappings: [mapping], providers, plan: twoGroups, activeMappingId: 9,
        selectedUserIds: new Set<number>([1, 2]), removedUserIds: new Set<number>(), removalSources: {},
        selectedUnmanagedRelayIds: new Set<number>(), reviewLocked: false, loading: false,
      },
    })
    await wrapper.get('[data-testid="tree-drag-mode"]').findAll('button')[1].trigger('click')
    await wrapper.get('[data-testid="tree-account-11"]').trigger('dragstart', { dataTransfer: { setData: () => {}, effectAllowed: 'copyMove' } })
    await wrapper.get('[data-testid="tree-group-9-1"]').trigger('drop', { dataTransfer: { getData: () => 'account:11' } })
    expect(wrapper.emitted('drop-account')?.[0]?.[0]).toMatchObject({ accountID: 11, assignmentIndex: 1, copy: true })
  })

  it('ignores Control during a drag and uses only the drag-mode switch', async () => {
    const twoGroups = {
      ...plan,
      group_count: 2,
      assignments: [
        plan.assignments[0],
        { ...plan.assignments[0], index: 1, target_group_id: 102, target_group_name: '基础资源-02', user_ids: [], accounts: [], total_cost: 0 },
      ],
    }
    const wrapper = mount(RelayTreeWorkbench, {
      props: {
        mappings: [mapping], providers, plan: twoGroups, activeMappingId: 9,
        selectedUserIds: new Set<number>([1, 2]), removedUserIds: new Set<number>(), removalSources: {},
        selectedUnmanagedRelayIds: new Set<number>(), reviewLocked: false, loading: false,
      },
    })
    await wrapper.get('[data-testid="tree-account-11"]').trigger('dragstart', { dataTransfer: { setData: () => {}, effectAllowed: 'copyMove' } })
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Control', ctrlKey: true }))
    await wrapper.get('[data-testid="tree-group-9-1"]').trigger('drop', { dataTransfer: { getData: () => 'account:11' }, ctrlKey: true })
    expect(wrapper.emitted('drop-account')?.[0]?.[0]).toMatchObject({ accountID: 11, assignmentIndex: 1, copy: false })
    window.dispatchEvent(new KeyboardEvent('keyup', { key: 'Control' }))
  })

  it('selects members and supports keyboard cut, paste and Delete', async () => {
    const twoGroups = {
      ...plan,
      group_count: 2,
      assignments: [
        plan.assignments[0],
        { ...plan.assignments[0], index: 1, target_group_id: 102, target_group_name: '基础资源-02', user_ids: [], accounts: [], total_cost: 0 },
      ],
    }
    const wrapper = mount(RelayTreeWorkbench, {
      props: {
        mappings: [mapping], providers, plan: twoGroups, activeMappingId: 9,
        selectedUserIds: new Set<number>([1, 2]), removedUserIds: new Set<number>(), removalSources: {},
        selectedUnmanagedRelayIds: new Set<number>(), reviewLocked: false, loading: false,
      },
    })
    await wrapper.get('[data-testid="tree-member-1"]').trigger('click')
    expect(wrapper.get('[data-testid="tree-member-1"]').classes()).toContain('bg-blue-50')
    expect(wrapper.find('[data-testid="tree-selection-hint"]').exists()).toBe(true)
    await wrapper.get('[data-testid="relay-tree-workbench"]').trigger('keydown', { key: 'c', ctrlKey: true })
    expect(wrapper.find('[data-testid="tree-clipboard-hint"]').text()).toContain('已复制成员')
    await wrapper.get('[data-testid="tree-group-head-9-1"]').trigger('click')
    await wrapper.get('[data-testid="relay-tree-workbench"]').trigger('keydown', { key: 'v', ctrlKey: true })
    expect(wrapper.emitted('drop-member')).toBeUndefined()
    await wrapper.get('[data-testid="relay-tree-workbench"]').trigger('keydown', { key: 'x', ctrlKey: true })
    await wrapper.get('[data-testid="relay-tree-workbench"]').trigger('keydown', { key: 'v', ctrlKey: true })
    expect(wrapper.emitted('drop-member')?.[0]?.[0]).toMatchObject({ userID: 1, assignmentIndex: 1, copy: false })
    await wrapper.get('[data-testid="tree-member-2"]').trigger('click')
    await wrapper.get('[data-testid="relay-tree-workbench"]').trigger('keydown', { key: 'Delete' })
    expect(wrapper.emitted('remove-member')?.[0]?.[0]).toBe(2)
  })

  it('copies a member to another scheme with the keyboard', async () => {
    const secondMapping = { ...mapping, id: 10, group_ids: [102], member_assignments: { '2': 102 }, account_pools: [{ target_group_id: 102, current: [], desired: [] }] }
    const wrapper = mount(RelayTreeWorkbench, {
      props: {
        mappings: [mapping, secondMapping], providers, plan, activeMappingId: 9,
        selectedUserIds: new Set<number>([1, 2]), removedUserIds: new Set<number>(), removalSources: {},
        selectedUnmanagedRelayIds: new Set<number>(), reviewLocked: false, loading: false,
      },
    })
    await wrapper.get('[data-testid="tree-member-1"]').trigger('click')
    await wrapper.get('[data-testid="relay-tree-workbench"]').trigger('keydown', { key: 'c', ctrlKey: true })
    await wrapper.get('[data-testid="tree-group-head-10-0"]').trigger('click')
    await wrapper.get('[data-testid="relay-tree-workbench"]').trigger('keydown', { key: 'v', ctrlKey: true })
    expect(wrapper.emitted('transfer-member')?.[0]?.[0]).toMatchObject({ userID: 1, mode: 'copy', sourceMappingID: 9, targetMappingID: 10, targetGroupID: 102, targetGroupIndex: 0 })
  })

  it('removes the selected account with Delete', async () => {
    const wrapper = mount(RelayTreeWorkbench, {
      props: {
        mappings: [mapping], providers, plan, activeMappingId: 9,
        selectedUserIds: new Set<number>([1, 2]), removedUserIds: new Set<number>(), removalSources: {},
        selectedUnmanagedRelayIds: new Set<number>(), reviewLocked: false, loading: false,
      },
    })
    await wrapper.get('[data-testid="tree-account-11"]').trigger('click')
    await wrapper.get('[data-testid="relay-tree-workbench"]').trigger('keydown', { key: 'Delete' })
    expect(wrapper.emitted('remove-account')?.[0]?.[0]).toMatchObject({ accountID: 11, assignmentIndex: 0 })
  })

  it.each(['initial', 'preview', 'poll', 'blur'])('prevents renaming an unavailable target (%s)', async condition => {
    const two = { ...mapping, group_ids: [101, 104] }
    const second = { ...plan.assignments[0], index: 1, target_group_id: 104, target_group_name: 'Group Delta', user_ids: [] }
    const active = { ...plan, group_count: 2, assignments: [plan.assignments[0], second] }
    const unavailable = { ...active, assignments: [plan.assignments[0], { ...second, target_unavailable: true }] }
    const wrapper = mount(RelayTreeWorkbench, {
      props: {
        mappings: [two], providers, plan: condition === 'initial' ? unavailable : active, activeMappingId: 9,
        selectedUserIds: new Set<number>([1, 2]), removedUserIds: new Set<number>(), removalSources: {},
        selectedUnmanagedRelayIds: new Set<number>(), reviewLocked: false, loading: false,
      },
    })
    const trigger = '[data-testid="tree-group-rename-trigger-9-1"]'
    const input = '[data-testid="tree-group-rename-9-1"]'
    await wrapper.get('[data-testid="tree-group-head-9-1"]').trigger('click')
    if (condition !== 'initial') {
      await wrapper.get(trigger).trigger('click')
      const previous = wrapper.get(input)
      await previous.setValue('stale name')
      if (condition === 'preview') await wrapper.setProps({ plan: unavailable })
      else await wrapper.setProps({ mappings: [{ ...two, alignment: 'drifted', alignment_issues: [
        { kind: 'group_unavailable', group_ids: [104], message: 'unavailable' },
      ] }] })
      if (condition !== 'blur') await previous.trigger('keydown.enter')
      await previous.trigger('blur')
    }
    expect(wrapper.emitted('rename-group')).toBeUndefined()
    expect(wrapper.find(input).exists()).toBe(false)
    expect(wrapper.find(trigger).exists()).toBe(false)
    await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
    expect(wrapper.find('[data-testid="tree-group-rename-trigger-9-0"]').exists()).toBe(true)
    await wrapper.setProps({ plan: active, mappings: [two] })
    await wrapper.get('[data-testid="tree-group-head-9-1"]').trigger('click')
    await wrapper.get(trigger).trigger('click')
    expect((wrapper.get(input).element as HTMLInputElement).value).toBe('Group Delta')
    await wrapper.get(input).setValue('Group Echo')
    await wrapper.get(input).trigger('keydown.enter')
    expect(wrapper.emitted('rename-group')).toEqual([[{ mappingId: 9, index: 1, name: 'Group Echo' }]])
    wrapper.unmount()
  })

  it('edits only the selected group when two departments share an assignment index', async () => {
    const productMapping = {
      ...mapping,
      id: 10,
      department_id: 'dept-product',
      department_name: '产品部',
      group_ids: [102],
      member_assignments: {},
    }
    const productPlan = {
      ...plan,
      department_id: productMapping.department_id,
      department_name: productMapping.department_name,
      assignments: [{ ...plan.assignments[0], target_group_id: 102, target_group_name: '基础资源-02' }],
    }
    const wrapper = mount(RelayTreeWorkbench, {
      attachTo: document.body,
      props: {
        mappings: [mapping, productMapping], providers, plan, activeMappingId: 9,
        selectedUserIds: new Set<number>([1, 2]), removedUserIds: new Set<number>(), removalSources: {},
        selectedUnmanagedRelayIds: new Set<number>(), reviewLocked: false, loading: false,
      },
    })
    const firstGroup = wrapper.get('[data-testid="tree-group-9-0"]')
    const productGroup = wrapper.get('[data-testid="tree-group-10-0"]')
    await firstGroup.get('[data-testid="tree-group-rename-trigger-9-0"]').trigger('click')
    const input = firstGroup.get('[data-testid="tree-group-rename-9-0"]')
    expect(productGroup.find('[data-testid="tree-group-rename-10-0"]').exists()).toBe(false)
    expect(document.activeElement).toBe(input.element)
    expect(productGroup.text()).toContain('基础资源-02')
    await input.setValue('基础资源-新')
    await input.trigger('keydown.enter')
    await input.trigger('blur')
    expect(wrapper.emitted('rename-group')).toEqual([[{ mappingId: 9, index: 0, name: '基础资源-新' }]])

    await firstGroup.get('[data-testid="tree-group-rename-trigger-9-0"]').trigger('click')
    await firstGroup.get('[data-testid="tree-group-rename-9-0"]').setValue('切换方案前未提交')
    await wrapper.setProps({ activeMappingId: 10, plan: productPlan })
    expect(wrapper.find('input[data-testid^="tree-group-rename-"]').exists()).toBe(false)

    await productGroup.get('[data-testid="tree-group-rename-trigger-10-0"]').trigger('click')
    const productInput = productGroup.get('[data-testid="tree-group-rename-10-0"]')
    expect(firstGroup.find('[data-testid="tree-group-rename-9-0"]').exists()).toBe(false)
    expect(document.activeElement).toBe(productInput.element)
    await productInput.setValue('产品部-新')
    await productInput.trigger('keydown.esc')
    await productInput.trigger('blur')
    expect(wrapper.emitted('rename-group')).toHaveLength(1)
    expect(productGroup.text()).toContain('基础资源-02')

    await productGroup.get('[data-testid="tree-group-rename-trigger-10-0"]').trigger('click')
    const nextInput = productGroup.get('[data-testid="tree-group-rename-10-0"]')
    await nextInput.setValue('产品部-新')
    await nextInput.trigger('blur')
    expect(wrapper.emitted('rename-group')?.[1]).toEqual([{ mappingId: 10, index: 0, name: '产品部-新' }])
    wrapper.unmount()
  })

})

describe('RelayPlanDiffDialog', () => {
  it('honors a server blocker without a visible roster even if the group looks empty', () => {
    const reason = '无法核实全部订阅，请刷新后再清空分组。'
    const wrapper = mount(RelayPlanDiffDialog, {
      props: { modelValue: true, mapping, providers, plan: { ...plan,
        account_pool_blockers: [{ index: 0, target_group_id: 101, member_count: 0, reason }],
        assignments: [{ ...plan.assignments[0], user_ids: [], desired_accounts: [], accounts: [] }],
      } },
      global: { stubs: { teleport: true } },
    })
    expect(wrapper.get('[data-testid="confirm-tree-execution"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-testid="account-pool-blocked"]').text()).toContain(reason)
    expect(wrapper.find('[data-testid="account-deactivation-warning"]').exists()).toBe(false)
  })

  it('blocks confirmation with the server reason while a group keeps members but loses every account', async () => {
    const emptied = {
      ...plan,
      account_pool_blockers: [{ index: 0, target_group_id: 101, member_count: 2, reason: 'target group 101 has 2 member(s) but no Account; add an Account or move its members away' }],
      assignments: [{ ...plan.assignments[0], desired_accounts: [], accounts: [] }],
    }
    const wrapper = mount(RelayPlanDiffDialog, {
      props: { modelValue: true, plan: emptied, mapping, providers },
      global: { stubs: { teleport: true } },
    })
    expect(wrapper.get('[data-testid="account-pool-blocked"]').text()).toContain('仍有成员但没有账号')
    expect(wrapper.find('[data-testid="account-deactivation-warning"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="account-removal-warning"]').exists()).toBe(false)
    const button = wrapper.get('[data-testid="confirm-tree-execution"]')
    expect(button.attributes('disabled')).toBeDefined()
    await button.trigger('click')
    expect(wrapper.emitted('confirm')).toBeUndefined()
  })

  it('blocks confirmation when a pending member transfer lands on a group without accounts', () => {
    const target = {
      ...mapping, id: 10, department_name: '目标部门', group_ids: [102], member_assignments: {},
      account_pools: [{ target_group_id: 102, current: [], desired: [] }],
    }
    const transfer = {
      id: 'move-1', mode: 'move' as const, userID: 1, userName: '张三',
      sourceMappingID: 9, sourceMappingName: '基础资源', sourceGroupIndex: 0, sourceGroupName: '基础资源-01',
      targetMappingID: 10, targetMappingName: '目标部门', targetGroupIndex: 0, targetGroupID: 102, targetGroupName: '目标-01',
    }
    const wrapper = mount(RelayPlanDiffDialog, {
      props: { modelValue: true, plan, mapping, mappings: [mapping, target], providers, pendingTransfers: [transfer] },
      global: { stubs: { teleport: true } },
    })
    expect(wrapper.get('[data-testid="account-pool-blocked"]').text()).toContain('目标部门')
    expect(wrapper.get('[data-testid="confirm-tree-execution"]').attributes('disabled')).toBeDefined()
  })

  it('still allows emptying a pool once every member moves to another group in the same plan', async () => {
    const twoGroups = { ...mapping, group_ids: [101, 102], member_assignments: { '1': 101, '2': 101 }, account_pools: [{ target_group_id: 101, current: accounts, desired: [], drift: false }, { target_group_id: 102, current: [accounts[0]], desired: [], drift: false }] }
    const moved = {
      ...plan,
      group_count: 2,
      assignments: [
        { ...plan.assignments[0], index: 0, target_group_id: 101, target_group_name: '基础资源-01', user_ids: [], desired_accounts: [], accounts: [] },
        { ...plan.assignments[0], index: 1, target_group_id: 102, target_group_name: '基础资源-02', user_ids: [1, 2], accounts: [accounts[0]] },
      ],
    }
    const wrapper = mount(RelayPlanDiffDialog, {
      props: { modelValue: true, plan: moved, mapping: twoGroups, providers },
      global: { stubs: { teleport: true } },
    })
    expect(wrapper.find('[data-testid="account-pool-blocked"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="account-deactivation-warning"]').exists()).toBe(true)
    const button = wrapper.get('[data-testid="confirm-tree-execution"]')
    expect(button.attributes('disabled')).toBeUndefined()
    await button.trigger('click')
    expect(wrapper.emitted('confirm')).toHaveLength(1)
  })

  it('shows current vs proposed members, moved users, account changes and confirms', async () => {
    const changedPlan = {
      ...plan,
      assignments: [{ ...plan.assignments[0], user_ids: [1, 3] }],
    }
    const wrapper = mount(RelayPlanDiffDialog, {
      props: { modelValue: true, plan: changedPlan, mapping, providers },
      global: { stubs: { teleport: true } },
    })
    expect(wrapper.text()).toContain('确认调整')
    expect(wrapper.text()).toContain('当前')
    expect(wrapper.text()).toContain('调整后')
    expect(wrapper.text()).toContain('王五')
    expect(wrapper.text()).toContain('新增')
    expect(wrapper.text()).toContain('李四')
    expect(wrapper.text()).toContain('将移出')
    await wrapper.find('[data-testid="confirm-tree-execution"]').trigger('click')
    expect(wrapper.emitted('confirm')).toHaveLength(1)
  })
})


describe('RelayPlanDiffDialog account baseline', () => {
  const unreadMapping = { ...mapping, account_pools: [] as any[] }
  const mountDialog = (extra: Record<string, unknown> = {}, target = unreadMapping) => mount(RelayPlanDiffDialog, {
    props: { modelValue: true, plan, mapping: target, providers, ...extra },
    global: { stubs: { teleport: true } },
  })

  it('shows an unread account baseline as loading, not as zero accounts with every account added', () => {
    const wrapper = mountDialog({ detailsLoading: true })
    expect(wrapper.text()).toContain('账号信息加载中')
    expect(wrapper.text()).not.toContain('0 账号')
    expect(wrapper.text()).not.toContain('账号：2 处变化')
    expect(wrapper.find('[data-testid="account-removal-warning"]').exists()).toBe(false)
  })

  it('blocks confirmation with a reason while details load or after they fail', async () => {
    const loading = mountDialog({ detailsLoading: true })
    expect(loading.get('[data-testid="confirm-tree-execution"]').attributes('disabled')).toBeDefined()
    expect(loading.get('[data-testid="diff-details-blocker"]').text()).toContain('还在加载')
    const failed = mountDialog({ detailsError: 'relay unavailable' })
    expect(failed.get('[data-testid="confirm-tree-execution"]').attributes('disabled')).toBeDefined()
    expect(failed.get('[data-testid="diff-details-blocker"]').text()).toContain('relay unavailable')
    await failed.get('[data-testid="confirm-tree-execution"]').trigger('click')
    expect(failed.emitted('confirm')).toBeUndefined()
  })

  it('keeps the normal comparison when the baseline accounts were read', async () => {
    const wrapper = mountDialog({}, mapping)
    expect(wrapper.text()).toContain('2 账号')
    expect(wrapper.text()).not.toContain('账号信息加载中')
    await wrapper.get('[data-testid="confirm-tree-execution"]').trigger('click')
    expect(wrapper.emitted('confirm')).toHaveLength(1)
  })
})

import RelayCopyMemberDialog from '@/components/admin/relay-planning/RelayCopyMemberDialog.vue'

describe('RelayCopyMemberDialog', () => {
  it('lists target mappings and emits the selected target group', async () => {
    const target = { ...mapping, id: 10, department_name: '目标部门', group_ids: [102] }
    const wrapper = mount(RelayCopyMemberDialog, {
      props: {
        modelValue: true,
        mappings: [mapping, target],
        providers,
        sourceMapping: mapping,
        userID: 1,
        userName: '张三',
      },
      global: { stubs: { teleport: true } },
    })
    expect(wrapper.text()).toContain('目标部门')
    const confirm = wrapper.get('[data-testid="confirm-copy-member"]')
    expect(confirm.attributes('disabled')).toBeUndefined()
    await confirm.trigger('click')
    expect(wrapper.emitted('confirm')?.[0]?.[0]).toMatchObject({ mapping: { id: 10 }, groupID: 102 })
  })

  it('can open with the dropped target mapping and group preselected', async () => {
    const target = { ...mapping, id: 10, department_name: '目标部门', group_ids: [102, 103] }
    const wrapper = mount(RelayCopyMemberDialog, {
      props: {
        modelValue: true,
        mappings: [mapping, target],
        providers,
        sourceMapping: mapping,
        userID: 1,
        userName: '张三',
        initialTargetMappingId: 10,
        initialTargetGroupId: 103,
      },
      global: { stubs: { teleport: true } },
    })
    const confirm = wrapper.get('[data-testid="confirm-copy-member"]')
    expect(confirm.attributes('disabled')).toBeUndefined()
    await confirm.trigger('click')
    expect(wrapper.emitted('confirm')?.[0]?.[0]).toMatchObject({ mapping: { id: 10 }, groupID: 103 })
  })

  it('offers to stage a copy without applying it immediately', () => {
    const wrapper = mount(RelayCopyMemberDialog, {
      props: {
        modelValue: true,
        mappings: [mapping, { ...mapping, id: 10, group_ids: [102] }],
        providers,
        sourceMapping: mapping,
        userID: 1,
        userName: '张三',
      },
      global: { stubs: { teleport: true } },
    })
    const confirm = wrapper.get('[data-testid="confirm-copy-member"]')
    expect(confirm.attributes('disabled')).toBeUndefined()
    expect(confirm.text()).toBe('加入草稿')
  })

  it('shows a reviewed removal destination without asking for it again', () => {
    const destinationProviders = [{
      ...providers[0],
      groups: [...providers[0].groups, { group_id: '202', group_name: '回收组-01', platform: 'openai' }],
    }]
    const removalMapping = { ...mapping, group_ids: [101], member_assignments: { '1': 101, '2': 101 } }
    const removalPlan = {
      ...plan,
      assignments: [{ ...plan.assignments[0], user_ids: [1] }],
      target_summaries: [{
        index: 0,
        target_group_id: 101,
        target_group_name: '基础资源-01',
        accounts: [],
        members: [{ user_id: 2, action: 'remove' as const, from_group_id: 101, to_group_id: 202 }],
        subscriptions: [],
        api_keys: [],
      }],
    }
    const wrapper = mount(RelayPlanDiffDialog, {
      props: { modelValue: true, plan: removalPlan, mapping: removalMapping, providers: destinationProviders },
      global: { stubs: { teleport: true } },
    })
    expect(wrapper.text()).toContain('移出去向：李四 → 回收组-01')
    expect(wrapper.text()).not.toContain('仅从受管组移出')
  })

  it('shows adopted unmanaged members in the after group and in the summary', () => {
    const wrapper = mount(RelayPlanDiffDialog, {
      props: {
        modelValue: true, plan, mapping, providers,
        adoptedUnmanagedMembers: [{ relay_user_id: 201, name: '陈十三', target_group_ids: [101] }],
      },
      global: { stubs: { teleport: true } },
    })
    expect(wrapper.text()).toContain('陈十三')
    expect(wrapper.text()).toContain('纳管 1 人')
  })

  it('lists every destination when a moved member lands in multiple right-side groups', () => {
    const multiMapping = { ...mapping, group_ids: [101, 102, 103], member_assignments: { '1': 101 } }
    const multiPlan = {
      ...plan,
      group_count: 3,
      assignments: [
        { ...plan.assignments[0], index: 0, target_group_id: 101, target_group_name: '基础资源-01', user_ids: [], accounts: [] },
        { ...plan.assignments[0], index: 1, target_group_id: 102, target_group_name: '基础资源-02', user_ids: [1], accounts: [] },
        { ...plan.assignments[0], index: 2, target_group_id: 103, target_group_name: '基础资源-03', user_ids: [1], accounts: [] },
      ],
    }
    const wrapper = mount(RelayPlanDiffDialog, {
      props: { modelValue: true, plan: multiPlan, mapping: multiMapping, providers },
      global: { stubs: { teleport: true } },
    })
    expect(wrapper.text()).toContain('基础资源-01 → 基础资源 · openai / 基础资源-02、基础资源 · openai / 基础资源-03')
  })

  it('counts one unmanaged Relay member once even when it targets multiple groups', () => {
    const multiMapping = { ...mapping, group_ids: [101, 102], member_assignments: { '1': 101 } }
    const multiPlan = {
      ...plan,
      group_count: 2,
      assignments: [
        { ...plan.assignments[0], index: 0, target_group_id: 101, target_group_name: '基础资源-01', user_ids: [1] },
        { ...plan.assignments[0], index: 1, target_group_id: 102, target_group_name: '基础资源-02', user_ids: [], accounts: [] },
      ],
    }
    const wrapper = mount(RelayPlanDiffDialog, {
      props: {
        modelValue: true, plan: multiPlan, mapping: multiMapping, providers,
        adoptedUnmanagedMembers: [{ relay_user_id: 201, name: '陈十三', target_group_ids: [101, 102] }],
      },
      global: { stubs: { teleport: true } },
    })
    expect(wrapper.text()).toContain('纳管 1 人')
    expect(wrapper.text()).not.toContain('纳管 2 人')
  })
})
