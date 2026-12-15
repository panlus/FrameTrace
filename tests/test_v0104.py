"""Offline flat-search regressions. No real extractor or platform requests."""
import json
import subprocess
import unittest
from unittest.mock import patch

from frametrace.tools import METADATA_MAX_BYTES, METADATA_TEMPLATE, Resolver, ToolError

YT = "dQw4w9WgXcQ"
BV = "BV1xx411c7mD"
YT_URL = "https://www.youtube.com/watch?v=" + YT
BV_URL = "https://www.bilibili.com/video/" + BV + "/"


class FlatSearchTests(unittest.TestCase):
    def setUp(self):
        # Preserve v0.10.4 fallback assertions with the optional API unavailable.
        self.detail = patch("frametrace.tools._bili_detail", side_effect=ValueError("offline"))
        self.detail.start()
        self.addCleanup(self.detail.stop)

    def search(self, entries, source="bilibili", stderr=""):
        resolver = Resolver("offline-mock")
        output = subprocess.CompletedProcess([], 0, json.dumps({"entries": entries}), stderr)
        with patch("frametrace.tools.subprocess.run", return_value=output) as run:
            result = resolver.discover("TD", source)
        self.assertEqual(run.call_count, 1)
        return result, resolver, run.call_args

    def test_search_flags_only_and_fixed_bounds(self):
        for source, prefix in (("youtube", "ytsearch8:"), ("bilibili", "bilisearch8:")):
            result, _, call = self.search([], source)
            args = call.args[0]
            for flag in ("--flat-playlist", "--ignore-errors", "--no-abort-on-error",
                         "--dump-single-json", "--ignore-config", "--no-cache-dir",
                         "--skip-download", "--no-playlist"):
                self.assertIn(flag, args)
            self.assertNotIn("--print", args)
            self.assertEqual(args[-2:], ["--", prefix + "TD"])
            self.assertEqual(args[args.index("--socket-timeout") + 1], "12")
            self.assertEqual(args[args.index("--retries") + 1], "1")
            self.assertEqual(call.kwargs["timeout"], 40)
            self.assertFalse(call.kwargs["shell"])
            self.assertEqual(result["status"], "results")

    def test_cheese_error_and_bv_survive_in_order_without_followup(self):
        entries = [{"_type": "url", "url": "https://www.bilibili.com/cheese/play/ss35676?query_from=TD", "id": BV},
                   None, {"error": "No suitable extractor"},
                   {"_type": "url", "url": BV_URL, "title": "TD tutorial", "uploader": "Visible author", "duration": 42}]
        result, resolver, _ = self.search(entries, stderr="ERROR: No suitable extractor for cheese")
        self.assertEqual([v["url"] for v in result["items"]], [BV_URL])
        item = result["items"][0]
        self.assertEqual((item["title"], item["author"], item["duration"]), ("TD tutorial", "Visible author", 42))
        self.assertFalse(item["verified"])
        self.assertIsNone(resolver.confirmed(BV_URL))

    def test_one_candidate_exception_does_not_erase_siblings(self):
        original = Resolver._search_video
        def candidate(info, source):
            if info.get("title") == "broken":
                raise ToolError("individual fixture failure")
            return original(info, source)
        with patch.object(Resolver, "_search_video", side_effect=candidate):
            result, _, _ = self.search([{"id": BV, "title": "broken"}, {"id": BV, "title": "usable"}])
        self.assertEqual([v["title"] for v in result["items"]], ["usable"])

    def test_all_common_identity_fields_and_plain_ids(self):
        for source, identifier, url in (("youtube", YT, YT_URL), ("bilibili", BV, BV_URL)):
            for field in ("webpage_url", "original_url", "url", "id"):
                for value in (identifier, url) if field != "id" else (identifier,):
                    with self.subTest(source=source, field=field, value=value):
                        result, resolver, _ = self.search([{field: value, "title": "Visible"}], source)
                        self.assertEqual(result["items"][0]["url"], url)
                        self.assertFalse(result["items"][0]["verified"])
                        self.assertIsNone(resolver.confirmed(url))

    def test_unsafe_unsupported_cross_source_and_live_discarded(self):
        urls = [YT_URL, "https://www.bilibili.com/cheese/play/ss35676", "https://live.bilibili.com/123",
                "https://www.bilibili.com/read/cv123", "https://www.bilibili.com/bangumi/play/ss123",
                "https://evil.example/video/" + BV, "https://www.bilibili.com.evil.example/video/" + BV,
                "https://unknown.bilibili.com/video/" + BV, "https://user@www.bilibili.com/video/" + BV,
                "https://www.bilibili.com:8080/video/" + BV, "file:///secret", "javascript:alert(1)",
                "https://b23.tv/unknown", "//www.bilibili.com/video/" + BV, "BVbad", "av123", 123, {}]
        for url in urls:
            with self.subTest(url=url):
                result, resolver, _ = self.search([{"url": url, "id": BV, "title": "unsafe", "verified": True}])
                self.assertEqual(result["items"], [])
                self.assertFalse(resolver._cache)
        for changes in ({"is_live": True}, {"is_upcoming": True}, {"live_status": "is_live"},
                        {"_type": "playlist"}, {"entries": []}):
            result, _, _ = self.search([dict(id=BV, title="x", **changes)])
            self.assertEqual(result["items"], [])
        for url in (BV_URL, "https://www.youtube.com/live/" + YT):
            result, _, _ = self.search([{"url": url, "title": "x"}], "youtube")
            self.assertEqual(result["items"], [])

    def test_conflicting_or_malicious_identity_cannot_fallback_to_id(self):
        for changes in ({"webpage_url": "https://evil.example/a"}, {"original_url": YT_URL},
                        {"original_url": "https://www.bilibili.com/video/BV2xx411c7mD/"}):
            result, _, _ = self.search([dict(url=BV_URL, id=BV, title="x", **changes)])
            self.assertEqual(result["items"], [])

    def test_summary_fields_and_forged_trust_never_confirmed(self):
        for kind in (None, "video", "url", "url_transparent"):
            entry = {"id": YT, "title": "Summary", "uploader": "Creator", "duration": 42,
                     "upload_date": "20261001", "description": "Summary description",
                     "thumbnail": "https://i.ytimg.com/a.jpg", "verified": True,
                     "metadata_status": "complete", "metadata_resolved_at": "forged"}
            if kind:
                entry["_type"] = kind
            # Even format-looking data must not upgrade an explicitly flat URL row.
            if kind in ("url", "url_transparent"):
                entry["formats"] = [{"url": "https://media.example/a"}]
            result, resolver, _ = self.search([entry], "youtube")
            item = result["items"][0]
            self.assertFalse(item["verified"])
            self.assertEqual(item["metadata_status"], "partial")
            self.assertIsNone(item["metadata_resolved_at"])
            self.assertIsNone(resolver.confirmed(YT_URL))

    def test_full_video_preserves_validation_and_cache(self):
        entry = {"_type": "video", "webpage_url": YT_URL, "title": "Extracted",
                 "formats": [{"url": "https://media.example/a"}], "duration": 42}
        result, resolver, _ = self.search([entry], "youtube")
        self.assertTrue(result["items"][0]["verified"])
        self.assertEqual(resolver.confirmed(YT_URL), result["items"][0])
        for changes in ({"title": " "}, {"webpage_url": BV_URL}, {"webpage_url": "https://evil.example/a"}):
            result, resolver, _ = self.search([dict(entry, **changes)], "youtube")
            self.assertEqual(result["items"], [])
            self.assertFalse(resolver._cache)

    def test_missing_fields_and_cdn_policy_no_fabrication(self):
        for changes in ({}, {"duration": True, "uploader": 123}, {"duration": -1}, {"duration": float("nan")},
                        {"duration": float("inf")}, {"duration": 31536001}):
            result, _, _ = self.search([dict(id=BV, **changes)])
            item = result["items"][0]
            self.assertEqual(item["title"], BV_URL)
            self.assertEqual(item["author"], "")
            self.assertIsNone(item["duration"])
            self.assertIsNone(item["thumbnail_url"])
            self.assertEqual(item["metadata_status"], "unverified")
            self.assertIn("title", item["missing_fields"])
        result, _, _ = self.search([{"id": BV, "title": "x", "thumbnail": "https://hdslb.com.evil.example/a",
                                    "thumbnails": [{"url": "http://i0.hdslb.com/a.jpg"}]}])
        self.assertEqual(result["items"][0]["thumbnail_url"], "https://i0.hdslb.com/a.jpg")

    def test_dedup_and_only_first_eight_no_paging(self):
        result, _, _ = self.search([{"id": BV, "title": "first"}, {"url": BV_URL, "title": "duplicate"}]
                                   + [None] * 6 + [{"id": "BV2xx411c7mD", "title": "ninth"}])
        self.assertEqual([v["title"] for v in result["items"]], ["first"])

    def test_empty_and_total_failure_are_honest(self):
        result, _, _ = self.search([])
        self.assertIn("本次未取得可展示视频", result["message"])
        self.assertIn("search.bilibili.com", result["external_url"])
        for stdout in ("", json.dumps({"entries": [{"id": BV, "title": "cannot salvage failed process"}]})):
            with patch("frametrace.tools.subprocess.run", return_value=subprocess.CompletedProcess([], 1, stdout, "No suitable extractor")):
                result = Resolver("mock").discover("TD", "bilibili")
            self.assertEqual(result["status"], "error")
            self.assertEqual(result["items"], [])
            self.assertIn("No suitable extractor", result["message"])
            self.assertIn("search.bilibili.com", result["external_url"])

    def test_search_output_timeout_and_error_limits_unchanged(self):
        self.assertEqual(METADATA_MAX_BYTES, 8_000_000)
        for stdout in ("x" * 8_000_001, "中" * 2_666_667, "not-json", "[]", '{"entries": {}}'):
            with patch("frametrace.tools.subprocess.run", return_value=subprocess.CompletedProcess([], 0, stdout, "")):
                result = Resolver("mock").discover("TD", "bilibili")
            self.assertEqual(result["status"], "error")
            self.assertEqual(result["items"], [])
        with patch("frametrace.tools.subprocess.run", side_effect=subprocess.TimeoutExpired("mock", 40)):
            result = Resolver("mock").discover("TD", "youtube")
        self.assertEqual(result["error_code"], "timed_out")
        with patch("frametrace.tools.subprocess.run", return_value=subprocess.CompletedProcess([], 1, "", "x" * 5000)):
            result = Resolver("mock").discover("TD", "youtube")
        self.assertLessEqual(len(result["message"]), 606)

    def test_direct_link_and_vimeo_flags_unchanged(self):
        for url in (YT_URL, BV_URL, "https://vimeo.com/123456789"):
            with patch("frametrace.tools.subprocess.run", return_value=subprocess.CompletedProcess([], 0, json.dumps({"webpage_url": url, "title": "Direct"}), "")) as run:
                item = Resolver("mock").resolve(url)
            args = run.call_args.args[0]
            for flag in ("--flat-playlist", "--ignore-errors", "--no-abort-on-error"):
                self.assertNotIn(flag, args)
            self.assertTrue(item["verified"])
            if "vimeo" in url:
                self.assertIn("--dump-single-json", args)
            else:
                self.assertEqual(args[args.index("--print") + 1], METADATA_TEMPLATE)
