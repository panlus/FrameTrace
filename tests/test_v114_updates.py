"""Offline public release metadata, user choices and package attribution."""
import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import unittest
from unittest.mock import patch

from frametrace import updates
from scripts import build_release
from tests.helpers import ROOT, workspace_temp
from tests.smoke_v09 import request, serving

BASE = "https://github.com/panlus/FrameTrace/releases"
AUTO = {"action": "auto"}
CHECK = {"action": "check"}


def release(tag="v1.1.6", **extra):
    return {"tag_name": tag, "draft": False, "prerelease": False, "body": "<img onerror=alert(1)>", **extra}


class UpdateTests(unittest.TestCase):
    def setUp(self):
        tmp = workspace_temp("v114-")
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.store = updates.UpdateStore(self.data, ROOT)
        self.latest = self.enterContext(patch.object(updates, "latest_release", return_value=release()))

    def test_public_api_and_invalid_commands(self):
        with serving(self.data) as server:
            path = "/api/updates"
            self.assertEqual(request(server, "GET", path)["status"], "idle")
            result = request(server, "POST", path, AUTO)
            self.assertTrue(result["notify"])
            self.assertEqual((result["current"], result["version"]), ("1.1.5", "1.1.6"))
            self.assertEqual(result["notes"], release()["body"])
            for body in ({"action": "enable", "enabled": 1}, {"action": "skip", "version": "1.1.7"},
                         {"action": "auto", "url": "https://example.org"}, {"action": "write"}):
                request(server, "POST", path, body, expected=400)
            self.latest.assert_called_once()

    def test_strict_versions(self):
        self.assertGreater(updates.version_tuple("1.10.0"), updates.version_tuple("v1.9.99"))
        for tag in ("v1.1.10", "2.0.0", "1.10.0"):
            self.latest.return_value = release(tag)
            self.assertEqual(self.store.perform(CHECK)["status"], "available")
        for tag in ("1.1.5", "v1.1.5", "v1.1.4", "v1.0.99"):
            self.latest.return_value = release(tag)
            self.assertEqual(self.store.perform(CHECK)["status"], "current")
        for invalid in [release(draft=True), release(prerelease=True), {}, *(
                release(tag) for tag in ("v1.2", "1.1.6-rc1", "1.1.6+build", "01.1.6", "1.2.0/..", None))]:
            self.latest.return_value = invalid
            self.assertEqual(self.store.perform(CHECK)["status"], "unavailable")

    def test_platform_assets_and_untrusted_urls(self):
        for platform, filename in (("win32", "FrameTrace-Setup-1.1.6.exe"), ("darwin", "FrameTrace-macOS-1.1.6.zip")):
            url = f"{BASE}/download/v1.1.6/{filename}"
            with patch.object(updates.sys, "platform", platform):
                for remote in (url, url + "?redirect", url.replace("github.com", "github.com.invalid"), "javascript:alert(1)"):
                    self.latest.return_value = release(assets=[{"name": filename, "browser_download_url": remote}],
                                                       html_url="https://example.org")
                    result = self.store.perform(CHECK)
                    self.assertEqual(result["url"], url if remote == url else BASE + "/tag/v1.1.6")
                    self.assertEqual(bool(result["platform"]), remote == url)

    def test_weekly_across_restarts_and_concurrent_tabs(self):
        with patch.object(updates.time, "time", return_value=1800000000) as clock:
            with ThreadPoolExecutor(6) as pool:
                results = list(pool.map(self.store.perform, [AUTO] * 10))
            self.assertTrue(all(item["notify"] for item in results))
            new = updates.UpdateStore(self.data, ROOT)
            clock.return_value += 7 * updates.DAY - 1
            self.assertTrue(new.perform(AUTO)["notify"])
            self.latest.assert_called_once()
            clock.return_value += 1
            new.perform(AUTO)
            self.assertEqual(self.latest.call_count, 2)

    def test_failures_are_throttled_and_manual_can_retry(self):
        self.latest.side_effect = [None, OSError("offline"), release()]
        for expected in ("unavailable", "error"):
            self.assertEqual(self.store.perform(CHECK)["status"], expected)
            restarted = updates.UpdateStore(self.data, ROOT)
            result = restarted.perform(AUTO)
            self.assertEqual(result["status"], expected)
            self.assertFalse(result["notify"])
        self.assertTrue(restarted.perform(CHECK)["notify"])
        self.assertEqual(self.latest.call_count, 3)

    def test_snooze_skip_manual_and_newer(self):
        with patch.object(updates.time, "time", return_value=1800000000) as clock:
            self.store.perform(AUTO)
            self.assertFalse(self.store.perform({"action": "later", "version": "1.1.6"})["notify"])
            clock.return_value += updates.DAY
            self.assertTrue(self.store.perform(AUTO)["notify"])
            self.store.perform({"action": "skip", "version": "1.1.6"})
            restarted = updates.UpdateStore(self.data, ROOT)
            self.assertFalse(restarted.perform(AUTO)["notify"])
            manual = restarted.perform(CHECK)
            self.assertFalse(manual["notify"])
            self.assertEqual(manual["version"], "1.1.6")
            self.latest.return_value = release("1.1.7")
            self.assertTrue(restarted.perform(CHECK)["notify"])

    def test_disable_automatic(self):
        self.store.perform({"action": "enable", "enabled": False})
        restarted = updates.UpdateStore(self.data, ROOT)
        self.assertFalse(restarted.perform(AUTO)["enabled"])
        self.latest.assert_not_called()
        self.assertEqual(restarted.perform(CHECK)["status"], "available")
        self.assertTrue(restarted.perform({"action": "enable", "enabled": True})["notify"])
        self.assertFalse((self.data / "settings.json").exists())


class TransportAndDistributionTests(unittest.TestCase):
    @patch("frametrace.updates.http.client.HTTPSConnection")
    def test_https_metadata_only_no_redirects(self, connect):
        connection = connect.return_value
        response = connection.getresponse.return_value
        response.status = 404
        self.assertIsNone(updates.latest_release())
        connect.assert_called_once_with("api.github.com", timeout=5)
        connection.request.assert_called_once_with("GET", "/repos/panlus/FrameTrace/releases/latest",
            headers={"Accept": "application/vnd.github+json", "User-Agent": "FrameTrace"})
        connection.close.assert_called_once()
        for response.status in (302, 403, 500):
            with self.assertRaises(ValueError):
                updates.latest_release()
        response.status = 200
        response.read.return_value = json.dumps(release()).encode()
        self.assertEqual(updates.latest_release(), release())
        response.read.return_value = b"x" * (updates.LIMIT + 1)
        with self.assertRaises(ValueError):
            updates.latest_release()

    def test_bundled_attribution(self):
        with workspace_temp("v114-pkg-") as tmp:
            stage = Path(tmp)
            build_release.stage_common_app_files(ROOT, stage)
            self.assertEqual((stage / "LICENSE").read_bytes(), (ROOT / "LICENSE").read_bytes())
            for relative in ("LICENSE", "README.md", "frontend/index.html", "frontend/dist/index.html",
                             "THIRD-PARTY-NOTICES.md", "server.py"):
                self.assertIn("Panlus Jing", (stage / relative).read_text(encoding="utf-8"))
            for name in ("README.md", "THIRD-PARTY-NOTICES.md"):
                for link in re.findall(r"\]\(([^)]+)\)", (stage / name).read_text(encoding="utf-8")):
                    if not link.startswith(("https://", "http://", "#")):
                        self.assertTrue((stage / link).is_file(), link)
            for name in ("ShapeGrid", "Stack"):
                path = Path("react-bits") / name / "LICENSE.md"
                self.assertEqual((stage / "licenses" / path).read_bytes(),
                                 (ROOT / "react-ui/src/vendor" / path).read_bytes())
            self.assertIn("MIT + Commons Clause", (stage / "THIRD-PARTY-NOTICES.md").read_text(encoding="utf-8"))
