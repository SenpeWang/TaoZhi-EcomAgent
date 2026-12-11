import type { Ref } from 'vue'
import {
  openResearchThreadStream,
  type ResearchStreamEvent,
  type ResearchStreamHandle,
} from '../../shared/researchStream'
import {
  clampProgress,
  isTerminalPhase,
  parseWorkingMemory,
  type MissionStreamState,
  type PendingTurn,
  type ResearchTurn,
} from './researchChatHelpers'

/** 调研会话 SSE 订阅管理所需的外部上下文。 */
export interface ResearchStreamsOptions {
  turns: Ref<ResearchTurn[]>
  pendingTurn: Ref<PendingTurn | null>
  getConversationVersion: () => number
  scheduleRefresh: (version: number) => void
  settlePending: (version: number) => Promise<void>
  scrollToBottom: (force?: boolean) => void
}

/**
 * 管理调研会话的 Router 与 Mission Worker SSE 事件流，维护游标续读与断线状态。
 * @param options - 会话状态引用与刷新/滚动回调。
 * @returns 打开、同步、重连与重置 SSE 订阅的控制方法。
 */
export function useResearchStreams(options: ResearchStreamsOptions) {
  const {
    turns,
    pendingTurn,
    getConversationVersion,
    scheduleRefresh,
    settlePending,
    scrollToBottom,
  } = options

  let routerThread = ''
  let routerStream: ResearchStreamHandle | null = null
  const routerCursors = new Map<string, number>()
  const missionStreams = new Map<string, MissionStreamState>()
  const missionCursors = new Map<string, number>()

  /** 关闭 Router 线程订阅并保留游标，供重新进入会话时续读。 */
  function closeRouterStream(): void {
    if (routerStream) {
      if (routerThread) routerCursors.set(routerThread, routerStream.close())
      else routerStream.close()
      routerStream = null
    }
    routerThread = ''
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

  /** 清空全部 Router 与 Worker 流订阅及游标缓存。 */
  function resetStreams(): void {
    closeRouterStream()
    routerCursors.clear()
    for (const missionId of [...missionStreams.keys()]) closeMissionStream(missionId)
    missionCursors.clear()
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
   * 处理 Router 线程事件：派工完成或路由问题出现时刷新会话并结束等待态。
   * @param event - Router 线程事件。
   */
  function handleRouterEvent(event: ResearchStreamEvent): void {
    const version = getConversationVersion()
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
        scheduleRefresh(getConversationVersion())
      }
    } else {
      scheduleRefresh(getConversationVersion())
    }
    scrollToBottom(false)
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

  /** 让 Mission 卡订阅与当前会话状态保持一致：进行中订阅，其它关闭。 */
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
   * 手动重连进行中 Mission 的事件流，从已消费游标续读。
   * @param turn - 当前 Mission 卡。
   */
  function reconnectMissionStream(turn: ResearchTurn): void {
    closeMissionStream(turn.id)
    openMissionStream(turn)
  }

  return {
    openRouterStream,
    syncMissionStreams,
    reconnectMissionStream,
    resetStreams,
  }
}
