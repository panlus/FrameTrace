"""Offline v0.3 settings and card folder-assignment API regressions."""
import http.client
import json
import os
import stat
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from frametrace.settings import SettingsError, SettingsStore, windows_directory
from server import WORKSPACE, create_server
from tests.helpers import video, workspace_temp


class SettingsStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = workspace_temp("settings-")
        self.directory = Path(self.temp.name)
        self.store = SettingsStore(self.directory, WORKSPACE)

    def tearDown(self):
        self.temp.cleanup()

    def test_defaults_read_does_not_create_file_or_output_directories(self):
        result = self.store.get()
        self.assertEqual(result["settings"], result["defaults"])
        self.assertTrue(result["settings"]["glow_enabled"])
        self.assertFalse(result["settings"]["reduced_motion"])
        self.assertEqual(result["settings"]["download_quality"], "best")
        self.assertEqual(result["settings"]["download_format"], "editing_mp4")
        self.assertEqual(result["settings"]["subtitle_mode"], "none")
        self.assertEqual(result["settings"]["download_directory"], str(self.directory / "downloads"))
        self.assertEqual(result["settings"]["report_directory"], str(self.directory / "reports"))
        self.assertTrue(result["capabilities"]["custom_output_paths"])
        self.assertTrue(result["capabilities"]["download_preferences"])
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_persistence_partial_update_and_reset_defaults(self):
        self.store.update({"glow_enabled": False, "download_quality": "1080p", "subtitle_languages": "zh-Hans, en, en"})
        changed = SettingsStore(self.directory, WORKSPACE).get()["settings"]
        self.assertFalse(changed["glow_enabled"])
        self.assertEqual(changed["download_quality"], "1080p")
        self.assertEqual(changed["subtitle_languages"], "zh-Hans,en")
        self.store.update({"reduced_motion": True})
        self.assertEqual(self.store.get()["settings"]["download_quality"], "1080p")
        self.store.update(self.store.defaults)
        self.assertEqual(self.store.get()["settings"], self.store.defaults)

    def test_existing_settings_gain_format_without_rewriting_preferences(self):
        old = b'{"download_quality":"480p","glow_enabled":false}'
        self.store.path.write_bytes(old)
        settings = self.store.get()["settings"]
        self.assertEqual((settings["download_quality"], settings["download_format"]), ("480p", "editing_mp4"))
        self.assertEqual(self.store.path.read_bytes(), old)
        self.store.update({"download_format": "original"})
        reloaded = SettingsStore(self.directory, WORKSPACE).get()["settings"]
        self.assertEqual(reloaded, {**settings, "download_format": "original"})

    def test_custom_paths_are_strings_only_and_never_opened(self):
        changed = self.store.update({"download_directory": "z:/Future Outputs/视频/", "report_directory": "Y:\\Research & Reports"})
        self.assertEqual(changed["settings"]["download_directory"], "Z:\\Future Outputs\\视频")
        self.assertEqual(changed["settings"]["report_directory"], "Y:\\Research & Reports")
        self.assertEqual([p.name for p in self.directory.iterdir()], ["settings.json"])
        self.assertEqual(SettingsStore(self.directory, WORKSPACE).get()["settings"], changed["settings"])

    def test_invalid_windows_paths_rejected_without_mutation(self):
        self.store.update({"glow_enabled": False})
        before = self.store.path.read_bytes()
        invalid = [None, 5, [], "", "relative", "C:relative", "\\folder", "\\\\server\\share", "\\\\?\\C:\\folder",
                   "C:\\a\\..\\b", "C:\\a\\.\\b", "C:\\a\\\\b", "C:\\a:stream", "C:\\NUL.txt", "C:\\CON .txt", "C:\\COM1", "C:\\lpt².txt",
                   "C:\\bad.", "C:\\bad ", "C:\\a*", "C:\\a?", "C:\\a|b", 'C:\\a"b', "C:\\bad\nname", "C:\\bad\x00name", "C:\\" + "x" * 1024]
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.store.update({"download_directory": value})
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertEqual(windows_directory("c:/"), "C:\\")

    def test_invalid_fields_types_and_cli_like_values_rejected(self):
        invalid = [{"unknown": True}, {"glow_enabled": 1}, {"reduced_motion": "false"},
                   {"download_quality": "--exec calc"}, {"download_quality": []},
                   {"download_format": "mp4"}, {"download_format": None}, {"download_format": ["original"]},
                   {"subtitle_mode": "translated"}, {"subtitle_mode": {}},
                   {"subtitle_languages": "en,--exec"}, {"subtitle_languages": "zh.*"},
                   {"subtitle_languages": "en,,zh"}, {"subtitle_languages": None},
                   {"report_directory": "C:\\bad\\..", "glow_enabled": False}]
        for values in invalid:
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.store.update(values)
        self.assertFalse(self.store.path.exists())

    def test_transient_windows_replace_denial_retries_and_preserves_prior_settings(self):
        denied = PermissionError("busy")
        denied.winerror = 5
        replace = os.replace
        with patch("frametrace.settings.os.replace") as move:
            def briefly_busy(src, dst):
                if move.call_count == 1:
                    raise denied
                return replace(src, dst)
            move.side_effect = briefly_busy
            self.store.update({"glow_enabled": False})
            self.assertEqual(move.call_count, 2)
        self.assertFalse(self.store.get()["settings"]["glow_enabled"])
        before = self.store.path.read_bytes()
        with patch("frametrace.settings.os.replace", side_effect=denied) as move:
            with self.assertRaises(SettingsError):
                self.store.update({"glow_enabled": True})
            self.assertEqual(move.call_count, 3)
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertEqual(list(self.directory.iterdir()), [self.store.path])

    def test_atomic_replace_failure_retains_previous_valid_file(self):
        self.store.update({"glow_enabled": False})
        before = self.store.path.read_bytes()
        with patch("frametrace.settings.os.replace", side_effect=OSError("test write failure")):
            with self.assertRaises(SettingsError):
                self.store.update({"glow_enabled": True})
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertEqual([p.name for p in self.directory.iterdir()], ["settings.json"])

    def test_corrupt_or_oversized_file_is_not_silently_replaced(self):
        for payload in (b"{broken", b"[]", b'{"glow_enabled": 4}', b" " * 16385):
            with self.subTest(payload=payload[:30]):
                self.store.path.write_bytes(payload)
                with self.assertRaises(SettingsError):
                    self.store.get()
                with self.assertRaises(SettingsError):
                    self.store.update({"glow_enabled": True})
                self.assertEqual(self.store.path.read_bytes(), payload)

    def test_concurrent_partial_patches_preserve_both_preferences(self):
        with ThreadPoolExecutor(max_workers=2) as executor:
            list(executor.map(self.store.update, [{"glow_enabled": False}, {"reduced_motion": True}]))
        changed = self.store.get()["settings"]
        self.assertFalse(changed["glow_enabled"])
        self.assertTrue(changed["reduced_motion"])

    def test_reparse_and_hard_link_targets_are_rejected_before_open(self):
        self.store.update({"glow_enabled": False})
        original_lstat = Path.lstat
        for info in (SimpleNamespace(st_mode=stat.S_IFREG, st_nlink=1, st_file_attributes=0x400),
                     SimpleNamespace(st_mode=stat.S_IFREG, st_nlink=2, st_file_attributes=0)):
            def lstat(path, *args, **kwargs):
                return info if path == self.store.path else original_lstat(path, *args, **kwargs)
            with self.subTest(info=info), patch.object(Path, "lstat", lstat):
                with self.assertRaises(SettingsError):
                    self.store.get()
                with self.assertRaises(SettingsError):
                    self.store.update({"glow_enabled": True})
        self.assertFalse(self.store.get()["settings"]["glow_enabled"])


class SettingsApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = workspace_temp("settings-api-")
        self.directory = Path(self.temp.name)
        self.server = create_server(port=0, data_dir=self.directory, tool_path=None)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.temp.cleanup()

    def request(self, method, path, body=None, headers=None):
        request_headers = dict(headers or {})
        payload = None
        if body is not None:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            request_headers["Content-Type"] = "application/json"
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            connection.request(method, path, payload, request_headers)
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def test_format_and_quality_update_independently(self):
        manager = self.server.downloads
        self.assertEqual(manager.download_format, "editing_mp4")
        for key, value in (("download_format", "original"), ("download_quality", "720p")):
            self.assertEqual(self.request("PATCH", "/api/settings", {key: value})[0], 200)
        self.assertEqual((manager.download_format, manager.quality), ("original", "720p"))
        self.assertEqual(self.request("PATCH", "/api/settings", {"download_format": "fake"})[0], 400)
        self.assertEqual((manager.download_format, manager.quality), ("original", "720p"))

    def test_settings_get_patch_roundtrip_and_no_catalog_side_effects(self):
        status, initial = self.request("GET", "/api/settings")
        self.assertEqual(status, 200)
        self.assertFalse((self.directory / "settings.json").exists())
        status, changed = self.request("PATCH", "/api/settings", {"glow_enabled": False, "reduced_motion": True, "download_quality": "720p", "subtitle_mode": "original"})
        self.assertEqual(status, 200)
        self.assertFalse(changed["settings"]["glow_enabled"])
        self.assertTrue(changed["settings"]["reduced_motion"])
        self.assertEqual(self.request("GET", "/api/settings")[1], changed)
        self.assertEqual(SettingsStore(self.directory, WORKSPACE).get(), changed)
        self.assertEqual(self.request("GET", "/api/library")[1]["total"], 0)
        self.assertEqual(self.request("GET", "/api/downloads")[1]["tasks"], [])
        self.assertFalse((self.directory / "reports").exists())
        self.assertEqual(self.request("PATCH", "/api/settings", initial["defaults"])[1]["settings"], initial["settings"])

    def test_settings_api_rejects_invalid_and_cross_origin_patches(self):
        before = self.request("GET", "/api/settings")[1]
        for patch_data in ({"glow_enabled": "yes"}, {"unknown": 1}, {"report_directory": "..\\outside"}, []):
            with self.subTest(patch_data=patch_data):
                status, data = self.request("PATCH", "/api/settings", patch_data)
                self.assertEqual(status, 400)
                self.assertIn("error", data)
        self.assertEqual(self.request("PATCH", "/api/settings", {"glow_enabled": False}, {"Origin": "https://invalid.example"})[0], 403)
        self.assertEqual(self.request("GET", "/api/settings")[1], before)
        self.assertFalse((self.directory / "settings.json").exists())

    def test_settings_corruption_has_actionable_service_error(self):
        (self.directory / "settings.json").write_text("broken", encoding="utf-8")
        status, data = self.request("GET", "/api/settings")
        self.assertEqual(status, 503)
        self.assertEqual(data["error"]["code"], "settings_unavailable")
        self.assertEqual((self.directory / "settings.json").read_text(encoding="utf-8"), "broken")

    def test_unclassified_card_assign_then_clear_preserves_metadata_and_counts(self):
        folder = self.request("POST", "/api/folders", {"name": "视觉参考"})[1]["folder"]["id"]
        first = self.request("POST", "/api/library", video(notes="01:24 保留笔记", tags=["保留标签"]))[1]["item"]
        second = self.request("POST", "/api/library", video("https://www.youtube.com/watch?v=abcdefghijk", title="另一个未分类收藏"))[1]["item"]
        status, moved = self.request("PATCH", f'/api/library/{first["id"]}', {"folder_id": folder})
        self.assertEqual(status, 200)
        self.assertEqual(moved["item"]["folder_id"], folder)
        self.assertEqual(moved["item"]["notes"], first["notes"])
        self.assertEqual(moved["item"]["tags"], first["tags"])
        self.assertEqual([item["id"] for item in self.request("GET", "/api/library?folder=unclassified")[1]["items"]], [second["id"]])
        self.assertEqual(self.request("GET", f"/api/library?folder={folder}&source=youtube")[1]["filtered"], 1)
        counts = self.request("GET", "/api/folders")[1]
        self.assertEqual(counts["unclassified"], 1)
        self.assertEqual(counts["items"][0]["count"], 1)
        self.assertEqual(self.request("PATCH", f'/api/library/{first["id"]}', {"folder_id": None})[0], 200)
        self.assertEqual(self.request("GET", "/api/library?folder=unclassified")[1]["filtered"], 2)
        self.assertEqual(self.request("GET", "/api/folders")[1]["items"][0]["count"], 0)


if __name__ == "__main__":
    unittest.main()
