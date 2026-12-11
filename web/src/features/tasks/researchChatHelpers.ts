import { copyText as copyToClipboard, saveBlob } from '../../shared/browser'
import type { ResearchStreamHandle } from '../../shared/researchStream'
import { isRecord } from '../../shared/response'
import type {
  ResearchAcceptance,
  ResearchCheck,
  ResearchConversationDetail,
  ResearchDelivery,
  ResearchMessage,
  ResearchMission,
  ResearchMissionView,
  ResearchOperation,
  ResearchRun,
  ResearchTaskStepStatus,
  ResearchWorkingMemory,
  TaskEventItem,
} from './types'

/** 一张 Mission 卡在聊天区的可渲染状态；events/draft 由 SSE 实时补充。 */
export interface ResearchTurn {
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
  workingMemory: ResearchWorkingMemory | null
  workingOpen: boolean
  runPhase: string
  workerThreadId: string
  streamError: boolean
}

/** 消息提交后等待 Router 派工的临时轮次。 */
export interface PendingTurn {
  question: string
  runId: string
  note: string
  status: 'routing' | 'waiting'
  startedAt: number
}

/** 会话详情投影：turns 为按时间正序的 Mission 卡。 */
export interface ConversationProjection {
  turns: ResearchTurn[]
  title: string
  routerThreadId: string
}

/** 单个 Mission Worker 线程的流式订阅句柄与线程标识。 */
export interface MissionStreamState {
  handle: ResearchStreamHandle
  threadId: string
}

/** 聊天区展示的 Router 路由提示条目。 */
export interface NoticeItem {
  id: string
  text: string
}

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

/**
 * 生成幂等请求编号，确保重复点击不会重复创建调研 Run。
 * @returns 请求编号。
 */
export function requestId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `req_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 10)}`
}

/**
 * 判断异常是否为「会话尚未落库」的 404，是则视为空会话继续等待 Router。
 * @param error - 捕获到的异常。
 * @returns 是否为会话不存在错误。
 */
export function isMissingConversation(error: unknown): boolean {
  return error instanceof Error && error.message.includes('会话不存在')
}

/**
 * 把后端进度百分比裁剪到 0-100 的整数。
 * @param value - 服务端进度。
 * @returns 进度条可用的百分比。
 */
export function clampProgress(value: number): number {
  return Math.max(0, Math.min(100, Math.round(value)))
}

/**
 * 判断 Run 阶段是否已结束（不再产生新事件）。
 * @param phase - Run 阶段编码。
 * @returns 是否终态。
 */
export function isTerminalPhase(phase: string): boolean {
  return TERMINAL_RUN_PHASES.has(phase)
}

/**
 * 读取 Mission 最近一次 Run。
 * @param turn - 当前 Mission 卡。
 * @returns 最近的 Run，不存在时为 null。
 */
export function latestRun(turn: ResearchTurn): ResearchRun | null {
  return turn.runs[0] ?? null
}

/**
 * 读取当前应展示的报告正文：已交付报告优先，其次为流式草稿。
 * @param turn - 当前 Mission 卡。
 * @returns 报告 Markdown 正文。
 */
export function reportText(turn: ResearchTurn): string {
  return turn.delivery?.report_text || turn.draft || ''
}

/**
 * 判断当前展示的是否为流式草稿（尚未形成交付）。
 * @param turn - 当前 Mission 卡。
 * @returns 是否为草稿。
 */
export function isLiveDraft(turn: ResearchTurn): boolean {
  return Boolean(turn.draft) && !turn.delivery?.report_text
}

/**
 * 判断交付是否处于等待用户确认状态。
 * @param turn - 当前 Mission 卡。
 * @returns 是否需要展示暂停确认卡。
 */
export function needsConfirmation(turn: ResearchTurn): boolean {
  return Boolean(turn.delivery && turn.delivery.status === 'blocked' && turn.delivery.question_id)
}

/**
 * 读取 Mission 的工具操作账本条数。
 * @param turn - 当前 Mission 卡。
 * @returns 操作条数。
 */
export function operationCount(turn: ResearchTurn): number {
  return turn.operations.length
}

/**
 * 判断 Mission 是否已有可展示的交付/检查/验收/账本信息。
 * @param turn - 当前 Mission 卡。
 * @returns 是否展示证据区。
 */
export function hasEvidence(turn: ResearchTurn): boolean {
  return Boolean(turn.delivery || turn.checks.length || turn.acceptance || turn.operations.length)
}

/**
 * 读取最近 Run 的真实失败原因。
 * @param turn - 当前 Mission 卡。
 * @returns 失败原因；执行成功时为空串。
 */
export function runError(turn: ResearchTurn): string {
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
export function inspectJobId(turn: ResearchTurn): string {
  return turn.runs.find((run) => Boolean(run.job_id))?.job_id || ''
}

/**
 * 暴露 Mission 状态对应的中文文案。
 * @param status - Mission 状态编码。
 * @returns 中文状态。
 */
export function missionStatusText(status?: string): string {
  return (status && MISSION_STATUS_TEXT[status]) || '未知'
}

/**
 * 暴露 Mission 状态对应的标签颜色。
 * @param status - Mission 状态编码。
 * @returns 标签类型。
 */
export function missionStatusTag(
  status?: string,
): 'primary' | 'success' | 'warning' | 'danger' | 'info' {
  if (status === 'completed') return 'success'
  if (status === 'active') return 'warning'
  return 'info'
}

/**
 * 暴露 Run 阶段的中文文案。
 * @param phase - Run 阶段编码。
 * @returns 中文阶段。
 */
export function runPhaseText(phase?: string): string {
  return (phase && RUN_PHASE_TEXT[phase]) || '等待调度'
}

/**
 * 暴露 Run 阶段对应的标签颜色。
 * @param phase - Run 阶段编码。
 * @returns 标签类型。
 */
export function runPhaseTag(phase?: string): 'primary' | 'success' | 'warning' | 'danger' | 'info' {
  if (phase === 'succeeded') return 'success'
  if (phase === 'error' || phase === 'timeout') return 'danger'
  if (phase === 'cancelled') return 'info'
  return 'warning'
}

/**
 * 暴露交付状态对应的标签颜色。
 * @param status - 交付状态编码。
 * @returns 标签类型。
 */
export function deliveryStatusTag(
  status?: string,
): 'primary' | 'success' | 'warning' | 'danger' | 'info' {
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
export function deliveryStatusText(status?: string): string {
  return (status && DELIVERY_STATUS_TEXT[status]) || '未知'
}

/**
 * 暴露自检项的中文名称。
 * @param checkType - 检查类型编码。
 * @returns 中文检查项名称。
 */
export function checkLabel(checkType: string): string {
  return CHECK_LABELS[checkType] || checkType
}

/**
 * 暴露自检结果的中文文案。
 * @param outcome - 检查结论编码。
 * @returns 中文结论。
 */
export function checkOutcomeText(outcome?: string): string {
  return (outcome && CHECK_OUTCOME_TEXT[outcome]) || '未知'
}

/**
 * 暴露自检结论对应的标签颜色。
 * @param outcome - 检查结论编码。
 * @returns 标签类型。
 */
export function checkOutcomeTag(outcome?: string): 'success' | 'warning' | 'danger' | 'info' {
  if (outcome === 'pass') return 'success'
  if (outcome === 'fail') return 'danger'
  return 'warning'
}

/**
 * 暴露独立验收结论的中文文案。
 * @param outcome - 验收结论编码。
 * @returns 中文结论。
 */
export function acceptanceText(outcome?: string): string {
  return (outcome && CHECK_OUTCOME_TEXT[outcome]) || '待判定'
}

/**
 * 读取独立验收给出的判定理由。
 * @param turn - 当前 Mission 卡。
 * @returns 中文理由文本。
 */
export function acceptanceReason(turn: ResearchTurn): string {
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
export function acceptanceFindings(turn: ResearchTurn): string[] {
  return (turn.acceptance?.checks || []).flatMap((item) => item.findings || [])
}

/**
 * 读取暂停确认卡的通知正文（交付问题）。
 * @returns 中文提示。
 */
export function deliveryQuestion(): string {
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
export function missionTurn(view: ResearchMissionView, previous?: ResearchTurn): ResearchTurn {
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
export function buildConversation(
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
 * 把工作记忆事件载荷解析为步骤树；字段缺失或非法时返回 null。
 * @param data - SSE 事件载荷。
 * @returns 工作记忆快照或 null。
 */
export function parseWorkingMemory(data: Record<string, unknown>): ResearchWorkingMemory | null {
  const goal = typeof data.goal === 'string' ? data.goal : ''
  const rawSteps = Array.isArray(data.steps) ? data.steps : []
  const steps = rawSteps
    .filter(isRecord)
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
 * 复制调研报告文本到剪贴板并弹出结果提示。
 * @param text - 待复制的正文内容。
 * @returns 复制操作的 Promise。
 */
export function copyText(text: string): Promise<void> {
  return copyToClipboard(text)
}

/**
 * 将调研报告原文导出为本地 Markdown 文件下载。
 * @param text - 报告 Markdown 原文。
 * @param title - 用于生成文件名的主题词。
 */
export function downloadReport(text?: string, title?: string): void {
  if (!text) return
  const safeName = (title || 'market_research_report').replace(/[\\/:*?"<>|\s]+/g, '_').slice(0, 40)
  saveBlob(new Blob([text], { type: 'text/markdown;charset=utf-8' }), `${safeName}.md`)
}
