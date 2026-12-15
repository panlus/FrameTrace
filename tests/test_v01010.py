"""Offline per-request authorization; all processes are dummy objects."""
import io
import json
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from frametrace.downloads import DownloadManager, download_error
from tests.helpers import workspace_temp, video
from tests.smoke_v09 import serving, request

BILI = 'https://www.bilibili.com/video/BV1xx411c7mD/'
# Synthetic adversarial text only; never print this fixture in evidence.
PRIVATE = 'Cookie: SESSDATA=secret\nAuthorization: Bearer secret\n/Users/X/Profile\nhttps://example.invalid/?access_token=secret'

class DummyProcess:
    def __init__(self, args, **kwargs):
        assert kwargs['shell'] is False
        self.returncode = 1
        self.stdout = io.StringIO(PRIVATE)
    def wait(self, timeout=None): return self.returncode
    def poll(self): return self.returncode

def finished(manager, task):
    for _ in range(500):
        result = manager.get(task['id'])
        if result['status'] in ('completed', 'failed'): return result
        time.sleep(.005)
    raise AssertionError('mock task timeout')

class AuthorizationTests(unittest.TestCase):
    def test_args_one_request_only_and_safe_errors(self):
        with workspace_temp('auth110-') as tmp:
            manager = DownloadManager(Path(tmp)/'downloads', 'dummy')
            try:
                with patch('frametrace.downloads.subprocess.Popen', side_effect=DummyProcess) as popen:
                    for url in (BILI, 'https://vimeo.com/121583825?fl=pl&fe=cm'):
                        self.check_modes(manager, popen, url)
            finally: manager.close()

    def check_modes(self, manager, popen, url):
        for choice in (None, 'chrome', None, 'edge', None, 'firefox', None):
            task = finished(manager, manager.start(url, choice))
            args = popen.call_args.args[0]
            self.assertEqual(args[-1], url.split('?')[0])
            self.assertNotIn('--cookies', args)
            self.assertEqual('--cookies-from-browser' in args, choice is not None)
            if choice:
                self.assertEqual(args[args.index('--cookies-from-browser')+1], choice)
                self.assertTrue(all(x not in json.dumps(task) for x in ('secret','SESSDATA','Bearer','/Users/X/Profile','access_token')))
            self.assertNotIn('browser_cookies', task)

    def test_strict_validation_before_process_or_tool_check(self):
        with workspace_temp('auth-reject-') as tmp:
            manager = DownloadManager(Path(tmp)/'downloads', None)
            try:
                with patch('frametrace.downloads.subprocess.Popen') as popen:
                    for value in ('', ' ', 'Chrome', ' chrome', 'chrome ', 'chrome:Default', 'chrome+keyring', '/Users/X/Profile', 'chrome --verbose', '--cookies', True, 1, [], {}):
                        for url in (BILI, 'https://vimeo.com/123456'):
                            with self.assertRaises(ValueError): manager.start(url, value)
                    for url in (video()['url'], 'https://www.douyin.com/video/1234567890123456789'):
                        with self.assertRaises(ValueError): manager.start(url, 'chrome')
                    popen.assert_not_called()
            finally: manager.close()

    def test_diagnostic_allowlist(self):
        for raw, expected in [('could not decrypt cookies','浏览器登录状态读取失败'), ('HTTP Error 412','HTTP 412'), ('Requested format is not available','无可用的所请求格式'), ('unrecognized error','已隐藏')]:
            message = download_error(raw, 'https://example.invalid/?access_token=secret', Path('/Users/X/Profile'), authorized=True)
            self.assertIn(expected, message)
            self.assertNotIn('secret',message)
            self.assertNotIn('/Users',message)
        for raw in (PRIVATE, 'Authorization: Bearer secret', 'https://example.invalid/?access_token=secret', '/Users/X/Profile'):
            message=download_error(raw,BILI,None,authorized=True)
            self.assertTrue(all(x not in message for x in ('secret','SESSDATA','Bearer','/Users','access_token','https://')))

    def test_http_contract_safe_failure_preserves_success(self):
        with workspace_temp('auth-http-') as tmp:
            with serving(Path(tmp)) as owned:
                owned.downloads.executable='dummy'
                saved=request(owned,'POST','/api/library',video(BILI),201)['item']
                output=Path(tmp)/'downloads'/'existing.mp4'; output.parent.mkdir(parents=True,exist_ok=True); output.write_bytes(b'previous successful media')
                owned.store.record_download(BILI,'a'*32,['existing.mp4'])
                before=owned.store.get(saved['id'])
                with patch('frametrace.downloads.subprocess.Popen',side_effect=DummyProcess) as popen:
                    for choice in ('chrome','edge','firefox',None):
                        task=request(owned,'POST','/api/downloads',{'url':BILI,'browser_cookies':choice},202)['task']
                        finished(owned.downloads,task)
                        result=request(owned,'GET','/api/downloads/'+task['id'])['task']
                        if choice:
                            self.assertTrue(all(x not in json.dumps(result) for x in ('secret','SESSDATA','Bearer','/Users/X/Profile','access_token')))
                        self.assertEqual(owned.store.get(saved['id']),before)
                        self.assertEqual(output.read_bytes(),b'previous successful media')
                    for choice in ('','chrome:Default','chrome --cookies',True,[],{}):
                        request(owned,'POST','/api/downloads',{'url':BILI,'browser_cookies':choice},400)
                    for url in (video()['url'],'https://www.douyin.com/video/1234567890123456789'):
                        request(owned,'POST','/api/downloads',{'url':url,'browser_cookies':'chrome'},400)
                    self.assertEqual(popen.call_count,4)
                self.assertNotIn('browser_cookies',json.dumps(request(owned,'GET','/api/settings')))
