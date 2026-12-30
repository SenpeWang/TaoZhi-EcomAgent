# HTTP 路由集合 (`interface/routers`)

按业务领域拆分 FastAPI 路由端点，负责参数校验、身份注入、幂等键传递、SSE 流式推送与调用应用服务。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 标识 FastAPI 分领域 HTTP 路由集合包 |
| `admin.py` | `/api/organizations`、`/api/users` 与 `/api/approvals` 组织、账号及双人复核审批路由 |
| `auth.py` | `/api/auth/*` 用户登录、当前身份查询、退出与口令修改路由 |
| `documents.py` | `/api/documents*` 文档查询、上传、版本/切片、策略变更、授权及原件下载路由 |
| `entry.py` | `/api/entry/messages` 跨入口统一网关路由，单次解析并分发至 RAG / BI / Research |
| `evaluations.py` | `/api/evaluations/*` 数据集版本与 `/datasets/diff`、`/datasets/{id}/status`、算法版本、基线（含 `EvaluationBaseline` 响应模型强契约）、`/runs/matrix`、`/runs/{run_id}/facets`、快照及支持 `Idempotency-Key` 的评测触发/取消路由 |
| `research.py` | `/api/research/*` 调研 Host 会话消息、Mission 状态、停止与 SSE 事件流路由 |
| `system.py` | `/api/health`、`/api/info`、`/api/system/status`、`/api/audit`、工作台概览、经营看板与知识图谱路由 |
| `tasks.py` | `/api/tasks*`（支持 `Idempotency-Key` 提交、控制流、SSE 断线重连推送及 5s 鉴权节流）与 `/api/tools` 工具路由 |
| `traces.py` | `/api/traces*` 成员可见提问记录、管理员发起人筛选、执行 Run、Span 与活动流路由 |
