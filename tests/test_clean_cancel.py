"""Task-scoped cancellation, with isolated storage and no external downloads."""
import json
import os
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from frametrace.downloads import DownloadManager, RESULT_PREFIX
from frametrace.storage import LibraryStore
from tests.helpers import video, workspace_temp
from server import create_server


class CancellationTests(unittest.TestCase):
    def setUp(self):
        tmp = workspace_temp("cancel-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_cancel_before_process_registration(self):
        manager = DownloadManager(self.root / "downloads", "fixture")
        self.addCleanup(manager.close)
        entered, release = threading.Event(), threading.Event()

        def probe():
            entered.set()
            release.wait(5)

        with patch("frametrace.downloads.find_ffmpeg", side_effect=probe), patch("frametrace.downloads.subprocess.Popen") as spawn:
            task = manager.start(video()["url"])
            self.assertTrue(entered.wait(3))
            task_id = task["id"]
            worker = manager._workers[task_id]
            self.assertEqual(manager.get(task_id)["status"], "queued")
            for _ in range(2):
                self.assertEqual(manager.cancel(task_id)["status"], "cancelling")
            release.set()
            worker.join(4)
            spawn.assert_not_called()
            self.assertEqual(manager.cancel(task_id)["status"], "cancelled")
            self.assertFalse((manager.staging / task_id).exists())

    def check_publication(self, cancel_first):
        store = LibraryStore(self.root / "fixture.db")
        manager = DownloadManager(self.root / "downloads", "fixture", store)
        self.addCleanup(manager.close)
        popen = subprocess.Popen
        ready, release = threading.Event(), threading.Event()
        from frametrace.downloads import final_media, publish_media

        def finished(args, **kwargs):
            target = Path(args[args.index("--paths") + 1])
            file = target / "media.mp4"
            file.write_bytes(b"fixture")
            line = RESULT_PREFIX + json.dumps(dict(filepath=str(file), acodec="aac", vcodec="avc1"))
            return popen([sys.executable, "-c", "print(" + repr(line) + ")"], **kwargs)

        def pause(*args, **kwargs):
            ready.set()
            release.wait(5)
            return final_media(*args, **kwargs)

        publishing, finish_publish = threading.Event(), threading.Event()
        def gated_publish(*args):
            publishing.set()
            if not finish_publish.wait(5):
                raise TimeoutError("fixture publication barrier")
            return publish_media(*args)

        with (patch("frametrace.downloads.subprocess.Popen", side_effect=finished),
              patch("frametrace.downloads._probe_av", return_value=True),
              patch("frametrace.downloads.final_media", side_effect=pause),
              patch.object(manager, "_ytdlp_archive", wraps=manager._ytdlp_archive) as archive,
              patch("frametrace.downloads.publish_media", side_effect=gated_publish)):
            task_id = manager.start(video()["url"])["id"]
            self.assertTrue(ready.wait(4))
            worker = manager._workers[task_id]
            if cancel_first:
                self.assertEqual(manager.cancel(task_id)["status"], "cancelling")
                release.set()
            else:
                release.set()
                self.assertTrue(publishing.wait(4))
                started = threading.Event()
                replies = []
                def cancel_during_publication():
                    started.set()
                    replies.append(manager.cancel(task_id))
                requester = threading.Thread(target=cancel_during_publication)
                requester.start()
                self.assertTrue(started.wait(2))
                requester.join(.1)
                self.assertTrue(requester.is_alive())
                finish_publish.set()
                requester.join(3)
                self.assertEqual(replies[0]["status"], "completed")
            worker.join(4)
            task = manager.cancel(task_id)
            self.assertEqual(task["status"], "cancelled" if cancel_first else "completed")
            self.assertEqual(len(task["files"]), 0 if cancel_first else 1)
            self.assertFalse((manager.staging / task_id).exists())
            if cancel_first:
                archive.assert_not_called()
            else:
                archive.assert_called_once()
                file = manager.directory / task["files"][0]
                self.assertEqual(file.read_bytes(), b"fixture")
                file.rename(self.root / "moved.mp4")
                self.assertEqual(manager.cancel(task_id), manager.get(task_id))
                self.assertEqual(manager.cancel(task_id)["status"], "missing")

    def test_cancel_before_publication(self):
        self.check_publication(True)

    def test_cancel_after_publication(self):
        self.check_publication(False)

    @unittest.skipUnless(os.name == "nt", "requires Win32 job handles")
    def test_http_cancel_stops_owned_parent_and_child_only(self):
        import _winapi
        server = create_server(0, self.root, tool_path="fixture")
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        unknown = "0" * 32
        endpoint = f"http://127.0.0.1:{server.server_port}/api/downloads/{unknown}/cancel"
        with self.assertRaises(HTTPError) as caught:
            urlopen(Request(endpoint, data=b"{}", headers={"Content-Type": "application/json"}), timeout=3)
        self.assertEqual(caught.exception.code, 404)
        caught.exception.close()
        manager = server.downloads
        popen = subprocess.Popen
        parents = {}
        script = self.root / "family.py"
        script.write_text(
            "import subprocess,sys,time,pathlib\n"
            "target=pathlib.Path(sys.argv[1])\n"
            "while not (target/'assigned').exists(): time.sleep(.01)\n"
            "child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)'])\n"
            "(target/'media.part').write_text(str(child.pid))\n"
            "child.wait()\n", encoding="utf-8")

        def family(args, **kwargs):
            target = Path(args[args.index("--paths") + 1])
            parent = popen([sys.executable, str(script), str(target)], **kwargs)
            parents[target.name] = parent
            return parent

        with patch("frametrace.downloads.subprocess.Popen", side_effect=family):
            ids = []
            children = []
            for _ in range(2):
                task_id = manager.start(video()["url"])["id"]
                ids.append(task_id)
                deadline = time.monotonic() + 5
                while task_id not in manager._processes and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertIsNotNone(manager._processes[task_id]._frametrace_owner.handle)
                (manager.staging / task_id / "assigned").touch()
                pid_file = manager.staging / task_id / "media.part"
                deadline = time.monotonic() + 5
                while (not pid_file.exists() or not pid_file.stat().st_size) and time.monotonic() < deadline:
                    time.sleep(.02)
                self.assertTrue(pid_file.exists(), (manager.get(task_id), list(parents)))
                child = _winapi.OpenProcess(0x100000, False, int(pid_file.read_text()))
                self.addCleanup(_winapi.CloseHandle, child)
                children.append(child)
                (manager.staging / task_id / "assigned").unlink()
            worker = manager._workers[ids[0]]
            endpoint = f"http://127.0.0.1:{server.server_port}/api/downloads/{ids[0]}/cancel"
            for _ in range(2):
                req = Request(endpoint, data=b"{}", headers={"Content-Type": "application/json"})
                with urlopen(req, timeout=3) as response:
                    self.assertIn(json.load(response)["task"]["status"], ("cancelling", "cancelled"))
            worker.join(6)
            self.assertEqual(manager.get(ids[0])["status"], "cancelled")
            self.assertIsNotNone(parents[ids[0]].poll())
            self.assertEqual(_winapi.WaitForSingleObject(children[0], 2000), 0)
            self.assertFalse((manager.staging / ids[0]).exists())
            self.assertIsNone(parents[ids[1]].poll())
            self.assertEqual(_winapi.WaitForSingleObject(children[1], 0), 258)
            self.assertEqual(manager.get(ids[1])["status"], "running")
            self.assertTrue(manager._slots.acquire(blocking=False))
            manager._slots.release()
