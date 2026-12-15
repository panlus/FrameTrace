"""Offline extraction contracts: all extractor responses/processes are mocked."""
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
from urllib.error import URLError

from frametrace.sources import SourceError, parse_metadata_url, parse_video_url, safe_thumbnail
from frametrace.tools import METADATA_TEMPLATE, Resolver, ToolError
from tests.helpers import workspace_temp


YOUTUBE = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
BILIBILI = "https://www.bilibili.com/video/BV1xx411c7mD/"
VIMEO = "https://vimeo.com/123456789"


def extracted(url=YOUTUBE, **changes):
    value = {"webpage_url": url, "title": "Extracted title", "uploader": "Real creator",
             "duration": 42.5, "upload_date": "20240229", "description": "A real\n description excerpt.",
             "thumbnail": "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg"}
    value.update(changes)
    return value


def output(value):
    return subprocess.CompletedProcess([], 0, json.dumps(value), "")


class MetadataResolverTests(unittest.TestCase):
    def test_youtube_bilibili_vimeo_date_description_and_no_download(self):
        for url, thumbnail in ((YOUTUBE, "https://i.ytimg.com/vi/id/hqdefault.jpg"),
                               (BILIBILI, "https://i0.hdslb.com/bfs/archive/cover.jpg"),
                               (VIMEO, "https://i.vimeocdn.com/video/123456.jpg")):
            with self.subTest(url=url), workspace_temp("resolver-no-files-") as temporary:
                before = list(Path(temporary).rglob("*"))
                resolver = Resolver("mock-yt-dlp")
                with patch("frametrace.tools.subprocess.run", return_value=output(extracted(url, thumbnail=thumbnail))) as run:
                    item = resolver.resolve(url)
                self.assertEqual(item["url"], url)
                self.assertTrue(item["verified"])
                self.assertEqual(item["published_at"], "2024-02-29")
                self.assertEqual(item["description_snippet"], "A real description excerpt.")
                self.assertEqual(item["duration"], 42.5)
                self.assertEqual(item["thumbnail_url"], thumbnail)
                self.assertEqual(item["metadata_status"], "complete")
                self.assertEqual(item["missing_fields"], [])
                self.assertIsNotNone(item["metadata_resolved_at"])
                args = run.call_args.args[0]
                for flag in ("--ignore-config", "--no-cache-dir", "--no-playlist", "--skip-download", "--no-warnings"):
                    self.assertIn(flag, args)
                if url == VIMEO:
                    self.assertIn("--dump-single-json", args)
                    self.assertNotIn("--print", args)
                else:
                    self.assertNotIn("--dump-single-json", args)
                    self.assertIn("--print", args)
                    self.assertEqual(args[args.index("--print") + 1], METADATA_TEMPLATE)
                self.assertEqual(args[-2:], ["--", url])
                self.assertFalse(run.call_args.kwargs["shell"])
                self.assertEqual(run.call_args.kwargs["timeout"], 40)
                self.assertNotIn("--write-info-json", args)
                self.assertNotIn("--write-thumbnail", args)
                self.assertEqual(list(Path(temporary).rglob("*")), before)

    def test_partial_metadata_reports_fields_without_fabrication(self):
        with patch("frametrace.tools.subprocess.run", return_value=output({"webpage_url": YOUTUBE, "title": "Only known title"})):
            item = Resolver("mock").resolve(YOUTUBE)
        self.assertTrue(item["verified"])
        self.assertEqual(item["metadata_status"], "partial")
        self.assertEqual(set(item["missing_fields"]), {"author", "thumbnail_url", "duration", "published_at", "description_snippet"})
        self.assertIsNone(item["published_at"])
        self.assertIsNone(item["description_snippet"])

    def test_invalid_upload_date_uses_release_date_and_excerpt_is_bounded(self):
        with patch("frametrace.tools.subprocess.run", return_value=output(extracted(upload_date="20230229", release_date="20250102", description="line\x00\n" * 200))):
            item = Resolver("mock").resolve(YOUTUBE)
        self.assertEqual(item["published_at"], "2025-01-02")
        self.assertLessEqual(len(item["description_snippet"]), 500)
        self.assertNotIn("\x00", item["description_snippet"])
        self.assertNotIn("\n", item["description_snippet"])

    def test_invalid_optional_fields_are_missing_not_invented(self):
        with patch("frametrace.tools.subprocess.run", return_value=output(extracted(upload_date="not a date", uploader={"bad": 1}, duration=True, thumbnail="https://127.0.0.1/a", description=None))):
            item = Resolver("mock").resolve(YOUTUBE)
        self.assertEqual(item["metadata_status"], "partial")
        self.assertEqual(item["author"], "")
        for key in ("duration", "thumbnail_url", "published_at", "description_snippet"):
            self.assertIsNone(item[key])

    def test_missing_timeout_and_extractor_failure_have_clear_codes(self):
        cases = [(None, None, "tool_missing"), ("mock", subprocess.TimeoutExpired("mock", 40), "timed_out"),
                 ("mock", FileNotFoundError(), "tool_missing"),
                 ("mock", subprocess.CompletedProcess([], 1, "", "Extractor failed"), "extraction_failed"),
                 ("mock", subprocess.CompletedProcess([], 0, "invalid JSON", ""), "extraction_failed")]
        for executable, result, expected in cases:
            options = {"side_effect": result} if isinstance(result, Exception) else {"return_value": result}
            with self.subTest(expected=expected), patch("frametrace.tools.subprocess.run", **options) as run:
                resolver = Resolver(executable)
                with self.assertRaises(ToolError) as caught:
                    resolver.resolve(YOUTUBE)
                self.assertEqual(caught.exception.code, expected)
                self.assertIsNone(resolver.confirmed(YOUTUBE))
                if executable is None:
                    run.assert_not_called()
                    self.assertIn("setup-yt-dlp.cmd", str(caught.exception))

    def test_unsupported_and_malicious_input_never_reach_subprocess(self):
        bad = ["https://www.youtube.com/watch?v=dummy", "https://vimeo.com/dummy", "https://vimeo.com/123/456",
               "https://evil.youtube.com/watch?v=dQw4w9WgXcQ", "https://www.youtube.com/watch?v=dQw4w9WgXcQ&v=XXXXXXXXXXX",
               "https://youtu.be/dQw4w9WgXcQ/extra", BILIBILI + "extra", BILIBILI + "?p=0",
               "https://b23.tv/AbCd", "https://www.douyin.com/video/123", "https://xhslink.com/abc",
               "file:///C:/secret", "https://localhost/a", "https://192.168.1.1/a", "https://[::1]/a"]
        for url in bad:
            with self.subTest(url=url), patch("frametrace.tools.subprocess.run") as run:
                with self.assertRaises(ToolError) as caught:
                    Resolver("mock").resolve(url)
                self.assertEqual(caught.exception.code, "unsupported_url")
                run.assert_not_called()

    def test_returned_url_must_be_supported_and_match_requested_identity(self):
        for url in ("file:///C:/secret", "https://127.0.0.1/a", "https://youtube.com.evil.test/watch?v=dQw4w9WgXcQ",
                    "https://www.youtube.com/watch?v=XXXXXXXXXXX", "https://vimeo.com/dummy", VIMEO):
            with self.subTest(url=url), patch("frametrace.tools.subprocess.run", return_value=output(extracted(url))):
                resolver = Resolver("mock")
                with self.assertRaises(ToolError) as caught:
                    resolver.resolve(YOUTUBE)
                self.assertEqual(caught.exception.code, "extraction_failed")
                self.assertIsNone(resolver.confirmed(YOUTUBE))

    def test_playlist_flat_and_missing_title_are_not_verified(self):
        for changes in ({"_type": "playlist"}, {"_type": "url"}, {"_type": "url_transparent"}, {"entries": []}, {"title": " "}, {"title": "\x00"}):
            with self.subTest(changes=changes), patch("frametrace.tools.subprocess.run", return_value=output(extracted(**changes))):
                with self.assertRaises(ToolError):
                    Resolver("mock").resolve(YOUTUBE)

    def test_server_cache_is_normalized_expires_and_returns_detached_copies(self):
        resolver = Resolver("mock")
        with patch("frametrace.tools.time.monotonic", return_value=10), patch("frametrace.tools.subprocess.run", return_value=output(extracted())):
            item = resolver.resolve(YOUTUBE)
            item["title"] = "Client tampering"
            cached = resolver.confirmed("https://youtu.be/dQw4w9WgXcQ?si=test")
            self.assertEqual(cached["title"], "Extracted title")
            cached["missing_fields"].append("tampering")
            self.assertEqual(resolver.confirmed(YOUTUBE)["missing_fields"], [])
        with patch("frametrace.tools.time.monotonic", return_value=310):
            self.assertIsNone(resolver.confirmed(YOUTUBE))

    def test_cache_is_bounded_and_invalid_routes_cannot_lookup(self):
        resolver = Resolver("mock")
        resolver.CACHE_LIMIT = 2
        for identifier in (1, 2, 3):
            url = f"https://vimeo.com/{identifier}"
            with patch("frametrace.tools.subprocess.run", return_value=output(extracted(url))):
                resolver.resolve(url)
        self.assertIsNone(resolver.confirmed("https://vimeo.com/1"))
        self.assertIsNotNone(resolver.confirmed("https://vimeo.com/3"))
        self.assertIsNone(resolver.confirmed("https://internal.vimeo.com/3"))

    def test_discovery_caches_extracted_results_but_not_title_only_rows(self):
        for metadata, expected in (({"title": "Flat", "webpage_url": YOUTUBE}, False), (extracted(formats=[{"url": "https://media.example/video"}]), True)):
            with self.subTest(expected=expected), patch("frametrace.tools.subprocess.run", return_value=output({"entries": [metadata]})):
                resolver = Resolver("mock")
                result = resolver.discover("camera", "youtube")
                self.assertEqual(result["items"][0]["verified"], expected)
                self.assertEqual(resolver.confirmed(YOUTUBE) is not None, expected)

    def test_vimeo_discovery_is_now_supported_with_missing_tool_honest(self):
        with patch("frametrace.tools.subprocess.run", return_value=output(extracted(VIMEO))):
            result = Resolver("mock").discover(VIMEO, "vimeo")
        self.assertEqual(result["status"], "resolved")
        with patch("frametrace.tools.urlopen", side_effect=URLError("offline fixture")):
            missing = Resolver(None).discover(VIMEO, "vimeo")
        self.assertEqual(missing["error_code"], "public_metadata_unavailable")
        self.assertFalse(missing["items"][0]["verified"])


class MetadataSourceTests(unittest.TestCase):
    def test_only_https_known_thumbnail_cdns(self):
        for url in ("http://example.com/a", "https://localhost/a", "https://10.0.0.1/a", "https://[::1]/a",
                    "https://example.com/a", "https://ytimg.com.evil.test/a", "https://user:pw@i.ytimg.com/a",
                    "https://i.ytimg.com:444/a", "file:///C:/a", "data:image/png;base64,abc", "https://i.ytimg.com/\\@localhost/a"):
            with self.subTest(url=url):
                self.assertIsNone(safe_thumbnail(url))
        self.assertEqual(safe_thumbnail("http://i.ytimg.com/a"), "https://i.ytimg.com/a")
        for url in ("https://i.ytimg.com/a", "https://i0.hdslb.com/a", "https://i.vimeocdn.com/a"):
            self.assertEqual(safe_thumbnail(url), url)

    def test_unverified_dummy_links_preserve_link_only_save(self):
        for url in ("https://www.youtube.com/watch?v=dummy", "https://vimeo.com/dummy"):
            parsed = parse_video_url(url)
            self.assertFalse(parsed["verified"])
            self.assertEqual(parsed["url"], url)
            with self.assertRaises(SourceError):
                parse_metadata_url(url)

    def test_normalization_does_not_hide_untrusted_subdomain_or_extra_path(self):
        for url in ("https://evil.youtube.com/watch?v=dQw4w9WgXcQ", "https://evil.bilibili.com/video/BV1xx411c7mD/",
                    "https://evil.vimeo.com/123456789", "https://youtu.be/dQw4w9WgXcQ/extra", BILIBILI + "extra",
                    YOUTUBE + "&v="):
            self.assertEqual(parse_video_url(url)["url"], url)


if __name__ == "__main__":
    unittest.main()
