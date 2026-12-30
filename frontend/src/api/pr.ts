import client from './client'
import type { ApiResponse, PRListSummary, PRRecord, PRSyncJob } from '@/types'

export function listPRs(repoId: number, params?: { status?: string; limit?: number; offset?: number; months?: number }) {
  return client.get<ApiResponse<{ items: PRRecord[]; total: number; summary?: PRListSummary }>>(`/repos/${repoId}/prs`, { params })
}

export function getPR(prId: number) {
  return client.get<ApiResponse<PRRecord>>(`/prs/${prId}`)
}

export interface PRSyncStartReceipt {
  job_id: number
  repo_config_id?: number
  status: string
  phase: string
  reused?: boolean
}

export function syncPRs(repoId: number, isRequestCurrent?: () => boolean) {
  return client.post<ApiResponse<PRSyncStartReceipt>>(`/repos/${repoId}/sync-prs`, undefined, {
    skipAuthReplay: true, isRequestCurrent,
  })
}

export function restartPRSyncJob(repoId: number, jobId: number, updatedAt: string, isRequestCurrent: () => boolean) {
  return client.post<ApiResponse<PRSyncStartReceipt>>(`/repos/${repoId}/pr-sync-job/restart`, {
    job_id: jobId, expected_updated_at: updatedAt, confirm: true,
  }, { skipAuthReplay: true, isRequestCurrent })
}

export function getPRSyncJob(jobId: number) {
  return client.get<ApiResponse<PRSyncJob>>(`/pr-sync-jobs/${jobId}`)
}

export function getLatestPRSyncJob(repoId: number) {
  return client.get<ApiResponse<PRSyncJob | null>>(`/repos/${repoId}/pr-sync-job/latest`)
}

export function settlePR(prId: number) {
  return client.post<ApiResponse<{ attribution_status: string }>>(`/prs/${prId}/settle`)
}

export function refreshPRUsage(prId: number) {
  return client.post<ApiResponse<PRRecord>>(`/prs/${prId}/refresh-usage`)
}
