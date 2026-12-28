"""Offline contract tests for X/Twitter, Pinterest, Reddit, and Instagram metadata & thumbnails."""
import json
import subprocess
import unittest
from unittest.mock import patch

from frametrace.sources import safe_thumbnail
from frametrace.thumbnails import browser_thumbnail_url
from frametrace.tools import Resolver, ToolError

X_URL = "https://x.com/spacex/status/1845958325948895425"
X_THUMB = "https://pbs.twimg.com/ext_tw_video_thumb/1845957407304044544/pu/img/BsavjexoJTrFh_Ql.jpg?name=orig"
PIN_URL = "https://www.pinterest.com/pin/664281013778109217"
PIN_THUMB = "https://i.pinimg.com/originals/51/22/2f/51222f3f14989389747aacf6db955563.jpg"
REDDIT_URL = "https://www.reddit.com/r/commandline/comments/1gzg8wu/docfd_900rc1_tui_multiline_fuzzy_document_finder"
IG_URL = "https://www.instagram.com/reel/C-xK9X6y3bS"
IG_THUMB = "https://scontent.cdninstagram.com/v/t51.2885-15/cover.jpg"


def _completed(payload: dict) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess([], 0, json.dumps(payload), "")


class SocialMetadataTests(unittest.TestCase):
    def test_x_ytdlp_preserves_canonical_handle_case_and_falls_back_to_syndication(self):
        payload = {
            "webpage_url": "https://x.com/SpaceX/status/1845958325948895425",
            "title": "SpaceX - Landing burn",
            "uploader": "SpaceX",
            "duration": 34.7,
            "upload_date": "20241014",
            "thumbnail": X_THUMB,
        }
        resolver = Resolver("mock-yt-dlp")
        with patch("frametrace.tools.subprocess.run", return_value=_completed(payload)) as run:
            item = resolver.resolve(X_URL)
        self.assertEqual(item["url"], X_URL)
        self.assertTrue(item["verified"])
        self.assertEqual(item["author"], "SpaceX")
        self.assertEqual(item["thumbnail_url"], X_THUMB)
        args = run.call_args.args[0]
        self.assertEqual(args[args.index("--use-extractors") + 1], "twitter")

        # Syndication fallback when yt-dlp is missing or fails
        syndication = {
            "id_str": "1845958325948895425",
            "text": "The final phase of Super Heavy landing burn",
            "created_at": "2024-10-14T22:42:15.000Z",
            "user": {"name": "SpaceX", "screen_name": "SpaceX"},
            "mediaDetails": [{
                "media_url_https": "https://pbs.twimg.com/ext_tw_video_thumb/1845957407304044544/pu/img/BsavjexoJTrFh_Ql.jpg",
                "video_info": {"duration_millis": 34734},
            }],
        }
        with patch("frametrace.tools._public_json", return_value=syndication):
            fallback = Resolver(None).resolve(X_URL)
        self.assertEqual(fallback["url"], X_URL)
        self.assertTrue(fallback["verified"])
        self.assertEqual(fallback["author"], "SpaceX")
        self.assertEqual(fallback["published_at"], "2024-10-14")
        self.assertEqual(fallback["duration"], 34.734)
        self.assertEqual(fallback["thumbnail_url"], syndication["mediaDetails"][0]["media_url_https"])

    def test_pinterest_enriches_missing_author_and_falls_back_to_oembed(self):
        payload = {
            "webpage_url": PIN_URL + "/",
            "title": "Origami",
            "uploader": None,
            "duration": 57.7,
            "upload_date": "20200625",
            "thumbnail": PIN_THUMB,
        }
        oembed = {
            "provider_name": "Pinterest",
            "type": "video",
            "title": "Origami",
            "author_name": "Thandie Sibanda",
            "thumbnail_url": "https://i.pinimg.com/236x/51/22/2f/51222f3f14989389747aacf6db955563.jpg",
        }
        with patch("frametrace.tools.subprocess.run", return_value=_completed(payload)), \
                patch("frametrace.tools._public_json", return_value=oembed):
            item = Resolver("mock-yt-dlp").resolve(PIN_URL)
        self.assertEqual(item["url"], PIN_URL)
        self.assertEqual(item["author"], "Thandie Sibanda")
        self.assertEqual(item["thumbnail_url"], PIN_THUMB)
        self.assertEqual(item["duration"], 57.7)

        # Fallback when yt-dlp is absent
        with patch("frametrace.tools._public_json", return_value=oembed):
            fallback = Resolver(None).resolve(PIN_URL)
        self.assertTrue(fallback["verified"])
        self.assertEqual(fallback["author"], "Thandie Sibanda")
        self.assertEqual(fallback["thumbnail_url"], oembed["thumbnail_url"])

    def test_reddit_falls_back_to_video_oembed_when_ytdlp_has_no_metadata(self):
        no_metadata = subprocess.CompletedProcess([], 1, "", "ERROR: [Reddit] 1gzg8wu: Missing metadata.")
        oembed = {
            "provider_name": "reddit",
            "type": "video",
            "title": "Docfd 9.0.0-rc1: TUI multiline fuzzy document finder",
            "author_name": "darrenldl",
        }
        with patch("frametrace.tools.subprocess.run", return_value=no_metadata), \
                patch("frametrace.tools._public_json", return_value=oembed):
            item = Resolver("mock-yt-dlp").resolve(REDDIT_URL)
        self.assertEqual(item["url"], REDDIT_URL)
        self.assertTrue(item["verified"])
        self.assertEqual(item["title"], oembed["title"])
        self.assertEqual(item["author"], "darrenldl")

    def test_instagram_uses_instagram_extractor_and_verifies_shortcode(self):
        payload = {
            "webpage_url": "https://www.instagram.com/p/C-xK9X6y3bS/",
            "title": "Motion Reel",
            "uploader": "studio_demo",
            "duration": 18.0,
            "thumbnail": IG_THUMB,
        }
        with patch("frametrace.tools.subprocess.run", return_value=_completed(payload)) as run:
            item = Resolver("mock-yt-dlp").resolve(IG_URL)
        self.assertEqual(item["url"], IG_URL)
        self.assertTrue(item["verified"])
        self.assertEqual(item["author"], "studio_demo")
        self.assertEqual(item["thumbnail_url"], IG_THUMB)
        args = run.call_args.args[0]
        self.assertEqual(args[args.index("--use-extractors") + 1], "Instagram")

        # Mismatched shortcode rejected
        bad = {**payload, "webpage_url": "https://www.instagram.com/reel/DIFFERENT1/"}
        with patch("frametrace.tools.subprocess.run", return_value=_completed(bad)):
            with self.assertRaises(ToolError):
                Resolver("mock-yt-dlp").resolve(IG_URL)

    def test_overseas_thumbnail_cdns_and_browser_redirect_bounds(self):
        self.assertEqual(safe_thumbnail(X_THUMB), X_THUMB)
        self.assertEqual(safe_thumbnail(PIN_THUMB), PIN_THUMB)
        self.assertEqual(safe_thumbnail(IG_THUMB), IG_THUMB)
        self.assertEqual(safe_thumbnail("https://i.redd.it/abc123.jpg"), "https://i.redd.it/abc123.jpg")
        self.assertEqual(browser_thumbnail_url(X_THUMB), X_THUMB)
        self.assertEqual(browser_thumbnail_url(PIN_THUMB), PIN_THUMB)
        self.assertEqual(browser_thumbnail_url("https://i.redd.it/abc123.jpg"), "https://i.redd.it/abc123.jpg")
        for bad in (
            PIN_THUMB + "?next=https://evil.invalid",
            "https://pbs.twimg.com/ext_tw_video_thumb/123/img.jpg?next=https://evil.invalid",
            "https://pbs.twimg.com/other_path/img.jpg",
            "https://i.pinimg.com/../secret.jpg",
            "https://preview.redd.it/img.jpg?redirect=https://evil.invalid",
        ):
            with self.subTest(bad=bad):
                self.assertIsNone(browser_thumbnail_url(bad))


if __name__ == "__main__":
    unittest.main()
