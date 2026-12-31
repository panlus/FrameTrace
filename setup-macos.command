#!/bin/bash
# FrameTrace 帧迹 · macOS 一键环境初始化脚本
set -e
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

echo "============================================================"
echo " FrameTrace 帧迹 v1.1.7 · macOS 一键环境初始化"
echo "============================================================"

if command -v brew >/dev/null 2>&1; then
    echo "[1/4] 检测 Homebrew 工具 (python@3.12 / yt-dlp / ffmpeg / node)..."
    for pkg in python@3.12 yt-dlp ffmpeg node; do
        if ! brew list "$pkg" >/dev/null 2>&1; then
            echo "  正在通过 Homebrew 安装 $pkg ..."
            brew install "$pkg"
        else
            echo "  已安装 $pkg"
        fi
    done
else
    echo "[提示] 未检测到 Homebrew (https://brew.sh)。将尝试使用系统已有 python3.12+ / yt-dlp / ffmpeg / node。"
fi

PYTHON_BIN=""
for candidate in \
    "/opt/homebrew/opt/python@3.12/bin/python3.12" \
    "/usr/local/opt/python@3.12/bin/python3.12" \
    "/opt/homebrew/bin/python3.12" \
    "/usr/local/bin/python3.12" \
    "/opt/homebrew/opt/python@3.13/bin/python3.13" \
    "/usr/local/opt/python@3.13/bin/python3.13" \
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
    echo "错误：未找到 Python 3.12+，请先安装 Homebrew (https://brew.sh) 后重新双击本脚本。"
    exit 1
fi

echo "[2/4] 创建主服务环境 (.venv: markdown / pystray / Pillow) 与初始化 Cobalt 侧车..."
"$PYTHON_BIN" -m venv "$SCRIPT_DIR/.venv"
"$SCRIPT_DIR/.venv/bin/python" -m pip install --upgrade pip
"$SCRIPT_DIR/.venv/bin/python" -m pip install "markdown>=3.6" "pystray>=0.19.5" "Pillow>=10.0"

if ! command -v node >/dev/null 2>&1 || ! node -e 'process.exit(Number(process.versions.node.split(".")[0]) >= 22 ? 0 : 1)'; then
    echo "  [提示] Cobalt 需要 Node.js 22 或更高版本。请安装或升级 node 后重跑本脚本。"
elif ! command -v npx >/dev/null 2>&1; then
    echo "  [提示] 未检测到 npx，请修复 Node.js 安装后重跑本脚本。"
elif (cd "$SCRIPT_DIR/tools/cobalt" && npx --yes pnpm@9 install --prod --frozen-lockfile) &&
    "$SCRIPT_DIR/.venv/bin/python" -B -c 'from pathlib import Path; from frametrace.cobalt import Cobalt; Cobalt.start(Path.cwd()).close()'; then
    echo "  Cobalt 11.7.1 已通过本机启动检查。"
else
    echo "  [提示] Cobalt 安装或启动检查失败。请检查依赖后重跑本脚本补装，部分平台下载暂不可用。"
fi

chmod +x "$SCRIPT_DIR/FrameTrace.command" "$SCRIPT_DIR/setup-macos.command" 2>/dev/null || true

UI_LANGUAGE="$("$PYTHON_BIN" -B -c 'from pathlib import Path; from frametrace.settings import desktop_language; print(desktop_language(Path.cwd() / "data"))')"
if [[ "$UI_LANGUAGE" == "en" ]]; then
    AI_PROMPT="[3/4] Install or repair shot detection, Whisper transcription and vocal separation? Dependencies and models may require several GB. Apple Silicon requires compatible PyTorch. [y/N] "
    AI_SKIPPED="Skipped local AI setup."
    DY_PROMPT="[4/4] Set up optional Douyin support (requires Python 3.12 or 3.13)? [y/N] "
    DY_VERSION="Douyin support requires Python 3.12 or 3.13. Run brew install python@3.12 and try again."
    DY_SKIPPED="Skipped Douyin setup."
else
    AI_PROMPT="[3/4] 是否安装或修复镜头切分、Whisper 转录与人声分离（依赖和首次使用的模型可能需数 GB，Apple Silicon 需兼容的 PyTorch）？[y/N] "
    AI_SKIPPED="已跳过本地 AI 环境初始化。"
    DY_PROMPT="[4/4] 是否初始化可选抖音视频解析环境（需 Python 3.12/3.13）？[y/N] "
    DY_VERSION="提示：抖音解析组件当前要求 Python 3.12 或 3.13，请通过 brew install python@3.12 安装后重跑。"
    DY_SKIPPED="已跳过可选抖音解析环境初始化。"
fi

echo ""
read -r -p "$AI_PROMPT" REPLY_AI
if [[ "$REPLY_AI" =~ ^[Yy]$ ]]; then
    "$PYTHON_BIN" -B "$SCRIPT_DIR/scripts/setup_local_ai.py" --language "$UI_LANGUAGE"
else
    echo "$AI_SKIPPED"
fi

echo ""
read -r -p "$DY_PROMPT" REPLY_DY
if [[ "$REPLY_DY" =~ ^[Yy]$ ]]; then
    if "$PYTHON_BIN" -c "import sys; raise SystemExit(0 if (3, 12) <= sys.version_info < (3, 14) else 1)" >/dev/null 2>&1; then
        "$PYTHON_BIN" -B "$SCRIPT_DIR/scripts/setup_local_ai.py" --douyin-only --language "$UI_LANGUAGE"
    else
        echo "$DY_VERSION"
    fi
else
    echo "$DY_SKIPPED"
fi

echo ""
echo "初始化完成！现在双击 FrameTrace.command 即可启动帧迹。"
