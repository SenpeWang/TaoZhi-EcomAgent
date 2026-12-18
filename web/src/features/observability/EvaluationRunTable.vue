<template>
  <section class="evaluation-runs-section">
    <div class="evaluation-runs-head">
      <h4>评测批次</h4>
      <div class="evaluation-runs-filters">
        <TenantOwnerSelect
          v-if="isAdmin"
          :model-value="owner"
          :api="api"
          @update:model-value="emit('update:owner', $event)"
        />
        <el-switch
          :model-value="gateOnly"
          active-text="只看门禁阻断"
          @update:model-value="emit('update:gateOnly', Boolean($event))"
        />
        <span class="evaluation-meta">第 {{ pageNo }} 页</span>
      </div>
    </div>
    <el-alert v-if="error" type="warning" show-icon :closable="false" :title="error">
      <el-button link type="primary" @click="emit('retry')">重试</el-button>
    </el-alert>
    <el-table
      v-else
      v-loading="busy"
      :data="runs"
      row-key="run_id"
      class="evaluation-runs-table"
      size="small"
      empty-text="当前筛选范围内没有评测批次"
    >
      <el-table-column label="批次与版本" min-width="175">
        <template #default="{ row }">
          <button
            class="evaluation-link"
            type="button"
            :title="row.run_id"
            @click="emit('openRun', row.run_id)"
          >
            {{ traceTime(row.created_at) }}
          </button>
          <div class="evaluation-run-sub">
            <el-tag v-if="row.run_seq" size="small" effect="plain" type="info"
              >第 {{ row.run_seq }} 次</el-tag
            >
            <el-tag size="small" effect="plain">{{
              row.profile_version_tag || '未绑定版本'
            }}</el-tag>
          </div>
        </template>
      </el-table-column>
      <el-table-column v-for="spec in metrics" :key="spec.key" min-width="112">
        <template #header>
          <el-tooltip :content="metricTooltip(spec)" placement="top">
            <div class="evaluation-col-head">
              <span>{{ metricPrimaryLabel(spec) }}</span>
              <small v-if="metricSubLabel(spec)">{{ metricSubLabel(spec) }}</small>
            </div>
          </el-tooltip>
        </template>
        <template #default="{ row }">
          <el-tooltip :content="metricTooltip(spec)" placement="top">
            <span
              class="evaluation-run-metric"
              :class="'metric-tone-' + metricStatusTone(spec, row.summary?.[spec.key] ?? null)"
              >{{ formatMetricValue(spec, row.summary?.[spec.key] ?? null) }}</span
            >
          </el-tooltip>
        </template>
      </el-table-column>
      <el-table-column label="用例通过" min-width="110">
        <template #default="{ row }">
          <div class="evaluation-run-cases">
            <strong>{{ formatCaseRate(row.passed_cases, row.total_cases) }}</strong>
            <small class="evaluation-meta">{{ `${row.passed_cases} / ${row.total_cases}` }}</small>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="基线" min-width="120">
        <template #default="{ row }">
          <span v-if="row.is_baseline" class="evaluation-run-baseline">当前基线</span>
          <span v-else-if="row.comparable === false" class="evaluation-meta">不可比</span>
          <span v-else :class="'evaluation-run-delta tone-' + deltaTone(rowDelta(row))">{{
            formatPointDelta(rowDelta(row))
          }}</span>
        </template>
      </el-table-column>
      <el-table-column min-width="96">
        <template #header>
          <span>门禁</span>
          <el-tooltip :content="gateTooltip(evalKind)" placement="top">
            <span class="evaluation-help">?</span>
          </el-tooltip>
        </template>
        <template #default="{ row }">
          <el-tag :type="row.gate_passed ? 'success' : 'danger'" size="small">
            {{ row.gate_passed ? '通过' : '阻断' }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="130" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="emit('openRun', row.run_id)">查看</el-button>
          <el-button
            v-if="canWrite && row.dataset_id && !row.is_baseline"
            link
            type="primary"
            @click="emit('setBaseline', row)"
            >设为基线</el-button
          >
        </template>
      </el-table-column>
    </el-table>
    <nav class="evaluation-pager" aria-label="评测批次分页">
      <el-button :disabled="busy || pageNo === 1" @click="emit('turn', false)">上一页</el-button>
      <el-button :disabled="busy || !next" @click="emit('turn', true)">下一页</el-button>
    </nav>
  </section>
</template>

<script setup lang="ts">
import type { ApiClient } from '../../shared/apiTypes'
import { traceTime } from '../../shared/labels'
import { deltaTone, formatPointDelta } from './evaluationDashboard'
import type { EvaluationKind, EvaluationMetricSpec, EvaluationRun } from './evaluationTypes'
import { formatMetricValue } from './evaluationTypes'
import {
  gateTooltip,
  metricPrimaryLabel,
  metricStatusTone,
  metricSubLabel,
  metricTooltip,
} from './evaluationHelpers'
import TenantOwnerSelect from './TenantOwnerSelect.vue'
import './evaluations.css'

const props = defineProps<{
  api: ApiClient
  runs: EvaluationRun[]
  busy: boolean
  error: string
  next: string | null
  pageNo: number
  metrics: EvaluationMetricSpec[]
  canWrite: boolean
  isAdmin: boolean
  owner: string
  gateOnly: boolean
  baselinePassRate: number | null
  evalKind?: EvaluationKind
}>()
const emit = defineEmits<{
  (e: 'turn', forward: boolean): void
  (e: 'openRun', runId: string): void
  (e: 'setBaseline', run: EvaluationRun): void
  (e: 'update:owner', owner: string): void
  (e: 'update:gateOnly', gateOnly: boolean): void
  (e: 'retry'): void
}>()

/**
 * 计算批次通过率相对当前 active 基线的差值。
 * @param run - 批次记录。
 * @returns 差值；缺少基线或数据时返回 null。
 */
function rowDelta(run: EvaluationRun): number | null {
  if (props.baselinePassRate === null || run.pass_rate === null) return null
  return run.pass_rate - props.baselinePassRate
}

/**
 * 计算用例通过率百分比文本。
 * @param passed - 通过用例数。
 * @param total - 总用例数。
 * @returns 百分比文本或占位符。
 */
function formatCaseRate(passed: number, total: number): string {
  if (!total) return '—'
  return `${((passed / total) * 100).toFixed(1)}%`
}
</script>

<style scoped>
.evaluation-runs-section {
  margin-bottom: 18px;
  padding: 16px;
  background: var(--tz-surface);
  border: 1px solid var(--tz-border);
  border-radius: 10px;
}

.evaluation-runs-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 10px;
}

.evaluation-runs-head h4 {
  margin: 0;
  font-size: 14px;
  font-weight: 650;
}

.evaluation-runs-filters {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.evaluation-runs-filters :deep(.el-select) {
  width: 200px;
}

.evaluation-run-metric {
  font-variant-numeric: tabular-nums;
}

.evaluation-run-baseline {
  color: var(--tz-warning);
  font-size: 12px;
  font-weight: 600;
}

.evaluation-run-delta {
  font-variant-numeric: tabular-nums;
}

.tone-up {
  color: var(--tz-success);
}

.tone-down {
  color: var(--tz-danger);
}

.tone-flat {
  color: var(--tz-ink-muted);
}

@media (max-width: 720px) {
  .evaluation-runs-filters :deep(.el-select) {
    width: 100%;
  }
}
</style>
