"""Mount a built DMG, install in a disposable Applications directory and start its actual app."""
import http.client
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.build_macos import disk_operation

SYSTEM = "/usr/bin:/bin:/usr/sbin:/sbin"


def run(*args, **kwargs):
    subprocess.run(args, check=True, timeout=180, **kwargs)


def check(app, home, version):
    exe = app / "Contents/MacOS/FrameTrace"
    root = app / "Contents/Resources/FrameTrace"
    tools = root / "tools"
    env = dict(HOME=str(home), PATH=SYSTEM, TMPDIR=str(home) + "/", LANG="en_US.UTF-8")
    for name in ("ffmpeg", "ffprobe", "yt-dlp", "node"):
        if shutil.which(name, path=SYSTEM):
            raise RuntimeError(f"Unexpected system {name}")
    run("/usr/bin/codesign", "--verify", "--strict", "--deep", app)
    run("/usr/bin/lipo", exe, "-verify_arch", platform.machine())
    run(exe, "--self-test", env=env, cwd=home)
    print("Copied app passed embedded CPython, yt-dlp/EJS, FFmpeg, FFprobe, Node and sidecar probes", flush=True)
    media = home / "fixture.mp4"
    run(tools / "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=128x96:d=1",
        "-c:v", "mpeg4", media, env=env, cwd=home)
    run(tools / "ffprobe", "-v", "error", "-show_entries", "stream=codec_name", media, env=env, cwd=home)
    state = home / "Library/Application Support/FrameTrace"
    marker = state / "data/.launcher-instance.json"
    proc = subprocess.Popen([exe], env=env, cwd=home)
    try:
        for _ in range(120):
            if proc.poll() is not None:
                raise RuntimeError(f"App quit early: {proc.returncode}")
            if marker.exists():
                break
            time.sleep(0.5)
        instance = json.loads(marker.read_bytes())
        if instance["pid"] != proc.pid or instance["version"] != version:
            raise RuntimeError("Incorrect application instance")
        time.sleep(4)
        conn = http.client.HTTPConnection("127.0.0.1", instance["port"], timeout=15)
        conn.request("GET", "/api/health")
        health = json.loads(conn.getresponse().read())
        required = ("mac_app", "yt_dlp", "cobalt", "ffmpeg", "douyin_api", "douyin_guest", "download")
        for key in required:
            if health["capabilities"].get(key) is not True:
                raise RuntimeError(f"Unavailable: {key}")
        conn.request("GET", "/")
        page = conn.getresponse()
        if page.status != 200 or b"assets/" not in page.read() or health["version"] != version:
            raise RuntimeError("Unexpected frontend or version")
        if (state / "tools/analysis/.venv").exists() or (root / "data").exists():
            raise RuntimeError("Unexpected AI install or data in app")
        conn.request("POST", "/api/system/shutdown", body=b"{}", headers={
            "Content-Type": "application/json", "X-FrameTrace-Stop-Token": instance["stop_token"]})
        res = conn.getresponse()
        res.read()
        conn.close()
        if res.status != 200 or proc.wait(timeout=40) != 0:
            raise RuntimeError("App failed to exit cleanly")
        print("Native launch, React, HTTP, guest mode and clean shutdown passed:", version, platform.machine())
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=15)
    run("/usr/bin/codesign", "--verify", "--deep", "--strict", app)


def verify(image, version):
    if sys.platform != "darwin":
        raise RuntimeError("macOS required")
    with tempfile.TemporaryDirectory() as temp:
        base = Path(temp).resolve()
        mount = base / "mounted"
        home = base / "帧迹 Clean User"
        app = home / "Applications/FrameTrace.app"
        app.parent.mkdir(parents=True)
        disk_operation("attach", "-readonly", "-nobrowse", "-mountpoint", mount, image)
        try:
            if os.readlink(mount / "Applications") != "/Applications":
                raise RuntimeError("Applications link missing")
            run("/usr/bin/ditto", mount / "FrameTrace.app", app)
        finally:
            disk_operation("detach", mount)
        check(app, home, version)


if __name__ == "__main__":
    verify(Path(sys.argv[1]).resolve(), sys.argv[2])
