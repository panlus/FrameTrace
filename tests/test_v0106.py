from tests.stream_fixture import StreamFixture
"""Offline download contract tests: no executable is run, no platform is contacted."""
import json
import os
from pathlib import Path
import time
import unittest
from unittest.mock import patch
from frametrace import downloads as d
from frametrace.storage import LibraryStore
from tests.helpers import workspace_temp, video


class Download106Tests(unittest.TestCase):
    def setUp(self):
        self.temp = workspace_temp('download106-')
        self.root = Path(self.temp.name).resolve()
        self.store = LibraryStore(self.root / 'library.db')
        self.manager = d.DownloadManager(self.root / 'downloads', 'mock-yt-dlp', self.store)

    def tearDown(self):
        self.manager.close()
        self.temp.cleanup()

    def run_download(self, ffmpeg=None, code=0, stderr='', filename='movie.mp4', content=b'offline media fixture',
                     codecs=None, emit=True, probe_ok=True, url='https://youtu.be/dQw4w9WgXcQ'):
        seen = {}
        class Process(StreamFixture):
            returncode = code
            def __init__(self, args, **kwargs):
                seen.update(args=args, kwargs=kwargs)
                self.target = Path(args[args.index('--paths') + 1])
            def output_fixture(self, timeout=None):
                path = self.target / filename
                path.write_bytes(content)
                info = {'filepath': str(path), 'vcodec': 'h264', 'acodec': 'aac'}
                info.update(codecs or {})
                return (d.RESULT_PREFIX + json.dumps(info) if emit else ''), stderr
            def poll(self): return code
        with (patch.object(d, 'find_ffmpeg', return_value=ffmpeg),
              patch.object(d, '_probe_av', return_value=probe_ok),
              patch.object(d.subprocess, 'Popen', side_effect=Process)):
            task = self.manager.start(url)
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                task = self.manager.get(task['id'])
                if task['status'] in ('completed', 'failed'): return task, seen
                time.sleep(.005)
        self.fail('task timeout')

    def test_probe_priority_and_absolute_path_without_execution(self):
        direct = self.root / 'tools/ffmpeg.exe'
        nested = self.root / 'tools/ffmpeg/bin/ffmpeg.exe'
        external = self.root / 'on path' / ('ffmpeg.exe' if os.name == 'nt' else 'ffmpeg')
        with patch.object(d.subprocess, 'Popen') as popen:
            self.assertIsNone(d.find_ffmpeg(self.root, ''))
            for p in (external, nested, direct):
                p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(b'not executed'); p.chmod(0o700)
                self.assertEqual(d.find_ffmpeg(self.root, str(external.parent)), p)
            direct.unlink()
            self.assertEqual(d.find_ffmpeg(self.root, str(external.parent)), nested)
            nested.unlink()
            self.assertEqual(d.find_ffmpeg(self.root, str(external.parent)), external)
            external.unlink(); external.mkdir()
            self.assertIsNone(d.find_ffmpeg(self.root, str(external.parent)))
            self.assertIsNone(d.find_ffmpeg(self.root, os.pathsep.join(('', '.', 'relative'))))
            popen.assert_not_called()

    def test_commands_both_platforms_and_both_modes(self):
        for url in ('https://youtu.be/dQw4w9WgXcQ', 'https://www.bilibili.com/video/BV1xx411c7mD/'):
            for ff in (None, self.root / 'tools with spaces/ffmpeg.exe'):
                task, seen = self.run_download(ffmpeg=ff, url=url)
                self.assertEqual(task['status'], 'completed')
                args = seen['args']
                self.assertEqual(args[args.index('--format')+1], d.MERGE_FORMAT if ff else d.PROGRESSIVE_FORMAT)
                self.assertFalse(seen['kwargs']['shell'])
                self.assertEqual(args[-2], '--')
                if ff: self.assertEqual(args[args.index('--ffmpeg-location')+1], str(ff))
                else: self.assertNotIn('--ffmpeg-location', args)
                self.assertNotIn('--recode-video', args)
                self.assertNotIn('--abort-on-error', args)
                self.assertIn(d.YOUTUBE_FINAL_TEMPLATE if 'youtu.be' in url else d.FINAL_TEMPLATE, args)

    def test_format_error_keeps_safe_context_in_both_modes(self):
        error = 'WARNING: fixture context\nERROR: [youtube] abc: Requested format is not available\nUse --list-formats'
        for ff in (None, self.root / 'ffmpeg.exe'):
            task, _ = self.run_download(ffmpeg=ff, code=1, stderr=error)
            self.assertEqual(task['status'], 'failed')
            self.assertNotIn('fixture context', task['message'])
            self.assertNotIn('ERROR:', task['message'])
            self.assertNotIn('https://', task['message'])
            self.assertIn('已检测到 FFmpeg' if ff else '未检测到 FFmpeg', task['message'])
            self.assertIn('平台格式或访问限制', task['message'])
        self.assertEqual(self.store.list_downloads(), [])

    def test_other_error_does_not_invent_format_cause(self):
        task, _ = self.run_download(code=1, stderr='ERROR: HTTP 403 Forbidden')
        self.assertIn('HTTP 403', task['message'])
        self.assertNotIn('ERROR:', task['message'])
        self.assertNotIn('可能需要', task['message'])

    def test_false_success_cases_do_not_persist(self):
        cases = [dict(content=b''), dict(filename='movie.mp4.part'), dict(filename='movie.f137.mp4'),
                 dict(filename='movie.temp.mp4'), dict(filename='audio.m4a'), dict(filename='info.json'),
                 dict(emit=False), dict(code=1), dict(codecs={'acodec': 'none'}),
                 dict(codecs={'vcodec': 'none'}), dict(codecs={'vcodec': None}),
                 dict(codecs={'filepath': str(self.root/'outside.mp4')}),
                 dict(codecs={'requested_formats': [{'vcodec': 'h264', 'acodec': 'none'}]})]
        for ff in (None, self.root/'ffmpeg.exe'):
            for case in cases:
                with self.subTest(ff=ff, case=case):
                    task, _ = self.run_download(ffmpeg=ff, probe_ok='codecs' not in case, **case)
                    self.assertEqual(task['status'], 'failed')
                    self.assertEqual(task['files'], [])
                    self.assertEqual(self.store.list_downloads(), [])

    def test_merge_success_restart_canonical_bookmark_and_failed_retry(self):
        self.store.save(video())
        streams = {'vcodec': 'h264', 'acodec': 'none', 'requested_formats': [
            {'vcodec': 'h264', 'acodec': 'none'}, {'vcodec': 'none', 'acodec': 'opus'}]}
        failed, _ = self.run_download(codecs=streams)
        self.assertEqual(failed['status'], 'failed')
        good, _ = self.run_download(ffmpeg=self.root/'ffmpeg.exe', filename='movie.mkv', codecs=streams)
        self.assertEqual(good['status'], 'completed')
        file = self.manager.directory / good['files'][0]; before = file.read_bytes()
        failed, _ = self.run_download(code=1, stderr='ERROR: merge failure')
        self.assertEqual(failed['status'], 'failed')
        self.assertEqual(self.store.get_download(video()['url'])['id'], good['id'])
        self.assertEqual(file.read_bytes(), before)
        reopened = LibraryStore(self.store.db_path)
        manager = d.DownloadManager(self.manager.directory, None, reopened)
        try:
            self.assertEqual(manager.get(good['id'])['status'], 'completed')
            self.assertTrue(reopened.list()['items'][0]['downloaded'])
        finally: manager.close()

    def test_already_muxed_bestvideo_star_can_complete(self):
        task, _ = self.run_download(ffmpeg=self.root/'ffmpeg.exe', codecs={'requested_formats': None})
        self.assertEqual(task['status'], 'completed')

    def test_final_evidence_malformed_duplicate_and_missing_codecs(self):
        for output in (d.RESULT_PREFIX+'null', d.RESULT_PREFIX+'[]', d.RESULT_PREFIX+'bad',
                       d.RESULT_PREFIX+'{}\n'+d.RESULT_PREFIX+'{}'):
            self.assertEqual(d.final_media(output, self.root, None), [])

if __name__ == '__main__': unittest.main()
