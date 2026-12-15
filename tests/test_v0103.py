"""Offline regression coverage for single-video metadata projection."""
import json
import subprocess
import unittest
from unittest.mock import patch

from frametrace.sources import parse_metadata_url
from frametrace.tools import METADATA_FIELDS, METADATA_TEMPLATE, Resolver


class MetadataProjectionTests(unittest.TestCase):
    short = "https://youtu.be/VDIsRIsVgsw?si=qCqgBW8Q3lr2Pkid"
    canonical = "https://www.youtube.com/watch?v=VDIsRIsVgsw"
    bili = "https://www.bilibili.com/video/BV1xx411c7mD"

    def metadata(self, url=None):
        return dict(_type="video", id="VDIsRIsVgsw", webpage_url=url or self.canonical,
                    original_url=self.short, title=" Offline title ", uploader="Creator", channel="Channel",
                    duration=42, upload_date="20261001", release_date="20260930", description="Description",
                    thumbnail="http://127.0.0.1/unsafe.jpg",
                    thumbnails=[{"url": "https://i.ytimg.com/vi/VDIsRIsVgsw/hqdefault.jpg"}])

    def test_large_full_json_small_projection_and_canonical_identity(self):
        full = self.metadata()
        full.update(formats=[{"fragments": "x" * 8_000_001}], automatic_captions={"en": "unused"}, subtitles={})
        full_json = json.dumps(full)
        self.assertGreater(len(full_json), 8_000_000)
        projected_json = json.dumps({key: full[key] for key in METADATA_FIELDS})
        self.assertLess(len(projected_json), 2000)

        def cli(args, **kwargs):
            self.assertFalse(kwargs["shell"])
            self.assertEqual(kwargs["timeout"], 40)
            self.assertEqual(args[-2:], ["--", self.canonical])
            self.assertIn("--ignore-config", args)
            self.assertIn("--skip-download", args)
            if "--print" in args:
                self.assertEqual(args[args.index("--print") + 1], METADATA_TEMPLATE)
                return subprocess.CompletedProcess(args, 0, projected_json, "")
            return subprocess.CompletedProcess(args, 0, full_json, "")

        resolver = Resolver("mock")
        with patch("frametrace.tools.subprocess.run", side_effect=cli) as run:
            result = resolver.discover(self.short, "youtube")
        self.assertEqual(run.call_count, 1)
        self.assertEqual(result["status"], "resolved")
        item = result["items"][0]
        self.assertEqual(item["url"], self.canonical)
        self.assertEqual(item["title"], "Offline title")
        self.assertTrue(item["verified"])
        self.assertEqual(item["metadata_status"], "complete")
        self.assertEqual(item["published_at"], "2026-10-01")
        self.assertTrue(item["thumbnail_url"].startswith("https://i.ytimg.com/"))
        self.assertEqual(resolver.confirmed(self.short), item)

    def test_bilibili_single_video_uses_projection(self):
        with patch("frametrace.tools.subprocess.run", return_value=subprocess.CompletedProcess([], 0, json.dumps(self.metadata(self.bili)), "")) as run:
            result = Resolver("mock").resolve(self.bili)
        self.assertIn("--print", run.call_args.args[0])
        self.assertEqual(result["source"], "bilibili")

    def test_print_failure_falls_back_to_unverified_link_without_retry(self):
        resolver = Resolver("mock")
        with patch("frametrace.tools.subprocess.run", return_value=subprocess.CompletedProcess([], 2, "", "unsupported --print")) as run:
            result = resolver.discover(self.short, "youtube")
        self.assertEqual(run.call_count, 1)
        self.assertEqual(result["status"], "unverified")
        self.assertFalse(result["items"][0]["verified"])
        self.assertIsNone(resolver.confirmed(self.short))

    def test_invalid_or_missing_title_and_type_never_become_verified(self):
        for changes in ({"title": None}, {"title": " \x00 "}, {"title": 123}, {"_type": "playlist"},
                        {"webpage_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"}):
            with self.subTest(changes=changes):
                info = self.metadata(); info.update(changes)
                resolver = Resolver("mock")
                with patch("frametrace.tools.subprocess.run", return_value=subprocess.CompletedProcess([], 0, json.dumps(info), "")):
                    result = resolver.discover(self.short, "youtube")
                self.assertEqual(result["status"], "unverified")
                self.assertIsNone(resolver.confirmed(self.short))

    def test_optional_missing_fields_are_partial(self):
        with patch("frametrace.tools.subprocess.run", return_value=subprocess.CompletedProcess([], 0, json.dumps({"title": "Valid title", "webpage_url": self.canonical}), "")):
            item = Resolver("mock").resolve(self.short)
        self.assertEqual(item["metadata_status"], "partial")
        self.assertIn("thumbnail_url", item["missing_fields"])

    def test_utf8_byte_limit_and_full_json_limit(self):
        for text in ("x" * 8_000_001, "中" * 2_666_667):
            with patch("frametrace.tools.subprocess.run", return_value=subprocess.CompletedProcess([], 0, json.dumps({"title": text}, ensure_ascii=False), "")):
                result = Resolver("mock").discover(self.short, "youtube")
            self.assertEqual(result["status"], "unverified")
            self.assertIn("平台返回数据过大", result["message"])

    def test_search_envelope_with_full_and_flat_results_for_both_platforms(self):
        for source, prefix, url in (("youtube", "ytsearch8:", self.canonical), ("bilibili", "bilisearch8:", self.bili)):
            for full in (True, False):
                with self.subTest(source=source, full=full):
                    entry = dict(self.metadata(url), original_url=url, formats=[{"url": "https://media.example/video"}]) if full else {"title": "Flat candidate", "webpage_url": url}
                    info = {"_type": "playlist", "entries": [entry]}
                    resolver = Resolver("mock")
                    with patch("frametrace.tools.subprocess.run", return_value=subprocess.CompletedProcess([], 0, json.dumps(info), "")) as run:
                        result = resolver.discover("camera lighting", source)
                    args = run.call_args_list[0].args[0]
                    self.assertIn("--dump-single-json", args)
                    self.assertNotIn("--print", args)
                    self.assertEqual(args[-1], prefix + "camera lighting")
                    if source == "bilibili" and not full:
                        self.assertEqual(run.call_count, 2)
                        detail = run.call_args_list[1]
                        self.assertEqual(detail.args[0][1:], ["-B", "-m", "frametrace.tools", "--bili-detail", parse_metadata_url(url)["url"]])
                        self.assertFalse(detail.kwargs["shell"])
                        self.assertLessEqual(detail.kwargs["timeout"], 2)
                    else:
                        self.assertEqual(run.call_count, 1)
                    self.assertEqual(result["status"], "results")
                    self.assertEqual(result["items"][0]["verified"], full)
                    self.assertEqual(resolver.confirmed(url) is not None, full)

    def test_vimeo_cli_stays_unchanged(self):
        url = "https://vimeo.com/1237757917"
        with patch("frametrace.tools.subprocess.run", return_value=subprocess.CompletedProcess([], 0, json.dumps(self.metadata(url)), "")) as run:
            Resolver("mock").resolve(url)
        self.assertIn("--dump-single-json", run.call_args.args[0])
        self.assertNotIn("--print", run.call_args.args[0])
