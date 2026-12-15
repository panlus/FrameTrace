"""Offline regression tests for MANA native support and Xiaohongshu direct MP4 extension fix."""
from __future__ import annotations

import io
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from frametrace.downloads import DownloadManager, RESULT_PREFIX, _probe_av, final_media
from frametrace.sources import SourceError, parse_metadata_url, parse_video_url, safe_thumbnail
from frametrace.storage import LibraryStore
from frametrace.thumbnails import browser_thumbnail_url
from frametrace.tools import Resolver
from tests.helpers import workspace_temp


class ManaAndXhsFixTests(unittest.TestCase):
    def test_mana_url_normalization_and_thumbnail_allowlist(self):
        pc = parse_video_url("https://www.manamana.net/video/detail?id=3036401#!zh")
        self.assertEqual(pc["source"], "mana")
        self.assertEqual(pc["url"], "https://www.manamana.net/video/detail?id=3036401")

        mobile = parse_metadata_url("https://m.manamana.net/video/detail?id=3036401#!en")
        self.assertEqual(mobile["source"], "mana")
        self.assertEqual(mobile["url"], "https://www.manamana.net/video/detail?id=3036401")

        with self.assertRaises(SourceError):
            parse_video_url("https://www.manamana.net/article/detail?id=12345")
        with self.assertRaises(SourceError):
            parse_metadata_url("https://www.manamana.net/video")

        thumb = "https://image.manamana.net/1796980736000_uGhfVNlB"
        self.assertEqual(safe_thumbnail(thumb), thumb)
        self.assertEqual(browser_thumbnail_url(thumb), thumb)

    def test_mana_resolver_extracts_full_metadata_without_ytdlp(self):
        fake_data = {
            "video_id": "3036401",
            "title": "《共生之榕》",
            "author": "NOTHING LAB 未存在",
            "thumbnail_url": "https://image.manamana.net/1796980736000_uGhfVNlB",
            "duration": 73.0,
            "published_at": "2026-12-11",
            "description": "设计说明：交互式生态光影装置。",
            "streams": {
                "1080p": "https://video.manamana.net/key1080",
                "720p": "https://video.manamana.net/key720",
                "480p": "https://video.manamana.net/key480",
            },
        }
        with patch("frametrace.tools._mana_video_data", return_value=fake_data):
            res = Resolver(None).resolve("https://www.manamana.net/video/detail?id=3036401#!zh")
        self.assertTrue(res["verified"])
        self.assertEqual(res["source"], "mana")
        self.assertEqual(res["title"], "《共生之榕》")
        self.assertEqual(res["author"], "NOTHING LAB 未存在")
        self.assertEqual(res["duration"], 73.0)
        self.assertEqual(res["published_at"], "2026-12-11")
        self.assertIn("交互式生态光影装置", res["description_snippet"])
        self.assertEqual(res["missing_fields"], [])

    def test_mana_direct_download_honors_quality_and_allows_silent_video(self):
        with workspace_temp("mana-dl-") as tmp:
            root = Path(tmp)
            dl_dir = root / "downloads"
            store = LibraryStore(root / "frametrace.db", dl_dir)
            manager = DownloadManager(dl_dir, None, store)
            manager.set_quality("720p")

            fake_data = {
                "video_id": "3036401",
                "title": "Symbiotic Banyan",
                "author": "NOTHING LAB",
                "thumbnail_url": None,
                "duration": 73.0,
                "published_at": "2026-12-11",
                "description": "",
                "streams": {
                    "1080p": "https://video.manamana.net/key1080",
                    "720p": "https://video.manamana.net/key720",
                    "480p": "https://video.manamana.net/key480",
                },
            }
            seen_urls = []

            class FakeResp:
                headers = {"Content-Length": "16"}

                def __init__(self, req_url):
                    self._url = req_url
                    self._stream = io.BytesIO(b"0123456789abcdef")

                def geturl(self):
                    return self._url

                def read(self, n=-1):
                    return self._stream.read(n)

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

            def fake_urlopen(req, timeout=30):
                seen_urls.append(req.full_url)
                return FakeResp(req.full_url)

            fake_ffmpeg = root / "ffmpeg.exe"
            fake_ffprobe = root / "ffprobe.exe"
            fake_ffmpeg.write_bytes(b"")
            fake_ffprobe.write_bytes(b"")

            # Silent generative art video (video-only stream, no audio)
            silent_probe_json = json.dumps({
                "streams": [{"codec_type": "video", "codec_name": "h264", "disposition": {"attached_pic": 0}}],
                "format": {"duration": "73.0"},
            })

            with patch("frametrace.downloads._mana_video_data", return_value=fake_data), \
                 patch("frametrace.downloads.urlopen", side_effect=fake_urlopen), \
                 patch("frametrace.downloads.find_ffmpeg", return_value=fake_ffmpeg), \
                 patch("frametrace.downloads.subprocess.run", return_value=type("R", (), {"stdout": silent_probe_json})()):
                task = manager.start("https://www.manamana.net/video/detail?id=3036401#!zh")
                worker = manager._workers.get(task["id"])
                if worker:
                    worker.join(timeout=5)

            self.assertEqual(seen_urls, ["https://video.manamana.net/key720"])
            done = manager.get(task["id"])
            self.assertIsNotNone(done)
            self.assertEqual(done["status"], "completed")
            self.assertTrue((dl_dir / done["files"][0]).is_file())

    def test_final_media_video_only_opt_in_preserves_default_av_guard(self):
        with workspace_temp("av-guard-") as tmp:
            root = Path(tmp)
            target = root / "task"
            target.mkdir()
            media = target / "media.mp4"
            media.write_bytes(b"bytes")
            fake_ffmpeg = root / "ffmpeg.exe"
            fake_ffprobe = root / "ffprobe.exe"
            fake_ffmpeg.write_bytes(b"")
            fake_ffprobe.write_bytes(b"")
            silent_probe_json = json.dumps({
                "streams": [{"codec_type": "video", "codec_name": "h264", "disposition": {"attached_pic": 0}}],
                "format": {"duration": "12.0"},
            })
            evidence = RESULT_PREFIX + json.dumps({"filepath": str(media)})
            with patch("frametrace.downloads.subprocess.run", return_value=type("R", (), {"stdout": silent_probe_json})()):
                # Default strict AV guard still rejects silent single-file split-risk streams
                self.assertFalse(_probe_av(media, fake_ffmpeg))
                self.assertEqual(final_media(evidence, target, fake_ffmpeg), [])
                # Opt-in for verified progressive direct streams accepts silent video
                self.assertTrue(_probe_av(media, fake_ffmpeg, allow_video_only=True))
                self.assertEqual(final_media(evidence, target, fake_ffmpeg, allow_video_only=True), [media])

    def test_xiaohongshu_origin_video_forces_mp4_output_for_extensionless_cdn_url(self):
        with workspace_temp("xhs-mp4-") as tmp:
            root = Path(tmp)
            dl_dir = root / "downloads"
            store = LibraryStore(root / "frametrace.db", dl_dir)
            manager = DownloadManager(dl_dir, "fake-yt-dlp", store)
            fake_ffmpeg = root / "ffmpeg.exe"
            fake_ffprobe = root / "ffprobe.exe"
            fake_ffmpeg.write_bytes(b"")
            fake_ffprobe.write_bytes(b"")

            seen_args = []
            xhs_url = "https://www.xiaohongshu.com/explore/6b193136000000000d00616d"
            xhs_meta = {
                "title": "AI生命模拟系统探索",
                "author": "HumanMeat",
                "origin_video_url": "https://sns-video-bd.xhscdn.com/spectrum/1040g358328i9fk42ic105nmbloggblqqk06bko8",
            }

            class FakeProc:
                returncode = 0
                pid = 999

                def __init__(self, target_dir: Path, out_name: str):
                    media = target_dir / out_name
                    media.write_bytes(b"mp4-av-bytes")
                    line = RESULT_PREFIX + json.dumps({"filepath": str(media)}) + "\n"
                    self.stdout = io.StringIO(line)
                    self.stderr = io.StringIO("")

                def poll(self):
                    return 0

                def wait(self, timeout=None):
                    return 0

            def fake_popen(args, **_kwargs):
                seen_args.append(args)
                target = Path(args[args.index("--paths") + 1])
                out_name = args[args.index("--output") + 1]
                return FakeProc(target, out_name)

            av_probe_json = json.dumps({
                "streams": [
                    {"codec_type": "video", "codec_name": "h264", "disposition": {"attached_pic": 0}},
                    {"codec_type": "audio", "codec_name": "aac", "disposition": {"attached_pic": 0}},
                ],
                "format": {"duration": "122.0"},
            })

            with patch("frametrace.downloads._xhs_page_data", return_value=xhs_meta), \
                 patch("frametrace.downloads.find_ffmpeg", return_value=fake_ffmpeg), \
                 patch("frametrace.downloads.subprocess.Popen", side_effect=fake_popen), \
                 patch("frametrace.downloads.subprocess.run", return_value=type("R", (), {"stdout": av_probe_json})()), \
                 patch("frametrace.downloads.WindowsProcessOwner", side_effect=lambda proc: type("O", (), {"stop": lambda s: None, "close": lambda s: None})()):
                task = manager.start(xhs_url)
                worker = manager._workers.get(task["id"])
                if worker:
                    worker.join(timeout=5)

            self.assertEqual(len(seen_args), 1)
            self.assertEqual(seen_args[0][seen_args[0].index("--output") + 1], "media.mp4")
            done = manager.get(task["id"])
            self.assertIsNotNone(done)
            self.assertEqual(done["status"], "completed")
            self.assertTrue((dl_dir / done["files"][0]).is_file())

    def test_xiaohongshu_discovery_item_share_text_normalizes_to_explore_preserving_token(self):
        from frametrace.sources import extract_share_url

        share = (
            " 5 【简直本色出演这一段不要太真实 - 金秋时节 | 小红书 - 你的生活兴趣社区】 "
            "😆 Ru6zzEKtlDciyCY 😆 "
            "https://www.xiaohongshu.com/discovery/item/6afd0246000000002203945d"
            "?source=webshare&xhsshare=pc_web&xsec_token=ABYU0IWVSln5aKh9bZSJVmGRZlaOI_bpofWx1k1bAsxk0=&xsec_source=pc_share"
        )
        extracted = extract_share_url(share)
        self.assertIsNotNone(extracted)
        parsed = parse_metadata_url(extracted)
        self.assertEqual(parsed["source"], "xiaohongshu")
        self.assertEqual(
            parsed["url"],
            "https://www.xiaohongshu.com/explore/6afd0246000000002203945d"
            "?xsec_token=ABYU0IWVSln5aKh9bZSJVmGRZlaOI_bpofWx1k1bAsxk0=&xsec_source=pc_share",
        )
        with self.assertRaises(SourceError):
            parse_metadata_url("https://www.xiaohongshu.com/discovery/item/6afd0246000000002203945d#frag")


if __name__ == "__main__":
    unittest.main()
