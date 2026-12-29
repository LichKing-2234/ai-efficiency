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
  group_priority?: number
}

export interface RepresentativeRelayPool {
  group_name: string
  revision: string
  editable: boolean
  accounts: RepresentativeRelayAccount[]
  create_api_key_account: boolean
  preview_account_pool?: boolean
  pending_pool_operation?: string
}

export async function listRepresentativeRelayGroups() {
  const response = await client.get<ApiResponse<RepresentativeRelayGroup[]>>(`${path}/options`)
  return response.data.data ?? []
}

export interface RepresentativeRelayNavigation {
  has_groups: boolean
  has_pending_operations?: boolean
}

export async function getRepresentativeRelayNavigation() {
  const response = await client.get<ApiResponse<RepresentativeRelayNavigation>>(`${path}/navigation`)
  return response.data.data ?? { has_groups: false }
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

export interface RepresentativePoolChange {
  account_id: number
  group_id: string
  priority: number | null
  remove?: true
}

export interface RepresentativePoolPreview {
  operation_key: string
  expires_at: string
  binding: string
  can_confirm?: boolean
  changes: Array<{
    account_id: number
    account_name: string
    group_id: string
    group_name: string
    before: number | null
    after: number | null
  }>
}

export async function previewRepresentativeAccountPool(group: RepresentativeRelayGroup, changes: RepresentativePoolChange[]) {
  const response = await client.post<ApiResponse<RepresentativePoolPreview>>(
    `${path}/groups/${group.group_id}/pool/preview`, { changes }, { params: { provider_id: group.provider_id } },
  )
  return response.data.data ?? null
}

export function confirmRepresentativeAccountPool(group: RepresentativeRelayGroup, changes: RepresentativePoolChange[], preview: RepresentativePoolPreview) {
  const { operation_key, expires_at, binding } = preview
  return client.post(`${path}/groups/${group.group_id}/pool/confirm`, {
    changes, review: { operation_key, expires_at, binding },
  }, { params: { provider_id: group.provider_id }, skipAuthReplay: true })
}

export interface PendingRepresentativePoolOperation {
  operation_key: string
}

export async function listPendingRepresentativePoolOperations() {
  const response = await client.get<ApiResponse<PendingRepresentativePoolOperation[]>>(`${path}/pool/operations`)
  return response.data.data ?? []
}

export async function getRepresentativePoolOperation(operationKey: string) {
  const response = await client.get<ApiResponse<{ status: 'committed' | 'rejected' | 'unknown' }>>(
    `${path}/pool/operations/${encodeURIComponent(operationKey)}`,
  )
  return response.data.data?.status ?? 'unknown'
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
