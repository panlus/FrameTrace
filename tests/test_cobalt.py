"""Loopback official-API fixtures with isolated SQLite and generated A/V."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

from frametrace.cobalt import Cobalt, public_connection
from frametrace.downloads import DownloadManager, find_ffmpeg
from frametrace.sources import SourceError, parse_video_url
from frametrace.storage import LibraryStore
from frametrace.tools import ToolError


class CobaltFixtures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.mkdtemp(prefix="frametrace-cobalt-tests-"))
        sample = cls.root / "fixture.mp4"
        subprocess.run([find_ffmpeg(), "-v", "error", "-f", "lavfi", "-i", "color=size=32x32",
                        "-f", "lavfi", "-i", "anullsrc", "-t", "0.2", str(sample)], check=True)
        cls.media = sample.read_bytes()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                cls.request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(cls.reply).encode())

            def do_GET(self):
                self.send_response(200 if self.path == "/tunnel?id=fixture" else 404)
                self.send_header("Content-Disposition", 'attachment; filename="Tunnel work.mp4"')
                self.end_headers()
                self.wfile.write(cls.media)

        cls.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.http.serve_forever, daemon=True).start()
        cls.client = Cobalt(Mock(poll=lambda: None), cls.http.server_port)
        cls.addClassCleanup(cls.http.server_close)
        cls.addClassCleanup(cls.http.shutdown)

    def test_download_publish_and_reload(self):
        type(self).reply = {"status": "tunnel", "url": self.client.origin + "/tunnel?id=fixture", "filename": "clip.mp4"}
        folder = self.root / "downloads"
        store = LibraryStore(self.root / "fixture.db", folder)
        dm = DownloadManager(folder, None, store)
        self.addCleanup(dm.close)
        dm.cobalt = self.client
        cases = {"vimeo": "https://vimeo.com/123", "instagram": "https://instagram.com/reel/a",
                 "tiktok": "https://www.tiktok.com/@name/video/123", "x": "https://twitter.com/name/status/123",
                 "pinterest": "https://www.pinterest.com/pin/123", "reddit": "https://www.reddit.com/r/test/comments/abc/title"}
        for source, url in cases.items():
            with self.subTest(source=source):
                video = parse_video_url(url + ("?tracking=example" if source != "vimeo" else ""))
                self.assertEqual(video["source"], source)
                self.assertFalse(video["verified"])
                store.save({"url": video["url"]}, confirmed_metadata={
                    "url": video["url"], "verified": True, "title": "Saved work", "author": "Saved author"
                } if source == "vimeo" else None)
                self.assertEqual(store.list(source=source)["filtered"], 1)
                task = dm.start(video["url"])
                for _ in range(200):
                    task = dm.get(task["id"])
                    if task["status"] in ("completed", "failed"):
                        break
                    time.sleep(.025)
                self.assertEqual(task["status"], "completed", task)
                if source == "vimeo":
                    self.assertEqual(task["files"], ["Saved work - Saved author.mp4"])
                else:
                    self.assertTrue(task["files"][0].startswith("Tunnel work - "), task["files"])
                self.assertTrue(self.request["alwaysProxy"])
                self.assertEqual((folder / task["files"][0]).read_bytes(), self.media)
        self.assertEqual(len(store.list_downloads()), 6)
        self.assertNotIn("/tunnel", str(store.list_downloads()))

    def test_incomplete_card_public_failure(self):
        url = "https://vimeo.com/123"
        store = LibraryStore(self.root / "unresolved.db")
        item, _ = store.save({"url": url})
        manager = DownloadManager(store.download_directory, None, store)
        with patch("frametrace.downloads.Resolver._vimeo_public", side_effect=ToolError("offline")):
            info = manager._cobalt_archive(url, ["vimeo_123_720p.mp4"], {"duration": "12.5"})
            self.assertEqual(info, {"title": "Vimeo 123", "uploader": None})
            self.assertEqual(store.get(item["id"])["duration"], 12.5)
            self.assertFalse(store.get(item["id"])["verified"])
            info = manager._cobalt_archive(url, ["Another work.mp4"], {"tags": {"ARTIST": "An artist"}})
            self.assertEqual(info, {"title": "Another work", "uploader": "An artist"})
            self.assertEqual(store.get(item["id"])["author"], "An artist")
            self.assertFalse(store.get(item["id"])["verified"])
        with patch("frametrace.downloads.Resolver._vimeo_public", return_value={
                "url": url, "verified": True, "title": "Public title", "author": "Public author"}):
            info = manager._cobalt_archive(url, [], {})
            self.assertEqual(info["uploader"], "Public author")
            self.assertEqual(store.get(item["id"])["title"], "Public title")

    def test_rejected_responses(self):
        for reply, message in [
            ({"status": "picker"}, "多项"), ({"status": "error", "error": {"code": "error.api.fetch.empty"}}, "未找到"),
            ({"status": "tunnel", "filename": "clip.mp4", "url": self.client.origin + "/other"}, "来源"),
            ({"status": "tunnel", "filename": "clip.mp4", "url": "http://127.0.0.1:1/tunnel"}, "来源"),
            ({"status": "redirect", "filename": "clip.mp4", "url": "https://example.org/file"}, "受管隧道"),
            ({"status": "tunnel", "filename": "img.png"}, "不是支持的视频")]:
            type(self).reply = reply
            with self.subTest(reply=reply), self.assertRaisesRegex(ToolError, message):
                self.client.download("https://vimeo.com/123", self.root, lambda *_: None)

    def test_routes(self):
        self.assertEqual(parse_video_url("https://v.redd.it/abc/?token=test")["url"], "https://v.redd.it/abc")
        for url in ["https://evil.reddit.com/comments/abc", "https://reddit.com/gallery/abc",
                    "https://v.redd.it/abc/DASH_720.mp4", "https://x.com/user", "https://pinterest.com/a"]:
            with self.subTest(url=url), self.assertRaises(SourceError):
                parse_video_url(url)

    def test_redirect_address_policy(self):
        for address in ["127.0.0.1", "::1", "198.18.0.1", "10.0.0.1", "224.0.0.1"]:
            with patch("socket.getaddrinfo", return_value=[(0, 0, 0, "", (address, 443))]), self.assertRaises(ToolError):
                public_connection(urlsplit("https://cdn.example/file"))


    def test_public_redirect_transport(self):
        from io import BytesIO
        type(self).reply = {"status": "redirect", "url": "https://cdn.example/file?sig=fixture", "filename": "video.mp4"}
        response = Mock(status=200, read1=BytesIO(self.media).read1)
        response.getheader.return_value = str(len(self.media))
        conn = Mock()
        conn.getresponse.return_value = response
        with patch("frametrace.cobalt.public_connection", return_value=conn):
            path = self.client.download("https://vimeo.com/123", self.root, lambda *_: None, always_proxy=False)
        self.assertEqual(path.read_bytes(), self.media)
        self.assertNotIn("sig", path.name)

    def test_audio_only_or_invalid_media_cannot_publish(self):
        from frametrace.downloads import RESULT_PREFIX, final_media
        folder = self.root / "audio-only"
        folder.mkdir()
        file = folder / "media.mp4"
        subprocess.run([find_ffmpeg(), "-v", "error", "-f", "lavfi", "-i", "anullsrc", "-t", "0.2", str(file)], check=True)
        self.assertEqual(final_media(RESULT_PREFIX + json.dumps({"filepath": str(file)}), folder, find_ffmpeg()), [])

    def test_cancel_while_receiving(self):
        started = threading.Event()
        release = threading.Event()
        def receive(url, folder, tick, **kwargs):
            started.set()
            release.wait(3)
            tick(1, 2)
            self.fail("cancelled download continued")
        dm = DownloadManager(self.root / "cancel-downloads", None)
        dm.cobalt = Mock(download=receive)
        try:
            task = dm.start("https://v.redd.it/abc")
            self.assertTrue(started.wait(3))
            dm.cancel(task["id"])
            release.set()
            for _ in range(100):
                task = dm.get(task["id"])
                if task["status"] == "cancelled":
                    break
                time.sleep(.025)
            self.assertEqual(task["status"], "cancelled")
            self.assertFalse(task["files"])
        finally:
            release.set()
            dm.close()

    def test_vimeo_engine_selection(self):
        from frametrace.cobalt import CompatibilityError
        for cookies, error, fallback in [(None, CompatibilityError("unsupported"), True),
                                        (None, ToolError("private"), False), ("edge", ToolError("unused"), True)]:
            dm = DownloadManager(self.root / "selection", "fixture")
            dm.cobalt = Mock()
            dm.cobalt.download.side_effect = error
            try:
                with patch.object(dm, "_attempt", side_effect=ToolError("fixture stopped")) as ytdlp:
                    task = dm.start("https://vimeo.com/123", cookies)
                    for _ in range(100):
                        if dm.get(task["id"])["status"] == "failed":
                            break
                        time.sleep(.025)
                    self.assertEqual(dm.cobalt.download.called, cookies is None)
                    self.assertEqual(ytdlp.called, fallback)
                    if ytdlp.called:
                        self.assertEqual("--cookies-from-browser" in ytdlp.call_args.args[2], bool(cookies))
            finally:
                dm.close()
