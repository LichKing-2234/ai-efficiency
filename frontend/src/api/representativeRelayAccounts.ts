import client from './client'
import type { ApiResponse } from '@/types'

const path = '/user/relay-accounts'

export interface RepresentativeRelayGroup {
  provider_id: number
  provider_name: string
  group_id: string
  platform: string
  department_name: string
}

export interface RepresentativeRelayAccount {
  id: number
  name: string
  type: string
  status: string
  attached: boolean
  desired: boolean
}

export interface RepresentativeRelayPool {
  group_name: string
  revision: string
  editable: boolean
  accounts: RepresentativeRelayAccount[]
}

export async function listRepresentativeRelayGroups() {
  const response = await client.get<ApiResponse<RepresentativeRelayGroup[]>>(`${path}/options`)
  return response.data.data ?? []
}

export async function getRepresentativeRelayPool(group: RepresentativeRelayGroup) {
  const response = await client.get<ApiResponse<RepresentativeRelayPool>>(`${path}/groups/${group.group_id}`, {
    params: { provider_id: group.provider_id },
  })
  return response.data.data ?? null
}

export function saveRepresentativeRelayDraft(group: RepresentativeRelayGroup, revision: string, accountIDs: number[]) {
  return client.put(`${path}/groups/${group.group_id}/draft`, { revision, account_ids: accountIDs }, {
    params: { provider_id: group.provider_id },
  })
}
