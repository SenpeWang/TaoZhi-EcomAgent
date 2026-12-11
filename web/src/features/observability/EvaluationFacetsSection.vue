<template>
  <section class="evaluation-facets-section">
    <div class="evaluation-subsection-head">
      <h4>分面表现分析</h4>
      <el-radio-group v-model="dimension" size="small" aria-label="切换分面维度">
        <el-radio-button v-for="item in dimensions" :key="item.value" :value="item.value">
          {{ item.label }}
        </el-radio-button>
      </el-radio-group>
    </div>

    <el-alert v-if="error" type="warning" show-icon :closable="false" :title="error">
      <el-button link type="primary" @click="emit('retry')">重试</el-button>
    </el-alert>
    <el-skeleton v-else-if="busy && !facets" :rows="3" animated />
    <el-table v-else :data="activeBuckets" size="small" empty-text="该批次暂无分面统计数据">
      <el-table-column label="分组" min-width="150">
        <template #default="{ row }">{{ bucketLabel(row.key) }}</template>
      </el-table-column>
      <el-table-column label="用例数" width="80" prop="total" />
      <el-table-column label="通过 / 失败 / 不可判" min-width="150">
        <template #default="{ row }">
          {{ row.passed }} / {{ row.failed }} / {{ row.unassessable }}
        </template>
      </el-table-column>
      <el-table-column label="失败归因（环境 / 业务）" min-width="150">
        <template #default="{ row }">
          <span class="evaluation-meta"
            >环境 {{ row.infra_errors }} · 业务 {{ row.business_failures }}</span
          >
        </template>
      </el-table-column>
      <el-table-column label="通过率" width="90">
        <template #default="{ row }">{{ formatPassRate(row.pass_rate) }}</template>
      </el-table-column>
    </el-table>
  </section>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { formatPassRate } from './evaluationDashboard'
import { capabilityLabel, trackLabel } from './evaluationDatasetLabels'
import type { EvaluationFacetBucket, EvaluationKind, EvaluationRunFacets } from './evaluationTypes'
import './evaluations.css'

type FacetDimension = 'capability' | 'difficulty' | 'track' | 'error_kind'

const props = defineProps<{
  facets: EvaluationRunFacets | null
  busy: boolean
  error: string
  evalKind: EvaluationKind
}>()
const emit = defineEmits<{ (e: 'retry'): void }>()

const dimension = ref<FacetDimension>('capability')
const dimensions: { value: FacetDimension; label: string }[] = [
  { value: 'capability', label: '能力大类' },
  { value: 'difficulty', label: '难度' },
  { value: 'track', label: '用例用途' },
  { value: 'error_kind', label: '错误类型' },
]

const activeBuckets = computed<EvaluationFacetBucket[]>(() => {
  if (!props.facets) return []
  return props.facets[dimension.value] ?? []
})

/**
 * 将当前分面维度的分组键转为人类可读名称。
 * @param key - 服务端返回的分组键。
 * @returns 可读分组标签。
 */
function bucketLabel(key: string): string {
  if (!key) return dimension.value === 'error_kind' ? '无异常' : '未标注'
  if (dimension.value === 'capability') return capabilityLabel(props.evalKind, key)
  if (dimension.value === 'track') return trackLabel(key)
  return key
}
</script>

<style scoped>
.evaluation-facets-section {
  margin: 14px 0;
}
</style>
