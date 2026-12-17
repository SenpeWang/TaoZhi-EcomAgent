<template>
  <section class="evaluation-baseline-section">
    <div class="evaluation-baseline-head">
      <h4>基线对比</h4>
      <span v-if="busy" class="evaluation-meta">加载中…</span>
    </div>
    <el-alert v-if="error" type="warning" show-icon :closable="false" :title="error">
      <el-button link type="primary" @click="emit('retry')">重试</el-button>
    </el-alert>
    <template v-else>
      <div v-if="!activeBaseline" class="evaluation-baseline-card">
        <div class="evaluation-baseline-card-head">
          <el-tag type="info" size="small">当前基线</el-tag>
          <span class="evaluation-meta">尚未设置</span>
        </div>
        <dl class="evaluation-baseline-facts">
          <div>
            <dt>通过率</dt>
            <dd>—</dd>
          </div>
          <div>
            <dt>
              门禁
              <el-tooltip :content="gateTooltip(evalKind)" placement="top">
                <span class="evaluation-help">?</span>
              </el-tooltip>
            </dt>
            <dd>—</dd>
          </div>
          <div>
            <dt>算法版本</dt>
            <dd>—</dd>
          </div>
          <div>
            <dt>设置人</dt>
            <dd>—</dd>
          </div>
        </dl>
        <p class="evaluation-meta">
          当前数据集版本与口径还没有 active
          基线，无法判断最新批次是否变好或变差；可在批次表中把某个批次设为基线。
        </p>
      </div>
      <template v-else>
        <div class="evaluation-baseline-card">
          <div class="evaluation-baseline-card-head">
            <el-tag type="warning" size="small">当前基线</el-tag>
            <button
              class="evaluation-link"
              type="button"
              @click="emit('openRun', activeBaseline.run_id)"
            >
              {{ traceTime(activeBaseline.run_created_at) }}
            </button>
            <span class="evaluation-meta">{{ activeBaseline.note || '未填写基线备注' }}</span>
          </div>
          <dl class="evaluation-baseline-facts">
            <div>
              <dt>通过率</dt>
              <dd>{{ formatPassRate(activeBaseline.run_pass_rate) }}</dd>
            </div>
            <div>
              <dt>
                门禁
                <el-tooltip :content="gateTooltip(evalKind)" placement="top">
                  <span class="evaluation-help">?</span>
                </el-tooltip>
              </dt>
              <dd>{{ activeBaseline.run_gate_passed ? '通过' : '阻断' }}</dd>
            </div>
            <div>
              <dt>算法版本</dt>
              <dd>{{ activeBaseline.algorithm_version || '—' }}</dd>
            </div>
            <div>
              <dt>设置人</dt>
              <dd>
                {{
                  userDisplayLabel(
                    activeBaseline.created_by_name,
                    activeBaseline.created_by_username,
                    activeBaseline.created_by,
                  )
                }}
              </dd>
            </div>
          </dl>
        </div>
        <div
          v-if="latestRunId && latestRunId !== activeBaseline.run_id"
          class="evaluation-baseline-compare"
        >
          <div class="evaluation-baseline-compare-head">
            <span>最新批次 vs 当前基线</span>
            <el-button v-if="comparisonError" link type="primary" @click="emit('retryComparison')"
              >重试</el-button
            >
          </div>
          <el-alert
            v-if="comparisonError"
            type="warning"
            show-icon
            :closable="false"
            :title="comparisonError"
          />
          <el-skeleton v-else-if="comparisonBusy" :rows="1" animated />
          <EvaluationComparisonSummary v-else :comparison="comparison" />
        </div>
        <div v-else-if="latestRunId" class="evaluation-baseline-empty">
          <p class="evaluation-meta">最新批次就是当前基线，暂无可对比对象。</p>
        </div>
      </template>
      <el-collapse v-if="historyBaselines.length" class="evaluation-baseline-history">
        <el-collapse-item :title="`历史基线（${historyBaselines.length}）`" name="history">
          <el-table :data="historyBaselines" size="small" row-key="baseline_id">
            <el-table-column label="数据集版本" min-width="120" prop="dataset_version" />
            <el-table-column label="批次" min-width="150">
              <template #default="{ row }">
                <button class="evaluation-link" type="button" @click="emit('openRun', row.run_id)">
                  {{ traceTime(row.run_created_at) }}
                </button>
              </template>
            </el-table-column>
            <el-table-column label="通过率" width="90">
              <template #default="{ row }">{{ formatPassRate(row.run_pass_rate) }}</template>
            </el-table-column>
            <el-table-column width="92">
              <template #header>
                <span>门禁</span>
                <el-tooltip :content="gateTooltip(evalKind)" placement="top">
                  <span class="evaluation-help">?</span>
                </el-tooltip>
              </template>
              <template #default="{ row }">{{ row.run_gate_passed ? '通过' : '阻断' }}</template>
            </el-table-column>
            <el-table-column label="设置人" min-width="140">
              <template #default="{ row }">
                {{ userDisplayLabel(row.created_by_name, row.created_by_username, row.created_by) }}
              </template>
            </el-table-column>
            <el-table-column label="备注" min-width="160">
              <template #default="{ row }">{{ row.note || '—' }}</template>
            </el-table-column>
          </el-table>
        </el-collapse-item>
      </el-collapse>
    </template>
  </section>
</template>

<script setup lang="ts">
import { traceTime, userDisplayLabel } from '../../shared/labels'
import { formatPassRate } from './evaluationDashboard'
import { gateTooltip } from './evaluationHelpers'
import type { EvaluationBaseline, EvaluationComparison, EvaluationKind } from './evaluationTypes'
import EvaluationComparisonSummary from './EvaluationComparisonSummary.vue'
import './evaluations.css'

defineProps<{
  activeBaseline: EvaluationBaseline | null
  historyBaselines: EvaluationBaseline[]
  comparison: EvaluationComparison | null
  comparisonBusy: boolean
  comparisonError: string
  latestRunId: string | null
  busy: boolean
  error: string
  evalKind?: EvaluationKind
}>()
const emit = defineEmits<{
  (e: 'openRun', runId: string): void
  (e: 'retry'): void
  (e: 'retryComparison'): void
}>()
</script>

<style scoped>
.evaluation-baseline-section {
  padding: 16px;
  background: var(--tz-surface);
  border: 1px solid var(--tz-border);
  border-radius: 10px;
}

.evaluation-baseline-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
}

.evaluation-baseline-head h4 {
  margin: 0;
  font-size: 14px;
  font-weight: 650;
}

.evaluation-baseline-empty {
  display: grid;
  gap: 4px;
}

.evaluation-baseline-empty p {
  margin: 0;
}

.evaluation-baseline-card {
  padding: 12px 14px;
  background: var(--tz-surface-muted);
  border-radius: 8px;
}

.evaluation-baseline-card-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.evaluation-baseline-facts {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
  margin: 10px 0 0;
}

.evaluation-baseline-facts div {
  display: grid;
  gap: 2px;
}

.evaluation-baseline-facts dt {
  color: var(--tz-ink-muted);
  font-size: 12px;
}

.evaluation-baseline-facts dd {
  margin: 0;
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}

.evaluation-baseline-compare {
  display: grid;
  gap: 8px;
  margin-top: 12px;
}

.evaluation-baseline-compare-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  color: var(--tz-ink-secondary);
  font-size: 13px;
  font-weight: 600;
}

.evaluation-baseline-history {
  margin-top: 12px;
}

@media (max-width: 720px) {
  .evaluation-baseline-facts {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
