# 企业知识库问答 (`application/rag`)

编排企业知识库的受控检索、HyDE 查询扩展、多专职专家并发核验与权限合规答复发布。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 标识企业知识库问答工作流应用包 |
| `execution.py` | 问答任务总入口 `process_question_job`，调度 RAG 或 ChatBI 并检查语义缓存与发布权限 |
| `intent.py` | 实现问题意图路由与专职专家选择节点 `route_question` |
| `phases.py` | 定义知识问答节点 `RagNode`、阶段 `RagPhase` 及合法状态转移规则 |
| `prompts.py` | 定义 RAG 运行期使用的 Prompt 模板目录 |
| `publication.py` | 按授权原文、已核验结论或公开参考生成并定稿答复（`draft_answer`、`finalize_answer`） |
| `query_expansion.py` | 按外发许可与预算生成 HyDE 检索向量（`build_hyde_vector`、`HydePassage`） |
| `retrieval.py` | 实现授权前置检索、单次补查、证据门禁与实时业务数据拉取（`retrieve`、`fetch_live_data`） |
| `specialists.py` | 实现多专家并发推理与事实/数字/引文核验（`run_specialists`、`ground_findings`） |
| `state.py` | 定义知识问答工作流状态契约 `State` |
| `workflow.py` | 组装 LangGraph 知识问答状态机 `build_rag_workflow` |
