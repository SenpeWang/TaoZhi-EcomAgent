# 运维脚本

部署、数据管理、备份与门禁脚本，均可从仓库根目录直接执行。

| 脚本 | 用途 |
| --- | --- |
| `import_corpus.py` | 批量导入企业语料：按目录映射权限层级，解析、切片并生成向量；也可用 `make import-corpus` |
| `build_corpus_pdfs.py` | 按登记手稿排版生成知识库企业 PDF 原件与待核验清单 |
| `manage_database.py` | 初始化老板账号、库表维护与切片段落生成 |
| `rebuild_es_index.py` | 按已发布切片全量重建 Elasticsearch 索引 |
| `backup_database.py` | 备份数据库并做隔离库恢复演练 |
| `provision_accounts.py` | 按企业规格初始化账号与任职 |
| `seed_business_data.py`、`seed_metrics.py` | 灌入业务夹具与运营/业务指标口径（`seed_metrics.py --scope ops\|business\|all`） |
| `backfill_embeddings.py` | 回填缺失向量 |
| `embedding_server.py` | 本地向量与精排推理服务（支持小显存 FP16 自适应、推理后清缓存与精排空闲自动卸载） |
| `parser_server.py` | MinerU `pipeline` GPU PDF 解析微服务（懒启动工作子进程、空闲自动销毁归零显存） |
| `wait_for_startup.py` | API/Worker 容器入口的依赖就绪闸门（支持 `--role api\|worker`：API 仅强依赖数据库，Worker 等待全部启用依赖就绪后再启动） |
| `check_repository.py` | 敏感文件、秘密、`STRUCTURE.md` 目录登记及全目录 `README.md` / `AGENTS.md` 文档门禁检查 |
| `check_docs.py` | 公开文档（含 `docs/`）相对链接、反引号源码路径存活性（忽略 `docs/private/`）、已删除层禁引、算法演进发布文档命名/结构/索引校验与 `--diff` / `--working-tree` 零豁免文档同步检查 |
| `check_comments.py` | 仓库注释策略统一门禁（禁止非 docstring/JSDoc 注释；docstring 与 JSDoc 可选、不强制书写） |
| `architecture_metrics.py` | 分层依赖（`domain/interfaces` 与应用契约）、服务定位器与接口/适配器规模架构度量（已移除不存在的 `store_bindings.py` 残留项） |
| `check_development.py` | 前端规范、暂存快照与提交信息校验 |
| `validate_eval_datasets.py` | 校验全版本评测数据集 `dataset_id` / `validation` 契约、证据与语料指纹，支持 `--version` 与 `--check` |
| `clean_cache.py` | 清理本地 Python 与 pytest 缓存 |
| `run_with_env.py` | 先载入本地 `.env` 再执行命令，供宿主侧评测与运维使用 |
