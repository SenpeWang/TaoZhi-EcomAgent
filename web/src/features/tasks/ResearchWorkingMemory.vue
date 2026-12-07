<script setup lang="ts">
import { computed } from 'vue'
import type { ResearchTaskStep, ResearchWorkingMemory } from './types'

const props = defineProps<{
  memory: ResearchWorkingMemory | null
  open: boolean
  collapsible: boolean
}>()

const emit = defineEmits<{ (event: 'update:open', value: boolean): void }>()

const steps = computed(() => props.memory?.steps ?? [])
const done = computed(() => steps.value.filter((step) => step.status === 'completed').length)
const summary = computed(() => `任务进度 ${done.value}/${steps.value.length}`)

const MARKERS: Record<ResearchTaskStep['status'], string> = {
  completed: '✓',
  in_progress: '→',
  pending: '○',
}

/** 切换步骤树展开状态；运行中不可折叠。 */
function toggle(): void {
  if (props.collapsible) emit('update:open', !props.open)
}
</script>

<template>
  <section v-if="memory && steps.length" class="working-memory">
    <header class="working-memory-head">
      <button
        class="working-memory-toggle"
        type="button"
        :disabled="!collapsible"
        :aria-expanded="open"
        @click="toggle"
      >
        <span v-if="collapsible" class="working-memory-arrow">{{ open ? '▾' : '▸' }}</span>
        <span class="working-memory-title">{{ summary }}</span>
      </button>
      <span class="working-memory-goal">{{ memory.goal }}</span>
    </header>
    <ol v-show="open || !collapsible" class="working-memory-steps">
      <li v-for="step in steps" :key="step.id" class="working-memory-step" :class="step.status">
        <span class="working-memory-mark">{{ MARKERS[step.status] }}</span>
        <div class="working-memory-body">
          <span class="working-memory-step-title">{{ step.id }}. {{ step.title }}</span>
          <p v-if="step.notes" class="working-memory-notes">{{ step.notes }}</p>
        </div>
      </li>
    </ol>
  </section>
</template>

<style scoped>
.working-memory {
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  padding: 10px 12px;
  background: #f8fafc;
}
.working-memory-head {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.working-memory-toggle {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  border: 0;
  background: transparent;
  padding: 0;
  cursor: pointer;
  color: #0f172a;
  font-weight: 700;
  font-size: 13px;
}
.working-memory-toggle:disabled {
  cursor: default;
}
.working-memory-arrow {
  color: #64748b;
  font-size: 12px;
}
.working-memory-goal {
  color: #64748b;
  font-size: 12px;
}
.working-memory-steps {
  list-style: none;
  margin: 8px 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.working-memory-step {
  display: flex;
  gap: 8px;
  align-items: flex-start;
}
.working-memory-mark {
  width: 16px;
  flex: none;
  text-align: center;
  font-weight: 700;
  font-size: 12px;
  line-height: 18px;
  color: #94a3b8;
}
.working-memory-step.completed .working-memory-mark {
  color: #16a34a;
}
.working-memory-step.in_progress .working-memory-mark {
  color: #2563eb;
}
.working-memory-body {
  min-width: 0;
}
.working-memory-step-title {
  font-size: 13px;
  color: #1e293b;
  line-height: 1.5;
}
.working-memory-step.in_progress .working-memory-step-title {
  color: #1d4ed8;
  font-weight: 600;
}
.working-memory-step.completed .working-memory-step-title {
  color: #334155;
}
.working-memory-notes {
  margin: 2px 0 0;
  font-size: 12px;
  color: #64748b;
  line-height: 1.5;
  white-space: pre-wrap;
  word-break: break-word;
}
</style>
