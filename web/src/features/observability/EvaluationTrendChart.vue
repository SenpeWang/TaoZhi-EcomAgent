<template>
  <section class="evaluation-trend-section">
    <div class="evaluation-trend-head">
      <h4>批次趋势</h4>
      <div class="evaluation-trend-controls">
        <el-select
          :model-value="metricKey"
          aria-label="趋势指标"
          class="evaluation-trend-metric"
          @update:model-value="emit('update:metricKey', $event)"
        >
          <el-option
            v-for="spec in metrics"
            :key="spec.key"
            :value="spec.key"
            :label="shortMetricLabel(spec)"
          />
        </el-select>
        <el-radio-group
          :model-value="windowSize"
          size="small"
          aria-label="趋势窗口"
          @update:model-value="emit('update:windowSize', Number($event))"
        >
          <el-radio-button :value="10">近 10 批</el-radio-button>
          <el-radio-button :value="20">近 20 批</el-radio-button>
          <el-radio-button :value="30">近 30 批</el-radio-button>
        </el-radio-group>
      </div>
    </div>
    <el-alert v-if="error" type="warning" show-icon :closable="false" :title="error">
      <el-button link type="primary" @click="emit('retry')">重试</el-button>
    </el-alert>
    <div v-else-if="!items.length" class="evaluation-trend-empty">
      <span class="evaluation-meta">当前筛选范围内还没有可用于绘制趋势的批次</span>
    </div>
    <div
      v-else
      ref="container"
      class="evaluation-trend-canvas"
      role="img"
      :aria-label="chartSummary"
    ></div>
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as echarts from 'echarts/core'
import { LineChart } from 'echarts/charts'
import { GridComponent, MarkLineComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import {
  formatMetricValue,
  type EvaluationMetricSpec,
  type EvaluationTrendItem,
} from './evaluationTypes'
import { formatPassRate, trendWindowItems } from './evaluationDashboard'
import { shortMetricLabel } from './evaluationHelpers'

echarts.use([LineChart, GridComponent, TooltipComponent, MarkLineComponent, CanvasRenderer])

const props = defineProps<{
  items: EvaluationTrendItem[]
  metrics: EvaluationMetricSpec[]
  metricKey: string
  windowSize: number
  baselinePassRate: number | null
  error: string
}>()
const emit = defineEmits<{
  (e: 'update:metricKey', key: string): void
  (e: 'update:windowSize', size: number): void
  (e: 'openRun', runId: string): void
  (e: 'retry'): void
}>()

const container = ref<HTMLElement | null>(null)
let chart: echarts.ECharts | null = null
let resizeObserver: ResizeObserver | null = null

const windowItems = computed(() => trendWindowItems(props.items, props.windowSize))
const activeMetric = computed<EvaluationMetricSpec | null>(
  () => props.metrics.find((item) => item.key === props.metricKey) ?? props.metrics[0] ?? null,
)
const chartSummary = computed(() => {
  const current = activeMetric.value
  if (!current || !windowItems.value.length) return '批次趋势图'
  const latestValue = windowItems.value.at(-1)?.summary?.[current.key] ?? null
  return `${shortMetricLabel(current)} 趋势，最近 ${windowItems.value.length} 个批次，最新值 ${formatMetricValue(current, latestValue)}`
})

/**
 * 是否按百分点展示的指标；通过率类指标才绘制基线水平线。
 * @param item - 指标定义。
 * @returns 是否按百分比展示。
 */
function isPercentUnit(item: EvaluationMetricSpec): boolean {
  return item.unit === 'ratio' || item.unit === 'percent'
}

/**
 * 判断指标是否表示通过率，用于决定是否绘制基线参考线。
 * @param item - 指标定义。
 * @returns 是否为通过率类指标。
 */
function isPassRateMetric(item: EvaluationMetricSpec): boolean {
  return item.key === 'task_completion' || item.key.endsWith('pass_rate')
}

/**
 * 把服务端指标值转换为图表坐标值。
 * @param item - 指标定义。
 * @param value - 指标原始值。
 * @returns 图表坐标值。
 */
function chartValue(
  item: EvaluationMetricSpec | null,
  value: number | null | undefined,
): number | null {
  if (!item || value === null || value === undefined || !Number.isFinite(value)) return null
  return isPercentUnit(item) ? value * 100 : value
}

/**
 * 格式化横轴时间标签。
 * @param createdAt - 批次创建时间。
 * @returns 月-日 时:分。
 */
function axisLabel(createdAt: string): string {
  const date = new Date(createdAt)
  if (Number.isNaN(date.getTime())) return ''
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  const hour = String(date.getHours()).padStart(2, '0')
  const minute = String(date.getMinutes()).padStart(2, '0')
  return `${month}-${day} ${hour}:${minute}`
}

/**
 * 格式化图表 tooltip：时间、指标值与门禁结论。
 * @param params - ECharts 当前点参数。
 * @returns 带换行的 tooltip 文本。
 */
function formatTooltip(params: { dataIndex: number }[]): string {
  const current = activeMetric.value
  const index = params[0]?.dataIndex ?? 0
  const row = windowItems.value[index]
  if (!row) return ''
  const value = row.summary?.[current?.key ?? ''] ?? null
  const gate = row.gate_passed ? '门禁通过' : '门禁阻断'
  return `${axisLabel(row.created_at)}<br/>${current ? shortMetricLabel(current) : ''}：${
    current ? formatMetricValue(current, value) : '—'
  }<br/>${gate}`
}

/**
 * 格式化纵轴数值：比例类指标按百分比展示。
 * @param value - 图表坐标值。
 * @returns 轴标签文本。
 */
function formatAxisValue(value: number): string {
  return activeMetric.value && isPercentUnit(activeMetric.value) ? value + '%' : String(value)
}

/**
 * 组装 ECharts 折线配置：通过率类指标附带基线水平线，门禁阻断点标红。
 * @returns ECharts 配置对象。
 */
function buildOption(): Record<string, unknown> {
  const current = activeMetric.value
  const rows = windowItems.value
  const data = rows.map((row) => ({
    value: chartValue(current, row.summary?.[current?.key ?? ''] ?? null),
    itemStyle: { color: row.gate_passed ? '#2563eb' : '#dc2626' },
  }))
  const showBaseline =
    current !== null &&
    isPercentUnit(current) &&
    isPassRateMetric(current) &&
    props.baselinePassRate !== null
  return {
    animation: false,
    grid: { left: 48, right: 20, top: 24, bottom: 32 },
    tooltip: {
      trigger: 'axis',
      formatter: formatTooltip,
    },
    xAxis: {
      type: 'category',
      data: rows.map((row) => axisLabel(row.created_at)),
      axisLabel: { color: '#64748b', fontSize: 12, hideOverlap: true },
      axisLine: { lineStyle: { color: '#e2e8f0' } },
    },
    yAxis: {
      type: 'value',
      axisLabel: {
        color: '#64748b',
        fontSize: 12,
        formatter: formatAxisValue,
      },
      splitLine: { lineStyle: { color: '#f1f5f9' } },
    },
    series: [
      {
        name: current ? shortMetricLabel(current) : '指标',
        type: 'line',
        data,
        symbol: 'circle',
        symbolSize: 7,
        lineStyle: { color: '#2563eb', width: 2 },
        itemStyle: { color: '#2563eb' },
        areaStyle: { color: 'rgba(37, 99, 235, 0.08)' },
        markLine:
          showBaseline && props.baselinePassRate !== null
            ? {
                silent: true,
                symbol: 'none',
                data: [
                  {
                    yAxis: props.baselinePassRate * 100,
                    label: {
                      formatter: '基线 ' + formatPassRate(props.baselinePassRate),
                      color: '#64748b',
                    },
                  },
                ],
                lineStyle: { type: 'dashed', color: '#94a3b8' },
              }
            : undefined,
      },
    ],
  }
}

/**
 * 渲染或更新图表；容器不可见时跳过初始化。
 */
function renderChart(): void {
  if (!container.value || !windowItems.value.length) return
  if (!chart) chart = echarts.init(container.value)
  chart.off('click')
  chart.setOption(buildOption(), true)
  chart.on('click', (params: { dataIndex: number }) => {
    const row = windowItems.value[params.dataIndex]
    if (row) emit('openRun', row.run_id)
  })
}

/**
 * 释放图表实例与尺寸监听。
 */
function disposeChart(): void {
  resizeObserver?.disconnect()
  resizeObserver = null
  chart?.dispose()
  chart = null
}

watch(
  () => [props.items, props.metricKey, props.windowSize],
  async () => {
    await nextTick()
    renderChart()
  },
  { deep: false },
)

onMounted(async () => {
  await nextTick()
  renderChart()
  if (container.value) {
    resizeObserver = new ResizeObserver(() => chart?.resize())
    resizeObserver.observe(container.value)
  }
})

onBeforeUnmount(disposeChart)
</script>

<style scoped>
.evaluation-trend-section {
  margin-bottom: 18px;
  padding: 16px;
  background: var(--tz-surface);
  border: 1px solid var(--tz-border);
  border-radius: 10px;
}

.evaluation-trend-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 8px;
}

.evaluation-trend-head h4 {
  margin: 0;
  font-size: 14px;
  font-weight: 650;
}

.evaluation-trend-controls {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.evaluation-trend-metric {
  width: 190px;
}

.evaluation-trend-canvas {
  width: 100%;
  height: 300px;
}

.evaluation-trend-empty {
  display: grid;
  place-items: center;
  height: 160px;
  background: var(--tz-surface-muted);
  border-radius: 8px;
}

@media (max-width: 720px) {
  .evaluation-trend-canvas {
    height: 220px;
  }

  .evaluation-trend-metric {
    width: 100%;
  }
}
</style>
