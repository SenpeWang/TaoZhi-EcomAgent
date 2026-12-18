# 淘智核心包 (`taozhi`)

淘智企业智能体平台的核心 Python 包，采用 Domain / Application / Infrastructure / Interface 四层架构组织业务规则、用例编排、外部适配与服务入口。

| 目录 / 文件 | 职责 |
| --- | --- |
| `__init__.py` | 声明 `taozhi` 包版本与根模块标识 |
| `config.py` | 全局运行配置与环境文件加载中心（`Settings`、`Config`、`load_env`、`load_config`、`sensenova-6.9-flash` 默认模型、思考开关、证据预算、MinerU 解析与 Worker 并发配置） |
| `domain/` | 领域内核：实体、权限规则、口令策略、文本与 URL 守卫、评测口径、Agent 契约与模型/Agent 运行时抽象端口 |
| `application/` | 应用编排层：RAG 问答、ChatBI、多智能体市场调研、文档管理、记忆与评测执行 |
| `infrastructure/` | 基础设施层：PostgreSQL 持久化、AI 模型网关、Agent 运行内核、检索知识库、MCP、记忆库、可观测性与外部工具 |
| `interface/` | 接口层：FastAPI 应用装配、鉴权中间件、组合根、路由、DTO 模型与异步 Worker 守护进程 |
