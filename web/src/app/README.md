# 应用外壳模块

管理工作台的入口登录、主概览页、导航路由权限、会话校验与全局样式。

| 文件 | 用途 |
| --- | --- |
| `LoginPortal.vue` | 登录门户页面，支持账号密码登录及演示环境快捷账号切换 |
| `WorkspaceOverview.vue` | 工作概览首页，展示当前账号权限摘要、关键指标、快捷入口与近期授权文档 |
| `sessionResponse.ts` | 校验 `/auth/login` 与 `/auth/me` 返回的用户身份、组织任职及权限能力字段 |
| `workspaceApi.ts` | 工作台同源 API 请求封装，按接口路径分发响应校验并处理会话过期 |
| `workspaceNavigation.ts` | 定义工作台页面目录、分组结构与基于角色能力的菜单可见性规则 |
| `workspaceTypes.ts` | 定义工作台环境信息（`WorkspaceInfo`）、快捷账号与概览看板类型 |
| `style.css` | 全局 CSS 变量、基础排版、通用状态徽章与表单布局样式，并聚合引入子样式表 |
| `authPortal.css` | 登录门户、产品展示区、认证卡片、快捷登录及角色头像色调样式 |
| `workspaceShell.css` | 工作台侧边栏、顶栏、面包屑与主内容区外壳样式 |
| `workspaceOverview.css` | 工作概览首页横幅、指标卡片、账户中心、权限矩阵及安全设置样式 |
| `workspaceAdmin.css` | IAM 组织架构、成员目录、文档/审批/调研共享布局及 Element Plus 表格弹窗覆盖样式 |
