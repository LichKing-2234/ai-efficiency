// Read state of a mapping that is warmed while a member is dragged over it.
// The plan stays uninstalled until the member is dropped on a ready mapping.
export interface MappingLoadState {
  status: 'loading' | 'ready' | 'failed' | 'blocked'
  message?: string
}
