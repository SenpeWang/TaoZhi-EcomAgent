"""文档入库校验、MinerU/DOCX/MD 统一文本抽取与结构感知切片。"""

from __future__ import annotations

import atexit
import io
import re
import threading
import zipfile
from html.parser import HTMLParser
from typing import Any

import httpx

from taozhi.config import load_config
from taozhi.domain.errors import Denied
from taozhi.infrastructure.knowledge.chunker import StructureAwareChunker

_PARSER_LOCK = threading.Lock()
_HTTP_CLIENT: httpx.Client | None = None
_REAL_HTTPX_GET = httpx.get
_REAL_HTTPX_POST = httpx.post
_SKIP_MINERU_TYPES = frozenset({"discarded", "header", "footer", "page_number"})
_NUMERIC_INLINE_LATEX_RE = re.compile(
    r"\$\s*([+-]?(?:\s*\d)+(?:(?:\s*[.,]\s*\d+)*)?(?:\s*\\%|\s*%)?)\s*\$"
)


def _normalize_inline_numeric_latex(text: str) -> str:
    """将仅含数字与百分号的行内 LaTeX 还原为常规数值文本，保留含算符或字母的真实公式。"""
    if "$" not in text:
        return text
    return _NUMERIC_INLINE_LATEX_RE.sub(
        lambda match: "".join(match.group(1).split()).replace("\\%", "%"),
        text,
    )


def _http_client() -> httpx.Client:
    """获取复用的本地无代理 httpx 连接池。"""
    global _HTTP_CLIENT
    with _PARSER_LOCK:
        if _HTTP_CLIENT is None:
            _HTTP_CLIENT = httpx.Client(trust_env=False)
        return _HTTP_CLIENT


def _close_http_client() -> None:
    """进程退出时关闭复用的解析服务 HTTP 客户端。"""
    global _HTTP_CLIENT
    with _PARSER_LOCK:
        client, _HTTP_CLIENT = _HTTP_CLIENT, None
    if client is not None:
        try:
            client.close()
        except Exception:
            pass


atexit.register(_close_http_client)


def _do_get(url: str, *, timeout: float):
    """在测试未替换 httpx.get 时复用连接池，否则委派至 httpx.get。"""
    if httpx.get is not _REAL_HTTPX_GET:
        return httpx.get(url, timeout=timeout)
    return _http_client().get(url, timeout=timeout)


def _do_post_files(url: str, *, files: dict, data: dict, timeout: float):
    """在测试未替换 httpx.post 时复用连接池，否则委派至 httpx.post。"""
    if httpx.post is not _REAL_HTTPX_POST:
        return httpx.post(url, files=files, data=data, timeout=timeout)
    return _http_client().post(url, files=files, data=data, timeout=timeout)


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


class _TableHTMLParser(HTMLParser):
    """解析 MinerU 输出的 HTML 表格并展开 rowspan/colspan 为规则二维网格。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[str]] = []
        self._spans: dict[tuple[int, int], str] = {}
        self._in_row = False
        self._current_row: list[str] = []
        self._col_idx = 0
        self._in_cell = False
        self._buf: list[str] = []
        self._colspan = 1
        self._rowspan = 1

    @staticmethod
    def _parse_span(attrs: list[tuple[str, str | None]], name: str) -> int:
        """安全读取 HTML 合并单元格属性并钳制为至少 1。"""
        for key, value in attrs:
            if key.lower() == name and value:
                try:
                    return max(1, min(64, int(value.strip())))
                except ValueError:
                    return 1
        return 1

    def _consume_active_spans(self) -> None:
        """将当前行列位置已被上方 rowspan 占据的单元格填充进当前行。"""
        row_idx = len(self.rows)
        while (row_idx, self._col_idx) in self._spans:
            self._current_row.append(self._spans.pop((row_idx, self._col_idx)))
            self._col_idx += 1

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """记录行/单元格起始状态与跨行列数。"""
        lowered = tag.lower()
        if lowered == "tr":
            self._in_row = True
            self._current_row = []
            self._col_idx = 0
        elif lowered in {"td", "th"} and self._in_row:
            self._consume_active_spans()
            self._in_cell = True
            self._buf = []
            self._colspan = self._parse_span(attrs, "colspan")
            self._rowspan = self._parse_span(attrs, "rowspan")
        elif lowered == "br" and self._in_cell:
            self._buf.append(" ")

    def handle_data(self, data: str) -> None:
        """收集单元格内文本片段。"""
        if self._in_cell:
            self._buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        """闭合单元格或表格行并写回展开后的单元格网格。"""
        lowered = tag.lower()
        if lowered in {"td", "th"} and self._in_cell:
            text = " ".join("".join(self._buf).split())
            row_idx = len(self.rows)
            for c_off in range(self._colspan):
                cell_value = text if c_off == 0 else ""
                self._current_row.append(cell_value)
                for r_off in range(1, self._rowspan):
                    self._spans[(row_idx + r_off, self._col_idx + c_off)] = cell_value
            self._col_idx += self._colspan
            self._in_cell = False
            self._buf = []
        elif lowered == "tr" and self._in_row:
            self._consume_active_spans()
            if self._current_row:
                self.rows.append(self._current_row)
            self._in_row = False


def _html_table_to_markdown(html_text: str) -> str:
    """将 MinerU 输出的 HTML 表格（含 rowspan/colspan）转换为 Markdown 表格。"""
    raw = str(html_text or "").strip()
    if not raw:
        return ""
    if "<tr" not in raw.lower() and "<td" not in raw.lower() and "<th" not in raw.lower():
        return raw
    parser = _TableHTMLParser()
    parser.feed(raw)
    parser.close()
    return _format_cleaned_table_markdown(_clean_table_rows(parser.rows))


def _join_text_field(value: Any) -> str:
    """规范化 MinerU 字幕/脚注字段（字符串或字符串列表）。"""
    if isinstance(value, (list, tuple)):
        parts = [" ".join(str(item or "").split()) for item in value]
        return "\n".join(part for part in parts if part)
    return " ".join(str(value or "").split())


def render_mineru_content_list_pages(content_list: list[dict[str, Any]]) -> list[tuple[int, str]]:
    """将 MinerU ``content_list`` 转为按 1-based 页码分组的 Markdown 页面列表。

    Args:
        content_list: MinerU 解析产出的结构化内容块序列。

    Returns:
        ``[(1-based 页码, 页面 Markdown 文本), ...]``，按页码升序排列且保留标题层级与表格。
    """
    pages_blocks: dict[int, list[str]] = {}
    for item in content_list:
        if not isinstance(item, dict):
            continue
        block_type = str(item.get("type") or "").strip().lower()
        if block_type in _SKIP_MINERU_TYPES:
            continue
        page_idx = item.get("page_idx", 0)
        try:
            page_no = max(1, int(page_idx) + 1)
        except (TypeError, ValueError):
            page_no = 1

        rendered = ""
        if block_type == "text":
            text = str(item.get("text") or "").strip()
            if text:
                level = item.get("text_level")
                if isinstance(level, int) and level > 0:
                    rendered = f"{'#' * min(4, level)} {text}"
                else:
                    rendered = text
        elif block_type == "table":
            parts = [
                _join_text_field(item.get("table_caption")),
                _html_table_to_markdown(str(item.get("table_body") or "")),
                _join_text_field(item.get("table_footnote")),
            ]
            rendered = "\n".join(part for part in parts if part)
        elif block_type == "image":
            parts = [
                _join_text_field(item.get("image_caption")),
                _join_text_field(item.get("image_footnote")),
            ]
            rendered = "\n".join(part for part in parts if part)
        else:
            rendered = str(item.get("text") or "").strip()

        rendered = _normalize_inline_numeric_latex(rendered)
        if rendered:
            pages_blocks.setdefault(page_no, []).append(rendered)

    return [(page_no, "\n\n".join(blocks)) for page_no, blocks in sorted(pages_blocks.items())]


def parser_available(cfg: Any = None) -> bool:
    """探测 MinerU PDF 解析服务健康接口是否就绪。"""
    conf = cfg or load_config()
    url = str(conf.parser_service_url).rstrip("/") + "/health"
    try:
        resp = _do_get(url, timeout=2.0)
        if resp.status_code != 200:
            return False
        payload = resp.json()
        return payload.get("status") == "ok"
    except Exception:
        return False


def _post_mineru_parse(data: bytes) -> list[dict[str, Any]]:
    """通过 HTTP 将 PDF 字节流发送至 MinerU 解析微服务并取回 content_list。"""
    cfg = load_config()
    url = cfg.parser_service_url.rstrip("/") + "/parse/pdf"
    response = _do_post_files(
        url,
        files={"file": ("document.pdf", data, "application/pdf")},
        data={
            "backend": cfg.parser_backend,
            "lang": cfg.parser_lang,
            "formula_enable": str(cfg.parser_formula_enable).lower(),
            "table_enable": str(cfg.parser_table_enable).lower(),
        },
        timeout=float(cfg.parser_timeout),
    )
    if response.status_code == 400:
        detail = response.json().get("detail") or "PDF 无法解析或超过限制"
        raise Denied(str(detail), "PARSE_LIMIT", 400)
    response.raise_for_status()
    payload = response.json()
    return list(payload.get("content_list") or [])


def extract_pdf_pages_bytes(data: bytes) -> list[tuple[int, str]]:
    """通过 MinerU GPU 解析微服务抽取 PDF 结构化页面文本、标题层级与表格。

    Args:
        data: PDF 字节流。

    Returns:
        ``[(1-based 页码, 页面 Markdown 文本), ...]``。
    """
    content_list = _post_mineru_parse(data)
    return render_mineru_content_list_pages(content_list)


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
        pages = extract_pdf_pages_bytes(data)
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
