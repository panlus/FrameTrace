"""Flat-layout contract: isolated DB/media only, no actual extractor invocation."""
import concurrent.futures
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import threading
import time
import unittest
from unittest.mock import patch

from frametrace import downloads as d
from frametrace.download_files import checked_path, publish_media, safe_basename
from frametrace.storage import LibraryStore
from tests.helpers import workspace_temp, video
from tests.stream_fixture import StreamFixture


class Flat108Tests(unittest.TestCase):
    def setUp(self):
        self.temp = workspace_temp('flat108-')
        self.root = Path(self.temp.name)
        self.directory = self.root / 'downloads'
        self.store = LibraryStore(self.root / 'library.db')
        self.manager = d.DownloadManager(self.directory, 'mock-yt-dlp', self.store)

    def tearDown(self):
        self.manager.close()
        self.temp.cleanup()

    def download(self, *, info=None, code=0, content=b'new media', extra='', sidecars=False, probe_ok=True):
        seen = {}
        class Process(StreamFixture):
            returncode = code
            def __init__(self, args, **kwargs):
                seen.update(args=args, kwargs=kwargs)
                self.target = Path(args[args.index('--paths') + 1])
                seen['target'] = self.target
            def output_fixture(self, timeout=None):
                path = self.target / 'media.mp4'
                path.write_bytes(content)
                if sidecars:
                    for name in ('media.f137.mp4', 'media.m4a', 'media.jpg', 'media.vtt', 'media.mp4.part', 'media.ytdl'):
                        (self.target / name).write_bytes(b'not final')
                metadata = dict(filepath=str(path), title='汉字', uploader='日本の作者', vcodec='h264', acodec='aac')
                metadata.update(info or {})
                return d.RESULT_PREFIX + json.dumps(metadata) + extra, ''
            def poll(self): return self.returncode
        with (patch.object(d.subprocess, 'Popen', side_effect=Process),
              patch.object(d, '_probe_av', return_value=probe_ok)):
            task = self.manager.start(video()['url'])
            for _ in range(600):
                task = self.manager.get(task['id'])
                if task['status'] in ('completed', 'failed'):
                    worker = self.manager._workers.get(task['id'])
                    if worker is not None: worker.join(1)
                    return task, seen
                time.sleep(.005)
        self.fail('mock task did not finish')

    def legacy(self):
        task_id = 'a' * 32
        path = self.directory / task_id / 'old.mp4'
        path.parent.mkdir(parents=True)
        path.write_bytes(b'old media')
        url = 'https://www.bilibili.com/video/BV1xx411c7mD/'
        self.store.record_download(url, task_id, [task_id + '/old.mp4'])
        return url, path

    def test_unicode_flat_legacy_restart_and_save_after_download(self):
        url, old = self.legacy()
        task, seen = self.download()
        self.assertEqual(task['status'], 'completed')
        self.assertEqual(task['files'], ['汉字 - 日本の作者.mp4'])
        self.assertEqual(seen['target'], self.root / '.frametrace-download-staging' / task['id'])
        self.assertFalse(seen['target'].exists())
        self.assertFalse(seen['kwargs']['shell'])
        self.assertIn('--no-playlist', seen['args'])
        self.assertEqual(seen['args'][seen['args'].index('--output') + 1], 'media.%(ext)s')
        reopened = LibraryStore(self.store.db_path)
        self.assertEqual(len(reopened.list_downloads()), 2)
        self.assertEqual(reopened.get_download(url)['files'], ['a' * 32 + '/old.mp4'])
        item, _ = reopened.save(video())
        self.assertTrue(item['downloaded'])
        self.assertEqual(item['download']['files'], task['files'])
        self.assertEqual(old.read_bytes(), b'old media')

    def test_collision_and_failed_retry_preserve_success(self):
        first, _ = self.download(content=b'first')
        second, _ = self.download(content=b'second')
        self.assertEqual(second['files'], ['汉字 - 日本の作者 (2).mp4'])
        self.assertEqual((self.directory / first['files'][0]).read_bytes(), b'first')
        before = self.store.get_download(video()['url'])
        failed, _ = self.download(code=1)
        self.assertEqual(failed['status'], 'failed')
        self.assertEqual(self.store.get_download(video()['url']), before)
        self.assertEqual((self.directory / second['files'][0]).read_bytes(), b'second')

    def test_store_failure_keeps_published_file_and_previous_record(self):
        first, _ = self.download()
        before = self.store.get_download(video()['url'])
        with patch.object(self.store, 'record_download', side_effect=sqlite3.OperationalError('fixture failure')):
            failed, _ = self.download(content=b'retained after DB failure')
        self.assertEqual(failed['status'], 'failed')
        self.assertEqual(failed['files'], ['汉字 - 日本の作者 (2).mp4'])
        self.assertEqual((self.directory / failed['files'][0]).read_bytes(), b'retained after DB failure')
        self.assertEqual(self.store.get_download(video()['url']), before)
        self.assertEqual(self.manager.get(first['id'])['status'], 'completed')

    def test_only_final_video_published_sidecars_remain_in_staging(self):
        task, seen = self.download(sidecars=True)
        self.assertEqual(task['status'], 'completed')
        self.assertEqual([p.name for p in self.directory.iterdir()], task['files'])
        self.assertEqual(len(list(seen['target'].iterdir())), 6)

    def test_invalid_final_evidence_never_publishes(self):
        cases = [dict(content=b''), dict(code=1), dict(extra='\n' + d.RESULT_PREFIX + '{}'),
                 dict(info={'filepath': str(self.root / 'outside.mp4')}), dict(info={'acodec': 'none'}, probe_ok=False),
                 dict(info={'filepath': str(self.root / 'file.mp4:ads')})]
        for case in cases:
            with self.subTest(case=case):
                task, _ = self.download(**case)
                self.assertEqual(task['status'], 'failed')
                self.assertEqual(task['files'], [])
                self.assertEqual(self.store.list_downloads(), [])
                self.assertFalse(self.directory.exists())

    def test_missing_malformed_and_unicode_metadata_fallbacks(self):
        for info, expected in [({'uploader': None, 'channel': 'チャンネル'}, '汉字 - チャンネル.mp4'),
                               ({'uploader': {}, 'channel': [], 'creator': '作家'}, '汉字 - 作家.mp4'),
                               ({'uploader': None}, '汉字 - 作者未知.mp4')]:
            task, _ = self.download(info=info)
            self.assertEqual(task['files'], [expected])
        task, _ = self.download(info={'title': [], 'uploader': None})
        self.assertEqual(task['files'], ['视频 ' + task['id'][:12] + ' - 作者未知.mp4'])

    def test_illegal_reserved_and_long_names(self):
        for title in ['CON', 'PRN.foo', 'AUX', 'NUL', 'COM1', 'LPT9', 'COM¹', '../a:b\\c<>"|?*\x00\n .', '😀汉字' * 1000]:
            with self.subTest(title=title[:20]):
                task, _ = self.download(info={'title': title, 'uploader': '日/本:作者. '})
                self.assertEqual(task['status'], 'completed')
                name = task['files'][0]
                self.assertTrue(safe_basename(name))
                self.assertIn('日_本_作者', name)
                self.assertLessEqual(len(str(self.directory / name).encode('utf-16-le')) // 2, 240)

    def test_parallel_atomic_publication_never_overwrites(self):
        count = 16
        barrier = threading.Barrier(count)
        self.directory.mkdir()
        def publish(index):
            source = self.root / f'stage-{index}' / 'media.mp4'
            source.parent.mkdir()
            source.write_bytes(str(index).encode())
            barrier.wait(5)
            return publish_media(source, self.directory, {'title': '同名', 'uploader': '作者'}, f'{index:032x}')
        with concurrent.futures.ThreadPoolExecutor(max_workers=count) as pool:
            paths = list(pool.map(publish, range(count)))
        self.assertEqual(len(set(paths)), count)
        self.assertEqual({p.read_bytes() for p in paths}, {str(i).encode() for i in range(count)})
        self.assertEqual({p.name for p in paths}, {'同名 - 作者.mp4', *[f'同名 - 作者 ({i}).mp4' for i in range(2, count + 1)]})

    def test_storage_rejects_all_other_layouts_and_nonmedia(self):
        task_id = 'a' * 32
        self.directory.mkdir()
        for name in ['good.mp4', 'empty.mp4', 'cover.jpg', 'audio.m4a', 'movie.part.mp4', 'movie.f137.mp4', 'movie.tmp.mp4', 'movie.ytdl.mp4']:
            (self.directory / name).write_bytes(b'' if name == 'empty.mp4' else b'fixture')
        nested = self.directory / task_id / 'nested' / 'movie.mp4'
        nested.parent.mkdir(parents=True)
        nested.write_bytes(b'fixture')
        bad = ['../good.mp4', '/good.mp4', str(self.directory / 'good.mp4'), 'x/good.mp4',
               task_id + '/nested/movie.mp4', task_id + '\\good.mp4', 'good.mp4:ads',
               'cover.jpg', 'audio.m4a', 'empty.mp4', 'movie.part.mp4', 'movie.f137.mp4', 'movie.tmp.mp4', 'movie.ytdl.mp4']
        for name in bad:
            with self.subTest(name=name):
                self.assertIsNone(self.store._verified_files(task_id, [name]))
        self.assertEqual(self.store._verified_files(task_id, ['good.mp4']), (['good.mp4'], 7))

    def test_existing_task_staging_is_never_reused_or_cleaned(self):
        import uuid
        task_id = 'f' * 32
        target = self.manager.staging / task_id
        target.mkdir(parents=True)
        (target / 'old.part').write_bytes(b'previous attempt')
        with patch.object(d.uuid, 'uuid4', return_value=uuid.UUID(hex=task_id)), patch.object(d.subprocess, 'Popen') as popen:
            task = self.manager.start(video()['url'])
            for _ in range(400):
                task = self.manager.get(task['id'])
                if task['status'] == 'failed': break
                time.sleep(.005)
            self.assertEqual(task['status'], 'failed')
            popen.assert_not_called()
        self.assertEqual((target / 'old.part').read_bytes(), b'previous attempt')

    def test_actual_junction_rejected_in_staging_and_legacy(self):
        if os.name != 'nt': self.skipTest('Windows junction test')
        real = self.root / 'real'
        real.mkdir()
        (real / 'media.mp4').write_bytes(b'untouched')
        self.directory.mkdir()
        for junction in [self.manager.staging, self.directory / ('a' * 32)]:
            result = subprocess.run(['cmd', '/d', '/c', 'mklink', '/J', str(junction), str(real)], capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            try:
                with self.assertRaises(ValueError): checked_path(junction)
                if junction == self.manager.staging:
                    task, _ = self.download()
                    self.assertEqual(task['status'], 'failed')
                else:
                    self.assertIsNone(self.store._verified_files('a' * 32, ['a' * 32 + '/media.mp4']))
            finally:
                junction.rmdir()  # Remove only the isolated junction, never its target.
        self.assertEqual((real / 'media.mp4').read_bytes(), b'untouched')

    def test_symlink_and_download_root_link_rejected(self):
        source = self.root / 'real.mp4'
        source.write_bytes(b'untouched')
        self.directory.mkdir()
        link = self.directory / 'linked.mp4'
        try:
            link.symlink_to(source)
        except OSError:
            # Windows can deny unprivileged symlink creation; exercise detection explicitly.
            with patch.object(Path, 'is_symlink', lambda p: p == link):
                self.assertIsNone(self.store._verified_files('a' * 32, ['linked.mp4']))
        else:
            self.assertIsNone(self.store._verified_files('a' * 32, ['linked.mp4']))
            link.unlink()
        with patch.object(Path, 'is_junction', lambda p: p == self.directory):
            with self.assertRaises(ValueError): d.DownloadManager(self.directory, None)
            self.assertIsNone(self.store._verified_files('a' * 32, ['real.mp4']))


if __name__ == '__main__': unittest.main()
