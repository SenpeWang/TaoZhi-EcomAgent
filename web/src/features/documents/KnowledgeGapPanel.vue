<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import type { ApiClient, Items } from '../../shared/apiTypes'
import { traceTime } from '../../shared/labels'
import type { KnowledgeGapItem } from './types'

const props = defineProps<{
  api: ApiClient
  canWrite: boolean
}>()

const emit = defineEmits<{
  'create-doc': [title: string]
}>()

const statusFilter = ref('')
const loading = ref(false)
const gaps = ref<KnowledgeGapItem[]>([])

const statusLabels: Record<string, string> = {
  open: '待处理',
  in_progress: '处理中',
  resolved: '已解决',
  ignored: '已忽略',
}

const statusTagTypes: Record<string, 'danger' | 'warning' | 'success' | 'info'> = {
  open: 'danger',
  in_progress: 'warning',
  resolved: 'success',
  ignored: 'info',
}

const gapTypeLabels: Record<string, string> = {
  insufficient_evidence: '依据不足拒答',
  source_excerpt: '仅出摘录未核验',
  partial_missing: '存在未核实缺口',
  user_unhelpful: '用户点踩',
}

/** 加载权限范围内的线上知识缺口聚簇列表。 */
async function loadGaps(): Promise<void> {
  loading.value = true
  try {
    const query = statusFilter.value ? '?status=' + encodeURIComponent(statusFilter.value) : ''
    const page = await props.api<Items<KnowledgeGapItem>>('/knowledge/gaps' + query)
    gaps.value = page.items
  } finally {
    loading.value = false
  }
}

/**
 * 更新指定缺口的问题运营状态。
 * @param gap - 目标知识缺口条目。
 * @param status - 新状态编码。
 */
async function updateStatus(
  gap: KnowledgeGapItem,
  status: KnowledgeGapItem['status'],
): Promise<void> {
  await props.api('/knowledge/gaps/' + encodeURIComponent(gap.fingerprint), 'PATCH', {
    status,
    linked_document_id: gap.linked_document_id,
    note: gap.note,
  })
  ElMessage.success('知识缺口状态已更新')
  await loadGaps()
}

/**
 * 导出并复制回归评测用例草案 JSON 到剪贴板。
 * @param gap - 目标知识缺口条目。
 */
async function copyEvalDraft(gap: KnowledgeGapItem): Promise<void> {
  const draft = await props.api<Record<string, unknown>>(
    '/knowledge/gaps/' + encodeURIComponent(gap.fingerprint) + '/eval-draft',
  )
  const text = JSON.stringify(draft, null, 2)
  if (navigator.clipboard?.writeText) {
    await navigator.clipboard.writeText(text)
    ElMessage.success('已复制回归评测用例草案 JSON')
    return
  }
  ElMessage.info('已生成用例草案：' + String(draft.case_id || gap.fingerprint))
}

watch(statusFilter, () => {
  void loadGaps()
})

onMounted(() => {
  void loadGaps()
})
</script>

<template>
  <div class="gap-panel">
    <div class="toolbar gap-toolbar">
      <el-radio-group v-model="statusFilter" size="small">
        <el-radio-button label="">全部</el-radio-button>
        <el-radio-button label="open">待处理</el-radio-button>
        <el-radio-button label="in_progress">处理中</el-radio-button>
        <el-radio-button label="resolved">已解决</el-radio-button>
        <el-radio-button label="ignored">已忽略</el-radio-button>
      </el-radio-group>
      <el-button size="small" plain :loading="loading" @click="loadGaps">刷新清单</el-button>
    </div>

    <el-table v-loading="loading" :data="gaps" empty-text="当前暂无待补充的知识缺口">
      <el-table-column label="高频未解决提问" min-width="260">
        <template #default="{ row }">
          <div class="doc-title-cell">
            <strong>{{ row.sample_question }}</strong>
            <small class="muted-line"
              >最近提问：{{ traceTime(row.last_asked_at)
              }}<template v-if="row.reasons?.length"> · {{ row.reasons.join('、') }}</template>
            </small>
          </div>
        </template>
      </el-table-column>

      <el-table-column label="缺口信号" min-width="190">
        <template #default="{ row }">
          <div class="gap-tags">
            <el-tag v-for="tag in row.gap_types" :key="tag" size="small" effect="plain">
              {{ gapTypeLabels[tag] || tag }}
            </el-tag>
          </div>
        </template>
      </el-table-column>

      <el-table-column label="频次 / 点踩" width="120">
        <template #default="{ row }">
          <span>{{ row.ask_count }} 次 / {{ row.unhelpful_count }} 踩</span>
        </template>
      </el-table-column>

      <el-table-column label="状态" width="100">
        <template #default="{ row }">
          <el-tag size="small" :type="statusTagTypes[row.status] || 'info'">
            {{ statusLabels[row.status] || row.status }}
          </el-tag>
        </template>
      </el-table-column>

      <el-table-column label="操作" width="290" align="right">
        <template #default="{ row }">
          <el-button
            v-if="canWrite"
            size="small"
            type="primary"
            plain
            @click="emit('create-doc', row.sample_question)"
          >
            按此建文档
          </el-button>
          <el-button
            v-if="row.status !== 'resolved'"
            size="small"
            plain
            @click="updateStatus(row, 'resolved')"
          >
            已解决
          </el-button>
          <el-button size="small" text @click="copyEvalDraft(row)">评测草案</el-button>
        </template>
      </el-table-column>
    </el-table>
  </div>
</template>

<style scoped>
.gap-toolbar {
  justify-content: space-between;
  margin-bottom: 14px;
}
.gap-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
</style>
