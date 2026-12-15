"""Offline contract tests for Douyin bridge integration, metadata, thumbnails, and downloads."""
from __future__ import annotations

import base64
import hmac
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import quote

from frametrace.douyin_api import DouyinAPI
from frametrace.downloads import DownloadManager
from frametrace.sources import SourceError, parse_metadata_url, parse_video_url, safe_thumbnail
from frametrace.storage import LibraryStore
from frametrace.thumbnails import browser_thumbnail_url
from frametrace.tools import Resolver, ToolError
from tests.helpers import workspace_temp
from tests.smoke_v09 import request, serving

DOUYIN_ID = "7713578179503443227"
DOUYIN_CANONICAL = f"https://www.douyin.com/video/{DOUYIN_ID}"
DOUYIN_MODAL = f"https://www.douyin.com/user/self?from_tab_name=main&modal_id={DOUYIN_ID}&showTab=like"
DOUYIN_SHORT = "https://v.douyin.com/36ZhxPptzIA/"
DOUYIN_SHORT_ID = "7698023185194831113"
DOUYIN_SHORT_CANONICAL = f"https://www.douyin.com/video/{DOUYIN_SHORT_ID}"
DOUYIN_COVER = (
    "https://p3-pc-sign.douyinpic.com/image-cut-tos-priv/"
    "f94d7e6cfc59949e69df08b5c3ea4c69~tplv-dy-resize-origshort-autoq-75:330.jpeg"
    "?lk3s=138a59ce&x-expires=2111659200&x-signature=Ugm5yFns%2Bna2PPsvOD4z%3D"
    "&from=327834062&s=PackSourceEnum_AWEME_DETAIL&se=false&sc=cover&biz_tag=pcweb_cover&l=20261203"
)


class _DummyProc:
    def __init__(self, code=None):
        self._code = code

    def poll(self):
        return self._code

    def terminate(self):
        self._code = 0

    def wait(self, timeout=None):
        self._code = 0
        return 0


class _MockDouyinBridge:
    def __init__(self, *, token="t" * 64, fail_resolve=False, fail_download=False, download_bytes=b"fake-mp4-data" * 512):
        self.token = token
        self.fail_resolve = fail_resolve
        self.fail_download = fail_download
        self.download_bytes = download_bytes
        self.calls: list[tuple[str, str, dict | None]] = []
        self.download_gate = threading.Event()
        self.download_gate.set()
        self.chunk_started = threading.Event()
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format, *args):
                return

            def _send_json(self, status, data):
                body = json.dumps(data, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)

            def _auth(self):
                got = self.headers.get("X-FrameTrace-Token", "")
                if not hmac.compare_digest(got, bridge.token):
                    self._send_json(403, {"ok": False, "code": "forbidden", "message": "Forbidden"})
                    return False
                return True

            def do_GET(self):
                if not self._auth():
                    return
                bridge.calls.append(("GET", self.path, None))
                if self.path == "/health":
                    self._send_json(200, {"ok": True, "service": "frametrace-douyin-api", "dtk_version": "5.1.13", "cookie_configured": True, "has_uifid": True})
                else:
                    self._send_json(404, {"ok": False, "code": "not_found", "message": "Not found"})

            def do_POST(self):
                if not self._auth():
                    return
                length = int(self.headers.get("Content-Length") or "0")
                payload = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                bridge.calls.append(("POST", self.path, payload))
                url = payload.get("url", "")
                if self.path == "/expand":
                    if url == DOUYIN_SHORT:
                        self._send_json(200, {"ok": True, "canonical_url": DOUYIN_SHORT_CANONICAL})
                    elif url in (DOUYIN_CANONICAL, DOUYIN_MODAL):
                        self._send_json(200, {"ok": True, "canonical_url": DOUYIN_CANONICAL})
                    else:
                        self._send_json(422, {"ok": False, "code": "unsupported_url", "message": "不支持的抖音链接。"})
                    return
                if self.path == "/resolve":
                    if bridge.fail_resolve:
                        self._send_json(503, {"ok": False, "code": "cookie_missing", "message": "未检测到有效的抖音 Cookie，请保存到 data/douyin_cookie.txt。"})
                        return
                    if url in (DOUYIN_SHORT, DOUYIN_SHORT_CANONICAL):
                        self._send_json(200, {
                            "ok": True,
                            "aweme_id": DOUYIN_SHORT_ID,
                            "canonical_url": DOUYIN_SHORT_CANONICAL,
                            "kind": "video",
                            "title": "原创AI喜剧短片《不倒车》",
                            "description": "原创AI喜剧短片《不倒车》 参加金鸡AI电影单元",
                            "author": "黑核",
                            "duration": 417.686,
                            "published_at": "2026-10-18",
                            "thumbnail_url": DOUYIN_COVER,
                            "thumbnails": [DOUYIN_COVER],
                        })
                        return
                    self._send_json(200, {
                        "ok": True,
                        "aweme_id": DOUYIN_ID,
                        "canonical_url": DOUYIN_CANONICAL,
                        "kind": "video",
                        "title": "Craft Anything 开源项目解析",
                        "description": "开源项目介绍",
                        "author": "工具情报站",
                        "duration": 34.736,
                        "published_at": "2026-11-29",
                        "thumbnail_url": DOUYIN_COVER,
                        "thumbnails": [DOUYIN_COVER],
                    })
                    return
                if self.path == "/download":
                    if bridge.fail_download:
                        self._send_json(502, {"ok": False, "code": "download_failed", "message": "抖音视频流传输失败。"})
                        return
                    meta = base64.b64encode(json.dumps({
                        "canonical_url": DOUYIN_CANONICAL,
                        "title": "Craft Anything 开源项目解析",
                        "author": "工具情报站",
                        "duration": 34.736,
                    }, ensure_ascii=False).encode("utf-8")).decode("ascii")
                    body = bridge.download_bytes
                    self.send_response(200)
                    self.send_header("Content-Type", "video/mp4")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("X-Douyin-Meta", meta)
                    self.send_header("Connection", "close")
                    self.end_headers()
                    half = len(body) // 2
                    self.wfile.write(body[:half])
                    self.wfile.flush()
                    bridge.chunk_started.set()
                    bridge.download_gate.wait(timeout=5)
                    try:
                        self.wfile.write(body[half:])
                        self.wfile.flush()
                    except OSError:
                        pass
                    return
                self._send_json(404, {"ok": False, "code": "not_found", "message": "Not found"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        self.client = DouyinAPI(_DummyProc(), self.server.server_port, token)

    def close(self):
        self.download_gate.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)


class DouyinSourcesAndThumbnailsTests(unittest.TestCase):
    def test_douyin_url_canonicalization_and_metadata_validation(self):
        for raw, expected in (
            (DOUYIN_MODAL, DOUYIN_CANONICAL),
            (f"https://douyin.com/video/{DOUYIN_ID}/?previous_page=web_code_link", DOUYIN_CANONICAL),
            (DOUYIN_CANONICAL, DOUYIN_CANONICAL),
            (DOUYIN_SHORT, DOUYIN_SHORT),
        ):
            with self.subTest(raw=raw):
                parsed = parse_video_url(raw)
                self.assertEqual(parsed["source"], "douyin")
                self.assertEqual(parsed["url"], expected)
                meta = parse_metadata_url(raw)
                self.assertEqual(meta["url"], expected)

        for bad in (
            "https://www.douyin.com/video/123",
            "https://www.douyin.com/note/7713578179503443227",
            "https://www.douyin.com/user/self?showTab=like",
            "https://v.douyin.com/36ZhxPptzIA/?bad=1",
            "https://v.douyin.com/ab/",
            "https://evil.douyin.com/video/7713578179503443227",
        ):
            with self.subTest(bad=bad), self.assertRaises(SourceError):
                parse_metadata_url(bad)

    def test_douyin_thumbnail_cdn_and_fake_ip_redirect_rules(self):
        self.assertEqual(safe_thumbnail(DOUYIN_COVER), DOUYIN_COVER)
        self.assertEqual(browser_thumbnail_url(DOUYIN_COVER), DOUYIN_COVER)
        for bad in (
            DOUYIN_COVER + "&evil=1",
            "https://p3-pc-sign.douyinpic.com/../../secret.jpg",
            "https://evil-douyinpic.com/image.jpg",
            "http://p3-pc-sign.douyinpic.com/image-cut-tos-priv/abc.jpeg",
        ):
            with self.subTest(bad=bad):
                self.assertIsNone(browser_thumbnail_url(bad))


class DouyinBridgeAndAPIIntegrationTests(unittest.TestCase):
    def test_bridge_token_auth_rejects_wrong_token(self):
        bridge = _MockDouyinBridge()
        try:
            wrong = DouyinAPI(_DummyProc(), bridge.server.server_port, "wrong-token")
            with self.assertRaises(ToolError):
                wrong.health()
            self.assertTrue(bridge.client.health()["ok"])
        finally:
            bridge.close()

    def test_discover_share_copy_expands_resolves_and_saves_verified_bookmark(self):
        bridge = _MockDouyinBridge()
        share_copy = f"4.17 f@b.Nw :7pm pda:/ 09/02 原创AI喜剧短片《不倒车》 {DOUYIN_SHORT} 复制此链接，打开Dou音搜索！"
        try:
            with workspace_temp("douyin-api-") as tmp, serving(Path(tmp)) as srv:
                srv.resolver.douyin_api = bridge.client
                srv.downloads.douyin_api = bridge.client
                health = request(srv, "GET", "/api/health")
                self.assertTrue(health["capabilities"]["douyin_api"])
                self.assertTrue(health["capabilities"]["download"])

                discovered = request(srv, "GET", "/api/discover?source=douyin&q=" + quote(share_copy))
                self.assertEqual(discovered["status"], "resolved")
                item = discovered["items"][0]
                self.assertEqual(item["url"], DOUYIN_SHORT_CANONICAL)
                self.assertEqual(item["title"], "原创AI喜剧短片《不倒车》")
                self.assertEqual(item["author"], "黑核")
                self.assertEqual(item["published_at"], "2026-10-18")
                self.assertEqual(item["thumbnail_url"], DOUYIN_COVER)
                self.assertTrue(item["verified"])

                saved = request(srv, "POST", "/api/library", {
                    "url": item["url"], "title": item["title"], "verified": True,
                }, 201)
                self.assertTrue(saved["enriched"])
                self.assertTrue(saved["item"]["verified"])
                self.assertEqual(saved["item"]["author"], "黑核")
                self.assertEqual(saved["item"]["thumbnail_url"], DOUYIN_COVER)

                # Previously-saved unverified short link can still be enriched in-place.
                short_saved = request(srv, "POST", "/api/library", {"url": DOUYIN_SHORT}, 201)["item"]
                enriched = request(srv, "POST", f"/api/library/{short_saved['id']}/resolve", {}, 200)["item"]
                self.assertTrue(enriched["verified"])
                self.assertEqual(enriched["url"], DOUYIN_SHORT)
                self.assertEqual(enriched["author"], "黑核")
        finally:
            bridge.close()

    def test_douyin_download_pipeline_backfills_bookmark_without_ytdlp(self):
        bridge = _MockDouyinBridge()
        try:
            with workspace_temp("douyin-dl-") as tmp:
                root = Path(tmp)
                store = LibraryStore(root / "frametrace.db", root / "downloads")
                item, _ = store.save({"url": DOUYIN_CANONICAL})
                self.assertFalse(item["verified"])
                manager = DownloadManager(root / "downloads", executable=None, store=store)
                manager.douyin_api = bridge.client
                fake_ffmpeg = root / "ffmpeg.exe"
                fake_ffprobe = root / "ffprobe.exe"
                fake_ffmpeg.write_bytes(b"")
                fake_ffprobe.write_bytes(b"")
                try:
                    def fake_probe(file, ffmpeg, media_info=None):
                        if media_info is not None:
                            media_info["duration"] = "34.736"
                        return file.read_bytes() == bridge.download_bytes

                    with patch("frametrace.downloads.find_ffmpeg", return_value=fake_ffmpeg), \
                         patch("frametrace.downloads._probe_av", side_effect=fake_probe):
                        task = manager.start(DOUYIN_MODAL)
                        deadline = time.monotonic() + 5
                        while time.monotonic() < deadline:
                            cur = manager.get(task["id"])
                            if cur["status"] in ("completed", "failed", "cancelled"):
                                break
                            time.sleep(0.02)
                    self.assertEqual(cur["status"], "completed", cur)
                    self.assertEqual(cur["url"], DOUYIN_CANONICAL)
                    self.assertEqual(len(cur["files"]), 1)
                    self.assertTrue((root / "downloads" / cur["files"][0]).is_file())
                    updated = store.get(item["id"])
                    self.assertEqual(updated["title"], "Craft Anything 开源项目解析")
                    self.assertEqual(updated["author"], "工具情报站")
                    self.assertAlmostEqual(updated["duration"], 34.736, places=2)
                    self.assertTrue(updated["downloaded"])
                finally:
                    manager.close()
        finally:
            bridge.close()

    def test_douyin_download_cancellation_and_missing_cookie_error(self):
        bridge = _MockDouyinBridge()
        bridge.download_gate.clear()
        try:
            with workspace_temp("douyin-cancel-") as tmp:
                root = Path(tmp)
                manager = DownloadManager(root / "downloads", executable=None)
                manager.douyin_api = bridge.client
                fake_ffmpeg = root / "ffmpeg.exe"
                fake_ffprobe = root / "ffprobe.exe"
                fake_ffmpeg.write_bytes(b"")
                fake_ffprobe.write_bytes(b"")
                try:
                    with patch("frametrace.downloads.find_ffmpeg", return_value=fake_ffmpeg):
                        task = manager.start(DOUYIN_CANONICAL)
                        self.assertTrue(bridge.chunk_started.wait(timeout=3))
                        manager.cancel(task["id"])
                        bridge.download_gate.set()
                        deadline = time.monotonic() + 5
                        while time.monotonic() < deadline:
                            cur = manager.get(task["id"])
                            if cur["status"] in ("completed", "failed", "cancelled"):
                                break
                            time.sleep(0.02)
                    self.assertEqual(cur["status"], "cancelled", cur)
                    self.assertFalse((root / "downloads").exists() and list((root / "downloads").iterdir()))
                finally:
                    manager.close()
        finally:
            bridge.close()

        err_bridge = _MockDouyinBridge(fail_resolve=True)
        try:
            resolver = Resolver(None, douyin_api=err_bridge.client)
            with self.assertRaises(ToolError) as caught:
                resolver.resolve(DOUYIN_CANONICAL)
            self.assertEqual(caught.exception.code, "cookie_missing")
            self.assertIn("data/douyin_cookie.txt", str(caught.exception))
        finally:
            err_bridge.close()


if __name__ == "__main__":
    unittest.main()
