<script setup lang="ts">
import robotUrl from '../../assets/robot.svg'
import type { ApiClient } from '../../shared/apiTypes'
import ResearchMissionCard from './ResearchMissionCard.vue'
import ResearchOperationsDrawer from './ResearchOperationsDrawer.vue'
import {
  copyText,
  downloadReport,
  missionStatusTag,
  missionStatusText,
} from './researchChatHelpers'
import { useResearchChat } from './useResearchChat'
import './researchChat.css'

const emit = defineEmits<{ (e: 'inspect', taskId: string): void }>()
const props = defineProps<{ api: ApiClient }>()

const {
  conversations,
  activeConvId,
  turns,
  notices,
  pendingTurn,
  loadingConversation,
  inputPrompt,
  thinkingCollapsed,
  stopBusy,
  confirmBusy,
  supplementOpen,
  supplementDraft,
  operationsDrawer,
  chatScrollRef,
  textareaRef,
  presetKeywords,
  submitting,
  anyActiveMission,
  headerTitle,
  hasPendingAsk,
  inputPlaceholder,
  operationsTurn,
  selectConversation,
  startNewConversation,
  handleSend,
  confirmDelivery,
  toggleSupplement,
  sendSupplement,
  stopMission,
  reconnectMissionStream,
  toggleThinking,
  elapsedSeconds,
  openOperations,
  handleKeydown,
  choosePreset,
} = useResearchChat(props.api)
</script>

<template>
  <div class="chat-container-layout">
    <aside class="chat-history-sidebar">
      <div class="sidebar-top">
        <button class="new-conversation-btn" @click="startNewConversation()">
          <span class="btn-icon">＋</span> 新建调研对话
        </button>
      </div>

      <div class="conversations-scroll-list">
        <div class="list-section-title">历史对话</div>
        <div
          v-for="conversation in conversations"
          :key="conversation.conversation_id"
          class="conversation-item-btn"
          :class="{ active: conversation.conversation_id === activeConvId }"
          @click="selectConversation(conversation.conversation_id)"
        >
          <div class="item-main-info">
            <span class="item-title">{{ conversation.title || '新对话' }}</span>
            <span class="item-turns">{{ conversation.missions }} 项调研</span>
          </div>
          <el-tag
            v-if="conversation.latest_status"
            size="small"
            :type="missionStatusTag(conversation.latest_status)"
            effect="plain"
          >
            {{ missionStatusText(conversation.latest_status) }}
          </el-tag>
        </div>
        <div v-if="conversations.length === 0" class="empty-list-hint">暂无历史对话</div>
      </div>
    </aside>

    <main class="chat-conversation-stage">
      <header class="conversation-header-bar">
        <div class="header-info">
          <span class="current-topic-name">{{ headerTitle }}</span>
          <span v-if="turns.length" class="turn-count-badge">共 {{ turns.length }} 项调研任务</span>
        </div>
        <el-tag v-if="anyActiveMission" type="warning" effect="light">调研进行中</el-tag>
      </header>

      <div ref="chatScrollRef" class="messages-scroll-area">
        <div class="messages-center-wrapper">
          <div
            v-if="
              turns.length === 0 && !pendingTurn && notices.length === 0 && !loadingConversation
            "
            class="chat-welcome-box"
          >
            <div class="welcome-robot-wrapper">
              <img :src="robotUrl" alt="淘智机器人" class="welcome-robot-large" />
            </div>
            <h2 class="welcome-title">选品调研</h2>
            <div class="welcome-subtitle">
              输入商品类目或选品问题，比较市场需求、供应商报价与竞品售价。
            </div>
            <div class="preset-suggestions">
              <button
                v-for="keyword in presetKeywords"
                :key="keyword"
                class="preset-suggestion-btn"
                :disabled="loadingConversation"
                @click="choosePreset(keyword)"
              >
                {{ keyword }}
              </button>
            </div>
          </div>

          <div v-if="loadingConversation" class="chat-welcome-box">
            <div class="welcome-subtitle">正在加载调研会话…</div>
          </div>

          <ResearchMissionCard
            v-for="turn in turns"
            :key="turn.id"
            :turn="turn"
            :elapsed-seconds="elapsedSeconds(turn)"
            :thinking-open="Boolean(thinkingCollapsed[turn.id])"
            :stop-busy="Boolean(stopBusy[turn.id])"
            :confirm-busy="Boolean(confirmBusy[turn.id])"
            :supplement-open="Boolean(supplementOpen[turn.id])"
            :supplement-draft="supplementDraft[turn.id] || ''"
            @inspect="emit('inspect', $event)"
            @stop="stopMission(turn)"
            @reconnect="reconnectMissionStream(turn)"
            @confirm-delivery="confirmDelivery(turn)"
            @send-supplement="sendSupplement(turn)"
            @open-operations="openOperations(turn)"
            @toggle-thinking="toggleThinking(turn.id)"
            @toggle-supplement="toggleSupplement(turn.id)"
            @update-supplement="supplementDraft[turn.id] = $event"
            @copy="copyText($event)"
            @download="downloadReport"
            @toggle-working-open="turn.workingOpen = $event"
          />

          <div v-for="notice in notices" :key="notice.id" class="message-turn-group">
            <div class="assistant-response-container">
              <img :src="robotUrl" alt="淘智机器人" class="assistant-avatar-img" />
              <div class="assistant-content-block">
                <div class="routing-notice">{{ notice.text }}</div>
              </div>
            </div>
          </div>

          <div v-if="pendingTurn" class="message-turn-group pending-group">
            <div class="user-query-container">
              <div class="user-query-bubble">{{ pendingTurn?.question }}</div>
            </div>
            <div class="assistant-response-container">
              <img :src="robotUrl" alt="淘智机器人" class="assistant-avatar-img" />
              <div class="assistant-content-block">
                <div v-if="pendingTurn?.status === 'routing'" class="active-thinking-block">
                  <div class="active-thinking-status">
                    <span class="thinking-spinner" />
                    <span class="thinking-label">正在调度调研团队…</span>
                  </div>
                </div>
                <div v-if="pendingTurn?.note" class="routing-notice">
                  {{ pendingTurn?.note }}
                  <div v-if="hasPendingAsk" class="routing-notice-hint">
                    请直接回复以明确调研范围或补充新的调研目标。
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>

      <footer class="conversation-input-footer">
        <div class="input-center-container">
          <div class="normal-chat-input-box">
            <textarea
              ref="textareaRef"
              v-model="inputPrompt"
              class="pure-textarea"
              :rows="2"
              :placeholder="inputPlaceholder"
              @keydown="handleKeydown"
            />
            <button
              class="send-circle-btn"
              :disabled="loadingConversation || submitting || !inputPrompt.trim()"
              :title="submitting ? '正在调度调研任务' : '发送消息'"
              @click="handleSend"
            >
              <svg viewBox="0 0 24 24" class="send-svg-icon">
                <path d="M2.01 21L23 12 2.01 3 2 10l15 2-15 2z" fill="currentColor" />
              </svg>
            </button>
          </div>
          <div class="input-bottom-tips">按 Enter 发送，Shift + Enter 换行</div>
        </div>
      </footer>
    </main>

    <ResearchOperationsDrawer
      :open="operationsDrawer.open"
      :turn="operationsTurn"
      @update:open="operationsDrawer.open = $event"
    />
  </div>
</template>
