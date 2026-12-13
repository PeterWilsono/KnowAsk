"""文档解析与入库：txt / md / docx / pdf / pptx / xlsx / csv / 图片 → 分块 →（可选）向量化 → 存库。

解析层只有一个原则：把不同格式压成同一种「带 ## 标题的纯文本」，
后面的分块、检索、精排就完全不用关心文件原来是 Word 还是 PPT。
- Word：段落 + 表格（表格按行拼，保留表头）
- PDF：逐页抽文字；碰到整页是图片的（扫描件、截图导出的 PDF），自动做文字识别
- PPT：一页一节，标题当章节名，正文和表格都收进来
- Excel / CSV：一个工作表一节，转成带表头的 Markdown 表，超长按行分片并重复表头
- 图片：png/jpg 这类没有文字层的文件，先本地识别成文字再入库
"""
from __future__ import annotations

import csv
import html
import io
import json
import re
import zipfile
from pathlib import Path

from sqlalchemy.orm import Session

from ..config import Settings
from ..models import Chunk, Document
from .chunking import extract_product, split_sections
from .embeddings import EmbeddingClient
from .ocr import MAX_OCR_PAGES, OcrUnavailable, image_to_text

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"}
SUPPORTED_EXTS = {
    ".txt", ".md", ".markdown", ".docx", ".pdf", ".pptx", ".xlsx", ".xlsm", ".csv",
} | IMAGE_EXTS
LEGACY_EXTS = {".doc": "docx", ".ppt": "pptx", ".xls": "xlsx"}
# 表格一片最多多少行：太小切得碎，太大超过 500 字一块
TABLE_ROWS_PER_PIECE = 15
TABLE_MAX_ROWS = 3000


def _ext_of(filename: str) -> str:
    return ("." + filename.rsplit(".", 1)[-1].lower()) if "." in filename else ""


def _cell(value) -> str:
    if value is None:
        return ""
    text = str(value).replace("\n", " ").replace("|", "／").strip()
    return text


def _md_pieces(rows: list[list[str]]) -> list[str]:
    """二维表 → 若干张 Markdown 表，每片都带表头。

    为什么要分片：一整张 200 行的表会变成一个超长块，检索时又会被当成整体，
    精度和上下文都浪费。分片后每片都能独立命中，且表头不会和数值分离。
    """
    rows = [r for r in rows if any(c for c in r)]
    if not rows:
        return []
    width = max(len(r) for r in rows)
    norm = [(r + [""] * (width - len(r)))[:width] for r in rows]
    header, body = norm[0], norm[1:]
    # 表头全是空（比如合并单元格）时补一个人造表头，避免 Markdown 表失效
    if not any(header):
        header = [f"列{i + 1}" for i in range(width)]
    sep = "|" + "|".join([" --- "] * width) + "|"
    head_line = "| " + " | ".join(header) + " |"
    if not body:
        return [head_line + "\n" + sep]
    pieces: list[str] = []
    for start in range(0, len(body), TABLE_ROWS_PER_PIECE):
        part = body[start:start + TABLE_ROWS_PER_PIECE]
        lines = [head_line, sep] + ["| " + " | ".join(r) + " |" for r in part]
        if start:
            lines.insert(0, f"（表头续，第 {start + 2} 行起）")
        pieces.append("\n".join(lines))
    return pieces


def _pptx_text(src) -> str:
    """python-pptx 路径：质量最高（真表格、备注、占位符标题），但有内存开销。"""
    from pptx import Presentation
    from pptx.enum.shapes import PP_PLACEHOLDER

    prs = Presentation(src)
    out: list[str] = []
    for idx, slide in enumerate(prs.slides, 1):
        title_shape = None
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False) and shape.text_frame.text.strip():
                if shape.is_placeholder and shape.placeholder_format.type in (
                    PP_PLACEHOLDER.TITLE,
                    PP_PLACEHOLDER.CENTER_TITLE,
                ):
                    title_shape = shape
                    break
        title = ""
        if title_shape is not None:
            title = re.sub(r"\s+", " ", title_shape.text_frame.text).strip()
        out.append(f"## 第 {idx} 页" + (f" · {title}" if title else ""))
        for shape in slide.shapes:
            if shape is title_shape:
                continue
            if getattr(shape, "has_table", False) and shape.has_table:
                rows = [[_cell(c.text) for c in row.cells] for row in shape.table.rows]
                out.extend(_md_pieces(rows))
                continue
            if getattr(shape, "has_text_frame", False):
                for para in shape.text_frame.paragraphs:
                    text = re.sub(r"\s+", " ", para.text).strip()
                    # 单字符项目符号（•、-）没有信息量
                    if text and len(text) > 1:
                        out.append(text)
        notes = ""
        try:
            if slide.has_notes_slide:
                notes = slide.notes_slide.notes_text_frame.text.strip()
        except Exception:  # noqa: BLE001 - 备注损坏不影响正文
            notes = ""
        if notes:
            out.append("备注：" + re.sub(r"\s+", " ", notes))
        out.append("")  # 页与页之间留空行，切块时天然分开
    return "\n".join(out)


def _xlsx_text(src) -> str:
    from openpyxl import load_workbook

    wb = load_workbook(src, data_only=True, read_only=True)
    out: list[str] = []
    for ws in wb.worksheets:
        out.append(f"## {ws.title}")
        rows: list[list[str]] = []
        for i, row in enumerate(ws.iter_rows(values_only=True)):
            if i >= TABLE_MAX_ROWS:
                out.append(f"（本表超过 {TABLE_MAX_ROWS} 行，后续已省略）")
                break
            rows.append([_cell(v) for v in row])
        out.extend(_md_pieces(rows))
        out.append("")
    wb.close()
    return "\n".join(out)


def _csv_text(data: bytes) -> str:
    text = None
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError("无法识别 CSV 编码（尝试过 utf-8 / gb18030）")
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = [[_cell(c) for c in row] for row in csv.reader(io.StringIO(text), dialect)]
    return "\n".join(_md_pieces(rows[:TABLE_MAX_ROWS]))


_SLIDE_RE = re.compile(r"^ppt/slides/slide(\d+)\.xml$")
_TBL_RE = re.compile(r"<a:tbl>.*?</a:tbl>", re.S)
_TR_RE = re.compile(r"<a:tr[ >].*?</a:tr>", re.S)
_TC_RE = re.compile(r"<a:tc[ >].*?</a:tc>", re.S)
_P_RE = re.compile(r"<a:p>.*?</a:p>", re.S)
_T_RE = re.compile(r"<a:t>(.*?)</a:t>", re.S)
_SP_RE = re.compile(r"<p:sp>.*?</p:sp>", re.S)


def _xml_text(fragment: str) -> str:
    # <a:br/> 是软换行，不转成空格的话前后两句会粘成一坨
    fragment = fragment.replace("<a:br/>", " ").replace("<a:br />", " ")
    return html.unescape("".join(_T_RE.findall(fragment)))


def _slide_title(xml: str) -> str:
    for sp in _SP_RE.findall(xml):
        if 'type="title"' in sp or 'type="ctrTitle"' in sp:
            title = re.sub(r"\s+", " ", _xml_text(sp)).strip()
            if title:
                return title
    return ""


def _pptx_text_zip(path) -> str:
    """大 PPT 的快路径：只解压 slide 的 XML 抽文字，跳过图片、视频、嵌入对象。

    为什么需要它：100MB 的 PPT 里通常 95% 是图片。python-pptx 会把整个包的对象
    模型搭起来，慢且吃内存；而文字全在 slideN.xml 里，直接读这几个条目就够了，
    内存只跟 XML 大小有关——大文件也能几秒入库。
    """
    out: list[str] = []
    with zipfile.ZipFile(path) as zf:
        slides = []
        for name in zf.namelist():
            m = _SLIDE_RE.match(name)
            if m:
                slides.append((int(m.group(1)), name))
        slides.sort()
        for idx, (_, name) in enumerate(slides, 1):
            xml = zf.read(name).decode("utf-8", "ignore")
            title = _slide_title(xml)
            out.append(f"## 第 {idx} 页" + (f" · {title}" if title else ""))

            # 表格先抽，再从正文里挖掉，免得同一批数字出现两遍
            for tbl in _TBL_RE.findall(xml):
                rows = []
                for tr in _TR_RE.findall(tbl):
                    cells = [
                        _cell(re.sub(r"\s+", " ", _xml_text(tc)).strip())
                        for tc in _TC_RE.findall(tr)
                    ]
                    rows.append(cells)
                out.extend(_md_pieces(rows))
            body = _TBL_RE.sub(" ", xml)

            for para in _P_RE.findall(body):
                text = re.sub(r"\s+", " ", _xml_text(para)).strip()
                if text == title:  # 标题已经在 ## 行里了，别重复一遍
                    continue
                if len(text) > 1:  # 单字符项目符号没有信息量
                    out.append(text)
            out.append("")
    return "\n".join(out)


def _docx_text(src) -> str:
    from docx import Document as DocxDocument

    doc = DocxDocument(src)
    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        rows = [[_cell(c.text) for c in row.cells] for row in table.rows]
        parts.extend(_md_pieces(rows))
    return "\n\n".join(parts)


def _image_text(src, raw: bytes | None = None) -> str:
    """图片没有文字层，先在本机识别成文字再入库。"""
    data = raw if raw is not None else _read_all(src)
    try:
        text = image_to_text(data)
    except OcrUnavailable as exc:
        raise ValueError(
            f"{exc}。这张图要先识别出文字才能检索——请重新安装完整安装包（识别组件缺失）。"
        ) from exc
    if not text.strip():
        raise ValueError("这张图里没识别出文字——可能只是纯图案，或者拍得太糊、字太小。")
    return f"## 图片文字（本机自动识别）\n{text}"


def _ocr_pdf_page(fitz_doc, index: int) -> str:
    """把 PDF 的某一页渲染成图片再识别。200 dpi 足够应付 A4 正文。"""
    pix = fitz_doc[index].get_pixmap(dpi=200)
    return image_to_text(pix.tobytes("png"))


def _pdf_text(src) -> str:
    from pypdf import PdfReader

    raw = _read_all(src)
    reader = PdfReader(io.BytesIO(raw))
    pages = [(page.extract_text() or "").strip() for page in reader.pages]
    # 正常 PDF：每页都能抽到字，行为和以前完全一样
    if all(len(re.sub(r"\s+", "", text)) >= 8 for text in pages):
        return "\n".join(pages)

    blocks: list[str] = []
    fitz_doc = None
    ocr_done = 0
    ocr_capped = 0
    ocr_failed = 0
    error = ""
    try:
        for idx, text in enumerate(pages, 1):
            if len(re.sub(r"\s+", "", text)) >= 8:
                blocks.append(f"## 第 {idx} 页\n{text}")
                continue
            if error or ocr_done >= MAX_OCR_PAGES:
                ocr_capped += 1
                continue
            if fitz_doc is None:
                import fitz

                fitz_doc = fitz.open(stream=raw, filetype="pdf")
            if idx > fitz_doc.page_count:
                ocr_failed += 1
                continue
            try:
                ocr_text = _ocr_pdf_page(fitz_doc, idx - 1)
            except OcrUnavailable as exc:
                error = str(exc)
                ocr_failed += 1
                continue
            if ocr_text.strip():
                ocr_done += 1
                blocks.append(f"## 第 {idx} 页（图片页，已自动识别）\n{ocr_text}")
            else:
                ocr_failed += 1
    finally:
        if fitz_doc is not None:
            fitz_doc.close()

    if ocr_done:
        blocks.append(f"（本文件有 {ocr_done} 页是图片，已逐页识别成文字）")
    if ocr_capped:
        blocks.append(
            f"（还有 {ocr_capped} 页是图片，超出每次自动识别上限 {MAX_OCR_PAGES} 页，未入库）"
        )
    if ocr_failed:
        reason = f"：{error}" if error else ""
        blocks.append(f"（有 {ocr_failed} 页没识别出文字，未入库{reason}）")
    return "\n\n".join(blocks)


def _read_all(src) -> bytes:
    if hasattr(src, "read"):
        return src.read()
    return Path(src).read_bytes()


def _decode_text(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("无法识别文件编码（尝试过 utf-8 / gb18030）")


def _require_supported(ext: str, filename: str) -> None:
    if ext in LEGACY_EXTS:
        raise ValueError(
            f"暂不支持老格式 {ext}。请用 Office 打开后「另存为」.{LEGACY_EXTS[ext]} 再上传。"
        )
    if ext not in SUPPORTED_EXTS:
        supported = " / ".join(sorted(e.lstrip(".") for e in SUPPORTED_EXTS))
        raise ValueError(f"不支持的文件类型：{ext or filename}（支持 {supported}）")


def _parse_source(filename: str, src, raw: bytes | None = None) -> str:
    """src 可以是路径或二进制流；raw 是已经读好的字节（文本类要用）。"""
    ext = _ext_of(filename)
    _require_supported(ext, filename)

    if ext in (".txt", ".md", ".markdown"):
        return _decode_text(raw if raw is not None else _read_all(src))
    if ext == ".csv":
        return _csv_text(raw if raw is not None else _read_all(src))
    if ext in (".xlsx", ".xlsm"):
        return _xlsx_text(src)
    if ext == ".pptx":
        return _pptx_text(src)
    if ext == ".docx":
        return _docx_text(src)
    if ext in IMAGE_EXTS:
        return _image_text(src, raw)
    return _pdf_text(src)


def parse_file(filename: str, data: bytes) -> str:
    """按扩展名解析内存里的文件内容为「带 ## 标题的纯文本」。"""
    return _parse_source(filename, io.BytesIO(data), raw=data)


def parse_path(filename: str, path, fast_pptx_bytes: int = 12 * 1024 * 1024) -> str:
    """从磁盘上的文件解析。大文件走这条路：内存占用与文件大小无关。

    PPT 超过阈值时直接读 zip 里的 slide XML，不再让 python-pptx 搭整个对象模型。
    """
    ext = _ext_of(filename)
    _require_supported(ext, filename)
    if ext == ".pptx":
        try:
            size = Path(path).stat().st_size
        except OSError:
            size = 0
        if size >= fast_pptx_bytes:
            return _pptx_text_zip(path)
    return _parse_source(filename, str(path))


def ingest_document(
    session: Session,
    settings: Settings,
    name: str,
    text: str,
    source: str = "",
    embedder: EmbeddingClient | None = None,
    category: str = "",
    raw: bytes | None = None,
) -> Document:
    """解析后的文本入库；向量化失败不阻塞入库（自动退化为关键词检索）。

    raw 有值时把原件另存到「知识库/分类/文件名」，方便用户在文件夹里看到自己的资料。
    """
    product = extract_product(name)
    category = (category or "").strip()[:64]
    pieces = split_sections(text, settings.chunk_size, settings.chunk_overlap)
    if not pieces:
        raise ValueError("文档内容为空，未入库")

    doc = Document(name=name, source=source, category=category)
    session.add(doc)
    session.flush()

    # 每块前置「主题·章节名」，让这块即使被单独取出也自带上下文
    display = [
        f"【{product}·{p.section}】\n{p.text}" if product else f"【{p.section}】\n{p.text}"
        for p in pieces
    ]
    vectors: list[list[float] | None] = [None] * len(pieces)
    if embedder is not None and embedder.enabled:
        vectors = embedder.embed_many(display)

    for i, piece in enumerate(pieces):
        vec = vectors[i] if i < len(vectors) else None
        session.add(
            Chunk(
                document_id=doc.id,
                seq=i,
                text=display[i],
                section=piece.section,
                product=product,
                category=category,
                parent_text=piece.parent,
                embedding=json.dumps(vec) if vec else None,
            )
        )
    session.commit()
    session.refresh(doc)
    if raw is not None:
        from .library import save_original

        save_original(settings, category, name, raw)
    return doc
