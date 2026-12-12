<script setup lang="ts">
import { reactive, ref, watch } from 'vue'
import { isAdmin, type Organization, type User } from '../administration/types'
import type { DocumentEditPayload, DocumentRecord } from './types'

const props = defineProps<{
  open: boolean
  editingDoc: DocumentRecord | null
  initialTitle?: string
  organizations: Organization[]
  rootOrganizationId: string
  user: User
  busy: boolean
}>()

const emit = defineEmits<{
  (e: 'update:open', value: boolean): void
  (e: 'save', payload: DocumentEditPayload): void
}>()

const form = reactive({
  id: '',
  title: '',
  body: '',
  scope: 'org',
  node_id: '',
  level: 2,
  version: 1,
  lifecycle_status: 'active',
  effective_from: '',
  expires_at: '',
  channel: '',
  category: '',
})
const selectedFile = ref<File | null>(null)

watch(
  () => props.open,
  (isOpen) => {
    selectedFile.value = null
    if (!isOpen) {
      form.id = form.title = form.body = ''
      form.channel = form.category = form.effective_from = form.expires_at = ''
      form.lifecycle_status = 'active'
      return
    }
    if (props.editingDoc) {
      Object.assign(form, {
        id: props.editingDoc.id,
        title: props.editingDoc.title || '',
        body: props.editingDoc.body || '',
        scope: props.editingDoc.scope,
        node_id: props.editingDoc.node_id,
        level: props.editingDoc.level,
        version: props.editingDoc.current_version,
        lifecycle_status: props.editingDoc.lifecycle_status || 'active',
        effective_from: props.editingDoc.effective_from || '',
        expires_at: props.editingDoc.expires_at || '',
        channel: props.editingDoc.channel || '',
        category: props.editingDoc.category || '',
      })
      return
    }
    const companyDefault = isAdmin(props.user) && !props.user.is_boss
    Object.assign(form, {
      id: '',
      title: props.initialTitle || '',
      body: '',
      scope: companyDefault ? 'company' : 'org',
      node_id: companyDefault
        ? props.rootOrganizationId
        : props.user.memberships[0]?.node_id || props.rootOrganizationId,
      level: companyDefault ? 1 : 2,
      version: 1,
      lifecycle_status: 'active',
      effective_from: '',
      expires_at: '',
      channel: '',
      category: '',
    })
  },
)

/**
 * 读取选择的文件对象。
 * @param event - 文件选择器事件。
 */
function picked(event: Event): void {
  selectedFile.value = (event.target as HTMLInputElement).files?.[0] || null
}

/** 打包当前表单与文件对象并通知父组件提交保存。 */
function submitForm(): void {
  emit('save', {
    id: form.id,
    title: form.title,
    body: form.body,
    scope: form.scope,
    node_id: form.node_id,
    level: form.level,
    version: form.version,
    file: selectedFile.value,
    lifecycle_status: form.lifecycle_status,
    effective_from: form.effective_from,
    expires_at: form.expires_at,
    channel: form.channel,
    category: form.category,
  })
}
</script>

<template>
  <el-dialog
    :model-value="open"
    destroy-on-close
    :title="form.id ? '编辑文档' : '上传 / 新建文档'"
    width="680px"
    @update:model-value="emit('update:open', $event)"
  >
    <div class="dialog-lead">
      新增或修改文档后将进入审核流程，审核通过后可供相应权限成员检索查阅。
    </div>
    <el-form label-position="top">
      <el-form-item label="文档标题">
        <el-input v-model="form.title" placeholder="请输入文档标题" />
      </el-form-item>
      <div v-if="!form.id" class="form-columns">
        <el-form-item label="可见范围">
          <el-select v-model="form.scope">
            <el-option
              v-if="user.is_boss || user.capabilities.system"
              label="全企业"
              value="company"
            />
            <el-option label="指定部门" value="org" />
          </el-select>
        </el-form-item>
        <el-form-item v-if="form.scope === 'org'" label="所属部门">
          <el-select v-model="form.node_id">
            <el-option
              v-for="organization in organizations"
              :key="organization.id"
              :label="organization.name"
              :value="organization.id"
            />
          </el-select>
        </el-form-item>
      </div>
      <div v-if="!form.id" class="form-columns">
        <el-form-item label="文档密级">
          <el-select v-model="form.level">
            <el-option label="公开 (L1)" :value="1" />
            <el-option label="内部 (L2)" :value="2" />
            <el-option label="机密 (L3)" :value="3" />
          </el-select>
        </el-form-item>
        <el-form-item label="上传本地文件（支持 PDF / Word / Markdown 原件）">
          <input type="file" accept=".pdf,.docx,.md,.markdown" @change="picked" />
        </el-form-item>
      </div>
      <div v-if="!form.id" class="form-columns">
        <el-form-item label="文档分类（可选）">
          <el-input v-model="form.category" placeholder="如：售后政策 / 商品规格 / 制度流程" />
        </el-form-item>
        <el-form-item label="适用渠道（可选）">
          <el-input v-model="form.channel" placeholder="如：线上直营 / 线下门店 / 经销分销" />
        </el-form-item>
      </div>
      <div v-if="!form.id" class="form-columns">
        <el-form-item label="生效日期（可选）">
          <el-input v-model="form.effective_from" type="date" />
        </el-form-item>
        <el-form-item label="失效日期（可选）">
          <el-input v-model="form.expires_at" type="date" />
        </el-form-item>
      </div>
      <el-form-item v-if="!selectedFile" label="文档正文">
        <el-input
          v-model="form.body"
          type="textarea"
          :rows="8"
          placeholder="请输入文档正文，或选择本地文件上传"
        />
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="emit('update:open', false)">取消</el-button>
      <el-button type="primary" :loading="busy" @click="submitForm">保存提交</el-button>
    </template>
  </el-dialog>
</template>
