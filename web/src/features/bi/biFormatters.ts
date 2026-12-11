import type { MetricBlock } from './types'

/**
 * 数据中心指标数据块（含完整口径元信息）。
 */
export type BiMetricBlock = MetricBlock & {
  name: string
  unit: string
  level: number
  description: string
  meta: { row_count: number; elapsed_ms: number; level: number; metric_key: string }
}

/**
 * 品类经营贡献汇总条目。
 */
export type CategorySummaryItem = {
  category: string
  gsv: number
  gross_profit: number | null
}

/**
 * 经营总览看板接口返回的完整快照数据。
 */
export type BoardData = {
  days?: number
  latest_order_at?: string | null
  generated_at?: string
  cards: {
    gsv_30d: number | null
    orders_30d: number | null
    gross_profit_30d: number | null
    low_stock: number | null
    aftersales_count?: number | null
    worst_refund_channel?: { channel: string; rate: number }
    avg_refund_rate?: number
  }
  trend: BiMetricBlock | null
  channel_gsv: Record<string, number> | null
  category_summary?: CategorySummaryItem[] | null
  refund_rate: BiMetricBlock | null
  aftersales: BiMetricBlock | null
  low_stock: BiMetricBlock | null
  gross_profit: BiMetricBlock | null
}

/**
 * 指标智能问数对话消息结构。
 */
export type BiMessage = {
  role: 'user' | 'system'
  text?: string
  pending?: boolean
  denied?: boolean
  stage?: string
  progress?: number
  data?: BiMetricBlock & { metric_name: string }
}

/**
 * 核心经营 KPI 卡片展示条目。
 */
export interface BiKpiCard {
  label: string
  badge: string
  value: string
  unit: string
  sub: string
  tone?: string
}

/**
 * 指标查询结果原始列名到企业中文标题的映射表。
 */
export const COLUMN_LABEL_MAP: Record<string, string> = {
  channel_name: '销售渠道',
  category: '商品品类',
  status: '订单状态',
  type: '售后类型',
  reason: '售后原因',
  warehouse: '仓储中心',
  day: '统计日期',
}

/**
 * 指标明细值中英文枚举翻译映射表。
 */
export const VALUE_LABEL_MAP: Record<string, string> = {
  refund: '仅退款',
  return: '退货退款',
  exchange: '换新',
  pending: '待付款',
  paid: '已付款',
  shipped: '已发货',
  delivered: '已签收',
  completed: '已完成',
  cancelled: '已取消',
  refunded: '已退款',
  resolved: '已结案',
  approved: '已审核',
  rejected: '已驳回',
}

/**
 * 看板顶部统计周期快捷切换选项。
 */
export const periodOptions = [
  { days: 7, label: '近 7 日' },
  { days: 30, label: '近 30 日' },
  { days: 90, label: '近 90 日' },
]

/**
 * 指标智能问数欢迎区预设快捷提问列表。
 */
export const quickQuestions = [
  '近30天退货率最高的渠道是哪个？',
  '天猫近30天成交金额是多少？',
  '近14天每日成交趋势',
  '近30天毛利情况',
  '各仓库存预警情况',
]

/**
 * 判断指标数据块是否包含有效数据行。
 * @param block - 指标数据块，允许为空。
 * @returns 至少存在一行数据时返回 true。
 */
export function hasRows(block: MetricBlock | null | undefined): boolean {
  return Boolean(block && block.rows && block.rows.length > 0)
}

/**
 * 金额格式化：万级换算为"万"单位，缺失显示占位符。
 * @param v - 金额数值（元），允许为空。
 * @returns 人类可读的金额字符串。
 */
export function fmtMoney(v: number | null | undefined): string {
  if (v === null || v === undefined) return '—'
  return v >= 10000
    ? (v / 10000).toFixed(2) + ' 万'
    : v.toLocaleString('zh-CN', { minimumFractionDigits: 0, maximumFractionDigits: 2 })
}

/**
 * 表格明细金额格式化：保留两位小数且带千分位。
 * @param v - 金额数值（元）。
 * @returns 带千分位的精确金额字符串。
 */
export function fmtExactMoney(v: number): string {
  return v.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

/**
 * 整数格式化：千分位显示，缺失显示占位符。
 * @param v - 数值，允许为空。
 * @returns 人类可读的整数字符串。
 */
export function fmtNum(v: number | null | undefined): string {
  return v === null || v === undefined ? '—' : Math.round(v).toLocaleString('zh-CN')
}

/**
 * 映射指标原始字段名为企业中文列标题。
 * @param col - 后端返回的列名。
 * @param unit - 指标计量单位。
 * @returns 企业级中文列标题。
 */
export function columnLabel(col: string, unit: string): string {
  if (col === 'value') return unit ? `指标数值（${unit}）` : '指标数值'
  return COLUMN_LABEL_MAP[col] || col
}

/**
 * 表格行转对象（列下标字符串作 prop）。
 * @param d - 指标数据块，rows 为二维数组。
 * @returns 以列下标字符串为键的行对象数组。
 */
export function tableRows(d: MetricBlock): Record<string, unknown>[] {
  return d.rows.map((r) => Object.fromEntries(r.map((v, i) => [String(i), v])))
}

/**
 * 表格单元格格式化：翻译状态与类型枚举，万级数值换算为"万"单位。
 * @param _row - 当前行数据（保留 el-table 签名）。
 * @param _col - 当前列定义（保留 el-table 签名）。
 * @param cellValue - 单元格原始值。
 * @returns 面向企业用户的展示字符串。
 */
export function cellFormatter(
  _row: Record<string, unknown>,
  _col: unknown,
  cellValue: unknown,
): string {
  if (typeof cellValue === 'number') {
    if (Math.abs(cellValue) >= 10000) return (cellValue / 10000).toFixed(2) + ' 万'
    return cellValue.toLocaleString('zh-CN')
  }
  if (cellValue === null || cellValue === undefined) return '—'
  const text = String(cellValue)
  return VALUE_LABEL_MAP[text] || text
}

/**
 * 金额悬浮提示：千分位展示成交额并附加单位。
 * @param v - 金额数值（元）。
 * @returns 千分位字符串（含"元"）。
 */
export function currencyTooltipValue(v: number): string {
  return v?.toLocaleString('zh-CN') + ' 元'
}

/**
 * 渠道条形图数值标签：千分位展示。
 * @param p - 数据项包装对象。
 * @param p.value - 数值。
 * @returns 千分位字符串。
 */
export function channelBarLabel(p: { value: number }): string {
  return p.value.toLocaleString('zh-CN')
}

/**
 * 退货率悬浮提示：附加百分号。
 * @param v - 百分比数值。
 * @returns 含"%"的字符串。
 */
export function refundTooltipValue(v: number): string {
  return v + '%'
}
