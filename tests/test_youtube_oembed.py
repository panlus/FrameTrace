"""Offline tests of the YouTube public preview boundary and failure classification."""
import io
import json
import os
import threading
import unittest
from unittest.mock import patch
from urllib.parse import quote

from frametrace import tools


VIDEO = "https://www.youtube.com/watch?v=ZJeEhfhyO5Q"
ENDPOINT = "https://www.youtube.com/oembed?url=" + quote(VIDEO, safe="") + "&format=json"
BOT = "Sign in to confirm you're not a bot."
INFO = {"type": "video", "provider_name": "YouTube", "title": "Impetus", "author_name": "William",
        "thumbnail_url": "https://i.ytimg.com/vi/ZJeEhfhyO5Q/hqdefault.jpg"}


class Response(io.BytesIO):
    def __init__(self, body=None, status=200, url=ENDPOINT, **headers):
        super().__init__(json.dumps(INFO).encode() if body is None else body)
        self.status, self.url, self.headers = status, url, headers
        self.reason = "OK"

    def geturl(self):
        return self.url


class YouTubePreviewTests(unittest.TestCase):
    def discover(self, stderr="ERROR: " + BOT, url=VIDEO):
        resolver = tools.Resolver("mock")
        with patch.object(resolver, "_extract", side_effect=tools._extract_error(stderr, "youtube")):
            result = resolver.discover(url, "youtube")
        self.assertIsNone(resolver.confirmed(url))
        return result

    def assert_pending(self, result):
        self.assertEqual(result["status"], "unverified")
        self.assertEqual(result["error_code"], "youtube_bot_check")
        self.assertFalse(result["can_download"])
        item, = result["items"]
        self.assertEqual(item["metadata_status"], "unverified")
        self.assertIsNone(item["thumbnail_url"])
        self.assertFalse(item["verified"])

    def test_only_explicit_youtube_challenge_fetches_previews(self):
        with patch.object(tools, "_public_json", return_value=INFO) as public:
            for line in ("WARNING: " + BOT, "ERROR: " + BOT + "\nERROR: Sign in to confirm your age",
                         "ERROR: timed out", "ERROR: HTTP Error 429", "ERROR: Sign in to view this video"):
                self.assertNotEqual(self.discover(line)["error_code"], "youtube_bot_check")
            self.assertEqual(tools._extract_error(BOT, "bilibili").code, "login_required")
            public.assert_not_called()
            for variant in ("you're", "you’re", "you are"):
                result = self.discover("ERROR: [youtube] " + BOT.replace("you're", variant),
                                       "https://youtu.be/ZJeEhfhyO5Q?si=secret")
                self.assertEqual(result["items"][0]["metadata_status"], "partial")
                self.assertEqual(public.call_args.args[0], ENDPOINT)
            self.assertEqual(public.call_count, 3)

    def test_proxy_and_no_proxy_without_cookies_or_auth(self):
        proxy = "http://127.0.0.1:8181"
        for bypass in (False, True):
            env = {"HTTPS_PROXY": proxy, "NO_PROXY": "www.youtube.com" if bypass else "example.org"}
            with self.subTest(bypass=bypass), patch.dict(os.environ, env, clear=True), \
                    patch("http.client.HTTPSConnection") as connect:
                conn = connect.return_value
                conn.getresponse.return_value = Response()
                result = self.discover()
                self.assertEqual(result["items"][0]["title"], "Impetus")
                self.assertEqual(connect.call_args.args[0], "www.youtube.com" if bypass else "127.0.0.1:8181")
                if bypass:
                    conn.set_tunnel.assert_not_called()
                else:
                    conn.set_tunnel.assert_called_once_with("www.youtube.com", headers={})
                headers = {key.lower() for key in conn.request.call_args.args[3]}
                self.assertFalse(headers & {"cookie", "authorization", "proxy-authorization", "referer"})

    def test_per_hop_origin_and_identity_checks(self):
        local = ENDPOINT.replace("www.youtube.com", "www.youtube.com:443", 1)
        for bad in ("http://www.youtube.com", "https://youtube.com.evil.test", "//127.0.0.1",
                    "https://user:pass@www.youtube.com", "https://www.youtube.com:444"):
            with self.subTest(target=bad), patch.object(tools.OpenerDirector, "open", side_effect=[
                    Response(status=302, Location=local),
                    Response(status=307, url=local, Location=ENDPOINT.replace("https://www.youtube.com", bad)),
            ]) as request:
                self.assert_pending(self.discover())
                self.assertEqual(request.call_count, 2)
        for target in (ENDPOINT.replace("ZJeEhfhyO5Q", "a7KtirwLoyo"), "/login", ""):
            with patch.object(tools.OpenerDirector, "open", return_value=Response(status=302, Location=target)) as request:
                self.assert_pending(self.discover())
                request.assert_called_once()
        with patch.object(tools.OpenerDirector, "open", side_effect=[
                Response(status=302, Location=local), Response(url=local)]) as request:
            self.assertEqual(self.discover()["items"][0]["title"], "Impetus")
            self.assertEqual(request.call_count, 2)
        with patch.object(tools.OpenerDirector, "open", side_effect=[
                Response(status=302, Location=ENDPOINT) for _ in range(3)]) as request:
            self.assert_pending(self.discover())
            self.assertEqual(request.call_count, 3)

    def test_bad_responses_preserve_link_only(self):
        bodies = [Response(status=403), Response(url="https://example.org/"),
                  Response(b"[]"), Response(b"invalid"), Response(b"x" * (tools.OEMBED_MAX_BYTES + 1)),
                  Response(**{"Content-Length": str(tools.OEMBED_MAX_BYTES + 1)}),
                  Response(**{"Content-Length": "invalid"})]
        for change in ({"provider_name": "Other"}, {"type": "rich"}, {"title": None}, {"title": "\ud800"}):
            bodies.append(Response(json.dumps({**INFO, **change}).encode()))
        for body in bodies:
            with self.subTest(status=body.status), patch.object(tools.OpenerDirector, "open", return_value=body):
                self.assert_pending(self.discover())
                self.assertTrue(body.closed)
        for bad in ("https://i.ytimg.com/vi/a7KtirwLoyo/hqdefault.jpg", "https://pbs.twimg.com/media/a.jpg"):
            with patch.object(tools, "_public_json", return_value={**INFO, "thumbnail_url": bad}):
                self.assertIsNone(self.discover()["items"][0]["thumbnail_url"])

    def test_wait_is_bounded_even_if_transport_stalls(self):
        release, finished = threading.Event(), threading.Event()

        def stalled(*args, **kwargs):
            release.wait(3)
            finished.set()
            return INFO

        with patch.object(tools, "_public_json", side_effect=stalled), patch.object(tools, "YOUTUBE_OEMBED_TIMEOUT", 0.1):
            try:
                self.assert_pending(self.discover())
                self.assertFalse(finished.is_set())
            finally:
                release.set()
                self.assertTrue(finished.wait(2))
