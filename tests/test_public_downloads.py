"""Anonymous single-post download routing with isolated files and stub engines."""
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from frametrace.cobalt import Cobalt, CobaltFetchError
from frametrace.downloads import DownloadManager
from frametrace.tools import ToolError
from tests.helpers import workspace_temp
from tests.test_v01010 import DummyProcess, finished


PIN = "https://www.pinterest.com/pin/123"
NOTE = "https://www.xiaohongshu.com/explore/0123456789abcdef01234567"


class PublicDownloadTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(workspace_temp("public-download-")))
        self.dm = DownloadManager(root / "downloads", "yt-dlp-fixture")
        self.addCleanup(self.dm.close)
        (root / "ffprobe.exe").touch()
        self.enterContext(patch("frametrace.downloads.find_ffmpeg", return_value=root / "ffmpeg.exe"))
        self.spawn = self.enterContext(patch("frametrace.downloads.subprocess.Popen", side_effect=DummyProcess))
        self.client = self.dm.cobalt = Cobalt(Mock(), 0)
        self.client.api = Mock()

    def assert_anonymous_command(self, url, extractor):
        self.spawn.assert_called_once()
        args = self.spawn.call_args.args[0]
        self.assertEqual(args[args.index("--use-extractors") + 1], extractor)
        self.assertEqual(args[-2:], ["--", url])
        self.assertIn("--ignore-config", args)
        self.assertIn("--no-playlist", args)
        self.assertNotIn("--cookies-from-browser", args)

    def test_signed_note_preserves_query_only_calls_xiaohongshu(self):
        url = NOTE + "?xsec_token=fixture%2Bvalue=&xsec_source=pc_feed"
        result = finished(self.dm, self.dm.start(url))
        self.assert_anonymous_command(url, "XiaoHongShu")
        self.client.api.assert_not_called()
        self.assertNotIn("fixture", result["message"])
        self.assertFalse(result["attempts"][0]["fallback"])

    def test_unapproved_note_routes_and_cookie_mode_start_no_task(self):
        for url in (NOTE + "/extra", NOTE + "#section", NOTE.replace("www.", "other."),
                    NOTE.replace("explore", "user"), "https://xhslink.com/a/fixture"):
            with self.subTest(url=url), self.assertRaises(ToolError):
                self.dm.start(url)
        for url in (PIN, NOTE):
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.dm.start(url, "chrome")
        self.assertEqual(self.dm.list(), [])
        self.spawn.assert_not_called()

    def test_pinterest_fetch_or_compatibility_error_retries_once(self):
        for code in ("error.api.fetch.critical", "error.api.fetch.fail", "error.api.link.unsupported"):
            with self.subTest(code=code):
                self.client.api.return_value = {"status": "error", "error": {"code": code}}
                result = finished(self.dm, self.dm.start(PIN + "/?tracking=fixture"))
                self.client.api.assert_called_once()
                self.assert_anonymous_command(PIN, "Pinterest")
                first, second = result["attempts"]
                self.assertEqual((first["engine"], first["message"]), ("cobalt", code))
                self.assertTrue(second["fallback"])
                self.assertEqual((result["status"], result["files"]), ("failed", []))
                self.spawn.reset_mock()
                self.client.api.reset_mock()

    def test_access_limits_and_other_platforms_do_not_retry_fetch_failures(self):
        for url, reply in (
            (PIN, {"status": "error", "error": {"code": "error.api.fetch.rate"}}),
            (PIN, {"status": "error", "error": {"code": "error.api.fetch.empty"}}),
            (PIN, {"status": "picker"}),
            ("https://vimeo.com/123", {"status": "error", "error": {"code": "error.api.fetch.critical"}}),
            ("https://x.com/user/status/123", {"status": "error", "error": {"code": "error.api.fetch.fail"}}),
        ):
            with self.subTest(url=url, reply=reply):
                self.client.api.return_value = reply
                self.assertEqual(finished(self.dm, self.dm.start(url))["status"], "failed")
        self.spawn.assert_not_called()

    def test_partial_output_and_missing_fallback_engine_stop_after_cobalt(self):
        def partial(url, target, *args, **kwargs):
            (target / "media.part").touch()
            raise CobaltFetchError("error.api.fetch.fail")

        with patch.object(self.client, "download", side_effect=partial):
            self.assertEqual(finished(self.dm, self.dm.start(PIN))["status"], "failed")
        self.dm.executable = None
        self.client.api.return_value = {"status": "error", "error": {"code": "error.api.fetch.critical"}}
        self.assertEqual(finished(self.dm, self.dm.start(PIN))["message"], "error.api.fetch.critical")
        self.spawn.assert_not_called()

    def test_pinterest_without_cobalt_uses_only_pinterest_extractor(self):
        self.dm.cobalt = None
        finished(self.dm, self.dm.start(PIN))
        self.assert_anonymous_command(PIN, "Pinterest")
        with self.assertRaisesRegex(ToolError, "Cobalt"):
            self.dm.start("https://x.com/user/status/123")
