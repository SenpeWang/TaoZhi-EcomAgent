<template>
  <section class="panel evaluation-center">
    <div class="section-heading evaluation-section-head">
      <div>
        <h3>{{ title }}</h3>
        <p class="evaluation-meta">
          选择数据集版本，查看最新批次门禁、通过率趋势与相对基线的变化；点开批次查看逐例结果。
        </p>
      </div>
      <div class="evaluation-head-actions">
        <el-button :loading="refreshing" @click="refreshAll">刷新</el-button>
        <el-button v-if="canWriteEval" @click="openAudit">审计留痕</el-button>
        <el-button v-if="canWriteEval" type="primary" @click="emit('launch', datasetVersion)">
          发起评测
        </el-button>
      </div>
    </div>

    <el-alert
      v-if="catalogError"
      type="error"
      show-icon
      :closable="false"
      :title="catalogError"
      class="evaluation-catalog-alert"
    />

    <div v-else>
      <div class="evaluation-results-controls">
        <label class="evaluation-control-item">
          <span>数据集版本</span>
          <el-select
            v-model="datasetVersion"
            aria-label="选择数据集版本"
            placeholder="暂无可选版本"
            :disabled="!datasetVersions.length"
          >
            <el-option
              v-for="version in datasetVersions"
              :key="version"
              :value="version"
              :label="versionLabel(version)"
            />
          </el-select>
        </label>
        <label v-if="scopeOptions.length > 1" class="evaluation-control-item">
          <span>评测口径</span>
          <el-select v-model="scope" aria-label="选择评测口径">
            <el-option
              v-for="item in scopeOptions"
              :key="item.value"
              :value="item.value"
              :label="item.label"
            />
          </el-select>
        </label>
      </div>

      <div v-if="!datasetVersions.length" class="evaluation-results-notice">
        <strong>当前评测体系还没有登记数据集版本</strong>
        <p class="evaluation-meta">
          请先到「测评数据集」核对登记情况，或到「测评启动」发起一次评测。
        </p>
        <el-button v-if="canWriteEval" type="primary" @click="emit('launch')">去测评启动</el-button>
      </div>
      <div v-else-if="selectedVersionBatchCount === 0" class="evaluation-results-notice">
        <strong>当前版本还没有评测批次</strong>
        <p class="evaluation-meta">最近有批次的版本可直接切换查看：</p>
        <div class="evaluation-results-notice-actions">
          <el-button
            v-for="version in latestBatchVersions.slice(0, 3)"
            :key="version"
            @click="datasetVersion = version"
            >{{ version }}</el-button
          >
          <el-button v-if="canWriteEval" type="primary" @click="emit('launch', datasetVersion)"
            >发起评测</el-button
          >
        </div>
        <p class="evaluation-meta">下方指标与批次表以「—」占位展示。</p>
      </div>

      <EvaluationStatusStrip
        :trends="trends"
        :busy="trendsBusy"
        :error="trendsError"
        :window-size="trendWindow"
        :eval-kind="evalKind"
        :metrics="metrics"
        :latest-summary="latestSummary"
        @open-run="openRunDetail"
        @retry="loadTrends"
      />

      <EvaluationTrendChart
        :items="trendItems"
        :metrics="chartMetrics"
        :metric-key="metricKey"
        :window-size="trendWindow"
        :baseline-pass-rate="baselinePassRate"
        :error="trendsError"
        @update:metric-key="metricKey = $event"
        @update:window-size="trendWindow = $event"
        @open-run="openRunDetail"
        @retry="loadTrends"
      />

      <el-tabs v-model="activeResultTab" class="evaluation-results-tabs">
        <el-tab-pane :label="`评测批次（${runs.length}）`" name="runs">
          <EvaluationRunTable
            :api="api"
            :runs="datasetVersion ? runs : []"
            :busy="runsBusy"
            :error="runsError"
            :next="runsNext"
            :page-no="runsPageNo"
            :metrics="tableMetrics"
            :can-write="canWriteEval"
            :is-admin="isAdmin"
            :owner="owner"
            :gate-only="gateOnly"
            :baseline-pass-rate="baselinePassRate"
            :eval-kind="evalKind"
            @turn="turnRuns"
            @open-run="openRunDetail"
            @set-baseline="openSetBaseline"
            @update:owner="owner = $event"
            @update:gate-only="gateOnly = $event"
            @retry="refreshRuns"
          />
        </el-tab-pane>
        <el-tab-pane :label="activeBaseline ? '基线对比（已设基线）' : '基线对比'" name="baseline">
          <EvaluationBaselineSection
            :active-baseline="activeBaseline"
            :history-baselines="historyBaselines"
            :comparison="latestComparison"
            :comparison-busy="latestComparisonBusy"
            :comparison-error="latestComparisonError"
            :latest-run-id="latestRunId"
            :busy="baselinesBusy"
            :error="baselinesError"
            :eval-kind="evalKind"
            @open-run="openRunDetail"
            @retry="loadBaselines"
            @retry-comparison="loadLatestComparison"
          />
        </el-tab-pane>
        <el-tab-pane label="逐例回归矩阵" name="matrix" lazy>
          <EvaluationMatrixSection
            :api="api"
            :eval-kind="evalKind"
            :scope="scope"
            :dataset-version="datasetVersion"
            :datasets="kindDatasets"
            @open-run="openRunDetail"
          />
        </el-tab-pane>
      </el-tabs>
    </div>

    <el-drawer v-model="auditOpen" title="评测审计留痕" size="720px">
      <div class="evaluation-audit-filter">
        <el-select v-model="auditAction" placeholder="全部动作" aria-label="按审计动作筛选">
          <el-option value="" label="全部动作" />
          <el-option
            v-for="(label, code) in evaluationAuditActions"
            :key="code"
            :value="code"
            :label="label"
          />
        </el-select>
      </div>
      <EvaluationAuditPanel
        :audit-logs="auditLogs"
        :audit-busy="auditBusy"
        :audit-error="auditError"
        :audit-next="auditNext"
        :audit-page="auditPage"
        @turn="turnAudit"
      />
    </el-drawer>

    <EvaluationRunDetailDrawer
      ref="runDrawer"
      :api="api"
      :can-write-eval="canWriteEval"
      :schema="schema"
      :focus-run-id="focusRunId"
      @inspect="handleInspect"
      @set-baseline="openSetBaseline"
      @focus-consumed="emit('focusConsumed')"
    />

    <EvaluationBaselineDialog
      v-model="baselineDialogOpen"
      :api="api"
      :run="baselineTarget"
      @saved="handleBaselineSaved"
    />
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import type { ApiClient } from '../../shared/apiTypes'
import { errorMessage } from '../../shared/http'
import {
  evaluationAuditActions,
  type EvaluationBaseline,
  type EvaluationKind,
  type EvaluationMetricSchema,
  type EvaluationMetricSpec,
  type EvaluationRun,
  type EvaluationRunDetail,
} from './evaluationTypes'
import { selectCoreMetrics, selectTableMetrics } from './evaluationHelpers'
import { useEvaluationCatalog } from './useEvaluationCatalog'
import { useEvaluationTrends } from './useEvaluationTrends'
import { useEvaluationRuns } from './useEvaluationRuns'
import { useEvaluationBaselines } from './useEvaluationBaselines'
import { useEvaluationAudit } from './useEvaluationAudit'
import EvaluationStatusStrip from './EvaluationStatusStrip.vue'
import EvaluationTrendChart from './EvaluationTrendChart.vue'
import EvaluationRunTable from './EvaluationRunTable.vue'
import EvaluationBaselineSection from './EvaluationBaselineSection.vue'
import EvaluationMatrixSection from './EvaluationMatrixSection.vue'
import EvaluationBaselineDialog from './EvaluationBaselineDialog.vue'
import EvaluationRunDetailDrawer from './EvaluationRunDetailDrawer.vue'
import EvaluationAuditPanel from './EvaluationAuditPanel.vue'
import './evaluations.css'

const DASHBOARD_WINDOW = 30

const props = defineProps<{
  api: ApiClient
  kind: EvaluationKind
  isAdmin: boolean
  canWriteEval: boolean
  focusRunId?: string | null
  preferredDatasetVersion?: string
  title: string
}>()
const emit = defineEmits<{
  (e: 'inspect', taskId: string, traceId: string): void
  (e: 'launch', version?: string): void
  (e: 'focusConsumed'): void
}>()

const evalKind = computed<EvaluationKind>(() => props.kind)
const isAdminRef = computed(() => props.isAdmin)
const canWriteRef = computed(() => props.canWriteEval)

const {
  catalog,
  catalogError,
  scope,
  datasetVersion,
  kindDatasets,
  datasetVersions,
  versionBatchCounts,
  latestBatchVersions,
  scopeOptions,
  loadCatalog,
  loadDatasets,
  ensureSelections,
} = useEvaluationCatalog(props.api, evalKind)

const selectedVersionBatchCount = computed(
  () => versionBatchCounts.value[datasetVersion.value] ?? 0,
)

/**
 * 版本下拉标签：附带该版本已入库的批次数。
 * @param version - 数据集版本。
 * @returns 带批次数说明的版本标签。
 */
function versionLabel(version: string): string {
  const batches = versionBatchCounts.value[version] ?? 0
  return batches ? `${version}（${batches} 批）` : version
}

const schema = computed<EvaluationMetricSchema | null>(() => {
  const fromCatalog = catalog.value?.kinds[evalKind.value]?.scopes[scope.value]
  if (fromCatalog) return fromCatalog
  const fromTrends = trends.value?.metric_schema
  if (fromTrends && fromTrends.eval_kind === evalKind.value && fromTrends.scope === scope.value) {
    return fromTrends
  }
  return null
})
const metrics = computed<EvaluationMetricSpec[]>(() => schema.value?.metrics ?? [])
const coreMetrics = computed<EvaluationMetricSpec[]>(() => selectCoreMetrics(metrics.value))
const tableMetrics = computed<EvaluationMetricSpec[]>(() =>
  selectTableMetrics(metrics.value, evalKind.value),
)
const activeResultTab = ref<'runs' | 'baseline' | 'matrix'>('runs')
const latestSummary = computed<Record<string, number | null> | null>(
  () =>
    latestRunDetail.value?.run.summary ??
    runs.value[0]?.summary ??
    latestTrend.value?.summary ??
    null,
)
const chartMetrics = computed<EvaluationMetricSpec[]>(() =>
  metrics.value.length ? metrics.value : coreMetrics.value,
)
const metricKey = ref('')

const { trends, trendsBusy, trendsError, trendItems, latestTrend, loadTrends } =
  useEvaluationTrends(props.api, { evalKind, scope, datasetVersion })

watch(chartMetrics, (items) => {
  if (!items.length) {
    metricKey.value = ''
    return
  }
  if (!items.some((item) => item.key === metricKey.value)) {
    metricKey.value = (coreMetrics.value[0] ?? items[0]).key
  }
})

const owner = ref('all')
const gateOnly = ref(false)
const trendWindow = ref(DASHBOARD_WINDOW)
const refreshing = ref(false)

const {
  runEndpoint,
  runs,
  runsNext,
  runsBusy,
  runsError,
  runsPageNo,
  refreshRuns,
  resetRuns,
  turnRuns,
} = useEvaluationRuns(props.api, {
  evalKind,
  scope,
  datasetVersion,
  isAdmin: isAdminRef,
  owner,
  gateOnly,
})

const { baselines, baselinesBusy, baselinesError, loadBaselines } = useEvaluationBaselines(
  props.api,
  evalKind,
  datasetVersion,
)

const {
  auditAction,
  auditLogs,
  auditNext,
  auditBusy,
  auditError,
  auditPage,
  loadAuditLogs,
  resetAudit,
  turnAudit,
} = useEvaluationAudit(props.api, canWriteRef)

const activeBaseline = computed<EvaluationBaseline | null>(() => {
  return baselines.value.find((item) => item.active && item.scope === scope.value) ?? null
})
const historyBaselines = computed<EvaluationBaseline[]>(() =>
  baselines.value
    .filter((item) => item.scope === scope.value && !item.active)
    .sort((left, right) => (right.created_at > left.created_at ? 1 : -1)),
)
const baselinePassRate = computed(() => activeBaseline.value?.run_pass_rate ?? null)
const latestRunId = computed(() => latestTrend.value?.run_id ?? null)

const latestRunDetail = ref<EvaluationRunDetail | null>(null)
const latestComparisonBusy = ref(false)
const latestComparisonError = ref('')
let comparisonRequest = 0

const latestComparison = computed(() => latestRunDetail.value?.comparison ?? null)

/**
 * 读取最新批次详情以取得入库基线逐例对比；历史批次或缺少基线时保持为空。
 */
async function loadLatestComparison(): Promise<void> {
  const runId = latestRunId.value
  if (!runId) {
    latestRunDetail.value = null
    latestComparisonError.value = ''
    return
  }
  const request = ++comparisonRequest
  latestComparisonBusy.value = true
  latestComparisonError.value = ''
  try {
    const detail = await props.api<EvaluationRunDetail>(
      '/evaluations/runs/' + encodeURIComponent(runId),
    )
    if (request === comparisonRequest) latestRunDetail.value = detail
  } catch (cause) {
    if (request === comparisonRequest) {
      latestRunDetail.value = null
      latestComparisonError.value = errorMessage(cause, '读取最新批次基线对比失败')
    }
  } finally {
    if (request === comparisonRequest) latestComparisonBusy.value = false
  }
}

/**
 * 把抽屉中的轨迹关联转交工作台打开执行轨迹。
 * @param taskId - 关联任务编号。
 * @param traceId - 关联轨迹编号。
 */
function handleInspect(taskId: string, traceId: string): void {
  emit('inspect', taskId, traceId)
}

const auditOpen = ref(false)
const baselineDialogOpen = ref(false)
const baselineTarget = ref<EvaluationRun | null>(null)
const runDrawer = ref<InstanceType<typeof EvaluationRunDetailDrawer> | null>(null)

/**
 * 打开批次详情抽屉。
 * @param runId - 批次编号。
 */
function openRunDetail(runId: string): void {
  void runDrawer.value?.openRun(runId)
}

/**
 * 打开设为基线弹窗。
 * @param run - 目标批次。
 */
function openSetBaseline(run: EvaluationRun): void {
  baselineTarget.value = run
  baselineDialogOpen.value = true
}

/**
 * 打开审计抽屉并按需读取审计记录。
 */
function openAudit(): void {
  auditOpen.value = true
  void loadAuditLogs()
}

/**
 * 基线设置成功后刷新基线、趋势与批次。
 */
async function handleBaselineSaved(): Promise<void> {
  await Promise.all([loadBaselines(), loadTrends(), refreshRuns()])
}

/**
 * 刷新结果页当前筛选范围内的全部数据。
 */
async function refreshAll(): Promise<void> {
  refreshing.value = true
  try {
    await Promise.all([loadDatasets(), loadTrends(), loadBaselines(), refreshRuns()])
    if (auditOpen.value && props.canWriteEval) await loadAuditLogs()
  } finally {
    refreshing.value = false
  }
}

watch(runEndpoint, () => {
  if (datasetVersion.value) resetRuns()
})

watch([datasetVersion, scope], () => {
  if (!datasetVersion.value) return
  void loadTrends()
  void loadBaselines()
})

watch(latestRunId, () => {
  void loadLatestComparison()
})

watch(auditAction, () => {
  if (auditOpen.value) resetAudit()
})

watch(
  [() => props.preferredDatasetVersion, datasetVersions],
  ([version]) => {
    if (version && datasetVersions.value.includes(version)) datasetVersion.value = version
  },
  { immediate: true },
)

watch(
  () => props.focusRunId,
  (runId) => {
    if (runId) openRunDetail(runId)
  },
  { immediate: true },
)

onMounted(async () => {
  await loadCatalog()
  await loadDatasets()
  ensureSelections()
  if (!metricKey.value && chartMetrics.value.length) {
    metricKey.value = (coreMetrics.value[0] ?? chartMetrics.value[0]).key
  }
  if (datasetVersion.value) {
    await Promise.all([loadTrends(), loadBaselines()])
  }
})
</script>

<style scoped>
.evaluation-results-controls {
  display: flex;
  align-items: flex-end;
  flex-wrap: wrap;
  gap: 12px 18px;
  margin-bottom: 18px;
}

.evaluation-results-notice {
  display: grid;
  justify-items: start;
  gap: 8px;
  margin-bottom: 18px;
  padding: 16px 18px;
  background: var(--tz-surface-muted);
  border: 1px solid var(--tz-border-soft);
  border-radius: 10px;
}

.evaluation-results-notice strong {
  font-size: 14px;
}

.evaluation-results-notice p {
  margin: 0;
}

.evaluation-results-notice-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.evaluation-audit-filter {
  margin-bottom: 12px;
}

.evaluation-audit-filter :deep(.el-select) {
  width: 200px;
}

@media (max-width: 720px) {
  .evaluation-results-controls {
    align-items: stretch;
  }

  .evaluation-results-controls :deep(.el-select) {
    width: 100%;
  }
}
</style>
