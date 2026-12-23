# 领域内核 (`domain`)

封装零外层框架依赖的纯业务规则、实体模型、权限边界、安全守卫、评测口径及端口契约。

| 目录 / 文件 | 职责 |
| --- | --- |
| `agent/` | 智能体公共契约、工具执行记录与沙箱工作区隔离枚举 |
| `ai/` | AI 层公共数据类型与 Provider 契约 |
| `interfaces/` | 领域层与基础设施层之间的稳定抽象端口与全局注册表 |
| `__init__.py` | 标识领域层包 |
| `access.py` | 纯函数权限判定规则：文档读/写/下载与经营指标可见性评估 |
| `agent_catalog.py` | 将业务角色编号映射为界面中文展示名称（`agent_display_name`） |
| `context_budget.py` | 上下文预算规划与 Token 估算纯函数（`ContextBudget`、`plan_sections`） |
| `disclosure_guard.py` | 越权信息外泄请求的领域拒绝策略（`refusal_for_disclosure_request`） |
| `entities.py` | 领域核心主体实体 `Principal` 定义 |
| `entry_gateway.py` | 统一入口网关领域值对象（`EntryRoute`、`EntryLayer`、`EntryFilters`、`EntryPlan`）、L0 硬规则拦截（`match_l0_rule`）与 L3 槽位校验（`validate_entry_slots`） |
| `entity_extraction.py` | 商品型号、业务编码（`YL-xx` / `GOV-xx`）与图表编号提取纯规则（`extract_entities`、`extract_exact_identifiers`） |
| `errors.py` | 领域异常定义：`DomainError` 与 `Denied` |
| `evaluation_comparison.py` | 按用例编号、定义摘要与分组归类两个评测批次的逐例差异（`pair_case_results`） |
| `evaluation_metrics.py` | 评测指标目录、Schema 序列化与嵌套指标抽取（`MetricSpec`、`catalog`、`extract`，RAG 检索仅含 Recall@8、MRR、nDCG@8） |
| `evaluation_modes.py` | 定义评测中心唯一允许的真实执行方式清单 `REAL_EVAL_MODES` |
| `knowledge_answer.py` | 内部证据不足时的通用术语有出处释义与业务凭据缺口提示（`resolve_evidence_gap`） |
| `memory.py` | 长期事实衰减评分排序（`rank_facts`）与会话摘要合并（`merge_digest`） |
| `observability.py` | 轻量运行期用量与成本累计器（`UsageAccumulator`、`estimate_cost_usd`、`record_llm_call`，已清理未使用的 `configure_pricing`/`inc`） |
| `passwords.py` | 口令强度策略校验与基于 `scrypt` 的抗碰撞哈希/核验 |
| `privacy.py` | 个人信息最小化脱敏纯函数 `redact` |
| `prompting.py` | 运行期与评测期共用的 Prompt 目录、模板渲染与变量校验（`PromptCatalog`、`PromptSpec`） |
| `question_context.py` | 判定问答对会话上下文、追问指代与实时业务资源的依赖（`extract_search_keyword` 等） |
| `rag_strategies.py` | RAG 可插拔默认领域策略：`RoundRobinEvidenceCompressor`（证据压缩打包）、`DeterministicAnswerVerifier`（确定性事实核验）与 `TopSlotCitationCompactor`（稀疏高编号引用前置重排） |
| `rag_verification.py` | RAG 专家核验、引文逐字/省略号匹配、时点与四则（含负数/连等/Markdown/LaTeX/中文运算符归一化）及未核验数字反馈校验规则 |
| `ranking.py` | 中文分词、结构感知切分、RRF 多轮证据融合与版本时效重排算法 |
| `research.py` | 市场调研多智能体状态枚举、来源工具集合（含文档与内部经营工具）、最小权限作用域、预算、任务规约（含 `context_brief`）、步骤签名与持久化工件（`step_signature`/`StepArtifact`）及句中换行展开 |
| `research_host.py` | 调研 Host 领域模型：`Mission`、`Run`、`MessageEnvelope` 及状态/策略枚举 |
| `roles.py` | 统一角色层级比较与系统管理员判定（`derive_role_level`、`is_system_admin`） |
| `telemetry.py` | 可配置遥测代理模块，解耦应用层与 `observability` 具体实现 |
| `text_guard.py` | 提示注入检测与非法控制字符清洗（`sanitize`、`detect_injection`） |
| `tool_result.py` | 跨层共享的工具执行回执值对象 `ToolOutcome`（含 `unknown` 终态、`attempts`、`idempotency_key`）与确定性业务幂等键生成 `build_business_idempotency_key` |
| `trace_activity.py` | 将 Agent 业务操作映射为 OpenInference 活动分类（`activity_category`） |
| `trace_diagnostic.py` | 定义封闭的执行诊断故障码分类与中文说明目录 `CATALOG` |
| `url_guard.py` | 公网 URL 与 SSRF 安全边界校验纯规则（`validate_public_http_url`、`resolve_public_http_target`） |
