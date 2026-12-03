# 分层架构规则（SDD）

本文件是分层重构的唯一架构规格。任何新增代码必须先满足本规格，再写实现。

## 1. 层与职责

| 层 | 位置 | 允许依赖 | 禁止 |
| --- | --- | --- | --- |
| Domain | `src/taozhi/domain/` | 标准库、domain | application、infrastructure、server、schemas、IO |
| Application | `src/taozhi/application/` | domain、application.ports、标准库 | infrastructure、server、数据库、HTTP、文件、MCP、ES、blob |
| Infrastructure | `src/taozhi/infrastructure/` | domain、application.ports、标准库、第三方 SDK | server、routers |
| Interface | `src/taozhi/server/routers/`、CLI、MCP server | application、domain、schemas | repository、数据库、适配器实现 |
| Composition Root | `src/taozhi/server/container.py` | 全部层 | 业务逻辑 |
| Evaluation | `evals/` | application 服务、domain、ports | 直接写库/直接调用 repository、重复实现业务逻辑 |
| Scripts | `scripts/` | 组合根、application 服务 | 解析/切片/向量/DB/ES 内联实现 |

## 2. 硬性规则

1. `application` 不得 import `taozhi.infrastructure`；
2. `domain` 不得 import `application`、`infrastructure`、`server`；
3. `server/routers` 只处理认证、DTO、调用 application 服务、返回响应；
4. 适配器只能实现 `application/ports` 的 Protocol，不得反向依赖 application 业务服务；
5. 组合根是唯一知道具体适配器的地方；
6. 不保留旧路径、旧字段、旧类名、`base_version`、旧 suite 兼容分支；
7. 任何跨层调用先定义端口规格与错误契约，再写测试，再实现。

## 3. SDD 流程

1. 写/改规格：明确用例、输入输出、错误、超时、权限、数据版本；
2. 写失败测试：端口契约测试 + 适配器集成测试 + 应用服务测试；
3. 实现最小代码；
4. 重构并删除旧实现；
5. 跑架构测试、全量测试、仓检、CI。

## 4. 测试门禁

- `tests/test_architecture_layers.py`：AST 检查层依赖，违规数必须为 0；
- 每个端口有 `tests/ports/test_<port>.py` 契约测试；
- 每个适配器有边界集成测试；
- 每个应用服务有 fake ports 单测；
- 旧实现删除后不得保留 skip/xfail/allowlist。

## 5. 当前迁移顺序

1. Bug：HyDE、搜索 deadline；
2. application.ports + 组合根；
3. documents/import；
4. RAG；
5. research/Agent；
6. evaluation/BI/services；
7. interface/scripts/evals 删除旧实现；
8. 架构测试归零后推送，再跑基线评测。