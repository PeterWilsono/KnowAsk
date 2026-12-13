"""转格式引擎：Word / Excel / PPT / PDF / 图片 / 纯文本 之间互转。

两条原则（用户提的"不能乱码、必须成功"）落地成代码：

1. 能用本机 Office 的，就交给 Office 自己转。
   docx→pdf、xlsx→pdf、pptx→pdf、pdf→docx 这几条，第三方库重排出来的版式
   和字体经常走形，Office 导出的是"另存为 PDF"同一条路径，保真度最高。
   没装 Office 时退 WPS（COM 接口同名），再退 LibreOffice（命令行）。
2. 转完必须验一遍，验不过就当失败。
   PDF 要能打开且有页、docx 要能读且里面有字、图片要能被解码、
   文本里不能出现替换字符（� 就是乱码的典型标志）。
   宁可报"这份没转成，原因是……"，也不能给用户一个打不开的文件。

另外所有文本类产出统一写 UTF-8 BOM：Windows 记事本、Excel 双击打开
都不会把中文认成乱码。
"""
from __future__ import annotations

import codecs
import contextlib
import csv
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path

# ---------------------------------------------------------------- 格式族

KIND_LABEL = {
    "word": "Word 文档",
    "excel": "Excel 表格",
    "ppt": "PPT 演示",
    "pdf": "PDF 文档",
    "image": "图片",
    "text": "文本",
}

KIND_BY_EXT = {
    ".doc": "word", ".docx": "word", ".docm": "word", ".rtf": "word",
    ".xls": "excel", ".xlsx": "excel", ".xlsm": "excel", ".csv": "excel",
    ".ppt": "ppt", ".pptx": "ppt", ".pptm": "ppt",
    ".pdf": "pdf",
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".bmp": "image",
    ".webp": "image", ".tif": "image", ".tiff": "image", ".gif": "image",
    ".txt": "text", ".md": "text", ".markdown": "text", ".log": "text",
}

# 目标格式：id → 中文名 / 扩展名 / 能接哪些来源
TARGETS = {
    "pdf":  {"label": "PDF", "ext": ".pdf", "accept": ("word", "excel", "ppt", "text", "image")},
    "docx": {"label": "Word", "ext": ".docx", "accept": ("pdf", "word", "text")},
    "txt":  {"label": "纯文本", "ext": ".txt", "accept": ("pdf", "word", "text", "ppt", "image")},
    "png":  {"label": "PNG 图", "ext": ".png", "accept": ("pdf", "image")},
    "jpg":  {"label": "JPG 图", "ext": ".jpg", "accept": ("pdf", "image")},
    "xlsx": {"label": "Excel", "ext": ".xlsx", "accept": ("excel",)},
    # PDF 转 PPT：不是把每页贴成图片，而是把文字抽出来重排成文本框
    # （扫描页先本机 OCR），转完能直接在 PowerPoint 里改字。
    "pptx": {"label": "PPT", "ext": ".pptx", "accept": ("pdf",)},
}

TARGET_ORDER = ["pdf", "docx", "pptx", "txt", "png", "jpg", "xlsx"]

# 判断一份文件属于哪个格式族
def kind_of(name: str) -> str | None:
    return KIND_BY_EXT.get(Path(name).suffix.lower())


def targets_for(name: str) -> list[str]:
    kind = kind_of(name)
    if not kind:
        return []
    return [t for t in TARGET_ORDER if kind in TARGETS[t]["accept"]]


class ConvertError(Exception):
    """转换失败，message 直接给用户看，要说人话。"""


# ---------------------------------------------------------------- 引擎探测

_ENGINE_CACHE: dict[str, str] | None = None


def _progid_registered(progid: str) -> bool:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, progid + r"\CLSID"):
            return True
    except Exception:
        return False


def _soffice_path() -> str | None:
    for cand in (
        shutil.which("soffice"),
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
    ):
        if cand and Path(cand).exists():
            return cand
    return None


def detect_engines() -> dict:
    """返回 {word/excel/ppt: 'Office'|'WPS'|'LibreOffice'|''}，给界面显示用。

    只查注册表，不真的启动 Office —— 打开页面不能等三秒。
    """
    global _ENGINE_CACHE
    if _ENGINE_CACHE is not None:
        return _ENGINE_CACHE

    pairs = {
        "word": ("Word.Application", "Kwps.Application"),
        "excel": ("Excel.Application", "Ket.Application"),
        "ppt": ("PowerPoint.Application", "Kwpp.Application"),
    }
    out: dict[str, str] = {}
    for kind, (office_id, wps_id) in pairs.items():
        if _progid_registered(office_id):
            out[kind] = "Microsoft Office"
        elif _progid_registered(wps_id):
            out[kind] = "WPS"
        elif _soffice_path():
            out[kind] = "LibreOffice"
        else:
            out[kind] = ""
    _ENGINE_CACHE = out
    return out


def office_ready() -> bool:
    return any(detect_engines().values())


# ---------------------------------------------------------------- COM 小工具

# Office 每个进程只起一次，整批文件共用。
# 起一次 Word 要 8~12 秒，十个文件各起一次就是两分钟——用户会以为卡死。
_TLS = threading.local()
_OFFICE_EXE = {"word": "WINWORD.EXE", "excel": "EXCEL.EXE", "ppt": "POWERPNT.EXE"}


def _pids_of(exe: str) -> set[int]:
    """用 tasklist 拿某个 exe 的进程号，只为了知道"这个 Office 是不是我们起的"。"""
    try:
        out = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {exe}", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
    except Exception:
        return set()
    pids: set[int] = set()
    for line in out.splitlines():
        parts = line.split('","')
        if len(parts) >= 2 and parts[1].strip('"').isdigit():
            pids.add(int(parts[1].strip('"')))
    return pids


def _alive(pid: int) -> bool:
    """进程还在不在。比 os.kill 安全，不会误伤。"""
    import ctypes

    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x1000, False, int(pid))  # QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        return code.value == 259  # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def _dispatch(kind: str):
    """起一个独立的 Office 进程（DispatchEx 不会抢用户正在用的那个窗口）。"""
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    progids = {
        "word": ("Word.Application", "Kwps.Application"),
        "excel": ("Excel.Application", "Ket.Application"),
        "ppt": ("PowerPoint.Application", "Kwpp.Application"),
    }[kind]
    exe = _OFFICE_EXE[kind]
    before = _pids_of(exe)
    last = None
    for progid in progids:
        try:
            app = win32com.client.DispatchEx(progid)
            break
        except Exception as exc:  # 没注册这个 ProgID，换下一个
            last = exc
            app = None
    if app is None:
        raise ConvertError(f"这台电脑上没有可用的 {KIND_LABEL[kind]} 程序（{last}）")

    # 记下"这次新起的进程号"：退出时只收拾自己那个，绝不碰用户开着的 Word
    time.sleep(0.2)
    fresh = _pids_of(exe) - before
    pid = fresh.pop() if len(fresh) == 1 else 0
    return app, pid


def _app_for(kind: str):
    """同一线程内复用同一个 Office 实例；实例挂了就重新起一个。"""
    apps = getattr(_TLS, "apps", None)
    if apps is None:
        apps = _TLS.apps = {}
    rec = apps.get(kind)
    if rec is not None:
        try:
            _ = rec["app"].Version  # 探一下还活着没
            return rec["app"]
        except Exception:
            apps.pop(kind, None)
    app, pid = _dispatch(kind)
    apps[kind] = {"app": app, "pid": pid}
    return app


def close_apps() -> None:
    """整批转完统一收尾：先 Quit，等两秒还不走就只杀我们自己起的那一个。"""
    apps = getattr(_TLS, "apps", None) or {}
    for kind, rec in list(apps.items()):
        app, pid = rec.get("app"), rec.get("pid") or 0
        try:
            left = 0
            try:
                docs = app.Documents.Count if kind == "word" else (
                    app.Workbooks.Count if kind == "excel" else app.Presentations.Count)
                left = int(docs)
            except Exception:
                left = 0
            # 自己起的进程，或者里面确实没开着任何文档，才敢让它退出
            if pid or left == 0:
                app.Quit()
        except Exception:
            pass
        if pid:
            for _ in range(20):
                if not _alive(pid):
                    break
                time.sleep(0.1)
            if _alive(pid):
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/F"],
                    capture_output=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
    try:
        _TLS.apps = {}
    except Exception:
        pass


def _quit_all_quietly() -> None:
    with contextlib.suppress(Exception):
        close_apps()


# Word 打开 PDF 时会弹一个"正在将 PDF 转换为可编辑文档"的确认框。
# 自动化里没人去点它，Word 就停在那里等，整个转换看起来像卡死。
# Office 本身留了开关 DisableConvertPdfWarning，这里临时打开、用完恢复原样，
# 不去动用户 Office 的长期设置。
_PDF_PROMPT_LOCK = threading.RLock()


def _word_registry_versions() -> list[str]:
    import winreg

    vers: list[str] = []
    try:
        cur = winreg.QueryValue(winreg.HKEY_CLASSES_ROOT, r"Word.Application\CurVer")
        if cur.startswith("Word.Application."):
            vers.append(cur.rsplit(".", 1)[1] + ".0")
    except Exception:
        pass
    for v in ("16.0", "15.0", "14.0"):
        if v not in vers:
            vers.append(v)
    return vers


def _word_option_key(version: str) -> str:
    return rf"Software\Microsoft\Office\{version}\Word\Options"


@contextlib.contextmanager
def _pdf_prompt_silenced():
    import winreg

    saved: list[tuple[str, object]] = []
    with _PDF_PROMPT_LOCK:
        for ver in _word_registry_versions():
            path = _word_option_key(ver)
            try:
                # 只改这台机器上真实存在的那一版 Office
                winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"Software\Microsoft\Office\{ver}\Word").Close()
            except FileNotFoundError:
                continue
            try:
                with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, path, 0,
                                        winreg.KEY_READ | winreg.KEY_WRITE) as k:
                    try:
                        old, _ = winreg.QueryValueEx(k, "DisableConvertPdfWarning")
                    except FileNotFoundError:
                        old = None
                    if old != 1:
                        winreg.SetValueEx(k, "DisableConvertPdfWarning", 0, winreg.REG_DWORD, 1)
                        saved.append((path, old))
            except Exception:
                continue
            break  # 只处理当前这一版
        try:
            yield
        finally:
            for path, old in saved:
                try:
                    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as k:
                        if old is None:
                            winreg.DeleteValue(k, "DisableConvertPdfWarning")
                        else:
                            winreg.SetValueEx(k, "DisableConvertPdfWarning", 0, winreg.REG_DWORD, old)
                except Exception:
                    pass


def _word_to_pdf(src: Path, dst: Path) -> None:
    app = _app_for("word")
    doc = None
    try:
        app.Visible = False
        app.DisplayAlerts = 0
        try:
            app.AutomationSecurity = 3  # 禁宏：来历不明的文件不许跑宏
        except Exception:
            pass
        doc = app.Documents.Open(
            str(src), ConfirmConversions=False, ReadOnly=True,
            AddToRecentFiles=False, Visible=False,
        )
        # ExportAsFixedFormat 比 SaveAs(17) 多两个关键开关：
        # BitmapMissingFonts=True 会把本机没有的字体直接画成图，不会变成一排方框；
        # OptimizeFor=0 按打印质量导，版式和纸上一模一样。
        try:
            doc.ExportAsFixedFormat(
                OutputFileName=str(dst),
                ExportFormat=17,          # wdExportFormatPDF
                OpenAfterExport=False,
                OptimizeFor=0,            # 按打印质量导，和"另存为 PDF"一致
                Range=0,                  # 整篇，不是某个页码范围
                Item=0,                   # 正文（不含批注、修订）
                IncludeDocProperties=True,
                KeepIRM=True,
                CreateBookmarks=1,        # 标题生成书签，长文档能跳转
                DocStructureTags=True,
                BitmapMissingFonts=True,  # 本机缺字体就画成图，绝不留一排方框
                UseISO19005_1=False,
            )
        except Exception:
            doc.SaveAs2(str(dst), FileFormat=17)  # wdFormatPDF
    finally:
        try:
            if doc is not None:
                doc.Close(SaveChanges=False)
        except Exception:
            pass


def _word_to_docx(src: Path, dst: Path) -> None:
    """pdf → docx 也走 Word：它自带 PDF 重排，比 pdf2docx 稳。"""
    with _pdf_prompt_silenced():
        app = _app_for("word")
        doc = None
        try:
            app.Visible = False
            app.DisplayAlerts = 0
            try:
                app.AutomationSecurity = 3
            except Exception:
                pass
            doc = app.Documents.Open(
                str(src), ConfirmConversions=False, ReadOnly=True,
                AddToRecentFiles=False, Visible=False,
            )
            doc.SaveAs2(str(dst), FileFormat=16)  # wdFormatXMLDocument (.docx)
        finally:
            try:
                if doc is not None:
                    doc.Close(SaveChanges=False)
            except Exception:
                pass


def _excel_to_pdf(src: Path, dst: Path) -> None:
    app = _app_for("excel")
    wb = None
    try:
        app.Visible = False
        app.DisplayAlerts = False
        wb = app.Workbooks.Open(str(src), ReadOnly=True, UpdateLinks=0)
        # 把每张表都排进 PDF：先让页面设置按内容自适应宽度
        for ws in wb.Worksheets:
            try:
                ws.PageSetup.Zoom = False
                ws.PageSetup.FitToPagesWide = 1
                ws.PageSetup.FitToPagesTall = False
            except Exception:
                pass
        wb.ExportAsFixedFormat(0, str(dst))  # 0 = xlTypePDF
    finally:
        try:
            if wb is not None:
                wb.Close(SaveChanges=False)
        except Exception:
            pass


def _excel_to_xlsx(src: Path, dst: Path) -> None:
    app = _app_for("excel")
    wb = None
    try:
        app.Visible = False
        app.DisplayAlerts = False
        wb = app.Workbooks.Open(str(src), ReadOnly=True, UpdateLinks=0)
        wb.SaveAs(str(dst), FileFormat=51)  # xlOpenXMLWorkbook
    finally:
        try:
            if wb is not None:
                wb.Close(SaveChanges=False)
        except Exception:
            pass


def _ppt_to_pdf(src: Path, dst: Path) -> None:
    app = _app_for("ppt")
    pres = None
    try:
        try:
            app.Visible = False  # PowerPoint 有时不允许隐藏，失败就算了
        except Exception:
            pass
        app.DisplayAlerts = 0
        pres = app.Presentations.Open(str(src), ReadOnly=True, WithWindow=False)
        pres.SaveAs(str(dst), 32)  # ppSaveAsPDF
    finally:
        try:
            if pres is not None:
                pres.Close()
        except Exception:
            pass


def _libreoffice_to_pdf(src: Path, dst: Path) -> None:
    exe = _soffice_path()
    if not exe:
        raise ConvertError("这台电脑上没有 Office / WPS / LibreOffice，转不了这种格式")
    outdir = dst.parent
    proc = subprocess.run(
        [exe, "--headless", "--norestore", "--convert-to", "pdf",
         "--outdir", str(outdir), str(src)],
        capture_output=True, timeout=180,
    )
    produced = outdir / (src.stem + ".pdf")
    if not produced.exists():
        raise ConvertError("LibreOffice 转换没有产出文件：" + proc.stderr.decode("utf-8", "ignore")[:200])
    if produced != dst:
        produced.replace(dst)


# ---------------------------------------------------------------- 文本编码

_TEXT_ENCODINGS = ("utf-8", "gb18030", "big5", "shift_jis")


def decode_text_file(path: Path) -> str:
    """按 BOM → utf-8 → gb18030 → big5 的顺序试，认不出来才替换。

    顺序很关键：gb18030 几乎什么字节都能解，放在 utf-8 前面会把
    UTF-8 的中文解成乱码，所以 utf-8 必须先用严格模式试一次。
    """
    raw = path.read_bytes()
    if raw.startswith(codecs.BOM_UTF8):
        return raw[len(codecs.BOM_UTF8):].decode("utf-8", "replace")
    if raw.startswith(codecs.BOM_UTF16_LE):
        return raw[2:].decode("utf-16-le", "replace")
    if raw.startswith(codecs.BOM_UTF16_BE):
        return raw[2:].decode("utf-16-be", "replace")
    for enc in _TEXT_ENCODINGS:
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def _looks_garbled(text: str) -> bool:
    """替换字符占比超过千分之一，就当这份文本是坏的。"""
    if not text:
        return False
    bad = text.count("\ufffd")
    return bad / max(len(text), 1) > 0.001


def write_text(path: Path, text: str) -> None:
    """统一 UTF-8 BOM + Windows 换行，双击打开不乱码也不挤成一行。"""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        fh.write(text)


# ---------------------------------------------------------------- 各条转换

def _docx_to_text(src: Path) -> str:
    import docx

    d = docx.Document(str(src))
    parts: list[str] = []
    for para in d.paragraphs:
        parts.append(para.text)
    for table in d.tables:
        for row in table.rows:
            cells = [c.text.strip().replace("\n", " ") for c in row.cells]
            parts.append("\t".join(cells))
        parts.append("")
    # 文本框里的字 python-docx 读不到，用底层 XML 兜一遍，别漏内容
    if not "".join(parts).strip():
        from docx.oxml.ns import qn

        texts = [t.text or "" for t in d.element.body.iter(qn("w:t"))]
        parts = [x for x in texts if x.strip()]
    return "\n".join(parts).strip()


def _pdf_to_text(src: Path) -> str:
    import pymupdf

    with pymupdf.open(str(src)) as doc:
        pages = [page.get_text("text") for page in doc]
        if all(len(p.strip()) >= 8 for p in pages):
            return "\n\n".join(p.strip("\n") for p in pages).strip()

        # 有页面是图片：逐页渲染后做本地识别，别直接告诉用户「没有文字」
        from .ocr import MAX_OCR_PAGES, OcrUnavailable, image_to_text

        out: list[str] = []
        used = 0
        failed = 0
        for idx, page in enumerate(doc, 1):
            text = pages[idx - 1].strip()
            if len(text) >= 8:
                out.append(f"—— 第 {idx} 页 ——\n{text}")
                continue
            if used >= MAX_OCR_PAGES:
                out.append(f"—— 第 {idx} 页 ——\n（图片页，超出每次识别上限，未识别）")
                continue
            try:
                png = page.get_pixmap(dpi=200).tobytes("png")
                ocr = image_to_text(png)
            except OcrUnavailable as exc:
                raise ConvertError(str(exc)) from exc
            if ocr.strip():
                used += 1
                out.append(f"—— 第 {idx} 页（图片页，已识别）——\n{ocr}")
            else:
                failed += 1
                out.append(f"—— 第 {idx} 页 ——\n（图片页，没识别出文字）")
        return "\n\n".join(out).strip()


def _ppt_to_text(src: Path) -> str:
    from pptx import Presentation

    prs = Presentation(str(src))
    out: list[str] = []
    for idx, slide in enumerate(prs.slides, 1):
        out.append(f"—— 第 {idx} 页 ——")
        for shape in slide.shapes:
            if shape.has_text_frame and shape.text_frame.text.strip():
                out.append(shape.text_frame.text.strip())
            if getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    out.append("\t".join(c.text.strip() for c in row.cells))
        out.append("")
    return "\n".join(out).strip()


_MD_INLINE = re.compile(r"(\*\*|__|`|~~)(.+?)\1")


def _strip_md_inline(s: str) -> str:
    s = _MD_INLINE.sub(r"\2", s)
    s = re.sub(r"!\[[^\]]*\]\(([^)]*)\)", r"\1", s)      # 图片留地址
    s = re.sub(r"\[([^\]]*)\]\(([^)]*)\)", r"\1（\2）", s)  # 链接留文字
    return s


def _text_to_docx(src: Path, dst: Path) -> None:
    """txt / md → docx。样式做最简处理：标题分级、列表、普通段落。"""
    import docx
    from docx.shared import Pt, RGBColor
    from docx.oxml.ns import qn

    text = decode_text_file(src)
    if _looks_garbled(text):
        raise ConvertError("文件内容认不出编码，可能是加密或损坏的文件")

    doc = docx.Document()
    normal = doc.styles["Normal"]
    normal.font.name = "宋体"
    normal.font.size = Pt(11)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")

    is_md = Path(src).suffix.lower() in {".md", ".markdown"}
    in_code = False
    for raw in text.splitlines():
        line = raw.rstrip()
        if is_md and line.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            p = doc.add_paragraph(line.replace("\t", "    "))
            p.paragraph_format.left_indent = Pt(18)
            p.runs[0].font.name = "Consolas"
            p.runs[0].font.size = Pt(10)
            continue
        if not line.strip():
            continue
        if is_md:
            heading = re.match(r"^(#{1,4})\s+(.*)$", line)
            if heading:
                level = min(len(heading.group(1)), 4)
                doc.add_heading(_strip_md_inline(heading.group(2)).strip(), level=level)
                continue
            bullet = re.match(r"^\s*[-*+]\s+(.*)$", line)
            if bullet:
                doc.add_paragraph(_strip_md_inline(bullet.group(1)), style="List Bullet")
                continue
            numbered = re.match(r"^\s*(\d+)[.、)]\s+(.*)$", line)
            if numbered:
                doc.add_paragraph(_strip_md_inline(numbered.group(2)), style="List Number")
                continue
            if line.startswith(">"):
                p = doc.add_paragraph(_strip_md_inline(line.lstrip("> ")))
                p.paragraph_format.left_indent = Pt(18)
                continue
            if re.fullmatch(r"\s*([-*_]\s*){3,}", line):
                continue
        doc.add_paragraph(_strip_md_inline(line))

    if not doc.paragraphs:
        doc.add_paragraph("（原文件是空的）")
    doc.save(str(dst))


def _text_to_pdf(src: Path, dst: Path) -> None:
    """纯文本 → PDF，用 PyMuPDF 内置的中文宋体排，不依赖 Office。"""
    import pymupdf

    text = decode_text_file(src)
    if not text.strip():
        raise ConvertError("原文件是空的，没有内容可转")
    if _looks_garbled(text):
        raise ConvertError("文件内容认不出编码，可能是加密或损坏的文件")

    # A4，四周 2cm 页边距
    width, height = 595, 842
    margin = 56
    line_h = 19
    font_size = 11

    doc = pymupdf.open()
    page = doc.new_page(width=width, height=height)
    y = margin
    for raw in text.replace("\r\n", "\n").split("\n"):
        line = raw.replace("\t", "    ")
        if not line:
            y += line_h * 0.6
            continue
        # 按可用宽度手工折行，中英混排也能断
        while line:
            chunk = line
            while chunk and pymupdf.get_text_length(chunk, fontname="china-s", fontsize=font_size) > width - margin * 2:
                chunk = chunk[:-1]
            if not chunk:  # 单字比整行还宽（极端情况），硬切一个
                chunk = line[:1]
            if y > height - margin:
                page = doc.new_page(width=width, height=height)
                y = margin
            page.insert_text((margin, y), chunk, fontname="china-s", fontsize=font_size)
            y += line_h
            line = line[len(chunk):]
    doc.save(str(dst), garbage=3, deflate=True)
    doc.close()


def _csv_to_xlsx(src: Path, dst: Path) -> None:
    from openpyxl import Workbook

    text = decode_text_file(src)
    if _looks_garbled(text):
        raise ConvertError("表格内容的编码认不出来，可能是加密文件")
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except Exception:
        dialect = csv.excel
    rows = list(csv.reader(text.splitlines(), dialect))
    if not rows:
        raise ConvertError("表格里没有数据")
    wb = Workbook()
    ws = wb.active
    for row in rows:
        ws.append([_cell(v) for v in row])
    wb.save(str(dst))


def _cell(value: str):
    """能认成数字就存数字，否则存文本；前导 0 的编号保持文本。"""
    v = value.strip()
    if not v:
        return None
    if re.fullmatch(r"0\d+", v):
        return v
    try:
        if re.fullmatch(r"-?\d+", v):
            return int(v)
        if re.fullmatch(r"-?\d*\.\d+", v):
            return float(v)
    except Exception:
        pass
    return value


def _image_to_pdf(src: Path, dst: Path) -> None:
    from PIL import Image, ImageOps

    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im)
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(im, mask=im.split()[-1])
            im = bg
        elif im.mode not in ("RGB", "L"):
            im = im.convert("RGB")
        im.save(str(dst), "PDF", resolution=150.0)


def _image_to_image(src: Path, dst: Path) -> None:
    from PIL import Image, ImageOps

    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im)
        if dst.suffix.lower() == ".jpg":
            if im.mode in ("RGBA", "LA", "P"):
                im = im.convert("RGBA")
                bg = Image.new("RGB", im.size, (255, 255, 255))
                bg.paste(im, mask=im.split()[-1])
                im = bg
            else:
                im = im.convert("RGB")
            im.save(str(dst), "JPEG", quality=95, subsampling=0, optimize=True)
        else:
            im.save(str(dst), "PNG", optimize=True)


# ---------------------------------------------------------------- PDF → PPT

# 字体只用系统自带的那一套：本机没有的字体到别人电脑上会掉字，
# 微软雅黑在 Windows / Office 里一定有，换个机器也是同一副样子。
_PPT_FONT = "微软雅黑"


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _pptx_run(run, size_pt: float, bold: bool = False, color=None) -> None:
    from lxml import etree
    from pptx.oxml.ns import qn
    from pptx.util import Pt

    run.font.size = Pt(_clamp(size_pt, 6, 72))
    run.font.name = _PPT_FONT
    if bold:
        run.font.bold = True
    if color is not None:
        run.font.color.rgb = color
    rpr = run._r.get_or_add_rPr()
    # python-pptx 只写了拉丁字体（a:latin），中文实际走 a:ea（东亚字体）。
    # 不显式写这一项，PowerPoint 会拿主题字体渲染，换台机器字形就变。
    ea = rpr.find(qn("a:ea"))
    if ea is None:
        ea = etree.SubElement(rpr, qn("a:ea"))
    ea.set("typeface", _PPT_FONT)


def _canvas_for(page) -> tuple[float, float]:
    """画布跟着纸张走：横版 13.33 宽，竖版 10 高。

    以前一律 16:9，A4 竖版的内容只占中间一条，字被压得很小；
    按纸张比例做画布，字能撑满，改起来才顺手。
    """
    pw_in, ph_in = page.rect.width / 72.0, page.rect.height / 72.0
    if pw_in >= ph_in:
        w = 13.333
        h = w * ph_in / max(pw_in, 0.1)
    else:
        h = 10.0
        w = h * pw_in / max(ph_in, 0.1)
    return _clamp(w, 4.0, 50.0), _clamp(h, 4.0, 50.0)


def _page_geometry(page, canvas_w: float, canvas_h: float) -> tuple[float, callable]:
    """把 PDF 页面等比塞进画布，返回 (缩放比, 点→英寸换算)。"""
    pw_in, ph_in = page.rect.width / 72.0, page.rect.height / 72.0
    s = min(canvas_w / max(pw_in, 0.1), canvas_h / max(ph_in, 0.1))
    ox = (canvas_w - pw_in * s) / 2
    oy = (canvas_h - ph_in * s) / 2

    def to_in(x: float, y: float) -> tuple[float, float]:
        return ox + x / 72.0 * s, oy + y / 72.0 * s

    return s, to_in


def _add_text_box(slide, bbox, spans, s: float, to_in) -> None:
    """一行文字 → 一个文本框，位置和字号按缩放比还原。

    一行一个框，是因为不同字号的几行塞进同一个框时，PowerPoint 的行距
    会把大标题往上顶、和上面那行叠在一起（试过，确实叠）。分开摆最稳。
    """
    from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE
    from pptx.util import Inches

    x0, y0, x1, y1 = bbox
    left, top = to_in(x0, y0)
    width = max((x1 - x0) / 72.0 * s, 0.3)
    size = max((sp[1] for sp in spans), default=10.0) * s
    height = max((y1 - y0) / 72.0 * s, size / 72.0 * 1.25)
    box = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
    tf = box.text_frame
    # 默认 add_textbox 带"随文字调整形状大小"，字号一大框就被撑走位；关掉
    tf.auto_size = MSO_AUTO_SIZE.NONE
    tf.vertical_anchor = MSO_ANCHOR.TOP
    # PDF 里一行就是一行，取的是原始行宽；让它自动换行反而会把
    # "输入只用公开资料 · 证据分级标注" 这种整行拆成两段，版式就散了
    tf.word_wrap = False
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    para = tf.paragraphs[0]
    for text, size_pt, bold, color in spans:
        if not text:
            continue
        run = para.add_run()
        run.text = text
        _pptx_run(run, size_pt * s, bold, color)


def _page_bg(page) -> tuple:
    """取页面底色（看四个角），返回 (r, g, b)。

    深底浅字的 PPT 如果一律铺白底，白字就整片看不见；先把底色还原，
    字色才不用乱改。
    """
    pix = page.get_pixmap(dpi=18)
    w, h = pix.width, pix.height
    samples = pix.samples
    n = pix.n
    pts = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1), (w // 2, 0), (w // 2, h - 1)]
    acc = [0, 0, 0]
    for x, y in pts:
        base = (y * w + x) * n
        acc[0] += samples[base]
        acc[1] += samples[base + 1]
        acc[2] += samples[base + 2]
    return tuple(v // len(pts) for v in acc)


def _lum(rgb: tuple) -> float:
    return (0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]) / 255.0


def _pdf_text_blocks(page, bg: tuple) -> list[tuple[list[float], list[list[tuple]]]]:
    """PDF 自带文字层：按块取行，行内按 span 保留字号与颜色。"""
    from pptx.dml.color import RGBColor

    light_bg = _lum(bg) > 0.6
    out: list[tuple[list[float], list[list[tuple]]]] = []
    for block in page.get_text("dict").get("blocks", []):
        if block.get("type") != 0:
            continue
        rows: list[dict] = []
        for line in block.get("lines", []):
            lx0, ly0, lx1, ly1 = line["bbox"]
            lh = max(ly1 - ly0, 1.0)
            spans: list[tuple] = []
            for span in line.get("spans", []):
                text = span.get("text") or ""
                if not text.strip():
                    continue
                c = span.get("color", 0)
                r, g, b = (c >> 16) & 255, (c >> 8) & 255, c & 255
                # 白底遇上浅色字（原来的浅灰副标题）会看不见，压成深灰；
                # 深底不动，白字照样白
                if light_bg and _lum((r, g, b)) > 0.72:
                    r = g = b = 40
                color = RGBColor(r, g, b)
                spans.append((text, float(span.get("size", 10)), bool(span.get("flags", 0) & 16), color))
            if not spans:
                continue
            # 同一行被 PDF 拆成好几段（每段一个 line，y 完全相同）：
            # 不合并的话，"输入只用公开资料·证据分级标注"会被拆成三条堆着。
            # 容差只给 1.5 磅——给大了会把大标题和上面那行小字粘成一行
            if rows and abs(rows[-1]["y0"] - ly0) <= 1.5:
                rows[-1]["spans"].extend(spans)
                rows[-1]["bbox"][0] = min(rows[-1]["bbox"][0], lx0)
                rows[-1]["bbox"][2] = max(rows[-1]["bbox"][2], lx1)
                rows[-1]["bbox"][3] = max(rows[-1]["bbox"][3], ly1)
            else:
                rows.append({"y0": ly0, "bbox": [lx0, ly0, lx1, ly1], "spans": spans})
        if rows:
            for r in rows:
                out.append((r["bbox"], r["spans"]))
    return out


def _page_pictures(page, doc, canvas_area: float) -> list[tuple]:
    """取页里的照片/插图（占比太小的装饰线不管），返回 [(字节, 扩展名, bbox, 面积占比)]。"""
    items = []
    try:
        infos = page.get_image_info(xrefs=True)
    except Exception:
        return items
    for info in infos:
        try:
            bbox = list(info["bbox"])
            area = abs((bbox[2] - bbox[0]) * (bbox[3] - bbox[1]))
            if area / max(canvas_area, 1) < 0.06:
                continue
            xref = info.get("xref") or 0
            if not xref:
                continue
            raw = doc.extract_image(xref)
            if not raw or not raw.get("image"):
                continue
            items.append((raw["image"], raw.get("ext", "png"), bbox))
        except Exception:
            continue
    return items


def _ocr_page_blocks(page, dpi: int = 150):
    """扫描页：渲染成图，用本机 OCR 认字，一行一个文本框摆回原位。"""
    from .ocr import OcrUnavailable, image_to_lines

    pix = page.get_pixmap(dpi=dpi)
    try:
        lines = image_to_lines(pix.tobytes("png"))
    except OcrUnavailable as exc:
        raise ConvertError(f"这一页是图片，需要文字识别，但识别组件没起来：{exc}") from exc
    if not lines:
        return [], pix

    k = 72.0 / dpi  # 像素 → PDF 点
    heights = sorted(max(ln.y1 - ln.y0, 1.0) for ln in lines)
    # 中位行高 ≈ 正文字高，字号按 0.82 倍折算（OCR 框比字形高一点）
    size = heights[len(heights) // 2] * k * 0.82
    rows = []
    for ln in sorted(lines, key=lambda x: (x.y0, x.x0)):
        bbox = [ln.x0 * k, ln.y0 * k, ln.x1 * k, ln.y1 * k]
        rows.append((bbox, [(ln.text, size, False, None)]))
    return rows, pix


def _pdf_to_pptx(src: Path, dst: Path) -> None:
    """PDF → PPT：每页做成一张 16:9 幻灯片，文字是可选可改的文本框。

    为什么不用「每页导出成图片再塞进 PPT」：那样转出来全是图，
    一个字都改不了，正是用户抱怨的那种。这里优先取 PDF 自带的文字层，
    没有文字层的扫描页才退到本机 OCR，坐标按比例还原，版式大致还在。
    """
    import io

    import pymupdf
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    blank = prs.slide_layouts[6]

    total_chars = 0
    with pymupdf.open(str(src)) as doc:
        if doc.needs_pass:
            raise ConvertError("这份 PDF 设了打开密码，先去掉密码再转")
        if doc.page_count == 0:
            raise ConvertError("这份 PDF 里没有页面")
        canvas_w, canvas_h = _canvas_for(doc[0])
        prs.slide_width = Inches(canvas_w)
        prs.slide_height = Inches(canvas_h)
        for page in doc:
            slide = prs.slides.add_slide(blank)
            s, to_in = _page_geometry(page, canvas_w, canvas_h)

            bg = _page_bg(page)
            try:
                fill = slide.background.fill
                fill.solid()
                from pptx.dml.color import RGBColor

                fill.fore_color.rgb = RGBColor(*bg)
            except Exception:
                pass  # 设不上就算了，白底也能看

            blocks = _pdf_text_blocks(page, bg)
            chars = sum(len("".join(sp[0] for sp in spans)) for _, spans in blocks)
            if chars < 20:
                # 文字层是空的（扫描件）：交给 OCR；认不出来就至少留张图，
                # 不能让用户拿到一页空白
                blocks, pix = _ocr_page_blocks(page)
                chars = sum(len("".join(sp[0] for sp in spans)) for _, spans in blocks)
                if not blocks:
                    buf = io.BytesIO(pix.tobytes("png"))
                    left, top = to_in(0, 0)
                    slide.shapes.add_picture(
                        buf,
                        Inches(left),
                        Inches(top),
                        width=Inches(page.rect.width / 72.0 * s),
                        height=Inches(page.rect.height / 72.0 * s),
                    )
                    continue
            else:
                # 有文字层的页面，顺带把照片/插图放回去（先摆图、后摆字，
                # 文字框就压在图上层的正确顺序里）
                page_area = abs(page.rect.width * page.rect.height)
                pics = sorted(_page_pictures(page, doc, page_area), key=lambda p: -(p[2][2] - p[2][0]) * (p[2][3] - p[2][1]))
                for raw, ext, bbox in pics:
                    try:
                        left, top = to_in(bbox[0], bbox[1])
                        w_in = abs(bbox[2] - bbox[0]) / 72.0 * s
                        h_in = abs(bbox[3] - bbox[1]) / 72.0 * s
                        if w_in < 0.2 or h_in < 0.2:
                            continue
                        slide.shapes.add_picture(
                            io.BytesIO(raw), Inches(left), Inches(top),
                            width=Inches(w_in), height=Inches(h_in),
                        )
                    except Exception:
                        continue

            for bbox, spans in blocks:
                _add_text_box(slide, bbox, spans, s, to_in)
            total_chars += chars

    if total_chars < 5:
        raise ConvertError("这份 PDF 里既没有文字层，本机识别也没读出字来")
    prs.save(str(dst))


def _pdf_to_images(src: Path, out_dir: Path, fmt: str) -> list[Path]:
    """PDF 每页一张图，放进以文件名命名的子文件夹。"""
    import pymupdf

    out_dir.mkdir(parents=True, exist_ok=True)
    made: list[Path] = []
    with pymupdf.open(str(src)) as doc:
        if doc.page_count == 0:
            raise ConvertError("这份 PDF 里没有页面")
        for i, page in enumerate(doc, 1):
            pix = page.get_pixmap(dpi=200)
            target = out_dir / f"第{i}页.{fmt}"
            if fmt == "jpg":
                pix.save(str(target), jpg_quality=92)
            else:
                pix.save(str(target))
            made.append(target)
    return made


# ---------------------------------------------------------------- 验收

def _assert_pdf(path: Path, min_pages: int = 1) -> None:
    import pymupdf

    if not path.exists() or path.stat().st_size < 800:
        raise ConvertError("导出的 PDF 是空的")
    if path.read_bytes()[:5] != b"%PDF-":
        raise ConvertError("导出的文件不是有效的 PDF")
    with pymupdf.open(str(path)) as doc:
        if doc.page_count < min_pages:
            raise ConvertError("导出的 PDF 没有页面")


def _assert_docx(path: Path, need_text: bool) -> None:
    import zipfile

    import docx

    if not path.exists() or path.stat().st_size < 1000:
        raise ConvertError("导出的 Word 是空的")
    if not zipfile.is_zipfile(path):
        raise ConvertError("导出的文件不是有效的 docx")
    try:
        d = docx.Document(str(path))
    except Exception as exc:
        raise ConvertError(f"导出的 Word 打不开：{exc}") from exc
    if need_text:
        from docx.oxml.ns import qn

        has_text = any((t.text or "").strip() for t in d.element.body.iter(qn("w:t")))
        has_media = any(rel.reltype.endswith("/image") for rel in d.part.rels.values())
        if not has_text and not has_media:
            raise ConvertError("导出的 Word 里没有文字也没有图，转换没成功")


def _assert_text(path: Path, allow_empty: bool = False) -> None:
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    if not text.strip() and not allow_empty:
        raise ConvertError("转出来的文本是空的")
    if _looks_garbled(text):
        raise ConvertError("转出来的文本有乱码")


def _assert_images(paths: list[Path]) -> None:
    from PIL import Image

    if not paths:
        raise ConvertError("没有生成任何图片")
    for p in paths:
        if not p.exists() or p.stat().st_size < 200:
            raise ConvertError(f"图片 {p.name} 是空的")
        with Image.open(p) as im:
            im.verify()


def _assert_xlsx(path: Path) -> None:
    from openpyxl import load_workbook

    if not path.exists() or path.stat().st_size < 1000:
        raise ConvertError("导出的 Excel 是空的")
    wb = load_workbook(str(path), read_only=True)
    if not wb.sheetnames:
        raise ConvertError("导出的 Excel 里没有工作表")
    wb.close()


def _assert_pptx(path: Path, need_text: bool = True) -> None:
    """验收：文件是真 pptx、能打开、里面有能选中能改的文字、没有乱码方块。"""
    import zipfile

    from pptx import Presentation

    if not path.exists() or path.stat().st_size < 1000:
        raise ConvertError("导出的 PPT 是空的")
    if not zipfile.is_zipfile(path):
        raise ConvertError("导出的文件不是有效的 pptx")
    try:
        prs = Presentation(str(path))
    except Exception as exc:
        raise ConvertError(f"导出的 PPT 打不开：{exc}") from exc
    slides = list(prs.slides)
    if not slides:
        raise ConvertError("导出的 PPT 里没有幻灯片")

    text = "".join(
        shape.text_frame.text
        for slide in slides
        for shape in slide.shapes
        if shape.has_text_frame
    )
    text = text.strip()
    if need_text and len(text) < 5:
        raise ConvertError("导出的 PPT 里没有文字，只有图片，转换没成功")
    # 乱码只认替换字符（U+FFFD）：正常的标点、符号不算
    bad = text.count("\ufffd")
    if bad and bad / max(len(text), 1) > 0.001:
        raise ConvertError("导出的 PPT 里文字是乱码")


# ---------------------------------------------------------------- 主入口

def _unique_path(folder: Path, stem: str, ext: str) -> Path:
    cand = folder / f"{stem}{ext}"
    i = 2
    while cand.exists():
        cand = folder / f"{stem}({i}){ext}"
        i += 1
    return cand


def convert_one(src: Path, target: str, out_root: Path, stem: str | None = None) -> list[Path]:
    """转一个文件，返回产出的文件（PDF→图片会返回多张）。失败抛 ConvertError。

    stem 是"用户看到的原名"。上传时为了不撞名会给临时文件加一串随机前缀，
    成品必须叫回原名，否则用户拿到的就是 3f9a2b_报告.pdf 这种名字。
    """
    kind = kind_of(src.name)
    if not kind:
        raise ConvertError(f"不认识这种格式：{src.suffix or '无扩展名'}")
    spec = TARGETS.get(target)
    if not spec:
        raise ConvertError(f"不支持转成 {target}")
    if kind not in spec["accept"]:
        raise ConvertError(f"{KIND_LABEL[kind]} 不能转成 {spec['label']}")

    out_root.mkdir(parents=True, exist_ok=True)
    stem = (stem or src.stem).strip() or src.stem
    ext = spec["ext"]
    dst = _unique_path(out_root, stem, ext)
    engines = detect_engines()

    # --- 到 PDF ---
    if target == "pdf":
        if kind == "word":
            if engines["word"] == "LibreOffice":
                _libreoffice_to_pdf(src, dst)
            else:
                _word_to_pdf(src, dst)
            _assert_pdf(dst)
        elif kind == "excel":
            if engines["excel"] == "LibreOffice":
                _libreoffice_to_pdf(src, dst)
            else:
                _excel_to_pdf(src, dst)
            _assert_pdf(dst)
        elif kind == "ppt":
            if engines["ppt"] == "LibreOffice":
                _libreoffice_to_pdf(src, dst)
            else:
                _ppt_to_pdf(src, dst)
            _assert_pdf(dst)
        elif kind == "text":
            _text_to_pdf(src, dst)
            _assert_pdf(dst)
        elif kind == "image":
            _image_to_pdf(src, dst)
            _assert_pdf(dst)
        return [dst]

    # --- 到 PPT ---
    if target == "pptx":
        if kind == "pdf":
            _pdf_to_pptx(src, dst)
            _assert_pptx(dst)
        return [dst]

    # --- 到 Word ---
    if target == "docx":
        if kind == "pdf":
            if not engines["word"]:
                raise ConvertError("PDF 转 Word 需要本机装有 Word 或 WPS，这台电脑上没找到")
            try:
                _word_to_docx(src, dst)
            except Exception:
                # Word 对某些 PDF 会拒绝，退 LibreOffice 再试一次
                if _soffice_path():
                    _libreoffice_convert(src, dst, "docx")
                else:
                    raise
            _assert_docx(dst, need_text=True)
        elif kind == "text":
            _text_to_docx(src, dst)
            _assert_docx(dst, need_text=True)
        elif kind == "word":
            # doc / rtf → docx：借 Word 另存，属于"老格式转新格式"
            if not engines["word"]:
                raise ConvertError("这个老格式需要 Word 或 WPS 才能打开")
            _word_save_as(src, dst, 16)
            _assert_docx(dst, need_text=False)
        return [dst]

    # --- 到纯文本 ---
    if target == "txt":
        if kind == "pdf":
            text = _pdf_to_text(src)
            if not text.strip():
                raise ConvertError("这份 PDF 里既没有文字层，自动识别也没读出内容")
        elif kind == "word":
            text = _docx_to_text(src)
        elif kind == "text":
            text = decode_text_file(src)
        elif kind == "ppt":
            text = _ppt_to_text(src)
        elif kind == "image":
            from .ocr import OcrUnavailable, image_to_text

            try:
                text = image_to_text(src.read_bytes())
            except OcrUnavailable as exc:
                raise ConvertError(str(exc)) from exc
            if not text.strip():
                raise ConvertError("这张图里没识别出文字——可能只是纯图案，或者拍得太糊")
        else:
            raise ConvertError("这种格式转不了纯文本")
        write_text(dst, text)
        _assert_text(dst)
        return [dst]

    # --- 到图片 ---
    if target in ("png", "jpg"):
        if kind == "pdf":
            # 用同名文件夹装多页图，别把几十张图撒在一层
            folder = out_root / f"{stem}"
            i = 2
            while folder.exists():
                folder = out_root / f"{stem}({i})"
                i += 1
            made = _pdf_to_images(src, folder, target)
            _assert_images(made)
            return made
        _image_to_image(src, dst)
        _assert_images([dst])
        return [dst]

    # --- 到 Excel ---
    if target == "xlsx":
        if src.suffix.lower() == ".csv":
            _csv_to_xlsx(src, dst)
        else:
            if not engines["excel"]:
                raise ConvertError("这个老格式需要 Excel 或 WPS 才能打开")
            _excel_to_xlsx(src, dst)
        _assert_xlsx(dst)
        return [dst]

    raise ConvertError(f"还不支持转成 {target}")


def _word_save_as(src: Path, dst: Path, file_format: int) -> None:
    app = _app_for("word")
    doc = None
    try:
        app.Visible = False
        app.DisplayAlerts = 0
        try:
            app.AutomationSecurity = 3
        except Exception:
            pass
        doc = app.Documents.Open(
            str(src), ConfirmConversions=False, ReadOnly=True,
            AddToRecentFiles=False, Visible=False,
        )
        doc.SaveAs2(str(dst), FileFormat=file_format)
    finally:
        try:
            if doc is not None:
                doc.Close(SaveChanges=False)
        except Exception:
            pass


def _libreoffice_convert(src: Path, dst: Path, to: str) -> None:
    exe = _soffice_path()
    if not exe:
        raise ConvertError("没有可用的转换程序")
    proc = subprocess.run(
        [exe, "--headless", "--norestore", "--convert-to", to,
         "--outdir", str(dst.parent), str(src)],
        capture_output=True, timeout=180,
    )
    produced = dst.parent / (src.stem + "." + to)
    if not produced.exists():
        raise ConvertError("LibreOffice 转换没有产出文件：" + proc.stderr.decode("utf-8", "ignore")[:200])
    if produced != dst:
        produced.replace(dst)


# ---------------------------------------------------------------- 任务

_LOCK = threading.Lock()
_JOBS: dict[str, dict] = {}
# 同一时刻只让一批文件用 Office：两个任务同时抢 Word 会互相弹窗、互相卡
_RUN_LOCK = threading.Lock()


def _snapshot(job: dict) -> dict:
    with _LOCK:
        items = []
        for x in job["items"]:
            item = dict(x)
            item.pop("tmp", None)
            items.append(item)
        return {
            "id": job["id"],
            "target": job["target"],
            "status": job["status"],
            "output_dir": job["output_dir"],
            "created": job["created"],
            "items": items,
        }


def get_job(job_id: str) -> dict | None:
    job = _JOBS.get(job_id)
    return _snapshot(job) if job else None


def _run_job(job: dict, sources: list[Path], out_root: Path) -> None:
    import pythoncom

    pythoncom.CoInitialize()  # 这个线程自己要用 COM
    try:
        with _RUN_LOCK:
            for item, src in zip(job["items"], sources):
                with _LOCK:
                    item["status"] = "running"
                started = time.time()
                try:
                    outs = convert_one(src, job["target"], out_root, stem=Path(item["name"]).stem)
                    size = sum(p.stat().st_size for p in outs)
                    with _LOCK:
                        item["status"] = "done"
                        item["count"] = len(outs)
                        item["size"] = size
                        item["outputs"] = [p.name for p in outs]
                        item["path"] = str(outs[0] if len(outs) == 1 else outs[0].parent)
                        item["seconds"] = round(time.time() - started, 1)
                except ConvertError as exc:
                    with _LOCK:
                        item["status"] = "fail"
                        item["error"] = str(exc)
                        item["seconds"] = round(time.time() - started, 1)
                except Exception as exc:  # COM 抛的异常五花八门，兜住别让整批挂掉
                    with _LOCK:
                        item["status"] = "fail"
                        item["error"] = f"转换出错：{type(exc).__name__}: {exc}"
                        item["seconds"] = round(time.time() - started, 1)
        with _LOCK:
            job["status"] = "done"
    finally:
        close_apps()  # 收掉这一批起的 Office，别在后台留一堆看不见的 Word
        for src in sources:  # 上传的临时件用完就删
            try:
                src.unlink()
            except Exception:
                pass
        try:
            pythoncom.CoUninitialize()
        except Exception:
            pass


def start_job(uploads: list[tuple[str, Path]], target: str, out_root: Path) -> dict:
    """uploads: [(原始文件名, 临时文件路径)]，返回任务快照。"""
    out_root.mkdir(parents=True, exist_ok=True)
    job_id = uuid.uuid4().hex[:12]
    items = []
    for name, path in uploads:
        items.append({
            "name": name,
            "kind": KIND_BY_EXT.get(Path(name).suffix.lower(), ""),
            "status": "waiting",
            "outputs": [],
            "error": "",
            "seconds": 0,
            "size": 0,
            "count": 0,
            "path": "",
            "tmp": str(path),
        })
    job = {
        "id": job_id,
        "target": target,
        "status": "running",
        "output_dir": str(out_root),
        "created": time.time(),
        "items": items,
    }
    _JOBS[job_id] = job
    thread = threading.Thread(
        target=_run_job,
        args=(job, [p for _, p in uploads], out_root),
        name=f"convert-{job_id}",
        daemon=True,
    )
    thread.start()
    return _snapshot(job)


def open_in_explorer(path: Path) -> None:
    path = Path(path)
    if path.is_dir():
        subprocess.Popen(["explorer", str(path)])
    else:
        subprocess.Popen(["explorer", "/select,", str(path)])


def info() -> dict:
    engines = detect_engines()
    from .ocr import status as ocr_status

    return {
        "engines": engines,
        "office": any(engines.values()),
        "ocr": ocr_status(),
        "targets": [
            {
                "id": t,
                "label": TARGETS[t]["label"],
                "ext": TARGETS[t]["ext"],
                "accept": list(TARGETS[t]["accept"]),
            }
            for t in TARGET_ORDER
        ],
        "kinds": KIND_LABEL,
    }


def clean_stale_temp(tmp_dir: Path, hours: int = 12) -> int:
    """清掉上次没转完留下的临时文件，别在 C 盘攒垃圾。"""
    if not tmp_dir.exists():
        return 0
    removed = 0
    cutoff = time.time() - hours * 3600
    for child in tmp_dir.iterdir():
        try:
            if child.is_file() and child.stat().st_mtime < cutoff:
                child.unlink()
                removed += 1
        except Exception:
            pass
    return removed
