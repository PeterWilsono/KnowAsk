"""文本分块：优先按文档章节切，超长章节按句子再切，块间保留重叠。

两条路径：
- split_sections：结构化切块（推荐）。按 Markdown 二~四级标题切，
  每块带 section 元数据，并保留所属整节原文（parent）用于父子块回吐。
  PDF/Word/PPT/Excel 解析时会先把标题层级补成 Markdown 标记，所以走的也是这条路。
- split_text：无标题文本的兜底切块（保留给纯 txt）。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from . import domains

_SENT_SPLIT = re.compile(r"(?<=[。！？；!?;])")
# ## 【用法用量】 / ### 3. 对 QT/QTc 的影响 —— 二级、三级标题都算章节
_HEADING = re.compile(r"^#{2,4}\s+(.+?)\s*#*\s*$")
_DOC_TITLE = re.compile(r"^#\s+")
_TABLE_ROW = re.compile(r"^\s*\|")


@dataclass
class SectionPiece:
    section: str
    text: str
    parent: str  # 该节完整原文，回答阶段交给模型


def _is_table_line(line: str) -> bool:
    return bool(_TABLE_ROW.match(line))


def _split_long(paragraph: str, size: int) -> list[str]:
    """把超长段落按句子边界切成不超过 size 的片段。"""
    if len(paragraph) <= size:
        return [paragraph]
    pieces: list[str] = []
    buf = ""
    for sent in _SENT_SPLIT.split(paragraph):
        if not sent:
            continue
        # 单句仍超长的极端情况：硬切
        while len(sent) > size:
            if buf:
                pieces.append(buf)
                buf = ""
            pieces.append(sent[:size])
            sent = sent[size:]
        if len(buf) + len(sent) > size and buf:
            pieces.append(buf)
            buf = sent
        else:
            buf += sent
    if buf:
        pieces.append(buf)
    return pieces


def split_text(text: str, size: int = 500, overlap: int = 80) -> list[str]:
    """返回 chunk 列表。空文本返回空列表；overlap 必须小于 size。"""
    text = text.replace("\r\n", "\n").strip()
    if not text:
        return []
    if overlap >= size:
        raise ValueError("chunk_overlap 必须小于 chunk_size")

    paragraphs = [p.strip() for p in re.split(r"\n\s*\n|\n(?=#)", text) if p.strip()]
    pieces: list[str] = []
    for para in paragraphs:
        pieces.extend(_split_long(para, size))

    chunks: list[str] = []
    buf = ""
    for piece in pieces:
        if buf and len(buf) + len(piece) + 1 > size:
            chunks.append(buf)
            tail = buf[-overlap:] if overlap > 0 else ""
            buf = (tail + "\n" + piece) if tail else piece
            # 重叠拼接后可能仍超长，交给下一轮循环继续切
            if len(buf) > size:
                chunks.append(buf[:size])
                buf = buf[size - overlap:] if overlap > 0 else buf[size:]
        else:
            buf = (buf + "\n" + piece) if buf else piece
    if buf.strip():
        chunks.append(buf)
    return [c.strip() for c in chunks if c.strip()]


def _clean_heading(h: str) -> str:
    h = h.strip()
    h = re.sub(r"^[【\[]|[】\]]$", "", h)
    h = re.sub(r"^\d+[.、]\s*", "", h)
    return h.strip()


def _split_paragraph_units(content: str, size: int) -> list[str]:
    """按空行切段落；含表格的段落整体保留，避免表头与数值被拆散。"""
    paras = [p.strip() for p in re.split(r"\n\s*\n", content) if p.strip()]
    units: list[str] = []
    for p in paras:
        if any(_is_table_line(line) for line in p.split("\n")):
            units.append(p)
        else:
            units.extend(_split_long(p, size))
    return units


def split_sections(text: str, size: int = 500, overlap: int = 80) -> list[SectionPiece]:
    """按 Markdown 标题切块。无标题文本整体归入「正文」一节。"""
    text = text.replace("\r\n", "\n").strip()
    if not text:
        return []
    if overlap >= size:
        raise ValueError("chunk_overlap 必须小于 chunk_size")

    buckets: list[tuple[str, list[str]]] = []
    title, buf = "正文", []
    for line in text.split("\n"):
        m = _HEADING.match(line)
        if m:
            if buf:
                buckets.append((title, buf))
            title, buf = _clean_heading(m.group(1)) or "正文", []
            continue
        if _DOC_TITLE.match(line):
            continue  # 文档大标题不进正文
        if line.lstrip().startswith(">"):
            continue  # 来源标注行不进正文
        buf.append(line)
    if buf:
        buckets.append((title, buf))

    pieces: list[SectionPiece] = []
    for sec, body in buckets:
        content = "\n".join(body).strip()
        content = re.sub(r"^-{3,}\s*$", "", content, flags=re.M).strip()
        if not content:
            continue
        units = _split_paragraph_units(content, size)
        if sum(len(u) for u in units) <= size:
            pieces.append(SectionPiece(sec, content, content))
            continue
        # 长章节：打包成不超过 size 的子块，每块的 parent 仍指向整节原文
        acc, acc_len = "", 0
        for unit in units:
            if acc_len and acc_len + len(unit) + 1 > size:
                pieces.append(SectionPiece(sec, acc.strip(), content))
                tail = acc[-overlap:] if overlap else ""
                acc = (tail + "\n" + unit) if tail else unit
                acc_len = len(acc)
            else:
                acc = (acc + "\n" + unit) if acc else unit
                acc_len = len(acc)
        if acc.strip():
            pieces.append(SectionPiece(sec, acc.strip(), content))
    return pieces


# 行业修饰词（盐根、剂型）不写死在这里：它们只在装了对应领域包时才生效，
# 通用资料的文件名只按「-」「（」切开就够了。见 domains.product_noise()。

def extract_product(name: str) -> str:
    """从文件名提取「主题」短名，用作分块前缀与主题过滤的键。

    通用资料：员工手册-2024版.md → 员工手册
    产品资料：枸橼酸示例必利片-安胃宁.md → 示例必利（盐根、剂型这些修饰会剥掉）
    """
    base = name.rsplit(".", 1)[0] if "." in name else name
    base = base.split("-")[0].split("（")[0].strip()
    # 先确认这名字本身像不像药：库里装了医药包，不代表"芯片规格书"要剥成"芯"
    if domains.name_is_pharma(name):
        prefixes, suffixes = domains.noise_for(name)
        for salt in prefixes:
            if base.startswith(salt) and len(base) > len(salt):
                base = base[len(salt):]
                break
        for form in suffixes:
            if base.endswith(form) and len(base) > len(form):
                base = base[: -len(form)]
                break
    return base.strip()