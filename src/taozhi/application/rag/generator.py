"""基于编号授权证据的单次受控流式生成节点（Direct Grounded Streaming）。"""

from __future__ import annotations

import json
import time

from taozhi import config as taozhi_config
from taozhi.application.common.task_guard import (
    authorized_running_task,
    empty_token_usage,
    merge_token_usage,
    validate_task_execution,
)
from taozhi.application.memory.context import token_profile
from taozhi.application.memory.recall import render_digest
from taozhi.application.services.task_output import publish_answer_delta, publish_report_delta
from taozhi.domain import telemetry
from taozhi.domain.context_budget import estimate_tokens
from taozhi.domain.interfaces.rag import get_rag_ports
from taozhi.domain.observability import usage_scope
from taozhi.domain.privacy import redact

from .phases import RagPhase
from .prompts import RAG_PROMPTS
from .state import State

_STREAM_FLUSH_CHARS = 80
_STREAM_FLUSH_INTERVAL_SEC = 0.25


def format_evidence_blocks(
    evidence: list[dict],
    *,
    quote_cap: int,
    evidence_budget_tokens: int,
    profile,
) -> tuple[str, int, int]:
    """按文档多样性轮转选中证据并维持原始 [1]..[N] 编号输出。"""
    if not evidence:
        return "", 0, 0
    formatted: list[tuple[int, str, int, str]] = []
    grouped: dict[str, list[int]] = {}
    for idx, item in enumerate(evidence):
        title = redact(str(item.get("title") or "授权文档"))
        quote = redact(str(item.get("quote") or "")[:quote_cap])
        version = item.get("version") or 1
        page = item.get("page")
        page_label = f" · 第{page}页" if page else ""
        block = f"[{idx + 1}] 《{title}》（V{version}{page_label}）\n{quote}"
        block_tokens = estimate_tokens(block, profile=profile)
        doc_key = str(item.get("document_id") or f"__doc_{idx}")
        formatted.append((idx, doc_key, block_tokens, block))
        grouped.setdefault(doc_key, []).append(idx)

    rr_indices: list[int] = []
    max_depth = max(len(indices) for indices in grouped.values())
    for depth in range(max_depth):
        for indices in grouped.values():
            if depth < len(indices):
                rr_indices.append(indices[depth])

    selected: list[int] = []
    used_tokens = 0
    for idx in rr_indices:
        block_tokens = formatted[idx][2]
        if selected and used_tokens + block_tokens > evidence_budget_tokens:
            continue
        selected.append(idx)
        used_tokens += block_tokens

    ordered_blocks = [formatted[idx][3] for idx in sorted(selected)]
    return "\n\n".join(ordered_blocks), len(ordered_blocks), used_tokens


def _merge_generation_usage(
    usage_list: list[dict], token_usage: dict, model_calls: int, record: dict, totals: dict
) -> tuple[list[dict], dict, int]:
    """合并生成阶段调用记录、累计 Token 账本与调用次数。"""
    next_usage = [*usage_list, record]
    next_tokens = merge_token_usage(token_usage, "rag.generator", totals)
    return next_usage, next_tokens, model_calls + 1


def _has_retry_budget(tasks, state: State, config) -> bool:
    """检查在首包未产出前是否仍有富余模型预算供瞬时抖动重试一次。"""
    if int(config.max_model_calls) <= 1:
        return False
    try:
        with tasks.connection() as c:
            return tasks.count_model_calls(c, state["job_id"]) < int(config.max_model_calls)
    except Exception:
        return False


def _stream_draft(
    state: State,
    user_content: str,
    tier: str,
    system: str,
    can_stream: bool,
    started: float,
    progress: dict[str, int | bool],
) -> list[str]:
    """消费一次流式生成并按批次合并增量写盘，未产出首包异常交由上层统一决策。"""
    chunks: list[str] = []
    pending: list[str] = []
    pending_chars = 0
    last_flush = started

    def _flush_pending() -> None:
        """将当前缓冲的流式增量一次性推送至任务输出事件表。"""
        nonlocal pending_chars, last_flush
        if not pending:
            return
        batch = "".join(pending)
        pending.clear()
        pending_chars = 0
        publish_answer_delta(
            get_rag_ports().services,
            state["job_id"],
            state["run_version"],
            batch,
            state["sources"],
        )
        last_flush = time.monotonic()
        progress["streamed_any"] = True

    try:
        for delta in get_rag_ports().model.chat_stream(
            [{"role": "user", "content": user_content}],
            tier=tier,
            system=system or "",
            max_tokens=1536,
        ):
            if not delta:
                continue
            is_first = progress["ttft_ms"] == 0
            if is_first:
                progress["ttft_ms"] = max(1, int((time.monotonic() - started) * 1000))
            chunks.append(delta)
            if can_stream:
                pending.append(delta)
                pending_chars += len(delta)
                if (
                    is_first
                    or pending_chars >= _STREAM_FLUSH_CHARS
                    or (time.monotonic() - last_flush) >= _STREAM_FLUSH_INTERVAL_SEC
                ):
                    _flush_pending()
        if can_stream and pending:
            _flush_pending()
    except Exception:
        if progress["streamed_any"] and can_stream:
            publish_report_delta(
                get_rag_ports().services, state["job_id"], state["run_version"], None
            )
        raise
    return chunks


def generate_answer(state: State) -> dict:
    """在授权与调用预算护栏下执行单次受控流式答案生成并实时推送 SSE 增量。"""
    tasks = get_rag_ports().tasks
    _, job = validate_task_execution(state, "基于授权资料流式生成答复", 55)
    evidence = state["evidence"]
    settings = taozhi_config.get_settings()
    config = taozhi_config.load_config()
    if not settings.has_llm:
        return {
            "draft_answer": "",
            "draft_streamed": False,
            "missing": list(state.get("missing") or []) + ["知识问答模型尚未配置。"],
            "verification_issue": "model_unconfigured",
            "phase": RagPhase.ANSWER_GENERATED.value,
        }

    with tasks.connection() as c:
        spent = tasks.count_model_calls(c, state["job_id"])
    if spent >= config.max_model_calls:
        return {
            "draft_answer": "",
            "draft_streamed": False,
            "missing": list(state.get("missing") or []) + ["本任务已达到模型调用预算。"],
            "verification_issue": "budget_exhausted",
            "phase": RagPhase.ANSWER_GENERATED.value,
        }

    profile = token_profile(settings)
    evidence_text, packed_count, used_tokens = format_evidence_blocks(
        evidence,
        quote_cap=int(config.quote_max_chars),
        evidence_budget_tokens=int(settings.context_evidence_budget_tokens),
        profile=profile,
    )
    digest_text = render_digest(
        state.get("conversation_digest"),
        max_chars=int(settings.context_conversation_digest_tokens / max(profile.cjk_weight, 0.01)),
    )
    plan = state.get("query_plan") or {}
    standalone_query = str(plan.get("standalone_query") or state["question"])

    with telemetry.node_span(
        "context.prepare_generation",
        "CHAIN",
        {"context.evidence_count": packed_count, "context.evidence_tokens": used_tokens},
    ) as span:
        payload: dict = {
            "用户问题": redact(state["question"]),
            "授权编号证据": evidence_text,
        }
        if standalone_query and standalone_query != state["question"]:
            payload["检索补全问句"] = redact(standalone_query)
        if digest_text:
            payload["会话摘要（仅为背景参考，严禁引用或当作证据）"] = digest_text
        user_content = json.dumps(payload, ensure_ascii=False)
        if span is not None:
            span.set_attribute("context.output_chars", len(user_content))

    system, _ = RAG_PROMPTS.render("rag.answer.grounded", {})
    tier = (
        "strong"
        if plan.get("needs_multi_hop") and getattr(settings, "strong_model", "")
        else "fast"
    )
    can_stream = not (
        bool(job["payload"].get("require_review"))
        or state["hard_block"]
        or state["external_blocked"]
    )

    with tasks.connection() as c:
        authorized_running_task(c, state, external=True)
        current = tasks.lock_running_job(c, state["job_id"], state["run_version"])
        if tasks.count_model_calls(c, state["job_id"]) >= config.max_model_calls:
            return {
                "draft_answer": "",
                "draft_streamed": False,
                "missing": list(state.get("missing") or []) + ["本任务已达到模型调用预算。"],
                "verification_issue": "budget_exhausted",
                "phase": RagPhase.ANSWER_GENERATED.value,
            }
        call_id = tasks.insert_model_call(c, current["tenant_id"], state["job_id"], "rag.generator")

    started = time.monotonic()
    outcome = "ok"
    chunks: list[str] = []
    progress: dict[str, int | bool] = {"ttft_ms": 0, "streamed_any": False}
    with usage_scope() as gen_usage:
        try:
            chunks = _stream_draft(
                state, user_content, tier, system or "", can_stream, started, progress
            )
        except Exception as exc:
            if progress["ttft_ms"] == 0 and _has_retry_budget(tasks, state, config):
                progress = {"ttft_ms": 0, "streamed_any": False}
                try:
                    chunks = _stream_draft(
                        state, user_content, tier, system or "", can_stream, started, progress
                    )
                except Exception as retry_exc:
                    outcome = "failed"
                    telemetry.record_diagnostic("rag.generator", "fallback", retry_exc)
            else:
                outcome = "failed"
                telemetry.record_diagnostic("rag.generator", "fallback", exc)

    ttft_ms = int(progress["ttft_ms"])
    streamed_any = bool(progress["streamed_any"])
    elapsed = int((time.monotonic() - started) * 1000)
    usage_totals = gen_usage.to_dict()
    if call_id:
        try:
            with tasks.connection() as c:
                tasks.update_model_call(
                    c,
                    call_id,
                    elapsed,
                    usage_totals["prompt_tokens"],
                    usage_totals["completion_tokens"],
                    outcome,
                )
        except Exception as exc:
            telemetry.record_diagnostic("storage.write", "skipped", exc)

    draft_text = "".join(chunks).strip() if outcome == "ok" else ""
    usage_list, merged_tokens, next_calls = _merge_generation_usage(
        list(state.get("usage") or []),
        state.get("token_usage") or empty_token_usage(),
        int(state.get("model_calls") or 0),
        {
            "role": "rag.generator",
            "elapsed_ms": elapsed,
            "ttft_ms": ttft_ms,
            "outcome": outcome,
            **usage_totals,
        },
        usage_totals,
    )
    degraded = {
        **(state.get("degraded") or {}),
        "llm_failover_used": bool(
            (state.get("degraded") or {}).get("llm_failover_used")
            or merged_tokens.get("failovers", 0) > 0
        ),
        "generator_failed": outcome == "failed",
    }
    timing = {**(state.get("timing") or {}), "ttft_ms": ttft_ms}
    out: dict = {
        "draft_answer": draft_text,
        "draft_streamed": streamed_any,
        "model_calls": next_calls,
        "usage": usage_list,
        "token_usage": merged_tokens,
        "degraded": degraded,
        "timing": timing,
        "phase": RagPhase.ANSWER_GENERATED.value,
    }
    if outcome == "failed":
        out["verification_issue"] = "model_unavailable"
        out["missing"] = list(
            dict.fromkeys([*(state.get("missing") or []), "问答生成模型暂时不可用。"])
        )
    elif not draft_text:
        out["verification_issue"] = "model_empty_output"
        out["missing"] = list(
            dict.fromkeys([*(state.get("missing") or []), "模型未生成有效答复。"])
        )
    return out
