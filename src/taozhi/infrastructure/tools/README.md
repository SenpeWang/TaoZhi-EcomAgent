# 外部与调研工具集 (`infrastructure/tools`)

实现电商调研与文档查询工具、通道级多路降级容错执行器、DNS 固定安全传输及结果安全截断。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 标识电商市场工具、调用结果与安全截断包 |
| `channels.py` | 通道级工具降级执行器 `degrade`，提供预算、退避重试、熔断器与舱壁隔离 |
| `current_time.py` | 读取指定 IANA 时区的当前系统时间（`get_current_time`） |
| `egress.py` | 实现 `PinnedTransport`，将公网抓取连接固定至已校验 IP 并保留 TLS 主机名 |
| `outcome.py` | 提供受控工具结构化执行、取消感知、超时收紧与 `ToolOutcome` 归一化 |
| `search_1688.py` | 1688 源头工厂货源探查工具，支持网关与本地采集多通道降级 |
| `search_amazon.py` | Amazon 全球站跨境商品搜索与结构化提取工具 |
| `search_documents.py` | 只读企业文档关键词检索工具，返回可核对原文片段 |
| `search_web.py` | 全网网页实时搜索工具（支持 MCP / 外部网关 / Bing / DuckDuckGo 多级降级） |
| `truncate.py` | 结构化工具输出安全截断器（`truncate_text`、`TruncationResult`） |
| `web_scraper.py` | 网页深度抓取与正文清洗提取器 `fetch_web_page`（含逐跳 SSRF 校验与 DNS 固定） |
