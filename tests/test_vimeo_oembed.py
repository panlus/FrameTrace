"""Vimeo public fallback contracts. Every outbound operation is mocked."""
import io
import json
import subprocess
import unittest
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request
from unittest.mock import patch

from frametrace.storage import LibraryStore
from frametrace.tools import OEMBED_MAX_BYTES, Resolver, ToolError, urlopen
from tests.helpers import workspace_temp


VIMEO = "https://vimeo.com/123456789"
ENDPOINT = "https://vimeo.com/api/oembed.json?url=" + quote(VIMEO, safe="")


def public(**changes):
    data = {"provider_name": "Vimeo", "type": "video", "video_id": 123456789,
            "title": "Public film", "author_name": "Public author", "duration": 42,
            "thumbnail_url": "https://i.vimeocdn.com/video/12345.jpg",
            "description": "A public\n description", "upload_date": "2024-02-29 12:34:56",
            "html": '<iframe src="https://evil.invalid/"></iframe>'}
    data.update(changes)
    return data


class Response(io.BytesIO):
    def __init__(self, data=None, *, raw=None, url=ENDPOINT, status=200, headers=None):
        super().__init__(json.dumps(data).encode("utf-8") if raw is None else raw)
        self.url, self.status, self.headers = url, status, headers or {}
        self.read_limits = []

    def geturl(self):
        return self.url

    def read(self, size=-1):
        self.read_limits.append(size)
        return super().read(size)


class VimeoPublicTests(unittest.TestCase):
    def setUp(self):
        self.outbound = patch("frametrace.tools.urlopen", side_effect=AssertionError("Unconfigured outbound request"))
        self.open = self.outbound.start()
        self.addCleanup(self.outbound.stop)
        self.extractor = patch("frametrace.tools.subprocess.run", side_effect=AssertionError("Unexpected extractor"))
        self.run = self.extractor.start()
        self.addCleanup(self.extractor.stop)

    def response(self, data=None, **options):
        result = Response(public() if data is None else data, **options)
        self.open.side_effect = None
        self.open.return_value = result
        return result

    def assert_rejected(self, data=None, **options):
        self.response(data, **options)
        resolver = Resolver(None)
        with self.assertRaises(ToolError) as caught:
            resolver.resolve(VIMEO)
        self.assertEqual(caught.exception.code, "public_metadata_unavailable")
        self.assertLess(len(str(caught.exception)), 100)
        self.assertIsNone(resolver.confirmed(VIMEO))

    def test_missing_tool_uses_public_metadata_only_with_bounded_fixed_endpoint(self):
        response = self.response()
        resolver = Resolver(None)
        result = resolver.resolve(VIMEO)
        self.assertTrue(result["verified"])
        self.assertEqual(result["title"], "Public film")
        self.assertEqual(result["author"], "Public author")
        self.assertEqual(result["duration"], 42)
        self.assertEqual(result["published_at"], "2024-02-29")
        self.assertEqual(result["description_snippet"], "A public description")
        self.assertEqual(result["metadata_status"], "complete")
        self.assertEqual(resolver.confirmed(VIMEO), result)
        self.assertNotIn("html", result)
        self.assertNotIn("formats", result)
        request = self.open.call_args.args[0]
        self.assertEqual(request.full_url, ENDPOINT)
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(self.open.call_args.kwargs, {"timeout": 10})
        self.assertEqual(response.read_limits, [OEMBED_MAX_BYTES + 1])
        self.assertIsNone(request.get_header("Cookie"))
        self.assertIsNone(request.get_header("Authorization"))
        self.run.assert_not_called()

    def test_canonical_strictly_validated_url_is_percent_encoded(self):
        self.response()
        original = "http://www.vimeo.com/123456789/"
        result = Resolver(None).resolve(original)
        self.assertEqual(result["url"], VIMEO)
        self.assertEqual(self.open.call_args.args[0].full_url,
                         "https://vimeo.com/api/oembed.json?url=" + quote(VIMEO, safe=""))

    def test_presentation_queries_share_canonical_extractor_oembed_and_cache(self):
        from frametrace.sources import parse_metadata_url, parse_video_url
        for suffix in ("", "?fl=pl&fe=sh", "?fe=somefuturevalue&fl=pl", "?fl=Next_1-2", "?fe=" + "x"*32,
                       "?fl=pl&fe=cm", "?fe=cm&fl=pl", "?fe=cm", "?fl=pl", "?autoplay=1", "?muted=0", "?autoplay=1&muted=1&stream_id=abc-123_test.1",
                       "?autoplay=1&muted=1&stream_id=MTIzNzc1NzkxNw%3D%3D",
                       "?autoplay=1&muted=1&stream_id=c3RyZWFtLTEyMzQ%3D"):
            with self.subTest(suffix=suffix):
                url = VIMEO + suffix
                self.assertEqual(parse_video_url(url)["url"], VIMEO)
                self.assertEqual(parse_metadata_url(url)["url"], VIMEO)
                self.response()
                self.run.side_effect = None
                self.run.return_value = subprocess.CompletedProcess([], 1, "", "unavailable")
                resolver = Resolver("mock")
                result = resolver.resolve(url)
                self.assertEqual(self.run.call_args.args[0][-1], VIMEO)
                self.assertEqual(self.open.call_args.args[0].full_url, ENDPOINT)
                self.assertEqual(result["url"], VIMEO)
                self.assertEqual(resolver.confirmed(url), resolver.confirmed(VIMEO))

    def test_unknown_token_or_malformed_presentation_queries_never_go_outbound(self):
        from frametrace.sources import parse_video_url
        for suffix in ("?fl=", "?fe=", "?fe=" + "x"*33, "?fe=bad%2Fvalue", "?fl=%00", "?fl=pl&access_token=x",
                       "?fe=cm&fe=cm", "?fl=pl&fl=pl", "/hash?fl=pl",
                       "?fl=pl&h=secret", "?fe=cm&unknown=1", "?h=secret", "?token=secret", "?signature=secret", "?unknown=1",
                       "?autoplay=1&url=https://127.0.0.1", "?muted=1&h=secret",
                       "?autoplay=1&autoplay=0", "?autoplay=true", "?muted=", "?stream_id=",
                       "?stream_id=https%3A%2F%2Flocalhost", "?stream_id=%00", "?autoplay", "?autoplay=1#frag",
                       "?stream_id=abc%3Ddef", "?stream_id=abc%3D%3D%3D", "?stream_id=%3D"):
            with self.subTest(suffix=suffix), self.assertRaises(ToolError):
                self.assertEqual(parse_video_url(VIMEO + suffix)["url"], VIMEO + suffix)
                Resolver("mock").resolve(VIMEO + suffix)
        self.open.assert_not_called()
        self.run.assert_not_called()

    def test_partial_public_metadata_remains_honestly_partial(self):
        self.response({"provider_name": "Vimeo", "type": "video", "video_id": "123456789", "title": "Known title"})
        result = Resolver(None).resolve(VIMEO)
        self.assertTrue(result["verified"])
        self.assertEqual(result["metadata_status"], "partial")
        self.assertEqual(set(result["missing_fields"]), {"author", "thumbnail_url", "duration", "published_at", "description_snippet"})

    def test_login_and_format_errors_fall_back_without_exposing_instructions(self):
        for message in ("Log in to watch\nUse --cookies-from-browser or --username --password", "Requested format is not available"):
            with self.subTest(message=message):
                self.response()
                self.run.side_effect = None
                self.run.return_value = subprocess.CompletedProcess([], 1, "", message)
                result = Resolver("mock").discover(VIMEO, "vimeo")
                self.assertEqual(result["status"], "resolved")
                self.assertIn("不代表可下载", result["message"])
                self.assertNotIn("cookies", result["message"])
                self.assertIn("--skip-download", self.run.call_args.args[0])

    def test_successful_extractor_does_not_request_oembed(self):
        self.run.side_effect = None
        self.run.return_value = subprocess.CompletedProcess([], 0, json.dumps({"title": "Extracted", "webpage_url": VIMEO}), "")
        result = Resolver("mock").resolve(VIMEO)
        self.assertEqual(result["title"], "Extracted")
        self.open.assert_not_called()

    def test_http_403_404_network_timeout_and_bad_json_fail_concisely(self):
        errors = [HTTPError(ENDPOINT, status, "Denied", {}, None) for status in (403, 404)]
        errors += [URLError("blocked"), TimeoutError("timed out"), OSError("network error")]
        for error in errors:
            with self.subTest(error=type(error).__name__):
                self.open.side_effect = error
                resolver = Resolver(None)
                result = resolver.discover(VIMEO, "vimeo")
                self.assertEqual(result["error_code"], "public_metadata_unavailable")
                self.assertFalse(result["items"][0]["verified"])
                self.assertNotIn("--cookies", result["message"])
                self.assertIsNone(resolver.confirmed(VIMEO))
        for raw in (b"not json", b"[]", b"null", b"\xff", b"[" * 2000 + b"]" * 2000):
            with self.subTest(raw=raw):
                self.assert_rejected(raw=raw)

    def test_missing_or_empty_title_is_never_verified(self):
        for title in (None, "", "  ", "\x00", [], "Private video", "\x00Private\n video", "Password protected video"):
            with self.subTest(title=title):
                self.assert_rejected(public(title=title))

    def test_mismatched_identity_provider_type_and_private_response_fail(self):
        for fields in ({"video_id": 98765}, {"video_id": True}, {"video_id": "0123456789"}, {"video_id": None},
                       {"provider_name": "Other"}, {"provider_name": None}, {"type": "rich"}, {"private": True},
                       {"is_private": True}, {"privacy": {"view": "password"}}, {"privacy": "unlisted"}, {"error": "private"}):
            with self.subTest(fields=fields):
                self.assert_rejected(public(**fields))

    def test_invalid_optional_dates_do_not_become_invented_dates(self):
        for value in ("2023-02-29", "2024-02-30 12:00:00", "2024-02-29evil", "20240229", 20240229, None):
            with self.subTest(value=value):
                self.response(public(upload_date=value))
                result = Resolver(None).resolve(VIMEO)
                self.assertIsNone(result["published_at"])
                self.assertIn("published_at", result["missing_fields"])

    def test_valid_iso_dates_and_datetimes(self):
        for value in ("2024-02-29", "2024-02-29T12:00:00Z", "2024-02-29T12:00:00+08:00"):
            with self.subTest(value=value):
                self.response(public(upload_date=value))
                self.assertEqual(Resolver(None).resolve(VIMEO)["published_at"], "2024-02-29")

    def test_only_vimeo_cdn_thumbnail_is_used(self):
        for value in ("https://i.ytimg.com/a", "https://example.com/a", "https://127.0.0.1/a", "https://vimeocdn.com.evil.test/a", "data:image/svg+xml,evil"):
            with self.subTest(value=value):
                self.response(public(thumbnail_url=value))
                self.assertIsNone(Resolver(None).resolve(VIMEO)["thumbnail_url"])

    def test_oversized_body_or_declared_length_is_rejected(self):
        self.assert_rejected(raw=b" " * (OEMBED_MAX_BYTES + 1))
        for length in (str(OEMBED_MAX_BYTES + 1), "-1", "invalid"):
            with self.subTest(length=length):
                self.assert_rejected(headers={"Content-Length": length})

    def test_redirect_final_url_and_non_200_response_are_rejected(self):
        for url in ("https://evil.invalid/a", "http://vimeo.com/a", "https://user:pass@vimeo.com/a", "https://vimeo.com:444/a", "https://vimeo.com.evil.invalid/a"):
            with self.subTest(url=url):
                self.assert_rejected(url=url)
        self.assert_rejected(status=403)

    def test_redirect_rejected_before_following_off_host(self):
        for url in ("https://evil.invalid/", "https://127.0.0.1/", "http://vimeo.com/", "https://user:pw@vimeo.com/",
                    "https://vimeo.com:444/", "https://vimeo.com\\@evil.invalid/"):
            redirect = Response(status=302, headers={"Location": url})
            with (self.subTest(url=url), patch("urllib.request.getproxies", return_value={}),
                  patch("frametrace.tools.OpenerDirector.open", return_value=redirect) as send):
                with self.assertRaises(ValueError):
                    urlopen(Request(ENDPOINT), timeout=10)
                send.assert_called_once()
                self.assertTrue(redirect.closed)
                self.assertEqual(redirect.read_limits, [])

    def test_redirect_keeps_only_public_headers(self):
        target = "https://vimeo.com/api/oembed.json"
        redirect = Response(status=302, headers={"Location": target})
        response = Response(public(), url=target)
        request = Request(ENDPOINT, headers={"Accept": "application/json", "Cookie": "test", "Authorization": "test"})
        with (patch("urllib.request.getproxies", return_value={}),
              patch("frametrace.tools.OpenerDirector.open", side_effect=[redirect, response]) as send,
              urlopen(request, timeout=10) as received):
            self.assertIs(received, response)
            self.assertEqual([c.args[0].full_url for c in send.call_args_list], [ENDPOINT, target])
            for call in send.call_args_list:
                self.assertEqual(dict(call.args[0].header_items()), {"Accept": "application/json"})

    def test_malicious_and_non_numeric_urls_never_reach_any_outbound_operation(self):
        for url in ("https://vimeo.com/abc", "https://vimeo.com/123/456", "https://vimeo.com/123?url=https://127.0.0.1",
                    "https://vimeo.com/123#frag", "https://evil.vimeo.com/123", "https://vimeo.com.evil.invalid/123",
                    "https://user:pw@vimeo.com/123", "https://127.0.0.1/123", "https://[::1]/123",
                    "file:///C:/a", "https://vimeo.com:444/123", "https://vimeo.com/0", "https://vimeo.com/%31%32%33"):
            with self.subTest(url=url), self.assertRaises(ToolError):
                Resolver("mock").resolve(url)
        self.open.assert_not_called()
        self.run.assert_not_called()

    def test_saved_reparse_enriches_metadata_without_overwriting_user_fields(self):
        with workspace_temp("vimeo-oembed-") as temporary:
            store = LibraryStore(Path(temporary) / "fixture.db")
            folder = store.create_folder("Research")
            saved, _ = store.save({"url": VIMEO, "title": "My title", "notes": "Keep note", "tags": ["Keep tag"], "folder_id": folder["id"]})
            self.response()
            result = store.enrich(saved["id"], Resolver(None).resolve(saved["url"]))
            for field in ("title", "notes", "tags", "folder_id"):
                self.assertEqual(result[field], saved[field])
            self.assertEqual(result["thumbnail_url"], public()["thumbnail_url"])
            self.assertEqual(result["author"], "Public author")
            self.assertTrue(result["verified"])


if __name__ == "__main__":
    unittest.main()
