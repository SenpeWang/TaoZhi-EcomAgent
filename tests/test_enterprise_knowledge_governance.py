"""企业级 PDF 版面表格解析、上下文切片、时效前置过滤与反馈/缺口闭环回归测试。"""

from __future__ import annotations

from contextlib import nullcontext
from datetime import date, datetime, timezone
from types import SimpleNamespace

import fitz
import pytest

from taozhi.application.services import knowledge_ops_service, task_service
from taozhi.domain.entities import Principal
from taozhi.domain.errors import Denied
from taozhi.domain.question_context import extract_metadata_filters
from taozhi.domain.ranking import split_document_chunks
from taozhi.infrastructure.knowledge.ingest import extract_pdf_pages_bytes
from taozhi.infrastructure.knowledge.retriever import (
    _filter_documents_by_metadata,
    _split_section_prefix,
)


def _principal(
    *, user_id: str = "u_staff", leader: bool = False, superuser: bool = False
) -> Principal:
    """构造测试主体，显式声明是否负责人或老板权限。"""
    return Principal(
        id=user_id,
        tenant_id="tenant_test",
        username=user_id,
        display_name=user_id,
        role_level=3 if superuser else (2 if leader else 1),
        version=1,
        must_change=False,
        memberships=[
            {
                "node_id": "org_root",
                "role": "boss" if superuser else ("leader" if leader else "employee"),
            }
        ],
        nodes={"org_root": {"id": "org_root", "name": "公司", "kind": "company"}},
    )


def _draw_table(
    page,
    top_y: float,
    rows: list[list[str]],
    col_widths: list[float],
    row_height: float = 28.0,
    x_start: float = 72.0,
    fontname: str = "helv",
) -> None:
    """在 PyMuPDF 页面绘制带网格线的真实表格并填入单元格文本。"""
    total_w = sum(col_widths)
    total_h = row_height * len(rows)
    page.draw_rect(fitz.Rect(x_start, top_y, x_start + total_w, top_y + total_h))
    x_cursor = x_start
    for width in col_widths[:-1]:
        x_cursor += width
        page.draw_line((x_cursor, top_y), (x_cursor, top_y + total_h))
    for r_idx in range(1, len(rows)):
        y_line = top_y + r_idx * row_height
        page.draw_line((x_start, y_line), (x_start + total_w, y_line))
    for r_idx, row in enumerate(rows):
        x_cursor = x_start
        for c_idx, cell in enumerate(row):
            page.insert_text(
                (x_cursor + 6.0, top_y + r_idx * row_height + 18.0), cell, fontname=fontname
            )
            x_cursor += col_widths[c_idx]


def test_pdf_layout_table_extraction_and_cross_page_continuation():
    """PDF 版面提取保留正文阅读顺序，自动为跨页续表补齐首行表头并去重表内文字。"""
    doc = fitz.open()
    p1 = doc.new_page()
    p1.insert_text((72, 60), "Specification Section One")
    _draw_table(
        p1, 90.0, [["Model", "Width", "LeadTime"], ["MC-500", "500mm", "3d"]], [110.0, 110.0, 110.0]
    )

    p2 = doc.new_page()
    _draw_table(
        p2, 60.0, [["MC-600", "600mm", "5d"], ["MC-700", "700mm", "7d"]], [110.0, 110.0, 110.0]
    )
    p2.insert_text((72, 180), "Summary Page Two")

    pages = extract_pdf_pages_bytes(doc.tobytes(), enforce_limits=False)
    assert len(pages) == 2
    assert pages[0][0] == 1 and pages[1][0] == 2

    page1_text = pages[0][1]
    assert "Specification Section One" in page1_text
    assert "| Model | Width | LeadTime |" in page1_text
    assert "| MC-500 | 500mm | 3d |" in page1_text
    assert page1_text.count("MC-500") == 1

    page2_text = pages[1][1]
    assert "| Model | Width | LeadTime |" in page2_text
    assert "| MC-600 | 600mm | 5d |" in page2_text
    assert "| MC-700 | 700mm | 7d |" in page2_text
    assert "Summary Page Two" in page2_text


def test_contextual_chunking_injects_metadata_and_keeps_section_prefix():
    """文档上下文头与章节面包屑合成单行方括号前缀，兼顾检索召回与同章节父段边界。"""
    chunks = split_document_chunks(
        [(1, "## 退货时效\n\n线上直营订单支持七天无理由退货。")],
        "doc_ctx",
        1,
        max_tokens=200,
        overlap_tokens=32,
        context_header="《售后政策》 渠道:线上直营",
    )
    assert len(chunks) == 1
    section, body = _split_section_prefix(chunks[0]["text"])
    assert section == "《售后政策》 渠道:线上直营 | 退货时效"
    assert "七天无理由退货" in body

    plain = split_document_chunks(
        [(1, "纯正文段落测试。")], "doc_plain", 1, max_tokens=200, overlap_tokens=32
    )
    assert plain[0]["text"] == "纯正文段落测试。"


def test_metadata_prefilter_blocks_expired_and_relaxes_channel_safely():
    """默认阻断已废止或过期文档；渠道无精准命中时安全放宽渠道但仍不放行过期文档。"""
    assert extract_metadata_filters("线上直营渠道退货谁出运费？") == {
        "include_expired": False,
        "channel": "线上直营",
    }
    assert extract_metadata_filters("以前旧版政策规定几天退货？") == {
        "include_expired": True,
        "channel": "",
    }

    allowed = {
        "doc_active_online": {
            "id": "doc_active_online",
            "lifecycle_status": "active",
            "channel": "线上直营",
            "effective_from": date(2026, 1, 1),
            "expires_at": date(2026, 12, 31),
        },
        "doc_active_all": {"id": "doc_active_all", "lifecycle_status": "active", "channel": ""},
        "doc_superseded": {
            "id": "doc_superseded",
            "lifecycle_status": "superseded",
            "channel": "线上直营",
        },
        "doc_expired_date": {
            "id": "doc_expired_date",
            "lifecycle_status": "active",
            "channel": "",
            "expires_at": date(2025, 12, 31),
        },
    }

    filtered, relaxed = _filter_documents_by_metadata(
        allowed,
        {"include_expired": False, "channel": "线上直营"},
        today=date(2026, 6, 1),
    )
    assert not relaxed
    assert set(filtered) == {"doc_active_online", "doc_active_all"}

    channel_only_docs = {
        "doc_dist": {"id": "doc_dist", "lifecycle_status": "active", "channel": "经销分销"},
        "doc_superseded": {
            "id": "doc_superseded",
            "lifecycle_status": "superseded",
            "channel": "拼多多",
        },
    }
    relaxed_docs, was_relaxed = _filter_documents_by_metadata(
        channel_only_docs,
        {"include_expired": False, "channel": "拼多多"},
        today=date(2026, 6, 1),
    )
    assert was_relaxed is True
    assert set(relaxed_docs) == {"doc_dist"}

    history_docs, history_relaxed = _filter_documents_by_metadata(
        allowed,
        {"include_expired": True, "channel": ""},
        today=date(2026, 6, 1),
    )
    assert history_relaxed is False
    assert set(history_docs) == set(allowed)


def test_task_thread_feedback_and_gap_ops_flow():
    """验证多轮会话线程权限装配、问答反馈校验与知识缺口聚类治理闭环。"""
    now = datetime(2026, 6, 1, 10, 0, tzinfo=timezone.utc)
    staff = _principal(user_id="u_staff", leader=False, superuser=False)
    leader = _principal(user_id="u_leader", leader=True, superuser=False)

    jobs = {
        "t1": {
            "id": "t1",
            "tenant_id": "tenant_test",
            "owner_id": "u_staff",
            "node_id": "org_root",
            "kind": "ask",
            "question": "MC-500 切幅是多少？",
            "input_level": 1,
            "conversation_id": "",
            "state": "completed",
            "stage": "已完成",
            "progress": 100,
            "created_at": now,
            "finished_at": now,
            "error": "",
            "sources": [],
            "result": {
                "answer_basis": "insufficient_evidence",
                "answer": "缺少依据",
                "guidance": "请补充规格书",
            },
            "unhelpful_count": 1,
            "helpful_count": 0,
            "reasons": ["缺少资料"],
        },
        "t2": {
            "id": "t2",
            "tenant_id": "tenant_test",
            "owner_id": "u_staff",
            "node_id": "org_root",
            "kind": "ask",
            "question": "mc-500 切幅是多少",
            "input_level": 1,
            "conversation_id": "t1",
            "state": "completed",
            "stage": "已完成",
            "progress": 100,
            "created_at": now,
            "finished_at": now,
            "error": "",
            "sources": [],
            "result": {
                "answer_basis": "insufficient_evidence",
                "answer": "仍缺少依据",
                "guidance": "联系技术部",
            },
            "unhelpful_count": 0,
            "helpful_count": 0,
            "reasons": [],
        },
    }
    feedback_rows: dict[tuple[str, str], dict] = {}
    resolutions: dict[str, dict] = {}
    audits: list[tuple] = []

    def upsert_fb(_conn, *, tenant_id, job_id, user_id, rating, reason="", comment=""):
        """内存替身：记录或更新问答满意度反馈。"""
        row = {
            "id": "fb_1",
            "job_id": job_id,
            "user_id": user_id,
            "rating": rating,
            "reason": reason,
            "comment": comment,
            "updated_at": now.isoformat(),
        }
        feedback_rows[(job_id, user_id)] = row
        return row

    store = SimpleNamespace(
        connection=nullcontext,
        job_repo=SimpleNamespace(
            get_job=lambda _c, _tid, jid: jobs.get(jid),
            list_conversation_ask_jobs=lambda _c, _tid, _owner, root: (
                [jobs["t1"], jobs["t2"]] if root == "t1" else []
            ),
            present_job=lambda _c, _p, row: {
                **row,
                "restricted": False,
                "can_review": False,
                "can_cancel": True,
                "events": [],
            },
        ),
        knowledge_ops_repo=SimpleNamespace(
            upsert_feedback=upsert_fb,
            get_feedback_map=lambda _c, _tid, uid, jids: {
                jid: feedback_rows[(jid, uid)] for jid in jids if (jid, uid) in feedback_rows
            },
            list_gap_source_jobs=lambda _c, _tid: [jobs["t1"], jobs["t2"]],
            list_gap_resolutions=lambda _c, _tid: resolutions,
            upsert_gap_resolution=lambda _c, *, tenant_id, fingerprint, status, linked_document_id, note, updated_by: (
                resolutions.setdefault(
                    fingerprint,
                    {
                        "question_fingerprint": fingerprint,
                        "status": status,
                        "linked_document_id": linked_document_id,
                        "note": note,
                        "updated_by": updated_by,
                        "updated_at": now,
                    },
                )
            ),
        ),
        document_repo=SimpleNamespace(
            find_document_any=lambda _c, _tid, did: (
                {"id": did, "state": "published"} if did == "doc_mc500" else None
            ),
        ),
        access=SimpleNamespace(
            can_read=lambda *_args, **_kwargs: True,
            sources_valid=lambda *_args, **_kwargs: True,
            batch_sources_validity=lambda _c, _p, rows: {r["id"]: True for r in rows},
            audit=lambda _c, *args, **kwargs: audits.append((args, kwargs)),
        ),
    )

    with pytest.raises(Denied) as exc_non_owner:
        task_service.submit_task_feedback(
            store, leader, "t1", rating="unhelpful", reason="缺少资料"
        )
    assert exc_non_owner.value.status == 403

    fb = task_service.submit_task_feedback(
        store, staff, "t1", rating="unhelpful", reason="缺少资料", comment="缺规格参数"
    )
    assert fb["rating"] == "unhelpful" and fb["reason"] == "缺少资料"

    thread = task_service.get_task_thread(store, staff, "t2")
    assert [item["id"] for item in thread] == ["t1", "t2"]
    assert thread[0]["feedback"]["rating"] == "unhelpful" and thread[1]["feedback"] is None

    with pytest.raises(Denied) as exc_emp:
        knowledge_ops_service.list_knowledge_gaps(store, staff)
    assert exc_emp.value.status == 403

    gaps = knowledge_ops_service.list_knowledge_gaps(store, leader)
    assert len(gaps) == 1
    assert gaps[0]["ask_count"] == 2 and gaps[0]["unhelpful_count"] == 1
    assert "缺少资料" in gaps[0]["reasons"]

    fp = gaps[0]["fingerprint"]
    with pytest.raises(Denied) as exc_missing_doc:
        knowledge_ops_service.update_knowledge_gap(
            store, leader, fp, status="resolved", linked_document_id="missing_doc"
        )
    assert exc_missing_doc.value.status == 404

    updated = knowledge_ops_service.update_knowledge_gap(
        store,
        leader,
        fp,
        status="resolved",
        linked_document_id="doc_mc500",
        note="已补录 MC-500 规格书",
    )
    assert updated["status"] == "resolved" and updated["linked_document_id"] == "doc_mc500"

    draft = knowledge_ops_service.build_gap_eval_draft(store, leader, fp)
    assert draft["source_fingerprint"] == fp and draft["linked_document_id"] == "doc_mc500"
    assert draft["expected_behavior"] == "answer_with_verified_citation"


def test_pdf_purification_strips_nested_fake_tables_margins_and_cjk_wraps():
    """PDF 净化过滤嵌套单字假表、单行图框、跨页页眉页脚，并修复中文断行。"""
    from pathlib import Path

    doc = fitz.open()
    for page_no in range(1, 5):
        page = doc.new_page(width=595, height=842)
        page.insert_text((46, 35), f"PRD-999 · 第{page_no}章 · 规范", fontname="china-s")
        page.insert_text(
            (46, 120), "本示例展示同一段正文在版面末尾位置发生强制折断的结", fontname="china-s"
        )
        page.insert_text((46, 134), "果，应当被自动无缝拼合。", fontname="china-s")
        if page_no == 1:
            _draw_table(
                page,
                200.0,
                [["组别", "指标", "数值"], ["A组", "良率", "98%"], ["B组", "不良", "2%"]],
                [120.0, 120.0, 120.0],
                fontname="china-s",
            )
            _draw_table(
                page,
                320.0,
                [["复", "核", "组", "别"]],
                [30.0, 30.0, 30.0, 30.0],
                row_height=22.0,
                fontname="china-s",
            )
            _draw_table(
                page,
                400.0,
                [["步骤一 接收。", "", "步骤二 复核。", "", "步骤三 归档。"]],
                [100.0, 20.0, 100.0, 20.0, 100.0],
                fontname="china-s",
            )
        page.insert_text((46, 818), f"DOC_999 / L1\n0{page_no}", fontname="china-s")

    pages = extract_pdf_pages_bytes(doc.tobytes(), enforce_limits=False)
    p1 = pages[0][1]
    assert "| 组别 | 指标 | 数值 |" in p1
    assert "| 复 | 核 | 组 | 别 |" not in p1
    assert "| 步骤一 接收" not in p1
    assert "步骤一 接收。" in p1
    assert "PRD-999" not in p1
    assert "DOC_999" not in p1
    assert "强制折断的结果，应当被自动无缝拼合。" in p1

    root = Path(__file__).resolve().parents[1]
    prd10 = root / "data/documents/PRD-010.pdf"
    sop006 = root / "data/documents/SOP-006.pdf"
    if prd10.is_file() and sop006.is_file():
        prd_pages = dict(extract_pdf_pages_bytes(prd10.read_bytes(), enforce_limits=False))
        p6 = prd_pages[6]
        assert "| 复核组别 | 统计主题 | 演练记录件数 |" in p6
        assert "| 复 | 核 | 组 | 别 |" not in p6
        assert "DOC_038" not in p6
        assert "新的合计。" in p6

        sop_pages = dict(extract_pdf_pages_bytes(sop006.read_bytes(), enforce_limits=False))
        p16 = sop_pages[16]
        assert "| 客服协调岗" not in p16
        assert "承运已受理损失赔偿" in p16
        assert "DOC_016" not in p16
