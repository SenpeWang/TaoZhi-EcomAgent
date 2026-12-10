# 组织管理与个人中心模块

负责账号个人资料、组织架构与成员维护、权限审批以及系统状态与操作审计展示。

| 文件 | 用途 |
| --- | --- |
| `AdministrationWorkspace.vue` | 管理工作台容器，按页面切换组织与成员、权限审批、系统状态与操作日志视图 |
| `PolicyMatrix.vue` | 权限审批处理面板，展示并审批文档密级调整、阅读授权及组织/账号变更申请 |
| `AccountCenter.vue` | 个人中心页面，展示所属组织、密级权限并支持修改登录密码 |
| `types.ts` | 定义 `Capabilities`、`User`、`Organization`、`Approval`、`AuditEvent`、`RuntimeStatus` 等管理模型与 `isAdmin` 判定 |
