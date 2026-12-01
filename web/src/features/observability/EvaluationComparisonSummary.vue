<template>
  <div class="evaluation-comparison">
    <el-alert
      v-if="!comparison"
      type="info"
      show-icon
      :closable="false"
      title="该批次没有可用的入库基线对比数据"
    />
    <template v-else>
      <el-alert
        v-if="!comparison.comparable"
        type="warning"
        show-icon
        :closable="false"
        title="本次对照缺少可配对样本，不给出逐例结论"
      />
      <div class="evaluation-comparison-counts">
        <span>配对 {{ pairedTotal }} 例</span>
        <span>排除 {{ comparison.excluded_count }} 例</span>
        <el-tag :type="comparison.passed ? 'success' : 'danger'" size="small">
          {{ comparison.passed ? '对比通过' : '存在回归' }}
        </el-tag>
      </div>
      <div class="evaluation-comparison-grid">
        <div class="evaluation-comparison-tile">
          <span>修复</span>
          <strong class="tone-up">{{ totalOf('fixed') }}</strong>
        </div>
        <div class="evaluation-comparison-tile">
          <span>回归</span>
          <strong class="tone-down">{{ totalOf('regressed') }}</strong>
        </div>
        <div class="evaluation-comparison-tile">
          <span>持续失败</span>
          <strong>{{ totalOf('stable_failed') }}</strong>
        </div>
        <div class="evaluation-comparison-tile">
          <span>稳定通过</span>
          <strong>{{ totalOf('stable_passed') }}</strong>
        </div>
      </div>
      <el-collapse class="evaluation-comparison-lists">
        <el-collapse-item :title="`回归用例（${totalOf('regressed')}）`" name="regressed">
          <p class="evaluation-comparison-cases">{{ caseList('regressed') }}</p>
        </el-collapse-item>
        <el-collapse-item :title="`修复用例（${totalOf('fixed')}）`" name="fixed">
          <p class="evaluation-comparison-cases">{{ caseList('fixed') }}</p>
        </el-collapse-item>
        <el-collapse-item
          :title="`持续失败用例（${totalOf('stable_failed')}）`"
          name="stable_failed"
        >
          <p class="evaluation-comparison-cases">{{ caseList('stable_failed') }}</p>
        </el-collapse-item>
      </el-collapse>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import type { EvaluationComparison } from './evaluationTypes'

const props = defineProps<{ comparison: EvaluationComparison | null }>()

const pairedTotal = computed(() => {
  const counts = props.comparison?.paired_counts
  if (!counts) return 0
  return counts.standard + counts.challenge
})

/**
 * 汇总标准集与挑战集某类变化数量。
 * @param key - 变化类别键。
 * @returns 两类套件中的用例总数。
 */
function totalOf(key: 'fixed' | 'regressed' | 'stable_failed' | 'stable_passed'): number {
  const changes = props.comparison?.changes
  if (!changes) return 0
  return changes.standard[key].length + changes.challenge[key].length
}

/**
 * 列出标准集与挑战集中的用例编号。
 * @param key - 变化类别键。
 * @returns 逗号分隔的用例编号或占位文案。
 */
function caseList(key: 'fixed' | 'regressed' | 'stable_failed'): string {
  const changes = props.comparison?.changes
  if (!changes) return '—'
  const ids = [...changes.standard[key], ...changes.challenge[key]]
  return ids.length ? ids.join('、') : '无'
}
</script>

<style scoped>
.evaluation-comparison {
  display: grid;
  gap: 10px;
}

.evaluation-comparison-counts {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  color: var(--tz-ink-muted);
  font-size: 12px;
}

.evaluation-comparison-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}

.evaluation-comparison-tile {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 10px 12px;
  background: var(--tz-surface-muted);
  border-radius: 8px;
}

.evaluation-comparison-tile span {
  color: var(--tz-ink-muted);
  font-size: 12px;
}

.evaluation-comparison-tile strong {
  font-size: 18px;
  font-variant-numeric: tabular-nums;
}

.evaluation-comparison-cases {
  margin: 0;
  color: var(--tz-ink-secondary);
  font-size: 12px;
  overflow-wrap: anywhere;
}

.tone-up {
  color: var(--tz-success);
}

.tone-down {
  color: var(--tz-danger);
}

@media (max-width: 720px) {
  .evaluation-comparison-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
