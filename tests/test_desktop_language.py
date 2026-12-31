"""Desktop controls use the same per-library choice as the application."""
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from frametrace import launcher
from frametrace.settings import desktop_language
from tests.helpers import workspace_temp
from tests.smoke_v09 import request, serving


class DesktopLanguageTests(unittest.TestCase):
    def setUp(self):
        self.data = Path(self.enterContext(workspace_temp("desktop-language-")))
        self.file = self.data / "settings.json"
        self.enterContext(patch("frametrace.settings.system_language", return_value="en"))
        # Use a synchronous native menu for these checks. AppKit dispatch is tested below.
        self.enterContext(patch.object(launcher, "sys", Mock(wraps=launcher.sys, platform="win32")))

    def test_preflight_uses_valid_settings_only_and_never_writes(self):
        self.assertEqual(desktop_language(self.data), "en")
        self.assertFalse(self.file.exists())
        for raw, expected in ((b'{"language":"zh"}', "zh"), (b'{', "en"),
                              (b'{"language":"fr"}', "en"), (b" " * 16384 + b'{"language":"zh"}', "en")):
            with self.subTest(expected=expected, length=len(raw)):
                self.file.write_bytes(raw)
                self.assertEqual(desktop_language(self.data), expected)
                self.assertEqual(self.file.read_bytes(), raw)
                with serving(self.data) as app:
                    owner = launcher.DesktopSupervisor(app, data_dir=self.data, sink=Mock())
                    self.assertEqual(owner.language(), expected)

    def test_invalid_port_and_service_errors_use_the_application_language(self):
        for lang, title in (("zh", "启动失败"), ("en", "could not start")):
            with self.subTest(lang=lang), patch.object(launcher, "_show_error_dialog") as alert:
                self.file.write_text(json.dumps({"language": lang}), encoding="utf8")
                args = ["--data-dir", str(self.data)]
                self.assertEqual(launcher.main(args + ["--port", "0"]), 2)
                self.assertIn(title, alert.call_args.args[0])
                with patch.object(launcher, "_bind_server_with_fallback", side_effect=OSError("测试失败")):
                    self.assertEqual(launcher.main(args), 1)
                self.assertIn(title, alert.call_args.args[0])
                if lang == "en":
                    self.assertNotIn("测试失败", alert.call_args.args[1])
                    self.assertIn("launcher.log", alert.call_args.args[1])

    def test_live_menu_follows_migration_and_manual_choice(self):
        import pystray

        with serving(self.data) as app, patch.object(launcher.mac_app, "is_bundle", return_value=False):
            owner = launcher.DesktopSupervisor(app, data_dir=self.data, sink=Mock())
            icon = Mock()
            icon.run.side_effect = lambda setup: setup(icon)
            with patch.object(pystray, "Icon", return_value=icon) as factory:
                owner.run_tray_or_wait(open_on_start=False)
            menu = factory.call_args.args[-1]
            items = [i for i in menu.items if i is not pystray.Menu.SEPARATOR]
            self.assertTrue(items[0].default)
            self.assertEqual([i.text for i in items], ["Open FrameTrace", "Open Data and Logs Folder", "Quit FrameTrace"])
            icon.update_menu.reset_mock()
            request(app, "PATCH", "/api/settings", {"migrate_language": "zh"})
            self.assertEqual([i.text for i in items], ["打开主界面", "打开数据与日志目录", "退出帧迹"])
            self.assertIn("帧迹", icon.title)
            request(app, "PATCH", "/api/settings", {"migrate_language": "en"})
            request(app, "PATCH", "/api/settings", {"glow_enabled": False})
            request(app, "PATCH", "/api/settings", {"language": "fr"}, expected=400)
            icon.update_menu.assert_called_once()
            self.assertEqual(owner.language(), "zh")
            request(app, "PATCH", "/api/settings", {"language": "en"})
            self.assertNotIn("帧迹", icon.title)
            self.assertEqual(items[-1].text, "Quit FrameTrace")
            with patch.object(owner, "open_window") as start, patch.object(launcher, "open_local_folder") as folder:
                items[0](icon)
                items[1](icon)
                start.assert_called_once_with()
                folder.assert_called_once_with(self.data)

    def test_unavailable_tray_does_not_fail_saved_choices(self):
        with serving(self.data) as app:
            owner = launcher.DesktopSupervisor(app, data_dir=self.data, sink=Mock())
            owner.tray_icon = Mock()
            owner.tray_icon.update_menu.side_effect = RuntimeError("tray unavailable")

            def choose(language):
                return request(app, "PATCH", "/api/settings", {"language": language})["settings"]["language"]

            self.assertEqual(choose("zh"), "zh")
            with ThreadPoolExecutor(max_workers=3) as workers:
                languages = ["zh", "en"] * 5
                self.assertEqual(list(workers.map(choose, languages)), languages)
            self.assertEqual(owner.language(), desktop_language(self.data))

    def test_mac_refresh_is_dispatched_and_safe_after_exit(self):
        with serving(self.data) as app:
            owner = launcher.DesktopSupervisor(app, data_dir=self.data, sink=Mock())
            icon = owner.tray_icon = Mock()
            dispatch = Mock()
            with patch.object(launcher.sys, "platform", "darwin"), patch.dict(
                "sys.modules", {"PyObjCTools.AppHelper": SimpleNamespace(callAfter=dispatch)}
            ):
                request(app, "PATCH", "/api/settings", {"language": "zh"})
                dispatch.assert_called_once()
                icon.update_menu.assert_not_called()
                callback = dispatch.call_args.args[0]
                callback()
                icon.update_menu.assert_called_once()
                owner.tray_icon = None
                callback()
                icon.update_menu.assert_called_once()

    def test_failed_mac_alert_leaves_native_startup_fallback_enabled(self):
        with patch.object(launcher.sys, "platform", "darwin"), \
                patch.object(launcher.mac_app, "is_bundle", return_value=True), \
                patch.object(launcher.subprocess, "run", side_effect=subprocess.CalledProcessError(1, "osascript")) as run:
            with self.assertRaisesRegex(RuntimeError, "startup error"):
                launcher.main(["--port", "0", "--data-dir", str(self.data)])
            self.assertTrue(run.call_args.kwargs["check"])
            run.side_effect = None
            self.assertEqual(launcher.main(["--port", "0", "--data-dir", str(self.data)]), 2)

    def test_mac_initial_show_and_early_shutdown_use_main_thread(self):
        import pystray

        with serving(self.data) as app, patch.object(launcher.sys, "platform", "darwin"), \
                patch.object(launcher.mac_app, "is_bundle", return_value=False):
            for early in (False, True):
                with self.subTest(early=early), ThreadPoolExecutor(max_workers=1) as worker:
                    owner = launcher.DesktopSupervisor(app, data_dir=self.data, sink=Mock())
                    icon = Mock(visible=False)
                    icon.run.side_effect = lambda setup: worker.submit(setup, icon).result(timeout=5)
                    dispatch = Mock()
                    with patch.object(pystray, "Icon", return_value=icon), patch.dict(
                        "sys.modules", {"PyObjCTools.AppHelper": SimpleNamespace(callAfter=dispatch)}
                    ):
                        owner.run_tray_or_wait(open_on_start=False)
                    dispatch.assert_called_once()
                    self.assertFalse(icon.visible)
                    if early:
                        owner._stopped.set()
                    callback, *args = dispatch.call_args.args
                    callback(*args)
                    self.assertEqual(icon.visible, not early)
                    self.assertEqual(icon.stop.call_count, int(early))
