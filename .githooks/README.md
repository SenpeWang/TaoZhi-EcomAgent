# .githooks/

本地 Git 提交与推送门禁钩子目录，通过仓库根目录 `make install-hooks` 启用（设置 `core.hooksPath` 为 `.githooks`）。

| 文件 | 用途 |
| --- | --- |
| `commit-msg` | 调用 `python3 scripts/check_development.py message --file "$1"` 校验提交消息是否符合 Conventional Commits 规范且不含凭据 |
| `pre-commit` | 调用 `python3 scripts/check_development.py staged` 对暂存快照执行仓库边界与前端规范检查 |
| `pre-push` | 校验远端推送目标仅限约定仓库并调用 `python3 scripts/check_development.py push` |
