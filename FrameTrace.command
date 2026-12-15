#!/bin/bash
# FrameTrace 帧迹 · macOS 双击启动器 (要求 Python >= 3.12)
set -e
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

PYTHON_BIN=""
for candidate in \
    "$SCRIPT_DIR/.venv/bin/python" \
    "/opt/homebrew/opt/python@3.12/bin/python3.12" \
    "/usr/local/opt/python@3.12/bin/python3.12" \
    "/opt/homebrew/bin/python3.12" \
    "/usr/local/bin/python3.12" \
    "/opt/homebrew/bin/python3" \
    "/usr/local/bin/python3" \
    "$(command -v python3 2>/dev/null || true)"; do
    if [ -n "$candidate" ] && [ -x "$candidate" ]; then
        if "$candidate" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)" >/dev/null 2>&1; then
            PYTHON_BIN="$candidate"
            break
        fi
    fi
done

if [ -z "$PYTHON_BIN" ]; then
    osascript -e 'display alert "FrameTrace 帧迹" message "未检测到 Python 3.12 或更高版本。请先双击 setup-macos.command（或运行 brew install python@3.12 yt-dlp ffmpeg node）。" as critical' >/dev/null 2>&1 || true
    echo "未检测到 Python 3.12+。请先运行 ./setup-macos.command 或 brew install python@3.12。"
    exit 1
fi

echo "FrameTrace 帧迹正在运行中（关闭窗口或点击菜单栏图标中的「退出帧迹」即可停止）..."
exec "$PYTHON_BIN" -B -m frametrace.launcher "$@"
