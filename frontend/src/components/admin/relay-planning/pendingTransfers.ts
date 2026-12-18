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
