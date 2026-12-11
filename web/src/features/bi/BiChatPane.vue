<template>
  <div class="chat">
    <div ref="chatList" class="chat-list">
      <div v-if="!messages.length" class="chat-welcome">
        <span class="welcome-eyebrow">企业数据语义层 · 指标智能问数</span>
        <h2>经营指标自然语言检索</h2>
        <p>按账号所属组织范围与数据密级实时查询企业经营报表，自动生成明细表与可视化图表。</p>
        <div class="quick-chips">
          <button v-for="q in quickQuestions" :key="q" type="button" @click="ask(q)">
            {{ q }}
          </button>
        </div>
      </div>
      <template v-for="(m, i) in messages" :key="i">
        <div v-if="m.role === 'user'" class="msg msg-user">
          <div class="bubble">{{ m.text }}</div>
        </div>
        <div v-else class="msg msg-system">
          <div class="bubble wide">
            <template v-if="m.pending">
              <div class="pending">
                <el-icon class="is-loading"><Loading /></el-icon>
                <span>{{ m.stage || '正在匹配企业经营指标' }}</span>
                <el-progress
                  v-if="typeof m.progress === 'number'"
                  :percentage="m.progress"
                  :stroke-width="6"
                  style="max-width: 260px"
                />
              </div>
              <p v-if="m.text" class="plain-answer">{{ m.text }}</p>
            </template>
            <template v-else-if="m.denied">
              <div class="denied-card">
                <span class="denied-glyph">限</span>
                <div>
                  <strong>当前账号暂未获得该指标访问权限</strong>
                  <p>{{ m.text }}</p>
                </div>
              </div>
            </template>
            <template v-else-if="m.data">
              <div class="answer-head">
                <span class="answer-tag">指标口径 · {{ m.data.metric_name }}</span>
                <span class="answer-meta">
                  返回 {{ m.data.meta.row_count }} 条记录 · 耗时 {{ m.data.meta.elapsed_ms }}ms ·
                  数据密级 L{{ m.data.meta.level }}
                </span>
              </div>
              <el-table
                :data="tableRows(m.data)"
                size="small"
                max-height="300"
                class="answer-table"
              >
                <el-table-column
                  v-for="(c, ci) in m.data.columns"
                  :key="c"
                  :prop="String(ci)"
                  :label="columnLabel(c, m.data.unit)"
                  :formatter="cellFormatter"
                />
              </el-table>
              <AnswerChart v-if="m.data.rows.length >= 2" :data="m.data" />
              <p class="answer-foot">口径说明：{{ m.data.description }}</p>
            </template>
            <template v-else>
              <p class="plain-answer">{{ m.text }}</p>
            </template>
          </div>
        </div>
      </template>
    </div>
    <div class="chat-input">
      <el-input
        v-model="draft"
        placeholder="输入经营分析问题，例如：近30天退货率最高的渠道是哪个？"
        size="large"
        clearable
        @keyup.enter="ask(draft)"
      />
      <el-button type="primary" size="large" :loading="asking" @click="ask(draft)">
        发起查询
      </el-button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { nextTick, onUnmounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Loading } from '@element-plus/icons-vue'
import AnswerChart from './AnswerChart.vue'
import {
  cellFormatter,
  columnLabel,
  quickQuestions,
  tableRows,
  type BiMessage,
  type BiMetricBlock,
} from './biFormatters'
import { errorMessage } from '../../shared/http'
import { openTaskEventStream, pollTaskUntilTerminal } from '../../shared/taskStream'
import type { ApiClient, CreatedResource } from '../../shared/apiTypes'

const props = defineProps<{ api: ApiClient }>()

const messages = ref<BiMessage[]>([])
const draft = ref('')
const asking = ref(false)
const chatList = ref<HTMLElement | null>(null)
let closeStream: (() => void) | null = null
const viewLifetime = new AbortController()

/**
 * 聊天列表滚动到底部（在下一渲染帧执行）。
 */
async function scrollBottom(): Promise<void> {
  await nextTick()
  if (chatList.value) chatList.value.scrollTop = chatList.value.scrollHeight
}

/**
 * 问数查询：提交任务并订阅事件流；终态后拉取结果渲染明细表与图表。
 * @param q - 用户输入的问题，为空时回退输入框草稿。
 * @returns 异步提交完成后无返回值。
 */
async function ask(q: string): Promise<void> {
  const question = (q || draft.value || '').trim()
  if (!question) return void ElMessage.warning('请输入您想分析的经营问题')
  if (asking.value) return
  draft.value = ''
  asking.value = true
  messages.value.push({ role: 'user', text: question })
  const pending = reactive<BiMessage>({
    role: 'system',
    pending: true,
    stage: '正在匹配企业经营指标',
  })
  messages.value.push(pending)
  await scrollBottom()
  try {
    const r = await props.api<CreatedResource>('/bi/queries', 'POST', { question })
    if (viewLifetime.signal.aborted) return
    followTask(r.id, pending)
  } catch (e: unknown) {
    asking.value = false
    messages.value.pop()
    messages.value.push({ role: 'system', text: errorMessage(e, '提交失败，请稍后重试', true) })
  }
  await scrollBottom()
}

/**
 * 打开问数任务的流式订阅。
 * @param taskId - 当前问数任务编号。
 * @param pending - 界面中等待完成的消息。
 */
function followTask(taskId: string, pending: BiMessage): void {
  /** 回源获取经权限筛查的最新结果。 */
  function loadResult(): void {
    closeStream = null
    void finish(taskId, pending)
  }

  closeStream?.()
  closeStream = openTaskEventStream(taskId, {
    /**
     * 接收进度事件：更新待处理消息的阶段与进度。
     * @param row - 服务端推送的任务进度条目。
     */
    onMessage: (row) => {
      if (row.stage) pending.stage = row.stage
      if (typeof row.progress === 'number') pending.progress = row.progress
    },
    /**
     * 展示问答智能体已核验的结论。
     * @param text - 此次执行的实时正文。
     */
    onResult: (text) => {
      pending.text = text
    },
    onDone: loadResult,
    onError: loadResult,
  })
}

/**
 * 拉取任务终态结果并转为回答消息；SSE 提前断开时以轮询兜底（最多 60s）。
 * @param taskId - 任务 ID。
 * @param pending - 聊天区待处理消息，完成后原地替换为结果。
 */
async function finish(taskId: string, pending: BiMessage): Promise<void> {
  try {
    type BiTaskResult = {
      state: string
      result?: { answer?: string; data?: BiMetricBlock & { metric_name: string } }
    }
    const job = await pollTaskUntilTerminal<BiTaskResult>({
      /**
       * 单次查询问数任务状态与结果。
       * @returns 服务端最新任务对象。
       */
      fetchTask: () => props.api<BiTaskResult>('/tasks/' + taskId),
      signal: viewLifetime.signal,
      maxAttempts: 30,
    })
    if (viewLifetime.signal.aborted) return
    if (!job) throw new Error('查询连接已中断')
    if (job.state === 'running' || job.state === 'queued') {
      followTask(taskId, pending)
      return
    }
    const res = job.result
    pending.pending = false
    if (res?.data?.columns?.length) {
      pending.data = res.data
    } else if (res?.answer && /无权查看|受限指标/.test(res.answer)) {
      pending.denied = true
      pending.text = res.answer.split('\n')[0]
    } else {
      pending.text = res?.answer || '暂未匹配到授权范围内的经营指标，请尝试换个问法或检查指标权限。'
    }
  } catch (e: unknown) {
    const raw = e instanceof Error ? e.message : String(e)
    const detail = errorMessage(e, '结果获取异常：' + (raw || '未知错误').slice(0, 120), true)
    pending.pending = false
    pending.text = detail + '，请稍后重试。'
  } finally {
    if (!viewLifetime.signal.aborted && !closeStream) asking.value = false
    await scrollBottom()
  }
}

onUnmounted(() => {
  viewLifetime.abort()
  closeStream?.()
})
</script>
