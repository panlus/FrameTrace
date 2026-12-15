"""Offline watchdog acceptance: synthetic time, mocked Popen, isolated files/DB."""
import io
import json
from pathlib import Path
import subprocess
import threading
import unittest
from unittest.mock import Mock, patch

from frametrace import downloads as d
from frametrace.storage import LibraryStore
from tests.helpers import workspace_temp, video


class Watchdog109Tests(unittest.TestCase):
    def test_long_continuous_bytes_over_thirty_minutes(self):
        watch = d.DownloadWatchdog(0)
        for now in range(0, 7201, 60):
            watch.observe('downloading', {'downloaded_bytes': now + 1}, now)
            self.assertIsNone(watch.expired(now))

    def test_duplicate_regression_speed_percent_and_noise_do_not_refresh(self):
        watch = d.DownloadWatchdog(0)
        watch.observe('downloading', {'downloaded_bytes': 100}, 10)
        for now in (100, 200, 309):
            watch.observe('downloading', {'downloaded_bytes': 100, 'speed': now, 'total_bytes': now}, now)
            watch.observe('downloading', {'downloaded_bytes': 1}, now)
        self.assertEqual(watch.active, 10)
        self.assertIn('300', watch.expired(310))

    def test_new_filename_and_finished_phase_reset_audio_bytes(self):
        for with_finished in (False, True):
            watch = d.DownloadWatchdog(0)
            watch.observe('downloading', {'filename': 'video', 'downloaded_bytes': 1000}, 10)
            if with_finished: watch.observe('processing', {}, 100)
            watch.observe('downloading', {'filename': 'audio', 'downloaded_bytes': 0}, 299)
            self.assertIsNone(watch.expired(598))
            watch.observe('downloading', {'filename': 'audio', 'downloaded_bytes': 1}, 598)
            self.assertIsNone(watch.expired(897))

    def test_no_filename_phase_reset_and_fragments(self):
        watch = d.DownloadWatchdog(0)
        watch.observe('downloading', {'downloaded_bytes': 1000}, 0)
        watch.observe('processing', {}, 100)
        watch.observe('downloading', {'downloaded_bytes': 0, 'fragment_index': 1}, 200)
        watch.observe('downloading', {'downloaded_bytes': 0, 'fragment_index': 2}, 400)
        watch.observe('downloading', {'downloaded_bytes': 0, 'fragment_index': 2}, 600)
        self.assertEqual(watch.active, 400)
        self.assertIn('300', watch.expired(700))

    def test_preparing_and_processing_deadlines_no_output(self):
        watch = d.DownloadWatchdog(0)
        self.assertIsNone(watch.expired(179.9))
        self.assertIn('180', watch.expired(180))
        watch.observe('processing', {}, 100)
        for now in (200, 800, 999): watch.observe('merging', {}, now)
        self.assertIsNone(watch.expired(999))
        self.assertIn('900', watch.expired(1000))

    def test_total_cap_even_with_progress(self):
        watch = d.DownloadWatchdog(0)
        for now in range(0, 21601, 100):
            watch.observe('downloading', {'downloaded_bytes': now}, now)
        self.assertIn('6', watch.expired(21600))

    def test_windows_owner_uses_handles_and_close_is_idempotent(self):
        api = Mock()
        api.CreateJobObjectW.return_value = 42
        api.AssignProcessToJobObject.return_value = True
        owner = d.WindowsProcessOwner(Mock(_handle=123), api)
        owner.stop(); owner.close(); owner.close(); owner.stop()
        api.AssignProcessToJobObject.assert_called_once_with(42, 123)
        api.CloseHandle.assert_called_once_with(42)
        self.assertEqual(api.TerminateJobObject.call_count, 2)

    def test_windows_assignment_failure_closes_job(self):
        api = Mock()
        api.CreateJobObjectW.return_value = 42
        api.AssignProcessToJobObject.return_value = False
        with self.assertRaises(OSError): d.WindowsProcessOwner(Mock(_handle=123), api)
        api.CloseHandle.assert_called_once_with(42)


class Process109Tests(unittest.TestCase):
    def run_fake(self, steps, final_code=None, close=False):
        with workspace_temp('watch109-') as tmp:
            root = Path(tmp)
            store = LibraryStore(root / 'library.db')
            directory = root / 'downloads'
            directory.mkdir(exist_ok=True)
            old = directory / 'old.mp4'; old.write_bytes(b'old completed media')
            store.record_download(video()['url'], 'b' * 32, ['old.mp4'])
            previous = store.get_download(video()['url'])
            manager = d.DownloadManager(directory, 'mock', store)
            now = [0]
            manager._clock = lambda: now[0]
            task_id = 'a' * 32
            manager._tasks[task_id] = dict(id=task_id, status='queued', url=video()['url'], files=[])
            manager._slots.acquire()
            seen = {}
            class Process:
                def __init__(self, args, **kwargs):
                    seen.update(args=args, kwargs=kwargs, process=self)
                    self.stdout = io.StringIO('')
                    self.returncode = None
                    self.steps = iter(steps)
                    self.killed = False
                    self.target = Path(args[args.index('--paths')+1])
                    (self.target/'media.mp4.part').write_bytes(b'partial bytes')
                def poll(self): return self.returncode
                def wait(self, timeout=None):
                    if self.returncode is not None: return self.returncode
                    self.assert_running()
                    try: stamp, line = next(self.steps)
                    except StopIteration:
                        self.returncode = final_code if final_code is not None else 1
                        return self.returncode
                    now[0] = stamp
                    if line: manager._progress(task_id, line)
                    if close: manager.close()
                    raise subprocess.TimeoutExpired('mock', timeout)
                def assert_running(self):
                    if not manager._closing:
                        assert manager.get(task_id)['status'] == 'running'
                def kill(self): self.killed=True; self.returncode=-9
                def terminate(self): self.returncode=-15
            with patch.object(d.subprocess, 'Popen', side_effect=Process):
                manager._run(task_id)
            task = manager.get(task_id)
            self.assertEqual(task['status'], 'failed')
            self.assertEqual(store.get_download(video()['url']), previous)
            self.assertEqual(old.read_bytes(), b'old completed media')
            self.assertEqual((seen['process'].target/'media.mp4.part').read_bytes(), b'partial bytes')
            self.assertTrue(seen['process'].stdout.closed)
            self.assertFalse(manager._processes)
            self.assertFalse(manager._watchdogs)
            self.assertNotIn('percent', task)
            self.assertEqual(seen['args'][seen['args'].index('--max-filesize')+1], '8G')
            self.assertEqual(seen['args'][seen['args'].index('--socket-timeout')+1], '15')
            self.assertEqual(seen['args'][seen['args'].index('--retries')+1], '1')
            self.assertEqual(seen['args'][seen['args'].index('--fragment-retries')+1], '1')
            self.assertEqual(seen['args'][-2:], ['--', video()['url']])
            self.assertFalse(seen['kwargs']['shell'])
            manager.close()
            return task, seen['process'].killed

    @staticmethod
    def progress(**info):
        return d.PROGRESS_PREFIX + json.dumps({'status':'downloading', **info})

    def test_preparing_timeout(self):
        task, killed = self.run_fake([(180, 'unstructured noise')])
        self.assertIn('180', task['message']); self.assertTrue(killed)

    def test_download_stall_duplicate_logs(self):
        task, killed = self.run_fake([(1, self.progress(downloaded_bytes=10)),
            (200, self.progress(downloaded_bytes=10)), (301, self.progress(downloaded_bytes=10))])
        self.assertIn('300', task['message']); self.assertTrue(killed)

    def test_merge_timeout_repeated_posts(self):
        task, killed = self.run_fake([(1, d.POST_PREFIX+'processing'),
            (800, d.POST_PREFIX+'processing'), (901, '')])
        self.assertIn('900', task['message']); self.assertTrue(killed)

    def test_long_running_then_total_timeout(self):
        steps = [(n, self.progress(filename='video', downloaded_bytes=n)) for n in range(0, 21601, 100)]
        task, killed = self.run_fake(steps)
        self.assertIn('6', task['message']); self.assertTrue(killed)

    def test_close_races_wait_and_clears_progress(self):
        task, _ = self.run_fake([(1, self.progress(downloaded_bytes=1))], close=True)
        self.assertIn('服务已停止', task['message'])

    def test_nonzero_return_keeps_partial_and_completed_record(self):
        self.run_fake([(1, self.progress(downloaded_bytes=1))], final_code=7)

    def test_zero_without_after_move_is_not_success(self):
        self.run_fake([], final_code=0)


if __name__ == '__main__': unittest.main()
