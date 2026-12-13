# -*- coding: utf-8 -*-
"""启动体验的底线：慢电脑也不能被判死。

用户反馈过"装完第一次打开很久，以为打不开"。这里的断言就是守两件事：
1. 启动等待时间要够长（老电脑超过一分钟是真实存在的）；
2. 启动画面必须一直在动、一直有字，不能看着像卡死。
"""
from __future__ import annotations

from pathlib import Path

import launcher

ROOT = Path(__file__).resolve().parents[1]


def test_boot_timeout_is_generous():
    assert launcher.BOOT_TIMEOUT >= 180, "启动超时太短，慢电脑会被误判为启动失败"


def test_splash_never_gives_up_and_keeps_moving():
    html = (ROOT / "app" / "static" / "splash.html").read_text(encoding="utf-8")
    # 三分钟之前不显示失败，且轮询一直继续
    assert "180" in html
    assert "setTimeout(probe" in html
    # 有一行行往下走的"正在做什么"，让用户看得见进度
    assert 'id="feed"' in html
    assert "setInterval" in html
    # 卡顿时也要给一句人话
    assert "别关窗口" in html
