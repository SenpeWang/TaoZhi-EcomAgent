<template>
  <EvaluationResultsView
    v-if="view === 'results'"
    :api="api"
    :kind="kind"
    :is-admin="isAdmin"
    :can-write-eval="canWriteEval"
    :focus-run-id="focusRunId"
    :preferred-dataset-version="preferredDatasetVersion"
    :title="resultsTitle"
    @inspect="handleInspect"
    @launch="emit('launch', $event)"
    @focus-consumed="emit('focus-consumed')"
  />

  <section v-else class="panel evaluation-center">
    <div class="section-heading evaluation-section-head">
      <h3>{{ centerTitle }}</h3>
      <div class="evaluation-head-actions">
        <el-button :loading="refreshing" @click="refreshAll">刷新</el-button>
      </div>
    </div>

    <div class="evaluation-controls">
      <label class="evaluation-control-item">
        <span>数据集版本</span>
        <el-select
          v-model="datasetVersion"
          placeholder="暂无可选版本"
          :disabled="!datasetVersions.length"
          aria-label="选择数据集版本"
        >
          <el-option
            v-for="version in selectableDatasetVersions"
            :key="version"
            :value="version"
            :label="version"
          />
        </el-select>
      </label>
      <label class="evaluation-control-item">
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
      <label class="evaluation-control-item">
        <span>执行方式</span>
        <el-select v-model="mode" aria-label="选择执行方式">
          <el-option
            v-for="item in allowedModes"
            :key="item"
            :value="item"
            :label="evaluationModeLabel(item)"
          />
        </el-select>
      </label>
    </div>
    <el-alert
      v-if="catalogError"
      type="error"
      show-icon
      :title="catalogError"
      :closable="false"
      class="evaluation-catalog-alert"
    />

    <div class="evaluation-tab evaluation-launch">
      <div class="evaluation-subsection-head">
        <h4>
          发起真实评测
          <el-tooltip
            content="评测由 Worker 真实执行；登记算法版本并选择数据集、口径与执行方式后触发，页面只展示任务号与当前进度，结果请到「测评结果」查看。"
            placement="top"
          >
            <span class="evaluation-help">?</span>
          </el-tooltip>
        </h4>
      </div>
      <el-alert
        v-if="!canWriteEval"
        type="info"
        show-icon
        :closable="false"
        title="当前账号可查看评测任务进度，触发/取消评测与登记算法版本需要企业负责人或系统管理员权限。"
      />
      <el-alert v-if="jobError" type="error" show-icon :title="jobError" :closable="false" />
      <p v-if="profilesError" class="evaluation-meta">{{ profilesError }}</p>
      <div v-if="!activeJob" class="evaluation-launch-card">
        <div class="evaluation-launch-copy">
          <strong>{{ evalKindLabel }} 评测</strong>
          <p class="evaluation-meta">
            登记不可变算法版本，选择数据集、口径与真实执行方式后由 Worker 执行。
          </p>
        </div>
        <div v-if="canWriteEval" class="evaluation-launch-actions">
          <el-button @click="openProfileDialog">登记算法版本</el-button>
          <el-button type="primary" @click="openTriggerDialog()">发起评测</el-button>
        </div>
      </div>
      <template v-else>
        <div class="evaluation-job-head">
          <strong>{{ activeJob.job_id }}</strong>
          <el-tag :type="stateTag(activeJob.state)" size="small">{{
            stateText(activeJob.state)
          }}</el-tag>
          <span class="evaluation-meta">{{ activeJob.stage || '等待 Worker 调度' }}</span>
          <el-button v-if="canWriteEval && !jobTerminal" :loading="jobBusy" @click="cancelJob"
            >取消任务</el-button
          >
        </div>
        <el-progress :percentage="activeJob.progress" :status="jobProgressStatus" />
        <p class="evaluation-meta">
          创建 {{ traceTime(activeJob.created_at)
          }}<template v-if="activeJob.started_at">
            · 开始 {{ traceTime(activeJob.started_at) }}</template
          >
          <template v-if="activeJob.finished_at">
            · 结束 {{ traceTime(activeJob.finished_at) }}</template
          >
        </p>
        <el-alert v-if="activeJob.error" type="error" :title="activeJob.error" :closable="false" />
        <p v-if="jobRunId" class="evaluation-meta">
          评测批次已入库：<span class="evaluation-code">{{ jobRunId }}</span
          >，请到「测评结果」查看。
        </p>
      </template>
    </div>

    <EvaluationTriggerDialog
      ref="triggerDialogRef"
      :api="api"
      :eval-kind="kind"
      :scope="scope"
      :mode="mode"
      run-dataset-id=""
      :dataset-version="datasetVersion"
      :profiles="profiles"
      :trigger-datasets="triggerDatasets"
      :scope-options="scopeOptions"
      @profiles-changed="handleProfilesChanged"
      @triggered="handleTriggered"
      @baseline-set="handleBaselineSet"
    />
  </section>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import type { ApiClient } from '../../shared/apiTypes'
import { stateTag, stateText, traceTime } from '../../shared/labels'
import {
  evaluationModeLabel,
  type EvaluationJob,
  type EvaluationJobState,
  type EvaluationKind,
  type EvaluationTriggerReceipt,
} from './evaluationTypes'
import { useEvaluationCatalog } from './useEvaluationCatalog'
import EvaluationTriggerDialog from './EvaluationTriggerDialog.vue'
import EvaluationResultsView from './EvaluationResultsView.vue'

const JOB_POLL_MS = 3000
const JOB_TERMINAL_STATES = new Set<EvaluationJobState>([
  'completed',
  'cancelled',
  'failed',
  'rejected',
  'legacy',
])

const props = defineProps<{
  isAdmin: boolean
  canWriteEval: boolean
  api: ApiClient
  view: 'launch' | 'results'
  kind: EvaluationKind
  focusRunId?: string | null
  preferredDatasetVersion?: string
}>()
const emit = defineEmits<{
  (e: 'inspect', taskId: string, traceId: string): void
  (e: 'launch', version?: string): void
  (e: 'focus-consumed'): void
}>()

const evalKind = computed<EvaluationKind>(() => props.kind)
const evalKindLabel = computed(() => (props.kind === 'agent' ? 'Agent' : 'RAG'))
const centerTitle = computed(() => `${evalKindLabel.value} 评测`)
const resultsTitle = computed(() => `${evalKindLabel.value} 评测结果`)

const refreshing = ref(false)

const {
  catalogError,
  profiles,
  profilesError,
  scope,
  mode,
  datasetVersion,
  datasetVersions,
  allowedModes,
  scopeOptions,
  triggerDatasets,
  loadCatalog,
  loadDatasets,
  loadProfiles,
  ensureSelections,
} = useEvaluationCatalog(props.api, evalKind)

const selectableDatasetVersions = computed(() => datasetVersions.value.slice(0, 1))
watch(
  selectableDatasetVersions,
  () => {
    if (!selectableDatasetVersions.value.length) return
    if (!selectableDatasetVersions.value.includes(datasetVersion.value)) {
      datasetVersion.value = selectableDatasetVersions.value[0]
    }
  },
  { immediate: true },
)
watch(
  () => props.preferredDatasetVersion,
  (version) => {
    if (version && datasetVersions.value.includes(version)) datasetVersion.value = version
  },
  { immediate: true },
)
watch(datasetVersions, () => {
  const version = props.preferredDatasetVersion
  if (version && datasetVersions.value.includes(version)) datasetVersion.value = version
})
watch(datasetVersion, () => {
  void loadProfiles()
})

const activeJob = ref<EvaluationJob | null>(null)
const jobError = ref('')
const jobBusy = ref(false)
const triggerDialogRef = ref<InstanceType<typeof EvaluationTriggerDialog> | null>(null)

let jobTimer: number | null = null
let polledJobId = ''

const jobTerminal = computed(
  () => activeJob.value !== null && JOB_TERMINAL_STATES.has(activeJob.value.state),
)
const jobProgressStatus = computed<'success' | 'exception' | undefined>(() => {
  if (!activeJob.value) return undefined
  if (activeJob.value.state === 'completed') return 'success'
  if (JOB_TERMINAL_STATES.has(activeJob.value.state)) return 'exception'
  return undefined
})
const jobRunId = computed(() => {
  const result = activeJob.value?.result
  return result && typeof result.run_id === 'string' ? result.run_id : ''
})

/**
 * 刷新发起页依赖的数据集与算法版本。
 */
async function refreshAll(): Promise<void> {
  refreshing.value = true
  try {
    await Promise.all([loadDatasets(), loadProfiles()])
  } finally {
    refreshing.value = false
  }
}

/**
 * 打开算法版本登记弹窗。
 */
function openProfileDialog(): void {
  triggerDialogRef.value?.openProfile()
}

/**
 * 打开受控评测发起弹窗，并按当前选择预选口径与执行方式。
 */
function openTriggerDialog(): void {
  triggerDialogRef.value?.openTrigger()
  void loadProfiles()
}

/**
 * 把批次详情中的轨迹关联转交工作台打开执行轨迹。
 * @param taskId - 关联任务编号。
 * @param traceId - 关联轨迹编号。
 */
function handleInspect(taskId: string, traceId: string): void {
  emit('inspect', taskId, traceId)
}

/**
 * 算法版本登记或发起弹窗打开后重新读取算法版本列表。
 */
function handleProfilesChanged(): void {
  void loadProfiles()
}

/**
 * 处理评测提交成功：挂载任务进度并刷新目录与批次。
 * @param receipt - 触发接口返回的任务号与审计号。
 */
async function handleTriggered(receipt: EvaluationTriggerReceipt): Promise<void> {
  presentTriggeredJob(receipt)
  await Promise.all([loadDatasets(), loadTrendsIfResults()])
}

/**
 * 基线设置成功后刷新算法版本。
 */
async function handleBaselineSet(): Promise<void> {
  await loadProfiles()
}

/**
 * 结果页不在本视图内，保留空实现以便触发成功后按需刷新。
 * @returns 立即完成的空操作。
 */
function loadTrendsIfResults(): Promise<void> {
  return Promise.resolve()
}

/**
 * 把触发成功的任务挂到当前面板并开始轮询进度。
 * @param receipt - 触发接口返回的任务号与审计号。
 */
function presentTriggeredJob(receipt: EvaluationTriggerReceipt): void {
  activeJob.value = {
    job_id: receipt.job_id,
    state: receipt.status,
    stage: '已提交，等待 Worker 执行',
    progress: 0,
    result: null,
    error: '',
    created_at: new Date().toISOString(),
    started_at: null,
    finished_at: null,
  }
  startJobPolling(receipt.job_id)
}

/**
 * 停止评测任务轮询。
 */
function stopJobPolling(): void {
  if (jobTimer !== null) {
    window.clearInterval(jobTimer)
    jobTimer = null
  }
  polledJobId = ''
}

/**
 * 读取评测任务最新状态；进入终态后停止轮询并刷新数据。
 * @param jobId - 评测任务编号。
 */
async function pollJob(jobId: string): Promise<void> {
  try {
    const job = await props.api<EvaluationJob>('/evaluations/jobs/' + encodeURIComponent(jobId))
    if (polledJobId !== jobId) return
    const wasTerminal = activeJob.value !== null && JOB_TERMINAL_STATES.has(activeJob.value.state)
    activeJob.value = job
    jobError.value = ''
    if (JOB_TERMINAL_STATES.has(job.state)) {
      stopJobPolling()
      if (!wasTerminal) await finishJob(job)
    }
  } catch (cause) {
    if (polledJobId !== jobId) return
    jobError.value = cause instanceof Error ? cause.message : '读取评测任务失败'
    stopJobPolling()
  }
}

/**
 * 处理评测任务终态：提示结果并刷新评测目录。
 * @param job - 已结束的评测任务。
 */
async function finishJob(job: EvaluationJob): Promise<void> {
  if (job.state === 'completed') {
    const result = job.result
    const runId = result && typeof result.run_id === 'string' ? result.run_id : ''
    ElMessage.success(runId ? `评测完成，批次 ${runId} 已入库` : '评测任务已完成')
    await loadDatasets()
    return
  }
  if (job.state === 'cancelled') {
    ElMessage.warning('评测任务已取消')
    return
  }
  ElMessage.error(job.error || '评测任务执行失败')
}

/**
 * 立即刷新任务并按固定节奏轮询直到终态。
 * @param jobId - 评测任务编号。
 */
function startJobPolling(jobId: string): void {
  stopJobPolling()
  polledJobId = jobId
  void pollJob(jobId)
  jobTimer = window.setInterval(() => {
    void pollJob(jobId)
  }, JOB_POLL_MS)
}

/**
 * 请求取消排队或执行中的评测任务。
 */
async function cancelJob(): Promise<void> {
  const job = activeJob.value
  if (!job) return
  jobBusy.value = true
  jobError.value = ''
  try {
    await props.api<{ message: string }>(
      '/evaluations/jobs/' + encodeURIComponent(job.job_id) + '/cancel',
      'POST',
    )
    ElMessage.success('已请求取消评测任务')
  } catch (cause) {
    jobError.value = cause instanceof Error ? cause.message : '取消评测任务失败'
  } finally {
    jobBusy.value = false
  }
}

onMounted(async () => {
  await loadCatalog()
  await loadDatasets()
  ensureSelections()
  await loadProfiles()
})

onBeforeUnmount(stopJobPolling)
</script>
