<template>
  <EvaluationResultsView
    v-if="view === 'results'"
    :api="api"
    :kind="kind"
    :is-admin="isAdmin"
    :can-write-eval="canWriteEval"
    :focus-run-id="focusRunId"
    :preferred-dataset-version="preferredDatasetVersion"
    :title="resultsTitle"
    @inspect="handleInspect"
    @launch="emit('launch', $event)"
    @focus-consumed="emit('focus-consumed')"
  />
  <EvaluationLaunchView
    v-else
    :api="api"
    :kind="kind"
    :can-write-eval="canWriteEval"
    :preferred-dataset-version="preferredDatasetVersion"
  />
</template>

<script setup lang="ts">
import { computed } from 'vue'
import type { ApiClient } from '../../shared/apiTypes'
import type { EvaluationKind } from './evaluationTypes'
import EvaluationLaunchView from './EvaluationLaunchView.vue'
import EvaluationResultsView from './EvaluationResultsView.vue'

const props = defineProps<{
  isAdmin: boolean
  canWriteEval: boolean
  api: ApiClient
  view: 'launch' | 'results'
  kind: EvaluationKind
  focusRunId?: string | null
  preferredDatasetVersion?: string
}>()
const emit = defineEmits<{
  (e: 'inspect', taskId: string, traceId: string): void
  (e: 'launch', version?: string): void
  (e: 'focus-consumed'): void
}>()

const resultsTitle = computed(() => (props.kind === 'agent' ? 'Agent 评测结果' : 'RAG 评测结果'))

/**
 * 把结果页的发起到轨迹关联转交工作台打开执行轨迹。
 * @param taskId - 关联任务编号。
 * @param traceId - 关联轨迹编号。
 */
function handleInspect(taskId: string, traceId: string): void {
  emit('inspect', taskId, traceId)
}
</script>
