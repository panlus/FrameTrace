"""Offline round 2 discovery contracts. No platform requests or writes to user data."""
import asyncio
import json
import runpy
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from frametrace.douyin_api import DouyinAPI, _bridge_error
from frametrace.sources import SourceError
from frametrace.tools import Resolver


XHS_ID = "6a9da9d5000000002b0104f6"
XHS = f"https://www.xiaohongshu.com/explore/{XHS_ID}"
PHOTO = {"urlDefault": "https://sns-webpic-qc.xhscdn.com/one.jpg"}
VIDEO = {"consumer": {"originVideoKey": "pre_post/1040g0cg3259gmn1fk6rg5qenei3crdv9cqo5fuo"}}
IG = "https://www.instagram.com/p/MyPost"
X = "https://x.com/public/status/123456789"
TIKTOK = "https://www.tiktok.com/@studio/video/123456789"


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.resolver = Resolver("mock")
        self.run = self.enterContext(patch("frametrace.tools.subprocess.run"))
        self.public = self.enterContext(patch("frametrace.tools._public_json", return_value={}))
        self.note = self.enterContext(patch("frametrace.tools._xhs_read_initial_state", return_value={}))

    def extract(self, url, payload):
        self.run.return_value = subprocess.CompletedProcess([], 0, json.dumps(payload), "")
        return self.resolver.discover(url, "youtube")

    def failure(self, url, reason):
        self.run.return_value = subprocess.CompletedProcess([], 1, "", "ERROR: [platform] id: " + reason)
        return self.resolver.discover(url, "youtube")

    def assert_unavailable(self, result, code):
        self.assertEqual(result["error_code"], code)
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["items"], [])
        self.assertNotIn("尝试下载", result["message"])
        self.assertIsNone(self.resolver.confirmed(result["external_url"]))

    def assert_unverified(self, result, code="extraction_failed"):
        self.assertEqual(result["error_code"], code)
        self.assertEqual(result["status"], "unverified")
        self.assertEqual(len(result["items"]), 1)
        self.assertFalse(result["items"][0]["verified"])
        self.assertIn("收藏", result["message"])

    def xhs_state(self, **note):
        self.note.return_value = {"noteData": {"data": {"noteData": {"noteId": XHS_ID, "title": "教程", **note}}}}

    def test_full_note_not_its_cover_decides_type(self):
        self.xhs_state(type="normal", imageList=[PHOTO, PHOTO])
        self.assert_unavailable(self.failure(XHS, "no video found"), "images_only")
        self.xhs_state(type="text", imageList=[], desc="Discussion")
        self.assert_unavailable(self.extract(XHS, {"title": "Text", "thumbnail": PHOTO["urlDefault"]}), "text_only")
        self.xhs_state(type="normal", imageList=[PHOTO, {"video": VIDEO}])
        result = self.failure(XHS, "no video found")
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["items"][0]["title"], "教程")
        self.assertNotIn("originVideoKey", str(result))

    def test_partial_or_ambiguous_notes_still_allow_save_and_download(self):
        for fields in ({"imageList": [PHOTO]}, {"type": "normal", "imageList": []},
                       {"type": "normal", "imageList": [PHOTO, None]},
                       {"type": "normal", "imageList": [PHOTO], "imageCount": 2},
                       {"type": "normal", "imageList": [PHOTO], "quotedNote": {"title": "Unknown"}},
                       {"type": "normal", "imageList": [PHOTO, {**PHOTO, "livePhoto": True}]},
                       {"type": "normal", "imageList": [PHOTO], "noteId": "f" * 24}):
            with self.subTest(fields=fields):
                self.xhs_state(**fields)
                result = self.failure(XHS, "no video found")
                self.assert_unverified(result)
                self.assertIn("尝试下载", result["message"])

    def test_carousel_selects_real_video_from_matching_post(self):
        playlist = {"_type": "playlist", "title": "Scenes", "webpage_url": IG, "entries": [
            {"title": "Cover", "media_type": "photo", "thumbnail": PHOTO["urlDefault"]},
            {"title": "Clip", "duration": 8, "webpage_url": IG},
        ]}
        self.assertEqual(self.extract(IG, playlist)["items"][0]["title"], "Clip")
        playlist["entries"][1]["webpage_url"] = IG + "Other"
        self.assert_unverified(self.extract(IG, playlist))
        self.assert_unverified(self.extract(IG, {"title": "Only a title", "thumbnail": PHOTO["urlDefault"]}))

    def test_tiktok_title_cover_and_soundtrack_do_not_verify_video(self):
        summary = {"title": "Slideshow", "thumbnail": PHOTO["urlDefault"], "webpage_url": TIKTOK}
        for fields in ({}, {"duration": 10}, {"vcodec": "none", "duration": 12, "ext": "mp4"},
                       {"media_type": "photo", "duration": 5}, {"ext": "jpg"},
                       {"ext": "mp3", "duration": 20}, {"media_type": "audio", "acodec": "aac"},
                       {"duration": 6, "formats": [{"vcodec": "none", "acodec": "aac", "ext": "mp4"}]},
                       {"duration": 8, "formats": [{"ext": "mp4", "acodec": "aac"}, {"ext": "jpg"}]},
                       {"duration": 9, "formats": [{"ext": "webp", "vcodec": "images"}]},
                       {"entries": [{"ext": "jpg"}, {"vcodec": "none", "duration": 8}]}):
            with self.subTest(fields=fields):
                self.assert_unverified(self.extract(TIKTOK, {**summary, **fields}))
                self.assertIsNone(self.resolver.confirmed(TIKTOK))

    def test_tiktok_checks_post_and_entry_before_selecting_video(self):
        post = {"_type": "playlist", "title": "Post", "webpage_url": TIKTOK}
        clip = {"title": "Clip", "webpage_url": TIKTOK + "?share=1", "vcodec": "h264", "acodec": "none"}
        for wrong in ({"webpage_url": TIKTOK + "9"}, {"original_url": TIKTOK + "9"}, {"id": "9"},
                      {"webpage_url": TIKTOK.replace("www.tiktok.com", "example.org")}):
            with self.subTest(wrong=wrong):
                self.assert_unverified(self.extract(TIKTOK, {**clip, **wrong}))
                self.assert_unverified(self.extract(TIKTOK, {**post, **wrong, "entries": [clip]}))
                self.assert_unverified(self.extract(TIKTOK, {**post, "entries": [{**clip, **wrong}]}))
                self.assertIsNone(self.resolver.confirmed(TIKTOK))
        entries = [{"ext": "jpg"}, {"duration": 8, "vcodec": "none"}, {**clip, "title": "Other", "id": "9"}, clip]
        result = self.extract(TIKTOK, {**post, "entries": entries})
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(self.resolver.confirmed(TIKTOK)["title"], "Clip")
        self.assertTrue(self.extract(TIKTOK, clip)["items"][0]["verified"])

    def test_extractor_failure_never_proves_deletion_or_media_type(self):
        for raw in ("No video could be found in this tweet", "This tweet is unavailable",
                    "HTTP Error 404", "This video may have been deleted", "https://example.org/private TOKEN"):
            with self.subTest(raw=raw):
                result = self.failure(X, raw)
                self.assert_unverified(result)
                self.assertNotIn(raw, str(result))
                self.assertNotIn("删除", result["message"])

    def test_explicit_access_reasons_and_invalid_index_do_not_fall_through(self):
        for reason, code in (("Account authentication is required.", "login_required"),
                             ("You are not authorized to view this protected tweet", "protected_account"),
                             ("NSFW tweet requires authentication", "login_required"),
                             ("This account is protected", "protected_account"),
                             ("This video is private", "restricted"),
                             ("This tweet has been deleted.", "deleted"),
                             ("Video #3 is unavailable", "invalid_media_index"),
                             ("Media #1 is not a video", "invalid_media_index")):
            with self.subTest(reason=reason):
                self.assert_unavailable(self.failure(X + "/video/3", reason), code)
        self.public.assert_not_called()
        self.assert_unverified(self.failure("https://vimeo.com/123456", "Login required"), "login_required")

    def test_retryable_errors_never_disclose_extractor_output(self):
        for raw, code in (("Read timed out", "timed_out"), ("HTTP Error 429", "rate_limited"),
                          ("Connection refused", "network_error")):
            with self.subTest(raw=raw):
                result = self.failure(IG, raw + " https://example.org/private")
                self.assert_unverified(result, code)
                self.assertNotIn("example.org", result["message"])
                self.assertNotIn("ERROR", result["message"])

    def test_oembed_title_is_not_a_video(self):
        for provider, url in (("Pinterest", "https://www.pinterest.com/pin/1234"),
                              ("reddit", "https://www.reddit.com/comments/abc")):
            self.public.return_value = {"provider_name": provider, "title": "Text", "type": "rich"}
            self.assert_unverified(self.failure(url, "no extractable video"))

    def test_bad_routes_and_supported_short_links(self):
        self.assert_unavailable(self.resolver.discover("https://www.youtube.com/watch?v=bad", "youtube"), "unsupported_url")
        with self.assertRaises(SourceError):
            self.resolver.discover("not a URL", "x")
        xhs_short = self.resolver.discover("https://xhslink.com/a/abc", "youtube")
        self.assert_unverified(xhs_short, "short_link")
        self.assertNotIn("尝试下载", xhs_short["message"])
        self.assertFalse(xhs_short["can_download"])
        for sources, allowed in ((set(), False), ({"bilibili"}, True)):
            result = self.resolver.discover("https://b23.tv/ABc", "youtube", download_sources=sources)
            self.assert_unverified(result, "short_link")
            self.assertEqual(result["can_download"], allowed)
            self.assertEqual("尝试下载" in result["message"], allowed)
        self.run.assert_not_called()

    def test_douyin_adapter_preserves_explicit_flags(self):
        client = self.resolver.douyin_api = Mock()
        for code in ("deleted", "restricted", "images_only"):
            client.resolve.side_effect = _bridge_error({"code": code, "message": "internal"}, 422)
            result = self.resolver.discover("https://www.douyin.com/video/7351234567891234567", "youtube")
            self.assert_unavailable(result, code)
            self.assertNotIn("internal", result["message"])

    def test_douyin_short_note_uses_detail_before_classifying(self):
        # Run the bridge itself offline, even without the optional DTK runtime.
        short = "https://v.douyin.com/abCD123/"
        post_id = "7351234567891234567"
        canonical = f"https://www.douyin.com/video/{post_id}"
        modules = {name: MagicMock() for name in (
            "httpx", "dtk", "dtk.core.errors", "dtk.core.types", "dtk.media.domains",
            "dtk.platforms.douyin.adapter", "dtk.platforms.douyin.endpoints", "dtk.signing.base",
            "dtk.signing.native.signer", "dtk.signing.native.websign", "dtk.transport.base",
            "dtk.transport.emulation", "dtk.transport.wreq_transport", "dtk.urls.expand",
        )}
        modules["dtk"].__version__ = "fixture"
        modules["dtk.urls.expand"].expand = AsyncMock(return_value=canonical.replace("/video/", "/note/"))
        modules["dtk.media.domains"].allowed_mirrors.side_effect = lambda urls, platform: (urls, [])
        with patch.dict(sys.modules, modules):
            bridge = SimpleNamespace(**runpy.run_module("frametrace.douyin_bridge"))
        engine = object.__new__(bridge.DouyinEngine)
        engine._run = lambda task, timeout: asyncio.run(task)
        media = SimpleNamespace(covers=[], video=None, streams=[])
        content = SimpleNamespace(content_id=post_id, is_private=False, is_deleted=False,
                                  kind=SimpleNamespace(value="image_album"), media=media, title="Post",
                                  duration_ms=9000, author=None, description="", created_at=None)

        async def detail(aweme_id):
            self.assertEqual(aweme_id, post_id)
            return engine._detail(aweme_id, content)

        def request(method, path, payload, *, timeout):
            try:
                if path == "/expand":
                    return {"canonical_url": engine.expand(payload["url"])}
                self.assertEqual((path, payload["url"]), ("/resolve", canonical))
                return engine.resolve(payload["url"])
            except bridge.BridgeError as exc:
                raise _bridge_error({"code": exc.code, "message": exc.message}, exc.status) from None

        engine._public_first = detail
        client = self.resolver.douyin_api = DouyinAPI(None, 1, "fixture")
        client._request_json = request
        still = {"url_list": ["https://example.org/slide.jpg"]}
        for placeholder in (None, {}, {"duration": 0}, {"url_list": []}, {"play_addr": {"url_list": []}}):
            content.raw = {"images": [still, still], "video": placeholder}
            self.assert_unavailable(self.resolver.discover(short, "douyin"), "images_only")
        for second in ({}, {"url_list": [None]}, {**still, "video": {"play_addr": {"url_list": ["clip"]}}},
                       {**still, "live_photo_type": 1}, {**still, "clip_type": 4}):
            content.raw = {"images": [still, second]}
            self.assert_unverified(self.resolver.discover(short, "douyin"))
        content.raw = {"images": [still], "video": {"play_addr": {"url_list": ["clip"]}}}
        self.assert_unverified(self.resolver.discover(short, "douyin"))
        for invalid in (f"https://example.org/note/{post_id}", "https://www.douyin.com/note/123",
                        f"https://www.douyin.com/note/{post_id}/extra"):
            modules["dtk.urls.expand"].expand.return_value = invalid
            self.assert_unavailable(self.resolver.discover(short, "douyin"), "unsupported_url")
        content.kind.value = "video"
        content.raw = {"video": {"play_addr": {"url_list": ["clip"]}}}
        media.video = SimpleNamespace(url="clip", urls=[], watermark=False, width=1280, height=720,
                                      bitrate=None, size_bytes=None)
        for route in ("/note/", "/video/"):
            modules["dtk.urls.expand"].expand.return_value = canonical.replace("/video/", route)
            result = self.resolver.discover(short, "douyin")
            self.assertEqual(result["status"], "resolved")
            self.assertEqual(result["items"][0]["url"], canonical)
