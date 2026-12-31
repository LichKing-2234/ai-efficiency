import client from './client'
import type { ApiResponse } from '@/types'

export interface AccountWorkspaceGroup {
  provider_id: number
  group_id: number
  name: string
  platform: string
  department_name?: string
  mapping_id?: number
}

export interface AccountWorkspaceBinding extends AccountWorkspaceGroup {
  priority: number
  manageable: boolean
}

export interface AccountWorkspaceAccount {
  provider_id: number
  provider_name: string
  account_id: number
  name: string
  display_email?: string
  platform: string
  type: string
  status: string
  schedulable: boolean
  current_groups: AccountWorkspaceBinding[]
  manageable_groups: AccountWorkspaceGroup[]
  binding_status: string
}

export interface AccountWorkspacePage {
  items: AccountWorkspaceAccount[]
  total: number
  page: number
  page_size: number
}

export interface AccountBindingPreview {
  account: AccountWorkspaceAccount
  current_groups: AccountWorkspaceBinding[]
  added_groups: AccountWorkspaceGroup[]
  removed_groups: AccountWorkspaceGroup[]
  preserved_groups: AccountWorkspaceBinding[]
  risk_status?: string
  fingerprint: string
  revision: string
}

export interface AccountBindingResult {
  account: AccountWorkspaceAccount
  confirmed: boolean
  fingerprint: string
  revision: string
}

function base(admin: boolean) {
  return admin ? '/admin/relay-accounts' : '/user/relay-accounts/workspace'
}

export async function listAccountWorkspaceAccounts(admin: boolean, params: {
  provider_id?: number
  platform?: string
  type?: string
  status?: string
  q?: string
  page?: number
  page_size?: number
}) {
  const response = await client.get<ApiResponse<AccountWorkspacePage>>(`${base(admin)}/accounts`, { params })
  return response.data.data ?? { items: [], total: 0, page: 1, page_size: 50 }
}

export async function previewAccountBinding(admin: boolean, accountID: number, data: { provider_id: number; group_ids: number[] }) {
  const response = await client.post<ApiResponse<AccountBindingPreview>>(`${base(admin)}/accounts/${accountID}/binding/preview`, data)
  return response.data.data ?? null
}

export async function confirmAccountBinding(admin: boolean, accountID: number, data: {
  provider_id: number
  group_ids: number[]
  expected_fingerprint: string
  expected_revision: string
}) {
  const response = await client.post<ApiResponse<AccountBindingResult>>(`${base(admin)}/accounts/${accountID}/binding/confirm`, data, { skipAuthReplay: true })
  return response.data.data ?? null
}
