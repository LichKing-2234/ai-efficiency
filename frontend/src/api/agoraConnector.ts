import client from './client'
import type { ApiResponse } from '@/types'

export interface AgoraGrantStatus {
  eligible: boolean
  active: boolean
  expires_at?: string
}

interface AgoraIssuedGrant {
  token: string
  expires_at: string
}

const path = '/user/connections/agora'

export function getAgoraGrant(isRequestCurrent: () => boolean) {
  return client.get<ApiResponse<AgoraGrantStatus>>(path, { isRequestCurrent })
}

export function issueAgoraGrant(isRequestCurrent: () => boolean) {
  return client.put<ApiResponse<AgoraIssuedGrant>>(path, undefined, { isRequestCurrent, skipAuthReplay: true })
}

export function revokeAgoraGrant(isRequestCurrent: () => boolean) {
  return client.delete(path, { isRequestCurrent, skipAuthReplay: true })
}
