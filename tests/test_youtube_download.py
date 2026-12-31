"""YouTube download diagnostics and recovery using only isolated local fixtures."""
import io
import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from frametrace import downloads as d
from frametrace.tools import find_yt_dlp
from tests.helpers import ROOT, workspace_temp
from tests.test_v01010 import BILI, DummyProcess, finished

IDS = ("ZJeEhfhyO5Q", "a7KtirwLoyo")
BOT = "ERROR: [youtube] ZJeEhfhyO5Q: Sign in to confirm you’re not a bot. Use --cookies-from-browser"
MESSAGE = "YouTube 要求进行人机验证，当前网络 IP 可能受到限制。请尝试切换网络后重新下载，或稍后重试。"


class YouTubeDownloadTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(workspace_temp("youtube-dl-")))
        self.manager = d.DownloadManager(self.root / "downloads", "fixture")
        self.addCleanup(self.manager.close)

    def test_only_terminal_youtube_bot_check_overrides_login(self):
        url = "https://youtu.be/" + IDS[0]
        self.assertEqual(d.download_error(BOT, url, None), MESSAGE)
        self.assertIn("要求登录", d.download_error(BOT, BILI, None))
        self.assertIn("要求登录", d.download_error(BOT, "https://youtube.com.example.org/x", None))
        self.assertIn("HTTP 403", d.download_error(BOT + "\nERROR: HTTP Error 403", url, None))
        self.assertNotIn("人机验证", d.download_error(BOT.replace("ERROR:", "WARNING:"), url, None))
        for reason, expected in (
            ("Sign in to watch this video", "要求登录"),
            ("Private video. Sign in if you've been granted access", "已隐藏"),
            ("This video is not available in your country", "已隐藏"),
            ("Sign in to confirm your age", "要求登录"),
            ("This video was deleted", "已隐藏"),
        ):
            with self.subTest(reason=reason):
                raw = BOT + "\nERROR: [youtube] ZJeEhfhyO5Q: " + reason
                self.assertIn(expected, d.download_error(raw, url, None))

    def blocked(self, video_id):
        def spawn(args, **kwargs):
            proc = DummyProcess(args, **kwargs)
            line = BOT.replace(IDS[0], video_id)
            if video_id == IDS[1]:
                line = line.replace("’", "'")
            proc.stdout = io.StringIO(line + " https://example.invalid/?sig=secret\n" + "detail\n" * 2000)
            return proc

        with patch.object(subprocess, "Popen", side_effect=spawn) as popen:
            task = finished(self.manager, self.manager.start("https://youtu.be/" + video_id))
        self.assertEqual(popen.call_count, 1)
        self.assertNotIn("--cookies-from-browser", popen.call_args.args[0])
        self.assertEqual((task["status"], task["files"], task["message"]), ("failed", [], MESSAGE))
        self.assertEqual(task["attempts"][0]["category"], "youtube_bot_check")
        self.assertEqual(task["error_code"], "youtube_bot_check")
        self.assertNotIn("secret", json.dumps(task))
        return task

    def test_worker_keeps_safe_diagnosis_beyond_raw_tail(self):
        for video_id in IDS:
            with self.subTest(video_id=video_id):
                self.blocked(video_id)
        self.assertFalse(self.manager.directory.exists())

    def test_retry_uses_existing_quality_and_format_with_local_ytdlp(self):
        ffmpeg = d.find_ffmpeg()
        exe = find_yt_dlp(ROOT)
        if not exe or not ffmpeg or not ffmpeg.with_name("ffprobe" + ffmpeg.suffix).is_file():
            self.skipTest("Local yt-dlp, FFmpeg and FFprobe required")
        encoders = subprocess.check_output([ffmpeg, "-hide_banner", "-encoders"])
        if not all(c in encoders for c in (b"libvpx-vp9 ", b"libopus ", b"libx264 ", b"aac ")):
            self.skipTest("Fixture encoders unavailable")
        formats = []
        for width, height in ((854, 480), (1280, 720)):
            media = self.root / f"{height}.webm"
            subprocess.run([ffmpeg, "-v", "error", "-nostdin", "-f", "lavfi", "-i",
                            f"testsrc2=s={width}x{height}:r=25:d=0.4", "-f", "lavfi", "-i", "sine=d=0.4",
                            "-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8",
                            "-c:a", "libopus", media], check=True, timeout=30)
            formats.append(dict(format_id=str(height), url=media.as_uri(), ext="webm", width=width,
                                height=height, vcodec="vp9", acodec="opus"))
        fixture = self.root / "local.json"
        fixture.write_text(json.dumps(dict(id="fixture", extractor="fixture", title="Fixture", formats=formats)),
                           encoding="utf-8")
        self.manager.executable = exe
        attempt = self.manager._attempt

        def local(task_id, target, args, *rest, **kwargs):
            # Replace only the remote URL with our two local streams, leaving the real selector in place.
            args = args[:args.index("--")] + ["--enable-file-urls", "--load-info-json", str(fixture)]
            return attempt(task_id, target, args, *rest, **kwargs)

        for video_id, quality, mode, size, codecs in (
            (IDS[0], "480p", "original", (854, 480), ("vp9", "opus")),
            (IDS[1], "720p", "editing_mp4", (1280, 720), ("h264", "aac")),
        ):
            with self.subTest(mode=mode):
                self.manager.set_preferences(quality, mode)
                failed = self.blocked(video_id)
                with patch.object(self.manager, "_attempt", local):
                    task = self.manager.start(failed["url"])
                    with self.manager._lock:
                        worker = self.manager._workers.get(task["id"])
                    if worker:
                        worker.join(45)
                    state = self.manager.get(task["id"])
                self.assertEqual(state["status"], "completed", state)
                self.assertEqual((state["download_quality"], state["download_format"]), (quality, mode))
                output = self.manager.directory / state["files"][0]
                self.assertEqual(output.suffix, ".webm" if mode == "original" else ".mp4")
                video, audio = json.loads(subprocess.check_output([
                    ffmpeg.with_name("ffprobe" + ffmpeg.suffix), "-v", "error", "-show_entries",
                    "stream=codec_name,width,height", "-of", "json", output], timeout=15))["streams"]
                self.assertEqual((video["width"], video["height"]), size)
                self.assertEqual((video["codec_name"], audio["codec_name"]), codecs)
