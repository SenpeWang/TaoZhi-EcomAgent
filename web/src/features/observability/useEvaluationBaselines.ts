import { ref, type Ref } from 'vue'
import type { ApiClient, Items } from '../../shared/apiTypes'
import { errorMessage } from '../../shared/http'
import { type EvaluationBaseline, type EvaluationKind } from './evaluationTypes'

/**
 * 评测基线组合式函数：读取当前体系与数据集版本下的全部基线，
 * 由页面按当前口径区分 active 与历史记录。
 * @param api - 已绑定账号的接口。
 * @param evalKind - 当前评测体系。
 * @param datasetVersion - 当前数据集版本；为空时不发请求。
 * @returns 基线列表、读取状态与读取方法。
 */
export function useEvaluationBaselines(
  api: ApiClient,
  evalKind: Ref<EvaluationKind>,
  datasetVersion: Ref<string>,
) {
  const baselines = ref<EvaluationBaseline[]>([])
  const baselinesBusy = ref(false)
  const baselinesError = ref('')
  let baselineRequest = 0

  /**
   * 读取当前评测体系与数据集版本下的基线（active 与历史）。
   */
  async function loadBaselines(): Promise<void> {
    if (!datasetVersion.value) {
      baselines.value = []
      baselinesError.value = ''
      return
    }
    const request = ++baselineRequest
    baselinesBusy.value = true
    baselinesError.value = ''
    try {
      const query = new URLSearchParams({
        eval_kind: evalKind.value,
        dataset_version: datasetVersion.value,
        include_history: 'true',
      })
      const page = await api<Items<EvaluationBaseline>>('/evaluations/baselines?' + query)
      if (request !== baselineRequest) return
      baselines.value = page.items
    } catch (cause) {
      if (request === baselineRequest) {
        baselinesError.value = errorMessage(cause, '读取基线失败')
      }
    } finally {
      if (request === baselineRequest) baselinesBusy.value = false
    }
  }

  return {
    baselines,
    baselinesBusy,
    baselinesError,
    loadBaselines,
  }
}
