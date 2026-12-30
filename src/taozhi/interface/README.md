# 接口与运行入口层 (`interface`)

负责 FastAPI HTTP 应用装配、会话鉴权与 CSRF 防护、全局依赖组合根、分领域路由、DTO 模型与异步 Worker 守护进程。

| 目录 / 文件 | 职责 |
| --- | --- |
| `routers/` | 分领域 FastAPI HTTP 路由集合 |
| `schemas/` | 接口层请求与响应 Pydantic DTO 模型 |
| `__init__.py` | 标识 FastAPI 接口适配层与 Worker 守护进程包 |
| `api.py` | FastAPI 应用装配入口 `app`：安全响应头、统一异常映射、分领域及统一入口 `/api/entry/messages` 路由注册与前端 SPA 托管 |
| `auth.py` | Cookie 会话认证、动态 Cookie 名称解析、登录防爆破限流与双 Submit Cookie CSRF 校验（查询委托 `auth_repo`） |
| `container.py` | 全局组合根 `bootstrap_runtime`，按领域隔离构造并注入基础设施适配器与运行期端口（含 `AgentRuntime`、`ModelRuntime`、`MemorySystem` 与五类 Store） |
| `worker.py` | 后台异步任务守护进程：队列认领、租约续期、心跳、过期任务回收重入队（`sweep`）、优雅停机与任务分发执行 |
