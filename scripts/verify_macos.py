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


SYSTEM = "/usr/bin:/bin:/usr/sbin:/sbin"


def run(*args, **kwargs):
    subprocess.run(args, check=True, timeout=kwargs.pop("timeout", 180), **kwargs)


def check_components(root, home, version):
    """Only the fixture URL and the simulated GitHub response are substituted."""
    from functools import partial
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    from unittest.mock import patch

    from frametrace import __version__, downloads, updates
    from frametrace.download_format import editing_copy, inspect_tracks
    from frametrace.tools import Resolver, find_yt_dlp

    exe, ff = find_yt_dlp(root), downloads.find_ffmpeg()
    if __version__ != version or not exe or not ff or Path(exe).parent != root / "tools" or ff.parent != root / "tools":
        raise RuntimeError("Unexpected build version or non-bundled media tools")
    print(subprocess.check_output([ff, "-version"], text=True).splitlines()[0], flush=True)
    work = home / "media-check"
    work.mkdir()
    major, minor, patchlevel = updates.version_tuple(version)
    newer = f"{major}.{minor}.{patchlevel + 1}"
    base = f"https://github.com/{updates.REPOSITORY}/releases"
    release = dict(tag_name=f"v{newer}", draft=False, prerelease=False, assets=[
        dict(browser_download_url=f"{base}/download/v{newer}/FrameTrace-macOS-{newer}-{arch}.dmg")
        for arch in ("arm64", "x86_64")])
    with patch.object(updates, "latest_release", return_value=release):
        info = updates.UpdateStore(work, work).perform({"action": "check"})
    if not info.get("notify") or info.get("url") != f"{base}/tag/v{newer}" or info.get("platform"):
        raise RuntimeError("Expected release page for split DMGs")
    print("Simulated update to", newer, "uses the release page for both chip choices", flush=True)

    manager = downloads.DownloadManager(work / "outputs", exe)

    def download(url, mode):
        manager.set_preferences("480p" if url.startswith("https:") else "best", mode)
        task = manager.start(url)
        deadline = time.monotonic() + 55
        while time.monotonic() < deadline:
            item = manager.get(task["id"])
            if item["status"] in ("failed", "cancelled", "completed"):
                break
            time.sleep(.1)
        else:
            manager.cancel(task["id"])
            raise TimeoutError("Download timed out")
        if item["status"] != "completed" or len(item["files"]) != 1 or item["download_format"] != mode:
            raise RuntimeError(f"Unexpected {mode} queue result")
        file = manager.directory / item["files"][0]
        run(ff, "-nostdin", "-v", "error", "-xerror", "-i", file, "-map", "0:v:0",
            "-map", "0:a?", "-f", "null", "-", stderr=subprocess.DEVNULL)
        return file

    class Quiet(SimpleHTTPRequestHandler):
        extensions_map = {".mkv": "video/x-matroska"}

        def log_message(self, *args):
            pass

    fixtures = work / "samples"
    fixtures.mkdir()
    clip = fixtures / "clip.mkv"
    src = ("-v", "error", "-f", "lavfi", "-i", "color=s=128x96:r=30000/1001:d=1")
    run(ff, *src, "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=1",
        "-c:v", "mpeg4", "-c:a", "pcm_s16le", clip)
    try:
        with ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(fixtures))) as http:
            thread = Thread(target=http.serve_forever, daemon=True)
            thread.start()
            url = f"http://127.0.0.1:{http.server_port}/clip.mkv"
            try:
                # Keep the public URL parser unchanged. Only this synthetic source is local.
                with patch.object(downloads, "parse_video_url", return_value={"url": url, "source": "youtube"}):
                    if download(url, "original").read_bytes() != clip.read_bytes():
                        raise RuntimeError("Original streams changed")
                    edited = inspect_tracks(download(url, "editing_mp4"), ff)
                    if not edited.mp4 or edited.needs_encoding or len(edited.audio) != 1:
                        raise RuntimeError("Expected H.264 + AAC")
            finally:
                http.shutdown()
                thread.join(5)
        # A generic HTTP stream needs both tracks. Test the silent remux directly.
        def remux(args, output, phase):
            if phase != "remuxing" or "-bsf:v" not in args:
                raise RuntimeError("Expected setts time-base correction")
            run(*args)

        run(ff, *src, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-an", "-y", clip)
        silent = editing_copy(clip, ff, remux)
        result = subprocess.check_output([ff.with_name("ffprobe" + ff.suffix), "-v", "error",
            "-count_frames", "-show_entries", "stream=avg_frame_rate,nb_read_frames,codec_name",
            "-of", "json", silent], timeout=15)
        tracks = json.loads(result)["streams"]
        if (len(tracks) != 1 or tracks[0]["codec_name"] != "h264"
                or tracks[0]["avg_frame_rate"] != "30000/1001" or tracks[0]["nb_read_frames"] != "30"):
            raise RuntimeError(f"Silent MP4 or setts time-base correction failed: {tracks}")
        print("Loopback yt-dlp queue passed: original and H.264/AAC. Silent 30000/1001 remux passed.", flush=True)

        # Repeat the constant-rate H.264 fixture with primed AAC and audio that needs conversion.
        for audio in ("aac", "pcm_s16le"):
            case = work / audio
            case.mkdir()
            source = case / "input.mkv"
            run(ff, "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=128x96:r=24:d=1",
                "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=1",
                "-c:v", "libx264", "-bf", "3", "-c:a", audio, source)
            media = editing_copy(source, ff, lambda args, output, phase: run(*args))
            run(ff, "-v", "error", "-xerror", "-i", media, "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-")
            check = inspect_tracks(media, ff)
            if not check.mp4 or check.needs_encoding or len(check.audio) != 1:
                raise RuntimeError(f"Unexpected MP4 for {audio}")
        print("24 fps H.264 with AAC or converted PCM decoded successfully.", flush=True)

        # Network access depends on the runner. Log only the stage, not URLs or extractor output.
        for platform, url in (("bilibili", "https://www.bilibili.com/video/BV1xZ4y1G7VC"),
                              ("youtube", "https://www.youtube.com/watch?v=jNQXAC9IVRw")):
            stage = "discovery"
            try:
                meta = Resolver(exe).discover(url, platform)
                if meta.get("status") != "resolved":
                    raise RuntimeError()
                stage = "download"
                tracks = inspect_tracks(download(url, "editing_mp4"), ff)
                if not tracks.mp4 or tracks.needs_encoding:
                    raise RuntimeError()
                print(platform, "public clip: discovered, downloaded and decoded", tracks.size)
            except Exception:
                print(f"::warning::{platform} public clip diagnostic unverified at {stage}")
    finally:
        manager.close()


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
    # Re-enter this verifier with the copied app's interpreter and modules, not the checkout.
    run(root / "runtime/python/bin/python3.12", "-I", "-B", Path(__file__).resolve(),
        "--components", root, home, version, env=env, cwd=home, timeout=360)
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
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts.build_macos import disk_operation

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
    if sys.argv[1] == "--components":
        root, home = Path(sys.argv[2]), Path(sys.argv[3])
        sys.path.insert(0, str(root))
        import certifi
        from frametrace.mac_app import configure

        os.environ["SSL_CERT_FILE"] = certifi.where()
        configure(root)
        check_components(root, home, sys.argv[4])
    else:
        verify(Path(sys.argv[1]).resolve(), sys.argv[2])
