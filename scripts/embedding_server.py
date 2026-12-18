"""本地语义向量与精排服务（独立容器或虚拟环境运行）。

职责：加载本地嵌入模型，对文本批次返回 L2 归一化向量；提供 /rerank 交叉编码器精排。
- 默认监听 127.0.0.1，容器部署可通过 EMBED_HOST=0.0.0.0 暴露给内部编排网络。
- 嵌入模型或权重缺失时启动失败退出，交由容器编排或守护进程重启；业务侧按服务不可用自动降级为词法检索。
- 精排模型惰性加载并支持空闲自动卸载与请求后 CUDA 缓存回收，适配 6GB 级（sm_61）小显存 GPU。
- 显式指定 cuda 时不做 CPU 降级；启动宽限期内重试，运行中 GPU 掉线由看门狗探测后退出重启。
- 与在线 API/Worker 进程隔离：重依赖（torch/transformers）只存在于本服务。

配置：EMBED_HOST、EMBED_PORT、EMBED_MODEL_PATH、RERANK_MODEL_PATH、EMBED_DEVICE、
      EMBED_WEIGHT_DTYPE（auto|fp16|bf16|fp32）、EMBED_RERANK_BATCH_SIZE（默认 8）、
      EMBED_EMPTY_CACHE_AFTER_REQUEST（默认 true）、EMBED_IDLE_UNLOAD_SECONDS（默认 120）。
"""

import gc
import os
import shutil
import subprocess
import threading
import time
from contextlib import nullcontext
from pathlib import Path

import numpy as np
import torch
import uvicorn
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from transformers import AutoModel, AutoModelForSequenceClassification, AutoTokenizer

ROOT = Path(__file__).resolve().parents[1]
MODEL_PATH = Path(os.environ.get("EMBED_MODEL_PATH", ROOT.parent / "models/bge-small-zh-v1.5"))
RERANK_MODEL_PATH = Path(
    os.environ.get("RERANK_MODEL_PATH", ROOT.parent / "models/bge-reranker-v2-m3")
)
HOST = os.environ.get("EMBED_HOST", "127.0.0.1")
PORT = int(os.environ.get("EMBED_PORT", "18555"))
MAX_BATCH = 256
MAX_CHARS = 8000
RERANK_MAX_BATCH = 64
RERANK_MAX_CHARS = 4000
QUERY_INSTRUCTION = "为这个句子生成表示以用于检索相关文章："
GPU_WATCHDOG_INTERVAL = 30.0
GPU_BOOT_GRACE_SECONDS = float(os.environ.get("EMBED_GPU_BOOT_GRACE_SECONDS", "180"))
GPU_BOOT_RETRY_SECONDS = 10.0
WEIGHT_DTYPE = os.environ.get("EMBED_WEIGHT_DTYPE", "auto").strip().lower()
RERANK_BATCH_SIZE = max(1, int(os.environ.get("EMBED_RERANK_BATCH_SIZE", "8")))
EMPTY_CACHE_AFTER_REQUEST = os.environ.get(
    "EMBED_EMPTY_CACHE_AFTER_REQUEST", "true"
).strip().lower() not in {"0", "false", "no"}
VRAM_CACHE_FLUSH_MB = max(0.0, float(os.environ.get("EMBED_CACHE_FLUSH_MB", "2048")))
IDLE_UNLOAD_SECONDS = max(0.0, float(os.environ.get("EMBED_IDLE_UNLOAD_SECONDS", "120")))


def _gpu_probe() -> None:
    """用 nvidia-smi 独立探测 GPU（不碰已可能损坏的 CUDA 上下文）。不可用则抛异常。

    PATH 找不到时回退到 WSL 驱动暂存目录（/usr/lib/wsl/lib/nvidia-smi，WSL 的
    nvidia-smi 默认只在这里，不在 PATH），需要时用 EMBED_GPU_PROBE_BIN 覆盖。
    """
    exe = (
        os.environ.get("EMBED_GPU_PROBE_BIN")
        or shutil.which("nvidia-smi")
        or next(
            (
                cand
                for cand in ("/usr/lib/wsl/lib/nvidia-smi", "/usr/bin/nvidia-smi")
                if os.access(cand, os.X_OK)
            ),
            None,
        )
    )
    if not exe:
        raise RuntimeError(
            "找不到 nvidia-smi（PATH 与 WSL 暂存目录均无），无法探测 GPU（可用 EMBED_GPU_PROBE_BIN 指定）"
        )
    r = subprocess.run(
        [exe, "--query-gpu=name", "--format=csv,noheader"], capture_output=True, timeout=10
    )
    if r.returncode != 0:
        raise RuntimeError(
            (r.stderr or b"").decode(errors="ignore").strip()[:120] or "nvidia-smi 非零退出"
        )


def _wait_for_cuda() -> None:
    """显式指定 cuda 时等待 GPU 就绪。

    宿主机重启后 WSL 的 GPU 直通会晚于容器启动才可用；宽限期内按固定间隔重试，
    超过宽限期仍不可用才按启动失败退出，避免刚重启时的连续 crash-loop 盖住真实原因。
    """
    deadline = time.monotonic() + GPU_BOOT_GRACE_SECONDS
    while not torch.cuda.is_available():
        remaining = max(0.0, deadline - time.monotonic())
        if remaining <= 0:
            raise RuntimeError(
                f"指定推理设备 cuda 在 {GPU_BOOT_GRACE_SECONDS:.0f}s 宽限期内未就绪：当前无可用 CUDA GPU"
                "（检查显卡驱动、WSL GPU 直通与显存占用）；如需 CPU 运行请显式设置 EMBED_DEVICE=cpu"
            )
        print(
            f"[embed] GPU 尚未就绪，{GPU_BOOT_RETRY_SECONDS:.0f}s 后重试"
            f"（启动宽限期剩余 {remaining:.0f}s）",
            flush=True,
        )
        time.sleep(min(GPU_BOOT_RETRY_SECONDS, remaining))


DEVICE = os.environ.get("EMBED_DEVICE") or ("cuda:0" if torch.cuda.is_available() else "cpu")
if DEVICE.startswith("cuda"):
    _wait_for_cuda()


def gpu_watchdog() -> None:
    """GPU 掉线看门狗。

    WSL 的 GPU 直通会在宿主挂起、驱动更新后消失。此时**已建立的 CUDA 上下文会静默挂死**：
    进程占满 CPU、端口还在监听、但请求永不返回——比启动失败隐蔽得多，业务侧只会看到
    "检索/精排超时"。启动校验拦不住这种运行中掉线，所以必须持续探测。

    探测到掉线就退出进程，交由容器重启策略重启；重启时若 GPU 仍未恢复，启动校验会立即
    失败并给出明确错误，而不是继续假装服务正常。宿主刚重启时直通可能短暂不可见，因此
    首个成功探测之前处于启动宽限期，只告警重试，不判定为掉线。
    """
    started_at = time.monotonic()
    confirmed = False
    while True:
        time.sleep(GPU_WATCHDOG_INTERVAL)
        try:
            _gpu_probe()
        except Exception as exc:
            if not confirmed and time.monotonic() - started_at < GPU_BOOT_GRACE_SECONDS:
                print(
                    f"[embed] GPU 尚未就绪（{type(exc).__name__}: {exc}），启动宽限期内继续重试",
                    flush=True,
                )
                continue
            print(
                f"[embed] GPU 探测失败（{type(exc).__name__}: {exc}），退出进程交由容器重启策略重启",
                flush=True,
            )
            os._exit(1)
        if not confirmed:
            confirmed = True
            print("[embed] GPU 看门狗首次探测成功，此后掉线立即退出重启", flush=True)


app = FastAPI(title="ecom-embed", docs_url=None, redoc_url=None)
_tokenizer = None
_model = None
_dim = 0
_rerank_tokenizer = None
_rerank_model = None
_rerank_dtype: torch.dtype | None = None
_rerank_failed = False
_last_rerank_used = 0.0
_MODEL_LOCK = threading.Lock()
_INFER_LOCK = threading.Lock()


def _resolve_weight_dtype(
    setting: str,
    device: str,
    total_vram_mb: int | None,
    bf16_supported: bool,
) -> torch.dtype:
    """根据显存容量与设备能力解析模型权重精度，小显存 GPU 自动降为 FP16/BF16。

    Args:
        setting: 精度配置，支持 auto / fp16 / bf16 / fp32。
        device: 推理设备字符串。
        total_vram_mb: GPU 总显存（MiB），CPU 或未知时为 None。
        bf16_supported: 当前 CUDA 设备是否原生支持 bfloat16。

    Returns:
        目标 PyTorch 权重精度。
    """
    normalized = (setting or "auto").strip().lower()
    if not str(device).startswith("cuda"):
        return torch.float32
    if normalized in {"fp32", "float32"}:
        return torch.float32
    if normalized in {"fp16", "float16"}:
        return torch.float16
    if normalized in {"bf16", "bfloat16"}:
        return torch.bfloat16 if bf16_supported else torch.float16
    if total_vram_mb is not None and total_vram_mb <= 8192:
        return torch.bfloat16 if bf16_supported else torch.float16
    return torch.float32


def _should_autocast(device: str, bf16_supported: bool, cc_major: int | None) -> bool:
    """判断推理阶段是否值得启用 autocast；Pascal(sm_61) 无 Tensor Core 时跳过冗余转换。

    Args:
        device: 推理设备字符串。
        bf16_supported: 是否原生支持 bfloat16。
        cc_major: CUDA 主计算能力版本。

    Returns:
        是否开启 torch.amp.autocast。
    """
    if not str(device).startswith("cuda"):
        return False
    return bf16_supported or (cc_major is not None and cc_major >= 7)


def _total_vram_mb(device: str) -> int | None:
    """读取 CUDA 设备物理总显存（MiB）。"""
    if not str(device).startswith("cuda") or not torch.cuda.is_available():
        return None
    props = torch.cuda.get_device_properties(device)
    return int(props.total_memory // (1024 * 1024))


def _cuda_cc_major(device: str) -> int | None:
    """读取 CUDA 设备主计算能力版本。"""
    if not str(device).startswith("cuda") or not torch.cuda.is_available():
        return None
    major, _ = torch.cuda.get_device_capability(device)
    return int(major)


def _bf16_hardware_supported(device: str) -> bool:
    """仅当 GPU 具备 Ampere(sm_80) 以上原生 bf16 硬件单元时返回 True，避免 Pascal 软件模拟降速。"""
    if not str(device).startswith("cuda") or not torch.cuda.is_available():
        return False
    major = _cuda_cc_major(device)
    return (major is not None and major >= 8) and bool(torch.cuda.is_bf16_supported())


def _autocast_context():
    """在具备 Tensor Core 的 CUDA 设备上启用 bf16/fp16 自动混合精度。"""
    bf16_ok = _bf16_hardware_supported(DEVICE)
    cc_major = _cuda_cc_major(DEVICE)
    if _should_autocast(DEVICE, bf16_ok, cc_major):
        dtype = torch.bfloat16 if bf16_ok else torch.float16
        return torch.amp.autocast("cuda", dtype=dtype)
    return nullcontext()


def _release_cuda_cache() -> None:
    """触发垃圾回收并清理未引用的 CUDA 缓存与 IPC 句柄。"""
    gc.collect()
    if DEVICE.startswith("cuda") and torch.cuda.is_available():
        torch.cuda.synchronize(DEVICE)
        torch.cuda.empty_cache()
        if hasattr(torch.cuda, "ipc_collect"):
            torch.cuda.ipc_collect()


def _maybe_trim_cuda_cache() -> None:
    """仅当保留显存达到水位阈值时轻量回收 CUDA 碎片缓存，避免推理热路径全量 GC 锁护送。"""
    if (
        not EMPTY_CACHE_AFTER_REQUEST
        or not DEVICE.startswith("cuda")
        or not torch.cuda.is_available()
    ):
        return
    if torch.cuda.memory_reserved(DEVICE) >= VRAM_CACHE_FLUSH_MB * 1024 * 1024:
        torch.cuda.empty_cache()


def load_model():
    """加载本地嵌入模型与分词器，并记录向量维度。

    Raises:
        RuntimeError: 嵌入模型权重缺失时抛出。
    """
    global _tokenizer, _model, _dim
    with _MODEL_LOCK:
        if _model is not None:
            return
        if not (MODEL_PATH / "config.json").is_file():
            raise RuntimeError(f"嵌入模型权重不存在：{MODEL_PATH}")
        _tokenizer = AutoTokenizer.from_pretrained(str(MODEL_PATH))
        _model = AutoModel.from_pretrained(str(MODEL_PATH)).to(DEVICE).eval()
        _dim = _model.config.hidden_size


@torch.inference_mode()
def encode(texts: list[str], instruct: bool) -> list[list[float]]:
    """分批编码文本并返回 L2 归一化向量。"""
    prepared = [(QUERY_INSTRUCTION + t) if instruct else t for t in texts]
    out = []
    with _INFER_LOCK:
        try:
            with _autocast_context():
                for start in range(0, len(prepared), 32):
                    batch = prepared[start : start + 32]
                    enc = _tokenizer(
                        batch, padding=True, truncation=True, max_length=512, return_tensors="pt"
                    ).to(DEVICE)
                    hidden = _model(**enc).last_hidden_state
                    mask = enc["attention_mask"].unsqueeze(-1).to(hidden.dtype)
                    pooled = (hidden * mask).sum(1) / mask.sum(1).clamp(min=1e-9)
                    pooled = torch.nn.functional.normalize(pooled, p=2, dim=1)
                    out.extend(pooled.cpu().float().tolist())
                    del enc, hidden, mask, pooled
        finally:
            _maybe_trim_cuda_cache()
    return out


class EmbedRequest(BaseModel):
    """嵌入接口请求体：待编码文本与查询指令开关。"""

    texts: list[str]
    instruct: bool = False


@app.get("/health")
def health():
    """健康检查接口：返回模型名称、设备、精排状态与显存占用观测指标。

    Returns:
        健康状态字典。
    """
    cuda_active = DEVICE.startswith("cuda") and torch.cuda.is_available()
    vram_allocated_mb = (
        round(torch.cuda.memory_allocated(DEVICE) / (1024 * 1024), 1) if cuda_active else 0.0
    )
    vram_reserved_mb = (
        round(torch.cuda.memory_reserved(DEVICE) / (1024 * 1024), 1) if cuda_active else 0.0
    )
    return {
        "status": "ok",
        "model": MODEL_PATH.name,
        "device": DEVICE,
        "dim": _dim,
        "rerank": RERANK_MODEL_PATH.name if _rerank_model is not None else None,
        "rerank_loaded": _rerank_model is not None,
        "rerank_available": (RERANK_MODEL_PATH / "config.json").is_file(),
        "rerank_dtype": str(_rerank_dtype).replace("torch.", "")
        if _rerank_dtype is not None
        else None,
        "vram_allocated_mb": vram_allocated_mb,
        "vram_reserved_mb": vram_reserved_mb,
        "idle_unload_seconds": IDLE_UNLOAD_SECONDS,
    }


def load_reranker():
    """线程安全惰性加载精排模型；按显存自适应权重精度，失败时置失败标记。"""
    global _rerank_tokenizer, _rerank_model, _rerank_dtype, _rerank_failed
    with _MODEL_LOCK:
        if _rerank_model is not None or _rerank_failed:
            return
        try:
            if not (RERANK_MODEL_PATH / "config.json").is_file():
                raise RuntimeError(f"精排模型权重不存在：{RERANK_MODEL_PATH}")
            bf16_ok = _bf16_hardware_supported(DEVICE)
            dtype = _resolve_weight_dtype(WEIGHT_DTYPE, DEVICE, _total_vram_mb(DEVICE), bf16_ok)
            _rerank_tokenizer = AutoTokenizer.from_pretrained(str(RERANK_MODEL_PATH))
            _rerank_model = (
                AutoModelForSequenceClassification.from_pretrained(
                    str(RERANK_MODEL_PATH), torch_dtype=dtype
                )
                .to(DEVICE)
                .eval()
            )
            _rerank_dtype = dtype
        except Exception as exc:
            print(f"[embed] 精排模型不可用（{type(exc).__name__}: {exc}）", flush=True)
            _rerank_failed = True
            _rerank_tokenizer = None
            _rerank_dtype = None


def unload_reranker(reason: str = "idle") -> bool:
    """卸载已加载的精排模型并立即释放 CUDA 缓存；保持嵌入模型常驻以响应低延迟检索。

    Args:
        reason: 触发卸载原因（如 idle 或 manual）。

    Returns:
        本次是否实际执行了卸载。
    """
    global _rerank_tokenizer, _rerank_model, _rerank_dtype
    with _INFER_LOCK, _MODEL_LOCK:
        if _rerank_model is None:
            return False
        if (
            reason == "idle"
            and IDLE_UNLOAD_SECONDS > 0
            and (time.monotonic() - _last_rerank_used) < IDLE_UNLOAD_SECONDS
        ):
            return False
        _rerank_model = None
        _rerank_tokenizer = None
        _rerank_dtype = None
        _release_cuda_cache()
    print(f"[embed] 精排模型已卸载（{reason}），已回收 CUDA 缓存", flush=True)
    return True


def _idle_unload_loop() -> None:
    """后台守护线程：精排模型空闲超时后自动释放显存。"""
    poll_interval = min(15.0, max(1.0, IDLE_UNLOAD_SECONDS / 4.0))
    while True:
        time.sleep(poll_interval)
        if _rerank_model is None or IDLE_UNLOAD_SECONDS <= 0:
            continue
        if (time.monotonic() - _last_rerank_used) >= IDLE_UNLOAD_SECONDS:
            try:
                unload_reranker("idle")
            except Exception as exc:
                print(
                    f"[embed] 精排模型空闲卸载异常（{type(exc).__name__}: {exc}）",
                    flush=True,
                )


@torch.inference_mode()
def _rerank_scores_locked(query: str, texts: list[str]) -> list[float]:
    """在已持有 _INFER_LOCK 的前提下执行交叉编码器打分并在结束后回收显存碎片。"""
    out = []
    try:
        with _autocast_context():
            for start in range(0, len(texts), RERANK_BATCH_SIZE):
                batch = texts[start : start + RERANK_BATCH_SIZE]
                enc = _rerank_tokenizer(
                    [query] * len(batch),
                    batch,
                    padding=True,
                    truncation=True,
                    max_length=1024,
                    return_tensors="pt",
                ).to(DEVICE)
                logits = _rerank_model(**enc).logits.reshape(-1)
                out.extend(torch.sigmoid(logits.float()).cpu().tolist())
                del enc, logits
    finally:
        _maybe_trim_cuda_cache()
    return out


def rerank_scores(query: str, texts: list[str]) -> list[float]:
    """交叉编码器打分：sigmoid(单 logit) 相关性概率，支持 CUDA 推理锁与批大小控制。"""
    global _last_rerank_used
    with _INFER_LOCK:
        load_reranker()
        if _rerank_model is None:
            raise RuntimeError("精排模型不可用")
        _last_rerank_used = time.monotonic()
        scores = _rerank_scores_locked(query, texts)
        _last_rerank_used = time.monotonic()
        return scores


class RerankRequest(BaseModel):
    """精排接口请求体：查询文本、候选文本与可选截断数量。"""

    query: str
    texts: list[str]
    top_n: int | None = None


@app.post("/rerank")
def rerank(req: RerankRequest):
    """精排接口：校验输入后返回相关性分数或前 N 个结果。

    Args:
        req: 精排请求体。

    Returns:
        模型名称与分数（可选索引）组成的响应字典。

    Raises:
        HTTPException: 精排模型不可用或输入非法时抛出。
    """
    texts = req.texts
    if not req.query.strip() or not texts or len(texts) > RERANK_MAX_BATCH:
        raise HTTPException(status_code=400, detail="query 非空且 texts 须为 1 至 64 条")
    if any(not isinstance(t, str) or not t.strip() or len(t) > RERANK_MAX_CHARS for t in texts):
        raise HTTPException(status_code=400, detail="单条文本须为非空且不超过 4000 字符")
    try:
        scores = rerank_scores(req.query, texts)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if req.top_n is not None:
        order = np.argsort(-np.asarray(scores, dtype="float32"))[: req.top_n]
        return {
            "model": RERANK_MODEL_PATH.name,
            "scores": [scores[int(i)] for i in order],
            "indices": [int(i) for i in order],
        }
    return {"model": RERANK_MODEL_PATH.name, "scores": scores}


@app.post("/embed")
def embed(req: EmbedRequest):
    """嵌入接口：校验文本数量与长度后返回向量。

    Args:
        req: 嵌入请求体。

    Returns:
        模型名称、向量与维度组成的响应字典。

    Raises:
        HTTPException: 文本为空、超量或单条超长时抛出。
    """
    texts = req.texts
    if not texts or len(texts) > MAX_BATCH:
        raise HTTPException(status_code=400, detail="texts 须为 1 至 256 条")
    if any(not isinstance(t, str) or not t.strip() or len(t) > MAX_CHARS for t in texts):
        raise HTTPException(status_code=400, detail="单条文本须为非空且不超过 8000 字符")
    return {"model": MODEL_PATH.name, "vectors": encode(texts, req.instruct), "dim": _dim}


if __name__ == "__main__":
    load_model()
    encode(["预热"], instruct=False)
    if IDLE_UNLOAD_SECONDS <= 0:
        load_reranker()
    else:
        threading.Thread(target=_idle_unload_loop, daemon=True).start()
    if DEVICE.startswith("cuda"):
        threading.Thread(target=gpu_watchdog, daemon=True).start()
        print(
            f"[embed] 设备 {DEVICE}，GPU 看门狗已启动（每 {GPU_WATCHDOG_INTERVAL:.0f}s 探测一次）",
            flush=True,
        )
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")
