"""v1.1.1 desktop zero-console launcher, single-instance detection, and tray supervisor tests."""
from __future__ import annotations

import http.client
import json
from pathlib import Path
import socket
import struct
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

from frametrace import launcher
from server import WORKSPACE, create_server
from tests.helpers import workspace_temp
from tests.smoke_v09 import serving


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class LauncherAndTrayTests(unittest.TestCase):
    def test_brand_icon_generation_and_favicon_fallback(self):
        img = launcher.build_brand_icon_image(64)
        self.assertEqual(img.size, (64, 64))
        # Center of top bar of 'F' (approx x=20/40 -> 32, y=10/40 -> 16) is brand blue #56C7FF
        r, g, b, a = img.getpixel((32, 16))
        self.assertGreater(b, 220)
        self.assertGreater(g, 170)
        self.assertEqual(a, 255)
        # Background inside rounded box (e.g. x=30/40 -> 48, y=18/40 -> 28) is dark #0c1120
        bg_r, bg_g, bg_b, bg_a = img.getpixel((48, 28))
        self.assertLess(bg_r, 30)
        self.assertLess(bg_g, 35)
        self.assertEqual(bg_a, 255)

        with workspace_temp("v111-ico-") as tmp:
            ico_path = launcher.write_brand_ico(Path(tmp) / "test.ico")
            raw = ico_path.read_bytes()
            # Standard ICO header: reserved=0, type=1, count>=4
            reserved, ico_type, count = struct.unpack_from("<HHH", raw, 0)
            self.assertEqual((reserved, ico_type), (0, 1))
            self.assertGreaterEqual(count, 5)

        # GET /favicon.ico serves assets/frametrace.ico without modifying frontend/dist
        if (WORKSPACE / "assets/frametrace.ico").is_file():
            with workspace_temp("v111-fav-") as tmp, serving(Path(tmp)) as srv:
                conn = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=5)
                try:
                    conn.request("GET", "/favicon.ico")
                    resp = conn.getresponse()
                    body = resp.read()
                    self.assertEqual(resp.status, 200)
                    self.assertGreater(len(body), 1000)
                finally:
                    conn.close()

    def test_open_app_window_prefers_chromium_app_mode_and_falls_back(self):
        url = "http://127.0.0.1:8765/"
        with patch("frametrace.launcher.subprocess.Popen") as popen_mock, \
             patch("frametrace.launcher.webbrowser.open") as wb_mock:
            mode = launcher.open_app_window(url, browser_finder=lambda: Path(r"C:\Edge\msedge.exe"))
            self.assertEqual(mode, "app_window")
            popen_mock.assert_called_once()
            self.assertEqual(popen_mock.call_args.args[0], [r"C:\Edge\msedge.exe", f"--app={url}"])
            wb_mock.assert_not_called()

        with patch("frametrace.launcher.webbrowser.open") as wb_mock:
            mode = launcher.open_app_window(url, browser_finder=lambda: None)
            self.assertEqual(mode, "default_browser")
            wb_mock.assert_called_once_with(url)

        with patch("frametrace.launcher.subprocess.Popen", side_effect=OSError("launch failed")), \
             patch("frametrace.launcher.webbrowser.open") as wb_mock:
            mode = launcher.open_app_window(url, browser_finder=lambda: Path("/Applications/Google Chrome.app"))
            self.assertEqual(mode, "default_browser")
            wb_mock.assert_called_once_with(url)

    def test_single_instance_detection_reuses_running_server_without_conflict(self):
        with workspace_temp("v111-single-") as tmp:
            data_dir = Path(tmp)
            with serving(data_dir) as srv:
                port = srv.server_port
                self.assertTrue(launcher.is_frametrace_alive(port))
                # Record marker on non-default port and call launcher with default port
                marker = launcher._write_instance_marker(data_dir, port)
                try:
                    with patch("frametrace.launcher.open_app_window", return_value="app_window") as open_mock:
                        rc = launcher.main(["--data-dir", str(data_dir)])
                    self.assertEqual(rc, 0)
                    open_mock.assert_called_once_with(f"http://127.0.0.1:{port}/")
                finally:
                    launcher._remove_instance_marker(marker)

    def test_supervisor_tray_menu_graceful_degradation_and_sidecar_teardown(self):
        with workspace_temp("v111-sup-") as tmp:
            data_dir = Path(tmp)
            srv = create_server(0, data_dir=data_dir, tool_path=None)
            sink = launcher._BoundedLogStream(data_dir / "launcher.log")
            srv.settings.update({"language": "zh"})
            sup = launcher.DesktopSupervisor(srv, data_dir=data_dir, sink=sink)

            fake_cobalt = MagicMock()
            fake_douyin = MagicMock()
            srv.downloads.cobalt = fake_cobalt
            srv.downloads.douyin_api = fake_douyin
            srv.resolver.douyin_api = fake_douyin

            sup.start_http()
            self.assertTrue(launcher.is_frametrace_alive(sup.port))
            self.assertEqual(launcher.read_recorded_port(data_dir), sup.port)

            # Test pystray menu items and exit callback
            captured: dict = {}

            class FakeIcon:
                def __init__(self, name, icon, title, menu):
                    captured["name"] = name
                    self.title = captured["title"] = title
                    captured["menu"] = menu
                    self.visible = False
                    self._stopped = threading.Event()

                def run(self, setup=None):
                    if setup:
                        setup(self)
                    # Trigger the '退出帧迹' menu item directly
                    items = [it for it in captured["menu"].items if getattr(it, "text", "") == "退出帧迹"]
                    self.assert_exit_item = items[0]
                    items[0](self)
                    self._stopped.wait(timeout=5.0)

                def stop(self):
                    self._stopped.set()

            import pystray as real_pystray

            with patch.object(real_pystray, "Icon", FakeIcon), \
                 patch("frametrace.launcher.open_app_window", return_value="app_window") as open_mock, \
                 patch("frametrace.launcher._win32_app_window", side_effect=lambda *a, **kw: kw.get("close", False)):
                sup.run_tray_or_wait(enable_tray=True, open_on_start=True)

            # Wait briefly for async shutdown thread to finish cleanup
            for _ in range(40):
                if srv.downloads.cobalt is None:
                    break
                time.sleep(0.05)

            menu_texts = [getattr(it, "text", "") for it in captured["menu"].items]
            self.assertIn("打开主界面", menu_texts)
            self.assertIn("打开数据与日志目录", menu_texts)
            self.assertIn("退出帧迹", menu_texts)
            expected = sup.url + ("ft" + srv.window_id if sys.platform in ("win32", "darwin") else "")
            open_mock.assert_called_once_with(expected)
            fake_cobalt.close.assert_called_once()
            fake_douyin.close.assert_called_once()
            self.assertFalse(launcher.is_frametrace_alive(sup.port))
            self.assertIsNone(launcher.read_recorded_port(data_dir))

    @unittest.skipUnless(sys.platform == "win32", "Requires Windows")
    def test_compiled_frametrace_exe_zero_console_launch_and_single_instance(self):
        exe = WORKSPACE / "FrameTrace Beta.exe"
        if not exe.is_file():
            exe = WORKSPACE / "FrameTrace.exe"
        if not exe.is_file():
            self.skipTest("Requires a compiled FrameTrace launcher")
        raw = exe.read_bytes()
        pe_offset = struct.unpack_from("<I", raw, 0x3C)[0]
        subsystem = struct.unpack_from("<H", raw, pe_offset + 24 + 68)[0]
        self.assertEqual(subsystem, 2, f"{exe.name} must use WINDOWS_GUI subsystem (zero console window)")

        port = _free_port()
        with workspace_temp("v111-exe-") as tmp:
            data_dir = Path(tmp)
            proc = subprocess.Popen(
                [
                    str(exe),
                    "--port", str(port),
                    "--data-dir", str(data_dir),
                    "--no-open",
                    "--no-tray",
                    "--no-cobalt",
                    "--no-douyin-api",
                ],
                cwd=WORKSPACE,
            )
            self.assertEqual(proc.wait(timeout=10), 0)

            # Wait for detached pythonw supervisor to write marker & answer /api/health
            bg_pid = None
            alive = False
            marker = data_dir / launcher.INSTANCE_FILENAME
            for _ in range(80):
                if launcher.is_frametrace_alive(port) and marker.is_file():
                    try:
                        bg_pid = json.loads(marker.read_text(encoding="utf-8")).get("pid")
                    except ValueError:
                        bg_pid = None
                    if isinstance(bg_pid, int):
                        alive = True
                        break
                time.sleep(0.1)

            try:
                self.assertTrue(alive, f"Background FrameTrace instance launched by {exe.name} did not become healthy")
                self.assertIsInstance(bg_pid, int)

                # Re-running the launcher must detect the running instance and exit 0 cleanly
                second = subprocess.run(
                    [str(exe), "--port", str(port), "--data-dir", str(data_dir), "--no-open",
                     "--no-tray", "--no-cobalt", "--no-douyin-api"],
                    cwd=WORKSPACE,
                    timeout=10,
                )
                self.assertEqual(second.returncode, 0)
                # The GUI shim detaches. Wait for the second supervisor to actually
                # find the first before shutting down the fixture.
                for _ in range(100):
                    if "检测到已有运行" in (data_dir / "launcher.log").read_text(encoding="utf-8"):
                        break
                    time.sleep(.1)
                else:
                    self.fail("second launcher did not acknowledge the running fixture")
                self.assertEqual(launcher.read_instance_marker(data_dir)["pid"], bg_pid)
            finally:
                result = subprocess.run([str(exe), "--stop", "--data-dir", str(data_dir)], timeout=20)
                self.assertEqual(result.returncode, 0)
                self.assertFalse(launcher.is_frametrace_alive(port, timeout=0.3))


if __name__ == "__main__":
    unittest.main()
