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
  TeamCredits,
  TeamUsageSummaryResponse,
  TeamUsageTrendResponse,
  TeamUsageScopeResponse,
  UpdateTeamUsageRateMultiplierRequest,
  UpdateTeamUsageRateMultiplierResponse,
  UserUsageDashboardParams,
} from '@/types'

export function getTeamUsageScope(isRequestCurrent?: () => boolean) {
  if (isRequestCurrent) return client.get<ApiResponse<TeamUsageScopeResponse>>('/user/team-usage/scope', { isRequestCurrent })
  return client.get<ApiResponse<TeamUsageScopeResponse>>('/user/team-usage/scope')
}

export function listTeamUsageSubjects(params?: { q?: string; page?: number; page_size?: number }) {
  return client.get<ApiResponse<ListTeamUsageSubjectsResponse>>('/user/team-usage/subjects', { params })
}

export function getTeamUsageSubjectDashboard(userID: number, params: UserUsageDashboardParams) {
  return client.get<ApiResponse<SelectedSubjectUsageSnapshot>>(`/user/team-usage/subjects/${userID}/usage/dashboard`, { params })
}

export function getTeamUsageCredits(params?: TeamUsageOverviewParams, isRequestCurrent?: () => boolean) {
  return client.get<ApiResponse<TeamCredits>>('/user/team-usage/credits', {
    params, isRequestCurrent,
    timeout: 45000,
  })
}

export function getTeamUsageSubjectCredits(userID: number, params: UserUsageDashboardParams) {
  return client.get<ApiResponse<TeamCredits>>(`/user/team-usage/subjects/${userID}/usage/credits`, {
    params: { start_date: params.start_date, end_date: params.end_date, timezone: params.timezone },
    timeout: 45000,
  })
}

export function getTeamUsageSummary(params?: TeamUsageOverviewParams, isRequestCurrent?: () => boolean) {
  return client.get<ApiResponse<TeamUsageSummaryResponse>>('/user/team-usage/summary', { params, isRequestCurrent })
}

export function getTeamUsageTrend(params?: TeamUsageOverviewParams, isRequestCurrent?: () => boolean) {
  return client.get<ApiResponse<TeamUsageTrendResponse>>('/user/team-usage/trend', {
    params, isRequestCurrent,
    timeout: 45000,
  })
}

export function getTeamUsageMembers(params?: TeamUsageMembersParams, isRequestCurrent?: () => boolean) {
  return client.get<ApiResponse<TeamUsageMembersResponse>>('/user/team-usage/members', {
    params, isRequestCurrent,
    timeout: 45000,
  })
}

export function getTeamUsageOrganization(params?: TeamUsageOrganizationParams, isRequestCurrent?: () => boolean) {
  return client.get<ApiResponse<TeamUsageOrganizationResponse>>('/user/team-usage/organization', {
    params, isRequestCurrent,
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
