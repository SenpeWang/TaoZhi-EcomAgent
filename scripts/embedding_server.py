"""本地语义向量与精排服务（独立容器或虚拟环境运行）。

职责：加载本地嵌入模型，对文本批次返回 L2 归一化向量；提供 /rerank 交叉编码器精排。
- 默认监听 127.0.0.1，容器部署可通过 EMBED_HOST=0.0.0.0 暴露给内部编排网络。
- 嵌入模型或权重缺失时启动失败退出，交由容器编排或守护进程重启；业务侧按服务不可用自动降级为词法检索。
- 精排模型惰性加载：权重缺失或加载失败不影响嵌入功能，/rerank 返回 503 由业务侧回落融合序。
- 显式指定 cuda 时不做 CPU 降级（降级会让时延失真、掩盖真实故障）；宿主机重启后 GPU 直通可能晚到，
  启动宽限期内重试，超过宽限期才按启动失败退出；运行中 GPU 掉线由看门狗探测后退出重启。
- 与在线 API/Worker 进程隔离：重依赖（torch/transformers）只存在于本服务。

配置：EMBED_HOST（默认 127.0.0.1）、EMBED_PORT（默认 18555）、
      EMBED_MODEL_PATH、RERANK_MODEL_PATH、
      EMBED_DEVICE（默认优先 GPU cuda:0，无可用 GPU 时回退 cpu）。
"""

import os
import shutil
import subprocess
import threading
import time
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
_rerank_failed = False
_MODEL_LOCK = threading.Lock()
_INFER_LOCK = threading.Lock()


def _autocast_context():
    """CUDA 设备上启用 fp16/bf16 自动混合精度以提升吞吐。"""
    if DEVICE.startswith("cuda") and torch.cuda.is_available():
        dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
        return torch.amp.autocast("cuda", dtype=dtype)
    from contextlib import nullcontext

    return nullcontext()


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
    with _INFER_LOCK, _autocast_context():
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
    return out


class EmbedRequest(BaseModel):
    """嵌入接口请求体：待编码文本与查询指令开关。"""

    texts: list[str]
    instruct: bool = False


@app.get("/health")
def health():
    """健康检查接口：返回模型名称、推理设备、向量维度与精排可用状态。

    Returns:
        健康状态字典。
    """
    return {
        "status": "ok",
        "model": MODEL_PATH.name,
        "device": DEVICE,
        "dim": _dim,
        "rerank": RERANK_MODEL_PATH.name if _rerank_model is not None else None,
    }


def load_reranker():
    """线程安全惰性加载精排模型；权重缺失或加载失败时置失败标记，后续请求返回 503。"""
    global _rerank_tokenizer, _rerank_model, _rerank_failed
    with _MODEL_LOCK:
        if _rerank_model is not None or _rerank_failed:
            return
        try:
            if not (RERANK_MODEL_PATH / "config.json").is_file():
                raise RuntimeError(f"精排模型权重不存在：{RERANK_MODEL_PATH}")
            _rerank_tokenizer = AutoTokenizer.from_pretrained(str(RERANK_MODEL_PATH))
            _rerank_model = (
                AutoModelForSequenceClassification.from_pretrained(str(RERANK_MODEL_PATH))
                .to(DEVICE)
                .eval()
            )
        except Exception as exc:
            print(f"[embed] 精排模型不可用（{type(exc).__name__}: {exc}）", flush=True)
            _rerank_failed = True
            _rerank_tokenizer = None


@torch.inference_mode()
def rerank_scores(query: str, texts: list[str]) -> list[float]:
    """交叉编码器打分：sigmoid(单 logit) 相关性概率，支持 1024 上下文长度与 CUDA 推理锁保护。"""
    out = []
    with _INFER_LOCK, _autocast_context():
        for start in range(0, len(texts), 16):
            batch = texts[start : start + 16]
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
    return out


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
    load_reranker()
    if _rerank_model is None:
        raise HTTPException(status_code=503, detail="精排模型不可用")
    texts = req.texts
    if not req.query.strip() or not texts or len(texts) > RERANK_MAX_BATCH:
        raise HTTPException(status_code=400, detail="query 非空且 texts 须为 1 至 64 条")
    if any(not isinstance(t, str) or not t.strip() or len(t) > RERANK_MAX_CHARS for t in texts):
        raise HTTPException(status_code=400, detail="单条文本须为非空且不超过 4000 字符")
    scores = rerank_scores(req.query, texts)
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
    load_reranker()
    if DEVICE.startswith("cuda"):
        threading.Thread(target=gpu_watchdog, daemon=True).start()
        print(
            f"[embed] 设备 {DEVICE}，GPU 看门狗已启动（每 {GPU_WATCHDOG_INTERVAL:.0f}s 探测一次）",
            flush=True,
        )
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")
