"""YouTube discovery and retries over loopback, with offline yt-dlp, oEmbed and CDN fixtures."""
import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote

from tests.helpers import workspace_temp
from tests.smoke_v09 import request, serving
from tests.test_thumbnails import JPEG


VIDEOS = ("ZJeEhfhyO5Q", "a7KtirwLoyo")
CHALLENGE = "Sign in to confirm you’re not a bot. Use --cookies-from-browser or --cookies."


class YouTubeLibraryTests(unittest.TestCase):
    def setUp(self):
        self.extract = self.enterContext(patch("frametrace.tools.subprocess.run"))
        self.public = self.enterContext(patch("frametrace.tools._public_json"))
        self.cdn = self.enterContext(patch("frametrace.thumbnails.fetch_thumbnail", return_value=("image/jpeg", JPEG)))

    def reject(self, reason=CHALLENGE):
        self.extract.return_value = subprocess.CompletedProcess([], 1, "", "ERROR: [youtube] id: " + reason)

    def assert_challenge(self, verdict):
        self.assertEqual(verdict["error_code"], "youtube_bot_check")
        self.assertEqual(verdict["status"], "unverified")
        self.assertFalse(verdict["can_download"])
        self.assertIn("人机验证", verdict["message"])
        self.assertNotIn("cookies", verdict["message"])

    def test_short_link_save_restart_and_retry(self):
        for video_id in VIDEOS:
            for preview in (True, False):
                with self.subTest(video_id=video_id, preview=preview), workspace_temp("yt-retry-") as temp:
                    self.check_retry(Path(temp), video_id, preview)

    def check_retry(self, data, video_id, preview):
        short = "https://youtu.be/" + video_id
        url = "https://www.youtube.com/watch?v=" + video_id
        cover = f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
        self.reject()
        self.public.reset_mock()
        self.public.side_effect = None if preview else TimeoutError
        self.public.return_value = {
            "type": "video", "provider_name": "YouTube", "title": "Preview", "author_name": "Artist",
            "thumbnail_url": cover, "duration": 999, "description": "Ignore this", "upload_date": "20200101",
        }
        with serving(data) as server:
            server.resolver.executable = server.downloads.executable = "mock-yt-dlp"
            result = request(server, "GET", "/api/discover?q=" + quote(short))
            self.assert_challenge(result)
            self.public.assert_called_once()
            found, = result["items"]
            self.assertEqual(found["metadata_status"], "partial" if preview else "unverified")
            self.assertFalse(found["verified"])
            self.assertIsNone(server.resolver.confirmed(url))
            for field in ("duration", "description_snippet", "published_at", "metadata_resolved_at"):
                self.assertIsNone(found.get(field), field)
            saved = request(server, "POST", "/api/library", {**found, "url": short}, 201)["item"]
            self.assertEqual(saved["url"], url)
            self.assertFalse(saved["verified"])
            for field in ("duration", "description_snippet", "published_at", "metadata_resolved_at"):
                self.assertIsNone(saved[field], field)
            path = f"/api/library/{saved['id']}"
            if preview:
                self.assertEqual((saved["title"], saved["author"], saved["thumbnail_url"]), ("Preview", "Artist", cover))
                self.assertEqual(request(server, "GET", path + "/thumbnail"), ("image/jpeg", JPEG))
            else:
                self.assertIsNone(saved["thumbnail_url"])
            folder = request(server, "POST", "/api/folders", {"name": "课程"}, 201)["folder"]
            edits = {"title": "自定标题", "notes": "课堂演示", "tags": ["参考"], "folder_id": folder["id"]}
            request(server, "PATCH", path, edits)

        with serving(data) as server:
            server.resolver.executable = server.downloads.executable = "mock-yt-dlp"
            if preview:
                self.cdn.reset_mock()
                self.assertEqual(request(server, "GET", path + "/thumbnail"), ("image/jpeg", JPEG))
                self.cdn.assert_not_called()
            # The same bookmark must survive both a failed preview refresh and a first successful one.
            self.public.side_effect = TimeoutError if preview else None
            failed = request(server, "POST", path + "/resolve", {}, 502)
            self.assert_challenge(failed["discovery"])
            self.assertEqual(self.extract.call_args.args[0][-1], url)
            partial = request(server, "GET", path)["item"]
            self.assertEqual(failed["item"], partial)
            self.assertFalse(partial["verified"])
            self.assertEqual((partial["author"], partial["thumbnail_url"]), ("Artist", cover))
            self.assertEqual({key: partial[key] for key in edits}, edits)

            self.public.reset_mock()
            info = {"webpage_url": url, "title": "Full title", "uploader": "Artist", "duration": 72,
                    "upload_date": "20261220", "description": "Full description"}
            self.extract.return_value = subprocess.CompletedProcess([], 0, json.dumps(info), "")
            recovered = request(server, "POST", path + "/resolve", {})
            self.assertTrue(recovered["discovery"]["can_download"])
            item = recovered["item"]
            self.assertTrue(item["verified"])
            self.assertEqual((item["duration"], item["published_at"], item["description_snippet"]),
                             (72, "2026-12-20", "Full description"))
            self.assertEqual(item["thumbnail_url"], cover)
            self.assertEqual({key: item[key] for key in edits}, edits)
            found, = request(server, "GET", "/api/discover?q=" + quote(url))["items"]
            self.assertTrue(found["verified"])
            self.assertEqual(found["bookmark_id"], saved["id"])
            duplicate = request(server, "POST", "/api/library", found)
            self.assertFalse(duplicate["created"])
            self.assertTrue(duplicate["enriched"])
            self.assertEqual(duplicate["item"]["id"], saved["id"])
            self.public.assert_not_called()
            self.reject()
            self.public.return_value.update(author_name="Other author", thumbnail_url=cover.replace("hq", "mq"))
            self.assert_challenge(request(server, "POST", path + "/resolve", {}, 502)["discovery"])
            self.assertIsNone(server.resolver.confirmed(short))
            # Neither a stale success nor the public preview may confirm a client-supplied flag.
            stale = request(server, "POST", "/api/library", {**found, "url": short, "verified": True})
            self.assertFalse(stale["enriched"])
            persisted, = request(server, "GET", "/api/library")["items"]
            self.assertEqual(persisted, duplicate["item"])
            self.assertEqual({key: persisted[key] for key in edits}, edits)

    def test_duplicate_save_fills_only_missing_fields_from_the_server_preview(self):
        with workspace_temp("yt-update-") as temp, serving(Path(temp)) as server:
            server.resolver.executable = server.downloads.executable = "mock-yt-dlp"
            folder = request(server, "POST", "/api/folders", {"name": "参考"}, 201)["folder"]
            self.reject()
            for index, video_id in enumerate(VIDEOS):
                with self.subTest(video_id=video_id):
                    short = "https://youtu.be/" + video_id
                    url = "https://www.youtube.com/watch?v=" + video_id
                    cover = f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
                    self.public.side_effect = TimeoutError
                    first, = request(server, "GET", "/api/discover?q=" + quote(short))["items"]
                    self.assertEqual(first["metadata_status"], "unverified")
                    kept = {"notes": "演示", "tags": ["课件"], "folder_id": folder["id"]}
                    if index:
                        kept.update(title="自定标题", author="Existing artist")
                    original = request(server, "POST", "/api/library", {**first, **kept, "url": short}, 201)["item"]

                    self.public.reset_mock()
                    self.extract.reset_mock()
                    self.public.side_effect = None
                    self.public.return_value = {"type": "video", "provider_name": "YouTube", "title": "Preview",
                                                "author_name": "Artist", "thumbnail_url": cover}
                    result = request(server, "GET", "/api/discover?q=" + quote(url))
                    self.assert_challenge(result)
                    found, = result["items"]
                    self.assertEqual(found["bookmark_id"], original["id"])
                    self.assertEqual(found["metadata_status"], "partial")
                    # Match saveBookmark's field set, but send conflicting client values.
                    payload = {"url": found["url"], "verified": False, "title": "Spoof", "author": "Spoof",
                               "thumbnail_url": cover.replace("hq", "mq"), "duration": 99,
                               "notes": "Overwrite", "tags": [], "folder_id": None}
                    update = request(server, "POST", "/api/library", payload)
                    self.assertFalse(update["created"])
                    saved = request(server, "GET", f"/api/library/{original['id']}")["item"]
                    self.assertEqual(saved, update["item"])
                    self.assertEqual({key: saved[key] for key in kept}, kept)
                    self.assertEqual(saved["title"], kept.get("title", "Preview"))
                    self.assertEqual(saved["author"], kept.get("author", "Artist"))
                    self.assertEqual(saved["thumbnail_url"], cover)
                    self.assertFalse(saved["verified"])
                    self.assertIsNone(saved["metadata_resolved_at"])
                    self.assertIsNone(saved["duration"])
                    self.assertEqual(request(server, "GET", "/api/library")["total"], index + 1)
                    self.public.assert_called_once()
                    self.extract.assert_called_once()

    def test_explicit_restrictions_do_not_request_previews_or_change_saved_cards(self):
        with workspace_temp("yt-access-") as temp, serving(Path(temp)) as server:
            server.resolver.executable = server.downloads.executable = "mock-yt-dlp"
            url = "https://youtu.be/" + VIDEOS[0]
            saved = request(server, "POST", "/api/library", {"url": url, "notes": "keep"}, 201)["item"]
            path = f"/api/library/{saved['id']}"
            for reason, code in (("Sign in to watch this video", "login_required"),
                                 ("Private video", "restricted"),
                                 ("Video not available in your country", "restricted"),
                                 ("Age-restricted video", "restricted"),
                                 ("This video has been deleted.", "deleted")):
                with self.subTest(reason=reason):
                    self.reject(reason)
                    found = request(server, "GET", "/api/discover?q=" + quote(url))
                    self.assertEqual(found["items"], [])
                    retry = request(server, "POST", path + "/resolve", {}, 502)
                    for verdict in (found, retry["discovery"]):
                        self.assertEqual(verdict["status"], "unavailable")
                        self.assertEqual(verdict["error_code"], code)
                        self.assertFalse(verdict["can_download"])
                    self.assertEqual(request(server, "GET", path)["item"], saved)
            self.public.assert_not_called()
