<template>
  <section v-if="libraryVisible" class="panel">
    <div class="section-head">
      <div>
        <h3>知识文档</h3>
        <p class="section-sub">
          展示当前权限范围内的企业文档，支持按标题检索、查看密级及提交访问申请。
        </p>
      </div>
      <div class="toolbar">
        <el-input
          v-model="search"
          :maxlength="200"
          placeholder="搜索文档标题..."
          clearable
          class="doc-search-input"
        />
        <el-button v-if="user.capabilities.permissions" plain @click="permissionIdOpen = true">
          按编号查权限
        </el-button>
        <el-button plain @click="accessOpen = true">申请阅读权限</el-button>
        <el-button v-if="user.capabilities.write" type="primary" @click="newDoc">
          上传文档
        </el-button>
      </div>
    </div>

    <el-table :data="search ? searchResults : documents" empty-text="当前权限范围内暂无文档">
      <el-table-column prop="title" label="文档标题" min-width="240">
        <template #default="{ row }">
          <div class="doc-title-cell">
            <strong>{{ row.title }}</strong>
            <small class="muted-line">文档 ID：{{ row.id }}</small>
          </div>
        </template>
      </el-table-column>

      <el-table-column label="格式" width="100">
        <template #default="{ row }">
          <el-tag size="small" :type="documentFormat(row.mime_type).type">
            {{ documentFormat(row.mime_type).label }}
          </el-tag>
        </template>
      </el-table-column>

      <el-table-column label="可见范围" min-width="150">
        <template #default="{ row }">
          <span class="org-chip">
            {{ row.scope === 'company' ? '全企业' : row.node_name || row.node_id }}
          </span>
        </template>
      </el-table-column>

      <el-table-column label="密级" width="110">
        <template #default="{ row }">
          <span class="level-pill" :class="`level-${row.level}`">
            {{ levelText(row.level) }}
          </span>
        </template>
      </el-table-column>

      <el-table-column label="状态" width="110">
        <template #default="{ row }">
          <span class="status-pill" :class="statePillClass(row.state)">
            <span class="status-dot" />
            {{ stateText(row.state) }}
          </span>
        </template>
      </el-table-column>

      <el-table-column label="操作" width="110" align="right">
        <template #default="{ row }">
          <el-button size="small" type="primary" plain @click="openDocument(row.id)">
            查看
          </el-button>
        </template>
      </el-table-column>
    </el-table>
  </section>

  <DocumentDetailDialog
    :open="docOpen"
    :detail="detail"
    :api="api"
    :can-manage-permissions="Boolean(user.capabilities.permissions)"
    @close="closeDocument"
    @edit="editDoc"
    @policy="showPolicy"
    @grant="showGrant"
    @versions="showVersions"
    @delete="deleteDoc"
  />

  <DocumentEditDialog
    v-model:open="docEdit"
    :editing-doc="editingDoc"
    :organizations="organizations"
    :root-organization-id="rootOrganizationId"
    :user="user"
    :busy="busy"
    @save="saveDoc"
  />

  <DocumentGovernanceDialogs
    v-model:policy-open="policyOpen"
    v-model:grant-open="grantOpen"
    v-model:history-open="historyOpen"
    v-model:access-open="accessOpen"
    v-model:permission-id-open="permissionIdOpen"
    :policy-source="detail"
    :current-grants="currentGrants"
    :history="history"
    :organizations="organizations"
    :users="users"
    :busy="busy"
    @save-policy="savePolicy"
    @save-grant="saveGrant"
    @request-access="requestAccess"
    @manage-by-id="manageById"
  />
</template>

<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import type { ApiClient, Items } from '../../shared/apiTypes'
import { documentFormat } from '../../shared/documentFormat'
import { levelText, statePillClass, stateText } from '../../shared/labels'
import { useWorkspaceAction } from '../../shared/useWorkspaceAction'
import type { ManagedUser, Organization, User } from '../administration/types'
import DocumentDetailDialog from './DocumentDetailDialog.vue'
import DocumentEditDialog from './DocumentEditDialog.vue'
import DocumentGovernanceDialogs from './DocumentGovernanceDialogs.vue'
import type {
  DocumentEditPayload,
  DocumentGrantPayload,
  DocumentListItem,
  DocumentPolicyPayload,
  DocumentRecord,
  DocumentVersion,
  Grant,
} from './types'

const props = defineProps<{
  libraryVisible: boolean
  api: ApiClient
  refreshWorkspace: () => Promise<void>
  documents: DocumentListItem[]
  organizations: Organization[]
  rootOrganizationId: string
  users: ManagedUser[]
  user: User
}>()

const { busy, action } = useWorkspaceAction()
const search = ref('')
const searchResults = ref<DocumentListItem[]>([])
let selection = 0
const docOpen = ref(false)
const detail = ref<DocumentRecord | null>(null)
const editingDoc = ref<DocumentRecord | null>(null)
const docEdit = ref(false)
const policyOpen = ref(false)
const grantOpen = ref(false)
const currentGrants = ref<Grant[]>([])
const historyOpen = ref(false)
const history = ref<DocumentVersion[]>([])
const accessOpen = ref(false)
const permissionIdOpen = ref(false)

watch(
  () => [search.value, props.libraryVisible, props.documents] as const,
  async ([query, visible], _previous, onCleanup) => {
    searchResults.value = []
    if (!query || !visible) return
    let current = true
    onCleanup(() => {
      current = false
    })
    await action(async () => {
      const page = await props.api<Items<DocumentListItem>>(
        '/documents?q=' + encodeURIComponent(query),
      )
      if (current) searchResults.value = page.items
    })
  },
)

/** 关闭文档及其附属窗口，作废读取中的请求并清空正文和历史版本。 */
function closeDocument(): void {
  selection++
  docOpen.value = false
  docEdit.value = false
  policyOpen.value = false
  grantOpen.value = false
  historyOpen.value = false
  detail.value = null
  editingDoc.value = null
  history.value = []
  currentGrants.value = []
}

/** 复核正在阅读的文档，撤权时同时移除编辑草稿、授权和历史版本。 */
async function refreshDetail(): Promise<void> {
  const document = detail.value
  if (!docOpen.value || !document) return
  try {
    const snapshot = await props.api<DocumentRecord>(
      '/documents/' + encodeURIComponent(document.id),
    )
    if (detail.value !== document) return
    if (
      snapshot.acl_version !== document.acl_version ||
      (document.can_write && !snapshot.can_write)
    ) {
      closeDocument()
      docOpen.value = true
    }
    detail.value = snapshot
  } catch {
    if (detail.value === document) closeDocument()
  }
}

watch(docOpen, (open, _previous, onCleanup) => {
  if (!open) return
  const timer = setInterval(refreshDetail, 2500)
  onCleanup(() => clearInterval(timer))
})

onBeforeUnmount(closeDocument)

/**
 * 查看授权文档详情。
 * @param id - 文档 ID。
 */
async function openDocument(id: string): Promise<void> {
  closeDocument()
  const request = selection
  await action(async () => {
    const document = await props.api<DocumentRecord>('/documents/' + encodeURIComponent(id))
    if (selection !== request) return
    detail.value = document
    docOpen.value = true
  })
}

/** 初始化新建文档表单。 */
function newDoc(): void {
  closeDocument()
  editingDoc.value = null
  docEdit.value = true
}

/** 载入现有文档版本准备编辑。 */
function editDoc(): void {
  if (!detail.value) return
  editingDoc.value = detail.value
  docEdit.value = true
}

/**
 * 保存新建文档或更新版本。
 * @param payload - 上传或编辑表单载荷。
 */
async function saveDoc(payload: DocumentEditPayload): Promise<void> {
  const request = selection
  await action(async () => {
    const nodeId = payload.scope === 'company' ? props.rootOrganizationId : payload.node_id
    if (payload.id) {
      await props.api('/documents/' + encodeURIComponent(payload.id), 'PUT', {
        title: payload.title,
        body: payload.body,
        version: payload.version,
      })
    } else if (payload.file) {
      const form = new FormData()
      form.append('file', payload.file)
      form.append('title', payload.title)
      form.append('scope', payload.scope)
      form.append('node_id', nodeId)
      form.append('level', String(payload.level))
      await props.api('/documents/upload', 'POST', form)
    } else {
      await props.api('/documents', 'POST', {
        title: payload.title,
        body: payload.body,
        node_id: nodeId,
        scope: payload.scope,
        level: payload.level,
      })
    }
    if (request === selection) closeDocument()
    ElMessage.success('文档已保存，等待审核发布')
    await props.refreshWorkspace()
  })
}

/** 确认后删除当前文档。 */
async function deleteDoc(): Promise<void> {
  const document = detail.value
  if (!document?.can_write) return
  const request = selection
  await action(async () => {
    await ElMessageBox.confirm('删除后，引用该文档的历史答案将受限展示，确认删除？', '删除文档', {
      confirmButtonText: '删除',
      cancelButtonText: '取消',
      type: 'warning',
    })
    if (request !== selection) return
    await props.api('/documents/' + encodeURIComponent(document.id), 'DELETE')
    if (request === selection) closeDocument()
    ElMessage.success('文档已删除')
    await props.refreshWorkspace()
  })
}

/** 打开文档权限与密级设置弹窗。 */
function showPolicy(): void {
  if (!detail.value) return
  policyOpen.value = true
}

/**
 * 提交文档权限调整申请。
 * @param payload - 权限策略表单载荷。
 */
async function savePolicy(payload: DocumentPolicyPayload): Promise<void> {
  const document = detail.value
  if (!document) return
  const request = selection
  await action(async () => {
    await props.api('/documents/' + encodeURIComponent(document.id) + '/policy', 'POST', {
      ...payload,
      node_id: payload.scope === 'company' ? props.rootOrganizationId : payload.node_id,
    })
    if (request === selection) policyOpen.value = false
    ElMessage.success('权限变更已提交，等待企业负责人审批')
    await props.refreshWorkspace()
  })
}

/** 打开单文档人员授权窗口。 */
async function showGrant(): Promise<void> {
  const document = detail.value
  if (!document) return
  const request = selection
  await action(async () => {
    const page = await props.api<Items<Grant>>(
      '/documents/' + encodeURIComponent(document.id) + '/grants',
    )
    if (request !== selection) return
    currentGrants.value = page.items
    grantOpen.value = true
  })
}

/**
 * 提交单文档人员授权申请。
 * @param payload - 人员授权表单载荷。
 */
async function saveGrant(payload: DocumentGrantPayload): Promise<void> {
  const document = detail.value
  if (!document) return
  const request = selection
  await action(async () => {
    await props.api('/documents/' + encodeURIComponent(document.id) + '/grants', 'POST', {
      ...payload,
      expires_at: payload.expires_at ? new Date(payload.expires_at).toISOString() : null,
    })
    if (request === selection) grantOpen.value = false
    ElMessage.success('授权申请已提交审批')
    await props.refreshWorkspace()
  })
}

/** 加载获准查阅的历史版本列表。 */
async function showVersions(): Promise<void> {
  const document = detail.value
  if (!document) return
  const request = selection
  await action(async () => {
    const page = await props.api<Items<DocumentVersion>>(
      '/documents/' + encodeURIComponent(document.id) + '/versions',
    )
    if (request !== selection) return
    history.value = page.items
    historyOpen.value = true
  })
}

/**
 * 按文档 ID 提交阅读权限申请。
 * @param docId - 目标文档编号。
 */
async function requestAccess(docId: string): Promise<void> {
  await action(async () => {
    await props.api('/documents/' + encodeURIComponent(docId) + '/request-access', 'POST')
    accessOpen.value = false
    ElMessage.success('访问申请已提交')
    await props.refreshWorkspace()
  })
}

/**
 * 管理员按文档 ID 查询并配置权限策略。
 * @param docId - 目标文档编号。
 */
async function manageById(docId: string): Promise<void> {
  closeDocument()
  const request = selection
  await action(async () => {
    const document = await props.api<DocumentRecord>(
      '/documents/' + encodeURIComponent(docId) + '/permission-status',
    )
    if (request !== selection || !permissionIdOpen.value) return
    detail.value = document
    permissionIdOpen.value = false
    showPolicy()
  })
}

defineExpose({ openDocument })
</script>
