"""提交前扫一遍：有没有把 Key、个人路径、用户资料带进仓库。

用法：
    python scripts/check_secrets.py            # 扫整个仓库（会跳过 .gitignore 里的目录）
    python scripts/check_secrets.py --staged   # 只扫 git 暂存区里的文件

发现可疑内容会打印文件:行号并退出码 1，方便挂在 pre-commit 或 CI 上。
不是专业密钥扫描器，只认常见形态；宁可多报，不要漏报。
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SKIP_DIRS = {
    ".git", ".venv", "venv", "env", "build", "dist", "release",
    "data", "知识库", "转格式", "程序数据", "__pycache__",
    ".pytest_cache", "node_modules", "htmlcov",
}
TEXT_EXT = {
    ".py", ".js", ".ts", ".html", ".css", ".md", ".txt", ".json", ".yml", ".yaml",
    ".toml", ".ini", ".cfg", ".iss", ".spec", ".bat", ".ps1", ".sh", ".env", ".example",
}
# 太大的文件不必扫（图片、模型、压缩包）
MAX_BYTES = 2 * 1024 * 1024

RULES: list[tuple[str, re.Pattern]] = [
    ("疑似 API Key", re.compile(r"\bsk-[A-Za-z0-9]{20,}")),
    ("疑似 API Key（方舟/AK 形态）", re.compile(r"AKLT[A-Za-z0-9]{16,}")),
    ("Bearer 明文", re.compile(r"Bearer\s+[A-Za-z0-9_\-\.]{24,}")),
    ("疑似私钥", re.compile(r"-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("个人目录", re.compile(r"C:\\Users\\(?!你的名字|Public|Default)[^\\\s\"']+")),
    ("本机绝对路径", re.compile(r"[A-Z]:\\(?:360\\|temp\\|Users\\Peter)")),
    ("内网地址", re.compile(r"\b(?:10|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b")),
]
# 这些是测试里故意写的假 Key，不算问题
ALLOW = re.compile(r"sk-(?:1234567890abcdef|abcdefgh12345678)")


def iter_files(staged: bool):
    if staged:
        out = subprocess.run(
            ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
            cwd=ROOT, capture_output=True, text=True,
        ).stdout
        for line in out.splitlines():
            p = ROOT / line.strip()
            if p.is_file():
                yield p
        return
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        yield path


def main() -> int:
    staged = "--staged" in sys.argv
    hits = 0
    for path in iter_files(staged):
        if path.suffix.lower() not in TEXT_EXT and path.name not in {".env.example"}:
            continue
        try:
            if path.stat().st_size > MAX_BYTES:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            if ALLOW.search(line):
                continue
            for name, rule in RULES:
                if rule.search(line):
                    rel = path.relative_to(ROOT)
                    print(f"{rel}:{lineno}  {name}  {line.strip()[:110]}")
                    hits += 1
    if hits:
        print(f"\n发现 {hits} 处可疑内容，确认后再提交。")
        return 1
    print("没发现 Key、个人路径、内网地址。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
