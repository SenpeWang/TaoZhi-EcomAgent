import { isRecord, type JsonRecord } from './response.ts'

/** 调研 Host 线程事件类型，与后端 research_events.event_type 一一对应。 */
export type ResearchEventType =
  | 'stage'
  | 'result_delta'
  | 'working_memory'
  | 'message'
  | 'delivery'
  | 'acceptance'
  | 'run_state'
  | 'mission_state'

/** 单条调研事件：type 为事件名，eventId 为持久事件游标，data 为事件载荷。 */
export interface ResearchStreamEvent {
  type: ResearchEventType
  eventId: number
  data: JsonRecord
}

/** 订阅回调：逐条事件、连接恢复与断线通知。 */
export interface ResearchStreamHandlers {
  onEvent: (event: ResearchStreamEvent) => void
  onOpen?: () => void
  onError?: () => void
}

/** 订阅选项：after 为起始游标（不含该事件），断线重连后从最大游标续读。 */
export interface ResearchStreamOptions extends ResearchStreamHandlers {
  after?: number
}

/** 订阅句柄：close 关闭连接，cursor 返回已消费到的最大事件编号。 */
export interface ResearchStreamHandle {
  close: () => number
  cursor: () => number
}

const EVENT_TYPES: ResearchEventType[] = [
  'stage',
  'result_delta',
  'working_memory',
  'message',
  'delivery',
  'acceptance',
  'run_state',
  'mission_state',
]

/**
 * 读取单条 SSE 消息的事件编号：优先使用 data.event_id，其次使用浏览器记录的 Last-Event-ID。
 * @param data - 已解析的事件载荷。
 * @param event - 原生 SSE 消息事件。
 * @param fallback - 两者都不可用时的兜底游标。
 * @returns 可续读的事件编号。
 */
function eventIdOf(data: JsonRecord, event: MessageEvent<string>, fallback: number): number {
  const fromData = typeof data.event_id === 'number' ? data.event_id : Number.NaN
  if (Number.isSafeInteger(fromData) && fromData > 0) return fromData
  const fromFrame = Number(event.lastEventId)
  return Number.isSafeInteger(fromFrame) && fromFrame > 0 ? fromFrame : fallback
}

/**
 * 订阅调研线程的 SSE 事件流，按持久事件编号去重并支持断线续读。
 *
 * 浏览器 EventSource 在断线重连时会携带 Last-Event-ID，后端取它与 after 的较大值，
 * 因此重连不会重复投递已消费事件；句柄的 cursor 供显式重新连接时续读。
 * @param threadId - Router 或 Worker 线程编号。
 * @param options - 起始游标与事件回调。
 * @returns 可关闭并读取游标的订阅句柄。
 */
export function openResearchThreadStream(
  threadId: string,
  options: ResearchStreamOptions,
): ResearchStreamHandle {
  let cursor = Math.max(0, Math.floor(options.after ?? 0))
  let closed = false
  let errorNotified = false
  const source = new EventSource(
    `/api/research/threads/${encodeURIComponent(threadId)}/events?after=${cursor}`,
  )

  /**
   * 关闭连接并返回已消费游标，供重新订阅时从该位置续读。
   * @returns 已消费的最大事件编号。
   */
  function close(): number {
    if (!closed) {
      closed = true
      source.close()
    }
    return cursor
  }

  /**
   * 解析一帧 SSE 消息并投递，重复或畸形消息直接丢弃。
   * @param type - 已注册的事件名。
   * @param raw - 原生 SSE 消息事件。
   */
  function deliver(type: ResearchEventType, raw: Event): void {
    if (closed) return
    const event = raw as MessageEvent<string>
    let data: unknown
    try {
      data = JSON.parse(event.data)
    } catch {
      return
    }
    if (!isRecord(data)) return
    const eventId = eventIdOf(data, event, cursor)
    if (eventId <= cursor) return
    cursor = eventId
    options.onEvent({ type, eventId, data })
  }

  /**
   * 读取当前已消费游标，供显式重新连接时续读。
   * @returns 已消费的最大事件编号。
   */
  function currentCursor(): number {
    return cursor
  }

  /**
   * 把 EventSource 推送的消息转投给订阅者，事件名即调研事件类型。
   * @param event - 原生 SSE 消息事件。
   */
  function forward(event: Event): void {
    const type = event.type as ResearchEventType
    if (!EVENT_TYPES.includes(type)) return
    deliver(type, event)
  }

  /** 连接建立或重连成功时清除断线标记。 */
  function handleOpen(): void {
    errorNotified = false
    options.onOpen?.()
  }

  /** 首次断线时通知订阅者，后续由 EventSource 自动重连并携带 Last-Event-ID。 */
  function handleError(): void {
    if (closed || errorNotified) return
    errorNotified = true
    options.onError?.()
  }

  for (const type of EVENT_TYPES) {
    source.addEventListener(type, forward)
  }
  source.onopen = handleOpen
  source.onerror = handleError
  return { close, cursor: currentCursor }
}
