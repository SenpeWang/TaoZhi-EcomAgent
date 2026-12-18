"""知识库问答领域核验规则：专家角色定义、逐字/省略号引文匹配与可溯源算式验证。"""

from __future__ import annotations

import ast
import math
import re
from collections import defaultdict
from collections.abc import Iterable, Iterator
from decimal import Decimal
from typing import Literal

from taozhi.domain.entity_extraction import extract_entities

RetrievalDecision = Literal[
    "retry_weak_evidence",
    "retry_low_confidence",
    "retry_missing_entity",
    "sufficient_evidence",
    "generate_answer",
    "no_authorized_evidence",
    "external_processing_blocked",
    "no_finance_evidence",
]

_NUM_RE = re.compile(
    r"(?:USD|RMB|CNY|EUR|GBP|HKD|JPY)\s*(\d+(?:\.\d+)?)|(?<![A-Za-z])(\d+(?:\.\d+)?)", re.I
)
_PLAIN_NUM_RE = re.compile(r"(?<![A-Za-z])\d+(?:\.\d+)?")
_STRUCTURAL_LINE_ORDINAL_RE = re.compile(
    r"^\s*(?:#{1,6}\s*)?(?:\*{1,2})?\d+[.、)）](?:\*{1,2})?(?:\s+|$)",
    re.MULTILINE,
)
_STRUCTURAL_PAREN_ORDINAL_RE = re.compile(
    r"(?:^|(?<=[\s。；：:，,、\u4e00-\u9fff]))(?:（\d{1,2}）|\(\d{1,2}\))(?![*+\-/×÷=＝])"
)
_TIME_HM_RE = re.compile(r"(?<!\d)(\d{1,2}):(\d{2})(?!\d)")
_THOUSANDS_RE = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")
_DATE_TAIL_RE = re.compile(r"\b\d{4}-\d{1,2}-\d{1,2}\s*$")
_RATIO_RE = re.compile(r"(\d+(?:\.\d+)?)\s*[:：]\s*(\d+(?:\.\d+)?)")
_VOLT_AMP_RE = re.compile(r"(\d+(?:\.\d+)?)\s*[Vv]\s*(\d+(?:\.\d+)?)\s*[Aa]")
_ARITH_UNIT_RE = re.compile(
    r"(?:个工作日|工作日|小时|分钟|元|块|天|台|件|条|个|组|人|次|笔|项|份|页|W|w|g)"
)
_PCT_TOKEN_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_ZHE_TOKEN_RE = re.compile(r"(\d+(?:\.\d+)?)\s*[折成]")
_CN_DAYS = (
    ("三十天", "30天"),
    ("十五天", "15天"),
    ("十天", "10天"),
    ("七天", "7天"),
    ("五天", "5天"),
    ("三天", "3天"),
)
_FINANCE_TERMS = re.compile("财务|经营|成本|毛利|利润|收入|结算|分摊|账期|补贴|对账|底价")
_PHONE_MODEL = re.compile(
    r"(?:iphone|ipad|galaxy\s*[as]?|pixel|mate|pura|redmi|小米)\s*\d+(?:\s*(?:pro\s*max|pro\+?|plus|ultra|max|mini|se))?(?![a-z0-9])",
    re.I,
)
_FACT_SUBJECTS = {
    "退换与退款": r"退货|退款|换货|换新|退换|应退|无理由",
    "保修条件": r"保修|质保|保固",
    "价格": r"价格|售价|现价|报价|单价|多少钱",
    "库存": r"库存|现货|可售数量",
    "订单状态": r"订单状态|签收|物流状态",
    "发货与交期": r"发货|交期|交货|交付时间",
    "兼容性": r"兼容|适配|通用|适用机型|支持.{0,10}机型",
    "产品尺寸": r"切幅|幅宽|尺寸|长宽|厚度",
    "财务依据": r"成本|利润|毛利|分摊|账期|结算",
}
_QUESTION_FILLER = re.compile(
    r"请注明出处|请提供来源|请问|请告诉我|我们(?:公司|店铺)?|本(?:公司|店)|关于|多少|什么|怎么|是否|能否|可以|这个|这款|资料|依据|来源|出处"
)
_FORMULA = re.compile(r"([\d.()+*/×÷−－\s-]+)[＝=≈]\s*(?:约(?:为|等于)?\s*)?(\d+(?:\.\d+)?)\s*(%?)")
_CN_MATH_LEFT = r"[\d)%件条个组人次笔项份页天月年元块Ww]"
_CN_MATH_RIGHT = r"(?=\s*[(\（\d\-−－])"
_LATEX_FRAC_RE = re.compile(r"\\d?frac\s*\{([^{}]+)\}\s*\{([^{}]+)\}")
_CN_ARITH_OP_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(rf"({_CN_MATH_LEFT})\s*(?:除以|除){_CN_MATH_RIGHT}"), r"\1 / "),
    (re.compile(rf"({_CN_MATH_LEFT})\s*(?:乘以|乘){_CN_MATH_RIGHT}"), r"\1 * "),
    (re.compile(rf"({_CN_MATH_LEFT})\s*(?:减去|减){_CN_MATH_RIGHT}"), r"\1 - "),
    (re.compile(rf"({_CN_MATH_LEFT})\s*(?:加上|加){_CN_MATH_RIGHT}"), r"\1 + "),
)
_CN_EQ_AFTER_EXPR_RE = re.compile(
    rf"({_CN_MATH_LEFT}\s*[+\-*/×÷]\s*[^\n=＝≈。！？；;]*?{_CN_MATH_LEFT})\s*[，,]?\s*(?:约为|约等于|大约为|大约是)\s*(?=[+\-−－]?\s*\d)"
)
_CN_EXACT_EQ_AFTER_EXPR_RE = re.compile(
    rf"({_CN_MATH_LEFT}\s*[+\-*/×÷]\s*[^\n=＝≈。！？；;]*?{_CN_MATH_LEFT})\s*[，,]?\s*(?:等于|即)\s*(?=[+\-−－]?\s*\d)"
)
_CLAUSE_BOUNDARY = "。！？!?；;\n"
_CONDITION = re.compile(r"不|未|须|需|仅|限|但|若|除|如|条件|情况下|前提")
_SCOPE_NOTE = re.compile(
    r"^[（(【*\s]*(?:仅|只限|限于|限[定为]|例外|但|除外|除非|不含|不包括|适用范围|前提|附加条件)"
)
_CHANNELS = ((r"线上|网店|网上", r"线下|实体店|门店"), (r"直营|自营", r"第三方|经销商|代理商"))
_PERIOD = re.compile(
    r"(?<!\d)(?:19|20)\d{2}(?=\s*[年版])|(?<![a-z0-9])v\d+(?:\.\d+)*(?![a-z0-9.])", re.I
)
_OUR_POLICY = re.compile(r"本店|我店|我们店|我司|本公司|我们公司|我们是否|我们承诺")
_OTHER_POLICY = re.compile(
    r"友商|竞品|其他(?:店|公司|品牌)|另一家公司|对方(?:公司|品牌)|第三方|品牌方|[\u4e00-\u9fffA-Za-z]{2,}品牌|原厂|制造商|供应商"
)
_SOURCE_ONLY = re.compile(
    r"(?:请(?:注明|提供|说明)|请问)?(?:出处|来源|引用|依据)(?:是什么|在哪里|在哪)?[？！?。]*"
)
_NUMBER = r"(?P<number>\d{1,8}(?:\.\d{1,4})?)"
_DURATION = _NUMBER + r"(?P<unit>个月|月|年|天)"
_WARRANTY = r"(?:保修|质保|保固)(?:期限|期|时长)?"
_RETURN_POLICY = r"(?P<window>(?:\d{1,3}|[一二三四五六七八九十]{1,3})天)?无理由退货"
_RETURN_DECISION = r"(?P<decision>不支持|不接受|不允许|不提供|支持|接受|允许|提供)"
_COMPARABLE_RULES = (
    ("保修期限", re.compile(r"(?:提供|享受)?" + _WARRANTY + r"(?:为|是|[：:])?" + _DURATION)),
    ("保修期限", re.compile(r"(?:提供|享受)?" + _DURATION + r"的?" + _WARRANTY)),
    (
        "切幅",
        re.compile(
            r"(?:切幅|裁切幅宽)(?:为|是|[：:])?" + _NUMBER + r"(?P<unit>毫米|厘米|mm|cm)", re.I
        ),
    ),
    ("无理由退货", re.compile(_RETURN_DECISION + _RETURN_POLICY)),
    ("无理由退货", re.compile(_RETURN_POLICY + r"[：:]?" + _RETURN_DECISION)),
)
_UNITS = {
    "月": ("月", 1),
    "个月": ("月", 1),
    "年": ("月", 12),
    "天": ("天", 1),
    "cm": ("毫米", 10),
    "厘米": ("毫米", 10),
    "mm": ("毫米", 1),
    "毫米": ("毫米", 1),
}
_DOCUMENT_LABEL = re.compile(
    r"产品手册|商品手册|售后手册|产品规格|商品规格|规格[书表]|技术手册|售后政策|保修政策|退货政策|政策|说明书|产品说明|说明|手册|条款|资料"
)
_NON_EXCLUSIVE = re.compile(
    r"不少于|不超过|不低于|至少|至多|最多|最长|大约|约为|左右|以上|以下|任选|可选|分别|或者|[~～]|\d+(?:毫米|mm|月|天)?[至到～]\d+"
)
_QUALIFIER = re.compile(
    r"渠道|订单|批次|适用|拆封|会员|范围|系列|版本|凭证|发票|线上|线下|门店|经销|直营"
)


def _models(text: str) -> set[str]:
    """提取文本中出现的手机机型与产品型号标识。

    Args:
        text: 待解析文本。

    Returns:
        规范化后的型号集合。
    """
    family_models = _PHONE_MODEL.findall(text)
    product_codes = extract_entities(_PHONE_MODEL.sub(" ", text).upper())
    return {norm_text(item).upper() for item in [*product_codes, *family_models]}


def fact_subjects(text: str) -> set[str]:
    """识别有明确业务依据要求的子问，用于提示具体证据缺口。"""
    return {label for label, pattern in _FACT_SUBJECTS.items() if re.search(pattern, text)}


def _applicable_models(quote: str, document: str, title: str) -> set[str]:
    """判断引文适用的机型范围。

    Args:
        quote: 引文原句。
        document: 所在文档正文。
        title: 文档标题。

    Returns:
        引文明确的机型集合；未明确时取文档唯一机型，无法确定则为空集。
    """
    named = _models(quote)
    if named:
        return named
    scope = _models(title + "\n" + document)
    return scope if len(scope) == 1 else set()


def _matches_scope(question: str, quote: str, document: str, title: str) -> bool:
    """校验引文与问题在渠道、版本周期等适用范围上是否匹配。

    Args:
        question: 用户问题。
        quote: 引文原句。
        document: 所在文档正文。
        title: 文档标题。

    Returns:
        True 表示引文适用范围覆盖问题限定。
    """
    if (
        _OUR_POLICY.search(question)
        and _OTHER_POLICY.search(quote + title)
        and not _OUR_POLICY.search(quote + title)
    ):
        return False
    for dimension in _CHANNELS:
        wanted = {pattern for pattern in dimension if re.search(pattern, question)}
        if wanted:
            specified = {pattern for pattern in dimension if re.search(pattern, quote)}
            scope = specified or {pattern for pattern in dimension if re.search(pattern, title)}
            if not wanted <= scope and not re.search("全部渠道|所有渠道|全渠道|不限渠道", quote):
                return False
    requested = {part.upper() for part in _PERIOD.findall(question)}
    if not requested:
        return True
    periods = {part.upper() for part in (_PERIOD.findall(quote) or _PERIOD.findall(title))}
    if not periods:
        document_periods = set(_PERIOD.findall(document.upper()))
        if len(document_periods) == 1:
            periods = document_periods
    return requested <= periods


def _relevant_quote(question: str, quote: str, document: str, title: str) -> bool:
    """判断单句引文能否作为回答问题的依据。

    Args:
        question: 用户问题。
        quote: 引文原句。
        document: 所在文档正文。
        title: 文档标题。

    Returns:
        True 表示机型、适用范围与主题均匹配。
    """
    models = _models(question)
    if models and models.isdisjoint(_applicable_models(quote, document, title)):
        return False
    if not _matches_scope(question, quote, document, title):
        return False
    subjects = fact_subjects(question)
    if subjects:
        quote_subjects = fact_subjects(quote)
        if "价格" in subjects and re.search(
            r"(?:[¥￥]\s*\d+|\d+(?:\.\d+)?\s*(?:元|美元|USD))", quote, re.I
        ):
            quote_subjects = quote_subjects | {"价格"}
        return bool(subjects & quote_subjects)
    words = _QUESTION_FILLER.sub(" ", question.casefold())
    words = _PHONE_MODEL.sub(" ", words)
    for code in extract_entities(words.upper()):
        words = words.replace(code.casefold(), " ")
    context = (title + " " + quote).casefold()
    identifiers = re.findall(r"[a-z][a-z\d]*(?:[-+][a-z\d]+)*", words)
    if re.search(r"什么是|是什么意思|的定义|的含义", question) or (
        identifiers and "是什么" in question
    ):
        definition = r"(?:是(?:指|一[种项类个])|指的是|全称|简称|定义为)"
        if not re.search(definition, quote):
            return False
        definition_tail = (
            r"\s*(?:接口|协议|连接器)?\s*(?:[（(][^）)]{1,40}[）)])?\s*的?" + definition
        )
        if identifiers and not any(
            re.search(re.escape(term) + definition_tail, quote.casefold()) for term in identifiers
        ):
            return False
    if identifiers:
        return any(
            re.search(r"(?<![a-z\d-])" + re.escape(identifier) + r"(?![a-z\d-])", context)
            for identifier in identifiers
        )
    terms = {
        word[i : i + 2]
        for word in re.findall(r"[\u4e00-\u9fff]+", words)
        for i in range(len(word) - 1)
    }
    if not terms:
        return bool(
            _SOURCE_ONLY.fullmatch(question.strip())
            or (models and re.search(r"规格|参数|介绍|资料", question))
        )
    return sum(term in context for term in terms) >= (2 if len(terms) >= 5 else 1)


def document_addresses_question(question: str, document: str, title: str) -> bool:
    """人工核验的候选须至少有一处同时匹配主题和适用范围，避免跨行拼接机型和条款。"""
    return any(
        _relevant_quote(question, passage, document, title)
        for passage in re.split(r"[。！？；;\n]", document)
        if passage.strip()
    )


def missing_models(question: str, evidence: list[dict], findings: list[dict]) -> list[str]:
    """多机型比较只计入确有已核验结论的机型。"""
    requested = _models(question)
    if len(requested) < 2:
        return []
    for finding in findings:
        index = finding.get("evidence_index")
        if not isinstance(index, int) or not 0 <= index < len(evidence):
            continue
        source = evidence[index]
        requested.difference_update(
            _applicable_models(finding["claim"], source["quote"], source["title"])
        )
    return sorted(requested)


def _scope_text(text: str) -> str:
    """剥离机型与文档标签，得到只含适用范围限定的文本。

    Args:
        text: 标题或原句。

    Returns:
        规范化并去除机型后的范围文本。
    """
    text = norm_text(_PHONE_MODEL.sub("", text)).upper()
    for model in extract_entities(text):
        text = text.replace(model, "")
    return text.strip("《》【】[]（）()：:的，,、-— ")


def _comparable_facts(document: str, title: str, document_id: str):
    """提取明确对象和限定条件下的单值断言，保留标题及原句中的差异。"""
    title_scope = _scope_text(_DOCUMENT_LABEL.sub("", title))
    sentences = [norm_text(part) for part in re.split(r"[。！？；;\n]", document) if part.strip()]
    heading = ""
    for position, sentence in enumerate(sentences):
        matches = [
            (label, match)
            for label, pattern in _COMPARABLE_RULES
            if (match := pattern.search(sentence))
        ]
        if not matches:
            heading = sentence
            continue
        models = _models(sentence) or _models(heading) or _models(title) or _models(document)
        if len(models) > 1 or _NON_EXCLUSIVE.search(sentence):
            continue
        owner = next(iter(models), "") or (
            "企业政策"
            if _OUR_POLICY.search(title + heading + sentence)
            else title_scope or document_id
        )
        if not owner:
            continue
        following = sentences[position + 1] if position + 1 < len(sentences) else ""
        condition = (
            following if _SCOPE_NOTE.match(following) or _QUALIFIER.search(following) else ""
        )
        for label, match in matches:
            if sentence[match.end() :].startswith(("起", "或", "至", "到", "-", "/", "／")):
                continue
            if label != "无理由退货" and sentence[: match.start()].endswith(
                ("不", "无", "不再", "不能", "无法", "并非")
            ):
                continue
            scope = tuple(
                sorted(
                    filter(
                        None,
                        {
                            title_scope,
                            _scope_text(heading),
                            _scope_text(condition),
                            _scope_text(sentence[: match.start()] + sentence[match.end() :]),
                        },
                    )
                )
            )
            if label == "无理由退货":
                unit = match["window"] or ""
                for cn_day, arabic_day in _CN_DAYS:
                    unit = unit.replace(cn_day, arabic_day)
                value = not match["decision"].startswith("不")
            else:
                unit, multiplier = _UNITS[match["unit"].lower()]
                value = Decimal(match["number"]) * multiplier
            yield (owner, label, unit, scope), value, sentence


def conflicting_findings(
    evidence: Iterable[tuple[int, dict]], findings: list[dict]
) -> tuple[list[dict], list[str]]:
    """对照全部授权原文，移除存在同范围反例的结论，指出供人工复核的原资料编号。"""
    if not findings:
        return [], []
    sources = defaultdict(lambda: defaultdict(list))
    for index, item in evidence:
        for key, value, sentence in _comparable_facts(
            item["quote"], item["title"], item.get("document_id", "")
        ):
            sources[key][value].append((index, sentence))
    blocked = set()
    issues = []
    for (_, label, _, _), values in sources.items():
        if len(values) < 2:
            continue
        passages = {entry for entries in values.values() for entry in entries}
        affected = []
        for position, finding in enumerate(findings):
            claim = norm_text(finding["claim"]).strip("。！？；;")
            if any(
                i == finding["evidence_index"] and (sentence in claim or claim in sentence)
                for i, sentence in passages
            ):
                affected.append(position)
        if affected:
            blocked.update(affected)
            refs = "、".join(f"[{i + 1}]" for i in sorted({i for i, _ in passages}))
            issues.append(
                f"资料 {refs} 对同一适用范围的{label}记载不一致，请人工核对生效版本和适用条款。"
            )
    return [finding for i, finding in enumerate(findings) if i not in blocked], issues


def _whole_excerpt(excerpt: str, source: str) -> bool:
    """排除在句子中间截断的否定、限定条件和实体名称。"""
    boundaries = _CLAUSE_BOUNDARY if _CONDITION.search(source) else _CLAUSE_BOUNDARY + "，,"
    compact = re.sub(r"[^\S\n]+", "", source)
    needle = re.sub(r"[^\S\n]+", "", excerpt).strip().rstrip(_CLAUSE_BOUNDARY + "，,")
    if not needle:
        return False
    match = re.search(
        r"(?:^|(?<=[" + boundaries + r"]))" + re.escape(needle) + r"(?=$|[" + boundaries + "])",
        compact,
    )
    if not match:
        return False
    line_start = compact.rfind("\n", 0, match.start()) + 1
    line_end = compact.find("\n", match.end())
    end_pos = line_end if line_end >= 0 else len(compact)
    sent_start = line_start
    for sep in _CLAUSE_BOUNDARY:
        idx = compact.rfind(sep, line_start, match.start())
        if idx >= 0 and idx + 1 > sent_start:
            sent_start = idx + 1
    sent_end = end_pos
    for sep in _CLAUSE_BOUNDARY:
        idx = compact.find(sep, match.end(), end_pos)
        if idx >= 0 and idx < sent_end:
            sent_end = idx
    same_sentence_rest = compact[sent_start : match.start()] + compact[match.end() : sent_end]
    before_same_line = compact[line_start:sent_start].lstrip(_CLAUSE_BOUNDARY + " \t")
    after_same_line = compact[sent_end:end_pos].lstrip(_CLAUSE_BOUNDARY + " \t")
    previous_line = compact[:line_start].rstrip().split("\n")[-1]
    next_line = compact[line_end:].lstrip().split("\n", 1)[0] if line_end >= 0 else ""
    if _CONDITION.search(same_sentence_rest):
        return False
    if (
        _SCOPE_NOTE.match(previous_line)
        or _SCOPE_NOTE.match(next_line)
        or _SCOPE_NOTE.match(after_same_line)
    ):
        return False
    if before_same_line and (
        _SCOPE_NOTE.match(before_same_line) or before_same_line.endswith((":", "："))
    ):
        return False
    return True


def is_finance_evidence(item: dict) -> bool:
    """判断授权片段是否包含财务或经营依据。"""
    return bool(_FINANCE_TERMS.search(item["title"] + item["quote"]))


def norm_text(s: object) -> str:
    """引用比对前的空白归一化：忽略换行、空格与全角空格差异。"""
    return "".join(str(s).split())


def cited_paragraphs(
    question: str, evidence: list[dict], findings: Iterable[dict]
) -> Iterator[str]:
    """将已经核验并去重的结论渲染为带引文正文。"""
    include_title = bool(re.search(r"来源|出处|哪份|文档|条款|引用|依据", question))
    for position, finding in enumerate(findings):
        claim = finding["claim"]
        separator = "\n\n" if position else ""
        index = finding.get("evidence_index")
        if not isinstance(index, int) or not 0 <= index < len(evidence):
            continue
        title = str(evidence[index].get("title") or "").strip()
        citation = (
            f"（来源：《{title}》）[{index + 1}]"
            if include_title and title and title not in claim
            else f" [{index + 1}]"
        )
        yield separator + claim + citation


def quote_supported(quote: str, doc_quote: str) -> bool:
    """校验引用片段是否受原文支撑；支持跨行空白归一化与省略号有序锚点匹配。"""
    q_norm = norm_text(quote)
    d_norm = norm_text(doc_quote)
    if not q_norm or not d_norm:
        return False
    if q_norm in d_norm:
        return True
    if "..." not in q_norm and "…" not in q_norm:
        return False
    segs = [s for s in re.split(r"(?:\.{3,}|…+)", q_norm) if s]
    if not segs or not any(len(s) >= 4 for s in segs):
        return False
    cursor = 0
    for seg in segs:
        pos = d_norm.find(seg, cursor)
        if pos < 0:
            return False
        cursor = pos + len(seg)
    return True


def _eval_arith_ast(node: ast.AST, grounded_vals: set[float]) -> float | None:
    """安全求值四则运算 AST：仅当所有字面量操作数均在已核验集合中时返回结果。"""
    if isinstance(node, ast.Expression):
        return _eval_arith_ast(node.body, grounded_vals)
    if (
        isinstance(node, ast.Constant)
        and isinstance(node.value, (int, float))
        and not isinstance(node.value, bool)
    ):
        val = float(node.value)
        return val if any(abs(val - gv) < 1e-6 for gv in grounded_vals) else None
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        sub = _eval_arith_ast(node.operand, grounded_vals)
        if sub is None:
            return None
        return sub if isinstance(node.op, ast.UAdd) else -sub
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
        left = _eval_arith_ast(node.left, grounded_vals)
        right = _eval_arith_ast(node.right, grounded_vals)
        if left is None or right is None:
            return None
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        return None if abs(right) < 1e-9 else left / right
    return None


def _strip_structural_markers(text: str) -> str:
    """仅剔除 Markdown 编号标题与条目前缀序号，完整保留正文数值与算式。"""
    cleaned = _STRUCTURAL_LINE_ORDINAL_RE.sub("", text or "")
    return _STRUCTURAL_PAREN_ORDINAL_RE.sub("", cleaned)


def _extract_numbers(text: str) -> list[str]:
    """提取数字字面量（归一化千分位逗号，兼容 USD/RMB 等货币前缀）。"""
    normalized = _THOUSANDS_RE.sub("", text or "")
    return [g1 or g2 for g1, g2 in _NUM_RE.findall(normalized)]


def _normalize_claim_math(text: str) -> str:
    """归一化 Markdown 强调符、LaTeX 算式与数字相邻中文四则运算符。"""
    normalized = (text or "").replace("**", "").replace("__", "").replace("`", "").replace("$", "")
    for latex_cmd, repl in (
        ("\\times", "*"),
        ("\\div", "/"),
        ("\\approx", "≈"),
        ("\\%", "%"),
        ("\\left", ""),
        ("\\right", ""),
    ):
        normalized = normalized.replace(latex_cmd, repl)
    for _ in range(3):
        updated = _LATEX_FRAC_RE.sub(r"((\1)/(\2))", normalized)
        if updated == normalized:
            break
        normalized = updated
    for pattern, repl in _CN_ARITH_OP_PATTERNS:
        normalized = pattern.sub(repl, normalized)
    normalized = _CN_EQ_AFTER_EXPR_RE.sub(r"\1 ≈ ", normalized)
    return _CN_EXACT_EQ_AFTER_EXPR_RE.sub(r"\1 = ", normalized)


def _collect_ast_subvalues(node: ast.AST, grounded_vals: set[float]) -> set[float]:
    """收集算式 AST 中所有合法二元子表达式的中间结果，用于连等核验。"""
    collected: set[float] = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.BinOp):
            val = _eval_arith_ast(sub, grounded_vals)
            if val is not None and math.isfinite(val):
                collected.add(val)
    return collected


def _balance_tail_expr(expr: str) -> str:
    """裁掉前缀中未闭合左括号之前的描述性数字（如 ``合计89(27+27+35`` -> ``27+27+35``）。"""
    stack: list[int] = []
    for idx, ch in enumerate(expr):
        if ch == "(":
            stack.append(idx)
        elif ch == ")" and stack:
            stack.pop()
    if stack:
        return expr[stack[-1] + 1 :]
    return expr


def _strip_trailing_unmatched_rparen(expr: str) -> str:
    """裁掉右侧尾部多余的未闭合右括号，避免干扰连等右式解析。"""
    depth = 0
    end = len(expr)
    for idx, ch in enumerate(expr):
        if ch == "(":
            depth += 1
        elif ch == ")":
            if depth == 0:
                end = idx
                break
            depth -= 1
    return expr[:end]


def _prepare_arith_expr(raw_fragment: str) -> tuple[str, set[float], bool]:
    """将文本算式片段规整为可执行 AST 的纯表达式，并返回额外缩放因子与百分号标记。"""
    expr = (
        (raw_fragment or "")
        .replace("×", "*")
        .replace("÷", "/")
        .replace("−", "-")
        .replace("－", "-")
        .replace("（", "(")
        .replace("）", ")")
    )
    extra_factors: set[float] = set()
    used_pct_scale = False
    if _PCT_TOKEN_RE.search(expr):
        if re.search(r"100\s*%", expr):
            extra_factors.add(100.0)
            used_pct_scale = True
        expr = _PCT_TOKEN_RE.sub(r"(\1*0.01)", expr)
        extra_factors.add(0.01)
    if _ZHE_TOKEN_RE.search(expr):
        expr = _ZHE_TOKEN_RE.sub(r"(\1*0.1)", expr)
        extra_factors.add(0.1)
    expr = "".join(_ARITH_UNIT_RE.sub("", expr).split())
    return expr, extra_factors, used_pct_scale


def ungrounded_numbers(claim: str, allowed_doc_text: str, *, question: str = "") -> list[str]:
    """返回答复中未由引用原文或问题及可验证算式推导支撑的数字列表。"""
    clean_claim = _THOUSANDS_RE.sub("", claim or "")
    normalized_claim = _normalize_claim_math(clean_claim)
    clean_doc = _THOUSANDS_RE.sub("", allowed_doc_text or "")
    clean_question = _THOUSANDS_RE.sub("", question or "")
    claim_nums = _extract_numbers(_strip_structural_markers(normalized_claim))
    if not claim_nums:
        return []
    q_tokens = set(_extract_numbers(clean_question))
    src_tokens = set(_extract_numbers(clean_doc)) | q_tokens
    grounded_vals = {float(x) for x in src_tokens}
    base_int_offsets = {
        int(float(x)) for x in src_tokens if float(x).is_integer() and 0 < float(x) <= 720
    }
    times_mins: list[int] = []
    for h_s, m_s in _TIME_HM_RE.findall(f"{clean_doc}\n{clean_question}"):
        hour, minute = int(h_s), int(m_s)
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            times_mins.append(hour * 60 + minute)
    for idx_t, t1 in enumerate(times_mins):
        for t2 in times_mins[idx_t + 1 :]:
            diff = abs(t2 - t1)
            grounded_vals.update({float(diff), diff / 60.0})
        for offset in base_int_offsets:
            for candidate_min in (t1 + offset, t1 - offset):
                if 0 <= candidate_min < 24 * 60:
                    grounded_vals.update({float(candidate_min // 60), float(candidate_min % 60)})
    for v_s, a_s in _VOLT_AMP_RE.findall(clean_doc):
        v_val, a_val = float(v_s), float(a_s)
        grounded_vals.update({v_val, a_val, v_val * a_val})
    for a_s, b_s in _RATIO_RE.findall(clean_doc):
        a_val, b_val = float(a_s), float(b_s)
        total = a_val + b_val
        if total > 0:
            grounded_vals.update(
                {
                    total,
                    a_val / total,
                    b_val / total,
                    10.0 * a_val / total,
                    10.0 * b_val / total,
                    100.0 * a_val / total,
                    100.0 * b_val / total,
                }
            )
    pure_formula = _FORMULA.fullmatch(normalized_claim) is not None
    eq_tokens = re.split(r"([=＝≈])", normalized_claim)
    q_nums = {float(tok) for tok in _extract_numbers(clean_question)}
    for idx in range(0, len(eq_tokens) - 2, 2):
        lhs_raw = eq_tokens[idx]
        op_token = eq_tokens[idx + 1]
        rhs_raw = eq_tokens[idx + 2]
        if _DATE_TAIL_RE.search(lhs_raw):
            continue
        rhs_head = re.split(r"[,，。！？!?；;\n]", rhs_raw, maxsplit=1)[0]
        m_rhs = re.match(r"\s*(?:约(?:为|等于)?\s*)?([+\-−－]?)\s*(\d+(?:\.\d+)?)", rhs_head)
        if not m_rhs:
            continue
        expr, extra_factors, used_pct_scale = _prepare_arith_expr(lhs_raw)
        pct_in_rhs = rhs_head[m_rhs.end() :].lstrip().startswith("%")
        if pct_in_rhs and re.search(r"[*]\s*100\s*$", expr.strip()):
            extra_factors.add(100.0)
            used_pct_scale = True
        if not pure_formula:
            m_tail = re.search(r"([(\d][0-9+\-*/().]*)$", expr)
            if not m_tail:
                continue
            expr = _balance_tail_expr(m_tail.group(1))
        has_bin_op = bool(re.search(r"[+\-*/]", expr))
        scalar_chain_pct = (
            (not has_bin_op) and pct_in_rhs and bool(re.fullmatch(r"\d+(?:\.\d+)?", expr))
        )
        if not has_bin_op and not scalar_chain_pct:
            continue
        try:
            tree = ast.parse(expr, mode="eval")
        except (SyntaxError, ValueError, RecursionError):
            return [rhs_head.strip() or m_rhs.group(2)]
        operands = {float(tok) for tok in _PLAIN_NUM_RE.findall(expr)} - extra_factors
        allowed_pool = grounded_vals | q_nums | extra_factors
        if not operands.intersection(grounded_vals):
            return [m_rhs.group(2)]
        val = _eval_arith_ast(tree, allowed_pool)
        if val is None:
            return [m_rhs.group(2)]
        grounded_vals.update(_collect_ast_subvalues(tree, allowed_pool))
        rhs_plain_ops = re.sub(r"^\s*[+\-−－]", "", rhs_head.strip())
        if re.search(r"[+\-*/×÷−－]", rhs_plain_ops):
            rhs_expr_cand, rhs_extra, _ = _prepare_arith_expr(rhs_head)
            m_rhs_expr = re.match(r"^([+\-(]?\d[0-9+\-*/().]*)", rhs_expr_cand)
            if m_rhs_expr:
                rhs_expr = _strip_trailing_unmatched_rparen(m_rhs_expr.group(1))
                rhs_inner = rhs_expr.lstrip("+-")
                if re.search(r"[+\-*/]", rhs_inner):
                    try:
                        rhs_tree = ast.parse(rhs_expr, mode="eval")
                    except (SyntaxError, ValueError, RecursionError):
                        return [m_rhs.group(2)]
                    rhs_eval = _eval_arith_ast(rhs_tree, grounded_vals | q_nums | rhs_extra)
                    if rhs_eval is None or not math.isfinite(rhs_eval):
                        return [m_rhs.group(2)]
                    if pct_in_rhs and not re.search(r"[*]\s*100\s*$", expr):
                        val *= 100.0
                    is_approx = op_token == "≈" or "约" in rhs_head[: m_rhs.start(1)]
                    tol = 0.055 if ("/" in expr or "/" in rhs_expr or is_approx) else 1e-4
                    if abs(val - rhs_eval) >= tol:
                        return [m_rhs.group(2)]
                    grounded_vals.update(operands)
                    if used_pct_scale:
                        grounded_vals.add(100.0)
                    grounded_vals.update({val, abs(val), rhs_eval, abs(rhs_eval)})
                    continue
        rhs_sign = m_rhs.group(1)
        rhs_str = m_rhs.group(2)
        rhs_val = -float(rhs_str) if rhs_sign in {"-", "−", "－"} else float(rhs_str)
        if pct_in_rhs and not re.search(r"[*]\s*100\s*$", expr):
            val *= 100.0
        decimals = len(rhs_str.split(".")[1]) if "." in rhs_str else 0
        is_approx = op_token == "≈" or "约" in rhs_head[: m_rhs.start(1)]
        if "/" in expr or scalar_chain_pct:
            tolerance = (
                max(0.011, 0.55 * (10.0**-decimals)) if (decimals >= 1 or is_approx) else 0.011
            )
        elif is_approx:
            tolerance = 0.55 * (10.0**-decimals)
        else:
            tolerance = 1e-4
        if not math.isfinite(val) or not math.isfinite(rhs_val) or abs(val - rhs_val) >= tolerance:
            return [f"{rhs_sign}{rhs_str}" if rhs_sign else rhs_str]
        grounded_vals.update(operands)
        if used_pct_scale:
            grounded_vals.add(100.0)
        grounded_vals.update({rhs_val, abs(rhs_val)})
    bad: list[str] = []
    for tok in claim_nums:
        if tok in src_tokens:
            continue
        tv = float(tok)
        if not any(abs(tv - gv) < 1e-4 for gv in grounded_vals):
            if tok not in bad:
                bad.append(tok)
    return bad


def numbers_supported(claim: str, allowed_doc_text: str, *, question: str = "") -> bool:
    """数字与算式只在当前引用范围内核验，问题中的数字仅能用作复述与运算输入。"""
    return not ungrounded_numbers(claim, allowed_doc_text, question=question)


def supported_finding_text(
    question: str, claim: str, quote: str, document: str, title: str
) -> str | None:
    """返回可发布的原文事实或带依据的明确验算，拒绝无法确定语义的模型改写。"""
    if not quote_supported(quote, document):
        return None
    if (
        norm_text(claim).rstrip("。；;") in norm_text(quote)
        and _whole_excerpt(claim, document)
        and _relevant_quote(question, claim, document, title)
    ):
        return claim
    formula = claim.rstrip("。").strip()
    if len(formula) > 100 or not _FORMULA.fullmatch(formula) or not re.search(r"[+*/×÷-]", formula):
        return None
    if not _whole_excerpt(quote, document) or not _relevant_quote(question, quote, document, title):
        return None
    if not numbers_supported(formula, quote, question=question):
        return None
    return f"{quote}\n按题设验算：{formula}"


_CITATION_MARKER_RE = re.compile(r"\[(\d+)\]")
_ABSTAIN_RE = re.compile(
    r"资料不足|未提及|未记录|未记载|未包含|无法确认|无法核实|无法判断|无法确定|缺少可核验|没有足够"
)


def extract_citation_indices(text: str) -> list[int]:
    """按出现顺序提取文本内所有 1-based 引文标记对应的 0-based 证据下标（去重）。"""
    seen: list[int] = []
    for raw in _CITATION_MARKER_RE.findall(text or ""):
        idx = int(raw) - 1
        if idx not in seen:
            seen.append(idx)
    return seen


def verify_grounded_answer(question: str, answer: str, evidence: list[dict]) -> dict:
    """对受控流式生成的知识答复执行确定性四重防幻觉与冲突护栏核验。

    Args:
        question: 用户问题。
        answer: 模型生成的答复文本。
        evidence: 授权证据片段列表。

    Returns:
        含 ok、used_indices、safe_indices、issues、conflicts、missing、abstained 与 conflict_indices 的核验结果。
    """
    cleaned = (answer or "").strip()
    if not cleaned:
        return {
            "ok": False,
            "used_indices": [],
            "safe_indices": [],
            "conflict_indices": [],
            "issues": ["模型返回空答复"],
            "conflicts": [],
            "missing": [],
            "abstained": False,
        }

    raw_indices = extract_citation_indices(cleaned)
    out_of_bounds = [idx + 1 for idx in raw_indices if idx < 0 or idx >= len(evidence)]
    used_indices = [idx for idx in raw_indices if 0 <= idx < len(evidence)]
    abstained = not used_indices and bool(_ABSTAIN_RE.search(cleaned))
    issues: list[str] = []
    if out_of_bounds:
        issues.append(f"引用标号越界：{out_of_bounds}")
    if not used_indices and not abstained:
        issues.append("答复未标注有效来源引用编号")

    def _evidence_text(item: dict) -> str:
        """拼接包含文档标题、版本号、页码与正文的允许核验文本。"""
        version = item.get("version") or 1
        page = item.get("page")
        page_part = f" · 第{page}页" if page else ""
        return f"《{item.get('title', '')}》（V{version}{page_part}）\n{item.get('quote', '')}"

    if used_indices:
        allowed_text = "\n".join(_evidence_text(evidence[idx]) for idx in used_indices)
    else:
        allowed_text = "\n".join(_evidence_text(item) for item in evidence)
    prose_for_numbers = _CITATION_MARKER_RE.sub(" ", cleaned)
    bad_nums = ungrounded_numbers(prose_for_numbers, allowed_text, question=question)
    if bad_nums:
        issues.append(
            f"答复中存在未由已引用原文支撑的数字或算式（未核验值：{'、'.join(bad_nums[:8])}）"
        )

    synthetic = [
        {
            "evidence_index": idx,
            "claim": evidence[idx].get("quote", ""),
            "quote": evidence[idx].get("quote", ""),
        }
        for idx in used_indices
    ]
    kept, conflicts = conflicting_findings(enumerate(evidence), synthetic)
    safe_indices = [item["evidence_index"] for item in kept]
    conflict_indices = [idx for idx in used_indices if idx not in safe_indices]

    missing: list[str] = list(conflicts)
    kept_findings = [
        {"evidence_index": idx, "claim": evidence[idx].get("quote", "")} for idx in safe_indices
    ]
    if kept_findings:
        subjects = fact_subjects(question)
        if len(subjects) > 1:
            covered = fact_subjects(
                cleaned + "\n" + "\n".join(item["claim"] for item in kept_findings)
            )
            missing.extend(f"缺少可核验的{label}资料。" for label in sorted(subjects - covered))
        missing.extend(
            f"缺少机型 {model} 的对应依据。"
            for model in missing_models(question, evidence, kept_findings)
        )

    return {
        "ok": not issues,
        "used_indices": used_indices,
        "safe_indices": safe_indices,
        "conflict_indices": conflict_indices,
        "issues": issues,
        "conflicts": conflicts,
        "missing": list(dict.fromkeys(missing)),
        "abstained": abstained,
    }
