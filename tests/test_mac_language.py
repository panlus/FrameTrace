"""Mac desktop language contracts with temporary homes and no native dialogs or installs."""
from pathlib import Path
import plistlib
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

from frametrace import launcher, mac_app, settings
from scripts import build_macos
from tests.helpers import workspace_temp


class MacLanguageTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(workspace_temp("mac-language-"))).resolve()
        self.data = self.home / "Library/Application Support/FrameTrace/data"
        self.data.mkdir(parents=True)

    def test_native_alerts_request_activation_before_modal_display(self):
        entry = (Path(__file__).resolve().parents[1] / "scripts/FrameTraceMac.m").read_text("utf-8")
        self.assertTrue(build_macos.bundle_info()["LSUIElement"])
        dialogs = entry.split("[NSApplication sharedApplication];")[1:]
        self.assertEqual(len(dialogs), 2)
        for code in dialogs:
            self.assertLess(code.index("[NSApp activate];"), code.index("[alert runModal]"))

    def test_disk_image_contains_both_install_and_removal_instructions(self):
        info = build_macos.bundle_info()
        self.assertEqual(set(info["CFBundleLocalizations"]), {"zh-Hans", "en"})
        folder = self.home / "image"
        folder.mkdir()
        with patch.object(Path, "symlink_to"), patch.object(build_macos, "run") as run:
            build_macos._disk_image(folder, self.home / "test.dmg", None, None)
        create = run.call_args_list[0].args
        self.assertEqual(create[create.index("-srcfolder") + 1], folder)
        text = (folder / build_macos.INSTALL_GUIDE).read_text("utf-8")
        for phrase in ("拖入「应用程序」", "退出帧迹", "废纸篓", "Drag FrameTrace.app to Applications",
                       "Quit FrameTrace", "Trash", "~/Library/Application Support/FrameTrace/data/"):
            self.assertIn(phrase, text)

    def test_replacing_the_bundle_keeps_the_user_language(self):
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.enterContext(patch.object(sys, "platform", "darwin"))
        system = self.enterContext(patch.object(settings, "system_language", return_value="en"))
        for index, expected in enumerate(("en", "zh", "en")):
            app = self.home / str(index) / "FrameTrace.app/Contents"
            root = app / "Resources/FrameTrace"
            root.mkdir(parents=True)
            (app / "Info.plist").write_bytes(plistlib.dumps(build_macos.bundle_info()))
            state = mac_app.user_workspace(root)
            self.assertEqual(state / "data", self.data)
            self.assertEqual(settings.desktop_language(state / "data"), expected)
            settings.SettingsStore(self.data, state).update({"language": "zh" if expected == "en" else "en"})
            system.return_value = expected
            self.assertFalse((root / "data").exists())

    def test_ai_menu_tracks_language_and_only_starts_once_after_confirmation(self):
        class NSObject:
            @classmethod
            def alloc(cls):
                return cls()

            def init(self):
                return self

        supervisor = Mock(data_dir=self.data)
        supervisor.language.return_value = "zh"
        tray = Mock()
        with patch.dict(sys.modules, {"AppKit": Mock(), "Foundation": Mock(NSObject=NSObject)}):
            mac_app.menu_items(tray, supervisor)
        label, click = tray.MenuItem.call_args.args
        self.assertEqual(label(None), "安装或修复本地 AI…")
        with patch.object(mac_app.threading, "Thread") as thread, patch("subprocess.run") as run:
            run.return_value.stdout = "cancel\n"
            click(None, None)
            self.assertEqual(run.call_args.args[0][-2:], ["取消", "安装"])
            thread.assert_not_called()
            supervisor.language.return_value = "en"
            self.assertEqual(label(None), "Install or Repair Local AI…")
            run.return_value.stdout = "install\n"
            click(None, None)
            self.assertEqual(run.call_args.args[0][-2:], ["Cancel", "Install"])
            thread.assert_called_once_with(target=mac_app._install_ai,
                                           args=(self.data.parent, supervisor.language), daemon=True)
            thread.return_value.is_alive.return_value = True
            click(None, None)
            thread.return_value.start.assert_called_once()
            self.assertEqual(run.call_count, 2)

    def test_confirmation_error_never_starts_setup(self):
        with patch("subprocess.run", side_effect=OSError), patch.object(launcher, "_show_error_dialog") as alert:
            self.assertFalse(mac_app._confirm_ai("en"))
            self.assertIn("confirmation", alert.call_args.args[1])
            self.assertFalse(mac_app._confirm_ai("zh"))
            self.assertIn("安装确认", alert.call_args.args[1])

    def test_ai_script_receives_initial_language_and_result_uses_latest_choice(self):
        for initial, current, ready, restart in (("zh", "en", "Local AI is ready", "reopen"),
                                                ("en", "zh", "本地 AI 已就绪", "重新打开")):
            with self.subTest(initial=initial), patch("subprocess.run") as run:
                mac_app._install_ai(self.data.parent, Mock(side_effect=[initial, current]))
                setup, alert = run.call_args_list
                self.assertEqual(setup.args[0][-2:], ["--language", initial])
                self.assertTrue(setup.kwargs["check"])
                self.assertEqual(alert.args[0][-3], ready)
                self.assertIn(restart, alert.args[0][-2])

    def test_ai_failure_points_to_the_setup_log_in_both_languages(self):
        for language, title in (("zh", "本地 AI 初始化失败"), ("en", "Local AI setup failed")):
            with self.subTest(language=language), patch.object(launcher, "_show_error_dialog") as alert, \
                    patch("subprocess.run", side_effect=subprocess.CalledProcessError(1, "setup")) as run:
                mac_app._install_ai(self.data.parent, Mock(return_value=language))
                run.assert_called_once()
                self.assertEqual(alert.call_args.args[0], title)
                self.assertIn("setup-ai.log", alert.call_args.args[1])
