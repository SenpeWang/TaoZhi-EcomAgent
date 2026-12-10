# workflows/

GitHub Actions 持续集成工作流目录，以最小只读权限（`contents: read`）运行校验且不自动部署。

| 文件 | 用途 |
| --- | --- |
| `ci.yml` | `main` 分支 `push`/`pull_request` 触发的 CI 工作流，依次覆盖 `repo_and_commits`（仓检与提交规范）、`frontend_checks`（前端规范与构建）、`python_and_replay`（Python 语法与数据集契约/轨迹校验）及 `backend_tests`（`pgvector:pg18` 测试库迁移与离线回归） |
