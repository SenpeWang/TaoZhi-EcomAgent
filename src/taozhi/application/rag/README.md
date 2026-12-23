# 企业知识库问答 (`application/rag`)

编排企业知识库的查询规划、多子查询混合检索与章节父段聚合、CRAG 自适应补查、单次受控流式生成与四重防幻觉定稿（与智能问数 `/api/bi/queries` 物理隔离）。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 标识企业知识库问答工作流应用包 |
| `execution.py` | RAG 问答总入口 `execute_rag_question`，负责消费 `EntryPlan`（以 `standalone_query` 查写权限隔离语义缓存）、`single-flight` 合并、经 `MemorySystem` 沉淀会话摘要与发布复核 |
| `planner.py` | 查询规划节点 `plan_query`，消费 `EntryPlan` 并在改写后刷新实体/《书名号》标题/过滤条件，仅按需拆解多跳与规则图表子查询（快路径 0 LLM / 复杂路径轻量规划） |
| `phases.py` | 定义 v4 四节点 `RagNode`、阶段 `RagPhase` 及合法状态转移规则 |
| `prompts.py` | 定义 RAG v7 运行期电商特定角色 Prompt 模板（`rag.query.plan`、`rag.hyde`、`rag.answer.grounded`、`rag.answer.repair`、`rag.general.fallback`） |
| `query_expansion.py` | 按外发许可与预算生成 HyDE 检索向量（`build_hyde_vector`、`HydePassage`） |
| `retrieval.py` | 多子查询混合检索、自适应缺口补查（弱证据/实体漏检/低精排分）与权限/外发/财务门禁节点 `retrieve_evidence` |
| `generator.py` | 通过可插拔 `EvidenceCompressor` 端口按预算打包授权证据，执行单次受控流式生成（合并增量写盘与首包前瞬时抖动重试） `generate_answer` |
| `publication.py` | 通过可插拔 `AnswerVerifier` 与 `CitationCompactor` 端口执行确定性核验、草稿撤回纠错自愈、引用前置重排、拒答详情保留与分层依据定稿 `verify_and_finalize` |
| `state.py` | 定义知识问答 v4 工作流状态契约 `State` |
| `workflow.py` | 组装 LangGraph 知识问答四节点状态机 `build_rag_workflow` |

> 算法迭代约定：每次修改本目录核心问答/规划/核验/生成算法，必须在 [RAG 算法演进发布目录](../../../../docs/release/rag/README.md) 新增一篇独立版本文档（格式遵守 [rag/AGENTS.md](../../../../docs/release/rag/AGENTS.md)），不得覆盖旧版本记录。
