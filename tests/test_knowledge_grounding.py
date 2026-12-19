"""验证知识库领域核验规则（逐字引用/算式溯源/冲突判定）与 v4 护栏定稿绑定。"""

from unittest.mock import Mock

import pytest

from taozhi.application.rag import publication
from taozhi.domain.rag_verification import supported_finding_text, verify_grounded_answer


@pytest.mark.parametrize(
    ("question", "claim", "quote", "document"),
    [
        ("本店提供终身保修吗？", "本店提供终身保修。", "本款为黑色。", "本款为黑色。"),
        ("支持退款吗？", "支持退款。", "支持退款。", "商品拆封后不支持退款。"),
        ("支持退款吗？", "可申请退款。", "可申请退款。", "仅在出示购货凭证后，可申请退款。"),
        ("本店提供保修吗？", "提供保修。", "提供保修。", "提供保修。但仅限企业采购渠道。"),
        ("本店提供保修吗？", "提供保修。", "提供保修。", "提供保修。\n仅限凭发票申请的企业客户。"),
        ("有保修吗？", "提供保修。", "提供保修。", "适用范围：仅限凭证申请。\n提供保修。"),
        (
            "线下门店保修多久？",
            "仅线上订单保修一年。",
            "仅线上订单保修一年。",
            "仅线上订单保修一年。",
        ),
        (
            "直营渠道是否接受退货？",
            "第三方经销商接受退货。",
            "第三方经销商接受退货。",
            "第三方经销商接受退货。",
        ),
        (
            "本店保修几年？",
            "某某品牌承诺终身保修。",
            "某某品牌承诺终身保修。",
            "某某品牌承诺终身保修。",
        ),
        ("2026 年的保修期？", "2025 年保修一年。", "2025 年保修一年。", "2025 年保修一年。"),
        (
            "按 V3.2 制度保修多久？",
            "V3.1 规定保修一年。",
            "V3.1 规定保修一年。",
            "V3.1 规定保修一年。",
        ),
        ("这？", "提供保修。", "提供保修。", "提供保修。"),
        ("A1 的颜色？", "A1 使用双接口。", "A1 使用双接口。", "A1 使用双接口。"),
        ("A1 是否适配？", "B2 适配。", "B2 适配。", "B2 适配。"),
        ("A1 保修多久？", "保修一年。", "保修一年。", "A1 和 B2 售后处理说明。保修一年。"),
        (
            "iPhone 15 Pro Max 保修多久？",
            "iPhone 15 Pro 保修一年。",
            "iPhone 15 Pro 保修一年。",
            "iPhone 15 Pro 保修一年。",
        ),
        (
            "Galaxy S24 Ultra 保修多久？",
            "Galaxy S24 保修一年。",
            "Galaxy S24 保修一年。",
            "Galaxy S24 保修一年。",
        ),
        ("什么是 USB-C？", "USB-A 是接口。", "USB-A 是接口。", "USB-A 是接口。"),
        (
            "USB-C 是什么？",
            "请定期检查 USB-C 接口。",
            "请定期检查 USB-C 接口。",
            "请定期检查 USB-C 接口。",
        ),
        (
            "USB-C 是什么？",
            "USB-C 充电线是一种配件。",
            "USB-C 充电线是一种配件。",
            "USB-C 充电线是一种配件。",
        ),
        (
            "本店保修是否为 30 天？",
            "保修为 30 天。",
            "商品可申请维修。",
            "商品可申请维修。其他商品的保修为 30 天。",
        ),
        ("库存多少？", "毛利为百分之五。", "毛利为百分之五。", "毛利为百分之五。"),
        (
            "299 元退货应退多少？",
            "299 - 39 - 12 = 248",
            "退货需扣运费 12 元。",
            "退货需扣运费 12 元。",
        ),
        ("299 元退货应退多少？", "299 - 12 = 12", "退货需扣运费 12 元。", "退货需扣运费 12 元。"),
    ],
)
def test_unsubstantiated_finding_is_rejected(question, claim, quote, document):
    """验证引文不支持断言或与文档条件不符的发现被拒绝。"""
    assert supported_finding_text(question, claim, quote, document, "商品资料") is None


def test_calculation_names_its_source_and_input_instead_of_promising_a_refund():
    """验证计算类回答引用原政策并给出验算过程，而非承诺退款。"""
    quote = "退货需扣除运费 12 元及赠品折价 39 元。"
    formula = "299 - 39 - 12 = 248"
    answer = supported_finding_text(
        "客户下单 299 元，退货应退多少？", formula, quote, quote, "售后政策"
    )
    assert answer == quote + "\n按题设验算：" + formula
    assert supported_finding_text("客户提交退货申请", formula, quote, quote, "售后政策") is None


def test_whole_context_can_support_a_definition_or_conditional_policy():
    """验证完整上下文可支撑定义或带条件的政策结论。"""
    definition = "USB-C 是一种可以正反插的连接器。"
    assert (
        supported_finding_text("USB-C 是什么？", definition, definition, definition, "术语")
        == definition
    )
    policy = "提供保修。但仅限企业采购渠道。"
    assert supported_finding_text("本店提供保修吗？", policy, policy, policy, "售后") == policy
    dated = "2026 年直营门店提供一年保修。"
    assert supported_finding_text("2026 年线下门店如何保修？", dated, dated, dated, "售后") == dated


def test_verify_grounded_answer_flags_out_of_bounds_and_unanswered_subjects():
    """验证护栏拦截越界引用与无依据数字，并标注缺失的主题与机型。"""
    evidence = [{"title": "规格表", "quote": "MC-500 切幅为 120mm。"}]
    bad = verify_grounded_answer(
        "MC-500 切幅是多少？", "MC-500 切幅 120mm [1]，价格 888 元 [2]。", evidence
    )
    assert not bad["ok"]
    assert any("越界" in item for item in bad["issues"])
    assert any("数字" in item for item in bad["issues"])

    partial = verify_grounded_answer(
        "MC-500 和 MC-501 的切幅和保修期是多少？", "MC-500 切幅为 120mm [1]。", evidence
    )
    assert partial["ok"]
    assert partial["used_indices"] == [0]
    assert "缺少可核验的保修条件资料。" in partial["missing"]
    assert "缺少机型 MC-501 的对应依据。" in partial["missing"]


def _finalize_with_draft(monkeypatch, question, documents, draft_answer):
    """驱动 v4 定稿节点，捕获全部前端可见流式正文及清稿信号。"""
    evidence = [
        {
            "title": title,
            "quote": quote,
            "document_id": f"doc{i}",
            "chunk_id": f"chunk{i}",
            "level": 1,
            "version": 1,
            "page": 1,
        }
        for i, (title, quote) in enumerate(documents)
    ]
    state = {
        "question": question,
        "evidence": evidence,
        "draft_answer": draft_answer,
        "draft_streamed": True,
        "job_id": "job",
        "run_version": 1,
        "sources": [],
        "hard_block": False,
        "external_blocked": False,
        "model_calls": 1,
        "usage": [],
        "missing": [],
    }
    monkeypatch.setattr(
        publication, "validate_task_execution", lambda *_: (None, {"payload": {}, "input_level": 1})
    )
    monkeypatch.setattr(
        publication.taozhi_config, "get_settings", lambda: type("S", (), {"has_llm": False})()
    )
    events = []
    monkeypatch.setattr(
        publication,
        "publish_answer_delta",
        lambda store, job, version, text, sources: events.append(text),
    )
    monkeypatch.setattr(
        publication, "publish_report_delta", lambda store, job, version, text: events.append(text)
    )
    monkeypatch.setattr(
        publication, "get_rag_ports", lambda: type("P", (), {"services": None, "tasks": Mock()})()
    )
    state.update(publication.verify_and_finalize(state))
    return state, events


@pytest.mark.parametrize(
    ("question", "docs", "draft"),
    [
        (
            "A1 的保修期限是多久？",
            [("产品手册", "A1 保修期限为 12 个月。"), ("售后政策", "A1 质保期为 24 个月。")],
            "A1 保修 12 个月 [1]。",
        ),
        (
            "A1 的保修期限是多久？",
            [("产品手册", "A1 享受保修期为 12 个月。"), ("售后政策", "A1 质保期为 24 个月。")],
            "A1 保修 12 个月 [1]。",
        ),
        (
            "MC-500 切幅是多少？",
            [("规格表", "MC-500 切幅为 100mm。"), ("产品手册", "MC-500 切幅为 120 毫米。")],
            "切幅为 100mm [1] 或 120mm [2]。",
        ),
        (
            "本店能否无理由退货？",
            [("售后政策", "本店支持七天无理由退货。"), ("售后手册", "本店不支持7天无理由退货。")],
            "本店支持无理由退货 [1]。",
        ),
        (
            "A1 切幅是多少？",
            [("A1 规格表", "切幅为 100mm。"), ("A1 产品手册", "切幅为 120mm。")],
            "切幅 100mm [1]。",
        ),
    ],
)
def test_conflicting_internal_policy_is_withheld_before_streaming(
    monkeypatch, question, docs, draft
):
    """验证内部资料同范围冲突时撤回草稿、阻断发布，并要求人工核对。"""
    result, events = _finalize_with_draft(monkeypatch, question, docs, draft)
    assert events == [None]
    assert result["answer_basis"] == "insufficient_evidence"
    assert any("资料 [1]、[2]" in issue and "人工核对" in issue for issue in result["missing"])
    assert not result["used_indices"] and not result["excerpt_indices"]
    assert all(quote not in result["answer"] for _, quote in docs)


@pytest.mark.parametrize(
    ("question", "docs"),
    [
        ("A1 和 B2 的切幅？", [("规格表", "A1 切幅为 100mm。"), ("规格表", "B2 切幅为 120mm。")]),
        (
            "A1 的保修期？",
            [("线上保修政策", "A1 保修期为12个月。"), ("线下保修政策", "A1 保修期为24个月。")],
        ),
        (
            "A1 的保修期？",
            [
                ("保修政策", "A1 保修期为12个月。但仅限线下订单。"),
                ("保修政策", "A1 保修期为24个月。但仅限线上订单。"),
            ],
        ),
        (
            "A1 的保修期？",
            [
                ("售后政策", "拆封商品。A1 保修期为12个月。"),
                ("售后手册", "未拆封商品。A1 保修期为24个月。"),
            ],
        ),
        (
            "A1 的保修期？",
            [
                ("售后政策", "A1 保修期为12个月。直营渠道。"),
                ("售后手册", "A1 保修期为24个月。经销渠道。"),
            ],
        ),
        (
            "A1 的保修期？",
            [("售后政策", "A1 至少保修12个月。"), ("售后手册", "A1 至少保修24个月。")],
        ),
        (
            "本店支持无理由退货吗？",
            [
                ("售后政策", "未拆封时本店支持七天无理由退货。"),
                ("售后政策", "拆封后本店不支持七天无理由退货。"),
            ],
        ),
        ("A1 切幅是多少？", [("规格表", "A1 切幅为 12cm。"), ("规格表", "A1 切幅为 120 毫米。")]),
        (
            "A1 的保修期限是多久？",
            [("售后政策", "A1 保修期为1年。"), ("产品手册", "A1 质保期为12个月。")],
        ),
    ],
)
def test_different_scopes_and_equivalent_values_remain_publishable(monkeypatch, question, docs):
    """验证不同范围或等价数值的并存资料仍可正常发布。"""
    draft = f"{docs[0][1]} [1]\n\n{docs[1][1]} [2]"
    result, events = _finalize_with_draft(monkeypatch, question, docs, draft)
    assert events == []
    assert result["answer_basis"] == "internal_evidence"
    assert all(quote in result["answer"] for _, quote in docs)
    assert not result["missing"]


def test_conflict_does_not_hide_an_independently_supported_fact(monkeypatch):
    """验证部分条款冲突时保留安全事实并标注冲突项。"""
    docs = [
        ("售后政策", "A1 保修期12个月。"),
        ("产品手册", "A1 保修期24个月。"),
        ("规格表", "A1 切幅100mm。"),
    ]
    draft = "A1 保修 12 个月 [1]。A1 切幅100mm [3]。"
    result, events = _finalize_with_draft(monkeypatch, "A1 的保修期和切幅？", docs, draft)
    assert events[0] is None
    assert result["answer"] == "A1 切幅100mm。 [3]"
    assert result["used_indices"] == [2]
    assert any("保修期限记载不一致" in issue for issue in result["missing"])


def test_numbers_supported_accepts_list_markers_question_echo_and_time_arithmetic():
    """验证结构化列表序号、题设日期复述、HH:MM 时间加减及页码版本均可通过数字核验。"""
    from taozhi.domain.context_budget import TokenProfile
    from taozhi.domain.rag_strategies import RoundRobinEvidenceCompressor
    from taozhi.domain.rag_verification import numbers_supported

    doc = "末班交接在 16:30，打包与交接共需要 45 分钟。"
    question = "12月02日下单，16:00接到加急单如何处理？"
    claim = (
        "### 1. 处理时间线\n"
        "1. 12月02日及16:00加急单，按末班16:30提前45分钟即15:45前提交。\n"
        "2) 参照第4页V1条款执行（1）确认登记。"
    )
    assert numbers_supported(claim, f"《排班指引》（V1 · 第4页）\n{doc}", question=question)
    assert not numbers_supported("截止时间 14:20 罚款 999 元。", doc, question=question)

    verified = verify_grounded_answer(
        "第4页V1怎么规定？",
        "依据 [1] 《排班指引》（V1 · 第4页）规定。",
        [{"title": "排班指引", "version": 1, "page": 4, "quote": "需按排班执行。"}],
    )
    assert verified["ok"]

    evidence = [
        {"document_id": "D1", "title": "主手册", "version": 1, "page": 1, "quote": "主手册" * 40},
        {"document_id": "D1", "title": "主手册", "version": 1, "page": 2, "quote": "主手册" * 40},
        {"document_id": "D2", "title": "制度", "version": 1, "page": 3, "quote": "版本留痕要求。"},
    ]
    packed = RoundRobinEvidenceCompressor().pack(
        evidence,
        quote_cap=400,
        budget_tokens=200,
        profile=TokenProfile(cjk_weight=1.0, other_chars_per_token=3.5),
    )
    assert packed.count >= 2
    assert "[1] 《主手册》" in packed.text and "[3] 《制度》" in packed.text


def test_numbers_supported_handles_unicode_minus_approx_units_and_percentage_scaling():
    """验证 Unicode 减号、约等号百分比舍入及中文计数单位均可通过数字核验，错误算式仍被拦截。"""
    from taozhi.domain.rag_verification import numbers_supported

    doc = (
        "图01记录第一组25件，第二组27件，第三组28件，第四组21件。四组共101件。\n"
        "第四组由「承运排班」20条和「截单通知」17条构成，共37条，整册共123条。"
    )
    valid_claim = (
        "总量差：其余三组合计 25件 + 28件 + 21件 = 74件，74件 − 27件 = 47件；"
        "第二组占比 = 27 ÷ 101 × 100% ≈ 26.7%。"
        "另一口径 123条 − 37条 = 86条。"
    )
    assert numbers_supported(valid_claim, doc)
    assert numbers_supported("第三组占比：27 ÷ 101 × 100 = 26.7%。", doc)
    assert not numbers_supported("第二组占比 = 27 ÷ 101 × 100% = 35.0%。", doc)
    assert not numbers_supported("虚构总额 74 − 27 = 99。", doc)


def test_numbers_supported_handles_negative_bold_chained_latex_and_chinese_ops():
    """验证负数结果、加粗数字、连等换算、LaTeX 分式与中文运算符的校验与错误数字定位。"""
    from taozhi.application.rag.prompts import RAG_PROMPT_VERSION, RAG_PROMPTS
    from taozhi.domain.rag_verification import numbers_supported, verify_grounded_answer

    assert RAG_PROMPT_VERSION == "v7"
    rendered, _ = RAG_PROMPTS.render("rag.answer.grounded", {})
    assert rendered

    doc = "图01读数：第一组27件、第二组25件、第三组27件、第四组35件，四组共114件。"
    valid_claims = (
        "第二组与其余各组的总量差为 -64 件。计算式：25 - (27 + 27 + 35) = 25 - 89 = -64 件。",
        "其余各组合计：27 + 27 + 35 = **89** 件；总量差：89 - 25 = **64** 件。",
        "其余三组合计89件（27+27+35=89），与第二组25件相差64件（25-89=-64）。",
        "第一组占比为 23.7%。计算式：27 ÷ 114 = 0.2368 ≈ 23.7%。",
        "第一组占整册合成台账的比重为 **23.7%**。计算式：27 ÷ 114 × 100% ≈ **23.7%**。",
        "计算式：27除以114约为23.7%。",
        r"第一组占比：$\frac{27}{114} \times 100\% \approx 23.7\%$。",
    )
    for claim in valid_claims:
        assert numbers_supported(claim, doc), f"误杀合法算式: {claim}"

    doc_comma = "前一批23条，新收到21条，其中4条尚未具备确认条件，两批共44条。"
    assert numbers_supported(
        "本次确认数量为21减4，即17条，新批的确认率是17除以21，约为81.0%。",
        doc_comma,
    )

    assert not numbers_supported("总量差：25 - 89 = -50 件。", doc)
    assert not numbers_supported("第一组占比：27 ÷ 114 = 0.2368 ≈ 30.0%。", doc)

    verified = verify_grounded_answer(
        "求第二组与其余各组的总量差。",
        "第二组总量差为 99 件 [1]。",
        [{"title": "台账说明", "version": 1, "page": 1, "quote": doc}],
    )
    assert not verified["ok"]
    assert any("99" in issue for issue in verified["issues"])


def test_compact_cited_evidence_moves_sparse_citations_to_front():
    """验证高编号稀疏引用前置重排后 [6][8] 变为 [1][2]，已在前 5 槽位的引用保持原序号。"""
    from taozhi.domain.rag_strategies import TopSlotCitationCompactor

    compactor = TopSlotCitationCompactor()
    evidence = [{"document_id": f"D{i}", "quote": f"q{i}"} for i in range(1, 9)]
    ans, reordered, used, changed = compactor.compact(
        "依据显示 [6][8]，其余参考 [6]。", evidence, [5, 7]
    )
    assert changed is True
    assert ans == "依据显示 [1][2]，其余参考 [1]。"
    assert used == [0, 1]
    assert [item["document_id"] for item in reordered[:3]] == ["D6", "D8", "D1"]

    ans2, reordered2, used2, changed2 = compactor.compact("结论见 [3]。", evidence, [2])
    assert changed2 is False
    assert ans2 == "结论见 [3]。"
    assert used2 == [2]
    assert [item["document_id"] for item in reordered2] == [f"D{i}" for i in range(1, 9)]
