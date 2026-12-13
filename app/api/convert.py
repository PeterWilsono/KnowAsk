"""转格式接口：信息 / 开转 / 查进度 / 打开结果文件夹。

上传与知识库那条链路分开：这里转完就删临时件，产出落到安装目录的「转格式」。
"""
from __future__ import annotations

import shutil
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from ..services import convert as engine
from .deps import get_settings

router = APIRouter(prefix="/api/convert", tags=["convert"])

CHUNK = 1024 * 1024
MAX_FILES = 30
# 单份文件上限：和知识库同一个闸门（默认 500MB），转换本身另算
MAX_BYTES = 500 * 1024 * 1024


def _safe_stem(name: str) -> str:
    """只留文件名，去掉路径与非法字符，防止 ../../ 这类花样。"""
    base = Path(name.replace("\\", "/")).name
    for ch in '<>:"/\\|?*\x00-\x1f':
        base = base.replace(ch, "_")
    return base.strip() or "未命名"


@router.get("/info")
def convert_info(settings=Depends(get_settings)):
    info = engine.info()
    info["output_dir"] = str(settings.convert_dir)
    info["max_files"] = MAX_FILES
    return info


@router.post("/run")
async def convert_run(
    target: str = Form(...),
    files: list[UploadFile] = File(...),
    settings=Depends(get_settings),
):
    if target not in engine.TARGETS:
        raise HTTPException(400, f"不支持转成 {target}")
    if not files:
        raise HTTPException(400, "没有收到文件")
    if len(files) > MAX_FILES:
        raise HTTPException(400, f"一次最多 {MAX_FILES} 个文件")

    tmp_dir = settings.convert_tmp_dir
    saved: list[tuple[str, Path]] = []
    try:
        for upload in files:
            name = _safe_stem(upload.filename or "未命名")
            if not engine.kind_of(name):
                raise HTTPException(400, f"「{name}」这种格式还不支持")
            tmp_path = tmp_dir / f"{uuid.uuid4().hex[:8]}_{name}"
            size = 0
            with open(tmp_path, "wb") as fh:
                while True:
                    chunk = await upload.read(CHUNK)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > MAX_BYTES:
                        fh.close()
                        tmp_path.unlink(missing_ok=True)
                        raise HTTPException(400, f"「{name}」超过 500MB")
                    fh.write(chunk)
            if size == 0:
                tmp_path.unlink(missing_ok=True)
                raise HTTPException(400, f"「{name}」是空文件")
            saved.append((name, tmp_path))

        job = await run_in_threadpool(engine.start_job, saved, target, settings.convert_dir)
        return job
    except HTTPException:
        for _, path in saved:
            path.unlink(missing_ok=True)
        raise
    except Exception:
        for _, path in saved:
            path.unlink(missing_ok=True)
        raise


@router.get("/job/{job_id}")
def convert_job(job_id: str):
    job = engine.get_job(job_id)
    if not job:
        raise HTTPException(404, "任务不存在或已过期")
    return job


class OpenIn(BaseModel):
    path: str = ""


@router.post("/open")
def convert_open(body: OpenIn, settings=Depends(get_settings)):
    """只允许打开「转格式」目录里的东西，别处一律拒绝。"""
    root = settings.convert_dir.resolve()
    if not body.path:
        target = root
    else:
        candidate = Path(body.path)
        try:
            candidate = candidate.resolve()
        except Exception:
            raise HTTPException(400, "路径不对")
        if root != candidate and root not in candidate.parents:
            raise HTTPException(403, "只能打开「转格式」文件夹里的内容")
        target = candidate
    if not target.exists():
        target = root
    engine.open_in_explorer(target)
    return {"ok": True, "path": str(target)}


@router.post("/clean")
def convert_clean(settings=Depends(get_settings)):
    """清空「转格式」里的成品（用户在界面上主动点的，不是自动删）。"""
    root = settings.convert_dir
    removed = 0
    for child in root.iterdir():
        try:
            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()
            removed += 1
        except Exception:
            pass
    return {"ok": True, "removed": removed}
