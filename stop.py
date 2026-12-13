"""双击停止器：按 PID 文件停止，兜底按 8000 端口查杀。"""
import os
import subprocess

ROOT = os.path.dirname(os.path.abspath(__file__))
PID_FILE = os.path.join(ROOT, "data", "server.pid")


def kill(pid: str) -> None:
    subprocess.run(
        ["taskkill", "/PID", pid, "/T", "/F"],
        capture_output=True, text=True,
    )


def main() -> None:
    done = False
    if os.path.exists(PID_FILE):
        with open(PID_FILE) as f:
            pid = f.read().strip()
        if pid:
            kill(pid)
            done = True
        os.remove(PID_FILE)

    out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True).stdout
    for line in out.splitlines():
        if ":8000" in line and "LISTENING" in line:
            kill(line.split()[-1])
            done = True

    print("知问已停止。" if done else "没有发现正在运行的知问。")


if __name__ == "__main__":
    main()