"""评测任务执行：Worker 内运行评测运行器、回报进度、取消与自动入库。"""

from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from taozhi.config import PROJECT_ROOT, load_config
from taozhi.domain.evaluation_modes import REAL_EVAL_MODES

_LOG = logging.getLogger(__name__)
ROOT = PROJECT_ROOT
RUNTIME = ROOT / "data" / "runtime" / "eval_jobs"
POLL_SECONDS = 2.0
SCOPE_FLAGS = {
    "full": ["--full"],
    "quick": ["--quick"],
    "retrieval": ["--retrieval-only"],
    "adversarial": ["--adversarial-only"],
    "behavior": ["--behavior-only"],
}


class EvaluationCancelled(RuntimeError):
    """评测任务被请求取消。"""


class EvaluationFailed(RuntimeError):
    """评测执行失败（崩溃、超时或报告缺失）。"""


def _python() -> str:
    """返回当前解释器路径，缺失时回退 python3。

    Returns:
        可执行 Python 解释器路径。
    """
    return sys.executable or "python3"


def _environment(progress_file: Path, report_dir: Path) -> dict[str, str]:
    """组装子进程环境：进度文件、报告隔离目录与可导入路径。"""
    env = os.environ.copy()
    env["ECOM_EVAL_PROGRESS_FILE"] = str(progress_file)
    env["ECOM_EVAL_REPORT_DIR"] = str(report_dir)
    paths = [str(ROOT), str(ROOT / "src")]
    existing = env.get("PYTHONPATH")
    if existing:
        paths.append(existing)
    env["PYTHONPATH"] = os.pathsep.join(paths)
    return env


def _materialize_cases(repo: Any, conn, job: dict, work_dir: Path) -> Path:
    """把任务绑定的数据集快照物化为运行器用例文件。

    任务必须携带快照；缺少快照、快照版本不一致或快照为空时直接失败，
    不允许回退到任何“最新数据集”或运行器默认目录。

    Args:
        conn: 数据库连接。
        job: 任务记录，含 payload.dataset_snapshot_id / dataset_version。
        work_dir: 任务工作目录。

    Returns:
        物化后的 cases.json 路径。
    """
    payload = job["payload"]
    snapshot_id = payload.get("dataset_snapshot_id")
    if not snapshot_id:
        raise EvaluationFailed("评测任务缺少数据集快照，拒绝执行")
    snapshot = repo.eval_dataset_repo.dataset_snapshot_row(conn, job["tenant_id"], snapshot_id)
    if snapshot is None:
        raise EvaluationFailed(f"数据集快照不存在：{snapshot_id}")
    if snapshot["dataset_version"] != payload["dataset_version"]:
        raise EvaluationFailed(
            f"数据集快照版本不一致：{snapshot['dataset_version']} != {payload['dataset_version']}"
        )
    rows = repo.eval_dataset_repo.dataset_snapshot_cases(conn, job["tenant_id"], snapshot_id)
    cases = [row["case_payload"] for row in rows if isinstance(row.get("case_payload"), dict)]
    if not cases:
        raise EvaluationFailed(f"数据集快照为空：{snapshot_id}")
    path = work_dir / "cases.json"
    path.write_text(json.dumps({"cases": cases}, ensure_ascii=False), encoding="utf-8")
    return path


def _validate_report_binding(report_path: Path, job: dict, dataset: dict) -> None:
    """校验运行器报告确实来自任务绑定的数据集版本与内容。

    Args:
        report_path: 运行器报告路径。
        job: 任务记录。
        dataset: 任务绑定的数据集登记行。

    Raises:
        EvaluationFailed: 报告不可读、版本不一致或内容摘要不一致时抛出。
    """
    try:
        raw = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EvaluationFailed("评测报告不可读，拒绝入库") from exc
    block = raw.get("dataset") if isinstance(raw.get("dataset"), dict) else {}
    version = block.get("version")
    if version != job["payload"]["dataset_version"]:
        raise EvaluationFailed(
            f"运行器使用了错误的数据集版本：{version} != {job['payload']['dataset_version']}"
        )
    expected = dataset.get("content_sha256") or ""
    embedded = block.get("content_sha256")
    if expected and embedded and embedded != expected:
        raise EvaluationFailed(f"报告内嵌数据集摘要与登记版本不一致：{embedded} != {expected}")
    reported_sha = raw.get("dataset_sha256")
    if expected and reported_sha and reported_sha != expected:
        raise EvaluationFailed(f"报告数据集摘要与登记版本不一致：{reported_sha} != {expected}")


def _publish_failure_reason(publish: subprocess.CompletedProcess) -> str:
    """从 publish 输出中提取真实失败原因，跳过 JSON 汇总行。"""
    stdout = (publish.stdout or "").strip()
    stderr = (publish.stderr or "").strip()
    lines = [line.strip() for line in (stderr + "\n" + stdout).splitlines() if line.strip()]
    for line in lines:
        if line.startswith("{"):
            continue
        if any(marker in line for marker in ("失败", "不一致", "ValueError", "Error", "错误")):
            return line[:500]
    for line in reversed(lines):
        if not line.startswith("{"):
            return line[:500]
    return "入库失败（无错误输出）"


def _runner_command(
    job: dict, report_dir: Path, progress_file: Path, cases_file: Path
) -> list[str]:
    """按评测类型、口径与重复次数组装运行器命令（仅支持 live 模式）。"""
    python = _python()
    report_arg = report_dir / "report.json"
    payload = job["payload"]
    if payload["mode"] not in REAL_EVAL_MODES:
        raise EvaluationFailed("评测中心只支持真实执行（live）模式")
    repeat = int(payload.get("repeat") or 1)
    if payload["eval_kind"] == "agent":
        command = [
            python,
            "-m",
            "evals.agent_eval.runner",
            "--output-dir",
            str(report_dir),
            "--progress-jsonl",
            str(progress_file),
            "--cases-file",
            str(cases_file),
            "--dataset-version",
            payload["dataset_version"],
        ]
        if repeat > 1:
            command.extend(["--trials", str(repeat)])
        return command
    command = [
        python,
        "-m",
        "evals.rag_eval.run",
        *SCOPE_FLAGS.get(payload["scope"], ["--full"]),
        "--report-path",
        str(report_arg),
        "--progress-jsonl",
        str(progress_file),
        "--dataset-version",
        payload["dataset_version"],
    ]
    if repeat > 1:
        command.extend(["--repeat", str(repeat)])
    return command


def _latest_report(report_dir: Path, eval_kind: str) -> Path:
    """定位运行器产出的报告文件。"""
    candidates = sorted(
        (
            path
            for path in report_dir.rglob("*.json")
            if path.name != "report.json" or eval_kind == "rag"
        ),
        key=lambda path: path.stat().st_mtime,
    )
    if eval_kind == "rag":
        direct = report_dir / "report.json"
        if direct.is_file():
            return direct
    if not candidates:
        raise EvaluationFailed("评测运行器未产出报告文件")
    return candidates[-1]


def _publish_command(job: dict, report_path: Path) -> list[str]:
    """组装入库命令，由评测中心 CLI 完成校验、对象存储与落库。"""
    payload = job["payload"]
    command = [
        _python(),
        "-m",
        "evals.center.cli",
        "publish",
        "--kind",
        payload["eval_kind"],
        "--report",
        str(report_path),
        "--tenant-id",
        job["tenant_id"],
        "--owner-id",
        job["owner_id"],
        "--dataset-id",
        payload["dataset_id"],
        "--dataset-version",
        payload["dataset_version"],
        "--scope",
        payload["scope"],
        "--mode",
        payload["mode"],
    ]
    if payload.get("profile_id"):
        command.extend(["--profile-id", payload["profile_id"]])
    if payload.get("mark_baseline"):
        command.append("--baseline")
    if payload.get("dataset_snapshot_id"):
        command.extend(["--snapshot-id", payload["dataset_snapshot_id"]])
    if payload.get("run_seq") is not None:
        command.extend(["--run-seq", str(payload["run_seq"])])
    if payload.get("parent_run_id"):
        command.extend(["--parent-run-id", payload["parent_run_id"]])
    if payload.get("trigger_note"):
        command.append(f"--trigger-note={payload['trigger_note']}")
    return command


def _update_progress(
    repo: Any, tenant_id: str, job_id: str, run_version: int, stage: str, progress: int
) -> None:
    """把进度写回任务表；任务已取消或版本失效时停止更新。"""
    try:
        with repo.connection() as conn:
            repo.job_repo.update_job_stage(
                conn, tenant_id, job_id, run_version, stage[:200], max(0, min(100, progress))
            )
    except Exception as exc:
        _LOG.warning("评测任务 %s 进度写回失败（%s）", job_id, type(exc).__name__)
        return


def _cancel_requested(repo: Any, job_id: str) -> bool:
    """读取任务的取消标记。"""
    with repo.connection() as conn:
        current = repo.job_repo.get_job_by_id(conn, job_id)
    return bool(current and current["cancel_requested"])


def _terminate(process: subprocess.Popen) -> None:
    """终止评测子进程组，先礼后兵。"""
    if process.poll() is not None:
        return
    try:
        os.killpg(os.getpgid(process.pid), signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(os.getpgid(process.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            process.kill()


def _tail_progress(
    repo: Any, path: Path, tenant_id: str, job_id: str, run_version: int, stop: threading.Event
) -> None:
    """尾随换行完整落盘的进度 JSONL 并回写任务阶段与百分比。"""
    offset = 0
    while not stop.is_set():
        try:
            with path.open("rb") as handle:
                handle.seek(offset)
                while True:
                    raw = handle.readline()
                    if not raw or not raw.endswith(b"\n"):
                        break
                    offset = handle.tell()
                    try:
                        record = json.loads(raw.decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        continue
                    stage = str(record.get("stage") or "")
                    progress = int(record.get("progress") or 0)
                    if stage:
                        _update_progress(repo, tenant_id, job_id, run_version, stage, progress)
        except FileNotFoundError:
            pass
        stop.wait(POLL_SECONDS)


def _run_process(
    repo: Any,
    command: list[str],
    *,
    env: dict[str, str],
    log_path: Path,
    tenant_id: str,
    job_id: str,
    run_version: int,
    timeout_seconds: int,
    progress_file: Path,
) -> int:
    """运行为器子进程：尾随进度、响应取消与超时。"""
    with log_path.open("wb") as log:
        process = subprocess.Popen(
            command,
            cwd=str(ROOT),
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        stop = threading.Event()
        tail = threading.Thread(
            target=_tail_progress,
            args=(repo, progress_file, tenant_id, job_id, run_version, stop),
            daemon=True,
        )
        tail.start()
        deadline = time.monotonic() + timeout_seconds
        try:
            while process.poll() is None:
                if _cancel_requested(repo, job_id):
                    _terminate(process)
                    raise EvaluationCancelled("评测任务已取消")
                if time.monotonic() >= deadline:
                    _terminate(process)
                    raise EvaluationFailed(f"评测执行超过 {timeout_seconds} 秒未完成")
                time.sleep(POLL_SECONDS)
            return process.returncode
        finally:
            if process.poll() is None:
                _terminate(process)
            stop.set()
            tail.join(timeout=5.0)


def process_evaluation_job(repo: Any, job: dict) -> None:
    """执行一次评测任务：运行 → 校验 → 入库，并把终态写回任务表。"""
    cfg = load_config()
    job_id = job["id"]
    timeout_seconds = int(getattr(cfg, "eval_timeout_seconds", 3600))
    work_dir = RUNTIME / f"{job_id}_v{job['run_version']}"
    report_dir = work_dir / "report"
    work_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    report_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    progress_file = work_dir / "progress.jsonl"
    progress_file.write_text("", encoding="utf-8")
    log_path = work_dir / "runner.log"
    try:
        with repo.connection() as conn:
            dataset = repo.eval_dataset_repo.dataset_row(conn, job["payload"]["dataset_id"])
            if dataset is None:
                raise EvaluationFailed("评测数据集不存在")
            cases_file = _materialize_cases(repo, conn, job, work_dir)
        command = _runner_command(job, report_dir, progress_file, cases_file)
        _LOG.info(
            "评测任务 %s 开始执行（%s/%s/%s）",
            job_id,
            job["payload"]["eval_kind"],
            job["payload"]["scope"],
            job["payload"]["mode"],
        )
        _update_progress(repo, job["tenant_id"], job_id, job["run_version"], "启动评测运行器", 3)
        exit_code = _run_process(
            repo,
            command,
            env=_environment(progress_file, report_dir),
            log_path=log_path,
            tenant_id=job["tenant_id"],
            job_id=job_id,
            run_version=job["run_version"],
            timeout_seconds=timeout_seconds,
            progress_file=progress_file,
        )
        if exit_code < 0 or exit_code > 1:
            raise EvaluationFailed(f"评测运行器异常退出（exit_code={exit_code}）")
        report_path = _latest_report(report_dir, job["payload"]["eval_kind"])
        _validate_report_binding(report_path, job, dataset)
        _update_progress(
            repo, job["tenant_id"], job_id, job["run_version"], "校验并入库评测报告", 93
        )
        publish = subprocess.run(
            _publish_command(job, report_path),
            cwd=str(ROOT),
            env=_environment(progress_file, report_dir),
            capture_output=True,
            text=True,
            timeout=600,
        )
        if publish.returncode != 0:
            output = "\n".join(part for part in (publish.stderr, publish.stdout) if part)
            _LOG.error("评测任务 %s 入库失败，publish 输出：\n%s", job_id, output[:8000])
            raise EvaluationFailed(f"评测报告入库失败：{_publish_failure_reason(publish)}")
        result = {}
        for line in reversed((publish.stdout or "").strip().splitlines()):
            try:
                result = json.loads(line)
                break
            except json.JSONDecodeError:
                continue
        with repo.connection() as conn:
            repo.job_repo.complete_job(
                conn,
                tenant_id=job["tenant_id"],
                job_id=job_id,
                run_version=job["run_version"],
                state="completed",
                stage="评测完成",
                result={**result, "exit_code": exit_code},
                sources=[],
            )
        _LOG.info("评测任务 %s 完成：批次 %s", job_id, result.get("run_id"))
    except EvaluationCancelled:
        with repo.connection() as conn:
            repo.job_repo.complete_job(
                conn,
                tenant_id=job["tenant_id"],
                job_id=job_id,
                run_version=job["run_version"],
                state="cancelled",
                stage="评测已取消",
                result={"reason": "已取消"},
                sources=[],
            )
    except Exception as exc:
        message = (
            str(exc)
            if isinstance(exc, EvaluationFailed)
            else f"评测执行失败（{type(exc).__name__}）"
        )
        _LOG.error("评测任务 %s 失败：%s", job_id, type(exc).__name__)
        with repo.connection() as conn:
            repo.job_repo.complete_job(
                conn,
                tenant_id=job["tenant_id"],
                job_id=job_id,
                run_version=job["run_version"],
                state="failed",
                stage=message[:200],
                result={"error": message[:500]},
                sources=[],
            )
