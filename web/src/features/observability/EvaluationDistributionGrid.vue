<template>
  <div class="evaluation-dataset-distributions">
    <section v-for="section in sections" :key="section.key" class="evaluation-dataset-distribution">
      <h5>{{ section.label }}</h5>
      <div v-if="section.items.length" class="evaluation-dataset-bars">
        <div v-for="item in section.items" :key="item.label" class="evaluation-dataset-bar-row">
          <span class="evaluation-dataset-bar-label" :title="item.label">{{ item.label }}</span>
          <span class="evaluation-dataset-bar-track">
            <span class="evaluation-dataset-bar-fill" :style="{ width: `${item.ratio * 100}%` }" />
          </span>
          <span class="evaluation-dataset-bar-count">{{ item.count }}</span>
        </div>
      </div>
      <p v-else class="evaluation-muted">该版本未登记此维度字段。</p>
    </section>
  </div>
</template>

<script setup lang="ts">
interface DistributionItem {
  label: string
  count: number
  ratio: number
}

interface DistributionSection {
  key: string
  label: string
  items: DistributionItem[]
}

defineProps<{ sections: DistributionSection[] }>()
</script>

<style scoped>
.evaluation-dataset-distributions {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 14px;
  margin-bottom: 16px;
}

.evaluation-dataset-distribution h5 {
  margin: 0 0 8px;
}

.evaluation-dataset-bars {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.evaluation-dataset-bar-row {
  display: grid;
  grid-template-columns: minmax(90px, 160px) minmax(80px, 1fr) 48px;
  align-items: center;
  gap: 8px;
}

.evaluation-dataset-bar-label {
  overflow: hidden;
  color: var(--tz-ink-secondary);
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.evaluation-dataset-bar-track {
  height: 8px;
  overflow: hidden;
  background: var(--tz-surface-muted, rgba(0, 0, 0, 0.06));
  border-radius: 999px;
}

.evaluation-dataset-bar-fill {
  display: block;
  height: 100%;
  background: var(--tz-primary);
  border-radius: 999px;
}

.evaluation-dataset-bar-count {
  color: var(--tz-ink-muted);
  font-size: 12px;
  text-align: right;
}
</style>
