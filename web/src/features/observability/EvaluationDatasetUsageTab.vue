<template>
  <div>
    <div class="evaluation-dataset-suite-bar">
      <el-select
        v-model="usageDatasetId"
        placeholder="全部套件"
        aria-label="按数据集套件筛选批次"
        class="evaluation-dataset-usage-filter"
      >
        <el-option value="" label="全部套件" />
        <el-option
          v-for="suite in group.suites"
          :key="suite.dataset_id"
          :value="suite.dataset_id"
          :label="`${suiteLabel(suite)}（${suite.case_count} 例）`"
        />
      </el-select>
      <span class="evaluation-meta">
        共 {{ group.batchCount }} 个批次 · 最近
        {{ group.lastRunAt ? traceTime(group.lastRunAt) : '尚未使用' }}
      </span>
    </div>

    <el-alert v-if="usageError" type="error" show-icon :title="usageError" :closable="false" />
    <el-table
      v-else
      v-loading="usageBusy"
      :data="usageRuns"
      row-key="run_id"
      size="small"
      empty-text="该版本尚未用于真实评测"
    >
      <el-table-column label="批次" min-width="155">
        <template #default="{ row }">
          <button
            class="evaluation-link"
            type="button"
            :title="row.run_id"
            @click="emit('open-run', row.run_id)"
          >
            {{ traceTime(row.created_at) }}
          </button>
          <small v-if="row.trigger_note" class="evaluation-meta">{{ row.trigger_note }}</small>
        </template>
      </el-table-column>
      <el-table-column label="数据集套件" min-width="135">
        <template #default="{ row }">{{ suiteLabelByRun(row) }}</template>
      </el-table-column>
      <el-table-column label="评测设置" min-width="130">
        <template #default="{ row }">
          {{ evaluationScopeLabel(row.scope) }} · {{ evaluationModeLabel(row.mode) }}
        </template>
      </el-table-column>
      <el-table-column label="算法版本" min-width="105">
        <template #default="{ row }">{{ row.profile_version_tag || '未绑定' }}</template>
      </el-table-column>
      <el-table-column label="通过 / 总数" width="110">
        <template #default="{ row }">{{ row.passed_cases }} / {{ row.total_cases }}</template>
      </el-table-column>
      <el-table-column width="92">
        <template #header>
          <span>门禁</span>
          <el-tooltip :content="gateTooltip(kind)" placement="top">
            <span class="evaluation-help">?</span>
          </el-tooltip>
        </template>
        <template #default="{ row }">
          <el-tag :type="row.gate_passed ? 'success' : 'danger'" size="small">
            {{ row.gate_passed ? '通过' : '阻断' }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="92" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="emit('open-run', row.run_id)">查看</el-button>
        </template>
      </el-table-column>
    </el-table>
    <nav class="evaluation-pager" aria-label="批次使用分页">
      <span>第 {{ usagePage }} 页</span>
      <el-button :disabled="usageBusy || usagePage === 1" @click="turnUsage(false)"
        >上一页</el-button
      >
      <el-button :disabled="usageBusy || !usageNext" @click="turnUsage(true)">下一页</el-button>
    </nav>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { ApiClient } from '../../shared/apiTypes'
import { traceTime } from '../../shared/labels'
import { useCursorPage } from '../../shared/useCursorPage'
import { gateTooltip } from './evaluationHelpers'
import {
  USAGE_PAGE_SIZE,
  suiteLabel,
  suiteLabelByRun,
  type DatasetSuiteGroup,
} from './evaluationDatasetHelpers'
import {
  evaluationModeLabel,
  evaluationScopeLabel,
  type EvaluationKind,
  type EvaluationRun,
} from './evaluationTypes'
import './evaluations.css'

const props = defineProps<{
  api: ApiClient
  kind: EvaluationKind
  group: DatasetSuiteGroup
}>()

const emit = defineEmits<{
  (e: 'open-run', runId: string): void
}>()

const usageDatasetId = ref('')

const usageEndpoint = computed(() => {
  const query = new URLSearchParams({
    limit: String(USAGE_PAGE_SIZE),
    eval_kind: props.kind,
  })
  if (props.group.version) query.set('dataset_version', props.group.version)
  if (usageDatasetId.value) query.set('dataset_id', usageDatasetId.value)
  return '/evaluations/runs?' + query
})

const {
  rows: usageRuns,
  nextCursor: usageNext,
  busy: usageBusy,
  error: usageError,
  page: usagePage,
  turn: turnUsage,
  reset: resetUsage,
} = useCursorPage<EvaluationRun>(props.api, usageEndpoint, { immediate: false })

watch(
  () => props.group,
  (group) => {
    if (!group.suites.some((suite) => suite.dataset_id === usageDatasetId.value)) {
      usageDatasetId.value = ''
    }
  },
)

watch(
  [() => props.kind, () => props.group.version, usageDatasetId],
  () => {
    if (props.group.version) resetUsage()
  },
  { immediate: true },
)
</script>

<style scoped>
.evaluation-dataset-suite-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px 16px;
  margin-bottom: 12px;
}

.evaluation-dataset-usage-filter {
  width: 220px;
}
</style>
