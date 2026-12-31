"""Finder bootstrap. The signed resources are immutable, the per-user workspace is not."""
from __future__ import annotations

from collections.abc import Callable
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading

from .download_files import checked_path

ROOT = Path(__file__).resolve().parents[1]

# AppleScript raises -128 for both the Cancel button and Escape.
_CONFIRM_AI = """on run argv
    set choices to {item 3 of argv, item 4 of argv}
    try
        display dialog (item 2 of argv) buttons choices default button 2 cancel button 1 with title (item 1 of argv)
        return "install"
    on error number -128
        return "cancel"
    end try
end run"""
_AI_READY = """on run argv
    display alert (item 1 of argv) message (item 2 of argv) buttons {item 3 of argv} default button 1
end run"""


def is_bundle(root: Path) -> bool:
    return (sys.platform == "darwin" and root.parts[-3:] == ("Contents", "Resources", "FrameTrace")
            and root.parents[2].suffix == ".app" and (root.parents[1] / "Info.plist").is_file())


def user_workspace(root: Path) -> Path:
    if not is_bundle(root):
        return root
    return checked_path(Path.home().resolve() / "Library/Application Support/FrameTrace")


def configure(root: Path) -> Path:
    if not is_bundle(root):
        raise RuntimeError("Expected the installed FrameTrace application")
    state = user_workspace(root)
    for child in ("data", "data/frametrace.db", "data/downloads", "data/analysis",
                  "tools/analysis", "tools/analysis/cache", "tools/analysis/.venv"):
        checked_path(state / child)
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    data = state / "data"
    data.mkdir(exist_ok=True, mode=0o700)
    os.chdir(state)
    os.environ["PATH"] = os.pathsep.join([str(root / "tools"), str(root / "runtime/node/bin"),
                                         "/usr/bin", "/bin", "/usr/sbin", "/sbin"])
    for key in ("PYTHONHOME", "PYTHONPATH", "NODE_OPTIONS", "NODE_PATH", "__PYVENV_LAUNCHER__"):
        os.environ.pop(key, None)
    os.environ["PYTHONNOUSERSITE"] = "1"
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    return data


def _install_ai(state: Path, get_language: Callable[[], str]) -> None:
    from .launcher import _show_error_dialog
    try:
        checked_path(state / "tools/analysis/.venv")
        checked_path(state / "tools/analysis/cache")
        log = checked_path(state / "data/setup-ai.log")
        with log.open("w", encoding="utf-8") as stream:
            subprocess.run([sys.executable, "-I", "-B", str(ROOT / "scripts/setup_local_ai.py"),
                            "--workspace", str(state), "--backend", "macos", "--language", get_language()],
                           cwd=state, stdout=stream, stderr=subprocess.STDOUT, check=True)
    except (ValueError, OSError, subprocess.SubprocessError):
        if get_language() == "zh":
            _show_error_dialog("本地 AI 初始化失败", "基础功能仍可用。请在数据与日志目录查看 setup-ai.log。")
        else:
            _show_error_dialog("Local AI setup failed",
                               "Basic features are still available. Check setup-ai.log in the data and logs folder.")
    else:
        prompt = (("本地 AI 已就绪", "请从菜单栏退出帧迹，再重新打开。", "好") if get_language() == "zh" else
                  ("Local AI is ready", "Quit FrameTrace from the menu bar, then reopen it.", "OK"))
        subprocess.run(["/usr/bin/osascript", "-e", _AI_READY, "--", *prompt], check=False)


def _confirm_ai(language: str) -> bool:
    from .launcher import _show_error_dialog

    zh = language == "zh"
    prompt = (("本地 AI", "可选组件需要下载数 GB。安装期间请保持帧迹运行，进度见数据目录中的 setup-ai.log。",
               "取消", "安装") if zh else
              ("Local AI", "Optional components require several GB of downloads. Keep FrameTrace running. "
               "Check setup-ai.log in the data folder for progress.", "Cancel", "Install"))
    try:
        result = subprocess.run(["/usr/bin/osascript", "-e", _CONFIRM_AI, "--", *prompt],
                                capture_output=True, encoding="utf-8", check=True)
    except (OSError, subprocess.SubprocessError):
        _show_error_dialog("本地 AI" if zh else "Local AI", "无法打开安装确认对话框。" if zh else
                           "Could not open the setup confirmation dialog.")
        return False
    return result.stdout.strip() == "install"


def menu_items(tray, supervisor):
    from AppKit import NSApplication
    from Foundation import NSObject

    class FrameTraceDelegate(NSObject):
        def applicationShouldHandleReopen_hasVisibleWindows_(self, app, visible):
            supervisor.open_window()
            return True

    # NSApplication's delegate is weak. Keep it alive for the lifetime of the supervisor.
    supervisor.mac_delegate = FrameTraceDelegate.alloc().init()
    NSApplication.sharedApplication().setDelegate_(supervisor.mac_delegate)
    task = None

    def setup(icon, item):
        nonlocal task
        if task and task.is_alive():
            return
        if _confirm_ai(supervisor.language()):
            task = threading.Thread(target=_install_ai, args=(supervisor.data_dir.parent, supervisor.language),
                                    daemon=True)
            task.start()

    def label(_item):
        return "安装或修复本地 AI…" if supervisor.language() == "zh" else "Install or Repair Local AI…"

    return (tray.MenuItem(label, setup),)


def _self_test(data: Path) -> None:
    """Exercise actual bundled binaries, HTTP and both sidecars, without fetching a video."""
    import json
    import http.client
    import markdown, pystray, yt_dlp, yt_dlp_ejs
    from . import __version__, launcher
    from .downloads import find_ffmpeg
    from .preprocess import find_ffprobe
    from .tools import find_yt_dlp
    from .cobalt import find_node
    from server import create_server

    for path, expected, flag in (
        (find_node(ROOT), "runtime/node/bin/node", "--version"),
        (find_yt_dlp(ROOT), "tools/yt-dlp", "--version"),
        (find_ffmpeg(ROOT), "tools/ffmpeg", "-version"),
        (find_ffprobe(workspace=ROOT), "tools/ffprobe", "-version"),
    ):
        if not path or Path(path) != ROOT / expected:
            raise RuntimeError(f"Missing bundled tool: {expected}")
        subprocess.run([str(path), flag], check=True, timeout=30, stdout=subprocess.DEVNULL)
    launcher.build_brand_icon_image(64)
    srv = create_server(0, data_dir=data, ui="react")
    owner = launcher.DesktopSupervisor(srv, data_dir=data, sink=launcher._ensure_stdio(data))
    try:
        owner.start_sidecars(workspace=ROOT)
        owner.start_http()
        conn = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=20)
        try:
            conn.request("GET", "/api/health")
            doc = json.loads(conn.getresponse().read())
        finally:
            conn.close()
        if doc.get("version") != __version__ or not all(doc["capabilities"].get(k) for k in
                ("yt_dlp", "ffmpeg", "cobalt", "douyin_api", "douyin_guest", "download")):
            raise RuntimeError("Incomplete bundled runtime")
    finally:
        owner.shutdown()


def main(smoke: bool = False) -> int:
    import certifi
    from . import launcher

    os.environ["SSL_CERT_FILE"] = certifi.where()
    if smoke:
        with tempfile.TemporaryDirectory(prefix="ft-mac-") as tmp:
            os.environ["HOME"] = str(Path(tmp).resolve())
            try:
                _self_test(configure(ROOT))
            finally:
                os.chdir(ROOT)
        return 0
    data = configure(ROOT)
    return launcher.main(["--data-dir", str(data), "--ui", "react"])
