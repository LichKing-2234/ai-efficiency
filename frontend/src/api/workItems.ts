import client from './client'
import type { ApiResponse, WorkItemCounts } from '@/types'

export function getWorkItemCounts(options: { deferAccess?: boolean } = {}) {
  if (options.deferAccess) {
    return client.get<ApiResponse<WorkItemCounts>>('/work-items/counts', { params: { defer_ai_access: true } })
  }
  return client.get<ApiResponse<WorkItemCounts>>('/work-items/counts')
}
