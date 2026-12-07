<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import type {
  ResearchAcceptance,
  ResearchCheck,
  ResearchConversationCreated,
  ResearchConversationDetail,
  ResearchConversationSummary,
  ResearchDelivery,
  ResearchMessage,
  ResearchMessageReceipt,
  ResearchMission,
  ResearchMissionView,
  ResearchOperation,
  ResearchRun,
  ResearchTaskStepStatus,
  ResearchWorkingMemory as ResearchWorkingMemoryState,
  TaskEventItem,
} from './types'
import { traceTime } from '../../shared/labels'
import robotUrl from '../../assets/robot.svg'
import MarkdownReport from '../../shared/MarkdownReport.vue'
import {
  openResearchThreadStream,
  type ResearchStreamEvent,
  type ResearchStreamHandle,
} from '../../shared/researchStream'
import type { ApiClient, Items } from '../../shared/apiTypes'
import ResearchStageList from './ResearchStageList.vue'
import ResearchWorkingMemory from './ResearchWorkingMemory.vue'

/** 一张 Mission 卡在聊天区的可渲染状态；events/draft 由 SSE 实时补充。 */
interface ResearchTurn {
  id: string
  question: string
  title: string
  status: string
  createdAt: string
  runs: ResearchRun[]
  messages: ResearchMessage[]
  delivery: ResearchDelivery | null
  checks: ResearchCheck[]
  acceptance: ResearchAcceptance | null
  operations: ResearchOperation[]
  followups: string[]
  optimistic: string[]
  events: TaskEventItem[]
  draft: string
  stage: string
  progress: number
  workingMemory: ResearchWorkingMemoryState | null
  workingOpen: boolean
  runPhase: string
  workerThreadId: string
  streamError: boolean
}

/** 消息提交后等待 Router 派工的临时轮次。 */
interface PendingTurn {
  question: string
  runId: string
  note: string
  status: 'routing' | 'waiting'
  startedAt: number
}

/** 会话详情投影：turns 为按时间正序的 Mission 卡。 */
interface ConversationProjection {
  turns: ResearchTurn[]
  title: string
  routerThreadId: string
}

interface MissionStreamState {
  handle: ResearchStreamHandle
  threadId: string
}

interface NoticeItem {
  id: string
  text: string
}

const emit = defineEmits<{ (e: 'inspect', taskId: string): void }>()
const props = defineProps<{ api: ApiClient }>()

const STORAGE_ACTIVE_KEY = 'ecom_active_research_conv'
const POLL_INTERVAL_MS = 2500
const PENDING_TIMEOUT_MS = 45000

const MISSION_STATUS_TEXT: Record<string, string> = {
  active: '进行中',
  completed: '已完成',
  stopped: '已停止',
}

const RUN_PHASE_TEXT: Record<string, string> = {
  queued: '排队中',
  submitted: '已提交',
  running: '执行中',
  succeeded: '已完成',
  error: '执行失败',
  timeout: '执行超时',
  cancelled: '已取消',
  interrupted: '等待确认',
}

const TERMINAL_RUN_PHASES = new Set(['succeeded', 'error', 'timeout', 'cancelled'])

const CHECK_LABELS: Record<string, string> = {
  citation_grounded: '引用可溯源',
  numbers_supported: '数字有证据支撑',
  tool_trace_complete: '工具轨迹完整',
  report_sections: '报告章节完整',
  evidence_coverage: '证据覆盖渠道',
}

const CHECK_OUTCOME_TEXT: Record<string, string> = {
  pass: '通过',
  fail: '未通过',
  unknown: '无法判定',
}

const DELIVERY_STATUS_TEXT: Record<string, string> = {
  progress: '生成中',
  ready: '已可交付',
  blocked: '待确认',
  failed: '交付失败',
}

const conversations = ref<ResearchConversationSummary[]>([])
const activeConvId = ref('')
const currentTitle = ref('')
const turns = ref<ResearchTurn[]>([])
const notices = ref<NoticeItem[]>([])
const pendingTurn = ref<PendingTurn | null>(null)
const loadingConversation = ref(true)
const inputPrompt = ref('')
const thinkingCollapsed = ref<Record<string, boolean>>({})
const stopBusy = reactive<Record<string, boolean>>({})
const confirmBusy = reactive<Record<string, boolean>>({})
const supplementOpen = reactive<Record<string, boolean>>({})
const supplementDraft = reactive<Record<string, string>>({})
const operationsDrawer = reactive<{ open: boolean; missionId: string }>({
  open: false,
  missionId: '',
})

const clock = ref(Date.now())
let timerHandle: number | null = null
let pollHandle: number | null = null
let refreshHandle: number | null = null
let conversationVersion = 0
let routerThread = ''
let routerStream: ResearchStreamHandle | null = null
const routerCursors = new Map<string, number>()
const missionStreams = new Map<string, MissionStreamState>()
const missionCursors = new Map<string, number>()

const chatScrollRef = ref<HTMLDivElement | null>(null)
const textareaRef = ref<HTMLTextAreaElement | null>(null)

const presetKeywords = ['智能保温杯', '磁吸支架手机壳', '便携式充电宝', '防窥钢化膜']

const submitting = computed(() => pendingTurn.value?.status === 'routing')
const anyActiveMission = computed(() => turns.value.some((turn) => turn.status === 'active'))
const headerTitle = computed(() => currentTitle.value || turns.value.at(-1)?.title || '选品调研')
const hasPendingAsk = computed(
  () => Boolean(pendingTurn.value?.note) && pendingTurn.value?.status === 'waiting',
)
const inputPlaceholder = computed(() => {
  if (turns.value.length === 0 && !pendingTurn.value) return '输入商品类目或调研问题…'
  if (anyActiveMission.value) return '继续追问或补充调研要求…'
  return '继续追问本次调研…'
})
const operationsTurn = computed(
  () => turns.value.find((turn) => turn.id === operationsDrawer.missionId) ?? null,
)

/**
 * 生成幂等请求编号，确保重复点击不会重复创建调研 Run。
 * @returns 请求编号。
 */
function requestId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `req_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 10)}`
}

/**
 * 从异常中提取中文提示，未知异常使用兜底文案。
 * @param error - 捕获到的异常。
 * @param fallback - 未知异常兜底提示。
 * @returns 可直接展示的中文消息。
 */
function errorMessage(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback
}

/**
 * 判断异常是否为「会话尚未落库」的 404，是则视为空会话继续等待 Router。
 * @param error - 捕获到的异常。
 * @returns 是否为会话不存在错误。
 */
function isMissingConversation(error: unknown): boolean {
  return error instanceof Error && error.message.includes('会话不存在')
}

/**
 * 把后端进度百分比裁剪到 0-100 的整数。
 * @param value - 服务端进度。
 * @returns 进度条可用的百分比。
 */
function clampProgress(value: number): number {
  return Math.max(0, Math.min(100, Math.round(value)))
}

/**
 * 判断 Run 阶段是否已结束（不再产生新事件）。
 * @param phase - Run 阶段编码。
 * @returns 是否终态。
 */
function isTerminalPhase(phase: string): boolean {
  return TERMINAL_RUN_PHASES.has(phase)
}

/**
 * 缩短编号用于界面展示，避免长哈希撑开布局。
 * @param value - 原始编号。
 * @returns 截断后的编号。
 */
function shortId(value?: string | null): string {
  if (!value) return '—'
  return value.length > 14 ? `${value.slice(0, 12)}…` : value
}

/**
 * 切换会话时停止本视图的全部网络订阅，并使在途响应失效。
 */
function leaveConversation(): void {
  conversationVersion++
  pendingTurn.value = null
  notices.value = []
  closeRouterStream()
  routerCursors.clear()
  for (const missionId of [...missionStreams.keys()]) closeMissionStream(missionId)
  missionCursors.clear()
  if (refreshHandle !== null) {
    window.clearTimeout(refreshHandle)
    refreshHandle = null
  }
}

/**
 * 关闭 Router 线程订阅并保留游标，供重新进入会话时续读。
 */
function closeRouterStream(): void {
  if (routerStream) {
    if (routerThread) routerCursors.set(routerThread, routerStream.close())
    else routerStream.close()
    routerStream = null
  }
  routerThread = ''
}

/**
 * 订阅会话的 Router 线程事件；同一线程不重复订阅。
 * @param threadId - Router 线程编号。
 */
function openRouterStream(threadId: string): void {
  if (!threadId) return
  if (routerStream && routerThread === threadId) return
  closeRouterStream()
  routerThread = threadId
  routerStream = openResearchThreadStream(threadId, {
    after: routerCursors.get(threadId) ?? 0,
    onEvent: handleRouterEvent,
  })
}

/**
 * 关闭某张 Mission 卡的 Worker 线程订阅并记录游标。
 * @param missionId - Mission 编号。
 */
function closeMissionStream(missionId: string): void {
  const state = missionStreams.get(missionId)
  if (!state) return
  missionCursors.set(state.threadId, state.handle.close())
  missionStreams.delete(missionId)
}

/**
 * 为进行中的 Mission 订阅 Worker 线程事件。
 * @param turn - 当前 Mission 卡。
 */
function openMissionStream(turn: ResearchTurn): void {
  const threadId = turn.workerThreadId
  if (!threadId) return
  const existing = missionStreams.get(turn.id)
  if (existing && existing.threadId === threadId) return
  closeMissionStream(turn.id)
  /**
   * 把 Worker 线程事件合并到当前 Mission 卡。
   * @param event - Worker 线程事件。
   */
  function forwardEvent(event: ResearchStreamEvent): void {
    applyMissionEvent(turn.id, event)
  }

  /** 连接恢复后清除断线标记。 */
  function handleOpen(): void {
    setTurnStreamError(turn.id, false)
  }

  /** 断线时标记连接异常，EventSource 会自动重连并续读。 */
  function handleError(): void {
    setTurnStreamError(turn.id, true)
  }

  const handle = openResearchThreadStream(threadId, {
    after: missionCursors.get(threadId) ?? 0,
    onEvent: forwardEvent,
    onOpen: handleOpen,
    onError: handleError,
  })
  missionStreams.set(turn.id, { handle, threadId })
}

/**
 * 让 Mission 卡订阅与当前会话状态保持一致：进行中订阅，其它关闭。
 */
function syncMissionStreams(): void {
  for (const turn of turns.value) {
    if (turn.status === 'active') openMissionStream(turn)
    else closeMissionStream(turn.id)
  }
  for (const missionId of [...missionStreams.keys()]) {
    const turn = turns.value.find((item) => item.id === missionId)
    if (!turn || turn.status !== 'active') closeMissionStream(missionId)
  }
}

/**
 * 更新指定 Mission 卡的连接异常标记。
 * @param missionId - Mission 编号。
 * @param value - 是否处于断线状态。
 */
function setTurnStreamError(missionId: string, value: boolean): void {
  const turn = turns.value.find((item) => item.id === missionId)
  if (turn) turn.streamError = value
}

/**
 * 手动重连进行中 Mission 的事件流，从已消费游标续读。
 * @param turn - 当前 Mission 卡。
 */
function reconnectMissionStream(turn: ResearchTurn): void {
  closeMissionStream(turn.id)
  openMissionStream(turn)
}

/**
 * 发送或阅读最新内容时跟随更新，向上翻阅时保留当前位置。
 * @param force - 主动打开会话或发起提问时跳至末尾。
 */
function scrollToBottom(force = true): void {
  const pane = chatScrollRef.value
  if (!force && pane && pane.scrollHeight - pane.clientHeight - pane.scrollTop > 80) return
  void nextTick(() => {
    if (chatScrollRef.value) {
      chatScrollRef.value.scrollTop = chatScrollRef.value.scrollHeight
    }
  })
}

/**
 * 切换指定轮次思考过程的展开/折叠状态。
 * @param turnId - 轮次任务标识。
 */
function toggleThinking(turnId: string): void {
  thinkingCollapsed.value[turnId] = !thinkingCollapsed.value[turnId]
}

/**
 * 读取 Mission 最近一次 Run。
 * @param turn - 当前 Mission 卡。
 * @returns 最近的 Run，不存在时为 null。
 */
function latestRun(turn: ResearchTurn): ResearchRun | null {
  return turn.runs[0] ?? null
}

/**
 * 计算进行中 Mission 的已用秒数（以 Mission 创建时间为起点）。
 * @param turn - 当前 Mission 卡。
 * @returns 已用秒数。
 */
function elapsedSeconds(turn: ResearchTurn): number {
  const start = Date.parse(turn.createdAt)
  if (Number.isNaN(start)) return 0
  return Math.max(0, Math.floor((clock.value - start) / 1000))
}

/**
 * 读取当前应展示的报告正文：已交付报告优先，其次为流式草稿。
 * @param turn - 当前 Mission 卡。
 * @returns 报告 Markdown 正文。
 */
function reportText(turn: ResearchTurn): string {
  return turn.delivery?.report_text || turn.draft || ''
}

/**
 * 判断当前展示的是否为流式草稿（尚未形成交付）。
 * @param turn - 当前 Mission 卡。
 * @returns 是否为草稿。
 */
function isLiveDraft(turn: ResearchTurn): boolean {
  return Boolean(turn.draft) && !turn.delivery?.report_text
}

/**
 * 判断交付是否处于等待用户确认状态。
 * @param turn - 当前 Mission 卡。
 * @returns 是否需要展示暂停确认卡。
 */
function needsConfirmation(turn: ResearchTurn): boolean {
  return Boolean(turn.delivery && turn.delivery.status === 'blocked' && turn.delivery.question_id)
}

/**
 * 读取 Mission 的工具操作账本条数。
 * @param turn - 当前 Mission 卡。
 * @returns 操作条数。
 */
function operationCount(turn: ResearchTurn): number {
  return turn.operations.length
}

/**
 * 判断 Mission 是否已有可展示的交付/检查/验收/账本信息。
 * @param turn - 当前 Mission 卡。
 * @returns 是否展示证据区。
 */
function hasEvidence(turn: ResearchTurn): boolean {
  return Boolean(turn.delivery || turn.checks.length || turn.acceptance || turn.operations.length)
}

/**
 * 读取最近 Run 的真实失败原因。
 * @param turn - 当前 Mission 卡。
 * @returns 失败原因；执行成功时为空串。
 */
function runError(turn: ResearchTurn): string {
  const run = latestRun(turn)
  if (!run) return ''
  if (['error', 'timeout'].includes(run.phase)) return run.error || RUN_PHASE_TEXT[run.phase]
  return ''
}

/**
 * 读取可直接打开执行轨迹的 Job 编号。
 * @param turn - 当前 Mission 卡。
 * @returns Job 编号；尚未入队时为空串。
 */
function inspectJobId(turn: ResearchTurn): string {
  return turn.runs.find((run) => Boolean(run.job_id))?.job_id || ''
}

/**
 * 打开 Mission 最近一次 Run 的执行轨迹。
 * @param turn - 当前 Mission 卡。
 */
function openTrace(turn: ResearchTurn): void {
  const jobId = inspectJobId(turn)
  if (jobId) emit('inspect', jobId)
}

/**
 * 打开工具操作账本抽屉。
 * @param turn - 当前 Mission 卡。
 */
function openOperations(turn: ResearchTurn): void {
  operationsDrawer.missionId = turn.id
  operationsDrawer.open = true
}

/**
 * 暴露 Mission 状态对应的中文文案。
 * @param status - Mission 状态编码。
 * @returns 中文状态。
 */
function missionStatusText(status?: string): string {
  return (status && MISSION_STATUS_TEXT[status]) || '未知'
}

/**
 * 暴露 Mission 状态对应的标签颜色。
 * @param status - Mission 状态编码。
 * @returns 标签类型。
 */
function missionStatusTag(status?: string): 'primary' | 'success' | 'warning' | 'danger' | 'info' {
  if (status === 'completed') return 'success'
  if (status === 'active') return 'warning'
  if (status === 'stopped') return 'info'
  return 'info'
}

/**
 * 暴露 Run 阶段的中文文案。
 * @param phase - Run 阶段编码。
 * @returns 中文阶段。
 */
function runPhaseText(phase?: string): string {
  return (phase && RUN_PHASE_TEXT[phase]) || '等待调度'
}

/**
 * 暴露 Run 阶段对应的标签颜色。
 * @param phase - Run 阶段编码。
 * @returns 标签类型。
 */
function runPhaseTag(phase?: string): 'primary' | 'success' | 'warning' | 'danger' | 'info' {
  if (phase === 'succeeded') return 'success'
  if (phase === 'error' || phase === 'timeout') return 'danger'
  if (phase === 'cancelled') return 'info'
  if (phase === 'interrupted') return 'warning'
  return 'warning'
}

/**
 * 暴露交付状态对应的标签颜色。
 * @param status - 交付状态编码。
 * @returns 标签类型。
 */
function deliveryStatusTag(status?: string): 'primary' | 'success' | 'warning' | 'danger' | 'info' {
  if (status === 'ready') return 'success'
  if (status === 'blocked') return 'warning'
  if (status === 'failed') return 'danger'
  return 'info'
}

/**
 * 暴露交付状态的中文文案。
 * @param status - 交付状态编码。
 * @returns 中文状态。
 */
function deliveryStatusText(status?: string): string {
  return (status && DELIVERY_STATUS_TEXT[status]) || '未知'
}

/**
 * 暴露自检项的中文名称。
 * @param checkType - 检查类型编码。
 * @returns 中文检查项名称。
 */
function checkLabel(checkType: string): string {
  return CHECK_LABELS[checkType] || checkType
}

/**
 * 暴露自检结果的中文文案。
 * @param outcome - 检查结论编码。
 * @returns 中文结论。
 */
function checkOutcomeText(outcome?: string): string {
  return (outcome && CHECK_OUTCOME_TEXT[outcome]) || '未知'
}

/**
 * 暴露自检结论对应的标签颜色。
 * @param outcome - 检查结论编码。
 * @returns 标签类型。
 */
function checkOutcomeTag(outcome?: string): 'success' | 'warning' | 'danger' | 'info' {
  if (outcome === 'pass') return 'success'
  if (outcome === 'fail') return 'danger'
  return 'warning'
}

/**
 * 暴露独立验收结论的中文文案。
 * @param outcome - 验收结论编码。
 * @returns 中文结论。
 */
function acceptanceText(outcome?: string): string {
  return (outcome && CHECK_OUTCOME_TEXT[outcome]) || '待判定'
}

/**
 * 暴露独立验收结论对应的标签颜色。
 * @param outcome - 验收结论编码。
 * @returns 标签类型。
 */
function acceptanceTag(outcome?: string): 'success' | 'warning' | 'danger' | 'info' {
  if (outcome === 'pass') return 'success'
  if (outcome === 'fail') return 'danger'
  return 'warning'
}

/**
 * 读取独立验收给出的判定理由。
 * @param turn - 当前 Mission 卡。
 * @returns 中文理由文本。
 */
function acceptanceReason(turn: ResearchTurn): string {
  return (turn.acceptance?.checks || [])
    .map((item) => item.reason || '')
    .filter(Boolean)
    .join('；')
}

/**
 * 读取独立验收的逐项发现。
 * @param turn - 当前 Mission 卡。
 * @returns 逐项发现列表。
 */
function acceptanceFindings(turn: ResearchTurn): string[] {
  return (turn.acceptance?.checks || []).flatMap((item) => item.findings || [])
}

/**
 * 读取暂停确认卡的通知正文（交付问题）。
 * @returns 中文提示。
 */
function deliveryQuestion(): string {
  return '调研报告已生成，请确认是否按当前结论交付；如需补充调研要求可选择继续补充。'
}

/**
 * 计算 Mission 卡初始进度；已完成的 Mission 直接展示 100%。
 * @param mission - Mission 行。
 * @param latest - 最近一次 Run。
 * @returns 当前进度百分比。
 */
function initialProgress(mission: ResearchMission, latest?: ResearchRun): number {
  if (mission.status === 'completed' || latest?.phase === 'succeeded') return 100
  if (latest?.phase) return 5
  return 0
}

/**
 * 把 Mission 视图投影为聊天区可渲染的卡片，同时合并本会话内已接收的流式状态。
 * @param view - Mission 完整视图。
 * @param previous - 刷新前同一 Mission 的卡片（可选）。
 * @returns 新的 Mission 卡片。
 */
function missionTurn(view: ResearchMissionView, previous?: ResearchTurn): ResearchTurn {
  const mission = view.mission
  const runs = Array.isArray(view.runs) ? view.runs : []
  const latest = runs[0]
  const messages = Array.isArray(view.messages) ? view.messages : []
  const followups = messages
    .filter((message) => message.source === 'user' && message.purpose === 'user_followup')
    .map((message) => message.content)
  const turn: ResearchTurn = {
    id: mission.id,
    question: mission.original_request || mission.title,
    title: mission.title || mission.original_request.slice(0, 40) || '市场调研',
    status: mission.status,
    createdAt: mission.created_at || '',
    runs,
    messages,
    delivery: view.delivery ?? null,
    checks: Array.isArray(view.checks) ? view.checks : [],
    acceptance: view.acceptance ?? null,
    operations: Array.isArray(view.operations) ? view.operations : [],
    followups,
    optimistic: [],
    events: [],
    draft: '',
    stage: '',
    progress: initialProgress(mission, latest),
    workingMemory: null,
    workingOpen: mission.status === 'active',
    runPhase: latest?.phase || '',
    workerThreadId: latest?.thread_id || '',
    streamError: false,
  }
  if (previous) {
    turn.events = previous.events
    turn.draft = previous.draft
    turn.stage = previous.stage
    turn.progress = Math.max(turn.progress, previous.progress)
    turn.runPhase = turn.runPhase || previous.runPhase
    turn.streamError = previous.streamError
    turn.workingMemory = previous.workingMemory
    turn.workingOpen = previous.workingOpen
    turn.optimistic = previous.optimistic.filter((text) => !followups.includes(text))
  }
  return turn
}

/**
 * 把服务端会话详情投影为按时间正序的 Mission 卡列表。
 * @param detail - 会话详情响应。
 * @param previous - 刷新前的卡片索引。
 * @returns 聊天区投影。
 */
function buildConversation(
  detail: ResearchConversationDetail,
  previous: Map<string, ResearchTurn>,
): ConversationProjection {
  const views = Array.isArray(detail.missions_view) ? detail.missions_view : []
  const ordered = [...views].reverse()
  const projection: ConversationProjection = {
    turns: ordered.map((view) => missionTurn(view, previous.get(view.mission.id))),
    title: views[0]?.mission.title || '',
    routerThreadId: views[0]?.mission.router_thread_id || '',
  }
  return projection
}

/**
 * 判断会话中是否已经出现本次提问对应的 Mission 或追问消息。
 * @param prompt - 本次提交的原始问题。
 * @returns 是否已落库。
 */
function conversationContainsPrompt(prompt: string): boolean {
  const text = prompt.trim()
  if (!text) return false
  return turns.value.some((turn) => turn.question.trim() === text || turn.followups.includes(text))
}

/**
 * 把会话侧栏里当前会话的摘要同步为最新 Mission 状态。
 */
function syncSidebar(): void {
  const conversationId = activeConvId.value
  if (!conversationId || !turns.value.length) return
  const newest = turns.value[turns.value.length - 1]
  const latestStatus = anyActiveMission.value ? 'active' : newest.status
  const summary: ResearchConversationSummary = {
    conversation_id: conversationId,
    title: newest.title || '新调研对话',
    missions: turns.value.length,
    latest_status: latestStatus,
    updated_at: new Date().toISOString(),
  }
  const rest = conversations.value.filter((item) => item.conversation_id !== conversationId)
  conversations.value = [summary, ...rest]
}

/**
 * 把会话详情应用到界面：替换 Mission 卡、恢复订阅并清理已解决的等待态。
 * @param detail - 会话详情响应。
 */
function applyConversation(detail: ResearchConversationDetail): void {
  const previous = new Map(turns.value.map((turn) => [turn.id, turn]))
  const res = buildConversation(detail, previous)
  turns.value = res.turns
  currentTitle.value = res.title
  if (res.routerThreadId) openRouterStream(res.routerThreadId)
  syncMissionStreams()
  if (pendingTurn.value && conversationContainsPrompt(pendingTurn.value.question)) {
    pendingTurn.value = null
  }
  syncSidebar()
  scrollToBottom(false)
}

/**
 * 读取当前会话详情并刷新 Mission 卡；首条消息落库前会话尚未存在时保持等待。
 * @param version - 发起请求时的会话版本号。
 * @param options - 刷新选项。
 * @param options.silent - 为 true 时静默失败，避免轮询打扰用户。
 */
async function loadConversation(
  version = conversationVersion,
  options: { silent?: boolean } = {},
): Promise<void> {
  const conversationId = activeConvId.value
  if (!conversationId) return
  let detail: ResearchConversationDetail
  try {
    detail = await props.api<ResearchConversationDetail>(
      `/research/conversations/${encodeURIComponent(conversationId)}`,
    )
  } catch (error) {
    if (version !== conversationVersion) return
    if (isMissingConversation(error) || options.silent) return
    throw error
  }
  if (version !== conversationVersion || activeConvId.value !== conversationId) return
  applyConversation(detail)
}

/**
 * 合并短时间内的多次刷新请求，避免同一事件触发多轮会话读取。
 * @param version - 发起请求时的会话版本号。
 */
function scheduleRefresh(version: number): void {
  if (refreshHandle !== null) window.clearTimeout(refreshHandle)
  refreshHandle = window.setTimeout(() => {
    refreshHandle = null
    if (version !== conversationVersion) return
    void loadConversation(version, { silent: true }).catch(() => {})
  }, 300)
}

/**
 * 处理 Router 线程事件：派工完成或路由问题出现时刷新会话并结束等待态。
 * @param event - Router 线程事件。
 */
function handleRouterEvent(event: ResearchStreamEvent): void {
  const version = conversationVersion
  if (event.type === 'run_state') {
    const runId = typeof event.data.run_id === 'string' ? event.data.run_id : ''
    const phase = typeof event.data.phase === 'string' ? event.data.phase : ''
    scheduleRefresh(version)
    const pending = pendingTurn.value
    if (
      pending &&
      pending.status === 'routing' &&
      runId === pending.runId &&
      isTerminalPhase(phase)
    ) {
      void settlePending(version)
    }
    return
  }
  if (event.type === 'message') {
    const question = typeof event.data.question === 'string' ? event.data.question : ''
    const pending = pendingTurn.value
    if (pending && pending.status === 'routing' && question) {
      pending.note = question
      return
    }
    scheduleRefresh(version)
    return
  }
  if (event.type === 'mission_state' || event.type === 'stage') {
    scheduleRefresh(version)
  }
}

/**
 * Router Run 结束后收敛等待态：已创建 Mission 则直接刷新，出现路由问题则等待用户回复。
 * @param version - 发起请求时的会话版本号。
 */
async function settlePending(version: number): Promise<void> {
  await loadConversation(version, { silent: true }).catch(() => {})
  if (version !== conversationVersion || !pendingTurn.value) return
  if (conversationContainsPrompt(pendingTurn.value.question)) return
  if (pendingTurn.value.note) {
    pendingTurn.value.status = 'waiting'
    return
  }
  pendingTurn.value = null
  ElMessage.warning('未能创建调研任务：请调整问题描述后重新发送')
}

/**
 * 把工作记忆事件载荷解析为步骤树；字段缺失或非法时返回 null。
 * @param data - SSE 事件载荷。
 * @returns 工作记忆快照或 null。
 */
function parseWorkingMemory(data: Record<string, unknown>): ResearchWorkingMemoryState | null {
  const goal = typeof data.goal === 'string' ? data.goal : ''
  const rawSteps = Array.isArray(data.steps) ? data.steps : []
  const steps = rawSteps
    .filter((item): item is Record<string, unknown> => typeof item === 'object' && item !== null)
    .map((item) => ({
      id: Number(item.id),
      title: typeof item.title === 'string' ? item.title : '',
      status: (item.status === 'completed' || item.status === 'in_progress'
        ? item.status
        : 'pending') as ResearchTaskStepStatus,
      notes: typeof item.notes === 'string' ? item.notes : '',
    }))
    .filter((step) => Number.isFinite(step.id) && step.title.length > 0)
  if (!steps.length) return null
  return { goal, steps, turn: typeof data.turn === 'number' ? data.turn : undefined }
}

/**
 * 处理 Worker 线程事件：把阶段、正文增量与状态变化合并到对应 Mission 卡。
 * @param missionId - Mission 编号。
 * @param event - Worker 线程事件。
 */
function applyMissionEvent(missionId: string, event: ResearchStreamEvent): void {
  const turn = turns.value.find((item) => item.id === missionId)
  if (!turn) return
  if (event.type === 'working_memory') {
    const snapshot = parseWorkingMemory(event.data)
    if (snapshot) {
      turn.workingMemory = snapshot
      if (turn.status === 'active') turn.workingOpen = true
    }
    return
  }
  if (event.type === 'stage') {
    const stage = typeof event.data.stage === 'string' ? event.data.stage : ''
    const progress = event.data.progress
    if (stage) {
      turn.stage = stage
      if (!turn.events.some((item) => item.id === event.eventId)) {
        turn.events.push({
          id: event.eventId,
          stage,
          status: 'running',
          progress: turn.progress,
        })
      }
    }
    if (typeof progress === 'number' && Number.isFinite(progress)) {
      turn.progress = clampProgress(progress)
      const latest = turn.events[turn.events.length - 1]
      if (latest && latest.id === event.eventId) latest.progress = turn.progress
    }
  } else if (event.type === 'result_delta') {
    const text = typeof event.data.text === 'string' ? event.data.text : ''
    turn.draft = text ? turn.draft + text : ''
    scrollToBottom(false)
    return
  } else if (event.type === 'run_state') {
    const runId = typeof event.data.run_id === 'string' ? event.data.run_id : ''
    const phase = typeof event.data.phase === 'string' ? event.data.phase : ''
    const run = turn.runs.find((item) => item.id === runId)
    if (run) run.phase = phase
    if (phase) turn.runPhase = phase
    if (phase === 'succeeded') turn.progress = 100
    if (isTerminalPhase(phase)) {
      turn.workingOpen = false
      scheduleRefresh(conversationVersion)
    }
  } else {
    scheduleRefresh(conversationVersion)
  }
  scrollToBottom(false)
}

/**
 * 拉取历史调研会话列表，并恢复上次打开的会话。
 */
async function loadConversations(): Promise<void> {
  const version = conversationVersion
  try {
    const res = await props.api<Items<ResearchConversationSummary>>('/research/conversations')
    if (version !== conversationVersion) return
    conversations.value = res.items || []
    const savedId = localStorage.getItem(STORAGE_ACTIVE_KEY)
    if (savedId && conversations.value.some((item) => item.conversation_id === savedId)) {
      await selectConversation(savedId)
    } else if (conversations.value.length > 0) {
      await selectConversation(conversations.value[0].conversation_id)
    } else {
      startNewConversation()
    }
  } catch {
    if (version === conversationVersion) startNewConversation()
  }
}

/**
 * 切换并加载选中会话的 Mission 卡列表。
 * @param conversationId - 目标会话标识。
 */
async function selectConversation(conversationId: string): Promise<void> {
  leaveConversation()
  const version = conversationVersion
  loadingConversation.value = true
  turns.value = []
  currentTitle.value = ''
  activeConvId.value = conversationId
  localStorage.setItem(STORAGE_ACTIVE_KEY, conversationId)
  try {
    await loadConversation(version)
    scrollToBottom()
  } catch (error) {
    if (version === conversationVersion) {
      ElMessage.error(errorMessage(error, '加载调研会话失败'))
      startNewConversation()
    }
  } finally {
    if (version === conversationVersion) loadingConversation.value = false
  }
}

/**
 * 新建一个调研会话并清空当前对话区；真实会话在首条消息提交时创建。
 */
function startNewConversation(): void {
  leaveConversation()
  loadingConversation.value = false
  activeConvId.value = ''
  localStorage.removeItem(STORAGE_ACTIVE_KEY)
  currentTitle.value = ''
  turns.value = []
  inputPrompt.value = ''
  void nextTick(() => {
    textareaRef.value?.focus()
  })
}

/**
 * 归档 Router 路由问题，避免新一轮提问覆盖历史提示。
 */
function archivePendingNotice(): void {
  const pending = pendingTurn.value
  if (pending?.note) notices.value.push({ id: requestId(), text: pending.note })
  pendingTurn.value = null
}

/**
 * 发送用户提问：首条消息先建会话，再提交给 Router 派工。
 */
async function handleSend(): Promise<void> {
  const prompt = inputPrompt.value.trim()
  if (!prompt || loadingConversation.value || submitting.value) return
  const version = conversationVersion
  archivePendingNotice()
  pendingTurn.value = {
    question: prompt,
    runId: '',
    note: '',
    status: 'routing',
    startedAt: Date.now(),
  }
  inputPrompt.value = ''
  scrollToBottom()
  try {
    if (!activeConvId.value) {
      const created = await props.api<ResearchConversationCreated>(
        '/research/conversations',
        'POST',
        { title: prompt.slice(0, 60) },
      )
      if (version !== conversationVersion) return
      activeConvId.value = created.conversation_id
      localStorage.setItem(STORAGE_ACTIVE_KEY, created.conversation_id)
    }
    const receipt = await props.api<ResearchMessageReceipt>(
      `/research/conversations/${encodeURIComponent(activeConvId.value)}/messages`,
      'POST',
      { input: prompt, request_id: requestId() },
    )
    if (version !== conversationVersion) return
    if (pendingTurn.value) pendingTurn.value.runId = receipt.run_id
    openRouterStream(receipt.thread_id)
    await loadConversation(version, { silent: true }).catch(() => {})
  } catch (error) {
    if (version !== conversationVersion) return
    pendingTurn.value = null
    inputPrompt.value = prompt
    ElMessage.error(errorMessage(error, '发送调研请求失败'))
  } finally {
    scrollToBottom()
  }
}

/**
 * 向指定 Mission 追加消息（确认交付或继续补充），由 Router 转交原 Worker。
 * @param missionId - Mission 编号。
 * @param input - 用户消息正文。
 * @param successText - 发送成功提示。
 * @returns 是否发送成功。
 */
async function postMissionMessage(
  missionId: string,
  input: string,
  successText: string,
): Promise<boolean> {
  const version = conversationVersion
  confirmBusy[missionId] = true
  try {
    await props.api(`/research/missions/${encodeURIComponent(missionId)}/messages`, 'POST', {
      input,
      request_id: requestId(),
    })
    if (version !== conversationVersion) return false
    ElMessage.success(successText)
    const turn = turns.value.find((item) => item.id === missionId)
    if (turn && !turn.optimistic.includes(input)) turn.optimistic.push(input)
    scheduleRefresh(version)
    return true
  } catch (error) {
    if (version === conversationVersion) {
      ElMessage.error(errorMessage(error, '发送补充要求失败'))
    }
    return false
  } finally {
    confirmBusy[missionId] = false
  }
}

/**
 * 确认交付阻塞中的报告，触发 Worker 继续完成交付。
 * @param turn - 当前 Mission 卡。
 */
async function confirmDelivery(turn: ResearchTurn): Promise<void> {
  await postMissionMessage(
    turn.id,
    '确认交付报告，请按现有结论完成交付',
    '已确认交付，调研团队将继续完成',
  )
}

/**
 * 展开暂停确认卡里的补充要求输入框。
 * @param missionId - Mission 编号。
 */
function toggleSupplement(missionId: string): void {
  supplementOpen[missionId] = !supplementOpen[missionId]
}

/**
 * 发送暂停确认卡中的补充要求。
 * @param turn - 当前 Mission 卡。
 */
async function sendSupplement(turn: ResearchTurn): Promise<void> {
  const text = (supplementDraft[turn.id] || '').trim()
  if (!text) {
    ElMessage.warning('请输入需要补充的调研要求')
    return
  }
  const sent = await postMissionMessage(turn.id, text, '补充要求已发送给调研团队')
  if (sent) {
    supplementDraft[turn.id] = ''
    supplementOpen[turn.id] = false
  }
}

/**
 * 停止进行中的 Mission，停止后任务进入终态。
 * @param turn - 当前 Mission 卡。
 */
async function stopMission(turn: ResearchTurn): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确定停止「${turn.title}」吗？停止后该调研任务不能继续。`,
      '停止调研任务',
      { confirmButtonText: '确定停止', cancelButtonText: '取消', type: 'warning' },
    )
  } catch {
    return
  }
  const version = conversationVersion
  stopBusy[turn.id] = true
  try {
    await props.api(`/research/missions/${encodeURIComponent(turn.id)}/stop`, 'POST')
    if (version !== conversationVersion) return
    ElMessage.success('已停止调研任务')
    await loadConversation(version, { silent: true }).catch(() => {})
  } catch (error) {
    if (version === conversationVersion) {
      ElMessage.error(errorMessage(error, '停止调研任务失败'))
    }
  } finally {
    stopBusy[turn.id] = false
  }
}

/**
 * 轮询等待中的提问：Router 尚未落库时兜底刷新，超时后结束等待。
 */
async function pollPending(): Promise<void> {
  const pending = pendingTurn.value
  if (!pending || pending.status !== 'routing') return
  const version = conversationVersion
  await loadConversation(version, { silent: true }).catch(() => {})
  if (version !== conversationVersion) return
  const current = pendingTurn.value
  if (!current) return
  if (conversationContainsPrompt(current.question)) return
  if (Date.now() - current.startedAt <= PENDING_TIMEOUT_MS) return
  if (current.note) {
    current.status = 'waiting'
    return
  }
  pendingTurn.value = null
  ElMessage.warning('暂未创建调研任务：可调整问题描述后重新发送')
}

/**
 * 监听键盘回车事件发送消息。
 * @param event - 键盘事件对象。
 */
function handleKeydown(event: KeyboardEvent): void {
  if (event.key === 'Enter' && !event.shiftKey) {
    event.preventDefault()
    void handleSend()
  }
}

/**
 * 选择热门品类预设填入并发送。
 * @param keyword - 品类名称。
 */
function choosePreset(keyword: string): void {
  inputPrompt.value = keyword
  void handleSend()
}

/**
 * 复制指定文本内容至剪贴板。
 * @param text - 待复制文本。
 */
async function copyText(text?: string): Promise<void> {
  if (!text) return
  try {
    await navigator.clipboard.writeText(text)
    ElMessage.success('已复制到剪贴板')
  } catch {
    ElMessage.warning('复制失败')
  }
}

/**
 * 将调研报告原文导出为本地 Markdown 文件下载。
 * @param text - 报告 Markdown 原文。
 * @param title - 用于生成文件名的主题词。
 */
function downloadReport(text?: string, title?: string): void {
  if (!text) return
  const safeName = (title || 'market_research_report').replace(/[\\/:*?"<>|\s]+/g, '_').slice(0, 40)
  const blob = new Blob([text], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${safeName}.md`
  anchor.click()
  URL.revokeObjectURL(url)
}

onMounted(() => {
  timerHandle = window.setInterval(() => {
    clock.value = Date.now()
  }, 1000)
  pollHandle = window.setInterval(() => {
    void pollPending()
  }, POLL_INTERVAL_MS)
  void loadConversations()
})

onUnmounted(() => {
  leaveConversation()
  if (timerHandle !== null) window.clearInterval(timerHandle)
  if (pollHandle !== null) window.clearInterval(pollHandle)
})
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

          <div v-for="turn in turns" :key="turn.id" class="message-turn-group">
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
                      @click="openTrace(turn)"
                      >查看执行轨迹</el-button
                    >
                    <el-button
                      v-if="turn.status === 'active'"
                      link
                      type="danger"
                      :loading="Boolean(stopBusy[turn.id])"
                      @click="stopMission(turn)"
                      >停止调研</el-button
                    >
                  </div>
                </div>

                <div class="run-meta-row">
                  <el-tag size="small" :type="runPhaseTag(turn.runPhase)" effect="plain">
                    Run {{ runPhaseText(turn.runPhase) }}
                  </el-tag>
                  <span v-if="latestRun(turn)">执行 {{ shortId(latestRun(turn)?.id) }}</span>
                  <span v-if="latestRun(turn)?.job_id"
                    >任务 {{ shortId(latestRun(turn)?.job_id) }}</span
                  >
                  <span v-if="turn.workerThreadId">Worker {{ shortId(turn.workerThreadId) }}</span>
                  <span v-if="turn.status === 'active'">已用时 {{ elapsedSeconds(turn) }}s</span>
                </div>

                <ResearchWorkingMemory
                  v-if="turn.workingMemory?.steps.length"
                  :memory="turn.workingMemory"
                  :collapsible="turn.status !== 'active'"
                  :open="turn.workingOpen"
                  @update:open="turn.workingOpen = $event"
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
                    <el-button link type="primary" @click="reconnectMissionStream(turn)"
                      >重新连接</el-button
                    >
                  </div>
                  <div v-else class="active-thinking-status">
                    <span class="thinking-spinner" />
                    <span class="thinking-label">{{ turn.stage || '正在调度调研任务…' }}</span>
                  </div>
                  <details v-if="turn.events.length" :open="!reportText(turn)">
                    <summary>执行步骤（{{ turn.events.length }}）</summary>
                    <ResearchStageList
                      class="live-steps-stream"
                      :events="turn.events"
                      highlight-latest
                    />
                  </details>
                </div>

                <div v-else-if="turn.events.length" class="completed-thinking-accordion">
                  <button
                    class="accordion-header"
                    type="button"
                    :aria-expanded="Boolean(thinkingCollapsed[turn.id])"
                    @click="toggleThinking(turn.id)"
                  >
                    <span class="accordion-arrow">{{
                      thinkingCollapsed[turn.id] ? '▾' : '▸'
                    }}</span>
                    <span class="accordion-title">任务阶段（{{ turn.events.length }} 条）</span>
                  </button>
                  <ResearchStageList
                    v-show="thinkingCollapsed[turn.id]"
                    class="accordion-body"
                    :events="turn.events"
                  />
                </div>

                <div v-if="needsConfirmation(turn)" class="delivery-confirm-card">
                  <div class="delivery-confirm-title">调研报告待确认</div>
                  <div class="delivery-confirm-text">{{ deliveryQuestion() }}</div>
                  <div class="delivery-confirm-actions">
                    <el-button
                      type="primary"
                      size="small"
                      :loading="Boolean(confirmBusy[turn.id])"
                      @click="confirmDelivery(turn)"
                      >确认交付</el-button
                    >
                    <el-button size="small" @click="toggleSupplement(turn.id)">继续补充</el-button>
                  </div>
                  <div v-if="supplementOpen[turn.id]" class="delivery-confirm-input">
                    <el-input
                      v-model="supplementDraft[turn.id]"
                      type="textarea"
                      :rows="2"
                      placeholder="补充调研要求，例如再核对 1688 源头工厂出厂报价"
                    />
                    <el-button
                      type="warning"
                      size="small"
                      :disabled="!supplementDraft[turn.id]?.trim()"
                      :loading="Boolean(confirmBusy[turn.id])"
                      @click="sendSupplement(turn)"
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
                  <button class="action-btn" @click="copyText(turn.delivery?.report_text)">
                    复制全文
                  </button>
                  <button
                    class="action-btn"
                    @click="downloadReport(turn.delivery?.report_text, turn.title)"
                  >
                    导出 .md 报告
                  </button>
                </div>

                <div v-if="hasEvidence(turn)" class="mission-evidence-row">
                  <el-collapse class="mission-collapse">
                    <el-collapse-item
                      name="checks"
                      :title="'自检结果（' + turn.checks.length + '）'"
                    >
                      <div class="check-list">
                        <div v-for="check in turn.checks" :key="check.id" class="check-row">
                          <span class="check-name">{{ checkLabel(check.check_type) }}</span>
                          <el-tag
                            size="small"
                            :type="checkOutcomeTag(check.outcome)"
                            effect="plain"
                            >{{ checkOutcomeText(check.outcome) }}</el-tag
                          >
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
                            :type="acceptanceTag(turn.acceptance?.outcome)"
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
                  <el-button
                    link
                    type="primary"
                    class="operations-link"
                    @click="openOperations(turn)"
                    >操作账本（{{ operationCount(turn) }}）</el-button
                  >
                </div>

                <div v-if="runError(turn)" class="error-hint-row">{{ runError(turn) }}</div>
              </div>
            </div>
          </div>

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

    <el-drawer v-model="operationsDrawer.open" title="调研操作账本" size="680px">
      <template v-if="operationsTurn">
        <div class="drawer-meta">
          调研任务 {{ operationsTurn.title }} · 共 {{ operationsTurn.operations.length }} 条工具操作
        </div>
        <el-table :data="operationsTurn.operations" size="small" max-height="620">
          <el-table-column prop="tool_name" label="工具" min-width="140" />
          <el-table-column prop="outcome" label="结果" width="90" />
          <el-table-column prop="data_count" label="数据条数" width="90" />
          <el-table-column label="来源链接" min-width="200">
            <template #default="{ row }">
              <span v-if="!row.source_urls?.length">—</span>
              <a
                v-for="url in row.source_urls"
                :key="url"
                :href="url"
                target="_blank"
                rel="noopener noreferrer"
                class="operation-link"
                >{{ url }}</a
              >
            </template>
          </el-table-column>
          <el-table-column label="时间" width="170">
            <template #default="{ row }">{{ traceTime(row.created_at) }}</template>
          </el-table-column>
        </el-table>
      </template>
      <el-empty v-else description="暂无操作记录" />
    </el-drawer>
  </div>
</template>

<style scoped>
.chat-container-layout {
  display: flex;
  height: calc(100vh - 72px);
  background: #ffffff;
  color: #1e293b;
  overflow: hidden;
}

.chat-history-sidebar {
  width: 240px;
  background: #f8fafc;
  border-right: 1px solid #e2e8f0;
  display: flex;
  flex-direction: column;
}
.sidebar-top {
  padding: 16px;
  border-bottom: 1px solid #eef2f6;
}
.new-conversation-btn {
  width: 100%;
  padding: 9px 14px;
  background: #ffffff;
  border: 1px solid #cbd5e1;
  border-radius: 8px;
  font-size: 13px;
  font-weight: 500;
  color: #1e293b;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  transition: all 0.15s;
}
.new-conversation-btn:hover {
  background: #f1f5f9;
  border-color: #94a3b8;
}
.btn-icon {
  font-size: 16px;
  line-height: 1;
}

.conversations-scroll-list {
  flex: 1;
  overflow-y: auto;
  padding: 12px 10px;
}
.list-section-title {
  font-size: 11px;
  font-weight: 600;
  color: #94a3b8;
  padding: 4px 8px 8px;
  letter-spacing: 0.5px;
}
.conversation-item-btn {
  width: 100%;
  padding: 8px 10px;
  border-radius: 6px;
  background: transparent;
  border: none;
  cursor: pointer;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 6px;
  margin-bottom: 4px;
  text-align: left;
  transition: background 0.15s;
}
.conversation-item-btn:hover {
  background: #eef2f6;
}
.conversation-item-btn.active {
  background: #e2e8f0;
  font-weight: 600;
}
.item-main-info {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex: 1;
  min-width: 0;
  margin-right: 6px;
}
.item-title {
  font-size: 13px;
  color: #334155;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.item-turns {
  font-size: 11px;
  color: #94a3b8;
  flex-shrink: 0;
  margin-left: 6px;
}
.empty-list-hint {
  font-size: 12px;
  color: #94a3b8;
  text-align: center;
  padding: 24px 8px;
}

.chat-conversation-stage {
  flex: 1;
  display: flex;
  flex-direction: column;
  background: #ffffff;
  position: relative;
}

.conversation-header-bar {
  height: 52px;
  padding: 0 28px;
  border-bottom: 1px solid #f1f5f9;
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.current-topic-name {
  font-size: 14.5px;
  font-weight: 600;
  color: #0f172a;
}
.turn-count-badge {
  font-size: 12px;
  color: #64748b;
  margin-left: 10px;
}

.messages-scroll-area {
  flex: 1;
  overflow-y: auto;
  padding: 24px 20px 140px;
}
.messages-center-wrapper {
  max-width: 820px;
  margin: 0 auto;
}

.chat-welcome-box {
  margin: 60px auto 40px;
  text-align: center;
  max-width: 560px;
}

.welcome-robot-wrapper {
  display: flex;
  justify-content: center;
  margin-bottom: 16px;
}
.welcome-robot-large {
  width: 96px;
  height: 96px;
  border-radius: 24px;
  object-fit: cover;
  box-shadow: 0 12px 28px -6px rgba(36, 90, 216, 0.28);
  transition: transform 0.3s cubic-bezier(0.34, 1.56, 0.64, 1);
}
.welcome-robot-large:hover {
  transform: scale(1.08) rotate(2deg);
}
.welcome-title {
  font-size: 22px;
  font-weight: 600;
  color: #0f172a;
  margin-bottom: 8px;
}
.welcome-subtitle {
  font-size: 13.5px;
  color: #64748b;
  line-height: 1.6;
  margin-bottom: 24px;
}
.preset-suggestions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  justify-content: center;
}
.preset-suggestion-btn {
  padding: 6px 14px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 16px;
  font-size: 12.5px;
  color: #475569;
  cursor: pointer;
  transition: all 0.15s;
}
.preset-suggestion-btn:hover {
  background: #f1f5f9;
  border-color: #cbd5e1;
  color: #0f172a;
}

.message-turn-group {
  margin-bottom: 32px;
}

.user-query-container {
  display: flex;
  justify-content: flex-end;
  margin-bottom: 12px;
}
.user-query-bubble {
  max-width: 80%;
  background: #0f172a;
  color: #ffffff;
  padding: 10px 16px;
  border-radius: 16px 16px 4px 16px;
  font-size: 14px;
  line-height: 1.6;
  word-break: break-word;
}

.followup-bubbles {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 6px;
  margin: 0 0 14px;
}
.followup-bubble {
  max-width: 76%;
  background: #e2e8f0;
  color: #1e293b;
  padding: 7px 13px;
  border-radius: 14px 14px 4px 14px;
  font-size: 13px;
  line-height: 1.5;
  word-break: break-word;
}
.followup-bubble--pending {
  opacity: 0.7;
  font-style: italic;
}

.assistant-response-container {
  display: flex;
  align-items: flex-start;
  gap: 14px;
}
.assistant-avatar-img {
  width: 44px;
  height: 44px;
  border-radius: 13px;
  object-fit: cover;
  flex-shrink: 0;
  margin-top: 2px;
  box-shadow: 0 3px 10px rgba(15, 23, 42, 0.12);
  transition: transform 0.2s cubic-bezier(0.34, 1.56, 0.64, 1);
}
.assistant-avatar-img:hover {
  transform: scale(1.08);
}
.assistant-content-block {
  flex: 1;
  min-width: 0;
}

.mission-card-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 8px;
}
.mission-card-title {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  min-width: 0;
}
.mission-title-text {
  font-size: 14.5px;
  font-weight: 600;
  color: #0f172a;
  word-break: break-word;
}
.mission-card-actions {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}
.run-meta-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 10px;
  font-size: 12px;
  color: #64748b;
}

.active-thinking-block {
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  padding: 12px 14px;
  margin: 12px 0 14px;
}
.active-thinking-status {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  color: #64748b;
  font-weight: 500;
  margin-bottom: 10px;
}
.thinking-spinner {
  width: 12px;
  height: 12px;
  border: 2px solid #cbd5e1;
  border-top-color: #475569;
  border-radius: 50%;
  animation: spin 0.8s linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

.active-thinking-block summary {
  cursor: pointer;
  color: var(--tz-ink-secondary);
  font-size: 13px;
}

.live-steps-stream {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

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

.routing-notice {
  padding: 12px 16px;
  border-radius: 10px;
  background: #eff6ff;
  border: 1px solid #bfdbfe;
  color: #1e3a8a;
  font-size: 13px;
  line-height: 1.6;
  white-space: pre-wrap;
}
.routing-notice-hint {
  margin-top: 6px;
  font-size: 12px;
  color: #1d4ed8;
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

.drawer-meta {
  margin-bottom: 12px;
  font-size: 12.5px;
  color: #64748b;
}
.operation-link {
  display: block;
  font-size: 12px;
  color: #2563eb;
  text-decoration: none;
  word-break: break-all;
}
.operation-link:hover {
  text-decoration: underline;
}

.conversation-input-footer {
  position: absolute;
  bottom: 0;
  left: 0;
  right: 0;
  padding: 12px 20px 20px;
  background: linear-gradient(to top, #ffffff 85%, rgba(255, 255, 255, 0) 100%);
}
.input-center-container {
  max-width: 820px;
  margin: 0 auto;
}
.normal-chat-input-box {
  display: flex;
  align-items: flex-end;
  gap: 8px;
  background: #f8fafc;
  border: 1px solid #cbd5e1;
  border-radius: 12px;
  padding: 10px 12px;
  transition:
    border-color 0.15s,
    background 0.15s;
}
.normal-chat-input-box:focus-within {
  border-color: #64748b;
  background: #ffffff;
}
.pure-textarea {
  flex: 1;
  border: none;
  outline: none;
  background: transparent;
  resize: none;
  font-size: 14px;
  line-height: 1.5;
  color: #0f172a;
  font-family: inherit;
}
.send-circle-btn {
  width: 32px;
  height: 32px;
  border-radius: 50%;
  background: #0f172a;
  color: #ffffff;
  border: none;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  transition: opacity 0.15s;
}
.send-circle-btn:disabled {
  opacity: 0.3;
  cursor: not-allowed;
}
.send-svg-icon {
  width: 14px;
  height: 14px;
  margin-left: 2px;
}
.input-bottom-tips {
  text-align: center;
  font-size: 11px;
  color: #94a3b8;
  margin-top: 6px;
}
</style>
