"""Offline API/storage regression using disposable databases and mocked providers."""
import subprocess
import json
import unittest
from pathlib import Path
from urllib.parse import quote
from unittest.mock import patch
from tests.helpers import workspace_temp
from tests.smoke_v09 import serving, request
from tests.test_vimeo_oembed import Response, public
from frametrace.thumbnails import ThumbnailError

class PatchApiTests(unittest.TestCase):
    def test_bilibili_vimeo_discover_save_duplicate_library_and_proxy_failure(self):
        cases = [
            ('bilibili', 'https://www.bilibili.com/video/BV1xx411c7mD/', 'https://www.bilibili.com/video/BV1xx411c7mD/', 'https://i0.hdslb.com/bfs/archive/cover.jpg'),
            ('vimeo', 'https://vimeo.com/1237757917?autoplay=1&muted=1&stream_id=c3RyZWFtLTEyMzQ%3D', 'https://vimeo.com/1237757917', 'https://i.vimeocdn.com/video/12345.jpg'),
        ]
        with workspace_temp('v0102-api-') as temporary, serving(Path(temporary)) as owned:
            folder = owned.store.create_folder('Keep folder')
            for source, url, canonical, thumbnail in cases:
                with self.subTest(source=source):
                    item = request(owned, 'POST', '/api/library', {'url':canonical, 'title':'User title', 'notes':'Keep note', 'tags':['Keep tag'], 'folder_id':folder['id']}, 201)['item']
                    owned.resolver.executable = 'mock' if source == 'bilibili' else None
                    info = {'webpage_url':canonical,'title':'Server title','uploader':'Server author','thumbnail':thumbnail}
                    response = Response(public(video_id=1237757917), url='https://vimeo.com/api/oembed.json?url='+quote(canonical,safe=''))
                    with patch('frametrace.tools.subprocess.run', return_value=subprocess.CompletedProcess([],0,json.dumps(info),'')) as run, patch('frametrace.tools.urlopen', return_value=response) as opened:
                        found = request(owned,'GET','/api/discover?q='+quote(url,safe='')+'&source='+source)['items'][0]
                    self.assertEqual(found['url'],canonical)
                    self.assertEqual(found['thumbnail_url'],thumbnail)
                    self.assertTrue(found['verified'])
                    if source == 'vimeo':
                        run.assert_not_called()
                        self.assertEqual(opened.call_args.args[0].full_url,'https://vimeo.com/api/oembed.json?url='+quote(canonical,safe=''))
                    else:
                        opened.assert_not_called()
                    found.update(notes='spoof',tags=['spoof'],folder_id=None,thumbnail_url='https://evil.invalid/a')
                    for _ in range(2):
                        result = request(owned,'POST','/api/library',found)
                        self.assertFalse(result['created'])
                        for key in ('id','title','notes','tags','folder_id','created_at','updated_at'):
                            self.assertEqual(result['item'][key],item[key],key)
                        self.assertEqual(result['item']['thumbnail_url'],thumbnail)
                    persisted=request(owned,'GET',f"/api/library/{item['id']}")['item']
                    self.assertEqual(persisted['thumbnail_url'],thumbnail)
                    with patch('frametrace.thumbnails.fetch_thumbnail',side_effect=ThumbnailError('offline')):
                        request(owned,'GET',f"/api/library/{item['id']}/thumbnail",expected=502)
                    self.assertEqual(request(owned,'GET',f"/api/library/{item['id']}")['item'],persisted)
