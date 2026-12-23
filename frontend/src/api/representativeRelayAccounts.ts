import client from './client'
import type { ApiResponse } from '@/types'
import type { RelayPlanningAccountConfiguration } from './relayPlanning'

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
  create_api_key_account: boolean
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

export interface RepresentativeRelayAccountDetail {
  account_id: number
  name: string
  schedulable: boolean
  configuration: RelayPlanningAccountConfiguration
  reset_credits_available: number | null
}

export async function getRepresentativeRelayAccountDetail(group: RepresentativeRelayGroup, accountID: number) {
  const response = await client.get<ApiResponse<RepresentativeRelayAccountDetail>>(
    `${path}/groups/${group.group_id}/accounts/${accountID}`,
    { params: { provider_id: group.provider_id } },
  )
  return response.data.data ?? null
}

export function createRepresentativeRelayAccount(group: RepresentativeRelayGroup, name: string, apiKey: string) {
  return client.post(`${path}/groups/${group.group_id}/accounts`, { name, api_key: apiKey }, {
    params: { provider_id: group.provider_id },
  })
}

export interface RepresentativeAccountCreateInput {
  name: string
  api_key: string
}

export interface RepresentativeAccountCreateResult {
  status: 'created' | 'rejected' | 'unverified' | 'not_attempted'
  account_id?: number
}

export async function createRepresentativeRelayAccounts(group: RepresentativeRelayGroup, accounts: RepresentativeAccountCreateInput[]) {
  const response = await client.post<ApiResponse<RepresentativeAccountCreateResult[]>>(
    `${path}/groups/${group.group_id}/accounts/batch`, { accounts }, {
      params: { provider_id: group.provider_id },
    },
  )
  return response.data.data ?? []
}
