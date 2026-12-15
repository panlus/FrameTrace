"""Offline fixed Bilibili public-detail and bounded search regressions."""
import io
import json
import subprocess
import sys
import time
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request
from frametrace import tools

AV = 'https://www.bilibili.com/video/av123/'
BV = 'BV1xx411c7mD'
BV_URL = 'https://www.bilibili.com/video/' + BV + '/'
PIC = 'https://i0.hdslb.com/bfs/archive/test.jpg'

def payload(**changes):
    return {'code': 0, 'data': dict(aid=123, bvid=BV, title='TD 中文 TouchDesigner', pic=PIC,
             owner={'name': '作者 Creator'}, duration=42, pubdate=1767225600, desc='公开 description', **changes)}

class Response(io.BytesIO):
    status = 200
    def __init__(self, body, endpoint, headers=None):
        super().__init__(body)
        self.endpoint = endpoint
        self.headers = headers or {}
    def geturl(self):
        return self.endpoint

class BiliDetailTests(unittest.TestCase):
    def public(self, url=AV, info=None, raw=None, final=None, headers=None):
        key = 'aid=123' if url == AV else 'bvid=' + BV
        endpoint = 'https://api.bilibili.com/x/web-interface/view?' + key
        response = Response(raw if raw is not None else json.dumps(info or payload()).encode(), final or endpoint, headers)
        opener = Mock()
        opener.open.return_value = response
        with patch.object(tools, 'build_opener', return_value=opener) as build:
            result = tools._bili_public(url)
        args = build.call_args.args
        self.assertIsInstance(args[0], ProxyHandler)
        self.assertEqual(args[0].proxies, {})
        self.assertIsInstance(args[1], tools._BiliNoRedirect)
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, endpoint)
        self.assertEqual(set(dict(request.header_items())), {'Accept', 'User-agent'})
        self.assertEqual(opener.open.call_args.kwargs['timeout'], 1.5)
        self.assertTrue(response.closed)
        return result

    def test_success_av_bv_identity_unicode_and_mapping(self):
        for url in (AV, BV_URL):
            item = self.public(url)
            self.assertEqual(item['url'], url)
            self.assertEqual(item['title'], 'TD 中文 TouchDesigner')
            self.assertEqual(item['thumbnail_url'], PIC)
            self.assertEqual(item['author'], '作者 Creator')
            self.assertEqual(item['duration'], 42)
            self.assertEqual(item['published_at'], '2026-01-01')
            self.assertEqual(item['description_snippet'], '公开 description')
            self.assertFalse(item['verified'])
            self.assertIsNone(item['metadata_resolved_at'])

    def test_identity_mismatch_and_malformed_data(self):
        for url, changes in ((AV, {'aid': 124}), (BV_URL, {'bvid': 'BV2xx411c7mD'}),
                             (AV, {'aid': True}), (AV, {'bvid': 'invalid'}), (AV, {'title': ''})):
            info = payload(); info['data'].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.public(url, info)
        for info in ({'code': -412}, {'code': 0, 'data': []}, {'code': True}):
            with self.assertRaises(ValueError): self.public(info=info)

    def test_redirects_and_response_endpoint_denied(self):
        for target in ('http://127.0.0.1/a', 'https://api.bilibili.com/x/other',
                       'https://api.bilibili.com/x/web-interface/view?aid=124', 'https://evil.example/'):
            with self.assertRaises(URLError):
                tools._BiliNoRedirect().redirect_request(Request('https://api.bilibili.com/'), None, 302, '', {}, target)
            with self.assertRaises(ValueError): self.public(final=target)

    def test_size_bounds_and_bad_json(self):
        for raw in (b' ' * (tools.BILI_MAX_BYTES + 1), b'not json', b'[]'):
            with self.assertRaises(ValueError): self.public(raw=raw)
        for length in ('262145', '-1', 'unknown'):
            with self.assertRaises(ValueError): self.public(headers={'Content-Length': length})

    def test_thumbnail_and_optional_field_safety(self):
        for pic in ('https://127.0.0.1/a', 'https://i0.hdslb.com.evil.example/a', 'https://i.ytimg.com/a'):
            info = payload(); info['data'].update(pic=pic, owner=None, duration=True, pubdate='bad', desc={})
            item = self.public(info=info)
            self.assertIsNone(item['thumbnail_url'])
            self.assertEqual(item['author'], '')
            self.assertIsNone(item['duration'])
            self.assertIsNone(item['published_at'])

    def test_http_412_errors_close_and_do_not_retry(self):
        for code in (412, 403, 500):
            error = HTTPError('https://api.bilibili.com/', code, 'blocked', {}, io.BytesIO())
            opener = Mock(); opener.open.side_effect = error
            with patch.object(tools, 'build_opener', return_value=opener), self.assertRaises(HTTPError):
                tools._bili_public(AV)
            self.assertTrue(error.closed)
            self.assertEqual(opener.open.call_count, 1)
        with patch.object(tools, 'build_opener') as build:
            build.return_value.open.side_effect = TimeoutError()
            with self.assertRaises(TimeoutError): tools._bili_public(AV)
            self.assertEqual(build.return_value.open.call_count, 1)

    def test_invalid_urls_never_open(self):
        urls = ['https://evil.example/video/av123/', 'https://www.bilibili.com/video/av123/?p=2',
                'https://www.bilibili.com/cheese/play/ss123', 'file:///a', 'av123',
                'https://www.bilibili.com/video/av1%26foo/', 'https://www.bilibili.com/video/av１２３/',
                'https://user@www.bilibili.com/video/av123/', AV + '?filter=evil']
        with patch.object(tools, 'build_opener') as build, patch.object(tools.subprocess, 'run') as run:
            for url in urls:
                with self.assertRaises((ValueError, tools.SourceError)): tools._bili_detail(url, 2)
                with self.assertRaises((ValueError, tools.SourceError)): tools._bili_public(url)
            build.assert_not_called(); run.assert_not_called()

    def discover(self, entries, detail=None, source='bilibili', query='TD'):
        resolver = tools.Resolver('offline')
        with patch.object(resolver, '_extract', return_value={'entries': entries}), patch.object(tools, '_bili_detail', **(detail or {'return_value': self.public()})) as api:
            result = resolver.discover(query, source)
        return result['items'], resolver, api

    def test_zero_one_seven_and_eight_original_candidates(self):
        for n in (0, 1, 7, 9):
            entries = [{'url': f'https://www.bilibili.com/video/av{i+123}/'} for i in range(n)]
            items, resolver, api = self.discover(entries)
            self.assertEqual(len(items), min(n, 8)); self.assertEqual(api.call_count, min(n, 8))
            self.assertFalse(resolver._cache)
            self.assertTrue(all(not v['verified'] for v in items))
        items, _, api = self.discover([None] * 8 + [{'url': AV}])
        self.assertEqual(items, []); api.assert_not_called()

    def test_only_missing_fields_and_complete_cards_skip(self):
        original = {'url': AV, 'title': 'Original', 'uploader': 'Original author', 'duration': 0,
                    'upload_date': '20200101', 'description': 'Keep'}
        items, resolver, api = self.discover([original])
        self.assertEqual(items[0]['title'], 'Original'); self.assertEqual(items[0]['author'], 'Original author')
        self.assertEqual(items[0]['duration'], 0); self.assertEqual(items[0]['published_at'], '2020-01-01')
        self.assertEqual(items[0]['description_snippet'], 'Keep'); self.assertEqual(items[0]['thumbnail_url'], PIC)
        self.assertFalse(resolver._cache)
        items, _, api = self.discover([dict(original, thumbnail=PIC)])
        api.assert_not_called()
        items, _, _ = self.discover([{'url': AV, 'thumbnail': PIC}])
        self.assertEqual(items[0]['title'], 'TD 中文 TouchDesigner')

    def test_first_failure_stops_and_keeps_all_links(self):
        entries = [{'url': f'https://www.bilibili.com/video/av{i+123}/'} for i in range(7)]
        for error in (HTTPError('', 412, '', {}, None), TimeoutError(), ValueError(),
                      subprocess.TimeoutExpired('worker', 2), HTTPError('', 500, '', {}, None)):
            items, resolver, api = self.discover(entries, {'side_effect': error})
            self.assertEqual(api.call_count, 1); self.assertEqual(len(items), 7)
            self.assertEqual(items[0]['title'], AV); self.assertFalse(resolver._cache)
        items, _, api = self.discover(entries, {'side_effect': [self.public(), ValueError()]})
        self.assertEqual(api.call_count, 2)
        self.assertEqual(items[0]['title'], 'TD 中文 TouchDesigner')
        self.assertEqual(items[1]['title'], entries[1]['url'])

    def test_stage_deadline_and_remaining_time(self):
        items = [tools.Resolver._search_video({'url': f'https://www.bilibili.com/video/av{i+123}/'}, 'bilibili') for i in range(7)]
        with patch.object(tools.time, 'monotonic', side_effect=[0, 0, 2, 4, 6, 8]), patch.object(tools, '_bili_detail', return_value=self.public()) as api:
            tools._bili_enrich(items)
        self.assertEqual(api.call_count, 4)
        self.assertEqual([c.args[1] for c in api.call_args_list], [8, 6, 4, 2])

    def test_dangerous_candidates_filtered_before_api(self):
        for entry in ({'url': 'https://evil.example/video/av123/', 'id': BV},
                      {'url': AV, 'original_url': 'https://127.0.0.1/'},
                      {'url': 'https://www.bilibili.com/cheese/play/ss123'},
                      {'url': AV, 'is_live': True}, {'url': AV, '_type': 'playlist'}):
            items, _, api = self.discover([entry]); self.assertEqual(items, []); api.assert_not_called()

    def test_youtube_td_touch_designer_and_direct_links_no_api(self):
        yt = 'https://www.youtube.com/watch?v=dQw4w9WgXcQ'
        for query in ('TD', 'touch designer'):
            items, _, api = self.discover([{'url': yt, 'title': 'Original', 'thumbnail': 'https://i.ytimg.com/a'}], source='youtube', query=query)
            api.assert_not_called(); self.assertEqual(items[0]['title'], 'Original')
        for url in (AV, BV_URL, yt, 'https://vimeo.com/123456789'):
            resolver = tools.Resolver('offline')
            with patch.object(resolver, '_extract', return_value={'webpage_url': url, 'title': 'Direct'}), patch.object(tools, '_bili_detail') as api:
                item = resolver.discover(url, 'bilibili')['items'][0]
            api.assert_not_called(); self.assertTrue(item['verified']); self.assertIsNotNone(resolver.confirmed(url))

    def test_worker_contract_and_timeout(self):
        item = self.public()
        with patch.object(tools.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, json.dumps(item), '')) as run:
            self.assertEqual(tools._bili_detail(AV, .7), item)
        self.assertEqual(run.call_args.kwargs['timeout'], .7)
        self.assertFalse(run.call_args.kwargs['shell'])
        self.assertEqual(run.call_args.args[0], [sys.executable, '-B', '-m', 'frametrace.tools', '--bili-detail', AV])
        for output in ('{}', '[]', 'x' * (tools.BILI_MAX_BYTES + 1)):
            with patch.object(tools.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, output, '')), self.assertRaises(ValueError):
                tools._bili_detail(AV, 8)

    def test_real_timeout_reaps_owned_process_without_network(self):
        # Exercise the same subprocess.run timeout contract with a sleeping local worker.
        real_run = subprocess.run
        processes = []
        real_popen = subprocess.Popen
        def tracked(*args, **kwargs):
            process = real_popen(*args, **kwargs); processes.append(process); return process
        def sleeping(args, **kwargs):
            return real_run([sys.executable, '-B', '-c', 'import time; time.sleep(30)'], **kwargs)
        started = time.monotonic()
        with patch.object(tools.subprocess, 'run', side_effect=sleeping), patch.object(subprocess, 'Popen', side_effect=tracked):
            with self.assertRaises(subprocess.TimeoutExpired): tools._bili_detail(AV, .15)
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(len(processes), 1); self.assertIsNotNone(processes[0].poll())

if __name__ == '__main__': unittest.main()
