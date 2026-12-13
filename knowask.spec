# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：onedir + 无控制台。

为什么用 onedir 不用 onefile：onefile 每次启动都要把上百 MB 解压到临时目录，
冷启动多等 3～5 秒，而且杀软对"自解压 exe"更敏感。onedir 装完直接跑。
"""
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

datas = [
    ("app/static", "app/static"),      # 前端页面 + 启动画面
    ("data/lexicon.txt", "data"),      # 领域词典（可选，缺了也能跑）
]
binaries = []
datas += collect_data_files("jieba")   # jieba 的词典是数据文件，不打进去会崩
# OCR 模型（约 15MB）必须跟着走，否则装机后第一次识别会去联网找模型
datas += collect_data_files("rapidocr_onnxruntime")

hiddenimports = (
    collect_submodules("uvicorn")
    + collect_submodules("anyio")
    # 转格式那几个引擎都是在函数里 import 的，显式补上最关键的几个；
    # 不整包 collect（会把 win32comext/pythonwin 这类没用的也拖进来，白胖十几兆）
    + ["app.main", "dotenv", "pythoncom", "pywintypes",
       "win32com.client", "win32com.client.dynamic",
       "docx", "pptx", "openpyxl", "PIL.Image", "pypdf", "pymupdf",
       # 图片识别：引擎本身、推理后端、图像预处理
       "rapidocr_onnxruntime", "onnxruntime", "cv2", "shapely", "pyclipper"]
)

excludes = [
    "tkinter", "matplotlib", "IPython", "pytest", "playwright",
    "pandas", "scipy", "notebook", "PyQt5", "PySide2", "setuptools",
    # pywin32 里我们用不到的几块
    "win32comext", "pythonwin", "isapi", "adodbapi",
]

# 自带窗口（pywebview + WebView2）：DLL、托管程序集、pythonnet 运行时都要带上，
# 少一个装完就只剩浏览器窗口，顶栏还是浏览器那条。
for _pkg in ("webview", "pythonnet", "clr_loader"):
    try:
        _d, _b, _h = collect_all(_pkg)
        datas += _d
        binaries += _b
        hiddenimports += _h
    except Exception:
        pass

a = Analysis(
    ["launcher.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

# opencv 自带一个 39MB 的视频解码 dll（ffmpeg）。我们只拿它做图像预处理，
# 从来不读视频，直接剔掉，安装包能瘦一圈。
a.binaries = [
    b for b in a.binaries
    if "opencv_videoio_ffmpeg" not in b[0].lower()
]

pyz = PYZ(a.pure)

# 说明：PyInstaller 自带的 Splash 在 onedir 模式下实测不显示（资源没进 exe），
# 所以启动牌由 launcher.py 自己用 Win32 画（见 splash_board 那段），
# 不依赖 tkinter，包也不会因此变大。

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="KnowAsk",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="installer/knowask.ico",
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="KnowAsk",
)
