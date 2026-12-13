"""知问 KnowAsk 安装版启动器（PyInstaller 打包成 KnowAsk.exe）。

设计目标只有一个：让不懂电脑的人双击之后什么都不用管。

它负责六件事：
1. 认家：以 exe 所在目录为程序根，往里放「知识库」和「程序数据」两个文件夹。
2. 单实例：重复双击不会起第二个服务，直接开窗口指向已经跑着的那个。
3. 让端口：8000 被别的软件占了就往后找，永远能起来。
4. 报错说人话：出问题弹中文提示 + 写日志，而不是闪一下就没了。
5. 先给画面：服务还没起好就先开一个"正在启动"的窗口，用户不会以为没反应。
6. 关窗即退：窗口一关，后台服务跟着退出，不留看不见的进程。

作者：云程（这是一份礼物）
"""
from __future__ import annotations

import ctypes
import json
import logging
import os
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path

# 版本号：和 app/version.py、installer/knowask.iss 里的必须一致，
# 有 tests/test_version.py 盯着，改一处忘了别处会直接报错。
APP_VERSION = "0.6.18"

APP_TITLE = "知问"
APP_TITLE_EN = "KnowAsk"
PORT_START = 8000
PORT_TRIES = 40
BOOT_TIMEOUT = 240.0  # 老电脑第一次启动可能超过一分钟，别急着判死

LIBRARY_HINT = """这个文件夹是「知问」的资料库，程序里的每个分类都会在这里有一个同名文件夹。

· 程序里上传的资料，会按分类自动存进对应的子文件夹，方便你备份、拷给同事。
· 想清理资料，建议在程序界面里删（那里会同时清掉检索索引），或者直接整个文件夹备份走。
· 文件夹名可以随便改，但改完之后程序里看到的还是原来的分类名——两边以程序里的为准。

一句话：这里只是存档，程序真正检索用的是数据库，所以你不用手动整理。
"""

DATA_HINT = """这个文件夹是「知问」自己的数据，平时不用打开。

db 文件        = 你的资料被切块后的检索索引（删了等于清空知识库）
settings.json  = 界面上填的模型、Key 等设置
程序日志.txt   = 程序出问题时给技术人员看的内容
browser/       = 程序自带的浏览器窗口配置（可以删，下次会自动重建）
"""


# ---------------------------------------------------------------- 基础工具

def base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def message_box(text: str, title: str, icon: int = 0x10) -> None:
    try:
        ctypes.windll.user32.MessageBoxW(0, text, title, icon)
    except Exception:
        pass


def splash_text(text: str) -> None:
    """改启动牌上的那行状态字。牌子还没立起来也先记着，立起来就用这句。"""
    _BOARD["text"] = text
    hwnd = _BOARD["hwnd"]
    if hwnd:
        try:
            ctypes.windll.user32.InvalidateRect(ctypes.c_void_p(hwnd), None, False)
        except Exception:
            pass


def splash_close() -> None:
    """把启动牌收掉（浏览器窗口出来了就收，牌子是置顶的，留着会挡界面）。"""
    hwnd = _BOARD["hwnd"]
    if not hwnd:
        return
    try:
        ctypes.windll.user32.PostMessageW(ctypes.c_void_p(hwnd), 0x0010, 0, 0)  # WM_CLOSE
    except Exception:
        pass
    _BOARD["hwnd"] = None


# 启动牌的全部状态。用 Win32 直接画：不依赖浏览器、不依赖 tkinter，
# 双击之后一秒内就能立起来——慢电脑上这就是"没卡死"的唯一证据。
_BOARD = {"hwnd": None, "thread": None, "text": "正在启动…", "phase": 0}

_COL_BG = 0x0013100E      # COLORREF: 0x0E1013
_COL_TRACK = 0x001D2228
_COL_AMBER = 0x003DA3E8   # 0xE8A33D
_COL_TEXT = 0x00DEE6E9
_COL_MUTED = 0x0099918A
_COL_LINE = 0x0022272D

_BOARD_W, _BOARD_H = 460, 236


def _board_paint(hwnd: int) -> None:
    """把牌子画一遍：底色、方块标、标题、进度条、状态字、一句提示。"""
    try:
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32

        class _PAINT(ctypes.Structure):
            _fields_ = [
                ("hdc", ctypes.c_void_p),
                ("fErase", ctypes.c_int),
                ("rcPaint", ctypes.c_int * 4),
                ("fRestore", ctypes.c_int),
                ("fIncUpdate", ctypes.c_int),
                ("rgbReserved", ctypes.c_byte * 32),
            ]

        ps = _PAINT()
        H = ctypes.c_void_p
        hwnd = H(hwnd) if not isinstance(hwnd, H) else hwnd
        hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))

        bg = gdi32.CreateSolidBrush(_COL_BG)
        rect = (ctypes.c_int * 4)(0, 0, _BOARD_W, _BOARD_H)
        user32.FillRect(hdc, rect, bg)
        gdi32.DeleteObject(bg)

        # 顶部的细竖纹，和主界面同一套语言
        pen = gdi32.CreatePen(0, 1, _COL_TRACK)
        old = gdi32.SelectObject(hdc, pen)
        for x in range(0, _BOARD_W, 9):
            gdi32.MoveToEx(hdc, x, 0, None)
            gdi32.LineTo(hdc, x, 88)
        gdi32.SelectObject(hdc, old)
        gdi32.DeleteObject(pen)

        # 方块标：外框 + 内框
        pen = gdi32.CreatePen(0, 2, _COL_AMBER)
        null_brush = gdi32.GetStockObject(5)  # NULL_BRUSH
        old_pen = gdi32.SelectObject(hdc, pen)
        old_brush = gdi32.SelectObject(hdc, null_brush)
        gdi32.RoundRect(hdc, 34, 34, 78, 78, 22, 22)
        gdi32.RoundRect(hdc, 43, 43, 69, 69, 14, 14)
        gdi32.SelectObject(hdc, old_pen)
        gdi32.SelectObject(hdc, old_brush)
        gdi32.DeleteObject(pen)

        gdi32.SetBkMode(hdc, 1)  # TRANSPARENT
        face = "Microsoft YaHei"

        def text(x, y, s, size, color, weight=400):
            font = gdi32.CreateFontW(
                -size, 0, 0, 0, weight, 0, 0, 0, 134, 0, 0, 0, 0, face
            )
            old_font = gdi32.SelectObject(hdc, font)
            gdi32.SetTextColor(hdc, color)
            gdi32.TextOutW(hdc, x, y, s, len(s))
            gdi32.SelectObject(hdc, old_font)
            gdi32.DeleteObject(font)

        text(96, 28, "知问", 26, _COL_TEXT, 700)
        text(96, 64, "KnowAsk · 本地知识库问答", 12, _COL_MUTED)

        # 进度条：底槽 + 一段来回走的琥珀色块（哪怕系统卡一下，这块也一直在动）
        track = gdi32.CreateSolidBrush(_COL_TRACK)
        rect = (ctypes.c_int * 4)(34, 140, _BOARD_W - 34, 143)
        user32.FillRect(hdc, rect, track)
        gdi32.DeleteObject(track)

        span = _BOARD_W - 68
        seg = 96
        pos = (_BOARD["phase"] * 9) % (span + seg)
        x0 = 34 + max(0, pos - seg)
        x1 = 34 + min(span, pos)
        if x1 > x0:
            bar = gdi32.CreateSolidBrush(_COL_AMBER)
            rect = (ctypes.c_int * 4)(x0, 140, x1, 143)
            user32.FillRect(hdc, rect, bar)
            gdi32.DeleteObject(bar)

        text(34, 156, _BOARD["text"], 12, _COL_TEXT)
        text(34, 184, "第一次打开会慢一点，画面顿一下也正常，别关窗口。", 11, _COL_MUTED)

        # 一圈细边，和主界面的卡片同一套观感
        edge = gdi32.CreatePen(0, 1, _COL_LINE)
        old_pen = gdi32.SelectObject(hdc, edge)
        old_brush = gdi32.SelectObject(hdc, gdi32.GetStockObject(5))
        gdi32.Rectangle(hdc, 0, 0, _BOARD_W, _BOARD_H)
        gdi32.SelectObject(hdc, old_pen)
        gdi32.SelectObject(hdc, old_brush)
        gdi32.DeleteObject(edge)

        user32.EndPaint(hwnd, ctypes.byref(ps))
    except Exception:
        pass


def _board_loop() -> None:
    """启动牌独立线程：自己收消息、自己刷新，不被主线程的慢活拖住。"""
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
    except Exception:
        return

    WNDPROC = ctypes.WINFUNCTYPE(
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p
    )

    class _WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", ctypes.c_uint),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", ctypes.c_void_p),
            ("hIcon", ctypes.c_void_p),
            ("hCursor", ctypes.c_void_p),
            ("hbrBackground", ctypes.c_void_p),
            ("lpszMenuName", ctypes.c_wchar_p),
            ("lpszClassName", ctypes.c_wchar_p),
        ]

    def proc(hwnd, msg, wparam, lparam):
        if msg == 0x000F:  # WM_PAINT
            _board_paint(hwnd)
            return 0
        if msg == 0x0113:  # WM_TIMER：只推进相位，动画靠它自己转
            _BOARD["phase"] += 1
            user32.InvalidateRect(ctypes.c_void_p(hwnd), None, False)
            return 0
        if msg == 0x0014:  # WM_ERASEBKGND
            return 1
        if msg == 0x0002:  # WM_DESTROY
            _BOARD["hwnd"] = None
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    wndproc = WNDPROC(proc)
    try:
        hinst = kernel32.GetModuleHandleW(None)
        # 64 位下句柄必须按指针声明，否则会被截成 32 位，窗口就画到别处去了
        user32.CreateWindowExW.restype = ctypes.c_void_p
        user32.CreateWindowExW.argtypes = [
            ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        ]
        user32.DefWindowProcW.restype = ctypes.c_void_p
        user32.DefWindowProcW.argtypes = [
            ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p
        ]
        cls = _WNDCLASSW(
            0x0002 | 0x0020,  # CS_HREDRAW | CS_VREDRAW
            wndproc, 0, 0, hinst, None, None, None, None, "KnowAskSplashBoard",
        )
        user32.RegisterClassW(ctypes.byref(cls))
        sw = user32.GetSystemMetrics(0)
        sh = user32.GetSystemMetrics(1)
        x = max(0, (sw - _BOARD_W) // 2)
        y = max(0, (sh - _BOARD_H) // 2)
        # 标题故意留空：find_windows() 靠"知问/KnowAsk"判断界面在不在，
        # 牌子要是也叫知问，启动器会以为窗口已经出来了，立刻把牌子收掉。
        hwnd = user32.CreateWindowExW(
            0x00000008 | 0x00000080 | 0x08000000,  # TOPMOST | TOOLWINDOW | NOACTIVATE
            "KnowAskSplashBoard", "", 0x80000000,  # WS_POPUP
            x, y, _BOARD_W, _BOARD_H, None, None, hinst, None,
        )
        if not hwnd:
            return
        _BOARD["hwnd"] = hwnd
        H = ctypes.c_void_p
        user32.SetTimer(H(hwnd), 1, 60, None)
        user32.ShowWindow(H(hwnd), 5)  # SW_SHOW
        from ctypes import wintypes

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
    except Exception:
        pass


def splash_show(text: str = "正在启动…") -> None:
    """双击之后先把启动牌立起来，再干重活。重复调用是安全的。"""
    _BOARD["text"] = text
    if _BOARD["thread"] is not None:
        return
    thread = threading.Thread(target=_board_loop, daemon=True, name="splash-board")
    _BOARD["thread"] = thread
    thread.start()


def pick_port(start: int = PORT_START, tries: int = PORT_TRIES) -> int:
    """从 start 开始找一个能绑上的端口。"""
    for port in range(start, start + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return 0


def healthy(port: int, timeout: float = 1.0) -> bool:
    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{port}/api/health", timeout=timeout
        ) as resp:
            return resp.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


def server_version(port: int, timeout: float = 1.2) -> str:
    """问一下正在跑的那个实例是哪一版。问不到就返回空串。"""
    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{port}/api/health", timeout=timeout
        ) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        return str(data.get("version") or "")
    except (urllib.error.URLError, OSError, ValueError, TypeError):
        return ""


def find_browser() -> str | None:
    """优先 Edge，其次 Chrome。都是 Chromium 内核，才有 --app 无地址栏窗口。"""
    candidates = [
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("LOCALAPPDATA", ""))
        / "Google/Chrome/Application/chrome.exe",
    ]
    for path in candidates:
        try:
            if path.is_file():
                return str(path)
        except OSError:
            continue
    return None


def allow_mic(profile: Path, port: int) -> None:
    """把本机地址写进浏览器的"麦克风允许名单"，省掉权限气泡。

    为什么不直接用 --use-fake-ui-for-media-stream：那个开关的意思是"假装用户
    已经点了允许"，属于 Chromium 眼里的危险开关，窗口顶部会一直挂一条
    "你使用的是不受支持的命令行标记"的黄色警告，吓人还关不掉。
    这里改成走正规的权限存储：在那个浏览器配置目录的 Preferences 里写一条
    站点授权，效果一样是免询问，但没有任何警告条，用户也能在浏览器设置里
    自己改回去。

    Preferences 由浏览器自己维护，所以只在启动前（浏览器没在跑的时候）写，
    失败就算了——最坏情况只是弹一次权限气泡、点允许即可。
    """
    pref = profile / "Default" / "Preferences"
    try:
        pref.parent.mkdir(parents=True, exist_ok=True)
        data: dict = {}
        if pref.exists():
            try:
                data = json.loads(pref.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
        if not isinstance(data, dict):
            data = {}
        section = data.setdefault("profile", {})
        if not isinstance(section, dict):
            section = data["profile"] = {}
        cs = section.setdefault("content_settings", {})
        if not isinstance(cs, dict):
            cs = section["content_settings"] = {}
        exceptions = cs.setdefault("exceptions", {})
        if not isinstance(exceptions, dict):
            exceptions = cs["exceptions"] = {}
        mic = exceptions.setdefault("media_stream_mic", {})
        if not isinstance(mic, dict):
            mic = exceptions["media_stream_mic"] = {}
        # Chromium 的时间戳是"1601 年以来的微秒数"
        stamp = int((time.time() + 11_644_473_600) * 1_000_000)
        mic[f"http://127.0.0.1:{port},*"] = {"setting": 1, "last_modified": str(stamp)}
        tmp = pref.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(pref)
    except OSError:
        pass


def open_window(url: str, profile: Path, port: int) -> subprocess.Popen | None:
    """开一个没有地址栏、像软件一样的窗口。拿不到浏览器就退回系统默认浏览器。"""
    exe = find_browser()
    if not exe:
        import webbrowser

        webbrowser.open(url)
        return None
    allow_mic(profile, port)
    args = [
        exe,
        f"--app={url}",
        f"--user-data-dir={profile}",
        "--no-first-run",
        "--no-default-browser-check",
        # 关掉"要不要翻译这个页面"的气泡：它会盖在启动画面上，看着像弹广告
        "--lang=zh-CN",
        "--disable-features=Translate,TranslateUI,msEdgeTranslate,msEdgeMiniMenu,EdgeMiniMenu",
        # 窗口直接最大化：写死尺寸在高分屏上会把右侧按钮切掉，最大化永远刚好铺满
        "--start-maximized",
    ]
    try:
        # 必须显式给空句柄：本程序没有控制台，子进程继承到无效的 stdout 会直接退出
        return subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=0x08000000,  # CREATE_NO_WINDOW
        )
    except OSError:
        import webbrowser

        webbrowser.open(url)
        return None


def native_available() -> bool:
    """能不能用自带窗口（pywebview + WebView2）。

    有它就没有浏览器那条标题栏，最小化/最大化/关闭由页面自己画。
    没有就退回原来的浏览器窗口，绝不让软件起不来。
    """
    # 自带窗口（pywebview）目前只在源码方式下稳，打包版实测会崩在 .NET 初始化那一步，
    # 所以默认还是浏览器窗口；想试新壳可以设环境变量 KNOWASK_SHELL=native。
    if os.environ.get("KNOWASK_SHELL", "").lower() != "native":
        return False
    try:
        import importlib.util

        return importlib.util.find_spec("webview") is not None
    except Exception:
        return False


class _ShellApi:
    """页面里的三个窗口按钮 + 拖窗，都走 Win32。

    不用 pywebview 自己的 minimize/maximize：那几个方法只能在它的界面线程里调，
    从网页那头调过去会报一堆 COM 错误，还不一定生效。直接发系统消息最稳。
    """

    def __init__(self) -> None:
        self._hwnd = None

    def _window(self):
        if self._hwnd and ctypes.windll.user32.IsWindow(self._hwnd):
            return self._hwnd
        for hwnd in find_windows((APP_TITLE,)):
            self._hwnd = hwnd
            return hwnd
        return None

    def win_min(self) -> None:
        hwnd = self._window()
        if hwnd:
            ctypes.windll.user32.ShowWindow(ctypes.c_void_p(hwnd), 6)  # SW_MINIMIZE

    def win_max(self) -> None:
        hwnd = self._window()
        if not hwnd:
            return
        user32 = ctypes.windll.user32
        user32.ShowWindow(ctypes.c_void_p(hwnd), 9 if user32.IsZoomed(ctypes.c_void_p(hwnd)) else 3)

    def win_close(self) -> None:
        hwnd = self._window()
        if hwnd:
            ctypes.windll.user32.PostMessageW(ctypes.c_void_p(hwnd), 0x0010, 0, 0)  # WM_CLOSE

    def win_drag(self) -> None:
        # 让系统接手拖窗：按住顶栏拖动的手感和原生窗口完全一样
        hwnd = self._window()
        try:
            user32 = ctypes.windll.user32
            user32.ReleaseCapture()
            user32.SendMessageW(ctypes.c_void_p(hwnd or user32.GetForegroundWindow()), 0x00A1, 2, 0)
        except Exception:
            pass


def theme_caption(times: int = 1) -> None:
    """把窗口顶上的标题栏刷成软件自己的墨色。

    不刷的话，那一行是系统默认的浅蓝 + 浏览器图标，一眼就是"网页套了个壳"。
    这里只动颜色（DWM 的标题栏属性），最小化/最大化/关闭、拖动、贴边全都还是系统原生的。
    """
    try:
        dwm = ctypes.windll.dwmapi
    except Exception:
        return
    on = ctypes.c_int(1)
    caption = ctypes.c_int(0x000E1016)   # #16100E 墨底（DWM 要 BGR 顺序）
    text = ctypes.c_int(0x00D9E2E8)      # #E8E2D9 米白字
    border = ctypes.c_int(0x00262E3A)    # #3A2E26 边框
    for _ in range(max(1, times)):
        for hwnd in find_windows():
            try:
                dwm.DwmSetWindowAttribute(
                    ctypes.c_void_p(hwnd), 20, ctypes.byref(on), 4
                )  # DWMWA_USE_IMMERSIVE_DARK_MODE
                dwm.DwmSetWindowAttribute(
                    ctypes.c_void_p(hwnd), 35, ctypes.byref(caption), 4
                )  # DWMWA_CAPTION_COLOR
                dwm.DwmSetWindowAttribute(
                    ctypes.c_void_p(hwnd), 36, ctypes.byref(text), 4
                )  # DWMWA_TEXT_COLOR
                dwm.DwmSetWindowAttribute(
                    ctypes.c_void_p(hwnd), 34, ctypes.byref(border), 4
                )  # DWMWA_BORDER_COLOR
            except Exception:
                pass
        time.sleep(0.35)


def launch_ui(primary: str, fallback: str, profile: Path, port: int):
    """开窗口。

    这里有一条踩过的坑：Edge 有时候会把"开窗口"这件事交给已经在跑的浏览器
    进程，自己立刻以 0 退出。以前的做法是"3.5 秒内进程退了就算没开出来，
    换地址再开一次"——于是第一次那个窗口稍后照样出现，用户看到两个知问。
    现在只认窗口：等到窗口出现就算成功；进程退不退不参与判断。
    """
    log = logging.getLogger("launcher")
    proc = open_window(primary, profile, port)
    if proc is None:
        return None

    deadline = time.time() + 30
    while time.time() < deadline:
        if find_windows():
            # 浏览器出来之后会自己重画几次标题栏，多刷两遍盖住它的默认色
            theme_caption(times=3)
            return proc
        time.sleep(0.25)

    # 一个窗口都没等到：只要浏览器进程还活着就是慢，继续等（启动牌一直在转）
    alive = proc is not None and proc.poll() is None
    if alive or profile_browser_alive(profile):
        log.info("浏览器在跑但窗口还没出来，继续等")
        return proc

    log.warning("30 秒没等到窗口，换直接地址再试一次")
    return open_window(fallback, profile, port) or proc


def profile_browser_alive(profile: Path) -> bool:
    """这个程序自己的浏览器进程还在不在（只看它，不碰用户开着的 Edge）。"""
    target = str(profile)
    if not target or not Path(target).exists():
        return False
    quoted = target.replace("'", "''")
    script = (
        "@(Get-CimInstance Win32_Process -Filter \"Name='msedge.exe' or Name='chrome.exe'\" "
        f"| Where-Object {{ $_.CommandLine -like '*{quoted}*' }}).Count"
    )
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            creationflags=0x08000000,
            timeout=15,
        ).stdout
        return out.strip().isdigit() and int(out.strip()) > 0
    except Exception:
        return False


def focus_when_ready(timeout: float = 12.0) -> bool:
    """等已有实例的窗口出现，然后提到最前面。等不到就什么都不做。

    宁可什么都不开，也不能再开一个——重复的窗口就是这里来的。
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        if focus_existing_window():
            return True
        time.sleep(0.3)
    return False


def find_windows(keywords: tuple[str, ...] = ("知问", "KnowAsk")) -> list[int]:
    """按标题找我们的窗口句柄。窗口在不在，是判断"程序还活着吗"最准的信号。"""
    found: list[int] = []
    try:
        user32 = ctypes.windll.user32
    except Exception:
        return found

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def callback(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if not length:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        if any(k in buf.value for k in keywords):
            found.append(hwnd)
        return True

    try:
        user32.EnumWindows(callback, 0)
    except Exception:
        pass
    return found


def kill_tree(pid: int) -> None:
    """连子进程一起结束。/T 只动这一棵树，不会误伤用户其他的浏览器窗口。"""
    if not pid or pid == os.getpid():
        return
    try:
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=0x08000000,
            timeout=10,
        )
    except Exception:
        pass


def kill_profile_processes(profile: Path, wait: bool = False) -> int:
    """杀掉还在占用本程序浏览器配置目录的 msedge / chrome。

    为什么要这一步：Edge 关掉窗口后，偶尔还留一个后台进程攥着
    「程序数据\\browser」里的文件。用户在文件被占着的时候装新版、
    或者卸载，就会失败。只按命令行里的配置目录匹配，不会碰用户自己
    开着的浏览器。

    调用即返回，不等 PowerShell 跑完（DETACHED 进程，父进程退出它也照跑），
    这样关窗到进程消失不会被这步拖慢。
    """
    target = str(profile)
    if not target or not Path(target).exists():
        return 0
    quoted = target.replace("'", "''")
    script = (
        "Get-CimInstance Win32_Process -Filter \"Name='msedge.exe' or Name='chrome.exe'\" "
        f"| Where-Object {{ $_.CommandLine -like '*{quoted}*' }} "
        "| ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    try:
        if wait:
            # 启动前清理：必须等它杀完再开浏览器，否则新窗口会被自己误杀
            subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=0x08000000,
                timeout=15,
            )
        else:
            subprocess.Popen(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=0x00000008 | 0x08000000,  # DETACHED_PROCESS | CREATE_NO_WINDOW
            )
    except Exception:
        return 0
    return 1


def close_stale_windows(keywords: tuple[str, ...] = ("知问", "KnowAsk")) -> int:
    """把旧版留下的窗口关掉（只发 WM_CLOSE，等于用户点右上角那个叉）。

    覆盖安装后最常见的一幕：旧进程被安装程序结束了，但它的窗口还在屏幕上，
    用户点回去看到的仍是旧界面。新版启动时先把这些窗关掉，再开自己的。
    """
    wm_close = 0x0010
    closed = 0
    for hwnd in find_windows(keywords):
        try:
            ctypes.windll.user32.PostMessageW(hwnd, wm_close, 0, 0)
            closed += 1
        except Exception:
            pass
    return closed


def focus_existing_window(keywords: tuple[str, ...] = ("知问", "KnowAsk")) -> bool:
    """把已经开着的窗口提到最前面——用户连点两次时不该出现两个窗口。"""
    found = find_windows(keywords)
    for hwnd in found:
        try:
            user32 = ctypes.windll.user32
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE：最小化的窗口也能还原
            user32.SetForegroundWindow(hwnd)
        except Exception:
            pass
    return bool(found)


# ---------------------------------------------------------------- 主流程

class Launcher:
    def __init__(self) -> None:
        self.home = base_dir()
        self.data_dir = self.home / "程序数据"
        self.library_dir = self.home / "知识库"
        self.port = 0
        self.server = None
        self.server_error = ""
        self.proc: subprocess.Popen | None = None
        self.started_at = time.time()

    # -- 目录 --------------------------------------------------------
    def prepare_dirs(self) -> None:
        """建两个目录，并保证它们是可写的（装在只读位置时换到本机应用数据目录）。"""
        for target in (self.data_dir, self.library_dir):
            target.mkdir(parents=True, exist_ok=True)
        probe = self.data_dir / ".write_test"
        try:
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        except OSError:
            # 装到了需要管理员权限的目录：退到当前用户的应用数据目录
            fallback = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "KnowAsk"
            fallback.mkdir(parents=True, exist_ok=True)
            self.data_dir = fallback / "程序数据"
            self.data_dir.mkdir(parents=True, exist_ok=True)
            message_box(
                f"程序所在文件夹不允许写入，已经把你的资料改存到这里：\n\n{self.data_dir}\n\n"
                "建议把「知问」装到 D 盘再打开，就不用在两个地方找东西了。",
                APP_TITLE,
                0x40,
            )
        for name, text in (("知识库", LIBRARY_HINT), ("程序数据", DATA_HINT)):
            readme = self.home / name / "说明.txt"
            try:
                if not readme.exists():
                    readme.write_text(text, encoding="utf-8-sig")
            except OSError:
                pass

    # -- 日志 --------------------------------------------------------
    def setup_logging(self) -> None:
        import logging
        from logging.handlers import RotatingFileHandler

        handler = RotatingFileHandler(
            self.data_dir / "程序日志.txt", maxBytes=2_000_000, backupCount=2, encoding="utf-8"
        )
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
        )
        root = logging.getLogger()
        root.setLevel(logging.INFO)
        root.addHandler(handler)

    # -- 单实例 ------------------------------------------------------
    def already_running_port(self) -> int:
        """上一次留下的实例还活着，就把它的端口交出来。"""
        state_file = self.data_dir / "运行状态.json"
        try:
            data = json.loads(state_file.read_text(encoding="utf-8"))
            port = int(data.get("port", 0))
        except (OSError, ValueError, TypeError):
            return 0
        return port if port and healthy(port, 0.6) else 0

    def write_state(self) -> None:
        try:
            (self.data_dir / "运行状态.json").write_text(
                json.dumps(
                    {"port": self.port, "pid": os.getpid(),
                     "version": APP_VERSION,
                     "started": time.strftime("%Y-%m-%d %H:%M:%S")},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
        except OSError:
            pass

    def retire_stale_instance(self) -> None:
        """升级后第一件事：把还在跑的旧版本彻底请走。

        0.6.16 之前的版本没有版本号接口，所以"版本对不上"就是旧版。
        不结束它的话，新 exe 会以为"已经有一个在跑"，直接把旧窗口提到前面，
        用户于是永远看到旧界面（这是覆盖安装后仍然没新功能的真实原因）。
        """
        log = logging.getLogger("launcher")
        state_file = self.data_dir / "运行状态.json"
        try:
            pid = int(json.loads(state_file.read_text(encoding="utf-8")).get("pid", 0))
        except (OSError, ValueError, TypeError):
            pid = 0
        if pid:
            kill_tree(pid)
        close_stale_windows()
        try:
            state_file.unlink(missing_ok=True)
        except OSError:
            pass
        log.warning("发现旧版本在跑，已结束并准备启动新版 %s", APP_VERSION)
        time.sleep(0.6)

    # -- 服务 --------------------------------------------------------
    def start_server(self) -> None:
        os.environ["KNOWASK_HOME"] = str(self.home)
        os.environ.setdefault("PYTHONUTF8", "1")

        import uvicorn  # 延迟导入：先算好路径再 import app，避免走错目录

        from app.main import create_app

        app = create_app()
        config = uvicorn.Config(
            app,
            host="127.0.0.1",
            port=self.port,
            log_level="warning",
            access_log=False,
            log_config=None,
        )
        self.server = uvicorn.Server(config)

    def serve_in_thread(self) -> None:
        thread = threading.Thread(target=self.server.run, daemon=True)
        thread.start()

    def boot_server_async(self) -> None:
        """在后台把服务起起来，窗口那边同时在转圈。

        以前是"服务全起好才开窗口"，慢机器上用户双击后十几秒什么都没有，
        以为自己点错了又点一遍。现在两边并行，界面先到，服务随后。
        """
        log = logging.getLogger("launcher")

        def worker() -> None:
            import_started = time.time()
            splash_text("正在载入知识库…")
            try:
                self.start_server()
                log.info("后端就绪，用时 %.2fs", time.time() - import_started)
                self.serve_in_thread()
            except Exception:
                self.server_error = traceback.format_exc(limit=2).strip().splitlines()[-1]
                log.error("服务启动失败\n%s", traceback.format_exc())

        threading.Thread(target=worker, daemon=True, name="boot").start()

    def wait_ready(self) -> bool:
        deadline = time.time() + BOOT_TIMEOUT
        launched_at = time.time()
        while time.time() < deadline:
            if healthy(self.port, 0.6):
                return True
            if self.server_error:
                return False
            # 一分钟还没有任何窗口，说明窗口真的没开出来（用户关掉/浏览器起不来），
            # 别硬等满 4 分钟；慢电脑开窗口十几秒是正常的，所以门槛给到 60 秒
            if time.time() - launched_at > 60 and not find_windows():
                return False
            time.sleep(0.25)
        return False

    # -- 收尾 --------------------------------------------------------
    def connections(self) -> int:
        try:
            return len(getattr(self.server.server_state, "connections", []) or [])
        except Exception:
            return 0

    def watch_ui(self) -> None:
        """盯着窗口，窗口没了就整体退出。

        以前的写法是 `等浏览器进程自己退出`，然后"没连接了再等 180 秒"才收工。
        只要 Edge 把窗口交给别的进程、或者关了窗口还剩个后台进程，这段逻辑
        就一直不结束——KnowAsk.exe 挂着「正在运行」的互斥量，用户重装、卸载
        全被拦下来说"程序正在运行"。现在改成看窗口：窗口没了就走。
        """
        log = logging.getLogger("launcher")
        started = time.time()
        seen = False
        missing = 0.0
        while True:
            time.sleep(0.5)
            if find_windows():
                seen = True
                missing = 0.0
                continue
            missing += 0.5
            proc_gone = self.proc is None or self.proc.poll() is not None
            # 窗口见过、进程也退了：界面确实没了，立刻收工
            if seen and proc_gone:
                log.info("窗口已关闭，进程已退出")
                return
            # 进程还活着但窗口不在了（Edge 转交/后台残留）：给 3 秒宽限
            if seen and missing >= 3.0 and self.connections() == 0:
                log.info("窗口连续 3 秒不在，退出")
                return
            # 窗口压根没开出来（浏览器起不来的极端情况）：别赖着占互斥量
            if not seen and time.time() - started > 25:
                log.warning("25 秒没等到窗口，退出")
                return
            if missing >= 30.0:
                log.warning("窗口长时间不在，强制退出")
                return

    def shutdown(self) -> None:
        # 1) 先灭自己拉起来的浏览器进程树
        if self.proc is not None and self.proc.poll() is None:
            kill_tree(self.proc.pid)
        # 2) 停服务
        try:
            if self.server is not None:
                self.server.should_exit = True
        except Exception:
            pass
        # 3) 再清掉配置目录上的残留（窗口已经转交给别的进程时，1 抓不到）
        kill_profile_processes(self.data_dir / "browser")
        try:
            (self.data_dir / "运行状态.json").unlink(missing_ok=True)
        except OSError:
            pass
        logging.getLogger("launcher").info("已退出")

    def run_native(self, splash_url: str, splash_path: Path, app_url: str, t0: float) -> int:
        """自带窗口：没有浏览器边框，窗口按钮在页面顶栏里。

        启动页先顶上（WebView2 起来要一两秒），服务在后台起，
        就绪之后再把窗口切到主界面，用户全程都能看到东西。
        """
        import webview

        log = logging.getLogger("launcher")
        sw, sh = 1440, 900
        try:
            scr = webview.screens[0]
            sw, sh = int(scr.width), int(scr.height)
        except Exception:
            pass
        w, h = int(sw * 0.94), int(sh * 0.94)
        api = _ShellApi()
        # 启动页直接当 HTML 喂给窗口：走 file:// 时中文安装路径会被转义搞坏（实测报文件找不到）
        page = splash_url
        try:
            html = Path(splash_path).read_text(encoding="utf-8")
            html = html.replace(
                "new URLSearchParams(location.search).get('p') || '8000'",
                f"'{self.port}'",
            )
            page = html
        except Exception:
            logging.getLogger("launcher").warning("内置启动页读不到，改用地址", exc_info=True)
        win = webview.create_window(
            APP_TITLE,
            html=page,
            width=w,
            height=h,
            x=max(0, (sw - w) // 2),
            y=max(0, (sh - h) // 2),
            frameless=True,
            easy_drag=False,
            js_api=api,
            background_color="#16100E",
        )
        logging.getLogger("pywebview").setLevel(logging.CRITICAL)
        threading.Thread(
            target=self._serve_then_switch,
            args=(win, app_url, t0),
            daemon=True,
            name="boot-and-switch",
        ).start()
        splash_close()
        webview.start(
            gui="edgechromium",
            debug=False,
            private_mode=False,
            storage_path=str(self.data_dir / "webview"),
        )
        log.info("窗口已关闭，进程退出")
        self.shutdown()
        return 0

    def _serve_then_switch(self, win, app_url: str, t0: float) -> None:
        """后台起服务。切换由启动页自己跳（页面里轮询 /api/health），
        不在这里调 load_url——那个方法只能在界面线程里用，跨线程会报错。
        """
        log = logging.getLogger("launcher")
        self.boot_server_async()
        deadline = time.time() + BOOT_TIMEOUT
        while time.time() < deadline:
            if healthy(self.port, 0.6):
                log.info("服务就绪，总用时 %.2fs", time.time() - t0)
                return
            if self.server_error:
                log.error("后端起不来：%s", self.server_error)
                return
            time.sleep(0.2)
        log.error("等了 %.0f 秒服务还没就绪", BOOT_TIMEOUT)

    def run(self) -> int:
        t0 = time.time()
        self.prepare_dirs()
        self.setup_logging()
        log = logging.getLogger("launcher")
        log.info("开始启动 %s", APP_VERSION)
        splash_text("正在启动本地服务…")

        running = self.already_running_port()
        if running and healthy(running, 0.8):
            # 已经在跑：同一个版本就把它的窗口提到前面，绝不在这里再开一个
            if server_version(running) == APP_VERSION:
                self.port = running
                focus_when_ready()
                splash_close()
                return 0
            # 版本不一样（多半是刚覆盖安装）——旧实例不能留，否则新功能永远出不来
            self.retire_stale_instance()

        # 0.6.17 起：这一行原来是 kill_profile_processes(..., wait=True)，
        # 它要起一个 PowerShell 去查 Win32_Process，实测光启动 PowerShell 就 2 秒、
        # 查完 3~5 秒（老电脑更久），全压在"还没出现任何界面"的时间里。
        # 现在先只发 WM_CLOSE 把旧窗口关掉（毫秒级），剩下的交给关窗时的清理。
        close_stale_windows()

        self.port = pick_port()
        if not self.port:
            splash_close()
            message_box(
                "本机 8000 附近的端口都被占用了，知问起不来。\n\n"
                "请关掉一些正在运行的软件再试，或者重启电脑。",
                APP_TITLE,
            )
            return 1

        self.write_state()

        # 顺序很关键：先把窗口和"正在启动"画面放出来，再在后台慢慢起服务。
        # 用户双击之后 1~2 秒就能看到东西，不会以为程序没反应又去点第二下。
        splash = Path(__file__).resolve().parent / "app" / "static" / "splash.html"
        if getattr(sys, "frozen", False):
            splash = Path(sys._MEIPASS) / "app" / "static" / "splash.html"
        url = splash.as_uri() + f"?p={self.port}&v={APP_VERSION}" if splash.exists() else f"http://127.0.0.1:{self.port}/"

        app_url = f"http://127.0.0.1:{self.port}/"
        if native_available():
            # 走自带外壳：没有浏览器那条标题栏，最小化/最大化/关闭长在顶栏里
            splash_text("正在准备界面…")
            log.info("使用自带窗口")
            try:
                return self.run_native(url, splash, app_url, t0)
            except Exception:
                log.exception("自带窗口起不来，退回浏览器窗口")
            splash_show("正在启动…")

        splash_text("正在打开窗口…")
        self.proc = launch_ui(
            url, f"http://127.0.0.1:{self.port}/", self.data_dir / "browser", self.port
        )
        log.info("窗口已请求，用时 %.2fs", time.time() - t0)
        # 窗口一出来就把牌子收掉：牌子是置顶的，留着会挡住界面
        splash_close()

        self.boot_server_async()

        if not self.wait_ready():
            # 用户自己把"正在启动"关掉了，不算失败，安静收工
            if not find_windows():
                splash_close()
                self.shutdown()
                return 0
            splash_close()
            detail = self.server_error or "服务没有响应"
            message_box(
                "知问启动失败。\n\n"
                f"原因：{detail}\n\n"
                f"日志在：{self.data_dir / '程序日志.txt'}\n\n"
                "请把日志文件发给开发者，或者重启电脑后再试一次。",
                APP_TITLE,
            )
            self.shutdown()
            return 1

        log.info("服务就绪，总用时 %.2fs", time.time() - t0)
        splash_close()
        # 页面加载完会再重绘一次标题栏，这里补刷，别让它退回浅蓝
        theme_caption(times=2)
        # 窗口是程序的主体：用户关掉它，就等于关掉整个程序
        self.watch_ui()
        self.shutdown()
        return 0


def acquire_mutex(home: Path):
    """按安装目录上锁：同一份程序只允许一个实例，两个副本互不干扰。

    返回句柄表示"我是唯一的那个"；返回 None 表示已经有一个在跑。
    """
    import hashlib

    digest = hashlib.md5(str(home).lower().encode("utf-8")).hexdigest()[:12]
    name = f"Local\\KnowAsk.SingleInstance.{digest}"
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, name)
    if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        kernel32.CloseHandle(handle)
        return None
    return handle


def main() -> int:
    # 第一件事：把启动牌立起来。后面无论慢在哪，用户都看得见"在动"。
    splash_show("正在启动…")
    launcher = Launcher()
    # 给安装 / 卸载程序留的"正在运行"标记：Inno Setup 的 AppMutex 认这个名字
    ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\KnowAsk.Running")
    handle = acquire_mutex(launcher.home)
    if handle is None:
        # 已经有一个在跑（多半是点太快 / 窗口还在开）：等它的窗口，提到前面，
        # 自己安静退出。绝不在这里再开窗，重复窗口就是这么来的。
        splash_close()
        focus_when_ready()
        return 0

    try:
        return launcher.run()
    except Exception:
        detail = traceback.format_exc()
        splash_close()
        try:
            launcher.data_dir.mkdir(parents=True, exist_ok=True)
            (launcher.data_dir / "启动错误.log").write_text(detail, encoding="utf-8")
            location = launcher.data_dir / "启动错误.log"
        except Exception:
            location = Path("程序目录")
        message_box(
            f"知问没能启动。\n\n详细原因已记录在：\n{location}\n\n"
            "常见原因是杀毒软件拦截，或程序文件夹被占用。\n"
            "可以先重启电脑再试，仍然不行就把这个日志文件发给开发者。",
            APP_TITLE,
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
