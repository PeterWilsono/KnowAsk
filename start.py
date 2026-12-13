"""双击启动器：装依赖（仅首次）→ 起服务 → 用独立窗口打开，像桌面软件。

为什么用 Edge/Chrome 的 --app 模式而不是默认浏览器：
默认浏览器会带地址栏、标签页、书签栏，一眼就是"网页"；
--app 打开的是一个没有地址栏的独立窗口，任务栏里也是单独一个图标，
和装好的客户端几乎没有区别，但不用打包 Electron、不占额外内存。
"""
import os
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser

ROOT = os.path.dirname(os.path.abspath(__file__))
os.chdir(ROOT)
PORT = 8000
URL = f"http://127.0.0.1:{PORT}"
DATA = os.path.join(ROOT, "data")
PID_FILE = os.path.join(DATA, "server.pid")

CHROMIUM_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe"),
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
]


def healthy() -> bool:
    try:
        with urllib.request.urlopen(URL + "/api/health", timeout=1.5) as r:
            return r.status == 200
    except Exception:
        return False


def port_busy() -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def ensure_deps() -> None:
    try:
        import fastapi, uvicorn, sqlalchemy, httpx, jieba, numpy  # noqa: F401
        import docx, pypdf, dotenv, multipart  # noqa: F401
        import pptx, openpyxl  # noqa: F401  # PPT / Excel 解析
        return
    except ImportError:
        pass
    print("首次运行：正在安装依赖，约需半分钟…")
    subprocess.check_call(
        [sys.executable, "-m", "pip", "install", "-r", "requirements.txt",
         "--quiet", "--disable-pip-version-check"]
    )


def open_app(url: str) -> None:
    """优先用 Chromium 的 --app 模式开独立窗口；都没有才退回默认浏览器。"""
    flags = 0
    if os.name == "nt":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    for path in CHROMIUM_CANDIDATES:
        if path and os.path.exists(path):
            try:
                subprocess.Popen(
                    [path, f"--app={url}", "--window-size=1280,880", "--no-first-run",
                     "--disable-features=Translate"],
                    creationflags=flags, close_fds=True,
                )
                return
            except OSError:
                continue
    webbrowser.open(url)


def main() -> None:
    os.makedirs(DATA, exist_ok=True)

    if healthy():
        open_app(URL)
        return

    # 端口被占但还没就绪：等它就绪（可能是上一次启动还在初始化）
    if port_busy():
        for _ in range(20):
            if healthy():
                open_app(URL)
                return
            time.sleep(0.5)

    ensure_deps()

    flags = 0
    if os.name == "nt":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    with open(os.path.join(DATA, "server.log"), "ab") as log:
        proc = subprocess.Popen(
            [sys.executable, "run.py"],
            stdout=log, stderr=log, stdin=subprocess.DEVNULL,
            creationflags=flags, cwd=ROOT,
        )
    with open(PID_FILE, "w") as f:
        f.write(str(proc.pid))

    for _ in range(80):
        if healthy():
            break
        time.sleep(0.5)

    if healthy():
        open_app(URL)
    else:
        print("启动失败，请查看 data/server.log")
        input("按回车退出…")


if __name__ == "__main__":
    main()
