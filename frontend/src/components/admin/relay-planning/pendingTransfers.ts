import type { RelayPlanningAccount } from '@/api/relayPlanning'

export interface PendingMemberTransfer {
  id: string
  mode: 'copy' | 'move'
  userID: number
  userName: string
  sourceMappingID: number
  sourceMappingName: string
  sourceGroupIndex: number
  sourceGroupName: string
  targetMappingID: number
  targetMappingName: string
  targetGroupIndex: number
  targetGroupID: number
  targetGroupName: string
}

export type PendingMemberTransferPayload = Omit<PendingMemberTransfer, 'id'>

export interface PendingMemberRetarget {
  id: string
  cancel?: boolean
  targetMappingID?: number
  targetMappingName?: string
  targetGroupIndex?: number
  targetGroupID?: number
  targetGroupName?: string
}

export interface PendingAccountTransfer {
  id: string
  mode: 'copy' | 'move'
  accountID: number
  accountName: string
  account: RelayPlanningAccount
  mappingID: number
  mappingName: string
  sourceGroupIndex: number
  sourceGroupName: string
  targetGroupIndex: number
  targetGroupID: number
  targetGroupName: string
}

export type PendingAccountTransferPayload = Omit<PendingAccountTransfer, 'id'>

export interface PendingAccountRetarget {
  id: string
  cancel?: boolean
  targetGroupIndex?: number
  targetGroupID?: number
  targetGroupName?: string
}
