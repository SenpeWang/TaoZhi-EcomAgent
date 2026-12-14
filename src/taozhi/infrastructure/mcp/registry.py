"""声明式 MCP 工具注册表（单一事实源：入参模型、出参契约与执行元数据）。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from taozhi.infrastructure.tools import (
    amazon_listing,
    business_tools,
    current_time,
    dataset_analytics,
    exchange_rate,
    offer_1688,
    search_1688,
    search_amazon,
    search_documents,
    search_web,
    unit_economics,
    web_scraper,
    workspace_artifact,
)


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
    """Amazon 商品关键词搜索入参。"""

    query: str = Field(min_length=1, description="英文或中文检索关键词（例如 iphone 16 case）")
    limit: int = Field(
        default=10, ge=1, le=20, description="返回商品条数上限；商品页单页通常不超过 20 条"
    )
    timeout: float = Field(
        default=12.0, ge=1, le=120, description="单次请求超时时间（秒），通常无需设置"
    )


class Search1688Input(_StrictInput):
    """1688 批发货源关键词检索入参。"""

    keyword: str = Field(min_length=1, description="1688 检索关键词")
    limit: int = Field(default=20, ge=1, le=50, description="返回条目上限")
    timeout: float = Field(
        default=90.0, ge=1, le=120, description="单次请求超时时间（秒），通常无需设置"
    )


class SearchWebInput(_StrictInput):
    """全网公开资讯与口碑检索入参。"""

    query: str = Field(min_length=1, description="搜索关键词或调研主题")
    limit: int = Field(
        default=10, ge=1, le=20, description="返回条数上限；单通道单页通常不超过 10 条"
    )
    timeout: float = Field(
        default=12.0, ge=1, le=120, description="单次请求超时时间（秒），通常无需设置"
    )


class SearchDocumentsInput(_StrictInput):
    """企业内部受控知识库检索入参。"""

    query: str = Field(min_length=1, description="文档编号、标题或正文关键词")
    limit: int = Field(default=5, ge=1, le=20, description="返回文档数上限")
    timeout: float = Field(
        default=10.0, ge=1, le=60, description="单次检索超时时间（秒），通常无需设置"
    )


class ListDocumentsInput(_StrictInput):
    """已发布企业文档目录浏览入参。"""

    query: str = Field(default="", description="可选标题或编号过滤词")
    level: int = Field(
        default=0, ge=0, le=3, description="可选密级过滤（0 表示不限，1-3 表示 L1-L3）"
    )
    limit: int = Field(default=20, ge=1, le=50, description="最多返回文档条目数")


class ReadDocumentSectionInput(_StrictInput):
    """企业文档指定页码或切片深读入参。"""

    doc_id: str = Field(min_length=1, description="企业文档编号（如 DOC_001）")
    page_start: int = Field(default=0, ge=0, description="起始页码（>0 时按页码范围读取）")
    page_end: int = Field(default=0, ge=0, description="结束页码")
    ordinal_start: int = Field(default=0, ge=0, description="起始切片序号（未指定页码时生效）")
    ordinal_end: int = Field(default=5, ge=0, description="结束切片序号")
    max_chars: int = Field(default=4000, ge=200, le=16000, description="最大返回字符数")


class FetchWebPageInput(_StrictInput):
    """受控公网网页正文抓取入参。"""

    url: str = Field(min_length=1, description="目标网页 URL（仅公网 HTTP/HTTPS）")
    max_chars: int = Field(default=4000, ge=200, le=20000, description="最多截取的纯文字数")
    timeout: float = Field(
        default=10.0, ge=1, le=60, description="单跳请求超时时间（秒），通常无需设置"
    )


class FetchAmazonListingInput(_StrictInput):
    """Amazon 单品详情页解析入参。"""

    asin_or_url: str = Field(
        min_length=1, description="10 位 Amazon ASIN 或包含 /dp/<ASIN> 的商品页链接"
    )
    timeout: float = Field(default=12.0, ge=1, le=60, description="请求超时时间（秒）")


class Fetch1688OfferDetailInput(_StrictInput):
    """1688 商品详情与阶梯报价解析入参。"""

    url: str = Field(min_length=1, description="1688 商品详情页链接（detail.1688.com）")
    timeout: float = Field(default=12.0, ge=1, le=60, description="请求超时时间（秒）")


class GetExchangeRateInput(_StrictInput):
    """实时货币汇率查询入参。"""

    base_currency: str = Field(
        default="USD", min_length=3, max_length=3, description="源货币三位代码，默认 USD"
    )
    target_currency: str = Field(
        default="CNY", min_length=3, max_length=3, description="目标货币三位代码，默认 CNY"
    )
    timeout: float = Field(default=8.0, ge=1, le=30, description="请求超时时间（秒）")


class CalculateUnitEconomicsInput(_StrictInput):
    """跨境电商单品毛利与盈亏平衡测算入参。"""

    selling_price: float = Field(
        ge=0.01, description="单件销售价格（按 selling_currency 计价，大于 0）"
    )
    procurement_cost: float = Field(
        ge=0.0, description="单件采购出厂价（按 procurement_currency 计价）"
    )
    selling_currency: str = Field(
        default="USD", min_length=3, max_length=3, description="销售币种 ISO 代码，默认 USD"
    )
    procurement_currency: str = Field(
        default="CNY", min_length=3, max_length=3, description="采购币种 ISO 代码，默认 CNY"
    )
    exchange_rate: float = Field(
        default=0.0, ge=0.0, description="1 单位采购币折算销售币的汇率；<=0 时自动调用实时汇率"
    )
    shipping_cost: float = Field(
        default=0.0, ge=0.0, description="头程+尾程单件运费（按 selling_currency 计价）"
    )
    platform_fee_rate: float = Field(
        default=0.15, ge=0.0, le=0.79, description="平台佣金比例（0-0.79，默认 0.15）"
    )
    ad_cost: float = Field(
        default=0.0, ge=0.0, description="单件广告推广费 CPA（按 selling_currency 计价）"
    )
    return_rate: float = Field(
        default=0.03, ge=0.0, le=0.49, description="退换货损耗率（0-0.49，默认 0.03）"
    )


class CalculateFbaLandedCostInput(_StrictInput):
    """Amazon FBA 到岸成本与净利润精准估算入参。"""

    selling_price: float = Field(ge=0.01, description="销售单价（按 selling_currency 计价）")
    procurement_cost: float = Field(
        ge=0.0, description="采购出厂价（按 procurement_currency 计价）"
    )
    selling_currency: str = Field(
        default="USD", min_length=3, max_length=3, description="销售币种 ISO 代码"
    )
    procurement_currency: str = Field(
        default="CNY", min_length=3, max_length=3, description="采购币种 ISO 代码"
    )
    exchange_rate: float = Field(default=0.0, ge=0.0, description="汇率；<=0 时自动查实时汇率")
    unit_weight_kg: float = Field(default=0.3, gt=0.0, description="单件实重（千克）")
    length_cm: float = Field(default=20.0, gt=0.0, description="包装长度（厘米）")
    width_cm: float = Field(default=15.0, gt=0.0, description="包装宽度（厘米）")
    height_cm: float = Field(default=5.0, gt=0.0, description="包装高度（厘米）")
    freight_rate_per_kg: float = Field(
        default=6.0, ge=0.0, description="头程物流单价（按 selling_currency/kg）"
    )
    duty_rate: float = Field(default=0.05, ge=0.0, le=1.0, description="关税税率（0-1.0）")
    vat_rate: float = Field(default=0.0, ge=0.0, le=0.5, description="VAT/消费税率（0-0.5）")
    referral_fee_rate: float = Field(default=0.15, ge=0.0, le=0.79, description="平台类目佣金比例")
    fba_fulfillment_fee: float = Field(
        default=0.0, ge=0.0, description="显式指定 FBA 配送费；<=0 时按尺寸重量段估算"
    )
    monthly_storage_fee: float = Field(default=0.15, ge=0.0, description="单件月度仓储费")
    acos_rate: float = Field(
        default=0.15, ge=0.0, le=0.79, description="广告花费占比 ACOS（0-0.79）"
    )
    return_rate: float = Field(default=0.03, ge=0.0, le=0.49, description="退货损耗率（0-0.49）")


class ListBusinessMetricsInput(_StrictInput):
    """已授权企业经营指标目录列表入参。"""

    limit: int = Field(default=30, ge=1, le=100, description="最多返回的已授权指标条目数")


class QueryBusinessMetricsInput(_StrictInput):
    """受控企业经营语义指标查询入参。"""

    query: str = Field(
        default="",
        description="指标自然语言描述（如 销售额、退货率）；未传 metric_key 时按关键词匹配",
    )
    metric_key: str = Field(default="", description="精确语义指标键（如 biz.gsv、biz.order_count）")
    days: int = Field(default=30, ge=1, le=365, description="统计最近天数（1-365）")
    limit: int = Field(default=20, ge=1, le=100, description="最多返回行数（1-100）")
    start_date: str = Field(default="", description="可选起始日期 YYYY-MM-DD")
    end_date: str = Field(default="", description="可选结束日期 YYYY-MM-DD")
    filters: dict[str, str] | None = Field(default=None, description="可选维度等值过滤字典")


class QueryInternalInventoryInput(_StrictInput):
    """受控内部库存与订单状态查询入参。"""

    kind: str = Field(
        pattern="^(stock|orders)$",
        description="查询类型：stock（商品库存与售价）或 orders（订单状态）",
    )
    identifier: str = Field(min_length=1, description="SKU 编号或订单编号（非空）")


class ReadWorkspaceArtifactInput(_StrictInput):
    """智能体共享工作区产物文件分页读取入参。"""

    artifact_path: str = Field(min_length=1, description="工作区产物相对路径")
    offset_lines: int = Field(default=0, ge=0, description="起始行偏移（0-based）")
    limit_lines: int = Field(default=80, ge=1, le=300, description="本次读取行数")
    keyword: str = Field(default="", description="可选行过滤关键词")
    max_chars: int = Field(default=4000, ge=200, le=16000, description="最大返回字符数")


class AnalyzeDatasetInput(_StrictInput):
    """结构化调研数据集分布与敏感性矩阵计算入参。"""

    records: list[dict[str, Any]] = Field(
        description="待统计分析的字典记录列表（如搜索条目或报价列表）"
    )
    metric_field: str = Field(
        default="price_value", description="统计字段名（如 price_value、rating_value）"
    )
    group_by: str = Field(default="", description="可选分组字段名（如 source、shop）")
    selling_prices: list[float] | None = Field(default=None, description="可选敏感性矩阵售价网格")
    unit_costs: list[float] | None = Field(default=None, description="可选敏感性矩阵单件成本网格")
    platform_fee_rate: float = Field(default=0.15, ge=0.0, le=0.79, description="平台佣金比例")
    shipping_cost: float = Field(default=0.0, ge=0.0, description="单件物流运费")
    acos_rate: float = Field(default=0.12, ge=0.0, le=0.79, description="广告占比 ACOS")
    return_rate: float = Field(default=0.03, ge=0.0, le=0.49, description="退货损耗率")


class GetCurrentTimeInput(_StrictInput):
    """当前时间与时区查询入参。"""

    timezone: str = Field(
        default=current_time.DEFAULT_TIMEZONE,
        min_length=1,
        description="IANA 时区名称，如 Asia/Shanghai 或 UTC",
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
    """单个工具的单一事实源声明。"""

    name: str
    description: str
    input_model: type[BaseModel]
    output_schema: dict[str, Any]
    handler: Callable[..., Any]
    heavy: bool = False
    read_only: bool = True
    idempotent: bool = True
    cache_ttl_seconds: int = 0

    def input_schema(self) -> dict[str, Any]:
        """生成标准入参 JSON Schema。"""
        return _schema_from_model(self.input_model)

    def annotations(self) -> dict[str, bool]:
        """生成 MCP 工具语义注解。"""
        return {
            "readOnlyHint": self.read_only,
            "idempotentHint": self.idempotent,
        }


BUILTIN_TOOLS: tuple[RegisteredTool, ...] = (
    RegisteredTool(
        name="search_amazon",
        description=(
            "检索 Amazon 商品的美元售价、评分、评论数与 ASIN；依次尝试外部网关、Amazon 搜索页、"
            "DuckDuckGo / Bing 定向检索；无真实结果时返回空列表，不编造数据。"
            "输出字段：title、url、asin、price_text、price_value、currency、rating_value、"
            "reviews_count、is_prime、price_source、source；未知值一律为 null，"
            "price_source 区分商品页报价、网关报价与搜索摘要报价；source 取值 "
            "amazon-gateway、amazon、amazon-ddg、amazon-bing；仅支持 amazon.com 与美元。"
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
        cache_ttl_seconds=180,
    ),
    RegisteredTool(
        name="search_1688",
        description=(
            "检索 1688 批发渠道的源头工厂报价、销量与供应商线索；优先外部网关，其次本地 "
            "Playwright 采集（需运行时已安装采集器）；无匹配时返回空列表。"
            "输出字段：title、url、price_text、price_value、currency、moq、shop、sales、source；"
            "currency 在解析出单价时为 CNY（否则为 null），moq 与 shop 只在通道返回时提供，"
            "source 取值 1688-gateway、1688-local；缺 url 的条目会被丢弃，未知值为 null。"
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
        cache_ttl_seconds=180,
    ),
    RegisteredTool(
        name="search_web",
        description=(
            "检索公开网页的行业趋势、卖点与用户评价；依次尝试远端 MCP、外部检索网关、"
            "Bing、DuckDuckGo；无匹配时返回空列表。"
            "输出字段：title、url、snippet、source；snippet 缺失为 null，source 取值 exa-mcp、"
            "gateway、bing、duckduckgo；实际返回条数受通道单页上限约束（通常不超过 10 条）。"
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
        cache_ttl_seconds=180,
    ),
    RegisteredTool(
        name="search_documents",
        description=(
            "在当前企业文档库中按主体 RBAC 权限执行只读混合检索（制度、SOP、质量与产品文档），"
            "只读、不访问外部网络；无匹配或未授权文档返回空列表。"
            "输出字段：doc_id、code、title、level（文档密级整数）、snippet、source（local-document）。"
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
        name="list_documents",
        description="按主体 RBAC 权限浏览当前已发布企业文档目录，可按标题关键词或密级筛选，只读返回 doc_id、title、level 与 scope。",
        input_model=ListDocumentsInput,
        output_schema=_closed_array(
            {
                "doc_id": {"type": "string"},
                "title": {"type": "string"},
                "level": {"type": "integer"},
                "scope": {"type": "string"},
                "version": {"type": "integer"},
                "source": {"type": "string"},
            }
        ),
        handler=_dynamic(search_documents, "list_documents"),
        cache_ttl_seconds=120,
    ),
    RegisteredTool(
        name="read_document_section",
        description="在主体 RBAC 权限约束下连续深读指定 doc_id 的页码区间或切片区间，保留完整表格与条款上下文。",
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
        name="fetch_web_page",
        description=(
            "抓取公网 HTTP/HTTPS 网页并提取正文；直连时逐跳校验并固定解析 IP，代理与 MCP "
            "回退仅做公网校验；仅接受文本响应且响应体上限 2 MiB；返回 url、status、title、"
            "text、truncated、status_code、error、error_code；失败时 text 为空并在 error 给出"
            "中文原因，正文被 max_chars 截断时 truncated 为 true；解析不到公网地址的域名会被拒绝。"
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
        cache_ttl_seconds=300,
    ),
    RegisteredTool(
        name="fetch_amazon_listing",
        description=(
            "抓取单个 Amazon 商品详情页（支持 10 位 ASIN 或 dp 链接），解析商品标题、品牌、售价、评分、"
            "评论数、Prime 与五点卖点；固定公网 IP 防 SSRF，被反爬时降级抓取并如实标注状态。"
        ),
        input_model=FetchAmazonListingInput,
        output_schema=_closed_object(
            {
                "asin": {"type": "string"},
                "url": {"type": "string"},
                "status": {"type": "string", "enum": ["ok", "error"]},
                "title": {"type": "string"},
                "brand": {"type": ["string", "null"]},
                "price_text": {"type": ["string", "null"]},
                "price_value": {"type": ["number", "null"]},
                "currency": {"type": ["string", "null"]},
                "rating_value": {"type": ["number", "null"]},
                "reviews_count": {"type": ["integer", "null"]},
                "is_prime": {"type": ["boolean", "null"]},
                "bullet_points": {"type": "array", "items": {"type": "string"}},
                "error": {"type": ["string", "null"]},
                "error_code": {"type": ["string", "null"]},
            }
        ),
        handler=_dynamic(amazon_listing, "fetch_amazon_listing"),
        heavy=True,
        cache_ttl_seconds=300,
    ),
    RegisteredTool(
        name="fetch_1688_offer_detail",
        description=(
            "抓取单个 1688 商品详情页，提取阶梯报价 price_tiers、起订量 moq、供应商店铺与产区信息；"
            "支持详情网关或公网抓包，字段缺失时为 null，绝不虚构报价。"
        ),
        input_model=Fetch1688OfferDetailInput,
        output_schema=_closed_object(
            {
                "offer_id": {"type": ["string", "null"]},
                "url": {"type": "string"},
                "status": {"type": "string", "enum": ["ok", "error"]},
                "title": {"type": "string"},
                "price_text": {"type": ["string", "null"]},
                "price_tiers": {"type": "array", "items": {"type": "string"}},
                "moq": {"type": ["integer", "null"]},
                "shop": {"type": ["string", "null"]},
                "location": {"type": ["string", "null"]},
                "error": {"type": ["string", "null"]},
                "error_code": {"type": ["string", "null"]},
            }
        ),
        handler=_dynamic(offer_1688, "fetch_1688_offer_detail"),
        heavy=True,
        cache_ttl_seconds=300,
    ),
    RegisteredTool(
        name="get_exchange_rate",
        description=(
            "查询两种货币之间的实时参考汇率（ISO 4217 三位代码，如 USD、CNY、EUR、GBP），带 1 小时缓存；"
            "同币种返回 1.0，网络不可用时明确报错而非返回虚假汇率。"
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
        cache_ttl_seconds=600,
    ),
    RegisteredTool(
        name="calculate_unit_economics",
        description=(
            "确定性电商单品利润与 ROI 精算器：按售价、采购成本、汇率（<=0 时自动查真实汇率）、头程物流、"
            "平台佣金、广告与退货损耗核算毛利率、净利率、ROI、盈亏平衡售价及最大允许 CPA。"
        ),
        input_model=CalculateUnitEconomicsInput,
        output_schema=_closed_object(
            {
                "currency": {"type": "string"},
                "selling_price": {"type": "number"},
                "fx_rate_used": {"type": "number"},
                "fx_source": {"type": "string"},
                "unit_cost": {"type": "number"},
                "landed_cost": {"type": "number"},
                "platform_fee": {"type": "number"},
                "return_loss": {"type": "number"},
                "gross_profit": {"type": "number"},
                "net_profit": {"type": "number"},
                "gross_margin_pct": {"type": "number"},
                "net_margin_pct": {"type": "number"},
                "roi_pct": {"type": "number"},
                "breakeven_price": {"type": "number"},
                "max_cpa": {"type": "number"},
            }
        ),
        handler=_dynamic(unit_economics, "calculate_unit_economics"),
    ),
    RegisteredTool(
        name="calculate_fba_landed_cost",
        description="确定性跨境 FBA 全链路落地成本精算器：计算体积重、头程运费、关税、VAT、FBA 尺寸分段尾程费与单件净利。",
        input_model=CalculateFbaLandedCostInput,
        output_schema=_closed_object(
            {
                "currency": {"type": "string"},
                "selling_price": {"type": "number"},
                "fx_rate_used": {"type": "number"},
                "fx_source": {"type": "string"},
                "size_tier": {"type": "string"},
                "volumetric_weight_kg": {"type": "number"},
                "billable_weight_kg": {"type": "number"},
                "unit_cost": {"type": "number"},
                "first_leg_freight": {"type": "number"},
                "customs_duty": {"type": "number"},
                "vat_amount": {"type": "number"},
                "fba_fulfillment_fee": {"type": "number"},
                "monthly_storage_fee": {"type": "number"},
                "referral_fee": {"type": "number"},
                "ad_spend": {"type": "number"},
                "return_loss": {"type": "number"},
                "landed_cost": {"type": "number"},
                "net_profit": {"type": "number"},
                "net_margin_pct": {"type": "number"},
                "roi_pct": {"type": "number"},
            }
        ),
        handler=_dynamic(unit_economics, "calculate_fba_landed_cost"),
    ),
    RegisteredTool(
        name="list_business_metrics",
        description="在主体 RBAC 权限约束下浏览可用的企业语义层经营指标目录、支持维度与计量单位。",
        input_model=ListBusinessMetricsInput,
        output_schema=_closed_array(
            {
                "metric_key": {"type": "string"},
                "name": {"type": "string"},
                "unit": {"type": "string"},
                "level": {"type": "integer"},
                "dimensions": {"type": "array", "items": {"type": "string"}},
                "aliases": {"type": "array", "items": {"type": "string"}},
                "source": {"type": "string"},
            }
        ),
        handler=_dynamic(business_tools, "list_business_metrics"),
        cache_ttl_seconds=120,
    ),
    RegisteredTool(
        name="query_business_metrics",
        description=(
            "在主体 RBAC 权限约束下只读查询企业语义层经营指标（销售额、订单量、退货率、毛利等）；"
            "支持起止日期与维度过滤，仅返回当前用户有权查看的指标行，未授权直接拒绝。"
        ),
        input_model=QueryBusinessMetricsInput,
        output_schema=_closed_object(
            {
                "metric_key": {"type": "string"},
                "metric_name": {"type": "string"},
                "unit": {"type": "string"},
                "level": {"type": "integer"},
                "columns": {"type": "array", "items": {"type": "string"}},
                "rows": {"type": "array", "items": {"type": "array"}},
                "row_count": {"type": "integer"},
                "source": {"type": "string"},
            }
        ),
        handler=_dynamic(business_tools, "query_business_metrics"),
        cache_ttl_seconds=60,
    ),
    RegisteredTool(
        name="query_internal_inventory",
        description=(
            "在主体 RBAC 权限约束下查询企业内部单品实时库存（stock）或订单状态（orders）快照；"
            "校验租户与组织节点归属并按角色脱敏。"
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
        name="read_workspace_artifact",
        description="按行偏移或关键词分页回读当前调研工作区中已落盘的超长工具原始输出文件。",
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
    RegisteredTool(
        name="analyze_dataset",
        description="对已采集的商品/报价/经营记录执行确定性分位数（P25/中位数/P75）统计与二维售价-成本利润敏感性计算。",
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
        name="get_current_time",
        description="读取当前日期和时间，可指定 IANA 时区；输出 current_time（ISO 8601，含 UTC 偏移）与 timezone 两个字段。",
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
)

_BY_NAME: dict[str, RegisteredTool] = {item.name: item for item in BUILTIN_TOOLS}


def get_registered_tool(name: str) -> RegisteredTool | None:
    """按名称查询内置声明式工具定义。"""
    return _BY_NAME.get(name)


def is_heavy_tool(name: str) -> bool:
    """判断工具是否属于需分配隔离抓取池的重型外部采集工具。"""
    tool = _BY_NAME.get(name)
    return bool(tool and tool.heavy)
