export type Metric = 'total_tokens' | 'actual_cost'
export const colors = ['#2675de','#089c83','#915bd6','#e78a25','#d44a6c']
export const count = new Intl.NumberFormat('en-US')
const dollars = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', minimumFractionDigits: 2, maximumFractionDigits: 4 })
export function money(n: number) {
  return n > 0 && n < 0.0001 ? '<$0.0001' : dollars.format(n)
}
export function ratio(n: number, total: number) {
  return total > 0 ? n / total * 100 : null
}
export function percent(n: number | null) {
  if (n === null) return '—'
  return n > 0 && n < 0.01 ? '<0.01%' : Number(n.toFixed(2)) + '%'
}
