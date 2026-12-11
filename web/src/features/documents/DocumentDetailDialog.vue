<script setup lang="ts">
import { computed, ref, watch, watchEffect } from 'vue'
import type { ApiClient } from '../../shared/apiTypes'
import { DOCX_MIME } from '../../shared/documentFormat'
import { errorMessage } from '../../shared/http'
import { levelText, stateTag, stateText } from '../../shared/labels'
import MarkdownReport from '../../shared/MarkdownReport.vue'
import { useWorkspaceAction } from '../../shared/useWorkspaceAction'
import type { DocumentChunkIndex, DocumentRecord } from './types'

const props = defineProps<{
  open: boolean
  detail: DocumentRecord | null
  api: ApiClient
  canManagePermissions: boolean
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'edit'): void
  (e: 'policy'): void
  (e: 'grant'): void
  (e: 'versions'): void
  (e: 'delete'): void
}>()

const { action } = useWorkspaceAction()
const detailTab = ref<'original' | 'chunks'>('original')
const chunkIndex = ref<DocumentChunkIndex | null>(null)
const chunkError = ref('')
const markdownContent = ref('')
const markdownReady = ref(false)
const docxHost = ref<HTMLElement | null>(null)
const docxHtml = ref('')
const docxReady = ref(false)
let requestVersion = 0

watchEffect(() => {
  if (docxHost.value) {
    docxHost.value.innerHTML = docxHtml.value
  }
})

const originalUrl = computed(() =>
  props.detail ? '/api/documents/' + encodeURIComponent(props.detail.id) + '/original' : '',
)

/** 重置详情标签与缓存内容，并递增请求代次以作废在途加载。 */
function resetViewState(): void {
  requestVersion++
  detailTab.value = 'original'
  chunkIndex.value = null
  chunkError.value = ''
  markdownContent.value = ''
  markdownReady.value = false
  docxHtml.value = ''
  docxReady.value = false
}

/**
 * 把归一化向量的分量映射为红蓝热力色：正负区分方向，绝对值决定深浅。
 * @param value - 向量的单个分量，取值约在 -1 到 1 之间。
 * @returns 可直接用于 CSS 背景色的 rgba 字符串。
 */
function vectorColor(value: number): string {
  const magnitude = Math.min(1, Math.abs(value))
  const alpha = (0.12 + magnitude * 0.88).toFixed(2)
  return value >= 0 ? `rgba(64, 158, 255, ${alpha})` : `rgba(245, 108, 108, ${alpha})`
}

/** 读取当前文档版本的切片与词嵌入摘要，同一版本只请求一次。 */
async function loadChunks(): Promise<void> {
  const doc = props.detail
  if (!doc) return
  if (chunkIndex.value?.version === doc.current_version && !chunkError.value) return
  const request = requestVersion
  chunkError.value = ''
  await action(async () => {
    try {
      const index = await props.api<DocumentChunkIndex>(
        '/documents/' + encodeURIComponent(doc.id) + '/chunks',
      )
      if (request !== requestVersion || props.detail?.id !== doc.id) return
      if (index.version !== props.detail.current_version) return
      chunkIndex.value = index
    } catch (error) {
      chunkError.value = errorMessage(error, '切片读取失败，请稍后重试')
    }
  })
}

/** 读取并渲染 Markdown 原件；仅在存在归档原件时请求一次。 */
async function loadMarkdown(): Promise<void> {
  const doc = props.detail
  if (!doc || doc.mime_type !== 'text/markdown' || !doc.has_original) return
  if (markdownReady.value) return
  const request = requestVersion
  await action(async () => {
    try {
      const response = await fetch('/api/documents/' + encodeURIComponent(doc.id) + '/original', {
        credentials: 'same-origin',
      })
      if (!response.ok) return
      const text = await response.text()
      if (request !== requestVersion || props.detail?.id !== doc.id) return
      markdownContent.value = text
      markdownReady.value = true
    } catch {
      markdownReady.value = false
    }
  })
}

/** 读取并渲染 DOCX 原件；仅在查看带原件的 DOCX 时请求一次。 */
async function loadDocx(): Promise<void> {
  const doc = props.detail
  if (!doc || doc.mime_type !== DOCX_MIME) return
  if (!doc.has_original || docxReady.value) return
  const request = requestVersion
  await action(async () => {
    try {
      const response = await fetch('/api/documents/' + encodeURIComponent(doc.id) + '/docx', {
        credentials: 'same-origin',
      })
      if (!response.ok) return
      const html = await response.text()
      if (request !== requestVersion || props.detail?.id !== doc.id) return
      docxHtml.value = html
      docxReady.value = true
    } catch {
      docxReady.value = false
    }
  })
}

watch(
  () => [props.open, props.detail?.id] as const,
  ([open]) => {
    if (!open) {
      resetViewState()
      return
    }
    resetViewState()
    if (props.detail?.id) {
      void loadMarkdown()
      void loadDocx()
    }
  },
)

watch(
  () => props.detail?.current_version,
  (nextVersion, prevVersion) => {
    if (!props.open || !props.detail || nextVersion === prevVersion) return
    requestVersion++
    chunkIndex.value = null
    chunkError.value = ''
    markdownReady.value = false
    docxReady.value = false
    if (detailTab.value === 'chunks') void loadChunks()
    else {
      void loadMarkdown()
      void loadDocx()
    }
  },
)

watch(detailTab, (tab) => {
  if (!props.open || !props.detail) return
  if (tab === 'chunks') void loadChunks()
  else {
    void loadMarkdown()
    void loadDocx()
  }
})

/**
 * 处理对话框可见性变化，仅在关闭时通知父组件重置详情状态。
 * @param visible - 对话框最新开关状态。
 */
function handleVisibleChange(visible: boolean): void {
  if (!visible) emit('close')
}
</script>

<template>
  <el-dialog
    :key="detail?.id"
    :model-value="open"
    :title="detail?.title || '文档详情'"
    width="760px"
    @update:model-value="handleVisibleChange"
  >
    <template v-if="detail">
      <div class="detail-meta">
        <span class="org-chip">
          {{ detail.scope === 'company' ? '全企业' : detail.node_name || detail.node_id }}
        </span>
        <span class="level-pill" :class="`level-${detail.level}`">
          {{ levelText(detail.level) }}
        </span>
        <el-tag size="small" :type="stateTag(detail.state)">{{ stateText(detail.state) }}</el-tag>
        <span>版本 V{{ detail.current_version }}</span>
        <span>权限版本 #{{ detail.acl_version }}</span>
      </div>
      <el-alert v-if="detail.error" type="error" :title="detail.error" :closable="false" />
      <el-tabs v-model="detailTab" class="document-tabs">
        <el-tab-pane label="原始文档" name="original">
          <template v-if="detail.mime_type === 'application/pdf' && detail.has_original">
            <iframe class="document-pdf" :src="originalUrl" title="PDF 原件" />
            <p class="chunk-note">
              正在展示归档 PDF 原件；若浏览器不支持内嵌，可
              <el-link :href="originalUrl" target="_blank" type="primary">在新窗口打开</el-link>。
            </p>
          </template>
          <template v-else-if="detail.mime_type === 'text/markdown' && detail.has_original">
            <div v-if="markdownReady" class="document-render">
              <MarkdownReport
                :content="markdownContent"
                id-prefix="document-md"
                :show-outline="false"
                compact
              />
            </div>
            <p v-else class="chunk-note">正在读取 Markdown 原件…</p>
          </template>
          <template v-else-if="detail.has_original && detail.mime_type === DOCX_MIME">
            <article v-if="docxReady" ref="docxHost" class="document-render" />
            <p v-else class="chunk-note">正在读取 Word 原件…</p>
          </template>
          <el-empty v-else description="该资料没有归档原始文件，无法按原始格式展示" />
        </el-tab-pane>
        <el-tab-pane label="切片与词嵌入" name="chunks">
          <div v-if="chunkError" class="chunk-summary">
            <el-alert type="error" :title="chunkError" :closable="false" />
            <el-button size="small" @click="loadChunks">重新读取</el-button>
          </div>
          <div v-else-if="!chunkIndex" class="chunk-summary">正在读取切片与词嵌入…</div>
          <template v-else>
            <div class="chunk-summary">
              <el-tag size="small">V{{ chunkIndex.version }}</el-tag>
              <span>共 {{ chunkIndex.total }} 个切片</span>
              <span>已入库向量 {{ chunkIndex.embedded }}/{{ chunkIndex.total }}</span>
              <span v-if="chunkIndex.dim">实际向量维度 {{ chunkIndex.dim }}</span>
            </div>
            <p class="chunk-note">
              切片正文来自当前版本入库记录；向量状态按数据库实际存储判断，不展示推测字段。
            </p>
            <el-empty
              v-if="!chunkIndex.items.length"
              description="当前版本尚未生成切片：解析与向量编码在发布审核前完成"
            />
            <div v-else class="chunk-list">
              <article v-for="chunk in chunkIndex.items" :key="chunk.id" class="chunk-card">
                <header>
                  <strong>#{{ chunk.ordinal + 1 }}</strong>
                  <span>第 {{ chunk.page }} 页</span>
                  <span>{{ chunk.chars }} 字</span>
                  <el-tag size="small" :type="chunk.embedded ? 'success' : 'info'">
                    {{ chunk.embedded ? '已入库向量' : '未入库向量' }}
                  </el-tag>
                  <span v-if="chunk.embedded">实际维度 {{ chunk.dim }}</span>
                </header>
                <pre class="chunk-text">{{ chunk.text }}</pre>
                <div v-if="chunk.embedded" class="vector-strip">
                  <span
                    v-for="(value, index) in chunk.preview"
                    :key="index"
                    class="vector-cell"
                    :style="{ background: vectorColor(value) }"
                    :title="`维度 ${index + 1}：${value}`"
                  />
                </div>
              </article>
            </div>
          </template>
        </el-tab-pane>
      </el-tabs>
      <div class="dialog-actions">
        <el-link
          v-if="detail.can_download"
          :href="'/api/documents/' + encodeURIComponent(detail.id) + '/download'"
          target="_blank"
          type="primary"
        >
          下载原文件
        </el-link>
        <el-button v-if="detail.can_write" @click="emit('edit')">编辑文档</el-button>
        <el-button v-if="canManagePermissions" @click="emit('policy')">权限与密级</el-button>
        <el-button v-if="canManagePermissions" @click="emit('grant')">人员授权</el-button>
        <el-button v-if="detail.body" @click="emit('versions')">历史版本</el-button>
        <el-button v-if="detail.can_write" type="danger" plain @click="emit('delete')">
          删除文档
        </el-button>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped>
.document-tabs {
  margin-top: 4px;
}

.chunk-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  margin-bottom: 8px;
  font-size: 13px;
  color: var(--el-text-color-regular);
}

.chunk-note {
  margin: 0 0 10px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.chunk-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-height: 52vh;
  overflow: auto;
}

.chunk-card {
  padding: 10px 12px;
  border: 1px solid var(--el-border-color-light);
  border-radius: 8px;
}

.chunk-card header {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  margin-bottom: 8px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.chunk-text {
  margin: 0;
  max-height: 9em;
  overflow: auto;
  font-size: 13px;
  line-height: 1.6;
  white-space: pre-wrap;
}

.vector-strip {
  display: flex;
  gap: 2px;
  margin-top: 8px;
}

.vector-cell {
  width: 8px;
  height: 14px;
  border-radius: 2px;
  background: var(--el-fill-color-light);
}

.document-render {
  max-height: 60vh;
  overflow: auto;
  font-size: 14px;
  line-height: 1.7;
}

.document-render :deep(h1) {
  margin: 0 0 12px;
  font-size: 20px;
}

.document-render :deep(h2) {
  margin: 18px 0 8px;
  font-size: 17px;
}

.document-render :deep(table) {
  width: 100%;
  margin: 12px 0;
  border-collapse: collapse;
}

.document-render :deep(th),
.document-render :deep(td) {
  padding: 6px 8px;
  text-align: left;
  border: 1px solid var(--el-border-color);
}

.document-render :deep(blockquote) {
  margin: 12px 0;
  padding: 8px 12px;
  color: var(--el-text-color-secondary);
  background: var(--el-fill-color-light);
  border-left: 3px solid var(--el-border-color);
}

.document-render :deep(pre) {
  padding: 10px 12px;
  overflow: auto;
  background: var(--el-fill-color-light);
  border-radius: 6px;
}

.document-render :deep(code) {
  font-family: var(--el-font-family-monospace, monospace);
}

.document-render :deep(.docx-meta) {
  padding: 4px 0;
  margin-bottom: 8px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
  border-bottom: 1px dashed var(--el-border-color);
}

.document-pdf {
  display: block;
  width: 100%;
  height: 62vh;
  background: var(--el-fill-color-light);
  border: 0;
}
</style>
