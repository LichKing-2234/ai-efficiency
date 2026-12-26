import client from './client'
import type {
  AdminAssignSubscriptionRequest,
  AdminAssignSubscriptionResponse,
  AdminCreateOrgAccountRequest,
  AdminCreateOrgAccountResponse,
  AdminDepartmentChildrenResponse,
  AdminDepartmentOptionsResponse,
  AdminDisableUserAccessRequest,
  AdminDisableUserAccessResponse,
  AdminManageSubscriptionsRequest,
  AdminManageSubscriptionsResponse,
  AdminUserDepartmentsResponse,
  AdminRelayPasswordRevealResponse,
  AdminSubscriptionJob,
  AdminSubscriptionJobPreview,
  AdminSubscriptionOptionsResponse,
  AdminUsersListResponse,
  ApiResponse,
} from '@/types'

export interface AdminUsersListParams {
  q?: string
  department_id?: string
  access_status?: string
  page?: number
  page_size?: number
}

export interface AdminDepartmentOptionsParams {
  q?: string
  selected_id?: string
  page?: number
  page_size?: number
}

export interface AdminDepartmentChildrenParams {
  parent_department_id?: string
  page?: number
  page_size?: number
}

export function listAdminUsers(params: AdminUsersListParams) {
  return client.get<ApiResponse<AdminUsersListResponse>>('/admin/users', { params })
}

export function listAdminUserDepartments() {
  return client.get<ApiResponse<AdminUserDepartmentsResponse>>('/admin/users/departments')
}

export function listAdminUserDepartmentOptions(params: AdminDepartmentOptionsParams) {
  return client.get<ApiResponse<AdminDepartmentOptionsResponse>>('/admin/users/department-options', { params })
}

export function listAdminUserDepartmentChildren(params: AdminDepartmentChildrenParams) {
  return client.get<ApiResponse<AdminDepartmentChildrenResponse>>('/admin/users/department-children', { params })
}

export function listAdminUserSubscriptionOptions(scope?: 'relay-accounts') {
  return client.get<ApiResponse<AdminSubscriptionOptionsResponse>>('/admin/users/subscription-options', {
    params: scope ? { scope } : undefined,
  })
}

export function assignAdminUserSubscription(id: number, data: AdminAssignSubscriptionRequest) {
  return client.post<ApiResponse<AdminAssignSubscriptionResponse>>(`/admin/users/${id}/subscriptions`, data)
}

export function disableAdminUserAccess(id: number, data: AdminDisableUserAccessRequest) {
  return client.post<ApiResponse<AdminDisableUserAccessResponse>>(`/admin/users/${id}/disable-access`, data)
}

export function manageAdminUserSubscriptions(data: AdminManageSubscriptionsRequest) {
  return client.post<ApiResponse<AdminManageSubscriptionsResponse>>('/admin/users/subscriptions/batch', data)
}

export function previewAdminUserSubscriptionJob(data: AdminManageSubscriptionsRequest) {
  return client.post<ApiResponse<AdminSubscriptionJobPreview>>('/admin/users/subscription-jobs/preview', data)
}

export function startAdminUserSubscriptionJob(data: AdminManageSubscriptionsRequest & { reviewed_revision: string }) {
  return client.post<ApiResponse<AdminSubscriptionJob>>('/admin/users/subscription-jobs', data)
}

export function getAdminUserSubscriptionJob(id: number) {
  return client.get<ApiResponse<AdminSubscriptionJob>>(`/admin/users/subscription-jobs/${id}`)
}

export function getLatestAdminUserSubscriptionJob() {
  return client.get<ApiResponse<AdminSubscriptionJob | null>>('/admin/users/subscription-jobs/latest')
}

export function revealAdminUserRelayPassword(id: number) {
  return client.post<ApiResponse<AdminRelayPasswordRevealResponse>>(`/admin/users/${id}/relay-password/reveal`)
}

export function createAdminOrgAccount(data: AdminCreateOrgAccountRequest) {
  return client.post<ApiResponse<AdminCreateOrgAccountResponse>>('/admin/users/org-accounts', data)
}
