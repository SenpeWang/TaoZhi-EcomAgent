# 接口 DTO 模型 (`interface/schemas`)

定义接口层输入校验与只读投影响应的 Pydantic 模型，显式隔离敏感字段与模型/提示词原文。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 标识接口层 DTO 模型包 |
| `admin.py` | 用户创建/变更、任职调整与组织架构请求模型（`NewUser`、`UserChange`、`Membership`、`Org`、`OrgChange`） |
| `auth.py` | 登录与口令修改请求模型（`Login`、`Password`） |
| `common.py` | 通用请求基类 `Input` 与审批决断模型 `Decision` |
| `document.py` | 文档创建、修订、密级策略与单文档授权请求模型（`Doc`、`EditDoc`、`DocPolicy`、`Grant`） |
| `entry.py` | 跨入口统一网关请求模型（`EntryMessageInput`） |
| `evaluation.py` | 评测中心请求与投影模型：数据集状态（`UpdateDatasetStatusInput`）、数据集差异、算法版本、基线、批次（含操作人/发起人展示名与用户名投影）、回归矩阵、分面统计、快照、指标目录与评测任务 |
| `research.py` | 调研 Host 接口请求模型：`ResearchMessageInput` 与 `ResearchConversationInput` |
| `task.py` | 智能问答提交（`Question`）与直接工具调用（`Tool`）请求模型 |
| `trace.py` | 轨迹中心只读分页投影模型（`Trace`、`TraceDetail`、`TraceRun`、`TraceSpan`、`TraceDiagnostic` 等） |
