"""Offline public release metadata, user choices and package attribution."""
import http.client
import json
import os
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


def release(tag="v1.2.2", **extra):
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
            self.assertEqual((result["current"], result["version"]), ("1.2.1", "1.2.2"))
            self.assertEqual(result["notes"], release()["body"])
            for body in ({"action": "enable", "enabled": 1}, {"action": "skip", "version": "1.2.3"},
                         {"action": "auto", "url": "https://example.org"}, {"action": "write"}):
                request(server, "POST", path, body, expected=400)
            self.latest.assert_called_once()

    def test_desktop_opens_only_the_current_derived_link_once(self):
        with serving(self.data) as srv, patch.object(updates.sys, "platform", "win32"), \
                patch.object(os, "startfile", create=True) as launch:
            marker = "0123456789"
            origin = f"http://127.0.0.1:{srv.server_port}"
            version = {"version": "1.2.2"}

            def send(body=version, token=marker, site=origin):
                conn = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=3)
                try:
                    conn.request("POST", "/api/system/open-update", json.dumps(body), {
                        "Content-Type": "application/json", "Origin": site, "X-FrameTrace-Desktop": token})
                    response = conn.getresponse()
                    response.read()
                    return response.status
                finally:
                    conn.close()

            self.assertEqual(send(), 403)
            srv.window_id = marker
            self.assertEqual(send(), 400)
            srv.updates.perform(CHECK)
            self.assertEqual(send(token="other"), 403)
            self.assertEqual(send(site="https://example.org"), 403)
            self.assertEqual(send({**version, "url": "https://example.org"}), 400)
            self.assertEqual(send({"version": "1.2.3"}), 400)
            launch.assert_not_called()
            self.assertEqual(send(), 200)
            launch.assert_called_once_with(f"{BASE}/tag/v1.2.2")
            asset = f"{BASE}/download/v1.2.2/FrameTrace-Setup-1.2.2.exe"
            self.latest.return_value = release(assets=[{"browser_download_url": asset}])
            srv.updates.perform(CHECK)
            launch.reset_mock()
            self.assertEqual(send(), 200)
            launch.assert_called_once_with(asset)
            launch.reset_mock()
            launch.side_effect = OSError("test failure")
            self.assertEqual(send(), 500)
            launch.assert_called_once_with(asset)

    def test_previous_version_offers_current_windows_installer(self):
        asset = f"{BASE}/download/v1.2.1/FrameTrace-Setup-1.2.1.exe"
        self.latest.return_value = release("v1.2.1", assets=[{"browser_download_url": asset}])
        with patch.object(updates.sys, "platform", "win32"):
            with patch.object(updates, "__version__", "1.2.0"):
                result = self.store.perform(CHECK)
                self.assertTrue(result["notify"])
                self.assertEqual(result["url"], asset)
            # The same cache must not invite the upgraded application to install itself.
            current = updates.UpdateStore(self.data, ROOT).perform(AUTO)
            self.assertEqual(current["status"], "current")
            self.assertFalse(current["notify"])

    def test_strict_versions(self):
        self.assertGreater(updates.version_tuple("1.10.0"), updates.version_tuple("v1.9.99"))
        for tag in ("v1.2.10", "2.0.0", "1.10.0"):
            self.latest.return_value = release(tag)
            self.assertEqual(self.store.perform(CHECK)["status"], "available")
        for tag in ("1.2.1", "v1.2.1", "1.2.0", "v1.2.0", "v1.1.7", "v1.1.10", "v1.1.4", "v1.0.99"):
            self.latest.return_value = release(tag)
            self.assertEqual(self.store.perform(CHECK)["status"], "current")
        for invalid in [release(draft=True), release(prerelease=True), {}, *(
                release(tag) for tag in ("v1.2", "1.2.2-rc1", "1.2.2+build", "01.2.1", "1.2.0/..", None))]:
            self.latest.return_value = invalid
            self.assertEqual(self.store.perform(CHECK)["status"], "unavailable")

    def test_platform_assets_and_untrusted_urls(self):
        for platform, filename in (("win32", "FrameTrace-Setup-1.2.2.exe"), ("darwin", "FrameTrace.dmg")):
            url = f"{BASE}/download/v1.2.2/{filename}"
            with patch.object(updates.sys, "platform", platform):
                for remote in (url, url + "?redirect", url.replace("github.com", "github.com.invalid"), "javascript:alert(1)"):
                    self.latest.return_value = release(assets=[{"name": filename, "browser_download_url": remote}],
                                                       html_url="https://example.org")
                    result = self.store.perform(CHECK)
                    self.assertEqual(result["url"], url if remote == url else BASE + "/tag/v1.2.2")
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

    def test_failed_rechecks_keep_available_release_and_notification_across_restarts(self):
        with patch.object(updates.time, "time", return_value=1800000000) as clock, \
                patch.object(updates.sys, "platform", "win32"):
            asset = f"{BASE}/download/v1.2.2/FrameTrace-Setup-1.2.2.exe"
            self.latest.return_value = release(assets=[{"browser_download_url": asset}])
            cached = self.store.perform(AUTO)
            self.assertTrue(cached["notify"])
            self.assertEqual(cached["url"], asset)
            for action, failure in ((CHECK, TimeoutError()), (AUTO, OSError("offline"))):
                clock.return_value += 7 * updates.DAY
                self.latest.side_effect = failure
                self.assertEqual(self.store.perform(action), dict(cached, status="error"))
                self.store = updates.UpdateStore(self.data, ROOT)
                self.assertEqual(self.store.perform(AUTO), cached)
            self.assertEqual(self.latest.call_count, 3)
            self.store.perform({"action": "skip", "version": cached["version"]})
            self.assertFalse(self.store.perform(CHECK)["notify"])
            self.latest.side_effect = None
            self.latest.return_value = release("v1.2.3")
            self.assertTrue(self.store.perform(CHECK)["notify"])

    def test_snooze_skip_manual_and_newer(self):
        with patch.object(updates.time, "time", return_value=1800000000) as clock:
            self.store.perform(AUTO)
            self.assertFalse(self.store.perform({"action": "later", "version": "1.2.2"})["notify"])
            clock.return_value += updates.DAY
            self.assertTrue(self.store.perform(AUTO)["notify"])
            self.store.perform({"action": "skip", "version": "1.2.2"})
            restarted = updates.UpdateStore(self.data, ROOT)
            self.assertFalse(restarted.perform(AUTO)["notify"])
            manual = restarted.perform(CHECK)
            self.assertFalse(manual["notify"])
            self.assertEqual(manual["version"], "1.2.2")
            self.latest.return_value = release("1.2.3")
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
    @patch("urllib.request.getproxies", return_value={})
    @patch("frametrace.updates.http.client.HTTPSConnection")
    def test_https_metadata_only_no_redirects(self, connect, _proxies):
        connection = connect.return_value
        response = connection.getresponse.return_value
        response.__enter__.return_value = response
        response.status = 404
        self.assertIsNone(updates.latest_release())
        self.assertEqual(connect.call_args.args[0], "api.github.com")
        self.assertEqual(connect.call_args.kwargs["timeout"], 10)
        method, path, body, headers = connection.request.call_args.args
        self.assertEqual((method, path, body), ("GET", "/repos/panlus/FrameTrace/releases/latest", None))
        self.assertEqual(headers["Accept"], "application/vnd.github+json")
        self.assertEqual(headers["User-Agent"], "FrameTrace")
        response.__exit__.assert_called_once()
        response.info.return_value = {"location": "https://example.org/"}
        for response.status in (301, 302, 307, 308, 403, 500):
            response.code = response.status
            connect.reset_mock()
            with self.assertRaises(ValueError):
                updates.latest_release()
            connect.assert_called_once()
            response.read.assert_not_called()
        response.status = 200
        response.read.return_value = json.dumps(release()).encode()
        self.assertEqual(updates.latest_release(), release())
        response.read.assert_called_once_with(updates.LIMIT + 1)
        response.read.return_value = b"x" * (updates.LIMIT + 1)
        with self.assertRaises(ValueError):
            updates.latest_release()

    @patch("frametrace.updates.http.client.HTTPSConnection")
    def test_proxy_tunnel_from_environment_or_system_and_no_proxy(self, connect):
        connection = connect.return_value
        connection.getresponse.return_value.__enter__.return_value.status = 404
        proxy = "http://127.0.0.1:8181"
        with patch.dict(os.environ, {"HTTPS_PROXY": proxy}, clear=True):
            updates.latest_release()
            self.assertEqual(connect.call_args.args[0], "127.0.0.1:8181")
            connection.set_tunnel.assert_called_once_with("api.github.com", headers={})
            connect.reset_mock()
            os.environ["NO_PROXY"] = "api.github.com"
            updates.latest_release()
            self.assertEqual(connect.call_args.args[0], "api.github.com")
            connection.set_tunnel.assert_not_called()
        with patch("urllib.request.getproxies", return_value={"https": proxy}), \
                patch("urllib.request.proxy_bypass", return_value=False):
            updates.latest_release()
            self.assertEqual(connect.call_args.args[0], "127.0.0.1:8181")
            connection.set_tunnel.assert_called_once_with("api.github.com", headers={})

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
