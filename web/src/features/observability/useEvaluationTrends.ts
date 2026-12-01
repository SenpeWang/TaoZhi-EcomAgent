import { computed, ref, type Ref } from 'vue'
import type { ApiClient } from '../../shared/apiTypes'
import {
  EVAL_MODE,
  type EvaluationKind,
  type EvaluationMetricSpec,
  type EvaluationScope,
  type EvaluationTrends,
} from './evaluationTypes'

const TREND_LIMIT = 30

/**
 * 评测趋势组合式函数：按评测体系、数据集版本与口径读取指标趋势，
 * 供结果页状态条与趋势图共用。执行方式固定为真实执行。
 * @param api - 已绑定账号的接口。
 * @param options - 当前筛选条件与指标目录。
 * @param options.evalKind - 当前评测体系。
 * @param options.scope - 当前评测口径。
 * @param options.datasetVersion - 当前数据集版本；为空时不加版本过滤。
 * @param options.metrics - 当前口径的指标定义，用于校验目录就绪。
 * @returns 趋势数据、批次序列与读取方法。
 */
export function useEvaluationTrends(
  api: ApiClient,
  options: {
    evalKind: Ref<EvaluationKind>
    scope: Ref<EvaluationScope>
    datasetVersion: Ref<string>
    metrics: Ref<EvaluationMetricSpec[]>
  },
) {
  const trends = ref<EvaluationTrends | null>(null)
  const trendsBusy = ref(false)
  const trendsError = ref('')
  let trendRequest = 0

  const trendItems = computed(() => trends.value?.items ?? [])
  const latestTrend = computed(() => trendItems.value.at(-1) ?? null)

  /**
   * 读取当前体系 + 数据集版本 + 口径的趋势与 active 基线摘要。
   */
  async function loadTrends(): Promise<void> {
    if (!options.datasetVersion.value) {
      trends.value = null
      trendsError.value = ''
      return
    }
    const request = ++trendRequest
    trendsBusy.value = true
    trendsError.value = ''
    try {
      const query = new URLSearchParams({
        eval_kind: options.evalKind.value,
        scope: options.scope.value,
        mode: EVAL_MODE,
        limit: String(TREND_LIMIT),
      })
      query.set('dataset_version', options.datasetVersion.value)
      const response = await api<EvaluationTrends>('/evaluations/metrics/trends?' + query)
      if (request !== trendRequest) return
      trends.value = response
    } catch (cause) {
      if (request === trendRequest) {
        trendsError.value = cause instanceof Error ? cause.message : '读取指标趋势失败'
      }
    } finally {
      if (request === trendRequest) trendsBusy.value = false
    }
  }

  return {
    trends,
    trendsBusy,
    trendsError,
    trendItems,
    latestTrend,
    loadTrends,
  }
}
