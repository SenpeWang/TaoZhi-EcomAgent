<template>
  <el-dialog
    :model-value="modelValue"
    title="设为评测基线"
    width="520px"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <el-form label-position="top">
      <el-form-item label="基线批次">
        <span>{{ run ? traceTime(run.created_at) : '—' }}</span>
        <small class="evaluation-meta">
          数据集版本 {{ run?.dataset_version || '—' }} · 口径
          {{ run ? evaluationScopeLabel(run.scope) : '—' }}
        </small>
      </el-form-item>
      <el-form-item label="基线备注（必填）">
        <el-input
          v-model="note"
          maxlength="500"
          show-word-limit
          placeholder="说明为什么把该批次设为当前数据集版本与口径的基线"
        />
      </el-form-item>
      <el-alert v-if="error" type="error" :title="error" :closable="false" />
    </el-form>
    <template #footer>
      <el-button @click="emit('update:modelValue', false)">取消</el-button>
      <el-button type="primary" :loading="busy" @click="submit">确认设为基线</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { ElMessage } from 'element-plus'
import type { ApiClient } from '../../shared/apiTypes'
import { errorMessage } from '../../shared/http'
import { traceTime } from '../../shared/labels'
import { evaluationScopeLabel, type EvaluationRun } from './evaluationTypes'
import './evaluations.css'

const props = defineProps<{
  modelValue: boolean
  api: ApiClient
  run: EvaluationRun | null
}>()
const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'saved'): void
}>()

const note = ref('')
const busy = ref(false)
const error = ref('')

/**
 * 提交基线设置请求并提示结果。
 */
async function submit(): Promise<void> {
  const run = props.run
  if (!run) return
  if (!note.value.trim()) {
    error.value = '请填写基线备注，说明该批次被选为基线的依据'
    return
  }
  busy.value = true
  error.value = ''
  try {
    await props.api('/evaluations/baselines', 'POST', {
      run_id: run.run_id,
      note: note.value.trim(),
    })
    ElMessage.success('已把该批次设为当前活跃基线')
    note.value = ''
    emit('update:modelValue', false)
    emit('saved')
  } catch (cause) {
    error.value = errorMessage(cause, '设置基线失败')
  } finally {
    busy.value = false
  }
}
</script>
