# 公共组件与基础设施模块

存放跨业务域复用的基础组件、同源网络请求与流式订阅客户端、数据校验与通用组合式函数。

| 文件 | 用途 |
| --- | --- |
| `MarkdownReport.vue` | Markdown 报告正文渲染与自动目录大纲导航组件 |
| `apiTypes.ts` | 定义全局读写接口签名（`ApiClient`、`ApiReader`）及分页/列表通用响应结构（`CursorPage`、`Items`） |
| `browser.ts` | 浏览器 Blob 文件保存、同源二进制文件下载与剪贴板复制辅助函数 |
| `documentFormat.ts` | 根据文档 MIME 类型映射展示标签与颜色的 `documentFormat` 工具及 `DOCX_MIME` 常量 |
| `http.ts` | 同源 JSON/二进制请求封装（`requestJson`、`fetchSameOriginBlob`）、CSRF 令牌附加及通用错误提取（`errorMessage`） |
| `labels.ts` | 密级、任务/文档状态、执行阶段、用户角色徽章、人员展示名（`userDisplayLabel`）、组织名称与时间戳的中文化格式化工具 |
| `markdown.ts` | 无第三方依赖、先做 HTML 实体转义再解析语法的 XSS 安全 Markdown 渲染器 |
| `researchStream.ts` | 选品调研 Host 线程 SSE 事件流订阅封装（`openResearchThreadStream`） |
| `response.ts` | JSON 对象类型守卫（`isRecord`）与列表响应基础校验（`validateItems`） |
| `taskStream.ts` | 统一任务进度 SSE 事件流订阅与终态轮询工具 |
| `useCursorPage.ts` | 通用游标分页组合式函数，支持筛选变化时丢弃过期响应 |
| `useWorkspaceAction.ts` | 管理并行异步操作忙碌状态、统一弹出服务端错误并忽略主动取消异常 |
