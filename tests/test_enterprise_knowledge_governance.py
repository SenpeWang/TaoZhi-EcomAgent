"""企业级 PDF 版面表格解析、上下文切片、时效前置过滤与反馈/缺口闭环回归测试。"""

from __future__ import annotations

import importlib.util
import sys
import threading
from contextlib import nullcontext
from datetime import date, datetime, timezone
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from taozhi.application.services import knowledge_ops_service, task_service
from taozhi.domain.entities import Principal
from taozhi.domain.errors import Denied
from taozhi.domain.question_context import extract_metadata_filters
from taozhi.domain.ranking import split_document_chunks
from taozhi.infrastructure.knowledge.ingest import (
    extract_pdf_pages_bytes,
    parser_available,
    render_mineru_content_list_pages,
)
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


def test_mineru_content_list_rendering_and_http_client(monkeypatch):
    """MinerU content_list 正确还原标题层级与合并单元格表格，并通过解析服务契约过滤异常 PDF。"""
    import httpx

    content_list = [
        {"type": "header", "text": "DOC_999 / L1", "page_idx": 0},
        {"type": "text", "text": "产品技术规范", "text_level": 1, "page_idx": 0},
        {"type": "text", "text": "电芯参数", "text_level": 2, "page_idx": 0},
        {
            "type": "text",
            "text": r"新批确认率约为 $9 0 . 9 \%$ ，功率关系为 $\frac{P}{U} = I$ 。",
            "page_idx": 0,
        },
        {
            "type": "table",
            "table_caption": ["表 1 规格对比"],
            "table_body": (
                "<table>"
                "<tr><th>系列</th><th>型号</th><th>功率</th></tr>"
                "<tr><td rowspan='2'>快充</td><td>MC-500</td><td>65W</td></tr>"
                "<tr><td>MC-600</td><td>100W</td></tr>"
                "<tr><td colspan='2'>合计测试机型</td><td>2款</td></tr>"
                "</table>"
            ),
            "table_footnote": ["注：室温 25℃ 测试"],
            "page_idx": 1,
        },
        {"type": "image", "image_caption": ["图 1 接口尺寸图"], "page_idx": 1},
        {"type": "footer", "text": "第 2 页", "page_idx": 1},
    ]
    pages = render_mineru_content_list_pages(content_list)
    assert pages[0][0] == 1 and pages[1][0] == 2
    assert "# 产品技术规范" in pages[0][1]
    assert "## 电芯参数" in pages[0][1]
    assert "90.9%" in pages[0][1]
    assert "$9 0 . 9" not in pages[0][1]
    assert r"$\frac{P}{U} = I$" in pages[0][1]
    assert "DOC_999" not in pages[0][1]
    assert "表 1 规格对比" in pages[1][1]
    assert "| 系列 | 型号 | 功率 |" in pages[1][1]
    assert "| 快充 | MC-500 | 65W |" in pages[1][1]
    assert "| 快充 | MC-600 | 100W |" in pages[1][1]
    assert "| 合计测试机型 |  | 2款 |" in pages[1][1]
    assert "注：室温 25℃ 测试" in pages[1][1]
    assert "图 1 接口尺寸图" in pages[1][1]
    assert "第 2 页" not in pages[1][1]

    chunks = split_document_chunks(pages, "doc_mineru", 1, max_tokens=384, overlap_tokens=64)
    assert any("MC-600" in c["text"] for c in chunks)

    monkeypatch.setattr(
        httpx,
        "get",
        lambda url, timeout=2.0: SimpleNamespace(status_code=200, json=lambda: {"status": "ok"}),
    )
    assert parser_available() is True

    captured: dict[str, object] = {}

    def fake_post(url, files=None, data=None, timeout=300.0):
        """记录上传参数并返回结构化 MinerU 响应。"""
        captured["url"] = url
        captured["data"] = data
        return SimpleNamespace(
            status_code=200,
            json=lambda: {"content_list": content_list},
            raise_for_status=lambda: None,
        )

    monkeypatch.setattr(httpx, "post", fake_post)
    parsed_pages = extract_pdf_pages_bytes(b"%PDF-1.4\n%%EOF")
    assert len(parsed_pages) == 2
    assert str(captured["url"]).endswith("/parse/pdf")
    assert captured["data"]["backend"] == "pipeline"
    assert captured["data"]["formula_enable"] == "true"

    monkeypatch.setattr(
        httpx,
        "post",
        lambda url, files=None, data=None, timeout=300.0: SimpleNamespace(
            status_code=400, json=lambda: {"detail": "PDF 页数超限"}
        ),
    )
    with pytest.raises(Denied) as err:
        extract_pdf_pages_bytes(b"%PDF-1.4\n%%EOF")
    assert err.value.code == "PARSE_LIMIT"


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


def test_parser_server_validation_and_idle_unload(monkeypatch):
    """MinerU 解析服务校验非法 PDF 并验证懒启动、空闲销毁与按需重启闭环。"""
    root = Path(__file__).resolve().parents[1]
    monkeypatch.setenv("PARSER_DEVICE", "cpu")
    spec = importlib.util.spec_from_file_location(
        "test_parser_server", root / "scripts/parser_server.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    with pytest.raises(ValueError):
        mod.validate_pdf_bytes(b"not-a-pdf")

    import queue

    calls: list[str] = []

    class _QueueConn:
        """内存双向队列通道：避免线程替身与主线程共享 OS Pipe 文件描述符导致提前关闭。"""

        def __init__(
            self, rx: queue.Queue, tx: queue.Queue, ignore_first_close: bool = False
        ) -> None:
            self._rx = rx
            self._tx = tx
            self._closed = False
            self._ignore_first_close = ignore_first_close

        def send(self, item) -> None:
            """向对端发送消息对象。"""
            if self._closed:
                raise EOFError("channel closed")
            self._tx.put(item)

        def poll(self, timeout: float = 0.0) -> bool:
            """等待接收队列出现可读消息或超时。"""
            if not self._rx.empty():
                return True
            deadline = mod.time.monotonic() + max(0.0, timeout)
            while self._rx.empty():
                if self._closed or mod.time.monotonic() >= deadline:
                    return not self._rx.empty()
                mod.time.sleep(0.005)
            return True

        def recv(self):
            """从接收队列取出下一条消息；若通道闭合则返回 EOFError。"""
            item = self._rx.get()
            if item is _QueueConn:
                raise EOFError("channel closed")
            return item

        def close(self) -> None:
            """标记本地通道已关闭并唤醒阻塞读端（首次忽略主线程启动后清理）。"""
            if self._ignore_first_close:
                self._ignore_first_close = False
                return
            self._closed = True
            self._tx.put(_QueueConn)

    def fake_pipe():
        """构造一对线程安全内存双向通道。"""
        a_to_b: queue.Queue = queue.Queue()
        b_to_a: queue.Queue = queue.Queue()
        return _QueueConn(b_to_a, a_to_b), _QueueConn(a_to_b, b_to_a, ignore_first_close=True)

    def fake_worker(conn, device, model_source):
        """模拟子进程管道协议，支持多次解析与空哨兵退出。"""
        calls.append(f"spawn:{device}:{model_source}")
        conn.send({"ready": True})
        while True:
            try:
                task = conn.recv()
            except EOFError:
                break
            if task is None:
                break
            conn.send({"ok": True, "content_list": [{"type": "text", "text": "ok", "page_idx": 0}]})
        conn.close()

    class _ThreadProcess:
        """线程替身：复现子进程存活/退出语义，避免离线测试跨进程导入测试模块。"""

        pid = 1001

        def __init__(self, target, args, daemon=True):
            self._alive = False
            self._thread = threading.Thread(target=self._run, args=(target, args), daemon=daemon)

        def _run(self, target, args):
            """在线程中执行目标函数并维护存活状态标记。"""
            self._alive = True
            try:
                target(*args)
            finally:
                self._alive = False

        def start(self):
            """启动替身工作线程。"""
            self._alive = True
            self._thread.start()

        def is_alive(self):
            """返回替身线程是否仍在运行。"""
            return self._alive or self._thread.is_alive()

        def join(self, timeout=None):
            """等待替身线程结束。"""
            self._thread.join(timeout=timeout)

        def terminate(self):
            """标记终止替身线程状态。"""
            self._alive = False

        def kill(self):
            """强制标记替身线程已结束。"""
            self._alive = False

    manager = mod.ParserWorkerManager(
        device="cuda:0",
        model_source="modelscope",
        idle_unload_seconds=10.0,
        worker_target=fake_worker,
    )
    monkeypatch.setattr(manager, "_ctx", SimpleNamespace(Pipe=fake_pipe, Process=_ThreadProcess))

    assert manager.is_active() is False
    blocks = manager.parse(
        b"%PDF-1.4\n%%EOF",
        backend="pipeline",
        lang="ch",
        formula_enable=True,
        table_enable=True,
        timeout_seconds=5.0,
    )
    assert blocks[0]["text"] == "ok"
    assert manager.is_active() is True
    assert manager.unload("idle") is False

    manager._last_used -= 20.0
    assert manager.unload("idle") is True
    assert manager.is_active() is False

    blocks_again = manager.parse(
        b"%PDF-1.4\n%%EOF",
        backend="pipeline",
        lang="ch",
        formula_enable=True,
        table_enable=True,
        timeout_seconds=5.0,
    )
    assert blocks_again[0]["text"] == "ok"
    assert len(calls) == 2
    assert manager.unload("manual") is True


def test_embedding_server_dynamic_vram_policy_and_idle_unload(monkeypatch):
    """嵌入/精排服务针对 GTX 1060(6GB, sm_61) 自动选用 FP16 权重、跳过无效 autocast 并按时卸载。"""
    root = Path(__file__).resolve().parents[1]
    fake_torch = ModuleType("torch")
    fake_torch.dtype = object
    fake_torch.float32 = "float32"
    fake_torch.float16 = "float16"
    fake_torch.bfloat16 = "bfloat16"
    fake_torch.inference_mode = lambda: lambda fn: fn
    fake_torch.cuda = SimpleNamespace(
        is_available=lambda: False,
        is_bf16_supported=lambda: False,
        synchronize=lambda *_args, **_kw: None,
        empty_cache=lambda: None,
    )
    fake_transformers = ModuleType("transformers")
    fake_transformers.AutoModel = object
    fake_transformers.AutoModelForSequenceClassification = object
    fake_transformers.AutoTokenizer = object

    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "transformers", fake_transformers)
    monkeypatch.setenv("EMBED_DEVICE", "cpu")

    spec = importlib.util.spec_from_file_location(
        "test_embedding_server", root / "scripts/embedding_server.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    assert mod._resolve_weight_dtype("auto", "cuda:0", 6144, False) == "float16"
    assert mod._resolve_weight_dtype("auto", "cuda:0", 24576, False) == "float32"
    assert mod._resolve_weight_dtype("auto", "cpu", None, False) == "float32"
    assert mod._resolve_weight_dtype("fp32", "cuda:0", 6144, False) == "float32"
    assert mod._should_autocast("cuda:0", False, 6) is False
    assert mod._should_autocast("cuda:0", False, 8) is True

    mod._rerank_model = object()
    mod._rerank_tokenizer = object()
    mod._rerank_dtype = "float16"
    mod.IDLE_UNLOAD_SECONDS = 10.0
    mod._last_rerank_used = mod.time.monotonic()
    assert mod.unload_reranker("idle") is False

    mod._last_rerank_used -= 20.0
    assert mod.unload_reranker("idle") is True
    assert mod._rerank_model is None
    assert mod._rerank_dtype is None


def test_task_queue_consume_forever_concurrent_backpressure(monkeypatch):
    """Kafka 消费者启用 worker_concurrency > 1 时并发执行多个任务并在停机前完整排空。"""
    from types import SimpleNamespace as _NS

    from taozhi.infrastructure import task_queue

    class _Msg:
        """模拟 Kafka 消费消息对象。"""

        def __init__(self, job_id: str) -> None:
            """保存消息携带的任务编号载荷。"""
            self.value = {"job_id": job_id}

    class _FakeConsumer:
        """模拟分批产出两条消息的 KafkaConsumer。"""

        def __init__(self, *args, **kwargs) -> None:
            """初始化消息迭代器与提交计数。"""
            self._items = iter([_Msg("job_1"), _Msg("job_2")])
            self.commits = 0

        def __iter__(self):
            """返回迭代器自身。"""
            return self

        def __next__(self):
            """产出下一条模拟消息。"""
            try:
                return next(self._items)
            except StopIteration:
                raise

        def commit(self) -> None:
            """记录消费位点提交次数。"""
            self.commits += 1

        def close(self) -> None:
            """关闭模拟消费者。"""
            return None

    stop = threading.Event()
    started = threading.Barrier(2, timeout=3.0)
    finished: list[str] = []
    lock = threading.Lock()

    def fake_run_job(job: dict) -> None:
        """同步两路并发任务并记录完成任务编号。"""
        started.wait()
        with lock:
            finished.append(job["id"])
            if len(finished) == 2:
                stop.set()

    monkeypatch.setattr("kafka.KafkaConsumer", _FakeConsumer)
    monkeypatch.setattr(
        task_queue,
        "load_config",
        lambda: _NS(kafka_topic="ecom.tasks", kafka_brokers="127.0.0.1:9092", worker_concurrency=2),
    )
    monkeypatch.setattr(
        task_queue.job_repo,
        "claim_job_by_id",
        lambda job_id, worker_id: {"id": job_id, "worker_id": worker_id},
    )

    task_queue.consume_forever(fake_run_job, lambda: None, worker_id="w_test", stop_event=stop)
    assert sorted(finished) == ["job_1", "job_2"]


def test_merge_neighbor_context_allows_same_page_cross_section_only_when_flagged():
    """同物理页不同小节在开启同页合并标记时拼合，跨页不同章节仍保持隔离。"""
    from taozhi.infrastructure.knowledge.retriever import _merge_neighbor_context

    curr = "[《无线指南》 | 现场演练 YL-001]\n# 现场演练 YL-001\n耗时 57 分钟。"
    nxt = "[《无线指南》 | 复算本批记录]\n# 复算本批记录\n确认率 90.9%。"
    blocked = _merge_neighbor_context(curr, "", nxt, max_chars=500)
    assert "90.9%" not in blocked
    merged = _merge_neighbor_context(curr, "", nxt, max_chars=500, allow_next_cross_section=True)
    assert "90.9%" in merged


def test_bf16_hardware_gate_and_same_page_ordinal_plus_two(monkeypatch):
    """Pascal(sm_61) 禁用软件模拟 bf16，且检索同页合并涵盖 ordinal + 2 续段并隔离跨页段落。"""
    from taozhi.infrastructure.knowledge import retriever

    root = Path(__file__).resolve().parents[1]
    fake_torch = ModuleType("torch")
    fake_torch.dtype = object
    fake_torch.float32 = "float32"
    fake_torch.float16 = "float16"
    fake_torch.bfloat16 = "bfloat16"
    fake_torch.inference_mode = lambda: lambda fn: fn
    fake_torch.cuda = SimpleNamespace(
        is_available=lambda: True,
        is_bf16_supported=lambda: True,
        get_device_capability=lambda _d: (6, 1),
        synchronize=lambda *_args, **_kw: None,
        empty_cache=lambda: None,
    )
    fake_transformers = ModuleType("transformers")
    fake_transformers.AutoModel = object
    fake_transformers.AutoModelForSequenceClassification = object
    fake_transformers.AutoTokenizer = object

    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "transformers", fake_transformers)
    monkeypatch.setenv("EMBED_DEVICE", "cpu")

    spec = importlib.util.spec_from_file_location(
        "test_embedding_bf16_gate", root / "scripts/embedding_server.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    monkeypatch.setattr(mod, "_cuda_cc_major", lambda _d: 6)
    assert mod._bf16_hardware_supported("cuda:0") is False
    monkeypatch.setattr(mod, "_cuda_cc_major", lambda _d: 8)
    assert mod._bf16_hardware_supported("cuda:0") is True

    class _FakeConn:
        """模拟数据库连接及上下文事务接口。"""

        def transaction(self):
            """返回空上下文管理器以替代真实数据库事务。"""
            return nullcontext()

    sample_rows = [
        {
            "document_id": "d1",
            "version": 1,
            "ordinal": 1,
            "page": 6,
            "text": "[doc | s2]\n中间观察判定段落。",
        },
        {
            "document_id": "d1",
            "version": 1,
            "ordinal": 2,
            "page": 6,
            "text": "[doc | s3]\n# 复算本批记录\n确认率 90.9%。",
        },
        {
            "document_id": "d2",
            "version": 1,
            "ordinal": 1,
            "page": 6,
            "text": "[doc | s2]\n同页第2段。",
        },
        {
            "document_id": "d2",
            "version": 1,
            "ordinal": 2,
            "page": 7,
            "text": "[doc | s3]\n跨页无关内容。",
        },
    ]
    monkeypatch.setattr(retriever, "fetch_all", lambda *_args, **_kw: sample_rows)
    nmap = retriever._neighbor_context_map(
        _FakeConn(),
        "t1",
        [
            {"id": "c1", "document_id": "d1", "version": 1, "ordinal": 0, "page": 6},
            {"id": "c2", "document_id": "d2", "version": 1, "ordinal": 0, "page": 6},
        ],
    )
    assert "90.9%" in nmap["c1"][1]
    assert "跨页无关内容" not in nmap["c2"][1]
