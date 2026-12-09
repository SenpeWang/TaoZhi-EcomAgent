# 分层架构规则（SDD）

本文件是分层重构的唯一架构规格。任何新增代码必须先满足本规格，再写实现。

## 1. 层与职责

| 层 | 位置 | 允许依赖 | 禁止 |
| --- | --- | --- | --- |
| Domain | `src/taozhi/domain/` | 标准库、domain | application、infrastructure、interface、schemas、IO |
| Application | `src/taozhi/application/` | domain、application 契约、标准库 | infrastructure、interface、数据库、HTTP、文件、MCP、ES、blob |
| Infrastructure | `src/taozhi/infrastructure/` | domain、application 契约、标准库、第三方 SDK | interface routers、业务用例 |
| Interface | `src/taozhi/interface/routers/`、`src/taozhi/interface/worker.py`、CLI、MCP server | application、domain、schemas | repository、数据库、适配器实现 |
| Composition Root | `src/taozhi/interface/container.py` | 全部层（只做装配） | 业务逻辑 |
| Evaluation | `evals/` | application 服务、domain、端口注册表、评测运行期所需的只读适配器（模型/嵌入/检索/观测） | 直接写库/内联 SQL、直接调用 repository、重复实现业务逻辑 |
| Scripts | `scripts/` | 组合根、application 服务、infrastructure 维护/播种仓储函数（脚本只做编排，不内联 SQL） | 解析/切片/向量/DB/ES 内联实现 |

## 2. 硬性规则

1. `application` 不得 import `taozhi.infrastructure`；
2. `domain` 不得 import `application`、`infrastructure`、`interface`；
3. `interface/routers` 只处理认证、DTO、调用 application 服务、返回响应；
4. 适配器只能实现 `application`/`domain` 接口中的 Protocol，不得反向依赖 application 业务服务；
5. 组合根是唯一知道具体适配器的地方；
6. 不保留旧路径、旧字段、旧类名、旧 suite 兼容分支；数据集次版本引用主版本 `base_version` 属 `evals/datasets/VERSIONING.md` 规范，不在此列；
7. 任何跨层调用先定义端口规格与错误契约，再写测试，再实现。

## 3. SDD 流程

1. 写/改规格：明确用例、输入输出、错误、超时、权限、数据版本；
2. 写失败测试：端口契约测试 + 适配器集成测试 + 应用服务测试；
3. 实现最小代码；
4. 重构并删除旧实现；
5. 跑架构测试、全量测试、仓检、CI。

## 4. 测试门禁

- `tests/test_layering.py`：AST 检查层级映射与低层反向依赖，违规数必须为 0；
- `tests/test_architecture_boundaries.py`：domain/application 边界 ratchet，违规数必须为 0；
- `tests/test_architecture_metrics.py`：分层债务指标 ratchet，只允许下降；
- `tests/test_ports_contracts.py`：端口契约测试；组合根契约在 `tests/test_composition_contracts.py`；
- `scripts/check_comments.py` + `tests/test_comment_policy.py`：注释策略门禁，仓库只允许
  docstring/JSDoc 与可执行脚本首行 shebang，`make check` 直接执行；
- 每个适配器有边界集成测试；每个应用服务有 fake ports 单测；
- 旧实现删除后不得保留 skip/xfail/allowlist。

## 5. 债务守卫

- `scripts/architecture_metrics.py` 采集分层依赖、服务定位器、接口/适配器规模与全仓 Python 行数；
- 基线登记在 `documentation/architecture/METRICS.md`，每完成一个工作包重新采集并更新，指标不得回退；
- 新增层依赖、`get_*_store()` 服务定位调用或 Store 绑定适配器都会使 `tests/test_architecture_metrics.py` 失败。