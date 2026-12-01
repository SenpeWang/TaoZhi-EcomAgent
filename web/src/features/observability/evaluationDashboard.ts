import type { EvaluationTrendItem, EvaluationTrends } from './evaluationTypes'

/**
 * 结果页状态色：绿为正常、琥珀为关注、红为阻断、灰为无数据。
 */
export type DashboardTone = 'success' | 'warning' | 'danger' | 'neutral'

/**
 * 结果页首屏结论：一句话状态与补充说明。
 */
export interface DashboardHeadline {
  tone: DashboardTone
  label: string
  detail: string
}

/**
 * 取当前筛选范围内最新的批次。
 * @param trends - 服务端返回的趋势数据。
 * @returns 最新批次；无批次时返回 null。
 */
export function latestTrendItem(trends: EvaluationTrends | null): EvaluationTrendItem | null {
  return trends?.items.at(-1) ?? null
}

/**
 * 按最新批次的硬性门禁与相对基线差值生成首屏结论。
 * @param latest - 最新批次。
 * @returns 结论色调、标题与补充说明。
 */
export function dashboardHeadline(latest: EvaluationTrendItem | null): DashboardHeadline {
  if (!latest) {
    return { tone: 'neutral', label: '暂无批次', detail: '当前筛选范围内还没有评测批次' }
  }
  if (!latest.gate_passed) {
    return { tone: 'danger', label: '门禁阻断', detail: '最新批次未通过硬性门禁' }
  }
  if (latest.pass_rate_delta !== null && latest.pass_rate_delta < 0) {
    return { tone: 'warning', label: '低于基线', detail: '最新批次通过率低于当前基线' }
  }
  return { tone: 'success', label: '门禁通过', detail: '最新批次不低于当前基线' }
}

/**
 * 取趋势窗口内的最后若干批次。
 * @param items - 按时间升序排列的批次。
 * @param limit - 窗口大小。
 * @returns 窗口内的批次序列。
 */
export function trendWindowItems(
  items: EvaluationTrendItem[],
  limit: number,
): EvaluationTrendItem[] {
  if (limit <= 0) return []
  return items.slice(Math.max(items.length - limit, 0))
}

/**
 * 格式化 0 到 1 的通过率。
 * @param value - 比例值。
 * @returns 百分比文本或缺失占位。
 */
export function formatPassRate(value: number | null): string {
  return value === null || !Number.isFinite(value) ? '—' : (value * 100).toFixed(1) + '%'
}

/**
 * 格式化相对基线的百分点差值。
 * @param value - 0 到 1 之间的差值。
 * @returns 带符号的百分点文本或缺失占位。
 */
export function formatPointDelta(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return '—'
  return (value > 0 ? '+' : '') + (value * 100).toFixed(1) + 'pp'
}

/**
 * 按差值正负给出展示色调。
 * @param value - 0 到 1 之间的差值。
 * @returns 改善、恶化或持平。
 */
export function deltaTone(value: number | null): 'up' | 'down' | 'flat' {
  if (value === null || !Number.isFinite(value) || value === 0) return 'flat'
  return value > 0 ? 'up' : 'down'
}
