"""Offline v0.5 smoke. All writes are in disposable workspace-local databases."""
from pathlib import Path
from urllib.parse import urlencode
import json

from tests.helpers import video, workspace_temp
from tests.smoke_v04 import serving, request

ROOT = Path(__file__).resolve().parents[1]


def smoke():
    ports = []
    assets = sorted(p for p in (ROOT / 'frontend').rglob('*')
                    if p.suffix in {'.js', '.css'} and p.is_file())
    with workspace_temp('smoke-v05-') as directory:
        data = Path(directory)
        with serving(data) as server:
            ports.append(server.server_port)
            health = request(server, 'GET', '/api/health')
            assert health['version'] == '0.5.0'
            assert not health['capabilities']['reports']
            assert not health['capabilities']['analysis']
            assert 'text/html' in request(server, 'GET', '/')[0]
            for asset in assets:
                mime, _ = request(server, 'GET', '/' + asset.relative_to(ROOT / 'frontend').as_posix())
                assert ('javascript' if asset.suffix == '.js' else 'text/css') in mime
            assert request(server, 'GET', '/api/tags') == {'tags': []}
            folder = request(server, 'POST', '/api/folders',
                             {'name': '隔离验收', 'color': 'purple', 'icon': 'film'}, 201)['folder']
            item = request(server, 'POST', '/api/library', video(
                'https://www.bilibili.com/video/BV1xx411c7mD', source='bilibili',
                title='离线验收 Bilibili', tags=['构图', '测试', 'Cinematic'],
                notes='第一版笔记', folder_id=folder['id']), 201)['item']
            request(server, 'POST', '/api/library', video(
                'https://vimeo.com/12345678', source='vimeo', tags=['构图']), 201)
            request(server, 'POST', '/api/library', video(
                'https://vimeo.com/23456789', source='vimeo', tags=['构图测试']), 201)
            def library(**filters):
                return request(server, 'GET', '/api/library?' + urlencode(filters))
            assert library(tag='构图', folder='all')['filtered'] == 2
            assert library(tag='构图', folder=folder['id'])['filtered'] == 1
            assert library(tag='构图', source='bilibili', q='离线')['filtered'] == 1
            assert library(tag='cinematic')['filtered'] == 1
            assert library(tag='图')['filtered'] == 0
            endpoint = f"/api/library/{item['id']}"
            for tags, notes in [(['构图', 'NewTag'], '第二版笔记'), ([], ''), (['测试'], '重新编辑')]:
                changed = request(server, 'PATCH', endpoint, {'tags': tags, 'notes': notes})['item']
                reopened = request(server, 'GET', endpoint)['item']
                assert changed['id'] == item['id'] == reopened['id']
                assert reopened['tags'] == tags and reopened['notes'] == notes
            catalog = {tag['name']: tag['count'] for tag in request(server, 'GET', '/api/tags')['tags']}
            assert catalog['NewTag'] == 0 and catalog['Cinematic'] == 0
            assert catalog['构图'] == 1 and catalog['测试'] == 1
            assert request(server, 'GET', '/api/library')['total'] == 3
            request(server, 'PATCH', '/api/settings', {'glow_enabled': False, 'reduced_motion': True})
            request(server, 'POST', '/api/analyze', {'url': item['url']}, 501)
        with serving(data) as server:
            ports.append(server.server_port)
            assert request(server, 'GET', endpoint)['item']['notes'] == '重新编辑'
            assert {tag['name']: tag['count'] for tag in request(server, 'GET', '/api/tags')['tags']} == catalog
            settings = request(server, 'GET', '/api/settings')['settings']
            assert settings['glow_enabled'] is False and settings['reduced_motion'] is True
            current = request(server, 'GET', '/api/library')
            assert current['total'] == 3 and not any(i['report_available'] for i in current['items'])
            assert not any(i['downloaded'] for i in current['items'])
            assert request(server, 'GET', '/api/folders')['items'][0]['color'] == 'purple'
    return {'status': 'passed', 'static_assets': len(assets), 'owned_ports_stopped': ports,
            'isolated_database_removed': not data.exists(),
            'checks': ['exact_cross_folder_combined_filters', 'three_reedits_same_id',
                       'retained_zero_usage_vocabulary', 'restart_preserves_settings_and_tags',
                       'zero_real_reports_and_downloads', 'all_static_assets_http_200']}


if __name__ == '__main__':
    print(json.dumps(smoke(), ensure_ascii=False, indent=2))
