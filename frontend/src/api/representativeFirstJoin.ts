import client from './client'
import type { ApiResponse } from '@/types'
import type { RepresentativeRelayGroup } from './representativeRelayAccounts'

export interface FirstJoinPreview {
  operation_key?: string
  user_id: number
  username: string
  group_name: string
  subscription: 'reuse' | 'missing' | 'inactive'
  fingerprint: string
}

export interface FirstJoinConfirmation {
  user_id: number
  fingerprint: string
  operation_key: string
}

export interface FirstJoinReceipt {
  operation_key: string
  status: 'completed' | 'rejected' | 'pending' | 'not_admitted'
}

function endpoint(group: RepresentativeRelayGroup) {
  return `/user/relay-accounts/groups/${group.group_id}/plan/first-join`
}

export async function previewFirstJoin(group: RepresentativeRelayGroup, query: string) {
  const response = await client.post<ApiResponse<FirstJoinPreview>>(`${endpoint(group)}/preview`, { query }, {
    params: { provider_id: group.provider_id },
  })
  return response.data.data
}

export async function confirmFirstJoin(group: RepresentativeRelayGroup, input: FirstJoinConfirmation) {
  const response = await client.post<ApiResponse<FirstJoinReceipt>>(`${endpoint(group)}/confirm`, input, {
    params: { provider_id: group.provider_id }, skipAuthReplay: true,
  })
  return response.data.data
}

export async function firstJoinReceipt(group: RepresentativeRelayGroup, operationKey: string) {
  const response = await client.get<ApiResponse<FirstJoinReceipt>>(`${endpoint(group)}/operations/${operationKey}`, {
    params: { provider_id: group.provider_id },
  })
  return response.data.data
}
