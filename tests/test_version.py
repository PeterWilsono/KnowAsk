# -*- coding: utf-8 -*-
"""版本号必须三处一致：app/version.py、launcher.py、安装脚本。

不一致的后果很实在：装的是新版，启动器却按旧版判重，用户看到的还是旧界面。
"""
from __future__ import annotations

import re
from pathlib import Path

from app.version import __version__

ROOT = Path(__file__).resolve().parents[1]


def test_launcher_version_matches_app():
    text = (ROOT / "launcher.py").read_text(encoding="utf-8")
    found = re.search(r'APP_VERSION\s*=\s*"([\d.]+)"', text)
    assert found, "launcher.py 里找不到 APP_VERSION"
    assert found.group(1) == __version__


def test_installer_version_matches_app():
    text = (ROOT / "installer" / "knowask.iss").read_text(encoding="utf-8")
    found = re.search(r'#define AppVer\s*"([\d.]+)"', text)
    assert found, "knowask.iss 里找不到 AppVer"
    assert found.group(1) == __version__


def test_frontend_version_matches_app():
    text = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    found = re.search(r'const APP_VERSION\s*=\s*"([\d.]+)"', text)
    assert found, "app.js 里找不到 APP_VERSION"
    assert found.group(1) == __version__


def test_window_title_carries_version():
    """窗口标题里带版本号：任务栏上一眼就能确认跑的是新版，不用先找「解读」页。"""
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    title = re.search(r"<title>([^<]*)</title>", html)
    assert title, "index.html 里找不到 <title>"
    assert __version__ in title.group(1), f"标题里没有版本号：{title.group(1)}"
