"""CDN transfers are mocked; HTTP tests bind loopback and use disposable DBs."""
import http.client
import io
import json
from pathlib import Path
import socket
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

from frametrace import thumbnails as thumbs
from server import create_server
from tests.helpers import ROOT, video, workspace_temp

URL = "https://i0.hdslb.com/bfs/archive/cover.jpg"
JPEG = b"\xff\xd8\xff\xe0fixture"
PUBLIC = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))


class TransferTests(unittest.TestCase):
    def transfer(self, body=JPEG, mime="image/jpeg", status=200, headers=None):
        stream = io.BytesIO(body)
        response = MagicMock()
        response.status = status
        values = {"Content-Type": mime, **(headers or {})}
        response.getheader.side_effect = lambda key, default=None: values.get(key, default)
        response.read1.side_effect = stream.read1
        connection = MagicMock()
        connection.getresponse.return_value = response
        with patch.object(thumbs, "_public_address", return_value=PUBLIC), patch.object(thumbs, "_PinnedHTTPSConnection", return_value=connection):
            result = thumbs.fetch_thumbnail(URL)
        return result, connection, response

    def test_public_image_and_public_referer_without_credentials(self):
        result, connection, response = self.transfer(headers={"Content-Length": str(len(JPEG))})
        self.assertEqual(result, ("image/jpeg", JPEG))
        arguments = connection.request.call_args
        self.assertEqual(arguments.args, ("GET", "/bfs/archive/cover.jpg"))
        headers = arguments.kwargs["headers"]
        self.assertEqual(headers["Referer"], "https://www.bilibili.com/")
        self.assertFalse(set(headers) & {"Cookie", "Authorization", "Proxy-Authorization"})
        connection.close.assert_called_once()
        response.close.assert_called_once()

    def test_supported_signatures(self):
        for mime, body in (("image/png", b"\x89PNG\r\n\x1a\nfixture"), ("image/webp", b"RIFF1234WEBPfixture"),
                           ("image/avif", (20).to_bytes(4, "big") + b"ftypavif\0\0\0\0avif")):
            with self.subTest(mime=mime):
                self.assertEqual(self.transfer(body, mime)[0], (mime, body))

    def test_redirects_and_error_statuses_fail(self):
        for status in (301, 302, 307, 308, 403, 404, 500):
            with self.subTest(status=status), self.assertRaises(thumbs.ThumbnailError):
                self.transfer(status=status, headers={"Location": "http://127.0.0.1/"})

    def test_nonimage_and_spoofed_image_fail(self):
        for mime, body in (("image/svg+xml", b"<svg/>"), ("text/html", b"<html/>"),
                           ("image/jpeg", b"<script>alert(1)</script>"), ("image/png", JPEG)):
            with self.subTest(mime=mime), self.assertRaises(thumbs.ThumbnailError):
                self.transfer(body, mime)

    def test_oversized_declared_and_streamed_fail(self):
        for body, headers in ((JPEG, {"Content-Length": str(thumbs.MAX_IMAGE_BYTES + 1)}),
                              (JPEG + b"x" * thumbs.MAX_IMAGE_BYTES, {})):
            with self.assertRaises(thumbs.ThumbnailError):
                self.transfer(body, headers=headers)

    def test_encoded_invalid_or_truncated_body_fails(self):
        for headers in ({"Content-Encoding": "gzip"}, {"Content-Length": "-1"}, {"Content-Length": "x"},
                        {"Content-Length": str(len(JPEG) + 1)}):
            with self.subTest(headers=headers), self.assertRaises(thumbs.ThumbnailError):
                self.transfer(headers=headers)

    def test_untrusted_urls_never_reach_dns(self):
        with patch.object(thumbs, "_public_address") as dns:
            for url in ("http://127.0.0.1/", "https://127.0.0.1/a", "https://[::1]/a", "https://evil.invalid/a",
                        "https://hdslb.com.evil.invalid/a", "https://user:pass@i0.hdslb.com/a", "https://i0.hdslb.com:444/a"):
                with self.subTest(url=url), self.assertRaises(thumbs.ThumbnailError):
                    thumbs.fetch_thumbnail(url)
            dns.assert_not_called()

    def test_timeout_is_concise_and_closes_connection(self):
        connection = MagicMock()
        connection.request.side_effect = TimeoutError("sensitive remote details")
        with patch.object(thumbs, "_public_address", return_value=PUBLIC), patch.object(thumbs, "_PinnedHTTPSConnection", return_value=connection):
            with self.assertRaises(thumbs.ThumbnailError) as caught:
                thumbs.fetch_thumbnail(URL)
        self.assertNotIn("sensitive", str(caught.exception))
        connection.close.assert_called_once()

    def test_private_mixed_and_ipv6_addresses_rejected(self):
        for ip in ("127.0.0.1", "10.0.0.1", "169.254.169.254", "192.168.1.1", "100.64.0.1", "0.0.0.0", "224.0.0.1", "::1", "fc00::1", "::ffff:93.184.216.34", "2002:7f00:1::"):
            family = socket.AF_INET6 if ":" in ip else socket.AF_INET
            record = (family, socket.SOCK_STREAM, 6, "", (ip, 443))
            with self.subTest(ip=ip), patch.object(thumbs.socket, "getaddrinfo", return_value=[PUBLIC, record]), self.assertRaises(thumbs.ThumbnailError):
                thumbs._public_address("i0.hdslb.com", time.monotonic() + 1)

    def test_public_dns_and_direct_ip_literal_rules(self):
        with patch.object(thumbs.socket, "getaddrinfo", return_value=[PUBLIC]) as resolver:
            self.assertEqual(thumbs._public_address("i0.hdslb.com", time.monotonic() + 1), PUBLIC)
            resolver.assert_called_once_with("i0.hdslb.com", 443, type=socket.SOCK_STREAM)
            with self.assertRaises(thumbs.ThumbnailError):
                thumbs._public_address("93.184.216.34", time.monotonic() + 1)

    def test_pinned_socket_connects_ip_and_tls_verifies_cdn_name(self):
        transport = MagicMock()
        context = MagicMock()
        with patch.object(thumbs.ssl, "create_default_context", return_value=context), patch.object(thumbs.socket, "socket", return_value=transport), patch.object(thumbs.socket, "getaddrinfo") as resolver:
            connection = thumbs._PinnedHTTPSConnection("i0.hdslb.com", PUBLIC, time.monotonic() + 1)
            connection.connect()
        transport.connect.assert_called_once_with(PUBLIC[-1])
        context.wrap_socket.assert_called_once_with(transport, server_hostname="i0.hdslb.com")
        resolver.assert_not_called()

    def test_xhscdn_sends_xiaohongshu_referer(self):
        xhs_url = "https://sns-webpic-qc.xhscdn.com/20261205/note_cover!nd_dft_wlteh_jpg_3"
        stream = io.BytesIO(JPEG)
        response = MagicMock()
        response.status = 200
        response.getheader.side_effect = lambda key, default=None: {"Content-Type": "image/jpeg"}.get(key, default)
        response.read1.side_effect = stream.read1
        connection = MagicMock()
        connection.getresponse.return_value = response
        with patch.object(thumbs, "_public_address", return_value=PUBLIC), patch.object(thumbs, "_PinnedHTTPSConnection", return_value=connection):
            mime, body = thumbs.fetch_thumbnail(xhs_url)
        self.assertEqual((mime, body), ("image/jpeg", JPEG))
        headers = connection.request.call_args.kwargs["headers"]
        self.assertEqual(headers.get("Referer"), "https://www.xiaohongshu.com/")


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = workspace_temp("thumbnail-cache-")
        self.cache = thumbs.ThumbnailCache(Path(self.temp.name), ROOT)
        self.bookmark = {"id": 1, "thumbnail_url": URL}

    def tearDown(self):
        self.temp.cleanup()

    def test_cached_second_read_and_url_change_rekeys(self):
        with patch.object(thumbs, "fetch_thumbnail", return_value=("image/jpeg", JPEG)) as fetch:
            self.assertEqual(self.cache.get(self.bookmark), ("image/jpeg", JPEG))
            self.assertEqual(self.cache.get(self.bookmark), ("image/jpeg", JPEG))
            self.assertEqual(fetch.call_count, 1)
            self.cache.get({**self.bookmark, "thumbnail_url": URL + "?new=1"})
            self.assertEqual(fetch.call_count, 2)
        self.assertEqual(len(list(self.cache.root.glob("*.thumb"))), 2)
        self.assertFalse(list(self.cache.root.glob("*.tmp")))

    def test_local_mp4_fallback_respects_canonical_fake_ip_and_caches_real_failures(self):
        fake_mp4 = Path(self.temp.name) / "xhs-clip.mp4"
        fake_mp4.write_bytes(b"ftypmp42")
        # Canonical static CDN URLs (YT / Vimeo / Bilibili i0-i9 / XHS) must re-raise FakeIPOnly so browser gets 302 original cover.
        for canonical in (
            "https://i.ytimg.com/vi/yiGY0qiy8fY/maxresdefault.jpg",
            "https://i2.hdslb.com/bfs/archive/" + ("a" * 40) + ".jpg",
            "https://i.vimeocdn.com/video/526330843-abc_295x166?region=us",
            "https://sns-webpic-qc.xhscdn.com/note/cover.jpg",
        ):
            with self.subTest(canonical=canonical), \
                    patch.object(thumbs, "fetch_thumbnail", side_effect=thumbs.FakeIPOnly("fake-ip")), \
                    patch.object(thumbs, "_extract_local_thumbnail") as extract_unused:
                with self.assertRaises(thumbs.FakeIPOnly):
                    self.cache.get({"id": 98, "thumbnail_url": canonical}, fallback_media=fake_mp4)
                extract_unused.assert_not_called()

        # Non-FakeIP failure (e.g. expired 403/404 XHS URL) or non-canonical URL (Instagram) falls back to local MP4 & caches!
        xhs_item = {"id": 99, "thumbnail_url": "https://sns-webpic-qc.xhscdn.com/note/cover.jpg"}
        with patch.object(thumbs, "fetch_thumbnail", side_effect=thumbs.ThumbnailError("403")) as fetch, \
                patch.object(thumbs, "_extract_local_thumbnail", return_value=("image/jpeg", JPEG)) as extract:
            self.assertEqual(self.cache.get(xhs_item, fallback_media=fake_mp4), ("image/jpeg", JPEG))
            # Second load hits disk cache without network or FFmpeg.
            self.assertEqual(self.cache.get(xhs_item, fallback_media=fake_mp4), ("image/jpeg", JPEG))
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(extract.call_count, 1)

        ig_item = {"id": 101, "thumbnail_url": "https://scontent-tpe1-1.cdninstagram.com/v/cover.jpg"}
        with patch.object(thumbs, "fetch_thumbnail", side_effect=thumbs.FakeIPOnly("fake-ip")) as fetch_ig, \
                patch.object(thumbs, "_extract_local_thumbnail", return_value=("image/jpeg", JPEG)) as extract_ig:
            self.assertEqual(self.cache.get(ig_item, fallback_media=fake_mp4), ("image/jpeg", JPEG))
            self.assertEqual(self.cache.get(ig_item, fallback_media=fake_mp4), ("image/jpeg", JPEG))
            self.assertEqual(fetch_ig.call_count, 1)
            self.assertEqual(extract_ig.call_count, 1)

        no_url_item = {"id": 100, "thumbnail_url": ""}
        with patch.object(thumbs, "_extract_local_thumbnail", return_value=("image/jpeg", JPEG)) as extract2:
            self.assertEqual(self.cache.get(no_url_item, fallback_media=fake_mp4), ("image/jpeg", JPEG))
            self.assertEqual(self.cache.get(no_url_item, fallback_media=fake_mp4), ("image/jpeg", JPEG))
            self.assertEqual(extract2.call_count, 1)

    def test_browser_thumbnail_url_accepts_bilibili_i2_and_vimeo_and_rejects_bad_queries(self):
        bili_i2 = "https://i2.hdslb.com/bfs/archive/" + ("0123456789abcdef" * 2) + "01234567.jpg"
        vimeo_us = "https://i.vimeocdn.com/video/526330843-120573be5838111e-d_295x166?region=us"
        self.assertEqual(thumbs.browser_thumbnail_url(bili_i2), bili_i2)
        self.assertEqual(thumbs.browser_thumbnail_url(vimeo_us), vimeo_us)
        self.assertIsNone(thumbs.browser_thumbnail_url(vimeo_us + "&next=https://evil.invalid"))
        self.assertIsNone(thumbs.browser_thumbnail_url("https://i.vimeocdn.com/redirect/123"))

    def test_failed_transfer_does_not_create_cache(self):
        with patch.object(thumbs, "fetch_thumbnail", side_effect=thumbs.ThumbnailError("unavailable")), self.assertRaises(thumbs.ThumbnailError):
            self.cache.get(self.bookmark)
        self.assertFalse(self.cache.root.exists())

    def test_invalid_saved_item_and_path_fail_before_fetch(self):
        with patch.object(thumbs, "fetch_thumbnail") as fetch:
            for item in ({"thumbnail_url": URL}, {"id": True, "thumbnail_url": URL}, {"id": 1, "thumbnail_url": "https://evil.invalid/a"}):
                with self.assertRaises(thumbs.ThumbnailError):
                    self.cache.get(item)
            with patch.object(Path, "is_symlink", return_value=True), self.assertRaises(thumbs.ThumbnailError):
                self.cache.get(self.bookmark)
            fetch.assert_not_called()

    def test_atomic_failure_cleans_staged_file(self):
        with patch.object(thumbs, "fetch_thumbnail", return_value=("image/jpeg", JPEG)), patch.object(thumbs.os, "replace", side_effect=OSError("failure")), self.assertRaises(thumbs.ThumbnailError):
            self.cache.get(self.bookmark)
        self.assertEqual(list(self.cache.root.iterdir()), [])


class ThumbnailHttpTests(unittest.TestCase):
    def setUp(self):
        self.temp = workspace_temp("thumbnail-http-")
        self.server = create_server(port=0, data_dir=Path(self.temp.name), tool_path=None)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()
        self.item = self.server.store.save(video(thumbnail_url=URL, notes="keep", tags=["keep"]))[0]
        self.path = f"/api/library/{self.item['id']}/thumbnail"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.assertFalse(self.thread.is_alive())
        self.temp.cleanup()

    def request(self, path, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        try:
            connection.request("GET", path, headers=headers or {})
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def test_saved_thumbnail_served_with_security_headers_without_metadata_change(self):
        with patch.object(thumbs, "fetch_thumbnail", return_value=("image/jpeg", JPEG)) as fetch:
            status, headers, body = self.request(self.path)
            self.assertEqual((status, headers["Content-Type"], body), (200, "image/jpeg", JPEG))
            self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
            self.assertEqual(self.request(self.path)[0], 200)
            self.assertEqual(fetch.call_count, 1)
        self.assertEqual(self.server.store.get(self.item["id"]), self.item)

    def test_nonexistent_query_and_cross_site_cannot_fetch(self):
        with patch.object(thumbs, "fetch_thumbnail") as fetch:
            self.assertEqual(self.request("/api/library/999999/thumbnail")[0], 404)
            self.assertEqual(self.request(self.path + "?url=https://i0.hdslb.com/a")[0], 400)
            self.assertEqual(self.request(self.path, {"Origin": "https://evil.invalid"})[0], 403)
            self.assertEqual(self.request(self.path, {"Sec-Fetch-Site": "cross-site"})[0], 403)
            self.assertEqual(self.request(self.path, {"Host": "evil.invalid"})[0], 403)
            fetch.assert_not_called()

    def test_fake_ip_redirect_is_only_for_saved_static_https_image(self):
        url = "https://i.ytimg.com/vi/abCD1234_-x/maxresdefault.jpg"
        item = {**self.item, "thumbnail_url": url}
        def record(ip):
            return (socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443))

        resolve = socket.getaddrinfo
        answers = [record("198.18.0.1"), record("198.19.255.254")]
        def fixture_dns(host, *args, **kwargs):
            if host == "127.0.0.1":
                return resolve(host, *args, **kwargs)
            return answers

        with patch.object(self.server.store, "get", return_value=item), \
                patch.object(thumbs.socket, "getaddrinfo", side_effect=fixture_dns), \
                patch.object(thumbs, "_PinnedHTTPSConnection") as connect:
            status, headers, body = self.request(self.path)
            self.assertEqual((status, headers["Location"], body), (302, url, b""))
            self.assertEqual(headers["Referrer-Policy"], "no-referrer")
            self.assertEqual(headers["Cache-Control"], "no-store")
            for invalid in (url.replace("https:", "http:"), url.replace(".com/", ".com:444/"),
                            url.replace("i.ytimg.com", "localhost"), url.replace(".com", ".com.evil.invalid"),
                            url + "?next=https://example.org", url.replace("/vi/", "/redirect/"),
                            url + "\r\nX-Injected: value", url + "\x00", url.replace("://", "://user@")):
                with self.subTest(invalid=invalid):
                    item["thumbnail_url"] = invalid
                    status, headers, _ = self.request(self.path)
                    self.assertEqual(status, 502)
                    self.assertNotIn("Location", headers)
            item["thumbnail_url"] = url
            for other in ("10.1.2.3", "127.0.0.1", "169.254.169.254", "93.184.216.34"):
                with self.subTest(other=other):
                    answers[:] = [record("198.18.0.1"), record(other)]
                    status, headers, _ = self.request(self.path)
                    self.assertEqual(status, 502)
                    self.assertNotIn("Location", headers)
            connect.assert_not_called()
            self.assertFalse(self.server.thumbnails.root.exists())

    def test_failure_keeps_bookmark_and_deleted_item_cannot_use_cache(self):
        with patch.object(thumbs, "fetch_thumbnail", side_effect=thumbs.ThumbnailError("封面暂时不可用。")):
            self.assertEqual(self.request(self.path)[0], 502)
        self.assertEqual(self.server.store.get(self.item["id"]), self.item)
        with patch.object(thumbs, "fetch_thumbnail", return_value=("image/jpeg", JPEG)):
            self.assertEqual(self.request(self.path)[0], 200)
        self.server.store.delete(self.item["id"])
        self.assertEqual(self.request(self.path)[0], 404)

    def test_downloaded_media_fallback_via_server_endpoint(self):
        fake_mp4 = Path(self.temp.name) / "downloaded.mp4"
        fake_mp4.write_bytes(b"ftypmp42")
        with patch.object(self.server.store, "bookmark_download_media", return_value=(self.item, {"id": "d" * 32}, fake_mp4)), \
                patch.object(thumbs, "fetch_thumbnail", side_effect=thumbs.FakeIPOnly("fake-ip")) as fetch, \
                patch.object(thumbs, "_extract_local_thumbnail", return_value=("image/jpeg", JPEG)) as extract:
            status1, headers1, body1 = self.request(self.path)
            self.assertEqual((status1, headers1["Content-Type"], body1), (200, "image/jpeg", JPEG))
            status2, _, body2 = self.request(self.path)
            self.assertEqual((status2, body2), (200, JPEG))
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(extract.call_count, 1)

    def test_downloaded_canonical_prefers_302_on_fake_ip_and_local_endpoint_serves_fallback(self):
        fake_mp4 = Path(self.temp.name) / "vimeo-downloaded.mp4"
        fake_mp4.write_bytes(b"ftypmp42")
        vimeo_url = "https://i.vimeocdn.com/video/526330843-120573be-d_295x166?region=us"
        vimeo_item = self.server.store.save(video(url="https://vimeo.com/526330843", thumbnail_url=vimeo_url))[0]
        vimeo_path = f"/api/library/{vimeo_item['id']}/thumbnail"
        # Not downloaded -> /thumbnail/local returns 404
        self.assertEqual(self.request(vimeo_path + "/local")[0], 404)
        with patch.object(self.server.store, "bookmark_download_media", return_value=(vimeo_item, {"id": "e" * 32}, fake_mp4)), \
                patch.object(thumbs, "fetch_thumbnail", side_effect=thumbs.FakeIPOnly("fake-ip")), \
                patch.object(thumbs, "_extract_local_thumbnail", return_value=("image/jpeg", JPEG)) as extract:
            status, headers, _ = self.request(vimeo_path)
            self.assertEqual((status, headers["Location"]), (302, vimeo_url))
            extract.assert_not_called()
            # Explicit /thumbnail/local serves cached local frame without polluting remote cache
            st_local, h_local, b_local = self.request(vimeo_path + "/local")
            self.assertEqual((st_local, h_local["Content-Type"], b_local), (200, "image/jpeg", JPEG))
            self.assertEqual(self.request(vimeo_path + "/local")[0], 200)
            self.assertEqual(extract.call_count, 1)


if __name__ == "__main__":
    unittest.main()
