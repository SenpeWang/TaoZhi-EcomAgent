<script setup lang="ts">
import robotUrl from '../../assets/robot.svg'
import { shortId } from '../../shared/labels'
import MarkdownReport from '../../shared/MarkdownReport.vue'
import ResearchStageList from './ResearchStageList.vue'
import ResearchWorkingMemory from './ResearchWorkingMemory.vue'
import {
  acceptanceFindings,
  acceptanceReason,
  acceptanceText,
  checkLabel,
  checkOutcomeTag,
  checkOutcomeText,
  deliveryQuestion,
  deliveryStatusTag,
  deliveryStatusText,
  hasEvidence,
  inspectJobId,
  isLiveDraft,
  latestRun,
  missionStatusTag,
  missionStatusText,
  needsConfirmation,
  operationCount,
  reportText,
  runError,
  runPhaseTag,
  runPhaseText,
  type ResearchTurn,
} from './researchChatHelpers'

defineProps<{
  turn: ResearchTurn
  elapsedSeconds: number
  thinkingOpen: boolean
  stopBusy: boolean
  confirmBusy: boolean
  supplementOpen: boolean
  supplementDraft: string
}>()

const emit = defineEmits<{
  (e: 'inspect', jobId: string): void
  (e: 'stop'): void
  (e: 'reconnect'): void
  (e: 'confirm-delivery'): void
  (e: 'send-supplement'): void
  (e: 'open-operations'): void
  (e: 'toggle-thinking'): void
  (e: 'toggle-supplement'): void
  (e: 'update-supplement', value: string): void
  (e: 'copy', text: string): void
  (e: 'download', text: string, title: string): void
  (e: 'toggle-working-open', open: boolean): void
}>()
</script>

<template>
  <div class="message-turn-group">
    <div class="user-query-container">
      <div class="user-query-bubble">{{ turn.question }}</div>
    </div>

    <div v-if="turn.followups.length" class="followup-bubbles">
      <div v-for="(followup, index) in turn.followups" :key="index" class="followup-bubble">
        {{ followup }}
      </div>
      <div
        v-for="(pendingFollowup, index) in turn.optimistic"
        :key="'pending-' + index"
        class="followup-bubble followup-bubble--pending"
      >
        {{ pendingFollowup }}（发送中…）
      </div>
    </div>

    <div class="assistant-response-container">
      <img :src="robotUrl" alt="淘智机器人" class="assistant-avatar-img" />
      <div class="assistant-content-block">
        <div class="mission-card-head">
          <div class="mission-card-title">
            <span class="mission-title-text">{{ turn.title }}</span>
            <el-tag size="small" :type="missionStatusTag(turn.status)" effect="light">{{
              missionStatusText(turn.status)
            }}</el-tag>
            <el-tag
              v-if="turn.delivery"
              size="small"
              :type="deliveryStatusTag(turn.delivery.status)"
              effect="plain"
              >交付{{ deliveryStatusText(turn.delivery.status) }}</el-tag
            >
          </div>
          <div class="mission-card-actions">
            <el-button
              v-if="inspectJobId(turn)"
              link
              type="primary"
              @click="emit('inspect', inspectJobId(turn))"
              >查看执行轨迹</el-button
            >
            <el-button
              v-if="turn.status === 'active'"
              link
              type="danger"
              :loading="stopBusy"
              @click="emit('stop')"
              >停止调研</el-button
            >
          </div>
        </div>

        <div class="run-meta-row">
          <el-tag size="small" :type="runPhaseTag(turn.runPhase)" effect="plain">
            Run {{ runPhaseText(turn.runPhase) }}
          </el-tag>
          <span v-if="latestRun(turn)">执行 {{ shortId(latestRun(turn)?.id) }}</span>
          <span v-if="latestRun(turn)?.job_id">任务 {{ shortId(latestRun(turn)?.job_id) }}</span>
          <span v-if="turn.workerThreadId">Worker {{ shortId(turn.workerThreadId) }}</span>
          <span v-if="turn.status === 'active'">已用时 {{ elapsedSeconds }}s</span>
        </div>

        <ResearchWorkingMemory
          v-if="turn.workingMemory?.steps.length"
          :memory="turn.workingMemory"
          :collapsible="turn.status !== 'active'"
          :open="turn.workingOpen"
          @update:open="emit('toggle-working-open', $event)"
        />

        <el-progress
          v-if="turn.status === 'active' || turn.progress > 0"
          :percentage="turn.progress"
          :stroke-width="6"
          :status="turn.progress >= 100 ? 'success' : undefined"
        />

        <div v-if="turn.status === 'active'" class="active-thinking-block">
          <div v-if="turn.streamError" class="active-thinking-status">
            <span>调研事件连接已中断</span>
            <el-button link type="primary" @click="emit('reconnect')">重新连接</el-button>
          </div>
          <div v-else class="active-thinking-status">
            <span class="thinking-spinner" />
            <span class="thinking-label">{{ turn.stage || '正在调度调研任务…' }}</span>
          </div>
          <details v-if="turn.events.length" :open="!reportText(turn)">
            <summary>执行步骤（{{ turn.events.length }}）</summary>
            <ResearchStageList class="live-steps-stream" :events="turn.events" highlight-latest />
          </details>
        </div>

        <div v-else-if="turn.events.length" class="completed-thinking-accordion">
          <button
            class="accordion-header"
            type="button"
            :aria-expanded="thinkingOpen"
            @click="emit('toggle-thinking')"
          >
            <span class="accordion-arrow">{{ thinkingOpen ? '▾' : '▸' }}</span>
            <span class="accordion-title">任务阶段（{{ turn.events.length }} 条）</span>
          </button>
          <ResearchStageList v-show="thinkingOpen" class="accordion-body" :events="turn.events" />
        </div>

        <div v-if="needsConfirmation(turn)" class="delivery-confirm-card">
          <div class="delivery-confirm-title">调研报告待确认</div>
          <div class="delivery-confirm-text">{{ deliveryQuestion() }}</div>
          <div class="delivery-confirm-actions">
            <el-button
              type="primary"
              size="small"
              :loading="confirmBusy"
              @click="emit('confirm-delivery')"
              >确认交付</el-button
            >
            <el-button size="small" @click="emit('toggle-supplement')">继续补充</el-button>
          </div>
          <div v-if="supplementOpen" class="delivery-confirm-input">
            <el-input
              :model-value="supplementDraft"
              type="textarea"
              :rows="2"
              placeholder="补充调研要求，例如再核对 1688 源头工厂出厂报价"
              @update:model-value="emit('update-supplement', $event)"
            />
            <el-button
              type="warning"
              size="small"
              :disabled="!supplementDraft.trim()"
              :loading="confirmBusy"
              @click="emit('send-supplement')"
              >发送补充要求</el-button
            >
          </div>
        </div>

        <div v-if="reportText(turn)" class="response-markdown-body">
          <MarkdownReport
            :content="reportText(turn)"
            :show-outline="!isLiveDraft(turn)"
            :id-prefix="'rep-' + turn.id"
          />
        </div>
        <div v-else-if="turn.status === 'active'" class="report-placeholder">
          正在撰写调研报告，完成后将在此展示。
        </div>
        <div v-else class="report-placeholder">
          本次调研未产出报告{{ turn.status === 'stopped' ? '（任务已停止）' : '' }}。
        </div>

        <div v-if="turn.delivery?.report_text" class="response-actions-row">
          <button class="action-btn" @click="emit('copy', turn.delivery?.report_text || '')">
            复制全文
          </button>
          <button
            class="action-btn"
            @click="emit('download', turn.delivery?.report_text || '', turn.title)"
          >
            导出 .md 报告
          </button>
        </div>

        <div v-if="hasEvidence(turn)" class="mission-evidence-row">
          <el-collapse class="mission-collapse">
            <el-collapse-item name="checks" :title="'自检结果（' + turn.checks.length + '）'">
              <div class="check-list">
                <div v-for="check in turn.checks" :key="check.id" class="check-row">
                  <span class="check-name">{{ checkLabel(check.check_type) }}</span>
                  <el-tag size="small" :type="checkOutcomeTag(check.outcome)" effect="plain">{{
                    checkOutcomeText(check.outcome)
                  }}</el-tag>
                </div>
                <div v-if="!turn.checks.length" class="empty-hint">尚未产生自检回执</div>
              </div>
            </el-collapse-item>
            <el-collapse-item name="acceptance" title="独立验收">
              <div v-if="turn.acceptance" class="check-list">
                <div class="check-row">
                  <span class="check-name">验收结论</span>
                  <el-tag
                    size="small"
                    :type="checkOutcomeTag(turn.acceptance?.outcome)"
                    effect="plain"
                    >{{ acceptanceText(turn.acceptance?.outcome) }}</el-tag
                  >
                </div>
                <p v-if="acceptanceReason(turn)" class="acceptance-reason">
                  {{ acceptanceReason(turn) }}
                </p>
                <ul v-if="acceptanceFindings(turn).length" class="acceptance-findings">
                  <li v-for="(finding, index) in acceptanceFindings(turn)" :key="index">
                    {{ finding }}
                  </li>
                </ul>
              </div>
              <div v-else class="empty-hint">尚未执行独立验收</div>
            </el-collapse-item>
          </el-collapse>
          <el-button link type="primary" class="operations-link" @click="emit('open-operations')"
            >操作账本（{{ operationCount(turn) }}）</el-button
          >
        </div>

        <div v-if="runError(turn)" class="error-hint-row">{{ runError(turn) }}</div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.completed-thinking-accordion {
  margin: 10px 0 14px;
}
.accordion-header {
  background: transparent;
  border: 0;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  color: var(--tz-ink-subtle);
  cursor: pointer;
  user-select: none;
  padding: 3px 6px;
  border-radius: 4px;
  transition: background 0.15s;
}
.accordion-header:hover {
  background: #f1f5f9;
  color: #64748b;
}
.accordion-arrow {
  font-size: 11px;
}
.accordion-body {
  margin-top: 6px;
  padding: 12px 14px;
  background: #f8fafc;
  border-radius: 6px;
  border: 1px solid #f1f5f9;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.delivery-confirm-card {
  margin: 12px 0;
  padding: 14px 16px;
  border: 1px solid #fcd34d;
  border-radius: 10px;
  background: #fffbeb;
}
.delivery-confirm-title {
  font-size: 13.5px;
  font-weight: 600;
  color: #92400e;
  margin-bottom: 6px;
}
.delivery-confirm-text {
  font-size: 12.5px;
  color: #78350f;
  line-height: 1.6;
  margin-bottom: 10px;
}
.delivery-confirm-actions {
  display: flex;
  gap: 8px;
}
.delivery-confirm-input {
  margin-top: 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.delivery-confirm-input .el-button {
  align-self: flex-end;
}

.report-placeholder {
  padding: 14px 16px;
  border: 1px dashed #e2e8f0;
  border-radius: 10px;
  color: #94a3b8;
  font-size: 12.5px;
  background: #f8fafc;
}

.response-markdown-body {
  margin-top: 8px;
  padding: 16px 18px;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
}

.response-actions-row {
  margin-top: 10px;
  display: flex;
  gap: 8px;
}
.action-btn {
  background: transparent;
  border: none;
  color: #94a3b8;
  font-size: 11.5px;
  cursor: pointer;
  padding: 2px 6px;
  border-radius: 4px;
}
.action-btn:hover {
  background: #f1f5f9;
  color: #475569;
}

.mission-evidence-row {
  margin-top: 12px;
}
.mission-collapse {
  border-top: 1px solid #f1f5f9;
  border-bottom: 1px solid #f1f5f9;
}
.check-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.check-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  font-size: 12.5px;
}
.check-name {
  color: #475569;
}
.acceptance-reason {
  margin: 0;
  font-size: 12.5px;
  color: #475569;
  line-height: 1.6;
}
.acceptance-findings {
  margin: 4px 0 0;
  padding-left: 18px;
  font-size: 12.5px;
  color: #64748b;
  line-height: 1.6;
}
.empty-hint {
  font-size: 12.5px;
  color: #94a3b8;
}
.operations-link {
  margin-top: 6px;
}

.error-hint-row {
  margin-top: 8px;
  font-size: 13px;
  color: #ef4444;
}
</style>
