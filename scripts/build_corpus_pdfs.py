"""从登记的手稿排版知识库原件，在输出目录保存产物和待核验清单。"""

from __future__ import annotations

import argparse
from datetime import date
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import random

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "data" / "documents"
SOURCES = {
    "PIPL": ("全国人大常委会《个人信息保护法》", "https://wb.flk.npc.gov.cn/flfg/PDF/f67af9f12e1b4c83a998cf5a876ce0e4.pdf"),
    "CONSUMER": ("国务院《消费者权益保护法实施条例》", "https://app.www.gov.cn/govdata/gov/202403/19/513111/article.html"),
    "PRICE": ("市场监管总局《明码标价和禁止价格欺诈规定》", "https://www.samr.gov.cn/zw/zfxxgk/fdzdgknr/fgs/art/2023/art_9a1f82a007964950a1a0f6c056f2fedf.html"),
    "RECALL": ("市场监管总局《消费品召回管理暂行规定》", "https://www.samr.gov.cn/zw/zfxxgk/fdzdgknr/fgs/art/2023/art_39e525ea64cf4b90b8d0c7acd790946d.html"),
    "USB": ("USB-IF USB Power Delivery", "https://www.usb.org/usb-charger-pd"),
    "WPC": ("Wireless Power Consortium《Qi 规范版本沿革》", "https://www.wirelesspowerconsortium.com/knowledge-base/qi-specification/history-of-the-qi-specifications/"),
    "APPLE": ("Apple 中国大陆 iPhone 16 技术规格", "https://www.apple.com.cn/iphone-16/specs/"),
    "APPLEPRO": ("Apple iPhone 16 Pro 技术规格", "https://support.apple.com/en-us/121031"),
    "EU": ("EUR-Lex Directive (EU) 2022/2380", "https://eur-lex.europa.eu/eli/dir/2022/2380/oj/eng"),
}
PALETTE = {
    "GOV": ("#194d60", "#e9f4f6"),
    "SOP": ("#276149", "#e9f5ee"),
    "QUA": ("#93461e", "#f9eee5"),
    "PRD": ("#264c86", "#eaf1fa"),
    "TRN": ("#565381", "#f0eef9"),
    "STD": ("#753d54", "#f9edf2"),
}
WIDTH, HEIGHT = 420, 595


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
            book = {"audience": audience, "sources": sources.split(",") if sources else [], "sections": []}
            books[code] = book
        else:
            heading, condition, rule, situation, outcome = fields
            book["sections"].append((heading, condition, rule, situation, outcome))
    return books


def color(value: str) -> tuple:
    """把设计色值转换为 PDF 所用的 RGB 通道。"""
    return tuple(int(value[i:i+2], 16) / 255 for i in (1, 3, 5))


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


def chart_figures(page, accent: str, tint: str, counts: list[int]) -> None:
    """绘制演练记录的四组数量，数值标签作为 PDF 文字输出。"""
    scale = 200 / max(counts)
    for index, count in enumerate(counts, 1):
        top = 213 + (index - 1) * 37
        page.insert_htmlbox((36, top, 121, top + 29), f"第 {index} 组", css="body{font-size:11pt}")
        page.draw_rect((120, top + 4, 320, top + 19), fill=color(tint), color=None)
        page.draw_rect((120, top + 4, 120 + count * scale, top + 19), fill=color(accent), color=None)
        page.insert_text((331, top + 17), str(count), fontsize=12, color=color(accent))


def build_book(item: dict, book: dict, output: Path) -> dict:
    """按选定数量生成可追溯的主题章节及图表，返回新清单条目。"""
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
    css = f"""
    body {{font: 13pt sans-serif; color:#182637; margin:0; line-height:1.65}}
    h1 {{font-size:26pt; line-height:1.27; color:{accent}; margin:0 0 14pt}}
    h2 {{font-size:17pt; color:{accent}; margin:0 0 10pt}}
    h3 {{font-size:12pt; color:{accent}; margin:15pt 0 2pt}}
    p {{margin:0 0 10pt}} small {{font-size:10pt; color:#485767}}
    table {{border-collapse:collapse; width:100%; margin:12pt 0}}
    th, td {{font-size:10pt; border:1px solid #bac6ce; padding:5pt}}
    th {{background:{tint}; color:{accent}}}
    a {{color:{accent}}}
    """

    with pymupdf.open() as pdf:
        pdf.set_metadata({"title": title, "subject": f"{doc_id} {code} · 知识库演示", "author": "膜法工坊 企业知识中心"})
        outline = []

        def page(label: str, heading: str, body: str, *, bottom: int = 540):
            """写入一张 A5 主题页，空间不足时拒绝输出。"""
            pg = pdf.new_page(width=WIDTH, height=HEIGHT)
            number = pg.number + 1
            pg.draw_rect((0, 0, WIDTH, 15), color=None, fill=color(accent))
            pg.insert_htmlbox((35, 27, 385, 63), f"<small>{escape(code)}　·　{escape(label)}</small>", css=css)
            room, _ = pg.insert_htmlbox((35, 75, 385, bottom), f"<h1>{escape(heading)}</h1>{body}", css=css, scale_low=1)
            if room < 0:
                raise ValueError(f"{code} 第 {number} 页排版超出页面：{heading}")
            pg.draw_line((35, 557), (385, 557), color=color(tint), width=1.5)
            pg.insert_text((35, 576), f"{doc_id}  /  L{item['level']}", color=color(accent), fontsize=9)
            pg.insert_text((366, 576), f"{number:02d}", color=color(accent), fontsize=9)
            outline.append([1, heading, number])
            return pg

        page(item["category"], title, text_block("适用读者和使用范围", book["audience"]) +
             text_block("资料性质", "本册用于企业知识库演示与评测。内部流程、金额、时限、订单和演练台账为合成示例。外部事实按末页列出的正式来源及适用条件核对。") +
             text_block("阅读重点", "、".join(section[0] for section in sections)))
        toc = [(numerals[index], section[0], 3 + index) for index, section in enumerate(sections)]
        page("导览", "正文与证据索引", table(("章节", "主题", "页"), toc) +
             text_block("附录顺序", "先阅读图表证据，再核对四个演练解析。末页集中列出统计口径和外部资料。"))

        for index, section in enumerate(sections):
            heading, condition, rule, situation, outcome = section
            example = (text_block("演练输入", situation) + text_block("验收结果", outcome)
                       if index % 2 == 0 else
                       text_block("配套演练", f"第{3 + len(sections) + total + index // 2}页演练解析提供本节的验证路径。"))
            page(f"第{numerals[index]}章", heading,
                 text_block(f"{code} {heading}判定", rule_sentence(section)) + example)

        chart = page("图表证据", "图 01 · 四组演练记录比较",
                     text_block("计数定义", "每组汇总两项主题的合成复核记录。条长表示记录件数，右侧标出原值。"), bottom=205)
        chart_figures(chart, accent, tint, groups)
        signals = "，".join(f"第{numerals[i]}组{value}件" for i, value in enumerate(groups))
        chart.insert_htmlbox((35, 385, 385, 535), text_block(f"{code} 图01读数", f"图01记录{signals}。四组共{sum(groups)}件。表01可追溯每组的组成。"), css=css, scale_low=1)

        for index in range(1, figures):
            selected = sections[(index - 1) * 2]
            heading, condition, rule, situation, outcome = selected
            pg = page("图表证据", f"图 {index + 1:02d} · {heading}处理路径", "", bottom=185)
            for row, (label, value) in enumerate((("触发", condition), ("执行", rule), ("验收", outcome))):
                top = 179 + 111 * row
                pg.draw_rect((35, top, 385, top + 90), color=None, fill=color(tint))
                room, _ = pg.insert_htmlbox((46, top + 3, 374, top + 86),
                                            f"<small>{label}</small><p>{escape(value)}</p>", css=css, scale_low=1)
                if room < 0:
                    raise ValueError(f"{code} {heading}流程节点超出空间")
                if row < 2:
                    x = WIDTH / 2
                    pg.draw_line((x, top + 90), (x, top + 107), color=color(accent), width=1.4)
                    pg.draw_polyline([(x - 4, top + 103), (x, top + 107), (x + 4, top + 103)], color=color(accent))

        record_rows = [(f"第{numerals[i//2]}组", section[0], n) for i, (section, n) in enumerate(zip(sections, counts))]
        page("图表证据", "表 01 · 主题记录与组别",
             table(("组别", "复核主题", "记录件数"), record_rows) +
             text_block("复核口径", f"表01覆盖八项主题，共{sum(counts)}件演练记录。相邻两行属于同一组。"))
        for index in range(1, tables):
            left = sections[(index - 1) * 2:(index - 1) * 2 + 2]
            labels = "与".join(section[0] for section in left)
            page("图表证据", f"表 {index + 1:02d} · {labels}判定矩阵",
                 table(("主题", "触发条件", "验收信号"), [(s[0], s[1], s[4]) for s in left]) +
                 text_block("联合核验", f"先分别确认{labels}的触发条件，再逐行核对验收信号。规则依据见第{3 + (index - 1) * 2}–{4 + (index - 1) * 2}页。"))

        for index in range(1, len(sections), 2):
            heading, condition, rule, situation, outcome = sections[index]
            page("演练解析", f"{heading}情境核验", text_block("受理情境", situation) +
                 text_block("验收说明", f"{heading}的演练结果是{outcome}。") +
                 text_block("查阅路径", f"第{index + 3}页说明触发条件和应做的操作。复核时先识别当前情境是否满足该条件，再核对本页列出的结果。"))

        refs = "<h3>外部来源</h3>"
        for key in book["sources"]:
            name, link = SOURCES[key]
            refs += f'<p><a href="{escape(link)}">{escape(name)}</a></p>'
        if not book["sources"]:
            refs += "<p>内部演练手稿。适用范围和操作条件由本册各主题页给出。</p>"
        page("引用与复算", "统计口径和来源",
             text_block("图表读数", f"组别按章节顺序两项一组。第一组由{counts[0]}件和{counts[1]}件构成，合计{groups[0]}件。四组分母为{sum(counts)}件。") +
             text_block("引用方式", f"记录 {doc_id}、实际页码及图表编号。引用公开资料时同时检查产品版本、适用地区、规则生效信息或发布机构。") + refs)
        pdf.set_toc(outline)
        pdf.subset_fonts()
        path = output / Path(item["file"]).name
        pdf.save(path, garbage=4, deflate=True, use_objstms=1, no_new_id=True)
        pages = len(pdf)
    data = path.read_bytes()
    return {**item, "page_count": pages, "size_bytes": len(data), "sha256": sha256(data).hexdigest()}


def main() -> None:
    """构建样册或全量原件，并在全量输出中更新清单。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--sample", action="store_true", help="各类只生成第一份样册")
    args = parser.parse_args()
    manifest = json.loads((INPUT / "manifest.json").read_text(encoding="utf-8"))
    books = read_manuscripts(INPUT / "corpus-content.txt")
    if set(books) != {item["code"] for item in manifest["files"]}:
        raise ValueError("手稿和 PDF 清单编号不匹配")
    args.output.mkdir(parents=True, exist_ok=True)
    selected = [item for item in manifest["files"] if not args.sample or item["code"].endswith("-001")]
    results = [build_book(item, books[item["code"]], args.output) for item in selected]
    if not args.sample:
        manifest.update(generated_at=date.today().isoformat(), files=results)
        (args.output / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已生成 {len(results)} 册，共 {sum(item['page_count'] for item in results)} 页")


if __name__ == "__main__":
    main()
