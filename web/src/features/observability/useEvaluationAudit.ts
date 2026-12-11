import { computed, ref, type Ref } from 'vue'
import type { ApiClient } from '../../shared/apiTypes'
import { useCursorPage } from '../../shared/useCursorPage'
import { type EvaluationAuditAction, type EvaluationAuditLog } from './evaluationTypes'

const AUDIT_PAGE_SIZE = 30

/**
 * 评测审计组合式函数：维护动作筛选、游标分页与读取状态；仅写入权限账号可读取。
 * @param api - 已绑定账号的接口。
 * @param canWriteEval - 当前账号是否具备评测写入权限。
 * @returns 审计记录、动作筛选、分页状态与读取方法。
 */
export function useEvaluationAudit(api: ApiClient, canWriteEval: Ref<boolean>) {
  const auditAction = ref<EvaluationAuditAction | ''>('')
  const auditEndpoint = computed(() => {
    const query = new URLSearchParams({ limit: String(AUDIT_PAGE_SIZE) })
    if (auditAction.value) query.set('action', auditAction.value)
    return '/evaluations/audit-logs?' + query
  })
  const {
    rows: auditLogs,
    nextCursor: auditNext,
    busy: auditBusy,
    error: auditError,
    page: auditPage,
    refresh: loadAuditLogs,
    reset: resetAudit,
    turn: turnAudit,
  } = useCursorPage<EvaluationAuditLog>(api, auditEndpoint, {
    immediate: false,
    errorMessage: '读取审计留痕失败',
    canLoad:
      /**
       * 仅具备评测写入权限时允许拉取审计留痕。
       * @returns 是否具备读取权限。
       */
      () => canWriteEval.value,
  })

  return {
    auditAction,
    auditLogs,
    auditNext,
    auditBusy,
    auditError,
    auditPage,
    loadAuditLogs,
    resetAudit,
    turnAudit,
  }
}
