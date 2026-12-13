"""本地文字识别（OCR）：PP-OCRv4 移动版，ONNX Runtime 推理。

几点取舍：
- 模型随安装包一起走（约 15MB），不联网、不上传，和「资料只留在本机」的承诺一致；
- 第一次调用才加载模型（约 3 秒），之后同一进程复用，单张截图 3~6 秒；
- 定位框里出来的是一行一行的字，不是段落。这里按版面做 XY 切分重排，
  两栏、四栏卡片这种版式不会被读成「左栏第一行 + 右栏第一行」这种乱序。
"""
from __future__ import annotations

import io
import re
import threading
import time
from dataclasses import dataclass

# 超大截图先缩小：再大对识别没有帮助，只会吃内存
MAX_SIDE = 2400
# 置信度太低的框基本是图片噪声（比如照片里的反光、角标）
MIN_SCORE = 0.5
# 一页里太多OCR会卡住上传，超过这个页数就只识别前面这些
MAX_OCR_PAGES = 60

_LOCK = threading.Lock()
_STATE: dict = {"engine": None, "error": None, "load_s": 0.0, "calls": 0}


@dataclass
class Line:
    text: str
    score: float
    x0: float
    y0: float
    x1: float
    y1: float


class OcrUnavailable(RuntimeError):
    """识别引擎没装好或模型缺失时抛出，调用方要给用户一句能看懂的话。"""


def _load():
    """懒加载引擎。加载失败只记一次，后面直接报同一句错。"""
    if _STATE["engine"] is not None:
        return _STATE["engine"]
    if _STATE["error"] is not None:
        raise OcrUnavailable(_STATE["error"])
    with _LOCK:
        if _STATE["engine"] is not None:
            return _STATE["engine"]
        if _STATE["error"] is not None:
            raise OcrUnavailable(_STATE["error"])
        t0 = time.time()
        try:
            from rapidocr_onnxruntime import RapidOCR

            _STATE["engine"] = RapidOCR()
            _STATE["load_s"] = time.time() - t0
        except Exception as exc:  # 模型缺失、onnxruntime 装坏了都会落到这里
            _STATE["error"] = f"文字识别组件没加载起来：{exc}"
            raise OcrUnavailable(_STATE["error"]) from exc
    return _STATE["engine"]


def available() -> bool:
    try:
        _load()
        return True
    except OcrUnavailable:
        return False


def status() -> dict:
    """给 /api 用的自检信息，界面上要显示「识别引擎：就绪 / 没装好」。"""
    ready = _STATE["engine"] is not None
    if not ready and _STATE["error"] is None:
        ready = available()
    return {
        "ready": ready,
        "engine": "PP-OCRv4 移动版（ONNX 本地推理）",
        "error": _STATE["error"],
        "load_s": round(_STATE["load_s"], 2),
        "calls": _STATE["calls"],
    }


def _to_array(data: bytes):
    """bytes → RGB ndarray，顺便把超大图缩到 MAX_SIDE 以内。"""
    from PIL import Image
    import numpy as np

    img = Image.open(io.BytesIO(data))
    img.load()
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    if max(img.size) > MAX_SIDE:
        scale = MAX_SIDE / max(img.size)
        img = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))), Image.LANCZOS)
    if img.mode == "L":
        img = img.convert("RGB")
    return np.asarray(img)


def image_to_lines(data: bytes) -> list[Line]:
    """识别一张图，返回带坐标的行。空图或没字会返回 []。"""
    engine = _load()
    arr = _to_array(data)
    with _LOCK:  # ONNX session 并发调用容易抢内存，串行更稳
        result, _elapse = engine(arr, use_det=True, use_cls=True, use_rec=True)
    if not result:
        return []
    lines: list[Line] = []
    for box, text, score in result:
        text = _clean(text or "")
        if not text or float(score) < MIN_SCORE:
            continue
        xs = [float(p[0]) for p in box]
        ys = [float(p[1]) for p in box]
        lines.append(Line(text, float(score), min(xs), min(ys), max(xs), max(ys)))
    if lines:
        _STATE["calls"] = _STATE["calls"] + 1
    return lines


def _clean(text: str) -> str:
    text = text.replace("\u00a0", " ").replace("\u3000", " ")
    # 中文之间被塞的空格要去掉：「原 图 和 检 测 框」→「原图和检测框」
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[，。、；：！？）」』】])", "", text)
    text = re.sub(r"(?<=[（「『【])\s+(?=[\u4e00-\u9fff])", "", text)
    text = re.sub(r"[ \t]{2,}", " ", text).strip()
    return text


# ---------- 版式重排（XY 切分） ----------

def _axis_key(axis: str):
    return ("x0", "x1") if axis == "x" else ("y0", "y1")


def _gaps(items: list[Line], axis: str, min_gap: float) -> tuple[list[float], float]:
    """返回「可下刀的切点」和「最大空白」。切点取空白带的中线。"""
    k0, k1 = _axis_key(axis)
    spans = sorted((getattr(i, k0), getattr(i, k1)) for i in items)
    cuts: list[float] = []
    widest = 0.0
    end = spans[0][1]
    for start, stop in spans[1:]:
        gap = start - end
        if gap >= min_gap:
            cuts.append((end + start) / 2)
            widest = max(widest, gap)
        end = max(end, stop)
    return cuts, widest


def _split(items: list[Line], axis: str, cuts: list[float]) -> list[list[Line]]:
    k0, k1 = _axis_key(axis)
    groups: list[list[Line]] = [[] for _ in range(len(cuts) + 1)]
    for item in items:
        mid = (getattr(item, k0) + getattr(item, k1)) / 2
        idx = 0
        while idx < len(cuts) and mid > cuts[idx]:
            idx += 1
        groups[idx].append(item)
    return [g for g in groups if g]


def _median(values: list[float]) -> float:
    values = sorted(values)
    return values[len(values) // 2] if values else 0.0


def _reorder(items: list[Line], depth: int = 0) -> list[Line]:
    """递归切分版面。横向空白够宽就先切栏，否则切行 —— 四张卡片并排时
    会先分成四栏再逐栏读，不会读成「左栏一行 + 右栏一行」。"""
    if len(items) <= 1:
        return items
    if depth > 8:
        return sorted(items, key=lambda i: (round(i.y0 / (med_h * 0.6)), i.x0))

    med_h = _median([i.y1 - i.y0 for i in items]) or 1.0
    left = min(i.x0 for i in items)
    right = max(i.x1 for i in items)
    top = min(i.y0 for i in items)
    bottom = max(i.y1 for i in items)
    width = max(right - left, 1.0)
    height = max(bottom - top, 1.0)

    x_cuts, x_gap = _gaps(items, "x", max(12.0, med_h * 1.8))
    # 只在大空白处切行：正常段落行距只有 0.3~0.5 个行高，
    # 这里门槛放到 1.2，避免把「卡片标题 / 卡片说明」拆成两段互相打断
    y_cuts, y_gap = _gaps(items, "y", max(8.0, med_h * 1.2))

    # 横向空白要占到整块宽度的 12% 才算「真的分栏」，避免把一个词劈成两半
    if x_cuts and x_gap >= width * 0.12:
        parts = _split(items, "x", x_cuts)
    elif y_cuts:
        parts = _split(items, "y", y_cuts)
    elif x_cuts:
        parts = _split(items, "x", x_cuts)
    else:
        return sorted(items, key=lambda i: (round(i.y0 / (med_h * 0.6)), i.x0))

    out: list[Line] = []
    for part in parts:
        out.extend(_reorder(part, depth + 1))
    return out


def image_to_text(data: bytes) -> str:
    """识别一张图，返回按阅读顺序排好的纯文本。"""
    lines = image_to_lines(data)
    if not lines:
        return ""
    ordered = _reorder(lines)
    return "\n".join(line.text for line in ordered).strip()


def text_quality(text: str) -> float:
    """粗略估计识别结果可信度，给界面做「建议核对」提示用。

    汉字和数字占比越高越可信；全是符号说明基本没识别出东西。
    """
    if not text:
        return 0.0
    good = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff" or ch.isalnum())
    return round(good / len(text), 3)
