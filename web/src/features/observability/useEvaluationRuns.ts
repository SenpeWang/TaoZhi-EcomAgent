import { computed, type Ref } from 'vue'
import type { ApiClient } from '../../shared/apiTypes'
import { useCursorPage } from '../../shared/useCursorPage'
import {
  EVAL_MODE,
  type EvaluationKind,
  type EvaluationRun,
  type EvaluationScope,
} from './evaluationTypes'

const RUN_PAGE_SIZE = 25

/**
 * 评测批次组合式函数：按当前筛选条件拼装游标分页接口，并复用通用游标分页。
 * 数据集版本、口径与执行方式对整页生效；执行方式固定为真实执行。
 * @param api - 已绑定账号的接口。
 * @param options - 当前筛选条件与权限。
 * @param options.evalKind - 当前评测体系。
 * @param options.scope - 当前评测口径。
 * @param options.datasetVersion - 当前数据集版本。
 * @param options.isAdmin - 当前账号是否为管理员（可跨用户筛选）。
 * @param options.owner - 管理员选择的发起人账号。
 * @param options.gateOnly - 是否只看门禁阻断的批次。
 * @returns 批次列表、分页状态、接口路径与读取方法。
 */
export function useEvaluationRuns(
  api: ApiClient,
  options: {
    evalKind: Ref<EvaluationKind>
    scope: Ref<EvaluationScope>
    datasetVersion: Ref<string>
    isAdmin: Ref<boolean>
    owner: Ref<string>
    gateOnly: Ref<boolean>
  },
) {
  const runEndpoint = computed(() => {
    const query = new URLSearchParams({
      limit: String(RUN_PAGE_SIZE),
      eval_kind: options.evalKind.value,
      scope: options.scope.value,
      mode: EVAL_MODE,
    })
    if (options.datasetVersion.value) query.set('dataset_version', options.datasetVersion.value)
    if (options.isAdmin.value && options.owner.value && options.owner.value !== 'all') {
      query.set('owner_id', options.owner.value)
    }
    if (options.gateOnly.value) query.set('gate_passed', 'false')
    return '/evaluations/runs?' + query
  })
  const {
    rows: runs,
    nextCursor: runsNext,
    busy: runsBusy,
    error: runsError,
    page: runsPageNo,
    refresh: refreshRuns,
    reset: resetRuns,
    turn: turnRuns,
  } = useCursorPage<EvaluationRun>(api, runEndpoint)

  return {
    runEndpoint,
    runs,
    runsNext,
    runsBusy,
    runsError,
    runsPageNo,
    refreshRuns,
    resetRuns,
    turnRuns,
  }
}
