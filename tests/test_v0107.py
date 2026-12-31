"""Real OS pipes, chunked mock subprocess output, isolated HTTP and DB."""
import io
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
from tests.helpers import workspace_temp, video
from tests.smoke_v09 import serving, request


class PipeProcess:
    def __init__(self, args, **kwargs):
        assert kwargs['stderr'] == subprocess.STDOUT
        assert kwargs['stdout'] == subprocess.PIPE
        self.args = args
        self.target = Path(args[args.index('--paths')+1])
        read, write = os.pipe()
        self.stdout = os.fdopen(read, 'r', encoding='utf-8')
        self.writer = os.fdopen(write, 'wb', buffering=0)
        self.returncode = None
        self.done = threading.Event()
        self.timeout_seen = None
        self.force_timeout = False
        self.killed = self.terminated = False
    def emit(self, text, channel='stdout'):
        # Popen stderr=STDOUT maps both child handles to the same actual OS pipe.
        assert channel in ('stdout', 'stderr')
        data = text.encode()
        for i in range(0, len(data), 37): self.writer.write(data[i:i+37])
    def progress(self, **values):
        self.emit(d.PROGRESS_PREFIX+json.dumps({'status':'downloading', **values})+'\n', 'stderr')
    def finish(self, code=0):
        self.returncode = code
        self.writer.close()
        self.done.set()
    def poll(self): return self.returncode
    def wait(self, timeout=None):
        self.timeout_seen = timeout
        if self.force_timeout and timeout == 1800:
            raise subprocess.TimeoutExpired('mock', timeout)
        if not self.done.wait(timeout): raise subprocess.TimeoutExpired('mock', timeout)
        return self.returncode
    def kill(self): self.killed=True; self.finish(-9)
    def terminate(self): self.terminated=True; self.finish(-15)


class Stream107Tests(unittest.TestCase):
    def until(self, fn, check):
        deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            value=fn()
            if check(value): return value
            time.sleep(.005)
        self.fail('condition did not settle: '+repr(value))

    def test_http_progress_before_exit_reset_merge_and_persist(self):
        with workspace_temp('stream107-') as tmp, serving(Path(tmp)) as owned:
            owned.downloads.set_preferences("best", "original")  # PipeProcess emits placeholder bytes.
            owned.downloads.executable='mock-yt-dlp'
            made=[]
            def factory(*a,**kw):
                p=PipeProcess(*a,**kw);made.append(p);return p
            with (patch.object(d.subprocess, 'Popen', side_effect=factory),
                  patch.object(d, '_probe_av', return_value=True),
                  patch.object(d, 'find_ffmpeg', return_value=Path(tmp)/'ffmpeg.exe')):
                task=request(owned,'POST','/api/downloads',{'url':video()['url']},202)['task']
                self.until(lambda:made,bool);p=made[0]
                get=lambda: next(t for t in request(owned,'GET','/api/downloads')['tasks'] if t['id']==task['id'])
                p.progress(downloaded_bytes=25,total_bytes=100,speed=2048,eta=3)
                live=self.until(get,lambda t:t.get('percent')==25)
                self.assertIsNone(p.poll());self.assertEqual(live['speed_bps'],2048)
                self.assertEqual(live['eta_seconds'],3);self.assertEqual(live['status'],'running')
                self.assertEqual(owned.store.list_downloads(),[])
                p.progress(downloaded_bytes=100,total_bytes=100,speed=1024)
                self.until(get,lambda t:t.get('percent')==100)
                self.assertEqual(get()['status'],'running')
                p.progress(status='finished',downloaded_bytes=100,total_bytes=100)
                self.until(get,lambda t:t.get('phase')=='processing' and t.get('percent') is None)
                p.progress(downloaded_bytes=10,total_bytes=200,speed=4096)
                self.until(get,lambda t:t.get('percent')==5)
                p.progress(downloaded_bytes=12,speed=8192)
                self.until(get,lambda t:t.get('percent') is None and t.get('speed_bps')==8192)
                p.progress(downloaded_bytes=20,total_bytes_estimate=80,speed=16384)
                self.until(get,lambda t:t.get('percent')==25 and t.get('is_estimate') is True)
                p.emit(d.POST_PREFIX+'processing\n','stdout')
                self.until(get,lambda t:t.get('phase')=='merging' and t.get('percent') is None)
                self.assertEqual(owned.store.list_downloads(),[])
                path=p.target/'merged.mkv';path.write_bytes(b'isolated fake A/V')
                p.emit(d.RESULT_PREFIX+json.dumps({'filepath':str(path),'requested_formats':[{'vcodec':'vp9','acodec':'none'},{'vcodec':'none','acodec':'opus'}]})+'\n')
                self.assertEqual(get()['status'],'running')
                p.finish()
                complete=self.until(get,lambda t:t['status']=='completed')
                self.assertNotIn('percent',complete)
                self.assertEqual(owned.store.list_downloads()[0]['id'],task['id'])
                self.assertTrue(p.stdout.closed)

    def test_reader_stop_unblocks_when_writer_still_owns_pipe(self):
        read, write = os.pipe()
        pipe = os.fdopen(read, 'r', encoding='utf-8')
        reader = d.OutputReader(pipe, lambda _: None)
        try:
            reader.thread.start()
            reader.stop.set()
            reader.thread.join(timeout=1)
            self.assertFalse(reader.thread.is_alive())
            self.assertTrue(pipe.closed)
        finally:
            os.close(write)

    def test_validation_missing_nan_negative_overflow_bool_and_estimates(self):
        for bad in [None,'32',True,-1,float('nan'),float('inf'),2**54]:
            values=d.progress_values(dict(downloaded_bytes=bad,total_bytes=bad,speed=bad,eta=bad))
            for field in ('percent','down_bytes','total_bytes','speed_bps','eta_seconds'):self.assertIsNone(values[field])
        self.assertIsNone(d.progress_values({'downloaded_bytes':101,'total_bytes':100})['percent'])
        self.assertIsNone(d.progress_values({'downloaded_bytes':0,'total_bytes':0})['percent'])
        self.assertEqual(d.progress_values({'downloaded_bytes':0,'total_bytes':100})['percent'],0)

    def test_bounded_output_malformed_long_line_and_final_preserved(self):
        lines=[]
        final=d.RESULT_PREFIX+'{"filepath":"fixture"}\n'
        data='x'*(d.MAX_LINE+500)+'\n'+final+('noise\n'*50000)
        reader=d.OutputReader(io.StringIO(data),lines.append)
        reader.read()
        self.assertEqual(reader.final,final.strip());self.assertLessEqual(len(reader.tail),12000)
        self.assertTrue(all(len(line)<=d.MAX_LINE for line in lines))
        reader=d.OutputReader(io.StringIO(final+final),lambda _:None);reader.read()
        self.assertEqual(reader.final,'');self.assertEqual(reader.final_count,2)
        manager=d.DownloadManager(Path('tests/.tmp'),None)
        manager._tasks['a']={'status':'running'}
        for bad in ('bad','[]','null','{"status":"downloading"', '['*2000):
            manager._progress('a',d.PROGRESS_PREFIX+bad)
        self.assertEqual(manager._tasks['a'],{'status':'running'})

    def test_pipe_timeout_and_close_unblock_reader(self):
        for mode in ('timeout','close'):
            with self.subTest(mode=mode), workspace_temp('shutdown107-') as tmp:
                manager=d.DownloadManager(Path(tmp)/'downloads','mock');made=[]
                def factory(*a,**kw):
                    p=PipeProcess(*a,**kw);p.force_timeout=mode=='timeout';made.append(p);return p
                with patch.object(d.subprocess,'Popen',side_effect=factory):
                    task=manager.start(video()['url']);self.until(lambda:made,bool);p=made[0]
                    if mode=='timeout': manager._clock = lambda: manager._watchdogs[task['id']].started + 181
                    if mode=='close':
                        p.progress(downloaded_bytes=50,total_bytes=100,speed=1000)
                        self.until(lambda:manager.get(task['id']),lambda t:t.get('percent')==50)
                        manager.close();self.assertTrue(p.terminated)
                    failed=self.until(lambda:manager.get(task['id']),lambda t:t['status']=='failed')
                    if mode=='timeout':self.assertTrue(p.killed);self.assertIn('180',failed['message'])
                    manager.close();self.assertTrue(p.stdout.closed)
                    self.assertFalse(manager._workers);self.assertFalse(manager._processes)
                    self.assertNotIn('percent',failed)

    def test_real_failure_after_progress_and_store_failure_never_complete(self):
        for store_failure in (False,True):
            with workspace_temp('failure107-') as tmp, serving(Path(tmp)) as owned:
                owned.downloads.set_preferences("best", "original")  # Test publication errors without a media encoder.
                owned.downloads.executable='mock';made=[]
                def factory(*a,**kw):
                    p=PipeProcess(*a,**kw);made.append(p);return p
                with (patch.object(d.subprocess, 'Popen', side_effect=factory),
                      patch.object(d, '_probe_av', return_value=True),
                      patch.object(owned.store, 'record_download', side_effect=sqlite3.OperationalError('fixture'))):
                    task=owned.downloads.start(video()['url']);self.until(lambda:made,bool);p=made[0]
                    p.progress(downloaded_bytes=100,total_bytes=100)
                    path=p.target/'movie.mp4';path.write_bytes(b'fixture')
                    p.emit(d.RESULT_PREFIX+json.dumps({'filepath':str(path),'vcodec':'h264','acodec':'aac'})+'\n')
                    if not store_failure:p.emit('ERROR: fixture HTTP 403\n','stderr')
                    p.finish(0 if store_failure else 1)
                    task=self.until(lambda:owned.downloads.get(task['id']),lambda t:t['status']=='failed')
                    if not store_failure:
                        self.assertIn('HTTP 403', task['message'])
                        self.assertNotIn('fixture', task['message'])
                    self.assertNotIn('percent',task);self.assertEqual(owned.store.list_downloads(),[])

if __name__=='__main__':unittest.main()
