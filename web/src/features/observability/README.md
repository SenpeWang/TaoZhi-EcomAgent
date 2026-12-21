# 可观测性与评测中心模块

提供智能体执行轨迹分析（OpenTelemetry 调用树、时间线、诊断日志）以及 Agent/RAG 评测的启动、趋势、基线对比、数据集与审计留痕界面。

## 契约类型与响应校验

| 文件 | 用途 |
| --- | --- |
| `evaluationTypes.ts` | 评测体系（`EvaluationKind`）、固定执行方式（`EVAL_MODE`）、口径、批次、数据集、快照、基线、趋势与审计（含人员展示名字段）等对外类型定义（仅内部复用的矩阵子类型已收窄作用域） |
| `evaluationResponse.ts` | 校验评测目录、趋势、算法版本、基线、任务、审计、批次、回归矩阵、分面聚合、逐例详情、数据集及快照等接口响应结构的 `validateEvaluationResponse` |
| `types.ts` | 轨迹列表摘要、执行版本（`TraceRun`）、调用节点（`TraceSpan`）、行动条目与诊断记录对外类型定义 |
| `traceResponse.ts` | 校验轨迹详情、调用节点分页与诊断记录结构的 `validateTraceResponse` |

## 评测中心组件

| 文件 | 用途 |
| --- | --- |
| `EvaluationCenter.vue` | 评测中心路由外壳，在 `EvaluationResultsView` 与 `EvaluationLaunchView` 之间切换 |
| `EvaluationLaunchView.vue` | 测评启动视图，选择数据集版本、评测口径、算法版本并发起评测任务 |
| `EvaluationResultsView.vue` | 测评结果主视图，整合体系切换、顶部体检总览（含 P95 与分组指标卡）、趋势图以及页签化的批次列表、基线对比、回归矩阵与详情抽屉 |
| `EvaluationDatasets.vue` | 测评数据集主视图，协调版本列表、构成概览与页签切换 |
| `EvaluationDatasetUsageTab.vue` | 数据集批次使用页签，支持套件筛选、使用批次表格与游标分页 |
| `EvaluationDatasetRawPanel.vue` | 数据集原始文件清单、原始用例折叠面板、用例 JSON 弹窗与状态更新弹窗 |
| `EvaluationDatasetDiffTab.vue` | 数据集版本差异对比面板，按新增、移除、变更维度展示两个数据集版本的用例变化 |
| `EvaluationDistributionGrid.vue` | 数据集用例分布条形图网格组件，复用于主分布与子类主题分布展示 |
| `EvaluationKindSwitch.vue` | Agent 多智能体调研与 RAG 企业知识问答体系切换控件 |
| `EvaluationStatusStrip.vue` | 展示最新批次门禁状态、通过率与核心指标的顶部状态条 |
| `EvaluationTrendChart.vue` | 按指标与批次窗口展示评测趋势的 ECharts 图表组件 |
| `EvaluationBaselineSection.vue` | 当前生效基线与历史基线对照区块（展示基线设置人可读名称） |
| `EvaluationComparisonSummary.vue` | 批次与入库基线的配对回归统计汇总组件 |
| `EvaluationMatrixSection.vue` | 跨批次逐例回归矩阵组件，展示各批次用例稳定性与抖动样本 |
| `EvaluationRunTable.vue` | 支持按发起人（管理员）与门禁阻断状态筛选的评测批次分页表格 |
| `EvaluationRunDetailDrawer.vue` | 批次详情抽屉，展示发起人可读名称、指标卡、分面聚合、逐例判定弹窗与数据集快照抽屉 |
| `EvaluationFacetsSection.vue` | 批次分面聚合面板，按能力、难度、赛道与错误类型维度汇总通过率与故障归因 |
| `EvaluationTriggerDialog.vue` | 登记不可变技术栈与 Prompt 算法版本弹窗 |
| `EvaluationBaselineDialog.vue` | 将指定评测批次设为基线的确认与备注弹窗 |
| `EvaluationAuditPanel.vue` | 评测操作审计留痕分页表格面板（展示操作人可读名称） |

## 轨迹分析组件

| 文件 | 用途 |
| --- | --- |
| `TraceCenter.vue` | 执行轨迹列表页，支持按发起人、关键词与状态筛选并统一展示发起人名称 |
| `TraceInspector.vue` | 轨迹详情弹窗，展示原始提问、发起人名称与任务状态元信息并挂载执行链路检查器 |
| `TraceRunInspector.vue` | 单个执行版本（`run_version`）检查器，协调时间线、瀑布图与诊断日志 |
| `TraceActivityTimeline.vue` | 按开始时间排列智能体行动、工具调用、状态与耗时的时间线表格 |
| `SpanWaterfall.vue` | 调用节点树、耗时降序排行与失败中断节点瀑布图组件 |
| `TraceDiagnosticLog.vue` | 中文步骤诊断日志列表，展示错误/警告级别、HTTP 状态与异常类型 |
| `TenantOwnerSelect.vue` | 管理员跨用户远程搜索并筛选发起人的下拉选择器 |

## 组合式函数与辅助工具

| 文件 | 用途 |
| --- | --- |
| `useEvaluationCatalog.ts` | 维护指标目录、数据集列表、算法版本列表以及当前选中的数据集版本与口径 |
| `useEvaluationTrends.ts` | 按评测体系、数据集版本与口径拉取指标趋势数据 |
| `useEvaluationBaselines.ts` | 读取当前评测体系与数据集版本下的生效及历史基线 |
| `useEvaluationRuns.ts` | 结合 `useCursorPage` 按筛选条件管理评测批次游标分页 |
| `useEvaluationAudit.ts` | 管理评测审计留痕游标分页与动作筛选（仅具备评测写入权限时加载） |
| `useRunDetail.ts` | 管理批次详情抽屉、分面聚合、逐例结果分页、用例原始判定与数据集快照分页 |
| `evaluationDashboard.ts` | 计算结果页首屏健康结论与状态色 |
| `evaluationDatasetHelpers.ts` | 数据集分组聚合、分布统计、状态映射与原始用例表格列构建辅助函数（仅内部复用的类型已收窄作用域） |
| `evaluationDatasetLabels.ts` | 数据集能力、用途、子类编码的中文标签映射及语义版本号比较 |
| `evaluationHelpers.ts` | 核心指标挑选、指标数值格式化、门禁悬浮口径说明（`gateTooltip`，覆盖 Ragas 四指标目标线）与审计动作文案映射（仅内部复用的类型已收窄作用域） |
| `evaluationKindMeta.ts` | Agent 与 RAG 评测体系标题、短标题与说明文案常量 |
| `traceActivity.ts` | 诊断分类、处理结果文案及时间线行动条目构建辅助函数 |
| `traceWaterfall.ts` | 节点状态/类型中文标签及瀑布图缩进与时间轴计算 |
| `evaluations.css` | 评测中心与数据集视图专用样式 |
