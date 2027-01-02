import { clearBrowserSession, readBrowserSession, replaceBrowserSession, rotateBrowserSession } from '@/auth/browserSession'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { ElDialog, ElDrawer, ElMessage, ElMessageBox, ElTooltip } from 'element-plus'
import { CanceledError } from 'axios'
import client from '@/api/client'
import type { RelayPlanningAssignment } from '@/api/relayPlanning'
import RelayMappingRepairDialog from '@/components/admin/relay-planning/RelayMappingRepairDialog.vue'
import RelayPlanningView from '@/views/admin/RelayPlanningView.vue'
import { setLocale } from '@/i18n'

vi.mock('@/api/adminUsers', () => ({
  listAdminUserDepartmentOptions: vi.fn(),
  listAdminUserSubscriptionOptions: vi.fn(),
}))

vi.mock('@/api/relayPlanning', async (importOriginal) => ({
	...(await importOriginal<typeof import('@/api/relayPlanning')>()),
	adoptCurrentRelayAccounts: vi.fn(),
	confirmRelayPlanningRecovery: vi.fn(),
	executeRelayPlan: vi.fn(),
  executeRelayMappingRenewal: vi.fn(),
  executeRelayReplan: vi.fn(),
  listRelayGroupMappings: vi.fn(),
  previewRelayMappingRenewal: vi.fn(),
  previewRelayPlan: vi.fn(),
  previewRelayReplan: vi.fn(),
  previewRelayMappingRepair: vi.fn(),
  executeRelayMappingRepair: vi.fn(),
  previewRelayDepartmentOwnership: vi.fn(),
  saveRelayDepartmentOwnership: vi.fn(),
	previewRelayPlanningRecovery: vi.fn(),
	rebindRelayGroupMapping: vi.fn(),
	saveRelayDesiredAccounts: vi.fn(),
	searchRelayPlanningAccounts: vi.fn(),
	searchRelayPlanningUsers: vi.fn(),
}))

const longDepartmentPath = 'Engineering / Platform Infrastructure / Developer Experience / SDK Framework'

const plan = {
  provider_id: 7,
  department_id: 'dept-alpha',
  department_name: 'SDK Framework',
  platform: 'openai',
  template_group_id: 42,
  template_group_name: 'Group Alpha',
  source_group_id: 42,
  source_group_name: 'Group Alpha',
  weekly_cost_target: 2500,
  recommended_group_count: 1,
  group_count: 1,
  candidates: [{
    user_id: 1,
    relay_user_id: 101,
    username: 'alice',
    email: 'alice@example.com',
    department: { external_id: 'dept-alpha', name: 'SDK Framework', display_path: longDepartmentPath },
    range_cost: 1200,
    range_tokens: 100,
    usage_known: true,
    range_requests: 2400,
    peak_hour_requests: 90000,
    rpm_peak: 1500,
    global_token_rank: 1,
    migratable_key_count: 1,
    source_member: true,
    can_add: true,
    selected: true,
    eligible: true,
		can_retain: false,
		disposition: 'migration',
  }],
	assignments: [{
    index: 0,
    total_cost: 1200,
    peak_rpm_sum: 1500,
    user_ids: [1],
    target_group_name: 'SDK Framework-openai-01',
		desired_accounts: [{ account_id: 11, priority: 1 }],
		accounts: [{ id: 11, name: 'Account Alpha', platform: 'openai', type: 'oauth', status: 'active', schedulable: true, priority: 1 }],
	}],
	target_summaries: [{
		index: 0,
		target_group_id: 101,
		target_group_name: 'SDK Framework-openai-01',
		accounts: [
			{ account_id: 11, action: 'add', new_priority: 1 },
			{ account_id: 12, action: 'remove', old_priority: 1 },
			{ account_id: 13, action: 'reorder', old_priority: 2, new_priority: 1 },
		],
		members: [{ user_id: 1, relay_user_id: 101, action: 'move', from_group_id: 42, to_group_id: 101 }],
		subscriptions: [
			{ user_id: 1, relay_user_id: 101, action: 'add', group_id: 101 },
			{ user_id: 1, relay_user_id: 101, action: 'remove', group_id: 42 },
		],
		api_keys: [{ user_id: 1, relay_user_id: 101, action: 'move', count: 1, from_group_id: 42, to_group_id: 101 }],
	}],
	relationship_fingerprint: 'v1:preview-fingerprint',
	accounts_reviewed: true,
	generated_at: '2026-08-19T00:00:00Z',
}

const renewalPreview = {
	mapping_id: 9,
	provider_id: 7,
	platform: 'openai',
	renewal_days: 365,
	members: [
		{ user_id: 1, relay_user_id: 101, subscription_id: 301, username: 'alice', email: 'alice@example.com', expected_target_group_id: 201, expected_target_group_name: 'Group Active', status: 'active', current_expiry: '2026-09-01T00:00:00Z', planned_action: 'extend', resulting_expiry: '2027-09-01T00:00:00Z', drift: [{ group_id: 999, group_name: 'Group Drift', status: 'active', expires_at: '2026-09-01T00:00:00Z' }] },
		{ user_id: 2, relay_user_id: 102, subscription_id: 302, username: 'bob', email: 'bob@example.org', expected_target_group_id: 202, expected_target_group_name: 'Group Expired', status: 'expired', current_expiry: '2026-08-01T00:00:00Z', planned_action: 'renew', resulting_expiry: '2027-08-24T00:00:00Z' },
		{ user_id: 3, relay_user_id: 103, subscription_id: 303, username: 'carol', email: 'carol@example.net', expected_target_group_id: 203, expected_target_group_name: 'Group Gamma', status: 'active', current_expiry: '2026-10-01T00:00:00Z', planned_action: 'extend', resulting_expiry: '2027-10-01T00:00:00Z' },
		{ user_id: 4, relay_user_id: 104, subscription_id: 304, username: 'dana', email: 'dana@example.edu', expected_target_group_id: 204, expected_target_group_name: 'Group Suspended', status: 'suspended', current_expiry: '2026-10-01T00:00:00Z', planned_action: 'skip', blocked_reason: 'Preserve suspension', resulting_expiry: '2026-10-01T00:00:00Z' },
	],
	generated_at: '2026-08-24T00:00:00Z',
	relationship_fingerprint: 'v2:renewal-preview-fingerprint',
}

const renewalMapping = {
	id: 9,
	provider_id: 7,
	department_id: 'dept-alpha',
	department_name: 'SDK Framework',
	platform: 'openai',
	template_group_id: 42,
	template_group_name: 'Group Alpha',
	source_group_id: 0,
	source_group_name: '',
	group_ids: [201, 202, 203, 204],
	status: 'active',
	weekly_cost_target: 2500,
	member_assignments: { '1': 201, '2': 202, '3': 203, '4': 204 },
	account_management_initialized: false,
	desired_accounts: {},
	account_pools: [],
	updated_at: '2026-08-24T00:00:00Z',
}

const existingMapping = {
	id: 9,
	provider_id: 7,
	department_id: 'dept-alpha',
	department_name: 'SDK Framework',
	platform: 'openai',
	template_group_id: 42,
	template_group_name: 'Group Alpha',
	source_group_id: 42,
	source_group_name: 'Group Alpha',
	group_ids: [101],
	status: 'active',
	weekly_cost_target: 2500,
	member_assignments: { '1': 101 },
	member_sources: { '1': 42 },
	account_management_initialized: true,
	desired_accounts: {},
	account_pools: [],
	updated_at: '2026-08-31T00:00:00Z',
}

const interruptedOperation = {
	id: 77,
	lifecycle: 'interrupted',
	supported_directions: ['resume', 'restore'],
	affected_mapping_ids: [9],
	attempt_count: 1,
	steps: [{ id: 1, step_key: 'target:0:api-keys:101:42:12345678901234567890', action: 'move', relationship_type: 'api_keys', lifecycle: 'dispatched', reviewed_resource_ids: [501], resume_supported: true, restore_supported: true }],
}

const recoveryPreview = {
	operation: interruptedOperation,
	direction: 'resume',
	baseline_revisions: { '9': 1 },
	relationship_fingerprint: 'sha256:recovery-preview',
	resume_only: false,
	observed_facts: [],
}

function existingMappingConflict() {
	return {
		response: { status: 409, data: { details: { error_code: 'existing_mapping', mapping_id: 9 } } },
	}
}

const mountedWrappers = new Set<VueWrapper>()

async function mountView(initialMappings: any[] = [], wide = false, previewPlan = plan) {
	if (!window.location.search.includes('view=')) window.history.replaceState({}, '', '/?view=list')
	const mediaQuery = {
		matches: wide,
		media: '(min-width: 1280px)',
		addEventListener: vi.fn(),
		removeEventListener: vi.fn(),
		addListener: vi.fn(),
		removeListener: vi.fn(),
	}
	const matchMedia = vi.fn(() => mediaQuery)
	Object.defineProperty(window, 'matchMedia', { configurable: true, value: matchMedia })
  const adminUsers = await import('@/api/adminUsers') as any
  const relayPlanning = await import('@/api/relayPlanning') as any
  adminUsers.listAdminUserDepartmentOptions.mockResolvedValue({
    data: { data: { items: [{ external_id: 'dept-alpha', name: 'SDK Framework', display_path: 'Engineering / SDK Framework' }] } },
  })
  adminUsers.listAdminUserSubscriptionOptions.mockResolvedValue({
    data: { data: { providers: [{ id: 7, name: 'relay', display_name: 'Relay', groups: [{ group_id: '42', group_name: 'Group Alpha', platform: 'openai' }] }] } },
  })
	relayPlanning.listRelayGroupMappings.mockResolvedValue({ data: { data: { items: initialMappings } } })
	relayPlanning.previewRelayMappingRenewal.mockImplementation((_id: number, data: { renewal_days: number }) => Promise.resolve({ data: { data: structuredClone({ ...renewalPreview, renewal_days: data.renewal_days }) } }))
	relayPlanning.previewRelayPlanningRecovery.mockImplementation((_id: number, direction: 'resume' | 'restore') => Promise.resolve({ data: { data: structuredClone({ ...recoveryPreview, direction }) } }))
	relayPlanning.confirmRelayPlanningRecovery.mockResolvedValue({ data: { data: { operation_id: 77, direction: 'resume', lifecycle: 'applied', attempt_id: 2 } } })
  relayPlanning.previewRelayPlan.mockResolvedValue({ data: { data: structuredClone(previewPlan) } })
	relayPlanning.searchRelayPlanningUsers.mockResolvedValue({
    data: { data: { items: [], total: 0, page: 1, page_size: 20 } },
	})
	relayPlanning.searchRelayPlanningAccounts.mockResolvedValue({ data: { data: { items: [], total: 0, page: 1, page_size: 20 } } })

  const wrapper = mount(RelayPlanningView, {
    global: {
      stubs: {
        teleport: true,
        AppLayout: { template: '<div><slot /></div>' },
        ElFormItem: { props: ['label'], template: '<label>{{ label }}<slot /></label>' },
        ElSelect: {
          name: 'ElSelect',
          props: ['modelValue'],
          emits: ['update:modelValue', 'change'],
          template: '<select :value="modelValue" @change="$emit(\'update:modelValue\', $event.target.value); $emit(\'change\', $event.target.value)"><slot /></select>',
        },
        ElOption: { props: ['label', 'value'], template: '<option :value="value">{{ label }}</option>' },
        ElInputNumber: {
          props: ['modelValue'],
		  emits: ['update:modelValue', 'change'],
		  template: '<input type="number" :value="modelValue" @input="$emit(\'update:modelValue\', Number($event.target.value))" @change="$emit(\'change\', Number($event.target.value))">',
        },
				ElPagination: {
					props: ['currentPage', 'pageSize', 'total'],
					emits: ['current-change'],
					template: '<button v-bind="$attrs" @click="$emit(\'current-change\', currentPage + 1)"></button>',
				},
      },
    },
  })
  mountedWrappers.add(wrapper)
  await flushPromises()
  return { wrapper, relayPlanning, matchMedia }
}

function mappingWithWarnings(warnings: string[]) {
	return {
		id: 9,
		provider_id: 7,
		department_id: 'dept-alpha',
		department_name: 'SDK Framework',
		platform: 'openai',
		template_group_id: 42,
		template_group_name: 'Group Alpha',
		source_group_id: 0,
		source_group_name: '',
		group_ids: [101, 102],
		status: 'active',
		weekly_cost_target: 2500,
		account_management_initialized: true,
		desired_accounts: {},
		account_pools: [],
		warnings,
		updated_at: '2026-08-20T00:00:00Z',
	}
}

async function selectPlanningDepartment(wrapper: ReturnType<typeof mount>, departmentID = 'dept-alpha') {
  const picker = wrapper.get('[data-testid="department-select"]')
  await picker.get('[data-testid="admin-department-picker-trigger"]').trigger('click')
  await flushPromises()
  await picker.get(`[data-testid="admin-department-picker-option-${departmentID}"]`).trigger('click')
  await flushPromises()
}

async function fillAndPreview(wrapper: ReturnType<typeof mount>) {
  await selectPlanningDepartment(wrapper)
  await wrapper.get('[data-testid="platform-select"]').setValue('openai')
  await flushPromises()
  await wrapper.get('[data-testid="template-group-select"]').setValue('42')
  await wrapper.get('[data-testid="source-group-select"]').setValue('42')
  await wrapper.get('[data-testid="cost-target-input"]').setValue(2500)
  await flushPromises()
  await wrapper.get('[data-testid="preview-allocation"]').trigger('click')
  await flushPromises()
}

function deferredValue<T>() {
	let resolve!: (value: T) => void
	let reject!: (error: Error) => void
	const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej })
	return { promise, resolve, reject }
}

function treeMapping(id: number, name: string) {
	return {
		...structuredClone(existingMapping),
		id,
		department_id: `dept-${id}`,
		department_name: name,
		group_ids: [id + 92],
		member_assignments: id === 9 ? { '1': 101 } : {},
	}
}

function treePlanResponse(mapping: Pick<ReturnType<typeof treeMapping>, 'id' | 'department_id' | 'department_name' | 'group_ids'>, assignments?: RelayPlanningAssignment[]) {
	const name = `${mapping.department_name} Group`
	return { data: { data: structuredClone({
		...plan,
		department_id: mapping.department_id,
		department_name: mapping.department_name,
		mapping_id: mapping.id,
		relationship_fingerprint: `fixture-${mapping.id}`,
		candidates: mapping.id === 9 ? plan.candidates : [],
		assignments: assignments?.map((item) => ({ ...item, current_target_group_name: item.target_group_id ? name : undefined })) ?? [{
			...plan.assignments[0], target_group_id: mapping.group_ids[0], target_group_name: name,
			current_target_group_name: name, user_ids: mapping.id === 9 ? [1] : [],
		}],
	}) } }
}

function treeButton(wrapper: Pick<ReturnType<typeof mount>, 'findAll'>, label: RegExp) {
	const button = wrapper.findAll('button').find((item) => label.test(item.text()))
	if (!button) throw new Error(`Missing button ${label}`)
	return button
}

// Exercise the same in-flight requests as a deliberate hover, independently
// of how many other mappings the workbench warms up automatically.
async function hoverTreeFixtureGroup(wrapper: ReturnType<typeof mount>, mappingID: number) {
	vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
	try {
		await wrapper.get(`[data-testid="tree-group-${mappingID}-0"]`).trigger('mouseenter')
		await vi.advanceTimersByTimeAsync(250)
	} finally {
		vi.useRealTimers()
	}
}

async function renameTreeFixtureGroup(wrapper: ReturnType<typeof mount>, mappingID: number, name: string) {
	await wrapper.get(`[data-testid="tree-group-rename-trigger-${mappingID}-0"]`).trigger('click')
	const input = wrapper.get(`[data-testid="tree-group-rename-${mappingID}-0"]`)
	await input.setValue(name)
	await input.trigger('keydown.enter')
}

describe('RelayPlanningView', () => {
  afterEach(() => {
    for (const wrapper of mountedWrappers) {
      if (wrapper.exists()) wrapper.unmount()
    }
    mountedWrappers.clear()
  })

  beforeEach(() => {
		vi.restoreAllMocks()
		vi.resetAllMocks()
	})

	it('uses the shared wide-content breakpoint for mutually exclusive table layouts', async () => {
		const { wrapper, matchMedia } = await mountView([], true)
		await fillAndPreview(wrapper)

		expect(matchMedia).toHaveBeenCalledWith('(min-width: 1280px)')
		expect(wrapper.find('[data-testid="candidate-table-layout"]').exists()).toBe(true)
		expect(wrapper.find('[data-testid="candidate-card-layout"]').exists()).toBe(false)
	})

	it.each([
		{ wide: false, layout: 'candidate-card-layout' },
		{ wide: true, layout: 'candidate-table-layout' },
	])('renders reviewed candidate dispositions in the $layout', async ({ wide, layout }) => {
		const dispositionPlan = structuredClone({
			...plan,
			candidates: [
				{ ...plan.candidates[0], can_retain: true, disposition: 'retained', source_group_id: 42, warnings: undefined },
				{ ...plan.candidates[0], user_id: 2, relay_user_id: 102, username: 'bob', email: 'bob@example.org', disposition: 'target_only', source_member: false, source_group_id: 0 },
				{ ...plan.candidates[0], user_id: 3, relay_user_id: 103, username: 'carol', email: 'carol@example.net', disposition: 'migration', warnings: ['no migratable AE-managed API key'] },
				{ ...plan.candidates[0], user_id: 4, relay_user_id: 104, username: 'dana', email: 'dana@example.edu', disposition: 'available', selected: false, eligible: false },
				{ ...plan.candidates[0], user_id: 5, relay_user_id: 0, username: 'erin', email: 'erin@example.com', can_add: false, disposition: 'excluded', selected: false, eligible: false },
			],
			assignments: [{ ...plan.assignments[0], user_ids: [1, 2, 3] }],
		})
		const { wrapper, relayPlanning } = await mountView([], wide)
		relayPlanning.previewRelayPlan.mockResolvedValue({ data: { data: dispositionPlan } })

		await fillAndPreview(wrapper)

		expect(wrapper.get(`[data-testid="${layout}"]`).text()).toContain('Retain existing binding')
		expect(wrapper.get(`[data-testid="${layout}"]`).text()).toContain('Add target binding')
		expect(wrapper.get(`[data-testid="${layout}"]`).text()).toContain('Migrate binding')
		expect(wrapper.get(`[data-testid="${layout}"]`).text()).toContain('Available for assignment')
		expect(wrapper.get(`[data-testid="${layout}"]`).text()).toContain('Excluded')
		expect(wrapper.get('[data-testid="candidate-source-1"]').text()).toBe('Retain existing binding')
		expect(wrapper.get(`[data-testid="${layout}"]`).find('[data-testid="candidate-warning-1"]').exists()).toBe(false)
		expect(wrapper.get(`[data-testid="${layout}"]`).get('[data-testid="candidate-warning-3"]').text()).toBe('No migratable AI Efficiency-managed API key')
	})

	it.each([
		{ wide: false, layout: 'candidate-card-layout' },
		{ wide: true, layout: 'candidate-table-layout' },
	])('renders all department membership dispositions in the $layout', async ({ wide, layout }) => {
		const previewPlan: any = structuredClone(plan)
		previewPlan.candidates = [
			{ userID: 1, username: 'selected', email: 'selected@example.com' },
			{ userID: 2, username: 'descendant', email: 'descendant@example.org' },
			{ userID: 3, username: 'outside', email: 'outside@example.net', warning: 'user is not in the selected department' },
			{ userID: 4, username: 'multiple', email: 'multiple@example.edu', warning: 'user belongs to multiple departments' },
		].map((item) => ({
			...structuredClone(plan.candidates[0]),
			user_id: item.userID,
			relay_user_id: 100 + item.userID,
			username: item.username,
			email: item.email,
			selected: item.userID === 1,
			warnings: item.warning ? [item.warning] : undefined,
		}))
		const { wrapper } = await mountView([], wide, previewPlan)
		await fillAndPreview(wrapper)

		const candidateLayout = wrapper.get(`[data-testid="${layout}"]`)
		expect(candidateLayout.find('[data-testid="candidate-warning-1"]').exists()).toBe(false)
		expect(candidateLayout.find('[data-testid="candidate-warning-2"]').exists()).toBe(false)
		expect(candidateLayout.get('[data-testid="candidate-warning-3"]').text()).toBe('User is not in the selected department')
		expect(candidateLayout.get('[data-testid="candidate-warning-4"]').text()).toBe('User belongs to multiple departments')
	})

	it('opens the renewal drawer while waiting and ignores a late preview after switching plans', async () => {
		const pending = deferredValue<unknown>()
		const next = { ...renewalMapping, id: 10, department_name: 'Department Beta' }
		const { wrapper, relayPlanning } = await mountView([renewalMapping, next])
		relayPlanning.previewRelayMappingRenewal.mockReturnValueOnce(pending.promise)
			.mockResolvedValueOnce({ data: { data: { ...renewalPreview, mapping_id: 10, members: [renewalPreview.members[1]] } } })
		const launch = wrapper.get('[data-testid="renew-mapping-9"]')
		await launch.trigger('click')
		await launch.trigger('click')
		await flushPromises()
		expect(relayPlanning.previewRelayMappingRenewal).toHaveBeenCalledTimes(1)
		expect(wrapper.get('[data-testid="renewal-loading"]').text()).toContain('SDK Framework')
		expect(wrapper.find('[data-testid="renewal-selected-count"]').exists()).toBe(false)
		expect(wrapper.get('[data-testid="confirm-renewal"]').attributes('disabled')).toBeDefined()
		await wrapper.get('[data-testid="close-renewal"]').trigger('click')
		expect(relayPlanning.previewRelayMappingRenewal.mock.calls[0][2].aborted).toBe(true)
		await wrapper.get('[data-testid="renew-mapping-10"]').trigger('click')
		await flushPromises()
		pending.resolve({ data: { data: renewalPreview } })
		await flushPromises()
		expect(wrapper.find('[data-testid="renewal-member-1"]').exists()).toBe(false)
		expect(wrapper.get('[data-testid="renewal-member-2"]').text()).toContain('Group Expired')
		expect(relayPlanning.executeRelayMappingRenewal).not.toHaveBeenCalled()
	})

	it('discards a tree renewal request when selecting a different plan and never displays the old response', async () => {
		window.history.replaceState({}, '', '/?view=tree')
		const first = treeMapping(9, 'Team Alpha')
		const second = treeMapping(10, 'Team Beta')
		const pending = deferredValue<unknown>()
		const { wrapper, relayPlanning } = await mountView([first, second])
		try {
			relayPlanning.previewRelayReplan.mockImplementation(async (id: number) => treePlanResponse(id === 9 ? first : second))
			relayPlanning.previewRelayMappingRenewal.mockReturnValueOnce(pending.promise)
			await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
			await flushPromises()
			await wrapper.get('[data-testid="tree-renew"]').trigger('click')
			await flushPromises()
			expect(wrapper.get('[data-testid="renewal-loading"]').text()).toContain('Team Alpha')
			await wrapper.get('[data-testid="tree-group-head-10-0"]').trigger('click')
			await flushPromises()
			expect(relayPlanning.previewRelayMappingRenewal.mock.calls[0][2].aborted).toBe(true)
			pending.resolve({ data: { data: renewalPreview } })
			await flushPromises()
			expect(wrapper.find('[data-testid="renewal-member-1"]').exists()).toBe(false)
			expect(wrapper.get('[data-testid="relay-tree-inspector"]').text()).toContain('Team Beta')
			expect(relayPlanning.executeRelayMappingRenewal).not.toHaveBeenCalled()
		} finally {
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it('accepts only the latest term, coalesces repeated previews and blocks renewal on a failed read', async () => {
		const { wrapper, relayPlanning } = await mountView([renewalMapping])
		await wrapper.get('[data-testid="renew-mapping-9"]').trigger('click')
		await flushPromises()
		await wrapper.get('[data-testid="renewal-member-2"]').find('input').setValue(false)
		const first = deferredValue<unknown>()
		const second = deferredValue<unknown>()
		relayPlanning.previewRelayMappingRenewal.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise)
		const term = wrapper.get('[data-testid="renewal-days-input"]')
		await term.setValue(90)
		await term.trigger('change')
		expect(relayPlanning.previewRelayMappingRenewal).toHaveBeenCalledTimes(2)
		expect(wrapper.find('[data-testid="renewal-member-1"]').exists()).toBe(false)
		expect(wrapper.get('[data-testid="confirm-renewal"]').attributes('disabled')).toBeDefined()
		await term.setValue(30)
		expect(relayPlanning.previewRelayMappingRenewal.mock.calls[1][2].aborted).toBe(true)
		second.reject(new Error('Read unavailable'))
		first.resolve({ data: { data: { ...renewalPreview, renewal_days: 90 } } })
		await flushPromises()
		expect((term.element as HTMLInputElement).value).toBe('30')
		expect(wrapper.get('[data-testid="renewal-preview-error"]').text()).toContain('Read unavailable')
		await wrapper.get('[data-testid="confirm-renewal"]').trigger('click')
		expect(relayPlanning.executeRelayMappingRenewal).not.toHaveBeenCalled()
		await wrapper.get('[data-testid="retry-renewal-preview"]').trigger('click')
		await flushPromises()
		expect(relayPlanning.previewRelayMappingRenewal).toHaveBeenCalledTimes(4)
		expect(wrapper.find('[data-testid="renewal-preview-error"]').exists()).toBe(false)
		expect((wrapper.get('[data-testid="renewal-member-2"] input').element as HTMLInputElement).checked).toBe(false)
		expect(wrapper.get('[data-testid="confirm-renewal"]').attributes('disabled')).toBeUndefined()
	})

	it.each([false, true])('allows renewal of unaffected members despite subscription drift (wide: %s)', async (wide) => {
		const mapping = {
			...renewalMapping, alignment: 'drifted',
			alignment_issues: [
				{ kind: 'extra', user_id: 1, group_ids: [202], message: 'Extra' },
				{ kind: 'unmanaged', group_ids: [202], message: 'Unmanaged' },
				{ kind: 'group_unavailable', group_ids: [204], message: 'Unavailable' },
				{ kind: 'missing', user_id: 3, group_ids: [203], message: 'Missing' },
			],
		}
		const { wrapper, relayPlanning } = await mountView([mapping], wide)
		const preview = { ...renewalPreview, members: renewalPreview.members.map((item) => {
			if (item.user_id === 1) return { ...item, planned_action: 'skip', blocked_reason: 'Extra subscription' }
			if (item.user_id === 3) return { ...item, planned_action: 'skip', status: 'missing', blocked_reason: 'Repair missing subscription first' }
			return item
		}) }
		relayPlanning.previewRelayMappingRenewal.mockResolvedValueOnce({ data: { data: preview } })
		const button = wrapper.get('[data-testid="renew-mapping-9"]')
		expect(button.attributes('disabled')).toBeUndefined()
		await button.trigger('click')
		await flushPromises()
		expect(wrapper.get('[data-testid="renewal-selected-count"]').text()).toContain('1')
		const blocked = wrapper.get('[data-testid="renewal-blocked-count"]')
		expect(blocked.text()).toContain('3')
		const firstSkipped = wrapper.get('[data-testid="renewal-member-1"]').element as HTMLElement
		firstSkipped.scrollIntoView = vi.fn()
		await blocked.trigger('click')
		expect(firstSkipped.scrollIntoView).toHaveBeenCalledOnce()
		for (const id of [1, 3, 4]) {
			const input = wrapper.get(`[data-testid="renewal-member-${id}"] input`).element as HTMLInputElement
			expect(input.disabled).toBe(true)
			expect(input.checked).toBe(false)
		}
		expect(wrapper.get('[data-testid="renewal-member-1"]').text()).toContain('Extra subscription')
		expect(wrapper.get('[data-testid="renewal-member-3"]').text()).toContain('Repair missing subscription first')
		relayPlanning.executeRelayMappingRenewal.mockReturnValueOnce(deferredValue().promise)
		const confirm = wrapper.get('[data-testid="confirm-renewal"]')
		await Promise.all([confirm.trigger('click'), confirm.trigger('click')])
		expect(relayPlanning.executeRelayMappingRenewal).toHaveBeenCalledExactlyOnceWith(9, expect.objectContaining({
			members: [{ user_id: 2, relay_user_id: 102, subscription_id: 302, target_group_id: 202, planned_action: 'renew' }],
		}))
		wrapper.unmount()
	})

	it.each(['operating', 'unknown', 'drifted'])('keeps renewal locked for %s when drift is not member-specific', async (alignment) => {
		const { wrapper, relayPlanning } = await mountView([{
			...renewalMapping, alignment, alignment_issues: [{ kind: 'mapping', group_ids: [], message: 'Department not found' }],
		}])
		const button = wrapper.get('[data-testid="renew-mapping-9"]')
		expect(button.attributes('disabled')).toBeDefined()
		await button.trigger('click')
		expect(relayPlanning.previewRelayMappingRenewal).not.toHaveBeenCalled()
	})

	it('previews managed subscription renewal from both responsive mapping layouts', async () => {
		const mapping = structuredClone(renewalMapping)
		const { wrapper, relayPlanning } = await mountView([mapping])

		expect(wrapper.find('[data-testid="mapping-card-layout"]').exists()).toBe(true)
		await wrapper.get('[data-testid="renew-mapping-9"]').trigger('click')
		await flushPromises()

		expect(relayPlanning.previewRelayMappingRenewal).toHaveBeenCalledWith(9, { renewal_days: 365 }, expect.any(AbortSignal))
		const drawer = wrapper.findAllComponents(ElDrawer).find((item) => item.props('modelValue') === true)
		expect(drawer?.props('modelValue')).toBe(true)
		expect(drawer?.props('direction')).toBe('rtl')
		expect(wrapper.get('[data-testid="renewal-selected-count"]').text()).toContain('3')
		for (const userID of [1, 2, 3]) {
			expect((wrapper.get(`[data-testid="renewal-member-${userID}"]`).find('input').element as HTMLInputElement).checked).toBe(true)
		}
		expect(wrapper.text()).toContain('Group Active')
		expect(wrapper.text()).toContain('Extend')
		expect(wrapper.text()).toContain('Expired')
		expect(wrapper.text()).toContain('Renew')
		expect(wrapper.get('[data-testid="renewal-member-4"] input').attributes('disabled')).toBeDefined()
		expect(wrapper.text()).toContain('Suspended')
		expect(wrapper.text()).toContain('Skip')
		expect(wrapper.text()).toContain('Group Drift')
		expect(wrapper.get('[data-testid="renewal-current-expiry-1"]').text()).toContain('2026')
		expect(wrapper.get('[data-testid="renewal-resulting-expiry-1"]').text()).toContain('2027')

		await wrapper.get('[data-testid="renewal-member-2"]').find('input').setValue(false)
		expect(wrapper.get('[data-testid="renewal-selected-count"]').text()).toContain('2')
		const term = wrapper.get('[data-testid="renewal-days-input"]')
		await term.setValue(30)
		await term.trigger('change')
		await flushPromises()
		expect(relayPlanning.previewRelayMappingRenewal).toHaveBeenLastCalledWith(9, { renewal_days: 30 }, expect.any(AbortSignal))
		expect((wrapper.get('[data-testid="renewal-member-2"]').find('input').element as HTMLInputElement).checked).toBe(false)
		expect(relayPlanning.executeRelayPlan).not.toHaveBeenCalled()
		expect(relayPlanning.executeRelayReplan).not.toHaveBeenCalled()

		wrapper.unmount()
		const wide = await mountView([mapping], true)
		expect(wide.wrapper.find('[data-testid="mapping-table-layout"]').exists()).toBe(true)
		expect(wide.wrapper.find('[data-testid="renew-mapping-9"]').exists()).toBe(true)
	})

	it.each(['network', 'server', 'partial'])('treats an unconfirmed renewal as read-only and reloads live expiries without resending (%s)', async outcome => {
		const { wrapper, relayPlanning } = await mountView([renewalMapping])
		await wrapper.get('[data-testid="renew-mapping-9"]').trigger('click')
		await flushPromises()
		if (outcome === 'partial') {
			relayPlanning.executeRelayMappingRenewal.mockImplementationOnce(async (_id: number, request: {operation_key: string}) => ({
				data: { data: { mapping_id: 9, renewal_days: 365, operation_key: request.operation_key, members: [] } },
			}))
		} else {
			relayPlanning.executeRelayMappingRenewal.mockRejectedValueOnce(outcome === 'server' ? { response: { status: 502 } } : { code: 'ERR_NETWORK' })
		}
		const pending = deferredValue<unknown>()
		relayPlanning.previewRelayMappingRenewal.mockReturnValueOnce(pending.promise)
		await wrapper.get('[data-testid="confirm-renewal"]').trigger('click')
		await flushPromises()
		expect(wrapper.get('[data-testid="renewal-review-alert"]').text()).toContain('unconfirmed')
		expect(wrapper.get('[data-testid="renewal-loading"]').text()).toContain('SDK Framework')
		expect(wrapper.find('[data-testid="confirm-renewal"]').exists()).toBe(false)
		expect(wrapper.find('[data-testid="renewal-current-expiry-1"]').exists()).toBe(false)
		expect(relayPlanning.previewRelayMappingRenewal).toHaveBeenLastCalledWith(
			9, { renewal_days: 365, refresh: true }, expect.any(AbortSignal),
		)
		pending.resolve({ data: { data: { ...renewalPreview, observed_at: '2026-08-25T00:00:00Z',
			members: [{ ...renewalPreview.members[0], current_expiry: '2027-09-01T00:00:00Z' }],
		} } })
		await flushPromises()
		expect(wrapper.get('[data-testid="renewal-current-expiry-1"]').text()).toContain('2027')
		expect(wrapper.get('[data-testid="renewal-observed"]').text()).toContain('2026')
		expect(wrapper.find('[data-testid="renewal-resulting-expiry-1"]').exists()).toBe(false)
		expect(wrapper.find('[data-testid="confirm-renewal"]').exists()).toBe(false)
		expect(wrapper.find('[data-testid="retry-renewal-failures"]').exists()).toBe(false)
		expect(relayPlanning.executeRelayMappingRenewal).toHaveBeenCalledTimes(1)
	})

	it.each([
		{ cause: 'rebound user', change: { relay_user_id: 901 } },
		{ cause: 'replaced subscription', change: { subscription_id: 999 } },
		{ cause: 'unknown subscription', change: { subscription_id: undefined } },
		{ cause: 'changed target', change: { expected_target_group_id: 999 } },
		{ cause: 'newly blocked subscription', change: { planned_action: 'skip', blocked_reason: 'Subscription paused' } },
		{ cause: 'legacy receipt', change: {} },
	])('protects a failed renewal from retry against a $cause', async ({ cause, change }) => {
		const { wrapper, relayPlanning } = await mountView([renewalMapping])
		const members = renewalPreview.members.slice(0, 2).map(m => ({ ...m, subscription_id: m.user_id + 300 }))
		relayPlanning.previewRelayMappingRenewal.mockResolvedValueOnce({ data: { data: { ...renewalPreview, members } } })
		relayPlanning.executeRelayMappingRenewal.mockImplementationOnce(async (_id: number, request: { operation_key: string }) => ({
			data: { data: {
				mapping_id: 9, renewal_days: 365, operation_key: request.operation_key,
				members: [
					{ user_id: 1, relay_user_id: 101, subscription_id: cause === 'legacy receipt' ? undefined : 301, target_group_id: 201, action: 'extend', status: 'failed' },
					{ user_id: 2, relay_user_id: 102, subscription_id: 302, target_group_id: 202, action: 'renew', status: 'failed' },
				],
				preview: { ...renewalPreview, members: [{ ...members[0], ...change }, members[1]], relationship_fingerprint: 'fresh' },
			} },
		}))
		await wrapper.get('[data-testid="renew-mapping-9"]').trigger('click')
		await flushPromises()
		await wrapper.get('[data-testid="confirm-renewal"]').trigger('click')
		await flushPromises()
		expect(wrapper.get('[data-testid="renewal-retry-blocked"]').text()).toContain('Review')
		expect(wrapper.find('[data-testid="renewal-resulting-expiry-1"]').exists()).toBe(false)
		expect(relayPlanning.executeRelayMappingRenewal.mock.calls[0][1].members[0]).toMatchObject({ relay_user_id: 101, subscription_id: 301 })
		relayPlanning.executeRelayMappingRenewal.mockReturnValueOnce(deferredValue().promise)
		await wrapper.get('[data-testid="retry-renewal-failures"]').trigger('click')
		expect(relayPlanning.executeRelayMappingRenewal.mock.calls[1][1].members).toEqual([
			{ user_id: 2, relay_user_id: 102, subscription_id: 302, target_group_id: 202, planned_action: 'renew' },
		])
		wrapper.unmount()
	})

	it('stops offering a renewal retry when the refreshed review replaced the failed subscription', async () => {
		const { wrapper, relayPlanning } = await mountView([renewalMapping])
		const member = { ...renewalPreview.members[0], subscription_id: 301 }
		const preview = { ...renewalPreview, members: [member] }
		relayPlanning.previewRelayMappingRenewal.mockResolvedValueOnce({ data: { data: preview } })
		relayPlanning.executeRelayMappingRenewal.mockImplementationOnce(async (_id: number, request: { operation_key: string }) => ({
			data: { data: {
				mapping_id: 9, renewal_days: 365, operation_key: request.operation_key,
				members: [{ user_id: 1, relay_user_id: 101, subscription_id: 301, target_group_id: 201, action: 'extend', status: 'failed' }],
				preview,
			} },
		})).mockRejectedValueOnce({ response: { status: 409, data: { details: {
			error_code: 'stale_relay_plan', refreshed_preview: { ...preview, members: [{ ...member, subscription_id: 999 }] },
		} } } })
		await wrapper.get('[data-testid="renew-mapping-9"]').trigger('click')
		await flushPromises()
		await wrapper.get('[data-testid="confirm-renewal"]').trigger('click')
		await flushPromises()
		await wrapper.get('[data-testid="retry-renewal-failures"]').trigger('click')
		await flushPromises()
		expect(wrapper.find('[data-testid="retry-renewal-failures"]').exists()).toBe(false)
		expect(wrapper.get('[data-testid="renewal-retry-blocked"]').text()).toContain('Review')
		expect(wrapper.text()).not.toContain('confirm again')
		expect(relayPlanning.executeRelayMappingRenewal).toHaveBeenCalledTimes(2)
	})

	it('confirms renewal and retries only failed members with the same operation key', async () => {
		const { wrapper, relayPlanning } = await mountView([structuredClone(renewalMapping)])
		const afterExecution = structuredClone({ ...renewalPreview, relationship_fingerprint: 'v2:after-execution' })
		relayPlanning.executeRelayMappingRenewal
			.mockImplementationOnce((_id: number, request: any) => Promise.resolve({ data: { data: {
				mapping_id: 9,
				renewal_days: 365,
				operation_key: request.operation_key,
				members: [
					{ user_id: 1, relay_user_id: 101, subscription_id: 301, target_group_id: 201, action: 'extend', status: 'succeeded' },
					{ user_id: 2, relay_user_id: 102, subscription_id: 302, target_group_id: 202, action: 'renew', status: 'failed', error: 'synthetic timeout' },
					{ user_id: 3, relay_user_id: 103, subscription_id: 303, target_group_id: 203, action: 'extend', status: 'failed', error: 'synthetic failure' },
				],
				preview: afterExecution,
			} } }))
			.mockImplementationOnce((_id: number, request: any) => Promise.resolve({ data: { data: {
				mapping_id: 9,
				renewal_days: 365,
				operation_key: request.operation_key,
				members: [
					{ user_id: 2, relay_user_id: 102, subscription_id: 302, target_group_id: 202, action: 'renew', status: 'succeeded' },
					{ user_id: 3, relay_user_id: 103, subscription_id: 303, target_group_id: 203, action: 'extend', status: 'succeeded' },
				],
				preview: { ...afterExecution, relationship_fingerprint: 'v2:after-retry' },
			} } }))
			.mockImplementationOnce((_id: number, request: any) => Promise.resolve({ data: { data: {
				mapping_id: 9,
				renewal_days: 365,
				operation_key: request.operation_key,
				members: request.members.map((m: { user_id: number; target_group_id: number; planned_action: string }) =>
					({ ...m, action: m.planned_action, status: 'succeeded' })),
				preview: renewalPreview,
			} } }))

		await wrapper.get('[data-testid="renew-mapping-9"]').trigger('click')
		await flushPromises()
		await wrapper.get('[data-testid="confirm-renewal"]').trigger('click')
		await flushPromises()

		expect(relayPlanning.executeRelayMappingRenewal).toHaveBeenCalledTimes(1)
		const firstRequest = relayPlanning.executeRelayMappingRenewal.mock.calls[0][1]
		expect(firstRequest).toEqual({
			renewal_days: 365,
			members: renewalPreview.members.slice(0, 3).map((member) => ({ user_id: member.user_id, relay_user_id: member.relay_user_id, subscription_id: member.subscription_id, target_group_id: member.expected_target_group_id, planned_action: member.planned_action })),
			expected_relationship_fingerprint: 'v2:renewal-preview-fingerprint',
			operation_key: expect.any(String),
			retry: false,
		})
		expect(wrapper.get('[data-testid="renewal-result-1"]').text()).toContain('Succeeded')
		expect(wrapper.get('[data-testid="renewal-result-2"]').text()).toContain('Failed')
		expect(wrapper.get('[data-testid="renewal-summary"]').text()).toContain('1 succeeded')
		expect(wrapper.get('[data-testid="renewal-summary"]').text()).toContain('2 failed')
		expect(wrapper.find('[data-testid="renewal-result-4"]').exists()).toBe(false)

		await wrapper.get('[data-testid="retry-renewal-failures"]').trigger('click')
		await flushPromises()
		const retryRequest = relayPlanning.executeRelayMappingRenewal.mock.calls[1][1]
		expect(retryRequest).toEqual({
			renewal_days: 365,
			members: [
				{ user_id: 2, relay_user_id: 102, subscription_id: 302, target_group_id: 202, planned_action: 'renew' },
				{ user_id: 3, relay_user_id: 103, subscription_id: 303, target_group_id: 203, planned_action: 'extend' },
			],
			expected_relationship_fingerprint: 'v2:after-execution',
			operation_key: firstRequest.operation_key,
			retry: true,
		})
		expect(wrapper.get('[data-testid="renewal-result-1"]').text()).toContain('Succeeded')
		expect(wrapper.get('[data-testid="renewal-result-2"]').text()).toContain('Succeeded')
		expect(wrapper.find('[data-testid="renewal-result-4"]').exists()).toBe(false)
		expect(wrapper.find('[data-testid="retry-renewal-failures"]').exists()).toBe(false)

		await wrapper.get('[data-testid="close-renewal"]').trigger('click')
		await wrapper.get('[data-testid="renew-mapping-9"]').trigger('click')
		await flushPromises()
		expect(wrapper.find('[data-testid="renewal-result-1"]').exists()).toBe(false)
		await wrapper.get('[data-testid="confirm-renewal"]').trigger('click')
		await flushPromises()
		expect(relayPlanning.executeRelayMappingRenewal.mock.calls[2][1].operation_key).not.toBe(firstRequest.operation_key)
	})

	it('refreshes stale renewal facts and requires another explicit confirmation', async () => {
		const warning = vi.spyOn(ElMessage, 'warning').mockImplementation(() => undefined as any)
		const { wrapper, relayPlanning } = await mountView([structuredClone(renewalMapping)])
		const refreshed = structuredClone({ ...renewalPreview, relationship_fingerprint: 'v2:refreshed-renewal', members: renewalPreview.members.map((member) => member.user_id === 1 ? { ...member, expected_target_group_name: 'Group Active Renamed' } : member) })
		relayPlanning.executeRelayMappingRenewal
			.mockRejectedValueOnce({ response: { status: 409, data: { details: { error_code: 'stale_relay_plan', refreshed_preview: refreshed } } } })
			.mockImplementationOnce((_id: number, request: any) => Promise.resolve({ data: { data: {
				mapping_id: 9, renewal_days: 365, operation_key: request.operation_key,
				members: request.members.map((m: { user_id: number; target_group_id: number; planned_action: string }) =>
					({ ...m, action: m.planned_action, status: 'succeeded' })),
				preview: refreshed,
			} } }))

		await wrapper.get('[data-testid="renew-mapping-9"]').trigger('click')
		await flushPromises()
		await wrapper.get('[data-testid="confirm-renewal"]').trigger('click')
		await flushPromises()

		expect(relayPlanning.executeRelayMappingRenewal).toHaveBeenCalledTimes(1)
		const operationKey = relayPlanning.executeRelayMappingRenewal.mock.calls[0][1].operation_key
		expect(wrapper.text()).toContain('Group Active Renamed')
		expect(warning).not.toHaveBeenCalled()
		expect(wrapper.get('[data-testid="renewal-review-alert"]').text()).toContain('Review the refreshed renewal')

		await wrapper.get('[data-testid="confirm-renewal"]').trigger('click')
		await flushPromises()
		expect(relayPlanning.executeRelayMappingRenewal.mock.calls[1][1]).toEqual(expect.objectContaining({ expected_relationship_fingerprint: 'v2:refreshed-renewal', operation_key: operationKey }))
		expect(wrapper.find('[data-testid="renewal-review-alert"]').exists()).toBe(false)
	})

	it('refetches authoritative facts before retry when the post-write preview was unavailable', async () => {
		const warning = vi.spyOn(ElMessage, 'warning').mockImplementation(() => undefined as any)
		const { wrapper, relayPlanning } = await mountView([structuredClone(renewalMapping)])
		relayPlanning.executeRelayMappingRenewal
			.mockImplementationOnce((_id: number, request: any) => Promise.resolve({ data: { data: {
				mapping_id: 9,
				renewal_days: 365,
				operation_key: request.operation_key,
				members: [
					{ user_id: 1, relay_user_id: 101, subscription_id: 301, target_group_id: 201, action: 'extend', status: 'succeeded' },
					{ user_id: 2, relay_user_id: 102, subscription_id: 302, target_group_id: 202, action: 'renew', status: 'failed', error: 'synthetic timeout' },
				],
				preview_error: 'synthetic refresh unavailable',
			} } }))
			.mockImplementationOnce((_id: number, request: any) => Promise.resolve({ data: { data: {
				mapping_id: 9,
				renewal_days: 365,
				operation_key: request.operation_key,
				members: [{ user_id: 2, relay_user_id: 102, subscription_id: 302, target_group_id: 202, action: 'renew', status: 'succeeded' }],
				preview: { ...renewalPreview, relationship_fingerprint: 'v2:after-recovered-retry' },
			} } }))

		await wrapper.get('[data-testid="renew-mapping-9"]').trigger('click')
		await flushPromises()
		await wrapper.get('[data-testid="renewal-member-3"] input').setValue(false)
		await wrapper.get('[data-testid="confirm-renewal"]').trigger('click')
		await flushPromises()
		const operationKey = relayPlanning.executeRelayMappingRenewal.mock.calls[0][1].operation_key
		expect(wrapper.text()).toContain('synthetic refresh unavailable')
		expect(wrapper.find('[data-testid="retry-renewal-failures"]').exists()).toBe(true)
		const recoveredPreview = { ...renewalPreview, relationship_fingerprint: 'v2:recovered-preview', members: renewalPreview.members.map((member) => member.user_id === 2 ? { ...member, status: 'active', planned_action: 'extend', expected_target_group_name: 'Group Expired Refreshed' } : member) }
		relayPlanning.previewRelayMappingRenewal.mockResolvedValueOnce({ data: { data: recoveredPreview } })

		await wrapper.get('[data-testid="retry-renewal-failures"]').trigger('click')
		await flushPromises()

		expect(relayPlanning.previewRelayMappingRenewal).toHaveBeenCalledTimes(2)
		expect(relayPlanning.executeRelayMappingRenewal).toHaveBeenCalledTimes(1)
		expect(wrapper.text()).toContain('Group Expired Refreshed')
		expect(warning).not.toHaveBeenCalled()
		expect(wrapper.get('[data-testid="renewal-review-alert"]').text()).toContain('Review the refreshed renewal')

		await wrapper.get('[data-testid="retry-renewal-failures"]').trigger('click')
		await flushPromises()

		expect(relayPlanning.executeRelayMappingRenewal.mock.calls[1][1]).toEqual({
			renewal_days: 365,
			members: [{ user_id: 2, relay_user_id: 102, subscription_id: 302, target_group_id: 202, planned_action: 'renew' }],
			expected_relationship_fingerprint: 'v2:recovered-preview',
			operation_key: operationKey,
			retry: true,
		})
		expect(wrapper.get('[data-testid="renewal-result-1"]').text()).toContain('Succeeded')
		expect(wrapper.get('[data-testid="renewal-result-2"]').text()).toContain('Succeeded')
		expect(wrapper.text()).not.toContain('synthetic refresh unavailable')
		expect(wrapper.find('[data-testid="renewal-review-alert"]').exists()).toBe(false)
	})

	it('allows the department field to shrink inside the planning grid', async () => {
		const { wrapper } = await mountView()
		const picker = wrapper.get('[data-testid="department-select"]')

		expect(picker.element.parentElement?.classList.contains('min-w-0')).toBe(true)
	})

	it('groups candidates into department sections in the wide table layout', async () => {
		const { wrapper } = await mountView([], true)
		await fillAndPreview(wrapper)

		const sections = wrapper.get('[data-testid="candidate-sections"]')
		expect(sections.findAll('section')).toHaveLength(1)
		const department = wrapper.get('[data-testid="candidate-section-department-0"]')
		expect(department.text()).toBe(longDepartmentPath)
		expect(department.attributes('title')).toBe(longDepartmentPath)
		expect(department.classes()).toContain('truncate')

		const table = wrapper.get('[data-testid="candidate-table-layout"]')
		expect(table.text()).not.toContain('Candidate department')
		expect(table.text()).toContain('30-day requests (this platform)')
		expect(table.text()).toContain('Recent peak RPM')
		expect(wrapper.get('[data-testid="candidate-requests-1"]').text()).toBe('2.4K')
		expect(wrapper.get('[data-testid="candidate-rpm-1"]').text()).toBe('1.5K')
		const rpmHeader = table.get('.cursor-help')
		expect(rpmHeader.text()).toBe('Recent peak RPM')
		expect(rpmHeader.classes()).toContain('border-dashed')
		// peak_hour_requests stays API-only and must not leak into the UI.
		expect(table.text()).not.toContain('90K')
	})

	it('groups candidates into department sections in the card layout', async () => {
		const { wrapper } = await mountView()
		await fillAndPreview(wrapper)

		expect(wrapper.find('[data-testid="candidate-table-layout"]').exists()).toBe(false)
		const department = wrapper.get('[data-testid="candidate-section-department-0"]')
		expect(department.text()).toBe(longDepartmentPath)
		expect(department.classes()).toContain('truncate')
		expect(wrapper.text()).toContain('30-day requests (this platform)')
		expect(wrapper.text()).toContain('Recent peak RPM')
		expect(wrapper.get('[data-testid="candidate-requests-1"]').text()).toBe('2.4K')
		const rpmEntry = wrapper.get('[data-testid="candidate-rpm-1"]')
		expect(rpmEntry.text()).toBe('1.5K')
		expect(rpmEntry.element.parentElement?.querySelector('dt')?.getAttribute('title')).toContain('busiest completed clock hour')
		expect(wrapper.text()).not.toContain('90K')
	})

	it('shows one candidate identity cell and hides a repeated email', async () => {
		const { wrapper, relayPlanning } = await mountView([], true)
		const identityPlan = structuredClone(plan) as any
		const baseCandidate = structuredClone(plan.candidates[0])
		identityPlan.candidates = [
			{ ...structuredClone(baseCandidate), user_id: 1, relay_user_id: 101, username: 'alice', email: 'alice@example.com' },
			{ ...structuredClone(baseCandidate), user_id: 2, relay_user_id: 102, username: 'bob@example.org', email: 'bob@example.org' },
			{ ...structuredClone(baseCandidate), user_id: 3, relay_user_id: 103, username: '', email: 'carol@example.net' },
		]
		relayPlanning.previewRelayPlan.mockResolvedValue({ data: { data: identityPlan } })

		await fillAndPreview(wrapper)

		expect(wrapper.get('[data-testid="candidate-user-1"]').text()).toBe('alice')
		expect(wrapper.get('[data-testid="candidate-email-1"]').text()).toBe('alice@example.com')
		expect(wrapper.get('[data-testid="candidate-user-2"]').text()).toBe('bob@example.org')
		expect(wrapper.find('[data-testid="candidate-email-2"]').exists()).toBe(false)
		expect(wrapper.get('[data-testid="candidate-user-3"]').text()).toBe('carol@example.net')
		expect(wrapper.find('[data-testid="candidate-email-3"]').exists()).toBe(false)
	})

	it('falls back to the department name and keeps an unmatched section last', async () => {
		const { wrapper, relayPlanning } = await mountView()
		const fallbackPlan = structuredClone(plan) as any
		fallbackPlan.candidates[0].department = { external_id: 'dept-beta', name: 'SDK Runtime', display_path: '' }
		fallbackPlan.candidates.push({
			...structuredClone(plan.candidates[0]),
			user_id: 2,
			relay_user_id: 102,
			username: 'bob',
			email: 'bob@example.org',
			department: undefined,
			rpm_peak: null,
		})
		relayPlanning.previewRelayPlan.mockResolvedValue({ data: { data: fallbackPlan } })

		await fillAndPreview(wrapper)

		expect(wrapper.get('[data-testid="candidate-section-department-0"]').text()).toBe('SDK Runtime')
		expect(wrapper.get('[data-testid="candidate-section-department-1"]').text()).toBe('Not matched to directory')
		expect(wrapper.get('[data-testid="candidate-rpm-1"]').text()).toBe('1.5K')
		expect(wrapper.get('[data-testid="candidate-rpm-2"]').text()).toBe('-')
		expect(wrapper.get('[data-testid="candidate-requests-2"]').text()).toBe('2.4K')
	})

	it('enables sortable headers only on the candidate data columns', async () => {
		const { wrapper } = await mountView([], true)
		await fillAndPreview(wrapper)

		const table = wrapper.get('[data-testid="candidate-table-layout"]')
		const headerCells = table.findAll('thead th')
		const sortableHeaders = headerCells.filter((cell) => cell.classes().includes('is-sortable'))
		expect(sortableHeaders).toHaveLength(7)
		sortableHeaders.forEach((cell) => expect(cell.find('.caret-wrapper').exists()).toBe(true))
		expect(sortableHeaders.some((cell) => cell.find('.sort-caret.ascending').exists())).toBe(true)
		expect(sortableHeaders.some((cell) => cell.find('.sort-caret.descending').exists())).toBe(true)

		const headerCell = (label: string) => headerCells.find((cell) => cell.text().startsWith(label))
		expect(headerCell('Select')).toBeTruthy()
		expect(headerCell('Select')?.classes()).not.toContain('is-sortable')
		expect(headerCell('Target')?.classes()).not.toContain('is-sortable')
		expect(headerCell('Source')?.classes()).not.toContain('is-sortable')
		expect(headerCell('Status')?.classes()).not.toContain('is-sortable')
		expect(headerCell('Target')?.find('.caret-wrapper').exists()).toBe(false)
	})

	it('sorts rows inside a department section by computed display values without mutating plan state', async () => {
		const { wrapper, relayPlanning } = await mountView([], true)
		const sortPlan = structuredClone(plan) as any
		const baseCandidate = structuredClone(plan.candidates[0])
		sortPlan.candidates = [
			{ ...structuredClone(baseCandidate), user_id: 3, relay_user_id: 103, username: 'carol', email: 'carol@example.net', global_token_rank: 3 },
			{ ...structuredClone(baseCandidate), user_id: 2, relay_user_id: 102, username: 'bob', email: 'bob@example.org', global_token_rank: 2 },
			{ ...structuredClone(baseCandidate), user_id: 1, relay_user_id: 101, username: 'alice', email: 'alice@example.com', global_token_rank: 1 },
		]
		relayPlanning.previewRelayPlan.mockResolvedValue({ data: { data: sortPlan } })

		await fillAndPreview(wrapper)

		const table = wrapper.get('[data-testid="candidate-table-layout"]')
		const rowUsernames = () => table.findAll('tbody tr').map((row) => row.findAll('td')[1].find('[data-testid^="candidate-user-"]').text())
		expect(rowUsernames()).toEqual(['carol', 'bob', 'alice'])

		const userHeader = table.findAll('thead th').find((cell) => cell.text().startsWith('User'))!
		await userHeader.trigger('click')
		await flushPromises()
		expect(rowUsernames()).toEqual(['alice', 'bob', 'carol'])

		await userHeader.trigger('click')
		await flushPromises()
		expect(rowUsernames()).toEqual(['carol', 'bob', 'alice'])

		// Sorting is display-only: the plan payload order, preview request count, and
		// execution state are untouched.
		expect(sortPlan.candidates.map((candidate: any) => candidate.user_id)).toEqual([3, 2, 1])
		expect(relayPlanning.previewRelayPlan).toHaveBeenCalledTimes(1)
		expect(relayPlanning.executeRelayPlan).not.toHaveBeenCalled()
	})

	it('orders department sections by scoped 30-day cost and collapses each section', async () => {
		const { wrapper, relayPlanning } = await mountView([], true)
		const sectionPlan = structuredClone(plan) as any
		const baseCandidate = structuredClone(plan.candidates[0])
		const candidateIn = (userID: number, username: string, path: string, cost: number) => ({
			...structuredClone(baseCandidate),
			user_id: userID,
			relay_user_id: 100 + userID,
			username,
			email: `${username}@example.com`,
			department: { external_id: `dept-${userID}`, name: username, display_path: path },
			range_cost: cost,
			usage_known: true,
		})
		sectionPlan.candidates = [
			candidateIn(1, 'alice', 'Engineering / Runtime', 1200),
			candidateIn(2, 'bob', 'Engineering / SDK', 500),
			{
				...structuredClone(baseCandidate),
				user_id: 3,
				relay_user_id: 103,
				username: 'carol',
				email: 'carol@example.net',
				department: undefined,
				range_cost: 900,
				usage_known: false,
			},
		]
		relayPlanning.previewRelayPlan.mockResolvedValue({ data: { data: sectionPlan } })

		await fillAndPreview(wrapper)

		expect(wrapper.get('[data-testid="candidate-section-department-0"]').text()).toBe('Engineering / Runtime')
		expect(wrapper.get('[data-testid="candidate-section-department-1"]').text()).toBe('Engineering / SDK')
		expect(wrapper.get('[data-testid="candidate-section-department-2"]').text()).toBe('Not matched to directory')
		expect(wrapper.get('[data-testid="candidate-section-members-0"]').text()).toBe('1 member(s)')
		expect(wrapper.get('[data-testid="candidate-section-cost-0"]').text()).toBe('30-day cost $1200.00')
		expect(wrapper.get('[data-testid="candidate-section-cost-1"]').text()).toBe('30-day cost $500.00')
		expect(wrapper.get('[data-testid="candidate-section-cost-2"]').text()).toBe('30-day cost $0.00+')
		expect(wrapper.get('[data-testid="candidate-section-selected-0"]').text()).toBe('1 selected')
		expect(wrapper.get('[data-testid="candidate-section-selected-1"]').text()).toBe('0 selected')

		const toggle = wrapper.get('[data-testid="candidate-section-toggle-1"]')
		expect(toggle.attributes('aria-expanded')).toBe('true')
		await toggle.trigger('click')
		expect(toggle.attributes('aria-expanded')).toBe('false')
		expect(wrapper.find('[data-testid="candidate-requests-2"]').exists()).toBe(false)
		await toggle.trigger('click')
		expect(toggle.attributes('aria-expanded')).toBe('true')
		expect(wrapper.find('[data-testid="candidate-requests-2"]').exists()).toBe(true)
	})

	it('sorts unknown usage and missing peak RPM as no-value with the documented sentinel', async () => {
		const { wrapper, relayPlanning } = await mountView([], true)
		const sortPlan = structuredClone(plan) as any
		const known = structuredClone(plan.candidates[0])
		sortPlan.candidates = [
			known,
			{ ...structuredClone(known), user_id: 2, relay_user_id: 102, username: 'bob', email: 'bob@example.org', usage_known: false, range_requests: 0, rpm_peak: null },
		]
		relayPlanning.previewRelayPlan.mockResolvedValue({ data: { data: sortPlan } })

		await fillAndPreview(wrapper)

		const table = wrapper.get('[data-testid="candidate-table-layout"]')
		const rowUsernames = () => table.findAll('tbody tr').map((row) => row.findAll('td')[1].find('[data-testid^="candidate-user-"]').text())
		const headerCell = (label: string) => table.findAll('thead th').find((cell) => cell.text().startsWith(label))!

		const requestsHeader = headerCell('30-day requests')
		await requestsHeader.trigger('click')
		await flushPromises()
		expect(rowUsernames()).toEqual(['bob', 'alice'])

		await requestsHeader.trigger('click')
		await flushPromises()
		expect(rowUsernames()).toEqual(['alice', 'bob'])

		const rpmHeader = headerCell('Recent peak RPM')
		await rpmHeader.trigger('click')
		await flushPromises()
		expect(rowUsernames()).toEqual(['bob', 'alice'])

		await rpmHeader.trigger('click')
		await flushPromises()
		expect(rowUsernames()).toEqual(['alice', 'bob'])
	})

	it('shows each suggested group\'s peak RPM sum next to its 30-day cost total', async () => {
		const { wrapper, relayPlanning } = await mountView([], true)
		const rpmPlan = structuredClone(plan) as any
		const baseCandidate = structuredClone(plan.candidates[0])
		rpmPlan.candidates = [
			{ ...structuredClone(baseCandidate), user_id: 1, relay_user_id: 101, rpm_peak: 120 },
			{ ...structuredClone(baseCandidate), user_id: 2, relay_user_id: 102, username: 'bob', email: 'bob@example.org', rpm_peak: 180 },
		]
		rpmPlan.assignments = [
			{ ...structuredClone(plan.assignments[0]), index: 0, user_ids: [1, 2], peak_rpm_sum: 300 },
			{
				...structuredClone(plan.assignments[0]),
				index: 1,
				user_ids: [],
				peak_rpm_sum: 0,
				target_group_name: 'SDK Framework-openai-02',
				target_group_id: 102,
			},
		]
		relayPlanning.previewRelayPlan.mockResolvedValue({ data: { data: rpmPlan } })

		await fillAndPreview(wrapper)

		// 120 + 180 for the first Target; the empty Target still renders 0 instead of hiding the metric.
		expect(wrapper.get('[data-testid="suggested-rpm-sum-0"]').text()).toBe('Peak RPM sum 300')
		expect(wrapper.get('[data-testid="suggested-rpm-sum-1"]').text()).toBe('Peak RPM sum 0')
		expect(wrapper.get('[data-testid="suggested-group-0"]').text()).toContain('$2400.00')
		expect(wrapper.get('[data-testid="suggested-group-1"]').text()).toContain('$0.00')

		const rpmSumTooltip = wrapper
			.findAllComponents(ElTooltip)
			.find((tooltip) => tooltip.find('[data-testid="suggested-rpm-sum-0"]').exists())
		expect(rpmSumTooltip?.props('content')).toContain('upper-bound reference')
	})

	it('localizes multi-Account and reused-Account mapping warnings', async () => {
		const { wrapper } = await mountView([{
			id: 9,
			provider_id: 7,
			department_id: 'dept-alpha',
			department_name: 'SDK Framework',
			platform: 'openai',
			template_group_id: 42,
			template_group_name: 'Group Alpha',
			source_group_id: 0,
			source_group_name: '',
			group_ids: [101, 102],
			status: 'active',
			weekly_cost_target: 2500,
			account_management_initialized: true,
			desired_accounts: {},
			account_pools: [],
			warnings: ['target group 101 (Group Beta) has multiple Accounts', 'account 11 (Account Alpha) is reused across target groups 101 (Group Beta), 102 (Group Gamma)'],
			updated_at: '2026-08-20T00:00:00Z',
		}])

		expect(wrapper.text()).toContain('Target Group #101 (Group Beta) has multiple Accounts')
		expect(wrapper.text()).toContain('Account #11 (Account Alpha) is reused across Target Groups 101 (Group Beta), 102 (Group Gamma)')
	})

	it('separates an unknown subscription warning from a missing subscription in both locales', async () => {
		const warning = '成员 #2 的分组 #102 订阅未知，请刷新后核对。'
		const { wrapper } = await mountView([mappingWithWarnings([warning])])
		expect(wrapper.text()).toContain('Subscription status for member #2 in Group #102 is unknown')
		await setLocale('zh-CN')
		expect(wrapper.text()).toContain(warning)
		wrapper.unmount()
	})

	it('localizes a labeled unmanaged-member warning in both locales', async () => {
		const warnings = ['unmanaged member 447 (alice@example.com) in target group 67 (Group Gamma)']

		const english = await mountView([mappingWithWarnings(warnings)])
		expect(english.wrapper.text()).toContain('User 447 (alice@example.com) is unmanaged in target Group #67 (Group Gamma)')

		await setLocale('zh-CN')
		const chinese = await mountView([mappingWithWarnings(warnings)])
		expect(chinese.wrapper.text()).toContain('用户 447 (alice@example.com) 在目标分组 #67 (Group Gamma) 中但未纳入映射')
	})

	it('localizes labeled account-drift warnings with expected and observed Accounts in both locales', async () => {
		const warnings = [
			'target group 20 (Group Delta) account relationships drifted: expected Accounts []; observed Accounts [62 (Account Alpha), 111 (Account Beta)]',
			'target group 21 (Group Epsilon) account relationships drifted: expected Accounts [62 (Account Alpha)]; observed Accounts []',
		]

		const english = await mountView([mappingWithWarnings(warnings)])
		expect(english.wrapper.text()).toContain('Target Group #20 (Group Delta) Account relationships drifted: expected []; observed [62 (Account Alpha), 111 (Account Beta)]')
		expect(english.wrapper.text()).toContain('Target Group #21 (Group Epsilon) Account relationships drifted: expected [62 (Account Alpha)]; observed []')

		await setLocale('zh-CN')
		const chinese = await mountView([mappingWithWarnings(warnings)])
		expect(chinese.wrapper.text()).toContain('目标分组 #20 (Group Delta) 的账号关系不一致：期望 []；实际 [62 (Account Alpha), 111 (Account Beta)]')
		expect(chinese.wrapper.text()).toContain('目标分组 #21 (Group Epsilon) 的账号关系不一致：期望 [62 (Account Alpha)]；实际 []')
	})

	it('falls back to bare IDs when a warning label is unavailable', async () => {
		const { wrapper } = await mountView([mappingWithWarnings([
			'target group 67 is unavailable',
			'unmanaged member 447 in target group 67',
			'account 11 is reused across target groups 101, 102',
		])])

		expect(wrapper.text()).toContain('Target Group #67 is unavailable')
		expect(wrapper.text()).toContain('User 447 is unmanaged in target Group #67')
		expect(wrapper.text()).toContain('Account #11 is reused across Target Groups 101, 102')
	})

	it('passes unknown warnings through unchanged', async () => {
		const { wrapper } = await mountView([mappingWithWarnings([
			'a future backend warning 42 the frontend does not know',
		])])

		expect(wrapper.text()).toContain('a future backend warning 42 the frontend does not know')
	})

	it.each([
		['template group 42 (Group Alpha) is unavailable', 'Template Group #42 (Group Alpha) is unavailable'],
		['migration source group 41 (Group Alpha) is unavailable', 'Migration Source Group #41 (Group Alpha) is unavailable'],
		['target group 101 (Group Beta) is unavailable', 'Target Group #101 (Group Beta) is unavailable'],
		['user 1 (alice@example.com) is assigned in multiple mappings', 'User 1 (alice@example.com) is assigned in multiple mappings'],
		['user 1 (alice@example.com) exceeds remaining planning capacity', 'User 1 (alice@example.com) exceeds the remaining target capacity'],
		['unmanaged relay member 447 (relay-alpha) in target group 67 (Group Gamma)', 'Relay member 447 (relay-alpha) is unmanaged in target Group #67 (Group Gamma)'],
		['member 1 (alice@example.com) is subscribed to target group 101 (Group Beta) instead of 102 (Group Gamma)', 'User 1 (alice@example.com) is subscribed to Group #101 (Group Beta), expected Group #102 (Group Gamma)'],
		['mapping member 1 (alice@example.com) is missing from target group 101 (Group Beta)', 'Mapped user 1 (alice@example.com) is missing from target Group #101 (Group Beta)'],
	])('localizes the labeled warning shape %s', async (warning, expected) => {
		const { wrapper } = await mountView([mappingWithWarnings([warning])])

		expect(wrapper.text()).toContain(expected)
	})

	it('localizes labeled plan and candidate warnings from the preview plan', async () => {
		const { wrapper, relayPlanning } = await mountView()
		const labeledPlan = structuredClone(plan) as any
		labeledPlan.warnings = [
			'user 1 (alice@example.com) has no relay mapping',
			'target group 101 (Group Beta) is already managed by destination mapping',
			'member 1 (alice@example.com) is already managed by destination mapping',
		]
		labeledPlan.candidates[0].warnings = ['user 1 (alice@example.com) has no relay mapping']
		relayPlanning.previewRelayPlan.mockResolvedValue({ data: { data: labeledPlan } })

		await fillAndPreview(wrapper)

		expect(wrapper.text()).toContain('User 1 (alice@example.com) has no Relay mapping')
		expect(wrapper.text()).toContain('Target Group #101 (Group Beta) is already managed by the destination mapping')
		expect(wrapper.text()).toContain('Member 1 (alice@example.com) is already managed by the destination mapping')
	})

	it('paginates managed mappings without rendering every mapping at once', async () => {
		const mappings = Array.from({ length: 11 }, (_, index) => ({
			id: index + 1,
			provider_id: 7,
			department_id: `dept-${index + 1}`,
			department_name: `Department ${index + 1}`,
			platform: 'openai',
			template_group_id: 42,
			template_group_name: 'Group Alpha',
			source_group_id: 42,
			source_group_name: 'Group Alpha',
			group_ids: [101 + index],
			status: 'active',
			weekly_cost_target: 2500,
			account_management_initialized: false,
			desired_accounts: {},
			account_pools: [],
			updated_at: '2026-08-24T00:00:00Z',
		}))
		const { wrapper } = await mountView(mappings)

		expect(wrapper.find('[data-testid="rebind-mapping-1"]').exists()).toBe(true)
		expect(wrapper.find('[data-testid="rebind-mapping-11"]').exists()).toBe(false)

		await wrapper.get('[data-testid="mapping-pagination"]').trigger('click')
		await flushPromises()

		expect(wrapper.find('[data-testid="rebind-mapping-1"]').exists()).toBe(false)
		expect(wrapper.find('[data-testid="rebind-mapping-11"]').exists()).toBe(true)
	})

	it('uses the automatic group recommendation and shows expected relay names', async () => {
    const { wrapper, relayPlanning } = await mountView()

    expect(wrapper.text()).toContain('30-day cost target per group (USD)')
    expect(wrapper.find('[data-testid="replan-group-count"]').exists()).toBe(false)

    await fillAndPreview(wrapper)

    expect(relayPlanning.previewRelayPlan).toHaveBeenCalledWith(expect.not.objectContaining({ group_count: expect.anything() }), expect.any(AbortSignal))
		expect(wrapper.text()).toContain('SDK Framework-openai-01')
	})

	it('opens the existing Mapping Replan Baseline from the top-level Preview', async () => {
		const mapping = structuredClone(existingMapping)
		const replan = structuredClone({
			...plan,
			mapping_id: 9,
			candidates: [
				{ ...plan.candidates[0], selected: true },
				{ ...plan.candidates[0], user_id: 2, relay_user_id: 102, username: 'bob', email: 'bob@example.org', selected: false },
			],
			assignments: [{ ...plan.assignments[0], target_group_id: 101, user_ids: [1] }],
		})
		const { wrapper, relayPlanning } = await mountView([mapping])
		relayPlanning.previewRelayReplan.mockResolvedValue({ data: { data: replan } })

		await fillAndPreview(wrapper)

		expect(relayPlanning.previewRelayPlan).not.toHaveBeenCalled()
		expect(relayPlanning.previewRelayReplan).toHaveBeenCalledWith(9, {}, expect.any(AbortSignal))
		expect(wrapper.get('[data-testid="suggested-group-0"]').text()).toContain('alice')
		expect(wrapper.get('[data-testid="suggested-group-0"]').text()).not.toContain('bob')
		expect((wrapper.get('[data-testid="candidate-target-2"]').element as HTMLSelectElement).value).toBe('')
		expect(wrapper.find('[data-testid="apply-all-target-names"]').exists()).toBe(true)
		expect(wrapper.find('[data-testid="add-suggested-group"]').exists()).toBe(true)

		await wrapper.get('[data-testid="add-suggested-group"]').trigger('click')
		expect(wrapper.findAll('[data-testid^="suggested-group-"]')).toHaveLength(2)
		expect(wrapper.find('[data-testid="target-name-1"]').exists()).toBe(true)
		expect(wrapper.find('[data-testid="remove-suggested-group-1"]').exists()).toBe(true)
		expect(wrapper.find('[data-testid="remove-suggested-group-0"]').exists()).toBe(false)

		await wrapper.get('[data-testid="remove-suggested-group-1"]').trigger('click')
		expect(wrapper.findAll('[data-testid^="suggested-group-"]')).toHaveLength(1)
		expect(wrapper.find('[data-testid="remove-suggested-group-0"]').exists()).toBe(false)
	})

	it.each(['zh-CN', 'en-US'] as const)('counts retained members and identifies source warnings in %s', async locale => {
		await setLocale(locale)
		const warning = 'user is not a member of the selected source group'
		const saved = [1, 2, 4, 5, 7]
		const roster = { ...plan, mapping_id: 9, warnings: [warning],
			candidates: Array.from({ length: 8 }, (_, offset) => {
				const id = offset + 1
				return { ...plan.candidates[0], user_id: id, username: 'member' + id, email: undefined,
					eligible: id === 6, selected: saved.includes(id), can_retain: saved.includes(id),
					disposition: saved.includes(id) ? 'retained' : 'available',
					warnings: [3, 8].includes(id) ? [warning] : [] }
			}),
			assignments: [{ ...plan.assignments[0], target_group_id: 101, user_ids: [...saved] }] }
		const { wrapper, relayPlanning } = await mountView([existingMapping])
		relayPlanning.previewRelayReplan.mockResolvedValue({ data: { data: roster } })
		await wrapper.get('[data-testid="replan-mapping-9"]').trigger('click')
		await flushPromises()
		expect(wrapper.get('[data-testid="plan-selected-members"]').text()).toContain('5')
		const warnings = wrapper.get('[data-testid="plan-warnings"]').text()
		expect(warnings).toContain('#3')
		expect(warnings).toContain('#8')
		expect(warnings).not.toContain('#1 ')
		expect(warnings).toContain(locale === 'zh-CN' ? '未选' : 'Unselected')
		wrapper.unmount()
	})

	it.each(['same name', 'different name', 'late add'])('keeps the new Replan department when adding a search result (%s)', async mode => {
		const { wrapper, relayPlanning: api } = await mountView([existingMapping])
		const admin = await import('@/api/adminUsers') as any
		const target = mode === 'same name' ? existingMapping.department_name : 'Team Five'
		admin.listAdminUserDepartmentOptions.mockResolvedValue({ data: { data: { items: [
			{ external_id: 'child', name: target, display_path: 'Parent / ' + target },
			{ external_id: 'root', name: 'Parent', display_path: 'Parent' },
		] } } })
		const held = deferredValue<unknown>()
		const result = (department: string, ids: number[]) => ({ data: { data: {
			...plan, mapping_id: 9, department_id: department,
			candidates: ids.map(user_id => ({ ...plan.candidates[0], user_id, source_group_id: 0 })),
			assignments: [{ ...plan.assignments[0], target_group_id: 101, user_ids: ids }],
		} } })
		api.previewRelayReplan.mockImplementation((_id: number, body: any) => {
			if (mode === 'late add' && body.selected_user_ids?.includes(6)) return held.promise
			return Promise.resolve(result(body.department_id ?? existingMapping.department_id, body.selected_user_ids ?? [1]))
		})
		api.executeRelayReplan.mockResolvedValue({ data: { data: { plan, groups: [], accounts: [], members: [] } } })
		api.searchRelayPlanningUsers.mockResolvedValue({ data: { data: { items: [
			{ user_id: 6, relay_user_id: 46, username: 'frank', email: 'frank@example.org', selectable: true },
		], total: 1, page: 1, page_size: 20 } } })
		const control = (name: string) => wrapper.get(`[data-testid="${name}"]`)
		const click = async (name: string) => {
			await control(name).trigger('click')
			await flushPromises()
		}
		try {
			await click('replan-mapping-9')
			await selectPlanningDepartment(wrapper, 'child')
			await flushPromises()
			await control('target-user-search-0').setValue('frank')
			await vi.waitFor(() => expect(wrapper.find('[data-testid="add-searched-user-0-6"]').exists()).toBe(true))
			await click('add-searched-user-0-6')
			const add = api.previewRelayReplan.mock.calls.at(-1)[1]
			expect(add.selected_user_ids).toContain(6)
			if (mode === 'late add') {
				await selectPlanningDepartment(wrapper, 'root')
				held.resolve(result('child', [1, 6]))
				await flushPromises()
			}
			const expected = mode === 'late add' ? 'root' : 'child'
			expect(control('department-select').text()).toContain(expected === 'root' ? 'Parent' : 'Parent / ' + target)
			await click('open-execution-confirmation')
			const review = api.previewRelayReplan.mock.calls.at(-1)[1]
			await click('confirm-execution')
			const execute = api.executeRelayReplan.mock.calls[0][1]
			expect([add.department_id, review.department_id, execute.department_id]).toEqual(['child', expected, expected])
			expect(execute.selected_user_ids).toEqual(mode === 'late add' ? [1] : [1, 6])
		} finally {
			wrapper.unmount()
		}
	})

	async function mountDepartmentMerge(blocker = '') {
		const destination = { ...existingMapping, id: 12, department_id: 'child', baseline_revision: 4, group_ids: [201], member_assignments: { '7': 201 } }
		const { wrapper, relayPlanning: api } = await mountView([existingMapping, destination])
		const admin = await import('@/api/adminUsers') as any
		admin.listAdminUserDepartmentOptions.mockResolvedValue({ data: { data: { items: [
			{ external_id: 'child', name: 'Team Five', display_path: 'Parent / Team Five' },
		] } } })
		const preview = { ...plan, mapping_id: 9, department_id: 'child', department_name: 'Team Five',
			assignments: [{ ...plan.assignments[0], target_group_id: 101, user_ids: [1] }],
			department_change: { source_department_id: 'dept-alpha', department_id: 'child', destination_id: 12,
				destination_revision: 4, destination_group_ids: [201], destination_assignments: { '7': 201 }, blocker } }
		api.previewRelayReplan.mockResolvedValueOnce({ data: { data: plan } }).mockResolvedValue({ data: { data: preview } })
		return { wrapper, api, preview, destination }
	}

	it.each(['', 'drift', 'shared', 'unverified', 'busy'])('reviews the destination before merging (%s)', async blocker => {
		const { wrapper, api } = await mountDepartmentMerge(blocker)
		try {
			await wrapper.get('[data-testid="replan-mapping-9"]').trigger('click')
			await flushPromises()
			await selectPlanningDepartment(wrapper, 'child')
			const check = (testID: string) => {
				const text = wrapper.get('[data-testid="' + testID + '"]').text()
				for (const fact of ['dept-alpha', 'child', '#12', '#7 → #201', '#1 → #101']) expect(text).toContain(fact)
			}
			check('department-change')
			await wrapper.get('[data-testid="open-execution-confirmation"]').trigger('click')
			await flushPromises()
			check('confirm-department-change')
			const submit = wrapper.get('[data-testid="confirm-execution"]')
			expect(submit.attributes('disabled') !== undefined).toBe(Boolean(blocker))
			if (blocker) {
				await submit.trigger('click')
				expect(api.executeRelayReplan).not.toHaveBeenCalled()
			}
		} finally { wrapper.unmount() }
	})

	it.each(['execute', 'resume'])('retires the source review after merge via %s', async mode => {
		const { wrapper, api, preview, destination } = await mountDepartmentMerge()
		const merged = { ...destination, baseline_revision: 5, group_ids: [201, 101], member_assignments: { '7': 201, '1': 101 } }
		const click = async (name: string) => {
			await wrapper.get('[data-testid="' + name + '"]').trigger('click')
			await flushPromises()
		}
		try {
			await click('replan-mapping-9')
			await selectPlanningDepartment(wrapper, 'child')
			await click('open-execution-confirmation')
			expect.soft(wrapper.text()).toContain('Source mapping members')
			if (mode === 'resume') {
				const active_operation = { ...interruptedOperation, affected_mapping_ids: [9, 12] }
				api.listRelayGroupMappings.mockResolvedValueOnce({ data: { data: { items: [existingMapping, destination].map(row => ({ ...row, alignment: 'operating', active_operation })) } } })
				api.executeRelayReplan.mockResolvedValueOnce({ data: { data: { plan: preview, mappings: [{ status: 'skipped' }] } } })
				api.previewRelayPlanningRecovery.mockResolvedValueOnce({ data: { data: { ...recoveryPreview, operation: active_operation } } })
				api.confirmRelayPlanningRecovery.mockResolvedValueOnce({ data: { data: { lifecycle: 'applied', merged_mapping_id: 12, merged_source_id: 9 } } })
			} else {
				api.executeRelayReplan.mockResolvedValueOnce({ data: { data: { plan: preview, mapping: merged, members: [], groups: [] } } })
			}
			api.listRelayGroupMappings.mockResolvedValue({ data: { data: { items: [merged] } } })
			await click('confirm-execution')
			if (mode === 'resume') {
				await click('resume-operation-12')
				await click('confirm-recovery')
			}
			expect(wrapper.find('[data-testid="replan-mapping-9"]').exists()).toBe(false)
			expect(wrapper.find('[data-testid="open-execution-confirmation"]').exists()).toBe(false)
			expect(wrapper.get('[data-testid="merged-mapping"]').text()).toContain('#12')
			api.previewRelayReplan.mockResolvedValueOnce(treePlanResponse(merged))
			await click('replan-mapping-12')
			expect(api.previewRelayReplan.mock.calls.at(-1)[0]).toBe(12)
			expect(api.executeRelayReplan).toHaveBeenCalledTimes(1)
		} finally { wrapper.unmount() }
	})

	it.each(['group', 'drift', 'unverified', 'key'])('closes stale recovery confirmation on retained destination %s', async reason => {
		const row = { ...existingMapping, alignment: 'operating', active_operation: interruptedOperation }
		const { wrapper, relayPlanning: api } = await mountView([row])
		api.confirmRelayPlanningRecovery.mockRejectedValueOnce({ response: { status: 422, data: { details: {
			error_code: 'merge_relationship_changed', mapping_id: 12, group_id: 201, member_id: 7, reason,
		} } } })
		try {
			await wrapper.get('[data-testid="resume-operation-9"]').trigger('click')
			await flushPromises()
			const submit = wrapper.get('[data-testid="confirm-recovery"]')
			await submit.trigger('click')
			await flushPromises()
			const detail = wrapper.get('[data-testid="recovery-error"]').text()
			for (const fact of ['#12', '#201', '#7', 'Merge paused']) expect(detail).toContain(fact)
			if (reason === 'key') expect(detail).toContain('API Key')
			const currentSubmit = wrapper.get('[data-testid="confirm-recovery"]')
			expect(currentSubmit.attributes('disabled')).toBeDefined()
			await currentSubmit.trigger('click')
			expect(api.confirmRelayPlanningRecovery).toHaveBeenCalledTimes(1)
		} finally { wrapper.unmount() }
	})

	it('keeps a failed department preview from submitting the previous ID', async () => {
		const { wrapper, relayPlanning: api } = await mountView([existingMapping])
		const admin = await import('@/api/adminUsers') as any
		admin.listAdminUserDepartmentOptions.mockResolvedValue({ data: { data: { items: [
			{ external_id: 'child', name: 'Team Five', display_path: 'Parent / Team Five' },
		] } } })
		api.previewRelayReplan.mockResolvedValueOnce({ data: { data: plan } }).mockRejectedValueOnce(new Error('offline'))
		try {
			await wrapper.get('[data-testid="replan-mapping-9"]').trigger('click')
			await flushPromises()
			await selectPlanningDepartment(wrapper, 'child')
			expect(wrapper.get('[data-testid="open-execution-confirmation"]').attributes('disabled')).toBeDefined()
			expect(wrapper.get('[data-testid="department-preview-error"]').text()).toContain('child')
			expect(api.executeRelayReplan).not.toHaveBeenCalled()
		} finally { wrapper.unmount() }
	})

	it('keeps Replan active and previews the new department when its binding changes', async () => {
		const mapping = structuredClone(existingMapping)
		const replan = structuredClone({
			...plan,
			mapping_id: 9,
			assignments: [{ ...plan.assignments[0], target_group_id: 101, user_ids: [1] }],
		})
		const migrated = structuredClone({ ...replan, department_id: 'dept-beta', department_name: 'SDK Runtime' })
		const { wrapper, relayPlanning } = await mountView([mapping])
		const adminUsers = await import('@/api/adminUsers') as any
		adminUsers.listAdminUserDepartmentOptions.mockResolvedValue({
			data: { data: { items: [
				{ external_id: 'dept-alpha', name: 'SDK Framework', display_path: 'Engineering / SDK Framework' },
				{ external_id: 'dept-beta', name: 'SDK Runtime', display_path: 'Engineering / SDK Runtime' },
			] } },
		})
		relayPlanning.previewRelayReplan
			.mockResolvedValueOnce({ data: { data: replan } })
			.mockResolvedValueOnce({ data: { data: migrated } })
			.mockResolvedValueOnce({ data: { data: migrated } })
		relayPlanning.executeRelayReplan.mockResolvedValue({ data: { data: {
			plan: migrated,
			groups: [],
			accounts: [],
			members: [],
			mapping: { ...mapping, department_id: 'dept-beta', department_name: 'SDK Runtime' },
		} } })

		await wrapper.get('[data-testid="replan-mapping-9"]').trigger('click')
		await flushPromises()
		const picker = wrapper.get('[data-testid="department-select"]')
		await picker.get('[data-testid="admin-department-picker-trigger"]').trigger('click')
		await flushPromises()
		await picker.get('[data-testid="admin-department-picker-option-dept-beta"]').trigger('click')
		await flushPromises()

		expect(relayPlanning.previewRelayReplan).toHaveBeenLastCalledWith(9, expect.objectContaining({ department_id: 'dept-beta' }), expect.any(AbortSignal))
		expect(wrapper.find('[data-testid="suggested-group-0"]').exists()).toBe(true)
		expect(wrapper.get('[data-testid="department-select"]').text()).toContain('SDK Runtime')

		await wrapper.get('[data-testid="open-execution-confirmation"]').trigger('click')
		await flushPromises()
		expect(relayPlanning.previewRelayReplan).toHaveBeenLastCalledWith(9, expect.objectContaining({ department_id: 'dept-beta' }), expect.any(AbortSignal))

		await wrapper.get('[data-testid="confirm-execution"]').trigger('click')
		await flushPromises()
		expect(relayPlanning.executeRelayReplan).toHaveBeenCalledWith(9, expect.objectContaining({ department_id: 'dept-beta' }))
	})

	it('refreshes a stale Mapping list and opens the conflicting Mapping Replan', async () => {
		const mapping = structuredClone(existingMapping)
		const replan = structuredClone({
			...plan,
			mapping_id: 9,
			assignments: [{ ...plan.assignments[0], target_group_id: 101, user_ids: [1] }],
		})
		const { wrapper, relayPlanning } = await mountView()
		relayPlanning.previewRelayPlan.mockRejectedValueOnce(existingMappingConflict())
		relayPlanning.listRelayGroupMappings.mockResolvedValueOnce({ data: { data: { items: [mapping] } } })
		relayPlanning.previewRelayReplan.mockResolvedValue({ data: { data: replan } })

		await fillAndPreview(wrapper)

		expect(relayPlanning.listRelayGroupMappings).toHaveBeenCalledTimes(2)
		expect(relayPlanning.previewRelayReplan).toHaveBeenCalledWith(9, {}, expect.any(AbortSignal))
		expect(wrapper.get('[data-testid="suggested-group-0"]').text()).toContain('alice')
	})

	it('opens the conflicting Mapping Replan when it appears before confirmation', async () => {
		const mapping = structuredClone(existingMapping)
		const replan = structuredClone({
			...plan,
			mapping_id: 9,
			assignments: [{ ...plan.assignments[0], target_group_id: 101, user_ids: [1] }],
		})
		const { wrapper, relayPlanning } = await mountView()
		await fillAndPreview(wrapper)
		relayPlanning.previewRelayPlan.mockRejectedValueOnce(existingMappingConflict())
		relayPlanning.listRelayGroupMappings.mockResolvedValueOnce({ data: { data: { items: [mapping] } } })
		relayPlanning.previewRelayReplan.mockResolvedValue({ data: { data: replan } })

		await wrapper.get('[data-testid="open-execution-confirmation"]').trigger('click')
		await flushPromises()

		expect(relayPlanning.listRelayGroupMappings).toHaveBeenCalledTimes(2)
		expect(relayPlanning.previewRelayReplan).toHaveBeenCalledWith(9, {}, expect.any(AbortSignal))
		expect(wrapper.find('[data-testid="apply-all-target-names"]').exists()).toBe(true)
	})

	it('opens the conflicting Mapping Replan when it appears before initial Execute', async () => {
		const mapping = structuredClone(existingMapping)
		const replan = structuredClone({
			...plan,
			mapping_id: 9,
			assignments: [{ ...plan.assignments[0], target_group_id: 101, user_ids: [1] }],
		})
		const { wrapper, relayPlanning } = await mountView()
		await fillAndPreview(wrapper)
		await wrapper.get('[data-testid="open-execution-confirmation"]').trigger('click')
		await flushPromises()
		relayPlanning.executeRelayPlan.mockRejectedValueOnce(existingMappingConflict())
		relayPlanning.listRelayGroupMappings.mockResolvedValueOnce({ data: { data: { items: [mapping] } } })
		relayPlanning.previewRelayReplan.mockResolvedValue({ data: { data: replan } })

		await wrapper.get('[data-testid="confirm-execution"]').trigger('click')
		await flushPromises()

		expect(relayPlanning.executeRelayPlan).toHaveBeenCalledTimes(1)
		expect(relayPlanning.listRelayGroupMappings).toHaveBeenCalledTimes(2)
		expect(relayPlanning.previewRelayReplan).toHaveBeenCalledWith(9, {}, expect.any(AbortSignal))
		expect(wrapper.find('[data-testid="apply-all-target-names"]').exists()).toBe(true)
	})

	it('searches and selects a department beyond the first 100 without mutating Relay before Preview', async () => {
		const { wrapper, relayPlanning } = await mountView()
		const adminUsers = await import('@/api/adminUsers') as any
		const lateDepartment = {
			external_id: 'dept-101',
			name: 'Department 101',
			display_path: 'Company / Department 101',
		}
		expect(adminUsers.listAdminUserDepartmentOptions).not.toHaveBeenCalled()
		adminUsers.listAdminUserDepartmentOptions.mockClear()
		adminUsers.listAdminUserDepartmentOptions.mockImplementation((params: { q?: string; page: number }) => {
			const items = params.q || params.page === 6
				? [lateDepartment]
				: Array.from({ length: 20 }, (_, index) => {
					const number = (params.page - 1) * 20 + index + 1
					return { external_id: `dept-${number}`, name: `Department ${number}`, display_path: `Company / Department ${number}` }
				})
			return Promise.resolve({ data: { data: { items, selected: null, total: params.q ? 1 : 101, page: params.page, page_size: 20 } } })
		})

		const picker = wrapper.get('[data-testid="department-select"]')
		expect(picker.get('[data-testid="admin-department-picker-trigger"]').text()).toContain('Select department')
		await picker.get('[data-testid="admin-department-picker-trigger"]').trigger('click')
		await flushPromises()
		expect(picker.find('[data-testid="admin-department-picker-all"]').exists()).toBe(false)

  for (let page = 2; page <= 6; page += 1) {
   await picker.get('[data-testid="admin-department-picker-pagination"]').trigger('click')
   await flushPromises()
  }
		expect(adminUsers.listAdminUserDepartmentOptions).toHaveBeenLastCalledWith({ page: 6, page_size: 20 })
		await picker.get('[data-testid="admin-department-picker-option-dept-101"]').trigger('click')
		await picker.get('[data-testid="admin-department-picker-trigger"]').trigger('click')
		await picker.get('[data-testid="admin-department-picker-search"]').setValue('Department 101')
		await vi.waitFor(() => expect(adminUsers.listAdminUserDepartmentOptions).toHaveBeenCalledWith({ q: 'Department 101', page: 1, page_size: 20 }))

		expect(relayPlanning.previewRelayPlan).not.toHaveBeenCalled()
		expect(relayPlanning.executeRelayPlan).not.toHaveBeenCalled()
		await picker.get('[data-testid="admin-department-picker-option-dept-101"]').trigger('click')
		await wrapper.get('[data-testid="platform-select"]').setValue('openai')
		await wrapper.get('[data-testid="template-group-select"]').setValue('42')
		await wrapper.get('[data-testid="cost-target-input"]').setValue(2500)
		await wrapper.get('[data-testid="preview-allocation"]').trigger('click')
		await flushPromises()

		expect(relayPlanning.previewRelayPlan).toHaveBeenCalledWith(expect.objectContaining({ department_id: 'dept-101' }), expect.any(AbortSignal))
	})

	it('restores and searches the selected department in Rebind without mutation before confirmation', async () => {
		const mapping = {
			id: 9,
			provider_id: 7,
			department_id: 'dept-101',
			department_name: 'Department 101',
			platform: 'openai',
			template_group_id: 42,
			template_group_name: 'Group Alpha',
			source_group_id: 42,
			source_group_name: 'Group Alpha',
			group_ids: [101],
			status: 'active',
			weekly_cost_target: 2500,
			account_management_initialized: false,
			desired_accounts: {},
			account_pools: [],
			updated_at: '2026-08-20T00:00:00Z',
		}
		const selected = { external_id: 'dept-101', name: 'Department 101', display_path: 'Company / Department 101' }
		const replacement = { external_id: 'dept-beta', name: 'Department Beta', display_path: 'Company / Department Beta' }
		const { wrapper, relayPlanning } = await mountView([mapping])
		const adminUsers = await import('@/api/adminUsers') as any
		adminUsers.listAdminUserDepartmentOptions.mockClear()
		adminUsers.listAdminUserDepartmentOptions.mockImplementation((params: { q?: string; selected_id?: string; page: number }) => Promise.resolve({
			data: { data: {
				items: params.q ? [replacement] : [],
				selected: params.selected_id ? selected : null,
				total: params.q ? 1 : 101,
				page: params.page,
				page_size: 20,
			} },
		}))
		relayPlanning.rebindRelayGroupMapping.mockResolvedValue({ data: { data: mapping } })

		await wrapper.get('[data-testid="rebind-mapping-9"]').trigger('click')
		await flushPromises()
		const picker = wrapper.get('[data-testid="rebind-department-select"]')
		expect(adminUsers.listAdminUserDepartmentOptions).toHaveBeenCalledWith({ selected_id: 'dept-101', page: 1, page_size: 20 })
		expect(picker.get('[data-testid="admin-department-picker-trigger"]').text()).toContain('Company / Department 101')

		await picker.get('[data-testid="admin-department-picker-trigger"]').trigger('click')
		await picker.get('[data-testid="admin-department-picker-search"]').setValue('Department Beta')
		await vi.waitFor(() => expect(adminUsers.listAdminUserDepartmentOptions).toHaveBeenCalledWith({ q: 'Department Beta', page: 1, page_size: 20 }))
		expect(relayPlanning.rebindRelayGroupMapping).not.toHaveBeenCalled()
		await picker.get('[data-testid="admin-department-picker-option-dept-beta"]').trigger('click')
		await wrapper.get('[data-testid="confirm-rebind"]').trigger('click')
		await flushPromises()

		expect(relayPlanning.rebindRelayGroupMapping).toHaveBeenCalledWith(9, expect.objectContaining({ department_id: 'dept-beta' }))
		expect(relayPlanning.previewRelayPlan).not.toHaveBeenCalled()
		expect(relayPlanning.executeRelayPlan).not.toHaveBeenCalled()
	})

	it('edits a proposed Target name before confirmation', async () => {
		const { wrapper, relayPlanning } = await mountView()
		await fillAndPreview(wrapper)

		await wrapper.get('[data-testid="target-name-0"]').setValue('Custom Target')
		await wrapper.get('[data-testid="open-execution-confirmation"]').trigger('click')
		await flushPromises()

		expect(relayPlanning.previewRelayPlan).toHaveBeenLastCalledWith(expect.objectContaining({
			assignments: [expect.objectContaining({ target_group_name: 'Custom Target' })],
		}), expect.any(AbortSignal))
	})

	it('blocks confirmation when a reviewed Target name is already occupied', async () => {
		const { wrapper } = await mountView()
		await fillAndPreview(wrapper)

		await wrapper.get('[data-testid="target-name-0"]').setValue('Group Alpha')
		expect(wrapper.text()).toContain('This Relay Group name is already in use')
		expect(wrapper.get('[data-testid="open-execution-confirmation"]').attributes('disabled')).toBeDefined()
	})

	it('applies existing Target rename suggestions explicitly and confirms a rename-only plan', async () => {
		const mapping = {
			id: 9,
			provider_id: 7,
			department_id: 'dept-alpha',
			department_name: 'SDK Framework',
			platform: 'openai',
			template_group_id: 42,
			template_group_name: 'Group Alpha',
			source_group_id: 0,
			source_group_name: '',
			group_ids: [101, 102],
			status: 'active',
			weekly_cost_target: 2500,
			account_management_initialized: false,
			desired_accounts: {},
			account_pools: [],
			updated_at: '2026-08-20T00:00:00Z',
		}
		const replan = structuredClone({
			...plan,
			mapping_id: 9,
			group_count: 2,
			candidates: [],
			assignments: [
				{ index: 0, total_cost: 0, user_ids: [], target_group_id: 101, target_group_name: 'Legacy A', current_target_group_name: 'Legacy A', suggested_target_group_name: 'SDK Framework-openai-01', rename_selected: false, desired_accounts: [], accounts: [] },
				{ index: 1, total_cost: 0, user_ids: [], target_group_id: 102, target_group_name: 'Legacy B', current_target_group_name: 'Legacy B', suggested_target_group_name: 'SDK Framework-openai-02', rename_selected: false, desired_accounts: [], accounts: [] },
			],
			target_summaries: [],
		})
		const reviewed = structuredClone({
			...replan,
			assignments: [
				{ ...replan.assignments[0], target_group_name: 'SDK Framework-openai-01', rename_selected: true },
				{ ...replan.assignments[1], target_group_name: 'Custom B', rename_selected: true },
			],
			target_summaries: [
				{ index: 0, target_group_id: 101, target_group_name: 'SDK Framework-openai-01', rename: { from_name: 'Legacy A', to_name: 'SDK Framework-openai-01' }, accounts: [], members: [], subscriptions: [], api_keys: [] },
				{ index: 1, target_group_id: 102, target_group_name: 'Custom B', rename: { from_name: 'Legacy B', to_name: 'Custom B' }, accounts: [], members: [], subscriptions: [], api_keys: [] },
			],
		})
		const { wrapper, relayPlanning } = await mountView([mapping])
		relayPlanning.previewRelayReplan.mockResolvedValueOnce({ data: { data: replan } }).mockResolvedValueOnce({ data: { data: reviewed } })
		relayPlanning.executeRelayReplan.mockResolvedValue({ data: { data: { plan: reviewed, groups: [
			{ index: 0, id: 101, name: 'SDK Framework-openai-01', current_name: 'Legacy A', status: 'succeeded', rename: 'succeeded' },
			{ index: 1, id: 102, name: 'Custom B', current_name: 'Legacy B', status: 'failed', rename: 'failed', error: 'synthetic rename failure' },
		], accounts: [], members: [] } } })

		await wrapper.get('[data-testid="replan-mapping-9"]').trigger('click')
		await flushPromises()
		expect((wrapper.get('[data-testid="rename-target-0"] input').element as HTMLInputElement).checked).toBe(false)
		await wrapper.get('[data-testid="apply-all-target-names"]').trigger('click')
		await wrapper.get('[data-testid="target-name-1"]').setValue('Custom B')
		await wrapper.get('[data-testid="open-execution-confirmation"]').trigger('click')
		await flushPromises()

		expect(relayPlanning.previewRelayReplan).toHaveBeenLastCalledWith(9, expect.objectContaining({
			selected_user_ids: [],
			assignments: [
				expect.objectContaining({ target_group_id: 101, target_group_name: 'SDK Framework-openai-01', rename_selected: true }),
				expect.objectContaining({ target_group_id: 102, target_group_name: 'Custom B', rename_selected: true }),
			],
		}), expect.any(AbortSignal))
		expect(wrapper.text()).toContain('Legacy A -> SDK Framework-openai-01')
		expect(wrapper.text()).toContain('Legacy B -> Custom B')
		await wrapper.get('[data-testid="confirm-execution"]').trigger('click')
		await flushPromises()
		expect(relayPlanning.executeRelayReplan).toHaveBeenCalledWith(9, expect.objectContaining({
			selected_user_ids: [],
			assignments: expect.arrayContaining([expect.objectContaining({ rename_selected: true })]),
		}))
		expect(wrapper.text()).toContain('Rename succeeded')
		expect(wrapper.text()).toContain('Rename needs retry')
		expect(wrapper.text()).toContain('synthetic rename failure')
	})

	it('renders created Target lifecycle without temporary copy names', async () => {
		const { wrapper, relayPlanning } = await mountView()
		await fillAndPreview(wrapper)
		await wrapper.get('[data-testid="open-execution-confirmation"]').trigger('click')
		await flushPromises()
		relayPlanning.executeRelayPlan.mockResolvedValue({ data: { data: {
			plan: structuredClone(plan),
			groups: [
				{ index: 0, id: 101, name: 'SDK Framework-openai-01', current_name: 'Group Alpha (Copy)', status: 'succeeded', rename: 'succeeded', creation: 'completed' },
				{ index: 1, id: 102, name: 'SDK Framework-openai-02', current_name: 'Group Alpha (Copy 2)', status: 'failed', rename: 'failed', creation: 'pending', error: 'synthetic rename failure' },
				{ index: 2, name: 'SDK Framework-openai-03', status: 'failed', rename: 'skipped', creation: 'failed', error: 'synthetic copy failure' },
			],
			accounts: [],
			members: [],
		} } })

		await wrapper.get('[data-testid="confirm-execution"]').trigger('click')
		await flushPromises()

		expect(wrapper.text()).toContain('Template Group: Group Alpha')
		expect(wrapper.text()).toContain('Created')
		expect(wrapper.text()).toContain('Creation pending')
		expect(wrapper.text()).toContain('Creation failed')
		expect(wrapper.text()).toContain('synthetic rename failure')
		expect(wrapper.text()).toContain('synthetic copy failure')
		expect(wrapper.text()).not.toContain('Group Alpha (Copy)')
		expect(wrapper.text()).not.toContain('Rename succeeded')
	})

	it('keeps an unavailable saved Target reviewable without requiring a synthetic name', async () => {
		const mapping = {
			...structuredClone(renewalMapping),
			group_ids: [101],
			member_assignments: { '1': 101 },
		}
		const unavailableTargetPlan = structuredClone({
			...plan,
			mapping_id: 9,
			assignments: [{
				...plan.assignments[0],
				target_group_id: 101,
				target_group_name: '',
				current_target_group_name: '',
				suggested_target_group_name: 'SDK Framework-openai-01',
				rename_selected: false,
				target_unavailable: true,
			}],
			target_summaries: [],
			warnings: ['target group 101 is unavailable'],
		})
		const { wrapper, relayPlanning } = await mountView([mapping])
		relayPlanning.previewRelayReplan.mockResolvedValue({ data: { data: unavailableTargetPlan } })

		await wrapper.get('[data-testid="replan-mapping-9"]').trigger('click')
		await flushPromises()

		expect(wrapper.text()).not.toContain('Target name is required')
		expect(wrapper.get('[data-testid="open-execution-confirmation"]').attributes('disabled')).toBeUndefined()
		expect(wrapper.get('[data-testid="rename-target-0"] input').attributes('disabled')).toBeDefined()
		await wrapper.get('[data-testid="apply-all-target-names"]').trigger('click')
		expect((wrapper.get('[data-testid="rename-target-0"] input').element as HTMLInputElement).checked).toBe(false)

		await wrapper.get('[data-testid="open-execution-confirmation"]').trigger('click')
		await flushPromises()
		expect(relayPlanning.previewRelayReplan).toHaveBeenLastCalledWith(9, expect.objectContaining({
			assignments: [expect.objectContaining({ target_group_id: 101, target_group_name: '', rename_selected: false })],
		}), expect.any(AbortSignal))
		expect(wrapper.findAllComponents(ElDialog).some((dialog) => dialog.props('modelValue') === true)).toBe(true)
	})

	it('adds and removes suggested groups before confirmation', async () => {
    const { wrapper, relayPlanning } = await mountView()
    await fillAndPreview(wrapper)

    await wrapper.get('[data-testid="add-suggested-group"]').trigger('click')
    await wrapper.get('[data-testid="add-suggested-group"]').trigger('click')
    expect(wrapper.findAll('[data-testid^="suggested-group-"]')).toHaveLength(3)
    expect(wrapper.get('[data-testid="suggested-group-2"]').text()).toContain('Account Alpha')

    await wrapper.get('[data-testid="remove-suggested-group-0"]').trigger('click')
    expect(wrapper.findAll('[data-testid^="suggested-group-"]')).toHaveLength(2)
    const target = wrapper.get('[data-testid="candidate-target-1"]')
    expect((target.element as HTMLSelectElement).value).toBe('')
    await target.setValue('0')
    await wrapper.get('[data-testid="open-execution-confirmation"]').trigger('click')
    await flushPromises()

    expect(relayPlanning.previewRelayPlan).toHaveBeenLastCalledWith(expect.objectContaining({
      selected_user_ids: [1],
      assignments: [
        expect.objectContaining({ index: 0, user_ids: [1], desired_accounts: [{ account_id: 11, priority: 1 }] }),
        expect.objectContaining({ index: 1, user_ids: [], desired_accounts: [{ account_id: 11, priority: 1 }] }),
      ],
    }), expect.any(AbortSignal))
	})

	it('confirms a rendered managed-member removal with Source, Target, and API Key effects', async () => {
		const mapping = {
			...structuredClone(renewalMapping),
			template_group_id: 10,
			template_group_name: 'Template',
			source_group_id: 42,
			source_group_name: 'Group Alpha',
			group_ids: [101],
			member_assignments: { '1': 101 },
			member_sources: { '1': 42 },
			account_management_initialized: true,
			desired_accounts: { '101': [{ account_id: 11, priority: 1 }] },
		}
		const replan = structuredClone({
			...plan,
			mapping_id: 9,
			template_group_id: 10,
			template_group_name: 'Template',
			assignments: [{ ...plan.assignments[0], target_group_id: 101, user_ids: [1] }],
			target_summaries: [],
		})
		const removal = structuredClone({
			...replan,
			assignments: [{ ...replan.assignments[0], user_ids: [] }],
			target_summaries: [{
				index: 0,
				target_group_id: 101,
				target_group_name: 'SDK Framework-openai-01',
				accounts: [],
				members: [{ user_id: 1, relay_user_id: 101, action: 'remove', from_group_id: 101, to_group_id: 42 }],
				subscriptions: [
					{ user_id: 1, relay_user_id: 101, action: 'add', group_id: 42 },
					{ user_id: 1, relay_user_id: 101, action: 'remove', group_id: 101 },
				],
				api_keys: [{ user_id: 1, relay_user_id: 101, action: 'move', count: 1, from_group_id: 101, to_group_id: 42 }],
			}],
		})
		const { wrapper, relayPlanning } = await mountView([mapping])
		relayPlanning.previewRelayReplan
			.mockResolvedValueOnce({ data: { data: replan } })
			.mockResolvedValueOnce({ data: { data: removal } })
		relayPlanning.executeRelayReplan.mockResolvedValue({ data: { data: {
			plan: removal,
			groups: [],
			accounts: [],
			members: [{ user_id: 1, target_group_id: 101, subscription: 'failed', source_removal: 'failed', error: 'relationship readback failed' }],
			mapping: { ...mapping, status: 'needs_retry' },
		} } })

		await wrapper.get('[data-testid="replan-mapping-9"]').trigger('click')
		await flushPromises()
		await wrapper.get('[data-testid="remove-member-1"]').trigger('click')
		await wrapper.get('[data-testid="open-execution-confirmation"]').trigger('click')
		await flushPromises()

		expect(relayPlanning.previewRelayReplan).toHaveBeenLastCalledWith(9, expect.objectContaining({
			removed_user_ids: [1],
			assignments: [expect.objectContaining({ target_group_id: 101, user_ids: [] })],
		}), expect.any(AbortSignal))
		expect(wrapper.text()).toContain('Remove user #1 from Group #101')
		expect(wrapper.text()).toContain('Add Group #42 subscription for user #1')
		expect(wrapper.text()).toContain('Remove Group #101 subscription for user #1')
		expect(wrapper.text()).toContain('Move 1 API Key(s) from Group #101 to Group #42 for user #1')

		await wrapper.get('[data-testid="confirm-execution"]').trigger('click')
		await flushPromises()
		expect(relayPlanning.executeRelayReplan).toHaveBeenCalledWith(9, expect.objectContaining({
			removed_user_ids: [1],
			assignments: [expect.objectContaining({ target_group_id: 101, user_ids: [] })],
		}))
		expect(wrapper.text()).toContain('Needs retry')
		expect(wrapper.text()).toContain('relationship readback failed')
	})

	it('prioritizes needs-retry status over relationship warnings', async () => {
		const mapping = {
			...structuredClone(renewalMapping),
			status: 'needs_retry',
			warnings: ['unmanaged member 2 (bob@example.org) in target group 25 (Group Beta)'],
		}
		const { wrapper } = await mountView([mapping])

		expect(wrapper.text()).toContain('Needs retry')
		expect(wrapper.text()).toContain('User 2 (bob@example.org) is unmanaged in target Group #25 (Group Beta)')
	})

	it('requires a removal destination for a legacy managed member', async () => {
		const mapping = {
			...structuredClone(renewalMapping),
			template_group_id: 10,
			template_group_name: 'Template',
			source_group_id: 42,
			source_group_name: 'Group Alpha',
			group_ids: [101],
			member_assignments: { '1': 101 },
			member_sources: {},
			account_management_initialized: true,
			desired_accounts: { '101': [{ account_id: 11, priority: 1 }] },
		}
		const replan = structuredClone({
			...plan,
			mapping_id: 9,
			template_group_id: 10,
			template_group_name: 'Template',
			candidates: [{ ...plan.candidates[0], source_group_id: 0, source_member: false }],
			assignments: [{ ...plan.assignments[0], target_group_id: 101, user_ids: [1] }],
			target_summaries: [],
		})
		const removal = structuredClone({
			...replan,
			candidates: [{ ...replan.candidates[0], source_group_id: 42 }],
			assignments: [{ ...replan.assignments[0], user_ids: [] }],
			target_summaries: [{
				index: 0,
				target_group_id: 101,
				target_group_name: 'SDK Framework-openai-01',
				accounts: [],
				members: [{ user_id: 1, relay_user_id: 101, action: 'remove', from_group_id: 101, to_group_id: 42 }],
				subscriptions: [
					{ user_id: 1, relay_user_id: 101, action: 'add', group_id: 42 },
					{ user_id: 1, relay_user_id: 101, action: 'remove', group_id: 101 },
				],
				api_keys: [{ user_id: 1, relay_user_id: 101, action: 'move', count: 1, from_group_id: 101, to_group_id: 42 }],
			}],
		})
		const { wrapper, relayPlanning } = await mountView([mapping])
		relayPlanning.previewRelayReplan
			.mockResolvedValueOnce({ data: { data: replan } })
			.mockResolvedValueOnce({ data: { data: removal } })

		await wrapper.get('[data-testid="replan-mapping-9"]').trigger('click')
		await flushPromises()
		await wrapper.get('[data-testid="remove-member-1"]').trigger('click')

		expect(wrapper.get('[data-testid="open-execution-confirmation"]').attributes('disabled')).toBeDefined()
		expect(wrapper.text()).toContain('Choose Source or Target only')
		const source = wrapper.get('[data-testid="removed-member-source-1"]')
		expect((source.element as HTMLSelectElement).value).toBe('')
		await source.setValue('42')
		expect(wrapper.get('[data-testid="open-execution-confirmation"]').attributes('disabled')).toBeUndefined()

		await wrapper.get('[data-testid="open-execution-confirmation"]').trigger('click')
		await flushPromises()
		expect(relayPlanning.previewRelayReplan).toHaveBeenLastCalledWith(9, expect.objectContaining({
			removed_user_ids: [1],
			member_sources: { '1': 42 },
		}), expect.any(AbortSignal))
		expect(wrapper.text()).toContain('Add Group #42 subscription for user #1')
		expect(wrapper.text()).toContain('Remove Group #101 subscription for user #1')
		expect(wrapper.text()).toContain('Move 1 API Key(s) from Group #101 to Group #42 for user #1')
	})

	it('opens a centered in-page confirmation without executing', async () => {
    const { wrapper, relayPlanning } = await mountView()
    await fillAndPreview(wrapper)

    await wrapper.get('[data-testid="open-execution-confirmation"]').trigger('click')
    await flushPromises()

    const dialog = wrapper.findComponent(ElDialog)
    expect(dialog.exists()).toBe(true)
    expect(dialog.props('appendToBody')).toBe(true)
    expect(dialog.props('alignCenter')).toBe(true)
		expect(wrapper.text()).toContain('Confirm group plan')
		expect(wrapper.text()).toContain('Account changes')
		expect(wrapper.text()).toContain('Add Account #11 at priority 1')
		expect(wrapper.text()).toContain('Remove Account #12')
		expect(wrapper.text()).toContain('Change Account #13 priority from 2 to 1')
		expect(wrapper.text()).toContain('Move user #1 from Group #42 to Group #101')
		expect(wrapper.text()).toContain('Add Group #101 subscription for user #1')
		expect(wrapper.text()).toContain('Move 1 API Key(s) from Group #42 to Group #101 for user #1')
		expect(relayPlanning.executeRelayPlan).not.toHaveBeenCalled()
  })

	it('replaces a stale confirmation with the refreshed plan without replaying execution', async () => {
		const warning = vi.spyOn(ElMessage, 'warning').mockImplementation(() => undefined as any)
		const { wrapper, relayPlanning } = await mountView()
		await fillAndPreview(wrapper)
		await wrapper.get('[data-testid="open-execution-confirmation"]').trigger('click')
		await flushPromises()
		const refreshedPlan = structuredClone({
			...plan,
			relationship_fingerprint: 'v1:refreshed-fingerprint',
			assignments: [{ ...plan.assignments[0], target_group_name: 'Group Beta', user_ids: [] }],
		})
		relayPlanning.executeRelayPlan.mockRejectedValue({
			response: {
				status: 409,
				data: { details: { error_code: 'stale_relay_plan', refreshed_plan: refreshedPlan } },
			},
		})

		await wrapper.get('[data-testid="confirm-execution"]').trigger('click')
		await flushPromises()

		expect(relayPlanning.executeRelayPlan).toHaveBeenCalledTimes(1)
		expect(relayPlanning.executeRelayPlan).toHaveBeenCalledWith(expect.objectContaining({
			expected_relationship_fingerprint: 'v1:preview-fingerprint',
		}))
		expect(wrapper.findComponent(ElDialog).props('modelValue')).toBe(false)
		expect(wrapper.text()).toContain('Group Beta')
		expect(warning).toHaveBeenCalledWith('Relay relationships changed. Review the refreshed plan and confirm again.')
	})

	it('closes confirmation when execution fails before an operation is applied', async () => {
		const errorMessage = vi.spyOn(ElMessage, 'error').mockImplementation(() => undefined as any)
		const { wrapper, relayPlanning } = await mountView()
		await fillAndPreview(wrapper)
		await wrapper.get('[data-testid="open-execution-confirmation"]').trigger('click')
		await flushPromises()
		relayPlanning.executeRelayPlan.mockRejectedValue({
			response: { status: 422, data: { message: 'target subscription is required before binding API keys' } },
		})

		await wrapper.get('[data-testid="confirm-execution"]').trigger('click')
		await flushPromises()

		expect(wrapper.findComponent(ElDialog).props('modelValue')).toBe(false)
		expect(errorMessage).toHaveBeenCalledWith('target subscription is required before binding API keys')
	})

	it('reports an unknown outcome when the request times out without a visible operation', async () => {
		const infoMessage = vi.spyOn(ElMessage, 'info').mockImplementation(() => undefined as any)
		const errorMessage = vi.spyOn(ElMessage, 'error').mockImplementation(() => undefined as any)
		const { wrapper, relayPlanning } = await mountView()
		await fillAndPreview(wrapper)
		await wrapper.get('[data-testid="open-execution-confirmation"]').trigger('click')
		await flushPromises()
		relayPlanning.executeRelayPlan.mockRejectedValue({
			code: 'ECONNABORTED',
			message: 'timeout of 45000ms exceeded',
		})

		await wrapper.get('[data-testid="confirm-execution"]').trigger('click')
		await flushPromises()

		expect(errorMessage).not.toHaveBeenCalled()
		expect(infoMessage).toHaveBeenCalledWith(expect.stringContaining('Check the latest mapping'))
	})

	it('shows interrupted tree operations with recovery actions and stops polling them', async () => {
		window.history.replaceState({}, '', '/?view=tree')
		vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
		const mapping = { ...treeMapping(9, 'Department Alpha'), alignment: 'operating', active_operation: structuredClone(interruptedOperation) }
		const { wrapper, relayPlanning: api } = await mountView([mapping])
		try {
			await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
			await flushPromises()
			const inspector = wrapper.get('[data-testid="relay-tree-inspector"]')
			expect.soft(inspector.text()).toContain('Interrupted')
			expect.soft(inspector.text()).not.toContain('Operating')
			expect(inspector.text()).toContain('继续未完成操作')
			expect(inspector.text()).toContain('恢复原基线')
			const reads = api.listRelayGroupMappings.mock.calls.length
			await vi.advanceTimersByTimeAsync(5100)
			expect(api.listRelayGroupMappings).toHaveBeenCalledTimes(reads)
		} finally {
			vi.useRealTimers()
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	const pollingPeer = { ...treeMapping(10, 'Other'), alignment: 'operating', active_operation: { ...interruptedOperation, id: 88, lifecycle: 'applying' } }

	async function pollMappings(api: any, current: unknown) {
		api.listRelayGroupMappings.mockResolvedValue({ data: { data: { items: current ? [current, pollingPeer] : [pollingPeer] } } })
		await vi.advanceTimersByTimeAsync(5100)
		await flushPromises()
	}

	it.each([
		['shared', { shared_member_ids: [1] }],
		['drifted', { alignment: 'drifted' }],
		['operating', { alignment: 'operating' }],
		['unknown', { alignment: 'unknown' }],
		['revised', { baseline_revision: 2 }],
		['removed', null],
		['unchanged', {}],
	] as const)('poll while editing Rebind: %s', async (name, change) => {
		vi.useFakeTimers()
		const original = { ...existingMapping, alignment: 'aligned', baseline_revision: 1 }
		const { wrapper, relayPlanning } = await mountView([original, pollingPeer])
		try {
			const adminUsers = await import('@/api/adminUsers') as any
			adminUsers.listAdminUserDepartmentOptions.mockResolvedValue({ data: { data: { items: [
				{ external_id: 'dept-beta', name: 'Beta', display_path: 'Beta' },
			] } } })
			await wrapper.get('[data-testid="rebind-mapping-9"]').trigger('click')
			await flushPromises()
			const picker = wrapper.get('[data-testid="rebind-department-select"]')
			await picker.get('[data-testid="admin-department-picker-trigger"]').trigger('click')
			await flushPromises()
			await picker.get('[data-testid="admin-department-picker-option-dept-beta"]').trigger('click')
			await pollMappings(relayPlanning, change && { ...original, ...change })
			expect(relayPlanning.listRelayGroupMappings).toHaveBeenCalledTimes(2)
			const submit = () => wrapper.get('[data-testid="confirm-rebind"]')
			relayPlanning.rebindRelayGroupMapping.mockResolvedValue({ data: { data: original } })
			if (name !== 'unchanged') {
				await submit().trigger('click')
				expect(relayPlanning.rebindRelayGroupMapping).not.toHaveBeenCalled()
				expect(submit().attributes('disabled')).toBeDefined()
				expect(wrapper.get('[data-testid="rebind-unavailable"]').text()).toBeTruthy()
				await pollMappings(relayPlanning, original)
			}
			expect(submit().attributes('disabled')).toBeUndefined()
			await submit().trigger('click')
			await flushPromises()
			expect(relayPlanning.rebindRelayGroupMapping).toHaveBeenCalledTimes(1)
			expect(relayPlanning.rebindRelayGroupMapping).toHaveBeenCalledWith(9, expect.objectContaining({ department_id: 'dept-beta' }))
		} finally {
			wrapper.unmount()
			vi.useRealTimers()
		}
	})

	it.each(['adopt', 'renew', 'resume', 'replan', 'repair'])('poll while confirming %s rejects an operation owned elsewhere', async action => {
		vi.useFakeTimers()
		window.history.replaceState({}, '', action === 'repair' ? '/?view=tree' : '/?view=list')
		const fixture = repairFixture()
		const current = action === 'repair' ? fixture.mapping : action === 'resume'
			? { ...existingMapping, alignment: 'operating', active_operation: interruptedOperation }
			: { ...existingMapping, account_management_initialized: false, alignment: 'aligned' }
		const { wrapper, relayPlanning } = await mountView([current, pollingPeer])
		try {
			const click = async (id: string) => {
				await wrapper.get(`[data-testid="${id}"]`).trigger('click')
				await flushPromises()
			}
			let confirm = ''
			switch (action) {
				case 'adopt':
					await click('manage-accounts-9')
					confirm = 'adopt-current-accounts-9'
					break
				case 'renew':
					await click('renew-mapping-9')
					confirm = 'confirm-renewal'
					break
				case 'resume':
					await click('resume-operation-9')
					confirm = 'confirm-recovery'
					break
				case 'replan':
					relayPlanning.previewRelayReplan.mockResolvedValue(treePlanResponse(existingMapping))
					await click('replan-mapping-9')
					await click('open-execution-confirmation')
					confirm = 'confirm-execution'
					break
				case 'repair':
					relayPlanning.previewRelayMappingRepair.mockResolvedValue({ data: { data: fixture.preview } })
					await treeButton(wrapper, /^修复$/).trigger('click')
					await flushPromises()
					await wrapper.get('[data-testid="tree-issue-table"] input').setValue(true)
					await treeButton(wrapper, /^开始修复$/).trigger('click')
					await flushPromises()
					break
			}
			const button = () => confirm ? wrapper.find(`[data-testid="${confirm}"]`) : wrapper.findAll('button').find(item => item.text() === '确认修复')
			expect(button()?.exists()).toBe(true)
			expect(button()?.attributes('disabled')).toBeUndefined()
			await pollMappings(relayPlanning, { ...current, alignment: 'operating', active_operation: { ...pollingPeer.active_operation, id: 99 } })
			const after = button()
			if (after?.exists()) await after.trigger('click')
			for (const write of ['adoptCurrentRelayAccounts', 'executeRelayMappingRenewal', 'confirmRelayPlanningRecovery', 'executeRelayReplan', 'executeRelayMappingRepair']) {
				expect(relayPlanning[write], write).not.toHaveBeenCalled()
			}
		} finally {
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
			vi.useRealTimers()
		}
	})

	it.each(['renew', 'repair'])('poll while confirming %s does not submit newly shared members', async (action) => {
		vi.useFakeTimers()
		const repair = action === 'repair'
		window.history.replaceState({}, '', repair ? '/?view=tree' : '/?view=list')
		const fixture = repairFixture()
		const current = repair ? fixture.mapping : renewalMapping
		const { wrapper, relayPlanning } = await mountView([current, pollingPeer])
		try {
			if (repair) {
				relayPlanning.previewRelayMappingRepair.mockResolvedValue({ data: { data: fixture.preview } })
				await treeButton(wrapper, /^修复$/).trigger('click')
				await flushPromises()
				await wrapper.get('[data-testid="tree-issue-table"] input').setValue(true)
				await treeButton(wrapper, /^开始修复$/).trigger('click')
			} else {
				await wrapper.get('[data-testid="renew-mapping-9"]').trigger('click')
			}
			await flushPromises()
			const button = () => repair ? treeButton(wrapper, /^确认修复$/) : wrapper.get('[data-testid="confirm-renewal"]')
			expect(button().attributes('disabled')).toBeUndefined()
			await pollMappings(relayPlanning, { ...current, shared_member_ids: [repair ? 133 : 1] })
			await button().trigger('click')
			expect(relayPlanning.executeRelayMappingRepair).not.toHaveBeenCalled()
			expect(relayPlanning.executeRelayMappingRenewal).not.toHaveBeenCalled()
			expect(button().attributes('disabled')).toBeDefined()
		} finally {
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
			vi.useRealTimers()
		}
	})

	it('blocks list confirmation when Relay cannot prove a pool is empty', async () => {
		const { wrapper, relayPlanning } = await mountView([existingMapping])
		const response = treePlanResponse(existingMapping)
		const reason = '无法核实分组 #101 的全部订阅。'
		relayPlanning.previewRelayReplan.mockResolvedValueOnce(response).mockResolvedValueOnce({
			data: { data: { ...response.data.data, account_pool_blockers: [{ index: 0, target_group_id: 101, member_count: 0, reason }] } },
		})
		await wrapper.get('[data-testid="replan-mapping-9"]').trigger('click')
		await flushPromises()
		await wrapper.get('[data-testid="open-execution-confirmation"]').trigger('click')
		await flushPromises()
		const submit = wrapper.get('[data-testid="confirm-execution"]')
		await submit.trigger('click')
		expect(relayPlanning.executeRelayReplan).not.toHaveBeenCalled()
		expect(submit.attributes('disabled')).toBeDefined()
		expect(wrapper.text()).toContain(reason)
		wrapper.unmount()
	})

	it('polls mappings until a durable Relationship Operation settles', async () => {
		vi.useFakeTimers()
		try {
			const operatingMapping = {
				...existingMapping,
				alignment: 'operating',
				active_operation: { ...interruptedOperation, lifecycle: 'applying' },
			}
			const settledMapping = { ...existingMapping, alignment: 'aligned', active_operation: undefined }
			const { wrapper, relayPlanning } = await mountView([operatingMapping])
			await flushPromises()
			expect(relayPlanning.listRelayGroupMappings).toHaveBeenCalledTimes(1)

			relayPlanning.listRelayGroupMappings.mockResolvedValue({ data: { data: { items: [settledMapping] } } })
			await vi.advanceTimersByTimeAsync(5000)
			expect(relayPlanning.listRelayGroupMappings).toHaveBeenCalledTimes(2)

			await vi.advanceTimersByTimeAsync(15000)
			expect(relayPlanning.listRelayGroupMappings).toHaveBeenCalledTimes(2)
			wrapper.unmount()
		} finally {
			vi.useRealTimers()
		}
	})

	it('previews without a migration source and adds a searched user to one target', async () => {
    const { wrapper, relayPlanning } = await mountView()
	    relayPlanning.searchRelayPlanningUsers.mockResolvedValue({
      data: { data: { items: [{
        user_id: 2,
        relay_user_id: 102,
        username: 'bob',
        email: 'bob@example.org',
        department: { external_id: 'dept-beta', name: 'SDK Runtime', display_path: 'Engineering / SDK Runtime' },
        selectable: true,
	      }], total: 45, page: 1, page_size: 20 } },
    })
    relayPlanning.previewRelayPlan
      .mockResolvedValueOnce({ data: { data: structuredClone({ ...plan, source_group_id: 0, source_group_name: '' }) } })
      .mockResolvedValueOnce({ data: { data: structuredClone({
        ...plan,
        source_group_id: 0,
        source_group_name: '',
        candidates: [...plan.candidates, { ...plan.candidates[0], user_id: 2, relay_user_id: 102, username: 'bob', email: 'bob@example.org', source_member: false, source_group_id: 0 }],
        assignments: [{ ...plan.assignments[0], user_ids: [1, 2] }],
      }) } })

    await selectPlanningDepartment(wrapper)
    await wrapper.get('[data-testid="platform-select"]').setValue('openai')
    await flushPromises()
    await wrapper.get('[data-testid="template-group-select"]').setValue('42')
    await wrapper.get('[data-testid="cost-target-input"]').setValue(2500)
    await wrapper.get('[data-testid="preview-allocation"]').trigger('click')
    await flushPromises()

    expect(relayPlanning.previewRelayPlan).toHaveBeenNthCalledWith(1, expect.objectContaining({ source_group_id: 0 }), expect.any(AbortSignal))

    const search = wrapper.get('[data-testid="target-user-search-0"]')
    await search.setValue('bob')
	await vi.waitFor(() => expect(relayPlanning.searchRelayPlanningUsers).toHaveBeenCalledWith(expect.objectContaining({ provider_id: 7, platform: 'openai', q: 'bob' })))
	    expect(wrapper.text()).toContain('Engineering / SDK Runtime')
		await wrapper.get('[data-testid="target-user-pagination-0"]').trigger('click')
		await flushPromises()
		expect(relayPlanning.searchRelayPlanningUsers).toHaveBeenLastCalledWith(expect.objectContaining({ page: 2, page_size: 20 }))

    await wrapper.get('[data-testid="add-searched-user-0-2"]').trigger('click')
    await flushPromises()
    expect(relayPlanning.previewRelayPlan).toHaveBeenNthCalledWith(2, expect.objectContaining({
      selected_user_ids: [1, 2],
      member_sources: expect.objectContaining({ '2': 0 }),
      assignments: [expect.objectContaining({ index: 0, user_ids: [1, 2] })],
    }), expect.any(AbortSignal))
	})

	it('keeps a stale user search response out of the rendered results', async () => {
		vi.useFakeTimers()
		try {
			const { wrapper, relayPlanning } = await mountView()
			await fillAndPreview(wrapper)
			let resolveAlice!: (value: unknown) => void
			let resolveBob!: (value: unknown) => void
			relayPlanning.searchRelayPlanningUsers.mockImplementation(({ q }: { q: string }) => new Promise((resolve) => {
				if (q === 'alice') resolveAlice = resolve
				else resolveBob = resolve
			}))

			const search = wrapper.get('[data-testid="target-user-search-0"]')
			await search.setValue('alice')
			await vi.advanceTimersByTimeAsync(300)
			await search.setValue('bob')
			await vi.advanceTimersByTimeAsync(300)

			resolveBob({ data: { data: { items: [{ user_id: 2, relay_user_id: 102, username: 'latest-bob', email: 'bob@example.org', selectable: true }], total: 1, page: 1, page_size: 20 } } })
			await flushPromises()
			expect(wrapper.text()).toContain('latest-bob')

			resolveAlice({ data: { data: { items: [{ user_id: 3, relay_user_id: 103, username: 'stale-alice', email: 'stale@example.net', selectable: true }], total: 1, page: 1, page_size: 20 } } })
			await flushPromises()
			expect(wrapper.text()).not.toContain('stale@example.net')
		} finally {
			vi.useRealTimers()
		}
	})

		it('edits Account assignments in the Preview target before confirmation', async () => {
		vi.useFakeTimers()
		try {
			const { wrapper, relayPlanning } = await mountView()
			relayPlanning.searchRelayPlanningAccounts.mockResolvedValue({ data: { data: { items: [{ id: 12, name: 'Account Beta', platform: 'openai', type: 'apikey', status: 'active', schedulable: true, group_relationships: [] }], total: 1, page: 1, page_size: 20 } } })
			await fillAndPreview(wrapper)

			expect(wrapper.text()).toContain('Account Alpha')
			const search = wrapper.get('[data-testid="target-account-search-0"]')
			await search.setValue('Beta')
			await vi.advanceTimersByTimeAsync(300)
			await flushPromises()
			await wrapper.get('[data-testid="add-target-account-0-12"]').trigger('click')
			await wrapper.get('[data-testid="remove-target-account-0-11"]').trigger('click')
			await wrapper.get('[data-testid="open-execution-confirmation"]').trigger('click')
			await flushPromises()

			expect(relayPlanning.previewRelayPlan).toHaveBeenLastCalledWith(expect.objectContaining({
				assignments: [expect.objectContaining({ desired_accounts: [{ account_id: 12, priority: 1 }] })],
			}), expect.any(AbortSignal))
			} finally {
				vi.useRealTimers()
			}
			})

	it('keeps Account results visible and retries when paging fails', async () => {
		vi.useFakeTimers()
		try {
			const stablePage = { data: { data: { items: [{ id: 12, name: 'Stable Account', platform: 'openai', type: 'apikey', status: 'active', schedulable: true, group_relationships: [] }], total: 45, page: 1, page_size: 20 } } }
			const { wrapper, relayPlanning } = await mountView()
			relayPlanning.searchRelayPlanningAccounts
				.mockResolvedValueOnce(stablePage)
				.mockRejectedValueOnce(new Error('synthetic Account page failure'))
				.mockResolvedValueOnce(stablePage)
			await fillAndPreview(wrapper)

			await wrapper.get('[data-testid="target-account-search-0"]').setValue('Account')
			await vi.advanceTimersByTimeAsync(300)
			await flushPromises()
			await wrapper.get('[data-testid="target-account-pagination-0"]').trigger('click')
			await flushPromises()

			expect(wrapper.text()).toContain('Stable Account')
			expect(wrapper.text()).toContain('synthetic Account page failure')
			const retry = wrapper.findAll('button').find((button) => button.text().includes('Retry'))
			expect(retry).toBeDefined()
			await retry!.trigger('click')
			await flushPromises()
			expect(relayPlanning.searchRelayPlanningAccounts).toHaveBeenCalledTimes(3)
			expect(wrapper.text()).not.toContain('synthetic Account page failure')
		} finally {
			vi.useRealTimers()
		}
	})

		it('shows current Account relationships and adopts them without applying Relay changes', async () => {
		const mapping = {
			id: 9,
			provider_id: 7,
			department_id: 'dept-alpha',
			department_name: 'SDK Framework',
			platform: 'openai',
			template_group_id: 42,
			template_group_name: 'Group Alpha',
			source_group_id: 0,
			source_group_name: '',
			group_ids: [101],
			status: 'active',
			weekly_cost_target: 2500,
			account_management_initialized: false,
			desired_accounts: {},
			account_pools: [{
				target_group_id: 101,
				current: [{ id: 11, name: 'Account Alpha', platform: 'openai', type: 'oauth', status: 'active', schedulable: true, priority: 1 }],
				desired: [],
			}],
			updated_at: '2026-08-20T00:00:00Z',
		}
		const { wrapper, relayPlanning } = await mountView([mapping])
		relayPlanning.adoptCurrentRelayAccounts.mockResolvedValue({ data: { data: { ...mapping, account_management_initialized: true } } })

		await wrapper.get('[data-testid="manage-accounts-9"]').trigger('click')
		expect(wrapper.text()).toContain('Account Alpha')
		expect(wrapper.text()).toContain('Account relationships are not managed yet')

		await wrapper.get('[data-testid="adopt-current-accounts-9"]').trigger('click')
		await flushPromises()
		expect(relayPlanning.adoptCurrentRelayAccounts).toHaveBeenCalledWith(9)
		expect(relayPlanning.saveRelayDesiredAccounts).not.toHaveBeenCalled()
	})

	it('keeps tree account bindings readable during member drift without unlocking account changes', async () => {
		window.history.replaceState({}, '', '/?view=tree')
		const mapping = {
			...treeMapping(9, 'Team Alpha'),
			alignment: 'drifted',
			alignment_issues: [{ kind: 'extra', group_ids: [101], user_id: 1, message: 'Extra member' }],
			account_pools: [{ target_group_id: 101, current: plan.assignments[0].accounts, desired: [] }],
		}
		const { wrapper, relayPlanning } = await mountView([mapping])
		try {
			relayPlanning.previewRelayReplan.mockResolvedValue(treePlanResponse(mapping))
			await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
			await flushPromises()
			await wrapper.get('[data-testid="tree-account-bindings"]').trigger('click')
			await flushPromises()
			expect(wrapper.get('#relay-account-panel').text()).toContain('Account Alpha')
			expect(wrapper.find('[data-testid="adopt-current-accounts-9"]').exists()).toBe(false)
			expect(relayPlanning.adoptCurrentRelayAccounts).not.toHaveBeenCalled()
		} finally {
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it('opens just one confirmation and submits adoption once through repeated clicks', async () => {
		window.history.replaceState({}, '', '/?view=tree')
		const mapping = { ...treeMapping(9, 'Team Alpha'), account_management_initialized: false }
		const { wrapper, relayPlanning } = await mountView([mapping])
		type Confirmation = Awaited<ReturnType<typeof ElMessageBox.confirm>>
		const confirmation = deferredValue<Confirmation>()
		const confirm = vi.spyOn(ElMessageBox, 'confirm').mockReturnValue(confirmation.promise)
		const response = deferredValue<unknown>()
		try {
			relayPlanning.previewRelayReplan.mockResolvedValue(treePlanResponse(mapping))
			relayPlanning.adoptCurrentRelayAccounts.mockReturnValueOnce(response.promise)
			await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
			await flushPromises()
			await wrapper.get('[data-testid="tree-account-bindings"]').trigger('click')
			const adopt = wrapper.get('[data-testid="adopt-current-accounts-9"]')
			await Promise.all([adopt.trigger('click'), adopt.trigger('click')])
			expect(confirm).toHaveBeenCalledTimes(1)
			expect(relayPlanning.adoptCurrentRelayAccounts).not.toHaveBeenCalled()
			confirmation.resolve('confirm' as Confirmation)
			await flushPromises()
			expect(adopt.attributes('disabled')).toBeDefined()
			await adopt.trigger('click')
			response.resolve({ data: { data: { ...mapping, account_management_initialized: true } } })
			await flushPromises()
			expect(relayPlanning.adoptCurrentRelayAccounts).toHaveBeenCalledExactlyOnceWith(9)
			expect(wrapper.find('[data-testid="relay-accounts-read-only"]').exists()).toBe(true)
		} finally {
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it('shows initialized Account relationships read-only and flags a saved pool Relay no longer applies', async () => {
		const mapping = {
			id: 9,
			provider_id: 7,
			department_id: 'dept-alpha',
			department_name: 'SDK Framework',
			platform: 'openai',
			template_group_id: 42,
			template_group_name: 'Group Alpha',
			source_group_id: 0,
			source_group_name: '',
			group_ids: [101],
			status: 'active',
			weekly_cost_target: 2500,
			account_management_initialized: true,
			desired_accounts: { '101': [{ account_id: 11, priority: 1 }, { account_id: 12, priority: 1 }] },
			account_pools: [{
				target_group_id: 101,
				current: [
					{ id: 11, name: 'Account Alpha', platform: 'openai', type: 'oauth', status: 'active', schedulable: true, priority: 1 },
					{ id: 12, name: 'Account Beta', platform: 'openai', type: 'apikey', status: 'error', schedulable: false, priority: 2 },
				],
				desired: [{ account_id: 11, priority: 1 }, { account_id: 12, priority: 1 }],
				saved_desired_ignored: false,
			}],
			updated_at: '2026-08-20T00:00:00Z',
		}
		const { wrapper, relayPlanning } = await mountView([mapping])
		try {
			await wrapper.get('[data-testid="manage-accounts-9"]').trigger('click')
			const panel = wrapper.get('#relay-account-panel')
			expect(panel.text()).toContain('Account Alpha')
			expect(panel.text()).toContain('Account Beta')
			expect(panel.find('[data-testid="relay-accounts-read-only"]').exists()).toBe(true)
			expect(panel.find('[data-testid="relay-saved-desired-ignored"]').exists()).toBe(false)
			expect(panel.find('[data-testid="save-desired-accounts-9"]').exists()).toBe(false)
			expect(panel.find('[data-testid="account-search-9-101"]').exists()).toBe(false)
			await wrapper.get('[data-testid="manage-accounts-9"]').trigger('click')

			const ignored = { ...mapping, account_pools: [{ ...mapping.account_pools[0], saved_desired_ignored: true }] }
			relayPlanning.listRelayGroupMappings.mockResolvedValue({ data: { data: { items: [ignored] } } })
			await treeButton(wrapper, /^Refresh mappings$/).trigger('click')
			await flushPromises()
			await wrapper.get('[data-testid="manage-accounts-9"]').trigger('click')
			expect(wrapper.findAll('[data-testid="relay-saved-desired-ignored"]')).toHaveLength(1)
			expect(wrapper.get('[data-testid="relay-saved-desired-ignored"]').text()).toContain('no longer take effect')
			expect(relayPlanning.saveRelayDesiredAccounts).not.toHaveBeenCalled()
			expect(relayPlanning.executeRelayReplan).not.toHaveBeenCalled()
		} finally {
			wrapper.unmount()
		}
	})

	it('closes the account panel when the refreshed mapping is locked and reopens with the new target', async () => {
		const account = { ...plan.assignments[0].accounts[0], id: 77, name: 'Account Delta' }
		const pool = (id: number) => ({
			target_group_id: id, current: [account], desired: [{ account_id: account.id, priority: 1 }],
		})
		const mapping = { ...treeMapping(9, 'Department Alpha'), account_pools: [pool(101)] }
		const { wrapper, relayPlanning } = await mountView([mapping])
		try {
			await wrapper.get('[data-testid="manage-accounts-9"]').trigger('click')
			expect(wrapper.find('#relay-account-panel').exists()).toBe(true)
			relayPlanning.listRelayGroupMappings.mockResolvedValue({ data: { data: { items: [{ ...mapping, alignment: 'operating' }] } } })
			await treeButton(wrapper, /^Refresh mappings$/).trigger('click')
			await flushPromises()
			expect(wrapper.find('#relay-account-panel').exists()).toBe(false)
			expect(wrapper.get('[data-testid="manage-accounts-9"]').attributes('disabled')).toBeDefined()

			const recovered = { ...mapping, group_ids: [102], account_pools: [pool(102)] }
			relayPlanning.listRelayGroupMappings.mockResolvedValue({ data: { data: { items: [recovered] } } })
			await treeButton(wrapper, /^Refresh mappings$/).trigger('click')
			await flushPromises()
			await wrapper.get('[data-testid="manage-accounts-9"]').trigger('click')
			expect(wrapper.get('#relay-account-panel').text()).toContain('102')
			expect(wrapper.get('#relay-account-panel').text()).toContain('Account Delta')
			expect(relayPlanning.saveRelayDesiredAccounts).not.toHaveBeenCalled()
		} finally {
			wrapper.unmount()
		}
	})

	it('adopts an unmanaged Go account pool with a null desired list and shows it read-only', async () => {
		const account = { ...plan.assignments[0].accounts[0], id: 77, name: 'Account MiXeD' }
		const mapping = {
			...treeMapping(9, 'Department Alpha'),
			group_ids: [101, 102],
			account_management_initialized: false,
			account_pools: [
				{ target_group_id: 101, current: [account], desired: null },
				{ target_group_id: 102, current: [], desired: null },
			],
		}
		const adopted = {
			...mapping, account_management_initialized: true,
			account_pools: [{ ...mapping.account_pools[0], desired: [{ account_id: 77, priority: 1 }] }, mapping.account_pools[1]],
		}
		const { wrapper, relayPlanning } = await mountView([mapping])
		try {
			relayPlanning.adoptCurrentRelayAccounts.mockResolvedValue({ data: { data: adopted } })
			relayPlanning.saveRelayDesiredAccounts.mockResolvedValue({ data: { data: adopted } })
			await wrapper.get('[data-testid="manage-accounts-9"]').trigger('click')
			expect(wrapper.get('#relay-account-panel').text()).toContain('Account MiXeD')
			await wrapper.get('[data-testid="adopt-current-accounts-9"]').trigger('click')
			await flushPromises()
			expect(relayPlanning.adoptCurrentRelayAccounts).toHaveBeenCalledExactlyOnceWith(9)
			expect(wrapper.get('#relay-account-panel').text()).toContain('Account MiXeD')
			expect(wrapper.find('[data-testid="relay-accounts-read-only"]').exists()).toBe(true)
			expect(wrapper.find('[data-testid="save-desired-accounts-9"]').exists()).toBe(false)
			expect(relayPlanning.saveRelayDesiredAccounts).not.toHaveBeenCalled()
		} finally {
			wrapper.unmount()
		}
	})

	it.each(['detached', 'ordinary failure'])('protects the account baseline after the first confirmed write is %s', async (outcome) => {
		window.history.replaceState({}, '', '/?view=tree&safe=0')
		const account = { ...plan.assignments[0].accounts[0], id: 77 }
		const latestAccount = { ...account, id: 88, name: 'Current Account' }
		const mapping = {
			...treeMapping(9, 'Department Alpha'),
			account_pools: [{ target_group_id: 101, current: [account], desired: [{ account_id: 77, priority: 1 }] }],
		}
		const updated = {
			...mapping,
			updated_at: '2026-08-31T01:00:00Z',
			account_pools: [{ target_group_id: 101, current: [latestAccount], desired: [{ account_id: 88, priority: 1 }] }],
		}
		const { wrapper, relayPlanning } = await mountView([mapping])
		relayPlanning.previewRelayReplan.mockImplementation(async (_id: number, request: { assignments?: RelayPlanningAssignment[] }) => treePlanResponse(mapping, request.assignments))
		try {
			await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
			await flushPromises()
			await renameTreeFixtureGroup(wrapper, 9, 'Draft Alpha')
			const inspector = wrapper.get('[data-testid="relay-tree-inspector"]')
			await inspector.get('[data-testid="tree-account-bindings"]').trigger('click')
			expect(wrapper.find('#relay-account-panel').exists()).toBe(true)
			await treeButton(inspector, /^应用改动/).trigger('click')
			await flushPromises()
			relayPlanning.executeRelayReplan.mockRejectedValueOnce(outcome === 'detached'
				? Object.assign(new Error('synthetic timeout'), { code: 'ECONNABORTED' })
				: new Error('synthetic write rejected'))
			if (outcome === 'detached') {
				relayPlanning.listRelayGroupMappings.mockRejectedValue(new Error('synthetic list unavailable'))
			}
			await wrapper.get('[data-testid="confirm-tree-execution"]').trigger('click')
			await flushPromises()
			expect(relayPlanning.executeRelayReplan).toHaveBeenCalledTimes(1)
			if (outcome === 'ordinary failure') {
				expect(wrapper.find('#relay-account-panel').exists()).toBe(true)
				expect(wrapper.find('[data-testid="tree-baseline-retry"]').exists()).toBe(false)
				return
			}
			expect(wrapper.find('#relay-account-panel').exists()).toBe(false)
			expect(inspector.get('[data-testid="tree-account-bindings"]').attributes('disabled')).toBeDefined()
			expect(wrapper.find('[data-testid="tree-baseline-retry"]').exists()).toBe(true)

			relayPlanning.listRelayGroupMappings.mockResolvedValue({ data: { data: { items: [updated] } } })
			await wrapper.get('[data-testid="tree-baseline-retry"]').trigger('click')
			await flushPromises()
			await inspector.get('[data-testid="tree-account-bindings"]').trigger('click')
			expect(wrapper.get('#relay-account-panel').text()).toContain('Current Account')
			expect(relayPlanning.saveRelayDesiredAccounts).not.toHaveBeenCalled()
			expect(relayPlanning.executeRelayReplan).toHaveBeenCalledTimes(1)
		} finally {
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it('defaults an existing managed user to Move Here and exposes Add Additionally', async () => {
		const mapping = {
			id: 9,
			provider_id: 7,
			department_id: 'dept-alpha',
			department_name: 'SDK Framework',
			platform: 'openai',
			template_group_id: 42,
			template_group_name: 'Group Alpha',
			source_group_id: 0,
			source_group_name: '',
			group_ids: [101],
			status: 'active',
			weekly_cost_target: 2500,
			member_assignments: { '1': 101 },
			account_management_initialized: true,
			desired_accounts: {},
			account_pools: [],
			updated_at: '2026-08-20T00:00:00Z',
		}
		const replan = structuredClone({ ...plan, mapping_id: 9, source_group_id: 0, source_group_name: '', assignments: [{ ...plan.assignments[0], target_group_id: 101 }] })
		const withBob = structuredClone({ ...replan, candidates: [...replan.candidates, { ...replan.candidates[0], user_id: 2, relay_user_id: 102, username: 'bob', email: 'bob@example.org', source_member: false, source_group_id: 0 }], assignments: [{ ...replan.assignments[0], user_ids: [1, 2] }] })
		const { wrapper, relayPlanning } = await mountView([mapping])
		relayPlanning.previewRelayReplan.mockResolvedValueOnce({ data: { data: replan } }).mockResolvedValueOnce({ data: { data: withBob } })
		relayPlanning.searchRelayPlanningUsers.mockResolvedValue({ data: { data: { items: [{
			user_id: 2,
			relay_user_id: 102,
			username: 'bob',
			email: 'bob@example.org',
			selectable: true,
			managed_assignments: [{ mapping_id: 8, department_id: 'dept-beta', department_name: 'SDK Runtime', target_group_id: 88 }],
		}], total: 1, page: 1, page_size: 20 } } })

		await wrapper.get('[data-testid="replan-mapping-9"]').trigger('click')
		await flushPromises()
		await wrapper.get('[data-testid="target-user-search-0"]').setValue('bob')
		await vi.waitFor(() => expect(relayPlanning.searchRelayPlanningUsers).toHaveBeenCalledWith(expect.objectContaining({ q: 'bob' })))
		await wrapper.get('[data-testid="add-searched-user-0-2"]').trigger('click')
		await flushPromises()

			expect(relayPlanning.previewRelayReplan).toHaveBeenLastCalledWith(9, expect.objectContaining({
				member_actions: { '2': { mode: 'move_here', from_mapping_id: 8 } },
			}), expect.any(AbortSignal))
			expect(wrapper.text()).toContain('Move here')
			expect(wrapper.text()).toContain('Add additionally')
			expect(wrapper.text()).not.toContain('multiple managed Account pools')
			const addAdditionally = wrapper.findAll('.el-radio-button').find((item) => item.text().includes('Add additionally'))
			expect(addAdditionally).toBeDefined()
				await addAdditionally!.get('input').setValue(true)
				await flushPromises()
				expect(wrapper.text()).toContain('This user will remain in multiple managed Account pools')
			})

	it('restores failed Replan actions in the rendered workflow', async () => {
		const mapping = {
			...structuredClone(renewalMapping),
			source_group_id: 0,
			source_group_name: '',
			group_ids: [101],
			status: 'needs_retry',
			member_assignments: { '2': 101 },
			operation_state: {
				operation: { status: 'needs_retry', key: 'retry-1', intent_hash: 'v1:reviewed' },
				'member:1': { action: 'remove', source_reviewed: 'true', source_group_id: '0', source_removal: 'failed', error: 'synthetic removal failure', step_identity: 'v1:remove' },
				'member:2': { action: 'move_here', from_mapping_id: '8', source_removal: 'failed', error: 'synthetic move failure', step_identity: 'v1:move' },
			},
		}
		const replan = structuredClone({
			...plan,
			mapping_id: 9,
			source_group_id: 0,
			source_group_name: '',
			candidates: [{ ...plan.candidates[0], user_id: 2, relay_user_id: 102, username: 'bob', email: 'bob@example.org' }],
			assignments: [{ ...plan.assignments[0], target_group_id: 101, user_ids: [2] }],
		})
		const { wrapper, relayPlanning } = await mountView([mapping])
		relayPlanning.previewRelayReplan.mockResolvedValue({ data: { data: replan } })

		await wrapper.get('[data-testid="replan-mapping-9"]').trigger('click')
		await flushPromises()

		expect(relayPlanning.previewRelayReplan).toHaveBeenCalledWith(9, {
			removed_user_ids: [1],
			member_actions: { '2': { mode: 'move_here', from_mapping_id: 8 } },
		}, expect.any(AbortSignal))
		expect(wrapper.text()).toContain('Move here')
		expect(wrapper.get('[data-testid="legacy-review-lock"]').text()).toContain('Exact operation can continue')
		expect(wrapper.get('fieldset[aria-disabled="true"]').attributes('disabled')).toBeDefined()
		expect(wrapper.get('[data-testid="open-execution-confirmation"]').attributes('disabled')).toBeUndefined()
		expect(wrapper.text()).not.toContain('Restore')
		expect(wrapper.get('[data-testid="removed-member-source-1"]').attributes('disabled')).toBeDefined()
	})

	it('requires manual intervention for incomplete legacy state and exposes no hidden actions', async () => {
		const mapping = {
			...structuredClone(renewalMapping),
			status: 'needs_retry',
			operation_state: { operation: { status: 'needs_retry' }, 'member:1': { subscription: 'failed', error: 'synthetic legacy failure' } },
		}
		const { wrapper, relayPlanning } = await mountView([mapping])
		const containment = wrapper.get('[data-testid="mapping-containment-9"]')
		expect(containment.text()).toContain('Manual intervention required')
		for (const testID of ['replan-mapping-9', 'renew-mapping-9', 'rebind-mapping-9', 'manage-accounts-9']) {
			expect(wrapper.get(`[data-testid="${testID}"]`).attributes('disabled')).toBeDefined()
			await wrapper.get(`[data-testid="${testID}"]`).trigger('click')
		}
		expect(relayPlanning.previewRelayReplan).not.toHaveBeenCalled()
		expect(relayPlanning.previewRelayMappingRenewal).not.toHaveBeenCalled()
		expect(wrapper.text()).not.toContain('Restore')

		const wide = await mountView([mapping], true)
		expect(wide.wrapper.find('[data-testid="mapping-table-layout"]').exists()).toBe(true)
		expect(wide.wrapper.get('[data-testid="mapping-containment-9"]').text()).toContain('Manual intervention required')
		expect(wide.wrapper.get('[data-testid="replan-mapping-9"]').attributes('disabled')).toBeDefined()
	})

	it.each([false, true])('opens standard Replan for unowned Account drift (wide: %s)', async (wide) => {
		const mapping = {
			...structuredClone(existingMapping),
			alignment: 'drifted',
			alignment_differences: ['target group 101 (Group Beta) account relationships drifted: expected Accounts []; observed Accounts [62 (Account Alpha), 111 (Account Beta)]'],
			warnings: ['target group 101 (Group Beta) has multiple Accounts'],
		}
		const replan = structuredClone({ ...plan, mapping_id: 9, assignments: [{ ...plan.assignments[0], target_group_id: 101 }] })
		const { wrapper, relayPlanning } = await mountView([mapping], wide)
		relayPlanning.previewRelayReplan.mockResolvedValue({ data: { data: replan } })

		const button = wrapper.get('[data-testid="replan-mapping-9"]')
		expect(button.attributes('disabled')).toBeUndefined()
		expect(wrapper.text().match(/Target Group #101 \(Group Beta\) Account relationships drifted: expected \[\]; observed \[62 \(Account Alpha\), 111 \(Account Beta\)\]/g)).toHaveLength(1)
		expect(wrapper.text().match(/Target Group #101 \(Group Beta\) has multiple Accounts/g)).toHaveLength(1)
		await button.trigger('click')
		await flushPromises()
		expect(relayPlanning.previewRelayReplan).toHaveBeenCalledWith(9, {}, expect.any(AbortSignal))
	})

	it('renders only the last confirmed Replan roster as selected', async () => {
		const mapping = {
			...structuredClone(renewalMapping),
			source_group_id: 42,
			source_group_name: 'Group Alpha',
			group_ids: [101],
			member_assignments: { '1': 101 },
			member_sources: { '1': 42 },
		}
		const replan = structuredClone({
			...plan,
			mapping_id: 9,
			candidates: [
				{ ...plan.candidates[0], selected: true },
				{ ...plan.candidates[0], user_id: 2, relay_user_id: 102, username: 'bob', email: 'bob@example.org', selected: false },
			],
			assignments: [{ ...plan.assignments[0], target_group_id: 101, user_ids: [1] }],
		})
		const { wrapper, relayPlanning } = await mountView([mapping])
		relayPlanning.previewRelayReplan.mockResolvedValue({ data: { data: replan } })

		await wrapper.get('[data-testid="replan-mapping-9"]').trigger('click')
		await flushPromises()

		expect(wrapper.get('[data-testid="suggested-group-0"]').text()).toContain('alice')
		expect(wrapper.get('[data-testid="suggested-group-0"]').text()).not.toContain('bob')
		expect((wrapper.get('[data-testid="candidate-target-2"]').element as HTMLSelectElement).value).toBe('')
	})

	it('retains Rebind inputs after a rejected update and reloads only after explicit retry', async () => {
		const mapping = { ...existingMapping, group_ids: [101, 102] }
		const { wrapper, relayPlanning } = await mountView([mapping])
		const error = vi.spyOn(ElMessage, 'error').mockImplementation(() => undefined as any)
		const success = vi.spyOn(ElMessage, 'success').mockImplementation(() => undefined as any)
		relayPlanning.rebindRelayGroupMapping.mockRejectedValueOnce({ response: { status: 422, data: { message: 'Group #102 still has members' } } })
			.mockResolvedValueOnce({ data: { data: mapping } })
		await wrapper.get('[data-testid="rebind-mapping-9"]').trigger('click')
		const targets = () => wrapper.findAllComponents({ name: 'ElSelect' }).find(item => item.attributes('data-testid') === 'rebind-targets-select')!
		targets().vm.$emit('update:modelValue', [101])
		await flushPromises()
		const submit = () => wrapper.get('[data-testid="confirm-rebind"]')
		await submit().trigger('click')
		await flushPromises()
		expect(error).toHaveBeenCalledWith('Group #102 still has members')
		expect(success).not.toHaveBeenCalled()
		expect(relayPlanning.rebindRelayGroupMapping).toHaveBeenCalledWith(9, expect.objectContaining({ group_ids: [101] }))
		expect(targets().props('modelValue')).toEqual([101])
		targets().vm.$emit('update:modelValue', [102, 101])
		await flushPromises()
		await submit().trigger('click')
		await flushPromises()
		expect(relayPlanning.rebindRelayGroupMapping).toHaveBeenLastCalledWith(9, expect.objectContaining({ group_ids: [102, 101] }))
		expect(success).toHaveBeenCalledTimes(1)
		expect(wrapper.findAllComponents(ElDrawer).some(item => item.props('modelValue'))).toBe(false)
		wrapper.unmount()
	})

	it('opens one centered Rebind form and locks the final submission', async () => {
		const mapping = {
			id: 9,
			provider_id: 7,
			department_id: 'dept-alpha',
			department_name: 'SDK Framework',
			platform: 'openai',
			template_group_id: 42,
			template_group_name: 'Group Alpha',
			source_group_id: 42,
			source_group_name: 'Group Alpha',
			group_ids: [101],
			status: 'active',
			weekly_cost_target: 2500,
			account_management_initialized: false,
			desired_accounts: {},
			account_pools: [],
			updated_at: '2026-08-20T00:00:00Z',
		}
		let resolveRebind!: (value: unknown) => void
		const pending = new Promise((resolve) => { resolveRebind = resolve })
		const { wrapper, relayPlanning } = await mountView([mapping])
		const prompt = vi.spyOn(ElMessageBox, 'prompt').mockRejectedValue('cancel')
		relayPlanning.rebindRelayGroupMapping.mockReturnValue(pending)

		await wrapper.get('[data-testid="rebind-mapping-9"]').trigger('click')
		const drawer = wrapper.findAllComponents(ElDrawer).find((item) => item.props('modelValue') === true)
		expect(prompt).not.toHaveBeenCalled()
		expect(drawer?.props('direction')).toBe('rtl')
		const departmentPicker = wrapper.get('[data-testid="rebind-department-select"]')
		expect(departmentPicker.element.parentElement?.classList.contains('min-w-0')).toBe(true)
		expect(wrapper.find('[data-testid="rebind-template-select"]').exists()).toBe(true)
		expect(wrapper.find('[data-testid="rebind-source-select"]').exists()).toBe(true)
		expect(wrapper.find('[data-testid="rebind-targets-select"]').exists()).toBe(true)
		expect(relayPlanning.rebindRelayGroupMapping).not.toHaveBeenCalled()

		await wrapper.get('[data-testid="confirm-rebind"]').trigger('click')
		expect(relayPlanning.rebindRelayGroupMapping).toHaveBeenCalledTimes(1)
		expect(relayPlanning.rebindRelayGroupMapping).toHaveBeenCalledWith(9, {
			department_id: 'dept-alpha',
			template_group_id: 42,
			source_group_id: 42,
			group_ids: [101],
		})
		await wrapper.get('[data-testid="confirm-rebind"]').trigger('click')
		expect(relayPlanning.rebindRelayGroupMapping).toHaveBeenCalledTimes(1)

		resolveRebind({ data: { data: mapping } })
		await flushPromises()
	})

	it.each([
		['resume', 'leave'], ['resume', 'replace'], ['restore', 'replace'],
		['resume', 'rotate'], ['rebind', 'leave'], ['rebind', 'replace'],
		['rebind', 'error'], ['rebind', 'rotate'], ['replan', 'replace'],
		['repair', 'replace'], ['repair', 'leave'], ['repair', 'rotate'],
		['repair', 'stale'], ['resume', 'timeout'], ['renewal', 'timeout'],
	])('scopes %s receipt effects to the submitting page (%s)', async (action, change) => {
		const renewal = action === 'resume' || action === 'restore'
		const repair = action === 'repair'
		const fixture = repairFixture()
		window.history.replaceState({}, '', repair ? '/?view=tree' : '/?view=list')
		replaceBrowserSession({ accessToken: 'fixture-a', refreshToken: null })
		const row = renewal ? { ...existingMapping, alignment: 'operating', active_operation: interruptedOperation }
			: repair ? fixture.mapping : action === 'renewal' ? renewalMapping : existingMapping
		const { wrapper, relayPlanning: api } = await mountView([row])
		const receipt = deferredValue<any>()
		const click = async (id: string) => {
			await wrapper.get('[data-testid="' + id + '"]').trigger('click')
			await flushPromises()
		}
		const call = renewal ? api.confirmRelayPlanningRecovery : repair ? api.executeRelayMappingRepair
			: action === 'replan' ? api.executeRelayReplan : action === 'renewal' ? api.executeRelayMappingRenewal : api.rebindRelayGroupMapping
		call.mockReturnValueOnce(receipt.promise)
		try {
			if (renewal) {
				await click(action + '-operation-9')
				await click('confirm-recovery')
			} else if (action === 'renewal') {
				await click('renew-mapping-9')
				await click('confirm-renewal')
			} else if (repair) {
				api.previewRelayMappingRepair.mockResolvedValueOnce({ data: { data: fixture.preview } })
				await treeButton(wrapper, /^修复$/).trigger('click')
				await flushPromises()
				await wrapper.get('[data-testid="tree-issue-table"] input').setValue(true)
				await treeButton(wrapper, /^开始修复$/).trigger('click')
				await treeButton(wrapper, /^确认修复$/).trigger('click')
				await flushPromises()
			} else if (action === 'replan') {
				api.previewRelayReplan.mockResolvedValue(treePlanResponse(existingMapping))
				await click('replan-mapping-9')
				await click('open-execution-confirmation')
				await click('confirm-execution')
			} else {
				await click('rebind-mapping-9')
				await click('confirm-rebind')
			}
			expect(call).toHaveBeenCalledTimes(1)
			if (change === 'leave' || change === 'error') wrapper.unmount()
			else if (change === 'rotate') rotateBrowserSession(readBrowserSession().generation, { accessToken: 'rotated-a', refreshToken: null })
			else localStorage.setItem('token', 'fixture-b')
			const notices = ['success', 'error', 'warning', 'info'].map(kind =>
				vi.spyOn(ElMessage, kind as 'success').mockImplementation(() => undefined as any))
			const prior = api.listRelayGroupMappings.mock.calls.length
			if (change === 'stale') receipt.reject(Object.assign(new Error(), { response: { status: 409, data: { details: { error_code: 'stale_relay_repair' } } } }))
			else if (change === 'timeout') receipt.reject(new Error('timeout of 3000ms exceeded'))
			else if (change === 'error') receipt.reject(new Error('stale rejection'))
			else receipt.resolve({ data: { data: repair ? { mapping_id: fixture.mapping.id, applied: 1 } : { lifecycle: 'applied', plan, groups: [], members: [], accounts: [] } } })
			await flushPromises()
			expect(call).toHaveBeenCalledTimes(1)
			if (change === 'stale') expect(api.previewRelayMappingRepair).toHaveBeenCalledTimes(1)
			if (action === 'renewal') expect(api.previewRelayMappingRenewal).toHaveBeenCalledTimes(1)
			if (change === 'rotate') expect(notices[0]).toHaveBeenCalledTimes(1)
			else {
				for (const notice of notices) expect.soft(notice).not.toHaveBeenCalled()
				expect(api.listRelayGroupMappings.mock.calls).toHaveLength(prior)
			}
		} finally {
			if (change !== 'leave' && change !== 'error') wrapper.unmount()
			clearBrowserSession()
			window.history.replaceState({}, '', '/')
		}
	})

	it.each([['list', 'en-US'], ['tree', 'en-US'], ['list', 'zh-CN'], ['tree', 'zh-CN']] as const)('prevents %s recovery of a residual inactive subscription until a fresh review (%s)', async (view, language) => {
		await setLocale(language)
		window.history.replaceState({}, '', '/?view=' + view)
		const row = { ...existingMapping, alignment: 'operating', active_operation: interruptedOperation }
		const { wrapper, relayPlanning: api } = await mountView([row])
		const open = async () => {
			await wrapper.get('[data-testid="' + (view === 'tree' ? 'tree-recovery-9' : 'resume-operation-9') + '"]').trigger('click')
			await flushPromises()
		}
		try {
			api.previewRelayPlanningRecovery.mockRejectedValueOnce({ response: { status: 422, data: { details: {
				error_code: 'merge_relationship_changed', reason: 'residual_subscription', mapping_id: 9, member_id: 5, group_id: 102,
			} } } })
			await open()
			const error = wrapper.get('[data-testid="recovery-error"]').text()
			for (const fragment of ['#5', '#102', language === 'zh-CN' ? '原目标订阅仍存在' : 'subscription still exists']) expect.soft(error).toContain(fragment)
			expect(wrapper.get('[data-testid="confirm-recovery"]').attributes('disabled')).toBeDefined()
			expect(api.confirmRelayPlanningRecovery).not.toHaveBeenCalled()
			await wrapper.get('[data-testid="recovery-dialog"]').findAll('button').find(button => button.text() === (language === 'zh-CN' ? '取消' : 'Cancel'))!.trigger('click')
			await flushPromises()
			await open()
			expect(wrapper.get('[data-testid="confirm-recovery"]').attributes('disabled')).toBeUndefined()
		} finally {
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it('reviews and confirms explicit durable recovery commands on the mobile mapping card', async () => {
		const mapping = { ...structuredClone(existingMapping), baseline_revision: 1, alignment: 'operating', alignment_differences: [], active_operation: structuredClone(interruptedOperation) }
		const { wrapper, relayPlanning } = await mountView([mapping], false)
		expect(wrapper.find('[data-testid="mapping-card-layout"]').exists()).toBe(true)
		expect(wrapper.text()).toContain('Operating')
		expect(wrapper.text()).toContain('Interrupted')
		expect(wrapper.find('[data-testid="resume-operation-9"]').exists()).toBe(true)
		expect(wrapper.find('[data-testid="restore-operation-9"]').exists()).toBe(true)
		expect(wrapper.get('[data-testid="replan-mapping-9"]').attributes('disabled')).toBeDefined()

		await wrapper.get('[data-testid="resume-operation-9"]').trigger('click')
		await flushPromises()
		expect(relayPlanning.previewRelayPlanningRecovery).toHaveBeenCalledWith(77, 'resume')
		expect(wrapper.get('[data-testid="recovery-dialog"]').text()).toContain('target:0:api-keys:101:42:12345678901234567890')

		await wrapper.get('[data-testid="confirm-recovery"]').trigger('click')
		await flushPromises()
		expect(relayPlanning.confirmRelayPlanningRecovery).toHaveBeenCalledWith(77, {
			direction: 'resume',
			expected_baseline_revisions: { '9': 1 },
			expected_relationship_fingerprint: 'sha256:recovery-preview',
		}, false)
	})

	it('shows exact external blocker without a recovery or generic retry command', async () => {
		const blocked = {
			...structuredClone(interruptedOperation),
			lifecycle: 'blocked_external',
			external_blocker: { resource_type: 'api_key', resource_id: 501, relationship: 'api-key-move' },
		}
		const mapping = { ...structuredClone(existingMapping), baseline_revision: 1, alignment: 'operating', alignment_differences: [], active_operation: blocked }
		const { wrapper } = await mountView([mapping], false)
		expect(wrapper.find('[data-testid="mapping-external-blocker-9"]').exists()).toBe(true)
		expect(wrapper.find('[data-testid="resume-operation-9"]').exists()).toBe(false)
		expect(wrapper.find('[data-testid="restore-operation-9"]').exists()).toBe(false)
		expect(wrapper.text()).not.toContain('Retry')
	})

	it('renders the tree workbench as the only relay planning surface', async () => {
		window.history.replaceState({}, '', '/?view=tree')
		const mapping = structuredClone(existingMapping)
		const { wrapper } = await mountView([mapping], false)
		await flushPromises()
		expect(wrapper.find('[data-testid="relay-tree-workbench"]').exists()).toBe(true)
		expect(wrapper.find('[data-testid="mapping-card-layout"]').exists()).toBe(false)
		expect(wrapper.find('[data-testid="tree-view-toggle"]').exists()).toBe(false)
		window.history.replaceState({}, '', '/')
	})

	it('ignores the old safe query and keeps draft-first editing', async () => {
		window.history.replaceState({}, '', '/?view=tree&safe=1')
		const mapping = structuredClone(existingMapping)
		const { wrapper, relayPlanning } = await mountView([mapping], false)
		relayPlanning.previewRelayReplan.mockResolvedValue(treePlanResponse(mapping))
		await flushPromises()
		expect(wrapper.find('[data-testid="tree-safe-banner"]').exists()).toBe(false)
		await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
		await flushPromises()
		expect(wrapper.text()).toContain('确认前只改本地计划')
		window.history.replaceState({}, '', '/')
	})

	it('does not total partial Relay details as zero or count a saved pool as plan Accounts', async () => {
		window.history.replaceState({}, '', '/?view=tree')
		const saved = {
			...existingMapping, group_ids: [101, 102],
			desired_accounts: { '101': [{ account_id: 11, priority: 1 }], '102': [] },
			account_pools: [{ target_group_id: 101, current: [], desired: null }],
		}
		const { wrapper, relayPlanning } = await mountView([saved])
		// Inspect the partial summary before the selected plan has returned.
		const pending = deferredValue<object>()
		relayPlanning.previewRelayReplan.mockReturnValueOnce(pending.promise)
		try {
			const first = wrapper.get('[data-testid="tree-group-head-9-0"]')
			const second = wrapper.get('[data-testid="tree-group-head-9-1"]')
			expect(first.text()).toContain('方案账号 0')
			expect(second.text()).toContain('方案账号 —')
			await wrapper.get('[data-testid="tree-group-toggle-9-1"]').trigger('click')
			expect(wrapper.get('[data-testid="tree-group-9-1"]').text()).toContain('账号信息暂不可用')
		await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
			await flushPromises()
			const inspector = wrapper.get('[data-testid="relay-tree-inspector"]')
			expect(inspector.get('[data-testid="tree-inspector-plan-accounts"]').text()).toBe('方案账号—')
			expect(inspector.text()).not.toContain('Relay 关联')
			} finally {
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it('stages and undoes an existing mapping rename without changing another department', async () => {
		window.history.replaceState({}, '', '/?view=tree')
		const productMapping = {
			...structuredClone(existingMapping),
			id: 10,
			department_id: 'dept-product',
			department_name: '产品部',
			group_ids: [102],
			member_assignments: {},
		}
		const { wrapper, relayPlanning } = await mountView([structuredClone(existingMapping), productMapping], false)
		const originalName = plan.assignments[0].target_group_name
		const replan = structuredClone({
			...plan,
			mapping_id: 9,
			assignments: [{ ...plan.assignments[0], target_group_id: 101, current_target_group_name: originalName }],
		})
		relayPlanning.previewRelayReplan.mockResolvedValue({ data: { data: replan } })
		await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
		await flushPromises()
		const target = wrapper.get('[data-testid="tree-group-head-9-0"]')
		const neighbor = wrapper.get('[data-testid="tree-group-head-10-0"]')
		const neighborBefore = neighbor.text()
		await target.get('[data-testid="tree-group-rename-trigger-9-0"]').trigger('click')
		const input = target.get('[data-testid="tree-group-rename-9-0"]')
		await input.setValue('SDK Framework-openai-renamed')
		await input.trigger('keydown.enter')
		expect(target.text()).toContain('SDK Framework-openai-renamed')
		expect(neighbor.text()).toBe(neighborBefore)
		expect(wrapper.text()).toContain('应用改动（1 处改动）')

		await wrapper.get('[data-testid="tree-undo"]').trigger('click')
		expect(target.text()).toContain(originalName)
		expect(neighbor.text()).toBe(neighborBefore)
		expect(wrapper.text()).not.toContain('应用改动（1 处改动）')
		expect(relayPlanning.executeRelayReplan).not.toHaveBeenCalled()
		window.history.replaceState({}, '', '/')
	})

	it.each([
		{ action: 'leaving the page', switchMapping: false },
		{ action: 'switching mappings', switchMapping: true },
	])('cancels the in-flight tree review when $action', async ({ switchMapping }) => {
		window.history.replaceState({}, '', '/?view=tree')
		const mapping = structuredClone(existingMapping)
		const otherMapping = { ...mapping, id: 10, department_id: 'dept-beta', department_name: 'Department Beta', group_ids: [102] }
		const replan = structuredClone({
			...plan,
			mapping_id: mapping.id,
			assignments: [{ ...plan.assignments[0], target_group_id: 101 }],
		})
		const api = await import('@/api/relayPlanning')
		const realAPI = await vi.importActual<typeof api>('@/api/relayPlanning')
		vi.mocked(api.previewRelayReplan).mockImplementation(realAPI.previewRelayReplan)
		const originalAdapter = client.defaults.adapter
		const dispatched = vi.fn()
		const canceled = vi.fn()
		client.defaults.adapter = async (config) => {
			const review = config.url?.endsWith('/9/replan') && JSON.parse(config.data).assignments
			const prefetch = config.url?.endsWith('/10/replan')
			if (review || prefetch) {
				const kind = review ? 'review' : 'prefetch'
				dispatched(kind, JSON.parse(config.data).omit_global_rank)
				return new Promise((_resolve, reject) => {
					config.signal?.addEventListener?.('abort', () => {
						canceled(kind)
						reject(new CanceledError())
					}, { once: true })
				})
			}
			return {
				config, status: 200, statusText: 'OK', headers: {},
				data: { data: config.url?.endsWith('/9/replan') ? replan : {} },
			}
		}

		const { wrapper } = await mountView([mapping, otherMapping])
		await hoverTreeFixtureGroup(wrapper, 10)
		try {
			await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
			await flushPromises()
			const button = wrapper.findAll('button').find((item) => item.text() === '应用改动')!
			await button.trigger('click')
			await flushPromises()
			expect(button.attributes('aria-busy')).toBe('true')
			expect(dispatched).toHaveBeenCalledWith('review', true)
			expect(dispatched).toHaveBeenCalledWith('prefetch', true)
			expect(canceled).not.toHaveBeenCalled()
			if (switchMapping) {
				await wrapper.get('[data-testid="tree-group-head-10-0"]').trigger('click')
				await flushPromises()
				expect(canceled.mock.calls).toEqual([['review']])
			}
		} finally {
			wrapper.unmount()
			await flushPromises()
			client.defaults.adapter = originalAdapter
			window.history.replaceState({}, '', '/')
		}
		expect(canceled.mock.calls.map(([kind]) => kind).sort()).toEqual(['prefetch', 'review'])
		expect(api.executeRelayReplan).not.toHaveBeenCalled()
	})

	it.each(['complete', 'deactivated', 'interrupted account', 'interrupted transfer'])('rechecks a mixed transfer after an account removal (%s)', async (outcome) => {
		window.history.replaceState({}, '', '/?view=tree&safe=0')
		const a = treeMapping(9, 'Department Alpha')
		const first = { ...plan.assignments[0].accounts[0], id: 88, name: 'Account Beta' }
		const kept = { ...first, id: 89, name: 'Account Gamma' }
		const b = { ...treeMapping(10, 'Department Beta'), account_management_initialized: true,
			account_pools: [{ target_group_id: 102, current: [first, kept], desired: [] }] }
		const api = await import('@/api/relayPlanning') as any
		let writes = 0
		const errors = vi.spyOn(ElMessage, 'error')
		const successes = vi.spyOn(ElMessage, 'success')
		api.previewRelayReplan.mockImplementation(async (id: number, request: { assignments?: RelayPlanningAssignment[], member_actions?: object }) => {
			if (id === a.id) return treePlanResponse(a, request.assignments)
			const result = treePlanResponse(b, request.assignments)
			const target = result.data.data.assignments[0]
			const desired = request.assignments?.[0].desired_accounts
			target.accounts = desired
				? [first, kept].filter((account) => desired.some((item) => item.account_id === account.id))
				: writes ? [kept] : [first, kept]
			target.desired_accounts = target.accounts.map((account) => ({ account_id: account.id, priority: 1 }))
			const wouldRestore = writes && request.member_actions && target.accounts.some((item) => item.id === 88)
			return { data: { data: { ...result.data.data, relationship_fingerprint: 'baseline-' + writes, effects_fingerprint: wouldRestore ? 'restore-account' : 'reviewed' } } }
		})
		const { wrapper } = await mountView([a, b])
		try {
			await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
			await flushPromises()
			await wrapper.get('[data-testid="tree-member-1"]').trigger('dragstart', { dataTransfer: { setData: () => {}, effectAllowed: 'move' } })
			await wrapper.get('[data-testid="tree-group-10-0"]').trigger('drop', { dataTransfer: { getData: () => 'user:1' } })
			await flushPromises()
			await wrapper.get('[data-testid="tree-account-88"]').trigger('click')
			await wrapper.get('[data-testid="relay-tree-workbench"]').trigger('keydown', { key: 'Delete' })
			await flushPromises()
			await treeButton(wrapper, /^应用改动/).trigger('click')
			await flushPromises()
			api.executeRelayReplan.mockImplementation(async (_id: number, request: { assignments?: RelayPlanningAssignment[] }) => {
				writes++
				const interrupted = (writes === 1 && outcome === 'interrupted account') || (writes === 2 && outcome === 'interrupted transfer')
				const mappings = [{ mapping_id: 10, role: 'destination', status: interrupted ? 'skipped' : 'succeeded' }]
				const accounts = writes === 1 && outcome === 'deactivated' ? [
					{ target_group_id: 103, status: 'no_accounts', error: 'target group has no desired account relationship' },
					{ target_group_id: 103, status: 'deactivated' },
				] : []
				return { data: { data: { plan: treePlanResponse(b, request.assignments).data.data, members: [], groups: [], accounts, mappings } } }
			})
			successes.mockClear()
			await wrapper.get('[data-testid="confirm-tree-execution"]').trigger('click')
			await flushPromises()
			if (outcome.startsWith('interrupted')) {
				expect(writes).toBe(outcome === 'interrupted account' ? 1 : 2)
				expect(successes).not.toHaveBeenCalled()
				expect(errors).toHaveBeenCalledWith(expect.stringMatching(/操作中断|Operation interrupted/))
				return
			}
			expect(writes).toBe(2)
			const transfer = api.executeRelayReplan.mock.calls[1][1]
			expect(transfer.member_actions['1'].mode).toBe('move_here')
			expect(transfer.assignments[0].accounts.map((item: { id: number }) => item.id)).toEqual([89])
		} finally {
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it.each(['source locked', 'second source locked', 'source gone', 'source revised', 'target locked', 'unrelated', 'copy'])('poll after transfer review: %s', async change => {
		vi.useFakeTimers()
		window.history.replaceState({}, '', '/?view=tree')
		const a = treeMapping(9, 'Alpha')
		const b = treeMapping(10, 'Beta')
		const second = { ...treeMapping(12, 'Second'), member_assignments: { '2': 104 } }
		const peer = { ...pollingPeer, id: 11, department_id: 'dept-other', group_ids: [103] }
		const api = await import('@/api/relayPlanning') as any
		api.previewRelayReplan.mockImplementation((id: number, request: { assignments?: RelayPlanningAssignment[] }) =>
			Promise.resolve(treePlanResponse(id === a.id ? a : b, request.assignments)))
		const { wrapper } = await mountView([a, b, peer, second])
		try {
			await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
			await flushPromises()
			if (change === 'copy') await treeButton(wrapper, /^复制$/).trigger('click')
			await wrapper.get('[data-testid="tree-member-1"]').trigger('dragstart', { dataTransfer: { setData: () => {}, effectAllowed: 'move' } })
			await wrapper.get('[data-testid="tree-group-10-0"]').trigger('drop', { dataTransfer: { getData: () => 'user:1' } })
			await flushPromises()
			if (change === 'second source locked') {
				wrapper.getComponent({ name: 'RelayTreeWorkbench' }).vm.$emit('transfer-member', {
					mode: 'move', userID: 2, userName: 'bob', sourceMappingID: 12, sourceMappingName: 'Second',
					sourceGroupIndex: 0, sourceGroupName: 'Group Delta', targetMappingID: 10, targetMappingName: 'Beta',
					targetGroupID: 102, targetGroupIndex: 0, targetGroupName: 'Group Beta',
				})
				await flushPromises()
			}
			await treeButton(wrapper, /^应用改动/).trigger('click')
			await flushPromises()
			const submit = () => wrapper.get('[data-testid="confirm-tree-execution"]')
			expect(submit().attributes('disabled')).toBeUndefined()
			const locked = { alignment: 'operating', active_operation: peer.active_operation }
			const items = [
				...(change === 'source gone' ? [] : [{ ...a, ...(change === 'source revised' ? { baseline_revision: 2 }
					: change === 'source locked' || change === 'copy' ? locked : {}) }]),
				{ ...b, ...(change === 'target locked' ? locked : {}) }, peer,
				{ ...second, ...(change === 'second source locked' ? locked : {}) },
			]
			api.listRelayGroupMappings.mockResolvedValue({ data: { data: { items } } })
			await vi.advanceTimersByTimeAsync(5100)
			await flushPromises()
			if (change === 'unrelated' || change === 'copy') {
				expect(submit().attributes('disabled')).toBeUndefined()
			} else {
				await submit().trigger('click')
				expect(api.executeRelayReplan).not.toHaveBeenCalled()
				expect(submit().attributes('disabled')).toBeDefined()
				expect(wrapper.get('[data-testid="diff-details-blocker"]').text()).toContain('返回调整')
			}
		} finally {
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
			vi.useRealTimers()
		}
	})

	it.each(['switching to a prefetched mapping', 'leaving the page', 'target effects change'])('rechecks effects during a confirmed cross-mapping batch (%s)', async (action) => {
		window.history.replaceState({}, '', '/?view=tree&safe=0')
		const [a, b] = [treeMapping(9, 'Department Alpha'), treeMapping(10, 'Department Beta')]
		const heldPrefetch = deferredValue<ReturnType<typeof treePlanResponse>>()
		const heldExecution = deferredValue<{ data: { data: object } }>()
		const api = await import('@/api/relayPlanning') as any
		let bReads = 0
		api.previewRelayReplan.mockImplementation((id: number, request: { assignments?: RelayPlanningAssignment[] }) => {
			if (id === b.id && ++bReads === 1) return heldPrefetch.promise
			if (id === b.id && action === 'target effects change' && request.assignments && bReads > 3) {
				const changed = treePlanResponse(b, request.assignments)
				return Promise.resolve({ data: { data: { ...changed.data.data, relationship_fingerprint: 'changed', effects_fingerprint: 'new-key' } } })
			}
			return Promise.resolve(treePlanResponse(id === a.id ? a : b, request.assignments))
		})
		const { wrapper } = await mountView([a, b])
		await hoverTreeFixtureGroup(wrapper, 10)
		let mounted = true
		try {
			await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
			await flushPromises()
			await renameTreeFixtureGroup(wrapper, 9, 'Draft Alpha')
			await wrapper.get('[data-testid="tree-member-1"]').trigger('dragstart', { dataTransfer: { setData: () => {}, effectAllowed: 'move' } })
			await wrapper.get('[data-testid="tree-group-10-0"]').trigger('drop', { dataTransfer: { getData: () => 'user:1' } })
			await flushPromises()
			await treeButton(wrapper, /^应用改动/).trigger('click')
			await flushPromises()

			api.executeRelayReplan.mockImplementation((id: number, request: { assignments?: RelayPlanningAssignment[] }) => id === a.id
				? heldExecution.promise
				: Promise.resolve({ data: { data: { plan: treePlanResponse(b, request.assignments).data.data, groups: [], accounts: [], members: [] } } }))
			await wrapper.get('[data-testid="confirm-tree-execution"]').trigger('click')
			await flushPromises()
			expect(api.executeRelayReplan.mock.calls.map(([id]: [number]) => id)).toEqual([9])
			if (action === 'switching to a prefetched mapping') {
				await wrapper.get('[data-testid="tree-group-head-10-0"]').trigger('click')
				await flushPromises()
			} else {
				api.listRelayGroupMappings.mockClear()
				wrapper.unmount()
				mounted = false
			}
			heldExecution.resolve({ data: { data: { plan: treePlanResponse(a).data.data, groups: [], accounts: [], members: [] } } })
			await flushPromises()

			if (action === 'target effects change') {
				heldPrefetch.resolve(treePlanResponse(b))
				expect(api.executeRelayReplan.mock.calls.map(([id]: [number]) => id)).toEqual([9])
				return
			}
			expect(api.executeRelayReplan.mock.calls.map(([id]: [number]) => id)).toEqual([9, 10])
			expect(api.executeRelayReplan).toHaveBeenLastCalledWith(10, expect.objectContaining({
				omit_global_rank: true,
				member_actions: { '1': { mode: 'move_here', from_mapping_id: 9 } },
				expected_relationship_fingerprint: treePlanResponse(b).data.data.relationship_fingerprint,
			}))
			expect(api.previewRelayReplan).toHaveBeenCalledWith(10, { omit_global_rank: true }, expect.any(AbortSignal))
			expect(api.previewRelayReplan).toHaveBeenCalledWith(10, expect.objectContaining({ omit_global_rank: true, member_actions: { '1': { mode: 'move_here', from_mapping_id: 9 } } }), expect.any(AbortSignal))
			heldPrefetch.resolve(treePlanResponse(b))
			await flushPromises()
			if (mounted) expect(wrapper.get('[data-testid="tree-group-10-0"]').element.closest('[data-active="true"]')).not.toBeNull()
			expect(api.executeRelayReplan).toHaveBeenCalledTimes(2)
			if (!mounted) expect(api.listRelayGroupMappings).not.toHaveBeenCalled()
		} finally {
			if (mounted) wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it.each([true, false])('keeps edits tied to the loaded draft while switching mappings (target succeeds: %s)', async (success) => {
		window.history.replaceState({}, '', '/?view=tree')
		const [a, b, c] = [treeMapping(9, 'Department Alpha'), treeMapping(10, 'Department Beta'), treeMapping(11, 'Department Gamma')]
		const heldB = deferredValue<ReturnType<typeof treePlanResponse>>()
		const heldC = deferredValue<ReturnType<typeof treePlanResponse>>()
		const api = await import('@/api/relayPlanning') as any
		let bReads = 0
		api.previewRelayReplan.mockImplementation((id: number) => {
			if (id === b.id) {
				if (++bReads === 1) return heldB.promise
				return Promise.reject(new Error('synthetic target preview failure'))
			}
			if (id === c.id) return heldC.promise
			return Promise.resolve(treePlanResponse(a))
		})
		const errors = vi.spyOn(ElMessage, 'error')
		const { wrapper } = await mountView([a, b, c])
		await hoverTreeFixtureGroup(wrapper, 10)
		await hoverTreeFixtureGroup(wrapper, 11)
		try {
			await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
			await flushPromises()
			await renameTreeFixtureGroup(wrapper, 9, 'Draft Alpha')
			await wrapper.get('[data-testid="tree-group-head-10-0"]').trigger('click')
			const inspector = wrapper.get('[data-testid="relay-tree-inspector"]')
			expect(inspector.text()).toContain('Department Beta')
			const add = treeButton(inspector, /^\+ 新增分组$/)
			await add.trigger('click')
			await flushPromises()
			expect(wrapper.find('[data-testid="tree-group-9-1"]').exists()).toBe(false)
			expect(add.attributes('disabled')).toBeDefined()

			await wrapper.get('[data-testid="tree-group-head-11-0"]').trigger('click')
			await wrapper.get('[data-testid="tree-group-head-10-0"]').trigger('click')
			heldC.resolve(treePlanResponse(c))
			await flushPromises()
			expect(inspector.text()).toContain('Department Beta')
			expect(inspector.text()).toContain('正在加载这个方案')
			expect(wrapper.get('[data-testid="tree-group-head-9-0"]').text()).toContain('Draft Alpha')
			expect(wrapper.get('[data-testid="tree-group-11-0"]').element.closest('[data-active="true"]')).toBeNull()

			if (success) heldB.resolve(treePlanResponse(b))
			else heldB.reject(new Error('synthetic background preview failure'))
			await flushPromises()
			const activeID = success ? 10 : 9
			expect(inspector.text()).toContain(success ? 'Department Beta' : 'Department Alpha')
			expect(inspector.text()).not.toContain('正在加载这个方案')
			expect(wrapper.get(`[data-testid="tree-group-${activeID}-0"]`).attributes('data-selected')).toBe('true')
			expect(wrapper.get(`[data-testid="tree-group-${activeID}-0"]`).element.closest('[data-active="true"]')).not.toBeNull()
			expect(add.attributes('disabled')).toBeUndefined()
			if (!success) {
				expect(errors).toHaveBeenCalledWith('synthetic target preview failure')
				expect(wrapper.get('[data-testid="tree-group-head-9-0"]').text()).toContain('Draft Alpha')
				expect(wrapper.find('[data-testid="tree-undo"]').exists()).toBe(true)
			}
		} finally {
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it('does not launch another read-only retry preview after leaving the page', async () => {
		window.history.replaceState({}, '', '/?view=list&safe=0')
		const mapping = treeMapping(9, 'Department Alpha')
		const { wrapper, relayPlanning } = await mountView([mapping])
		const result = () => treePlanResponse(mapping)
		relayPlanning.previewRelayReplan.mockImplementation(async () => result())
		relayPlanning.executeRelayReplan.mockResolvedValue({ data: { data: {
			plan: result().data.data,
			groups: [{ id: 101, status: 'failed', error: 'synthetic failed group' }], accounts: [], members: [],
		} } })
		await wrapper.get('[data-testid="replan-mapping-9"]').trigger('click')
		await flushPromises()
		await wrapper.get('[data-testid="open-execution-confirmation"]').trigger('click')
		await flushPromises()
		await wrapper.get('[data-testid="confirm-execution"]').trigger('click')
		await flushPromises()

		const retry = deferredValue<ReturnType<typeof result>>()
		relayPlanning.previewRelayReplan.mockClear().mockImplementationOnce(() => retry.promise)
		await treeButton(wrapper, /^重试失败项$/).trigger('click')
		await flushPromises()
		expect(relayPlanning.previewRelayReplan).toHaveBeenCalledTimes(1)
		wrapper.unmount()
		window.history.replaceState({}, '', '/')
		retry.resolve(result())
		await flushPromises()
		expect(relayPlanning.previewRelayReplan).toHaveBeenCalledTimes(1)
		expect(relayPlanning.executeRelayReplan).toHaveBeenCalledTimes(1)
	})

	function repairFixture() {
		const mapping = { ...treeMapping(1, 'Team Alpha'), group_ids: [25, 40], member_assignments: { '133': 40 }, alignment: 'drifted' }
		const item = {
			id: 'extra-25', user_id: 133, relay_user_id: 1133, member: 'member133@example.com',
			target_group_id: 40, target_group_name: 'Team 04', target_active: true,
			source_group_id: 25, source_group_name: 'Team 01', subscription_id: 501,
			api_key_ids: [] as number[], action: 'remove', reason: '',
		}
		const preview = { mapping_id: 1, relationship_fingerprint: 'observed-v1', validity_days: 365, items: [item], warnings: [] as string[] }
		return { mapping, item, preview }
	}

	it('explains a blocked shared-member difference without offering an impossible repair', async () => {
		window.history.replaceState({}, '', '/?view=tree')
		const { mapping, item, preview } = repairFixture()
		const { wrapper, relayPlanning } = await mountView([{ ...mapping, shared_member_ids: [133], alignment_issues: [
			{ kind: 'extra', group_ids: [25], user_id: 133, message: 'member A is subscribed to target group 25 instead of 40' },
		] }])
		try {
			const reason = '成员同时分配在其他方案，请先核对分配关系。'
			relayPlanning.previewRelayMappingRepair.mockResolvedValueOnce({ data: { data: { ...preview, items: [
				{ ...item, action: 'blocked', reason, source_group_id: 0 },
			] } } })
			await wrapper.get('[data-testid="tree-repair-1-25"]').trigger('click')
			await flushPromises()
			const dialog = wrapper.get('[data-testid="tree-issue-dialog"]')
			expect(dialog.text()).toContain(reason)
			expect(dialog.text()).not.toContain('请勾选')
			expect(dialog.find('input[type="checkbox"]').exists()).toBe(false)
			expect(dialog.text()).not.toContain('开始修复')
			await treeButton(dialog, /^关闭$/).trigger('click')
			expect(relayPlanning.executeRelayMappingRepair).not.toHaveBeenCalled()
		} finally {
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it('scopes a row repair to the unexpected source, without enrolling other corrections or selecting a plan', async () => {
		window.history.replaceState({}, '', '/?view=tree')
		const { mapping, item, preview } = repairFixture()
		const blocked = { ...item, id: 'blocked', user_id: 9, source_group_id: 0, action: 'blocked', reason: '请先核对个人身份', member: 'blocked@example.org' }
		const other = { ...item, id: 'other', source_group_id: 40, target_group_id: 25, user_id: 8, member: 'other@example.org' }
		const { wrapper, relayPlanning } = await mountView([{ ...mapping, alignment_issues: [
			{ kind: 'extra', group_ids: [25], user_id: 9, message: 'Check owner' },
			{ kind: 'extra', group_ids: [25], user_id: 133, message: 'member A is subscribed to target group 25 instead of 40' },
			{ kind: 'extra', group_ids: [40], user_id: 8, message: 'member B is subscribed to target group 40 instead of 25' },
		] }])
		try {
			relayPlanning.previewRelayMappingRepair.mockResolvedValueOnce({ data: { data: { ...preview, items: [other, item, blocked] } } })
			const btn = wrapper.get('[data-testid="tree-repair-1-25"]')
			await Promise.all([btn.trigger('click'), btn.trigger('click')])
			await flushPromises()
			expect(relayPlanning.previewRelayMappingRepair).toHaveBeenCalledTimes(1)
			const dialog = wrapper.get('[data-testid="tree-issue-dialog"]')
			expect(dialog.text()).toContain(item.member)
			expect(dialog.text()).toContain(blocked.reason)
			expect(dialog.text()).not.toContain(other.member)
			expect(wrapper.find('[data-testid="tree-no-selection"]').exists()).toBe(true)
			await wrapper.get('[data-testid="tree-issue-table"] input').setValue(true)
			await treeButton(wrapper, /^开始修复$/).trigger('click')
			await flushPromises()
			expect(relayPlanning.executeRelayMappingRepair).not.toHaveBeenCalled()
			const receipt = deferredValue<object>()
			relayPlanning.executeRelayMappingRepair.mockReturnValueOnce(receipt.promise)
			const confirm = treeButton(wrapper, /^确认修复$/)
			await Promise.all([confirm.trigger('click'), confirm.trigger('click')])
			expect(relayPlanning.executeRelayMappingRepair).toHaveBeenCalledTimes(1)
			expect(relayPlanning.executeRelayMappingRepair).toHaveBeenCalledWith(1, expect.objectContaining({
				item_ids: [item.id], expected_relationship_fingerprint: preview.relationship_fingerprint,
			}))
			receipt.resolve({ data: { data: { mapping_id: 1, applied: 1 } } })
			await flushPromises()
		} finally {
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it('repairs the reviewed extra subscription only after final confirmation without opening a replan', async () => {
		window.history.replaceState({}, '', '/?view=tree')
		const { mapping, preview } = repairFixture()
		const { wrapper, relayPlanning } = await mountView([mapping])
		try {
			relayPlanning.previewRelayMappingRepair.mockResolvedValueOnce({ data: { data: preview } })
			const execution = deferredValue<object>()
			relayPlanning.executeRelayMappingRepair.mockReturnValueOnce(execution.promise)
			await treeButton(wrapper, /^修复$/).trigger('click')
			await flushPromises()
			expect(relayPlanning.previewRelayMappingRepair).toHaveBeenCalledTimes(1)
			const row = wrapper.get('[data-testid="tree-issue-table"] tbody tr')
			expect(row.text()).toContain('保留 Team 04（#40）')
			expect(row.text()).toContain('取消 Team 01（#25）')
			expect(row.text()).toContain('不移动 API Key')
			expect((row.get('input').element as HTMLInputElement).checked).toBe(false)
			expect(treeButton(wrapper, /^开始修复$/).attributes('disabled')).toBeDefined()
			await row.get('input').setValue(true)
			await treeButton(wrapper, /^开始修复$/).trigger('click')
			await flushPromises()
			expect(relayPlanning.executeRelayMappingRepair).not.toHaveBeenCalled()
			expect(wrapper.get('[data-testid="tree-issue-table"]').text()).toContain('订阅 #501')
			const confirm = treeButton(wrapper, /^确认修复$/)
			await confirm.trigger('click')
			await confirm.trigger('click')
			expect(relayPlanning.executeRelayMappingRepair).toHaveBeenCalledTimes(1)
			expect(relayPlanning.executeRelayMappingRepair).toHaveBeenCalledWith(1, {
				expected_relationship_fingerprint: 'observed-v1', item_ids: ['extra-25'], operation_key: expect.any(String),
			})
			expect(wrapper.text()).toContain('正在修复')
			relayPlanning.listRelayGroupMappings.mockResolvedValueOnce({ data: { data: { items: [{ ...mapping, alignment: 'aligned' }] } } })
			execution.resolve({ data: { data: { mapping_id: 1, operation_id: 17, applied: 1 } } })
			await flushPromises()
			expect(relayPlanning.listRelayGroupMappings).toHaveBeenLastCalledWith(undefined, false, true)
			expect(wrapper.find('[data-testid="tree-issue-card"]').exists()).toBe(false)
			expect(relayPlanning.executeRelayReplan).not.toHaveBeenCalled()
		} finally {
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it.each([true, false])('reports a repair preview failure only on the open page (leaving: %s)', async (leaving) => {
		window.history.replaceState({}, '', '/?view=tree')
		const { mapping } = repairFixture()
		const { wrapper, relayPlanning } = await mountView([mapping])
		const preview = deferredValue<object>()
		relayPlanning.previewRelayMappingRepair.mockImplementationOnce(() => preview.promise)
		const errors = vi.spyOn(ElMessage, 'error')
		await treeButton(wrapper, /^修复$/).trigger('click')
		await flushPromises()
		expect(wrapper.text()).toContain('正在核对 Relay 当前订阅')
		if (leaving) wrapper.unmount()
		preview.reject(new Error('synthetic repair failure'))
		await flushPromises()
		expect(errors).not.toHaveBeenCalled()
		expect(relayPlanning.executeRelayMappingRepair).not.toHaveBeenCalled()
		if (!leaving) {
			expect(wrapper.get('[role="alert"]').text()).toContain('synthetic repair failure')
			relayPlanning.previewRelayMappingRepair.mockResolvedValueOnce({ data: { data: { ...repairFixture().preview, items: [], warnings: ['未纳管成员不在本方案修复范围。'] } } })
			await treeButton(wrapper, /^重新检查$/).trigger('click')
			await flushPromises()
			expect(wrapper.text()).toContain('未纳管成员不在本方案修复范围')
			expect(wrapper.text()).not.toContain('未发现可自动修复')
			expect(wrapper.text()).not.toContain('开始修复')
			wrapper.unmount()
		}
		window.history.replaceState({}, '', '/')
	})

	it('removes selection guidance when stale repair becomes protected only', async () => {
		window.history.replaceState({}, '', '/?view=tree')
		const { mapping, item, preview } = repairFixture()
		const { wrapper, relayPlanning } = await mountView([mapping])
		try {
			const blocked = { ...item, id: 'blocked', user_id: 15, action: 'blocked', reason: '无法核实成员身份' }
			relayPlanning.previewRelayMappingRepair
				.mockResolvedValueOnce({ data: { data: { ...preview, items: [item, blocked] } } })
				.mockResolvedValueOnce({ data: { data: { ...preview, relationship_fingerprint: 'observed-v2', items: [blocked] } } })
			relayPlanning.executeRelayMappingRepair.mockRejectedValueOnce({ response: { status: 409, data: { details: { error_code: 'stale_relay_repair' } } } })
			await treeButton(wrapper, /^修复$/).trigger('click')
			await flushPromises()
			await wrapper.get('[data-testid="tree-issue-table"] input').setValue(true)
			await treeButton(wrapper, /^开始修复$/).trigger('click')
			await treeButton(wrapper, /^确认修复$/).trigger('click')
			await flushPromises()
			const dialog = wrapper.get('[data-testid="tree-issue-dialog"]')
			expect(dialog.text()).toContain('未执行修复')
			expect(dialog.text()).toContain(blocked.reason)
			expect(dialog.text()).not.toMatch(/重新选择|请勾选|已选|开始修复|确认修复/)
			expect(dialog.find('input').exists()).toBe(false)
			expect(relayPlanning.executeRelayMappingRepair).toHaveBeenCalledTimes(1)
		} finally {
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it('reviews only selected repairs, explains blocked items and clears choices after a stale preview', async () => {
		window.history.replaceState({}, '', '/?view=tree')
		const { mapping, item, preview } = repairFixture()
		const { wrapper, relayPlanning } = await mountView([mapping])
		try {
			const blocked = { ...item, id: 'blocked', action: 'blocked', reason: '无法核实成员身份' }
			const move = { ...item, id: 'wrong', user_id: 15, action: 'move', target_active: false, api_key_ids: [703, 710] }
			const add = { ...item, id: 'missing', user_id: 16, action: 'add', target_active: false, subscription_id: 0, source_group_id: 0 }
			relayPlanning.previewRelayMappingRepair
				.mockResolvedValueOnce({ data: { data: { ...preview, items: [item, blocked, move, add] } } })
				.mockResolvedValueOnce({ data: { data: { ...preview, relationship_fingerprint: 'observed-v2' } } })
			relayPlanning.executeRelayMappingRepair.mockRejectedValueOnce({ response: { status: 409, data: { details: { error_code: 'stale_relay_repair' } } } })
			await treeButton(wrapper, /^修复$/).trigger('click')
			await flushPromises()
			const rows = wrapper.findAll('[data-testid="tree-issue-table"] tbody tr')
			expect(rows).toHaveLength(4)
			expect(rows[1].text()).toContain('无法核实成员身份')
			expect(rows[1].get('input').attributes('disabled')).toBeDefined()
			expect(rows[2].text()).toContain('补开 Team 04（#40） · 365 天')
			expect(rows[2].text()).toContain('API Key #703、#710 从 Team 01（#25） 移至 Team 04（#40）')
			expect(rows[3].text()).not.toContain('取消')
			await rows[0].get('input').setValue(true)
			await rows[2].get('input').setValue(true)
			await treeButton(wrapper, /^开始修复$/).trigger('click')
			expect(wrapper.findAll('[data-testid="tree-issue-table"] tbody tr')).toHaveLength(2)
			await treeButton(wrapper, /^确认修复$/).trigger('click')
			await flushPromises()
			expect(relayPlanning.executeRelayMappingRepair).toHaveBeenCalledTimes(1)
			expect(relayPlanning.executeRelayMappingRepair.mock.calls[0][1].item_ids).toEqual(['extra-25', 'wrong'])
			expect(relayPlanning.previewRelayMappingRepair).toHaveBeenCalledTimes(2)
			expect(wrapper.text()).toContain('请根据最新清单重新选择')
			expect((wrapper.get('[data-testid="tree-issue-table"] input').element as HTMLInputElement).checked).toBe(false)
			expect(treeButton(wrapper, /^开始修复$/).attributes('disabled')).toBeDefined()
		} finally {
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it('keeps an unsaved tree draft intact while inspecting a subscription repair', async () => {
		window.history.replaceState({}, '', '/?view=tree')
		const mapping = { ...treeMapping(9, 'Department Alpha'), alignment: 'drifted' }
		const api = await import('@/api/relayPlanning') as any
		api.previewRelayReplan.mockResolvedValue(treePlanResponse(mapping))
		const { wrapper, relayPlanning } = await mountView([mapping])
		try {
			await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
			await flushPromises()
			await renameTreeFixtureGroup(wrapper, 9, 'Draft Alpha')
			relayPlanning.previewRelayMappingRepair.mockResolvedValueOnce({ data: { data: { ...repairFixture().preview, mapping_id: 9 } } })
			await treeButton(wrapper, /^修复$/).trigger('click')
			await flushPromises()
			expect(wrapper.text()).toContain('请先应用或撤销草稿')
			expect(wrapper.get('[data-testid="tree-issue-table"] input').attributes('disabled')).toBeDefined()
			await treeButton(wrapper.get('[data-testid="tree-issue-dialog"]'), /^取消$/).trigger('click')
			expect(wrapper.get('[data-testid="tree-group-head-9-0"]').text()).toContain('Draft Alpha')
			expect(wrapper.find('[data-testid="tree-undo"]').exists()).toBe(true)
			expect(relayPlanning.executeRelayMappingRepair).not.toHaveBeenCalled()
		} finally {
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it('refreshes a lost repair receipt even when AE assignment and revision remain unchanged', async () => {
		window.history.replaceState({}, '', '/?view=tree')
		const { mapping, preview } = repairFixture()
		const { wrapper, relayPlanning } = await mountView([mapping])
		try {
			relayPlanning.previewRelayMappingRepair.mockResolvedValueOnce({ data: { data: preview } })
			relayPlanning.executeRelayMappingRepair.mockRejectedValueOnce({ code: 'ERR_NETWORK' })
			await treeButton(wrapper, /^修复$/).trigger('click')
			await flushPromises()
			await wrapper.get('[data-testid="tree-issue-table"] input').setValue(true)
			await treeButton(wrapper, /^开始修复$/).trigger('click')
			relayPlanning.listRelayGroupMappings.mockResolvedValue({ data: { data: { items: [{ ...mapping, alignment: 'aligned' }] } } })
			await treeButton(wrapper, /^确认修复$/).trigger('click')
			await flushPromises()
			expect(relayPlanning.executeRelayMappingRepair).toHaveBeenCalledTimes(1)
			relayPlanning.previewRelayReplan.mockResolvedValue(treePlanResponse(mapping))
			await wrapper.get('[data-testid="tree-group-head-1-0"]').trigger('click')
			await flushPromises()
			expect(treeButton(wrapper, /^续期$/).attributes('disabled')).toBeUndefined()
			expect(wrapper.text()).not.toContain('放弃草稿并重载')
		} finally {
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it('does not report alignment when subscription readback is unavailable after a verified repair', async () => {
		window.history.replaceState({}, '', '/?view=tree')
		const { mapping, preview } = repairFixture()
		const { wrapper, relayPlanning } = await mountView([mapping])
		try {
			relayPlanning.previewRelayMappingRepair.mockResolvedValueOnce({ data: { data: preview } })
			relayPlanning.executeRelayMappingRepair.mockResolvedValueOnce({ data: { data: { mapping_id: 1, operation_id: 7, applied: 1 } } })
			await treeButton(wrapper, /^修复$/).trigger('click')
			await flushPromises()
			await wrapper.get('[data-testid="tree-issue-table"] input').setValue(true)
			await treeButton(wrapper, /^开始修复$/).trigger('click')
			vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
			const unknown = { ...mapping, alignment: 'unknown', warnings: ['无法读取 Relay 成员订阅，请刷新后再核对。'] }
			relayPlanning.listRelayGroupMappings.mockResolvedValue({ data: { data: { items: [unknown] } } })
			await treeButton(wrapper, /^确认修复$/).trigger('click')
			await flushPromises()
			await vi.advanceTimersByTimeAsync(1750)
			await flushPromises()
			expect(wrapper.get('[data-testid="relay-tree-inspector"]').text()).toContain('无法读取 Relay 成员订阅')
			expect(wrapper.get('[data-testid="tree-baseline-retry"]').text()).toContain('重试刷新')
			expect(wrapper.find('[data-testid="tree-renew"]').exists()).toBe(false)
			expect(relayPlanning.executeRelayMappingRepair).toHaveBeenCalledTimes(1)
		} finally {
			vi.useRealTimers()
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it('keeps an ambiguous repair pending on unchanged drift until a new explicit read', async () => {
		window.history.replaceState({}, '', '/?view=tree')
		const { mapping, preview } = repairFixture()
		const { wrapper, relayPlanning } = await mountView([mapping])
		try {
			relayPlanning.previewRelayMappingRepair.mockResolvedValueOnce({ data: { data: preview } })
			relayPlanning.executeRelayMappingRepair.mockRejectedValueOnce({ code: 'ETIMEDOUT' })
			await treeButton(wrapper, /^修复$/).trigger('click')
			await flushPromises()
			await wrapper.get('[data-testid="tree-issue-table"] input').setValue(true)
			await treeButton(wrapper, /^开始修复$/).trigger('click')
			vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
			relayPlanning.listRelayGroupMappings.mockClear()
			await treeButton(wrapper, /^确认修复$/).trigger('click')
			await flushPromises()
			expect(wrapper.find('[data-testid="tree-issue-card"]').exists()).toBe(false)
			await vi.advanceTimersByTimeAsync(1750)
			await flushPromises()
			expect(relayPlanning.listRelayGroupMappings).toHaveBeenCalledTimes(3)
			expect(wrapper.text()).toContain('修复结果尚未确认')
			expect(wrapper.find('[data-testid="tree-discard-unknown"]').exists()).toBe(false)
			await wrapper.get('[data-testid="tree-baseline-retry"]').trigger('click')
			await flushPromises()
			expect(wrapper.find('[data-testid="tree-department-issue-1"]').exists()).toBe(true)
			expect(relayPlanning.executeRelayMappingRepair).toHaveBeenCalledTimes(1)
		} finally {
			vi.useRealTimers()
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it('explains non-subscription drift without duplicating stale subscription warnings', async () => {
		await setLocale('zh-CN')
		window.history.replaceState({}, '', '/?view=tree')
		const { mapping, preview } = repairFixture()
		const alignment_differences = [
			'department dept-obsolete (Old Department) is unavailable', 'template group 42 (Template) is unavailable',
			'Account relationship readback is unavailable', 'mapping member 133 (stale@example.com) is missing from target group 40',
			'unmanaged relay member 1999 (stale@example.com) in target group 25',
			'member 133 (stale@example.com) is subscribed to target group 25 instead of 40',
		]
		const { wrapper, relayPlanning } = await mountView([{ ...mapping, alignment_differences }])
		try {
			relayPlanning.previewRelayDepartmentOwnership.mockResolvedValueOnce({ data: { data: { mapping_id: mapping.id,
				department_ownership: { source: { id: 'dept-obsolete', name: 'Old Department', status: 'missing' } },
			} } })
			relayPlanning.previewRelayMappingRepair.mockResolvedValueOnce({ data: { data: preview } })
			await treeButton(wrapper, /^修复$/).trigger('click')
			await flushPromises()
			const dialog = wrapper.get('[data-testid="tree-issue-dialog"]').text()
			expect(dialog).toContain('dept-obsolete')
			expect(dialog).toContain('重新检查部门')
			expect(dialog).toContain('更换所属部门')
			expect(dialog).toContain('Template')
			expect(dialog).toContain('账号绑定')
			expect(dialog).not.toContain('stale@example.com')
			await wrapper.get('[data-testid="tree-issue-table"] input').setValue(true)
			expect(treeButton(wrapper, /^开始修复$/).attributes('disabled')).toBeUndefined()
			expect(relayPlanning.previewRelayMappingRepair).toHaveBeenCalledTimes(1)
		} finally {
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it('rechecks subscriptions in place after the original department ID recovers', async () => {
		window.history.replaceState({}, '', '/?view=tree')
		const { mapping, preview } = repairFixture()
		const alignment_differences = [`department ${mapping.department_id} (Old Department) is unavailable`]
		const { wrapper, relayPlanning } = await mountView([{ ...mapping, alignment_differences }])
		try {
			const response = (status: string) => ({ data: { data: { mapping_id: mapping.id,
				department_ownership: { source: { id: mapping.department_id, name: 'Old Department', status },
					...(status === 'unknown' ? { blocker: 'directory_unknown' } : {}) },
			} } })
			relayPlanning.previewRelayDepartmentOwnership.mockResolvedValueOnce(response('unknown')).mockResolvedValueOnce(response('available'))
			relayPlanning.previewRelayMappingRepair.mockResolvedValue({ data: { data: preview } })
			await treeButton(wrapper, /^修复$/).trigger('click')
			await flushPromises()
			expect(wrapper.get('[data-testid="tree-issue-dialog"]').text()).toContain('暂时无法确认当前目录')
			await wrapper.get('[data-testid="tree-issue-table"] input').setValue(true)
			expect(treeButton(wrapper, /^开始修复$/).attributes('disabled')).toBeUndefined()
			expect(relayPlanning.previewRelayMappingRepair).toHaveBeenCalledTimes(1)
			await treeButton(wrapper, /^重新检查部门$/).trigger('click')
			await flushPromises()
			expect(wrapper.find('[data-testid="tree-issue-dialog"]').exists()).toBe(true)
			expect(relayPlanning.previewRelayMappingRepair).toHaveBeenCalledTimes(2)
			expect(relayPlanning.saveRelayDepartmentOwnership).not.toHaveBeenCalled()
		} finally {
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it.each(['network', 'active_operation', 'aligned', 'pending', 'before-save', 'save-conflict', 'save-unknown'])('isolates subscription checks from an ownership save (%s)', async (readback) => {
		window.history.replaceState({}, '', '/?view=tree')
		const { mapping, preview } = repairFixture()
		const originalCheck = deferredValue<{ data: { data: typeof preview } }>()
		const savedCheck = deferredValue<{ data: { data: typeof preview } }>()
		const alignedResponse = { data: { data: { ...preview, relationship_fingerprint: 'after-save', items: [] } } }
		const obsolete = { ...mapping, department_id: 'dept-obsolete',
			alignment_differences: ['department dept-obsolete (Old Department) is unavailable'] }
		const { wrapper, relayPlanning } = await mountView([obsolete])
		try {
			const source = { id: 'dept-obsolete', name: 'Old Department', status: 'missing' }
			const response = (review: object) => ({ data: { data: { mapping_id: mapping.id, department_ownership: { source, ...review } } } })
			relayPlanning.previewRelayDepartmentOwnership.mockResolvedValueOnce(response({})).mockResolvedValueOnce(response({
				target: { id: 'dept-alpha', name: 'SDK Framework', path: 'Engineering / SDK Framework', status: 'available' },
				plan: { id: mapping.id, platform: 'openai', accounts_initialized: true, members: [],
					groups: [{ id: '40', name: 'Group Alpha', accounts: [], saved_accounts: [{ id: '9007199254740993', priority: 1 }], subscriptions: [] }] },
				fingerprint: 'reviewed-department',
			}))
			relayPlanning.previewRelayMappingRepair.mockReturnValueOnce(originalCheck.promise)
			await treeButton(wrapper, /^修复$/).trigger('click')
			await flushPromises()
			expect(wrapper.get('[data-testid="tree-issue-dialog"]').text()).toContain('正在核对 Relay 当前订阅')
			expect(relayPlanning.previewRelayMappingRepair).toHaveBeenCalledTimes(1)
			await treeButton(wrapper, /^更换所属部门$/).trigger('click')
			await wrapper.get('[data-testid="tree-issue-dialog"] [data-testid="admin-department-picker-trigger"]').trigger('click')
			await flushPromises()
			await wrapper.get('[data-testid="admin-department-picker-option-dept-alpha"]').trigger('click')
			await treeButton(wrapper, /^预览归属变更$/).trigger('click')
			await flushPromises()
			const review = wrapper.get('[data-testid="tree-issue-dialog"]').text()
			expect(review).toContain('Engineering / SDK Framework')
			expect(review).toContain('方案保存的账号（1）#9007199254740993')
			expect(review).toContain('Relay 当前绑定账号（0）')
			expect(relayPlanning.saveRelayDepartmentOwnership).not.toHaveBeenCalled()
			const aligned = ['aligned', 'pending', 'before-save'].includes(readback)
			const saveFails = readback === 'save-conflict' || readback === 'save-unknown'
			const holdSave = readback === 'before-save' || saveFails
			const saved = { ...mapping, department_id: 'dept-alpha', alignment_differences: [],
				alignment: aligned ? 'aligned' : 'drifted' }
			const saveResponse = { data: { data: { mapping: saved } } }
			const pendingSave = deferredValue<typeof saveResponse>()
			if (holdSave) relayPlanning.saveRelayDepartmentOwnership.mockReturnValueOnce(pendingSave.promise)
			else relayPlanning.saveRelayDepartmentOwnership.mockResolvedValueOnce(saveResponse)
			if (!saveFails) relayPlanning.listRelayGroupMappings.mockResolvedValue({ data: { data: { items: [saved] } } })
			if (readback === 'network') relayPlanning.previewRelayMappingRepair.mockRejectedValueOnce({ code: 'ERR_NETWORK' })
			else if (readback === 'active_operation') relayPlanning.previewRelayMappingRepair.mockRejectedValueOnce({
				response: { status: 409, data: { details: { error_code: 'active_operation' } } },
			})
			else if (readback === 'pending') relayPlanning.previewRelayMappingRepair.mockReturnValueOnce(savedCheck.promise)
			else relayPlanning.previewRelayMappingRepair.mockResolvedValueOnce(alignedResponse)
			const opened = wrapper.getComponent(RelayMappingRepairDialog).vm.$.uid
			await treeButton(wrapper, /^确认保存归属$/).trigger('click')
			await flushPromises()
			if (holdSave) {
				expect(relayPlanning.saveRelayDepartmentOwnership).toHaveBeenCalledExactlyOnceWith(mapping.id, 'dept-alpha', 'reviewed-department')
				expect(relayPlanning.previewRelayMappingRepair).toHaveBeenCalledTimes(1)
				expect(relayPlanning.previewRelayMappingRepair.mock.calls[0][1].aborted).toBe(true)
				originalCheck.reject(Object.assign(new Error('pre-save operation'), {
					response: { status: 409, data: { details: { error_code: 'active_operation' } } },
				}))
				await flushPromises()
				const dialog = wrapper.get('[data-testid="tree-issue-dialog"]')
				expect(wrapper.getComponent(RelayMappingRepairDialog).vm.$.uid).toBe(opened)
				expect(dialog.text()).not.toContain('此方案已有未完成的操作')
				expect(dialog.text()).not.toContain('归属已保存')
				if (saveFails) {
					pendingSave.reject(readback === 'save-conflict'
						? Object.assign(new Error('save conflict'), { response: { status: 409 } })
						: new Error('save receipt lost'))
					await flushPromises()
					expect(wrapper.getComponent(RelayMappingRepairDialog).vm.$.uid).toBe(opened)
					expect(relayPlanning.previewRelayMappingRepair).toHaveBeenCalledTimes(1)
					if (readback === 'save-conflict') {
						expect(wrapper.text()).toContain('归属未保存。请重新预览')
						expect(treeButton(wrapper, /^预览归属变更$/).attributes('disabled')).toBeUndefined()
						await treeButton(wrapper, /^返回订阅检查$/).trigger('click')
					} else {
						expect(wrapper.text()).toContain('归属保存结果待核对')
						relayPlanning.previewRelayDepartmentOwnership.mockResolvedValueOnce(response({}))
						await treeButton(wrapper, /^重新检查部门$/).trigger('click')
						await flushPromises()
						expect(wrapper.text()).toContain('当前保存的归属为 #dept-obsolete')
					}
					await treeButton(wrapper, /^重新检查订阅差异$/).trigger('click')
					await flushPromises()
					expect(relayPlanning.previewRelayMappingRepair).toHaveBeenCalledTimes(2)
					expect(wrapper.get('[data-testid="tree-issue-dialog"]').text()).toContain('当前没有需要修复的订阅差异')
					expect(relayPlanning.saveRelayDepartmentOwnership).toHaveBeenCalledTimes(1)
					expect(relayPlanning.executeRelayMappingRepair).not.toHaveBeenCalled()
					return
				}
				pendingSave.resolve(saveResponse)
				await flushPromises()
				expect(wrapper.getComponent(RelayMappingRepairDialog).vm.$.uid).toBe(opened)
			}
			expect(relayPlanning.previewRelayMappingRepair).toHaveBeenCalledTimes(2)
			expect(relayPlanning.previewRelayMappingRepair.mock.calls[0][1].aborted).toBe(true)
			expect(relayPlanning.previewRelayMappingRepair.mock.calls[1][1].aborted).toBe(false)
			if (readback === 'pending') {
				expect(wrapper.get('[data-testid="tree-issue-dialog"]').text()).toContain('正在核对 Relay 当前订阅')
				originalCheck.reject(Object.assign(new Error('pre-save operation'), {
					response: { status: 409, data: { details: { error_code: 'active_operation' } } },
				}))
				await flushPromises()
				const pending = wrapper.get('[data-testid="tree-issue-dialog"]').text()
				expect(pending).toContain('归属已保存到 Engineering / SDK Framework')
				expect(pending).toContain('正在核对 Relay 当前订阅')
				expect(pending).not.toContain('此方案已有未完成的操作')
				savedCheck.resolve(alignedResponse)
			} else if (!holdSave) {
				expect(wrapper.get('[data-testid="tree-issue-dialog"]').text()).not.toContain('正在核对 Relay 当前订阅')
				originalCheck.resolve({ data: { data: preview } })
			}
			await flushPromises()
			const dialog = wrapper.get('[data-testid="tree-issue-dialog"]').text()
			expect(dialog).toContain('归属已保存到 Engineering / SDK Framework')
			expect(dialog).not.toContain('正在核对 Relay 当前订阅')
			expect(wrapper.find('[data-testid="tree-issue-table"]').exists()).toBe(false)
			if (aligned) {
				expect(dialog).not.toContain('方案状态已变化')
				expect(dialog).toContain('当前没有需要修复的订阅差异')
			} else {
				expect(dialog).toContain(readback === 'active_operation' ? '此方案已有未完成的操作' : '读取修复清单失败')
				relayPlanning.previewRelayMappingRepair.mockResolvedValueOnce(alignedResponse)
				await treeButton(wrapper, /^重新检查订阅差异$/).trigger('click')
				await flushPromises()
				expect(relayPlanning.previewRelayMappingRepair).toHaveBeenCalledTimes(3)
				expect(wrapper.get('[data-testid="tree-issue-dialog"]').text()).toContain('当前没有需要修复的订阅差异')
			}
			expect(relayPlanning.saveRelayDepartmentOwnership).toHaveBeenCalledExactlyOnceWith(mapping.id, 'dept-alpha', 'reviewed-department')
			expect(relayPlanning.executeRelayMappingRepair).not.toHaveBeenCalled()
		} finally {
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it.each([true, false])('explains reviewed recovery details for the interrupted repair (blocked: %s)', async (blocked) => {
		window.history.replaceState({}, '', '/?view=tree')
		const { mapping, item } = repairFixture()
		const active_operation = { ...interruptedOperation, supported_directions: ['resume'], affected_mapping_ids: [1] }
		const { wrapper, relayPlanning } = await mountView([{ ...mapping, alignment: 'operating', active_operation }])
		try {
			const recovery = {
				...recoveryPreview, operation: active_operation, repair_items: [item], resume_only: true,
				external_blocker: blocked ? { resource_type: 'repair', resource_id: 133 } : undefined,
			}
			relayPlanning.previewRelayPlanningRecovery.mockResolvedValueOnce({ data: { data: recovery } })
			await wrapper.get('[data-testid="tree-recovery-1"]').trigger('click')
			await flushPromises()
			const drawer = wrapper.get('[data-testid="recovery-dialog"]')
			expect(drawer.text()).toContain('订阅 #501')
			expect(drawer.text()).not.toContain(interruptedOperation.steps[0].step_key)
			if (blocked) {
				expect(drawer.text()).toContain('请人工核对')
				expect(drawer.get('[data-testid="confirm-recovery"]').attributes('disabled')).toBeDefined()
			} else {
				expect(drawer.text()).toContain('只继续未完成的操作')
				await drawer.get('[data-testid="confirm-recovery"]').trigger('click')
				expect(relayPlanning.confirmRelayPlanningRecovery).toHaveBeenCalledWith(77, expect.objectContaining({ direction: 'resume' }), true)
			}
		} finally {
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it.each([422, 502, 409])('invalidates a reviewed repair recovery after HTTP %s', async status => {
		window.history.replaceState({}, '', '/?view=tree')
		const { mapping, item } = repairFixture()
		const active_operation = { ...interruptedOperation, supported_directions: ['resume'], affected_mapping_ids: [1] }
		const { wrapper, relayPlanning } = await mountView([{ ...mapping, alignment: 'operating', active_operation }])
		try {
			const recovery = { ...recoveryPreview, operation: active_operation, repair_items: [item], resume_only: true }
			relayPlanning.previewRelayPlanningRecovery.mockResolvedValueOnce({ data: { data: recovery } })
			const details = { error_code: 'relationship_operation_blocked_external', resource_type: 'repair', resource_id: 1133 }
			relayPlanning.confirmRelayPlanningRecovery.mockRejectedValueOnce({ response: { status, data: status === 409 ? { details } : {} } })
			await wrapper.get('[data-testid="tree-recovery-1"]').trigger('click')
			await flushPromises()
			relayPlanning.listRelayGroupMappings.mockClear()
			await wrapper.get('[data-testid="confirm-recovery"]').trigger('click')
			await flushPromises()
			if (status === 409) {
				expect(wrapper.get('[data-testid="recovery-dialog"]').text()).toContain('请人工核对')
				expect(wrapper.get('[data-testid="confirm-recovery"]').attributes('disabled')).toBeDefined()
			} else {
				expect(relayPlanning.listRelayGroupMappings).toHaveBeenCalledWith(undefined, false, true)
				expect(wrapper.findAllComponents(ElDrawer).some(drawer => drawer.props('modelValue'))).toBe(false)
			}
			expect(relayPlanning.confirmRelayPlanningRecovery).toHaveBeenCalledTimes(1)
		} finally {
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it('reads server state without replaying a lost repair response and offers only supported recovery', async () => {
		window.history.replaceState({}, '', '/?view=tree')
		const { mapping, preview } = repairFixture()
		const { wrapper, relayPlanning } = await mountView([mapping])
		try {
			relayPlanning.previewRelayMappingRepair.mockResolvedValueOnce({ data: { data: preview } })
			relayPlanning.executeRelayMappingRepair.mockRejectedValueOnce({ code: 'ERR_NETWORK' })
			await treeButton(wrapper, /^修复$/).trigger('click')
			await flushPromises()
			await wrapper.get('[data-testid="tree-issue-table"] input').setValue(true)
			await treeButton(wrapper, /^开始修复$/).trigger('click')
			const active_operation = { id: 17, lifecycle: 'interrupted', supported_directions: ['resume'] }
			relayPlanning.listRelayGroupMappings.mockResolvedValueOnce({ data: { data: { items: [{ ...mapping, alignment: 'operating', active_operation }] } } })
			await treeButton(wrapper, /^确认修复$/).trigger('click')
			await flushPromises()
			expect(relayPlanning.listRelayGroupMappings).toHaveBeenLastCalledWith(undefined, false, true)
			expect(relayPlanning.executeRelayMappingRepair).toHaveBeenCalledTimes(1)
			await wrapper.get('[data-testid="tree-group-head-1-0"]').trigger('click')
			await flushPromises()
			expect(wrapper.get('[data-testid="relay-tree-inspector"]').text()).toContain('继续未完成操作')
			expect(wrapper.get('[data-testid="relay-tree-inspector"]').text()).not.toContain('恢复原基线')
			await treeButton(wrapper.get('[data-testid="relay-tree-inspector"]'), /^查看并修复$/).trigger('click')
			expect(relayPlanning.previewRelayPlanningRecovery).toHaveBeenCalledWith(17, 'resume')
			expect(relayPlanning.previewRelayMappingRepair).toHaveBeenCalledTimes(1)
		} finally {
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it.each(['available', 'locked', 'removed', 'preview fails', 'list unavailable', 'list unavailable with a drawer', 'late details', 'write fails', 'cancel queued selection'])('uses the write refresh for queued tree selections (%s)', async (state) => {
		window.history.replaceState({}, '', '/?view=tree&safe=0')
		const listFails = state === 'list unavailable' || state === 'list unavailable with a drawer'
		const movesAccount = state === 'available' || listFails || state === 'late details'
		const a = treeMapping(9, 'Department Alpha')
		const account = { ...plan.assignments[0].accounts[0], id: 88, name: 'Account Beta' }
		// The source group keeps a second account: a group may not keep members with an empty pool.
		const kept = { ...plan.assignments[0].accounts[0], id: 89, name: 'Account Gamma' }
		const accountPools = (moved: boolean) => [
			{ target_group_id: 102, current: moved ? [kept] : [account, kept], desired: moved ? [{ account_id: kept.id, priority: 1 }] : [{ account_id: account.id, priority: 1 }, { account_id: kept.id, priority: 1 }] },
			{ target_group_id: 103, current: moved ? [account] : [], desired: moved ? [{ account_id: account.id, priority: 1 }] : [] },
		]
		const b = {
			...treeMapping(10, 'Department Beta'),
			...(movesAccount ? { group_ids: [102, 103], account_pools: accountPools(false) } : {}),
		}
		const api = await import('@/api/relayPlanning') as any
		const writeA = deferredValue<{ data: { data: object } }>()
		const prefetchB = deferredValue<ReturnType<typeof treePlanResponse>>()
		let bPrefetchStarted = false
		let aWritten = false
		let refreshSignal: AbortSignal | undefined
		const refreshA = deferredValue<ReturnType<typeof treePlanResponse>>()
		let bWrites = 0
		const latestB = { ...b, member_assignments: { '1': 102 }, member_sources: { '1': 42 } }
		const afterRename = treePlanResponse(a)
		const aGroup = afterRename.data.data.assignments[0]
		aGroup.target_group_name = 'Committed Alpha'
		aGroup.current_target_group_name = 'Committed Alpha'
		const aSuccess = { data: { data: { plan: treePlanResponse(a, [aGroup]).data.data, members: [], groups: [], accounts: [] } } }
		// Execute can carry a reviewed name with the previous current name.
		aSuccess.data.data.plan.assignments[0].current_target_group_name = 'Department Alpha Group'
		const bFreshPlan = () => {
			const response = treePlanResponse(latestB)
			// Once the member transfer succeeds the next draft moves only an account.
			if (bWrites) response.data.data.target_summaries = []
			const transferred = { ...plan.candidates[0], source_group_id: 42 }
			response.data.data.candidates = bWrites ? [transferred] : []
			const firstGroup = response.data.data.assignments[0]
			firstGroup.user_ids = bWrites ? [1] : []
			if (movesAccount) {
				firstGroup.accounts = bWrites < 2 ? [account, kept] : [kept]
				response.data.data.assignments.push({
					...firstGroup, index: 1, target_group_id: 103, user_ids: [],
					target_group_name: 'Department Beta Group 2', current_target_group_name: 'Department Beta Group 2',
					accounts: bWrites === 2 ? [account] : [],
				})
				response.data.data.group_count = 2
			}
			return response
		}
		api.previewRelayReplan.mockImplementation(async (id: number, request: { assignments?: RelayPlanningAssignment[] }, signal?: AbortSignal) => {
			if (id === a.id) {
				if (aWritten && state === 'cancel queued selection') {
					refreshSignal = signal
					return refreshA.promise
				}
				if (aWritten) return structuredClone(afterRename)
				return treePlanResponse(a, request.assignments)
			}
			if (!bPrefetchStarted) {
				bPrefetchStarted = true
				return prefetchB.promise
			}
			if (!bWrites) return bFreshPlan()
			if (state === 'preview fails') throw new Error('synthetic B preview unavailable')
			return bFreshPlan()
		})
		const { wrapper } = await mountView([a, b])
		await hoverTreeFixtureGroup(wrapper, 10)
		const errors = vi.spyOn(ElMessage, 'error')
		const oldDetails = deferredValue<{ data: { data: { items: (typeof a | typeof b)[] } } }>()
		let holdDetails = state === 'late details'
		let mappingReadUnavailable = false
		let currentMappings: object[] = [a, b]
		api.listRelayGroupMappings.mockImplementation(async (_providerID: number, summary: boolean) => {
			if (mappingReadUnavailable) throw Object.assign(new Error('synthetic mapping service unavailable'), { response: { status: 503 } })
			if (holdDetails && !summary) {
				holdDetails = false
				return oldDetails.promise
			}
			return { data: { data: { items: currentMappings } } }
		})
		try {
			if (state === 'late details') {
				await treeButton(wrapper, /^Refresh mappings$/).trigger('click')
				await flushPromises()
				expect(holdDetails).toBe(false)
			}
			await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
			await flushPromises()
			await renameTreeFixtureGroup(wrapper, 9, 'Committed Alpha')
			if (state === 'list unavailable with a drawer') {
				await wrapper.get('[data-testid="tree-account-bindings"]').trigger('click')
				expect(wrapper.find('[data-testid="relay-accounts-read-only"]').exists()).toBe(true)
			}
			await wrapper.get('[data-testid="tree-member-1"]').trigger('dragstart', { dataTransfer: { setData: () => {}, effectAllowed: 'move' } })
			await wrapper.get('[data-testid="tree-group-10-0"]').trigger('drop', { dataTransfer: { getData: () => 'user:1' } })
			if (movesAccount) {
				await wrapper.get('[data-testid="tree-account-88"]').trigger('dragstart', { dataTransfer: { setData: () => {}, effectAllowed: 'move' } })
				await wrapper.get('[data-testid="tree-group-10-1"]').trigger('drop', { dataTransfer: { getData: () => 'account:88' } })
			}
			await treeButton(wrapper, /^应用改动/).trigger('click')
			await flushPromises()

			api.executeRelayReplan.mockImplementation(async (id: number) => {
				if (id === a.id) {
					mappingReadUnavailable = listFails
					return writeA.promise
				}
				bWrites += 1
				const maps = state === 'removed' ? [a] : [a, {
					...latestB,
					alignment: state === 'locked' ? 'operating' : 'aligned',
					...(movesAccount ? { account_pools: accountPools(bWrites === 2) } : {}),
				}]
				currentMappings = maps
				return { data: { data: { plan: bFreshPlan().data.data, members: [], groups: [], accounts: [] } } }
			})
			if (state === 'late details') {
				// The confirmation waits for the detail read instead of comparing against an unread baseline.
				expect(wrapper.get('[data-testid="confirm-tree-execution"]').attributes('disabled')).toBeDefined()
				expect(wrapper.get('[data-testid="diff-details-blocker"]').text()).toContain('还在加载')
				await wrapper.get('[data-testid="confirm-tree-execution"]').trigger('click')
				await flushPromises()
				expect(api.executeRelayReplan).not.toHaveBeenCalled()
				oldDetails.resolve({ data: { data: { items: [a, b] } } })
				await flushPromises()
				expect(wrapper.find('[data-testid="diff-details-blocker"]').exists()).toBe(false)
			}
			await wrapper.get('[data-testid="confirm-tree-execution"]').trigger('click')
			await flushPromises()
			await wrapper.get('[data-testid="tree-group-head-10-0"]').trigger('click')
			await flushPromises()
			const inspector = wrapper.get('[data-testid="relay-tree-inspector"]')
			if (state === 'write fails') {
				writeA.reject(new Error('synthetic initial write failure'))
				await flushPromises()
				expect(api.executeRelayReplan.mock.calls.map(([id]: [number]) => id)).toEqual([9])
				expect(inspector.text()).toContain('Department Alpha')
				expect(wrapper.get('[data-testid="tree-group-head-9-0"]').text()).toContain('Committed Alpha')
				expect(treeButton(inspector, /^应用改动（2 处改动）$/).attributes('disabled')).toBeUndefined()
				expect(errors).toHaveBeenCalledWith('synthetic initial write failure')
				return
			}
			aWritten = true
			writeA.resolve(aSuccess)
			await flushPromises()

			expect(api.executeRelayReplan.mock.calls.map(([id]: [number]) => id)).toEqual(movesAccount ? [9, 10, 10] : [9, 10])
			if (state === 'cancel queued selection') {
				expect(refreshSignal).toBeInstanceOf(AbortSignal)
				await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
				expect(refreshSignal?.aborted).toBe(false)
				refreshA.resolve(afterRename)
				await flushPromises()
				expect(wrapper.get('[data-testid="tree-group-9-0"]').element.closest('[data-active="true"]')).not.toBeNull()
				expect(treeButton(inspector, /^应用改动$/).attributes('disabled')).toBeUndefined()
				return
			}
			if (state === 'late details') {
				oldDetails.resolve({ data: { data: { items: [a, b] } } })
				await flushPromises()
			}
			if (listFails) {
				expect(wrapper.get('[data-testid="tree-baseline-retry"]').text()).toContain('重试')
				expect(wrapper.find('#relay-account-panel').exists()).toBe(false)
				const accountsButton = inspector.get('[data-testid="tree-account-bindings"]')
				await accountsButton.trigger('click')
				expect(accountsButton.attributes('disabled')).toBeDefined()
				expect(wrapper.find('#relay-account-panel').exists()).toBe(false)
				expect(api.saveRelayDesiredAccounts).not.toHaveBeenCalled()
				expect(api.previewRelayReplan.mock.calls.filter(([id, , signal]: [number, object, AbortSignal?]) => id === 10 && signal)).toHaveLength(3) // prefetch, target baseline, reviewed draft
				expect(treeButton(inspector, /^\+ 新增分组$/).attributes('disabled')).toBeDefined()
				mappingReadUnavailable = false
				await wrapper.get('[data-testid="tree-baseline-retry"]').trigger('click')
				await flushPromises()
				expect(wrapper.find('[data-testid="tree-baseline-retry"]').exists()).toBe(false)
				await inspector.get('[data-testid="tree-account-bindings"]').trigger('click')
				expect(wrapper.get('#relay-account-panel').text()).toContain('Account Beta')
				expect(api.saveRelayDesiredAccounts).not.toHaveBeenCalled()
			}
			if (movesAccount) {
				expect(inspector.text()).toContain('Department Beta')
				expect(wrapper.get('[data-testid="tree-group-10-0"]').element.closest('[data-active="true"]')).not.toBeNull()
				await wrapper.get('[data-testid="tree-group-10-0"]').get('[data-testid="tree-member-1"]').trigger('click')
				await wrapper.get('[data-testid="relay-tree-workbench"]').trigger('keydown', { key: 'Delete' })
				const reviewB = treeButton(inspector, /^应用改动/)
				expect(wrapper.get('[data-testid="tree-group-10-0"]').find('[data-testid="tree-member-1"]').exists()).toBe(false)
				expect(reviewB.attributes('disabled')).toBeUndefined()
				await reviewB.trigger('click')
				await flushPromises()
				expect(api.previewRelayReplan).toHaveBeenLastCalledWith(10, expect.objectContaining({
					removed_user_ids: [1], member_sources: expect.objectContaining({ '1': 42 }),
				}), expect.any(AbortSignal))
			} else {
				expect(inspector.text()).toContain('Department Alpha')
				expect(wrapper.get('[data-testid="tree-group-head-9-0"]').text()).toContain('Committed Alpha')
				expect(wrapper.get('[data-testid="tree-group-9-0"]').attributes('data-selected')).toBe('true')
				expect(treeButton(inspector, /^应用改动$/).exists()).toBe(true)
				if (state === 'preview fails') expect(errors).toHaveBeenCalledWith('synthetic B preview unavailable')
				const foregroundB = api.previewRelayReplan.mock.calls.filter(([id, request, signal]: [number, object, AbortSignal?]) => id === 10 && signal && Object.keys(request).every(key => key === 'omit_global_rank'))
				expect(foregroundB).toHaveLength(state === 'preview fails' ? 3 : 2) // prefetch and target baseline precede execution
			}
			expect(api.executeRelayReplan).toHaveBeenCalledTimes(movesAccount ? 3 : 2)
		} finally {
			wrapper.unmount()
			prefetchB.resolve(treePlanResponse(b))
			refreshA.resolve(afterRename)
			oldDetails.resolve({ data: { data: { items: [a, b] } } })
			await flushPromises()
			window.history.replaceState({}, '', '/')
		}
	})

	it('silences an existing-mapping confirmation error if recovery finishes after unmount', async () => {
		window.history.replaceState({}, '', '/?view=list')
		const { wrapper, relayPlanning } = await mountView()
		await fillAndPreview(wrapper)
		const mappingRefresh = deferredValue<{ data: { data: { items: ReturnType<typeof treeMapping>[] } } }>()
		relayPlanning.previewRelayPlan.mockRejectedValueOnce(existingMappingConflict())
		relayPlanning.listRelayGroupMappings.mockClear().mockImplementationOnce(() => mappingRefresh.promise)
		const toast = vi.spyOn(ElMessage, 'error')
		await wrapper.get('[data-testid="open-execution-confirmation"]').trigger('click')
		await flushPromises()
		expect(relayPlanning.listRelayGroupMappings).toHaveBeenCalledTimes(1)
		wrapper.unmount()
		window.history.replaceState({}, '', '/')
		mappingRefresh.resolve({ data: { data: { items: [treeMapping(9, 'Department Alpha')] } } })
		await flushPromises()
		expect(toast).not.toHaveBeenCalled()
		expect(relayPlanning.previewRelayReplan).not.toHaveBeenCalled()
	})

	it('suppresses a detached execution notice if the refresh returns after unmount', async () => {
		window.history.replaceState({}, '', '/?view=list')
		const { wrapper, relayPlanning } = await mountView()
		await fillAndPreview(wrapper)
		await wrapper.get('[data-testid="open-execution-confirmation"]').trigger('click')
		await flushPromises()
		const refresh = deferredValue<{ data: { data: { items: [] } } }>()
		relayPlanning.executeRelayPlan.mockRejectedValueOnce(Object.assign(new Error('synthetic request timeout'), { code: 'ETIMEDOUT' }))
		relayPlanning.listRelayGroupMappings.mockClear().mockImplementationOnce(() => refresh.promise)
		const info = vi.spyOn(ElMessage, 'info')
		await wrapper.get('[data-testid="confirm-execution"]').trigger('click')
		await flushPromises()
		expect(relayPlanning.listRelayGroupMappings).toHaveBeenCalledTimes(1)
		wrapper.unmount()
		window.history.replaceState({}, '', '/')
		refresh.resolve({ data: { data: { items: [] } } })
		await flushPromises()
		expect(info).not.toHaveBeenCalled()
		expect(relayPlanning.executeRelayPlan).toHaveBeenCalledTimes(1)
	})

	it.each(['operating', 'retry', 'legacy retry'])('revalidates a shared tree prefetch when the selected mapping becomes %s', async (state) => {
		window.history.replaceState({}, '', '/?view=tree')
		const [a, b, c] = [treeMapping(9, 'Department Alpha'), treeMapping(10, 'Department Beta'), treeMapping(11, 'Department Gamma')]
		const heldB = deferredValue<ReturnType<typeof treePlanResponse>>()
		const heldC = deferredValue<ReturnType<typeof treePlanResponse>>()
		const api = await import('@/api/relayPlanning') as any
		let bReads = 0
		api.previewRelayReplan.mockImplementation(async (id: number) => {
			if (id === b.id) return ++bReads === 1 ? heldB.promise : treePlanResponse(b)
			if (id === c.id) return heldC.promise
			return treePlanResponse(a)
		})
		const { wrapper } = await mountView([a, b, c])
		await hoverTreeFixtureGroup(wrapper, 10)
		await hoverTreeFixtureGroup(wrapper, 11)
		try {
			await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
			await flushPromises()
			await wrapper.get('[data-testid="tree-group-head-10-0"]').trigger('click')
			await wrapper.get('[data-testid="tree-group-head-11-0"]').trigger('click')
			await wrapper.get('[data-testid="tree-group-head-10-0"]').trigger('click')
			const updated = state === 'operating'
				? { ...b, alignment: 'operating', active_operation: { ...interruptedOperation, lifecycle: 'applying' } }
				: {
					...b,
					status: state === 'legacy retry' ? 'active' : 'needs_retry',
					member_assignments: { '2': 102 },
					member_sources: { '2': 42 },
					operation_state: {
						operation: { status: 'needs_retry', key: 'retry-2', intent_hash: 'v1:reviewed' },
						'member:2': { action: 'remove', source_reviewed: 'true', source_group_id: '42', source_removal: 'failed', step_identity: 'v1:remove' },
					},
				}
			api.listRelayGroupMappings.mockResolvedValue({ data: { data: { items: [a, updated, c] } } })
			await treeButton(wrapper, /^Refresh mappings$/).trigger('click')
			await flushPromises()
			const projection = treePlanResponse(b)
			heldB.resolve({ data: { data: { ...projection.data.data, global_rank_omitted: true } } } as typeof projection)
			await flushPromises()
			heldC.resolve(treePlanResponse(c))
			await flushPromises()

			const requests = api.previewRelayReplan.mock.calls.filter(([id]: [number]) => id === 10)
			expect(requests).toHaveLength(state === 'operating' ? 1 : 2)
			expect(requests[0]).toEqual([10, { omit_global_rank: true }, expect.any(AbortSignal)])
			const inspector = wrapper.get('[data-testid="relay-tree-inspector"]')
			if (state === 'operating') {
				expect(inspector.text()).toContain('Department Alpha')
				expect(wrapper.get('[data-testid="tree-group-9-0"]').attributes('data-selected')).toBe('true')
			} else {
				expect(requests[1]).toEqual([10, { removed_user_ids: [2] }, expect.any(AbortSignal)])
				expect(inspector.text()).toContain('Department Beta')
				expect(wrapper.get('[data-testid="tree-group-10-0"]').attributes('data-selected')).toBe('true')
			}
		} finally {
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it('stages a cross-plan copy and reconciles a lost receipt without copying again', async () => {
		window.history.replaceState({}, '', '/?view=tree')
		const a = treeMapping(9, 'Source')
		const b = { ...treeMapping(10, 'Destination'), baseline_revision: 3 }
		const api = await import('@/api/relayPlanning') as any
		let applied = false
		api.previewRelayReplan.mockImplementation(async (id: number, request: any) => {
			const response = treePlanResponse(id === 9 ? a : b, request.assignments)
			if (applied && id === 10) response.data.data.assignments[0].user_ids = [1]
			return response
		})
		const { wrapper } = await mountView([a, b])
		try {
			await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
			await flushPromises()
			wrapper.getComponent({ name: 'RelayTreeWorkbench' }).vm.$emit('copy-member-mapping', {
				sourceMappingID: 9, userID: 1, mappingID: 10, groupID: 102, userName: 'Ada',
			})
			await flushPromises()
			await wrapper.get('[data-testid="confirm-copy-member"]').trigger('click')
			await flushPromises()
			expect(api.executeRelayReplan).not.toHaveBeenCalled()
			await treeButton(wrapper, /^应用改动/).trigger('click')
			await flushPromises()
			expect(api.executeRelayReplan).not.toHaveBeenCalled()
			api.executeRelayReplan.mockImplementationOnce(async () => {
				applied = true
				api.listRelayGroupMappings.mockResolvedValue({ data: { data: { items: [a, { ...b, member_assignments: { 1: 102 }, baseline_revision: 4 }] } } })
				throw Object.assign(new Error('Network Error'), { code: 'ERR_NETWORK' })
			})
			await wrapper.get('[data-testid="confirm-tree-execution"]').trigger('click')
			await flushPromises()
			expect(api.executeRelayReplan).toHaveBeenCalledTimes(1)
			expect(api.executeRelayReplan.mock.calls[0][1].member_actions['1'].mode).toBe('add_additionally')
			expect(treeButton(wrapper, /^应用改动$/).exists()).toBe(true)
		} finally {
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it('keeps polling an in-flight write after disconnect and reopens its settled plan', async () => {
		window.history.replaceState({}, '', '/?view=tree')
		const mapping = { ...treeMapping(9, 'Source'), baseline_revision: 5 }
		const api = await import('@/api/relayPlanning') as any
		api.previewRelayReplan.mockImplementation(async (_: number, req: any) => treePlanResponse(mapping, req.assignments))
		const { wrapper } = await mountView([mapping])
		try {
			await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
			await flushPromises()
			await renameTreeFixtureGroup(wrapper, 9, 'Committed')
			await treeButton(wrapper, /^应用改动/).trigger('click')
			await flushPromises()
			api.executeRelayReplan.mockRejectedValueOnce(Object.assign(new Error('Network Error'), { code: 'ERR_NETWORK' }))
			api.listRelayGroupMappings.mockResolvedValueOnce({ data: { data: { items: [{
				...mapping, alignment: 'operating', active_operation: { ...interruptedOperation, lifecycle: 'applying' },
			}] } } })
			vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
			await wrapper.get('[data-testid="confirm-tree-execution"]').trigger('click')
			await flushPromises()
			expect(wrapper.text()).toContain('服务端正在执行')
			expect(wrapper.text()).not.toContain('1 处改动')
			api.listRelayGroupMappings.mockResolvedValue({ data: { data: { items: [{ ...mapping, baseline_revision: 6 }] } } })
			const applied = treePlanResponse(mapping)
			Object.assign(applied.data.data.assignments[0], { target_group_name: 'Committed', current_target_group_name: 'Committed' })
			api.previewRelayReplan.mockResolvedValue(applied)
			await vi.advanceTimersByTimeAsync(5200)
			expect(wrapper.text()).not.toContain('服务端正在执行')
			expect(wrapper.text()).toContain('Committed')
			expect(treeButton(wrapper, /^应用改动$/).attributes('disabled')).toBeUndefined()
			expect(api.executeRelayReplan).toHaveBeenCalledTimes(1)
		} finally {
			vi.useRealTimers()
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it('retains a disconnected draft until a read confirms a change or the operator discards it', async () => {
		window.history.replaceState({}, '', '/?view=tree')
		const mapping = { ...treeMapping(9, 'Source'), baseline_revision: 5 }
		const api = await import('@/api/relayPlanning') as any
		api.previewRelayReplan.mockImplementation(async (_: number, req: any) => treePlanResponse(mapping, req.assignments))
		const { wrapper } = await mountView([mapping])
		const prompt = vi.spyOn(ElMessageBox, 'confirm').mockRejectedValueOnce('cancel').mockResolvedValueOnce('confirm' as never)
		try {
			await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
			await flushPromises()
			await renameTreeFixtureGroup(wrapper, 9, 'Local only')
			await treeButton(wrapper, /^应用改动/).trigger('click')
			await flushPromises()
			api.executeRelayReplan.mockRejectedValueOnce(Object.assign(new Error('Network Error'), { code: 'ERR_NETWORK' }))
			vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
			await wrapper.get('[data-testid="confirm-tree-execution"]').trigger('click')
			await vi.advanceTimersByTimeAsync(2000)
			vi.useRealTimers()
			const discard = wrapper.get('[data-testid="tree-discard-unknown"]')
			expect(wrapper.text()).toContain('提交结果尚未确认')
			expect(wrapper.text()).not.toContain('1 处改动')
			await discard.trigger('click')
			await flushPromises()
			expect(wrapper.text()).toContain('Local only')
			await discard.trigger('click')
			await flushPromises()
			expect(wrapper.text()).not.toContain('Local only')
			expect(treeButton(wrapper, /^应用改动$/).attributes('disabled')).toBeUndefined()
			expect(api.executeRelayReplan).toHaveBeenCalledTimes(1)
		} finally {
			vi.useRealTimers()
			prompt.mockRestore()
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it('acknowledges a complete tree write before a slow refresh, keeps editing locked and never needs rank', async () => {
		window.history.replaceState({}, '', '/?view=tree')
		const mapping = { ...treeMapping(9, 'Department Alpha'), baseline_revision: 10 }
		const latest = { ...mapping, baseline_revision: 11 }
		const { wrapper, relayPlanning: api } = await mountView([mapping])
		const refresh = deferredValue<unknown>()
		const toast = vi.spyOn(ElMessage, 'success')
		try {
			api.previewRelayReplan.mockImplementation(async (_: number, req: any) => {
				const reply = treePlanResponse(mapping, req.assignments)
				return { data: { data: { ...reply.data.data, global_rank_omitted: !!req.omit_global_rank, effects_fingerprint: 'reviewed-effects' } } }
			})
			await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
			await flushPromises()
			await renameTreeFixtureGroup(wrapper, 9, 'Project Gamma')
			await treeButton(wrapper, /^应用改动/).trigger('click')
			await flushPromises()
			const next = treePlanResponse(latest).data.data
			api.listRelayGroupMappings.mockReturnValueOnce(refresh.promise)
			api.executeRelayReplan.mockResolvedValue({ data: { data: { mapping: latest, plan: next,
				groups: [{ index: 0, name: 'Legacy result', rename: 'skipped' }] } } })
			await wrapper.get('[data-testid="confirm-tree-execution"]').trigger('click')
			await flushPromises()
			expect(wrapper.find('[data-testid="relay-plan-diff"]').exists()).toBe(false)
			const inspector = wrapper.get('[data-testid="relay-tree-inspector"]')
			expect.soft(wrapper.text()).not.toContain('Legacy result')
			expect.soft(toast).not.toHaveBeenCalled()
			expect.soft(wrapper.find('[data-testid="tree-group-head-9-0"]').exists()).toBe(true)
			expect.soft(inspector.text().match(/已应用/g)).toHaveLength(1)
			expect(inspector.get('[data-testid="tree-applied-refresh"]').text()).toContain('正在刷新')
			expect(inspector.text()).not.toContain('处改动')
			expect(inspector.text()).toContain('核对中')
			for (const label of [/^续期$/, /^修改方案归属$/]) {
				expect(treeButton(inspector, label).attributes('disabled')).toBeDefined()
			}
			expect(inspector.get('[data-testid="tree-new-plan"]').attributes('disabled')).toBeDefined()
			expect(api.executeRelayReplan).toHaveBeenCalledWith(9, expect.objectContaining({
				omit_global_rank: true, expected_effects_fingerprint: 'reviewed-effects',
			}))
			refresh.resolve({ data: { data: { items: [latest] } } })
			await flushPromises()
			expect(inspector.get('[data-testid="tree-new-plan"]').attributes('disabled')).toBeUndefined()
			expect(api.executeRelayReplan).toHaveBeenCalledTimes(1)
			expect(wrapper.find('[data-testid="tree-applied-refresh"]').exists()).toBe(false)
			expect(toast).not.toHaveBeenCalled()
		} finally {
			toast.mockRestore()
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it.each(['review', 'write', 'refresh', 'offline'])('recovers a changed network during %s without replaying a write', async (stage) => {
		window.history.replaceState({}, '', '/?view=tree')
		const mapping = { ...treeMapping(9, 'Department Alpha'), baseline_revision: 10 }
		const latest = { ...mapping, baseline_revision: 11 }
		const nextPlan = treePlanResponse(mapping).data.data
		Object.assign(nextPlan.assignments[0], { target_group_name: 'Project Gamma', current_target_group_name: 'Project Gamma' })
		const { wrapper, relayPlanning: api } = await mountView([mapping])
		const write = deferredValue<unknown>()
		const network = () => Object.assign(new Error('Network Error'), { code: 'ERR_NETWORK' })
		const message = vi.spyOn(ElMessage, 'error')
		try {
			api.previewRelayReplan.mockImplementation(async (_: number, req: any) => treePlanResponse(mapping, req.assignments))
			await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
			await flushPromises()
			await renameTreeFixtureGroup(wrapper, 9, 'Project Gamma')
			if (stage === 'review') api.previewRelayReplan.mockRejectedValueOnce(network())
			await treeButton(wrapper, /^应用改动/).trigger('click')
			await vi.waitFor(() => expect(wrapper.find('[data-testid="confirm-tree-execution"]').exists()).toBe(true))
			expect(api.executeRelayReplan).not.toHaveBeenCalled()
			api.executeRelayReplan.mockReturnValueOnce(write.promise)
			const confirm = wrapper.get('[data-testid="confirm-tree-execution"]')
			expect(confirm.attributes('disabled'), wrapper.get('[data-testid="relay-plan-diff"]').text()).toBeUndefined()
			await confirm.trigger('click')
			expect(api.executeRelayReplan).toHaveBeenCalledTimes(1)
			await flushPromises()
			const busy = wrapper.get('[data-testid="confirm-tree-execution"]')
			expect(busy.attributes('aria-busy'), busy.html()).toBe('true')
			expect(busy.text()).toContain('等待结果')
			await busy.trigger('click')
			api.listRelayGroupMappings.mockResolvedValue({ data: { data: { items: [latest] } } })
			api.previewRelayReplan.mockResolvedValue({ data: { data: nextPlan } })
			if (stage === 'refresh') api.previewRelayReplan.mockRejectedValueOnce(network())
			if (stage === 'offline') api.previewRelayReplan.mockRejectedValue(network())
			if (stage === 'write') write.reject(network())
			else write.resolve({ data: { data: { plan: nextPlan, mapping: latest } } })
			await vi.waitFor(() => expect(wrapper.find('[data-testid="confirm-tree-execution"]').exists()).toBe(false), { timeout: 4000 })
			const inspector = wrapper.get('[data-testid="relay-tree-inspector"]')
			expect(inspector.text()).not.toContain('处改动')
			expect(api.listRelayGroupMappings).toHaveBeenCalledWith(undefined, false, true)
			if (stage === 'offline') {
				await vi.waitFor(() => expect(inspector.text()).toContain('未能'), { timeout: 4000 })
				expect(inspector.text()).toContain('已应用')
				expect(inspector.text()).toContain('未能')
				api.previewRelayReplan.mockResolvedValue({ data: { data: nextPlan } })
				expect(inspector.find('[data-testid="tree-baseline-retry"]').exists()).toBe(true)
				window.dispatchEvent(new Event('online'))
				await flushPromises()
			}
			expect(inspector.find('[data-testid="tree-baseline-retry"]').exists()).toBe(false)
			await vi.waitFor(() => expect(inspector.text()).toContain('应用改动'), { timeout: 4000 })
			expect(treeButton(inspector, /^应用改动$/).exists()).toBe(true)
			expect(message).not.toHaveBeenCalledWith('Network Error')
			expect(api.executeRelayReplan).toHaveBeenCalledTimes(1)
		} finally {
			message.mockRestore()
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it('keeps edits local and requests a scoped review immediately without a mode switch', async () => {
		window.history.replaceState({}, '', '/?view=tree')
		const mapping = treeMapping(9, 'Department Alpha')
		const api = await import('@/api/relayPlanning') as any
		api.previewRelayReplan.mockImplementation(async (_id: number, request: any) => {
			const reply = treePlanResponse(mapping)
			return { data: { data: {
				...reply.data.data, global_rank_omitted: !!request.omit_global_rank,
				assignments: request.assignments ?? reply.data.data.assignments,
			} } }
		})
		const { wrapper } = await mountView([mapping])
		try {
			await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
			await flushPromises()
			await renameTreeFixtureGroup(wrapper, 9, 'Project Gamma')
			await treeButton(wrapper, /^应用改动/).trigger('click')
			await flushPromises()
			expect(wrapper.find('[data-testid="diff-enable-editing"]').exists()).toBe(false)
			const last = api.previewRelayReplan.mock.lastCall[1]
			expect(last.omit_global_rank).toBe(true)
			expect(last.assignments[0].target_group_name).toBe('Project Gamma')
			expect(wrapper.get('[data-testid="confirm-tree-execution"]').attributes('disabled')).toBeUndefined()
			expect(api.executeRelayReplan).not.toHaveBeenCalled()
			await treeButton(wrapper, /^返回调整$/).trigger('click')
			expect(wrapper.find('[data-testid="tree-edit-toggle"]').exists()).toBe(false)
			expect(treeButton(wrapper, /^应用改动/).exists()).toBe(true)
			expect(api.executeRelayReplan).not.toHaveBeenCalled()
		} finally {
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it.each([
		['/?view=tree', true],
		['/?view=tree&safe=0', true],
		['/?view=list', false],
	])('omits rank during tree review and preserves full list reads (%s)', async (url, omitRank) => {
		window.history.replaceState({}, '', url)
		const mapping = structuredClone(existingMapping)
		const replan = structuredClone({
			...plan,
			mapping_id: mapping.id,
			assignments: [{ ...plan.assignments[0], target_group_id: 101 }],
		})
		const relayPlanning = await import('@/api/relayPlanning') as any
		relayPlanning.previewRelayReplan.mockImplementation(async () => ({ data: { data: structuredClone(replan) } }))
		const { wrapper } = await mountView([mapping])
		await flushPromises()
		if (url.includes('view=tree')) {
			await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
		} else {
			await wrapper.get('[data-testid="replan-mapping-9"]').trigger('click')
		}
		await flushPromises()
		const requests = relayPlanning.previewRelayReplan.mock.calls.filter(([id]: [number]) => id === mapping.id)
		expect(requests.length).toBeGreaterThan(0)
		for (const [, request] of requests) expect(request.omit_global_rank).toBe(omitRank ? true : undefined)
		if (url.includes('view=tree')) {
			await wrapper.findAll('button').find((button) => button.text() === '应用改动')!.trigger('click')
			await flushPromises()
			expect(relayPlanning.previewRelayReplan).toHaveBeenLastCalledWith(mapping.id, expect.objectContaining({
				assignments: [expect.objectContaining({ target_group_id: 101 })],
			}), expect.any(AbortSignal))
			expect(wrapper.get('[data-testid="confirm-tree-execution"]').attributes('disabled')).toBeUndefined()
		}
		wrapper.unmount()
		window.history.replaceState({}, '', '/')
	})

	it('reports an in-flight tree preview and allows a read-only retry after a dependency error', async () => {
		window.history.replaceState({}, '', '/?view=tree')
		const mapping = structuredClone(existingMapping)
		const originalName = plan.assignments[0].target_group_name
		const replan = structuredClone({
			...plan,
			mapping_id: mapping.id,
			assignments: [{ ...plan.assignments[0], target_group_id: 101, current_target_group_name: originalName }],
		})
		const { wrapper, relayPlanning } = await mountView([mapping])
		relayPlanning.previewRelayReplan.mockImplementation(async () => ({ data: { data: structuredClone(replan) } }))
		await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
		await flushPromises()

		let failPreview!: (error: Error) => void
		relayPlanning.previewRelayReplan.mockClear().mockImplementationOnce(() => new Promise((_resolve, reject) => {
			failPreview = reject
		}))
		const button = wrapper.findAll('button').find((item) => item.text() === '应用改动')!
		await button.trigger('click')
		expect(button.text()).toBe('正在核对预览…')
		expect(button.attributes('aria-busy')).toBe('true')
		expect(wrapper.find('[data-testid="relay-plan-diff"]').exists()).toBe(false)
		await button.trigger('click')
		expect(relayPlanning.previewRelayReplan).toHaveBeenCalledTimes(1)

		failPreview(new Error('synthetic Relay dependency failure'))
		await flushPromises()
		expect(button.text()).toBe('应用改动')
		expect(wrapper.find('[data-testid="relay-plan-diff"]').exists()).toBe(false)
		await button.trigger('click')
		await flushPromises()
		expect(relayPlanning.previewRelayReplan).toHaveBeenCalledTimes(2)
		expect(relayPlanning.previewRelayReplan).toHaveBeenLastCalledWith(mapping.id, expect.objectContaining({
			assignments: [expect.objectContaining({ target_group_id: 101, user_ids: [1] })],
		}), expect.any(AbortSignal))
		expect(wrapper.get('[data-testid="confirm-tree-execution"]').attributes('disabled')).toBeUndefined()
		expect(relayPlanning.executeRelayReplan).not.toHaveBeenCalled()
		wrapper.unmount()
		window.history.replaceState({}, '', '/')
	})

	it('moves members and accounts between groups from the tree', async () => {
		window.history.replaceState({}, '', '/?view=tree')
		const accountA = { id: 11, name: 'Account Alpha', platform: 'openai', type: 'oauth', status: 'active', schedulable: true, priority: 1 }
		const accountB = { id: 22, name: 'Account Beta', platform: 'openai', type: 'oauth', status: 'active', schedulable: true, priority: 1 }
		const mapping = {
			...structuredClone(existingMapping),
			group_ids: [101, 102],
			member_assignments: { '1': 101, '2': 102 },
			account_management_initialized: true,
			account_pools: [
				{ target_group_id: 101, current: [accountA], desired: [] },
				{ target_group_id: 102, current: [accountB], desired: [] },
			],
		}
		const bob = { ...structuredClone(plan.candidates[0]), user_id: 2, relay_user_id: 102, username: 'bob', email: 'bob@example.org' }
		const replan = structuredClone({
			...plan,
			mapping_id: 9,
			group_count: 2,
			recommended_group_count: 2,
			candidates: [structuredClone(plan.candidates[0]), bob],
			assignments: [
				{ ...plan.assignments[0], index: 0, target_group_id: 101, target_group_name: 'SDK Framework-openai-01', user_ids: [1], accounts: [accountA] },
				{ ...plan.assignments[0], index: 1, target_group_id: 102, target_group_name: 'SDK Framework-openai-02', user_ids: [2], accounts: [accountB] },
			],
		})
		const { wrapper, relayPlanning } = await mountView([mapping], false)
		relayPlanning.previewRelayReplan.mockResolvedValue({ data: { data: replan } })
		await flushPromises()

		await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
		await flushPromises()
		await wrapper.get('[data-testid="tree-group-head-9-1"]').trigger('click')
		await flushPromises()

		await wrapper.get('[data-testid="tree-member-1"]').trigger('dragstart', { dataTransfer: { setData: () => {}, effectAllowed: 'move' } })
		await wrapper.get('[data-testid="tree-group-9-1"]').trigger('drop', { dataTransfer: { getData: () => 'user:1' } })
		await flushPromises()
		expect(wrapper.get('[data-testid="tree-group-9-1"]').find('[data-testid="tree-member-1"]').exists()).toBe(true)
		expect(wrapper.get('[data-testid="tree-group-9-0"]').find('[data-testid="tree-member-1"]').exists()).toBe(false)

		await wrapper.get('[data-testid="tree-account-11"]').trigger('dragstart', { dataTransfer: { setData: () => {}, effectAllowed: 'copyMove' } })
		await wrapper.get('[data-testid="tree-group-9-1"]').trigger('drop', { dataTransfer: { getData: () => 'account:11' } })
		await flushPromises()
		expect(wrapper.get('[data-testid="tree-group-9-1"]').find('[data-testid="tree-account-11"]').exists()).toBe(true)
		expect(wrapper.get('[data-testid="tree-group-9-0"]').find('[data-testid="tree-account-11"]').exists()).toBe(false)

		await wrapper.get('[data-testid="tree-drag-mode"]').findAll('button')[1].trigger('click')
		await wrapper.get('[data-testid="tree-account-11"]').trigger('dragstart', { dataTransfer: { setData: () => {}, effectAllowed: 'copyMove' } })
		await wrapper.get('[data-testid="tree-group-9-0"]').trigger('drop', { dataTransfer: { getData: () => 'account:11' } })
		await flushPromises()
		expect(wrapper.get('[data-testid="tree-group-9-0"]').find('[data-testid="tree-account-11"]').exists()).toBe(true)
		expect(wrapper.get('[data-testid="tree-group-9-1"]').find('[data-testid="tree-account-11"]').exists()).toBe(true)
		window.history.replaceState({}, '', '/')
	})

	it.each(['1', '0'])('opens a plan whose Relay group binds more Accounts than were saved with zero changes (safe=%s)', async (safe) => {
		window.history.replaceState({}, '', `/?view=tree&safe=${safe}`)
		const relayAccounts = Array.from({ length: 12 }, (_, index) => ({
			id: 11 + index, name: `Account ${11 + index}`, platform: 'openai', type: 'oauth',
			status: 'active', schedulable: index !== 3, priority: index === 0 ? 1 : 2,
		}))
		// The saved pool lags Relay: one Account saved, twelve bound on Relay.
		const mapping = {
			...structuredClone(existingMapping),
			desired_accounts: { '101': [{ account_id: 11, priority: 1 }] },
			account_pools: [{ target_group_id: 101, current: relayAccounts, desired: relayAccounts.map((account) => ({ account_id: account.id, priority: 1 })), saved_desired_ignored: true }],
		}
		const replan = structuredClone({
			...plan,
			mapping_id: 9,
			group_count: 1,
			recommended_group_count: 1,
			assignments: [{
				...plan.assignments[0], index: 0, target_group_id: 101, user_ids: [1],
				accounts: relayAccounts, desired_accounts: relayAccounts.map((account) => ({ account_id: account.id, priority: 1 })),
			}],
		})
		const { wrapper, relayPlanning } = await mountView([mapping], false)
		relayPlanning.previewRelayReplan.mockResolvedValue({ data: { data: replan } })
		try {
			await flushPromises()
			await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
			await flushPromises()
			const inspector = wrapper.get('[data-testid="relay-tree-inspector"]')
			const base = '应用改动'
			expect(treeButton(inspector, new RegExp(`^${base}`)).text()).toBe(base)
			expect(wrapper.get('[data-testid="tree-group-plan-accounts-9-0"]').text()).toBe('方案账号 12')
			expect(inspector.get('[data-testid="tree-inspector-plan-accounts"]').text()).toBe('方案账号12')

			await wrapper.get('[data-testid="tree-account-14"]').trigger('click')
			await wrapper.get('[data-testid="relay-tree-workbench"]').trigger('keydown', { key: 'Delete' })
			await flushPromises()
			expect(treeButton(inspector, new RegExp(`^${base}`)).text()).toBe(`${base}（1 处改动）`)
			expect(wrapper.get('[data-testid="tree-group-plan-accounts-9-0"]').text()).toBe('方案账号 11')

			await treeButton(inspector, new RegExp(`^${base}`)).trigger('click')
			await flushPromises()
			const diff = wrapper.get('[data-testid="relay-plan-diff"]')
			expect(diff.get('[data-testid="account-removal-warning"]').text()).toContain('共 1 个账号关系')
			expect(diff.find('[data-testid="account-deactivation-warning"]').exists()).toBe(false)
			await treeButton(diff, /^返回调整$/).trigger('click')
			await flushPromises()

			await wrapper.get('[data-testid="tree-undo"]').trigger('click')
			await flushPromises()
			expect(treeButton(inspector, new RegExp(`^${base}`)).text()).toBe(base)
			expect(relayPlanning.executeRelayReplan).not.toHaveBeenCalled()
		} finally {
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it('removes the selected account and member with Delete in the tree', async () => {
		window.history.replaceState({}, '', '/?view=tree')
		const accountA = { id: 11, name: 'Account Alpha', platform: 'openai', type: 'oauth', status: 'active', schedulable: true, priority: 1 }
		const mapping = {
			...structuredClone(existingMapping),
			account_management_initialized: true,
			account_pools: [{ target_group_id: 101, current: [accountA], desired: [] }],
		}
		const replan = structuredClone({
			...plan,
			mapping_id: 9,
			group_count: 1,
			recommended_group_count: 1,
			assignments: [{ ...plan.assignments[0], index: 0, target_group_id: 101, user_ids: [1], accounts: [accountA] }],
		})
		const { wrapper, relayPlanning } = await mountView([mapping], false)
		relayPlanning.previewRelayReplan.mockResolvedValue({ data: { data: replan } })
		await flushPromises()
		await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
		await flushPromises()
		await wrapper.get('[data-testid="tree-account-11"]').trigger('click')
		await wrapper.get('[data-testid="relay-tree-workbench"]').trigger('keydown', { key: 'Delete' })
		await flushPromises()
		expect(wrapper.find('[data-testid="tree-account-11"]').exists()).toBe(false)
		await wrapper.get('[data-testid="tree-member-1"]').trigger('click')
		await wrapper.get('[data-testid="relay-tree-workbench"]').trigger('keydown', { key: 'Delete' })
		await flushPromises()
		expect(wrapper.get('[data-testid="tree-group-9-0"]').find('[data-testid="tree-member-1"]').exists()).toBe(false)
		window.history.replaceState({}, '', '/')
	})

	it.each(['toggle', 'cancel', 'department'])('reviews only the selected wizard migration source after %s', async action => {
		window.history.replaceState({}, '', '/?view=tree')
		const { wrapper, relayPlanning } = await mountView()
		const control = (name: string) => wrapper.get(`[data-testid="${name}"]`)
		const click = async (name: string) => { await control(name).trigger('click'); await flushPromises() }
		try {
			await click('tree-new-plan')
			await click('admin-department-picker-trigger')
			await click('admin-department-picker-option-dept-alpha')
			await control('wizard-template-group-select').setValue('42')
			await click('wizard-source-migration')
			expect(wrapper.find('[data-testid="wizard-source-group-select"]').exists()).toBe(true)
			expect(control('wizard-preview').attributes('disabled')).toBeDefined()
			await click('wizard-preview')
			expect(relayPlanning.previewRelayPlan).not.toHaveBeenCalled()
			await control('wizard-source-group-select').setValue('42')
			expect(control('wizard-preview').attributes('disabled')).toBeUndefined()
			const pending = deferredValue<unknown>()
			relayPlanning.previewRelayPlan.mockImplementationOnce(() => pending.promise)
			await click('wizard-preview')
			expect(relayPlanning.previewRelayPlan.mock.calls[0][0]).toMatchObject({ source_group_id: 42, department_id: 'dept-alpha' })
			if (action === 'cancel') {
				await treeButton(control('create-plan-dialog'), /^取消$/).trigger('click')
				await flushPromises()
				await click('tree-new-plan')
			} else if (action === 'department') {
				const users = await import('@/api/adminUsers') as any
				users.listAdminUserDepartmentOptions.mockResolvedValue({ data: { data: { items: [{ external_id: 'dept-beta', name: 'Beta', display_path: 'Beta' }] } } })
				await click('admin-department-picker-trigger')
				await click('admin-department-picker-option-dept-beta')
				expect(control('wizard-preview').attributes('disabled')).toBeDefined()
			} else {
				await click('wizard-source-department')
			}
			pending.resolve({ data: { data: plan } })
			await flushPromises()
			expect(wrapper.find('[data-testid="wizard-confirm"]').exists()).toBe(false)
			if (action === 'department') await click('wizard-source-department')
			expect(wrapper.find('[data-testid="wizard-source-group-select"]').exists()).toBe(false)
			if (action !== 'cancel') {
				await click('wizard-preview')
				expect(relayPlanning.previewRelayPlan.mock.calls[1][0]).toMatchObject({ source_group_id: 0 })
			}
			expect(relayPlanning.executeRelayPlan).not.toHaveBeenCalled()
		} finally {
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

	it.each([false, true])('opens a new plan without borrowing another mapping in the inspector (existing: %s)', async hasOther => {
		window.history.replaceState({}, '', '/?view=tree')
		const other = { ...treeMapping(10, 'Other unit'), department_id: 'dept-other' }
		const { wrapper, relayPlanning } = await mountView(hasOther ? [other] : [], false)
		await flushPromises()
		await wrapper.get('[data-testid="tree-new-plan"]').trigger('click')
		await flushPromises()
		const dialog = wrapper.find('[data-testid="create-plan-dialog"]')
		expect(dialog.exists()).toBe(true)
		const picker = wrapper.get('[data-testid="wizard-department-select"]')
		await picker.get('[data-testid="admin-department-picker-trigger"]').trigger('click')
		await flushPromises()
		await picker.get('[data-testid="admin-department-picker-option-dept-alpha"]').trigger('click')
		await flushPromises()
		await wrapper.get('[data-testid="wizard-template-group-select"]').setValue('42')
		await wrapper.get('[data-testid="wizard-cost-target-input"]').setValue(2500)
		await flushPromises()
		await wrapper.get('[data-testid="wizard-preview"]').trigger('click')
		await flushPromises()
		expect(relayPlanning.previewRelayPlan).toHaveBeenCalled()
		expect(wrapper.find('[data-testid="wizard-group-card"]').exists()).toBe(true)
		const inspector = wrapper.get('[data-testid="relay-tree-inspector"]')
		expect(inspector.text()).toContain('SDK Framework')
		expect(inspector.text()).not.toContain('Other unit')
		expect(inspector.text()).toContain('方案账号1')
		expect(inspector.text()).not.toContain('Relay 关联')
		const draftGroup = wrapper.get('[data-testid="tree-group-head-new-0"]')
		await draftGroup.get('[data-testid="tree-group-rename-trigger-new-0"]').trigger('click')
		const draftName = draftGroup.get('[data-testid="tree-group-rename-new-0"]')
		await draftName.setValue('SDK Framework-openai-draft')
		await draftName.trigger('blur')
		expect(draftGroup.text()).toContain('SDK Framework-openai-draft')
		await wrapper.get('[data-testid="tree-undo"]').trigger('click')
		expect(draftGroup.text()).toContain('SDK Framework-openai-01')
		const treeAction = wrapper.findAll('button').find((button) => button.text().includes('应用改动（3 处改动）'))
		expect(treeAction).toBeTruthy()
		await treeAction!.trigger('click')
		await flushPromises()
		const newPlanDiff = wrapper.find('[data-testid="relay-plan-diff"]')
		expect(newPlanDiff.exists()).toBe(true)
		expect(newPlanDiff.text()).toContain('SDK Framework-openai-01')
		expect(newPlanDiff.text()).toContain('新分组')
		window.history.replaceState({}, '', '/')
	})

	describe('dragging a member onto a mapping that is not loaded', () => {
		const drag = { dataTransfer: { setData: () => {}, effectAllowed: 'move' } }
		function twoGroups(id: number, name: string, groups: [number, number], users: [number, number]) {
			const mapping = {
				...treeMapping(id, name),
				group_ids: groups,
				member_assignments: { [String(users[0])]: groups[0], [String(users[1])]: groups[1] },
			}
			const assignments = groups.map((groupID, index) => ({
				...plan.assignments[0], index, target_group_id: groupID, target_group_name: '',
				user_ids: [users[index]],
			})) as RelayPlanningAssignment[]
			return { mapping, assignments }
		}
		async function setup(search = '/?view=tree') {
			window.history.replaceState({}, '', search)
			const a = twoGroups(9, 'Department Alpha', [101, 102], [1, 2])
			const b = twoGroups(10, 'Department Beta', [201, 202], [3, 4])
			const held = deferredValue<ReturnType<typeof treePlanResponse>>()
			const api = await import('@/api/relayPlanning') as any
			let betaReads = 0
			api.previewRelayReplan.mockImplementation((id: number) => {
				if (id === 10) return ++betaReads === 1 ? held.promise : Promise.resolve(treePlanResponse(b.mapping, b.assignments))
				return Promise.resolve(treePlanResponse(a.mapping, a.assignments))
			})
			const { wrapper } = await mountView([a.mapping, b.mapping])
			await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
			await flushPromises()
			await wrapper.get('[data-testid="tree-group-toggle-10-0"]').trigger('click')
			await wrapper.get('[data-testid="tree-group-toggle-10-1"]').trigger('click')
			return { wrapper, api, a, b, held }
		}
		async function hover(wrapper: ReturnType<typeof mount>, groupIndex: number) {
			const group = wrapper.get(`[data-testid="tree-group-10-${groupIndex}"]`)
			await group.trigger('dragenter')
			await group.trigger('dragover')
			await flushPromises()
			return group
		}

		it.each([
			['/?view=tree', { omit_global_rank: true }],
			['/?view=tree&safe=0', { omit_global_rank: true }],
		])('turns the red loading frame green once the mapping is ready and then moves the member (%s)', async (search, request) => {
			const { wrapper, api, b, held } = await setup(search)
			try {
				await wrapper.get('[data-testid="tree-member-3"]').trigger('dragstart', drag)
				// Picking up the member already starts reading its mapping.
				expect(api.previewRelayReplan.mock.calls.filter(([id]: [number]) => id === 10)).toEqual([[10, request, expect.any(AbortSignal)]])
				const group = await hover(wrapper, 1)
				expect(api.previewRelayReplan.mock.calls.filter(([id]: [number]) => id === 10)).toHaveLength(1)
				expect(group.text()).toContain('正在加载方案')
				expect(group.html()).toContain('border-red-300')
				// The mapping stays unloaded while the pointer is still dragging.
				expect(wrapper.get('[data-testid="tree-group-10-0"]').element.closest('[data-active="true"]')).toBeNull()

				held.resolve(treePlanResponse(b.mapping, b.assignments))
				await flushPromises()
				expect(group.text()).toContain('移动至该组')
				expect(group.html()).toContain('border-emerald-400')
				expect(wrapper.get('[data-testid="tree-group-10-0"]').element.closest('[data-active="true"]')).toBeNull()

				await group.trigger('drop', { dataTransfer: { getData: () => 'user:3' } })
				await flushPromises()
				expect(wrapper.get('[data-testid="tree-group-10-0"]').element.closest('[data-active="true"]')).not.toBeNull()
				expect(wrapper.get('[data-testid="tree-group-10-1"]').find('[data-testid="tree-member-3"]').exists()).toBe(true)
				expect(wrapper.get('[data-testid="tree-group-10-0"]').find('[data-testid="tree-member-3"]').exists()).toBe(false)
				// The prefetched plan was installed, not read again.
				expect(api.previewRelayReplan.mock.calls.filter(([id]: [number]) => id === 10)).toHaveLength(1)
				expect(api.executeRelayReplan).not.toHaveBeenCalled()
				await wrapper.get('[data-testid="tree-undo"]').trigger('click')
				expect(wrapper.get('[data-testid="tree-group-10-0"]').find('[data-testid="tree-member-3"]').exists()).toBe(true)
				expect(wrapper.get('[data-testid="tree-group-10-1"]').find('[data-testid="tree-member-3"]').exists()).toBe(false)
			} finally {
				wrapper.unmount()
				window.history.replaceState({}, '', '/')
			}
		})

		it('refuses a drop while the mapping is still loading and explains why', async () => {
			const { wrapper, a, b, held } = await setup()
			const warning = vi.spyOn(ElMessage, 'info').mockImplementation(() => undefined as any)
			try {
				await wrapper.get('[data-testid="tree-member-3"]').trigger('dragstart', drag)
				const group = await hover(wrapper, 1)
				await group.trigger('drop', { dataTransfer: { getData: () => 'user:3' } })
				await flushPromises()
				expect(warning).toHaveBeenCalledWith(expect.stringContaining('方案还在加载，变绿后再放下'))
				expect(wrapper.get('[data-testid="tree-group-10-0"]').element.closest('[data-active="true"]')).toBeNull()
				expect(wrapper.get('[data-testid="tree-group-10-0"]').find('[data-testid="tree-member-3"]').exists()).toBe(true)
				held.resolve(treePlanResponse(b.mapping, b.assignments))
				await flushPromises()
				expect(wrapper.get('[data-testid="tree-group-10-0"]').find('[data-testid="tree-member-3"]').exists()).toBe(true)
				expect(a.mapping.id).toBe(9)
			} finally {
				wrapper.unmount()
				window.history.replaceState({}, '', '/')
			}
		})

		it('keeps the frame red with the failure reason and does not move anything', async () => {
			const { wrapper, api, held } = await setup()
			const warning = vi.spyOn(ElMessage, 'info').mockImplementation(() => undefined as any)
			try {
				await wrapper.get('[data-testid="tree-member-3"]').trigger('dragstart', drag)
				const group = await hover(wrapper, 1)
				held.reject(Object.assign(new Error('boom'), { response: { data: { message: 'relay timeout' } } }))
				await flushPromises()
				expect(group.text()).toContain('加载失败')
				expect(group.text()).toContain('relay timeout')
				expect(group.text()).toContain('重试')
				expect(group.html()).toContain('border-red-300')
				// Crossing child elements of the same frame is not a retry.
				const reads = () => api.previewRelayReplan.mock.calls.filter(([id]: [number]) => id === 10).length
				const before = reads()
				await group.trigger('dragenter')
				await group.trigger('dragenter')
				await flushPromises()
				expect(reads()).toBe(before)
				await group.trigger('drop', { dataTransfer: { getData: () => 'user:3' } })
				await flushPromises()
				expect(warning).toHaveBeenCalledWith(expect.stringContaining('relay timeout'))
				expect(wrapper.get('[data-testid="tree-group-10-0"]').element.closest('[data-active="true"]')).toBeNull()
				expect(wrapper.get('[data-testid="tree-group-10-0"]').find('[data-testid="tree-member-3"]').exists()).toBe(true)
				// Dropping on a failed frame starts a fresh read.
				expect(api.previewRelayReplan.mock.calls.filter(([id]: [number]) => id === 10).length).toBeGreaterThanOrEqual(2)
			} finally {
				wrapper.unmount()
				window.history.replaceState({}, '', '/')
			}
		})

		it('does not move after a refresh invalidates the loaded mapping', async () => {
			const { wrapper, api, a, b, held } = await setup()
			const warning = vi.spyOn(ElMessage, 'info').mockImplementation(() => undefined as any)
			try {
				await wrapper.get('[data-testid="tree-member-3"]').trigger('dragstart', drag)
				const group = await hover(wrapper, 1)
				held.resolve(treePlanResponse(b.mapping, b.assignments))
				await flushPromises()
				expect(group.text()).toContain('移动至该组')
				const changed = { ...b.mapping, baseline_revision: 5, updated_at: '2026-12-25T00:00:00Z' }
				api.listRelayGroupMappings.mockResolvedValue({ data: { data: { items: [a.mapping, changed] } } })
				await treeButton(wrapper, /^Refresh mappings$/).trigger('click')
				await flushPromises()
				await group.trigger('drop', { dataTransfer: { getData: () => 'user:3' } })
				await flushPromises()
				expect(warning).toHaveBeenCalled()
				expect(wrapper.get('[data-testid="tree-group-10-1"]').find('[data-testid="tree-member-3"]').exists()).toBe(false)
			} finally {
				wrapper.unmount()
				window.history.replaceState({}, '', '/')
			}
		})

		it('aborts the drag read when the page is left', async () => {
			const { wrapper, api } = await setup()
			await wrapper.get('[data-testid="tree-member-3"]').trigger('dragstart', drag)
			const [, , signal] = api.previewRelayReplan.mock.calls.find(([id]: [number]) => id === 10)
			expect(signal.aborted).toBe(false)
			wrapper.unmount()
			expect(signal.aborted).toBe(true)
			window.history.replaceState({}, '', '/')
		})

		it('clears the drop frame when the drag is cancelled with Esc or ends outside the window', async () => {
			const { wrapper } = await setup()
			try {
				await wrapper.get('[data-testid="tree-member-3"]').trigger('dragstart', drag)
				const group = await hover(wrapper, 1)
				expect(group.text()).toContain('正在加载方案')
				// Esc and a drop outside the window both end with dragend on the document.
				document.dispatchEvent(new Event('dragend'))
				await flushPromises()
				expect(group.text()).not.toContain('正在加载方案')
				await wrapper.get('[data-testid="tree-member-3"]').trigger('dragstart', drag)
				await hover(wrapper, 1)
				expect(group.text()).toContain('正在加载方案')
				document.dispatchEvent(Object.assign(new Event('dragleave'), { clientX: 0, clientY: 0 }))
				await flushPromises()
				expect(group.text()).not.toContain('正在加载方案')
			} finally {
				wrapper.unmount()
				window.history.replaceState({}, '', '/')
			}
		})

		it('tells the operator when a drop arrives while another mapping is opening', async () => {
			const { wrapper, a, b, held } = await setup()
			const warning = vi.spyOn(ElMessage, 'info').mockImplementation(() => undefined as any)
			try {
				await wrapper.get('[data-testid="tree-group-head-10-0"]').trigger('click')
				await flushPromises()
				await wrapper.get('[data-testid="tree-member-1"]').trigger('dragstart', drag)
				await wrapper.get('[data-testid="tree-group-9-1"]').trigger('drop', { dataTransfer: { getData: () => 'user:1' } })
				await flushPromises()
				expect(warning).toHaveBeenCalledWith(expect.stringContaining('方案还在加载，变绿后再放下'))
				expect(wrapper.get('[data-testid="tree-group-9-0"]').find('[data-testid="tree-member-1"]').exists()).toBe(true)
				held.resolve(treePlanResponse(b.mapping, b.assignments))
				await flushPromises()
				expect(a.mapping.id).toBe(9)
			} finally {
				wrapper.unmount()
				window.history.replaceState({}, '', '/')
			}
		})
	})

	it('shows account details as unknown instead of adding every account while details load', async () => {
		window.history.replaceState({}, '', '/?view=tree&safe=0')
		const mapping = { ...structuredClone(existingMapping), account_pools: [] as any[] }
		const api = await import('@/api/relayPlanning') as any
		const heldDetails = deferredValue<{ data: { data: { items: any[] } } }>()
		api.previewRelayReplan.mockResolvedValue({ data: { data: structuredClone({
			...plan, mapping_id: 9,
			assignments: [{ ...plan.assignments[0], target_group_id: 101, target_group_name: 'SDK Framework-openai-01', user_ids: [1] }],
		}) } })
		const { wrapper } = await mountView([mapping])
		api.listRelayGroupMappings.mockImplementation((_provider: unknown, summary: boolean) => summary
			? Promise.resolve({ data: { data: { items: [mapping] } } }) : heldDetails.promise)
		try {
			await treeButton(wrapper, /^Refresh mappings$/).trigger('click')
			await flushPromises()
			await wrapper.get('[data-testid="tree-group-head-9-0"]').trigger('click')
			await flushPromises()
			await treeButton(wrapper, /^应用改动/).trigger('click')
			await flushPromises()
			const diff = wrapper.get('[data-testid="relay-plan-diff"]')
			expect(diff.text()).toContain('账号信息加载中')
			expect(diff.text()).not.toContain('0 账号')
			expect(diff.text()).not.toContain('账号：1 处变化')
			expect(diff.get('[data-testid="confirm-tree-execution"]').attributes('disabled')).toBeDefined()
			heldDetails.reject(Object.assign(new Error('details down'), { response: { data: { message: 'details down' } } }))
			await flushPromises()
			const failedDiff = wrapper.get('[data-testid="relay-plan-diff"]')
			expect(failedDiff.text()).toContain('details down')
			expect(failedDiff.text()).toContain('账号信息暂不可用')
			expect(failedDiff.get('[data-testid="confirm-tree-execution"]').attributes('disabled')).toBeDefined()
		} finally {
			wrapper.unmount()
			window.history.replaceState({}, '', '/')
		}
	})

})
