import client from './client'
import type {
  ApiResponse,
  GetTeamUsageAuditResponse,
  ListTeamUsageSubjectsResponse,
  SelectedSubjectUsageSnapshot,
  TeamUsageAuditParams,
  TeamUsageMembersParams,
  TeamUsageMembersResponse,
  TeamUsageOrganizationParams,
  TeamUsageOrganizationResponse,
  TeamUsageOverviewParams,
  TeamUsagePeer,
  TeamUsagePeerCredits,
  TeamCredits,
  TeamUsageSummaryResponse,
  TeamUsageTrendResponse,
  TeamUsageScopeResponse,
  UpdateTeamUsageRateMultiplierRequest,
  UpdateTeamUsageRateMultiplierResponse,
  UserUsageDashboardParams,
} from '@/types'

export function getTeamUsageScope() {
  return client.get<ApiResponse<TeamUsageScopeResponse>>('/user/team-usage/scope')
}

export function getTeamUsagePeers(params: TeamUsageOverviewParams, signal: AbortSignal) {
  return client.get<ApiResponse<{ items: TeamUsagePeer[] }>>('/user/team-usage/peers', {
    params, signal, timeout: 45000,
  })
}

export function getTeamUsagePeerCredits(params: TeamUsageOverviewParams, signal: AbortSignal) {
  return client.get<ApiResponse<{ items: TeamUsagePeerCredits[] }>>('/user/team-usage/peers/credits', {
    params, signal, timeout: 45000,
  })
}

export function listTeamUsageSubjects(params?: { q?: string; page?: number; page_size?: number }) {
  return client.get<ApiResponse<ListTeamUsageSubjectsResponse>>('/user/team-usage/subjects', { params })
}

export function getTeamUsageSubjectDashboard(userID: number, params: UserUsageDashboardParams) {
  return client.get<ApiResponse<SelectedSubjectUsageSnapshot>>(`/user/team-usage/subjects/${userID}/usage/dashboard`, { params })
}

export function getTeamUsageCredits(params?: TeamUsageOverviewParams) {
  return client.get<ApiResponse<TeamCredits>>('/user/team-usage/credits', {
    params,
    timeout: 45000,
  })
}

export function getTeamUsageSubjectCredits(userID: number, params: UserUsageDashboardParams) {
  return client.get<ApiResponse<TeamCredits>>(`/user/team-usage/subjects/${userID}/usage/credits`, {
    params: { start_date: params.start_date, end_date: params.end_date, timezone: params.timezone },
    timeout: 45000,
  })
}

export function getTeamUsageSummary(params?: TeamUsageOverviewParams) {
  return client.get<ApiResponse<TeamUsageSummaryResponse>>('/user/team-usage/summary', { params })
}

export function getTeamUsageTrend(params?: TeamUsageOverviewParams) {
  return client.get<ApiResponse<TeamUsageTrendResponse>>('/user/team-usage/trend', {
    params,
    timeout: 45000,
  })
}

export function getTeamUsageMembers(params?: TeamUsageMembersParams) {
  return client.get<ApiResponse<TeamUsageMembersResponse>>('/user/team-usage/members', {
    params,
    timeout: 45000,
  })
}

export function getTeamUsageOrganization(params?: TeamUsageOrganizationParams) {
  return client.get<ApiResponse<TeamUsageOrganizationResponse>>('/user/team-usage/organization', {
    params,
    timeout: 45000,
  })
}

export function updateTeamUsageRateMultiplier(
  userID: number,
  groupID: string,
  data: UpdateTeamUsageRateMultiplierRequest,
) {
  return client.put<ApiResponse<UpdateTeamUsageRateMultiplierResponse>>(
    `/user/team-usage/subjects/${userID}/groups/${groupID}/rate-multiplier`,
    data,
  )
}

export function getTeamUsageAudit(params?: TeamUsageAuditParams) {
  return client.get<ApiResponse<GetTeamUsageAuditResponse>>('/user/team-usage/audit', { params })
}
