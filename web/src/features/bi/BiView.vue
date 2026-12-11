<template>
  <div class="bi-shell">
    <header class="bi-toolbar">
      <div class="bi-tabs" role="tablist" aria-label="经营分析视图切换">
        <button
          :class="{ active: tab === 'board' }"
          type="button"
          role="tab"
          :aria-selected="tab === 'board'"
          @click="switchTab('board')"
        >
          <svg class="bi-tab-svg" viewBox="0 0 24 24" aria-hidden="true">
            <path
              fill="currentColor"
              d="M4 20h16v2H4v-2zm2-7h3v5H6v-5zm5-5h3v10h-3V8zm5-4h3v14h-3V4z"
            />
          </svg>
          经营总览看板
        </button>
        <button
          :class="{ active: tab === 'chat' }"
          type="button"
          role="tab"
          :aria-selected="tab === 'chat'"
          @click="switchTab('chat')"
        >
          <svg class="bi-tab-svg" viewBox="0 0 24 24" aria-hidden="true">
            <path fill="currentColor" d="M4 4h16v11H7l-3 3V4zm3 4v2h10V8H7zm0 4v2h7v-2H7z" />
          </svg>
          指标智能问数
        </button>
      </div>

      <div class="bi-toolbar-meta">
        <div v-if="tab === 'board'" class="bi-period-group" role="group" aria-label="统计周期">
          <button
            v-for="opt in periodOptions"
            :key="opt.days"
            type="button"
            class="period-btn"
            :class="{ active: periodDays === opt.days }"
            @click="changePeriod(opt.days)"
          >
            {{ opt.label }}
          </button>
        </div>
        <span v-if="tab === 'board' && latestOrderLabel" class="bi-meta-pill">
          数据截至 {{ latestOrderLabel }}
        </span>
        <span class="bi-meta-pill tone-gov">数据权限分级受控</span>
        <el-button v-if="tab === 'board'" size="small" :loading="boardLoading" @click="loadBoard">
          刷新数据
        </el-button>
      </div>
    </header>

    <BiDashboardPane
      v-show="tab === 'board'"
      :board="board"
      :board-loading="boardLoading"
      :period-days="periodDays"
      :latest-order-label="latestOrderLabel"
      :active="tab === 'board'"
    />

    <BiChatPane v-show="tab === 'chat'" :api="api" />
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import BiChatPane from './BiChatPane.vue'
import BiDashboardPane from './BiDashboardPane.vue'
import { periodOptions, type BoardData } from './biFormatters'
import { errorMessage } from '../../shared/http'
import { compactTime } from '../../shared/labels'
import type { ApiClient } from '../../shared/apiTypes'
import './bi.css'

const props = defineProps<{ api: ApiClient }>()

const tab = ref<'board' | 'chat'>('board')
const periodDays = ref(30)
const board = ref<BoardData | null>(null)
const boardLoading = ref(false)
const viewLifetime = new AbortController()
let boardRequest = 0

const latestOrderLabel = computed(() => compactTime(board.value?.latest_order_at, ''))

/**
 * 切换统计周期并重新加载看板指标。
 * @param days - 统计周期天数（7 / 30 / 90）。
 */
async function changePeriod(days: number): Promise<void> {
  if (periodDays.value === days && board.value) return
  periodDays.value = days
  await loadBoard()
}

/**
 * 切换看板/问数页签。
 * @param t - 目标页签：board 看板或 chat 问数。
 */
function switchTab(t: 'board' | 'chat'): void {
  tab.value = t
}

/**
 * 拉取数据中心数据；失败时提示中文错误信息但不阻断页面。
 */
async function loadBoard(): Promise<void> {
  const request = ++boardRequest
  boardLoading.value = true
  try {
    const snapshot = await props.api<BoardData>(`/bi/dashboard?days=${periodDays.value}`)
    if (request !== boardRequest || viewLifetime.signal.aborted) return
    board.value = snapshot
  } catch (e: unknown) {
    if (request !== boardRequest || viewLifetime.signal.aborted) return
    board.value = null
    ElMessage.error(errorMessage(e, '数据中心加载失败，请稍后重试', true))
  } finally {
    if (request === boardRequest) boardLoading.value = false
  }
}

onMounted(() => {
  void loadBoard()
})

onUnmounted(() => {
  viewLifetime.abort()
})
</script>
