# 组织管理与个人中心模块

负责账号个人资料、组织架构与成员维护、权限审批以及系统状态与操作审计展示。

| 文件 | 用途 |
| --- | --- |
| `AdministrationWorkspace.vue` | 管理工作台容器，按页面切换组织与成员、权限审批、系统状态与操作日志视图（操作人统一展示角色姓名） |
| `PolicyMatrix.vue` | 权限审批处理面板，展示申请人及文档密级调整、阅读授权及组织/账号变更的可读申请详情与审批动作 |
| `AccountCenter.vue` | 个人中心页面，展示所属组织、密级权限并支持修改登录密码 |
| `types.ts` | 定义 `Capabilities`、`User`、`Organization`、`Approval`（含申请人/处理人展示名）、`AuditEvent`（含操作人展示名）、`RuntimeStatus` 等管理模型与 `isAdmin` 判定 |
