"""v1.1 regression tests: custom download directory, single-source reconnect, and Relink Media."""
from __future__ import annotations

import io
import json
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch

from frametrace.downloads import DownloadManager, RESULT_PREFIX
from frametrace.storage import LibraryStore
from tests.helpers import video, workspace_temp
from tests.smoke_v09 import request, serving


class CustomDownloadDirAndRelinkTests(unittest.TestCase):
    def test_switch_directory_marks_unmoved_as_missing_and_auto_reconnects_on_move(self):
        with workspace_temp("v11-switch-") as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            custom_dir = root / "custom-videos"
            custom_dir.mkdir(parents=True, exist_ok=True)
            with serving(data_dir) as owned:
                bm, _ = owned.store.save(video(title="MoveTest", author="Panlus"))
                task_id = "a" * 32
                old_file = owned.store.download_directory / "MoveTest - Panlus.mp4"
                old_file.parent.mkdir(parents=True, exist_ok=True)
                old_file.write_bytes(b"fake-mp4-payload-123")
                owned.store.record_download(bm["url"], task_id, ["MoveTest - Panlus.mp4"])

                # Before switching: downloaded in default data/downloads
                before = request(owned, "GET", f"/api/library/{bm['id']}")["item"]
                self.assertTrue(before["downloaded"])
                self.assertIsNone(before["missing_download"])

                # Switch active download_directory via PATCH /api/settings
                patched = request(owned, "PATCH", "/api/settings", {"download_directory": str(custom_dir)})
                self.assertTrue(patched["capabilities"]["custom_output_paths"])
                self.assertEqual(owned.store.download_directory, custom_dir.resolve())
                self.assertEqual(owned.downloads.directory, custom_dir.resolve())

                # Single active directory rule: unmoved file in old dir is immediately marked missing_download
                after_switch = request(owned, "GET", f"/api/library/{bm['id']}")["item"]
                self.assertFalse(after_switch["downloaded"])
                self.assertIsNone(after_switch["download"])
                self.assertIsNotNone(after_switch["missing_download"])
                self.assertEqual(after_switch["missing_download"]["files"], ["MoveTest - Panlus.mp4"])
                self.assertEqual(after_switch["missing_download"]["directory"], str(custom_dir.resolve()))
                self.assertIsNone(owned.store.get_download(bm["url"]))

                # Move old file into new download_directory -> automatic reconnect with zero clicks!
                moved_file = custom_dir / "MoveTest - Panlus.mp4"
                shutil.move(str(old_file), str(moved_file))
                reconnected = request(owned, "GET", f"/api/library/{bm['id']}")["item"]
                self.assertTrue(reconnected["downloaded"])
                self.assertIsNone(reconnected["missing_download"])
                self.assertEqual(reconnected["download"]["directory"], str(custom_dir.resolve()))
                self.assertFalse(reconnected["download"]["relinked"])

                with patch("server.os.startfile", create=True) as start, patch("server.sys.platform", "win32"):
                    self.assertEqual(request(owned, "POST", f"/api/downloads/{task_id}/open-file", {}), {"ok": True})
                    self.assertEqual(start.call_args.args, (str(moved_file.resolve()),))
                    self.assertEqual(request(owned, "POST", f"/api/downloads/{task_id}/open-folder", {}), {"ok": True})
                    self.assertEqual(start.call_args.args, (str(custom_dir.resolve()),))

            # Restart server -> persisted custom download_directory loads immediately on startup
            with serving(data_dir) as restarted:
                self.assertEqual(restarted.store.download_directory, custom_dir.resolve())
                self.assertEqual(restarted.downloads.directory, custom_dir.resolve())
                item = request(restarted, "GET", f"/api/library/{bm['id']}")["item"]
                self.assertTrue(item["downloaded"])
                self.assertEqual(item["download"]["directory"], str(custom_dir.resolve()))

    def test_relink_external_file_usb_unplug_and_recovery(self):
        with workspace_temp("v11-relink-") as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            usb_dir = root / "usb-drive"
            usb_dir.mkdir(parents=True, exist_ok=True)
            ext_file = usb_dir / "renamed_final_cut.mkv"
            ext_file.write_bytes(b"external-mkv-bytes")

            with serving(data_dir) as owned:
                bm, _ = owned.store.save(video(title="UsbTest", author="Director"))
                # Relink directly to external folder
                res = request(owned, "POST", f"/api/library/{bm['id']}/relink", {"path": str(ext_file)})
                item = res["item"]
                self.assertTrue(item["downloaded"])
                self.assertIsNone(item["missing_download"])
                self.assertEqual(item["download"]["files"], ["renamed_final_cut.mkv"])
                self.assertEqual(item["download"]["directory"], str(usb_dir.resolve()))
                self.assertTrue(item["download"]["relinked"])
                task_id = item["download"]["id"]

                # bookmark_download_media resolves to the relinked file for M2/M3/M4 analysis
                media_tuple = owned.store.bookmark_download_media(bm["id"])
                self.assertIsNotNone(media_tuple)
                self.assertEqual(media_tuple[2], ext_file.resolve())

                with patch("server.os.startfile", create=True) as start, patch("server.sys.platform", "win32"):
                    self.assertEqual(request(owned, "POST", f"/api/downloads/{task_id}/open-file", {}), {"ok": True})
                    self.assertEqual(start.call_args.args, (str(ext_file.resolve()),))

                # Simulate unplugging USB / moving file away -> missing_download
                backup = root / "temp_backup.mkv"
                shutil.move(str(ext_file), str(backup))
                offline = request(owned, "GET", f"/api/library/{bm['id']}")["item"]
                self.assertFalse(offline["downloaded"])
                self.assertIsNotNone(offline["missing_download"])
                self.assertTrue(offline["missing_download"]["relinked"])
                self.assertEqual(offline["missing_download"]["directory"], str(usb_dir.resolve()))

                # Plug USB back in -> automatically recovers
                shutil.move(str(backup), str(ext_file))
                online = request(owned, "GET", f"/api/library/{bm['id']}")["item"]
                self.assertTrue(online["downloaded"])
                self.assertIsNone(online["missing_download"])

                # Relinking to a file inside active download_directory clears external relink flag
                in_active = owned.store.download_directory / "local_copy.mp4"
                in_active.parent.mkdir(parents=True, exist_ok=True)
                in_active.write_bytes(b"in-active-bytes")
                res2 = request(owned, "POST", f"/api/library/{bm['id']}/relink", {"path": str(in_active)})
                self.assertTrue(res2["item"]["downloaded"])
                self.assertFalse(res2["item"]["download"]["relinked"])
                # v1.1.2 (#02): relinking to different content mints a new task_id
                self.assertNotEqual(res2["item"]["download"]["id"], task_id)

    def test_relink_and_picker_security_guards(self):
        with workspace_temp("v11-guard-") as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            bad_exe = root / "malicious.exe"
            bad_exe.write_bytes(b"MZ")
            empty_mp4 = root / "empty.mp4"
            empty_mp4.write_bytes(b"")
            good_mp4 = root / "valid.mp4"
            good_mp4.write_bytes(b"valid-bytes")

            with serving(data_dir) as owned:
                bm, _ = owned.store.save(video(title="GuardTest"))
                # Invalid relink inputs rejected with 400
                for bad_body in (
                    {"path": "relative.mp4"},
                    {"path": str(bad_exe)},
                    {"path": str(empty_mp4)},
                    {"path": str(root / "nonexistent.mp4")},
                    {"path": str(good_mp4), "extra": 1},
                    {},
                ):
                    request(owned, "POST", f"/api/library/{bm['id']}/relink", bad_body, expected=400)
                request(owned, "POST", f"/api/library/{bm['id']}/relink?foo=1", {"path": str(good_mp4)}, expected=400)
                request(owned, "POST", "/api/library/99999/relink", {"path": str(good_mp4)}, expected=404)

                # Symlink rejection
                original_symlink = Path.is_symlink
                with patch.object(Path, "is_symlink", lambda p: p == good_mp4.resolve() or original_symlink(p)):
                    request(owned, "POST", f"/api/library/{bm['id']}/relink", {"path": str(good_mp4)}, expected=400)

                # Picker routes validate input & delegate to mocked native picker
                with patch("server.sys.platform", "win32"), patch("server.pick_directory", return_value=str(root)):
                    picked_dir = request(owned, "POST", "/api/system/pick-directory", {})
                    self.assertEqual(picked_dir, {"cancelled": False, "path": str(root)})
                with patch("server.sys.platform", "win32"), patch("server.pick_media_file", return_value=None):
                    cancelled = request(owned, "POST", "/api/system/pick-media-file", {})
                    self.assertEqual(cancelled, {"cancelled": True, "path": None})
                with patch("server.sys.platform", "linux"):
                    request(owned, "POST", "/api/system/pick-directory", {}, expected=501)
                request(owned, "POST", "/api/system/pick-directory", {"unknown": 1}, expected=400)

    def test_download_manager_publishes_into_custom_directory_and_cleans_staging(self):
        with workspace_temp("v11-dlcustom-") as tmp:
            root = Path(tmp)
            default_dl = root / "data" / "downloads"
            custom_dl = root / "custom-out"
            store = LibraryStore(root / "data" / "frametrace.db", default_dl)
            manager = DownloadManager(default_dl, "fake-yt-dlp", store)

            # Switch both store & manager to custom directory
            store.set_download_directory(custom_dl)
            manager.set_directory(custom_dl)
            self.assertEqual(manager.staging, custom_dl.resolve() / ".frametrace-staging")

            class FakeProc:
                returncode = 0
                pid = 12345

                def __init__(self, target_dir: Path):
                    media = target_dir / "media.mp4"
                    media.write_bytes(b"real-video-bytes")
                    line = RESULT_PREFIX + json.dumps({
                        "filepath": str(media),
                        "vcodec": "h264",
                        "acodec": "aac",
                        "title": "Custom Dir Clip",
                        "uploader": "Tester",
                    }) + "\n"
                    self.stdout = io.StringIO(line)
                    self.stderr = io.StringIO("")

                def poll(self):
                    return 0

                def wait(self, timeout=None):
                    return 0

            def fake_popen(args, **_kwargs):
                target = Path(args[args.index("--paths") + 1])
                return FakeProc(target)

            with patch("frametrace.downloads.subprocess.Popen", side_effect=fake_popen), \
                 patch("frametrace.downloads.WindowsProcessOwner", side_effect=lambda proc: type("O", (), {"stop": lambda s: None, "close": lambda s: None})()), \
                 patch("frametrace.downloads._probe_av", return_value=True), \
                 patch("frametrace.downloads.find_ffmpeg", return_value=None):
                task = manager.start(video()["url"])
                worker = manager._workers.get(task["id"])
                if worker:
                    worker.join(timeout=5)

            finished = manager.get(task["id"])
            self.assertIsNotNone(finished)
            self.assertEqual(finished["status"], "completed")
            published_file = custom_dl / finished["files"][0]
            self.assertTrue(published_file.is_file())
            self.assertFalse((custom_dl / ".frametrace-staging").exists())
            self.assertFalse(default_dl.exists())

    def test_native_picker_ignores_shell_extension_stdout_noise_and_handles_unicode(self):
        from types import SimpleNamespace
        from frametrace import native_dialogs

        noisy_stdout = (
            "COM shell extension init ok\n"
            'FRAMETRACE_PICKER:{"path": "C:/Users/example/\\u4e0b\\u8f7d/video collection"}\n'
            "Shell extension teardown message\n"
        )
        fake_res = SimpleNamespace(returncode=0, stdout=noisy_stdout, stderr="")
        with patch("frametrace.native_dialogs.sys.platform", "win32"), \
             patch("frametrace.native_dialogs.subprocess.run", return_value=fake_res):
            chosen = native_dialogs.pick_directory()
        self.assertEqual(chosen, r"C:\Users\example\下载\video collection")

    def test_download_quality_persists_and_applies_to_ytdlp_and_cobalt(self):
        from frametrace.downloads import _cobalt_quality, _ytdlp_format

        self.assertEqual(_ytdlp_format("best", True), "bv*+ba/b")
        self.assertEqual(_ytdlp_format("1080p", True), "bv*[height<=1080]+ba/b[height<=1080]")
        self.assertEqual(_ytdlp_format("720p", False), "best[height<=720][ext=mp4]/best[height<=720]")
        self.assertEqual(_cobalt_quality("best"), "max")
        self.assertEqual(_cobalt_quality("1080p"), "1080")
        self.assertEqual(_cobalt_quality("720p"), "720")
        self.assertEqual(_cobalt_quality("480p"), "480")

        with workspace_temp("v11-quality-") as tmp:
            data_dir = Path(tmp) / "data"
            with serving(data_dir) as owned:
                self.assertEqual(owned.downloads.quality, "best")
                res = request(owned, "PATCH", "/api/settings", {"download_quality": "1080p"})
                self.assertTrue(res["capabilities"]["download_preferences"])
                self.assertEqual(owned.downloads.quality, "1080p")
            with serving(data_dir) as restarted:
                self.assertEqual(restarted.downloads.quality, "1080p")


if __name__ == "__main__":
    unittest.main()
