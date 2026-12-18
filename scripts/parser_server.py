"""MinerU GPU 文档版面与表格解析微服务（独立容器运行）。

职责：基于 MinerU pipeline 后端解析 PDF 版面、多栏阅读顺序、复杂合并单元格表格与扫描 OCR，
向外提供 HTTP `/health` 与 `/parse/pdf` 接口返回结构化 `content_list`。
- 单工作子进程按需懒启动：主进程不持有 CUDA 上下文；推理任务由 `spawn` 子进程独占 GPU 执行。
- 空闲自动销毁回收显存：连续空闲超过 `PARSER_IDLE_UNLOAD_SECONDS` 后终止子进程，让 CUDA
  上下文随子进程退出彻底归零（0 MiB），把全部显存让渡给检索/精排等在线推理服务。
- 宿主机 GPU 直通看门狗：在主进程通过 `nvidia-smi` 探测设备健康，避免运行中 GPU 掉线静默挂死。
"""

from __future__ import annotations

import atexit
import json
import multiprocessing
import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool

HOST = os.environ.get("PARSER_HOST", "127.0.0.1")
PORT = int(os.environ.get("PARSER_PORT", "18560"))
DEVICE = os.environ.get("PARSER_DEVICE", "cpu").strip() or "cpu"
IDLE_UNLOAD_SECONDS = max(0.0, float(os.environ.get("PARSER_IDLE_UNLOAD_SECONDS", "60")))
GPU_BOOT_GRACE_SECONDS = float(os.environ.get("PARSER_GPU_BOOT_GRACE_SECONDS", "180"))
GPU_BOOT_RETRY_SECONDS = 10.0
GPU_WATCHDOG_INTERVAL = 30.0
MAX_PAGES = int(os.environ.get("PARSER_MAX_PAGES", "200"))
DEFAULT_MODEL_SOURCE = os.environ.get("MINERU_MODEL_SOURCE", "modelscope").strip() or "modelscope"
DEFAULT_BACKEND = os.environ.get("ECOM_PARSER_BACKEND", "pipeline").strip() or "pipeline"
DEFAULT_TIMEOUT = float(os.environ.get("ECOM_PARSER_TIMEOUT", "300"))


def _resolve_mineru_device_mode(device: str) -> str:
    """将 PARSER_DEVICE 规范化为 MinerU 识别的 MINERU_DEVICE_MODE 取值。

    Args:
        device: 服务配置的推理设备标识，如 ``cuda:0``、``cuda`` 或 ``cpu``。

    Returns:
        传递给 MinerU 的设备字符串。
    """
    cleaned = (device or "cpu").strip()
    if not cleaned:
        return "cpu"
    return cleaned


def _find_nvidia_smi() -> str | None:
    """定位可用的 nvidia-smi 可执行文件。"""
    return (
        os.environ.get("PARSER_GPU_PROBE_BIN")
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


def _gpu_probe() -> None:
    """通过 nvidia-smi 探测 GPU 状态，不在主进程创建 CUDA 上下文。"""
    exe = _find_nvidia_smi()
    if not exe:
        raise RuntimeError(
            "找不到 nvidia-smi（PATH 与 WSL 暂存目录均无），无法探测 GPU（可用 PARSER_GPU_PROBE_BIN 指定）"
        )
    result = subprocess.run(
        [exe, "--query-gpu=name", "--format=csv,noheader"], capture_output=True, timeout=10
    )
    if result.returncode != 0:
        detail = (result.stderr or b"").decode(errors="ignore").strip()[:120]
        raise RuntimeError(detail or "nvidia-smi 非零退出")


def _wait_for_gpu_ready() -> None:
    """在启动宽限期内等待 GPU 设备直通就绪，超时则启动失败退出。"""
    deadline = time.monotonic() + GPU_BOOT_GRACE_SECONDS
    while True:
        try:
            _gpu_probe()
            return
        except Exception as exc:
            remaining = max(0.0, deadline - time.monotonic())
            if remaining <= 0:
                raise RuntimeError(
                    f"指定推理设备 {DEVICE} 在 {GPU_BOOT_GRACE_SECONDS:.0f}s 宽限期内未就绪：{exc}"
                ) from exc
            print(
                f"[parser] GPU 尚未就绪，{GPU_BOOT_RETRY_SECONDS:.0f}s 后重试"
                f"（启动宽限期剩余 {remaining:.0f}s）",
                flush=True,
            )
            time.sleep(min(GPU_BOOT_RETRY_SECONDS, remaining))


def gpu_watchdog() -> None:
    """后台探测 GPU 可用性，防止 WSL 挂起或驱动重建后子进程静默僵死。"""
    started_at = time.monotonic()
    confirmed = False
    while True:
        time.sleep(GPU_WATCHDOG_INTERVAL)
        try:
            _gpu_probe()
        except Exception as exc:
            if not confirmed and time.monotonic() - started_at < GPU_BOOT_GRACE_SECONDS:
                print(
                    f"[parser] GPU 尚未就绪（{type(exc).__name__}: {exc}），启动宽限期内继续重试",
                    flush=True,
                )
                continue
            print(
                f"[parser] GPU 探测失败（{type(exc).__name__}: {exc}），退出进程交由容器重启",
                flush=True,
            )
            os._exit(1)
        if not confirmed:
            confirmed = True
            print("[parser] GPU 看门狗首次探测成功，此后掉线立即退出重启", flush=True)


def validate_pdf_bytes(data: bytes, max_pages: int = MAX_PAGES) -> int:
    """校验 PDF 文件头、可读性与页数上限。

    Args:
        data: 上传的 PDF 原始字节流。
        max_pages: 允许的最大页数；小于等于 0 时不做页数限制。

    Returns:
        校验通过的 PDF 总页数。

    Raises:
        ValueError: 文件非 PDF、损坏、受加密保护或页数超限时抛出。
    """
    if not data or not data.startswith(b"%PDF-"):
        raise ValueError("无效的 PDF 文件：缺少 %PDF- 文件头")
    import pypdfium2

    doc = None
    try:
        doc = pypdfium2.PdfDocument(data)
        page_count = len(doc)
    except Exception as exc:
        raise ValueError(f"PDF 无法打开或已加密损坏：{type(exc).__name__}: {exc}") from exc
    finally:
        if doc is not None:
            doc.close()
    if page_count <= 0:
        raise ValueError("PDF 不含任何页面")
    if max_pages > 0 and page_count > max_pages:
        raise ValueError(f"PDF 页数（{page_count}）超过解析上限（{max_pages} 页）")
    return page_count


def _worker_loop(conn: Any, device: str, model_source: str) -> None:
    """独立解析子进程主循环：延迟导入 MinerU/CUDA，处理请求并按指令退出回收显存。"""
    os.environ["MINERU_DEVICE_MODE"] = _resolve_mineru_device_mode(device)
    os.environ.setdefault("MINERU_MODEL_SOURCE", model_source)
    try:
        from mineru.cli.common import do_parse
    except Exception as exc:
        conn.send({"ready": False, "error": f"{type(exc).__name__}: {exc}"})
        conn.close()
        return

    try:
        import torch
    except Exception:
        torch = None

    conn.send({"ready": True})
    while True:
        try:
            task = conn.recv()
        except EOFError:
            break
        if task is None:
            break
        pdf_bytes = task["pdf_bytes"]
        backend = task["backend"]
        lang = task["lang"]
        formula_enable = bool(task["formula_enable"])
        table_enable = bool(task["table_enable"])
        try:
            with tempfile.TemporaryDirectory(prefix="mineru_parse_") as tmp_dir:
                do_parse(
                    output_dir=tmp_dir,
                    pdf_file_names=["document"],
                    pdf_bytes_list=[pdf_bytes],
                    p_lang_list=[lang],
                    backend=backend,
                    parse_method="auto",
                    formula_enable=formula_enable,
                    table_enable=table_enable,
                    f_draw_layout_bbox=False,
                    f_draw_span_bbox=False,
                    f_dump_md=False,
                    f_dump_middle_json=False,
                    f_dump_model_output=False,
                    f_dump_orig_pdf=False,
                    f_dump_content_list=True,
                )
                candidates = sorted(Path(tmp_dir).rglob("*_content_list.json"))
                if not candidates:
                    raise RuntimeError("MinerU 解析未生成 *_content_list.json 产物")
                content_list = json.loads(candidates[0].read_text(encoding="utf-8"))
            conn.send({"ok": True, "content_list": content_list})
        except Exception as exc:
            conn.send({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
        finally:
            if torch is not None and torch.cuda.is_available():
                torch.cuda.empty_cache()
    conn.close()


class ParserWorkerManager:
    """管理单个按需启动与空闲销毁的 MinerU 解析子进程。"""

    def __init__(
        self,
        device: str = DEVICE,
        model_source: str = DEFAULT_MODEL_SOURCE,
        idle_unload_seconds: float = IDLE_UNLOAD_SECONDS,
        worker_target: Any = _worker_loop,
    ) -> None:
        self._device = device
        self._model_source = model_source
        self._idle_unload_seconds = idle_unload_seconds
        self._worker_target = worker_target
        self._ctx = multiprocessing.get_context("spawn")
        self._lock = threading.Lock()
        self._process: Any = None
        self._conn: Any = None
        self._last_used = 0.0

    def is_active(self) -> bool:
        """返回解析工作子进程当前是否处于存活状态。"""
        proc = self._process
        return proc is not None and proc.is_alive()

    def _close_worker_unlocked(self, graceful: bool = True) -> None:
        """在持有互斥锁的前提下关闭或强杀当前子进程并清理管道。"""
        proc, conn = self._process, self._conn
        self._process = None
        self._conn = None
        if conn is not None:
            if graceful and proc is not None and proc.is_alive():
                try:
                    conn.send(None)
                except Exception:
                    pass
            try:
                conn.close()
            except Exception:
                pass
        if proc is not None:
            if graceful and proc.is_alive():
                proc.join(timeout=3.0)
            if proc.is_alive():
                proc.terminate()
                proc.join(timeout=3.0)
            if proc.is_alive():
                proc.kill()
                proc.join(timeout=2.0)

    def _ensure_worker_unlocked(self, startup_timeout: float = 120.0) -> Any:
        """确保独占解析子进程已启动并完成模型模块握手。"""
        if self._process is not None and self._process.is_alive() and self._conn is not None:
            return self._conn
        self._close_worker_unlocked(graceful=False)
        parent_conn, child_conn = self._ctx.Pipe()
        proc = self._ctx.Process(
            target=self._worker_target,
            args=(child_conn, self._device, self._model_source),
            daemon=False,
        )
        proc.start()
        child_conn.close()
        self._process = proc
        self._conn = parent_conn
        if not parent_conn.poll(startup_timeout):
            self._close_worker_unlocked(graceful=False)
            raise RuntimeError("MinerU 工作子进程启动握手超时")
        handshake = parent_conn.recv()
        if not handshake.get("ready"):
            self._close_worker_unlocked(graceful=False)
            raise RuntimeError(handshake.get("error") or "MinerU 工作子进程初始化失败")
        print(f"[parser] 解析工作子进程已启动（pid={proc.pid}, device={self._device}）", flush=True)
        return parent_conn

    def parse(
        self,
        pdf_bytes: bytes,
        *,
        backend: str,
        lang: str,
        formula_enable: bool,
        table_enable: bool,
        timeout_seconds: float,
    ) -> list[dict[str, Any]]:
        """串行委派工作子进程解析单份 PDF，异常或超时时销毁子进程防止显存泄漏。

        Args:
            pdf_bytes: PDF 字节流。
            backend: MinerU 后端名称。
            lang: OCR 语言标识。
            formula_enable: 是否启用公式识别。
            table_enable: 是否启用表格识别。
            timeout_seconds: 单次解析最长等待秒数。

        Returns:
            MinerU 生成的 content_list 块列表。
        """
        with self._lock:
            conn = self._ensure_worker_unlocked(startup_timeout=min(120.0, timeout_seconds))
            try:
                conn.send(
                    {
                        "pdf_bytes": pdf_bytes,
                        "backend": backend,
                        "lang": lang,
                        "formula_enable": formula_enable,
                        "table_enable": table_enable,
                    }
                )
                if not conn.poll(timeout_seconds):
                    raise TimeoutError(f"MinerU 解析超时（>{timeout_seconds:.0f}s）")
                reply = conn.recv()
            except Exception as exc:
                self._close_worker_unlocked(graceful=False)
                if isinstance(exc, RuntimeError):
                    raise
                raise RuntimeError(f"MinerU 子进程通信失败：{type(exc).__name__}: {exc}") from exc
            self._last_used = time.monotonic()
            if not reply.get("ok"):
                raise RuntimeError(reply.get("error") or "MinerU 解析返回未知错误")
            return list(reply.get("content_list") or [])

    def unload(self, reason: str = "idle") -> bool:
        """终止工作子进程以归零显存占用。

        Args:
            reason: 卸载触发原因，为 ``idle`` 时仅在超过空闲阈值后执行。

        Returns:
            是否实际执行了解析进程退出。
        """
        with self._lock:
            if not self.is_active():
                return False
            if (
                reason == "idle"
                and self._idle_unload_seconds > 0
                and (time.monotonic() - self._last_used) < self._idle_unload_seconds
            ):
                return False
            self._close_worker_unlocked(graceful=True)
        print(f"[parser] 解析工作子进程已退出（{reason}），CUDA 上下文与显存已完全释放", flush=True)
        return True


app = FastAPI(title="ecom-parser", docs_url=None, redoc_url=None)
_WORKER = ParserWorkerManager()
atexit.register(_WORKER.unload, "shutdown")


def _idle_unload_loop() -> None:
    """后台监测解析空闲时长，超时即退出子进程归零 GPU 显存。"""
    poll_interval = min(15.0, max(1.0, IDLE_UNLOAD_SECONDS / 4.0))
    while True:
        time.sleep(poll_interval)
        if not _WORKER.is_active() or IDLE_UNLOAD_SECONDS <= 0:
            continue
        try:
            _WORKER.unload("idle")
        except Exception as exc:
            print(
                f"[parser] 空闲销毁子进程异常（{type(exc).__name__}: {exc}）",
                flush=True,
            )


@app.get("/health")
def health() -> dict[str, Any]:
    """健康检查接口：返回服务设备、工作进程存活状态、空闲卸载秒数与页数上限。"""
    return {
        "status": "ok",
        "backend": DEFAULT_BACKEND,
        "device": DEVICE,
        "worker_active": _WORKER.is_active(),
        "idle_unload_seconds": IDLE_UNLOAD_SECONDS,
        "max_pages": MAX_PAGES,
    }


@app.post("/parse/pdf")
async def parse_pdf(
    file: UploadFile = File(...),
    backend: str = Form(DEFAULT_BACKEND),
    lang: str = Form("ch"),
    formula_enable: bool = Form(True),
    table_enable: bool = Form(True),
) -> dict[str, Any]:
    """解析上传 PDF 并返回 MinerU 结构化内容块列表。

    Args:
        file: PDF 文件流。
        backend: MinerU 解析后端。
        lang: OCR 语言标识。
        formula_enable: 是否启用公式识别。
        table_enable: 是否启用表格识别。

    Returns:
        包含 ``content_list``、``page_count`` 与 ``backend`` 的 JSON 字典。

    Raises:
        HTTPException: PDF 非法时返回 400；解析失败时返回 500。
    """
    data = await file.read()
    try:
        page_count = validate_pdf_bytes(data, max_pages=MAX_PAGES)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        content_list = await run_in_threadpool(
            _WORKER.parse,
            data,
            backend=backend.strip() or DEFAULT_BACKEND,
            lang=lang.strip() or "ch",
            formula_enable=formula_enable,
            table_enable=table_enable,
            timeout_seconds=DEFAULT_TIMEOUT,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {
        "content_list": content_list,
        "page_count": page_count,
        "backend": backend.strip() or DEFAULT_BACKEND,
    }


if __name__ == "__main__":
    if DEVICE.startswith("cuda"):
        _wait_for_gpu_ready()
        threading.Thread(target=gpu_watchdog, daemon=True).start()
        print(
            f"[parser] 设备 {DEVICE}，GPU 看门狗已启动（每 {GPU_WATCHDOG_INTERVAL:.0f}s 探测一次）",
            flush=True,
        )
    if IDLE_UNLOAD_SECONDS > 0:
        threading.Thread(target=_idle_unload_loop, daemon=True).start()
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")
