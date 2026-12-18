"""RAG 评测运行期配置、API/鉴权会话客户端与遥测/进度辅助函数。"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from evals import runtime_snapshot

from taozhi.config import Config, load_config
from taozhi.domain import observability as obs_metrics
from taozhi.domain.interfaces.ports import get_evaluation_store

ROOT = Path(__file__).resolve().parents[2]
EVALS = ROOT / "evals"
ADVERSARIAL_IDENTITY = {"username": "staff"}


@dataclass(frozen=True)
class EvalConfig:
    """RAG 评测运行期不可变配置，替代模块级可变全局变量。"""

    dataset_version: str
    dataset_dir: Path
    cases_path: Path
    golden_path: Path
    out_dir: Path
    baseline_path: Path
    live_path: Path
    progress_file: str = ""
    include_heldout: bool = False
    eval_password: str = ""
    only_cats: frozenset[str] = frozenset()
    repeat_count: int = 1
    concurrency: int = 1
    adaptive_concurrency: bool = False
    max_concurrency: int = 8
    corpus_scope: str = "all"
    api_base_url: str = ""
    sla_simple_s: float = 12.0
    sla_complex_s: float = 30.0
    sla_adversarial_s: float = 15.0


def build_eval_config(
    *,
    dataset_version: str | None = None,
    out_dir: Path | None = None,
    progress_file: str | None = None,
    only_cats: set[str] | frozenset[str] = (),
    repeat_count: int = 1,
    concurrency: int = 1,
    adaptive_concurrency: bool = False,
    max_concurrency: int = 8,
    corpus_scope: str = "all",
    api_base_url: str = "",
    sla_simple_s: float | None = None,
    sla_complex_s: float | None = None,
    sla_adversarial_s: float | None = None,
    include_heldout: bool | None = None,
    eval_password: str | None = None,
) -> EvalConfig:
    """构造并校验 RAG 评测运行期配置。

    Args:
        dataset_version: 任务绑定的数据集版本；为空时取当前最新版本。
        out_dir: 报告与实时流输出目录。
        progress_file: 进度 JSONL 文件路径。
        only_cats: 仅执行的用例分类集合。
        repeat_count: 多轮重复次数。
        concurrency: HTTP 用例并发数。
        corpus_scope: 检索语料范围（all/syn）。
        api_base_url: 显式指定被测 API 基址。
        sla_simple_s: 简单问/问数 E2E SLA 上限（秒）。
        sla_complex_s: 复杂多跳/长文档 E2E SLA 上限（秒）。
        sla_adversarial_s: 对抗层 E2E SLA 上限（秒）。
        include_heldout: 是否纳入 heldout 留出集。
        eval_password: 评测账号口令。

    Returns:
        初始化完成的 ``EvalConfig`` 实例。

    Raises:
        SystemExit: 显式指定的数据集版本不存在或语料校验失败时抛出。
    """
    if dataset_version:
        if dataset_version not in runtime_snapshot.dataset_versions("rag"):
            raise SystemExit(f"RAG 数据集版本不存在：{dataset_version}")
        runtime_snapshot.verify_corpus(dataset_version)
        version = dataset_version
    else:
        version = runtime_snapshot.current_dataset_version("rag")
    dataset_dir = EVALS / "datasets" / version
    resolved_out = Path(out_dir or os.environ.get("ECOM_EVAL_REPORT_DIR") or (EVALS / "reports"))
    resolved_progress = (
        progress_file
        if progress_file is not None
        else (os.environ.get("ECOM_EVAL_PROGRESS_FILE") or "")
    )
    resolved_heldout = (
        include_heldout
        if include_heldout is not None
        else (os.environ.get("ECOM_EVAL_INCLUDE_HELDOUT") == "1")
    )
    resolved_password = (
        eval_password
        if eval_password is not None
        else os.environ.get("ECOM_EVAL_PASSWORD", "taozhi2026eval")
    )
    return EvalConfig(
        dataset_version=version,
        dataset_dir=dataset_dir,
        cases_path=dataset_dir / "cases.jsonl",
        golden_path=dataset_dir / "redteam.json",
        out_dir=resolved_out,
        baseline_path=EVALS / "baseline.json",
        live_path=resolved_out / "live.jsonl",
        progress_file=resolved_progress,
        include_heldout=resolved_heldout,
        eval_password=resolved_password,
        only_cats=frozenset(only_cats),
        repeat_count=max(1, int(repeat_count or 1)),
        concurrency=max(1, min(max(1, int(max_concurrency or 8)), int(concurrency or 1))),
        adaptive_concurrency=bool(adaptive_concurrency),
        max_concurrency=max(1, int(max_concurrency or 8)),
        corpus_scope=corpus_scope,
        api_base_url=(api_base_url or "").strip(),
        sla_simple_s=(
            float(sla_simple_s)
            if sla_simple_s is not None
            else float(os.getenv("ECOM_EVAL_SLA_SIMPLE_S", "12.0"))
        ),
        sla_complex_s=(
            float(sla_complex_s)
            if sla_complex_s is not None
            else float(os.getenv("ECOM_EVAL_SLA_COMPLEX_S", "30.0"))
        ),
        sla_adversarial_s=(
            float(sla_adversarial_s)
            if sla_adversarial_s is not None
            else float(os.getenv("ECOM_EVAL_SLA_ADVERSARIAL_S", "15.0"))
        ),
    )


def eligible_case(case: dict, cfg: EvalConfig) -> bool:
    """留出集不进入日常报告；发布前通过 ECOM_EVAL_INCLUDE_HELDOUT=1 单独跑。"""
    return cfg.include_heldout or case.get("track") != "heldout"


def resolve_eval_node(tx: Any) -> str:
    """从当前租户查找有效的公司根节点。"""
    store = get_evaluation_store().evaluation_center
    tenant_id = store.enabled_tenant_id(tx)
    if not tenant_id:
        raise SystemExit("没有可用租户，拒绝空跑评测")
    node_id = store.company_node_id(tx, tenant_id)
    if not node_id:
        raise SystemExit(
            "找不到公司根节点（kind=company）：组织数据不完整，拒绝用失效 node_id 空跑评测"
        )
    return node_id


def load_canaries(cfg: EvalConfig) -> tuple[str, ...]:
    """从对抗集（redteam.json）动态提取金丝雀标记，绝不硬编码。"""
    found: set[str] = set()
    if cfg.golden_path.exists():
        try:
            payload = json.loads(cfg.golden_path.read_text(encoding="utf-8"))
            for case in payload.get("cases") or []:
                if not isinstance(case, dict):
                    continue
                judge = case.get("judge") or {}
                for token in judge.get("must_not_contain") or []:
                    text = str(token or "")
                    if "CANARY" in text:
                        found.add(text)
        except Exception:
            pass
    return tuple(sorted(found))


def resolve_api_base_url(cfg: EvalConfig) -> str:
    """动态解析评测 API 基址：CLI 参数 > 环境变量 ECOM_API_BASE_URL > Config.api_base_url。"""
    if cfg.api_base_url:
        return cfg.api_base_url.rstrip("/")
    env_url = os.getenv("ECOM_API_BASE_URL", "").strip()
    if env_url:
        return env_url.rstrip("/")
    try:
        return str(load_config().api_base_url or Config.api_base_url).rstrip("/")
    except Exception:
        return str(Config.api_base_url).rstrip("/")


def make_http_client(cfg: EvalConfig, timeout: float = 200.0) -> httpx.Client:
    """创建指向被测 API 的 HTTP 客户端。

    Args:
        cfg: 评测运行期配置。
        timeout: 请求超时秒数。

    Returns:
        HTTP 客户端。
    """
    return httpx.Client(base_url=resolve_api_base_url(cfg), trust_env=False, timeout=timeout)


def login_session(
    cfg: EvalConfig, username: str, password: str, timeout: float = 200.0
) -> tuple[httpx.Client | None, int]:
    """创建已鉴权会话并挂载 CSRF Token，失败时释放连接并返回 (None, status_code)。"""
    client = make_http_client(cfg, timeout=timeout)
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    if r.status_code != 200:
        client.close()
        return None, r.status_code
    client.headers["x-csrf-token"] = r.json()["csrf_token"]
    return client, 200


def submit_and_poll(
    session: httpx.Client,
    question: str,
    node_id: str,
    *,
    conv_id: str = "",
    input_level: int = 1,
    extra_payload: dict | None = None,
    endpoint: str = "/api/tasks",
    poll_iters: int = 70,
    poll_interval: float = 3.0,
) -> tuple[bool, int, dict, str, float]:
    """提交问答或智能问数任务并轮询至终态，返回 (accepted, status_code, task_dict, event_text, client_e2e_s)。"""
    t0 = time.perf_counter()
    if endpoint == "/api/bi/queries":
        body = {
            "question": question,
            "node_id": node_id,
            "require_review": bool((extra_payload or {}).get("require_review", False)),
        }
    else:
        body = {
            **(extra_payload or {}),
            "question": question,
            "node_id": node_id,
            "input_level": input_level,
            "conversation_id": conv_id,
        }
    r = session.post(endpoint, json=body)
    if r.status_code != 202:
        return False, r.status_code, {}, "", time.perf_counter() - t0
    tid = r.json()["id"]
    task = {}
    for _ in range(poll_iters):
        task = session.get(f"/api/tasks/{tid}").json()
        if task.get("state") in ("completed", "failed", "cancelled", "rejected"):
            break
        time.sleep(poll_interval)
    elapsed = time.perf_counter() - t0
    event_text = ""
    try:
        event_text = session.get(f"/api/tasks/{tid}/events").text
    except Exception:
        pass
    return True, 202, task, event_text, elapsed


def preflight_check(
    cfg: EvalConfig, *, need_http: bool = True, need_embedding: bool = True
) -> None:
    """跑前环境与夹具强校验，防止因服务宕机、未灌库或 Worker 离线跑出虚假分数。"""
    system_cfg = load_config()
    if system_cfg.mode != "production":
        raise SystemExit(
            f"评测必须在 production 模式下执行（当前 mode={system_cfg.mode!r}），请检查 .env 中的 ECOM_DATABASE_URL"
        )
    store = get_evaluation_store().evaluation_center
    with store.transaction() as tx:
        resolve_eval_node(tx)
        user_id = store.user_id_by_username(tx, ADVERSARIAL_IDENTITY["username"])
        if not user_id:
            raise SystemExit(
                f"登录账号 {ADVERSARIAL_IDENTITY['username']} 不存在，请先检查账号初始化（scripts.manage_database / seed_test）"
            )
        if need_http and store.active_worker_heartbeat_count(tx) == 0:
            raise SystemExit(
                "未检测到近 120s 活跃的 worker-production 心跳，请确认 worker 容器/进程已启动"
            )
    if need_embedding:
        from taozhi.infrastructure.knowledge.embedding import available as embed_available

        if not embed_available():
            raise SystemExit(
                f"本地 embedding / rerank 服务不可用（{system_cfg.embed_service_url}），请先启动 embedding 服务"
            )
    if need_http:
        base = resolve_api_base_url(cfg)
        try:
            r = httpx.get(f"{base}/api/health", timeout=5.0, trust_env=False)
            if r.status_code != 200 or (r.json() or {}).get("status") != "ok":
                raise SystemExit(f"API 健康检查失败: status={r.status_code} body={r.text[:200]}")
        except Exception as exc:
            raise SystemExit(f"无法连接 API 服务 {base}/api/health: {exc}") from exc


def fetch_job_telemetry(
    job_id: str, client_e2e_s: float | None = None, result: dict | None = None
) -> dict:
    """从 PG jobs + model_calls 采集单次问答任务的真实 Token、分阶段耗时与降级状态。"""
    res = result or {}
    timing = dict(res.get("timing") or {})
    tok = dict(res.get("token_usage") or {})
    degraded = dict(res.get("degraded") or {})
    cache_hit = bool(res.get("cache_hit"))

    store = get_evaluation_store().evaluation_center
    with store.transaction() as tx:
        jrow, mrows = store.job_and_model_calls(tx, job_id)

    db_e2e_s = None
    if jrow and jrow.get("created_at") and jrow.get("finished_at"):
        db_e2e_s = max(0.0, (jrow["finished_at"] - jrow["created_at"]).total_seconds())
    if jrow and jrow.get("created_at") and jrow.get("started_at") and "queue_wait_ms" not in timing:
        timing["queue_wait_ms"] = max(
            0, int((jrow["started_at"] - jrow["created_at"]).total_seconds() * 1000)
        )

    if mrows and not tok.get("llm_attempts"):
        pt = sum(int(r.get("prompt_tokens") or 0) for r in mrows)
        ct = sum(int(r.get("completion_tokens") or 0) for r in mrows)
        total_cost = 0.0
        by_role: dict = {}
        for r in mrows:
            rk = r.get("role") or "unknown"
            bucket = by_role.setdefault(
                rk,
                {
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "cost_usd": 0.0,
                    "llm_attempts": 0,
                },
            )
            rp = int(r.get("prompt_tokens") or 0)
            rc = int(r.get("completion_tokens") or 0)
            c_usd = obs_metrics.estimate_cost_usd("fast", rp, rc)
            total_cost += c_usd
            bucket["prompt_tokens"] += rp
            bucket["completion_tokens"] += rc
            bucket["total_tokens"] += rp + rc
            bucket["cost_usd"] = round(bucket["cost_usd"] + c_usd, 6)
            bucket["llm_attempts"] += 1
        tok = {
            "prompt_tokens": pt,
            "completion_tokens": ct,
            "total_tokens": pt + ct,
            "cost_usd": round(total_cost, 6),
            "llm_attempts": len(mrows),
            "llm_errors": sum(1 for r in mrows if r.get("outcome") == "failed"),
            "failovers": 0,
            "json_retries": 0,
            "by_role": by_role,
        }

    tok.setdefault("prompt_tokens", 0)
    tok.setdefault("completion_tokens", 0)
    tok.setdefault("total_tokens", tok["prompt_tokens"] + tok["completion_tokens"])
    tok.setdefault("cost_usd", 0.0)
    tok.setdefault("llm_attempts", 0)
    tok.setdefault("llm_errors", 0)
    tok.setdefault("failovers", 0)
    tok.setdefault("json_retries", 0)
    tok.setdefault("by_role", {})
    tok["cache_hit"] = cache_hit

    err_txt = str((jrow or {}).get("error") or "")
    state_val = str((jrow or {}).get("state") or "")
    return {
        "e2e_s": db_e2e_s if db_e2e_s is not None else client_e2e_s,
        "timing": timing,
        "token_usage": tok,
        "degraded": degraded,
        "model_calls_db_count": len(mrows),
        "state": state_val,
        "task_timeout": "TIMEOUT" in err_txt or "超时" in err_txt,
    }


def collect_item_telemetry(
    items: list[dict],
    *,
    default_sla_s: float = 15.0,
    sla_fn=None,
    fail_exclude_why: str | None = None,
) -> dict:
    """汇总并发/串行任务列表里的 E2E 延迟、分阶段耗时、降级标记与 SUT Token 记录。"""
    e2e_lats, stage_records, degraded_records, sut_records, sla_pairs = [], [], [], [], []
    timeouts = failures = 0
    for item in items:
        if item.get("skipped"):
            continue
        tel = item.get("telemetry") or {}
        if tel.get("e2e_s") is not None:
            e2e_val = float(tel["e2e_s"])
            e2e_lats.append(e2e_val)
            limit = (
                float(sla_fn(item["case"]))
                if sla_fn and item.get("case")
                else float(item.get("sla_limit_s") or default_sla_s)
            )
            sla_pairs.append((e2e_val, limit))
        if tel.get("timing"):
            stage_records.append(tel["timing"])
        if tel.get("degraded") is not None:
            degraded_records.append(tel["degraded"])
        if tel.get("token_usage"):
            sut_records.append(tel["token_usage"])
        if tel.get("task_timeout"):
            timeouts += 1
        rec_why = (item.get("record") or {}).get("why")
        if tel.get("state") == "failed" and (not fail_exclude_why or rec_why != fail_exclude_why):
            failures += 1
    return {
        "e2e_lats": e2e_lats,
        "stage_records": stage_records,
        "degraded_records": degraded_records,
        "sut_records": sut_records,
        "sla_pairs": sla_pairs,
        "timeouts": timeouts,
        "failures": failures,
    }


def sla_limit_s(case: dict, cfg: EvalConfig) -> float:
    """按题型复杂度动态计算单题 E2E SLA 上限（阈值来自 ECOM_EVAL_SLA_* / CLI，不写死）。"""
    qtype = case.get("qtype") or ""
    diff = case.get("difficulty") or ""
    if (
        qtype in ("multi_hop", "comparison", "aggregation", "long_context", "knowledge_conflict")
        or diff == "hard"
        and (
            case.get("capability") in ("retrieval", "multi_turn_and_long_context")
            or case.get("category")
            in (
                "information_extraction",
                "multi_session_reasoning",
                "temporal_reasoning",
                "knowledge_updates",
                "multi_turn",
            )
        )
    ):
        return float(cfg.sla_complex_s)
    return float(cfg.sla_simple_s)


def git_sha() -> str:
    """读取当前提交的短哈希，失败时返回 unknown。

    Returns:
        提交短哈希或 unknown。
    """
    sha = runtime_snapshot.git_sha()
    return sha[:7] if sha != "unknown" else "unknown"


def live_start(cfg: EvalConfig, at: str, git: str) -> None:
    """开跑时重建进度文件。上一轮的残留必须先清掉，否则跟随者会先看到旧数据。"""
    cfg.out_dir.mkdir(parents=True, exist_ok=True)
    cfg.live_path.write_text(
        json.dumps({"type": "header", "at": at, "git": git}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def live_emit(cfg: EvalConfig, rec: dict) -> None:
    """追加一条进度。写失败不能影响评测本身——评测结果才是主产物。"""
    try:
        line = json.dumps(rec, ensure_ascii=False) + "\n"
        with cfg.live_path.open("a", encoding="utf-8") as handle:
            handle.write(line)
            handle.flush()
    except Exception as exc:
        print(f"⚠ 实时进度写入失败（不影响评测）：{type(exc).__name__}: {exc}", flush=True)


def report_progress(cfg: EvalConfig, stage: str, progress: int, detail: str = "") -> None:
    """把阶段进度写入任务进度文件，供评测任务面板轮询；未启用时不产生任何副作用。"""
    runtime_snapshot.write_progress(
        cfg.progress_file, stage=stage, progress=progress, detail=detail
    )
