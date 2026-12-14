"""从登记的手稿排版知识库原件，在输出目录保存产物和待核验清单。"""

from __future__ import annotations

import argparse
import json
import random
import re
from datetime import date, timedelta
from hashlib import sha256
from html import escape
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "data" / "documents"
SOURCES = {
    "PIPL": (
        "全国人大常委会《个人信息保护法》",
        "https://wb.flk.npc.gov.cn/flfg/PDF/f67af9f12e1b4c83a998cf5a876ce0e4.pdf",
    ),
    "CONSUMER": (
        "国务院《消费者权益保护法实施条例》",
        "https://app.www.gov.cn/govdata/gov/202403/19/513111/article.html",
    ),
    "PRICE": (
        "市场监管总局《明码标价和禁止价格欺诈规定》",
        "https://www.samr.gov.cn/zw/zfxxgk/fdzdgknr/fgs/art/2023/art_9a1f82a007964950a1a0f6c056f2fedf.html",
    ),
    "RECALL": (
        "市场监管总局《消费品召回管理暂行规定》",
        "https://www.samr.gov.cn/zw/zfxxgk/fdzdgknr/fgs/art/2023/art_39e525ea64cf4b90b8d0c7acd790946d.html",
    ),
    "USB": ("USB-IF USB Power Delivery", "https://www.usb.org/usb-charger-pd"),
    "WPC": (
        "Wireless Power Consortium《Qi 规范版本沿革》",
        "https://www.wirelesspowerconsortium.com/knowledge-base/qi-specification/history-of-the-qi-specifications/",
    ),
    "APPLE": ("Apple 中国大陆 iPhone 16 技术规格", "https://www.apple.com.cn/iphone-16/specs/"),
    "APPLEPRO": ("Apple iPhone 16 Pro 技术规格", "https://support.apple.com/en-us/121031"),
    "EU": (
        "EUR-Lex Directive (EU) 2022/2380",
        "https://eur-lex.europa.eu/eli/dir/2022/2380/oj/eng",
    ),
}
PALETTE = {
    "GOV": ("#194d60", "#e9f4f6"),
    "SOP": ("#276149", "#e9f5ee"),
    "QUA": ("#93461e", "#f9eee5"),
    "PRD": ("#264c86", "#eaf1fa"),
    "TRN": ("#565381", "#f0eef9"),
    "STD": ("#753d54", "#f9edf2"),
}
WIDTH, HEIGHT = 595, 842
BODY_MIN_CHARS = 520
BODY_MAX_CHARS = 1050
BODY_BOX = (46, 59, 549, 790)


def read_manuscripts(path: Path) -> dict:
    """载入手稿中的读者说明、来源和逐节操作场景。"""
    books = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        fields = line.split("|")
        if line.startswith("@"):
            code, audience, sources = fields
            code = code[1:]
            if code in books:
                raise ValueError(f"重复手稿 {code}")
            book = {
                "audience": audience,
                "sources": sources.split(",") if sources else [],
                "sections": [],
            }
            books[code] = book
        else:
            heading, condition, rule, situation, outcome = fields
            book["sections"].append((heading, condition, rule, situation, outcome))
    return books


def color(value: str) -> tuple:
    """把设计色值转换为 PDF 所用的 RGB 通道。"""
    return tuple(int(value[i : i + 2], 16) / 255 for i in (1, 3, 5))


def text_block(label: str, content: str) -> str:
    """排版一个具名的正文区块。"""
    return f"<h3>{escape(label)}</h3><p>{escape(content)}</p>"


def table(headers: tuple, rows: list) -> str:
    """生成行列均可复制和检索的表。"""
    header = "".join(f"<th>{escape(str(value))}</th>" for value in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{escape(str(value))}</td>" for value in row) + "</tr>"
        for row in rows
    )
    return f"<table><tr>{header}</tr>{body}</table>"


def rule_sentence(section: tuple) -> str:
    """把触发条件与处置连接成可引用的完整句。"""
    _, condition, rule, _, _ = section
    return f"适用条件为{condition}。处理要求是{rule}。"


def paragraph(content: str) -> str:
    """排版连续正文，并保留可复制的统一字形。"""
    return f"<p>{escape(content)}</p>"


def read_workflows(path: Path) -> dict:
    """读取每册具体的接力角色、业务凭证和取证边界。"""
    workflows = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        code, roles, files, control, boundary, reconciliation = line.split("|")
        if code in workflows:
            raise ValueError(f"重复流程资料 {code}")
        workflows[code] = (roles.split("/"), files.split("/"), control, boundary, reconciliation)
    return workflows


def case_records(doc_id: str, chapter: int, view: str) -> tuple:
    """生成可复算的合成时间线，保留日期、过程量和未结项。"""
    stream = random.Random(f"{doc_id}/{chapter}/{view}/工单追踪")
    first = date(2026, 10, 1) + timedelta(days=stream.randrange(61))
    first_count, second_count = stream.sample(range(4, 36), 2)
    held = stream.randrange(1, second_count)
    start = stream.randrange(8 * 60, 13 * 60)
    first_delta, second_delta = stream.sample(range(16, 117), 2)
    times = [
        f"{value // 60:02d}:{value % 60:02d}"
        for value in (start, start + first_delta, start + first_delta + second_delta)
    ]
    number = f"{doc_id.replace('DOC_', 'YL-')}-{chapter:02d}-{view}"
    return (
        first.isoformat(),
        number,
        first_count,
        second_count,
        held,
        times,
        first_delta,
        second_delta,
    )


def exercise_text(doc_id: str, number: int, view: str, section: tuple, workflow: tuple) -> str:
    """编排行为演练和可复算的事件台账，每一组输入与处置一一关联。"""
    heading, condition, rule, situation, outcome = section
    roles, files, control, boundary, reconciliation = workflow
    intake, reviewer, recipient = roles
    origin, proof, handoff = files
    day, key, complete, incoming, hold, times, t1, t2 = case_records(doc_id, number, view)
    received, receiving, handover = times
    released = incoming - hold
    return (
        text_block(
            f"现场演练 {key}",
            f"演练日期 {day}。{situation}。{intake}在{received}登记{origin}，"
            f"在{receiving}把可核对的批次和待补字段交给{reviewer}，耗时{t1}分钟。"
            f"{reviewer}在{handover}向{recipient}反馈复核结果，复核耗时{t2}分钟。"
            f"起点到回传共{t1 + t2}分钟，等待和复核使用同一时区，不叠加两个时间窗口。",
        )
        + text_block(
            "观察事实和判定",
            f"当现场满足「{condition}」时，{reviewer}在{proof}中核对以下处理要求："
            f"{rule}。该演练的确认结果为「{outcome}」。复核先写已经看到的现象，随后给出处置依据；"
            f"若只有{origin}的备注而缺少复核证明，记录为待确认，移交{recipient}后再更新。",
        )
        + text_block(
            "复算本批记录",
            f"模拟前一批有{complete}条已闭环记录，本次新收到{incoming}条，"
            f"其中{hold}条尚未具备确认条件，本次确认数量为{incoming}减{hold}，即{released}条。"
            f"复算后两批累计已确认{complete + released}条，待确认仍为{hold}条。"
            f"新批的确认率是{released}除以{incoming}，约为{released / incoming:.1%}。"
            f"两批合并后的确认率使用{complete + released}除以{complete + incoming}，"
            f"两项比例的分母不同，由{recipient}分别留存。",
        )
        + text_block(
            "签收与后续",
            f"{handoff}记录「{heading}」、演练编号、{reviewer}给出的结论和"
            f"尚待补齐的{hold}条。收件人核对时间线、状态和适用依据，接收后只更新本次确认的{released}条。"
            f"{reconciliation}。若补证改变原判断，在同一单号下记变更时间和新增佐证。"
            f"本例闭环与待核数量相加应等于{complete + incoming}条整批输入。对接回执若少记一条，"
            f"应核对原编号分配再报出新的合计。",
        )
    )


def chapter_body(
    code: str, doc_id: str, index: int, sections: list[tuple], workflow: tuple, guidance: str
) -> str:
    """编排按章节读取的规则、取证、异常路径与交接例。"""
    heading, condition, rule, situation, outcome = sections[index]
    nearby = sections[(index + 1) % len(sections)]
    intake, reviewer, recipient = workflow[0]
    origin, proof, handoff = workflow[1]
    control, boundary, reconciliation = workflow[2:]
    day, key, complete, incoming, hold, times, t1, t2 = case_records(doc_id, index + 1, "W")
    return (
        text_block(f"{code} {heading}判定", rule_sentence(sections[index]))
        + paragraph(
            f"本节的业务目标是{heading}。{intake}收到事项后取得{origin}，在业务底稿中保存受理时实际看到的版本、"
            f"涉及对象和时间。{reviewer}只对已取得的资料做判断，把触发条件和正在核验的事项附在{proof}。"
            f"如一项申请同时落在「{nearby[0]}」环节，需另外对照该处适用条件「{nearby[1]}」，不能沿用本节结论。"
        )
        + text_block(
            "证据的有效范围",
            f"{boundary}。开始处理时复核{origin}是否对应当前这一次提交，"
            f"再核对{proof}中收到的有效性证明。为以后能定位本页，记录使用的来源、适用对象、取证时点以及已确认范围。"
            f"对存在不同版本的资料，应区分发生日和查证日，放在相应业务记录下。",
        )
        + text_block("操作拆解", guidance)
        + text_block(
            "例外与回退",
            f"{control}。出现「{situation}」时，先核实是否有支持当前决定的原始资料，"
            f"完整案例的验收结果为「{outcome}」。当单据状态和实物、人或系统状态冲突时，"
            f"{intake}把无法对应的对象退回补查，{reviewer}保留先前有凭证的判断和待确认范围。",
        )
        + text_block(
            "演练交接",
            f"在 {day} 的演练 {key} 中，{intake}在{times[0]}收录{incoming}条，"
            f"{reviewer}在{times[1]}确认有{hold}条需要补证，当班可转给{recipient}复核的有{incoming - hold}条。"
            f"{times[2]}形成{handoff}，保留接单、初核和交回三个时间点。"
            f"另外{complete}条来自前一批已结输入，在计算本次确认比例时仅计本批{incoming}条。"
            f"本例是流程演练，在正文规定有单独时限时以相应业务条款为准。",
        )
        + text_block(
            "复查交付是否生效",
            f"用「{key}」分别定位{origin}和{handoff}，"
            f"接手人核验{times[0]}至{times[2]}的合计时长为{t1 + t2}分钟。"
            f"同时把「{nearby[0]}」需要的凭证留在对应小节下，"
            f"便于复核本节的{incoming - hold}条确认记录与另一环节的待查输入。",
        )
    )


def plot_record(page, accent: str, tint: str, counts: list[int]) -> None:
    """渲染每个演练组的件数，图中文字仍可进入检索索引。"""
    scale = 258 / max(counts)
    for index, count in enumerate(counts, 1):
        top = 652 + (index - 1) * 31
        page.insert_htmlbox((47, top, 123, top + 25), f"第 {index} 组", css="body{font-size:10pt}")
        page.draw_rect((113, top + 4, 371, top + 19), fill=color(tint), color=None)
        page.draw_rect(
            (113, top + 4, 113 + count * scale, top + 19), fill=color(accent), color=None
        )
        page.insert_text((390, top + 17), str(count), fontsize=12, color=color(accent))


def flow_record(page, accent: str, tint: str, workflow: tuple, section: tuple) -> None:
    """绘制本节的触发条件、复核动作和验收结果。"""
    for i, (role, record) in enumerate(zip(workflow[0], (section[1], section[2], section[4]))):
        left = 46 + 169 * i
        page.draw_rect((left, 650, left + 151, 782), color=None, fill=color(tint))
        room, _ = page.insert_htmlbox(
            (left + 7, 658, left + 143, 775),
            f"<h3>{escape(role)}</h3><p>{escape(record)}</p>",
            css="body{font:11pt sans-serif;margin:0;line-height:1.4}h3{margin:3pt 0}",
        )
        if room < 0:
            raise ValueError(f"{role} 流程节点超出空间")
        if i < 2:
            page.draw_line((left + 151, 711), (left + 166, 711), color=color(accent), width=1.5)
            page.draw_polyline(
                [(left + 162, 707), (left + 166, 711), (left + 162, 715)], color=color(accent)
            )


def body_text(page) -> str:
    """按物理页面取实际正文与图表，排除重复页眉、页脚。"""
    return page.get_text(clip=pymupdf.Rect(*BODY_BOX))


def build_book(item: dict, book: dict, workflow: tuple, guidance: list[str], output: Path) -> dict:
    """排版 A4 连续章节、图表和完整演练，验证逐页可读正文。"""
    code, doc_id, title = item["code"], item["doc_id"], item["title"]
    accent, tint = PALETTE[code.split("-")[0]]
    sections = book["sections"]
    if len(sections) != 8 or len({s[0] for s in sections}) != len(sections):
        raise ValueError(f"{code} 需要八份不同的场景手稿")
    total = random.Random(doc_id).randint(5, 10)
    figures, tables = total // 2, total - total // 2
    ledger_seed = random.Random(f"{doc_id}/合成演练记录")
    counts = [ledger_seed.randint(4, 22) for _ in sections]
    groups = [counts[index] + counts[index + 1] for index in range(0, len(counts), 2)]
    numerals = "一二三四五六七八"
    roles, files, control, boundary, reconciliation = workflow
    intake, reviewer, recipient = roles
    origin, proof, handoff = files
    css = f"""
    body {{font: 12pt sans-serif; color:#172637; margin:0; line-height:1.53}}
    h1 {{font-size:24pt; line-height:1.24; color:{accent}; margin:0 0 13pt}}
    h2 {{font-size:15pt; color:{accent}; margin:0 0 8pt}}
    h3 {{font-size:11.5pt; color:{accent}; margin:12pt 0 3pt}}
    p {{margin:0 0 8pt}} small {{font-size:9pt; color:#485767}}
    table {{border-collapse:collapse; width:100%; margin:10pt 0}}
    th, td {{font-size:10pt; border:1px solid #bac6ce; padding:4pt}}
    th {{background:{tint}; color:{accent}}}
    a {{color:{accent}}}
    """

    with pymupdf.open() as pdf:
        pdf.set_metadata(
            {
                "title": title,
                "subject": f"{doc_id} {code} · 企业知识库演示",
                "author": "膜法工坊 企业知识中心",
            }
        )
        outline = []

        def page(label: str, heading: str, body: str, *, graphic=None, bookmark: bool = False):
            """放置实际文字层和内嵌图形，拒绝低密度或溢出页面。"""
            pg = pdf.new_page(width=WIDTH, height=HEIGHT)
            number = pg.number + 1
            pg.draw_rect((0, 0, WIDTH, 12), color=None, fill=color(accent))
            pg.insert_htmlbox(
                (46, 27, 549, 54), f"<small>{escape(code)}　·　{escape(label)}</small>", css=css
            )
            bottom = 635 if graphic else BODY_BOX[3]
            room, _ = pg.insert_htmlbox(
                (*BODY_BOX[:3], bottom), f"<h1>{escape(heading)}</h1>{body}", css=css, scale_low=0.9
            )
            if room < 0:
                raise ValueError(f"{code} 第 {number} 页排版超出页面：{heading}")
            if graphic:
                graphic(pg)
            pg.draw_line((46, 803), (549, 803), color=color(tint), width=1.8)
            pg.insert_text(
                (46, 822), f"{doc_id}  /  L{item['level']}", color=color(accent), fontsize=9
            )
            pg.insert_text((532, 822), f"{number:02d}", color=color(accent), fontsize=9)
            measured = len(re.sub(r"\s+", "", body_text(pg)))
            if not BODY_MIN_CHARS <= measured <= BODY_MAX_CHARS:
                raise ValueError(f"{code} 第 {number} 页有效文字 {measured} 字符：{heading}")
            if bookmark:
                outline.append([1, heading, number])

        overview = (
            text_block(
                "使用范围",
                book["audience"]
                + f"读者用{origin}定位一条业务记录，再沿{proof}和{handoff}复查来源与处理结果。"
                f"本册适用于{intake}、{reviewer}和{recipient}的业务沟通，按同一文档编号检索正文和练习。",
            )
            + text_block(
                "业务边界",
                f"{boundary}。{control}。{reconciliation}。"
                f"当两条记录都指向同一事项时，先确认是否同一对象、同一批次和同一有效期，再比较记录结论。"
                f"发现源资料缺少关键附件时，在本条业务下标出待核问题，保留可独立确认的字段。",
            )
            + text_block(
                "从场景进入正文",
                "。".join(
                    f"遇到「{s[3]}」时查「{s[0]}」，核对结果是「{s[4]}」" for s in sections[:4]
                )
                + "。各章按触发条件、建议动作、例外和演练复算组织，可从章节标题直接定位。",
            )
            + text_block(
                "数据和适用性说明",
                "正文引用的公开法规及规格列在文末。内部流程、时点、台账和案例是知识库"
                "演练资料，与真实企业交易、实际业务表现或客户个人信息无关。复算时以案例给定的单位、"
                "范围和记录完整性为准，提交实际业务前另行核验当前有效来源。",
            )
        )
        page(item["category"], title, overview, bookmark=True)

        directory = (
            text_block(
                "读者的交接任务",
                f"接收「{title}」材料时，{intake}负责定位原件和填写范围，"
                f"{reviewer}负责查证适用规则与处理条件，{recipient}接收含依据和剩余事项的交接。"
                f"索引所用原件为 {doc_id}，页码与本册的物理页一致。",
            )
            + text_block(
                "证据链字段",
                f"{origin}着重回答业务如何发生，保留原始时间、对象与操作者。"
                f"{proof}记录观察结果、所据条款和量值条件，需能回答为何作该判断。"
                f"{handoff}记录可交接的范围、负责人和未结项，使后续可以追溯当时已知与后来查到的事实。"
                f"{reconciliation}。",
            )
            + text_block(
                "章节导航",
                "。".join(
                    f"第{numerals[i]}章（{3 + 2 * i}页）{s[0]}，查阅「{s[1]}」时的要求"
                    for i, s in enumerate(sections)
                )
                + "。每章随后的应用页给出完整时间线和独立复算。",
            )
            + text_block(
                "常见漏项",
                f"{control}。交付问答时用事实段和案例段区分常规要求与演练结果，"
                f"对同一对象有两版记录时同时注明改变的字段、变更时点以及生效范围。",
            )
        )
        page("阅读与查证", "适用范围、凭证与章节索引", directory, bookmark=True)

        signals = "，".join(f"第{numerals[i]}组{value}件" for i, value in enumerate(groups))
        records = [
            (f"第{numerals[i // 2]}组", section[0], n)
            for i, (section, n) in enumerate(zip(sections, counts))
        ]
        visuals = [("图", 1), ("表", 1)]
        for i in range(2, max(figures, tables) + 1):
            if i <= figures:
                visuals.append(("图", i))
            if i <= tables:
                visuals.append(("表", i))
        for i, section in enumerate(sections):
            heading = section[0]
            page(
                f"第{numerals[i]}章",
                f"{i + 1:02d}　{heading}",
                chapter_body(code, doc_id, i, sections, workflow, guidance[i]),
                bookmark=True,
            )

            body = exercise_text(doc_id, i + 1, "A", section, workflow)
            graphic = None
            if i < len(visuals):
                kind, ordinal = visuals[i]
                if kind == "图" and ordinal == 1:
                    body += "<h2>图 01 · 四组演练记录比较</h2>"
                    body += text_block(
                        f"{code} 图01读数",
                        f"图01记录{signals}。四组共{sum(groups)}件。"
                        "表01可追溯每组的组成。组别指相邻两项主题，统计的是下述合成复核台账。"
                        "这张汇总图与本页的单笔事件是不同读数。",
                    )

                    def graphic(pg, _groups=groups):
                        """绘制四组演练柱状对比图。"""
                        return plot_record(pg, accent, tint, _groups)
                elif kind == "表" and ordinal == 1:
                    body += "<h2>表 01 · 主题记录与组别</h2>"
                    body += table(("复核组别", "统计主题", "演练记录件数"), records)
                    body += paragraph(
                        f"来源为合成复核台账。八项主题共{sum(counts)}件，同组两行求和应与图01一致。"
                    )
                elif kind == "图":
                    body += f"<h2>图 {ordinal:02d} · {escape(heading)}留证路径</h2>"
                    body += paragraph(
                        f"图中依次给出{heading}的触发、复核动作和验收结果。移交时关联原编号。"
                    )

                    def graphic(pg, _workflow=workflow, _section=section):
                        """绘制业务留证流程图。"""
                        return flow_record(pg, accent, tint, _workflow, _section)
                else:
                    body += f"<h2>表 {ordinal:02d} · {escape(heading)}交接分流</h2>"
                    body += table(
                        ("可用资料", "责任岗位", "处理与后续"),
                        [
                            (f"核实{section[1]}", reviewer, section[2]),
                            (f"已形成{proof}，条件与范围一致", recipient, section[4]),
                            (
                                f"未见有效{origin}或状态未核实",
                                intake,
                                f"登记缺项，由{reviewer}复查对应记录再补充结论",
                            ),
                        ],
                    )
            page(f"第{numerals[i]}章 · 应用与核验", f"{heading}的案例与证据", body, graphic=graphic)

        for i, (kind, ordinal) in enumerate(visuals[len(sections) :], len(sections)):
            section = sections[(i + ordinal) % len(sections)]
            body = exercise_text(doc_id, i + 1, "B", section, workflow)
            graphical = kind == "图"
            body += f"<h2>{kind} {ordinal:02d} · {escape(section[0])}复核记录</h2>"
            if graphical:
                body += paragraph(f"每次转送{proof}时，按图示重新验证资料归属再决定是否继续处理。")
            else:
                body += table(
                    ("接手前信号", "凭证", "验收要求"),
                    [
                        (section[1], origin, section[2]),
                        (section[3], proof, section[4]),
                        ("结论发生更新", handoff, "写出差异、变更时点与可核查的证据位置"),
                    ],
                )
            page(
                "跨班复核",
                f"{section[0]}的二次复验",
                body,
                graphic=(lambda pg: flow_record(pg, accent, tint, workflow, section))
                if graphical
                else None,
            )

        for i in range(total - 5 - max(0, total - len(sections))):
            j = (i * 3 + total) % len(sections)
            section = sections[j]
            body = exercise_text(doc_id, j + 1, f"R{i + 1}", section, workflow)
            body += text_block(
                "遇到跨章时",
                f"若本案同时发生「{sections[(j + 2) % len(sections)][3]}」，"
                f"在{handoff}中新增并列事项，按「{sections[(j + 2) % len(sections)][0]}」"
                "对应的资料范围复查。两个事项保留各自的编号、依据与回告时间。",
            )
            page("综合应用", f"跨条件复核 · {section[0]}", body, bookmark=True)

        groups_readout = "；".join(
            f"第{numerals[i]}组由「{sections[2 * i][0]}」{counts[2 * i]}件和"
            f"「{sections[2 * i + 1][0]}」{counts[2 * i + 1]}件构成，共{n}件"
            for i, n in enumerate(groups)
        )
        checks = (
            text_block(
                "四组复算",
                groups_readout + f"。合成台账共{sum(counts)}件，"
                f"第一组的占比为{groups[0]}除以{sum(counts)}，约为{groups[0] / sum(counts):.1%}。"
                f"如果读者只比较第一组和第四组，分母改为两组合计{groups[0] + groups[3]}件，"
                f"此时第一组占比约为{groups[0] / (groups[0] + groups[3]):.1%}。",
            )
            + text_block(
                "按主题复查",
                f"{intake}使用{origin}核对记录是否属于本次统计窗口，"
                f"{reviewer}使用{proof}计算分组并检查是否含重复输入，{recipient}用{handoff}保存复算结果。"
                f"{control}。引用组合数据时指出是组内占比、全册比较或跨期复核。",
            )
            + text_block(
                "交接异常",
                f"{boundary}。有证据显示某条资料归属不同时，先根据原记录修正分组，再同时"
                f"重算原组及目标组。组总量应能退回到各主题记录，整册总量应能由各组相加得到。"
                f"{reconciliation}。需要检索时，可以用 {code} 图01读数查表图对应关系，"
                f"也可以按原核验章的组合编号查看实际案例。",
            )
            + text_block(
                "样本核查练习",
                f"第四组共有{groups[3]}件。如果在复核中发现其中一条已被重复录入，"
                f"纠重后的第四组是{groups[3] - 1}件，总样本量是{sum(counts) - 1}件。第一组件数保持{groups[0]}，"
                f"其占比随分母改变为{groups[0] / (sum(counts) - 1):.1%}。这是单独的纠重练习，图表保留原台账读数。",
            )
        )
        page("引用附录", "台账汇总、单位与复算说明", checks, bookmark=True)

        refs = ""
        for key in book["sources"]:
            name, link = SOURCES[key]
            refs += f'<p><a href="{escape(link)}">{escape(name)}</a></p>'
        if not refs:
            refs = paragraph("本册以演练工作流为基础，适用条件与案例范围由正文分别登记。")
        sources_body = (
            text_block(
                "如何引用本册",
                f"引用中写明 {doc_id}、实际页码和相应章节或图表标识。"
                f"如引用「{sections[0][0]}」说明适用条件，则需带完整触发要求和操作句。"
                f"若引用「{sections[-1][0]}」的案例结论，则先说明案例设置「{sections[-1][3]}」，"
                f"并说明是否能把结果「{sections[-1][4]}」应用到当前事项。",
            )
            + text_block(
                "更新前的核对",
                f"{intake}负责检查{origin}的原记录是否仍为有效来源，"
                f"{reviewer}确认{proof}是否经过复核以及所依文件的版本、生效时点和销售地区。"
                f"{recipient}在{handoff}中保留完成、待补和重新打开的关系。{reconciliation}。"
                f"旧版仍可追溯，但需要依时间或区域限定其适用范围。",
            )
            + text_block(
                "如何处理资料缺口",
                f"公开规格未列出当前型号、案例未给出{origin}或未记录"
                f"{proof}时，应当指出缺少的观察或输入。若同类资料含其他适用版本，可以列为对照信息，"
                f"并把待补证部分单独写明。{boundary}。{control}。"
                "涉及当前价格、库存、设备实测和客户个案，应向相应的业务来源另行查证。",
            )
            + text_block(
                "归档交付",
                f"电子归档应把{origin}、{proof}和{handoff}关联到原业务编号。"
                f"被撤回的旧结论保留适用时段，更新后的结论写明新增凭据与责任岗位。"
                f"若只有导出截图，先核实适用版本，并查证截图的时间和对象是否覆盖实际提问。",
            )
            + "<h2>公开引用</h2>"
            + refs
        )
        page("引用附录", "来源、引用边界与修订", sources_body, bookmark=True)
        pdf.set_toc(outline)
        pdf.subset_fonts()
        path = output / Path(item["file"]).name
        pdf.save(path, garbage=4, deflate=True, use_objstms=1, no_new_id=True)
        pages = len(pdf)
    data = path.read_bytes()
    return {
        **item,
        "page_count": pages,
        "size_bytes": len(data),
        "sha256": sha256(data).hexdigest(),
    }


def main() -> None:
    """构建样册或全量原件，并在全量输出中更新清单。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--sample", action="store_true", help="各类只生成第一份样册")
    args = parser.parse_args()
    manifest = json.loads((INPUT / "manifest.json").read_text(encoding="utf-8"))
    books = read_manuscripts(INPUT / "corpus-content.txt")
    workflows = read_workflows(INPUT / "corpus-workflows.txt")
    guidance_rows = [
        line.split("|")
        for line in (INPUT / "corpus-guidance.txt").read_text(encoding="utf-8").splitlines()
    ]
    guidance = {row[0]: row[1:] for row in guidance_rows}
    if (
        not set(books)
        == set(workflows)
        == set(guidance)
        == {item["code"] for item in manifest["files"]}
    ):
        raise ValueError("手稿、流程、操作拆解和 PDF 清单编号不匹配")
    if len(guidance) != len(guidance_rows) or any(
        len(guidance[code]) != len(book["sections"]) for code, book in books.items()
    ):
        raise ValueError("操作拆解应与正文各章一一对应")
    args.output.mkdir(parents=True, exist_ok=True)
    selected = [
        item for item in manifest["files"] if not args.sample or item["code"].endswith("-001")
    ]
    results = [
        build_book(
            item, books[item["code"]], workflows[item["code"]], guidance[item["code"]], args.output
        )
        for item in selected
    ]
    if not args.sample:
        manifest.update(generated_at=date.today().isoformat(), files=results)
        (args.output / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    print(f"已生成 {len(results)} 册，共 {sum(item['page_count'] for item in results)} 页")


if __name__ == "__main__":
    main()
