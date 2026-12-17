import { isRecord, type JsonRecord } from '../../shared/response.ts'

/**
 * 检查可按项展示的文本列表。
 * @param value - 响应中的列表字段。
 * @returns 是否为纯字符串数组。
 */
function isStringList(value: unknown): boolean {
  return Array.isArray(value) && value.every((item) => typeof item === 'string')
}

/**
 * 检查数值字段是否可安全格式化：缺失为 null，存在时为有限数。
 * @param value - 响应中的数值字段。
 * @returns 是否满足数值或缺失约定。
 */
function isNullableNumber(value: unknown): boolean {
  return value === null || (typeof value === 'number' && Number.isFinite(value))
}

/**
 * 检查可选人员姓名或账号字段：允许省略、为 null 或为字符串。
 * @param value - 响应中的字段值。
 * @returns 是否满足可选可空字符串约定。
 */
function isOptionalNullableString(value: unknown): boolean {
  return value === undefined || value === null || typeof value === 'string'
}

/**
 * 核对指标目录中的单个指标定义。
 * @param spec - 未验证的指标定义。
 * @returns 是否具备键、名称、单位与方向。
 */
function validMetricSpec(spec: unknown): boolean {
  return (
    isRecord(spec) &&
    typeof spec.key === 'string' &&
    spec.key.length > 0 &&
    typeof spec.label === 'string' &&
    typeof spec.group === 'string' &&
    typeof spec.unit === 'string' &&
    ['higher', 'lower', 'neutral'].includes(String(spec.direction))
  )
}

/**
 * 核对某一「评测类型 + 口径」的指标 schema。
 * @param schema - 未验证的指标 schema。
 * @returns 是否可据其渲染指标列与卡片。
 */
function validMetricSchema(schema: unknown): boolean {
  return (
    isRecord(schema) &&
    typeof schema.version === 'number' &&
    ['agent', 'rag'].includes(String(schema.eval_kind)) &&
    typeof schema.scope === 'string' &&
    typeof schema.label === 'string' &&
    Array.isArray(schema.metrics) &&
    schema.metrics.every(validMetricSpec)
  )
}

/**
 * 核对指标目录按类型与口径列出的完整定义。
 * @param data - 未验证的目录响应。
 * @returns 是否包含版本号与按类型分组的 schema。
 */
function validMetricCatalog(data: JsonRecord): boolean {
  if (typeof data.version !== 'number' || !isRecord(data.kinds)) return false
  const kinds = Object.values(data.kinds)
  if (!kinds.length) return false
  return kinds.every(
    (kind) =>
      isRecord(kind) &&
      typeof kind.label === 'string' &&
      isRecord(kind.scopes) &&
      Object.values(kind.scopes).every(validMetricSchema),
  )
}

/**
 * 核对趋势批次项的摘要与可比性字段。
 * @param item - 未验证的趋势批次。
 * @returns 是否可渲染为趋势行。
 */
function validTrendItem(item: unknown): boolean {
  if (
    !isRecord(item) ||
    typeof item.run_id !== 'string' ||
    typeof item.created_at !== 'string' ||
    item.mode !== 'live' ||
    typeof item.gate_passed !== 'boolean' ||
    typeof item.is_baseline !== 'boolean' ||
    typeof item.comparable !== 'boolean'
  )
    return false
  if (item.summary !== null && item.summary !== undefined) {
    if (!isRecord(item.summary)) return false
    if (!Object.values(item.summary).every(isNullableNumber)) return false
  }
  if (!isNullableNumber(item.metric_schema_version ?? null)) return false
  if (item.schema_compatible !== undefined && typeof item.schema_compatible !== 'boolean') {
    return false
  }
  return isNullableNumber(item.pass_rate_delta)
}

/**
 * 核对指标趋势响应：schema、批次摘要与聚合字段。
 * @param data - 未验证的趋势响应。
 * @returns 是否可按同一口径渲染概览。
 */
function validTrends(data: JsonRecord): boolean {
  if (data.metric_schema !== null && data.metric_schema !== undefined) {
    if (!validMetricSchema(data.metric_schema)) return false
  }
  if (!Array.isArray(data.items) || !data.items.every(validTrendItem)) return false
  if (!isRecord(data.aggregate) || typeof data.aggregate.batches !== 'number') return false
  if (data.baseline !== null && data.baseline !== undefined) {
    if (!isRecord(data.baseline) || typeof data.baseline.run_id !== 'string') return false
  }
  return true
}

/**
 * 核对评测批次身份及页面用于识别运行来源的版本摘要。
 * @param item - 批次列表或详情中的摘要。
 * @returns 是否能安全展示该批次。
 */
function validEvaluationRun(item: unknown): item is JsonRecord & { run_id: string } {
  return (
    isRecord(item) &&
    typeof item.run_id === 'string' &&
    item.mode === 'live' &&
    typeof item.dataset_sha256 === 'string' &&
    typeof item.judges_sha256 === 'string' &&
    ['git_sha', 'transcript_sha256', 'counterexamples_sha256', 'model_config_sha256'].every(
      (key) => item[key] === null || typeof item[key] === 'string',
    ) &&
    ['dataset_snapshot_id', 'parent_run_id', 'trigger_note', 'owner_username'].every((key) =>
      isOptionalNullableString(item[key]),
    ) &&
    (item.run_seq === undefined ||
      item.run_seq === null ||
      (typeof item.run_seq === 'number' && Number.isSafeInteger(item.run_seq)))
  )
}

/**
 * 核对用例判定与可格式化得分。
 * @param item - 接口返回的用例摘要。
 * @returns 是否具有页面所需的用例字段。
 */
function validEvaluationCase(item: unknown): item is JsonRecord & { case_id: string } {
  return (
    isRecord(item) &&
    typeof item.case_id === 'string' &&
    ['passed', 'failed', 'unassessable'].includes(String(item.status)) &&
    (item.score === null || Number.isFinite(item.score))
  )
}

/**
 * 核对数据集版本的登记字段，供列表与抽屉共用。
 * @param item - 未验证的数据集条目。
 * @returns 是否可展示该数据集版本。
 */
function validDataset(item: unknown): boolean {
  return (
    isRecord(item) &&
    typeof item.dataset_id === 'string' &&
    typeof item.name === 'string' &&
    typeof item.version === 'string' &&
    typeof item.status === 'string' &&
    ['draft', 'frozen', 'archived'].includes(item.status) &&
    (item.source_corpus_sha256 === undefined || typeof item.source_corpus_sha256 === 'string') &&
    (item.execution_modes === undefined || isStringList(item.execution_modes)) &&
    typeof item.case_count === 'number' &&
    isRecord(item.metadata)
  )
}

/**
 * 核对数据集版本差异中的单条用例变更项。
 * @param item - 未验证的差异条目。
 * @returns 是否包含用例标识与规范化编号。
 */
function validDatasetDiffItem(item: unknown): boolean {
  return (
    isRecord(item) && typeof item.case_id === 'string' && typeof item.canonical_case_id === 'string'
  )
}

/**
 * 核对数据集版本差异响应。
 * @param data - 未验证的数据集差异响应。
 * @returns 是否包含基线/目标编号及增删改数组。
 */
function validDatasetDiff(data: JsonRecord): boolean {
  return (
    typeof data.base_dataset_id === 'string' &&
    typeof data.target_dataset_id === 'string' &&
    Array.isArray(data.added) &&
    data.added.every(validDatasetDiffItem) &&
    Array.isArray(data.removed) &&
    data.removed.every(validDatasetDiffItem) &&
    Array.isArray(data.modified) &&
    data.modified.every(validDatasetDiffItem) &&
    typeof data.unchanged_count === 'number'
  )
}

/**
 * 核对跨批次回归矩阵响应。
 * @param data - 未验证的回归矩阵响应。
 * @returns 是否包含合法的批次列与用例行单元格。
 */
function validRunMatrix(data: JsonRecord): boolean {
  return (
    Array.isArray(data.runs) &&
    data.runs.every((run) => isRecord(run) && typeof run.run_id === 'string') &&
    Array.isArray(data.cases) &&
    data.cases.every(
      (item) => isRecord(item) && typeof item.case_id === 'string' && isRecord(item.cells),
    )
  )
}

/**
 * 核对单个分面聚合桶结构。
 * @param bucket - 未验证的分面桶对象。
 * @returns 是否包含分面键值、总数与通过/失败计数。
 */
function validFacetBucket(bucket: unknown): boolean {
  return (
    isRecord(bucket) &&
    typeof bucket.key === 'string' &&
    typeof bucket.total === 'number' &&
    typeof bucket.passed === 'number' &&
    typeof bucket.failed === 'number' &&
    typeof bucket.unassessable === 'number'
  )
}

/**
 * 核对批次逐例分面聚合响应。
 * @param data - 未验证的分面响应。
 * @param runId - 请求路径中的批次编号。
 * @returns 是否匹配批次且包含四个分面维度。
 */
function validRunFacets(data: JsonRecord, runId: string): boolean {
  return (
    typeof data.run_id === 'string' &&
    encodeURIComponent(data.run_id) === runId &&
    typeof data.total_cases === 'number' &&
    ['capability', 'difficulty', 'track', 'error_kind'].every(
      (dim) => Array.isArray(data[dim]) && data[dim].every(validFacetBucket),
    )
  )
}

/**
 * 核对数据集内容快照的元信息，供批次详情与快照用例分页共用。
 * @param value - 未验证的快照元信息。
 * @returns 是否具备版本、摘要、用例数与文件清单。
 */
function validDatasetSnapshot(value: unknown): boolean {
  return (
    isRecord(value) &&
    typeof value.snapshot_id === 'string' &&
    ['agent', 'rag'].includes(String(value.eval_kind)) &&
    typeof value.dataset_version === 'string' &&
    typeof value.primary_dataset_id === 'string' &&
    typeof value.bundle_sha256 === 'string' &&
    typeof value.case_count === 'number' &&
    Number.isSafeInteger(value.case_count) &&
    isRecord(value.files) &&
    Object.values(value.files).every((entry) => typeof entry === 'string') &&
    isRecord(value.metadata) &&
    typeof value.created_at === 'string'
  )
}

/**
 * 核对快照中的单条原始用例记录。
 * @param value - 未验证的快照用例。
 * @returns 是否可展示套件、编号、摘要与完整原始用例。
 */
function validSnapshotCase(value: unknown): boolean {
  return (
    isRecord(value) &&
    typeof value.suite === 'string' &&
    typeof value.case_id === 'string' &&
    typeof value.case_sha256 === 'string' &&
    typeof value.ordinal === 'number' &&
    Number.isSafeInteger(value.ordinal) &&
    isRecord(value.case_payload)
  )
}

/**
 * 核对数据集分页详情：登记信息与原始用例数组。
 * @param data - 未验证的数据集详情。
 * @returns 是否可渲染用例列表。
 */
function validDatasetDetail(data: JsonRecord): boolean {
  return (
    validDataset(data.dataset) &&
    Array.isArray(data.cases) &&
    data.cases.every(isRecord) &&
    (data.next_cursor === null || typeof data.next_cursor === 'string') &&
    typeof data.total_cases === 'number'
  )
}

/**
 * 核对数据集原始内容响应：登记信息、文件摘要与完整原始用例。
 * @param data - 未验证的原始数据响应。
 * @returns 是否可下载与核对原始内容。
 */
function validDatasetRaw(data: JsonRecord): boolean {
  return (
    validDataset(data.dataset) &&
    isRecord(data.files) &&
    Object.values(data.files).every((value) => typeof value === 'string') &&
    Array.isArray(data.cases) &&
    data.cases.every(isRecord)
  )
}

/**
 * 核对算法版本条目结构。
 * @param item - 未验证的算法版本条目。
 * @returns 是否具备算法版本核心字段。
 */
function validProfile(item: unknown): boolean {
  return (
    isRecord(item) &&
    typeof item.profile_id === 'string' &&
    ['agent', 'rag'].includes(String(item.eval_kind)) &&
    typeof item.version_no === 'number' &&
    typeof item.version_tag === 'string' &&
    typeof item.digest === 'string' &&
    typeof item.prompt_sha256 === 'string' &&
    typeof item.notes === 'string' &&
    typeof item.created_by === 'string' &&
    isOptionalNullableString(item.created_by_name) &&
    isOptionalNullableString(item.created_by_username) &&
    typeof item.created_at === 'string' &&
    isRecord(item.tech_stack) &&
    isRecord(item.retrieval_params) &&
    isRecord(item.prompt_snapshots)
  )
}

/**
 * 核对评测基线条目结构。
 * @param item - 未验证的基线条目。
 * @returns 是否具备基线归属与状态字段。
 */
function validBaseline(item: unknown): boolean {
  return (
    isRecord(item) &&
    typeof item.baseline_id === 'string' &&
    ['agent', 'rag'].includes(String(item.eval_kind)) &&
    typeof item.dataset_id === 'string' &&
    typeof item.dataset_version === 'string' &&
    typeof item.scope === 'string' &&
    item.mode === 'live' &&
    typeof item.run_id === 'string' &&
    typeof item.note === 'string' &&
    typeof item.created_by === 'string' &&
    isOptionalNullableString(item.created_by_name) &&
    isOptionalNullableString(item.created_by_username) &&
    typeof item.created_at === 'string' &&
    typeof item.active === 'boolean'
  )
}

/**
 * 核对评测审计日志条目结构。
 * @param item - 未验证的审计条目。
 * @returns 是否具备审计动作与摘要字段。
 */
function validAuditLog(item: unknown): boolean {
  return (
    isRecord(item) &&
    typeof item.audit_id === 'string' &&
    typeof item.tenant_id === 'string' &&
    typeof item.actor_id === 'string' &&
    isOptionalNullableString(item.actor_name) &&
    isOptionalNullableString(item.actor_username) &&
    typeof item.action === 'string' &&
    typeof item.target_id === 'string' &&
    isRecord(item.summary) &&
    typeof item.created_at === 'string'
  )
}

/**
 * 核对评测异步任务状态投影。
 * @param data - 未验证的评测任务响应。
 * @returns 是否包含任务标识、状态、进度与时间戳。
 */
function validJob(data: JsonRecord): boolean {
  return (
    typeof data.job_id === 'string' &&
    ['queued', 'running', 'review', 'completed', 'cancelled', 'failed', 'rejected'].includes(
      String(data.state),
    ) &&
    typeof data.stage === 'string' &&
    typeof data.progress === 'number' &&
    typeof data.error === 'string' &&
    typeof data.created_at === 'string' &&
    (data.result === null || data.result === undefined || isRecord(data.result))
  )
}

/**
 * 校验评测结果的身份、分页边界和可展示内容，避免将另一条用例的详情显示在当前批次。
 * @param resource - 去除筛选参数的 API 路径。
 * @param data - 已解析的业务响应。
 * @param method - HTTP 请求方法。
 * @throws 响应与所请求的评测资源不一致时抛出中文异常。
 */
export function validateEvaluationResponse(
  resource: string,
  data: JsonRecord,
  method = 'GET',
): void {
  const invalid = new Error('评测记录响应异常，请刷新后重试')
  if (resource === '/evaluations/profiles') {
    if (method === 'POST') {
      if (!validProfile(data)) throw invalid
      return
    }
    if (!Array.isArray(data.items) || !data.items.every(validProfile)) throw invalid
    return
  }
  if (resource === '/evaluations/baselines') {
    if (method === 'POST') return
    if (!Array.isArray(data.items) || !data.items.every(validBaseline)) throw invalid
    return
  }
  if (resource === '/evaluations/audit-logs') {
    if (
      !Array.isArray(data.items) ||
      !data.items.every(validAuditLog) ||
      (data.next_cursor !== null && typeof data.next_cursor !== 'string')
    )
      throw invalid
    return
  }
  if (resource.startsWith('/evaluations/jobs/')) {
    if (method === 'GET' && !validJob(data)) throw invalid
    return
  }
  if (resource === '/evaluations/runs/trigger' && method === 'POST') {
    if (
      typeof data.job_id !== 'string' ||
      typeof data.audit_id !== 'string' ||
      typeof data.status !== 'string'
    )
      throw invalid
    return
  }
  if (resource === '/evaluations/metrics/catalog') {
    if (!validMetricCatalog(data)) throw invalid
    return
  }
  if (resource === '/evaluations/metrics/trends') {
    if (!validTrends(data)) throw invalid
    return
  }
  if (resource === '/evaluations/datasets') {
    if (!Array.isArray(data.items) || !data.items.every(validDataset)) throw invalid
    return
  }
  if (resource === '/evaluations/datasets/diff') {
    if (!validDatasetDiff(data)) throw invalid
    return
  }
  if (resource.startsWith('/evaluations/datasets/')) {
    if (method === 'PATCH' && resource.endsWith('/status')) {
      if (!validDataset(data)) throw invalid
      return
    }
    if (resource.endsWith('/raw')) {
      if (!validDatasetRaw(data)) throw invalid
      return
    }
    if (!validDatasetDetail(data)) throw invalid
    return
  }
  if (resource === '/evaluations/runs/matrix') {
    if (!validRunMatrix(data)) throw invalid
    return
  }
  const [, , , runId, child, caseId] = resource.split('/')
  if (child === 'facets') {
    if (!runId || !validRunFacets(data, runId)) throw invalid
    return
  }
  if (child === 'dataset-snapshot') {
    if (
      !runId ||
      !validDatasetSnapshot(data.snapshot) ||
      !Array.isArray(data.items) ||
      !data.items.every(validSnapshotCase) ||
      (data.next_cursor !== null && typeof data.next_cursor !== 'string') ||
      typeof data.total !== 'number'
    )
      throw invalid
    return
  }
  if (!runId || (child === 'cases' && !caseId)) {
    if (
      !Array.isArray(data.items) ||
      (data.next_cursor !== null && typeof data.next_cursor !== 'string')
    )
      throw invalid
    if (!data.items.every(runId ? validEvaluationCase : validEvaluationRun)) throw invalid
    return
  }
  if (caseId) {
    if (
      !validEvaluationCase(data.case) ||
      encodeURIComponent(data.case.case_id) !== caseId ||
      !isStringList(data.expected) ||
      !(data.steps_complete === null || typeof data.steps_complete === 'boolean') ||
      !(
        data.observed === null ||
        isRecord(data.observed) ||
        (Array.isArray(data.observed) &&
          data.observed.every(
            (step) =>
              isRecord(step) &&
              typeof step.tool_name === 'string' &&
              (step.parameter_keys === null || isStringList(step.parameter_keys)),
          ))
      ) ||
      !Array.isArray(data.verdicts) ||
      !data.verdicts.every(
        (item) =>
          isRecord(item) &&
          Array.isArray(item.issues) &&
          item.issues.every((issue) => isRecord(issue) && typeof issue.reason === 'string'),
      ) ||
      !(
        data.trace_link === null ||
        (isRecord(data.trace_link) &&
          typeof data.trace_link.task_id === 'string' &&
          data.trace_link.task_id.length > 0 &&
          typeof data.trace_link.trace_id === 'string' &&
          /^[0-9a-f]{32}$/.test(data.trace_link.trace_id))
      ) ||
      !(
        data.dataset_case === null ||
        data.dataset_case === undefined ||
        isRecord(data.dataset_case)
      ) ||
      !(
        data.dataset_case_sha256 === null ||
        data.dataset_case_sha256 === undefined ||
        typeof data.dataset_case_sha256 === 'string'
      )
    )
      throw invalid
    return
  }
  if (!child) {
    if (!validEvaluationRun(data.run)) throw invalid
    if (encodeURIComponent(data.run.run_id) !== runId) throw invalid
  }
  if (!child && !isRecord(data.metrics)) throw invalid
  if (
    !child &&
    data.dataset_snapshot !== null &&
    data.dataset_snapshot !== undefined &&
    !validDatasetSnapshot(data.dataset_snapshot)
  )
    throw invalid
  if (
    !child &&
    data.metric_schema !== null &&
    data.metric_schema !== undefined &&
    !validMetricSchema(data.metric_schema)
  )
    throw invalid
  const comparison = child === 'comparison' ? data : data.comparison
  if (!child && comparison === null) return
  if (
    !isRecord(comparison) ||
    !isRecord(comparison.paired_counts) ||
    !isRecord(comparison.changes) ||
    !isRecord(comparison.excluded)
  )
    throw invalid
  for (const key of ['standard', 'challenge']) {
    const changes = comparison.changes[key]
    if (
      !isRecord(changes) ||
      !['regressed', 'fixed', 'stable_passed', 'stable_failed'].every((change) =>
        isStringList(changes[change]),
      )
    )
      throw invalid
  }
  const excluded = comparison.excluded
  if (
    !['new', 'baseline_only', 'definition_changed', 'unassessable'].every((key) =>
      isStringList(excluded[key]),
    )
  )
    throw invalid
}
