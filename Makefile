PYTHON ?= $(shell test -x .venv/bin/python && echo .venv/bin/python || echo python3)
PHOENIX_PY ?= $(HOME)/.local/share/ecom-agent/phoenix-venv/bin/python
PROJECT_ROOT := $(CURDIR)
IMPORT_ARGS ?=
EVAL_ARGS ?=
REPORTS_DIR ?= $(PROJECT_ROOT)/evals/reports/agent_eval
PUBLISH_ARGS ?=
REPORT ?=
CENTER_VERSION ?=
CENTER_RAG_VERSION ?=
CENTER_AGENT_VERSION ?=
REGISTER_ARGS ?=
TEST_ENV := ECOM_MODE=test PYTHONPATH=$(PROJECT_ROOT)/src
COMPOSE := docker compose
COMPOSE_BUILD_ENV := $(shell docker buildx version >/dev/null 2>&1 && echo "" || echo "COMPOSE_BAKE=false")

.PHONY: help start start-prod rebuild rebuild-prod stop status logs check-compose reindex test migrate-test import-corpus check build-web clean install-hooks check-repository check-docs check-docs-diff check-docs-working-tree lint-web format-web check-format format-py lint-py check-commits evals-tests evals-quick evals-full evals-baseline evals-agent evals-agent-replay evals-agent-publish evals-publish evals-sync evals-pipeline evals-follow evals-center-register evals-center-publish evals-center-check evals-center-purge

GIT_SHA ?= $(shell git rev-parse HEAD 2>/dev/null)
COMMIT_BASE ?= origin/main
COMMIT_HEAD ?= HEAD
DIFF_BASE ?= origin/main
DIFF_HEAD ?= HEAD

help:
	@echo "make lint-web / format-web / check-format 前端检查与格式整理"
	@echo "make lint-py / format-py 后端 Python 代码风格检查与格式化（Ruff）"
	@echo "make check-commits  检查指定基准到 HEAD 的新增提交"
	@echo "make check-docs     检查公开文档相对链接、反引号路径与已删除层禁引"
	@echo "make check-docs-diff 检查 DIFF_BASE..DIFF_HEAD 源码目录变更的零豁免文档同步"
	@echo "make check-docs-working-tree 检查当前未提交源码变更的零豁免文档同步"
	@echo "make install-hooks  启用 Git 提交和推送检查"
	@echo "make check-repository 检查已提交公开文件和目录登记"
	@echo "make start          启动 Docker Compose 服务"
	@echo "make start-prod     启动生产隔离网络 Docker Compose 服务"
	@echo "make rebuild        构建镜像并启动 Docker Compose 服务"
	@echo "make rebuild-prod   构建镜像并启动生产隔离网络服务"
	@echo "make check-compose  校验基础、生产隔离与 GPU 三套 Compose 配置"
	@echo "make reindex        容器内全量重建语料、ES BM25 与 pgvector 向量索引"
	@echo "make stop           停止并清理运行容器（保留持久化数据卷）"
	@echo "make status         查看全部容器运行与健康状态"
	@echo "make logs           实时跟踪容器日志"
	@echo "make test           在共享测试环境运行离线回归（含 evals 单元测试）"
	@echo "make migrate-test   把共享测试环境的数据库迁移到最新版本"
	@echo "make import-corpus  按目录导入 data/ 原件（PDF/Word）并生成向量（IMPORT_ARGS 传参）"
	@echo "make evals-tests    只跑评估代码自身的单元测试（不需要在线服务）"
	@echo "make evals-agent-replay  使用合成执行记录验证 Agent 判定与报告"
	@echo "make evals-agent-publish 跑真实调研评测并把结果归档进评测中心"
	@echo "make evals-publish   把 REPORTS_DIR 下的评测报告批量归档进评测中心"
	@echo "make evals-quick    评估：检索+对抗层（需企业服务在线；对比基线并过门禁）"
	@echo "make evals-full     评估：三层全跑（需企业服务在线；对比基线并过门禁）"
	@echo "make evals-baseline  三层全跑并更新 evals/baseline.json（基线演进记录，可修订）"
	@echo "make evals-sync     评估集与最新报告同步到 Phoenix（旁路；Phoenix 离线只跳过）"
	@echo "make evals-pipeline 三层评估 + 同步 Phoenix，一条命令走完整流程"
	@echo "make evals-follow   跟随评估进度逐例推 Phoenix（另开一个终端，跑批时用）"
	@echo "make evals-center-register  登记 V1 数据集版本（生产库）"
	@echo "make evals-center-publish   发布报告入库：REPORT=路径 或 PUBLISH_ARGS=\"--kind agent --reports-dir ...\""
	@echo "make evals-center-check     校验数据集摘要、基线唯一与报告对象一致性"
	@echo "make evals-center-purge     清理评测批次或数据集：PURGE_ARGS=\"--mode runs\"（默认预演，加 --yes 执行）"
	@echo "make check          检查 Python 语法"
	@echo "make build-web      构建前端生产包"
	@echo "make clean          清除项目 Python 与 pytest 缓存"

start:
	$(COMPOSE) up -d

start-prod:
	$(COMPOSE) -f docker-compose.yml -f docker-compose.prod.yml up -d

rebuild:
	$(COMPOSE_BUILD_ENV) GIT_SHA=$(GIT_SHA) $(COMPOSE) build --progress=plain migrate
	GIT_SHA=$(GIT_SHA) $(COMPOSE) up -d --no-build --force-recreate migrate api worker

rebuild-prod:
	$(COMPOSE_BUILD_ENV) GIT_SHA=$(GIT_SHA) $(COMPOSE) -f docker-compose.yml -f docker-compose.prod.yml build --progress=plain migrate
	GIT_SHA=$(GIT_SHA) $(COMPOSE) -f docker-compose.yml -f docker-compose.prod.yml up -d --no-build --force-recreate migrate api worker

check-compose:
	ECOM_PG_PASSWORD=$${ECOM_PG_PASSWORD:-ci-placeholder} ECOM_MINIO_ACCESS_KEY=$${ECOM_MINIO_ACCESS_KEY:-ci-placeholder} ECOM_MINIO_SECRET_KEY=$${ECOM_MINIO_SECRET_KEY:-ci-placeholder} $(COMPOSE) config --quiet
	ECOM_PG_PASSWORD=$${ECOM_PG_PASSWORD:-ci-placeholder} ECOM_MINIO_ACCESS_KEY=$${ECOM_MINIO_ACCESS_KEY:-ci-placeholder} ECOM_MINIO_SECRET_KEY=$${ECOM_MINIO_SECRET_KEY:-ci-placeholder} $(COMPOSE) -f docker-compose.yml -f docker-compose.prod.yml config --quiet
	ECOM_PG_PASSWORD=$${ECOM_PG_PASSWORD:-ci-placeholder} ECOM_MINIO_ACCESS_KEY=$${ECOM_MINIO_ACCESS_KEY:-ci-placeholder} ECOM_MINIO_SECRET_KEY=$${ECOM_MINIO_SECRET_KEY:-ci-placeholder} $(COMPOSE) -f docker-compose.yml -f docker-compose.gpu.yml config --quiet

reindex:
	$(COMPOSE) exec -T -e ECOM_ES_ENABLED=false api python scripts/import_corpus.py --purge $(IMPORT_ARGS)
	$(COMPOSE) exec -T api python scripts/rebuild_es_index.py --drop
	$(COMPOSE) exec -T api python scripts/backfill_embeddings.py

stop:
	$(COMPOSE) down

status:
	$(COMPOSE) ps

logs:
	$(COMPOSE) logs -f --tail=100

test:
	$(TEST_ENV) $(PYTHON) -m pytest tests evals/tests -m 'not slow' -q --disable-warnings

migrate-test:
	$(TEST_ENV) $(PYTHON) -m alembic -c alembic.ini upgrade head

import-corpus:
	PYTHONPATH=$(PROJECT_ROOT)/src $(PYTHON) scripts/import_corpus.py $(IMPORT_ARGS)

check:
	$(PYTHON) -m compileall -q src scripts migrations tests
	python3 scripts/check_comments.py
	python3 scripts/check_docs.py

build-web:
	cd web && npm run build

clean:
	$(PYTHON) scripts/clean_cache.py

install-hooks:
	git config --local core.hooksPath .githooks
	chmod +x .githooks/pre-commit .githooks/commit-msg .githooks/pre-push

check-repository:
	python3 scripts/check_repository.py --tracked

check-docs:
	python3 scripts/check_docs.py

check-docs-diff:
	python3 scripts/check_docs.py --diff "$(DIFF_BASE)" "$(DIFF_HEAD)" --strict

check-docs-working-tree:
	python3 scripts/check_docs.py --working-tree --strict

lint-web:
	python3 scripts/check_development.py lint

format-web:
	python3 scripts/check_development.py format

check-format:
	python3 scripts/check_development.py format-check

format-py:
	$(PYTHON) -m ruff check --fix src scripts migrations tests evals
	$(PYTHON) -m ruff format src scripts migrations tests evals

lint-py:
	$(PYTHON) -m ruff check src scripts migrations tests evals
	$(PYTHON) -m ruff format --check src scripts migrations tests evals

check-commits:
	python3 scripts/check_development.py commits --base "$(COMMIT_BASE)" --head "$(COMMIT_HEAD)"

evals-tests:
	$(TEST_ENV) $(PYTHON) -m pytest evals/tests -q

evals-quick:
	$(PYTHON) scripts/run_with_env.py $(PYTHON) -m evals.rag_eval.run --quick --compare --gate

evals-full:
	$(PYTHON) scripts/run_with_env.py $(PYTHON) -m evals.rag_eval.run --full --compare --gate

evals-baseline:
	$(PYTHON) scripts/run_with_env.py $(PYTHON) -m evals.rag_eval.run --full --save-baseline

evals-agent:
	$(PYTHON) scripts/run_with_env.py $(PYTHON) -m evals.agent_eval.runner $(EVAL_ARGS)

evals-publish:
	$(PYTHON) scripts/run_with_env.py $(PYTHON) -m evals.center.cli publish --reports-dir $(REPORTS_DIR) $(PUBLISH_ARGS)

evals-agent-publish:
	@$(MAKE) --no-print-directory evals-agent
	@$(MAKE) --no-print-directory evals-publish

evals-agent-replay:
	$(TEST_ENV) $(PYTHON) -m scripts.validate_eval_datasets --check

evals-sync:
	@test -x "$(PHOENIX_PY)" || { echo "缺 Phoenix 客户端：$(PHOENIX_PY)"; echo "搭建方式见 evals/README.md 的 Phoenix 同步一节"; exit 1; }
	PYTHONPATH=src $(PHOENIX_PY) -m evals.sync_phoenix --all

evals-follow:
	@test -x "$(PHOENIX_PY)" || { echo "缺 Phoenix 客户端：$(PHOENIX_PY)"; echo "搭建方式见 evals/README.md 的 Phoenix 同步一节"; exit 1; }
	PYTHONPATH=src $(PHOENIX_PY) -m evals.sync_phoenix --follow

evals-center-register:
	ECOM_MODE=production PYTHONPATH=$(PROJECT_ROOT)/src $(PYTHON) -m evals.center.cli register $(if $(CENTER_VERSION),--version $(CENTER_VERSION),) $(if $(CENTER_RAG_VERSION),--rag-version $(CENTER_RAG_VERSION),) $(if $(CENTER_AGENT_VERSION),--agent-version $(CENTER_AGENT_VERSION),) $(REGISTER_ARGS)

evals-center-publish:
	ECOM_MODE=production PYTHONPATH=$(PROJECT_ROOT)/src $(PYTHON) -m evals.center.cli publish $(if $(REPORT),--report $(REPORT),) $(PUBLISH_ARGS)

evals-center-check:
	ECOM_MODE=production PYTHONPATH=$(PROJECT_ROOT)/src $(PYTHON) -m evals.center.cli check

evals-center-purge:
	ECOM_MODE=production PYTHONPATH=$(PROJECT_ROOT)/src $(PYTHON) -m evals.center.cli purge $(PURGE_ARGS)

evals-pipeline:
	@$(MAKE) --no-print-directory evals-full || { code=$$?; \
	  echo "评估未过门禁（退出码 $$code），仍同步结果供归因"; \
	  $(MAKE) --no-print-directory evals-sync; exit $$code; }
	@$(MAKE) --no-print-directory evals-sync
