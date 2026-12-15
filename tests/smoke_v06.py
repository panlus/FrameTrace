"""Offline v0.6 HTTP/DB smoke; only disposable workspace-local data is written.

Run ``python -B -m tests.smoke_v06``. No production data is opened and no
external service or extractor is contacted. Each owned server proves closure.
"""
from contextlib import closing, contextmanager
import hashlib
import json
from pathlib import Path
import socket
import sqlite3
import threading
from urllib.parse import urlencode

from server import create_server
from tests.helpers import video, workspace_temp
from tests.smoke_v04 import request

ROOT = Path(__file__).resolve().parents[1]


def assert_port_closed(port):
    with socket.socket() as probe:
        probe.settimeout(.2)
        assert probe.connect_ex(('127.0.0.1', port)) != 0, f'Owned port {port} is still listening'


@contextmanager
def serving(data):
    """Own a fresh loopback listener and stop only this exact server object."""
    server = create_server(0, data, tool_path=None, ui='legacy')
    thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .01})
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        assert not thread.is_alive(), 'Owned smoke server thread failed to stop'
        assert_port_closed(server.server_port)


def library_state(server):
    return {name: request(server, 'GET', '/api/' + name)
            for name in ('library', 'folders', 'tags', 'downloads')}


def load_static_assets(server):
    mime, document = request(server, 'GET', '/')
    assert 'text/html' in mime and b'v0.6' in document
    assert b'id="parsed-preview"' in document
    assets = sorted(p for p in (ROOT / 'frontend').rglob('*')
                    if p.is_file() and p.suffix in {'.js', '.css'}
                    and not p.is_relative_to(ROOT / 'frontend' / 'dist'))
    for asset in assets:
        path = '/' + asset.relative_to(ROOT / 'frontend').as_posix()
        mime, content = request(server, 'GET', path)
        assert ('javascript' if asset.suffix == '.js' else 'text/css') in mime, (path, mime)
        assert content == asset.read_bytes(), path
    return len(assets)


def smoke():
    ports = []
    with workspace_temp('smoke-v06-') as directory:
        data = Path(directory)
        with serving(data) as server:
            ports.append(server.server_port)
            health = request(server, 'GET', '/api/health')
            assert health['version'] == '0.6.0'
            assert not any(health['capabilities'][key] for key in ('reports', 'analysis', 'download', 'yt_dlp'))
            before_static = library_state(server)
            asset_count = load_static_assets(server)
            assert library_state(server) == before_static
            assert before_static['library']['total'] == 0
            assert before_static['tags'] == {'tags': []}
            purple = request(server, 'POST', '/api/folders',
                             {'name': '空间参考', 'color': 'purple', 'icon': 'layers'}, 201)['folder']
            blue = request(server, 'POST', '/api/folders',
                           {'name': '节奏参考', 'color': 'blue', 'icon': 'film'}, 201)['folder']
            item = request(server, 'POST', '/api/library', video(
                'https://www.bilibili.com/video/BV1xx411c7mD', source='bilibili',
                title='隔离验收：卡片归类', tags=['测试标签', '构图'], notes='保留的笔记',
                folder_id=purple['id']), 201)['item']
            request(server, 'POST', '/api/library', video(
                'https://vimeo.com/20351423', source='vimeo', title='报告关联验收',
                tags=['构图'], folder_id=blue['id']), 201)
            endpoint = f"/api/library/{item['id']}"
            for folder_id in (blue['id'], None, purple['id']):
                changed = request(server, 'PATCH', endpoint, {'folder_id': folder_id})['item']
                assert changed['folder_id'] == folder_id
                assert changed['id'] == item['id'] and changed['notes'] == item['notes']
                assert changed['tags'] == item['tags']
                folders = request(server, 'GET', '/api/folders')
                expected = {purple['id']: int(folder_id == purple['id']),
                            blue['id']: 1 + int(folder_id == blue['id'])}
                assert {f['id']: f['count'] for f in folders['items']} == expected
                assert folders['unclassified'] == int(folder_id is None)
                assert folders['total'] == 2
            for tags, notes in [(['构图', '临时词'], '第二版'), ([], ''), (['测试标签'], '最终笔记')]:
                changed = request(server, 'PATCH', endpoint, {'tags': tags, 'notes': notes})['item']
                assert request(server, 'GET', endpoint)['item'] == changed
            catalog = request(server, 'GET', '/api/tags')
            assert {t['name']: t['count'] for t in catalog['tags']} == {'测试标签': 1, '构图': 1, '临时词': 0}
            query = urlencode({'tag': '测试标签', 'folder': purple['id'], 'source': 'bilibili'})
            assert request(server, 'GET', '/api/library?' + query)['filtered'] == 1
            settings = request(server, 'PATCH', '/api/settings',
                               {'glow_enabled': False, 'reduced_motion': True})['settings']
            expected_state = library_state(server)
            load_static_assets(server)
            assert library_state(server) == expected_state
            request(server, 'POST', '/api/analyze', {'url': item['url']}, 501)
        with serving(data) as server:
            ports.append(server.server_port)
            assert library_state(server) == expected_state
            assert request(server, 'GET', '/api/settings')['settings'] == settings
            item = request(server, 'GET', endpoint)['item']
            assert item['notes'] == '最终笔记' and item['folder_id'] == purple['id']
            assert not any(i['report_available'] or i['downloaded'] for i in expected_state['library']['items'])
            assert expected_state['downloads']['tasks'] == []
            with closing(sqlite3.connect(data / 'frametrace.db')) as db:
                assert db.execute('PRAGMA user_version').fetchone()[0] == 4
                assert db.execute('SELECT count(*) FROM bookmarks').fetchone()[0] == 2
                assert db.execute('SELECT count(*) FROM bookmarks WHERE author = ?', ('Studio Example',)).fetchone()[0] == 0
                assert db.execute('SELECT count(*) FROM tag_catalog WHERE name IN (?, ?)',
                                  ('空间设计', '程序化动画')).fetchone()[0] == 0
        settings_digest = hashlib.sha256((data / 'settings.json').read_bytes()).hexdigest()
    return {'status': 'passed', 'version': '0.6.0', 'schema': 4,
            'static_assets_http_200_and_byte_identical': asset_count,
            'owned_ports_closed': ports, 'isolated_database_removed': not data.exists(),
            'isolated_settings_sha256': settings_digest,
            'checks': ['static_loading_never_seeds_demo', 'same_patch_folder_move_and_exact_counts',
                       'notes_tags_preserved_by_move', 'repeated_edit_and_global_tag_filter',
                       'restart_preserves_library_folders_tags_settings', 'no_fake_download_or_report']}


if __name__ == '__main__':
    print(json.dumps(smoke(), ensure_ascii=False, indent=2))
