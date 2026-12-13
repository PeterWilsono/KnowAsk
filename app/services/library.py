"""知识库文件夹：库里的每份资料在磁盘上留一份原件，按分类分子目录。

为什么还要落一份原件：数据库里存的是切好的文本块，人看不懂也不好备份。
用户打开安装目录就能看到「知识库/制度/员工手册.docx」，想拷给同事、想删掉
重传，都不用进程序。数据库仍是检索的唯一来源，磁盘文件只做存档。
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

from ..config import Settings

UNCATEGORIZED_DIR = "未分类"
_BAD_CHARS = re.compile(r'[\\/:*?"<>|\r\n\t]')


def safe_name(name: str) -> str:
    """去掉文件系统不允许的字符，其余原样保留（中文、空格、括号都不动）。"""
    cleaned = _BAD_CHARS.sub("_", (name or "").strip())
    cleaned = cleaned.strip(". ")
    return cleaned or "未命名"


def safe_category(category: str) -> str:
    cleaned = _BAD_CHARS.sub("_", (category or "").strip()).strip(". ")
    return cleaned or UNCATEGORIZED_DIR


def category_dir(settings: Settings, category: str) -> Path:
    return settings.library_dir / safe_category(category)


def file_path(settings: Settings, category: str, name: str) -> Path:
    return category_dir(settings, category) / safe_name(name)


def save_original(settings: Settings, category: str, name: str, raw: bytes | None) -> Path | None:
    """把上传的原件存到对应分类目录；同名覆盖。"""
    if raw is None:
        return None
    target = file_path(settings, category, name)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        return target
    except OSError:
        # 磁盘写失败不该导致入库失败：数据库里还有文本，程序照常能用
        return None


def delete_original(settings: Settings, category: str, name: str) -> None:
    target = file_path(settings, category, name)
    try:
        target.unlink(missing_ok=True)
        # 分类目录空了就顺手收掉，别留一堆空文件夹
        parent = target.parent
        if parent != settings.library_dir and parent.exists() and not any(parent.iterdir()):
            parent.rmdir()
    except OSError:
        pass


def move_original(settings: Settings, old_category: str, new_category: str, name: str) -> None:
    src = file_path(settings, old_category, name)
    if not src.exists():
        return
    dst = file_path(settings, new_category, name)
    if src == dst:
        return
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        parent = src.parent
        if parent != settings.library_dir and parent.exists() and not any(parent.iterdir()):
            parent.rmdir()
    except OSError:
        pass


def rename_original(settings: Settings, category: str, old_name: str, new_name: str) -> bool:
    """把知识库里的原件改成新名字。改成了返回 True。

    名字里的扩展名由调用方保证：用户只改了主名时沿用原来的后缀，
    否则双击打不开——Windows 靠后缀认程序。
    """
    src = file_path(settings, category, old_name)
    if not src.exists():
        return False
    dst = file_path(settings, category, new_name)
    if src == dst:
        return True
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        src.rename(dst)
        return True
    except OSError:
        return False


def ensure_folders(settings: Settings) -> None:
    """首次启动把两个目录建好，用户打开安装目录就能看见。"""
    settings.library_dir.mkdir(parents=True, exist_ok=True)
    settings.data_dir.mkdir(parents=True, exist_ok=True)
