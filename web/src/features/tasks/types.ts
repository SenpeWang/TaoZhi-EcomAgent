/**
 * 回答引用的文档片段。
 * chunk_id、document_id 定位来源，version 为引用版本，quote 为原文摘录，
 * cited 表示该引用是否在答复中被引用，page 为页码。
 */
interface Citation {
  chunk_id: string
  document_id: string
  title: string
  version: number
  quote: string
  mime_type?: string
  cited?: boolean
  page?: number | null
}

/**
 * 知识问答的输入参数。
 * node_id 为检索范围；allow_external、allow_public_reference、allow_general_knowledge
 * 分别控制外发调用、公开来源引用与通用知识补充；require_review 表示答复需要审核；
 * conversation_id 用于多轮追问时绑定所属会话。
 */
export interface KnowledgeQuestion {
  question: string
  node_id: string
  conversation_id?: string
  allow_external: boolean
  allow_public_reference: boolean
  allow_general_knowledge: boolean
  require_review: boolean
}

/**
 * 调研任务采集的货源平台状态。
 * state、state_label 为采集状态及其中文名称；items_count 为采集条数；
 * brief 为平台摘要；error 为失败原因。
 */
interface ResearchPlatform {
  name: string
  label: string
  state: string
  state_label: string
  error?: string
  brief?: string
  items_count: number
}

/**
 * 调研子智能体的执行记录。
 * role、display_name、agent_type、model_tier 为分工与模型档位；
 * status 为执行状态；decision_reason、summary 为决策与产出摘要；
 * elapsed 为耗时（秒）；artifacts 为产物路径。
 */
interface ResearchSubagent {
  id: string
  role: string
  display_name: string
  task_id?: string
  agent_type?: string
  model_tier?: string
  status: string
  decision_reason?: string
  summary?: string
  elapsed?: number
  artifacts?: string[]
}

/**
 * 调研任务板条目。
 * task_key 为任务编号，role 为分工角色，status 为状态，revision 用于并发更新；
 * owner_agent 为承接智能体；brief 为任务说明；result 为执行结果；comments 为评论。
 */
interface ResearchTaskBoardItem {
  id: string
  task_key: string
  role: string
  status: string
  revision: number
  owner_agent?: string | null
  brief?: {
    goal?: string
    output_format?: string
    source_guidance?: string
    boundaries?: string
    model_tier?: string
  }
  result?: {
    summary?: string
    status?: string
    elapsed?: number
    model_tier?: string
    gaps?: string[]
  } | null
  error?: string
}

/**
 * 任务产出的完整结果。
 * answer、answer_basis 为答复与答复依据类型；guidance、outline 为写作指引与提纲；
 * platforms、subagents、research_tasks、citations、public_sources 等字段随任务类型出现；
 * elapsed 与 model_calls 为耗时（秒）与模型调用次数。
 */
export interface TaskResult {
  answer?: string
  answer_basis?:
    | 'internal_evidence'
    | 'business_snapshot'
    | 'source_excerpt'
    | 'public_reference'
    | 'general_knowledge'
    | 'insufficient_evidence'
  guidance?: string
  public_sources?: { title: string; url: string }[]
  cache_hit?: boolean
  data?: unknown
  report?: string
  keyword?: string
  outline?: string[]
  platforms?: ResearchPlatform[]
  subagents?: ResearchSubagent[]
  research_tasks?: ResearchTaskBoardItem[]
  artifacts?: string[]
  elapsed?: number
  model_calls?: number
  specialists?: { name: string; display_name: string; count: number }[]
  missing?: string[]
  citations?: Citation[]
}

/**
 * 任务阶段事件。
 * stage 为阶段编码，progress 为进度百分比，status 为状态，created_at 为发生时间。
 */
export interface TaskEventItem {
  id: number
  stage: string
  progress: number
  status: string
  created_at?: string | null
}

/** 工作记忆步骤状态：待办、进行中、已完成。 */
export type ResearchTaskStepStatus = 'pending' | 'in_progress' | 'completed'

/** 工作记忆步骤：编号、标题、状态与备注。 */
export interface ResearchTaskStep {
  id: number
  title: string
  status: ResearchTaskStepStatus
  notes: string
}

/** 调研工作记忆快照：目标与步骤清单，由 working_memory 事件推送。 */
export interface ResearchWorkingMemory {
  goal: string
  steps: ResearchTaskStep[]
  turn?: number
}

/**
 * 用户对已完成知识问答提交的反馈记录。
 * rating 为 helpful 或 unhelpful；reason、comment 为具体反馈标签与说明。
 */
export interface TaskFeedback {
  id?: string
  job_id?: string
  rating: 'helpful' | 'unhelpful'
  reason: string
  comment: string
  updated_at?: string | null
}

/**
 * 提交问答反馈的请求载荷。
 */
export interface FeedbackPayload {
  rating: 'helpful' | 'unhelpful'
  reason: string
  comment: string
}

/**
 * 任务列表与详情的记录。
 * kind 为任务类型，question 为原始提问；state、stage、progress 为执行状态；
 * input_level 与 node_id 为输入密级及归属部门；result 为产出结果；
 * feedback 为当前用户的反馈状态；restricted 表示是否受限；can_review、can_cancel 为可执行操作。
 */
export interface Task {
  id: string
  question: string
  kind: string
  state: string
  stage: string
  progress: number
  created_at: string
  finished_at?: string | null
  error?: string | null
  input_level: number
  node_id: string
  owner_id: string
  conversation_id?: string
  result?: TaskResult | null
  feedback?: TaskFeedback | null
  restricted: boolean
  can_review: boolean
  can_cancel: boolean
  events?: TaskEventItem[]
}

/**
 * 调研会话摘要，对应 GET /api/research/conversations 的列表项。
 * conversation_id 为会话编号；title 为最近 Mission 标题；missions 为会话内 Mission 数量；
 * latest_status 为最近 Mission 状态；updated_at 为最近更新时间。
 */
export interface ResearchConversationSummary {
  conversation_id: string
  title: string
  missions: number
  latest_status: string
  updated_at: string
}

/**
 * 调研 Mission，对应 research_missions 表行。
 * 记录原始诉求、授权、策略与生命周期状态（active/completed/stopped）。
 */
export interface ResearchMission {
  id: string
  router_thread_id: string
  conversation_id: string
  tenant_id: string
  owner_id: string
  title: string
  original_request: string
  authorization_refs?: Record<string, unknown>
  policy?: Record<string, unknown>
  mandate_scope?: string
  parent_mission_id?: string | null
  status: string
  created_at?: string
  updated_at?: string
  completed_at?: string | null
  stopped_at?: string | null
}

/**
 * 一次调研 Run（执行尝试），阶段为
 * queued/submitted/running/succeeded/error/timeout/cancelled/interrupted。
 */
export interface ResearchRun {
  id: string
  thread_id: string
  mission_id: string | null
  request?: Record<string, unknown>
  phase: string
  attempt?: number
  job_id?: string
  created_at?: string
  started_at?: string | null
  finished_at?: string | null
  error?: string
}

/**
 * 调研线程内的消息信封；source 区分用户/Router，purpose 表示请求或追问用途。
 */
export interface ResearchMessage {
  id: string
  source: string
  purpose: string
  content: string
  target_thread_id?: string
  target_mission_id?: string | null
  routing_status?: string
  created_at?: string
}

/**
 * Worker 交付：status 为 progress/ready/blocked/failed；
 * report_text 为报告正文；self_check 为自检摘要；
 * question_id 非空表示等待用户确认交付。
 */
export interface ResearchDelivery {
  id: string
  mission_id: string
  run_id: string
  revision: string
  status: string
  summary: string
  report_text: string
  report_sha256?: string
  self_check: { check: string; outcome: string }[]
  question_id?: string | null
  created_at?: string
}

/**
 * 通用检查回执；check_type 为检查类型，outcome 为 pass/fail/unknown。
 */
export interface ResearchCheck {
  id: string
  mission_id: string
  run_id: string | null
  check_type: string
  subject?: string
  outcome: string
  coverage?: Record<string, unknown>
  created_at?: string
}

/**
 * 独立验收回执；outcome 为 pass/fail/unknown，checks 内保存理由与逐项发现。
 */
export interface ResearchAcceptance {
  id: string
  mission_id: string
  delivery_id: string
  delivery_revision: string
  reviewer_role?: string
  outcome: string
  checks?: { reason?: string; findings?: string[] }[]
  created_at?: string
}

/**
 * 工具操作账本；记录 tool_name、outcome、data_count 与来源链接。
 */
export interface ResearchOperation {
  id: string
  mission_id: string
  run_id: string
  operation_type?: string
  tool_name: string
  request_sha256?: string
  arguments?: Record<string, unknown>
  outcome: string
  data_count: number
  result_ref?: string
  source_urls?: string[]
  created_at?: string
}

/**
 * Mission 卡完整视图，对应 GET /api/research/missions/{mission_id}。
 */
export interface ResearchMissionView {
  mission: ResearchMission
  runs: ResearchRun[]
  messages: ResearchMessage[]
  delivery: ResearchDelivery | null
  checks: ResearchCheck[]
  acceptance: ResearchAcceptance | null
  operations: ResearchOperation[]
}

/**
 * 会话详情，对应 GET /api/research/conversations/{conversation_id}。
 * missions 为 Mission 行，missions_view 为每张 Mission 卡的完整视图。
 */
export interface ResearchConversationDetail {
  conversation_id: string
  missions: ResearchMission[]
  missions_view: ResearchMissionView[]
}

/**
 * 新建会话的返回，conversation_id 为逻辑会话编号，title 为标题。
 */
export interface ResearchConversationCreated {
  conversation_id: string
  title: string
}

/**
 * 提交用户消息的返回：会话、Router 线程、Router Run 与新消息身份。
 */
export interface ResearchMessageReceipt {
  conversation_id: string
  thread_id: string
  run_id: string
  message_id: string
}
