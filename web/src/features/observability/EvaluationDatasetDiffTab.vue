<template>
  <div class="evaluation-diff-panel">
    <div class="evaluation-dataset-suite-bar">
      <label class="evaluation-diff-select">
        <span>基准版本（Base）</span>
        <el-select v-model="baseDatasetId" placeholder="选择基准数据集" aria-label="选择基准数据集">
          <el-option
            v-for="item in datasets"
            :key="item.dataset_id"
            :value="item.dataset_id"
            :label="datasetOptionLabel(item)"
          />
        </el-select>
      </label>
      <label class="evaluation-diff-select">
        <span>目标版本（Target）</span>
        <el-select
          v-model="targetDatasetId"
          placeholder="选择目标数据集"
          aria-label="选择目标数据集"
        >
          <el-option
            v-for="item in datasets"
            :key="item.dataset_id"
            :value="item.dataset_id"
            :label="datasetOptionLabel(item)"
          />
        </el-select>
      </label>
      <el-button type="primary" :disabled="!canCompare" :loading="busy" @click="loadDiff">
        对比版本差异
      </el-button>
    </div>

    <el-alert v-if="error" type="error" show-icon :title="error" :closable="false" />
    <el-skeleton v-else-if="busy && !diff" :rows="4" animated />
    <template v-else-if="diff">
      <div class="evaluation-diff-summary">
        <div class="evaluation-diff-tile">
          <span>新增用例</span>
          <strong class="tone-up">+{{ diff.added.length }}</strong>
        </div>
        <div class="evaluation-diff-tile">
          <span>移除用例</span>
          <strong class="tone-down">-{{ diff.removed.length }}</strong>
        </div>
        <div class="evaluation-diff-tile">
          <span>内容变更</span>
          <strong>{{ diff.modified.length }}</strong>
        </div>
        <div class="evaluation-diff-tile">
          <span>未变更</span>
          <strong>{{ diff.unchanged_count }}</strong>
        </div>
      </div>

      <el-radio-group v-model="changeKind" size="small" class="evaluation-diff-kind">
        <el-radio-button value="modified">变更（{{ diff.modified.length }}）</el-radio-button>
        <el-radio-button value="added">新增（{{ diff.added.length }}）</el-radio-button>
        <el-radio-button value="removed">移除（{{ diff.removed.length }}）</el-radio-button>
      </el-radio-group>

      <el-table
        :data="activeRows"
        row-key="case_id"
        size="small"
        max-height="380"
        empty-text="此类差异无变更用例"
      >
        <el-table-column label="用例 ID" min-width="150" prop="case_id" />
        <el-table-column label="套件" width="120">
          <template #default="{ row }">{{
            evaluationSuites[row.suite] || row.suite || '—'
          }}</template>
        </el-table-column>
        <el-table-column label="能力大类" width="130">
          <template #default="{ row }">{{
            row.capability ? capabilityLabel(evalKind, row.capability) : '—'
          }}</template>
        </el-table-column>
        <el-table-column label="用途" width="90">
          <template #default="{ row }">{{ row.track ? trackLabel(row.track) : '—' }}</template>
        </el-table-column>
        <el-table-column label="摘要变化" min-width="210">
          <template #default="{ row }">
            <code class="evaluation-code"
              >{{ shortSha(row.base_sha256) }} -> {{ shortSha(row.target_sha256) }}</code
            >
          </template>
        </el-table-column>
      </el-table>
    </template>
    <p v-else class="evaluation-meta">选择两个不同的数据集版本以对比用例增删改差异。</p>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { ApiClient } from '../../shared/apiTypes'
import { errorMessage } from '../../shared/http'
import { capabilityLabel, trackLabel } from './evaluationDatasetLabels'
import { shortSha } from './evaluationHelpers'
import {
  evaluationSuites,
  type EvaluationDataset,
  type EvaluationDatasetDiff,
  type EvaluationKind,
} from './evaluationTypes'
import './evaluations.css'

const props = defineProps<{
  api: ApiClient
  evalKind: EvaluationKind
  datasets: EvaluationDataset[]
  currentDatasetId: string
}>()

const baseDatasetId = ref('')
const targetDatasetId = ref('')
const changeKind = ref<'modified' | 'added' | 'removed'>('modified')
const diff = ref<EvaluationDatasetDiff | null>(null)
const busy = ref(false)
const error = ref('')
let diffRequest = 0

const canCompare = computed(
  () =>
    Boolean(baseDatasetId.value) &&
    Boolean(targetDatasetId.value) &&
    baseDatasetId.value !== targetDatasetId.value,
)

const activeRows = computed(() => {
  if (!diff.value) return []
  return diff.value[changeKind.value]
})

/**
 * 格式化版本对比下拉项文案。
 * @param dataset - 数据集条目。
 * @returns 版本与套件组合标签。
 */
function datasetOptionLabel(dataset: EvaluationDataset): string {
  return `${dataset.version} · ${evaluationSuites[dataset.suite] ?? dataset.name}`
}

/**
 * 加载两个数据集版本之间的用例增删改差异。
 */
async function loadDiff(): Promise<void> {
  if (!canCompare.value) return
  const request = ++diffRequest
  busy.value = true
  error.value = ''
  try {
    const query = new URLSearchParams({
      base_dataset_id: baseDatasetId.value,
      target_dataset_id: targetDatasetId.value,
    })
    const result = await props.api<EvaluationDatasetDiff>('/evaluations/datasets/diff?' + query)
    if (request === diffRequest) diff.value = result
  } catch (cause) {
    if (request === diffRequest) {
      diff.value = null
      error.value = errorMessage(cause, '读取数据集版本差异失败')
    }
  } finally {
    if (request === diffRequest) busy.value = false
  }
}

watch(
  [() => props.datasets, () => props.currentDatasetId],
  ([items, currentId]) => {
    if (!items.length) {
      baseDatasetId.value = ''
      targetDatasetId.value = ''
      diff.value = null
      return
    }
    if (
      !targetDatasetId.value ||
      !items.some((item) => item.dataset_id === targetDatasetId.value)
    ) {
      targetDatasetId.value = currentId || items[0].dataset_id
    }
    const target = items.find((item) => item.dataset_id === targetDatasetId.value)
    if (!baseDatasetId.value || !items.some((item) => item.dataset_id === baseDatasetId.value)) {
      const sameSuiteOther = items.find(
        (item) => item.dataset_id !== targetDatasetId.value && item.suite === target?.suite,
      )
      const anyOther = items.find((item) => item.dataset_id !== targetDatasetId.value)
      baseDatasetId.value =
        sameSuiteOther?.dataset_id ?? anyOther?.dataset_id ?? targetDatasetId.value
    }
  },
  { immediate: true },
)
</script>

<style scoped>
.evaluation-diff-select {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: var(--tz-ink-muted);
  min-width: 220px;
}

.evaluation-diff-summary {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(110px, 1fr));
  gap: 8px;
  margin: 12px 0;
}

.evaluation-diff-tile {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 10px 12px;
  background: var(--tz-surface-muted, var(--tz-surface));
  border: 1px solid var(--tz-border);
  border-radius: 10px;
}

.evaluation-diff-tile span {
  color: var(--tz-ink-muted);
  font-size: 12px;
}

.evaluation-diff-tile strong {
  font-size: 18px;
}

.evaluation-diff-kind {
  margin-bottom: 10px;
}

.tone-up {
  color: var(--tz-success);
}

.tone-down {
  color: var(--tz-danger);
}
</style>
