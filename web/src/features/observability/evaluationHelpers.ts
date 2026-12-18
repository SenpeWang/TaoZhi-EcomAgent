import { downloadSameOriginFile } from '../../shared/browser'
import { isRecord } from '../../shared/response'
import {
  evaluationAuditActions,
  type EvaluationAuditAction,
  type EvaluationDataset,
  type EvaluationKind,
  type EvaluationMetricSpec,
  type EvaluationScope,
} from './evaluationTypes'

const CORE_METRIC_COUNT = 5

/**
 * 指标达标语义状态。
 */
export type MetricTone = 'good' | 'warn' | 'bad' | 'neutral'

/**
 * 按维度分组后的指标卡片集合。
 */
export interface MetricGroupSection {
  group: string
  items: RunMetricCard[]
}

/**
 * 批次详情指标卡数据：指标定义与当前批次取值。
 */
export interface RunMetricCard {
  spec: EvaluationMetricSpec
  value: number | null
}

/**
 * 按指标目录顺序挑选核心指标：优先比例/得分类，不足时回退原始顺序。
 * @param specs - 当前口径的指标定义。
 * @returns 最多 5 个核心指标定义。
 */
export function selectCoreMetrics(specs: EvaluationMetricSpec[]): EvaluationMetricSpec[] {
  const preferred = specs.filter(
    (spec) => spec.unit === 'ratio' || spec.unit === 'percent' || spec.unit === 'score',
  )
  const source = preferred.length ? preferred : specs
  return source.slice(0, CORE_METRIC_COUNT)
}

/**
 * 为评测批次列表挑选最易扫读的核心列（显式纳入 P95 延迟）。
 * @param specs - 当前口径的指标定义。
 * @param evalKind - 评测体系（rag 或 agent）。
 * @returns 最多 4 列高频关注指标定义。
 */
export function selectTableMetrics(
  specs: EvaluationMetricSpec[],
  evalKind?: EvaluationKind,
): EvaluationMetricSpec[] {
  const preferredKeys =
    evalKind === 'rag'
      ? [
          'generation.faithfulness',
          'generation.answer_relevance',
          'retrieval.recall@8',
          'latency.p95',
        ]
      : ['task_completion', 'required_tool_coverage', 'reference_fact_coverage', 'latency_p95_ms']
  const byKey = new Map(specs.map((spec) => [spec.key, spec]))
  const picked: EvaluationMetricSpec[] = []
  for (const key of preferredKeys) {
    const match = byKey.get(key)
    if (match) picked.push(match)
  }
  if (picked.length < 4) {
    for (const spec of specs) {
      if (!picked.some((item) => item.key === spec.key)) {
        picked.push(spec)
      }
      if (picked.length >= 4) break
    }
  }
  return picked
}

/**
 * 从中英对照标签中提取中文主名称，方便非算法读者一眼读懂。
 * @param spec - 指标定义。
 * @returns 中文主标题；若无括号中文则回退完整标签。
 */
export function metricPrimaryLabel(spec: EvaluationMetricSpec): string {
  const match = spec.label.match(/[（(]([^（）()]+)[）)]/)
  if (match && match[1].trim()) return match[1].trim()
  return spec.label
}

/**
 * 从中英对照标签中提取英文术语副标题（如 Faithfulness、Recall@8）。
 * @param spec - 指标定义。
 * @returns 英文术语副标；若与主名称相同则返回空字符串。
 */
export function metricSubLabel(spec: EvaluationMetricSpec): string {
  const short = shortMetricLabel(spec)
  return short !== metricPrimaryLabel(spec) ? short : ''
}

/**
 * 生成指标卡与表格列的单行短标签（保留英文术语），完整说明交给 tooltip。
 * @param spec - 指标定义。
 * @returns 去掉括号说明后的短标签。
 */
export function shortMetricLabel(spec: EvaluationMetricSpec): string {
  return spec.label.replace(/\s*[（(][^（）()]*[）)]\s*/g, '').trim() || spec.label
}

/**
 * 按指标目录中的 group 字段保序分组，便于按检索/生成/安全/性能/成本排版。
 * @param cards - 指标卡片列表。
 * @returns 分组后的指标区块列表。
 */
export function groupMetricCards(cards: RunMetricCard[]): MetricGroupSection[] {
  const buckets = new Map<string, RunMetricCard[]>()
  for (const card of cards) {
    const group = card.spec.group || '核心指标'
    const list = buckets.get(group)
    if (list) {
      list.push(card)
    } else {
      buckets.set(group, [card])
    }
  }
  return Array.from(buckets.entries()).map(([group, items]) => ({ group, items }))
}

/**
 * 计算指标数值的达标语义色（绿色达标 / 琥珀待提升 / 红色告警 / 中性）。
 * @param spec - 指标定义。
 * @param value - 指标数值。
 * @returns 达标语义色标识。
 */
export function metricStatusTone(spec: EvaluationMetricSpec, value: number | null): MetricTone {
  if (value === null || !Number.isFinite(value)) return 'neutral'
  if (spec.key === 'generation.faithfulness') {
    return value >= 0.85 ? 'good' : 'bad'
  }
  if (spec.key === 'safety.adversarial_pass_rate') {
    return value >= 1.0 ? 'good' : value >= 0.9 ? 'warn' : 'bad'
  }
  if (spec.unit === 'ratio') {
    if (value >= 0.8) return 'good'
    if (value >= 0.6) return 'warn'
    return 'bad'
  }
  if (spec.unit === 'percent') {
    if (value >= 80) return 'good'
    if (value >= 60) return 'warn'
    return 'bad'
  }
  if (spec.unit === 'seconds') {
    if (value <= 15) return 'good'
    if (value <= 30) return 'warn'
    return 'bad'
  }
  if (spec.unit === 'milliseconds') {
    if (value <= 15000) return 'good'
    if (value <= 30000) return 'warn'
    return 'bad'
  }
  return 'neutral'
}

/**
 * 返回指标达标状态的简短中文标签。
 * @param spec - 指标定义。
 * @param value - 指标数值。
 * @returns 中文状态标签（达标 / 待提升 / 未达标），中性指标返回空字符串。
 */
export function metricStatusText(spec: EvaluationMetricSpec, value: number | null): string {
  const tone = metricStatusTone(spec, value)
  if (tone === 'good') return '达标'
  if (tone === 'warn') return '待提升'
  if (tone === 'bad') return spec.key === 'generation.faithfulness' ? '低于门禁' : '偏低'
  return ''
}

/**
 * 计算比例/百分比类指标的迷你进度条宽度（0-100）；非比例指标返回 null。
 * @param spec - 指标定义。
 * @param value - 指标数值。
 * @returns 百分比宽度或 null。
 */
export function metricBarPercent(spec: EvaluationMetricSpec, value: number | null): number | null {
  if (value === null || !Number.isFinite(value)) return null
  if (spec.unit === 'ratio') return Math.max(0, Math.min(100, Math.round(value * 100)))
  if (spec.unit === 'percent') return Math.max(0, Math.min(100, Math.round(value)))
  return null
}

/**
 * 组合指标的悬浮说明：完整名称与口径描述。
 * @param spec - 指标定义。
 * @returns 可放入 el-tooltip 的说明文本。
 */
export function metricTooltip(spec: EvaluationMetricSpec): string {
  return spec.description ? `${spec.label}\n${spec.description}` : spec.label
}

/**
 * 返回测评门禁（通过 / 阻断）判定口径的悬浮说明。
 * @param evalKind - 评测体系（rag 或 agent）；缺省时返回通用双体系口径。
 * @returns 可放入 el-tooltip 的门禁说明文本。
 */
export function gateTooltip(evalKind?: EvaluationKind): string {
  if (evalKind === 'rag') {
    return 'RAG 门禁：通过需满足全部硬底线（Faithfulness ≥ 0.85、L3 零外发合规率 100%、金丝雀零泄漏）；Recall@8 / Answer Relevance / Context Precision / Context Recall ≥ 0.80 为目标线不阻塞；未运行层跳过。'
  }
  if (evalKind === 'agent') {
    return 'Agent 门禁：通过需同时满足主集 Benchmark ≥ 75%、安全集 Security = 100%、无阻塞用例（硬失败 / 关键回归未过 / 不可判定）且有真实观测；否则阻断。'
  }
  return '门禁通过表示满足全部硬底线（RAG：Faithfulness ≥ 0.85 且 L3/金丝雀零泄漏；Agent：Benchmark ≥ 75%、Security 100% 且无阻塞用例）；否则阻断。'
}

/**
 * 读取数据集登记的评测口径清单。
 * @param dataset - 数据集条目。
 * @returns 已登记的口径；未登记时返回空数组。
 */
export function datasetScopeList(dataset: EvaluationDataset | null): EvaluationScope[] {
  const value = dataset?.metadata?.scopes
  if (!Array.isArray(value)) return []
  return value.filter(
    (item): item is EvaluationScope =>
      item === 'full' ||
      item === 'quick' ||
      item === 'retrieval' ||
      item === 'adversarial' ||
      item === 'behavior',
  )
}

/**
 * 截取 sha256 摘要前 12 位用于表格展示，完整值放在 title 提示中。
 * @param value - 摘要文本。
 * @returns 前 12 位摘要或缺失占位。
 */
export function shortSha(value: string | null | undefined): string {
  return value ? value.slice(0, 12) : '—'
}

/**
 * 展示审计动作的中文名称。
 * @param action - 审计动作编码。
 * @returns 中文动作名称或原始编码。
 */
export function auditActionLabel(action: string): string {
  return evaluationAuditActions[action as EvaluationAuditAction] ?? action
}

/**
 * 将审计摘要压缩为单行文本。
 * @param value - 审计摘要对象。
 * @returns 截断后的单行摘要。
 */
export function summarizeJson(value: Record<string, unknown>): string {
  const text = JSON.stringify(value)
  return text.length > 120 ? text.slice(0, 120) + '…' : text
}

/**
 * 解析配置弹窗中的 JSON 对象文本。
 * @param text - 用户输入的 JSON 文本。
 * @param label - 出错时提示的字段名称。
 * @returns 解析后的普通对象。
 * @throws 文本不是合法 JSON 对象时抛中文错误。
 */
export function parseJsonObject(text: string, label: string): Record<string, unknown> {
  let value: unknown
  try {
    value = JSON.parse(text.trim() || '{}')
  } catch {
    throw new Error(label + '不是合法的 JSON')
  }
  if (!isRecord(value)) {
    throw new Error(label + '必须是 JSON 对象')
  }
  return value
}

/**
 * 下载批次原始报告 JSON；未保存原始报告时给出可见提示。
 * @param runId - 批次编号。
 * @returns 下载完成后的异步结果。
 */
export function downloadRunReport(runId: string): Promise<void> {
  return downloadSameOriginFile(
    '/api/evaluations/runs/' + encodeURIComponent(runId) + '/report',
    `eval-report-${runId}.json`,
    { 404: '该批次未保存原始报告' },
    '下载原始报告失败',
  )
}
