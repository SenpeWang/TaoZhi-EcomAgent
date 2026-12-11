<template>
  <section class="evaluation-matrix-section">
    <div class="evaluation-subsection-head">
      <div>
        <h4>逐例回归矩阵</h4>
        <p class="evaluation-meta">
          对比近期批次同一用例的稳定性，快速定位跨批回归与抖动（Flaky）样本。
        </p>
      </div>
      <div class="evaluation-runs-filters">
        <el-select
          v-if="suiteDatasets.length > 1"
          v-model="selectedDatasetId"
          placeholder="全部套件"
          aria-label="按套件筛选回归矩阵"
          style="width: 190px"
        >
          <el-option value="" label="全部套件" />
          <el-option
            v-for="item in suiteDatasets"
            :key="item.dataset_id"
            :value="item.dataset_id"
            :label="evaluationSuites[item.suite] ?? item.name"
          />
        </el-select>
        <el-switch v-model="flakyOnly" active-text="只看异常/抖动" />
        <el-button :loading="busy" @click="loadMatrix">刷新矩阵</el-button>
      </div>
    </div>

    <el-alert v-if="error" type="warning" show-icon :closable="false" :title="error">
      <el-button link type="primary" @click="loadMatrix">重试</el-button>
    </el-alert>
    <el-skeleton v-else-if="busy && !matrix" :rows="4" animated />
    <template v-else-if="matrix">
      <p class="evaluation-meta">
        近 {{ matrix.runs.length }} 批 · 共 {{ matrix.cases.length }} 例 · 抖动 {{ flakyCount }} 例
      </p>
      <el-table
        v-loading="busy"
        :data="visibleCases"
        row-key="case_id"
        size="small"
        max-height="420"
        empty-text="当前筛选范围内暂无回归矩阵数据"
      >
        <el-table-column label="用例" min-width="210" fixed="left">
          <template #default="{ row }">
            <span>{{ row.name || row.case_id }}</span>
            <small class="evaluation-meta">{{ row.case_id }}</small>
          </template>
        </el-table-column>
        <el-table-column label="套件" width="110">
          <template #default="{ row }">
            {{ evaluationSuites[row.suite] || row.suite || '—' }}
          </template>
        </el-table-column>
        <el-table-column label="通过率" width="90">
          <template #default="{ row }">
            {{ formatPassRate(row.pass_rate) }}
            <el-tag v-if="row.flaky" type="warning" size="small" effect="plain">抖动</el-tag>
          </template>
        </el-table-column>
        <el-table-column v-for="run in matrix.runs" :key="run.run_id" min-width="110">
          <template #header>
            <button
              type="button"
              class="evaluation-link"
              :title="run.run_id"
              @click="emit('openRun', run.run_id)"
            >
              {{ run.run_seq ? `#${run.run_seq}` : compactTime(run.created_at) }}
            </button>
            <small class="evaluation-meta">{{ run.profile_version_tag || '默认' }}</small>
          </template>
          <template #default="{ row }">
            <template v-if="row.cells[run.run_id]">
              <el-tooltip
                :disabled="!cellTooltip(row.cells[run.run_id])"
                :content="cellTooltip(row.cells[run.run_id])"
                placement="top"
              >
                <el-tag
                  :type="evaluationTags[row.cells[run.run_id].status as EvaluationStatus]"
                  size="small"
                >
                  {{ evaluationStatuses[row.cells[run.run_id].status as EvaluationStatus] }}
                </el-tag>
              </el-tooltip>
            </template>
            <span v-else class="evaluation-meta">—</span>
          </template>
        </el-table-column>
      </el-table>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import type { ApiClient } from '../../shared/apiTypes'
import { errorMessage } from '../../shared/http'
import { compactTime } from '../../shared/labels'
import { formatPassRate } from './evaluationDashboard'
import {
  evaluationStatuses,
  evaluationSuites,
  evaluationTags,
  type EvaluationDataset,
  type EvaluationKind,
  type EvaluationMatrixCell,
  type EvaluationRunMatrix,
  type EvaluationScope,
  type EvaluationStatus,
} from './evaluationTypes'
import './evaluations.css'

const MATRIX_RUN_LIMIT = 10

const props = defineProps<{
  api: ApiClient
  evalKind: EvaluationKind
  scope: EvaluationScope
  datasetVersion: string
  datasets: EvaluationDataset[]
}>()
const emit = defineEmits<{ (e: 'openRun', runId: string): void }>()

const matrix = ref<EvaluationRunMatrix | null>(null)
const busy = ref(false)
const error = ref('')
const selectedDatasetId = ref('')
const flakyOnly = ref(false)
let matrixRequest = 0

const suiteDatasets = computed(() =>
  props.datasets.filter(
    (item) =>
      item.eval_kind === props.evalKind &&
      (!props.datasetVersion || item.version === props.datasetVersion),
  ),
)

const flakyCount = computed(() => (matrix.value?.cases ?? []).filter((item) => item.flaky).length)

const visibleCases = computed(() => {
  const cases = matrix.value?.cases ?? []
  if (!flakyOnly.value) return cases
  return cases.filter((item) => item.flaky || (item.pass_rate !== null && item.pass_rate < 1))
})

/**
 * 格式化矩阵单元格的悬浮详情（分值与错误类型）。
 * @param cell - 单元格判定结果。
 * @returns 悬浮说明文本；无补充信息时返回空串。
 */
function cellTooltip(cell: EvaluationMatrixCell): string {
  const parts: string[] = []
  if (typeof cell.score === 'number') parts.push('得分 ' + cell.score.toFixed(2))
  if (cell.error_kind) parts.push('错误 ' + cell.error_kind)
  return parts.join(' · ')
}

/**
 * 读取近期多个批次的跨用例回归矩阵。
 */
async function loadMatrix(): Promise<void> {
  const request = ++matrixRequest
  busy.value = true
  error.value = ''
  try {
    const query = new URLSearchParams({
      eval_kind: props.evalKind,
      scope: props.scope,
      limit: String(MATRIX_RUN_LIMIT),
    })
    if (selectedDatasetId.value) query.set('dataset_id', selectedDatasetId.value)
    const response = await props.api<EvaluationRunMatrix>('/evaluations/runs/matrix?' + query)
    if (request === matrixRequest) matrix.value = response
  } catch (cause) {
    if (request === matrixRequest) {
      matrix.value = null
      error.value = errorMessage(cause, '读取回归矩阵失败')
    }
  } finally {
    if (request === matrixRequest) busy.value = false
  }
}

watch(suiteDatasets, (items) => {
  if (
    selectedDatasetId.value &&
    !items.some((item) => item.dataset_id === selectedDatasetId.value)
  ) {
    selectedDatasetId.value = ''
  }
})

watch([() => props.evalKind, () => props.scope, selectedDatasetId], () => {
  void loadMatrix()
})

onMounted(() => {
  void loadMatrix()
})
</script>

<style scoped>
.evaluation-matrix-section {
  margin-bottom: 18px;
  padding: 16px;
  background: var(--tz-surface);
  border: 1px solid var(--tz-border);
  border-radius: 10px;
}

.evaluation-runs-filters {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}
</style>
