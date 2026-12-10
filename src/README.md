# 源码根目录

`src/taozhi/` 为淘智工程唯一核心 Python 包，按 Domain / Application / Infrastructure / Interface 四层架构组织，低层不得反向依赖高层，由 `tests/test_layering.py` 校验。

| 目录 | 职责 |
| --- | --- |
| `taozhi/` | 淘智核心包根目录，各分层与模块说明见 [`taozhi/README.md`](taozhi/README.md) |

服务入口为 `taozhi.interface.api:app` 与 `taozhi.interface.worker`。
