"""确定性事实/数字/引文/冲突护栏校验、纠错自愈与分层答复定稿节点。"""

from __future__ import annotations

import json
import re
import time

from taozhi import config as taozhi_config
from taozhi.application.common.task_guard import (
    authorized_running_task,
    merge_token_usage,
    validate_task_execution,
)
from taozhi.application.memory.context import token_profile
from taozhi.application.services.task_output import publish_answer_delta, publish_report_delta
from taozhi.domain import telemetry
from taozhi.domain.interfaces.rag import get_rag_ports
from taozhi.domain.knowledge_answer import (
    AnswerBasis,
    PublicSource,
    allows_general_knowledge_fallback,
    current_shanghai_clock,
    resolve_evidence_gap,
)
from taozhi.domain.observability import usage_scope
from taozhi.domain.privacy import redact
from taozhi.domain.question_context import recalls_previous_evidence, refers_to_previous_question
from taozhi.domain.rag_verification import (
    cited_paragraphs,
    document_addresses_question,
    verify_grounded_answer,
)

from .generator import format_evidence_blocks
from .phases import RagPhase, is_external_llm_allowed
from .prompts import RAG_PROMPTS
from .state import State

_VERIFICATION_ACTIONS = {
    "model_unconfigured": "如需自动核验，请联系管理员配置知识问答模型后重新提问。",
    "budget_exhausted": "如需自动核验，请聚焦一个问题重新提问，或请管理员核对任务调用预算。",
    "model_unavailable": "如需自动核验，请在模型服务恢复后重新提问。",
    "model_empty_output": "自动核验未提取到可引用原文，请人工核对上方原文片段。",
}


def _should_excerpt(state: State) -> bool:
    """判断是否应退回发布授权原文摘录。"""
    if state.get("hard_block") or not state.get("evidence"):
        return False
    if state.get("external_blocked") or state.get("verification_issue"):
        return True
    return state.get("retrieval_decision") not in (None, "generate_answer")


def _answer_with_general_knowledge(question: str, state: State) -> tuple[str, dict, dict] | None:
    """在非企业专有事项且已授权外部模型时，受任务与预算护栏保护调用通用模型补充回答。"""
    settings = taozhi_config.get_settings()
    config = taozhi_config.load_config()
    if not settings.has_llm:
        return None
    ports = get_rag_ports()
    tasks = getattr(ports, "tasks", None)
    call_id = None
    if tasks is not None:
        try:
            with tasks.connection() as c:
                authorized_running_task(c, state, external=True)
                current = tasks.lock_running_job(c, state["job_id"], state["run_version"])
                if tasks.count_model_calls(c, state["job_id"]) >= config.max_model_calls:
                    return None
                call_id = tasks.insert_model_call(
                    c, current["tenant_id"], state["job_id"], "rag.general_knowledge"
                )
        except Exception as exc:
            telemetry.record_diagnostic("rag.general_knowledge", "skipped", exc)
            return None

    system, _ = RAG_PROMPTS.render("rag.general.fallback", {})
    prompt = f"当前系统时间：{current_shanghai_clock()}\n\n用户问题：{redact(question)}"
    started = time.monotonic()
    outcome = "ok"
    reply = ""
    with usage_scope() as usage:
        try:
            reply = ports.model.chat(
                [{"role": "user", "content": prompt}],
                tier="fast",
                system=system or "",
                max_tokens=1024,
            ).strip()
        except Exception as exc:
            outcome = "failed"
            telemetry.record_diagnostic("model.general_fallback", "skipped", exc)
    elapsed = int((time.monotonic() - started) * 1000)
    usage_totals = usage.to_dict()
    if tasks is not None and call_id:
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
    record = {
        "role": "rag.general_knowledge",
        "elapsed_ms": elapsed,
        "outcome": outcome,
        **usage_totals,
    }
    return (reply if outcome == "ok" else ""), usage_totals, record


def _build_safe_fallback_answer(
    question: str, evidence: list[dict], safe_limit: list[int]
) -> tuple[str, dict]:
    """仅基于非冲突证据片段生成受控兜底答复并执行二次核验。"""
    safe_findings = [
        {
            "evidence_index": idx,
            "claim": evidence[idx]["quote"],
            "quote": evidence[idx]["quote"],
        }
        for idx in safe_limit
    ]
    fallback = "".join(cited_paragraphs(question, evidence, safe_findings))
    return fallback, verify_grounded_answer(question, fallback, evidence)


def _repair_grounded_answer(
    state: State,
    draft: str,
    issues: list[str],
    safe_only_indices: list[int] | None = None,
) -> tuple[str, dict, dict] | None:
    """对未通过护栏或含局部冲突的答复执行一次受控非流式纠错重写。"""
    settings = taozhi_config.get_settings()
    config = taozhi_config.load_config()
    if not settings.has_llm:
        return None
    tasks = get_rag_ports().tasks
    call_id = None
    try:
        with tasks.connection() as c:
            authorized_running_task(c, state, external=True)
            current = tasks.lock_running_job(c, state["job_id"], state["run_version"])
            if tasks.count_model_calls(c, state["job_id"]) >= config.max_model_calls:
                return None
            call_id = tasks.insert_model_call(
                c, current["tenant_id"], state["job_id"], "rag.repair"
            )
    except Exception as exc:
        telemetry.record_diagnostic("rag.repair", "skipped", exc)
        return None

    profile = token_profile(settings)
    evidence_text, _, _ = format_evidence_blocks(
        state["evidence"],
        quote_cap=int(config.quote_max_chars),
        evidence_budget_tokens=int(settings.context_evidence_budget_tokens),
        profile=profile,
    )
    payload: dict = {
        "用户问题": redact(state["question"]),
        "待修正草稿": draft,
        "核验未通过原因": issues,
        "授权编号证据": evidence_text,
    }
    if safe_only_indices is not None:
        payload["仅允许引用的非冲突编号"] = [idx + 1 for idx in safe_only_indices]
    system, _ = RAG_PROMPTS.render("rag.answer.repair", {})
    started = time.monotonic()
    outcome = "ok"
    repaired = ""
    with usage_scope() as repair_usage:
        try:
            repaired = (
                get_rag_ports()
                .model.chat(
                    [{"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
                    tier="fast",
                    system=system or "",
                    max_tokens=1536,
                )
                .strip()
            )
        except Exception as exc:
            outcome = "failed"
            telemetry.record_diagnostic("rag.repair", "fallback", exc)
    elapsed = int((time.monotonic() - started) * 1000)
    usage_totals = repair_usage.to_dict()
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
    record = {"role": "rag.repair", "elapsed_ms": elapsed, "outcome": outcome, **usage_totals}
    return (repaired if outcome == "ok" else ""), usage_totals, record


_REPAIR_CITE_RE = re.compile(r"\[(\d+)\]")


def _compact_cited_evidence(
    answer: str, evidence: list[dict], cited_indices: list[int], *, top_slots: int = 5
) -> tuple[str, list[dict], list[int], bool]:
    """当引用落入 ``top_slots`` 之外时前置引用并重排 ``[1]..[N]`` 编号，保证高价值引用不被截断。"""
    ordered_cited = [i for i in dict.fromkeys(cited_indices) if 0 <= i < len(evidence)]
    if not ordered_cited or max(ordered_cited) < top_slots:
        return answer, evidence, ordered_cited, False
    cited_set = set(ordered_cited)
    uncited = [i for i in range(len(evidence)) if i not in cited_set]
    new_order = ordered_cited + uncited
    if new_order == list(range(len(evidence))):
        return answer, evidence, ordered_cited, False
    index_map = {old_idx: new_idx for new_idx, old_idx in enumerate(new_order)}
    remapped = _REPAIR_CITE_RE.sub(
        lambda m: (
            f"[{index_map[int(m.group(1)) - 1] + 1}]"
            if (int(m.group(1)) - 1) in index_map
            else m.group(0)
        ),
        answer,
    )
    return remapped, [evidence[i] for i in new_order], list(range(len(ordered_cited))), True


def _withdraw_draft_if_streamed(state: State, can_stream: bool, was_streamed: bool) -> bool:
    """若先前已对外流式推送草稿，则下发空值事件清稿。"""
    if was_streamed and can_stream:
        publish_report_delta(get_rag_ports().services, state["job_id"], state["run_version"], None)
        return False
    return was_streamed


def verify_and_finalize(state: State) -> dict:
    """校验生成草稿的数字、引文与同范围冲突；必要时撤回修复或确定性降级定稿。"""
    principal, job = validate_task_execution(state, "核验事实并校验发布权限", 92)
    question = state["question"]
    evidence = list(state.get("evidence") or [])
    missing = list(state.get("missing") or [])
    draft_answer = str(state.get("draft_answer") or "").strip()
    was_streamed = bool(state.get("draft_streamed"))
    can_stream = not (
        bool(job["payload"].get("require_review"))
        or bool(state.get("hard_block"))
        or bool(state.get("external_blocked"))
    )

    extra_calls = 0
    extra_usage: list[dict] = []
    token_usage = state.get("token_usage")
    verification_issue = state.get("verification_issue")
    degraded = dict(state.get("degraded") or {})

    answer = ""
    abstained_answer = ""
    basis: AnswerBasis = "insufficient_evidence"
    used_indices: list[int] = []
    excerpt_indices: list[int] = []
    public_sources: list[PublicSource] = []
    guidance = ""
    hard_block = bool(state.get("hard_block"))
    conflict_blocked = False
    initial_conflicts: list[str] = []

    if draft_answer and not hard_block and not state.get("external_blocked"):
        report = verify_grounded_answer(question, draft_answer, evidence)
        active_answer = draft_answer

        if not report["ok"] or report["conflict_indices"]:
            was_streamed = _withdraw_draft_if_streamed(state, can_stream, was_streamed)
            degraded["guardrail_triggered"] = True
            if report["conflict_indices"]:
                initial_conflicts = list(report["conflicts"])
                missing.extend(initial_conflicts)
            if report["conflict_indices"] and not report["safe_indices"]:
                conflict_blocked = True
                hard_block = True
                active_answer = ""
            else:
                repair_issues = list(report["issues"]) + initial_conflicts
                safe_limit = report["safe_indices"] if report["conflict_indices"] else None
                repaired = _repair_grounded_answer(state, draft_answer, repair_issues, safe_limit)
                repaired_text = ""
                if repaired is not None:
                    repaired_text, u_totals, u_rec = repaired
                    extra_calls += 1
                    extra_usage.append(u_rec)
                    token_usage = merge_token_usage(token_usage, "rag.repair", u_totals)
                if repaired_text:
                    re_report = verify_grounded_answer(question, repaired_text, evidence)
                    if re_report["ok"] and not re_report["conflict_indices"]:
                        report = re_report
                        active_answer = repaired_text
                    elif safe_limit:
                        active_answer, report = _build_safe_fallback_answer(
                            question, evidence, safe_limit
                        )
                    else:
                        active_answer = ""
                elif safe_limit:
                    active_answer, report = _build_safe_fallback_answer(
                        question, evidence, safe_limit
                    )
                else:
                    active_answer = ""
                if report["conflicts"]:
                    missing.extend(report["conflicts"])

        if active_answer and report["ok"] and report["used_indices"]:
            basis = "internal_evidence"
            answer = active_answer
            used_indices = list(report["used_indices"])
            missing.extend(report["missing"])
            answer, evidence, used_indices, reordered = _compact_cited_evidence(
                answer, evidence, used_indices
            )
            if reordered and can_stream:
                was_streamed = _withdraw_draft_if_streamed(state, can_stream, was_streamed)
            if not was_streamed and can_stream:
                publish_answer_delta(
                    get_rag_ports().services,
                    state["job_id"],
                    state["run_version"],
                    answer,
                    state.get("sources") or [],
                )
                was_streamed = True
            if missing:
                guidance = resolve_evidence_gap(question, allow_public_reference=False)["guidance"]
        elif active_answer and report["abstained"]:
            abstained_answer = active_answer
            was_streamed = _withdraw_draft_if_streamed(state, can_stream, was_streamed)
        elif draft_answer and not active_answer and not hard_block:
            was_streamed = _withdraw_draft_if_streamed(state, can_stream, was_streamed)
            verification_issue = verification_issue or "model_empty_output"

    if basis != "internal_evidence" and not hard_block and not abstained_answer:
        excerpt_state = {
            **state,
            "verification_issue": verification_issue,
            "hard_block": hard_block,
        }
        if _should_excerpt(excerpt_state):
            excerpt_indices = [
                i
                for i, doc in enumerate(evidence)
                if document_addresses_question(question, doc["quote"], doc["title"])
            ][:5]
        if excerpt_indices:
            basis = "source_excerpt"
            lead = (
                "当前资料未获外部 AI 处理许可。"
                if state.get("external_blocked")
                else "已找到与问题相关的资料，自动核验未完成。"
            )
            answer = (
                lead
                + "以下为授权原文片段，请人工核验。\n\n"
                + "\n\n".join(f"{evidence[i]['quote']} [{i + 1}]" for i in excerpt_indices)
            )
            answer, evidence, excerpt_indices, _ = _compact_cited_evidence(
                answer, evidence, excerpt_indices
            )
            guidance = "请打开对应版本的原文，核对适用商品、条件和生效时间。"
            if verification_issue and verification_issue in _VERIFICATION_ACTIONS:
                guidance += _VERIFICATION_ACTIONS[verification_issue]

    if basis == "insufficient_evidence":
        allow_public = bool(
            job["payload"].get("allow_public_reference", False)
            and not state.get("prior_question_id")
            and not state.get("has_recalled_context")
            and not refers_to_previous_question(question)
            and not recalls_previous_evidence(question, str(state.get("conversation_id") or ""))
            and state.get("retrieval_decision") != "no_finance_evidence"
            and not conflict_blocked
        )
        gap = resolve_evidence_gap(question, allow_public_reference=allow_public)
        basis, answer, guidance, public_sources = (
            gap["answer_basis"],
            gap["answer"],
            gap["guidance"],
            gap["public_sources"],
        )
        if basis == "insufficient_evidence" and abstained_answer and not hard_block:
            answer = abstained_answer
        if basis == "public_reference":
            missing = []
        elif (
            job["payload"].get("allow_general_knowledge", False)
            and is_external_llm_allowed(job, superuser=bool(getattr(principal, "superuser", False)))
            and not state.get("prior_question_id")
            and not state.get("has_recalled_context")
            and not refers_to_previous_question(question)
            and not recalls_previous_evidence(question, str(state.get("conversation_id") or ""))
            and allows_general_knowledge_fallback(question)
        ):
            general = _answer_with_general_knowledge(question, state)
            if general is not None:
                reply, u_totals, u_rec = general
                extra_calls += 1
                extra_usage.append(u_rec)
                token_usage = merge_token_usage(token_usage, "general_knowledge", u_totals)
                if reply:
                    answer = reply
                    basis = "general_knowledge"
                    guidance = "以下内容由大模型通用能力生成，与企业内部知识库及官方参考无关，不作为本店政策或商品承诺依据。"
                    missing = []

    missing = list(dict.fromkeys(missing))
    substantive = basis != "insufficient_evidence"
    levels = [int(job.get("input_level", 1)), *(int(item.get("level", 1)) for item in evidence)]
    effective_hard_block = bool(
        hard_block and basis not in ("public_reference", "general_knowledge")
    )
    out: dict = {
        "answer": answer,
        "evidence": evidence,
        "input_level": max(levels),
        "answer_basis": basis,
        "guidance": guidance,
        "public_sources": public_sources,
        "missing": missing,
        "used_indices": used_indices,
        "excerpt_indices": excerpt_indices,
        "hard_block": effective_hard_block,
        "review": bool(
            job["payload"].get("require_review") and (substantive or not effective_hard_block)
        ),
        "model_calls": int(state.get("model_calls") or 0) + extra_calls,
        "usage": [*(state.get("usage") or []), *extra_usage],
        "token_usage": token_usage,
        "degraded": degraded,
        "phase": RagPhase.ANSWER_FINALIZED.value,
    }
    if verification_issue:
        out["verification_issue"] = verification_issue
    return out
