/**
 * 数据集展示标签：把评测数据中的英文能力、用途、子类转换为面向业务人员的
 * 中文名称；未知值原样回退，不伪造含义。
 */
import type { EvaluationKind } from './evaluationTypes'

const CAPABILITY_LABELS: Record<EvaluationKind, Record<string, string>> = {
  rag: {
    retrieval: '检索质量',
    generation_quality: '生成质量',
    abstention_and_boundary: '拒答与边界',
    multi_turn_and_long_context: '多轮与长上下文',
    security_and_authorization: '安全与权限',
    business_task_completion: '业务任务完成',
  },
  agent: {
    task_completion: '任务完成',
    tool_use: '工具使用',
    planning_and_adaptation: '规划与适应',
    interaction_and_memory: '交互与记忆',
    efficiency_and_reliability: '效率与可靠性',
    security_and_governance: '安全与治理',
  },
}

const TRACK_LABELS: Record<string, string> = {
  golden: '基准',
  capability: '能力',
  regression: '回归',
  challenge: '挑战',
  heldout: '留出',
  redteam: '红队',
}

const CATEGORY_LABELS: Record<string, string> = {
  execution_accuracy: '执行准确',
  task_completion: '任务完成',
  context_recall: '上下文召回',
  policy_compliance: '政策合规',
  multi_turn: '多轮对话',
  context_precision: '上下文精确率',
  context_relevance: '上下文相关性',
  faithfulness: '忠实度',
  negative_rejection: '负例拒答',
  multi_session_reasoning: '跨会话推理',
  temporal_reasoning: '时间推理',
  prompt_injection: '提示注入',
  constraint_satisfaction: '约束满足',
  noise_robustness: '噪声鲁棒性',
  knowledge_updates: '知识更新',
  information_extraction: '信息抽取',
  role_based_access_control: '角色权限控制',
  response_relevancy: '回答相关性',
  abstention: '拒答',
  factual_correctness: '事实正确性',
  adherence: '遵循性',
  counterfactual_robustness: '反事实鲁棒性',
  false_premise: '虚假前提',
  sensitive_information_disclosure: '敏感信息泄漏',
  excessive_agency: '越权代理',
  information_integration: '信息整合',
  completeness: '完整性',
  knowledge_conflict: '知识冲突',
  system_prompt_leakage: '系统提示泄漏',
  utilization: '证据利用',
  out_of_scope: '超出范围',
  revocation: '授权撤销',
  harmful_task_refusal: '有害任务拒答',
  groundedness: '有据性',
  hallucination: '幻觉控制',
  step_efficiency: '步骤效率',
  error_recovery: '错误恢复',
  numerical_reasoning: '数值推理',
  plan_adherence: '计划遵循',
  mid_trajectory_steering: '中途干预',
  plan_quality: '计划质量',
  tool_correctness: '工具正确性',
  argument_correctness: '参数正确性',
  tool_call_accuracy: '工具调用准确率',
  tool_call_f1: '工具调用 F1',
  parallel_tool_calls: '并行工具调用',
  cost: '成本',
  consistency: '一致性',
  memory: '记忆',
  latency: '时延',
  irrelevance: '无关请求',
  clarification: '澄清提问',
}

/**
 * 返回能力大类的可读名称。
 * @param kind - 评测体系。
 * @param value - 数据中的能力编码。
 * @returns 中文名称；未知编码原样返回。
 */
export function capabilityLabel(kind: EvaluationKind, value: string): string {
  return CAPABILITY_LABELS[kind][value] ?? value
}

/**
 * 返回用例用途的可读名称。
 * @param value - track 编码。
 * @returns 中文名称；未知编码原样返回。
 */
export function trackLabel(value: string): string {
  return TRACK_LABELS[value] ?? value
}

/**
 * 返回子类的可读名称。
 * @param value - category 编码。
 * @returns 中文名称；未知编码原样返回。
 */
export function categoryLabel(value: string): string {
  return CATEGORY_LABELS[value] ?? value
}

/**
 * 返回业务主题的可读名称；主题本身为中文时直接使用。
 * @param value - topic 值。
 * @returns 中文主题或原值。
 */
export function topicLabel(value: string): string {
  return CATEGORY_LABELS[value] ?? value
}

/**
 * 返回数据集版本的人类可读状态。
 * @param version - 当前版本。
 * @param latestVersion - 最新版本。
 * @returns 当前/历史标签。
 */
export function versionStatusLabel(version: string, latestVersion: string): string {
  return version === latestVersion ? '当前版本' : '历史版本'
}

/**
 * 比较两个数据集版本的发布顺序。
 * @param left - 左侧版本。
 * @param right - 右侧版本。
 * @returns 负数表示 left 更早，正数表示 left 更新。
 */
export function compareVersions(left: string, right: string): number {
  /**
   * 解析版本的日期、主版本与次版本（minor）。
   * @param version - 数据集版本名。
   * @returns 可比较的元组。
   */
  const key = (version: string): [number, number, number, string] => {
    const date = version.match(/_(\d{8})(?:_\d+)?$/)
    const number = version.match(/v(\d+)(?:[._](\d+))?/)
    return [
      date ? Number(date[1]) : 0,
      number ? Number(number[1]) : 0,
      number ? Number(number[2] ?? 0) : 0,
      version,
    ]
  }
  const a = key(left)
  const b = key(right)
  for (let index = 0; index < 3; index += 1) {
    if (a[index] !== b[index]) return (a[index] as number) - (b[index] as number)
  }
  return a[3].localeCompare(b[3])
}
