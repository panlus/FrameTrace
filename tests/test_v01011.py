"""Local open contract: fixture media only; startfile is always mocked."""
import http.client
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.helpers import workspace_temp, video
from tests.smoke_v09 import serving, request

TASK = 'a' * 32


class OpenDownloadTests(unittest.TestCase):
    def fixture(self, owned, legacy=False):
        relative = f'{TASK}/fixture.mp4' if legacy else 'fixture.mp4'
        path = owned.store.download_directory / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'fixture only')
        owned.store.record_download(video()['url'], TASK, [relative])
        return path

    def test_root_legacy_persisted_and_active(self):
        with workspace_temp('open111-') as tmp, serving(Path(tmp)) as owned:
            with patch('server.os.startfile', create=True) as start, patch('server.sys.platform', 'win32'):
                for legacy in (False, True):
                    media = self.fixture(owned, legacy)
                    for active in (False, True):
                        owned.downloads._tasks.clear()
                        if active:
                            owned.downloads._tasks[TASK] = {'id': TASK, 'url': video()['url'], 'status': 'completed'}
                        for action, target in [('file', media), ('folder', media.parent)]:
                            self.assertEqual(request(owned, 'POST', f'/api/downloads/{TASK}/open-{action}', {}), {'ok': True})
                            self.assertEqual(start.call_args.args, (str(target),))

    def test_status_id_methods_body_and_missing(self):
        with workspace_temp('open-deny-') as tmp, serving(Path(tmp)) as owned:
            with patch('server.os.startfile', create=True) as start, patch('server.sys.platform', 'win32'):
                media = self.fixture(owned)
                for action in ('file', 'folder'):
                    endpoint = f'/api/downloads/{TASK}/open-{action}'
                    for method in ('GET', 'HEAD', 'DELETE'):
                        if method == 'HEAD':
                            conn = http.client.HTTPConnection('127.0.0.1', owned.server_port)
                            conn.request(method, endpoint); response = conn.getresponse(); response.read()
                            self.assertEqual(response.status, 404); conn.close()
                        else: request(owned, method, endpoint, expected=404)
                    for body in ({'path': str(media)}, {'file': 'fixture.mp4'}, {'url': video()['url']}, {'action': 'file'}):
                        request(owned, 'POST', endpoint, body, 400)
                    for query in ('path=C:/private.mp4', 'file=fixture.mp4', 'url=https://example.invalid', 'action=file'):
                        request(owned, 'POST', endpoint+'?'+query, {}, 400)
                    for status in ('queued', 'running', 'failed', 'error', 'missing'):
                        owned.downloads._tasks[TASK] = {'id': TASK, 'url': video()['url'], 'status': status}
                        request(owned, 'POST', endpoint, {}, 404)
                    owned.downloads._tasks.clear()
                    for bad in ('b'*32, 'A'*32, 'a'*31, 'a'*33, '../'+TASK, TASK+':x', '%2e%2e', TASK+'%00'):
                        request(owned, 'POST', f'/api/downloads/{bad}/open-{action}', {}, 404)
                media.unlink()
                request(owned, 'POST', f'/api/downloads/{TASK}/open-file', {}, 404)
                media.write_bytes(b'')
                request(owned, 'POST', f'/api/downloads/{TASK}/open-folder', {}, 404)
                start.assert_not_called()

    def test_record_path_rejection(self):
        with workspace_temp('open-path-') as tmp, serving(Path(tmp)) as owned:
            media = self.fixture(owned)
            other = owned.store.download_directory / ('b'*32) / 'fixture.mp4'
            other.parent.mkdir(); other.write_bytes(b'other task')
            with patch('server.os.startfile', create=True) as start, patch('server.sys.platform', 'win32'):
                for path in ('../fixture.mp4', 'a/../../fixture.mp4', '/fixture.mp4', 'C:/fixture.mp4', 'fixture.mp4:ads', 'x\\fixture.mp4', 'b'*32+'/fixture.mp4', 'fixture.exe'):
                    with owned.store._connect() as db:
                        db.execute('UPDATE download_records SET files=? WHERE task_id=?', (json.dumps([path]), TASK))
                    for action in ('file','folder'):
                        request(owned, 'POST', f'/api/downloads/{TASK}/open-{action}', {}, 404)
                self.fixture(owned)
                # Exercise each ancestor/link rejection without requiring Windows symlink privileges.
                original_symlink, original_junction = Path.is_symlink, Path.is_junction
                for name, original, target in [('is_symlink', original_symlink, media), ('is_junction', original_junction, media.parent)]:
                    with patch.object(Path, name, lambda p, original=original, target=target: p == target or original(p)):
                        request(owned, 'POST', f'/api/downloads/{TASK}/open-folder', {}, 404)
                start.assert_not_called()

    def test_request_guards_and_safe_system_errors(self):
        with workspace_temp('open-guard-') as tmp, serving(Path(tmp)) as owned:
            self.fixture(owned)
            endpoint = f'/api/downloads/{TASK}/open-folder'
            with patch('server.os.startfile', create=True) as start, patch('server.sys.platform', 'win32'):
                for extra in ({'Host': 'evil.invalid'}, {'Origin': 'https://evil.invalid'}, {'Sec-Fetch-Site': 'cross-site'}):
                    conn = http.client.HTTPConnection('127.0.0.1', owned.server_port)
                    conn.request('POST', endpoint, '{}', {'Content-Type':'application/json', **extra})
                    response = conn.getresponse(); response.read()
                    self.assertEqual(response.status,403)
                    self.assertIsNone(response.getheader('Access-Control-Allow-Origin')); conn.close()
                start.assert_not_called()
                with patch('server.sys.platform', 'linux'):
                    request(owned, 'POST', endpoint, {}, 501)
                start.assert_not_called()
                start.side_effect = OSError('C:/private/location/secret')
                result = request(owned, 'POST', endpoint, {}, 500)
                self.assertEqual(result['error']['code'], 'open_failed')
                self.assertNotIn('private', json.dumps(result))

    def test_unregistered_completed_and_superseded_task(self):
        with workspace_temp('open-record-') as tmp, serving(Path(tmp)) as owned:
            with patch('server.os.startfile', create=True) as start, patch('server.sys.platform', 'win32'):
                self.fixture(owned)
                owned.downloads._tasks['b'*32] = {'id':'b'*32, 'url':video()['url'], 'status':'completed'}
                request(owned, 'POST', '/api/downloads/'+ 'b'*32 + '/open-file', {}, 404)
                with owned.store._connect() as db:
                    db.execute('DELETE FROM download_records')
                request(owned, 'POST', f'/api/downloads/{TASK}/open-folder', {}, 404)
                start.assert_not_called()
