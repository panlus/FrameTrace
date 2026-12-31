from tests.stream_fixture import StreamFixture
import json
import subprocess
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from frametrace.downloads import DownloadManager
from frametrace.storage import LibraryStore
from frametrace.sources import SOURCES, SourceError
from frametrace.tools import Resolver
from tests.helpers import video, workspace_temp


class ExtractionTests(unittest.TestCase):
    def test_real_metadata_mapping_and_shell_free_invocation(self):
        metadata = {"title": "真实提取标题", "webpage_url": video()["url"], "uploader": "Creator", "duration": 42.5,
                    "thumbnail": "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg"}
        result = subprocess.CompletedProcess([], 0, json.dumps(metadata), "")
        with patch("frametrace.tools.subprocess.run", return_value=result) as run:
            data = Resolver("mock-yt-dlp").discover(video()["url"], "youtube")
        self.assertEqual(data["status"], "resolved")
        self.assertEqual(data["items"][0]["title"], "真实提取标题")
        self.assertTrue(data["items"][0]["verified"])
        self.assertEqual(data["items"][0]["duration"], 42.5)
        args = run.call_args.args[0]
        self.assertIsInstance(args, list)
        self.assertIn("--ignore-config", args)
        self.assertIn("--no-cache-dir", args)
        self.assertEqual(args[-2:], ["--", video()["url"]])
        self.assertFalse(run.call_args.kwargs.get("shell", False))
        self.assertGreater(run.call_args.kwargs["timeout"], 0)

    def test_bad_json_and_timeout_keep_only_unverified_link(self):
        bad_outputs = [subprocess.CompletedProcess([], 0, "not JSON", ""),
                       subprocess.TimeoutExpired("mock-yt-dlp", 40)]
        for output in bad_outputs:
            with self.subTest(output=type(output).__name__):
                options = {"side_effect": output} if isinstance(output, Exception) else {"return_value": output}
                with patch("frametrace.tools.subprocess.run", **options):
                    data = Resolver("mock-yt-dlp").discover(video()["url"], "youtube")
                self.assertEqual(data["status"], "unverified")
                self.assertFalse(data["items"][0]["verified"])
                self.assertIsNone(data["items"][0]["thumbnail_url"])
                self.assertTrue(data["message"])

    def test_keywords_never_invoke_extractor_or_platform_requests(self):
        with patch("frametrace.tools.subprocess.run") as run, patch.object(Resolver, "resolve") as resolve:
            for tool in (None, "mock-yt-dlp"):
                resolver = Resolver(tool)
                for source in SOURCES:
                    for query in ("camera lighting", "镜头", "ytsearch8:camera", "bilisearch8:TD", "  ", "x" * 4097):
                        with self.subTest(tool=tool, source=source, query=query[:20]), self.assertRaises(SourceError):
                            resolver.discover(query, source)
            run.assert_not_called()
            resolve.assert_not_called()

    def test_failed_link_is_still_bookmarkable_without_search_fallback(self):
        url = "https://www.bilibili.com/video/BV1xx411c7mD/"
        with patch("frametrace.tools.subprocess.run", return_value=subprocess.CompletedProcess([], 1, "", "Extractor unavailable")) as run:
            data = Resolver("mock-yt-dlp").discover(url, "youtube")
        self.assertEqual(data["status"], "unverified")
        self.assertEqual(data["external_url"], url)
        self.assertEqual([item["url"] for item in data["items"]], [url])
        self.assertEqual(run.call_count, 1)
        self.assertEqual(run.call_args.args[0][-1], url)


class DownloadTaskTests(unittest.TestCase):
    def setUp(self):
        self.temp = workspace_temp("download-")
        self.directory = Path(self.temp.name) / "downloads"
        self.manager = DownloadManager(self.directory, "mock-yt-dlp")

    def tearDown(self):
        self.manager.close()
        self.temp.cleanup()

    def wait_done(self, task_id):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            task = self.manager.get(task_id)
            if task["status"] in ("completed", "failed"):
                return task
            time.sleep(0.005)
        self.fail("background task did not finish")

    def test_success_is_nonblocking_contained_and_has_no_library_side_effect(self):
        store = LibraryStore(Path(self.temp.name) / "library.db")
        legacy_id = "a" * 32
        legacy = self.directory / legacy_id / "legacy.mp4"
        legacy.parent.mkdir(parents=True)
        legacy.write_bytes(b"legacy fixture")
        store.record_download(video()["url"], legacy_id, [legacy_id + "/legacy.mp4"])
        entered, release = threading.Event(), threading.Event()
        recorded = {}

        class FakeProcess(StreamFixture):
            returncode = None

            def __init__(self, args, **kwargs):
                recorded["args"], recorded["kwargs"] = args, kwargs
                recorded["target"] = Path(args[args.index("--paths") + 1])

            def output_fixture(self, timeout=None):
                recorded["timeout"] = timeout
                entered.set()
                release.wait(3)
                (recorded["target"] / "test-video.mp4").write_bytes(b"mock video bytes")
                self.returncode = 0
                return "FRAMETRACE_FINAL:" + json.dumps({"filepath": str(recorded["target"] / "test-video.mp4"),
                    "vcodec": "avc1", "acodec": "mp4a"}), ""

            def poll(self):
                return self.returncode


        with (patch("frametrace.downloads.subprocess.Popen", side_effect=FakeProcess),
              patch("frametrace.downloads._probe_av", return_value=True)):
            task = self.manager.start(video()["url"])
            try:
                self.assertTrue(entered.wait(3))
                self.assertEqual(self.manager.get(task["id"])["status"], "running")
                # Resolve the live directory before the worker can remove it on Windows.
                staging = self.directory.parent / ".frametrace-download-staging"
                self.assertTrue(recorded["target"].resolve().is_relative_to(staging.resolve()))
            finally:
                release.set()
            completed = self.wait_done(task["id"])
        self.assertEqual(completed["status"], "completed")
        self.assertEqual(completed["bytes"], len(b"mock video bytes"))
        self.assertEqual(len(completed["files"]), 1)
        self.assertTrue(recorded["target"].is_absolute())
        self.assertEqual(recorded["target"], staging / task["id"])
        self.assertFalse(recorded["target"].is_relative_to(self.directory))
        self.assertEqual(Path(completed["files"][0]).name, completed["files"][0])
        self.assertTrue((self.directory / completed["files"][0]).is_file())
        self.assertEqual(store.get_download(video()["url"])["files"], [legacy_id + "/legacy.mp4"])
        self.assertEqual(legacy.read_bytes(), b"legacy fixture")
        self.assertEqual(recorded["args"][-2:], ["--", video()["url"]])
        self.assertFalse(recorded["kwargs"].get("shell", False))
        self.assertGreater(recorded["timeout"], 0)
        self.assertEqual(store.list()["total"], 0)

    def test_exit_zero_without_file_is_failed(self):
        class EmptyProcess(StreamFixture):
            returncode = 0

            def output_fixture(self, timeout=None):
                return "", ""

            def poll(self):
                return self.returncode


        with patch("frametrace.downloads.subprocess.Popen", return_value=EmptyProcess()):
            task = self.manager.start(video()["url"])
            completed = self.wait_done(task["id"])
        self.assertEqual(completed["status"], "failed")
        self.assertEqual(completed["files"], [])

    def test_timeout_is_reported_and_does_not_claim_completed(self):
        class TimeoutProcess(StreamFixture):
            returncode = None
            killed = False

            def output_fixture(self, timeout=None):
                if not self.killed:
                    raise subprocess.TimeoutExpired("mock-yt-dlp", timeout)
                return "", ""

            def kill(self):
                self.killed = True
                self.returncode = -1

            def poll(self):
                return self.returncode


        process = TimeoutProcess()
        import itertools
        self.manager._clock = lambda ticks=itertools.count(0, 181): next(ticks)
        with patch("frametrace.downloads.subprocess.Popen", return_value=process):
            task = self.manager.start(video()["url"])
            completed = self.wait_done(task["id"])
        self.assertEqual(completed["status"], "failed")
        self.assertIn("180", completed["message"])
        self.assertEqual(completed["files"], [])
        self.assertTrue(process.killed)

    def test_close_terminates_owned_process_and_rejects_new_task(self):
        entered, released = threading.Event(), threading.Event()

        class RunningProcess(StreamFixture):
            returncode = None
            terminated = False

            def output_fixture(self, timeout=None):
                entered.set()
                released.wait(3)
                return "", ""

            def poll(self):
                return self.returncode

            def terminate(self):
                self.terminated = True
                self.returncode = -15
                released.set()


        process = RunningProcess()
        with patch("frametrace.downloads.subprocess.Popen", return_value=process):
            task = self.manager.start(video()["url"])
            self.assertTrue(entered.wait(3))
            self.manager.close()
            self.assertTrue(process.terminated)
            deadline = time.monotonic() + 3
            while self.manager._processes and time.monotonic() < deadline:
                time.sleep(0.005)
        self.assertFalse(self.manager._processes)
        self.assertEqual(self.manager.get(task["id"])["status"], "failed")
        with self.assertRaises(RuntimeError):
            self.manager.start(video()["url"])


if __name__ == "__main__":
    unittest.main()
