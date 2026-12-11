<template>
  <div v-loading="boardLoading" class="bi-board">
    <template v-if="board">
      <section class="kpi-grid" aria-label="核心经营指标">
        <div v-for="c in kpiCards" :key="c.label" class="kpi-card" :class="c.tone">
          <div class="kpi-head">
            <span class="kpi-label">{{ c.label }}</span>
            <span class="kpi-badge">{{ c.badge }}</span>
          </div>
          <div class="kpi-value">
            {{ c.value }}<small v-if="c.unit">{{ c.unit }}</small>
          </div>
          <div class="kpi-sub">{{ c.sub }}</div>
        </div>
      </section>

      <div v-if="!hasOrderData" class="panel empty-period-card">
        <strong>当前统计周期（近 {{ board.days || periodDays }} 日）暂无经营订单流水</strong>
        <p v-if="latestOrderLabel">
          系统内最近一笔订单时间为 {{ latestOrderLabel }}，可切换更长统计周期或同步最新交易数据。
        </p>
        <p v-else>当前企业账套尚未录入销售订单流水。</p>
      </div>

      <section v-if="board.low_stock === null && board.gross_profit === null" class="gov-banner">
        <span class="gov-dot" />
        <span>
          销售毛利与分仓安全库存预警属于企业二级机密（L2）经营指标，当前账号仅展示已授权范围内的业务数据。
        </span>
      </section>

      <section class="chart-grid" aria-label="经营趋势与渠道分析">
        <article class="panel chart-panel wide">
          <div class="panel-head">
            <div>
              <h3>成交额日趋势分析</h3>
              <p class="panel-sub">统计周期：近 {{ board.days || periodDays }} 日 · 单位：元</p>
            </div>
          </div>
          <div ref="trendRef" class="chart-box tall" />
          <el-empty
            v-if="!hasRows(board.trend)"
            description="当前周期暂无日趋势数据"
            :image-size="60"
          />
        </article>

        <article class="panel chart-panel">
          <div class="panel-head">
            <div>
              <h3>全渠道成交贡献分布</h3>
              <p class="panel-sub">近 {{ board.days || periodDays }} 日有效成交额 · 单位：元</p>
            </div>
          </div>
          <div ref="channelRef" class="chart-box" />
          <el-empty
            v-if="!hasChannelData"
            description="当前周期暂无渠道成交数据"
            :image-size="60"
          />
        </article>

        <article class="panel chart-panel">
          <div class="panel-head">
            <div>
              <h3>各渠道售后退货率监控</h3>
              <p class="panel-sub">虚线为全渠道均值 · 单位：%</p>
            </div>
          </div>
          <div ref="refundRef" class="chart-box" />
          <el-empty
            v-if="!hasRows(board.refund_rate)"
            description="当前周期暂无退货率数据"
            :image-size="60"
          />
        </article>

        <article class="panel chart-panel wide">
          <div class="panel-head">
            <div>
              <h3>售后工单类型与原因归因</h3>
              <p class="panel-sub">
                近 {{ board.days || periodDays }} 日按售后原因与处理方式分布 · 单位：单
              </p>
            </div>
          </div>
          <div ref="afterRef" class="chart-box" />
          <el-empty
            v-if="!hasRows(board.aftersales)"
            description="当前周期暂无售后工单记录"
            :image-size="60"
          />
        </article>
      </section>

      <section
        v-if="categoryRows.length || lowStockRows.length"
        class="detail-grid"
        aria-label="经营结构明细"
      >
        <article v-if="categoryRows.length" class="panel chart-panel">
          <div class="panel-head">
            <div>
              <h3>品类经营贡献明细</h3>
              <p class="panel-sub">近 {{ board.days || periodDays }} 日全渠道各商品品类表现</p>
            </div>
          </div>
          <el-table :data="categoryRows" size="small" class="enterprise-table">
            <el-table-column prop="category" label="商品品类" min-width="100" />
            <el-table-column label="成交金额" min-width="120" align="right">
              <template #default="{ row }">
                <span class="num-strong">¥{{ fmtExactMoney(row.gsv) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="营收占比" min-width="110" align="right">
              <template #default="{ row }">
                <span class="share-pill">{{ row.sharePct }}%</span>
              </template>
            </el-table-column>
            <el-table-column
              v-if="hasProfitSummary"
              label="销售毛利额"
              min-width="120"
              align="right"
            >
              <template #default="{ row }">
                <span class="num-strong">
                  {{ row.grossProfit !== null ? '¥' + fmtExactMoney(row.grossProfit) : '—' }}
                </span>
              </template>
            </el-table-column>
            <el-table-column v-if="hasProfitSummary" label="毛利率" min-width="90" align="right">
              <template #default="{ row }">
                <span>{{ row.marginPct !== null ? row.marginPct + '%' : '—' }}</span>
              </template>
            </el-table-column>
          </el-table>
        </article>

        <article v-if="lowStockRows.length" class="panel chart-panel">
          <div class="panel-head">
            <div>
              <h3>分仓安全库存预警</h3>
              <p class="panel-sub">低于安全库存阈值 SKU 汇总 · 二级机密 (L2)</p>
            </div>
          </div>
          <el-table :data="lowStockRows" size="small" class="enterprise-table">
            <el-table-column prop="warehouse" label="仓储中心" min-width="120" />
            <el-table-column label="预警 SKU 数" min-width="110" align="right">
              <template #default="{ row }">
                <span class="num-strong">{{ row.count }} 个</span>
              </template>
            </el-table-column>
            <el-table-column label="补货优先级" min-width="110" align="right">
              <template #default="{ row }">
                <el-tag :type="row.count >= 2 ? 'danger' : 'warning'" size="small" effect="light">
                  {{ row.count >= 2 ? '高优先级补货' : '建议及时补货' }}
                </el-tag>
              </template>
            </el-table-column>
          </el-table>
        </article>
      </section>
    </template>
    <el-empty v-else-if="!boardLoading" description="数据中心数据暂不可用" />
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import * as echarts from 'echarts/core'
import { BarChart, LineChart } from 'echarts/charts'
import {
  GridComponent,
  LegendComponent,
  MarkLineComponent,
  TooltipComponent,
} from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { chartAxisStyle, chartColors } from './chartTheme'
import {
  VALUE_LABEL_MAP,
  channelBarLabel,
  currencyTooltipValue,
  fmtExactMoney,
  fmtMoney,
  fmtNum,
  hasRows,
  refundTooltipValue,
  type BiKpiCard,
  type BoardData,
} from './biFormatters'

echarts.use([
  BarChart,
  LineChart,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  MarkLineComponent,
  CanvasRenderer,
])

const props = defineProps<{
  board: BoardData | null
  boardLoading: boolean
  periodDays: number
  latestOrderLabel: string
  active: boolean
}>()

const trendRef = ref<HTMLElement | null>(null)
const channelRef = ref<HTMLElement | null>(null)
const refundRef = ref<HTMLElement | null>(null)
const afterRef = ref<HTMLElement | null>(null)
let charts: echarts.ECharts[] = []

const activeDays = computed(() => props.board?.days || props.periodDays)

const hasOrderData = computed(() => {
  const c = props.board?.cards
  return Boolean(
    c && ((c.gsv_30d !== null && c.gsv_30d > 0) || (c.orders_30d !== null && c.orders_30d > 0)),
  )
})

const hasChannelData = computed(() =>
  Boolean(props.board?.channel_gsv && Object.keys(props.board.channel_gsv).length > 0),
)

const hasProfitSummary = computed(() =>
  Boolean(props.board?.category_summary?.some((item) => item.gross_profit !== null)),
)

const categoryRows = computed(() => {
  const list = props.board?.category_summary || []
  if (!list.length) return []
  const totalGsv = list.reduce((sum, item) => sum + item.gsv, 0)
  return list.map((item) => ({
    category: item.category,
    gsv: item.gsv,
    sharePct: totalGsv > 0 ? ((item.gsv / totalGsv) * 100).toFixed(1) : '0.0',
    grossProfit: item.gross_profit,
    marginPct:
      item.gross_profit !== null && item.gsv > 0
        ? ((item.gross_profit / item.gsv) * 100).toFixed(1)
        : null,
  }))
})

const lowStockRows = computed(() => {
  const rows = props.board?.low_stock?.rows || []
  return rows.map((row) => ({
    warehouse: String(row[0] ?? '未命名仓库'),
    count: Number(row[1] ?? 0),
  }))
})

const kpiCards = computed<BiKpiCard[]>(() => {
  const c = props.board?.cards
  if (!c) return []
  const spanLabel = `近 ${activeDays.value} 日`
  const cards: BiKpiCard[] = []
  cards.push({
    label: '成交总额 (GMV)',
    badge: spanLabel,
    value: fmtMoney(c.gsv_30d),
    unit: '元',
    sub: '有效订单累计（已剔除取消单）',
    tone: 'blue',
  })
  cards.push({
    label: '订单总量',
    badge: spanLabel,
    value: fmtNum(c.orders_30d),
    unit: '单',
    sub: '全渠道订单笔数统计',
    tone: 'cyan',
  })
  if (c.worst_refund_channel) {
    cards.push({
      label: '渠道退货率峰值',
      badge: spanLabel,
      value: `${c.worst_refund_channel.rate}%`,
      unit: '',
      sub: `${c.worst_refund_channel.channel} · 全渠道均值 ${c.avg_refund_rate}%`,
      tone: 'red',
    })
  }
  if (c.gross_profit_30d !== null && c.gross_profit_30d !== undefined) {
    const marginText =
      c.gsv_30d && c.gsv_30d > 0
        ? `综合毛利率 ${((c.gross_profit_30d / c.gsv_30d) * 100).toFixed(1)}% · L2`
        : '成交额 − 商品成本 · L2'
    cards.push({
      label: '销售毛利额',
      badge: spanLabel,
      value: fmtMoney(c.gross_profit_30d),
      unit: '元',
      sub: marginText,
      tone: 'green',
    })
  }
  if (c.aftersales_count !== null && c.aftersales_count !== undefined) {
    cards.push({
      label: '售后工单总量',
      badge: spanLabel,
      value: fmtNum(c.aftersales_count),
      unit: '单',
      sub: '仅退款 · 退货退款 · 换新',
      tone: 'slate',
    })
  }
  if (c.low_stock !== null && c.low_stock !== undefined) {
    cards.push({
      label: '库存预警 SKU',
      badge: '实时库存',
      value: fmtNum(c.low_stock),
      unit: '个',
      sub: '低于安全库存阈值 · L2',
      tone: 'amber',
    })
  }
  return cards
})

/**
 * 释放当前已挂载的 ECharts 实例。
 */
function disposeCharts(): void {
  charts.forEach((c) => c.dispose())
  charts = []
}

/**
 * 渲染数据中心四组图表；对应数据集为空或页签不可见时跳过初始化。
 */
function renderCharts(): void {
  disposeCharts()
  const metrics = props.board
  if (!metrics || !props.active) return
  if (hasRows(metrics.trend) && metrics.trend && trendRef.value) {
    const chart = echarts.init(trendRef.value)
    chart.setOption({
      tooltip: {
        trigger: 'axis',
        valueFormatter: currencyTooltipValue,
      },
      grid: { left: 64, right: 20, top: 20, bottom: 30 },
      xAxis: {
        type: 'category',
        data: metrics.trend.rows.map((r) => String(r[0]).slice(5)),
        ...chartAxisStyle,
      },
      yAxis: { type: 'value', ...chartAxisStyle },
      series: [
        {
          name: '日成交额',
          type: 'line',
          data: metrics.trend.rows.map((r) => r[1]),
          smooth: true,
          symbol: 'circle',
          symbolSize: 5,
          lineStyle: { width: 2.5, color: chartColors.primary },
          itemStyle: { color: chartColors.primary },
          areaStyle: {
            color: {
              type: 'linear',
              x: 0,
              y: 0,
              x2: 0,
              y2: 1,
              colorStops: [
                { offset: 0, color: 'rgba(37, 99, 235, 0.20)' },
                { offset: 1, color: 'rgba(37, 99, 235, 0.01)' },
              ],
            },
          },
        },
      ],
    })
    charts.push(chart)
  }
  if (metrics.channel_gsv && Object.keys(metrics.channel_gsv).length && channelRef.value) {
    const entries = Object.entries(metrics.channel_gsv).reverse()
    const chart = echarts.init(channelRef.value)
    chart.setOption({
      tooltip: {
        trigger: 'axis',
        valueFormatter: currencyTooltipValue,
      },
      grid: { left: 84, right: 64, top: 14, bottom: 26 },
      xAxis: { type: 'value', ...chartAxisStyle },
      yAxis: {
        type: 'category',
        data: entries.map((e) => e[0]),
        ...chartAxisStyle,
        splitLine: { show: false },
      },
      series: [
        {
          name: '成交额',
          type: 'bar',
          data: entries.map((e) => e[1]),
          barWidth: 16,
          itemStyle: { borderRadius: [0, 6, 6, 0], color: chartColors.secondary },
          label: {
            show: true,
            position: 'right',
            color: '#475569',
            fontSize: 12,
            formatter: channelBarLabel,
          },
        },
      ],
    })
    charts.push(chart)
  }
  if (hasRows(metrics.refund_rate) && metrics.refund_rate && refundRef.value) {
    const rows = metrics.refund_rate.rows
    const averageRefundRate = rows.reduce((s, r) => s + Number(r[1]), 0) / Math.max(1, rows.length)
    const chart = echarts.init(refundRef.value)
    chart.setOption({
      tooltip: {
        trigger: 'axis',
        valueFormatter: refundTooltipValue,
      },
      grid: { left: 48, right: 20, top: 20, bottom: 36 },
      xAxis: {
        type: 'category',
        data: rows.map((r) => String(r[0])),
        ...chartAxisStyle,
        axisLabel: { ...chartAxisStyle.axisLabel, rotate: 20 },
      },
      yAxis: { type: 'value', ...chartAxisStyle },
      series: [
        {
          name: '退货率',
          type: 'bar',
          data: rows.map((r) => Number(r[1])),
          barWidth: 22,
          itemStyle: {
            borderRadius: [6, 6, 0, 0],
            /**
             * 按全渠道均值分档着色：高于均值红色预警，接近均值琥珀色，其余绿色稳态。
             * @param p - 数据项包装对象。
             * @param p.value - 退货率百分比数值。
             * @returns 对应预警档位色值。
             */
            color: (p: { value: number }) =>
              p.value >= averageRefundRate
                ? chartColors.danger
                : p.value >= averageRefundRate * 0.7
                  ? chartColors.warning
                  : chartColors.success,
          },
          markLine: {
            symbol: 'none',
            lineStyle: { type: 'dashed', color: '#94a3b8' },
            label: { formatter: '均值 {c}%', color: chartColors.label },
            data: [{ yAxis: Number(averageRefundRate.toFixed(2)) }],
          },
        },
      ],
    })
    charts.push(chart)
  }
  if (hasRows(metrics.aftersales) && metrics.aftersales && afterRef.value) {
    const aftersalesColors: Record<string, string> = {
      refund: chartColors.danger,
      return: chartColors.warning,
      exchange: chartColors.primary,
    }
    const rows = metrics.aftersales.rows
    const reasons = [...new Set(rows.map((r) => String(r[1])))].slice(0, 10)
    const countMap = new Map<string, number>()
    for (const r of rows) {
      const key = `${String(r[0])}::${String(r[1])}`
      countMap.set(key, (countMap.get(key) || 0) + Number(r[2]))
    }
    const chart = echarts.init(afterRef.value)
    chart.setOption({
      tooltip: { trigger: 'axis' },
      legend: { top: 0, textStyle: { color: chartColors.label } },
      grid: { left: 90, right: 24, top: 34, bottom: 26 },
      xAxis: {
        type: 'value',
        ...chartAxisStyle,
        splitLine: { lineStyle: { color: chartColors.grid } },
      },
      yAxis: {
        type: 'category',
        data: reasons,
        ...chartAxisStyle,
        splitLine: { show: false },
      },
      series: ['refund', 'return', 'exchange'].map((t) => ({
        name: VALUE_LABEL_MAP[t],
        type: 'bar',
        stack: 'total',
        barWidth: 16,
        itemStyle: { color: aftersalesColors[t] },
        data: reasons.map((reason) => countMap.get(`${t}::${reason}`) || 0),
      })),
    })
    charts.push(chart)
  }
}

/**
 * 窗口尺寸变化时重算全部图表尺寸。
 */
function onResize(): void {
  charts.forEach((c) => c.resize())
}

watch(
  [() => props.board, () => props.active],
  ([, isActive]) => {
    if (isActive) renderCharts()
  },
  { flush: 'post' },
)

onMounted(() => {
  renderCharts()
  window.addEventListener('resize', onResize)
})

onUnmounted(() => {
  window.removeEventListener('resize', onResize)
  disposeCharts()
})
</script>
