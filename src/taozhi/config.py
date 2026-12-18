"""淘智 (TaoZhi) 全局运行配置与环境加载中心。

统一维护模型网关配置 (`Settings`) 与企业运行时配置 (`Config`)：
1. `.env.example` —— 公开模板，复制为私有 `.env` 后填写真实值；
2. `.env` —— 本地私有的模型、数据库、中间件与凭证；
3. `config/test.env` —— 提交入库的免密测试环境，本地与远端 CI 共用。

环境文件唯一由 python-dotenv 载入，优先级固定为：
进程环境 > `ECOM_ENV_FILE` 指定文件 > 按 `ECOM_MODE` 选择的文件 > 代码默认值。
严格遵循 Google Python Style 规范。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from dotenv import dotenv_values
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT: Path = Path(__file__).resolve().parents[2]


def resolve_env_file(mode: str) -> Path:
    """按显式覆盖、测试模式、本地默认的顺序解析环境文件。

    Args:
        mode: 运行模式，取值为 production 或 test。

    Returns:
        当前模式使用的环境文件路径。
    """
    explicit = os.environ.get("ECOM_ENV_FILE")
    if explicit:
        return Path(explicit)
    if mode == "test":
        return PROJECT_ROOT / "config" / "test.env"
    return PROJECT_ROOT / ".env"


def load_env(mode: str | None = None) -> dict[str, str]:
    """合并环境文件与进程环境，进程环境优先。

    Args:
        mode: 运行模式；省略时读取 ECOM_MODE，缺省为 production。

    Returns:
        非空环境变量映射。
    """
    source = resolve_env_file(mode or os.environ.get("ECOM_MODE", "production"))
    file_values = dotenv_values(source) if source.is_file() else {}
    merged = {**file_values, **os.environ}
    return {key: str(value) for key, value in merged.items() if value is not None}


def _parse_bool(raw: str | None, default: bool = False) -> bool:
    """将环境变量字符串宽松解析为布尔值。"""
    if raw is None:
        return default
    cleaned = str(raw).strip().lower()
    if not cleaned:
        return default
    return cleaned in ("1", "true", "yes")


class Settings(BaseSettings):
    """系统级配置。所有字段均可在 .env / 环境变量中覆盖。"""

    model_config = SettingsConfigDict(
        env_file=(),
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
        case_sensitive=False,
    )

    base_url: str = Field(default="https://token.sensenova.cn/v1", alias="BASE_URL")
    api_key: str = Field(default="", alias="API_KEY")
    model: str = Field(default="sensenova-6.9-flash", alias="MODEL")

    llm_max_tokens: int = 8192
    llm_timeout: int = 180
    llm_call_budget_seconds: float = Field(default=150.0, gt=0.0, le=600.0)

    sensenova_cn_secondary_api_key: str = Field(default="", alias="SENSENOVA_CN_SECONDARY_API_KEY")
    sensenova_overseas_base_url: str = Field(
        default="https://token.sensenova.ai/v1", alias="SENSENOVA_OVERSEAS_BASE_URL"
    )
    sensenova_overseas_api_key: str = Field(default="", alias="SENSENOVA_OVERSEAS_API_KEY")
    sensenova_overseas_model: str = Field(
        default="sensenova-6.9-flash", alias="SENSENOVA_OVERSEAS_MODEL"
    )
    dots_base_url: str = Field(
        default="https://note3-prev-api.askdiandian.com/v1", alias="DOTS_BASE_URL"
    )
    dots_api_key: str = Field(default="", alias="DOTS_API_KEY")
    dots_model: str = Field(default="dots3-note-prev", alias="DOTS_MODEL")
    bailian_base_url: str = Field(
        default="https://dashscope.aliyuncs.com/compatible-mode/v1", alias="BAILIAN_BASE_URL"
    )
    bailian_api_key: str = Field(default="", alias="BAILIAN_API_KEY")
    bailian_model: str = Field(default="deepseek-v4.1-flash", alias="BAILIAN_MODEL")
    strong_model: str = Field(default="", alias="ECOM_STRONG_MODEL")
    llm_enable_thinking: bool = Field(default=False, alias="ECOM_LLM_ENABLE_THINKING")

    research_max_turns: int = Field(default=5, ge=1, le=20)
    research_max_parallel_subagents: int = Field(default=4, ge=1, le=8)
    research_max_subagent_steps: int = Field(default=3, ge=1, le=8)
    research_task_max_steps: int = Field(default=12, ge=2, le=50)
    research_task_step_title_chars: int = Field(default=120, ge=10, le=500)
    research_task_step_notes_chars: int = Field(default=500, ge=0, le=2000)
    research_subagent_join_seconds: float = Field(default=5.0, gt=0.0, le=60.0)

    memory_recall_enabled: bool = True
    memory_long_term_limit: int = Field(default=8, ge=1, le=50)
    memory_min_confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    memory_recency_half_life_days: float = Field(default=30.0, gt=0.0)
    memory_context_budget_tokens: int = Field(default=1200, ge=200, le=8000)
    memory_report_excerpt_chars: int = Field(default=250, ge=50, le=4000)
    memory_evidence_excerpt_chars: int = Field(default=300, ge=50, le=4000)

    context_compression_enabled: bool = True
    context_budget_tokens: int = Field(default=6000, ge=1000, le=64000)
    context_compact_threshold: float = Field(default=0.75, gt=0.0, le=1.0)
    context_keep_recent_items: int = Field(default=2, ge=0, le=20)
    context_observation_preview_chars: int = Field(default=1500, ge=100, le=8000)
    context_evidence_budget_tokens: int = Field(default=6000, ge=200, le=32000)
    context_conversation_digest_tokens: int = Field(default=600, ge=100, le=8000)
    context_summary_max_tokens: int = Field(default=400, ge=64, le=2048)
    context_compaction_history_limit: int = Field(default=20, ge=1, le=200)
    token_estimate_cjk_weight: float = Field(default=1.0, gt=0.0, le=4.0)
    token_estimate_other_chars: float = Field(default=3.5, gt=0.5, le=10.0)

    tool_channel_max_retries: int = Field(default=1, ge=0, le=3)
    tool_channel_cooldown_seconds: int = Field(default=30, ge=5, le=600)
    tool_channel_failure_threshold: int = Field(default=2, ge=1, le=10)
    tool_channel_backoff_seconds: float = Field(default=0.2, ge=0, le=5)
    tool_channel_rate_per_second: float = Field(default=5.0, gt=0.0, le=100.0)

    mcp_search_url: str = Field(default="", alias="ECOM_MCP_SEARCH_URL")
    web_search_url: str = Field(default="", alias="ECOM_WEB_SEARCH_URL")
    web_search_key: str = Field(default="", alias="ECOM_WEB_SEARCH_KEY")
    p1688_search_url: str = Field(default="", alias="ECOM_RESEARCH_P1688_URL")
    p1688_search_key: str = Field(default="", alias="ECOM_RESEARCH_P1688_KEY")
    p1688_detail_url: str = Field(default="", alias="ECOM_RESEARCH_P1688_DETAIL_URL")
    amazon_search_url: str = Field(default="", alias="ECOM_AMAZON_SEARCH_URL")
    amazon_search_key: str = Field(default="", alias="ECOM_AMAZON_SEARCH_KEY")
    fx_api_url: str = Field(default="", alias="ECOM_FX_API_URL")
    parser_service_url: str = Field(
        default="http://127.0.0.1:18560", alias="ECOM_PARSER_SERVICE_URL"
    )
    parser_timeout: float = Field(default=300.0, gt=0.0, le=3600.0, alias="ECOM_PARSER_TIMEOUT")
    parser_backend: str = Field(default="pipeline", alias="ECOM_PARSER_BACKEND")
    parser_lang: str = Field(default="ch", alias="ECOM_PARSER_LANG")
    parser_formula_enable: bool = Field(default=True, alias="ECOM_PARSER_FORMULA_ENABLE")
    parser_table_enable: bool = Field(default=True, alias="ECOM_PARSER_TABLE_ENABLE")
    worker_concurrency: int = Field(default=8, ge=1, le=32, alias="ECOM_WORKER_CONCURRENCY")
    memory_dir: str = Field(default="", alias="ECOM_MEMORY_DIR")
    tracing_enabled: bool = Field(default=True, alias="TAOZHI_TRACING")
    llm_price_fast_in_1k: float = Field(default=0.002, alias="ECOM_LLM_PRICE_FAST_IN_1K")
    llm_price_fast_out_1k: float = Field(default=0.006, alias="ECOM_LLM_PRICE_FAST_OUT_1K")
    llm_price_strong_in_1k: float = Field(default=0.008, alias="ECOM_LLM_PRICE_STRONG_IN_1K")
    llm_price_strong_out_1k: float = Field(default=0.024, alias="ECOM_LLM_PRICE_STRONG_OUT_1K")

    business_api_url: str = ""
    business_api_token: str = ""

    def model_post_init(self, __context) -> None:
        """将未显式指定的海外模型回落至主模型。"""
        self.sensenova_overseas_model = self.sensenova_overseas_model or self.model

    @property
    def has_llm(self) -> bool:
        """判断当前是否至少配置了一个可用的主备模型密钥（含百炼首选通道）。"""
        return bool(
            self.api_key
            or self.sensenova_cn_secondary_api_key
            or self.sensenova_overseas_api_key
            or self.dots_api_key
            or self.bailian_api_key
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """读取并缓存全局大模型与科研预算配置实例。"""
    source = resolve_env_file(os.environ.get("ECOM_MODE", "production"))
    return Settings(_env_file=str(source) if source.is_file() else None)


def resolve_setting(attr: str, env_name: str) -> Any:
    """优先读取当前进程环境覆盖，再回退至集中管理的 Settings 字段。"""
    if env_name in os.environ:
        raw = os.environ[env_name]
        default = getattr(get_settings(), attr)
        if isinstance(default, bool):
            return _parse_bool(raw, default)
        if isinstance(default, int):
            return int(raw.strip())
        if isinstance(default, float):
            return float(raw.strip())
        return raw.strip() if isinstance(default, str) else raw
    return getattr(get_settings(), attr)


def proxy_configured() -> bool:
    """检查当前运行环境是否显式配置了 HTTP/HTTPS 出口代理。"""
    return bool(
        os.environ.get("HTTP_PROXY")
        or os.environ.get("HTTPS_PROXY")
        or os.environ.get("http_proxy")
        or os.environ.get("https_proxy")
    )


settings: Settings = get_settings()

DEFAULT_TENANT_CODE = "mofa"
DEFAULT_OWNER_USERNAME = "owner"


@dataclass(frozen=True)
class Config:
    """企业服务端、知识检索、中间件与任务租约运行时配置快照。"""

    dsn: str
    mode: str
    private_dir: Path
    tenant_code: str
    cookie_secure: bool
    env_file: Path = Path(".env")
    task_timeout: int = 600
    review_timeout: int = 86400
    lease_seconds: int = 45
    max_attempts: int = 3
    max_model_calls: int = 6
    max_pending: int = 50
    embed_service_url: str = "http://127.0.0.1:18555"
    parser_service_url: str = "http://127.0.0.1:18560"
    parser_timeout: float = 300.0
    parser_backend: str = "pipeline"
    parser_lang: str = "ch"
    parser_formula_enable: bool = True
    parser_table_enable: bool = True
    hyde_enabled: bool = True
    minio_enabled: bool = False
    minio_endpoint: str = "127.0.0.1:19000"
    minio_access_key: str = ""
    minio_secret_key: str = ""
    minio_bucket: str = "ecom-private"
    minio_secure: bool = True
    minio_public_endpoint: str = ""
    presign_ttl: int = 600
    runtime_dir: Path = Path.home() / ".local" / "share" / "ecom-agent"
    kafka_enabled: bool = False
    kafka_brokers: str = "127.0.0.1:9092"
    kafka_topic: str = "ecom.tasks"
    kafka_partitions: int = 6
    es_enabled: bool = False
    es_url: str = "http://127.0.0.1:9200"
    es_index: str = "chunks"
    es_analyzer: str = "ik_max_word"
    es_search_analyzer: str = "ik_smart"
    ann_max_distance: float = 0.45
    rerank_enabled: bool = True
    rerank_candidates: int = 30
    rerank_timeout: float = 20.0
    quote_max_chars: int = 1200
    rerank_chars: int = 1000
    max_chunks_per_doc: int = 3
    rerank_min_score: float = 0.05
    eval_timeout_seconds: int = 3600
    rerank_relative: float = 0.15
    chunk_max_tokens: int = 384
    chunk_overlap_tokens: int = 64
    adaptive_hyde: bool = True
    hyde_rerank_threshold: float = 0.65
    hyde_max_tokens: int = 220
    hyde_passage_chars: int = 800
    recency_boost: float = 0.08
    entity_quota: int = 2
    tfidf_max_features: int = 24000
    semantic_cache_threshold: float = 0.96
    semantic_cache_ttl: int = 3600
    semantic_cache_max_entries: int = 10000
    specialist_concurrency: int = 2
    worker_concurrency: int = 8
    api_base_url: str = "http://127.0.0.1:18080"
    quick_login: bool = False
    quick_login_passwords: bool = False
    quick_login_password: str = ""
    tracing_enabled: bool = True


def resolve_runtime_dir(env_values: dict[str, str | None] | None = None) -> Path:
    """按环境变量或用户默认状态目录解析运行时根目录（不依赖数据库连接）。"""
    env_map = os.environ if env_values is None else env_values
    raw = str(env_map.get("ECOM_RUNTIME_DIR") or "").strip()
    if raw:
        return Path(raw)
    return Path.home() / ".local" / "share" / "ecom-agent"


def resolve_db_password(mode: str) -> str:
    """解析并导出数据库口令，供 libpq 建立连接时使用。

    Args:
        mode: 运行模式；只有测试模式需要口令注入。

    Returns:
        测试库口令；生产模式返回空字符串。
    """
    if mode != "test":
        return ""
    password = os.environ.get("PGPASSWORD", "")
    if not password:
        local = PROJECT_ROOT / ".env"
        password = str(dotenv_values(local).get("PGPASSWORD") or "") if local.is_file() else ""
    if password:
        os.environ["PGPASSWORD"] = password
    return password


def load_config() -> Config:
    """按运行模式解析环境文件并加载企业在线运行时配置。

    Returns:
        校验通过的不可变 Config 对象。

    Raises:
        RuntimeError: 连接串缺失、模式非法、测试库不在 ecom_test 或连接串内嵌口令时抛出。
    """
    source = resolve_env_file(os.environ.get("ECOM_MODE", "production"))
    values = load_env(os.environ.get("ECOM_MODE", "production"))
    mode = values.get("ECOM_MODE", "production")
    dsn_key = "ECOM_TEST_DATABASE_URL" if mode == "test" else "ECOM_DATABASE_URL"
    dsn = values.get(dsn_key, "")
    if not dsn or mode not in ("production", "test"):
        raise RuntimeError(
            f"企业数据库或运行环境未配置：缺少 {dsn_key}（仅支持 production / test）"
        )
    if mode == "test":
        if urlsplit(dsn).path != "/ecom_test":
            raise RuntimeError("测试模式必须连接独立的 ecom_test 数据库，拒绝使用生产库")
        if urlsplit(dsn).password:
            raise RuntimeError("测试库连接串不得内嵌口令，请改用 PGPASSWORD 注入")
        resolve_db_password(mode)
    private = Path(values.get("ECOM_PRIVATE_DIR", PROJECT_ROOT / "data/private" / mode / "private"))
    private.mkdir(parents=True, exist_ok=True, mode=0o700)
    minio_ep = values.get("ECOM_MINIO_ENDPOINT", "127.0.0.1:19000")
    minio_secure_raw = values.get("ECOM_MINIO_SECURE")
    minio_secure = (
        not minio_ep.startswith(("127.0.0.1", "localhost"))
        if minio_secure_raw is None
        else _parse_bool(minio_secure_raw, False)
    )
    runtime_dir = resolve_runtime_dir(values)
    return Config(
        dsn,
        mode,
        private,
        values.get("ECOM_TENANT_CODE", DEFAULT_TENANT_CODE),
        _parse_bool(values.get("ECOM_COOKIE_SECURE"), False),
        task_timeout=int(values.get("ECOM_TASK_TIMEOUT", "600")),
        review_timeout=int(values.get("ECOM_REVIEW_TIMEOUT", "86400")),
        lease_seconds=int(values.get("ECOM_LEASE_SECONDS", "45")),
        max_attempts=int(values.get("ECOM_MAX_ATTEMPTS", "3")),
        max_model_calls=int(values.get("ECOM_MAX_MODEL_CALLS", "6")),
        max_pending=int(values.get("ECOM_MAX_PENDING", "50")),
        embed_service_url=values.get("ECOM_EMBED_SERVICE_URL", "http://127.0.0.1:18555"),
        parser_service_url=values.get("ECOM_PARSER_SERVICE_URL", "http://127.0.0.1:18560").strip(),
        parser_timeout=float(values.get("ECOM_PARSER_TIMEOUT", "300")),
        parser_backend=values.get("ECOM_PARSER_BACKEND", "pipeline").strip() or "pipeline",
        parser_lang=values.get("ECOM_PARSER_LANG", "ch").strip() or "ch",
        parser_formula_enable=_parse_bool(values.get("ECOM_PARSER_FORMULA_ENABLE"), True),
        parser_table_enable=_parse_bool(values.get("ECOM_PARSER_TABLE_ENABLE"), True),
        hyde_enabled=_parse_bool(values.get("ECOM_HYDE_ENABLED"), True),
        minio_enabled=_parse_bool(values.get("ECOM_MINIO_ENABLED"), False),
        minio_endpoint=minio_ep,
        minio_access_key=values.get("ECOM_MINIO_ACCESS_KEY", ""),
        minio_secret_key=values.get("ECOM_MINIO_SECRET_KEY", ""),
        minio_bucket=values.get("ECOM_MINIO_BUCKET", "ecom-private"),
        minio_secure=minio_secure,
        minio_public_endpoint=values.get("ECOM_MINIO_PUBLIC_ENDPOINT", "").strip(),
        presign_ttl=int(values.get("ECOM_PRESIGN_TTL", "600")),
        runtime_dir=runtime_dir,
        env_file=source,
        kafka_enabled=_parse_bool(values.get("ECOM_KAFKA_ENABLED"), False),
        kafka_brokers=values.get("ECOM_KAFKA_BROKERS", "127.0.0.1:9092"),
        kafka_topic=values.get("ECOM_KAFKA_TOPIC", "ecom.tasks"),
        kafka_partitions=int(values.get("ECOM_KAFKA_PARTITIONS", "6")),
        es_enabled=_parse_bool(values.get("ECOM_ES_ENABLED"), False),
        es_url=values.get("ECOM_ES_URL", "http://127.0.0.1:9200"),
        es_index=values.get("ECOM_ES_INDEX", "chunks"),
        es_analyzer=values.get("ECOM_ES_ANALYZER", "ik_max_word"),
        es_search_analyzer=values.get("ECOM_ES_SEARCH_ANALYZER", "ik_smart"),
        ann_max_distance=float(values.get("ECOM_ANN_MAX_DIST", "0.45")),
        rerank_enabled=_parse_bool(values.get("ECOM_RERANK_ENABLED"), True),
        rerank_candidates=int(values.get("ECOM_RERANK_CANDIDATES", "30")),
        rerank_timeout=float(values.get("ECOM_RERANK_TIMEOUT", "20")),
        quote_max_chars=int(values.get("ECOM_QUOTE_MAX_CHARS", "1200")),
        rerank_chars=int(values.get("ECOM_RERANK_CHARS", "1000")),
        max_chunks_per_doc=int(values.get("ECOM_MAX_CHUNKS_PER_DOC", "3")),
        rerank_min_score=float(values.get("ECOM_RERANK_MIN_SCORE", "0.05")),
        eval_timeout_seconds=int(values.get("ECOM_EVAL_TIMEOUT_SECONDS", "3600")),
        rerank_relative=float(values.get("ECOM_RERANK_RELATIVE", "0.15")),
        chunk_max_tokens=int(values.get("ECOM_CHUNK_MAX_TOKENS", "384")),
        chunk_overlap_tokens=int(values.get("ECOM_CHUNK_OVERLAP_TOKENS", "64")),
        adaptive_hyde=_parse_bool(values.get("ECOM_ADAPTIVE_HYDE"), True),
        hyde_rerank_threshold=float(values.get("ECOM_HYDE_RERANK_THRESHOLD", "0.65")),
        hyde_max_tokens=int(values.get("ECOM_HYDE_MAX_TOKENS", "220")),
        hyde_passage_chars=int(values.get("ECOM_HYDE_PASSAGE_CHARS", "800")),
        recency_boost=float(values.get("ECOM_RECENCY_BOOST", "0.08")),
        entity_quota=int(values.get("ECOM_ENTITY_QUOTA", "2")),
        tfidf_max_features=int(values.get("ECOM_TFIDF_MAX_FEATURES", "24000")),
        semantic_cache_threshold=float(values.get("ECOM_SEMANTIC_CACHE_THRESHOLD", "0.96")),
        semantic_cache_ttl=int(values.get("ECOM_SEMANTIC_CACHE_TTL", "3600")),
        semantic_cache_max_entries=int(values.get("ECOM_SEMANTIC_CACHE_MAX_ENTRIES", "10000")),
        specialist_concurrency=int(values.get("ECOM_SPECIALIST_CONCURRENCY", "2")),
        worker_concurrency=max(1, int(values.get("ECOM_WORKER_CONCURRENCY", "8"))),
        api_base_url=values.get("ECOM_API_BASE_URL", "http://127.0.0.1:18080"),
        quick_login=_parse_bool(values.get("ECOM_QUICK_LOGIN"), False),
        quick_login_passwords=_parse_bool(values.get("ECOM_QUICK_LOGIN_PASSWORDS"), False),
        quick_login_password=values.get("ECOM_QUICK_LOGIN_PASSWORD", ""),
        tracing_enabled=_parse_bool(values.get("TAOZHI_TRACING"), True),
    )
