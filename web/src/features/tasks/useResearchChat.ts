import { computed, nextTick, onMounted, onUnmounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import type { ApiClient, Items } from '../../shared/apiTypes'
import { errorMessage } from '../../shared/http'
import type {
  ResearchConversationCreated,
  ResearchConversationDetail,
  ResearchConversationSummary,
  ResearchMessageReceipt,
} from './types'
import {
  buildConversation,
  isMissingConversation,
  requestId,
  type NoticeItem,
  type PendingTurn,
  type ResearchTurn,
} from './researchChatHelpers'
import { useResearchStreams } from './useResearchStreams'

const STORAGE_ACTIVE_KEY = 'ecom_active_research_conv'
const POLL_INTERVAL_MS = 2500
const PENDING_TIMEOUT_MS = 45000

/**
 * 选品调研对话工作区组合式函数，维护会话列表、SSE 订阅、轮询与任务干预动作。
 * @param api - 后端接口请求函数。
 * @returns 选品调研对话区所需响应式状态与交互方法。
 */
export function useResearchChat(api: ApiClient) {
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
   * 返回当前会话版本号，供异步订阅回调判断响应是否仍有效。
   * @returns 当前会话版本号。
   */
  function getConversationVersion(): number {
    return conversationVersion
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

  const { openRouterStream, syncMissionStreams, reconnectMissionStream, resetStreams } =
    useResearchStreams({
      turns,
      pendingTurn,
      getConversationVersion,
      scheduleRefresh,
      settlePending,
      scrollToBottom,
    })

  /** 切换会话时停止本视图的全部网络订阅，并使在途响应失效。 */
  function leaveConversation(): void {
    conversationVersion++
    pendingTurn.value = null
    notices.value = []
    resetStreams()
    if (refreshHandle !== null) {
      window.clearTimeout(refreshHandle)
      refreshHandle = null
    }
  }

  /**
   * 切换指定轮次思考过程的展开/折叠状态。
   * @param turnId - 轮次任务标识。
   */
  function toggleThinking(turnId: string): void {
    thinkingCollapsed.value[turnId] = !thinkingCollapsed.value[turnId]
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
   * 打开工具操作账本抽屉。
   * @param turn - 当前 Mission 卡。
   */
  function openOperations(turn: ResearchTurn): void {
    operationsDrawer.missionId = turn.id
    operationsDrawer.open = true
  }

  /**
   * 判断会话中是否已经出现本次提问对应的 Mission 或追问消息。
   * @param prompt - 本次提交的原始问题。
   * @returns 是否已落库。
   */
  function conversationContainsPrompt(prompt: string): boolean {
    const text = prompt.trim()
    if (!text) return false
    return turns.value.some(
      (turn) => turn.question.trim() === text || turn.followups.includes(text),
    )
  }

  /** 把会话侧栏里当前会话的摘要同步为最新 Mission 状态。 */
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
      detail = await api<ResearchConversationDetail>(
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

  /** 拉取历史调研会话列表，并恢复上次打开的会话。 */
  async function loadConversations(): Promise<void> {
    const version = conversationVersion
    try {
      const res = await api<Items<ResearchConversationSummary>>('/research/conversations')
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

  /** 新建一个调研会话并清空当前对话区；真实会话在首条消息提交时创建。 */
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

  /** 归档 Router 路由问题，避免新一轮提问覆盖历史提示。 */
  function archivePendingNotice(): void {
    const pending = pendingTurn.value
    if (pending?.note) notices.value.push({ id: requestId(), text: pending.note })
    pendingTurn.value = null
  }

  /** 发送用户提问：首条消息先建会话，再提交给 Router 派工。 */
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
        const created = await api<ResearchConversationCreated>('/research/conversations', 'POST', {
          title: prompt.slice(0, 60),
        })
        if (version !== conversationVersion) return
        activeConvId.value = created.conversation_id
        localStorage.setItem(STORAGE_ACTIVE_KEY, created.conversation_id)
      }
      const receipt = await api<ResearchMessageReceipt>(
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
      await api(`/research/missions/${encodeURIComponent(missionId)}/messages`, 'POST', {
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
      await api(`/research/missions/${encodeURIComponent(turn.id)}/stop`, 'POST')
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

  /** 轮询等待中的提问：Router 尚未落库时兜底刷新，超时后结束等待。 */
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

  return {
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
  }
}
