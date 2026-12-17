# 知识文档模块

负责企业授权文档的检索浏览、原文上传与阅读权限申请管理。

| 文件                            | 用途                                                                                 |
| ------------------------------- | ------------------------------------------------------------------------------------ |
| `DocumentManager.vue`           | 知识文档管理主页面，负责文档列表、标题检索、操作调度与对外暴露 `openDocument` 入口   |
| `DocumentDetailDialog.vue`      | 文档详情弹窗，展示文档元信息、PDF/Markdown/Word 原件预览及切片与词嵌入热力条         |
| `DocumentEditDialog.vue`        | 文档上传与新建/编辑弹窗，支持选择本地文件或在线编辑正文并提交审核                    |
| `DocumentGovernanceDialogs.vue` | 文档权限治理弹窗集合，包含权限与密级设置、人员授权、历史版本（含修订人展示名）、阅读申请与按编号查权限 |
| `KnowledgeGapPanel.vue` | 线上知识缺口运营面板，聚类高发未解决提问并支持跳转建档、状态更新与导出回归用例草案 |
| `types.ts` | 定义 `DocumentRecord`、`DocumentListItem`、`DocumentVersion`、`KnowledgeGapItem`、弹窗表单载荷、权限查询与阅读申请相关类型 |
