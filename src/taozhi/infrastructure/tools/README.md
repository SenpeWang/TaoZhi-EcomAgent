# 外部与调研工具集 (`infrastructure/tools`)

实现电商调研、企业内部数据/文档深读与精算工具、通道级多路降级容错执行器、DNS 固定安全传输及结果安全截断。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 标识电商市场工具、调用结果与安全截断包 |
| `amazon_listing.py` | Amazon 商品详情页结构化提取工具（`fetch_amazon_listing`） |
| `business_tools.py` | 受控企业经营指标目录与切片查询及库存/订单快照工具 |
| `channels.py` | 通道级工具降级执行器 `degrade`，提供单探针熔断、令牌桶限流、退避重试与舱壁隔离 |
| `current_time.py` | 读取指定 IANA 时区的当前系统时间（`get_current_time`） |
| `dataset_analytics.py` | 确定性分位数分布统计与二维利润敏感性推演工具（`analyze_dataset`） |
| `egress.py` | 实现 `PinnedTransport` 与 `safe_http_get`，逐跳校验公网 IP 并固定连接 |
| `exchange_rate.py` | ISO 4217 实时汇率查询工具（`get_exchange_rate`），含多源降级与有界缓存 |
| `offer_1688.py` | 1688 商品详情页阶梯报价与 MOQ 提取工具（`fetch_1688_offer_detail`） |
| `outcome.py` | 提供受控工具结构化执行、取消感知、超时收紧与 `ToolOutcome` 归一化 |
| `search_1688.py` | 1688 源头工厂货源探查工具，支持网关与本地采集多通道降级 |
| `search_amazon.py` | Amazon 全球站跨境商品搜索与结构化提取工具 |
| `search_documents.py` | 只读企业文档目录浏览、混合检索与章节/页码区间深读工具 |
| `search_web.py` | 全网网页实时搜索工具（支持 MCP / 外部网关 / Bing / DuckDuckGo 多级降级） |
| `truncate.py` | 结构化工具输出安全截断器（`truncate_text`、`TruncationResult`） |
| `unit_economics.py` | 单品利润精算器与跨境 FBA 全链路落地成本精算器 |
| `web_scraper.py` | 网页深度抓取与正文清洗提取器 `fetch_web_page`（含隐藏注入过滤与逐跳 SSRF 校验） |
| `workspace_artifact.py` | 工作区超长溢出产物分页/关键词受控回读工具（`read_workspace_artifact`） |
