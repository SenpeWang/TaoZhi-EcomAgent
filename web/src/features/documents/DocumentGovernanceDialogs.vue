<script setup lang="ts">
import { reactive, ref, watch } from 'vue'
import { traceTime, userDisplayLabel } from '../../shared/labels'
import type { ManagedUser, Organization } from '../administration/types'
import type {
  DocumentGrantPayload,
  DocumentPolicyPayload,
  DocumentRecord,
  DocumentVersion,
  Grant,
} from './types'

const props = defineProps<{
  policyOpen: boolean
  policySource: DocumentRecord | null
  grantOpen: boolean
  currentGrants: Grant[]
  historyOpen: boolean
  history: DocumentVersion[]
  accessOpen: boolean
  permissionIdOpen: boolean
  organizations: Organization[]
  users: ManagedUser[]
  busy: boolean
}>()

const emit = defineEmits<{
  (e: 'update:policyOpen', value: boolean): void
  (e: 'update:grantOpen', value: boolean): void
  (e: 'update:historyOpen', value: boolean): void
  (e: 'update:accessOpen', value: boolean): void
  (e: 'update:permissionIdOpen', value: boolean): void
  (e: 'save-policy', payload: DocumentPolicyPayload): void
  (e: 'save-grant', payload: DocumentGrantPayload): void
  (e: 'request-access', docId: string): void
  (e: 'manage-by-id', docId: string): void
}>()

const policyForm = reactive<DocumentPolicyPayload>({
  scope: 'org',
  node_id: '',
  level: 2,
  ai_allowed: false,
  download_allowed: false,
  lifecycle_status: 'active',
  effective_from: '',
  expires_at: '',
  channel: '',
  category: '',
})

const grantForm = reactive<DocumentGrantPayload>({
  user_id: '',
  effect: 'allow',
  can_download: false,
  expires_at: '',
  revoke: false,
})

const accessId = ref('')
const permissionId = ref('')

watch(
  () => props.policyOpen,
  (isOpen) => {
    if (!isOpen || !props.policySource) return
    Object.assign(policyForm, {
      scope: props.policySource.scope,
      node_id: props.policySource.node_id,
      level: props.policySource.level,
      ai_allowed: props.policySource.ai_allowed,
      download_allowed: props.policySource.download_allowed,
      lifecycle_status: props.policySource.lifecycle_status || 'active',
      effective_from: props.policySource.effective_from || '',
      expires_at: props.policySource.expires_at || '',
      channel: props.policySource.channel || '',
      category: props.policySource.category || '',
    })
  },
)

watch(
  () => props.grantOpen,
  (isOpen) => {
    if (!isOpen) return
    Object.assign(grantForm, {
      user_id: '',
      effect: 'allow',
      can_download: false,
      expires_at: '',
      revoke: false,
    })
  },
)

/** 提交文档权限与密级调整表单。 */
function submitPolicy(): void {
  emit('save-policy', { ...policyForm })
}

/** 提交单文档人员授权表单。 */
function submitGrant(): void {
  emit('save-grant', { ...grantForm })
}
</script>

<template>
  <el-dialog
    :model-value="policyOpen"
    title="修改文档权限与密级"
    width="540px"
    @update:model-value="emit('update:policyOpen', $event)"
  >
    <div class="dialog-lead">
      修改文档密级、可见部门范围或 AI 使用授权需提交企业负责人审批通过后生效。
    </div>
    <el-form label-position="top">
      <div class="form-columns">
        <el-form-item label="可见范围">
          <el-select v-model="policyForm.scope">
            <el-option label="全企业" value="company" />
            <el-option label="指定部门" value="org" />
          </el-select>
        </el-form-item>
        <el-form-item label="文档密级">
          <el-select v-model="policyForm.level">
            <el-option label="公开 (L1)" :value="1" />
            <el-option label="内部 (L2)" :value="2" />
            <el-option label="机密 (L3)" :value="3" />
          </el-select>
        </el-form-item>
      </div>
      <el-form-item v-if="policyForm.scope === 'org'" label="所属部门">
        <el-select v-model="policyForm.node_id">
          <el-option
            v-for="organization in organizations"
            :key="organization.id"
            :label="organization.name"
            :value="organization.id"
          />
        </el-select>
      </el-form-item>
      <div class="form-columns">
        <el-form-item label="文档分类">
          <el-input v-model="policyForm.category" placeholder="如：售后政策 / 商品规格" />
        </el-form-item>
        <el-form-item label="适用渠道">
          <el-input v-model="policyForm.channel" placeholder="如：线上直营 / 线下门店" />
        </el-form-item>
      </div>
      <div class="form-columns">
        <el-form-item label="时效状态">
          <el-select v-model="policyForm.lifecycle_status">
            <el-option label="现行有效" value="active" />
            <el-option label="已废止" value="superseded" />
            <el-option label="已过期" value="expired" />
          </el-select>
        </el-form-item>
        <el-form-item label="生效日期">
          <el-input v-model="policyForm.effective_from" type="date" />
        </el-form-item>
      </div>
      <el-form-item label="失效日期">
        <el-input v-model="policyForm.expires_at" type="date" />
      </el-form-item>
      <el-checkbox v-model="policyForm.ai_allowed">允许授权人员用于 AI 问答分析</el-checkbox>
      <el-checkbox v-model="policyForm.download_allowed">允许具备权限的成员下载原文件</el-checkbox>
    </el-form>
    <template #footer>
      <el-button @click="emit('update:policyOpen', false)">取消</el-button>
      <el-button type="primary" :loading="busy" @click="submitPolicy">提交审批</el-button>
    </template>
  </el-dialog>

  <el-dialog
    :model-value="grantOpen"
    title="文档人员授权管理"
    width="600px"
    @update:model-value="emit('update:grantOpen', $event)"
  >
    <div v-if="currentGrants.length" class="subagents-roster-box" style="margin-top: 0">
      <div class="roster-header">
        <strong>当前有效授权</strong>
      </div>
      <div v-for="g in currentGrants" :key="g.user_id" class="scope-card">
        <span>{{ g.display_name }}</span>
        <strong>
          {{ g.effect === 'deny' ? '禁止访问' : '允许阅读' }}
          {{ g.can_download ? ' · 可下载' : '' }}
          {{ g.expires_at ? ' · 有效期至 ' + g.expires_at : '' }}
        </strong>
      </div>
    </div>
    <el-form label-position="top">
      <el-form-item label="选择成员">
        <el-select v-model="grantForm.user_id" filterable placeholder="请选择企业成员">
          <el-option
            v-for="u in users"
            :key="u.id"
            :label="`${u.display_name} (${u.username})`"
            :value="u.id"
          />
        </el-select>
      </el-form-item>
      <div class="form-columns">
        <el-form-item label="授权类型">
          <el-select v-model="grantForm.effect">
            <el-option label="允许阅读" value="allow" />
            <el-option label="禁止访问" value="deny" />
          </el-select>
        </el-form-item>
        <el-form-item label="有效期至（可选）">
          <el-date-picker
            v-model="grantForm.expires_at"
            type="datetime"
            style="width: 100%"
            placeholder="留空表示长期有效"
          />
        </el-form-item>
      </div>
      <el-checkbox v-model="grantForm.can_download">允许下载原文件</el-checkbox>
      <el-checkbox v-model="grantForm.revoke">收回该成员的文档授权</el-checkbox>
    </el-form>
    <template #footer>
      <el-button @click="emit('update:grantOpen', false)">取消</el-button>
      <el-button type="primary" :loading="busy" @click="submitGrant">提交审批</el-button>
    </template>
  </el-dialog>

  <el-dialog
    :model-value="historyOpen"
    title="历史版本记录"
    width="660px"
    @update:model-value="emit('update:historyOpen', $event)"
  >
    <el-collapse>
      <el-collapse-item
        v-for="v in history"
        :key="v.version"
        :title="`V${v.version} · ${v.title}${v.created_by_name || v.created_by_username ? ' · ' + userDisplayLabel(v.created_by_name, v.created_by_username) : ''} (${traceTime(v.created_at)})`"
      >
        <pre class="quote-body">{{ v.body }}</pre>
      </el-collapse-item>
    </el-collapse>
  </el-dialog>

  <el-dialog
    :model-value="accessOpen"
    title="申请文档阅读权限"
    width="440px"
    @update:model-value="emit('update:accessOpen', $event)"
  >
    <div class="dialog-lead">
      输入管理员或同事提供的文档 ID 后可直接发起阅读授权申请，申请将流转至对应负责人审批。
    </div>
    <el-form label-position="top">
      <el-form-item label="文档 ID">
        <el-input v-model="accessId" placeholder="请输入文档 ID" />
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="emit('update:accessOpen', false)">取消</el-button>
      <el-button type="primary" :loading="busy" @click="emit('request-access', accessId)">
        提交申请
      </el-button>
    </template>
  </el-dialog>

  <el-dialog
    :model-value="permissionIdOpen"
    title="按文档 ID 管理权限"
    width="440px"
    @update:model-value="emit('update:permissionIdOpen', $event)"
  >
    <el-form label-position="top">
      <el-form-item label="文档 ID">
        <el-input v-model="permissionId" placeholder="请输入文档 ID" />
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="emit('update:permissionIdOpen', false)">取消</el-button>
      <el-button type="primary" :loading="busy" @click="emit('manage-by-id', permissionId)">
        查询配置
      </el-button>
    </template>
  </el-dialog>
</template>
