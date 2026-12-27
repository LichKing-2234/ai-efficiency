import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import RelayPlanDiffDialog from '@/components/admin/relay-planning/RelayPlanDiffDialog.vue'
import type { RelayPlanningMapping, RelayPlanningPlan } from '@/api/relayPlanning'

const providers = [{
  id: 7,
  name: 'relay',
  display_name: 'Relay',
  groups: [
    { group_id: '20', group_name: 'Group Alpha', platform: 'openai' },
    { group_id: '101', group_name: 'Group Beta', platform: 'openai' },
  ],
}]

const account = { id: 11, name: 'Account-A', platform: 'openai', type: 'Plus', status: 'active', schedulable: true, priority: 1 }

const mapping = {
  id: 9,
  provider_id: 7,
  department_id: 'dept-alpha',
  department_name: 'Department Alpha',
  platform: 'openai',
  template_group_id: 10,
  template_group_name: 'Template',
  source_group_id: 20,
  source_group_name: 'Group Alpha',
  group_ids: [101],
  status: 'active',
  weekly_cost_target: 500,
  member_assignments: { '1': 101 },
  member_sources: {},
  account_management_initialized: true,
  desired_accounts: {},
  account_pools: [{ target_group_id: 101, current: [account], desired: [] }],
  alignment: 'aligned' as const,
  updated_at: '2026-12-16T00:00:00Z',
} as unknown as RelayPlanningMapping

function candidate(userID: number, username: string, sourceGroupID: number) {
  return {
    user_id: userID, relay_user_id: 1000 + userID, username, email: `${username}@example.com`, range_cost: 1, range_tokens: 1,
    usage_known: true, range_requests: 1, global_token_rank: 1, current_group_ids: [20], migratable_key_count: 1,
    source_member: true, source_group_id: sourceGroupID, can_add: true, selected: true, eligible: true, can_retain: false,
    disposition: sourceGroupID > 0 ? 'migration' : 'target_only',
  }
}

function planFor(sourceGroupID: number, summaryExtras: Record<string, unknown>): RelayPlanningPlan {
  return {
    provider_id: 7, department_id: 'dept-alpha', department_name: 'Department Alpha', platform: 'openai',
    template_group_id: 10, template_group_name: 'Template', source_group_id: 20, source_group_name: 'Group Alpha',
    weekly_cost_target: 500, recommended_group_count: 1, group_count: 1,
    candidates: [candidate(1, 'alice', 0), candidate(2, 'bob', sourceGroupID)],
    assignments: [{ index: 0, total_cost: 2, peak_rpm_sum: 0, user_ids: [1, 2], target_group_id: 101, target_group_name: 'Group Beta', desired_accounts: [], accounts: [account] }],
    template_accounts: [account],
    target_summaries: [{
      index: 0, target_group_id: 101, target_group_name: 'Group Beta', accounts: [],
      members: [{ user_id: 2, relay_user_id: 1002, action: sourceGroupID > 0 ? 'move' : 'add', from_group_id: sourceGroupID, to_group_id: 101 }],
      subscriptions: [], api_keys: [], ...summaryExtras,
    }],
    relationship_fingerprint: 'v2:test', effects_fingerprint: 'sha256:effects', accounts_reviewed: true, generated_at: '2026-12-16T00:00:00Z',
  } as unknown as RelayPlanningPlan
}

const migrationSummary = {
  subscriptions: [{ user_id: 2, relay_user_id: 1002, action: 'remove', group_id: 20 }],
  api_keys: [{ user_id: 2, relay_user_id: 1002, action: 'move', count: 2, from_group_id: 20, to_group_id: 101 }],
}

function mountDialog(plan: RelayPlanningPlan) {
  return mount(RelayPlanDiffDialog, {
    props: { modelValue: true, plan, mapping, providers },
    global: { stubs: { teleport: true } },
  })
}

describe('RelayPlanDiffDialog Relay writes', () => {
  it('lists the subscription cancellation and API Key move a member joining from the unassigned tray causes', () => {
    const wrapper = mountDialog(planFor(20, migrationSummary))
    const writes = wrapper.get('[data-testid="diff-relay-writes"]').text()
    expect(writes).toContain('bob')
    expect(writes).toContain('取消订阅')
    expect(writes).toContain('Group Alpha')
    expect(writes).toContain('迁移 2 个 API Key')
  })

  it('labels a new member as migrating in from the source group instead of a plain add', () => {
    const wrapper = mountDialog(planFor(20, migrationSummary))
    const origin = wrapper.get('[data-testid="diff-member-origin-2"]').text()
    expect(origin).toContain('从「Group Alpha」迁入')
    expect(origin).toContain('取消')
  })

  it('lets the reviewer choose join-only and reports the choice to the page', async () => {
    const wrapper = mountDialog(planFor(20, migrationSummary))
    await wrapper.get('[data-testid="diff-member-source-2"]').setValue('0')
    expect(wrapper.emitted('set-member-source')).toEqual([[2, 0]])
  })

  it('states that a join-only member keeps every subscription and API Key', () => {
    const wrapper = mountDialog(planFor(0, {}))
    expect(wrapper.get('[data-testid="diff-member-origin-2"]').text()).toContain('仅加入')
    expect(wrapper.get('[data-testid="diff-relay-writes"]').text()).toContain('不取消订阅')
    expect(wrapper.get('[data-testid="diff-relay-writes"]').text()).toContain('不迁移 API Key')
    expect(wrapper.get('[data-testid="diff-member-source-2"]').element).toHaveProperty('value', '0')
  })
  it('uses the target preview for a pending move rather than guessing subscription or Key changes', () => {
    const current = planFor(0, {})
    const wrapper = mount(RelayPlanDiffDialog, {
      props: {
        modelValue: true, plan: current, mapping, providers,
        pendingTransfers: [{
          id: 'transfer', mode: 'move', userID: 2, userName: 'bob',
          sourceMappingID: 9, sourceMappingName: 'Alpha', sourceGroupIndex: 0, sourceGroupName: 'Group Alpha',
          targetMappingID: 10, targetMappingName: 'Beta', targetGroupIndex: 0, targetGroupID: 101, targetGroupName: 'Group Beta',
        }],
        transferSummaries: planFor(20, migrationSummary).target_summaries,
      },
      global: { stubs: { teleport: true } },
    })
    expect(wrapper.get('[data-testid="diff-relay-writes"]').text()).toContain('迁移 2 个 API Key')
  })

  it('keeps a migration distinct from a plain addition and permits switching back from join only', () => {
    const preview = planFor(0, {})
    preview.candidates[1].current_group_ids = [101]
    expect(mountDialog(preview).find('[data-testid="diff-member-source-2"]').exists()).toBe(false)
    preview.candidates[1].current_group_ids = [101, 20]
    const wrapper = mountDialog(preview)
    expect(wrapper.get('[data-testid="diff-member-source-2"]').attributes('aria-label')).toContain('bob')
    const migration = mountDialog(planFor(20, migrationSummary))
    expect(migration.get('[data-testid="diff-member-origin-2"]').element.parentElement?.textContent).not.toContain('新增')
  })
})
