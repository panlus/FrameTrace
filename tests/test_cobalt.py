"""Loopback official-API fixtures with isolated SQLite and generated A/V."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import threading
import time
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

from frametrace.cobalt import Cobalt, CobaltFetchError, CompatibilityError, public_connection
from frametrace.downloads import DownloadManager, find_ffmpeg
from frametrace.sources import SourceError, parse_video_url
from frametrace.storage import LibraryStore
from frametrace.tools import ToolError
from tests.helpers import workspace_temp


class CobaltFixtures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(cls.enterClassContext(workspace_temp("cobalt-")))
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
                if not getattr(cls, "anonymous_media", False):
                    self.send_header("Content-Disposition", 'attachment; filename="Tunnel work.mp4"')
                self.send_header("Content-Type", "application/octet-stream")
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

    def test_x_numbered_picker_binds_preview_bookmark_and_download(self):
        from tests.test_v01010 import finished
        from frametrace.tools import Resolver

        post = "https://x.com/user/status/123"
        selected = post + "/video/2"
        folder = self.root / "selected"
        store = LibraryStore(self.root / "selected.db", folder)
        manager = DownloadManager(folder, None, store)
        self.addCleanup(manager.close)
        manager.cobalt = self.client
        result = {"title": "Second", "webpage_url": selected, "duration": 0.2}
        with patch.object(Resolver, "_extract", return_value=result):
            preview = Resolver("mock").resolve(selected)
        store.save({"url": selected}, confirmed_metadata=preview)
        one = {"type": "video", "url": self.client.origin + "/tunnel?id=wrong"}
        two = {"type": "video", "url": self.client.origin + "/tunnel?id=fixture"}
        type(self).reply = {"status": "picker", "picker": [one, two]}
        task = finished(manager, manager.start(selected))
        self.assertEqual(self.request["url"], post)
        self.assertEqual((task["status"], task["url"]), ("completed", selected))
        self.assertEqual((folder / task["files"][0]).read_bytes(), self.media)
        self.assertIsNotNone(store.get_download(selected))
        self.assertIsNone(store.get_download(post))
        self.assertIsNone(store.get_download(post + "/video/1"))
        type(self).reply = {"status": "picker", "picker": [{**one, "type": "photo"}, two]}
        self.assertEqual(finished(manager, manager.start(post))["status"], "completed")
        for url in (post + "/video/1", post + "/video/3"):
            self.assertEqual(finished(manager, manager.start(url))["error_code"], "invalid_media_index")
        type(self).reply = {"status": "tunnel", "url": two["url"]}
        self.assertEqual(finished(manager, manager.start(selected))["error_code"], "invalid_media_index")
        type(self).reply = {"status": "picker", "picker": [one, {**two, "url": "https://example.org/tunnel"}]}
        with self.assertRaisesRegex(ToolError, "来源"):
            self.client.download(selected, folder, lambda *_: None)

    def test_x_silent_animation_publishes_and_decodes_but_instagram_still_needs_audio(self):
        from tests.test_v01010 import finished

        sample = self.root / "animation.mp4"
        subprocess.run([find_ffmpeg(), "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=64x64:rate=25",
                        "-frames:v", "2", "-c:v", "mpeg4", "-an", str(sample)], check=True, timeout=15)
        folder = self.root / "animation"
        store = LibraryStore(self.root / "animation.db", folder)
        manager = DownloadManager(folder, None, store)
        self.addCleanup(manager.close)
        manager.cobalt = self.client
        url = "https://x.com/user/status/123/video/1"
        store.save({"url": url})
        type(self).reply = {"status": "tunnel", "url": self.client.origin + "/tunnel?id=fixture"}
        with patch.object(type(self), "media", sample.read_bytes()):
            task = finished(manager, manager.start(url))
            self.assertEqual(task["status"], "completed", task)
            published = folder / task["files"][0]
            self.assertEqual(published.read_bytes(), self.media)
            self.assertIsNotNone(store.get_download(url))
            subprocess.run([find_ffmpeg(), "-v", "error", "-xerror", "-i", str(published),
                            "-map", "0:v:0", "-f", "null", "-"], check=True, timeout=15)
            other = finished(manager, manager.start("https://www.instagram.com/reel/silent"))
            self.assertEqual(other["status"], "failed", other)
            self.assertIn("双流校验", other["message"])
            self.assertFalse(other["files"])
        self.assertEqual(len(store.list_downloads()), 1)

    def test_x_rejects_audio_cover_static_and_invalid_payloads_named_mp4(self):
        from tests.test_v01010 import finished

        def fixture(name, *args):
            path = self.root / name
            subprocess.run([find_ffmpeg(), "-v", "error", *args, str(path)], check=True, timeout=15)
            return path

        audio = fixture("audio.mp4", "-f", "lavfi", "-i", "anullsrc", "-t", "0.2")
        still = ("-f", "lavfi", "-i", "color=size=32x32", "-frames:v", "1")
        image = fixture("cover.png", *still, "-update", "1")
        covered = fixture("covered.mp4", "-i", str(audio), "-i", str(image), "-map", "0:a", "-map", "1:v",
                          "-c", "copy", "-disposition:v", "attached_pic")
        single = fixture("static.mp4", *still, "-c:v", "mpeg4")
        clip = fixture("faststart.mp4", "-i", str(self.root / "fixture.mp4"), "-c", "copy",
                       "-movflags", "+faststart").read_bytes()
        folder = self.root / "x-rejected"
        store = LibraryStore(self.root / "x-rejected.db", folder)
        manager = DownloadManager(folder, None, store)
        self.addCleanup(manager.close)
        manager.cobalt = self.client
        type(self).reply = {"status": "tunnel", "url": self.client.origin + "/tunnel?id=fixture"}
        for name, payload, code in (
            ("audio", audio.read_bytes(), "no_video"),
            ("attached cover", covered.read_bytes(), "no_video"),
            ("PNG", image.read_bytes(), "unknown_media"),
            ("one frame", single.read_bytes(), "unknown_media"),
            ("headers only", clip[:clip.index(b"mdat") + 4], "unknown_media"),
            ("invalid", b"not a video", "unknown_media"),
        ):
            with self.subTest(name=name), patch.object(type(self), "media", payload):
                task = finished(manager, manager.start("https://x.com/user/status/456"))
                self.assertEqual((task["status"], task.get("error_code")), ("failed", code), task)
                self.assertEqual(task["message"], "此帖未返回可下载的视频。" if code == "no_video"
                                 else "X 媒体未通过 FFprobe 视频流校验。")
                self.assertFalse(task["files"])
        manager.close()
        self.assertFalse(store.list_downloads())
        self.assertFalse(list(folder.glob("*")))
        for task in manager.list():
            self.assertFalse((manager.staging / task["id"]).exists())

    def test_x_failed_validation_only_discards_the_returned_file(self):
        from tests.test_v01010 import finished

        def unexpected_output(url, target, *args, **kwargs):
            (target / "media.other").write_bytes(b"keep")
            clip = target / "media.mp4"
            clip.write_bytes(self.media)
            return clip

        manager = DownloadManager(self.root / "x-extra", None)
        self.addCleanup(manager.close)
        manager.cobalt = Mock(download=unexpected_output)
        task = finished(manager, manager.start("https://x.com/user/status/789"))
        manager.close()
        self.assertEqual(task["status"], "failed", task)
        staging = manager.staging / task["id"]
        self.assertFalse((staging / "media.mp4").exists())
        self.assertEqual((staging / "media.other").read_bytes(), b"keep")

    def test_x_download_messages_hide_upstream_codes_and_keep_error_types(self):
        url = "https://x.com/user/status/234/video/1"
        for upstream, exc_type, reason, text in (
            ("error.api.content.post.private", ToolError, "protected_account", "受保护"),
            ("error.api.content.post.age", ToolError, "age_restricted", "年龄限制"),
            ("error.api.content.post.unavailable", ToolError, "post_unavailable", "暂不可用"),
            ("error.api.fetch.empty", ToolError, "no_video", "未返回"),
            ("error.api.fetch.rate", ToolError, "rate_limited", "频繁"),
            ("error.api.rate_exceeded", ToolError, "rate_limited", "频繁"),
            ("error.api.link.unsupported", CompatibilityError, "unsupported_url", "暂不支持"),
            ("error.api.service.unsupported", CompatibilityError, "unsupported_url", "暂不支持"),
            ("error.api.fetch.fail", CobaltFetchError, "extraction_failed", "重试"),
            ("error.api.fetch.critical", CobaltFetchError, "extraction_failed", "重试"),
            ("error.api.unrecognized", ToolError, "extraction_failed", "重试"),
            (None, ToolError, "extraction_failed", "重试"),
        ):
            with self.subTest(upstream=upstream):
                type(self).reply = {"status": "error", "error": {"code": upstream, "context": "privateDetail"}}
                with self.assertRaises(ToolError) as raised:
                    self.client.download(url, self.root, lambda *_: None)
                self.assertIs(type(raised.exception), exc_type)
                self.assertEqual(raised.exception.code, reason)
                self.assertIn(text, str(raised.exception))
                self.assertNotRegex(str(raised.exception), r"error\.|privateDetail|已删除")

    def test_rejected_responses(self):
        for reply, message in [
            ({"status": "picker"}, "多项"), ({"status": "error", "error": {"code": "error.api.fetch.empty"}}, "未找到"),
            ({"status": "tunnel", "filename": "clip.mp4", "url": self.client.origin + "/other"}, "来源"),
            ({"status": "tunnel", "filename": "clip.mp4", "url": "http://127.0.0.1:1/tunnel"}, "来源"),
            ({"status": "redirect", "filename": "clip.mp4", "url": "https://example.org/file"}, "受管隧道"),
            ({"status": "tunnel", "filename": "img.png"}, "地址无效")]:
            type(self).reply = reply
            with self.subTest(reply=reply), self.assertRaisesRegex(ToolError, message):
                self.client.download("https://vimeo.com/123", self.root, lambda *_: None)

    def test_real_tunnel_no_filename_and_size_limit(self):
        from tests.test_v01010 import finished

        url = "https://www.instagram.com/p/single"
        type(self).reply = {"status": "tunnel", "url": self.client.origin + "/tunnel?id=fixture"}
        folder = self.root / "anonymous"
        dm = DownloadManager(folder, None, None)
        self.addCleanup(dm.close)
        dm.cobalt = self.client
        with patch.object(type(self), "anonymous_media", True, create=True):
            result = finished(dm, dm.start(url))
            self.assertEqual(result["status"], "completed", result)
            self.assertEqual((folder / result["files"][0]).read_bytes(), self.media)
            with self.assertRaisesRegex(ToolError, "大小"):
                self.client.download(url, folder, lambda *_: None, limit=4)

    def test_instagram_unknown_reel_image_and_invalid_payload(self):
        from io import BytesIO
        from tests.test_v01010 import finished

        folder = self.root / "ig"
        dm = DownloadManager(folder, None, None)
        self.addCleanup(dm.close)
        dm.cobalt = self.client
        corrupt = b"corrupt payload, not a photograph"
        for path, name, mime, payload, code in (
            ("p/unknown", "", "application/octet-stream", self.media, None),
            ("reel/abc", "clip.bin", "video/mp4", self.media, None),
            ("p/image", "photo.jpg", "image/jpeg", b"image", "no_video"),
            ("p/bad", "noextension", "application/octet-stream", b"invalid", "unknown_media"),
            ("reel/untyped", "untyped", "application/octet-stream", corrupt, "unknown_media"),
            ("reel/misleading", "photo.jpg", "application/octet-stream", corrupt, "unknown_media"),
        ):
            with self.subTest(path=path):
                type(self).reply = {"status": "tunnel", "url": self.client.origin + "/tunnel", "filename": name}
                res = Mock(status=200, read1=BytesIO(payload).read1)
                res.getheader.side_effect = {"Content-Type": mime, "Content-Length": str(len(payload))}.get
                conn = Mock()
                conn.getresponse.return_value = res
                with patch.object(self.client, "api", return_value=self.reply), patch.object(self.client, "local", return_value=conn):
                    result = finished(dm, dm.start("https://www.instagram.com/" + path))
                if code:
                    self.assertEqual(result.get("error_code"), code, result)
                    self.assertFalse(result["files"])
                else:
                    self.assertEqual(result["status"], "completed", result)
                    self.assertEqual((folder / result["files"][0]).read_bytes(), self.media)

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

    def test_probe_does_not_open_a_console(self):
        from frametrace.downloads import _probe_av
        with patch.object(subprocess, "run", wraps=subprocess.run) as run:
            self.assertTrue(_probe_av(self.root / "fixture.mp4", find_ffmpeg()))
        self.assertEqual(run.call_args.kwargs["creationflags"], getattr(subprocess, "CREATE_NO_WINDOW", 0))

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
