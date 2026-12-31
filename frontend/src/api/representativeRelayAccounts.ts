import client from './client'
import { captureSessionOwner } from '@/auth/browserSession'
import type { ApiResponse } from '@/types'
import type { RelayPlanningAccountConfiguration } from './relayPlanning'

const path = '/user/relay-accounts'
let pendingOptions: {
  current: () => boolean
  result: Promise<RepresentativeRelayGroup[]>
} | undefined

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

export async function listRepresentativeRelayGroups(viewActive?: () => boolean) {
  // The page, sidebar and drawer can mount during the same read. Never
  // keep settled grants or let a late reply clear a replacement session.
  if (pendingOptions?.current()) return pendingOptions.result
  const ownsSession = captureSessionOwner()
  const current = () => ownsSession() && (viewActive?.() ?? true)
  const result = client.get<ApiResponse<RepresentativeRelayGroup[]>>(`${path}/options`, {
    isRequestCurrent: current,
  }).then(({ data }) => {
    if (!current()) throw new Error('Representative options are no longer current')
    // Only a successful list can establish a grant change. A missing body
    // must not be interpreted as a confirmed empty list.
    if (!Array.isArray(data.data) || data.data.some(row =>
      !row?.provider_id || !row.group_id || !row.platform?.trim())) {
      throw new Error('Missing representative group options')
    }
    return data.data
  }).finally(() => {
    if (pendingOptions?.current === current) pendingOptions = undefined
  })
  pendingOptions = { current, result }
  return result
}

export async function getRepresentativeRelayPool(group: RepresentativeRelayGroup) {
  const response = await client.get<ApiResponse<RepresentativeRelayPool>>(`${path}/groups/${group.group_id}`, {
    params: { provider_id: group.provider_id },
  })
  return response.data.data ?? null
}

export interface RepresentativeRelayPlan extends RepresentativeRelayPool {
  planned_members: Array<{ user_id: number; username: string }>
  rename_available: boolean
}

export interface RepresentativeRenamePreview {
  group_id: string
  current_name: string
  new_name: string
  fingerprint: string
}

export async function getRepresentativeRelayPlan(group: RepresentativeRelayGroup) {
  const response = await client.get<ApiResponse<RepresentativeRelayPlan>>(`${path}/groups/${group.group_id}/plan`, {
    params: { provider_id: group.provider_id },
  })
  return response.data.data ?? null
}

export async function previewRepresentativeRelayRename(group: RepresentativeRelayGroup, name: string) {
  const response = await client.post<ApiResponse<RepresentativeRenamePreview>>(
    `${path}/groups/${group.group_id}/plan/rename/preview`, { name }, { params: { provider_id: group.provider_id } },
  )
  return response.data.data
}

export function confirmRepresentativeRelayRename(group: RepresentativeRelayGroup, preview: RepresentativeRenamePreview, operationKey: string) {
  return client.post(`${path}/groups/${group.group_id}/plan/rename/confirm`, {
    name: preview.new_name, fingerprint: preview.fingerprint, operation_key: operationKey,
  }, { params: { provider_id: group.provider_id }, skipAuthReplay: true })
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
