import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'
import type { ApiClient } from '../../shared/apiTypes'
import { errorMessage } from '../../shared/http'
import { useCursorPage } from '../../shared/useCursorPage'
import {
  type EvaluationCase,
  type EvaluationCaseDetail,
  type EvaluationDatasetSnapshot,
  type EvaluationRunDetail,
  type EvaluationRunFacets,
  type EvaluationRunSnapshotCase,
  type EvaluationRunSnapshotPage,
} from './evaluationTypes'

const RUN_CASE_PAGE_SIZE = 30
const SNAPSHOT_CASE_PAGE_SIZE = 20

/**
 * 批次详情组合式函数：管理批次详情抽屉、分面聚合、逐例结果分页、用例原始判定弹窗
 * 与数据集快照抽屉；只在打开详情时发起请求。
 * @param api - 已绑定账号的接口。
 * @returns 详情抽屉、分面聚合、逐例结果、快照抽屉状态与全部读取方法。
 */
export function useRunDetail(api: ApiClient) {
  const runDetailOpen = ref(false)
  const runDetailId = ref('')
  const runDetail = ref<EvaluationRunDetail | null>(null)
  const runDetailBusy = ref(false)
  const runDetailError = ref('')
  const runFacets = ref<EvaluationRunFacets | null>(null)
  const runFacetsBusy = ref(false)
  const runFacetsError = ref('')
  const runCaseEndpoint = computed(
    () =>
      '/evaluations/runs/' +
      encodeURIComponent(runDetailId.value) +
      '/cases?' +
      new URLSearchParams({ limit: String(RUN_CASE_PAGE_SIZE) }),
  )
  const {
    rows: runCaseRows,
    nextCursor: runCaseNext,
    busy: runCaseBusy,
    error: runCaseError,
    page: runCasePage,
    refresh: loadRunCases,
    reset: resetRunCases,
    turn: turnRunCase,
  } = useCursorPage<EvaluationCase>(api, runCaseEndpoint, {
    immediate: false,
    clearOnLoad: false,
    errorMessage: '读取逐例结果失败',
  })
  const caseJsonDialog = ref(false)
  const caseJsonText = ref('')
  const caseJsonCaseId = ref('')
  const caseJsonTrace = ref<{ task_id: string; trace_id: string } | null>(null)
  const caseJsonDatasetText = ref('')
  const caseJsonDatasetSha256 = ref<string | null>(null)
  const snapshotDrawer = ref(false)
  const snapshotRunId = ref('')
  const snapshotMeta = ref<EvaluationDatasetSnapshot | null>(null)
  const snapshotTotal = ref(0)
  const snapshotEndpoint = computed(
    () =>
      '/evaluations/runs/' +
      encodeURIComponent(snapshotRunId.value) +
      '/dataset-snapshot?' +
      new URLSearchParams({ limit: String(SNAPSHOT_CASE_PAGE_SIZE) }),
  )
  const {
    rows: snapshotCases,
    nextCursor: snapshotNext,
    busy: snapshotBusy,
    error: snapshotError,
    page: snapshotPage,
    refresh: loadSnapshotCases,
    reset: resetSnapshotCases,
    turn: turnSnapshotCase,
  } = useCursorPage<EvaluationRunSnapshotCase, EvaluationRunSnapshotPage>(api, snapshotEndpoint, {
    immediate: false,
    errorMessage: '读取数据集快照用例失败',
    onSuccess:
      /**
       * 同步快照元信息与用例总数。
       * @param page - 快照分页响应。
       */
      (page) => {
        snapshotMeta.value = page.snapshot
        snapshotTotal.value = page.total
      },
  })
  const rawCaseDialog = ref(false)
  const rawCaseJson = ref('')
  const rawCaseTitle = ref('')

  let runDetailRequest = 0
  let runFacetsRequest = 0

  /**
   * 打开批次详情抽屉并装载指标 schema、分面聚合与逐例结果。
   * @param runId - 批次编号。
   */
  async function openRunDetail(runId: string): Promise<void> {
    runDetailId.value = runId
    runDetail.value = null
    runDetailError.value = ''
    runFacets.value = null
    runFacetsError.value = ''
    runDetailOpen.value = true
    runCaseRows.value = []
    runCaseNext.value = null
    await Promise.all([loadRunDetail(), loadRunFacets(), resetRunCases()])
  }

  /**
   * 读取批次详情（含 summary 与 metric_schema）。
   */
  async function loadRunDetail(): Promise<void> {
    const request = ++runDetailRequest
    runDetailBusy.value = true
    runDetailError.value = ''
    try {
      const detail = await api<EvaluationRunDetail>(
        '/evaluations/runs/' + encodeURIComponent(runDetailId.value),
      )
      if (request === runDetailRequest) runDetail.value = detail
    } catch (cause) {
      if (request === runDetailRequest) {
        runDetailError.value = errorMessage(cause, '读取批次详情失败')
      }
    } finally {
      if (request === runDetailRequest) runDetailBusy.value = false
    }
  }

  /**
   * 读取当前批次按能力、难度、赛道与错误类型的分面聚合结果。
   */
  async function loadRunFacets(): Promise<void> {
    const request = ++runFacetsRequest
    runFacetsBusy.value = true
    runFacetsError.value = ''
    try {
      const facets = await api<EvaluationRunFacets>(
        '/evaluations/runs/' + encodeURIComponent(runDetailId.value) + '/facets',
      )
      if (request === runFacetsRequest) runFacets.value = facets
    } catch (cause) {
      if (request === runFacetsRequest) {
        runFacetsError.value = errorMessage(cause, '读取批次分面分析失败')
      }
    } finally {
      if (request === runFacetsRequest) runFacetsBusy.value = false
    }
  }

  /**
   * 打开批次数据集快照抽屉并读取第一页原始用例。
   * @param runId - 批次编号。
   */
  async function openSnapshotCases(runId: string): Promise<void> {
    snapshotRunId.value = runId
    snapshotMeta.value = null
    snapshotTotal.value = 0
    snapshotDrawer.value = true
    await resetSnapshotCases()
  }

  /**
   * 展示快照用例的完整原始 case_payload JSON。
   * @param item - 快照中的原始用例记录。
   */
  function openSnapshotCaseJson(item: EvaluationRunSnapshotCase): void {
    rawCaseJson.value = JSON.stringify(item.case_payload, null, 2)
    rawCaseTitle.value = item.suite + ' / ' + item.case_id
    rawCaseDialog.value = true
  }

  /**
   * 打开用例详情并展示 expected / observed / verdicts 与数据集快照原始用例。
   * @param caseId - 用例编号。
   */
  async function openCaseJson(caseId: string): Promise<void> {
    if (!runDetail.value) return
    const runId = runDetail.value.run.run_id
    try {
      const detail = await api<EvaluationCaseDetail>(
        '/evaluations/runs/' + encodeURIComponent(runId) + '/cases/' + encodeURIComponent(caseId),
      )
      caseJsonCaseId.value = caseId
      caseJsonText.value = JSON.stringify(
        { expected: detail.expected, observed: detail.observed, verdicts: detail.verdicts },
        null,
        2,
      )
      caseJsonDatasetText.value = detail.dataset_case
        ? JSON.stringify(detail.dataset_case, null, 2)
        : runDetail.value.dataset_snapshot
          ? '该用例未在数据集快照中匹配到原始定义（历史批次结果与快照用例编号不一致）。'
          : '该批次没有数据集内容快照（历史批次未登记快照），无法查看数据集原始用例。'
      caseJsonDatasetSha256.value = detail.dataset_case_sha256
      caseJsonTrace.value = detail.trace_link
      caseJsonDialog.value = true
    } catch (cause) {
      ElMessage.error(errorMessage(cause, '读取用例原始判定失败'))
    }
  }

  return {
    runDetailOpen,
    runDetailId,
    runDetail,
    runDetailBusy,
    runDetailError,
    runFacets,
    runFacetsBusy,
    runFacetsError,
    runCaseRows,
    runCaseNext,
    runCaseBusy,
    runCaseError,
    runCasePage,
    caseJsonDialog,
    caseJsonText,
    caseJsonCaseId,
    caseJsonTrace,
    caseJsonDatasetText,
    caseJsonDatasetSha256,
    snapshotDrawer,
    snapshotRunId,
    snapshotMeta,
    snapshotCases,
    snapshotNext,
    snapshotTotal,
    snapshotBusy,
    snapshotError,
    snapshotPage,
    rawCaseDialog,
    rawCaseJson,
    rawCaseTitle,
    openRunDetail,
    loadRunDetail,
    loadRunFacets,
    loadRunCases,
    turnRunCase,
    openSnapshotCases,
    loadSnapshotCases,
    turnSnapshotCase,
    openSnapshotCaseJson,
    openCaseJson,
  }
}
