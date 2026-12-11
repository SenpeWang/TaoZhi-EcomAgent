<template>
  <section class="panel evaluation-dataset-page">
    <div class="section-heading evaluation-section-head">
      <div>
        <h3>测评数据集</h3>
        <p class="evaluation-meta">
          查看 {{ kindMeta.title }} 的数据集版本、用例构成，以及哪些批次使用过它。
        </p>
      </div>
      <div class="evaluation-head-actions">
        <el-switch v-model="showHistory" active-text="显示历史版本" />
        <el-button :loading="datasetsBusy" @click="loadDatasets">刷新</el-button>
      </div>
    </div>

    <el-alert
      v-if="datasetsError"
      type="error"
      show-icon
      :title="datasetsError"
      :closable="false"
    />

    <div v-else class="evaluation-dataset-layout">
      <aside class="evaluation-dataset-sidebar" aria-label="数据集版本列表">
        <el-skeleton v-if="datasetsBusy && !groups.length" :rows="4" animated />
        <div v-else-if="!visibleGroups.length" class="evaluation-empty-card">
          <strong>当前体系还没有可展示的数据集版本</strong>
          <p class="evaluation-meta">先在「测评启动」发起一次真实评测，再回来查看数据构成。</p>
        </div>
        <template v-else>
          <button
            v-for="group in visibleGroups"
            :key="group.version"
            type="button"
            class="evaluation-dataset-card"
            :class="{ 'evaluation-dataset-card-active': group.version === selectedVersion }"
            @click="selectVersion(group.version)"
          >
            <span class="evaluation-dataset-card-title">
              {{ group.version }}
              <el-tag
                :type="group.version === latestVersion ? 'success' : 'info'"
                size="small"
                effect="plain"
                >{{ versionStatusLabel(group.version, latestVersion) }}</el-tag
              >
            </span>
            <span class="evaluation-dataset-card-tags">
              <el-tag
                v-for="suite in group.suites"
                :key="suite.dataset_id"
                size="small"
                effect="plain"
              >
                {{ suiteLabel(suite) }}
              </el-tag>
              <el-tag v-if="group.status === 'archived'" type="info" size="small">归档</el-tag>
            </span>
            <span class="evaluation-dataset-card-meta">
              {{ group.caseCount }} 例 · {{ group.batchCount }} 个批次
            </span>
            <span class="evaluation-dataset-card-meta">
              最近使用 {{ group.lastRunAt ? traceTime(group.lastRunAt) : '尚未使用' }}
            </span>
          </button>
        </template>
      </aside>

      <main v-if="selectedGroup" class="evaluation-dataset-detail">
        <div class="evaluation-dataset-detail-head">
          <div>
            <h4>
              {{ selectedGroup.version }}
              <el-tag
                :type="selectedGroup.version === latestVersion ? 'success' : 'info'"
                size="small"
                effect="plain"
                >{{ versionStatusLabel(selectedGroup.version, latestVersion) }}</el-tag
              >
            </h4>
            <p class="evaluation-meta">
              {{ kindMeta.title }} · {{ selectedGroup.suites.length }} 个套件 · 共
              {{ selectedGroup.caseCount }} 例
            </p>
          </div>
          <el-button
            v-if="selectedGroup.version === latestVersion"
            type="primary"
            @click="emit('launch', selectedGroup.version)"
            >用此版本发起评测</el-button
          >
        </div>

        <div class="evaluation-dataset-summary">
          <div class="evaluation-dataset-stat">
            <span>用例总数</span>
            <strong>{{ selectedGroup.caseCount }}</strong>
          </div>
          <div class="evaluation-dataset-stat">
            <span>套件</span>
            <strong>{{ selectedGroup.suites.length }}</strong>
          </div>
          <div class="evaluation-dataset-stat">
            <span>历史批次</span>
            <strong>{{ selectedGroup.batchCount }}</strong>
          </div>
          <div class="evaluation-dataset-stat">
            <span>最近使用</span>
            <strong class="evaluation-dataset-stat-time">{{
              selectedGroup.lastRunAt ? traceTime(selectedGroup.lastRunAt) : '尚未使用'
            }}</strong>
          </div>
        </div>

        <el-tabs v-model="detailTab" class="evaluation-dataset-tabs">
          <el-tab-pane label="构成概览" name="composition">
            <div class="evaluation-dataset-suite-bar">
              <el-radio-group v-model="selectedDatasetId" size="small">
                <el-radio-button
                  v-for="suite in selectedGroup.suites"
                  :key="suite.dataset_id"
                  :value="suite.dataset_id"
                >
                  {{ suiteLabel(suite) }}（{{ suite.case_count }}）
                </el-radio-button>
              </el-radio-group>
              <el-tag
                v-if="selectedDataset"
                :type="datasetStatusTag(selectedDataset.status)"
                size="small"
              >
                {{ datasetStatusText(selectedDataset.status) }}
              </el-tag>
              <el-button
                v-if="canWriteEval && selectedDataset && selectedDataset.status !== 'archived'"
                size="small"
                @click="rawPanelRef?.openStatusDialog()"
              >
                变更状态
              </el-button>
            </div>

            <el-alert v-if="rawError" type="error" show-icon :title="rawError" :closable="false" />
            <el-skeleton v-else-if="rawBusy && !raw" :rows="4" animated />

            <template v-else-if="raw">
              <EvaluationDistributionGrid :sections="mainSections" />

              <el-collapse class="evaluation-dataset-advanced">
                <el-collapse-item title="查看子类与业务主题分布" name="more">
                  <EvaluationDistributionGrid :sections="advancedSections" />
                </el-collapse-item>
              </el-collapse>
            </template>
            <div v-else class="evaluation-empty-card">
              <strong>该套件没有登记原始用例内容</strong>
              <p class="evaluation-meta">可以查看登记文件，或换一个套件。</p>
            </div>

            <EvaluationDatasetRawPanel
              ref="rawPanelRef"
              :api="api"
              :kind="kind"
              :dataset="selectedDataset"
              :raw="raw"
              @status-updated="loadDatasets"
            />
          </el-tab-pane>

          <el-tab-pane label="批次使用" name="usage">
            <EvaluationDatasetUsageTab
              :api="api"
              :kind="kind"
              :group="selectedGroup"
              @open-run="emit('open-run', $event)"
            />
          </el-tab-pane>

          <el-tab-pane label="版本对比" name="diff">
            <EvaluationDatasetDiffTab
              :api="api"
              :eval-kind="kind"
              :datasets="kindDatasets"
              :current-dataset-id="selectedDatasetId"
            />
          </el-tab-pane>
        </el-tabs>
      </main>

      <main v-else class="evaluation-empty-card evaluation-dataset-detail">
        <strong>选择一个数据集版本</strong>
        <p class="evaluation-meta">左侧可以查看当前版本或历史版本。</p>
      </main>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import type { ApiClient } from '../../shared/apiTypes'
import { errorMessage } from '../../shared/http'
import { traceTime } from '../../shared/labels'
import {
  countBy,
  datasetStatusTag,
  datasetStatusText,
  groupDatasets,
  suiteLabel,
  type DatasetSuiteGroup,
} from './evaluationDatasetHelpers'
import {
  capabilityLabel,
  categoryLabel,
  trackLabel,
  versionStatusLabel,
} from './evaluationDatasetLabels'
import { evaluationKindMeta } from './evaluationKindMeta'
import type { EvaluationKind } from './evaluationTypes'
import { useEvaluationCatalog } from './useEvaluationCatalog'
import EvaluationDatasetDiffTab from './EvaluationDatasetDiffTab.vue'
import EvaluationDatasetRawPanel from './EvaluationDatasetRawPanel.vue'
import EvaluationDatasetUsageTab from './EvaluationDatasetUsageTab.vue'
import EvaluationDistributionGrid from './EvaluationDistributionGrid.vue'
import './evaluations.css'

const props = defineProps<{
  api: ApiClient
  kind: EvaluationKind
  canWriteEval?: boolean
}>()

const emit = defineEmits<{
  (e: 'open-run', runId: string): void
  (e: 'launch', version: string): void
}>()

const evalKindRef = computed(() => props.kind)
const {
  kindDatasets,
  datasetsBusy,
  datasetsError,
  loadDatasets: loadCatalogDatasets,
} = useEvaluationCatalog(props.api, evalKindRef)

const kindMeta = computed(() => evaluationKindMeta[props.kind])
const showHistory = ref(false)
const selectedVersion = ref('')
const selectedDatasetId = ref('')
const detailTab = ref<'composition' | 'usage' | 'diff'>('composition')
const raw = ref<{ cases: Record<string, unknown>[]; files: Record<string, string> } | null>(null)
const rawBusy = ref(false)
const rawError = ref('')
const rawPanelRef = ref<InstanceType<typeof EvaluationDatasetRawPanel> | null>(null)
let rawRequest = 0

const groups = computed<DatasetSuiteGroup[]>(() => groupDatasets(kindDatasets.value))
const latestVersion = computed(() => groups.value[0]?.version ?? '')
const visibleGroups = computed(() => (showHistory.value ? groups.value : groups.value.slice(0, 1)))
const selectedGroup = computed(
  () => groups.value.find((group) => group.version === selectedVersion.value) ?? null,
)
const selectedDataset = computed(
  () =>
    selectedGroup.value?.suites.find((suite) => suite.dataset_id === selectedDatasetId.value) ??
    null,
)

const composition = computed(() => ({
  capability: countBy(raw.value?.cases ?? [], 'capability', (value) =>
    capabilityLabel(props.kind, value),
  ),
  track: countBy(raw.value?.cases ?? [], 'track', trackLabel),
  category: countBy(raw.value?.cases ?? [], 'category', categoryLabel),
  topic: countBy(raw.value?.cases ?? [], 'topic', categoryLabel),
}))

const mainSections = computed(() => [
  { key: 'capability', label: '能力大类分布', items: composition.value.capability },
  { key: 'track', label: '用例用途分布', items: composition.value.track },
])

const advancedSections = computed(() => [
  { key: 'category', label: '子类分布', items: composition.value.category },
  { key: 'topic', label: '业务主题分布', items: composition.value.topic },
])

/**
 * 读取当前体系的数据集版本列表并校正版本选择。
 */
async function loadDatasets(): Promise<void> {
  await loadCatalogDatasets()
  ensureSelection()
}

/**
 * 保持当前版本选择有效；首次进入时选中最新版本。
 */
function ensureSelection(): void {
  if (groups.value.some((group) => group.version === selectedVersion.value)) return
  selectedVersion.value = latestVersion.value
}

/**
 * 切换数据集版本并重置详情状态。
 * @param version - 目标版本号。
 */
function selectVersion(version: string): void {
  selectedVersion.value = version
}

watch(showHistory, (enabled) => {
  if (!enabled && selectedVersion.value !== latestVersion.value) {
    selectedVersion.value = latestVersion.value
  }
})

watch(
  () => props.kind,
  () => {
    selectedVersion.value = ''
    selectedDatasetId.value = ''
    raw.value = null
    void loadDatasets()
  },
)

watch(
  selectedGroup,
  (group) => {
    if (!group) {
      selectedDatasetId.value = ''
      raw.value = null
      return
    }
    if (!group.suites.some((suite) => suite.dataset_id === selectedDatasetId.value)) {
      selectedDatasetId.value = group.suites[0]?.dataset_id ?? ''
    }
  },
  { immediate: true },
)

watch(selectedDatasetId, () => {
  raw.value = null
  rawError.value = ''
  void loadRaw()
})

/**
 * 读取当前套件全部原始用例与文件清单。
 */
async function loadRaw(): Promise<void> {
  const dataset = selectedDataset.value
  if (!dataset) return
  const request = ++rawRequest
  rawBusy.value = true
  rawError.value = ''
  try {
    const payload = await props.api<{
      cases: Record<string, unknown>[]
      files: Record<string, string>
    }>('/evaluations/datasets/' + encodeURIComponent(dataset.dataset_id) + '/raw')
    if (request !== rawRequest) return
    raw.value = payload
  } catch (cause) {
    if (request === rawRequest) {
      rawError.value = errorMessage(cause, '读取原始数据集失败')
    }
  } finally {
    if (request === rawRequest) rawBusy.value = false
  }
}

onMounted(() => {
  void loadDatasets()
})
</script>

<style scoped>
.evaluation-dataset-layout {
  display: grid;
  grid-template-columns: minmax(230px, 280px) minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}

.evaluation-dataset-sidebar {
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 760px;
  overflow: auto;
}

.evaluation-dataset-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 12px;
  color: var(--tz-ink);
  text-align: left;
  background: var(--tz-surface);
  border: 1px solid var(--tz-border);
  border-radius: 10px;
  cursor: pointer;
}

.evaluation-dataset-card:hover {
  border-color: var(--tz-primary);
}

.evaluation-dataset-card-active {
  background: var(--tz-primary-soft, rgba(64, 128, 255, 0.08));
  border-color: var(--tz-primary);
}

.evaluation-dataset-card-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  font-size: 14px;
  font-weight: 600;
}

.evaluation-dataset-card-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.evaluation-dataset-card-meta {
  color: var(--tz-ink-muted);
  font-size: 12px;
}

.evaluation-dataset-detail {
  min-width: 0;
}

.evaluation-dataset-detail-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.evaluation-dataset-detail-head h4 {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0 0 4px;
}

.evaluation-dataset-suite-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px 16px;
  margin-bottom: 12px;
}

.evaluation-dataset-summary {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(110px, 1fr));
  gap: 8px;
  margin: 14px 0;
}

.evaluation-dataset-stat {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 10px 12px;
  background: var(--tz-surface-muted, var(--tz-surface));
  border: 1px solid var(--tz-border);
  border-radius: 10px;
}

.evaluation-dataset-stat span {
  color: var(--tz-ink-muted);
  font-size: 12px;
}

.evaluation-dataset-stat strong {
  font-size: 20px;
}

.evaluation-dataset-stat-time {
  font-size: 13px !important;
  font-weight: 500;
}

.evaluation-dataset-advanced {
  margin-bottom: 12px;
}

@media (max-width: 900px) {
  .evaluation-dataset-layout {
    grid-template-columns: minmax(0, 1fr);
  }

  .evaluation-dataset-sidebar {
    max-height: none;
  }
}
</style>
