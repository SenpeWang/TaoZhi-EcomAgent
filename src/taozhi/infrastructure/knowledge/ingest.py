"""文档入库校验、统一文本抽取与结构感知切片。"""

from __future__ import annotations

import importlib.util
import io
import re
import threading
import zipfile
from typing import Any

from taozhi.config import resolve_setting
from taozhi.domain.errors import Denied
from taozhi.infrastructure.knowledge.chunker import StructureAwareChunker
from taozhi.infrastructure.observability.tracing import record_diagnostic


def validate_upload(name: str, data: bytes) -> str:
    """校验上传附件大小、扩展名与文件魔数，返回 MIME 类型。"""
    if not data or len(data) > 20 * 1024 * 1024:
        raise Denied("附件大小须为 1 字节至 20 MB", "UPLOAD_SIZE", 400)
    if "." not in name:
        raise Denied("支持 PDF、Word 和 Markdown 文档", "UPLOAD_FORMAT", 400)
    suffix = name.lower().rsplit(".", 1)[-1]
    if suffix == "pdf":
        if not data.startswith(b"%PDF-"):
            raise Denied("PDF 格式无效", "UPLOAD_FORMAT", 400)
        return "application/pdf"
    if suffix == "docx":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if (
                    "word/document.xml" not in z.namelist()
                    or sum(x.file_size for x in z.infolist()) > 30 * 1024 * 1024
                    or any(
                        x.filename.startswith(("/", "\\"))
                        or ".." in x.filename.replace("\\", "/").split("/")
                        for x in z.infolist()
                    )
                ):
                    raise ValueError()
        except Exception:
            raise Denied("文档格式无效或解压内容过大", "UPLOAD_FORMAT", 400) from None
        return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    if suffix in {"md", "markdown"}:
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            raise Denied("Markdown 原件必须是 UTF-8 编码", "UPLOAD_FORMAT", 400) from None
        return "text/markdown"
    raise Denied("支持 PDF、Word 和 Markdown 文档", "UPLOAD_FORMAT", 400)


OCR_PAGE_MIN_CHARS = 20
OCR_DPI = 150
_OCR_LOCK = threading.Lock()
_OCR_ENGINE: Any = None


def _ocr_available() -> bool:
    """判断当前环境是否启用并具备 OCR 能力。

    Returns:
        OCR 开关打开且识别库可导入时返回 True。
    """
    if not resolve_setting("ocr_enabled", "ECOM_OCR_ENABLED"):
        return False
    return importlib.util.find_spec("rapidocr_onnxruntime") is not None


def _get_ocr_engine() -> Any:
    """线程安全惰性初始化并复用全局 RapidOCR 单例。"""
    global _OCR_ENGINE
    with _OCR_LOCK:
        if _OCR_ENGINE is None:
            from rapidocr_onnxruntime import RapidOCR

            _OCR_ENGINE = RapidOCR()
        return _OCR_ENGINE


def _ocr_pdf_pages(data: bytes, page_numbers: list[int]) -> list[tuple[int, str]]:
    """只对无文本层的指定页渲染并识别文字。

    Args:
        data: PDF 字节流。
        page_numbers: 1-based 待识别页码列表。

    Returns:
        按页的识别文本；识别库不可用时返回空列表。
    """
    import pymupdf as fitz

    engine = _get_ocr_engine()
    results: list[tuple[int, str]] = []
    with fitz.open(stream=data, filetype="pdf") as pdf:
        for number in page_numbers:
            if number < 1 or number > len(pdf):
                continue
            pixmap = pdf[number - 1].get_pixmap(dpi=OCR_DPI)
            with _OCR_LOCK:
                outcome, _ = engine(pixmap.tobytes("png"))
            text = "\n".join(item[1] for item in (outcome or []))
            results.append((number, text))
    return results


_PDF_TERMINAL_RE = re.compile(r"[。！？!?；;：:\n\]\)）”\"'》]\s*$")


def _stitch_cross_page_lines(pages: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """把跨页硬折断的残缺末行拼合到前一页并保留原始页码，避免段落被翻页截断。"""
    if len(pages) < 2:
        return pages
    stitched: list[tuple[int, str]] = list(pages)
    for idx in range(len(stitched) - 1):
        p_num, curr = stitched[idx]
        next_num, nxt = stitched[idx + 1]
        curr_s = curr.rstrip()
        nxt_l = nxt.lstrip()
        if not curr_s or not nxt_l or _PDF_TERMINAL_RE.search(curr_s):
            continue
        if nxt_l.startswith(("#", "|", "-", "*", "```")):
            continue
        first_line, *rest = nxt_l.split("\n", 1)
        first_line = first_line.strip()
        if first_line and len(first_line) <= 120:
            joiner = (
                " "
                if (
                    curr_s[-1].isascii()
                    and curr_s[-1].isalnum()
                    and first_line[0].isascii()
                    and first_line[0].isalnum()
                )
                else ""
            )
            stitched[idx] = (p_num, f"{curr_s}{joiner}{first_line}")
            stitched[idx + 1] = (next_num, rest[0] if rest else "")
    return [(p, t) for p, t in stitched if t.strip()] or pages


_CJK_OR_DIGIT_END_RE = re.compile(r"[\u4e00-\u9fff0-9]$")
_CJK_START_RE = re.compile(r"^[\u4e00-\u9fff，。！？；：、）]")
_STRUCT_PREV_END_RE = re.compile(r"[。！？!?；;：:）)”\"》】\]\}]$")
_STRUCT_HEAD_RE = re.compile(
    r"^(?:#{1,6}\s|[-*•]\s|\d+[.、）)]\s*|（\d+）|表\s*\d+|图\s*\d+|第[一二三四五六七八九十百千0-9]+章|\|)"
)
_CHAPTER_RE = re.compile(r"第[一二三四五六七八九十百千0-9]+章")
_DIGIT_RE = re.compile(r"\d+")
_STANDALONE_PAGE_NUM_RE = re.compile(r"^(?:第\s*\d+\s*页|\d+(?:\s*/\s*\d+)?)$")


def _clean_table_rows(rows: list[list[Any]]) -> list[list[str]]:
    """清洗二维表格单元格空白与竖线转义，并过滤全空行。"""
    cleaned_rows: list[list[str]] = []
    for row in rows:
        cells = [" ".join(str(cell or "").split()).replace("|", "\\|") for cell in row]
        if any(cells):
            cleaned_rows.append(cells)
    return cleaned_rows


def _format_cleaned_table_markdown(cleaned_rows: list[list[str]]) -> str:
    """将已清洗的非空单元格矩阵序列化为 Markdown 表格。"""
    if not cleaned_rows:
        return ""
    width = max(len(r) for r in cleaned_rows)
    padded = [r + [""] * (width - len(r)) for r in cleaned_rows]
    lines = [
        "| " + " | ".join(padded[0]) + " |",
        "| " + " | ".join("---" for _ in range(width)) + " |",
    ]
    for data_row in padded[1:]:
        lines.append("| " + " | ".join(data_row) + " |")
    return "\n".join(lines)


def _box_contained(
    inner: tuple[float, float, float, float],
    outer: tuple[float, float, float, float],
    margin: float = 3.0,
) -> bool:
    """判断矩形包围盒 inner 是否完全落在 outer 内部。"""
    return (
        inner[0] >= outer[0] - margin
        and inner[1] >= outer[1] - margin
        and inner[2] <= outer[2] + margin
        and inner[3] <= outer[3] + margin
    )


def _is_valid_table(cleaned_rows: list[list[str]]) -> bool:
    """过滤单行伪表、单字拆格假表与过稀疏的流程图框。"""
    if len(cleaned_rows) < 2:
        return False
    width = max(len(r) for r in cleaned_rows)
    if width < 2:
        return False
    non_empty = [cell for row in cleaned_rows for cell in row if cell]
    if len(non_empty) / (len(cleaned_rows) * width) < 0.35:
        return False
    if all(len(cell) == 1 for cell in non_empty) and not any(
        ch.isdigit() for cell in non_empty for ch in cell
    ):
        return False
    return True


def _normalize_margin_text(text: str) -> str:
    """对页眉/页脚候选文本执行数字与章号归一化，用于跨页重复统计。"""
    normalized = _CHAPTER_RE.sub("第#章", str(text or ""))
    normalized = _DIGIT_RE.sub("#", normalized)
    return re.sub(r"\s+", " ", normalized).strip()


def _in_margin_band(by0: float, by1: float, page_height: float) -> bool:
    """判断文本块是否位于页面顶部 7% 或底部 7% 的页眉页脚带。"""
    if page_height <= 0:
        return False
    return by1 <= page_height * 0.07 or by0 >= page_height * 0.93


def _detect_margin_noise(pdf: Any) -> set[str]:
    """统计跨页重复出现的页眉、页脚签名集合（少于 3 页时不触发）。"""
    total_pages = len(pdf)
    if total_pages < 3:
        return set()
    freq: dict[str, int] = {}
    for page in pdf:
        rect = getattr(page, "rect", None)
        page_height = float(getattr(rect, "height", 0.0) or 0.0)
        if page_height <= 0:
            continue
        seen_on_page: set[str] = set()
        for block in page.get_text("blocks"):
            if len(block) < 7 or block[6] != 0:
                continue
            by0, by1 = float(block[1]), float(block[3])
            if not _in_margin_band(by0, by1, page_height):
                continue
            key = _normalize_margin_text(str(block[4] or ""))
            if key:
                seen_on_page.add(key)
        for key in seen_on_page:
            freq[key] = freq.get(key, 0) + 1
    threshold = max(3, int(total_pages * 0.3))
    return {key for key, count in freq.items() if count >= threshold}


def _should_join_cjk_lines(prev_line: str, next_line: str) -> bool:
    """判断上下两行是否属于中文硬折断行，应无缝拼合。"""
    prev_s = prev_line.rstrip()
    next_s = next_line.lstrip()
    if not prev_s or not next_s:
        return False
    if _STRUCT_PREV_END_RE.search(prev_s):
        return False
    if _STRUCT_HEAD_RE.match(prev_s) or _STRUCT_HEAD_RE.match(next_s):
        return False
    return bool(_CJK_OR_DIGIT_END_RE.search(prev_s) and _CJK_START_RE.match(next_s))


def _repair_cjk_line_wraps(text: str) -> str:
    """合并同一正文块内由排版宽度导致的中文软折断行。"""
    merged: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            if merged and merged[-1] != "":
                merged.append("")
            continue
        if merged and merged[-1] != "" and _should_join_cjk_lines(merged[-1], line):
            merged[-1] = f"{merged[-1]}{line}"
        else:
            merged.append(line)
    return "\n".join(merged).strip()


def _point_in_any_box(x: float, y: float, boxes: list[tuple[float, float, float, float]]) -> bool:
    """判断坐标点是否落在任一已识别表格包围盒内（保留 2pt 容差）。"""
    return any(x0 - 2.0 <= x <= x1 + 2.0 and y0 - 2.0 <= y <= y1 + 2.0 for x0, y0, x1, y1 in boxes)


def _extract_pdf_page_layout(page: Any, margin_noise: set[str] | None = None) -> str:
    """按版面顺序提取 PDF 单页正文与有效 Markdown 表格，过滤嵌套假表、页眉页脚与中文断行。"""
    fallback_text = page.get_text("text")
    rect = getattr(page, "rect", None)
    page_height = float(getattr(rect, "height", 0.0) or 0.0)
    candidates: list[tuple[tuple[float, float, float, float], float, list[list[str]]]] = []
    find_tables = getattr(page, "find_tables", None)
    if callable(find_tables):
        try:
            table_finder = find_tables()
            detected = list(getattr(table_finder, "tables", None) or table_finder or ())
        except Exception as exc:
            record_diagnostic("workflow.step", "fallback", exc)
            detected = []
        for table in detected:
            bbox = getattr(table, "bbox", None)
            if not bbox or len(bbox) != 4:
                continue
            cleaned_rows = _clean_table_rows(table.extract())
            if not _is_valid_table(cleaned_rows):
                continue
            box = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
            area = max(0.0, (box[2] - box[0]) * (box[3] - box[1]))
            candidates.append((box, area, cleaned_rows))

    elements: list[tuple[float, float, float, str, str]] = []
    table_boxes: list[tuple[float, float, float, float]] = []
    for box, _, cleaned_rows in sorted(candidates, key=lambda item: item[1], reverse=True):
        if any(_box_contained(box, kept) for kept in table_boxes):
            continue
        md = _format_cleaned_table_markdown(cleaned_rows)
        if not md:
            continue
        table_boxes.append(box)
        elements.append((box[1], box[3], box[0], "table", md))

    for block in page.get_text("blocks"):
        if len(block) < 7 or block[6] != 0:
            continue
        bx0, by0, bx1, by1 = float(block[0]), float(block[1]), float(block[2]), float(block[3])
        if table_boxes and _point_in_any_box(0.5 * (bx0 + bx1), 0.5 * (by0 + by1), table_boxes):
            continue
        raw_content = str(block[4] or "").strip()
        if not raw_content:
            continue
        if _in_margin_band(by0, by1, page_height):
            if _STANDALONE_PAGE_NUM_RE.fullmatch(raw_content):
                continue
            if margin_noise and _normalize_margin_text(raw_content) in margin_noise:
                continue
        repaired = _repair_cjk_line_wraps(raw_content)
        if repaired:
            elements.append((by0, by1, bx0, "text", repaired))

    if not elements:
        return fallback_text
    elements.sort(key=lambda item: (round(item[0], 1), round(item[2], 1)))
    assembled: list[tuple[str, float, float, str]] = []
    for by0, by1, bx0, kind, text in elements:
        if (
            assembled
            and assembled[-1][0] == "text"
            and kind == "text"
            and (by0 - assembled[-1][1]) <= 4.0
            and abs(bx0 - assembled[-1][2]) <= 4.0
            and len(assembled[-1][3].splitlines()[-1].strip()) >= 18
            and _should_join_cjk_lines(assembled[-1][3], text)
        ):
            assembled[-1] = ("text", by1, bx0, f"{assembled[-1][3].rstrip()}{text.lstrip()}")
        else:
            assembled.append((kind, by1, bx0, text))
    return "\n\n".join(text for _, _, _, text in assembled)


_MD_TABLE_SEP_RE = re.compile(r"^\|(?:\s*:?-+:?\s*\|)+\s*$")


def _parse_markdown_table_block(block: str) -> tuple[list[str], int] | None:
    """识别标准 Markdown 表格块，返回 (行列表, 列数)。"""
    lines = [line.strip() for line in block.splitlines() if line.strip()]
    if len(lines) < 3 or not lines[0].startswith("|") or not _MD_TABLE_SEP_RE.match(lines[1]):
        return None
    if not all(line.startswith("|") for line in lines):
        return None
    cols = lines[1].count("|") - 1
    if cols < 1:
        return None
    return lines, cols


def _stitch_cross_page_tables(pages: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """为跨页续表补齐前一页表头，确保每页表格切片保留完整列名语境。"""
    if len(pages) < 2:
        return pages
    stitched: list[tuple[int, str]] = list(pages)
    for idx in range(len(stitched) - 1):
        _, curr_text = stitched[idx]
        next_num, next_text = stitched[idx + 1]
        curr_blocks = [part.strip() for part in re.split(r"\n{2,}", curr_text) if part.strip()]
        next_blocks = [part.strip() for part in re.split(r"\n{2,}", next_text) if part.strip()]
        if not curr_blocks or not next_blocks:
            continue
        curr_parsed = _parse_markdown_table_block(curr_blocks[-1])
        next_parsed = _parse_markdown_table_block(next_blocks[0])
        if not curr_parsed or not next_parsed:
            continue
        curr_lines, curr_cols = curr_parsed
        next_lines, next_cols = next_parsed
        if curr_cols != next_cols:
            continue
        if next_lines[0].replace(" ", "") == curr_lines[0].replace(" ", ""):
            continue
        rebuilt_lines = [curr_lines[0], curr_lines[1], next_lines[0], *next_lines[2:]]
        next_blocks[0] = "\n".join(rebuilt_lines)
        stitched[idx + 1] = (next_num, "\n\n".join(next_blocks))
    return stitched


def extract_pdf_pages_bytes(data: bytes, enforce_limits: bool = True) -> list[tuple[int, str]]:
    """按页提取 PDF 版面文本与表格；文本层不足时回退到 OCR，并修补跨页续表与断句。

    Args:
        data: PDF 字节流。
        enforce_limits: 是否限制加密与页数上限。

    Returns:
        [(1-based 页码, 文本), ...]。
    """
    import pymupdf as fitz

    with fitz.open(stream=data, filetype="pdf") as pdf:
        if enforce_limits and (pdf.is_encrypted or len(pdf) > 200):
            raise Denied("暂不支持加密或超过 200 页的 PDF", "PARSE_LIMIT", 400)
        margin_noise = _detect_margin_noise(pdf)
        pages = [
            (i + 1, _extract_pdf_page_layout(pdf[i], margin_noise=margin_noise))
            for i in range(len(pdf))
        ]
    empty_pages = [number for number, text in pages if len(text.strip()) < OCR_PAGE_MIN_CHARS]
    if not empty_pages or not _ocr_available():
        return _stitch_cross_page_lines(_stitch_cross_page_tables(pages))
    ocr_pages = dict(_ocr_pdf_pages(data, empty_pages))
    merged = [
        (
            number,
            (ocr_pages.get(number) or "").strip() and ocr_pages[number] or text
            if number in empty_pages
            else text,
        )
        for number, text in pages
    ]
    if not any(text.strip() for _, text in merged):
        return _stitch_cross_page_lines(_stitch_cross_page_tables(pages))
    return _stitch_cross_page_lines(_stitch_cross_page_tables(merged))


def _format_docx_table_markdown(table: Any) -> str:
    """将 DOCX 表格按首行表头序列化为 Markdown 表格，并对水平合并单元格去重。"""
    rows: list[list[str]] = []
    for row in table.rows:
        seen_tc: set[int] = set()
        cells: list[str] = []
        for cell in row.cells:
            tc_id = id(cell._tc)
            if tc_id in seen_tc:
                continue
            seen_tc.add(tc_id)
            cells.append(" ".join(cell.text.split()).replace("|", "\\|"))
        if any(cells):
            rows.append(cells)
    return _format_cleaned_table_markdown(rows)


def extract_docx_text_bytes(data: bytes) -> str:
    """按 XML 正文自然顺序提取 DOCX 段落、页眉/页脚与 Markdown 表格。"""
    from docx import Document
    from docx.oxml.table import CT_Tbl
    from docx.oxml.text.paragraph import CT_P
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    doc = Document(io.BytesIO(data))
    parts: list[str] = []
    for section in doc.sections:
        parts.extend(p.text.strip() for p in section.header.paragraphs if p.text.strip())
    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            text = Paragraph(child, doc).text.strip()
            if text:
                parts.append(text)
        elif isinstance(child, CT_Tbl):
            md_table = _format_docx_table_markdown(Table(child, doc))
            if md_table:
                parts.append(md_table)
    for section in doc.sections:
        parts.extend(p.text.strip() for p in section.footer.paragraphs if p.text.strip())
    return "\n\n".join(x for x in parts if x.strip())


def parse(data: bytes, mime: str) -> tuple[str, list[tuple[int, str]]]:
    """解析上传文档字节流为 (合并正文, 按页列表)。"""
    if mime == "application/pdf":
        pages = extract_pdf_pages_bytes(data, enforce_limits=True)
    elif mime == "text/markdown":
        text = data.decode("utf-8").lstrip("\ufeff")
        pages = [(0, text)]
    elif "wordprocessingml" in mime:
        pages = [(0, extract_docx_text_bytes(data))]
    else:
        raise Denied("不支持的文档格式", "UPLOAD_FORMAT", 400)
    body = "\n\n".join(text for _, text in pages)
    if not body.strip() or len(body) > 200000:
        raise Denied("未提取到可读文本或内容超过限制", "PARSE_LIMIT", 400)
    return body, pages


def _chunk_limits() -> tuple[int, int]:
    """从运行时配置读取切片 token 预算与重叠；无库环境回落 Config 默认值。"""
    from taozhi.config import Config, load_config

    try:
        cfg = load_config()
        return max(64, int(cfg.chunk_max_tokens)), max(0, int(cfg.chunk_overlap_tokens))
    except Exception:
        return int(Config.chunk_max_tokens), int(Config.chunk_overlap_tokens)


def split(
    pages: list[tuple[int, str]],
    doc_id: str,
    version: int,
    max_tokens: int | None = None,
    overlap_tokens: int | None = None,
    context_header: str = "",
) -> list[dict]:
    """读取切片配置并委托给基于 tiktoken 与文本切分框架的 StructureAwareChunker。"""
    default_tokens, default_overlap = _chunk_limits()
    limit = max(64, max_tokens if max_tokens is not None else default_tokens)
    overlap_budget = max(
        0, min(limit // 2, overlap_tokens if overlap_tokens is not None else default_overlap)
    )
    specs = StructureAwareChunker().split(
        pages,
        doc_id,
        version,
        max_tokens=limit,
        overlap_tokens=overlap_budget,
        context_header=context_header,
    )
    return [
        {"id": spec.chunk_id, "ordinal": spec.ordinal, "page": spec.page, "text": spec.text}
        for spec in specs
    ]
