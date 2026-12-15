"""Installer tests never access the internet or execute a downloaded binary."""
import hashlib
import io
from pathlib import Path
import subprocess
import unittest
from unittest.mock import Mock, patch
import urllib.request

from scripts import setup_ytdlp as setup
from tests.helpers import workspace_temp


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.temp = workspace_temp("ytdlp-setup-")
        self.root = Path(self.temp.name)
        (self.root / "tools").mkdir()
        self.target = self.root / "tools/yt-dlp.exe"
        self.target.write_bytes(b"MZprevious-working-tool")
        self.previous = self.target.read_bytes()
        self.payload = b"MZoffline-mocked-official-standalone"
        self.tag = "2026.10.22"
        self.calls = []

    def tearDown(self):
        self.temp.cleanup()

    def fake_download(self, url, destination, maximum):
        self.calls.append((url, maximum))
        if url == setup.LATEST_EXE:
            destination.write_bytes(self.payload)
        else:
            self.assertEqual(url, setup.RELEASE_ROOT + self.tag + "/SHA2-256SUMS")
            digest = hashlib.sha256(self.payload).hexdigest()
            destination.write_text(digest + "  yt-dlp.exe\n", encoding="utf-8")
        return self.tag

    def assert_retained_and_clean(self):
        self.assertEqual(self.target.read_bytes(), self.previous)
        self.assertEqual(list(self.target.parent.iterdir()), [self.target])

    def test_success_pins_checksum_release_and_atomically_replaces(self):
        with patch.object(setup, "download", side_effect=self.fake_download), patch.object(
            setup.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, self.tag + "\n", "")
        ) as run:
            result = setup.install(self.root)
        self.assertEqual(self.target.read_bytes(), self.payload)
        self.assertEqual(result["sha256"], hashlib.sha256(self.payload).hexdigest())
        self.assertEqual(result["version"], self.tag)
        self.assertEqual(len(self.calls), 2)
        args, kwargs = run.call_args
        self.assertEqual(args[0][1:], ["--ignore-config", "--no-cache-dir", "--version"])
        self.assertEqual(Path(args[0][0]).parent, self.target.parent)
        self.assertFalse(kwargs["shell"])
        self.assertEqual(kwargs["timeout"], 15)
        self.assertEqual(kwargs["cwd"], self.target.parent)
        for key in ("TEMP", "TMP", "TMPDIR"):
            self.assertEqual(Path(kwargs["env"][key]).parent, self.target.parent)
        self.assertEqual(list(self.target.parent.iterdir()), [self.target])

    def test_checksum_mismatch_retains_old_tool_without_execution(self):
        def bad_checksum(url, destination, maximum):
            tag = self.fake_download(url, destination, maximum)
            if url.endswith("SHA2-256SUMS"):
                destination.write_text("0" * 64 + "  yt-dlp.exe\n")
            return tag
        with patch.object(setup, "download", side_effect=bad_checksum), patch.object(setup.subprocess, "run") as run:
            with self.assertRaisesRegex(setup.SetupError, "checksum"):
                setup.install(self.root)
            run.assert_not_called()
        self.assert_retained_and_clean()

    def test_non_pe_retains_old_tool_without_execution(self):
        self.payload = b"<html>not an executable</html>"
        with patch.object(setup, "download", side_effect=self.fake_download), patch.object(setup.subprocess, "run") as run:
            with self.assertRaisesRegex(setup.SetupError, "PE executable"):
                setup.install(self.root)
            run.assert_not_called()
        self.assert_retained_and_clean()

    def test_version_failure_or_timeout_retains_old_tool(self):
        for outcome in (subprocess.CompletedProcess([], 1, "", "failed"), subprocess.TimeoutExpired("mock", 15)):
            with self.subTest(outcome=type(outcome).__name__), patch.object(setup, "download", side_effect=self.fake_download):
                kwargs = {"side_effect": outcome} if isinstance(outcome, Exception) else {"return_value": outcome}
                with patch.object(setup.subprocess, "run", **kwargs):
                    with self.assertRaises((setup.SetupError, subprocess.TimeoutExpired)):
                        setup.install(self.root)
                self.assert_retained_and_clean()

    def test_failed_transfer_or_unpinned_release_retains_old_tool(self):
        for outcome in (OSError("offline fixture"), None):
            kwargs = {"side_effect": outcome} if isinstance(outcome, Exception) else {"return_value": outcome}
            with self.subTest(outcome=outcome), patch.object(setup, "download", **kwargs), patch.object(setup.subprocess, "run") as run:
                with self.assertRaises((setup.SetupError, OSError)):
                    setup.install(self.root)
                run.assert_not_called()
                self.assert_retained_and_clean()

    def test_atomic_replace_failure_retains_previous_tool(self):
        with patch.object(setup, "download", side_effect=self.fake_download), patch.object(
            setup.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, self.tag, "")
        ), patch.object(setup.os, "replace", side_effect=PermissionError("fixture locked")):
            with self.assertRaises(PermissionError):
                setup.install(self.root)
        self.assert_retained_and_clean()

    def test_linked_output_directory_rejected_before_network(self):
        real_plain = setup._plain_path
        with patch.object(setup, "_plain_path", side_effect=lambda p: p.name != "tools" and real_plain(p)), patch.object(setup, "download") as fetch:
            with self.assertRaisesRegex(setup.SetupError, "link or junction"):
                setup.install(self.root)
            fetch.assert_not_called()
        self.assert_retained_and_clean()


class OfficialDownloadTests(unittest.TestCase):
    def test_rejects_non_official_https_urls(self):
        for url in (
            "http://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe",
            "file:///C:/tool.exe", "https://127.0.0.1/tool.exe", "https://localhost/tool.exe",
            "https://github.com.evil.test/tool.exe", "https://evil.githubusercontent.com/tool.exe",
            "https://github.com/other/repo/releases/download/1/yt-dlp.exe",
            "https://user@github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe",
            "https://github.com:444/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe",
        ):
            with self.subTest(url=url), self.assertRaises(setup.SetupError):
                setup.validate_url(url)

    def test_each_redirect_is_validated_and_release_pinned(self):
        handler = setup.OfficialRedirects(setup.LATEST_EXE)
        req = urllib.request.Request(setup.LATEST_EXE)
        pinned = setup.RELEASE_ROOT + "2026.10.22/yt-dlp.exe"
        self.assertIsNotNone(handler.redirect_request(req, None, 302, "Found", {}, pinned))
        self.assertEqual(handler.release_tag, "2026.10.22")
        self.assertIsNotNone(handler.redirect_request(req, None, 302, "Found", {}, "https://release-assets.githubusercontent.com/asset?sig=fixture"))
        for url in ("https://attacker.test/tool.exe", setup.RELEASE_ROOT + "2026.10.23/yt-dlp.exe"):
            with self.assertRaises(setup.SetupError):
                handler.redirect_request(req, None, 302, "Found", {}, url)

    def response(self, payload, advertised=None, status=200):
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=None)
        response.geturl.return_value = "https://release-assets.githubusercontent.com/fixture"
        response.status = status
        response.headers = {} if advertised is None else {"Content-Length": str(advertised)}
        stream = io.BytesIO(payload)
        response.read.side_effect = stream.read
        return response

    def test_bounded_transfer_rejects_large_truncated_and_http_failure(self):
        with workspace_temp("ytdlp-transfer-") as temporary:
            for response in (self.response(b"x" * 11), self.response(b"x", advertised=2), self.response(b"x", status=403)):
                with self.subTest(response=response.status):
                    opener = Mock()
                    opener.open.return_value = response
                    with patch.object(setup.urllib.request, "build_opener", return_value=opener):
                        with self.assertRaises(setup.SetupError):
                            setup.download(setup.LATEST_EXE, Path(temporary) / "stage.exe", 10)
                        self.assertEqual(opener.open.call_args.kwargs["timeout"], 30)

    def test_successful_mock_transfer_has_no_proxy_cookie_or_path_side_effects(self):
        response = self.response(b"MZfixture", advertised=9)
        opener = Mock()
        opener.open.return_value = response
        with workspace_temp("ytdlp-transfer-") as temporary, patch.object(setup.urllib.request, "build_opener", return_value=opener) as build:
            destination = Path(temporary) / "stage.exe"
            tag = setup.download(setup.RELEASE_ROOT + "2026.10.22/yt-dlp.exe", destination, 100)
            self.assertEqual(tag, "2026.10.22")
            self.assertEqual(destination.read_bytes(), b"MZfixture")
            handlers = build.call_args.args
            self.assertEqual(handlers[0].proxies, {})
            self.assertIsInstance(handlers[1], setup.OfficialRedirects)
            self.assertEqual(len(list(Path(temporary).iterdir())), 1)


if __name__ == "__main__":
    unittest.main()
