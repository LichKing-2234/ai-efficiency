import { computed } from 'vue'
import { useI18n } from '@/i18n'

const zh = {
  pool: '号池', choose: '选择号池', noPools: '你当前没有可查看的号池。', loading: '加载中…', retry: '重试', refresh: '刷新',
  unavailable: '号池数据加载失败。', denied: '号池成员或访问权限已变更，请重新加载。', tooLarge: '该号池人数超出支持范围。', range: '请选择不超过 30 天的区间。',
  count: '号池成员', tokens: 'Token', cost: '金额', tokenShare: 'Token 占比', costShare: '金额占比',
  poolTokens: '号池 Token 总量', poolCost: '号池总金额', used: '人有消耗', me: '我', my: '我的用量',
  ranking: '区间排名', rank: '排名', name: '成员', byTokens: '按 Token', byCost: '按金额', search: '搜索成员', none: '没有匹配的成员',
  trend: '消耗趋势', total: '全池', compare: '对比', compareHint: '勾选排名中的成员查看趋势，最多同时对比 5 人。',
  info: '排名仅列出当前成员。占比按全池计算，包含区间内已离池成员的消耗。金额为实际计费金额（USD）。',
  stale: '部分时段的成员与全池数据尚未同步，占比暂缺。', clock: 'Relay 时间', dst: '所选结束日有夏令时切换，Relay 从当天零点起统计 24 小时。',
  hourly: '按小时', daily: '按天', shareHint: '占比以各时段的全池消耗为分母。', empty: '所选区间无消耗记录。',
  seriesError: '部分趋势未加载', noRanking: '排名加载失败。', noTrend: '趋势加载失败。', select: '请勾选要对比的成员。',
  prev: '上一页', next: '下一页', totalRows: '人', you: '本人', remove: '取消对比',
}
const en: Record<keyof typeof zh, string> = {
  pool: 'Pool', choose: 'Select a pool', noPools: 'No pools available to you.', loading: 'Loading…', retry: 'Retry', refresh: 'Refresh',
  unavailable: 'Could not load pool usage.', denied: 'Membership or access changed. Reload your pools.', tooLarge: 'This pool has too many members.', range: 'Choose a range of up to 30 days.',
  count: 'Pool members', tokens: 'Tokens', cost: 'Cost', tokenShare: 'Token share', costShare: 'Cost share',
  poolTokens: 'Total pool tokens', poolCost: 'Total pool cost', used: 'with usage', me: 'Me', my: 'My usage',
  ranking: 'Period ranking', rank: 'Rank', name: 'Member', byTokens: 'By tokens', byCost: 'By cost', search: 'Find a member', none: 'No matching members.',
  trend: 'Usage trends', total: 'Pool total', compare: 'Compare', compareHint: 'Select up to 5 members in the ranking to compare their trends.',
  info: 'Rankings list current members. Shares include all usage in the pool, including past members. Costs are actual charges in USD.',
  stale: 'Some shares are unavailable while member and pool totals are out of sync.', clock: 'Relay time', dst: 'Clocks change on the selected end date. Relay includes 24 hours from midnight on that day.',
  hourly: 'Hourly', daily: 'Daily', shareHint: 'Each share uses the full pool total for that time period.', empty: 'No usage in this range.',
  seriesError: 'Some trends could not be loaded', noRanking: 'Could not load rankings.', noTrend: 'Could not load trends.', select: 'Select members to compare.',
  prev: 'Previous', next: 'Next', totalRows: 'members', you: 'You', remove: 'Remove from chart',
}
export const poolUsageMessages = { 'zh-CN': zh, 'en-US': en }

export function usePoolText() {
  const { locale } = useI18n()
  return computed(() => poolUsageMessages[locale.value])
}
