import client from './client'
import type { ApiResponse, TeamAccountListResponse } from '@/types'

// The personal dashboard only needs this list to decide whether to show the team tab.
export const USER_BASE = '/user/team-accounts'

export function listTeamAccounts() {
  return client.get<ApiResponse<TeamAccountListResponse>>(USER_BASE)
}
