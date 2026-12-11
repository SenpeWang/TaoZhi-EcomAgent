<template>
  <div>
    <el-collapse v-if="raw" class="evaluation-dataset-advanced">
      <el-collapse-item title="原始文件与用例（审计/校验用）" name="raw">
        <div class="evaluation-dataset-actions">
          <el-button @click="downloadRaw">下载当前套件原始用例</el-button>
          <span class="evaluation-meta">
            内容摘要
            <code class="evaluation-code">{{ shortSha(dataset?.content_sha256) }}</code>
          </span>
        </div>

        <h5>文件清单（{{ datasetFiles.length }}）</h5>
        <el-table
          v-if="datasetFiles.length"
          :data="datasetFiles"
          size="small"
          row-key="path"
          max-height="220"
        >
          <el-table-column label="文件" min-width="220">
            <template #default="{ row }">
              <code>{{ row.path }}</code>
            </template>
          </el-table-column>
          <el-table-column label="摘要" width="150">
            <template #default="{ row }">
              <span :title="row.sha256">{{ shortSha(row.sha256) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="140">
            <template #default="{ row }">
              <el-button link type="primary" @click="viewFile(row.path)">查看</el-button>
              <el-button link type="primary" @click="downloadFile(row.path)">下载</el-button>
            </template>
          </el-table-column>
        </el-table>
        <p v-else class="evaluation-muted">该套件没有登记文件清单。</p>

        <h5>原始用例（{{ raw.cases.length }}）</h5>
        <el-table :data="currentPageCases" size="small" :row-key="caseRowKey" max-height="420">
          <el-table-column
            v-for="column in caseColumns"
            :key="column.key"
            :label="column.label"
            :min-width="column.width"
          >
            <template #default="{ row }">{{ caseText(kind, row, column) }}</template>
          </el-table-column>
          <el-table-column label="操作" width="80" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" @click="openRawCase(row)">JSON</el-button>
            </template>
          </el-table-column>
        </el-table>
        <nav class="evaluation-pager" aria-label="原始用例分页">
          <span>第 {{ casePage + 1 }} / {{ casePageCount }} 页</span>
          <el-button :disabled="casePage === 0" @click="casePage -= 1">上一页</el-button>
          <el-button :disabled="casePage >= casePageCount - 1" @click="casePage += 1"
            >下一页</el-button
          >
        </nav>
      </el-collapse-item>
    </el-collapse>

    <el-dialog
      v-model="rawCaseDialog"
      :title="rawCaseTitle ? `原始用例 JSON：${rawCaseTitle}` : '原始用例 JSON'"
      width="min(880px, 94vw)"
    >
      <p class="evaluation-meta">该用例为数据集中登记的完整原始字段，未裁剪、未改名。</p>
      <pre class="evaluation-json">{{ rawCaseJson }}</pre>
    </el-dialog>

    <el-dialog v-model="statusDialogOpen" title="更新数据集生命周期状态" width="460px">
      <el-form label-position="top">
        <el-form-item label="目标状态">
          <el-select v-model="statusForm.status" style="width: 100%">
            <el-option
              label="草稿（可修订，未锁定）"
              value="draft"
              :disabled="Boolean(dataset && dataset.batch_count > 0)"
            />
            <el-option label="已冻结（可用于评测与基线）" value="frozen" />
            <el-option label="已归档（只读，不可逆）" value="archived" />
          </el-select>
          <small v-if="dataset && dataset.batch_count > 0" class="evaluation-meta">
            该套件已有 {{ dataset.batch_count }} 个评测批次引用，不可退回草稿状态。
          </small>
        </el-form-item>
        <el-form-item label="变更说明（写入审计日志）">
          <el-input
            v-model="statusForm.note"
            maxlength="500"
            show-word-limit
            placeholder="说明冻结、退回或归档原因"
          />
        </el-form-item>
        <el-alert v-if="statusError" type="error" :title="statusError" :closable="false" />
      </el-form>
      <template #footer>
        <el-button @click="statusDialogOpen = false">取消</el-button>
        <el-button type="primary" :loading="statusBusy" @click="submitDatasetStatus">
          确认更新
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import type { ApiClient } from '../../shared/apiTypes'
import { downloadSameOriginFile, saveBlob } from '../../shared/browser'
import { errorMessage } from '../../shared/http'
import { isRecord } from '../../shared/response'
import {
  CASE_PAGE_SIZE,
  buildCaseColumns,
  caseRowKey,
  caseText,
  datasetFileUrl,
  datasetStatusText,
  type DatasetCaseColumn,
  type DatasetFileEntry,
} from './evaluationDatasetHelpers'
import { shortSha } from './evaluationHelpers'
import type { EvaluationDataset, EvaluationKind, UpdateDatasetStatusInput } from './evaluationTypes'

const props = defineProps<{
  api: ApiClient
  kind: EvaluationKind
  dataset: EvaluationDataset | null
  raw: { cases: Record<string, unknown>[]; files: Record<string, string> } | null
}>()

const emit = defineEmits<{
  (e: 'status-updated'): void
}>()

const casePage = ref(0)
const rawCaseDialog = ref(false)
const rawCaseTitle = ref('')
const rawCaseJson = ref('')
const statusDialogOpen = ref(false)
const statusBusy = ref(false)
const statusError = ref('')
const statusForm = reactive<UpdateDatasetStatusInput>({ status: 'frozen', note: '' })

const datasetFiles = computed<DatasetFileEntry[]>(() => {
  const files = props.dataset?.metadata?.files
  if (!isRecord(files)) return []
  return Object.entries(files)
    .filter((entry): entry is [string, string] => typeof entry[1] === 'string')
    .map(([path, sha256]) => ({ path, sha256 }))
})

const caseColumns = computed<DatasetCaseColumn[]>(() => buildCaseColumns(props.kind))

const currentPageCases = computed(() => {
  const cases = props.raw?.cases ?? []
  const start = casePage.value * CASE_PAGE_SIZE
  return cases.slice(start, start + CASE_PAGE_SIZE)
})

const casePageCount = computed(() =>
  Math.max(1, Math.ceil((props.raw?.cases.length ?? 0) / CASE_PAGE_SIZE)),
)

watch(
  () => props.raw,
  () => {
    casePage.value = 0
  },
)

/**
 * 打开用例完整 JSON 弹窗。
 * @param row - 原始用例。
 */
function openRawCase(row: Record<string, unknown> | undefined): void {
  if (!row) return
  rawCaseTitle.value = String(row.case_id ?? row.id ?? '')
  rawCaseJson.value = JSON.stringify(row, null, 2)
  rawCaseDialog.value = true
}

/**
 * 导出当前套件全部原始用例与文件摘要。
 */
function downloadRaw(): void {
  const dataset = props.dataset
  if (!dataset || !props.raw) return
  try {
    saveBlob(
      new Blob([JSON.stringify(props.raw, null, 2)], { type: 'application/json' }),
      dataset.dataset_id + '-raw.json',
    )
  } catch (cause) {
    ElMessage.error(errorMessage(cause, '导出原始用例失败'))
  }
}

/**
 * 在新窗口查看数据集原始文件。
 * @param path - 文件相对路径。
 */
function viewFile(path: string): void {
  const dataset = props.dataset
  if (!dataset) return
  window.open(datasetFileUrl(dataset.dataset_id, path), '_blank', 'noopener')
}

/**
 * 通过同源凭据下载数据集原始文件。
 * @param path - 文件相对路径。
 */
async function downloadFile(path: string): Promise<void> {
  const dataset = props.dataset
  if (!dataset) return
  await downloadSameOriginFile(
    datasetFileUrl(dataset.dataset_id, path),
    path.split('/').at(-1) || 'dataset-file',
    {},
    '读取数据集文件失败：文件未登记或内容摘要不一致',
  )
}

/**
 * 打开数据集状态变更弹窗并初始化默认表单。
 */
function openStatusDialog(): void {
  const dataset = props.dataset
  if (!dataset) return
  statusForm.status = dataset.status
  statusForm.note = ''
  statusError.value = ''
  statusDialogOpen.value = true
}

/**
 * 提交数据集生命周期状态变更请求并通知父组件刷新列表。
 */
async function submitDatasetStatus(): Promise<void> {
  const dataset = props.dataset
  if (!dataset) return
  statusBusy.value = true
  statusError.value = ''
  try {
    await props.api<EvaluationDataset>(
      '/evaluations/datasets/' + encodeURIComponent(dataset.dataset_id) + '/status',
      'PATCH',
      { status: statusForm.status, note: statusForm.note?.trim() ?? '' },
    )
    statusDialogOpen.value = false
    ElMessage.success(`数据集状态已更新为「${datasetStatusText(statusForm.status)}」`)
    emit('status-updated')
  } catch (cause) {
    statusError.value = errorMessage(cause, '更新数据集状态失败')
  } finally {
    statusBusy.value = false
  }
}

defineExpose({ openStatusDialog })
</script>

<style scoped>
.evaluation-dataset-advanced {
  margin-bottom: 12px;
}

.evaluation-dataset-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 16px;
  margin-bottom: 12px;
}
</style>
