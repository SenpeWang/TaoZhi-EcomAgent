# 知识问答、选品调研与任务模块

负责企业知识问答、多智能体选品调研对话以及分析任务追踪与团队审核流程。

| 文件 | 用途 |
| --- | --- |
| `KnowledgeWorkspace.vue` | 知识问答工作区，支持检索范围与复核选项配置、历史问答列表与正文/引用展示 |
| `KnowledgeAnswer.vue` | 问答结果展示组件，呈现依据类型标签、段落引用角标、原文摘录与公开来源链接 |
| `ResearchChatView.vue` | 选品调研对话工作区，管理会话列表、SSE 事件流、中途干预、交付件与验收状态 |
| `ResearchStageList.vue` | 调研阶段列表组件，将任务事件前缀解析为可读阶段标签与详情摘要 |
| `ResearchWorkingMemory.vue` | 调研工作记忆步骤树组件，实时展示计划步骤及完成进度 |
| `TaskCenter.vue` | 我的任务 / 团队审核任务列表，支持按类型与状态卡片筛选任务 |
| `TaskTimeline.vue` | 任务详情与审核抽屉，支持查看执行阶段、重试、取消、审核驳回/通过与打开引用文档 |
| `knowledgeAnswers.ts` | 控制答复在完成或审核权限下的可见性（`visibleTaskResult`）并映射依据类型文案 |
| `useTaskWorkspace.ts` | 任务工作区组合式函数，维护当前选中任务、SSE 实时进度与提交/审核操作 |
| `types.ts` | 定义 `Citation`、`KnowledgeQuestion`、`Task`、`ResearchConversationDetail`、`ResearchWorkingMemory` 等类型 |
| `knowledge.css` | 知识问答与任务中心布局样式 |
