"""Offline contract tests for TikTok/Xiaohongshu metadata, thumbnails, backfill and Douyin URL parsing."""
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import Mock, patch

from frametrace.cobalt import Cobalt
from frametrace.downloads import DownloadManager, RESULT_PREFIX
from frametrace.sources import SourceError, extract_share_url, parse_metadata_url, parse_video_url, safe_thumbnail, select_thumbnail
from frametrace.storage import LibraryStore
from frametrace.thumbnails import browser_thumbnail_url
from frametrace.tools import Resolver, ToolError, _xhs_extract_note_fields, _xhs_origin_video_url
from tests.helpers import workspace_temp
from tests.test_v01010 import DummyProcess, finished

TIKTOK_RAW = "https://www.tiktok.com/@rininfinite/video/7688991910060477710?is_from_webapp=1&sender_device=pc"
TIKTOK_CANON = "https://www.tiktok.com/@rininfinite/video/7688991910060477710"
TIKTOK_THUMB = (
    "https://p16-common-sign.tiktokcdn.com/tos-useast5-p-0068-tx/"
    "oQCAOC8MIQl8WIrJU24Efff5fFZArQMgXHSPgA~tplv-tiktokx-origin.image"
    "?dr=14575&x-expires=1796457600&x-signature=N%2FqptILnpvCrJaD8IKSfojWfXTY%3D"
    "&t=4d5b0474&ps=13740610&shp=81f88b70&shcp=43f4a2f9&idc=my2"
)
XHS_ID = "6a9da9d5000000002b0104f6"
XHS_URL = f"https://www.xiaohongshu.com/explore/{XHS_ID}?xsec_token=AB_fixture_token=&xsec_source=pc_user"
XHS_THUMB_HTTP = "http://sns-webpic-qc.xhscdn.com/202612031652/8c7273f2/1040g008324pkt4e!nd_dft_wlteh_jpg_3"
XHS_THUMB_HTTPS = XHS_THUMB_HTTP.replace("http://", "https://", 1)


def _completed(payload: dict) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess([], 0, json.dumps(payload), "")


class TikTokXiaohongshuMetadataTests(unittest.TestCase):
    def test_tiktok_metadata_resolution_uses_tiktok_extractor_and_normalizes_url(self):
        payload = {
            "webpage_url": TIKTOK_RAW,
            "title": "Sample TikTok Title",
            "uploader": "rininfinite",
            "channel": "Creator Display",
            "duration": 324,
            "formats": [{"ext": "mp4", "vcodec": "h264"}],
            "upload_date": "20261120",
            "description": "TikTok description excerpt",
            "thumbnail": TIKTOK_THUMB,
        }
        resolver = Resolver("mock-yt-dlp")
        with patch("frametrace.tools.subprocess.run", return_value=_completed(payload)) as run:
            item = resolver.resolve(TIKTOK_RAW)
        self.assertEqual(item["url"], TIKTOK_CANON)
        self.assertEqual(item["source"], "tiktok")
        self.assertTrue(item["verified"])
        self.assertEqual(item["author"], "rininfinite")
        self.assertEqual(item["published_at"], "2026-11-20")
        self.assertEqual(item["thumbnail_url"], TIKTOK_THUMB)
        self.assertEqual(item["metadata_status"], "complete")
        args = run.call_args.args[0]
        self.assertEqual(args[args.index("--use-extractors") + 1], "TikTok")
        self.assertIn("--dump-single-json", args)
        self.assertEqual(args[-2:], ["--", TIKTOK_CANON])
        self.assertIsNotNone(resolver.confirmed(TIKTOK_RAW))

    def test_xiaohongshu_share_text_keeps_note_and_access_parameters(self):
        shared = XHS_URL.replace("/explore/", "/discovery/item/")
        resolver = Resolver("mock-yt-dlp")
        payload = {"webpage_url": XHS_URL, "title": "Fixture", "duration": 45}
        with patch("frametrace.tools.subprocess.run", return_value=_completed(payload)) as run, \
                patch("frametrace.tools._xhs_page_fields", return_value=None):
            result = resolver.discover(f"分享一条视频笔记 {shared} 复制后查看", "youtube")
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["items"][0]["url"], XHS_URL)
        self.assertEqual(run.call_args.args[0][-2:], ["--", XHS_URL])

    def test_xiaohongshu_preserves_xsec_token_and_applies_optional_page_fields(self):
        payload = {
            "webpage_url": f"https://www.xiaohongshu.com/explore/{XHS_ID}",
            "title": "3D Scene Tutorial",
            "uploader": None,
            "duration": 384.313,
            "upload_date": None,
            "description": "Detailed breakdown",
            "thumbnail": XHS_THUMB_HTTP,
        }
        resolver = Resolver("mock-yt-dlp")
        with patch("frametrace.tools.subprocess.run", return_value=_completed(payload)) as run, \
                patch("frametrace.tools._xhs_page_fields", return_value=("TestAuthor", "2026-09-07")) as enrich:
            item = resolver.resolve(XHS_URL)
        self.assertEqual(item["url"], XHS_URL)
        self.assertEqual(item["source"], "xiaohongshu")
        self.assertTrue(item["verified"])
        self.assertEqual(item["author"], "TestAuthor")
        self.assertEqual(item["published_at"], "2026-09-07")
        self.assertEqual(item["thumbnail_url"], XHS_THUMB_HTTPS)
        self.assertEqual(item["metadata_status"], "complete")
        args = run.call_args.args[0]
        self.assertEqual(args[args.index("--use-extractors") + 1], "XiaoHongShu")
        self.assertEqual(args[-2:], ["--", XHS_URL])
        enrich.assert_called_once_with(XHS_URL, XHS_ID)
        self.assertIsNotNone(resolver.confirmed(XHS_URL))

    def test_xiaohongshu_keeps_ytdlp_result_when_page_enrichment_returns_empty(self):
        payload = {
            "webpage_url": f"https://www.xiaohongshu.com/explore/{XHS_ID}",
            "title": "Cosmic Note",
            "duration": 20.8,
            "thumbnail": XHS_THUMB_HTTP,
        }
        with patch("frametrace.tools.subprocess.run", return_value=_completed(payload)), \
                patch("frametrace.tools._xhs_page_fields", return_value=(None, None)):
            item = Resolver("mock-yt-dlp").resolve(XHS_URL)
        self.assertTrue(item["verified"])
        self.assertEqual(item["title"], "Cosmic Note")
        self.assertEqual(item["author"], "")
        self.assertIsNone(item["published_at"])
        self.assertEqual(item["metadata_status"], "partial")
        self.assertIn("author", item["missing_fields"])
        self.assertIn("published_at", item["missing_fields"])

    def test_xiaohongshu_rejects_mismatched_note_id_from_extractor(self):
        payload = {
            "webpage_url": "https://www.xiaohongshu.com/explore/ffffffffffffffffffffffff",
            "title": "Wrong note",
        }
        with patch("frametrace.tools.subprocess.run", return_value=_completed(payload)):
            with self.assertRaises(ToolError):
                Resolver("mock-yt-dlp").resolve(XHS_URL)

    def test_unapproved_xhs_and_tiktok_routes_rejected_before_extractor(self):
        for bad in (
            "https://xhslink.com/a/abc123",
            f"https://www.xiaohongshu.com/explore/{XHS_ID}/extra",
            f"https://www.xiaohongshu.com/explore/{XHS_ID}#frag",
            "https://www.xiaohongshu.com/user/profile/123",
            "https://www.tiktok.com/@rininfinite",
        ):
            with self.subTest(url=bad):
                with self.assertRaises(SourceError):
                    parse_metadata_url(bad)

    def test_thumbnail_cdn_and_fake_ip_browser_redirect_allowlist(self):
        self.assertEqual(safe_thumbnail(XHS_THUMB_HTTP), XHS_THUMB_HTTPS)
        self.assertEqual(safe_thumbnail(TIKTOK_THUMB), TIKTOK_THUMB)
        self.assertIsNone(safe_thumbnail(TIKTOK_THUMB.replace("https://", "http://", 1)))
        self.assertEqual(browser_thumbnail_url(XHS_THUMB_HTTPS), XHS_THUMB_HTTPS)
        self.assertEqual(browser_thumbnail_url(TIKTOK_THUMB), TIKTOK_THUMB)
        for unsafe in (
            XHS_THUMB_HTTPS + "?next=https://evil.invalid",
            "https://sns-webpic-qc.xhscdn.com/../secret.jpg",
            "https://other.xhscdn.com/file.jpg",
            "https://p16-common-sign.tiktokcdn.com/tos/img.jpg?next=https://evil.invalid",
            "https://p16-common-sign.tiktokcdn.com/../escape.jpg",
            "https://evil.tiktokcdn.com/tos/img.jpg",
        ):
            with self.subTest(unsafe=unsafe):
                self.assertIsNone(browser_thumbnail_url(unsafe))


class DouyinInputAndDownloadBackfillTests(unittest.TestCase):
    def test_douyin_modal_id_normalizes_to_canonical_video_url(self):
        modal = "https://www.douyin.com/user/self?from_tab_name=main&modal_id=7713578179503443227&showTab=like"
        parsed = parse_video_url(modal)
        self.assertEqual(parsed["source"], "douyin")
        self.assertEqual(parsed["url"], "https://www.douyin.com/video/7713578179503443227")
        self.assertFalse(parsed["verified"])

    def test_share_copy_extracts_single_supported_url_without_relaxing_direct_urls(self):
        copy = "4.17 f@b.Nw :7pm pda:/ 原创短片 https://v.douyin.com/36ZhxPptzIA/ 复制此链接，打开Dou音搜索！"
        self.assertEqual(extract_share_url(copy), "https://v.douyin.com/36ZhxPptzIA/")
        res = Resolver(None).discover(copy, "douyin")
        self.assertEqual(res["status"], "unverified")
        self.assertEqual(res["items"][0]["source"], "douyin")
        self.assertEqual(res["items"][0]["url"], "https://v.douyin.com/36ZhxPptzIA/")
        # Malformed direct URLs with whitespace/CRLF remain strictly rejected.
        self.assertIsNone(extract_share_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ\r\nInjected: true"))
        self.assertIsNone(extract_share_url("普通关键词搜索 没有链接"))
        self.assertIsNone(extract_share_url("两条链接 https://v.douyin.com/a/ 和 https://v.douyin.com/b/"))

    def test_tiktok_cobalt_failure_retries_once_with_ytdlp_and_works_without_cobalt(self):
        root = Path(self.enterContext(workspace_temp("tiktok-dl-")))
        dm = DownloadManager(root / "downloads", "yt-dlp-fixture")
        self.addCleanup(dm.close)
        (root / "ffprobe.exe").touch()
        self.enterContext(patch("frametrace.downloads.find_ffmpeg", return_value=root / "ffmpeg.exe"))
        spawn = self.enterContext(patch("frametrace.downloads.subprocess.Popen", side_effect=DummyProcess))
        client = dm.cobalt = Cobalt(Mock(), 0)
        client.api = Mock(return_value={"status": "error", "error": {"code": "error.api.fetch.fail"}})

        result = finished(dm, dm.start(TIKTOK_RAW))
        client.api.assert_called_once()
        args = spawn.call_args.args[0]
        self.assertEqual(args[args.index("--use-extractors") + 1], "TikTok")
        self.assertEqual(args[-2:], ["--", TIKTOK_CANON])
        self.assertTrue(result["attempts"][1]["fallback"])

        spawn.reset_mock()
        dm.cobalt = None
        finished(dm, dm.start(TIKTOK_RAW))
        spawn.assert_called_once()

    def test_ytdlp_download_backfills_unverified_bookmark_fields(self):
        root = Path(self.enterContext(workspace_temp("ytdlp-backfill-")))
        store = LibraryStore(root / "frametrace.db", root / "downloads")
        saved, _ = store.save({"url": XHS_URL})
        self.assertFalse(saved["verified"])
        self.assertEqual(saved["author"], "")
        self.assertIsNone(saved["duration"])

        dm = DownloadManager(root / "downloads", "yt-dlp-fixture", store)
        self.addCleanup(dm.close)
        dm._ytdlp_archive(XHS_URL, {
            "title": "3D Scene Tutorial",
            "uploader": "CreatorName",
            "duration": 120.5,
        }, {})
        updated = store.get(saved["id"])
        self.assertEqual(updated["title"], "3D Scene Tutorial")
        self.assertEqual(updated["author"], "CreatorName")
        self.assertEqual(updated["duration"], 120.5)
        self.assertFalse(updated["verified"])

    def test_xhs_select_thumbnail_prefers_hd_cover_over_low_res_preview(self):
        prv = "http://sns-webpic-qc.xhscdn.com/20261203/aaa/1040g008!nd_prv_wlteh_jpg_3"
        dft = "http://sns-webpic-qc.xhscdn.com/20261203/bbb/1040g008!nd_dft_wlteh_jpg_3"
        h5 = "http://sns-webpic-qc.xhscdn.com/20261203/ccc/1040g008!h5_1080jpg"
        picked = select_thumbnail({
            "thumbnail": prv,
            "thumbnails": [{"url": dft, "width": 720, "height": 1280}, {"url": prv, "width": 720, "height": 1280}],
        })
        self.assertEqual(picked, dft.replace("http://", "https://", 1))
        picked_h5 = select_thumbnail({
            "thumbnail": prv,
            "thumbnails": [{"url": dft}, {"url": h5}, {"url": prv}],
        })
        self.assertEqual(picked_h5, h5.replace("http://", "https://", 1))

    def test_xhs_h5_note_extraction_and_origin_video_validation(self):
        h5_note = {
            "noteId": XHS_ID,
            "title": "教程｜用Codex 做 3D 场景",
            "user": {"nickName": "海辛Hyacinth"},
            "time": 1788742877000,
            "imageList": [{"infoList": [
                {"imageScene": "H5_PRV", "url": "http://sns-webpic-qc.xhscdn.com/20261203/a/1040!style_low"},
                {"imageScene": "H5_DTL", "url": "http://sns-webpic-qc.xhscdn.com/20261203/b/1040!h5_1080jpg"},
            ]}],
            "video": {"consumer": {"originVideoKey": "pre_post/1040g0cg3259gmn1fk6rg5qenei3crdv9cqo5fuo"}},
        }
        fields = _xhs_extract_note_fields(h5_note)
        self.assertEqual(fields["author"], "海辛Hyacinth")
        self.assertEqual(fields["published_at"], "2026-09-07")
        self.assertEqual(fields["thumbnail_url"], "https://sns-webpic-qc.xhscdn.com/20261203/b/1040!h5_1080jpg")
        self.assertEqual(fields["origin_video_url"], "https://sns-video-bd.xhscdn.com/pre_post/1040g0cg3259gmn1fk6rg5qenei3crdv9cqo5fuo")

        for bad_key in ("", "../secret.mp4", "https://evil.test/a.mp4", "key?x=1", "short"):
            with self.subTest(bad_key=bad_key):
                self.assertIsNone(_xhs_origin_video_url(bad_key))

    def test_xhs_download_uses_origin_video_key_and_falls_back_to_extractor(self):
        root = Path(self.enterContext(workspace_temp("xhs-origin-dl-")))
        dm = DownloadManager(root / "downloads", "yt-dlp-fixture")
        self.addCleanup(dm.close)
        (root / "ffprobe.exe").touch()
        self.enterContext(patch("frametrace.downloads.find_ffmpeg", return_value=root / "ffmpeg.exe"))
        spawn = self.enterContext(patch("frametrace.downloads.subprocess.Popen", side_effect=DummyProcess))
        origin_url = "https://sns-video-bd.xhscdn.com/1040g2so324pkt4e27a005p4aa4rqmo75rotg280"
        self.enterContext(patch("frametrace.downloads._xhs_page_data", return_value={
            "title": "教程", "author": "海辛Hyacinth", "origin_video_url": origin_url,
        }))

        result = finished(dm, dm.start(XHS_URL))
        self.assertEqual(spawn.call_count, 2)
        first_args = spawn.call_args_list[0].args[0]
        second_args = spawn.call_args_list[1].args[0]
        self.assertEqual(first_args[first_args.index("--use-extractors") + 1], "generic")
        self.assertEqual(first_args[-2:], ["--", origin_url])
        self.assertEqual(second_args[second_args.index("--use-extractors") + 1], "XiaoHongShu")
        self.assertEqual(second_args[-2:], ["--", XHS_URL])
        self.assertTrue(result["attempts"][1]["fallback"])


if __name__ == "__main__":
    unittest.main()
