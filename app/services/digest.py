"""资料解读：把一份资料读一遍，压成「一句话 + 要点 + 标签 + 骨架 + 能问的问题」。

和检索是两条并行链路，互不打扰：
- 问答只拿原文段落（见 rag.build_messages），摘要永远不进回答的参考资料；
- 摘要只用来生成「解读」页的卡片和主界面那三个问题。

为什么这么做：把每份资料的摘要都塞进问答上下文，几十份资料就把窗口占满，
模型见到"摘要 + 原文"两套说法还容易自己编。分开之后，摘要再怎么长都不影响作答。
"""
from __future__ import annotations

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import Chunk, DocDigest, Document
from .llm import LLMClient

# 送进模型的抽样上限。4000 字足够看清一份制度/报告的骨架，
# 又不会因为一份长文档把账单顶上去（一份 PDF 只读一次，之后走缓存）。
MAX_SAMPLE = 4000
MAX_PARALLEL = 2          # 同时最多读两份：再多就是在跟问答抢带宽
KINDS = ("制度流程", "产品资料", "报告方案", "数据表格", "演示文稿", "文学创作", "通用资料")

_TAG_CLEAN = re.compile(r"[^\w\u4e00-\u9fff·\-]")
_SECTION_TAG = re.compile(r"^【[^】]*】\s*")
_PAGE_ONLY = re.compile(r"^(第\s*\d+\s*页|page\s*\d+|p\.?\s*\d+)$", re.I)


def _clean(text: str) -> str:
    """去掉入库时加的「主题·章节」前缀，摘要里不需要这层包装。"""
    text = _SECTION_TAG.sub("", text or "")
    return re.sub(r"[ \t]+", " ", text).strip()


def _sig(doc: Document, text: str) -> str:
    """内容指纹：名字 + 长度 + 头尾各 200 字，改了内容就该重新解读。"""
    import hashlib

    raw = f"{doc.name}|{len(text)}|{text[:200]}|{text[-200:]}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:32]


def _chunks(session: Session, doc_id: int) -> list[Chunk]:
    return list(
        session.execute(
            select(Chunk).where(Chunk.document_id == doc_id).order_by(Chunk.seq)
        ).scalars()
    )


def build_sample(chunks: list[Chunk]) -> tuple[str, str]:
    """从已入库的分块里取一份抽样，返回 (抽样正文, 章节骨架)。

    直接用分块而不是重新解析文件：扫描件已经在入库时认过字，
    再解一次要多花几十秒，还可能因为 OCR 波动得到不一样的字。
    """
    bodies = [_clean(c.text) for c in chunks]
    full = "\n\n".join(b for b in bodies if b)
    heads: list[str] = []
    for c in chunks:
        name = (c.section or "").strip()
        if not name or name in heads:
            continue
        if name in {"正文", "全文", "内容"} or _PAGE_ONLY.match(name):
            continue
        if len(name) > 24:
            continue
        heads.append(name)
        if len(heads) >= 16:
            break
    if len(heads) < 3:
        # PPT/PDF 的 section 只是"第 N 页"，对"讲什么"没有信息量。
        # 退一步拿每块的第一行当小标题——幻灯片的标题、报告的小节名都在那儿。
        for c, body in zip(chunks, bodies):
            line = (body.split("\n", 1)[0] or "").strip()
            line = re.sub(r"^[#\s·•\-]+", "", line).strip("：:。 ")
            if not (4 <= len(line) <= 24) or line in heads or _PAGE_ONLY.match(line):
                continue
            heads.append(line)
            if len(heads) >= 12:
                break
    outline = " · ".join(heads)

    if len(full) <= MAX_SAMPLE:
        return full, outline

    head = full[: int(MAX_SAMPLE * 0.5)]
    tail = full[-int(MAX_SAMPLE * 0.22):]
    # 中间按等距抽三段，避免只看到开头结尾（报告常常结论在中间）
    mid_budget = MAX_SAMPLE - len(head) - len(tail)
    step = max(len(full) // 4, 1)
    mids = []
    for i in (1, 2, 3):
        start = step * i
        piece = full[start:start + mid_budget // 3]
        if piece.strip():
            mids.append(f"（跳过 {start} 字）\n{piece}")
    return "\n".join([head, *mids, "（结尾）\n" + tail]), outline


def _fallback(name: str, text: str, outline: str, chunks: list[Chunk]) -> dict:
    """没配大模型、或模型调用失败时的本地版：只做不编造的机械概括。

    宁可用"节标题 + 开头那句"凑一份朴素摘要，也不让页面空着或写假话。
    """
    first = ""
    for line in text.splitlines():
        line = line.strip()
        if len(line) >= 8 and not line.startswith(("|", "---", "#")):
            first = line
            break
    one = first[:60] if first else f"《{name}》，共 {len(text)} 字"
    points = []
    if outline:
        points.append("章节：" + "、".join(outline.split(" · ")[:4]))
    for c in chunks[:3]:
        body = _clean(c.text).replace("\n", " ")
        if body:
            points.append(body[:34] + ("…" if len(body) > 34 else ""))
    tags = []
    for c in chunks[:12]:
        name_tag = (c.section or "").strip()
        if name_tag and 2 <= len(name_tag) <= 6 and name_tag not in tags:
            tags.append(name_tag)
        if len(tags) >= 4:
            break
    # 关键数字：本地版只做"抄原句"，凡是带数字又不太长的句子才收，绝不自己算
    facts = []
    for body in (b for c in chunks[:8] for b in _clean(c.text).splitlines()):
        line = body.strip()
        if 6 <= len(line) <= 30 and re.search(r"\d", line) and line not in facts:
            facts.append(line)
        if len(facts) >= 4:
            break
    return {
        "one_liner": one,
        "kind": _guess_kind(name, text),
        "detail": " ".join(_clean(c.text).replace("\n", " ")[:120] for c in chunks[:3]).strip(),
        "points": points[:4],
        "facts": facts,
        "tags": tags,
        "outline": outline.split(" · ") if outline else [],
        "questions": [],
        "local": True,
    }


def _guess_kind(name: str, text: str) -> str:
    ext = Path(name).suffix.lower()
    if ext in {".xlsx", ".xlsm", ".csv"}:
        return "数据表格"
    if ext == ".pptx":
        return "演示文稿"
    if ext in {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"}:
        return "通用资料"
    keyword = {
        "制度流程": ("制度", "办法", "规定", "流程", "细则", "规范", "守则", "审批"),
        "产品资料": ("说明书", "参数", "规格", "型号", "配置", "产品"),
        "报告方案": ("报告", "方案", "总结", "计划", "复盘", "分析"),
        "文学创作": ("小说", "正文", "章节", "他说", "她说"),
    }
    for kind, words in keyword.items():
        if any(w in name or w in text[:600] for w in words):
            return kind
    return "通用资料"


_PROMPT = """你是资料管理员。下面是一份资料的抽样内容，请如实概括，只写原文能支撑的东西。

只输出一个 JSON 对象，不要解释、不要 markdown 代码块。字段如下：
"one_liner": 40 字以内，说清这份资料是什么、给谁用、解决什么问题
"kind": 从「制度流程 / 产品资料 / 报告方案 / 数据表格 / 演示文稿 / 文学创作 / 通用资料」里选一个
"points": 3~5 条，每条 40 字以内。每条必须是一个"硬信息"：具体数字、金额、剂量、周期、责任方、判断标准、结论。像"是处方药""需遵医嘱""内容全面"这种放之四海皆准的空话一律不要。
"detail": 2~4 段，每段 60~140 字，段与段之间用 \\n\\n 分隔。第一段：这份东西到底在讲什么、覆盖哪几块；第二段：最关键的结论或数据是什么（照抄原文的数字）；第三段（可选）：读它的人该怎么做、有什么条件或例外。写成正常句子，不要用小标题、不要用项目符号。
"facts": 3~6 条关键数字或参数，每条 24 字以内，只写能在原文里找到的（例如"每盒 50mg，137 元"、"疗程 7~14 天"）。找不到就给 []。
"tags": 3~6 个关键词，每个 2~6 字，能让人一眼看出主题
"outline": 资料自带的章节或页面标题，按原顺序，最多 12 条；原件没有小标题就给 []
"questions": 5 条读者看完这份资料最可能问的问题，每条 25 字以内，必须能靠原文回答，问得越具体越好

规矩：原文没写的不要补；数字、日期、名称照抄；抽样之间有跳跃，别把断开的段落当连续内容。
"""


def _parse_json(text: str) -> dict:
    """模型偶尔会带 ```json 或前后废话，取第一个 { 到最后一个 } 兜住。"""
    body = (text or "").strip()
    body = re.sub(r"^```(?:json)?|```$", "", body, flags=re.M).strip()
    start, end = body.find("{"), body.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型没有按 JSON 返回")
    return json.loads(body[start:end + 1])


def _clamp_list(value, limit: int, max_len: int, tight: bool = False) -> list[str]:
    """收口模型给的列表：去重、限长、限量。

    tight=True 只给标签用：标签是"一眼能扫到的字"，空格和标点都算噪音；
    条目和问题要保留原样的空格与数字，否则"市内 80 元"会被压成"市内80元"。
    """
    if isinstance(value, str):
        value = [v for v in re.split(r"[、,，;；\n]", value)]
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value:
        text = str(item).strip().strip("-•· ")
        if tight:
            text = _TAG_CLEAN.sub("", text)
        if not text or text in out:
            continue
        out.append(text[:max_len])
        if len(out) >= limit:
            break
    return out


def _normalize(raw: dict) -> dict:
    one = str(raw.get("one_liner") or "").strip().replace("\n", " ")
    kind = str(raw.get("kind") or "").strip()
    if kind not in KINDS:
        kind = "通用资料"
    detail = str(raw.get("detail") or "")
    if isinstance(raw.get("detail"), list):
        detail = "\n\n".join(str(d) for d in raw["detail"])
    detail = detail.replace("\r", "")
    detail = re.sub(r"^[ \t]*[-*•]\s*", "", detail, flags=re.M)   # 模型爱加项目符号，这里去掉
    detail = re.sub(r"\n{3,}", "\n\n", detail).strip()
    return {
        "one_liner": one[:90],
        "kind": kind,
        "detail": detail[:900],
        "points": _clamp_list(raw.get("points"), 5, 60),
        "facts": _clamp_list(raw.get("facts"), 6, 30),
        "tags": _clamp_list(raw.get("tags"), 6, 10, tight=True),
        "outline": _clamp_list(raw.get("outline"), 12, 30),
        "questions": _clamp_list(raw.get("questions"), 5, 40),
        "local": False,
    }


def _ask_model(llm: LLMClient, name: str, category: str, note: str,
               sample: str, outline: str, chars: int) -> dict:
    meta = [f"文件名：{name}"]
    if category:
        meta.append(f"分类：{category}")
    if note:
        meta.append(f"用户备注：{note}")
    meta.append(f"正文约 {chars} 字" + (f"；原有小标题：{outline}" if outline else ""))
    user = "\n".join(meta) + "\n\n【抽样内容】\n" + sample
    text = llm.complete(
        [{"role": "system", "content": _PROMPT}, {"role": "user", "content": user}],
        max_tokens=1200,
        temperature=0.2,
    )
    return _normalize(_parse_json(text))


def parse_document(session: Session, settings: Settings, doc: Document,
                   llm: LLMClient | None = None, force: bool = False) -> DocDigest:
    """同步读一份资料并落库。force=False 时内容没变就直接返回旧摘要。"""
    chunks = _chunks(session, doc.id)
    sample, outline = build_sample(chunks)
    if not sample.strip():
        raise ValueError("这份资料没有可读的正文")

    sig = _sig(doc, sample)
    row = doc.digest or session.execute(
        select(DocDigest).where(DocDigest.document_id == doc.id)
    ).scalars().first()
    if row is None:
        row = DocDigest(document_id=doc.id)
        session.add(row)
    elif not force and row.status == "ok" and row.sig == sig:
        return row

    row.status = "running"
    row.error = ""
    session.commit()

    llm = llm or LLMClient(settings)
    started = time.perf_counter()
    try:
        if settings.mock_llm:
            data = _fallback(doc.name, sample, outline, chunks)
        else:
            try:
                data = _ask_model(llm, doc.name, doc.category or "", doc.note or "",
                                  sample, outline, len(sample))
            except Exception as exc:  # noqa: BLE001 - 模型不行就退本地，别让页面空着
                data = _fallback(doc.name, sample, outline, chunks)
                data["note_error"] = f"模型没读成（{exc}），先给一版本地摘要"
        if not data.get("one_liner"):
            raise ValueError("摘要内容为空")
        row.status = "ok"
        row.one_liner = data["one_liner"]
        row.detail = data.get("detail") or ""
        row.kind = data.get("kind") or "通用资料"
        row.points = json.dumps(data.get("points") or [], ensure_ascii=False)
        row.facts = json.dumps(data.get("facts") or [], ensure_ascii=False)
        row.tags = json.dumps(data.get("tags") or [], ensure_ascii=False)
        row.outline = json.dumps(data.get("outline") or [], ensure_ascii=False)
        row.questions = json.dumps(data.get("questions") or [], ensure_ascii=False)
        row.chars = len(sample)
        row.seconds = round(time.perf_counter() - started, 2)
        row.model = "本机规则" if settings.mock_llm else settings.llm_model
        row.sig = sig
        row.error = data.get("note_error", "")
        row.parsed_at = datetime.now()
    except Exception as exc:  # noqa: BLE001
        row.status = "fail"
        row.error = str(exc)[:200]
        row.parsed_at = datetime.now()
    session.commit()
    return row


# ---------------------------------------------------------------- 后台队列
_POOL = ThreadPoolExecutor(max_workers=MAX_PARALLEL, thread_name_prefix="digest")
_LOCK = threading.Lock()
_QUEUED: set[int] = set()


def _run_one(factory, settings: Settings, doc_id: int) -> None:
    try:
        with factory() as session:
            doc = session.get(Document, doc_id)
            if doc is None:
                return
            parse_document(session, settings, doc, force=True)
    except Exception:  # noqa: BLE001 - 后台任务不能把进程带崩
        pass
    finally:
        with _LOCK:
            _QUEUED.discard(doc_id)


def enqueue(factory, settings: Settings, doc_ids: list[int]) -> int:
    """把要读的资料丢进后台队列；同一份正在读就跳过，不会重复烧 token。"""
    queued = 0
    for doc_id in doc_ids:
        with _LOCK:
            if doc_id in _QUEUED:
                continue
            _QUEUED.add(doc_id)
        _POOL.submit(_run_one, factory, settings, doc_id)
        queued += 1
    return queued


def busy_ids() -> set[int]:
    with _LOCK:
        return set(_QUEUED)


# ---------------------------------------------------------------- 对外读
def _jlist(raw: str) -> list:
    try:
        value = json.loads(raw or "[]")
        return value if isinstance(value, list) else []
    except ValueError:
        return []


def digest_payload(row: DocDigest | None, busy: bool = False) -> dict:
    if row is None:
        return {"status": "running" if busy else "", "one_liner": "", "kind": "",
                "detail": "", "points": [], "facts": [], "tags": [], "outline": [],
                "questions": [], "chars": 0, "seconds": 0, "model": "", "error": "",
                "parsed_at": ""}
    return {
        "status": "running" if busy else row.status,
        "one_liner": row.one_liner or "",
        "kind": row.kind or "",
        "detail": row.detail or "",
        "points": _jlist(row.points),
        "facts": _jlist(row.facts),
        "tags": _jlist(row.tags),
        "outline": _jlist(row.outline),
        "questions": _jlist(row.questions),
        "chars": row.chars or 0,
        "seconds": row.seconds or 0,
        "model": row.model or "",
        "error": row.error or "",
        "parsed_at": row.parsed_at.isoformat(timespec="seconds") if row.parsed_at else "",
    }


def kb_map(session: Session, limit: int = 10, budget: int = 900) -> list[str]:
    """给"库里都有什么"这类问题用的压缩版资料地图。

    每条一行、只到一句话为止：这是给模型"知道库里有啥"用的，
    不是让它照着摘要回答，所以宁可少给几份，也不把整段摘要搬进去。
    """
    rows = session.execute(
        select(Document, DocDigest)
        .outerjoin(DocDigest, DocDigest.document_id == Document.id)
        .order_by(Document.id.desc())
    ).all()
    lines: list[str] = []
    used = 0
    for doc, dig in rows:
        if len(lines) >= limit:
            break
        label = f"《{doc.name}》"
        if dig and dig.status == "ok" and dig.one_liner:
            text = f"{label}：{dig.one_liner}"
        else:
            continue
        if used + len(text) > budget:
            break
        lines.append(text)
        used += len(text)
    return lines


def convert_lookup(convert_dir: Path) -> dict[str, dict]:
    """扫一眼「转格式」文件夹：文件名主干 → 最近一次转换的时间与格式。

    不额外建表记流水：成品本身就是记录，用户删了成品，
    这里的时间自然也该消失，比数据库里留一条幽灵记录更诚实。
    """
    out: dict[str, dict] = {}
    if not convert_dir.exists():
        return out
    for path in convert_dir.rglob("*"):
        if not path.is_file():
            continue
        stem = path.stem.lower()
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        cur = out.get(stem)
        if cur and cur["ts"] >= mtime:
            cur["exts"].add(path.suffix.lstrip(".").upper())
            continue
        item = cur or {"ts": 0.0, "exts": set()}
        item["ts"] = mtime
        item["exts"].add(path.suffix.lstrip(".").upper())
        out[stem] = item
    return out
