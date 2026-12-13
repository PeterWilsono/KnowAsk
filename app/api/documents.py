"""知识库管理接口：上传（可多文件、可归入分类）/ 列表 / 分类 / 改分类 / 改名 / 备注 / 打开 / 删除 / 清空。"""
from __future__ import annotations

import mimetypes
import os
import shutil
import subprocess
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from ..models import Chunk, Document
from ..services.embeddings import EmbeddingClient
from ..services.ingestion import (
    LEGACY_EXTS,
    SUPPORTED_EXTS,
    ingest_document,
    parse_path,
)
from ..services.library import (
    delete_original,
    file_path,
    move_original,
    rename_original,
    safe_name,
)
from ..services.retrieval import Retriever
from .deps import get_embedder, get_retriever, get_session, get_settings

router = APIRouter(prefix="/api/documents", tags=["documents"])

CHUNK = 1024 * 1024  # 上传按 1MB 一块往磁盘写，内存占用与文件大小无关
# 这几类文件要整份读进来才能切词/分列，没法流式，所以单独给个更低的闸门
TEXT_LIKE_EXTS = {".txt", ".md", ".markdown", ".csv"}


class UploadTooLarge(Exception):
    pass


def _doc_out(doc: Document, chunk_count: int, size: int = 0) -> dict:
    return {
        "id": doc.id,
        "name": doc.name,
        "source": doc.source,
        "category": doc.category or "",
        "note": doc.note or "",
        "chunk_count": chunk_count,
        "size": size,
        "created_at": doc.created_at.isoformat(timespec="seconds"),
    }


@router.get("")
def list_documents(session: Session = Depends(get_session), settings=Depends(get_settings)):
    rows = session.execute(
        select(Document, func.count(Chunk.id))
        .outerjoin(Chunk, Chunk.document_id == Document.id)
        .group_by(Document.id)
        .order_by(Document.id.desc())
    ).all()
    out = []
    for doc, count in rows:
        path = file_path(settings, doc.category or "", doc.name)
        try:
            size = path.stat().st_size if path.exists() else 0
        except OSError:
            size = 0
        out.append(_doc_out(doc, count, size))
    return out


@router.get("/categories")
def list_categories(session: Session = Depends(get_session)):
    """现有分类 + 每类的文档数。空分类名统一返回空串，前端显示为「未分类」。"""
    rows = session.execute(
        select(Document.category, func.count(Document.id))
        .group_by(Document.category)
        .order_by(func.count(Document.id).desc())
    ).all()
    return [{"name": name or "", "count": count} for name, count in rows]


@router.get("/formats")
def supported_formats(settings=Depends(get_settings)):
    return {
        "extensions": sorted(e.lstrip(".") for e in SUPPORTED_EXTS),
        "legacy": {k.lstrip("."): v.lstrip(".") for k, v in LEGACY_EXTS.items()},
        "max_mb": settings.max_upload_mb,
        "max_text_mb": settings.max_text_mb,
        "max_files": settings.max_files_per_batch,
    }


async def _spool(upload: UploadFile, target: Path, limit: int) -> int:
    """把上传流分块写进临时文件，同时盯着总字节数。"""
    total = 0
    with target.open("wb") as fh:
        while True:
            block = await upload.read(CHUNK)
            if not block:
                break
            total += len(block)
            if total > limit:
                raise UploadTooLarge()
            fh.write(block)
    return total


def _ingest_file(
    factory,
    settings,
    retriever: Retriever,
    embedder: EmbeddingClient | None,
    tmp_path: Path,
    name: str,
    category: str,
):
    """解析 → 覆盖旧版 → 原件搬进知识库 → 入库 → 重建索引。

    整个函数跑在线程池里：大文件解析要几十秒，不能占着事件循环，
    否则用户在界面上点任何东西都会卡住。
    """
    text = parse_path(name, tmp_path, settings.pptx_fast_bytes)
    if not text.strip():
        raise ValueError(
            "这份文件里既没有文字层，自动识别也没读出内容。"
            "如果是整页图片的 PDF，可以把关键几页单独截图传上来（截图会自动识别）；"
            "或者换一份带文字的版本。"
        )

    with factory() as session:
        old = session.execute(select(Document).where(Document.name == name)).scalars().all()
        replaced = bool(old)
        # commit 之后 ORM 属性会过期，先把要用的字段抄下来
        stale = [(doc.category or "", doc.name) for doc in old]
        for doc in old:
            session.delete(doc)
        session.commit()
        for cat, nm in stale:
            delete_original(settings, cat, nm)

        dest = file_path(settings, category, name)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            dest.unlink()
        shutil.move(str(tmp_path), str(dest))
        try:
            doc = ingest_document(
                session, settings, name, text, "上传", embedder, category, raw=None
            )
        except Exception:
            dest.unlink(missing_ok=True)
            session.rollback()
            raise
        retriever.refresh(session)
        result_id = doc.id
        result = {
            "ok": True,
            "id": doc.id,
            "name": name,
            "category": category,
            "chunk_count": len(doc.chunks),
            "replaced": replaced,
        }
    # 入库完就在后台读一遍，用户切到「解读」页时已经有话说；
    # 放在 session 关掉之后，避免长连接把入库这条路堵住
    try:
        from ..services.digest import enqueue

        enqueue(factory, settings, [result_id])
    except Exception:  # noqa: BLE001 - 解读失败不该影响入库结果
        pass
    return result


@router.post("")
async def upload_documents(
    request: Request,
    files: list[UploadFile] = File(default=[]),
    file: UploadFile | None = File(default=None),
    category: str = Form(default=""),
    settings=Depends(get_settings),
    embedder: EmbeddingClient = Depends(get_embedder),
    retriever: Retriever = Depends(get_retriever),
):
    """一次可传多个文件，归入同一个分类；逐个处理，单个失败不影响其他文件。

    同名文件按「新版本覆盖旧版本」处理——资料改版频繁，
    留着旧版会让检索同时命中和矛盾内容。

    大文件链路：流式落盘 → 线程池解析 → 原件直接搬进「知识库/分类/」。
    全程不把整份文件读进内存，几百 MB 的 PPT 也能进来。
    """
    factory = request.app.state.session_factory
    batch = list(files) + ([file] if file is not None else [])
    if not batch:
        raise HTTPException(400, "没有收到文件")
    if len(batch) > settings.max_files_per_batch:
        raise HTTPException(400, f"一次最多 {settings.max_files_per_batch} 个文件")

    category = (category or "").strip()[:64]
    limit = settings.max_upload_bytes
    tmp_dir = settings.upload_tmp_dir
    tmp_dir.mkdir(parents=True, exist_ok=True)

    results: list[dict] = []
    for item in batch:
        name = item.filename or "未命名"
        ext = ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""
        if ext in LEGACY_EXTS:
            results.append(
                {
                    "ok": False,
                    "name": name,
                    "error": f"暂不支持老格式 {ext}，请另存为 .{LEGACY_EXTS[ext]} 再传",
                }
            )
            continue
        if ext not in SUPPORTED_EXTS:
            results.append({"ok": False, "name": name, "error": f"不支持的文件类型：{ext}"})
            continue

        tmp = tmp_dir / f"{uuid.uuid4().hex}{ext}"
        try:
            size = await _spool(item, tmp, limit)
        except UploadTooLarge:
            tmp.unlink(missing_ok=True)
            results.append(
                {
                    "ok": False,
                    "name": name,
                    "error": f"超过 {settings.max_upload_mb}MB 上限（可在设置里调大）",
                }
            )
            continue
        except OSError as exc:
            tmp.unlink(missing_ok=True)
            results.append(
                {"ok": False, "name": name, "error": f"写入磁盘失败，空间可能不够：{exc}"}
            )
            continue

        if size == 0:
            tmp.unlink(missing_ok=True)
            results.append({"ok": False, "name": name, "error": "空文件"})
            continue

        if ext in TEXT_LIKE_EXTS and size > settings.max_text_bytes:
            tmp.unlink(missing_ok=True)
            results.append(
                {
                    "ok": False,
                    "name": name,
                    "error": (
                        f"纯文本/CSV 超过 {settings.max_text_mb}MB 就不建议整份入库了——"
                        "拆成几份再传，或者存成 Excel 再传。PPT、Word、PDF 没有这个限制。"
                    ),
                }
            )
            continue

        try:
            result = await run_in_threadpool(
                _ingest_file, factory, settings, retriever, embedder, tmp, name, category
            )
            results.append(result)
        except ValueError as exc:
            results.append({"ok": False, "name": name, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001 - 单个文件损坏不应拖垮整批
            results.append({"ok": False, "name": name, "error": f"解析失败：{exc}"})
        finally:
            tmp.unlink(missing_ok=True)

    return {
        "items": results,
        "ok_count": sum(1 for r in results if r["ok"]),
        "fail_count": sum(1 for r in results if not r["ok"]),
    }


class DocumentPatch(BaseModel):
    """只改传上来的那几项：分类、显示名、备注互不影响。"""

    category: str | None = None
    name: str | None = None
    note: str | None = None


@router.patch("/{doc_id}")
def update_document(
    doc_id: int,
    body: DocumentPatch,
    session: Session = Depends(get_session),
    settings=Depends(get_settings),
    retriever: Retriever = Depends(get_retriever),
):
    """改分类 / 改名 / 写备注。

    改名有两条讲究：一是扩展名得留着（用户只改主名时自动补回原后缀，
    否则双击打不开）；二是全局不许重名（上传时也是按名字覆盖的，
    重名会让「覆盖旧版」的逻辑分不清是谁）。
    """
    doc = session.get(Document, doc_id)
    if doc is None:
        raise HTTPException(404, "文档不存在")

    old_name = doc.name
    old_cat = doc.category or ""
    renamed = False

    if body.name is not None:
        new_name = safe_name(body.name.strip())[:200]
        if not new_name:
            raise HTTPException(400, "名字不能为空")
        suffix = Path(old_name).suffix
        if suffix and not Path(new_name).suffix:
            new_name += suffix
        if new_name != old_name:
            dup = session.execute(
                select(Document).where(Document.name == new_name, Document.id != doc_id)
            ).scalars().first()
            if dup is not None:
                raise HTTPException(409, f"已经有一份叫「{new_name}」的资料了")
            doc.name = new_name
            renamed = True

    new_cat = old_cat
    if body.category is not None:
        new_cat = (body.category or "").strip()[:64]

    if body.note is not None:
        doc.note = body.note.strip()[:500]

    if new_cat != old_cat:
        doc.category = new_cat
        session.execute(
            update(Chunk).where(Chunk.document_id == doc_id).values(category=new_cat)
        )

    session.commit()

    # 磁盘上的原件跟着走：先改名，再挪分类，两步都基于已更新的名字
    if renamed:
        rename_original(settings, old_cat, old_name, doc.name)
    if new_cat != old_cat:
        move_original(settings, old_cat, new_cat, doc.name)

    retriever.refresh(session)
    return {
        "id": doc_id,
        "name": doc.name,
        "category": new_cat,
        "note": doc.note or "",
        "renamed": renamed,
    }


def _original_of(doc: Document, settings) -> Path:
    path = file_path(settings, doc.category or "", doc.name)
    if not path.exists():
        raise HTTPException(
            404,
            "原件不在知识库里了（可能被手动删掉或移动过）。"
            "检索用的文字还在，可以正常提问，只是打不开文件。",
        )
    return path


@router.post("/{doc_id}/open")
def open_document(
    doc_id: int,
    session: Session = Depends(get_session),
    settings=Depends(get_settings),
):
    """用电脑上装了 Word / WPS / PDF 阅读器的那个程序把原件打开。

    这是本机应用，用户点文件名就是想看文件，不是想看网页里的转码预览。
    """
    doc = session.get(Document, doc_id)
    if doc is None:
        raise HTTPException(404, "文档不存在")
    path = _original_of(doc, settings)
    try:
        if os.name == "nt":
            os.startfile(str(path))  # noqa: S606 - 打开本机文件是本意
        elif sys_platform() == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
    except OSError as exc:
        raise HTTPException(500, f"打不开：{exc}") from exc
    return {"opened": path.name}


def sys_platform() -> str:
    import sys

    return sys.platform


@router.get("/{doc_id}/file")
def download_document(
    doc_id: int,
    session: Session = Depends(get_session),
    settings=Depends(get_settings),
):
    """原件本身。前端在"系统程序打开失败"时退回到这里（浏览器内预览或下载）。"""
    doc = session.get(Document, doc_id)
    if doc is None:
        raise HTTPException(404, "文档不存在")
    path = _original_of(doc, settings)
    media = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return FileResponse(path, media_type=media, filename=doc.name)


@router.post("/seed")
def load_seeds(
    session: Session = Depends(get_session),
    settings=Depends(get_settings),
    embedder: EmbeddingClient = Depends(get_embedder),
    retriever: Retriever = Depends(get_retriever),
):
    """把 data/seeds 下的示例文档载入知识库（按文件名去重）。

    通用版发布包里 `data/seeds` 是空的：不带任何领域语料，
    用户上传自己的资料即可。测试夹具在 tests/fixtures。
    """
    seeds_dir = settings.seeds_dir
    if not seeds_dir.exists():
        return {"loaded": []}
    existing = {name for (name,) in session.execute(select(Document.name)).all()}
    loaded = []
    for path in sorted(seeds_dir.glob("*.md")):
        if path.name in existing:
            continue
        text = path.read_text(encoding="utf-8")
        doc = ingest_document(session, settings, path.name, text, "示例", embedder, "示例")
        loaded.append(doc.name)
    if loaded:
        retriever.refresh(session)
    return {"loaded": loaded}


@router.delete("/{doc_id}")
def delete_document(
    doc_id: int,
    session: Session = Depends(get_session),
    settings=Depends(get_settings),
    retriever: Retriever = Depends(get_retriever),
):
    doc = session.get(Document, doc_id)
    if doc is None:
        raise HTTPException(404, "文档不存在")
    name = doc.name
    category = doc.category or ""
    session.delete(doc)
    session.commit()
    delete_original(settings, category, name)
    retriever.refresh(session)
    return {"deleted": doc_id, "name": name}


@router.delete("")
def clear_documents(
    session: Session = Depends(get_session),
    settings=Depends(get_settings),
    retriever: Retriever = Depends(get_retriever),
):
    """清空知识库（前端有二次确认）。磁盘上的原件一并移除，分类目录保留为空。"""
    docs = session.query(Document).all()
    count = len(docs)
    # 先记下文件名：commit 之后 ORM 属性会过期，再读就报错
    targets = [(doc.category or "", doc.name) for doc in docs]
    for doc in docs:
        session.delete(doc)  # 走 ORM 级联，分块一并删除，避免留下孤儿块
    session.commit()
    for category, name in targets:
        delete_original(settings, category, name)
    retriever.refresh(session)
    return {"deleted": count}
