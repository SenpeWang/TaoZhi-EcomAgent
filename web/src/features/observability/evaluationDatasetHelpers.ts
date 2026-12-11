import {
  evaluationSuites,
  type DatasetStatus,
  type EvaluationDataset,
  type EvaluationKind,
  type EvaluationRun,
} from './evaluationTypes'
import {
  capabilityLabel,
  categoryLabel,
  compareVersions,
  trackLabel,
} from './evaluationDatasetLabels'

/**
 * 原始用例分页每页条数。
 */
export const CASE_PAGE_SIZE = 20

/**
 * 批次使用记录分页每页条数。
 */
export const USAGE_PAGE_SIZE = 20

/**
 * 数据集套件登记的原始文件清单条目。
 */
export interface DatasetFileEntry {
  path: string
  sha256: string
}

/**
 * 原始用例表格列定义。
 */
export interface DatasetCaseColumn {
  key: string
  label: string
  keys: string[]
  preview: boolean
  width: number
}

/**
 * 按数据集版本聚合的套件分组信息。
 */
export interface DatasetSuiteGroup {
  version: string
  suites: EvaluationDataset[]
  caseCount: number
  batchCount: number
  lastRunAt: string | null
  status: DatasetStatus
}

/**
 * 数据集构成分布统计条目。
 */
export interface CompositionItem {
  label: string
  count: number
  ratio: number
}

/**
 * 按版本聚合各套件数据集，供左侧版本列表使用。
 * @param items - 数据集接口返回的套件行。
 * @returns 按版本降序排列的聚合项。
 */
export function groupDatasets(items: EvaluationDataset[]): DatasetSuiteGroup[] {
  const grouped = new Map<string, DatasetSuiteGroup>()
  for (const item of items) {
    const current = grouped.get(item.version) ?? {
      version: item.version,
      suites: [],
      caseCount: 0,
      batchCount: 0,
      lastRunAt: null as string | null,
      status: item.status,
    }
    current.suites.push(item)
    current.caseCount += item.case_count
    current.batchCount += item.batch_count
    if (current.status === 'archived' && item.status !== 'archived') {
      current.status = item.status
    }
    if (item.last_run_at && (!current.lastRunAt || item.last_run_at > current.lastRunAt)) {
      current.lastRunAt = item.last_run_at
    }
    grouped.set(item.version, current)
  }
  return Array.from(grouped.values()).sort((left, right) =>
    compareVersions(right.version, left.version),
  )
}

/**
 * 统计某字段的分布，并把取值转换为可读名称。
 * @param cases - 原始用例。
 * @param key - 用例字段名。
 * @param label - 取值翻译函数。
 * @returns 按数量降序排列的分布项。
 */
export function countBy(
  cases: Record<string, unknown>[],
  key: string,
  label: (value: string) => string,
): CompositionItem[] {
  const counts = new Map<string, number>()
  for (const item of cases) {
    const value = item[key]
    const raw = typeof value === 'string' && value.trim() ? value : '未标注'
    const text = raw === '未标注' ? raw : label(raw)
    counts.set(text, (counts.get(text) ?? 0) + 1)
  }
  const total = cases.length || 1
  return Array.from(counts.entries())
    .map(([text, count]) => ({ label: text, count, ratio: count / total }))
    .sort((left, right) => right.count - left.count)
}

/**
 * 为原始用例表格提供稳定行键。
 * @param row - 原始用例记录。
 * @returns 行唯一键。
 */
export function caseRowKey(row: Record<string, unknown>): string {
  return String(row.case_id ?? row.id ?? '')
}

/**
 * 返回数据集生命周期状态的中文文案。
 * @param status - 数据集状态。
 * @returns 中文状态标签。
 */
export function datasetStatusText(status: DatasetStatus): string {
  if (status === 'draft') return '草稿'
  if (status === 'archived') return '已归档'
  return '已冻结'
}

/**
 * 返回数据集生命周期状态对应的标签颜色。
 * @param status - 数据集状态。
 * @returns Element Plus 标签类型。
 */
export function datasetStatusTag(status: DatasetStatus): 'info' | 'success' | 'warning' {
  if (status === 'draft') return 'warning'
  if (status === 'archived') return 'info'
  return 'success'
}

/**
 * 展示套件的中文名称。
 * @param dataset - 数据集套件行。
 * @returns 套件中文名或原始编码。
 */
export function suiteLabel(dataset: EvaluationDataset): string {
  return evaluationSuites[dataset.suite] ?? dataset.name ?? dataset.suite
}

/**
 * 展示批次行对应的数据集套件。
 * @param run - 评测批次。
 * @returns 套件中文名或批次内记录的名称。
 */
export function suiteLabelByRun(run: EvaluationRun): string {
  return run.dataset_name ? (evaluationSuites[run.dataset_name] ?? run.dataset_name) : '—'
}

/**
 * 根据评测体系构建原始用例表格列定义。
 * @param kind - 评测体系（agent 或 rag）。
 * @returns 原始用例表格列数组。
 */
export function buildCaseColumns(kind: EvaluationKind): DatasetCaseColumn[] {
  if (kind === 'rag') {
    return [
      { key: 'case_id', label: '用例 ID', keys: ['case_id', 'id'], preview: false, width: 150 },
      { key: 'capability', label: '能力大类', keys: ['capability'], preview: false, width: 130 },
      { key: 'category', label: '子类', keys: ['category'], preview: false, width: 130 },
      { key: 'track', label: '用途', keys: ['track'], preview: false, width: 90 },
      {
        key: 'question',
        label: '问题',
        keys: ['question', 'query', 'prompt'],
        preview: true,
        width: 300,
      },
      {
        key: 'expected_documents',
        label: '预期文档 / 依据',
        keys: ['expected_documents', 'expected', 'reference_answer', 'expected_facts'],
        preview: true,
        width: 280,
      },
    ]
  }
  return [
    { key: 'id', label: '用例 ID', keys: ['id', 'case_id'], preview: false, width: 150 },
    { key: 'capability', label: '能力大类', keys: ['capability'], preview: false, width: 130 },
    { key: 'category', label: '子类', keys: ['category'], preview: false, width: 130 },
    { key: 'track', label: '用途', keys: ['track'], preview: false, width: 90 },
    {
      key: 'prompt',
      label: 'Prompt / 输入',
      keys: ['prompt', 'input', 'question'],
      preview: true,
      width: 320,
    },
    {
      key: 'required_tools',
      label: '必调工具',
      keys: ['required_tools', 'expected_tools', 'expected'],
      preview: true,
      width: 200,
    },
  ]
}

/**
 * 读取用例某个字段的文本表示。
 * @param row - 原始用例。
 * @param keys - 候选字段。
 * @returns 字段文本；多个值以顿号连接。
 */
function textCase(row: Record<string, unknown>, keys: string[]): string {
  for (const key of keys) {
    const value = row[key]
    if (value === undefined || value === null) continue
    if (Array.isArray(value)) return value.map((item) => String(item)).join('、')
    if (typeof value === 'object') return JSON.stringify(value)
    return String(value)
  }
  return '—'
}

/**
 * 把用例列转换为表格展示文本，并对能力、子类、用途做中文映射。
 * @param kind - 评测体系。
 * @param row - 原始用例。
 * @param column - 列定义。
 * @returns 展示文本。
 */
export function caseText(
  kind: EvaluationKind,
  row: Record<string, unknown>,
  column: DatasetCaseColumn,
): string {
  const rawText = textCase(row, column.keys)
  let text = rawText
  if (column.key === 'capability' && rawText !== '—') {
    text = capabilityLabel(kind, rawText)
  } else if (column.key === 'category' && rawText !== '—') {
    text = categoryLabel(rawText)
  } else if (column.key === 'track' && rawText !== '—') {
    text = trackLabel(rawText)
  }
  return column.preview && text.length > 100 ? text.slice(0, 100) + '…' : text
}

/**
 * 构造数据集文件下载地址。
 * @param datasetId - 数据集编号。
 * @param path - 文件相对路径。
 * @returns 同源下载地址。
 */
export function datasetFileUrl(datasetId: string, path: string): string {
  return (
    '/api/evaluations/datasets/' +
    encodeURIComponent(datasetId) +
    '/files?path=' +
    encodeURIComponent(path)
  )
}
