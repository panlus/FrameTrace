"""Offline language preference and 1.2.0 migration checks against the local API."""
import ctypes
import json
import subprocess
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

from frametrace.settings import system_language
from tests.helpers import workspace_temp
from tests.smoke_v09 import request, serving


class DisplayLanguageTests(unittest.TestCase):
    def test_windows_uses_primary_ui_language(self):
        native = Mock()
        with patch("frametrace.settings.sys.platform", "win32"), patch.object(ctypes, "windll", native, create=True):
            for identifier, expected in ((0x0804, "zh"), (0x0404, "zh"), (0x0C04, "zh"),
                                         (0x0409, "en"), (0x0411, "en"), (0, "en")):
                with self.subTest(identifier=identifier):
                    native.kernel32.GetUserDefaultUILanguage.return_value = identifier
                    self.assertEqual(system_language(), expected)

    def test_mac_uses_only_first_preferred_language_and_tolerates_missing_defaults(self):
        with patch("frametrace.settings.sys.platform", "darwin"), patch("frametrace.settings.subprocess.run") as run:
            for raw, expected in (('(\n    "zh-Hans-CN",\n    "en-US"\n)', "zh"), ('("zh-Hant-TW")', "zh"),
                                  ('(zh, en)', "zh"), ('("en-US", "zh-Hans")', "en"),
                                  ('("ja-JP", "zh-Hant")', "en"), ('()', "en"), ('broken', "en")):
                with self.subTest(raw=raw):
                    run.return_value.stdout = raw
                    self.assertEqual(system_language(), expected)
            self.assertEqual(run.call_args.args[0], ["/usr/bin/defaults", "read", "-g", "AppleLanguages"])
            for error in (FileNotFoundError(), subprocess.TimeoutExpired("defaults", 1.5)):
                run.side_effect = error
                self.assertEqual(system_language(), "en")


class LanguageSettingsTests(unittest.TestCase):
    def setUp(self):
        self.data = Path(self.enterContext(workspace_temp("language-")))
        self.path = self.data / "settings.json"
        self.detect = self.enterContext(patch("frametrace.settings.system_language", return_value="zh"))

    def test_system_default_is_not_a_manual_choice(self):
        with serving(self.data) as app:
            initial = request(app, "GET", "/api/settings")
            self.assertEqual(initial["system_language"], "zh")
            self.assertNotIn("language", initial["defaults"])
            self.assertNotIn("language", initial["settings"])
            self.assertFalse(self.path.exists())
            request(app, "PATCH", "/api/settings", {"glow_enabled": False})
            self.detect.assert_called_once()
            self.assertNotIn("language", json.loads(self.path.read_text("utf-8")))
        self.detect.return_value = "en"
        with serving(self.data) as app:
            next_launch = request(app, "GET", "/api/settings")
            self.assertEqual(next_launch["system_language"], "en")
            self.assertNotIn("language", next_launch["settings"])
            self.assertFalse(next_launch["settings"]["glow_enabled"])

    def test_upgrade_only_imports_once_and_preserves_other_preferences(self):
        original = b'{"download_quality":"480p","download_format":"original","glow_enabled":false}'
        self.path.write_bytes(original)
        with serving(self.data) as app:
            before = request(app, "GET", "/api/settings")
            self.assertEqual(self.path.read_bytes(), original)
            saved = request(app, "PATCH", "/api/settings", {"migrate_language": "en"})
            self.assertEqual(saved["settings"], {**before["settings"], "language": "en"})
            disk = json.loads(self.path.read_text("utf-8"))
            self.assertEqual(disk["language"], "en")
            self.assertNotIn("migrate_language", disk)
            self.assertNotIn("system_language", disk)
            stale = request(app, "PATCH", "/api/settings", {"migrate_language": "zh"})
            self.assertEqual(stale, saved)
            self.assertEqual(request(app, "PATCH", "/api/settings", before["defaults"])["settings"],
                             {**before["defaults"], "language": "en"})

    def test_manual_choice_survives_restart_and_is_scoped_to_the_data_directory(self):
        with serving(self.data) as app:
            request(app, "PATCH", "/api/settings", {"migrate_language": "en"})
            request(app, "PATCH", "/api/settings", {"language": "zh"})
        self.detect.return_value = "en"
        # Each serving() starts a new server on an OS-assigned loopback port.
        with serving(self.data) as restarted, serving(self.data / "other") as other:
            restored = request(restarted, "GET", "/api/settings")
            self.assertEqual(restored["system_language"], "en")
            self.assertEqual(restored["settings"]["language"], "zh")
            self.assertNotIn("language", request(other, "GET", "/api/settings")["settings"])
            request(other, "PATCH", "/api/settings", {"language": "en"})
            self.assertEqual(request(restarted, "GET", "/api/settings"), restored)

    def test_unreadable_preferences_fall_back_only_for_implicit_report_language(self):
        damaged = b'{"language":'
        self.path.write_bytes(damaged)
        self.detect.return_value = "en"
        with serving(self.data) as app:
            for route, manager in (("analyze", app.pipeline), ("reports", app.analyzer)):
                with self.subTest(route=route), patch.object(manager, "start", return_value={}) as start:
                    endpoint = f"/api/library/1/{route}"
                    request(app, "POST", endpoint, {}, 202)
                    start.assert_called_once_with(1, report_language="en")
                    start.reset_mock()
                    with patch.object(app.settings, "language", side_effect=AssertionError):
                        request(app, "POST", endpoint, {"report_language": "zh"}, 202)
                    start.assert_called_once_with(1, report_language="zh")
            error = request(app, "GET", "/api/settings", expected=503)
            self.assertEqual(error["error"]["code"], "settings_unavailable")
            self.assertEqual(self.path.read_bytes(), damaged)

    def test_concurrent_migration_cannot_overwrite_manual_selection(self):
        with serving(self.data) as app, ThreadPoolExecutor(max_workers=2) as pool:
            ready = threading.Barrier(2, timeout=5)

            def save(body):
                ready.wait()
                return request(app, "PATCH", "/api/settings", body)

            list(pool.map(save, [{"language": "en"}, {"migrate_language": "zh"}]))
            self.assertEqual(request(app, "GET", "/api/settings")["settings"]["language"], "en")
            self.assertEqual(json.loads(self.path.read_text("utf-8"))["language"], "en")

    def test_invalid_and_mixed_migrations_never_mutate_settings(self):
        with serving(self.data) as app:
            request(app, "PATCH", "/api/settings", {"language": "zh"})
            before = self.path.read_bytes()
            invalid = [{key: value} for key in ("language", "migrate_language")
                       for value in (None, False, 1, [], {}, "", "zh-Hans", "EN", "fr")]
            invalid += [{"system_language": "en"}, {"migrate_language": "en", "language": "zh"},
                        {"migrate_language": "zh", "glow_enabled": False}]
            for body in invalid:
                with self.subTest(body=body):
                    request(app, "PATCH", "/api/settings", body, 400)
                    self.assertEqual(self.path.read_bytes(), before)
