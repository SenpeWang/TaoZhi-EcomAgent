"""本地语义向量服务客户端：HTTP 取向量，服务不可用时自动降级为词法检索。

模型与重依赖只存在于独立嵌入服务进程（llm 环境，scripts/embedding_server.py），
本模块不引入 torch/transformers。文档内容只发往 127.0.0.1 回环地址。

本模块同时是"向量怎么编码、怎么解码、怎么取指纹"的唯一实现处：
- embedding_input：语料切片的嵌入输入口径（标题前缀）
- digest：文本指纹，缓存键的一段
- to_vector：库里读回的向量还原
- encode_index（见 index_cache.py）与 encode_query 都以此为基准
"""

import atexit
import hashlib
import logging
import threading
import time
from collections import OrderedDict

import httpx
import numpy as np
from openinference.semconv.trace import RerankerAttributes, SpanAttributes

from taozhi.config import load_config
from taozhi.infrastructure.observability.tracing import node_span

_lock = threading.Lock()
_state = {"checked_at": 0.0, "ok": False, "model": "", "dim": 0}
OK_TTL = 10.0
FAIL_TTL = 10.0

QUERY_CACHE_MAX = 2048
_query_cache: OrderedDict = OrderedDict()
_LOG = logging.getLogger(__name__)
_HTTP_CLIENT: httpx.Client | None = None
_REAL_HTTPX_GET = httpx.get
_REAL_HTTPX_POST = httpx.post


def _http_client() -> httpx.Client:
    """获取复用的本地无代理 httpx 连接池。"""
    global _HTTP_CLIENT
    with _lock:
        if _HTTP_CLIENT is None:
            _HTTP_CLIENT = httpx.Client(trust_env=False)
        return _HTTP_CLIENT


def _close_http_client() -> None:
    """进程退出时关闭复用的嵌入 HTTP 客户端。"""
    global _HTTP_CLIENT
    with _lock:
        client, _HTTP_CLIENT = _HTTP_CLIENT, None
    if client is not None:
        try:
            client.close()
        except Exception:
            pass


atexit.register(_close_http_client)


def _do_get(url: str, *, timeout: float):
    """在测试未替换 httpx.get 时复用连接池，否则委派至 httpx.get。"""
    if httpx.get is not _REAL_HTTPX_GET:
        return httpx.get(url, timeout=timeout)
    return _http_client().get(url, timeout=timeout)


def _do_post(url: str, *, json: dict, timeout: float):
    """在测试未替换 httpx.post 时复用连接池，否则委派至 httpx.post。"""
    if httpx.post is not _REAL_HTTPX_POST:
        return httpx.post(url, json=json, timeout=timeout)
    return _http_client().post(url, json=json, timeout=timeout)


def _probe() -> tuple[bool, str, int]:
    """探测嵌入服务，返回 (可用, 模型名, 维度)，结果 TTL 缓存。

    一并取回模型标识：索引缓存必须知道"这批向量是哪个模型算的"，
    否则换模型后会误用旧向量，而这种错误不报错、只会让检索悄悄变差。
    """
    now = time.monotonic()
    with _lock:
        if now < _state["checked_at"]:
            return _state["ok"], _state["model"], _state["dim"]
    ok, model, dim = False, "", 0
    try:
        r = _do_get(load_config().embed_service_url.rstrip("/") + "/health", timeout=1.5)
        data = r.json() if r.status_code == 200 else {}
        ok = r.status_code == 200 and data.get("status") == "ok"
        model = str(data.get("model") or "")
        dim = int(data.get("dim") or 0)
    except Exception as exc:
        _LOG.debug("嵌入服务健康探测失败（%s）", type(exc).__name__)
        ok, model, dim = False, "", 0
    with _lock:
        _state["ok"] = ok
        _state["model"] = model
        _state["dim"] = dim
        _state["checked_at"] = now + (OK_TTL if ok else FAIL_TTL)
    return ok, model, dim


def available() -> bool:
    """嵌入服务是否可用（探测结果短时间缓存，避免每条查询都探测）。"""
    return _probe()[0]


def model_signature() -> str:
    """嵌入模型标识 ``model:dim``；取不到返回空串，调用方据此跳过缓存。"""
    ok, model, dim = _probe()
    return f"{model}:{dim}" if ok and dim else ""


def digest(text: str) -> str:
    """文本指纹（sha256）：缓存键的最后一段，决定这段文本要不要重新编码。"""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def to_vector(raw) -> np.ndarray | None:
    """将 pgvector 原生向量或文本表示归一为 float32 数组。"""
    if raw is None:
        return None
    if isinstance(raw, np.ndarray):
        return raw.astype("float32", copy=False)
    to_numpy = getattr(raw, "to_numpy", None)
    if callable(to_numpy):
        try:
            return to_numpy().astype("float32", copy=False)
        except Exception:
            return None
    if isinstance(raw, str) and raw.startswith("[") and raw.endswith("]"):
        try:
            return np.fromstring(raw[1:-1], sep=",", dtype="float32")
        except Exception:
            return None
    return None


def _post(texts: list[str], instruct: bool) -> np.ndarray:
    """调用嵌入服务把文本批量编码为向量。

    Args:
        texts: 待编码文本列表。
        instruct: True 表示查询侧指令编码，False 表示文档侧编码。

    Returns:
        形状为（文本数，维度）的 float32 向量矩阵。
    """
    operation = "embedding.query" if instruct else "embedding.passages"
    with node_span(operation, "EMBEDDING") as span:
        response = _do_post(
            load_config().embed_service_url.rstrip("/") + "/embed",
            json={"texts": texts, "instruct": instruct},
            timeout=60,
        )
        response.raise_for_status()
        payload = response.json()
        if span is not None and payload.get("model"):
            span.set_attribute(SpanAttributes.EMBEDDING_MODEL_NAME, payload["model"])
        return np.asarray(payload["vectors"], dtype="float32")


def embedding_input(title: str, text: str) -> str:
    """构造切片的嵌入输入：文档标题作为上下文前缀拼在正文前。

    Contextual retrieval：切片脱离文档后语义不完整（"支持 20W 快充"分不清是哪款
    产品），标题前缀让向量自带归属锚。标题只参与向量计算——chunks.text 列仍存纯
    正文（展示、精排、事实抽取不受影响），也不进 ES（BM25 与向量是互补信号）。
    入库、检索侧惰性补算、全量回填脚本三处必须共用本函数，保证向量口径一致。
    """
    title = (title or "").strip()
    return f"{title}\n{text}" if title else text


_MAX_PASSAGE_BATCH = 128
_MAX_PASSAGE_CHARS = 8000
_MAX_RERANK_BATCH = 64


def encode_passages(texts: list[str]) -> np.ndarray:
    """对资料切片按服务批大小上限自动分批编码，返回 (n, dim) 的 L2 归一化 float32 矩阵。"""
    if not texts:
        return np.zeros((0, 1), dtype="float32")
    clipped = [str(item)[:_MAX_PASSAGE_CHARS] for item in texts]
    if len(clipped) <= _MAX_PASSAGE_BATCH:
        return _post(clipped, instruct=False)
    batches = [
        _post(clipped[start : start + _MAX_PASSAGE_BATCH], instruct=False)
        for start in range(0, len(clipped), _MAX_PASSAGE_BATCH)
    ]
    return np.vstack(batches).astype("float32", copy=False)


def encode_query(query: str) -> np.ndarray:
    """对查询编码（附带检索指令前缀），返回 (1, dim) 向量。

    先查进程内 LRU 缓存：同一 worker 里同样的提问只编码一次。缓存键含
    model_tag —— 嵌入服务换模型或维度后，老键自动失效。进程重启即清空，
    这不算损失：它省的是一次网络往返，不是离线重算。
    """
    tag = model_signature()
    if not tag:
        vec = _post([query], instruct=True)
        vec.setflags(write=False)
        return vec
    key = f"{tag}|{digest(query)}"
    with _lock:
        hit = _query_cache.get(key)
        if hit is not None:
            _query_cache.move_to_end(key)
            return hit
    vec = _post([query], instruct=True)
    vec.setflags(write=False)
    with _lock:
        _query_cache[key] = vec
        _query_cache.move_to_end(key)
        while len(_query_cache) > QUERY_CACHE_MAX:
            _query_cache.popitem(last=False)
    return vec


def rerank(query: str, texts: list[str]) -> list[float]:
    """交叉编码器精排打分：超批上限自动分片请求并保持原序返回相关性概率（0-1）。"""
    if not texts:
        return []
    clipped = [str(item)[:_MAX_PASSAGE_CHARS] for item in texts]
    url = load_config().embed_service_url.rstrip("/") + "/rerank"
    timeout = load_config().rerank_timeout
    scores: list[float] = []
    with node_span(
        "reranker.rerank", "RERANKER", {"rerank.total_candidates": len(clipped)}
    ) as span:
        for start in range(0, len(clipped), _MAX_RERANK_BATCH):
            batch = clipped[start : start + _MAX_RERANK_BATCH]
            response = _do_post(
                url,
                json={"query": query, "texts": batch},
                timeout=timeout,
            )
            response.raise_for_status()
            payload = response.json()
            if span is not None and payload.get("model"):
                span.set_attribute(RerankerAttributes.RERANKER_MODEL_NAME, payload["model"])
            scores.extend(float(score) for score in payload["scores"])
    return scores
