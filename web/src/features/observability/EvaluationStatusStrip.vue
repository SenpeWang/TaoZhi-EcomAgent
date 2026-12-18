<template>
  <div class="evaluation-status-strip">
    <el-alert
      v-if="error"
      type="warning"
      show-icon
      :closable="false"
      :title="error"
      class="evaluation-status-alert"
    >
      <el-button link type="primary" @click="emit('retry')">重试</el-button>
    </el-alert>
    <el-skeleton v-else-if="!trends && busy" :rows="2" animated />
    <template v-else>
      <div class="evaluation-status-headline" :class="'tone-' + headline.tone">
        <div class="evaluation-status-headline-main">
          <span class="evaluation-status-dot" aria-hidden="true"></span>
          <strong>{{ headline.label }}</strong>
          <span class="evaluation-status-detail">{{ headline.detail }}</span>
        </div>
        <el-button
          v-if="latest"
          size="small"
          plain
          type="primary"
          @click="emit('openRun', latest.run_id)"
          >查看最新批次详情</el-button
        >
      </div>

      <div class="evaluation-status-grid">
        <div class="evaluation-status-tile">
          <span class="evaluation-status-label">最新批次</span>
          <strong class="evaluation-status-value">{{
            latest ? traceTime(latest.created_at) : '—'
          }}</strong>
          <span class="evaluation-status-meta">{{
            latest?.algorithm_version || '未绑定算法版本'
          }}</span>
        </div>
        <div class="evaluation-status-tile">
          <span class="evaluation-status-label">
            质量门禁
            <el-tooltip :content="gateTooltip(evalKind)" placement="top">
              <span class="evaluation-help">?</span>
            </el-tooltip>
          </span>
          <strong
            class="evaluation-status-value"
            :class="latest && !latest.gate_passed ? 'tone-down' : 'tone-up'"
          >
            {{ !latest ? '—' : latest.gate_passed ? '通过' : '阻断' }}
          </strong>
          <span class="evaluation-status-meta"
            >近 {{ windowItems.length }} 批阻断 {{ blockedBatches }} 次</span
          >
        </div>
        <div class="evaluation-status-tile">
          <span class="evaluation-status-label">相对基线变化</span>
          <strong class="evaluation-status-value" :class="'tone-' + deltaTone(delta)">
            {{ latest && latest.is_baseline ? '当前基线' : formatPointDelta(delta) }}
          </strong>
          <span class="evaluation-status-meta">
            <template v-if="latest && latest.is_baseline">本批次即当前基线</template>
            <template v-else-if="latest && latest.comparable === false">不可横向比较</template>
            <template v-else-if="baselinePassRate !== null"
              >基线通过率 {{ formatPassRate(baselinePassRate) }}</template
            >
            <template v-else>尚未设置基线</template>
          </span>
        </div>
        <div class="evaluation-status-tile">
          <span class="evaluation-status-label">
            P95 响应延迟
            <el-tooltip content="95% 的请求在该耗时内完成，反映长尾响应体验" placement="top">
              <span class="evaluation-help">?</span>
            </el-tooltip>
          </span>
          <strong class="evaluation-status-value" :class="'metric-tone-' + p95Tone">
            {{ p95Display }}
          </strong>
          <span class="evaluation-status-meta"
            >近 {{ windowItems.length }} 批平均通过率
            {{ formatPassRate(aggregate.avg_pass_rate) }}</span
          >
        </div>
      </div>

      <div v-if="groupedHighlights.length" class="evaluation-overview-groups">
        <div
          v-for="section in groupedHighlights"
          :key="section.group"
          class="evaluation-overview-group"
        >
          <div class="evaluation-overview-group-head">
            <span>{{ section.group }}</span>
            <small>{{ section.items.length }} 项</small>
          </div>
          <div class="evaluation-overview-cards">
            <el-tooltip
              v-for="card in section.items"
              :key="card.spec.key"
              placement="top"
              :content="metricTooltip(card.spec)"
            >
              <div
                class="evaluation-kpi-card"
                :class="'metric-card-' + metricStatusTone(card.spec, card.value)"
              >
                <div class="evaluation-kpi-head">
                  <span class="evaluation-kpi-title">{{ metricPrimaryLabel(card.spec) }}</span>
                  <span
                    v-if="metricStatusText(card.spec, card.value)"
                    class="evaluation-kpi-badge"
                    :class="'badge-' + metricStatusTone(card.spec, card.value)"
                    >{{ metricStatusText(card.spec, card.value) }}</span
                  >
                </div>
                <strong class="evaluation-kpi-value">{{
                  formatMetricValue(card.spec, card.value)
                }}</strong>
                <span v-if="metricSubLabel(card.spec)" class="evaluation-kpi-sub">{{
                  metricSubLabel(card.spec)
                }}</span>
                <div
                  v-if="metricBarPercent(card.spec, card.value) !== null"
                  class="evaluation-kpi-bar"
                >
                  <span
                    :class="'bar-' + metricStatusTone(card.spec, card.value)"
                    :style="{ width: `${metricBarPercent(card.spec, card.value)}%` }"
                  ></span>
                </div>
              </div>
            </el-tooltip>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { traceTime } from '../../shared/labels'
import {
  dashboardHeadline,
  deltaTone,
  formatPassRate,
  formatPointDelta,
  latestTrendItem,
  trendWindowItems,
} from './evaluationDashboard'
import {
  gateTooltip,
  groupMetricCards,
  metricBarPercent,
  metricPrimaryLabel,
  metricStatusText,
  metricStatusTone,
  metricSubLabel,
  metricTooltip,
  type RunMetricCard,
} from './evaluationHelpers'
import {
  formatMetricValue,
  type EvaluationKind,
  type EvaluationMetricSpec,
  type EvaluationTrends,
} from './evaluationTypes'
import './evaluations.css'

const props = defineProps<{
  trends: EvaluationTrends | null
  busy: boolean
  error: string
  windowSize: number
  evalKind?: EvaluationKind
  metrics?: EvaluationMetricSpec[]
  latestSummary?: Record<string, number | null> | null
}>()
const emit = defineEmits<{
  (e: 'openRun', runId: string): void
  (e: 'retry'): void
}>()

const latest = computed(() => latestTrendItem(props.trends))
const windowItems = computed(() => trendWindowItems(props.trends?.items ?? [], props.windowSize))
const aggregate = computed(
  () =>
    props.trends?.aggregate ?? {
      batches: 0,
      avg_pass_rate: null,
      best_pass_rate: null,
      latest_pass_rate: null,
    },
)
const baselinePassRate = computed(() => props.trends?.baseline?.pass_rate ?? null)
const blockedBatches = computed(() => windowItems.value.filter((item) => !item.gate_passed).length)
const delta = computed(() => latest.value?.pass_rate_delta ?? null)
const headline = computed(() => dashboardHeadline(latest.value))

const activeSummary = computed<Record<string, number | null>>(
  () => props.latestSummary ?? latest.value?.summary ?? {},
)

const p95Spec = computed<EvaluationMetricSpec | null>(() => {
  const list = props.metrics ?? []
  return list.find((spec) => spec.key === 'latency.p95' || spec.key === 'latency_p95_ms') ?? null
})
const p95Value = computed<number | null>(() =>
  p95Spec.value ? (activeSummary.value[p95Spec.value.key] ?? null) : null,
)
const p95Display = computed(() =>
  p95Spec.value ? formatMetricValue(p95Spec.value, p95Value.value) : '—',
)
const p95Tone = computed(() =>
  p95Spec.value ? metricStatusTone(p95Spec.value, p95Value.value) : 'neutral',
)

const groupedHighlights = computed(() => {
  const specs = props.metrics ?? []
  if (!specs.length || !latest.value) return []
  const cards: RunMetricCard[] = specs
    .filter((spec) => spec.key !== 'latency.p95' && spec.key !== 'latency_p95_ms')
    .map((spec) => ({
      spec,
      value: activeSummary.value[spec.key] ?? null,
    }))
  return groupMetricCards(cards)
})
</script>

<style scoped>
.evaluation-status-strip {
  display: grid;
  gap: 12px;
  margin-bottom: 18px;
}

.evaluation-status-alert {
  margin: 0;
}

.evaluation-status-headline {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 10px 14px;
  color: var(--tz-ink);
  background: var(--tz-surface-muted);
  border: 1px solid var(--tz-border-soft);
  border-radius: 10px;
}

.evaluation-status-headline strong {
  font-size: 14px;
  font-weight: 650;
}

.evaluation-status-detail {
  color: var(--tz-ink-muted);
  font-size: 12px;
}

.evaluation-status-dot {
  width: 9px;
  height: 9px;
  border-radius: 50%;
  background: var(--tz-ink-subtle);
}

.tone-success .evaluation-status-dot {
  background: var(--tz-success);
}

.tone-warning .evaluation-status-dot {
  background: var(--tz-warning);
}

.tone-danger .evaluation-status-dot {
  background: var(--tz-danger);
}

.evaluation-status-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}

.evaluation-status-tile {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
  padding: 12px 16px;
  background: var(--tz-surface);
  border: 1px solid var(--tz-border);
  border-radius: 10px;
}

.evaluation-status-label {
  color: var(--tz-ink-muted);
  font-size: 12px;
  font-weight: 600;
}

.evaluation-status-value {
  overflow: hidden;
  color: var(--tz-ink);
  font-size: 20px;
  font-variant-numeric: tabular-nums;
  font-weight: 650;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.evaluation-status-meta {
  color: var(--tz-ink-muted);
  font-size: 12px;
  overflow-wrap: anywhere;
}

.evaluation-status-link {
  align-self: flex-start;
  margin-top: 2px;
}

.tone-up {
  color: var(--tz-success);
}

.tone-down {
  color: var(--tz-danger);
}

.tone-flat {
  color: var(--tz-ink);
}

@media (max-width: 1180px) {
  .evaluation-status-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 720px) {
  .evaluation-status-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
