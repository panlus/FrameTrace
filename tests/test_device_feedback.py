"""Offline Windows activation, local-only setup and report export regressions."""
import http.client
import json
import os
from pathlib import Path
import subprocess
import threading
import unittest
from unittest.mock import Mock, patch

import server
from frametrace import export_report as pdf, launcher
from frametrace.douyin_api import DouyinAPI
from frametrace.downloads import DownloadManager
from frametrace.tools import Resolver, ToolError
from tests.helpers import video, workspace_temp
from tests.smoke_v09 import serving, request

SHORT = "https://v.douyin.com/Example123/"
VIDEO = "https://www.douyin.com/video/7351234567891234567"


class DesktopTests(unittest.TestCase):
    def test_original_links_require_desktop_same_origin_and_platform(self):
        with workspace_temp() as tmp, serving(Path(tmp)) as srv, \
                patch.object(server.sys, "platform", "win32"), patch.object(os, "startfile", create=True) as launch:
            origin = f"http://127.0.0.1:{srv.server_port}"
            path = "/api/system/open-source"
            marker = "ababab1234"

            def send(url=SHORT, *, method="POST", site=origin, token=marker, extra=None, suffix=""):
                headers = {"Content-Type": "application/json", "X-FrameTrace-Desktop": token}
                if site:
                    headers["Origin"] = site
                conn = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=3)
                try:
                    conn.request(method, path + suffix, json.dumps({"url": url, **(extra or {})}), headers)
                    response = conn.getresponse()
                    self.assertNotIn(b"private-example", response.read())
                    return response.status
                finally:
                    conn.close()

            self.assertEqual(send(), 403)
            srv.window_id = marker
            self.assertNotIn(b"frametrace-desktop", request(srv, "GET", "/")[1])
            self.assertIn(b"frametrace-desktop", request(srv, "GET", "/ft" + marker)[1])
            self.assertGreaterEqual(send(method="GET"), 400)
            for args in ({"site": ""}, {"site": "https://example.org"}, {"token": "other"}):
                self.assertEqual(send(**args), 403)
            for value in ("file:///test", "javascript:alert(1)", "https://127.0.0.1/", "https://youtu.be.invalid/",
                          "https://user@youtu.be/", VIDEO + '" --args', VIDEO + "%0a", SHORT + "\n", None):
                self.assertEqual(send(value), 400)
            self.assertEqual(send(extra={"args": "foo"}), 400)
            self.assertEqual(send(suffix="?url=foo"), 400)
            launch.assert_not_called()
            for url in (VIDEO, SHORT, "http://b23.tv/abc", "https://xhslink.com/a/abc",
                        "https://www.instagram.com/reel/abc", "https://youtu.be/abcdefghijk?t=42"):
                self.assertEqual(send(url), 200)
                launch.assert_called_once_with(url)
                launch.reset_mock()
            launch.side_effect = OSError("private-example")
            self.assertEqual(send(), 500)

    def test_macos_open_and_normal_tab_fallback(self):
        with patch.object(server.sys, "platform", "darwin"), patch.object(subprocess, "run") as run:
            server._open_source(VIDEO)
            self.assertEqual(run.call_args.args[0], ["/usr/bin/open", VIDEO])
            self.assertFalse(run.call_args.kwargs.get("shell"))
        with patch.object(launcher.webbrowser, "open") as tab:
            launcher.open_app_window("http://127.0.0.1:1234/ft0123456789", browser_finder=lambda: None)
            tab.assert_called_once_with("http://127.0.0.1:1234/")

    def test_shell_id_is_exact_and_distinct_from_browser(self):
        match = launcher._matches_app_id
        token = "ab01234567"
        self.assertTrue(match("MSEdge.127.0.0.1_" + token + ".Default", token))
        self.assertTrue(match("Chrome.127.0.0.1_/ft" + token, token))
        for key in ("Chrome.Default", "Chrome.127.0.0.1_" + token + "x",
                    "MSEdge.127.0.0.1_ab01234568", "FrameTrace 帧迹", ""):
            self.assertFalse(match(key, token))

    @unittest.skipUnless(os.name == "nt", "Windows shutdown")
    def test_close_during_open_is_bounded_and_only_for_app(self):
        with workspace_temp() as tmp:
            srv = Mock(server_port=10001)
            owner = launcher.DesktopSupervisor(srv, data_dir=Path(tmp), sink=Mock())
            with patch.object(launcher, "_win32_app_window", side_effect=[False, True]) as find:
                owner._close_app_window()
                find.assert_not_called()
                owner._app_started = True
                owner._opening_until = float("inf")
                owner.shutdown()
                self.assertEqual(find.call_count, 2)
                find.assert_called_with(srv.window_id, close=True)
                self.assertEqual(owner.open_window(), "stopped")

    @unittest.skipUnless(os.name == "nt", "Windows activation")
    def test_launch_tray_and_second_instance_share_window(self):
        with workspace_temp() as tmp:
            data = Path(tmp)
            srv = server.create_server(0, data_dir=data, tool_path=None)
            owner = launcher.DesktopSupervisor(srv, data_dir=data, sink=Mock())
            owner.start_http()
            try:
                path = "/ft" + srv.window_id
                marker = f"[FT-{srv.window_id}]".encode()
                self.assertNotIn(marker, request(srv, "GET", "/")[1])
                self.assertNotIn(marker, request(srv, "GET", "/?desktop=other")[1])
                html = request(srv, "GET", path)[1]
                self.assertNotIn(b"[FT-", html)
                self.assertIn(f"<title>FrameTrace 帧迹 v{launcher.__version__} · by Panlus Jing</title>".encode(), html)
                request(srv, "POST", "/api/system/activate", {}, expected=403)
                with patch.object(launcher, "open_app_window", return_value="app_window") as spawn, \
                        patch.object(launcher, "_win32_app_window", return_value=False) as find:
                    self.assertEqual(owner.open_window(), "app_window")
                    for _ in range(8):
                        self.assertEqual(owner.open_window(), "opening")
                    launcher._activate_existing(owner.port, data)
                    spawn.assert_called_once_with(owner.url + path[1:])
                    find.return_value = True
                    launcher._activate_existing(owner.port, data)
                    self.assertEqual(owner._opening_until, 0)
                    self.assertEqual(owner.open_window(), "existing")
                    find.return_value = False
                    self.assertEqual(owner.open_window(), "app_window")
                    self.assertEqual(spawn.call_count, 2)
            finally:
                owner.shutdown()


class LocalGuideTests(unittest.TestCase):
    def test_fixed_config_only_on_click_does_not_overwrite_or_echo(self):
        with workspace_temp() as tmp, serving(Path(tmp)) as srv:
            path = Path(tmp) / "douyin_cookie.txt"
            url = "/api/douyin/open-config"
            srv.resolver.douyin_state = "missing"
            self.assertEqual(request(srv, "POST", url, {}, 503)["error"]["code"], "douyin_missing")
            srv.resolver.douyin_api = Mock()
            request(srv, "POST", url, {"path": "other"}, 400)
            request(srv, "POST", url + "?file=other", {}, 400)
            self.assertFalse(path.exists())
            with patch.object(server.sys, "platform", "win32"), patch.dict(os.environ, SystemRoot="Windows"), \
                    patch.object(os, "startfile", create=True) as editor:
                request(srv, "POST", url, {})
                self.assertEqual(path.stat().st_size, 0)
                path.write_text("UIFID=synthetic", encoding="utf-8")
                request(srv, "POST", url, {})
                self.assertEqual(editor.call_count, 2)
                self.assertEqual(editor.call_args.kwargs["arguments"], f'"{path.resolve()}"')
                self.assertEqual(path.read_text(encoding="utf-8"), "UIFID=synthetic")
                srv.resolver.douyin_api.health.assert_not_called()
            with patch.object(server.sys, "platform", "darwin"), patch.object(subprocess, "run") as opening:
                request(srv, "POST", url, {})
                self.assertEqual(opening.call_args.args[0], ["/usr/bin/open", "-a", "TextEdit", str(path.resolve())])
            srv.resolver.douyin_api.health.return_value = {"has_uifid": True, "other": "not public"}
            self.assertEqual(request(srv, "POST", "/api/douyin/check", {}), {"has_field": True, "unreadable": False})

    def test_douyin_check_reports_cookie_fields_without_creating_file(self):
        with workspace_temp("guest-check-") as tmp, serving(Path(tmp)) as srv:
            client = srv.resolver.douyin_api = Mock()
            client.health.return_value = {"guest": True, "has_uifid": False, "cookie_unreadable": False, "private": "not public"}
            self.assertEqual(request(srv, "POST", "/api/douyin/check", {}),
                             {"has_field": False, "unreadable": False})
            client.health.return_value = {"guest": True, "has_uifid": True, "cookie_unreadable": False}
            self.assertEqual(request(srv, "POST", "/api/douyin/check", {}),
                             {"has_field": True, "unreadable": False})
            self.assertFalse((Path(tmp) / "douyin_cookie.txt").exists())

    def test_component_states_and_single_safe_expansion(self):
        resolver = Resolver(None)
        for state, code in (("missing", "douyin_missing"), ("failed", "douyin_start_failed"),
                            ("disabled", "douyin_disabled")):
            resolver.douyin_state = state
            self.assertEqual(resolver.discover(SHORT, "youtube")["error_code"], code)
        bridge = resolver.douyin_api = Mock()
        bridge.expand.return_value = VIDEO + "/extra"
        self.assertEqual(resolver.discover(SHORT, "youtube")["error_code"], "unsupported_url")
        bridge.expand.side_effect = ToolError("offline", "network_error")
        result = resolver.discover(SHORT, "youtube")
        self.assertEqual(result["error_code"], "network_error")
        self.assertEqual(result["items"][0]["url"], SHORT)
        bridge.resolve.assert_not_called()

    def test_discover_and_download_retain_reason(self):
        client = DouyinAPI(None, 1, "fixture")
        with workspace_temp() as tmp, patch.object(client, "_conn") as conn:
            response = conn.return_value.getresponse.return_value
            response.status = 503
            for code in ("cookie_missing", "cookie_invalid", "cookie_unreadable", "network_error", "download_failed"):
                response.read.return_value = json.dumps({"ok": False, "code": code}).encode()
                self.assertEqual(Resolver(None, client).discover(VIDEO, "youtube")["error_code"], code)
                with self.assertRaises(ToolError) as error:
                    client.download(VIDEO, Path(tmp), Mock())
                self.assertEqual(error.exception.code, code)

    def test_retry_same_bookmark_and_coalesce_active_downloads(self):
        with workspace_temp() as tmp, serving(Path(tmp)) as srv:
            client = srv.resolver.douyin_api = Mock()
            client.expand.return_value = VIDEO
            client.resolve.side_effect = [ToolError("local", "cookie_missing"),
                                          {"canonical_url": VIDEO, "title": "Fixture", "duration": 10}]
            result = srv.resolver.discover(SHORT, "youtube")
            self.assertEqual(result["status"], "unverified")
            self.assertEqual(result["items"][0]["url"], VIDEO)
            item, _ = srv.store.save(video(VIDEO, source="douyin", notes="keep", tags=["tag"]))
            saved = request(srv, "POST", f"/api/library/{item['id']}/resolve", {})["item"]
            for key in ("id", "notes", "tags"):
                self.assertEqual(saved[key], item[key])
            self.assertTrue(saved["verified"])
            release = threading.Event()
            def fail(*args, **kwargs):
                release.wait(3)
                raise ToolError("local", "cookie_missing")
            client.download.side_effect = fail
            manager = DownloadManager(Path(tmp) / "files", None)
            manager.douyin_api = client
            (Path(tmp) / "ffprobe").touch()
            with patch("frametrace.downloads.find_ffmpeg", return_value=Path(tmp) / "ffmpeg"):
                task = manager.start(VIDEO)
                worker = manager._workers[task["id"]]
                try:
                    self.assertEqual(task["id"], manager.start(VIDEO)["id"])
                finally:
                    release.set()
                    worker.join(4)
                self.assertEqual(manager.get(task["id"])["error_code"], "cookie_missing")
                self.assertEqual(client.download.call_count, 1)


def sample_pdf():
    # One blank page with a conventional Chromium-style cross-reference table.
    buf = b"%PDF-1.4\n%" + b" " * 400 + b"\n"
    entries = [b"0000000000 65535 f \n"]
    for i, obj in enumerate((b"/Type /Catalog /Pages 2 0 R", b"/Type /Pages /Kids [3 0 R] /Count 1",
                             b"/Type /Page /Parent 2 0 R /MediaBox [0 0 20 20]", b"/Title (Fixture)"), 1):
        entries.append(b"%010d 00000 n \n" % len(buf))
        buf += b"%d 0 obj\n<<" % i + obj + b">>\nendobj\n"
    return (buf + b"xref\n0 5\n" + b"".join(entries) +
            b"trailer\n<</Size 5 /Root 1 0 R /Info 4 0 R>>\nstartxref\n%d\n%%%%EOF\n" % len(buf))


class PdfTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(workspace_temp()))
        self.html = self.root / "report.html"
        self.browsers = [Path("msedge.exe"), Path("chrome.exe")]
        self.output = sample_pdf()

    @staticmethod
    def target(cmd):
        return Path(next(s.split("=", 1)[1] for s in cmd if s.startswith("--print-to-pdf=")))

    def test_invalid_then_valid_fallback_profiles_and_total_budget(self):
        attempts = []
        def run(cmd, **options):
            attempts.append((cmd, options))
            self.target(cmd).write_bytes(self.output[:-8] if len(attempts) == 1 else self.output)
            return Mock(returncode=0)
        with patch.object(subprocess, "run", side_effect=run), self.assertLogs(pdf.__name__) as log:
            self.assertEqual(pdf._print_pdf(self.browsers, self.html, "Fixture", .5), self.output)
        self.assertEqual(len(log.output), 3)
        self.assertIn("1/2 · Edge", log.output[0])
        self.assertIn("2/2 · Chrome", log.output[1])
        self.assertIn("最终成功 · Chrome", log.output[2])
        self.assertNotIn("Fixture", str(log.output))
        self.assertEqual(len(attempts), 2)
        self.assertNotEqual(self.target(attempts[0][0]), self.target(attempts[1][0]))
        self.assertNotEqual(*[next(a for a in cmd if a.startswith("--user-data-dir=")) for cmd, _ in attempts])
        self.assertLessEqual(attempts[0][1]["timeout"], .26)
        self.assertLessEqual(attempts[1][1]["timeout"], .5)

    def test_delayed_complete_file_after_abnormal_exit(self):
        def run(cmd, **options):
            path = self.target(cmd)
            path.write_bytes(self.output[:-20])
            writer = threading.Timer(.05, path.write_bytes, args=[self.output])
            writer.start()
            return Mock(returncode=17)
        with patch.object(subprocess, "run", side_effect=run) as process, self.assertLogs(pdf.__name__) as logs:
            self.assertEqual(pdf._print_pdf(self.browsers, self.html, "Fixture", 2), self.output)
            self.assertEqual(process.call_count, 1)
        self.assertIn("退出码 17", logs.output[0])

    def test_no_product_and_all_failures_are_redacted(self):
        failures = [OSError(5, "private-path"), Mock(returncode=9, stderr="private-report")]
        with patch.object(subprocess, "run", side_effect=failures), self.assertLogs(pdf.__name__) as logs:
            with self.assertRaises(pdf.ExportError) as exc:
                pdf._print_pdf([Path("private-path.exe"), self.browsers[1]], self.html, "private-title", .2)
        self.assertIn("最终失败", logs.output[-1])
        output = str(exc.exception) + str(logs.output)
        self.assertNotIn("private", output)
        self.assertNotIn(str(self.root), output)
        for part in ("启动失败", "Chrome", "退出码 9", "无产物"):
            self.assertIn(part, output)

    def test_timeout_wrong_document_and_truncation(self):
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("private", 1)), \
                self.assertLogs(pdf.__name__), self.assertRaises(pdf.ExportError) as exc:
            pdf._print_pdf(self.browsers[:1], self.html, "Fixture", 1)
        self.assertEqual(exc.exception.code, "pdf_timeout")
        self.assertFalse(pdf._complete_print(self.output, "Other"))
        self.assertFalse(pdf._complete_print(self.output.replace(b"2 0 obj", b"9 0 obj"), "Fixture"))
        self.assertFalse(pdf._complete_print(self.output[:-7], "Fixture"))
        self.assertFalse(pdf._complete_print(self.output.replace(b"xref\n0", b"oops\n0"), "Fixture"))

    def test_explicit_browser_exclusive_even_if_missing(self):
        override = self.root / "exclusive"
        with patch.dict(os.environ, FRAMETRACE_PDF_BROWSER=str(override)):
            self.assertEqual(list(pdf._chromium_browsers()), [])
            override.touch()
            self.assertEqual(list(pdf._chromium_browsers()), [override])
