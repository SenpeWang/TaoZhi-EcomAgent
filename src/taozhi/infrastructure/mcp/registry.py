"""声明式 MCP 工具注册表（TDQS v1.3 规范单一事实源：入出参契约、语义注解与校验）。"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from taozhi.infrastructure.tools import (
    business_tools,
    current_time,
    dataset_analytics,
    exchange_rate,
    product_detail,
    search_1688,
    search_amazon,
    search_documents,
    search_web,
    unit_economics,
    web_scraper,
    workspace_artifact,
)

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class _StrictInput(BaseModel):
    """禁止未声明额外字段与纯空白必填字符串的严格工具入参基类。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    @model_validator(mode="after")
    def _reject_blank_required_strings(self) -> _StrictInput:
        """对 min_length >= 1 的字符串字段拒绝纯空白字符。"""
        schema_props = type(self).model_json_schema().get("properties") or {}
        for field_name, spec in schema_props.items():
            if int(spec.get("minLength") or 0) >= 1:
                val = getattr(self, field_name, None)
                if isinstance(val, str) and not val.strip():
                    raise ValueError(f"参数 {field_name} 不能为空白字符")
        return self


class SearchAmazonInput(_StrictInput):
    """Amazon 关键词检索入参。"""

    query: str = Field(
        min_length=1,
        description="商品检索关键词（优先英文如 iphone 16 case；禁止传完整 URL，单品请用 fetch_product_detail）",
    )
    limit: int = Field(
        default=10,
        ge=1,
        le=20,
        description="最多返回候选商品条数（1-20；单页上限通常 20 条）",
    )
    timeout: float = Field(
        default=12.0,
        ge=1,
        le=120,
        description="全部通道总时间预算（秒，1-120；通常保持默认 12 秒）",
    )


class Search1688Input(_StrictInput):
    """1688 批发货源检索入参。"""

    query: str = Field(
        min_length=1,
        description="1688 货源检索关键词（中文品类或工艺词，如 不锈钢保温杯；已知详情 URL 请用 fetch_product_detail）",
    )
    limit: int = Field(
        default=20,
        ge=1,
        le=50,
        description="最多返回工厂货源条数（1-50，默认 20）",
    )
    timeout: float = Field(
        default=90.0,
        ge=1,
        le=120,
        description="网关与本地抓取总时间预算（秒，1-120；本地采集较慢故默认 90 秒）",
    )


class SearchWebInput(_StrictInput):
    """公开网页综合搜索入参。"""

    query: str = Field(
        min_length=1,
        description="检索关键词或问句（支持 site: 语法；仅查企业内部资料请改用 search_documents）",
    )
    limit: int = Field(
        default=10,
        ge=1,
        le=20,
        description="最多返回网页结果条数（1-20；受单页约束通常 <= 10 条）",
    )
    timeout: float = Field(
        default=12.0,
        ge=1,
        le=120,
        description="多通道检索总预算（秒，1-120，默认 12 秒）",
    )


class FetchProductDetailInput(_StrictInput):
    """电商单品详情页结构化抓取入参。"""

    platform: Literal["amazon", "1688"] = Field(
        description="目标电商平台：amazon（解析售价/ASIN/卖点/评分）或 1688（解析阶梯价/MOQ/店铺）",
    )
    target: str = Field(
        min_length=1,
        description="amazon 传 10 位 ASIN 或含 /dp/<ASIN> 的 amazon.com 链接；1688 传 1688.com 商品详情链接",
    )
    timeout: float = Field(
        default=12.0,
        ge=1,
        le=60,
        description="详情抓取总超时（秒，1-60，默认 12 秒）",
    )


class FetchWebPageInput(_StrictInput):
    """通用公网网页正文抓取入参。"""

    url: str = Field(
        min_length=1,
        description="目标公网 http/https URL（禁止内网 IP 与非 80/443 端口；Amazon/1688 请改用 fetch_product_detail）",
    )
    max_chars: int = Field(
        default=4000,
        ge=200,
        le=20000,
        description="截取纯正文最大字符数（200-20000，超出时 truncated 为 true）",
    )
    timeout: float = Field(
        default=10.0,
        ge=1,
        le=60,
        description="单跳网络抓取超时（秒，1-60，默认 10 秒）",
    )


class SearchDocumentsInput(_StrictInput):
    """企业内部受控文档检索或目录浏览入参。"""

    query: str = Field(
        default="",
        description="检索词（mode=search 时必填，可传文档编号/主题词；mode=list 时可选作标题/编号过滤）",
    )
    mode: Literal["search", "list"] = Field(
        default="search",
        description="search 按正文与标题混合检索片段；list 按密级/关键词浏览已授权文档清单",
    )
    level: int = Field(
        default=0,
        ge=0,
        le=3,
        description="可选文档密级过滤：0 不限，1-3 对应 L1/L2/L3（受用户 RBAC 权限上限约束）",
    )
    limit: int = Field(
        default=5,
        ge=1,
        le=50,
        description="返回条数上限（1-50；mode=search 时实际最多返回 20 条）",
    )
    timeout: float = Field(
        default=10.0,
        ge=1,
        le=60,
        description="检索时间预算（秒，1-60）",
    )

    @model_validator(mode="after")
    def _validate_mode_query(self) -> SearchDocumentsInput:
        """search 模式下要求 query 非空。"""
        if self.mode == "search" and not self.query.strip():
            raise ValueError("mode=search 时 query 不能为空")
        return self


class ReadDocumentSectionInput(_StrictInput):
    """企业文档指定页码或切片连续深读入参。"""

    doc_id: str = Field(
        min_length=1, description="企业文档编号（如 DOC_001，先由 search_documents 获取）"
    )
    page_start: int = Field(
        default=0,
        ge=0,
        description="起始页码（1-based；>0 时按 page_start..page_end 连续读取整页并忽略 ordinal_*）",
    )
    page_end: int = Field(
        default=0,
        ge=0,
        description="结束页码（page_start>0 时必填且 >= page_start；传 0 表示仅读 page_start 当页）",
    )
    ordinal_start: int = Field(
        default=0,
        ge=0,
        description="起始切片序号（0-based；仅当 page_start=0 时生效）",
    )
    ordinal_end: int = Field(
        default=5,
        ge=0,
        description="结束切片序号（page_start=0 时生效，须 >= ordinal_start 且单次最多跨 20 片）",
    )
    max_chars: int = Field(
        default=4000,
        ge=200,
        le=16000,
        description="合并正文最大字符数（200-16000，超出时 truncated 为 true）",
    )

    @model_validator(mode="after")
    def _validate_range(self) -> ReadDocumentSectionInput:
        """拒绝页码或切片区间倒置。"""
        if self.page_start > 0 and self.page_end > 0 and self.page_end < self.page_start:
            raise ValueError("page_end 不能小于 page_start")
        if self.page_start == 0 and self.ordinal_end < self.ordinal_start:
            raise ValueError("ordinal_end 不能小于 ordinal_start")
        return self


class QueryBusinessMetricsInput(_StrictInput):
    """企业经营指标目录与明细查询入参。"""

    action: Literal["query", "list"] = Field(
        default="query",
        description="query 按条件查询指标数据；list 浏览当前角色有权访问的指标键、维度与单位目录",
    )
    query: str = Field(
        default="",
        description="自然语言指标词（如 销售额、退货率）；action=query 且未传 metric_key 时必填",
    )
    metric_key: str = Field(
        default="",
        description="精确指标键（如 biz.gsv；优先级高于 query，推荐先 action=list 获取）",
    )
    days: int = Field(
        default=30,
        ge=1,
        le=365,
        description="统计最近天数（1-365；仅当未传 start_date/end_date 时生效）",
    )
    limit: int = Field(
        default=20,
        ge=1,
        le=100,
        description="最多返回指标明细行数或目录条目数（1-100）",
    )
    start_date: str = Field(
        default="", description="自定义起始日期 YYYY-MM-DD（须与 end_date 成对）"
    )
    end_date: str = Field(default="", description="自定义结束日期 YYYY-MM-DD（须 >= start_date）")
    filters: dict[str, str] | None = Field(
        default=None,
        description='可选维度等值过滤字典（键须在指标支持维度内，如 {"channel": "amazon"}）',
    )

    @model_validator(mode="after")
    def _validate_query_and_dates(self) -> QueryBusinessMetricsInput:
        """校验 query/metric_key 约束与起止日期格式。"""
        if self.action == "query" and not self.metric_key.strip() and not self.query.strip():
            raise ValueError("action=query 时 query 与 metric_key 至少提供一项")
        has_start = bool(self.start_date.strip())
        has_end = bool(self.end_date.strip())
        if has_start != has_end:
            raise ValueError("start_date 与 end_date 必须成对传入")
        if has_start:
            if not _DATE_RE.fullmatch(self.start_date.strip()) or not _DATE_RE.fullmatch(
                self.end_date.strip()
            ):
                raise ValueError("start_date 与 end_date 必须符合 YYYY-MM-DD 格式")
            if self.start_date.strip() > self.end_date.strip():
                raise ValueError("start_date 不能晚于 end_date")
        return self


class QueryInternalInventoryInput(_StrictInput):
    """企业内部 SKU 库存或订单状态快照入参。"""

    kind: Literal["stock", "orders"] = Field(
        description="查询对象类型：stock 查 SKU 实时库存与标价；orders 查单笔订单履约状态",
    )
    identifier: str = Field(min_length=1, description="精确 SKU 编号或订单号（不支持模糊搜索）")


class GetExchangeRateInput(_StrictInput):
    """实时货币汇率查询入参。"""

    base_currency: str = Field(
        default="USD",
        min_length=3,
        max_length=3,
        description="源币种 ISO 4217 三位大写代码（如 USD、CNY、EUR）",
    )
    target_currency: str = Field(
        default="CNY",
        min_length=3,
        max_length=3,
        description="目标币种 ISO 4217 三位大写代码（同币种直接返回 1.0）",
    )
    timeout: float = Field(default=8.0, ge=1, le=30, description="汇率源请求超时（秒，1-30）")


class GetCurrentTimeInput(_StrictInput):
    """当前时间查询入参。"""

    timezone: str = Field(
        default=current_time.DEFAULT_TIMEZONE,
        min_length=1,
        description="IANA 时区名称（如 Asia/Shanghai、America/Los_Angeles、UTC）",
    )


class CalculateUnitEconomicsInput(_StrictInput):
    """单品利润与跨境 FBA 落地成本精算入参。"""

    selling_price: float = Field(
        ge=0.01,
        description="单件售价（按 selling_currency 计价，须大于 0）",
    )
    procurement_cost: float = Field(
        ge=0.0,
        description="单件采购出厂价（按 procurement_currency 计价，非负）",
    )
    mode: Literal["standard", "fba"] = Field(
        default="standard",
        description="standard 用 shipping_cost 算常规毛利；fba 按重量体积、头程单价、关税与尾程费算到岸净利",
    )
    selling_currency: str = Field(
        default="USD", min_length=3, max_length=3, description="销售币种 ISO 三位代码，默认 USD"
    )
    procurement_currency: str = Field(
        default="CNY", min_length=3, max_length=3, description="采购币种 ISO 三位代码，默认 CNY"
    )
    exchange_rate: float = Field(
        default=0.0,
        ge=0.0,
        description="1 单位 procurement_currency 折算 selling_currency 的汇率；<=0 且跨币种时自动联网查实时汇率",
    )
    shipping_cost: float = Field(
        default=0.0,
        ge=0.0,
        description="单件运费（按 selling_currency 计价；仅 mode=standard 生效）",
    )
    platform_fee_rate: float = Field(
        default=0.15, ge=0.0, le=0.79, description="平台佣金比例（0-0.79，默认 0.15）"
    )
    ad_cost: float = Field(
        default=0.0,
        ge=0.0,
        description="单件固定广告费 CPA（按 selling_currency；>0 时覆盖 acos_rate）",
    )
    acos_rate: float = Field(
        default=0.0,
        ge=0.0,
        le=0.79,
        description="广告花费占比 ACOS（0-0.79；未传 ad_cost 时按 selling_price * acos_rate 计入）",
    )
    return_rate: float = Field(
        default=0.03, ge=0.0, le=0.49, description="退换货损耗率（0-0.49，默认 0.03）"
    )
    unit_weight_kg: float = Field(
        default=0.3, gt=0.0, description="单件实重（千克，>0；mode=fba 生效）"
    )
    length_cm: float = Field(default=20.0, gt=0.0, description="包装长（厘米，>0；mode=fba 生效）")
    width_cm: float = Field(default=15.0, gt=0.0, description="包装宽（厘米，>0；mode=fba 生效）")
    height_cm: float = Field(default=5.0, gt=0.0, description="包装高（厘米，>0；mode=fba 生效）")
    freight_rate_per_kg: float = Field(
        default=6.0, ge=0.0, description="头程运费单价（selling_currency/kg；mode=fba 生效）"
    )
    duty_rate: float = Field(
        default=0.05, ge=0.0, le=1.0, description="进口关税税率（0-1.0；mode=fba 生效）"
    )
    vat_rate: float = Field(
        default=0.0, ge=0.0, le=0.5, description="VAT/消费税率（0-0.5；mode=fba 生效）"
    )
    fba_fulfillment_fee: float = Field(
        default=0.0,
        ge=0.0,
        description="显式指定 FBA 尾程配送费；<=0 时按美国站尺寸重量段自动估算（mode=fba 生效）",
    )
    monthly_storage_fee: float = Field(
        default=0.15, ge=0.0, description="单件月度仓储费（按 selling_currency；mode=fba 生效）"
    )


class AnalyzeDatasetInput(_StrictInput):
    """结构化记录统计与敏感性矩阵计算入参。"""

    records: list[dict[str, Any]] = Field(
        min_length=1,
        description="待分析的记录字典列表（须至少含 1 条有效记录，通常来自 search_* 工具真实输出）",
    )
    metric_field: str = Field(
        default="price_value", description="统计数值字段名（如 price_value、rating_value、moq）"
    )
    group_by: str = Field(default="", description="可选分组字段名（如 source、shop）")
    selling_prices: list[float] | None = Field(
        default=None, description="可选敏感性矩阵售价网格列表；须与 unit_costs 同时非空才生成矩阵"
    )
    unit_costs: list[float] | None = Field(
        default=None, description="可选敏感性矩阵单件成本网格列表；须与 selling_prices 同时非空"
    )
    platform_fee_rate: float = Field(default=0.15, ge=0.0, le=0.79, description="矩阵测算佣金比例")
    shipping_cost: float = Field(default=0.0, ge=0.0, description="矩阵测算单件运费")
    acos_rate: float = Field(default=0.12, ge=0.0, le=0.79, description="矩阵测算广告占比 ACOS")
    return_rate: float = Field(default=0.03, ge=0.0, le=0.49, description="矩阵测算退货损耗率")


class ReadWorkspaceArtifactInput(_StrictInput):
    """工作区超长产物受控回读入参。"""

    artifact_path: str = Field(
        min_length=1,
        description="相对共享工作区根目录的产物文件路径（来自工具返回 artifact_path 或同级协作者消息）",
    )
    offset_lines: int = Field(default=0, ge=0, description="起始行偏移（0-based，支持翻页续读）")
    limit_lines: int = Field(default=80, ge=1, le=300, description="单次最多返回行数（1-300）")
    keyword: str = Field(default="", description="可选大小写不敏感行过滤关键词")
    max_chars: int = Field(
        default=4000, ge=200, le=16000, description="最大返回字符数（200-16000）"
    )


def _closed_object(properties: dict[str, Any]) -> dict[str, Any]:
    """构造严格闭合的对象输出 Schema。"""
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties.keys()),
        "additionalProperties": False,
    }


def _closed_array(properties: dict[str, Any]) -> dict[str, Any]:
    """构造元素为严格闭合对象的数组输出 Schema。"""
    return {"type": "array", "items": _closed_object(properties)}


def _schema_from_model(model: type[BaseModel]) -> dict[str, Any]:
    """把 Pydantic 模型转换为无冗余 title 的标准 JSON Schema。"""
    raw = model.model_json_schema()
    raw.pop("title", None)
    props = {}
    for name, spec in (raw.get("properties") or {}).items():
        clean = dict(spec)
        clean.pop("title", None)
        if "anyOf" in clean and "default" in clean and clean["default"] is None:
            non_null = [item for item in clean["anyOf"] if item.get("type") != "null"]
            if len(non_null) == 1:
                merged = dict(non_null[0])
                for k in ("description", "default"):
                    if k in clean:
                        merged[k] = clean[k]
                clean = merged
        props[name] = clean
    raw["properties"] = props
    return raw


def _dynamic(module: Any, attr: str) -> Callable[..., Any]:
    """按模块属性名动态解析工具实现，保证运行期调用与单测补丁同步生效。"""

    def _invoke(*args: Any, **kwargs: Any) -> Any:
        """在调用瞬间从模块读取最新工具实现并转发参数。"""
        return getattr(module, attr)(*args, **kwargs)

    return _invoke


@dataclass(frozen=True)
class RegisteredTool:
    """单个工具的单一事实源声明（含完整 TDQS/MCP 四维行为注解）。"""

    name: str
    description: str
    input_model: type[BaseModel]
    output_schema: dict[str, Any]
    handler: Callable[..., Any]
    heavy: bool = False
    read_only: bool = True
    destructive: bool = False
    idempotent: bool = True
    open_world: bool = False
    cache_ttl_seconds: int = 0
    max_retries: int = 0
    idempotency_key_param: str = ""

    def input_schema(self) -> dict[str, Any]:
        """生成标准入参 JSON Schema。"""
        return _schema_from_model(self.input_model)

    def annotations(self) -> dict[str, bool]:
        """生成完整 MCP 四维工具语义注解。"""
        return {
            "readOnlyHint": self.read_only,
            "destructiveHint": self.destructive,
            "idempotentHint": self.idempotent,
            "openWorldHint": self.open_world,
        }


BUILTIN_TOOLS: tuple[RegisteredTool, ...] = (
    RegisteredTool(
        name="search_amazon",
        description=(
            "按关键词批量检索 Amazon 美国站（amazon.com）在售商品售价、ASIN、评分与评论数。"
            "适用：竞品价格带调研与类目选品比对；不适用：已拿到 ASIN 或链接查详情时请改用 fetch_product_detail，查国内出厂货源请改用 search_1688。"
            "按 amazon-gateway→Amazon 搜索页→DuckDuckGo→Bing 依次降级；无真实结果返回空列表，price_source 区分真实标价与摘要估价，未知字段为 null。"
        ),
        input_model=SearchAmazonInput,
        output_schema=_closed_array(
            {
                "title": {"type": "string"},
                "url": {"type": "string"},
                "asin": {"type": ["string", "null"]},
                "price_text": {"type": ["string", "null"]},
                "price_value": {"type": ["number", "null"]},
                "currency": {"type": ["string", "null"]},
                "rating_value": {"type": ["number", "null"]},
                "reviews_count": {"type": ["integer", "null"]},
                "is_prime": {"type": ["boolean", "null"]},
                "price_source": {"type": "string"},
                "source": {"type": "string"},
            }
        ),
        handler=_dynamic(search_amazon, "search_amazon"),
        heavy=True,
        open_world=True,
        cache_ttl_seconds=180,
    ),
    RegisteredTool(
        name="search_1688",
        description=(
            "按关键词批量检索 1688 国内批发渠道的源头工厂报价、起订量与销量。"
            "适用：供应链货源寻源与采购成本摸底；不适用：查单条 1688 链接阶梯报价请改用 fetch_product_detail，查海外零售竞品请改用 search_amazon。"
            "优先外部网关，其次本地采集器（依赖运行期组件）；无匹配返回空列表，区间报价不强转为数值，未知字段为 null。"
        ),
        input_model=Search1688Input,
        output_schema=_closed_array(
            {
                "title": {"type": "string"},
                "url": {"type": "string"},
                "price_text": {"type": ["string", "null"]},
                "price_value": {"type": ["number", "null"]},
                "currency": {"type": ["string", "null"]},
                "moq": {"type": ["integer", "null"]},
                "shop": {"type": ["string", "null"]},
                "sales": {"type": ["integer", "null"]},
                "source": {"type": "string"},
            }
        ),
        handler=_dynamic(search_1688, "search_1688"),
        heavy=True,
        open_world=True,
        cache_ttl_seconds=180,
    ),
    RegisteredTool(
        name="search_web",
        description=(
            "全网检索公开网页的市场趋势、消费者口碑、法规资讯与行业报告。"
            "适用：开放式外部信息与评测搜索；不适用：已知 URL 读正文请改用 fetch_web_page，查企业内部文档请改用 search_documents，电商货源比价请改用 search_amazon/search_1688。"
            "按 exa-mcp→外部网关→Bing→DuckDuckGo 降级；无结果返回空列表，单通道通常最多 10 条。"
        ),
        input_model=SearchWebInput,
        output_schema=_closed_array(
            {
                "title": {"type": "string"},
                "url": {"type": "string"},
                "snippet": {"type": ["string", "null"]},
                "source": {"type": "string"},
            }
        ),
        handler=_dynamic(search_web, "search_web"),
        open_world=True,
        cache_ttl_seconds=180,
    ),
    RegisteredTool(
        name="fetch_product_detail",
        description=(
            "结构化抓取单个 Amazon（platform=amazon）或 1688（platform=1688）商品详情页，提取售价、阶梯价、起订量、品牌与五点卖点。"
            "适用：对已锁定的单个 ASIN 或 1688 链接做深挖核验；不适用：按关键词批量搜索请改用 search_amazon/search_1688，抓非电商普通网页请改用 fetch_web_page。"
            "启用固定公网 IP 防 SSRF，遇反爬或参数域名非法时在 status=error 与 error_code 如实反馈，未知字段保持 null。"
        ),
        input_model=FetchProductDetailInput,
        output_schema=_closed_object(
            {
                "platform": {"type": "string", "enum": ["amazon", "1688"]},
                "product_id": {"type": ["string", "null"]},
                "url": {"type": "string"},
                "status": {"type": "string", "enum": ["ok", "error"]},
                "title": {"type": "string"},
                "brand": {"type": ["string", "null"]},
                "shop": {"type": ["string", "null"]},
                "location": {"type": ["string", "null"]},
                "price_text": {"type": ["string", "null"]},
                "price_value": {"type": ["number", "null"]},
                "price_tiers": {"type": "array", "items": {"type": "string"}},
                "currency": {"type": ["string", "null"]},
                "moq": {"type": ["integer", "null"]},
                "rating_value": {"type": ["number", "null"]},
                "reviews_count": {"type": ["integer", "null"]},
                "is_prime": {"type": ["boolean", "null"]},
                "bullet_points": {"type": "array", "items": {"type": "string"}},
                "error": {"type": ["string", "null"]},
                "error_code": {"type": ["string", "null"]},
            }
        ),
        handler=_dynamic(product_detail, "fetch_product_detail"),
        heavy=True,
        open_world=True,
        cache_ttl_seconds=300,
    ),
    RegisteredTool(
        name="fetch_web_page",
        description=(
            "抓取单个公开 http/https 网页并清洗提取纯文本正文。"
            "适用：精读行业文章、官方文档或公告原文；不适用：Amazon/1688 商品详情请改用 fetch_product_detail，企业文档请改用 read_document_section，搜索候选页请先用 search_web。"
            "逐跳校验并固定公网 IP 防 SSRF，仅接收 2 MiB 以内文本响应；超长时截断并置 truncated=true，失败返回 status=error。"
        ),
        input_model=FetchWebPageInput,
        output_schema=_closed_object(
            {
                "url": {"type": "string"},
                "status": {"type": "string", "enum": ["ok", "error"]},
                "title": {"type": "string"},
                "text": {"type": "string"},
                "truncated": {"type": "boolean"},
                "status_code": {"type": ["integer", "null"]},
                "error": {"type": ["string", "null"]},
                "error_code": {"type": ["string", "null"]},
            }
        ),
        handler=_dynamic(web_scraper, "fetch_web_page"),
        heavy=True,
        open_world=True,
        cache_ttl_seconds=300,
    ),
    RegisteredTool(
        name="search_documents",
        description=(
            "在当前用户 RBAC 权限内检索企业内部制度/SOP/产品文档片段（mode=search）或浏览已发布文档目录（mode=list）。"
            "适用：查公司内部规范、资质与内部手册；不适用：已定位 doc_id 需连续阅读整页表格请改用 read_document_section，查外部网页请改用 search_web，查数值报表请改用 query_business_metrics。"
            "纯内部只读不联网；无匹配或未授权返回空列表，非超管结果经敏感词脱敏。"
        ),
        input_model=SearchDocumentsInput,
        output_schema=_closed_array(
            {
                "doc_id": {"type": "string"},
                "code": {"type": "string"},
                "title": {"type": "string"},
                "level": {"type": "integer"},
                "snippet": {"type": "string"},
                "source": {"type": "string"},
            }
        ),
        handler=_dynamic(search_documents, "search_documents"),
        cache_ttl_seconds=120,
    ),
    RegisteredTool(
        name="read_document_section",
        description=(
            "按页面区间或切片区间连续深读指定企业文档（doc_id）的完整上下文与表格。"
            "适用：search_documents 片段不足以还原完整条款或表格时精读全文；不适用：未知 doc_id 时先调用 search_documents(mode=list/search)，工作区产物请改用 read_workspace_artifact。"
            "纯内部只读不联网，强制校验主体 RBAC 权限，无权或不存在直接返回 403 错误，page_start>0 时优先按页读取并覆盖切片参数。"
        ),
        input_model=ReadDocumentSectionInput,
        output_schema=_closed_object(
            {
                "doc_id": {"type": "string"},
                "title": {"type": "string"},
                "level": {"type": "integer"},
                "version": {"type": "integer"},
                "chunk_count": {"type": "integer"},
                "content": {"type": "string"},
                "truncated": {"type": "boolean"},
                "source": {"type": "string"},
            }
        ),
        handler=_dynamic(search_documents, "read_document_section"),
        cache_ttl_seconds=120,
    ),
    RegisteredTool(
        name="query_business_metrics",
        description=(
            "浏览已授权企业经营指标目录（action=list）或查询内部销售额、订单量、退货率与毛利明细（action=query）。"
            "适用：统计汇总类企业内部 BI 经营指标；不适用：查单个 SKU 实时库存或单笔订单状态请改用 query_internal_inventory，查文本制度请改用 search_documents。"
            "纯内部只读不联网，严格执行主体 RBAC 与字段级权限校验，未授权指标直接报 403 拒绝，不跨主体透传。"
        ),
        input_model=QueryBusinessMetricsInput,
        output_schema=_closed_object(
            {
                "action": {"type": "string", "enum": ["query", "list"]},
                "metric_key": {"type": "string"},
                "metric_name": {"type": "string"},
                "unit": {"type": "string"},
                "level": {"type": "integer"},
                "columns": {"type": "array", "items": {"type": "string"}},
                "rows": {"type": "array", "items": {"type": "array"}},
                "row_count": {"type": "integer"},
                "catalog": {"type": "array", "items": {"type": "object"}},
                "source": {"type": "string"},
            }
        ),
        handler=_dynamic(business_tools, "query_business_metrics"),
        cache_ttl_seconds=60,
    ),
    RegisteredTool(
        name="query_internal_inventory",
        description=(
            "按精确 SKU 编号或订单号查询企业内部实时库存（kind=stock）与订单状态（kind=orders）。"
            "适用：核验具体货号库存数量、售价或单个订单履约状态；不适用：按日/渠道看聚合趋势报表请改用 query_business_metrics。"
            "纯内部只读不联网，校验租户与组织权限并按角色脱敏；找不到记录时返回 available=false 而非虚构库存。"
        ),
        input_model=QueryInternalInventoryInput,
        output_schema=_closed_object(
            {
                "kind": {"type": "string", "enum": ["stock", "orders"]},
                "identifier": {"type": "string"},
                "available": {"type": "boolean"},
                "record": {"type": "object"},
                "reason": {"type": "string"},
                "source": {"type": "string"},
            }
        ),
        handler=_dynamic(business_tools, "query_internal_inventory"),
        cache_ttl_seconds=30,
    ),
    RegisteredTool(
        name="get_exchange_rate",
        description=(
            "查询两种 ISO 4217 货币间的实时参考汇率。"
            "适用：仅需汇率牌价或跨币种换算系数；不适用：完整测算商品毛利、ROI 或 FBA 到岸利润请直接调用 calculate_unit_economics（内部可自动查汇率）。"
            "同币种直接返回 1.0，异币种联网查询并带 1 小时有界缓存，网络不可用时明确报错不返回假汇率。"
        ),
        input_model=GetExchangeRateInput,
        output_schema=_closed_object(
            {
                "base_currency": {"type": "string"},
                "target_currency": {"type": "string"},
                "rate": {"type": "number"},
                "as_of": {"type": "string"},
                "source": {"type": "string"},
            }
        ),
        handler=_dynamic(exchange_rate, "get_exchange_rate"),
        open_world=True,
        cache_ttl_seconds=600,
    ),
    RegisteredTool(
        name="get_current_time",
        description=(
            "读取系统当前精确日期、星期偏移与 IANA 时区时间。"
            "适用：需要基准时间判断促销截单、版本生效或数据时效；不适用：查询具体业务订单时间或历史报表请改用 query_internal_inventory/query_business_metrics。"
            "纯本地系统时钟读取、无外部网络请求，因结果随时间推进故每次均为非幂等实时读数。"
        ),
        input_model=GetCurrentTimeInput,
        output_schema=_closed_object(
            {
                "current_time": {"type": "string"},
                "timezone": {"type": "string"},
            }
        ),
        handler=_dynamic(current_time, "get_current_time"),
        idempotent=False,
    ),
    RegisteredTool(
        name="calculate_unit_economics",
        description=(
            "确定性精算单品毛利、净利、ROI、盈亏平衡售价与最大允许 CPA，支持常规模式（mode=standard）与跨境 FBA 全链路模式（mode=fba）。"
            "适用：基于真实售价与采购成本做精确财务核算；不适用：对多条采集结果做价格分布统计或生成售价×成本敏感性网格请改用 analyze_dataset。"
            "当 exchange_rate<=0 且销售/采购币种不同时会联网查实时汇率，非 FBA 模式下的 FBA 专属字段返回 null。"
        ),
        input_model=CalculateUnitEconomicsInput,
        output_schema=_closed_object(
            {
                "mode": {"type": "string", "enum": ["standard", "fba"]},
                "currency": {"type": "string"},
                "selling_price": {"type": "number"},
                "fx_rate_used": {"type": "number"},
                "fx_source": {"type": "string"},
                "unit_cost": {"type": "number"},
                "landed_cost": {"type": "number"},
                "platform_fee": {"type": "number"},
                "ad_spend": {"type": "number"},
                "return_loss": {"type": "number"},
                "gross_profit": {"type": "number"},
                "net_profit": {"type": "number"},
                "gross_margin_pct": {"type": "number"},
                "net_margin_pct": {"type": "number"},
                "roi_pct": {"type": "number"},
                "breakeven_price": {"type": "number"},
                "max_cpa": {"type": "number"},
                "size_tier": {"type": ["string", "null"]},
                "volumetric_weight_kg": {"type": ["number", "null"]},
                "billable_weight_kg": {"type": ["number", "null"]},
                "first_leg_freight": {"type": ["number", "null"]},
                "customs_duty": {"type": ["number", "null"]},
                "vat_amount": {"type": ["number", "null"]},
                "fba_fulfillment_fee": {"type": ["number", "null"]},
                "monthly_storage_fee": {"type": ["number", "null"]},
            }
        ),
        handler=_dynamic(unit_economics, "calculate_unit_economics"),
        open_world=True,
    ),
    RegisteredTool(
        name="analyze_dataset",
        description=(
            "对已采集的商品/报价记录列表执行确定性分位数统计（P25/中位数/P75）、分组汇总与二维售价-成本利润敏感性矩阵计算。"
            "适用：汇总大量检索结果价格带并推演定价空间；不适用：单一 SKU 的详细 FBA 头程关税精算请改用 calculate_unit_economics。"
            "纯本地确定性数学计算、不访问外部网络；须传入真实工具输出记录，数值缺失项自动剔除统计。"
        ),
        input_model=AnalyzeDatasetInput,
        output_schema=_closed_object(
            {
                "metric_field": {"type": "string"},
                "total_records": {"type": "integer"},
                "summary": {"type": "object"},
                "groups": {"type": "object"},
                "sensitivity_matrix": {"type": "array", "items": {"type": "object"}},
                "source": {"type": "string"},
            }
        ),
        handler=_dynamic(dataset_analytics, "analyze_dataset"),
    ),
    RegisteredTool(
        name="read_workspace_artifact",
        description=(
            "按行偏移或关键词分页回读当前调研工作区中已落盘的溢出结果或协作共享文件。"
            "适用：读取截断后保存为 artifact_path 的原始工具全量数据或同级共享工件；不适用：读企业知识库 PDF 请改用 read_document_section。"
            "纯本地工作区只读不联网，严格锁定工作区根目录防路径穿越（越界报 403），文件不存在返回 exists=false 而非报错。"
        ),
        input_model=ReadWorkspaceArtifactInput,
        output_schema=_closed_object(
            {
                "artifact_path": {"type": "string"},
                "exists": {"type": "boolean"},
                "total_lines": {"type": "integer"},
                "returned_lines": {"type": "integer"},
                "content": {"type": "string"},
                "truncated": {"type": "boolean"},
                "source": {"type": "string"},
            }
        ),
        handler=_dynamic(workspace_artifact, "read_workspace_artifact"),
    ),
)

_BY_NAME: dict[str, RegisteredTool] = {item.name: item for item in BUILTIN_TOOLS}


def get_registered_tool(name: str) -> RegisteredTool | None:
    """按名称查询内置声明式工具定义。"""
    return _BY_NAME.get(name)


def is_heavy_tool(name: str) -> bool:
    """判断工具是否属于需分配隔离抓取池的重型外部采集工具。"""
    tool = _BY_NAME.get(name)
    return bool(tool and tool.heavy)
