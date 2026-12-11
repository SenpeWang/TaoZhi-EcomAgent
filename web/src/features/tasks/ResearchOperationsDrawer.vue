<script setup lang="ts">
import { traceTime } from '../../shared/labels'
import type { ResearchTurn } from './researchChatHelpers'

defineProps<{
  open: boolean
  turn: ResearchTurn | null
}>()

const emit = defineEmits<{
  (e: 'update:open', value: boolean): void
}>()
</script>

<template>
  <el-drawer
    :model-value="open"
    title="调研操作账本"
    size="680px"
    @update:model-value="emit('update:open', $event)"
  >
    <template v-if="turn">
      <div class="drawer-meta">
        调研任务 {{ turn.title }} · 共 {{ turn.operations.length }} 条工具操作
      </div>
      <el-table :data="turn.operations" size="small" max-height="620">
        <el-table-column prop="tool_name" label="工具" min-width="140" />
        <el-table-column prop="outcome" label="结果" width="90" />
        <el-table-column prop="data_count" label="数据条数" width="90" />
        <el-table-column label="来源链接" min-width="200">
          <template #default="{ row }">
            <span v-if="!row.source_urls?.length">—</span>
            <a
              v-for="url in row.source_urls"
              :key="url"
              :href="url"
              target="_blank"
              rel="noopener noreferrer"
              class="operation-link"
              >{{ url }}</a
            >
          </template>
        </el-table-column>
        <el-table-column label="时间" width="170">
          <template #default="{ row }">{{ traceTime(row.created_at) }}</template>
        </el-table-column>
      </el-table>
    </template>
    <el-empty v-else description="暂无操作记录" />
  </el-drawer>
</template>
