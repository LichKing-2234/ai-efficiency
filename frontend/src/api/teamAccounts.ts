import client from './client'
import { USER_BASE } from './teamAccountList'
import type {
  AdminTeamAccountCreateRequest,
  ApiResponse,
  TeamAccountCredentials,
  TeamAccountGroupOptions,
  TeamAccountCreateRequest,
  TeamAccountDetail,
  TeamAccountEventListResponse,
  TeamAccountKeyCreateRequest,
  TeamAccountKeyCreationResponse,
  TeamAccountKeyRevokeResponse,
  TeamAccountListResponse,
  TeamAccountManagerAddResponse,
  TeamAccountManagerRemoveResponse,
  TeamAccountStatus,
  TeamAccountStatusRequest,
  TeamAccountStatusResponse,
  TeamAccountSummary,
  TeamAccountTransferResponse,
  TeamAccountUsage,
  TeamAccountUsageParams,
} from '@/types'

export { listTeamAccounts } from './teamAccountList'

const ADMIN_BASE = '/admin/team-accounts'

type RequestGuard = () => boolean

function options(isRequestCurrent?: RequestGuard): [] | [{ isRequestCurrent: RequestGuard }] {
  return isRequestCurrent ? [{ isRequestCurrent }] : []
}

function emptyPost(isRequestCurrent?: RequestGuard): [] | [undefined, { isRequestCurrent: RequestGuard }] {
  return isRequestCurrent ? [undefined, { isRequestCurrent }] : []
}

function accountPath(base: string, id: number, suffix = '') {
  return `${base}/${id}${suffix}`
}

// User routes. Administrators may use them as well; the backend widens the
// actor scope for admins.

export function createTeamAccount(data: TeamAccountCreateRequest, isRequestCurrent?: RequestGuard) {
  return client.post<ApiResponse<TeamAccountSummary>>(USER_BASE, data, ...options(isRequestCurrent))
}

export function getTeamAccount(id: number, isRequestCurrent?: RequestGuard) {
  return client.get<ApiResponse<TeamAccountDetail>>(accountPath(USER_BASE, id), ...options(isRequestCurrent))
}

export function getAdminTeamAccountGroupOptions(userID?: number) {
  return client.get<ApiResponse<TeamAccountGroupOptions>>(`${ADMIN_BASE}/group-options`, {
    params: userID ? { user_id: userID } : undefined,
  })
}

export function revealTeamAccountCredentials(id: number, isRequestCurrent?: RequestGuard) {
  return client.post<ApiResponse<TeamAccountCredentials>>(accountPath(USER_BASE, id, '/credentials'), ...emptyPost(isRequestCurrent))
}

export function createTeamAccountKey(id: number, data: TeamAccountKeyCreateRequest) {
  return client.post<ApiResponse<TeamAccountKeyCreationResponse>>(accountPath(USER_BASE, id, '/keys'), data)
}

export function revokeTeamAccountKey(id: number, keyID: number) {
  return client.post<ApiResponse<TeamAccountKeyRevokeResponse>>(
    accountPath(USER_BASE, id, `/keys/${keyID}/revoke`),
  )
}

export function syncTeamAccountRelayName(id: number, surface: 'account' | 'admin', isRequestCurrent?: RequestGuard) {
  return client.post<ApiResponse<{ display_name: string; updated: boolean }>>(
    accountPath(surface === 'admin' ? ADMIN_BASE : USER_BASE, id, '/sync-relay-name'),
    ...emptyPost(isRequestCurrent),
  )
}

export function addTeamAccountManager(id: number, userID: number, isRequestCurrent?: RequestGuard) {
  return client.post<ApiResponse<TeamAccountManagerAddResponse>>(accountPath(USER_BASE, id, '/managers'), {
    user_id: userID,
  }, ...options(isRequestCurrent))
}

export function removeTeamAccountManager(id: number, userID: number, isRequestCurrent?: RequestGuard) {
  return client.delete<ApiResponse<TeamAccountManagerRemoveResponse>>(
    accountPath(USER_BASE, id, `/managers/${userID}`),
    ...options(isRequestCurrent),
  )
}

export function transferTeamAccount(id: number, newOwnerUserID: number, isRequestCurrent?: RequestGuard) {
  return client.post<ApiResponse<TeamAccountTransferResponse>>(accountPath(USER_BASE, id, '/transfer'), {
    new_owner_user_id: newOwnerUserID,
  }, ...options(isRequestCurrent))
}

export function getTeamAccountUsage(id: number, params?: TeamAccountUsageParams, isRequestCurrent?: RequestGuard) {
  return client.get<ApiResponse<TeamAccountUsage>>(accountPath(USER_BASE, id, '/usage'), { isRequestCurrent, params })
}

export function listTeamAccountEvents(id: number, limit = 100, isRequestCurrent?: RequestGuard) {
  return client.get<ApiResponse<TeamAccountEventListResponse>>(accountPath(USER_BASE, id, '/events'), {
    isRequestCurrent, params: { limit },
  })
}

// Admin routes.

export function listAdminTeamAccounts() {
  return client.get<ApiResponse<TeamAccountListResponse>>(ADMIN_BASE)
}

export function createAdminTeamAccount(data: AdminTeamAccountCreateRequest) {
  return client.post<ApiResponse<TeamAccountSummary>>(ADMIN_BASE, data)
}

export function updateAdminTeamAccountGroups(id: number, groupIDs: number[]) {
  return client.put<ApiResponse<TeamAccountSummary>>(accountPath(ADMIN_BASE, id, '/groups'), {
    group_ids: groupIDs,
  })
}

export function getAdminTeamAccount(id: number, isRequestCurrent?: RequestGuard) {
  return client.get<ApiResponse<TeamAccountDetail>>(accountPath(ADMIN_BASE, id), ...options(isRequestCurrent))
}

export function revealAdminTeamAccountCredentials(id: number, isRequestCurrent?: RequestGuard) {
  return client.post<ApiResponse<TeamAccountCredentials>>(accountPath(ADMIN_BASE, id, '/credentials'), ...emptyPost(isRequestCurrent))
}

export function createAdminTeamAccountKey(id: number, data: TeamAccountKeyCreateRequest) {
  return client.post<ApiResponse<TeamAccountKeyCreationResponse>>(accountPath(ADMIN_BASE, id, '/keys'), data)
}

export function revokeAdminTeamAccountKey(id: number, keyID: number) {
  return client.post<ApiResponse<TeamAccountKeyRevokeResponse>>(
    accountPath(ADMIN_BASE, id, `/keys/${keyID}/revoke`),
  )
}

export function addAdminTeamAccountManager(id: number, userID: number, isRequestCurrent?: RequestGuard) {
  return client.post<ApiResponse<TeamAccountManagerAddResponse>>(accountPath(ADMIN_BASE, id, '/managers'), {
    user_id: userID,
  }, ...options(isRequestCurrent))
}

export function removeAdminTeamAccountManager(id: number, userID: number, isRequestCurrent?: RequestGuard) {
  return client.delete<ApiResponse<TeamAccountManagerRemoveResponse>>(
    accountPath(ADMIN_BASE, id, `/managers/${userID}`),
    ...options(isRequestCurrent),
  )
}

export function transferAdminTeamAccount(id: number, newOwnerUserID: number, isRequestCurrent?: RequestGuard) {
  return client.post<ApiResponse<TeamAccountTransferResponse>>(accountPath(ADMIN_BASE, id, '/transfer'), {
    new_owner_user_id: newOwnerUserID,
  }, ...options(isRequestCurrent))
}

export function getAdminTeamAccountUsage(id: number, params?: TeamAccountUsageParams, isRequestCurrent?: RequestGuard) {
  return client.get<ApiResponse<TeamAccountUsage>>(accountPath(ADMIN_BASE, id, '/usage'), { isRequestCurrent, params })
}

export function listAdminTeamAccountEvents(id: number, limit = 100, isRequestCurrent?: RequestGuard) {
  return client.get<ApiResponse<TeamAccountEventListResponse>>(accountPath(ADMIN_BASE, id, '/events'), {
    isRequestCurrent, params: { limit },
  })
}

export function setAdminTeamAccountStatus(id: number, status: TeamAccountStatus) {
  const data: TeamAccountStatusRequest = { status }
  return client.post<ApiResponse<TeamAccountStatusResponse>>(accountPath(ADMIN_BASE, id, '/status'), data)
}

export interface TeamAccountUserOption {
  id: number
  username: string
  email: string
}

export function listTeamAccountUserOptions(id: number, q: string, purpose: 'manager' | 'transfer' = 'manager', isRequestCurrent?: RequestGuard) {
  return client.get<ApiResponse<{ items: TeamAccountUserOption[] }>>(
    accountPath(USER_BASE, id, '/user-options'),
    { isRequestCurrent, params: { q, purpose } },
  )
}

export function listAdminTeamAccountUserOptions(id: number, q: string, isRequestCurrent?: RequestGuard) {
  return client.get<ApiResponse<{ items: TeamAccountUserOption[] }>>(
    accountPath(ADMIN_BASE, id, '/user-options'),
    { isRequestCurrent, params: { q } },
  )
}
