"""Offline concurrency regressions for the bookmark thumbnail cache."""
from concurrent.futures import Future
from contextlib import contextmanager
from pathlib import Path
import threading
import unittest
from unittest.mock import patch

from frametrace import thumbnails as thumbs
from tests.helpers import ROOT, workspace_temp
from tests.test_thumbnails import JPEG, URL


IMAGE = ("image/jpeg", JPEG)
A = {"id": 1, "thumbnail_url": URL}
B = {"id": 2, "thumbnail_url": URL + "?other"}


class ThumbnailConcurrencyTests(unittest.TestCase):
    def setUp(self):
        temp = workspace_temp("thumbnail-concurrency-")
        self.addCleanup(temp.cleanup)
        self.cache = thumbs.ThumbnailCache(Path(temp.name), ROOT)

    @contextmanager
    def slow_first_fetch(self, *, fail=False):
        entered, release = threading.Event(), threading.Event()
        threads = []

        def fetch(url, deadline):
            if url == URL and not entered.is_set():
                entered.set()
                if not release.wait(8):
                    raise AssertionError("first fetch was never released")
                if fail:
                    raise thumbs.ThumbnailError("fixture failure")
            return IMAGE

        def start(item):
            result = Future()

            def run():
                try:
                    result.set_result(self.cache.get(item))
                except BaseException as exc:
                    result.set_exception(exc)

            thread = threading.Thread(target=run, daemon=True)
            thread.start()
            threads.append(thread)
            return result

        with patch.object(thumbs, "fetch_thumbnail", side_effect=fetch) as calls:
            try:
                first = start(A)
                self.assertTrue(entered.wait(2), "first fetch did not start")
                yield first, start, release, calls
            finally:
                release.set()
                for thread in threads:
                    thread.join(3)
                self.assertFalse(any(thread.is_alive() for thread in threads))

    def test_cold_other_key_finishes_during_fetch(self):
        with self.slow_first_fetch() as (first, start, release, calls):
            self.assertEqual(start(B).result(timeout=2), IMAGE)
            self.assertEqual(calls.call_count, 2)
            release.set()
            self.assertEqual(first.result(timeout=2), IMAGE)

    def test_hot_other_key_returns_without_fetch(self):
        with patch.object(thumbs, "fetch_thumbnail", return_value=IMAGE):
            self.cache.get(B)
        with self.slow_first_fetch() as (first, start, release, calls):
            self.assertEqual(start(B).result(timeout=2), IMAGE)
            self.assertEqual(calls.call_count, 1)
            release.set()
            self.assertEqual(first.result(timeout=2), IMAGE)

    def test_same_key_waiter_reuses_first_result(self):
        waiting = threading.Event()
        remaining = thumbs._remaining

        def observe(deadline):
            waiting.set()
            return remaining(deadline)

        with self.slow_first_fetch() as (first, start, release, calls):
            with patch.object(thumbs, "_remaining", side_effect=observe):
                second = start(A)
                self.assertTrue(waiting.wait(2))
                release.set()
                self.assertEqual(first.result(timeout=2), IMAGE)
                self.assertEqual(second.result(timeout=2), IMAGE)
            self.assertEqual(calls.call_count, 1)
        self.assertFalse(self.cache._key_locks)

    def test_timeout_preserves_lock_and_original_deadline(self):
        with self.slow_first_fetch(fail=True) as (first, start, release, calls):
            with patch.object(thumbs, "TIMEOUT", 0.05):
                for attempt in range(2):
                    with self.subTest(attempt=attempt), self.assertRaisesRegex(thumbs.ThumbnailError, "繁忙"):
                        self.cache.get(A)
            self.assertEqual(calls.call_count, 1)

            waiting = threading.Event()
            remaining = thumbs._remaining

            def observe(deadline):
                budget = remaining(deadline)
                waiting.set()
                return budget

            with patch.object(thumbs, "time") as clock, patch.object(thumbs, "_remaining", side_effect=observe):
                clock.monotonic.return_value = 100
                retry = start(A)
                self.assertTrue(waiting.wait(2))
                clock.monotonic.return_value = 103
                release.set()
                with self.assertRaisesRegex(thumbs.ThumbnailError, "fixture failure"):
                    first.result(timeout=2)
                self.assertEqual(retry.result(timeout=2), IMAGE)
                self.assertEqual(calls.call_args.args, (URL, 100 + thumbs.TIMEOUT))
        self.assertFalse(self.cache._key_locks)

    def test_expired_budget_and_replace_failure_allow_retry(self):
        with patch.object(thumbs, "TIMEOUT", 0), self.assertRaisesRegex(thumbs.ThumbnailError, "超时"):
            self.cache.get(A)
        self.assertFalse(self.cache._key_locks)
        with patch.object(thumbs, "fetch_thumbnail", return_value=IMAGE) as calls:
            with patch.object(thumbs.os, "replace", side_effect=OSError), self.assertRaisesRegex(thumbs.ThumbnailError, "缓存"):
                self.cache.get(A)
            self.assertEqual(list(self.cache.root.iterdir()), [])
            self.assertFalse(self.cache._key_locks)
            self.assertEqual(self.cache.get(A), IMAGE)
            self.assertEqual(calls.call_count, 2)
        self.assertEqual([p.suffix for p in self.cache.root.iterdir()], [".thumb"])
        self.assertFalse(self.cache._key_locks)
