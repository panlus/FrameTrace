"""Exercise order saving during shutdown with an isolated desktop supervisor."""
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from threading import Event
from unittest import TestCase, skipUnless
from unittest.mock import patch

from frametrace import launcher
from server import Handler, create_server
from tests.helpers import video, workspace_temp
from tests.smoke_v09 import request, serving


class OrderShutdownTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(workspace_temp("order-shutdown-")))
        self.pool = self.enterContext(ThreadPoolExecutor(max_workers=2))
        lock = launcher._DataDirLock(self.root)
        self.assertTrue(lock.try_acquire())
        self.addCleanup(lock.release)
        self.http = create_server(0, data_dir=self.root, tool_path=None)
        self.owner = launcher.DesktopSupervisor(
            self.http, data_dir=self.root, data_lock=lock, sink=launcher._BoundedLogStream(self.root / "launcher.log"),
        )
        self.addCleanup(self.owner.shutdown)
        self.owner.start_http()
        self.store = self.http.store
        for i in (1, 2):
            self.store.save(video(f"https://youtu.be/episode{i:04d}"))
        self.payload = {"folder": "all", "previous": [2, 1], "ids": [1, 2]}

    def test_waits_for_accepted_save_and_reopens_with_matching_data_id(self):
        entered, waiting = Event(), Event()
        save, wait = self.store.set_library_order, self.http._order_idle.wait_for

        def writing(data):
            entered.set()
            return save(data)

        def draining(predicate, timeout):
            waiting.set()
            return wait(predicate, timeout)

        # Keep the write waiting in SQLite while the launcher shuts down.
        with patch.object(self.store, "set_library_order", writing), \
                patch.object(self.http._order_idle, "wait_for", draining):
            with self.store._connect() as lock:
                lock.execute("BEGIN IMMEDIATE")
                write = self.pool.submit(request, self.http, "POST", "/api/library/order", self.payload)
                self.assertTrue(entered.wait(2))
                close = self.pool.submit(self.owner.shutdown)
                self.assertTrue(waiting.wait(2))
                self.assertFalse(close.done())
            close.result(3)
            self.assertEqual(write.result(3)["ids"], [1, 2])

        with serving(self.root) as reopened:
            result = request(reopened, "GET", "/api/library")
            self.assertEqual(result["data_id"], self.http.data_id)
            self.assertEqual(result["orders"]["all"]["ids"], [1, 2])

    @skipUnless(os.name == "nt", "Windows application window")
    def test_window_close_allows_a_final_keepalive_request(self):
        posted = Event()

        def post_close(marker, *, close):
            self.assertEqual(marker, self.http.window_id)
            self.assertTrue(close)
            posted.set()
            return True

        self.owner._app_started = True
        with patch.object(launcher, "_win32_app_window", post_close):
            close = self.pool.submit(self.owner.shutdown)
            self.assertTrue(posted.wait(2))
            time.sleep(0.1)  # The browser handles WM_CLOSE asynchronously.
            result = request(self.http, "POST", "/api/library/order", self.payload)
            close.result(3)
        self.assertEqual(result["ids"], [1, 2])
        self.assertEqual(self.store.list()["orders"]["all"]["ids"], [1, 2])

    def test_incomplete_order_arrives_during_drain(self):
        reading, draining = Event(), Event()
        wait = self.http._order_idle.wait_for

        class ReadingBody(Handler):
            def _body(self, **kwargs):
                reading.set()
                return super()._body(**kwargs)

        def waiting(predicate, timeout):
            draining.set()
            return wait(predicate, timeout)

        self.http.RequestHandlerClass = ReadingBody
        body = json.dumps(self.payload).encode()
        with closing(HTTPConnection("127.0.0.1", self.http.server_port, timeout=3)) as conn, \
                patch.object(self.http._order_idle, "wait_for", waiting):
            conn.putrequest("POST", "/api/library/order")
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Content-Length", str(len(body)))
            conn.endheaders(body[:1])
            self.assertTrue(reading.wait(2))
            close = self.pool.submit(self.owner.shutdown)
            self.assertTrue(draining.wait(2))
            time.sleep(0.1)
            conn.send(body[1:])
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(response.read())["ids"], [1, 2])
            close.result(3)
        with serving(self.root) as reopened:
            self.assertEqual(request(reopened, "GET", "/api/library")["orders"]["all"]["ids"], [1, 2])

    def test_stop_waits_for_data_lock_after_listener_stops(self):
        entered, checking = Event(), Event()
        save, lock_free = self.store.set_library_order, launcher._lock_free

        def writing(data):
            entered.set()
            return save(data)

        def check_lock(data_dir):
            free = lock_free(data_dir)
            if not free:
                # Advance just the stop caller past the old eight-second limit.
                clock.monotonic.side_effect = lambda: time.monotonic() + 9
                checking.set()
            return free

        with patch.object(self.store, "set_library_order", writing), \
                patch.object(launcher, "_lock_free", check_lock), patch.object(launcher, "time", wraps=time) as clock:
            with self.store._connect() as lock:
                lock.execute("BEGIN IMMEDIATE")
                write = self.pool.submit(request, self.http, "POST", "/api/library/order", self.payload)
                self.assertTrue(entered.wait(2))
                stop = self.pool.submit(launcher.stop_running_instance, self.root)
                self.assertTrue(checking.wait(3))
                self.assertFalse(stop.done())
            self.assertEqual(stop.result(3), "stopped_gracefully")
            self.assertEqual(write.result(3)["ids"], [1, 2])
            self.assertIsNone(launcher.read_instance_marker(self.root))

    def test_unread_body_does_not_hold_shutdown_or_start_a_late_write(self):
        entered, release = Event(), Event()

        class SlowBody(Handler):
            def _body(self, **kwargs):
                entered.set()
                release.wait(4)
                return super()._body(**kwargs)

        self.http.RequestHandlerClass = SlowBody
        write = self.pool.submit(request, self.http, "POST", "/api/library/order", self.payload, 503)
        try:
            self.assertTrue(entered.wait(2))
            self.pool.submit(self.owner.shutdown).result(3)
        finally:
            release.set()
        self.assertEqual(write.result(3)["error"]["code"], "closing")
        self.assertEqual(self.store.list()["orders"]["all"]["ids"], [2, 1])
