from tests.stream_fixture import StreamFixture
import json
import sqlite3
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from frametrace.downloads import DownloadManager
from frametrace.storage import LibraryStore
from tests.helpers import video, workspace_temp


class DownloadPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = workspace_temp("persistent-download-")
        self.root = Path(self.temp.name)
        self.directory = self.root / "downloads"
        self.store = LibraryStore(self.root / "library.db")
        self.manager = DownloadManager(self.directory, "mock-yt-dlp", self.store)

    def tearDown(self):
        self.manager.close()
        self.temp.cleanup()

    def download(self, code=0, filename="video.mp4", content=b"verified fixture bytes"):
        class FakeProcess(StreamFixture):
            returncode = code

            def __init__(self, args, **kwargs):
                self.target = Path(args[args.index("--paths") + 1])

            def output_fixture(self, timeout=None):
                if filename is not None:
                    (self.target / filename).write_bytes(content)
                return "FRAMETRACE_FINAL:" + json.dumps({"filepath": str(self.target / (filename or "missing.mp4")),
                    "vcodec": "avc1", "acodec": "mp4a"}), "fixture extractor failure"

            def poll(self):
                return self.returncode


        with (patch("frametrace.downloads.subprocess.Popen", side_effect=FakeProcess),
              patch("frametrace.downloads._probe_av", return_value=True)):
            task = self.manager.start("https://youtu.be/dQw4w9WgXcQ")
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                result = self.manager.get(task["id"])
                if result["status"] in ("completed", "failed"):
                    return result
                time.sleep(0.005)
        self.fail("download did not finish")

    def test_verified_success_persists_without_bookmark_and_attaches_when_saved_later(self):
        task = self.download()
        self.assertEqual(task["status"], "completed")
        self.assertEqual(self.store.list()["total"], 0)
        self.manager.close()
        reopened = LibraryStore(self.store.db_path)
        manager = DownloadManager(self.directory, None, reopened)
        try:
            self.assertEqual(manager.get(task["id"])["status"], "completed")
            self.assertEqual(len(manager.list()), 1)
            self.assertEqual(reopened.get_download(video()["url"])["id"], task["id"])
            item, _ = reopened.save(video())
            self.assertTrue(item["downloaded"])
            self.assertEqual(item["download"]["files"], ["视频 " + task["id"][:12] + " - 作者未知.mp4"])
            self.assertFalse(item["report_available"])
            self.assertTrue(item["download"]["completed_at"])
        finally:
            manager.close()

    def test_missing_file_revokes_status_current_process_and_after_restart(self):
        task = self.download()
        item, _ = self.store.save(video())
        (self.directory / task["files"][0]).unlink()
        self.assertFalse(self.store.get(item["id"])["downloaded"])
        self.assertEqual(self.manager.get(task["id"])["status"], "missing")
        self.assertEqual(self.manager.list()[0]["files"], [])
        self.assertEqual(LibraryStore(self.store.db_path).list_downloads(), [])

    def test_zero_size_or_missing_or_partial_file_never_persists(self):
        for filename, content in [(None, b""), ("empty.mp4", b""), ("partial.mp4.part", b"partial"), ("partial.TMP", b"partial")]:
            with self.subTest(filename=filename):
                self.assertEqual(self.download(filename=filename, content=content)["status"], "failed")
                self.assertEqual(self.store.list_downloads(), [])
        self.assertEqual(self.store.list()["total"], 0)

    def test_nonzero_exit_even_with_file_never_persists(self):
        self.assertEqual(self.download(code=1)["status"], "failed")
        self.assertEqual(self.store.list_downloads(), [])

    def test_running_task_does_not_write_record(self):
        entered, release = threading.Event(), threading.Event()

        class BlockingProcess(StreamFixture):
            returncode = 0

            def output_fixture(self, timeout=None):
                entered.set()
                release.wait(3)
                return "", ""

            def poll(self):
                return 0


        with patch("frametrace.downloads.subprocess.Popen", return_value=BlockingProcess()):
            task = self.manager.start(video()["url"])
            try:
                self.assertTrue(entered.wait(3))
                self.assertEqual(self.manager.get(task["id"])["status"], "running")
                self.assertEqual(self.store.list_downloads(), [])
                self.assertEqual(self.store.list()["total"], 0)
            finally:
                release.set()
                self.manager.close()

    def test_record_rejects_traversal_absolute_and_other_task_paths(self):
        task_id = "a" * 32
        target = self.directory / task_id
        target.mkdir(parents=True)
        (target / "file.mp4").write_bytes(b"bytes")
        invalid = [["../file.mp4"], [str(target / "file.mp4")], [task_id + "/../file.mp4"],
                   ["b" * 32 + "/file.mp4"], [task_id + "/file.mp4:stream"], [], [task_id + "/missing.mp4"]]
        for files in invalid:
            with self.subTest(files=files), self.assertRaises(ValueError):
                self.store.record_download(video()["url"], task_id, files)
        self.assertEqual(self.store.list_downloads(), [])
        good = self.store.record_download(video()["url"], task_id, [task_id + "/file.mp4"])
        self.assertEqual(good["bytes"], 5)

    def test_forged_or_corrupt_record_is_not_exposed_as_downloaded(self):
        db = sqlite3.connect(self.store.db_path)
        try:
            for files in ['not json', json.dumps(["../outside.mp4"]), json.dumps(["a" * 32 + "/missing.mp4"])]:
                db.execute("INSERT OR REPLACE INTO download_records VALUES(?,?,?,?)", (video()["url"], "a" * 32, files, "timestamp"))
                db.commit()
                self.assertIsNone(self.store.get_download(video()["url"]))
        finally:
            db.close()

    def test_recorded_empty_file_is_not_verified_on_next_query(self):
        task = self.download()
        (self.directory / task["files"][0]).write_bytes(b"")
        self.assertIsNone(self.store.get_download(video()["url"]))
        self.assertEqual(self.manager.get(task["id"])["status"], "missing")

    def test_download_directory_mismatch_is_rejected(self):
        with self.assertRaises(ValueError):
            DownloadManager(self.root / "other", None, self.store)
