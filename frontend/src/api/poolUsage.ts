import client from './client'
import type { ApiResponse, TeamUsageOverviewParams } from '@/types'

export interface PoolOption { group_id: number; name: string; platform: string }
export interface Consumption { total_tokens: number; actual_cost: number }
export interface PoolMember extends Consumption { user_id: number; display_name: string; is_self: boolean }
export interface Ranking extends Consumption { items: PoolMember[] }
export interface PoolPoint extends Consumption { date: string }
export interface WindowParams extends Required<TeamUsageOverviewParams> { group_id: number }

async function read<T>(route: string, signal: AbortSignal, params?: WindowParams) {
  const { data } = await client.get<ApiResponse<T>>('/user/pool-usage/' + route, { params, signal, timeout: 40000 })
  if (!data.data) throw new Error('Missing pool response')
  return data.data
}

export async function pools(signal: AbortSignal) {
  return (await read<{ items: PoolOption[] }>('pools', signal)).items
}
export function ranking(params: WindowParams, signal: AbortSignal) {
  return read<Ranking>('ranking', signal, params)
}
export async function trend(params: WindowParams & { user_id?: number }, signal: AbortSignal) {
  return (await read<{ items: PoolPoint[] }>('trend', signal, params)).items
}
