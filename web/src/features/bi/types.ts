/**
 * 经营分析语义层返回的指标数据块：列名、二维行数据与口径元信息。
 */
export interface MetricBlock {
  columns: string[]
  rows: unknown[][]
  name?: string
  unit?: string
  level?: number
  description?: string
  meta?: { row_count?: number; elapsed_ms?: number; level?: number; metric_key?: string }
}
