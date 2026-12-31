import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import TeamOverviewMemberTrendChart from '@/components/team-usage/TeamOverviewMemberTrendChart.vue'
import TeamOverviewView from '@/views/TeamOverviewView.vue'
import CursorPager from '@/components/CursorPager.vue'
import { setLocale } from '@/i18n'
import type { TeamOverviewMember, TeamUsageMembersResponse, TeamUsageOrganizationDepartment, TeamUsageOrganizationParams, TeamUsageOrganizationResponse, TeamUsageSummaryResponse, TeamUsageTrendResponse } from '@/types'

vi.mock('@/api/teamUsage', () => ({
  getTeamUsageMembers: vi.fn(),
  getTeamUsageOrganization: vi.fn(),
  getTeamUsageSummary: vi.fn(),
  getTeamUsageTrend: vi.fn(),
  getTeamUsageCredits: vi.fn(() => Promise.resolve({ data: { data: null } })),
}))

vi.mock('@/components/charts/LineChartCanvas.vue', () => ({
  __esModule: true,
  default: {
    props: ['data', 'options'],
    template: '<div data-test="line-chart" :data-chart="JSON.stringify(data)" :data-options="JSON.stringify(options)" />',
  },
}))

const mockGetTeamUsageMembers = vi.mocked((await import('@/api/teamUsage')).getTeamUsageMembers)
const mockGetTeamUsageOrganization = vi.mocked((await import('@/api/teamUsage')).getTeamUsageOrganization)
const mockGetTeamUsageSummary = vi.mocked((await import('@/api/teamUsage')).getTeamUsageSummary)
const mockGetTeamUsageTrend = vi.mocked((await import('@/api/teamUsage')).getTeamUsageTrend)
const mockGetTeamUsageCredits = vi.mocked((await import('@/api/teamUsage')).getTeamUsageCredits)

async function selectElementRadio(wrapper: any, selector: string) {
  const control = wrapper.get(selector)
  const input = control.element instanceof HTMLInputElement
    ? control
    : control.get('input[type="radio"]')
  await input.setValue()
}

function installMatchMedia(matches: boolean) {
  const previousMatchMedia = window.matchMedia
  Object.defineProperty(window, 'matchMedia', {
    configurable: true,
    value: vi.fn(() => ({
      matches,
      media: '(min-width: 1280px)',
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  })
  return () => {
    if (previousMatchMedia) {
      Object.defineProperty(window, 'matchMedia', { configurable: true, value: previousMatchMedia })
    } else {
      Reflect.deleteProperty(window, 'matchMedia')
    }
  }
}

const windowFixture: TeamUsageSummaryResponse['window'] = {
  start_date: '2026-06-01',
  end_date: '2026-06-30',
  granularity: 'day',
  today: '2026-06-28',
  rolling_days: 30,
  timezone: 'Asia/Shanghai',
}

const memberRowsFixture: TeamUsageMembersResponse['items'] = [
  {
    rank: 1,
    user_id: 101,
    display_name: 'Alice',
    email: 'alice@example.com',
    department_external_id: 'department-alpha',
    department_display_path: 'Department Alpha',
    relay_user_id: 1001,
    range_actual_cost: 24.5,
    today_actual_cost: 1.25,
    total_actual_cost: 24.5,
    total_tokens: 12000,
    subscription_count: 2,
    selectable: true,
  },
  {
    rank: 2,
    user_id: 0,
    directory_member_external_id: 'member-bob',
    display_name: 'Bob',
    email: 'bob@example.org',
    department_external_id: 'department-alpha-team-one',
    department_display_path: 'Department Alpha / Team One',
    relay_user_id: 1002,
    range_actual_cost: 3.5,
    today_actual_cost: 0,
    total_actual_cost: 3.5,
    total_tokens: 900,
    subscription_count: null,
    selectable: false,
  },
  {
    rank: 3,
    user_id: 0,
    directory_member_external_id: 'member-carol',
    display_name: 'Carol',
    email: 'carol@example.net',
    department_external_id: 'department-alpha-team-one',
    department_display_path: 'Department Alpha / Team One',
    relay_user_id: null,
    range_actual_cost: 0,
    today_actual_cost: 0,
    total_actual_cost: 0,
    total_tokens: null,
    subscription_count: null,
    selectable: false,
  },
]

const summaryFixture: TeamUsageSummaryResponse = {
  as_of: '2026-07-16T08:00:00Z',
  fresh_until: '2026-07-16T08:00:54Z',
  stale_until: '2026-07-16T08:04:30Z',
  cache_status: 'fresh',
  source_status: 'ok',
  scope_version: 'scope-version-1',
  request_id: 'request-summary-1',
  window: windowFixture,
  summary: {
    unavailable: false,
    unavailable_reason: null,
    member_count: 3,
    relay_member_count: 2,
    range_actual_cost: 28,
    range_total_tokens: 12900,
    today_actual_cost: 1.25,
    total_actual_cost: 24.5,
    unit_label: 'USD',
  },
}

const trendFixture: TeamUsageTrendResponse = {
  as_of: '2026-07-16T08:00:00Z',
  fresh_until: '2026-07-16T08:00:54Z',
  stale_until: '2026-07-16T08:04:30Z',
  cache_status: 'fresh',
  source_status: 'ok',
  scope_version: 'scope-version-1',
  request_id: 'request-trend-1',
  window: windowFixture,
  top_members: [memberRowsFixture[0]],
  top_member_trend: {
    unit_label: 'USD',
    rank_basis: 'range_total_tokens',
    unavailable: false,
    unavailable_reason: null,
    series: [{
      user_id: 101,
      display_name: 'Alice',
      rank: 1,
      unavailable: false,
      unavailable_reason: null,
      points: [
        { date: '2026-06-27', actual_cost: 0.75, total_tokens: 5000 },
        { date: '2026-06-28', actual_cost: 1.25, total_tokens: 7000 },
      ],
    }],
  },
  department_trend: {
    unit_label: 'USD',
    unavailable: false,
    unavailable_reason: null,
    comparison_total_count: 2,
    comparison_truncated: false,
    series: [
      {
        series_type: 'team_total', display_name: 'Team total', rank: 0,
        unavailable: false, unavailable_reason: null,
        points: [
          { date: '2026-06-27', actual_cost: 3.75, total_tokens: 5900 },
          { date: '2026-06-28', actual_cost: 4.25, total_tokens: 7000 },
        ],
      },
      {
        series_type: 'department', department_external_id: 'department-alpha-team-one', display_name: 'Team One', rank: 1,
        unavailable: false, unavailable_reason: null,
        points: [
          { date: '2026-06-27', actual_cost: 3.0, total_tokens: 900 },
          { date: '2026-06-28', actual_cost: 3.5, total_tokens: 1200 },
        ],
      },
      {
        series_type: 'department', department_external_id: 'department-alpha-team-two', display_name: 'Team Two', rank: 2,
        unavailable: false, unavailable_reason: null,
        points: [
          { date: '2026-06-27', actual_cost: 0.75, total_tokens: 5000 },
          { date: '2026-06-28', actual_cost: 0.75, total_tokens: 5800 },
        ],
      },
    ],
  },
}

function richTrendFixture() {
  const fixture: TeamUsageTrendResponse = structuredClone(trendFixture)
  fixture.top_member_trend.series[0].points.push({ date: '2026-06-29', actual_cost: 1.5, total_tokens: 8000 })
  fixture.department_trend.series[0].points.push({ date: '2026-06-29', actual_cost: 5, total_tokens: 8000 })
  fixture.department_trend.series[1].points.push({ date: '2026-06-29', actual_cost: 4, total_tokens: 1500 })
  fixture.department_trend.series[2].points.push({ date: '2026-06-29', actual_cost: 1, total_tokens: 6500 })
  return fixture
}

const membersFixture: TeamUsageMembersResponse = {
  as_of: '2026-07-16T08:00:00Z',
  fresh_until: '2026-07-16T08:00:54Z',
  stale_until: '2026-07-16T08:04:30Z',
  cache_status: 'fresh',
  source_status: 'ok',
  scope_version: 'scope-version-1',
  request_id: 'request-members-1',
  window: windowFixture,
  items: memberRowsFixture,
  total_count: memberRowsFixture.length,
}

function pagedMember(rank: number, prefix = 'Split Member'): TeamOverviewMember {
  return {
    rank,
    user_id: 1000 + rank,
    display_name: `${prefix} ${rank}`,
    email: `member-${rank}@example.com`,
    department_external_id: 'department-alpha',
    department_external_ids: ['department-alpha'],
    department_display_path: 'Department Alpha',
    relay_user_id: 2000 + rank,
    range_actual_cost: rank,
    today_actual_cost: 0,
    total_actual_cost: rank,
    total_tokens: 10_000 - rank,
    subscription_count: 1,
    selectable: true,
  }
}

function membersPage(startRank: number, count: number, totalCount: number, nextCursor?: string): TeamUsageMembersResponse {
  return {
    ...membersFixture,
    request_id: `request-members-${startRank}`,
    items: Array.from({ length: count }, (_, index) => pagedMember(startRank + index)),
    total_count: totalCount,
    next_cursor: nextCursor,
  }
}

function organizationDepartment(
  id: string,
  name: string,
  options: Partial<TeamUsageOrganizationDepartment> = {},
): TeamUsageOrganizationDepartment {
  return {
    department_external_id: id,
    parent_external_id: null,
    name,
    display_path: name,
    depth: 0,
    child_count: 0,
    has_children: false,
    direct_member_count: 0,
    aggregate_member_count: 0,
    connected_member_count: 0,
    range_actual_cost: 0,
    range_total_tokens: 0,
    ...options,
  }
}

function organizationPage(
  parent: string | null,
  departments: TeamUsageOrganizationDepartment[],
  members: TeamOverviewMember[] = [],
  cursors: { departments?: string; members?: string } = {},
): TeamUsageOrganizationResponse {
  return {
    ...membersFixture,
    request_id: `request-organization-${parent ?? 'root'}`,
    parent_department_external_id: parent,
    departments,
    members,
    next_department_cursor: cursors.departments,
    next_member_cursor: cursors.members,
  }
}

const rootOrganizationDepartment = organizationDepartment('department-alpha', 'Department Alpha', {
  child_count: 2,
  has_children: true,
  direct_member_count: 1,
  aggregate_member_count: 3,
  connected_member_count: 2,
  range_actual_cost: 28,
  range_total_tokens: 12900,
})

function defaultOrganizationResponse(params?: TeamUsageOrganizationParams) {
  const parent = params?.parent_department_external_id
  if (parent === 'department-alpha') {
    return organizationPage('department-alpha', [
      organizationDepartment('department-alpha-team-one', 'Team One', {
        parent_external_id: 'department-alpha', depth: 1, direct_member_count: 2, aggregate_member_count: 2,
      }),
      organizationDepartment('department-alpha-team-two', 'Team Two', {
        parent_external_id: 'department-alpha', depth: 1,
      }),
    ], [membersFixture.items[0]])
  }
  if (parent === 'department-alpha-team-one') {
    return organizationPage(parent, [], membersFixture.items.slice(1))
  }
  return organizationPage(null, [rootOrganizationDepartment])
}

function createTestRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: { template: '<div>Dashboard</div>' } },
      { path: '/usage', name: 'Usage', component: { template: '<div>Usage</div>' } },
      { path: '/usage/members/:user_id', name: 'UsageMember', component: { template: '<div>Member Usage</div>' } },
      { path: '/usage/team', name: 'UsageTeam', component: TeamOverviewView },
      { path: '/user', component: { template: '<div>User</div>' } },
      { path: '/events', component: { template: '<div>Events</div>' } },
      { path: '/repos', component: { template: '<div>Repos</div>' } },
    ],
  })
}

describe('TeamOverviewView', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    setLocale('en-US')
    vi.clearAllMocks()
    mockGetTeamUsageSummary.mockResolvedValue({ data: { data: summaryFixture } } as any)
    mockGetTeamUsageTrend.mockResolvedValue({ data: { data: trendFixture } } as any)
    mockGetTeamUsageMembers.mockResolvedValue({ data: { data: membersFixture } } as any)
    mockGetTeamUsageOrganization.mockImplementation(async (params?: TeamUsageOrganizationParams) => ({ data: { data: defaultOrganizationResponse(params) } } as any))
  })

  it('explains missing credits instead of rendering a placeholder', async () => {
    mockGetTeamUsageCredits.mockResolvedValueOnce({
      data: {
        data: {
          available: true,
          configured: true,
          status: 'ok',
          as_of: '2026-11-27T03:00:00Z',
          credits: 0,
          credits_saved: 0,
          requests: 0,
          input_tokens: 0,
          output_tokens: 0,
          key_count: 0,
          by_model: [],
          by_day: [],
          users: [
            {
              user_id: 101,
              relay_user_id: 1,
              key_found: false,
              credits: 0,
              credits_saved: 0,
              requests: 0,
              input_tokens: 0,
              output_tokens: 0,
              by_model: [],
              by_day: [],
              partial: true,
              error: 'timeout',
            },
          ],
          departments: [],
          requested_users: 1,
          counted_users: 0,
          partial: true,
        },
      },
    } as any)
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    expect(wrapper.text()).toContain('<timeout>')
  })

  it('marks a truncated member credit value as a lower bound', async () => {
    mockGetTeamUsageCredits.mockResolvedValueOnce({
      data: {
        data: {
          available: true,
          configured: true,
          status: 'ok',
          as_of: '2026-11-27T03:00:00Z',
          credits: 42,
          credits_saved: 0,
          requests: 10,
          input_tokens: 0,
          output_tokens: 0,
          key_count: 1,
          by_model: [],
          by_day: [],
          users: [
            {
              user_id: 101,
              relay_user_id: 1,
              key_found: true,
              credits: 42,
              credits_saved: 0,
              requests: 10,
              input_tokens: 0,
              output_tokens: 0,
              by_model: [],
              by_day: [],
              partial: true,
            },
          ],
          departments: [],
          requested_users: 1,
          counted_users: 1,
          partial: true,
        },
      },
    } as any)
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    expect(wrapper.text()).toContain('≥42.00')
  })

  it('labels an incomplete credits total as a lower bound', async () => {
    mockGetTeamUsageCredits.mockResolvedValueOnce({
      data: {
        data: {
          available: true,
          configured: true,
          status: 'ok',
          as_of: '2026-11-27T03:00:00Z',
          credits: 0.51,
          credits_saved: 0,
          requests: 1,
          input_tokens: 0,
          output_tokens: 0,
          key_count: 1,
          by_model: [],
          by_day: [],
          users: [],
          departments: [],
          requested_users: 10,
          counted_users: 8,
          partial: true,
        },
      },
    } as any)
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    const note = wrapper.get('[data-testid="team-credits-coverage"]')
    expect(note.text()).toContain('8/10')
  })

  it.each(['credits', 'tokens'])('never mixes ranges while the new %s are pending', async (slow) => {
    localStorage.setItem('ae.usage.window', '30d')
    const creditsData = (credits: number) => ({
      available: true, key_count: 1, credits,
      users: [{ user_id: 101, key_found: true, credits, by_day: [] }],
    })
    mockGetTeamUsageCredits.mockResolvedValueOnce({ data: { data: creditsData(42) } } as any)
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()
    const wrapper = mount(TeamOverviewView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()
    const summary = '[data-testid="team-overview-summary"]'
    const member = '[data-testid="team-overview-member-user-101"]'
    expect(wrapper.get(summary).text()).toContain('12.9K/42.00')
    expect(wrapper.get(member).text()).toContain('12K/42.00')

    let release!: () => void
    const pending = new Promise<void>((resolve) => { release = resolve })
    async function respond(source: 'credits' | 'tokens', data: unknown) {
      if (slow === source) await pending
      return { data: { data } } as any
    }
    mockGetTeamUsageCredits.mockReturnValueOnce(respond('credits', creditsData(7)))
    mockGetTeamUsageSummary.mockReturnValueOnce(respond('tokens', {
      ...summaryFixture, summary: { ...summaryFixture.summary, range_total_tokens: 3200 },
    }))
    mockGetTeamUsageMembers.mockReturnValueOnce(respond('tokens', {
      ...membersFixture, items: [{ ...membersFixture.items[0], total_tokens: 3000 }],
    }))
    mockGetTeamUsageTrend.mockReturnValueOnce(respond('tokens', trendFixture))

    await selectElementRadio(wrapper, '[data-test="range-7d"]')
    await flushPromises()
    if (slow === 'credits') {
      expect(wrapper.get(summary).text()).toContain('3.2K/--')
      expect(wrapper.get(member).text()).not.toContain('42.00')
    } else {
      expect(wrapper.find(summary).exists()).toBe(false)
      expect(wrapper.find(member).exists()).toBe(false)
      expect(wrapper.find('[data-testid="team-overview-trend"]').exists()).toBe(false)
    }
    release()
    await flushPromises()
    expect(wrapper.get(summary).text()).toContain('3.2K/7.00')
    expect(wrapper.get(member).text()).toContain('3K/7.00')
  })

  it('keeps the page interactive while credits are still loading', async () => {
    let resolveCredits: (value: any) => void = () => {}
    mockGetTeamUsageCredits.mockReturnValueOnce(new Promise((resolve) => { resolveCredits = resolve }) as any)
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    // A pending kiro2cc credit read must not dim the page or block the other sections.
    expect(wrapper.get('[data-testid="team-overview-content"]').attributes('aria-busy')).toBe('false')
    expect(wrapper.get('[data-testid="team-overview-content"]').classes()).toContain('opacity-100')
    expect(wrapper.get('[data-test="range-today"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.find('[data-testid="team-overview-refreshing"]').exists()).toBe(false)

    resolveCredits({ data: { data: null } })
    await flushPromises()
  })

  it('keeps all authorized usage-center destinations visible', async () => {
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()

    expect(wrapper.find('[data-testid="usage-center-tabs"]').exists()).toBe(false)
  })

  it('loads a shallow organization root from the split organization endpoint', async () => {
    const roots = Array.from({ length: 25 }, (_, index) => organizationDepartment(`department-root-${index + 1}`, `Root ${index + 1}`))
    const moreRoots = Array.from({ length: 10 }, (_, index) => organizationDepartment(`department-root-${index + 26}`, `Root ${index + 26}`))
    mockGetTeamUsageOrganization
      .mockResolvedValueOnce({ data: { data: organizationPage(null, roots, [], { departments: 'root-page-2' }) } } as any)
      .mockResolvedValueOnce({ data: { data: organizationPage(null, moreRoots) } } as any)
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()
    await selectElementRadio(wrapper, '[data-testid="team-overview-organization-view"]')

    expect(wrapper.findAll('[data-testid^="team-overview-department-department-root-"]')).toHaveLength(25)
    expect(mockGetTeamUsageOrganization).toHaveBeenCalledTimes(1)
    expect(mockGetTeamUsageOrganization.mock.calls[0][0]).toEqual(expect.objectContaining({ department_limit: 25, member_limit: 50 }))

    await wrapper.get('[data-testid="team-overview-departments-more-root"]').trigger('click')
    await flushPromises()
    expect(mockGetTeamUsageOrganization.mock.calls[1][0]).toEqual(expect.objectContaining({ department_cursor: 'root-page-2', member_cursor: undefined }))
    expect(wrapper.findAll('[data-testid^="team-overview-department-department-root-"]')).toHaveLength(35)
  })

  it('keeps root departments visible and retries a failed incremental page in place', async () => {
    const product = organizationDepartment('department-product', 'Product')
    mockGetTeamUsageOrganization
      .mockResolvedValueOnce({ data: { data: organizationPage(null, [rootOrganizationDepartment], [], { departments: 'root-page-2' }) } } as any)
      .mockRejectedValueOnce(new Error('synthetic root page failure'))
      .mockResolvedValueOnce({ data: { data: organizationPage(null, [product]) } } as any)
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()
    await selectElementRadio(wrapper, '[data-testid="team-overview-organization-view"]')
    await wrapper.get('[data-testid="team-overview-departments-more-root"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="team-overview-department-department-alpha"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="team-overview-organization-error-root"]').text()).toContain('Team usage is temporarily unavailable.')
    await wrapper.get('[data-testid="team-overview-organization-retry-root"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="team-overview-department-department-alpha"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="team-overview-department-department-product"]').exists()).toBe(true)
    expect(mockGetTeamUsageOrganization).toHaveBeenNthCalledWith(3, expect.objectContaining({ department_cursor: 'root-page-2' }), expect.any(Function), expect.any(AbortSignal))
  })

  it('loads only the expanded branch and reuses it after collapse', async () => {
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()
    const wrapper = mount(TeamOverviewView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()
    await selectElementRadio(wrapper, '[data-testid="team-overview-organization-view"]')

    expect(wrapper.find('[data-testid="team-overview-department-department-alpha-team-one"]').exists()).toBe(false)
    await wrapper.get('[data-testid="team-overview-department-toggle-department-alpha"]').trigger('click')
    await flushPromises()

    expect(mockGetTeamUsageOrganization).toHaveBeenCalledTimes(2)
    expect(mockGetTeamUsageOrganization.mock.calls[1][0]).toEqual(expect.objectContaining({ parent_department_external_id: 'department-alpha' }))
    expect(wrapper.find('[data-testid="team-overview-department-department-alpha-team-one"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="team-overview-member-user-101"]').exists()).toBe(true)

    await wrapper.get('[data-testid="team-overview-department-toggle-department-alpha"]').trigger('click')
    await wrapper.get('[data-testid="team-overview-department-toggle-department-alpha"]').trigger('click')
    await flushPromises()
    expect(mockGetTeamUsageOrganization).toHaveBeenCalledTimes(2)
  })

  it('opens selectable direct members from a lazy branch', async () => {
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()
    const wrapper = mount(TeamOverviewView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()
    await selectElementRadio(wrapper, '[data-testid="team-overview-organization-view"]')
    await wrapper.get('[data-testid="team-overview-department-toggle-department-alpha"]').trigger('click')
    await flushPromises()

    await wrapper.get('[data-testid="team-overview-member-user-101"] button').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.name).toBe('UsageMember')
    expect(router.currentRoute.value.params.user_id).toBe('101')
  })

  it('pages one branch collection at a time', async () => {
    mockGetTeamUsageOrganization
      .mockResolvedValueOnce({ data: { data: organizationPage(null, [rootOrganizationDepartment]) } } as any)
      .mockResolvedValueOnce({ data: { data: organizationPage('department-alpha', [organizationDepartment('department-child-1', 'Child 1')], [pagedMember(1)], { departments: 'departments-page-2', members: 'members-page-2' }) } } as any)
      .mockResolvedValueOnce({ data: { data: organizationPage('department-alpha', [organizationDepartment('department-child-2', 'Child 2')], [pagedMember(1)]) } } as any)
      .mockResolvedValueOnce({ data: { data: organizationPage('department-alpha', [organizationDepartment('department-child-1', 'Child 1')], [pagedMember(2)]) } } as any)
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()
    const wrapper = mount(TeamOverviewView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()
    await selectElementRadio(wrapper, '[data-testid="team-overview-organization-view"]')
    await wrapper.get('[data-testid="team-overview-department-toggle-department-alpha"]').trigger('click')
    await flushPromises()

    await wrapper.get('[data-testid="team-overview-departments-more-department-alpha"]').trigger('click')
    await flushPromises()
    expect(mockGetTeamUsageOrganization.mock.calls[2][0]).toEqual(expect.objectContaining({ department_cursor: 'departments-page-2', member_cursor: undefined }))
    expect(wrapper.find('[data-testid="team-overview-department-department-child-1"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="team-overview-department-department-child-2"]').exists()).toBe(true)

    await wrapper.get('[data-testid="team-overview-members-more-department-alpha"]').trigger('click')
    await flushPromises()
    expect(mockGetTeamUsageOrganization.mock.calls[3][0]).toEqual(expect.objectContaining({ member_cursor: 'members-page-2', department_cursor: undefined }))
    expect(wrapper.find('[data-testid="team-overview-member-user-1001"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="team-overview-member-user-1002"]').exists()).toBe(true)
  })

  it('restarts only one organization branch after snapshot expiry', async () => {
    mockGetTeamUsageOrganization
      .mockResolvedValueOnce({ data: { data: organizationPage(null, [rootOrganizationDepartment]) } } as any)
      .mockResolvedValueOnce({ data: { data: organizationPage('department-alpha', [], [pagedMember(1)], { members: 'members-page-2' }) } } as any)
      .mockRejectedValueOnce({ response: { status: 409, data: { message: 'snapshot_expired' } } })
      .mockResolvedValueOnce({ data: { data: organizationPage('department-alpha', [], [pagedMember(1)], { members: 'members-page-2' }) } } as any)
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()
    const wrapper = mount(TeamOverviewView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()
    await selectElementRadio(wrapper, '[data-testid="team-overview-organization-view"]')
    await wrapper.get('[data-testid="team-overview-department-toggle-department-alpha"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="team-overview-members-more-department-alpha"]').trigger('click')
    await flushPromises()

    expect(mockGetTeamUsageOrganization).toHaveBeenCalledTimes(4)
    expect(mockGetTeamUsageOrganization.mock.calls[3][0]).toEqual(expect.objectContaining({ parent_department_external_id: 'department-alpha', member_cursor: undefined, department_cursor: undefined }))
    expect(mockGetTeamUsageSummary).toHaveBeenCalledTimes(1)
    expect(mockGetTeamUsageTrend).toHaveBeenCalledTimes(1)
    expect(mockGetTeamUsageMembers).toHaveBeenCalledTimes(1)
  })

  it('invalidates recovered branch descendants while preserving sibling branches', async () => {
    const childBeforeRefresh = organizationDepartment('department-alpha-child', 'Alpha Child', {
      parent_external_id: 'department-alpha',
      depth: 1,
      direct_member_count: 1,
      aggregate_member_count: 1,
    })
    const childAfterRefresh = organizationDepartment('department-alpha-child', 'Alpha Child Updated', {
      parent_external_id: 'department-alpha',
      depth: 1,
      direct_member_count: 1,
      aggregate_member_count: 1,
    })
    const sibling = organizationDepartment('department-beta', 'Department Beta', {
      direct_member_count: 1,
      aggregate_member_count: 1,
    })
    mockGetTeamUsageOrganization
      .mockResolvedValueOnce({ data: { data: organizationPage(null, [rootOrganizationDepartment, sibling]) } } as any)
      .mockResolvedValueOnce({ data: { data: organizationPage('department-alpha', [childBeforeRefresh], [], { members: 'alpha-members-page-2' }) } } as any)
      .mockResolvedValueOnce({ data: { data: organizationPage('department-alpha-child', [], [pagedMember(11, 'Stale Child Member')]) } } as any)
      .mockResolvedValueOnce({ data: { data: organizationPage('department-beta', [], [pagedMember(12, 'Sibling Member')]) } } as any)
      .mockRejectedValueOnce({ response: { status: 409, data: { message: 'snapshot_expired' } } })
      .mockResolvedValueOnce({ data: { data: organizationPage('department-alpha', [childAfterRefresh]) } } as any)
      .mockResolvedValueOnce({ data: { data: organizationPage('department-alpha-child', [], [pagedMember(13, 'Fresh Child Member')]) } } as any)
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()
    const wrapper = mount(TeamOverviewView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()
    await selectElementRadio(wrapper, '[data-testid="team-overview-organization-view"]')

    await wrapper.get('[data-testid="team-overview-department-toggle-department-alpha"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="team-overview-department-toggle-department-alpha-child"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="team-overview-department-toggle-department-beta"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="team-overview-member-user-1011"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="team-overview-member-user-1012"]').exists()).toBe(true)

    await wrapper.get('[data-testid="team-overview-members-more-department-alpha"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-testid="team-overview-department-department-alpha-child"]').text()).toContain('Alpha Child Updated')
    expect(wrapper.get('[data-testid="team-overview-department-department-alpha-child"]').attributes('aria-expanded')).toBe('false')
    expect(wrapper.find('[data-testid="team-overview-member-user-1011"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="team-overview-member-user-1012"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="team-overview-department-department-beta"]').attributes('aria-expanded')).toBe('true')

    await wrapper.get('[data-testid="team-overview-department-toggle-department-alpha-child"]').trigger('click')
    await flushPromises()

    expect(mockGetTeamUsageOrganization).toHaveBeenCalledTimes(7)
    expect(mockGetTeamUsageOrganization.mock.calls[6][0]).toEqual(expect.objectContaining({
      parent_department_external_id: 'department-alpha-child',
      department_cursor: undefined,
      member_cursor: undefined,
    }))
    expect(wrapper.find('[data-testid="team-overview-member-user-1013"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="team-overview-member-user-1012"]').exists()).toBe(true)
  })

  it('ignores an invalidated descendant request that resolves after the branch reloads', async () => {
    const child = organizationDepartment('department-alpha-child', 'Alpha Child', {
      parent_external_id: 'department-alpha',
      depth: 1,
      direct_member_count: 1,
      aggregate_member_count: 1,
    })
    let resolveStaleChild!: (value: unknown) => void
    const staleChildRequest = new Promise((resolve) => {
      resolveStaleChild = resolve
    })
    mockGetTeamUsageOrganization
      .mockResolvedValueOnce({ data: { data: organizationPage(null, [rootOrganizationDepartment]) } } as any)
      .mockResolvedValueOnce({ data: { data: organizationPage('department-alpha', [child], [], { members: 'alpha-members-page-2' }) } } as any)
      .mockReturnValueOnce(staleChildRequest as any)
      .mockRejectedValueOnce({ response: { status: 409, data: { message: 'snapshot_expired' } } })
      .mockResolvedValueOnce({ data: { data: organizationPage('department-alpha', [child]) } } as any)
      .mockResolvedValueOnce({ data: { data: organizationPage('department-alpha-child', [], [pagedMember(14, 'Fresh Child Member')]) } } as any)
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()
    const wrapper = mount(TeamOverviewView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()
    await selectElementRadio(wrapper, '[data-testid="team-overview-organization-view"]')

    await wrapper.get('[data-testid="team-overview-department-toggle-department-alpha"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="team-overview-department-toggle-department-alpha-child"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="team-overview-members-more-department-alpha"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="team-overview-department-toggle-department-alpha-child"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="team-overview-member-user-1014"]').exists()).toBe(true)

    resolveStaleChild({ data: { data: organizationPage('department-alpha-child', [], [pagedMember(15, 'Stale Child Member')]) } })
    await flushPromises()

    expect(wrapper.find('[data-testid="team-overview-member-user-1014"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="team-overview-member-user-1015"]').exists()).toBe(false)
  })

  it('keeps sibling branches visible when one expansion fails', async () => {
    const beta = organizationDepartment('department-beta', 'Department Beta', { has_children: true, child_count: 1 })
    const betaChild = organizationDepartment('department-beta-child', 'Beta Child', { parent_external_id: 'department-beta', depth: 1 })
    mockGetTeamUsageOrganization
      .mockResolvedValueOnce({ data: { data: organizationPage(null, [rootOrganizationDepartment, beta]) } } as any)
      .mockResolvedValueOnce({ data: { data: defaultOrganizationResponse({ parent_department_external_id: 'department-alpha' }) } } as any)
      .mockRejectedValueOnce(new Error('synthetic beta branch failure'))
      .mockResolvedValueOnce({ data: { data: organizationPage('department-beta', [betaChild]) } } as any)
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()
    const wrapper = mount(TeamOverviewView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()
    await selectElementRadio(wrapper, '[data-testid="team-overview-organization-view"]')
    await wrapper.get('[data-testid="team-overview-department-toggle-department-alpha"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="team-overview-department-toggle-department-beta"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="team-overview-department-department-alpha-team-one"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="team-overview-organization-error-department-beta"]').exists()).toBe(true)
    await wrapper.get('[data-testid="team-overview-organization-retry-department-beta"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="team-overview-department-department-beta-child"]').exists()).toBe(true)
  })

  it('keeps the root range for branch expansion across midnight and resets it on range change', async () => {
    vi.useFakeTimers()
    try {
      vi.setSystemTime(new Date(2026, 6, 16, 23, 59, 59))
      const router = createTestRouter()
      await router.push('/usage/team')
      await router.isReady()
      const wrapper = mount(TeamOverviewView, { global: { plugins: [createPinia(), router] } })
      await flushPromises()
      const rootParams = mockGetTeamUsageOrganization.mock.calls[0]?.[0]
      if (rootParams == null) throw new Error('organization root request was not issued')

      vi.setSystemTime(new Date(2026, 6, 17, 0, 0, 1))
      await selectElementRadio(wrapper, '[data-testid="team-overview-organization-view"]')
      await wrapper.get('[data-testid="team-overview-department-toggle-department-alpha"]').trigger('click')
      await flushPromises()
      expect(mockGetTeamUsageOrganization.mock.calls[1][0]).toEqual(expect.objectContaining({
        start_date: rootParams.start_date,
        end_date: rootParams.end_date,
        parent_department_external_id: 'department-alpha',
      }))

      await selectElementRadio(wrapper, '[data-test="range-7d"]')
      await flushPromises()
      const resetCall = mockGetTeamUsageOrganization.mock.calls[2][0]
      if (resetCall == null) throw new Error('organization range reset request was not issued')
      expect(resetCall.parent_department_external_id).toBeUndefined()
      expect(resetCall.end_date).not.toBe(rootParams.end_date)
      expect(wrapper.find('[data-testid="team-overview-department-department-alpha-team-one"]').exists()).toBe(false)
      expect(wrapper.get('[data-testid="team-overview-department-toggle-department-alpha"]').attributes('aria-label')).toBe('Expand department')
    } finally {
      vi.useRealTimers()
    }
  })

  it('renders only the 50 split ranking rows from a 500-member result', async () => {
    mockGetTeamUsageMembers.mockResolvedValue({ data: { data: membersPage(1, 50, 500, 'cursor-page-2') } } as any)
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    const rows = wrapper.findAll('[data-testid^="team-overview-member-user-"]')
    expect(rows).toHaveLength(50)
    expect(wrapper.get('[data-testid="team-overview-ranking-table"]').text()).toContain('Split Member 1')
    expect(wrapper.get('[data-testid="team-overview-member-pagination"]').text()).toContain('1-50')
    expect(wrapper.get('[data-testid="team-overview-member-pagination"]').text()).toContain('500')
    expect(wrapper.getComponent(CursorPager).props('rangeLabel')).toBe('Showing 1-50 of 500')
  })

  it('keeps summary, trend, and organization available while members are delayed', async () => {
    mockGetTeamUsageMembers.mockImplementation(() => new Promise(() => {}) as any)
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="team-overview-summary"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="team-member-trend-chart"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="team-overview-members-loading"]').exists()).toBe(true)
    await selectElementRadio(wrapper, '[data-testid="team-overview-organization-view"]')
    expect(wrapper.find('[data-testid="team-overview-department-department-alpha"]').exists()).toBe(true)
  })

  it('refreshes the current ranking page without blanking it on transient errors and retries only that page', async () => {
    let reject!: (error: unknown) => void
    const slow = new Promise<never>((_, fail) => { reject = fail })
    mockGetTeamUsageMembers
      .mockResolvedValueOnce({ data: { data: membersPage(1, 50, 100, 'cursor-page-2') } } as any)
      .mockResolvedValueOnce({ data: { data: membersPage(51, 50, 100) } } as any)
      .mockReturnValueOnce(slow)
      .mockResolvedValueOnce({ data: { data: membersPage(51, 50, 100) } } as any)
    const router = createTestRouter()
    await router.push('/usage/team')
    const wrapper = mount(TeamOverviewView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()
    await wrapper.get('[data-testid="team-overview-members-next"]').trigger('click')
    await flushPromises()
    const refresh = wrapper.get('[data-testid="team-refresh-all"]')
    expect(refresh.text()).toBe('Refresh team usage')
    await refresh.trigger('click')
    await flushPromises()
    expect(refresh.attributes('disabled')).toBeDefined()
    expect(mockGetTeamUsageMembers.mock.calls[2][0]).toEqual(mockGetTeamUsageMembers.mock.calls[1][0])
    expect(wrapper.get('[data-testid="team-overview-ranking-table"]').text()).toContain('Split Member 51')
    reject(new Error('timeout'))
    await flushPromises()
    const status = wrapper.get('[data-testid="team-members-status"]')
    expect(status.text()).toContain('Previous data')
    expect(wrapper.get('[data-testid="team-overview-ranking-table"]').text()).toContain('Split Member 51')
    await status.get('button').trigger('click')
    await flushPromises()
    expect(status.text()).not.toContain('Previous data')
    expect(mockGetTeamUsageMembers.mock.calls[3][0]).toEqual(mockGetTeamUsageMembers.mock.calls[1][0])
    expect(mockGetTeamUsageSummary).toHaveBeenCalledTimes(2)
    expect(mockGetTeamUsageTrend).toHaveBeenCalledTimes(2)
    expect(mockGetTeamUsageOrganization).toHaveBeenCalledTimes(2)
    expect(mockGetTeamUsageCredits).toHaveBeenCalledTimes(2)
  })

  it('releases all five reads when the requested dates change or the representative leaves', async () => {
    const reads = [mockGetTeamUsageSummary, mockGetTeamUsageCredits, mockGetTeamUsageTrend,
      mockGetTeamUsageMembers, mockGetTeamUsageOrganization]
    for (const read of reads) {
      for (let i = 0; i < 3; i++) read.mockImplementationOnce(() => new Promise<never>(() => {}))
    }
    const router = createTestRouter()
    await router.push('/usage/team')
    const wrapper = mount(TeamOverviewView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()
    for (const preset of ['7d', 'today']) {
      const previous = reads.map(read => read.mock.lastCall![2])
      await wrapper.get('[data-test="range-' + preset + '"]').trigger('click')
      await flushPromises()
      for (const signal of previous) expect(signal?.aborted).toBe(true)
      for (const read of reads) expect(read.mock.lastCall![2]?.aborted).toBe(false)
    }
    wrapper.unmount()
    for (const read of reads) {
      expect(read).toHaveBeenCalledTimes(3)
      expect(read.mock.lastCall![2]?.aborted).toBe(true)
    }
  })

  it('dates each snapshot independently and recovers summary and organization separately', async () => {
    mockGetTeamUsageTrend.mockResolvedValueOnce({ data: { data: { ...trendFixture, cache_status: 'stale' } } } as any)
    mockGetTeamUsageSummary.mockRejectedValueOnce(new Error('summary'))
    mockGetTeamUsageOrganization.mockRejectedValueOnce(new Error('organization'))
    const router = createTestRouter()
    await router.push('/usage/team')
    const wrapper = mount(TeamOverviewView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()
    const trend = wrapper.get('[data-testid="team-trend-status"]')
    expect(trend.get('time').attributes('datetime')).toBe(trendFixture.as_of)
    expect(trend.text()).toContain('Snapshot')
    await wrapper.get('[data-testid="team-summary-status"] button').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="team-summary-status"] time').attributes('datetime')).toBe(summaryFixture.as_of)
    expect(mockGetTeamUsageOrganization).toHaveBeenCalledTimes(1)
    await wrapper.get('[data-testid="team-retry-organization"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="team-retry-organization"]').exists()).toBe(false)
    expect(mockGetTeamUsageSummary).toHaveBeenCalledTimes(2)
    expect(mockGetTeamUsageOrganization).toHaveBeenCalledTimes(2)
    expect(mockGetTeamUsageMembers).toHaveBeenCalledTimes(1)
    expect(mockGetTeamUsageTrend).toHaveBeenCalledTimes(1)
    expect(trend.text()).toContain('Snapshot')
    await trend.get('button').trigger('click')
    await flushPromises()
    expect(trend.text()).not.toContain('Snapshot')
    expect(mockGetTeamUsageTrend).toHaveBeenCalledTimes(2)
  })

  it('retains summary, trend and first-page rows when a same-window refresh fails', async () => {
    const router = createTestRouter()
    await router.push('/usage/team')
    const wrapper = mount(TeamOverviewView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()
    mockGetTeamUsageTrend.mockRejectedValueOnce(new Error('timeout'))
    mockGetTeamUsageSummary.mockRejectedValueOnce(new Error('timeout'))
    mockGetTeamUsageMembers.mockRejectedValueOnce(new Error('timeout'))
    await wrapper.get('[data-testid="team-refresh-all"]').trigger('click')
    await flushPromises()
    for (const key of ['summary', 'trend', 'members']) {
      expect(wrapper.get(`[data-testid="team-${key}-status"]`).text()).toContain('Previous data')
    }
    expect(wrapper.find('[data-testid="team-overview-summary"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="team-overview-trend"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="team-overview-ranking-table"]').exists()).toBe(true)
  })

  it('reports simultaneous summary, trend and member failures once and retries only failed reads', async () => {
    localStorage.setItem('ae.usage.window', 'today')
    const failure = { response: { status: 503 } }
    mockGetTeamUsageSummary.mockRejectedValueOnce(failure)
    mockGetTeamUsageTrend.mockRejectedValueOnce(failure)
    mockGetTeamUsageMembers.mockRejectedValueOnce(failure)
    mockGetTeamUsageCredits.mockResolvedValueOnce({ data: { data: {
      available: true, credits: 42, key_count: 1, requested_users: 2, counted_users: 1,
    } } } as any)
    const router = createTestRouter()
    await router.push('/usage/team')
    const wrapper = mount(TeamOverviewView, { global: {
      plugins: [createPinia(), router],
      stubs: { TeamAccountSection: { template: '<section data-test="account-console">Account Alpha</section>' } },
    } })
    await flushPromises()

    const accounts = wrapper.get('[data-test="account-console"]').element
    expect(wrapper.text().match(/Team usage is temporarily unavailable\./g)).toHaveLength(1)
    expect(wrapper.text()).toContain('42.00')
    expect(wrapper.get('[data-testid="team-credits-coverage"]').text()).toContain('1/2')
    expect(wrapper.get('[data-testid="team-overview-retry"]').text()).toContain('Retry')
    await wrapper.get('[data-testid="team-overview-retry"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-test="account-console"]').element).toBe(accounts)
    expect(wrapper.text()).toContain('12.9K/42.00')
    expect(wrapper.text()).toContain('Alice')
    expect(wrapper.find('[data-testid="team-overview-retry"]').exists()).toBe(false)
    for (const read of [mockGetTeamUsageSummary, mockGetTeamUsageTrend, mockGetTeamUsageMembers]) {
      expect(read).toHaveBeenCalledTimes(2)
      expect(read.mock.calls[1][0]).toEqual(read.mock.calls[0][0])
      expect(read.mock.calls[1][0]?.granularity).toBe('hour')
    }
    expect(mockGetTeamUsageOrganization).toHaveBeenCalledTimes(1)
    expect(mockGetTeamUsageCredits).toHaveBeenCalledTimes(1)
  })

  it('keeps successful panels and retries only a failed trend', async () => {
    mockGetTeamUsageTrend.mockRejectedValueOnce({ code: 'ECONNABORTED' })
    const router = createTestRouter()
    await router.push('/usage/team')
    const wrapper = mount(TeamOverviewView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()
    expect(wrapper.get('[data-testid="team-overview-error"]').text()).toContain('Usage trends are temporarily unavailable.')
    expect(wrapper.text()).not.toContain('Team usage is temporarily unavailable.')
    const summary = wrapper.get('[data-testid="team-overview-summary"]').element
    await wrapper.get('[data-testid="team-overview-retry"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="team-overview-summary"]').element).toBe(summary)
    expect(wrapper.find('[data-testid="team-member-trend-chart"]').exists()).toBe(true)
    expect(mockGetTeamUsageTrend).toHaveBeenCalledTimes(2)
    expect(mockGetTeamUsageSummary).toHaveBeenCalledTimes(1)
    expect(mockGetTeamUsageMembers).toHaveBeenCalledTimes(1)
  })

  it.each(['trend', 'members', 'credits', 'organization'])('discards the roster and late results when %s denies access', async (section) => {
    const denial = { response: { status: 403 } }
    let finish!: (value: any) => void
    mockGetTeamUsageSummary.mockReturnValueOnce(new Promise((resolve) => { finish = resolve }))
    if (section === 'trend') mockGetTeamUsageTrend.mockRejectedValueOnce(denial)
    if (section === 'members') mockGetTeamUsageMembers.mockRejectedValueOnce(denial)
    if (section === 'credits') mockGetTeamUsageCredits.mockRejectedValueOnce(denial)
    if (section === 'organization') mockGetTeamUsageOrganization.mockRejectedValueOnce(denial)
    const router = createTestRouter()
    await router.push('/usage/team')
    const wrapper = mount(TeamOverviewView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()
    finish({ data: { data: summaryFixture } })
    await flushPromises()
    expect(wrapper.text()).toContain('No delegated team scope')
    expect(wrapper.text()).not.toContain('Alice')
    expect(wrapper.find('[data-testid="team-overview-content"]').exists()).toBe(false)
  })

  it('keeps summary, trend, and organization available when members fail', async () => {
    mockGetTeamUsageMembers.mockRejectedValue(new Error('synthetic members failure'))
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="team-overview-summary"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="team-member-trend-chart"]').exists()).toBe(true)
    const membersAlert = wrapper.findAllComponents({ name: 'ElAlert' })
      .find((component) => component.text().includes('Team usage is temporarily unavailable.'))
    expect(membersAlert).toBeDefined()
    expect(membersAlert!.props('type')).toBe('warning')
    await selectElementRadio(wrapper, '[data-testid="team-overview-organization-view"]')
    expect(wrapper.find('[data-testid="team-overview-department-department-alpha"]').exists()).toBe(true)
  })

  it('keeps split member rankings visible when organization root fails', async () => {
    mockGetTeamUsageMembers.mockResolvedValue({ data: { data: membersPage(1, 3, 3) } } as any)
    mockGetTeamUsageOrganization.mockRejectedValue(new Error('synthetic organization failure'))
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    expect(wrapper.get('[data-testid="team-overview-ranking-table"]').text()).toContain('Split Member 1')
    await selectElementRadio(wrapper, '[data-testid="team-overview-organization-view"]')
    expect(wrapper.find('[data-testid="team-overview-organization-error-root"]').exists()).toBe(true)
  })

  it('pages members forward and backward without refetching sibling sections', async () => {
    mockGetTeamUsageMembers
      .mockResolvedValueOnce({ data: { data: membersPage(1, 50, 100, 'cursor-page-2') } } as any)
      .mockResolvedValueOnce({ data: { data: membersPage(51, 50, 100) } } as any)
      .mockResolvedValueOnce({ data: { data: membersPage(1, 50, 100, 'cursor-page-2') } } as any)
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    expect(wrapper.get('[data-testid="team-overview-members-next"]').classes()).toContain('el-button')
    await wrapper.get('[data-testid="team-overview-members-next"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="team-overview-ranking-table"]').text()).toContain('Split Member 51')
    expect(mockGetTeamUsageMembers.mock.calls[1][0]).toEqual(expect.objectContaining({
      cursor: 'cursor-page-2', granularity: 'day', limit: 50,
    }))

    await wrapper.get('[data-testid="team-overview-members-previous"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="team-overview-ranking-table"]').text()).toContain('Split Member 1')
    expect(mockGetTeamUsageMembers.mock.calls[2][0]).toEqual(expect.objectContaining({ cursor: undefined, limit: 50 }))
    expect(mockGetTeamUsageSummary).toHaveBeenCalledTimes(1)
    expect(mockGetTeamUsageTrend).toHaveBeenCalledTimes(1)
    expect(mockGetTeamUsageOrganization).toHaveBeenCalledTimes(1)
  })

  it('keeps the last good page and retries the exact failed cursor', async () => {
    mockGetTeamUsageMembers
      .mockResolvedValueOnce({ data: { data: membersPage(1, 50, 100, 'cursor-page-2') } } as any)
      .mockRejectedValueOnce({ response: { status: 503 } })
      .mockResolvedValueOnce({ data: { data: membersPage(51, 50, 100) } } as any)
    const router = createTestRouter()
    await router.push('/usage/team')
    const wrapper = mount(TeamOverviewView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()
    await wrapper.get('[data-testid="team-overview-members-next"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="team-overview-ranking-table"]').text()).toContain('Split Member 1')
    await wrapper.get('[data-testid="team-overview-retry"]').trigger('click')
    await flushPromises()
    expect(mockGetTeamUsageMembers.mock.calls[2][0]).toEqual(mockGetTeamUsageMembers.mock.calls[1][0])
    expect(wrapper.get('[data-testid="team-overview-ranking-table"]').text()).toContain('Split Member 51')
    expect(mockGetTeamUsageSummary).toHaveBeenCalledTimes(1)
    expect(mockGetTeamUsageTrend).toHaveBeenCalledTimes(1)
  })

  it('keeps the original absolute range when pagination crosses midnight', async () => {
    vi.useFakeTimers()
    try {
      vi.setSystemTime(new Date(2026, 6, 16, 23, 59, 59))
      mockGetTeamUsageMembers
        .mockResolvedValueOnce({ data: { data: membersPage(1, 50, 100, 'cursor-page-2') } } as any)
        .mockResolvedValueOnce({ data: { data: membersPage(51, 50, 100) } } as any)
      const router = createTestRouter()
      await router.push('/usage/team')
      await router.isReady()

      const wrapper = mount(TeamOverviewView, {
        global: { plugins: [createPinia(), router] },
      })
      await flushPromises()
      const firstParams = mockGetTeamUsageMembers.mock.calls[0]?.[0]
      if (firstParams == null) throw new Error('initial member request was not issued')

      vi.setSystemTime(new Date(2026, 6, 17, 0, 0, 1))
      await wrapper.get('[data-testid="team-overview-members-next"]').trigger('click')
      await flushPromises()

      expect(mockGetTeamUsageMembers.mock.calls[1][0]).toEqual(expect.objectContaining({
        cursor: 'cursor-page-2',
        start_date: firstParams.start_date,
        end_date: firstParams.end_date,
      }))
    } finally {
      vi.useRealTimers()
    }
  })

  it('restarts only the member section after snapshot expiry', async () => {
    mockGetTeamUsageMembers
      .mockResolvedValueOnce({ data: { data: membersPage(1, 50, 100, 'cursor-page-2') } } as any)
      .mockRejectedValueOnce({ response: { status: 409, data: { message: 'snapshot_expired' } } })
      .mockResolvedValueOnce({ data: { data: membersPage(1, 50, 100, 'cursor-page-2') } } as any)
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    await wrapper.get('[data-testid="team-overview-members-next"]').trigger('click')
    await flushPromises()

    expect(mockGetTeamUsageMembers).toHaveBeenCalledTimes(3)
    expect(mockGetTeamUsageMembers.mock.calls[2][0]).toEqual(expect.objectContaining({ cursor: undefined, limit: 50 }))
    expect(wrapper.get('[data-testid="team-overview-ranking-table"]').text()).toContain('Split Member 1')
    expect(mockGetTeamUsageSummary).toHaveBeenCalledTimes(1)
    expect(mockGetTeamUsageTrend).toHaveBeenCalledTimes(1)
    expect(mockGetTeamUsageOrganization).toHaveBeenCalledTimes(1)
  })

  it('shows stale freshness only on the member ranking section', async () => {
    mockGetTeamUsageMembers.mockResolvedValue({
      data: { data: { ...membersPage(1, 3, 3), cache_status: 'stale', source_status: 'error' } },
    } as any)
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    expect(wrapper.get('[data-testid="team-members-stale-marker"]').find('.el-alert').exists()).toBe(true)
    expect(wrapper.get('[data-testid="team-members-stale-marker"]').text()).toContain('Showing a recent snapshot')
    expect(wrapper.find('[data-testid="team-summary-stale-marker"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="team-trend-stale-marker"]').exists()).toBe(false)
  })

  it('keeps summary, ranking, and organization root visible while trend is delayed', async () => {
    let resolveTrend!: (value: unknown) => void
    mockGetTeamUsageTrend.mockImplementation(() => new Promise((resolve) => {
      resolveTrend = resolve
    }) as any)
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    expect(mockGetTeamUsageSummary).toHaveBeenCalledWith(expect.objectContaining({ granularity: 'day' }), expect.any(Function), expect.any(AbortSignal))
    expect(mockGetTeamUsageTrend).toHaveBeenCalledWith(expect.objectContaining({ granularity: 'day' }), expect.any(Function), expect.any(AbortSignal))
    expect(mockGetTeamUsageOrganization).toHaveBeenCalledWith(expect.objectContaining({ granularity: 'day' }), expect.any(Function), expect.any(AbortSignal))
    expect(wrapper.text()).toContain('28.00 USD')
    expect(wrapper.text()).toContain('12.9K')
    expect(wrapper.find('[data-testid="team-overview-member-user-101"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="team-overview-trend-loading"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="team-member-trend-chart"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="range-today"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.get('[data-testid="team-overview-content"]').attributes('aria-busy')).toBe('false')
    expect(wrapper.get('[data-testid="team-overview-content"]').classes()).toContain('opacity-100')
    expect(wrapper.find('[data-testid="team-overview-refreshing"]').exists()).toBe(false)

    resolveTrend({ data: { data: trendFixture } })
    await flushPromises()

    expect(wrapper.find('[data-testid="team-overview-trend-loading"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="team-member-trend-chart"]').exists()).toBe(true)
  })

  it('renders available summary values and its local warning while trend is delayed', async () => {
    mockGetTeamUsageSummary.mockResolvedValue({
      data: {
        data: {
          ...summaryFixture,
          summary: {
            ...summaryFixture.summary,
            unavailable: true,
            unavailable_reason: 'range_aggregation_unavailable',
            range_actual_cost: null,
            range_total_tokens: null,
          },
        },
      },
    } as any)
    mockGetTeamUsageTrend.mockImplementation(() => new Promise(() => {}) as any)
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    const summary = wrapper.get('[data-testid="team-overview-summary"]')
    expect(summary.text()).toContain('Team members')
    expect(summary.text()).toContain('3')
    expect(summary.text()).toContain('Connected members')
    expect(summary.text()).toContain('2')
    expect(summary.text()).toContain('Selected range totals are temporarily unavailable.')
    expect(wrapper.find('[data-testid="team-overview-trend-loading"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="team-member-trend-chart"]').exists()).toBe(false)
  })

  it('keeps successful summary and trend visible when organization root fails', async () => {
    mockGetTeamUsageOrganization.mockRejectedValue(new Error('synthetic organization failure'))
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    expect(wrapper.text()).toContain('28.00 USD')
    expect(wrapper.find('[data-testid="team-overview-summary"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="team-member-trend-chart"]').exists()).toBe(true)
    await selectElementRadio(wrapper, '[data-testid="team-overview-organization-view"]')
    expect(wrapper.find('[data-testid="team-overview-organization-error-root"]').exists()).toBe(true)
  })

  it('keeps successful summary and member content visible when trend fails', async () => {
    mockGetTeamUsageTrend.mockRejectedValue(new Error('synthetic trend failure'))
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="team-overview-summary"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="team-overview-member-user-101"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="team-overview-trend-error"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="team-member-trend-chart"]').exists()).toBe(false)
  })

  it('renders an explicit empty trend response without hiding summary or members', async () => {
    mockGetTeamUsageTrend.mockResolvedValue({
      data: {
        data: {
          ...trendFixture,
          top_members: [],
          top_member_trend: { ...trendFixture.top_member_trend, series: [] },
          department_trend: {
            ...trendFixture.department_trend,
            comparison_total_count: 0,
            comparison_truncated: false,
            series: [],
          },
        },
      },
    } as any)
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="team-overview-summary"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="team-overview-member-user-101"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="team-member-trend-chart"]').text()).toContain('-')
    expect(wrapper.find('[data-test="line-chart"]').exists()).toBe(false)
  })

  it('keeps successful split sections visible when summary fails', async () => {
    mockGetTeamUsageSummary.mockRejectedValue(new Error('synthetic summary failure'))
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    expect(wrapper.text()).toContain('Team usage is temporarily unavailable.')
    expect(wrapper.text()).toContain('Alice')
    expect(wrapper.find('[data-testid="team-member-trend-chart"]').exists()).toBe(true)
  })

  it('shows stale freshness only on the summary section', async () => {
    mockGetTeamUsageSummary.mockResolvedValue({
      data: { data: { ...summaryFixture, cache_status: 'stale', source_status: 'error' } },
    } as any)
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    expect(wrapper.get('[data-testid="team-summary-stale-marker"]').text()).toContain('Showing a recent snapshot')
    expect(wrapper.find('[data-testid="team-trend-stale-marker"]').exists()).toBe(false)
  })

  it('shows stale freshness only on the trend section', async () => {
    mockGetTeamUsageTrend.mockResolvedValue({
      data: { data: { ...trendFixture, cache_status: 'stale', source_status: 'error' } },
    } as any)
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    expect(wrapper.get('[data-testid="team-trend-stale-marker"]').text()).toContain('Showing a recent snapshot')
    expect(wrapper.find('[data-testid="team-summary-stale-marker"]').exists()).toBe(false)
  })


  it('renders top member trend and member table without quota controls', async () => {
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    expect(mockGetTeamUsageOrganization).toHaveBeenCalledWith(expect.objectContaining({ granularity: 'day' }), expect.any(Function), expect.any(AbortSignal))
    expect(wrapper.text()).toContain('Usage Trends')
    expect(wrapper.text()).not.toContain('Team and Top 12 token usage trend')
    expect(wrapper.find('header h1').exists()).toBe(false)
    expect(wrapper.find('[data-test="line-chart"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="team-total-trend-sparse"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="team-comparison-trend-sparse"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="top-member-trend-sparse"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('Alice')
    expect(wrapper.text()).toContain('Billed usage in range')
    expect(wrapper.text()).not.toContain('Used / Quota')
    expect(wrapper.text()).not.toContain('Rate multiplier')
  })

  it('renders each top member once in the top trend chart area', async () => {
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    const trend = wrapper.get('[data-testid="team-member-trend-chart"]')
    expect(trend.findAll('table')).toHaveLength(0)
    expect(trend.text().match(/Alice/g)).toHaveLength(1)
  })

  it('renders the Top 12 trend unit and time window next to the chart title', async () => {
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    const trend = wrapper.get('[data-testid="team-member-trend-chart"]')
    expect(trend.text()).toContain('tokens')
    expect(trend.text()).toContain('Daily')
    expect(trend.text()).toContain('2026-06-01 - 2026-06-30')
    expect(trend.text()).toContain('Asia/Shanghai')
  })

  it('renders team total independently and compares multiple subteam token trends apart from Top 12 members', async () => {
    const richFixture = richTrendFixture()
    mockGetTeamUsageTrend.mockResolvedValue({ data: { data: richFixture } } as any)
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    const trend = wrapper.get('[data-testid="team-member-trend-chart"]')
    expect(trend.text()).toContain('Team total trend')
    expect(trend.text()).toContain('Group comparison trends')
    expect(trend.text()).toContain('Team total')
    expect(trend.text()).toContain('Team One')
    expect(trend.text()).toContain('Team Two')
    expect(trend.text()).toContain('#1 Alice')
    const totalChart = wrapper.get('[data-testid="team-total-trend-chart"] [data-test="line-chart"]')
    const totalChartData = JSON.parse(totalChart.attributes('data-chart') ?? '{}') as {
      datasets: Array<{ label: string; data: Array<number | null> }>
    }
    const comparisonChart = wrapper.get('[data-testid="team-comparison-trend-chart"] [data-test="line-chart"]')
    const comparisonChartData = JSON.parse(comparisonChart.attributes('data-chart') ?? '{}') as {
      datasets: Array<{ label: string; data: Array<number | null> }>
    }
    const memberChart = wrapper.get('[data-testid="top-member-trend-chart"] [data-test="line-chart"]')
    const memberChartData = JSON.parse(memberChart.attributes('data-chart') ?? '{}') as {
      datasets: Array<{ label: string; data: Array<number | null> }>
    }

    expect(totalChartData.datasets.map((dataset) => dataset.label)).toEqual(['Team total'])
    expect(totalChartData.datasets[0].data).toEqual([5900, 7000, 8000])
    expect(comparisonChartData.datasets.map((dataset) => dataset.label)).toEqual(['Team One', 'Team Two'])
    expect(comparisonChartData.datasets[0].data).toEqual([900, 1200, 1500])
    expect(comparisonChartData.datasets[1].data).toEqual([5000, 5800, 6500])
    expect(memberChartData.datasets.map((dataset) => dataset.label)).toEqual(['#1 Alice'])
    expect(memberChartData.datasets[0].data).toEqual([5000, 7000, 8000])
  })

  it('keeps a sparse single leaf team trend as compact direct values', async () => {
    const leafFixture: TeamUsageTrendResponse = structuredClone(trendFixture)
    leafFixture.department_trend = {
      unit_label: 'USD',
      unavailable: false,
      unavailable_reason: null,
      comparison_total_count: 0,
      comparison_truncated: false,
      series: [
        {
          series_type: 'team_total',
          display_name: 'Team total',
          rank: 0,
          unavailable: false,
          unavailable_reason: null,
          points: [
            { date: '2026-06-27', actual_cost: 3.75, total_tokens: 5900 },
            { date: '2026-06-28', actual_cost: 4.25, total_tokens: 7000 },
          ],
        },
      ],
    }
    leafFixture.top_member_trend = {
      ...leafFixture.top_member_trend,
      series: [],
    }
    const wrapper = mount(TeamOverviewMemberTrendChart, {
      props: {
        state: leafFixture.top_member_trend,
        departmentTrend: leafFixture.department_trend,
        window: leafFixture.window,
      },
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="team-total-trend-chart"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="team-comparison-trend-chart"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="top-member-trend-chart"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="team-total-trend-chart"] [data-test="line-chart"]').exists()).toBe(false)
    const sparseValues = wrapper.get('[data-testid="team-total-trend-sparse"]')
    expect(sparseValues.text()).toContain('2026-06-27')
    expect(sparseValues.text()).toContain('5.9K tokens')
    expect(sparseValues.text()).toContain('2026-06-28')
    expect(sparseValues.text()).toContain('7K tokens')
  })

  it('renders team overview chrome in Chinese without English table labels', async () => {
    setLocale('zh-CN')
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    expect(wrapper.text()).toContain('用量趋势')
    expect(wrapper.text()).not.toContain('团队与 Top 12 Token 用量趋势')
    expect(wrapper.find('header h1').exists()).toBe(false)
    expect(wrapper.text()).toContain('当前范围 Token/Credits 用量')
    expect(wrapper.text()).toContain('查看明细')
    expect(wrapper.text()).toContain('Token')
    expect(wrapper.text()).toContain('团队人数')
    expect(wrapper.text()).toContain('已接入人数')
    expect(wrapper.text()).toContain('24.50 USD')
    expect(wrapper.text()).not.toContain('Name')
    expect(wrapper.text()).not.toContain('Email')
    expect(wrapper.text()).not.toContain('Action')
    expect(wrapper.text()).not.toContain('订阅数')
    expect(wrapper.text()).not.toContain('Subscriptions')
    expect(wrapper.findAll('button').map((button) => button.text())).not.toContain('Open')
    const trend = wrapper.get('[data-testid="team-member-trend-chart"]')
    expect(trend.text()).toContain('Token')
    expect(trend.text()).toContain('按天')
    expect(trend.text()).toContain('2026-06-01 - 2026-06-30')
    expect(trend.text()).toContain('Asia/Shanghai')
  })

  it('requests an explicit 30-day overview window on first load', async () => {
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    const params = mockGetTeamUsageOrganization.mock.calls[0][0] as {
      start_date?: string
      end_date?: string
      granularity?: string
      timezone?: string
    }
    expect(params).toEqual(expect.objectContaining({
      granularity: 'day',
      start_date: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/),
      end_date: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/),
      timezone: expect.any(String),
    }))

    const start = new Date(`${params.start_date}T00:00:00Z`)
    const end = new Date(`${params.end_date}T00:00:00Z`)
    const days = Math.round((end.getTime() - start.getTime()) / 86_400_000) + 1
    expect(days).toBe(30)
  })

  it('restores the saved today window before the first team usage requests', async () => {
    localStorage.setItem('ae.usage.window', 'today')
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    const params = expect.objectContaining({
      granularity: 'hour',
      start_date: expect.any(String),
      end_date: expect.any(String),
      timezone: expect.any(String),
    })
    expect(mockGetTeamUsageSummary).toHaveBeenCalledWith(params, expect.any(Function), expect.any(AbortSignal))
    expect(mockGetTeamUsageTrend).toHaveBeenCalledWith(params, expect.any(Function), expect.any(AbortSignal))
    expect(mockGetTeamUsageMembers).toHaveBeenCalledWith(params, expect.any(Function), expect.any(AbortSignal))
    expect(mockGetTeamUsageOrganization).toHaveBeenCalledWith(params, expect.any(Function), expect.any(AbortSignal))
    expect((wrapper.get('[data-test="range-today"] input').element as HTMLInputElement).checked).toBe(true)
  })

  it('switches Team Overview between today, 7-day, and 30-day windows', async () => {
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    expect(wrapper.find('[data-test="range-today"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="range-7d"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="range-30d"]').exists()).toBe(true)
    expect(wrapper.get('[data-test="range-today"]').element.closest('.el-radio-button')).not.toBeNull()
    expect(wrapper.text()).toContain('Billed usage in range')

    mockGetTeamUsageOrganization.mockClear()
    await selectElementRadio(wrapper, '[data-test="range-7d"]')
    expect(localStorage.getItem('ae.usage.window')).toBe('7d')
    await flushPromises()

    const params = mockGetTeamUsageOrganization.mock.calls[0][0] as {
      start_date?: string
      end_date?: string
      granularity?: string
    }
    expect(params.granularity).toBe('day')
    const start = new Date(`${params.start_date}T00:00:00Z`)
    const end = new Date(`${params.end_date}T00:00:00Z`)
    const days = Math.round((end.getTime() - start.getTime()) / 86_400_000) + 1
    expect(days).toBe(7)
  })

  it('shows a refresh loading state while keeping the previous Team Overview data visible', async () => {
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    let resolveRefresh: (value: any) => void = () => {}
    mockGetTeamUsageSummary.mockImplementationOnce(() => new Promise((resolve) => {
      resolveRefresh = resolve
    }) as any)

    await selectElementRadio(wrapper, '[data-test="range-7d"]')

    expect(wrapper.get('[data-test="range-7d"]').element.closest('.el-radio-button')?.classList).toContain('is-active')
    expect(wrapper.get('[data-testid="team-overview-refreshing"]').text()).toContain('Updating team usage...')
    expect(wrapper.get('[data-testid="team-overview-content"]').attributes('aria-busy')).toBe('true')
    expect(wrapper.text()).toContain('Alice')

    resolveRefresh({ data: { data: summaryFixture } })
    await flushPromises()

    expect(wrapper.find('[data-testid="team-overview-refreshing"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="team-overview-content"]').attributes('aria-busy')).toBe('false')
  })

  it('omits subscription count from team member details', async () => {
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    expect(wrapper.text()).not.toContain('Subscriptions')
    const bobRow = wrapper.get('[data-testid="team-overview-member-directory-member-bob"]')
    expect(bobRow.text()).toContain('3.50 USD')
  })

  it('disables member open action when member usage is not selectable', async () => {
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    expect(wrapper.text()).toContain('Carol')
    const aliceRow = wrapper.get('[data-testid="team-overview-member-user-101"]')
    const bobRow = wrapper.get('[data-testid="team-overview-member-directory-member-bob"]')
    const carolRow = wrapper.get('[data-testid="team-overview-member-directory-member-carol"]')
    expect(aliceRow.find('button').attributes('disabled')).toBeUndefined()
    expect(bobRow.find('button').attributes('disabled')).toBeDefined()
    expect(carolRow.find('button').attributes('disabled')).toBeDefined()
  })

  it('renders scope-too-large warning when trend reason is scope too large', async () => {
    mockGetTeamUsageTrend.mockResolvedValue({
      data: {
        data: {
          ...trendFixture,
          top_member_trend: {
            ...trendFixture.top_member_trend,
            unavailable_reason: 'scope_too_large',
          },
        },
      },
    } as any)
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    expect(wrapper.text()).toContain('Team usage is unavailable for this scope size.')
  })

  it('retries only unavailable range projections after a successful HTTP response', async () => {
    vi.useFakeTimers()
    try {
      vi.setSystemTime(new Date(2026, 6, 16, 23, 59, 59))
      localStorage.setItem('ae.usage.window', 'today')
      const unavailable = { unavailable: true, unavailable_reason: 'provider_error', series: [] }
      mockGetTeamUsageSummary.mockResolvedValueOnce({ data: { data: {
        ...summaryFixture, summary: {
          ...summaryFixture.summary, unavailable: true, unavailable_reason: 'range_aggregation_unavailable',
          range_actual_cost: null, range_total_tokens: null,
        },
      } } } as any)
      mockGetTeamUsageTrend.mockResolvedValueOnce({ data: { data: {
        ...trendFixture,
        top_member_trend: { ...trendFixture.top_member_trend, ...unavailable },
        department_trend: { ...trendFixture.department_trend, ...unavailable },
      } } } as any)
      mockGetTeamUsageMembers.mockResolvedValueOnce({ data: { data: {
        ...membersFixture, items: [{ ...memberRowsFixture[0], range_actual_cost: 0, range_cost_unavailable: true }],
      } } } as any)
      mockGetTeamUsageCredits.mockResolvedValueOnce({ data: { data: {
        available: true, key_count: 1, credits: 42,
      } } } as any)
      const router = createTestRouter()
      await router.push('/usage/team')
      const wrapper = mount(TeamOverviewView, { global: { plugins: [createPinia(), router] } })
      await flushPromises()

      expect(wrapper.text()).toContain('Selected range totals are temporarily unavailable.')
      expect(wrapper.text()).not.toContain('Team usage is temporarily unavailable.')
      expect(wrapper.text()).toContain('--/42.00')
      vi.setSystemTime(new Date(2026, 6, 17, 0, 0, 1))
      await wrapper.get('[data-testid="team-overview-summary"] [data-testid="team-overview-retry"]').trigger('click')
      await flushPromises()
      for (const read of [mockGetTeamUsageSummary, mockGetTeamUsageTrend, mockGetTeamUsageMembers]) {
        expect(read).toHaveBeenCalledTimes(2)
        expect(read.mock.calls[1][0]).toEqual(read.mock.calls[0][0])
      }
      expect(mockGetTeamUsageOrganization).toHaveBeenCalledTimes(1)
      expect(mockGetTeamUsageCredits).toHaveBeenCalledTimes(1)
      expect(wrapper.text()).toContain('12.9K/42.00')
      expect(wrapper.find('[data-testid="team-overview-retry"]').exists()).toBe(false)
    } finally {
      vi.useRealTimers()
    }
  })

  it.each([true, false])('distinguishes missing from zero member cost (desktop=%s)', async (desktop) => {
    const restoreMatchMedia = installMatchMedia(desktop)
    try {
      mockGetTeamUsageMembers.mockResolvedValueOnce({ data: { data: {
        ...membersFixture, items: [
          { ...memberRowsFixture[0], range_actual_cost: 0, range_cost_unavailable: true },
          { ...memberRowsFixture[1], range_actual_cost: 0 },
        ],
      } } } as any)
      const router = createTestRouter()
      await router.push('/usage/team')
      const wrapper = mount(TeamOverviewView, { global: { plugins: [createPinia(), router] } })
      await flushPromises()
      const missing = wrapper.get('[data-testid="team-overview-member-user-101"]').text()
      expect(missing).toContain('--')
      expect(missing).not.toContain('0.00 USD')
      expect(wrapper.get('[data-testid="team-overview-member-directory-member-bob"]').text()).toContain('0.00 USD')
    } finally {
      restoreMatchMedia()
    }
  })

  it('shows missing department cost and retries only that incomplete organization', async () => {
    mockGetTeamUsageOrganization.mockResolvedValueOnce({ data: { data:
      organizationPage(null, [{ ...rootOrganizationDepartment, range_actual_cost: 0, range_cost_unavailable: true }]),
    } } as any)
    const router = createTestRouter()
    await router.push('/usage/team')
    const wrapper = mount(TeamOverviewView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()
    await selectElementRadio(wrapper, '[data-testid="team-overview-organization-view"]')
    const department = '[data-testid="team-overview-department-department-alpha"]'
    expect(wrapper.get(department).text()).toContain('--')
    expect(wrapper.get(department).text()).not.toContain('0.00 USD')
    await wrapper.get('[data-testid="team-overview-retry"]').trigger('click')
    await flushPromises()
    expect(wrapper.get(department).text()).toContain('28.00 USD')
    expect(mockGetTeamUsageOrganization).toHaveBeenCalledTimes(2)
    expect(mockGetTeamUsageMembers).toHaveBeenCalledTimes(1)
    expect(mockGetTeamUsageCredits).toHaveBeenCalledTimes(1)
  })

  it('does not retry an unmapped member just because its cost is absent', async () => {
    const member = { ...memberRowsFixture[2], range_cost_unavailable: true }
    mockGetTeamUsageMembers.mockResolvedValueOnce({ data: { data: { ...membersFixture, items: [member] } } } as any)
    mockGetTeamUsageOrganization.mockImplementation(async (params) => ({ data: { data:
      params?.parent_department_external_id
        ? organizationPage('department-alpha', [], [member])
        : organizationPage(null, [rootOrganizationDepartment]),
    } } as any))
    const router = createTestRouter()
    await router.push('/usage/team')
    const wrapper = mount(TeamOverviewView, { global: { plugins: [createPinia(), router] } })
    await flushPromises()
    await selectElementRadio(wrapper, '[data-testid="team-overview-organization-view"]')
    await wrapper.get('[data-testid="team-overview-department-toggle-department-alpha"]').trigger('click')
    await flushPromises()
    const row = wrapper.get('[data-testid="team-overview-member-directory-member-carol"]')
    expect(row.text()).toContain('--')
    expect(row.text()).not.toContain('0.00 USD')
    expect(wrapper.find('[data-testid="team-overview-retry"]').exists()).toBe(false)
  })

  it('renders partial unavailable warning while keeping team content visible', async () => {
		mockGetTeamUsageSummary.mockResolvedValue({
			data: {
				data: {
					...summaryFixture,
					summary: {
						...summaryFixture.summary,
						unavailable: true,
						unavailable_reason: 'provider_error',
						range_actual_cost: null,
						range_total_tokens: null,
					},
				},
			},
		} as any)
    mockGetTeamUsageTrend.mockResolvedValue({
      data: {
        data: {
          ...trendFixture,
          top_member_trend: {
            ...trendFixture.top_member_trend,
            unavailable: true,
            unavailable_reason: 'provider_error',
            series: [],
          },
        },
      },
    } as any)
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    expect(wrapper.text()).toContain('Selected range totals are temporarily unavailable.')
    expect(wrapper.text()).toContain('Team members')
    expect(wrapper.text()).toContain('Alice')
  })

  it('renders no-scope state when the split summary is rejected with 403', async () => {
		mockGetTeamUsageSummary.mockRejectedValue({
			response: { status: 403, data: { code: 'not_representative' } },
		})
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    expect(wrapper.text()).toContain('No delegated team scope')
  })

  it('renders a local unavailable state when organization root fails', async () => {
    mockGetTeamUsageOrganization.mockRejectedValue(new Error('network unavailable'))
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    await selectElementRadio(wrapper, '[data-testid="team-overview-organization-view"]')
    const organizationError = wrapper.findAllComponents({ name: 'ElAlert' })
      .find((component) => component.text().includes('Team usage is temporarily unavailable.'))
    expect(organizationError).toBeDefined()
    expect(organizationError!.props('type')).toBe('warning')
    expect(wrapper.text()).not.toContain('network unavailable')
  })

  it('shows selected-window token usage in summary and member details', async () => {
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    expect(wrapper.text()).toContain('Token/Credits usage in range')
    expect(wrapper.text()).toContain('12.9K')
    const aliceRow = wrapper.get('[data-testid="team-overview-member-user-101"]')
    expect(aliceRow.text()).toContain('12K')
    const bobRow = wrapper.get('[data-testid="team-overview-member-directory-member-bob"]')
    expect(bobRow.text()).toContain('900')
    const carolRow = wrapper.get('[data-testid="team-overview-member-directory-member-carol"]')
    expect(carolRow.text()).toContain('-')
  })

  it('abbreviates large token totals in summary trend legend and member details', async () => {
    const largeSummaryFixture: TeamUsageSummaryResponse = structuredClone(summaryFixture)
    const largeTrendFixture: TeamUsageTrendResponse = structuredClone(trendFixture)
    const largeMembersFixture: TeamUsageMembersResponse = structuredClone(membersFixture)
    largeSummaryFixture.summary.range_total_tokens = 12_285_557_755
    largeTrendFixture.top_member_trend.series[0].points = [
      { date: '2026-06-27', actual_cost: 0.75, total_tokens: 3_000_000_000 },
      { date: '2026-06-28', actual_cost: 1.25, total_tokens: 3_052_813_773 },
    ]
    largeMembersFixture.items[0].total_tokens = 805_033_680
		mockGetTeamUsageSummary.mockResolvedValue({
			data: {
				data: largeSummaryFixture,
			},
		} as any)
    mockGetTeamUsageTrend.mockResolvedValue({ data: { data: largeTrendFixture } } as any)
    mockGetTeamUsageMembers.mockResolvedValue({ data: { data: largeMembersFixture } } as any)
    mockGetTeamUsageOrganization.mockImplementation(async (params?: TeamUsageOrganizationParams) => ({
      data: {
        data: params?.parent_department_external_id === 'department-alpha'
          ? organizationPage('department-alpha', [], [largeMembersFixture.items[0]])
          : organizationPage(null, [{ ...rootOrganizationDepartment, range_total_tokens: 12_285_557_755 }]),
      },
    } as any))
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    expect(wrapper.text()).toContain('12.29B')
    expect(wrapper.text()).toContain('6.05B tokens')
    const ranking = wrapper.get('[data-testid="team-overview-ranking-table"]')
    expect(ranking.text()).toContain('805.03M')
    await selectElementRadio(wrapper, '[data-testid="team-overview-organization-view"]')
    const alpha = wrapper.get('[data-testid="team-overview-department-department-alpha"]')
    expect(alpha.text()).toContain('12.29B/--')
    await wrapper.get('[data-testid="team-overview-department-toggle-department-alpha"]').trigger('click')
    await flushPromises()
    const aliceRow = wrapper.get('[data-testid="team-overview-member-user-101"]')
    expect(aliceRow.text()).toContain('805.03M')
    expect(wrapper.text()).not.toContain('12,285,557,755')
    expect(wrapper.text()).not.toContain('805,033,680')
  })

  it('defaults member details to ranking view and switches to an admin-style organization tree', async () => {
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    expect(wrapper.get('[data-testid="team-overview-ranking-view"]').element.closest('.el-radio-button')).not.toBeNull()
    expect(wrapper.get('[data-testid="team-overview-ranking-view"]').element.closest('.el-radio-button')?.classList).toContain('is-active')
    expect(wrapper.get('[data-testid="team-overview-organization-view"]').element.closest('.el-radio-button')?.classList).not.toContain('is-active')
    expect(wrapper.get('[data-testid="team-overview-ranking-table"]').text()).toContain('Alice')
    expect(wrapper.find('[data-testid="team-overview-department-department-alpha"]').exists()).toBe(false)

    await selectElementRadio(wrapper, '[data-testid="team-overview-organization-view"]')

    const alpha = wrapper.get('[data-testid="team-overview-department-department-alpha"]')
    expect(alpha.attributes('role')).toBe('treeitem')
    expect(alpha.attributes('aria-level')).toBe('1')
    expect(alpha.attributes('tabindex')).toBe('0')
    expect(alpha.classes()).toContain('cursor-pointer')
    expect(alpha.text()).toContain('Department Alpha')
    expect(alpha.text()).toContain('3 members')
    expect(alpha.text()).toContain('2 connected')
    expect(alpha.text()).toContain('28.00 USD')
    expect(alpha.text()).toContain('12.9K/--')
    const alphaToggle = wrapper.get('[data-testid="team-overview-department-toggle-department-alpha"]')
    expect(alphaToggle.find('svg').exists()).toBe(true)
    expect(alphaToggle.classes()).toContain('h-7')
    expect(alphaToggle.classes()).toContain('w-7')
    expect(alphaToggle.classes()).toContain('is-circle')
    expect(wrapper.find('[data-testid="team-overview-member-tree-header"]').exists()).toBe(false)
    await alphaToggle.trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="team-overview-department-toggle-department-alpha"]').attributes('aria-label')).toBe('Collapse department')
    const child = wrapper.get('[data-testid="team-overview-department-department-alpha-team-one"]')
    expect(child.attributes('aria-level')).toBe('2')
    expect(child.attributes('style')).toContain('padding-left: 1.25rem')
    expect(wrapper.text()).toContain('Team One')
    const aliceRow = wrapper.get('[data-testid="team-overview-member-user-101"]')
    expect(aliceRow.attributes('role')).toBe('treeitem')
    expect(aliceRow.attributes('aria-level')).toBe('2')
    expect(aliceRow.classes().join(' ')).not.toContain('rounded-md')
    expect(aliceRow.text()).toContain('Alice')
    expect(aliceRow.text()).toContain('24.50 USD')
    expect(aliceRow.text()).toContain('12K')
    await wrapper.get('[data-testid="team-overview-department-toggle-department-alpha-team-one"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Bob')

    await wrapper.get('[data-testid="team-overview-department-toggle-department-alpha"]').trigger('click')
    expect(wrapper.find('[data-testid="team-overview-department-department-alpha-team-one"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="team-overview-member-user-101"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="team-overview-department-toggle-department-alpha"]').attributes('aria-label')).toBe('Expand department')

    await wrapper.get('[data-testid="team-overview-department-department-alpha"]').trigger('keydown', { key: 'Enter' })
    expect(wrapper.find('[data-testid="team-overview-department-department-alpha-team-one"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="team-overview-member-user-101"]').exists()).toBe(true)
  })

  it('keeps the desktop member ranking within its container and scrolls wide columns inside the table', async () => {
    const restoreMatchMedia = installMatchMedia(true)
    try {
      const router = createTestRouter()
      await router.push('/usage/team')
      await router.isReady()

      const wrapper = mount(TeamOverviewView, {
        global: { plugins: [createPinia(), router] },
      })
      await flushPromises()

      const ranking = wrapper.get('[data-testid="team-overview-ranking-table"]')
      const table = ranking.get('.el-table')
      expect(table.classes()).not.toContain('min-w-[960px]')
      expect(table.find('.el-table__body-wrapper .el-scrollbar__wrap').exists()).toBe(true)
      expect(ranking.findAll('[data-testid^="team-overview-member-"]')).toHaveLength(3)
    } finally {
      restoreMatchMedia()
    }
  })

  it('renders one stacked member-card tree on mobile without a horizontal ranking table', async () => {
    const restoreMatchMedia = installMatchMedia(false)

    try {
      const router = createTestRouter()
      await router.push('/usage/team')
      await router.isReady()

      const wrapper = mount(TeamOverviewView, {
        global: { plugins: [createPinia(), router] },
      })
      await flushPromises()

      const ranking = wrapper.get('[data-testid="team-overview-ranking-table"]')
      expect(ranking.find('.el-table').exists()).toBe(false)
      expect(ranking.classes()).not.toContain('overflow-x-auto')
      expect(ranking.findAll('[data-testid^="team-overview-member-"]')).toHaveLength(3)
      expect(ranking.get('[data-testid="team-overview-member-user-101"]').text()).toContain('Alice')
    } finally {
      restoreMatchMedia()
    }
  })

  it('collapses organization departments that only contain direct members', async () => {
    const directRoot = { ...rootOrganizationDepartment, child_count: 0, has_children: false, direct_member_count: 3 }
    mockGetTeamUsageOrganization.mockImplementation(async (params?: TeamUsageOrganizationParams) => ({ data: { data: params?.parent_department_external_id ? organizationPage('department-alpha', [], membersFixture.items) : organizationPage(null, [directRoot]) } } as any))
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    await selectElementRadio(wrapper, '[data-testid="team-overview-organization-view"]')
    const toggle = wrapper.get('[data-testid="team-overview-department-toggle-department-alpha"]')
    expect(toggle.attributes('aria-label')).toBe('Expand department')
    expect(wrapper.find('[data-testid="team-overview-member-user-101"]').exists()).toBe(false)

    await toggle.trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-testid="team-overview-department-toggle-department-alpha"]').attributes('aria-label')).toBe('Collapse department')
    expect(wrapper.find('[data-testid="team-overview-member-user-101"]').exists()).toBe(true)

    await wrapper.get('[data-testid="team-overview-department-toggle-department-alpha"]').trigger('click')
    expect(wrapper.get('[data-testid="team-overview-department-toggle-department-alpha"]').attributes('aria-label')).toBe('Expand department')
    expect(wrapper.find('[data-testid="team-overview-member-user-101"]').exists()).toBe(false)
  })

  it('keeps the parent department when a branch returns null collections', async () => {
    mockGetTeamUsageOrganization
      .mockResolvedValueOnce({ data: { data: organizationPage(null, [rootOrganizationDepartment]) } } as any)
      .mockResolvedValueOnce({ data: { data: { ...organizationPage('department-alpha', []), departments: null, members: null } } } as any)
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    await selectElementRadio(wrapper, '[data-testid="team-overview-organization-view"]')
    await wrapper.get('[data-testid="team-overview-department-toggle-department-alpha"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-testid="team-overview-department-department-alpha"]').text()).toContain('Department Alpha')
    expect(wrapper.find('[data-testid="team-overview-department-department-alpha-team-one"]').exists()).toBe(false)
  })

  it('marks unconnected members in red with localized status', async () => {
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    const carolRow = wrapper.get('[data-testid="team-overview-member-directory-member-carol"]')
    expect(carolRow.text()).toContain('Not connected')
    expect(carolRow.classes().join(' ')).toContain('bg-red-50')

    setLocale('zh-CN')
    const zhWrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()
    expect(zhWrapper.get('[data-testid="team-overview-member-directory-member-carol"]').text()).toContain('未接入')
  })

  it('routes View details action to the selected member detail page', async () => {
    const router = createTestRouter()
    await router.push('/usage/team')
    await router.isReady()

    const wrapper = mount(TeamOverviewView, {
      global: { plugins: [createPinia(), router] },
    })
    await flushPromises()

    const openButton = wrapper.findAll('button').find((button) => button.text() === 'View details')
    expect(openButton).toBeTruthy()
    expect(openButton!.classes()).toContain('el-button')
    await openButton!.trigger('click')
    await flushPromises()

    expect(router.currentRoute.value.path).toBe('/usage/members/101')
    expect(router.currentRoute.value.query).toEqual({})
  })
})

describe('TeamOverviewMemberTrendChart', () => {
  beforeEach(() => {
    setLocale('en-US')
  })

  it('keeps unavailable member series visible with a user-facing reason', () => {
    const wrapper = mount(TeamOverviewMemberTrendChart, {
      props: {
        state: {
          unit_label: 'USD',
          rank_basis: 'range_total_tokens',
          unavailable: false,
          unavailable_reason: null,
          series: [
            {
              user_id: 103,
              display_name: 'Charlie',
              rank: 3,
              unavailable: true,
              unavailable_reason: 'provider_error',
              points: [],
            },
          ],
        },
      },
    })

    expect(wrapper.text()).toContain('Charlie')
    expect(wrapper.text()).toContain('Usage trends are temporarily unavailable.')
    expect(wrapper.text()).not.toContain('provider_error')
  })

  it('uses selected-window token totals for the Top 12 trend chart data and axis', async () => {
    const richFixture = richTrendFixture()
    const wrapper = mount(TeamOverviewMemberTrendChart, {
      props: {
        state: richFixture.top_member_trend,
        departmentTrend: richFixture.department_trend,
        window: richFixture.window,
      },
    })
    await flushPromises()

    const chart = wrapper.get('[data-testid="top-member-trend-chart"] [data-test="line-chart"]')
    const chartData = JSON.parse(chart.attributes('data-chart') ?? '{}') as {
      datasets: Array<{ label: string; data: Array<number | null> }>
    }
    const chartOptions = JSON.parse(chart.attributes('data-options') ?? '{}') as {
      scales: { y: { title: { text: string } } }
    }

    expect(chartData.datasets.find((dataset) => dataset.label === '#1 Alice')?.data).toEqual([5000, 7000, 8000])
    expect(chartData.datasets.find((dataset) => dataset.label === 'Team total')).toBeUndefined()
    expect(chartOptions.scales.y.title.text).toBe('tokens')
  })

  it('keeps all trend legends at the same scrollable max height', () => {
    const state = structuredClone(trendFixture.top_member_trend)
    const richFixture = richTrendFixture()
    state.series = Array.from({ length: 12 }, (_, index) => ({
      user_id: 100 + index,
      display_name: `Member ${index + 1}`,
      rank: index + 1,
      unavailable: false,
      unavailable_reason: null,
      points: [
        { date: '2026-06-28', actual_cost: index + 1, total_tokens: (index + 1) * 1000 },
      ],
    }))
    const wrapper = mount(TeamOverviewMemberTrendChart, {
      props: {
        state,
        departmentTrend: richFixture.department_trend,
        window: trendFixture.window,
      },
    })

    for (const testId of ['team-total-trend-legend', 'subteam-trend-legend', 'top-member-trend-legend']) {
      const legend = wrapper.get(`[data-testid="${testId}"]`)
      expect(legend.classes()).toContain('max-h-64')
      expect(legend.classes()).toContain('overflow-y-auto')
    }
    expect(wrapper.get('[data-testid="top-member-trend-legend"]').text()).toContain('#12 Member 12')
  })

  it('gives the credits trend the same legend panels as the token trend', async () => {
    localStorage.setItem('ae.usage.team-trend.unit', 'credits')
    try {
      const wrapper = mount(TeamOverviewMemberTrendChart, {
        props: {
          state: {
            unit_label: 'USD',
            rank_basis: 'range_total_tokens',
            unavailable: false,
            unavailable_reason: null,
            series: [],
          },
          window: null,
          creditsTeamByDay: [
            { date: '2026-06-28', requests: 3, credits: 1.5 },
            { date: '2026-06-29', requests: 2, credits: 2.25 },
          ],
          creditsGroups: [
            {
              department_external_id: 'group-alpha',
              name: 'Group Alpha',
              credits: 2,
              requests: 3,
              by_day: [
                { date: '2026-06-28', requests: 2, credits: 1.5 },
                { date: '2026-06-29', requests: 1, credits: 0.5 },
              ],
            },
            {
              department_external_id: 'group-beta',
              name: 'Group Beta',
              credits: 1.75,
              requests: 2,
              by_day: [
                { date: '2026-06-28', requests: 1, credits: 0.75 },
                { date: '2026-06-29', requests: 1, credits: 1 },
              ],
            },
          ],
          creditsUsers: [
            {
              user_id: 11,
              relay_user_id: 111,
              key_found: true,
              credits: 3.75,
              credits_saved: 0,
              requests: 5,
              input_tokens: 10,
              output_tokens: 2,
              by_model: [],
              by_day: [
                { date: '2026-06-28', requests: 2, credits: 1.5 },
                { date: '2026-06-29', requests: 3, credits: 2.25 },
              ],
              partial: false,
              display_name: 'Alice',
            },
          ],
        },
      })
      await flushPromises()

      for (const testId of ['team-credits-total-legend', 'team-credits-group-legend', 'team-credits-member-legend']) {
        const legend = wrapper.get(`[data-testid="${testId}"]`)
        expect(legend.classes()).toContain('max-h-64')
        expect(legend.classes()).toContain('overflow-y-auto')
      }

      // 图例必须把颜色对上名字，并给出与折线同源的窗口合计
      expect(wrapper.get('[data-testid="team-credits-total-legend"]').text()).toContain('Team total')
      expect(wrapper.get('[data-testid="team-credits-total-legend"]').text()).toContain('3.75')
      expect(wrapper.get('[data-testid="team-credits-group-legend"]').text()).toContain('Group Alpha')
      expect(wrapper.get('[data-testid="team-credits-group-legend"]').text()).toContain('2.00')
      expect(wrapper.get('[data-testid="team-credits-member-legend"]').text()).toContain('Alice')
      expect(wrapper.get('[data-testid="team-credits-member-legend"]').text()).toContain('3.75')
    } finally {
      localStorage.removeItem('ae.usage.team-trend.unit')
    }
  })
})
