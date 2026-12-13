"""解读接口：读一份资料 → 卡片；给主界面挑三个问题。"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import DocDigest, Document
from ..services import digest as engine
from ..services.library import file_path
from .deps import get_session, get_settings

router = APIRouter(prefix="/api/digest", tags=["digest"])

# 一条都还没有摘要时，主界面就问这几件"一定答得出来"的事：
# 它们是关于软件本身的问题，不编造任何资料内容
DEFAULT_QUESTIONS = [
    "这份软件是怎么回答问题的？",
    "我上传的资料会被传到网上吗？",
    "都支持哪些文件格式？",
]


def _fmt(ts: float | None) -> str:
    if not ts:
        return ""
    return datetime.fromtimestamp(ts).isoformat(timespec="seconds")


@router.get("")
def list_digests(
    session: Session = Depends(get_session),
    settings=Depends(get_settings),
):
    """读取一份资料即返回：文件名、备注、分类都现读 documents 表。

    所以知识库那边改名、改备注、改分类，这里下一次刷新就是新的——
    不存第二份名字，也就没有"两边对不上"这种事。
    """
    rows = session.execute(
        select(Document, DocDigest)
        .outerjoin(DocDigest, DocDigest.document_id == Document.id)
        .order_by(Document.id.desc())
    ).all()
    busy = engine.busy_ids()
    converts = engine.convert_lookup(settings.convert_dir)

    items = []
    ready = pending = chars = 0
    for doc, dig in rows:
        path: Path = file_path(settings, doc.category or "", doc.name)
        try:
            size = path.stat().st_size if path.exists() else 0
        except OSError:
            size = 0
        payload = engine.digest_payload(dig, busy=doc.id in busy)
        if payload["status"] == "ok":
            ready += 1
            chars += payload["chars"]
        elif payload["status"] != "running":
            pending += 1
        conv = converts.get(Path(doc.name).stem.lower())
        items.append({
            "id": doc.id,
            "name": doc.name,
            "category": doc.category or "",
            "note": doc.note or "",
            "source": doc.source,
            "size": size,
            "created_at": doc.created_at.isoformat(timespec="seconds"),
            "digest": payload,
            "converted": {
                "at": _fmt(conv["ts"]) if conv else "",
                "formats": sorted(conv["exts"]) if conv else [],
            },
        })

    return {
        "items": items,
        "stats": {
            "docs": len(items),
            "ready": ready,
            "pending": pending,
            "chars": chars,
            "convert_dir": str(settings.convert_dir),
        },
        "model": "本机规则" if settings.mock_llm else settings.llm_model,
    }


class ParseIn(BaseModel):
    ids: list[int] | None = None
    mode: str = "missing"   # missing 只读没读过的 / all 全部重读 / ids 指定几份


@router.post("/parse")
def start_parse(
    body: ParseIn,
    request: Request,
    session: Session = Depends(get_session),
    settings=Depends(get_settings),
):
    if body.mode == "ids" and not body.ids:
        raise HTTPException(400, "没指定要读哪几份")
    stmt = select(Document.id)
    if body.mode == "missing":
        # 已经读好的不重读：内容没变就没有再烧一遍 token 的理由
        done = select(DocDigest.document_id).where(DocDigest.status == "ok")
        stmt = stmt.where(Document.id.not_in(done))
    elif body.mode == "ids":
        stmt = stmt.where(Document.id.in_(body.ids or []))
    doc_ids = [row for row in session.execute(stmt).scalars()]
    if not doc_ids:
        return {"queued": 0, "message": "没有需要读的资料"}
    queued = engine.enqueue(request.app.state.session_factory, settings, doc_ids)
    return {"queued": queued, "total": len(doc_ids)}


@router.post("/{doc_id}/parse")
def parse_one(
    doc_id: int,
    request: Request,
    session: Session = Depends(get_session),
    settings=Depends(get_settings),
):
    doc = session.get(Document, doc_id)
    if doc is None:
        raise HTTPException(404, "资料不存在")
    engine.enqueue(request.app.state.session_factory, settings, [doc_id])
    return {"queued": 1, "id": doc_id}


def _diverse(questions: list[str], limit: int = 3) -> list[str]:
    """挑问题时躲开"同一份资料问三遍"和换汤不换药的一句。"""
    picked: list[str] = []
    seen_docs: set[str] = set()
    for source, text in questions:
        if not text or len(text) < 6 or len(text) > 42:
            continue
        if text in picked:
            continue
        if source in seen_docs:
            continue
        if any(_similar(text, other) for other in picked):
            continue
        picked.append(text)
        seen_docs.add(source)
        if len(picked) >= limit:
            break
    return picked


def _similar(a: str, b: str) -> bool:
    """按 2 字切片比相似度：中文问句换个说法也能认出是同一个意思。"""
    def grams(s: str) -> set[str]:
        s = "".join(ch for ch in s if ch.strip())
        return {s[i:i + 2] for i in range(len(s) - 1)}

    ga, gb = grams(a), grams(b)
    if not ga or not gb:
        return False
    return len(ga & gb) / min(len(ga), len(gb)) >= 0.6


@router.get("/suggestions")
def suggestions(session: Session = Depends(get_session)):
    """主界面那三个问题：从各份资料的「可以问什么」里挑，不额外调一次模型。

    为什么不再让模型现生成：多一次调用就多一次延迟和一次编造的机会；
    解读时已经按原文出过问题，直接拿来用，既零延迟也无幻觉。
    """
    rows = session.execute(
        select(Document.name, DocDigest.questions)
        .join(DocDigest, DocDigest.document_id == Document.id)
        .where(DocDigest.status == "ok")
        .order_by(Document.id.desc())
    ).all()

    pool: list[tuple[str, str]] = []
    for name, raw in rows:
        try:
            questions = json.loads(raw or "[]")
        except ValueError:
            continue
        for q in questions if isinstance(questions, list) else []:
            pool.append((name, str(q).strip()))
    picked = _diverse(pool, 3)

    if len(picked) < 3:
        for q in DEFAULT_QUESTIONS:
            if len(picked) >= 3:
                break
            if q not in picked:
                picked.append(q)
    return {"questions": picked[:3], "from_docs": len(pool) > 0}
