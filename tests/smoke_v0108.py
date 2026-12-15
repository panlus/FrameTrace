from tests.stream_fixture import StreamFixture
"""v0.10.8 real loopback HTTP, isolated DB, fake download process."""
import json
from pathlib import Path
import sys
import time
from unittest.mock import patch
from frametrace.downloads import RESULT_PREFIX
from tests.helpers import ROOT, workspace_temp, video
from tests.offline_v0106 import guard
from tests.smoke_v09 import serving, request
from tests.test_api import EntryAssetParser


def smoke():
    results=[]
    with workspace_temp('smoke108-') as tmp:
        data=Path(tmp)
        with serving(data) as owned:
            assert request(owned,'GET','/api/health')['version']=='0.10.8'
            assert request(owned,'GET','/api/settings')['capabilities']=={'custom_output_paths':False,'download_preferences':False}
            mime,html=request(owned,'GET','/')
            assert html==(ROOT/'frontend/dist/index.html').read_bytes()
            parser=EntryAssetParser(); parser.feed(html.decode())
            for path,expected in parser.assets:
                mime,body=request(owned,'GET','/'+path.lstrip('/'))
                assert expected in mime and body==(ROOT/'frontend/dist'/path.lstrip('/')).read_bytes()
            owned.downloads.executable='offline-mock'
            saved=request(owned,'POST','/api/library',video(),201)['item']
            state={'code':0}
            class Process(StreamFixture):
                def __init__(self,args,**kwargs):
                    self.target=Path(args[args.index('--paths')+1]); self.returncode=state['code']
                    assert kwargs['shell'] is False
                def output_fixture(self,timeout=None):
                    p=self.target/'fixture.mkv'; p.write_bytes(b'offline mock media; no playback claim')
                    info={'filepath':str(p),'title':'汉字','uploader':'日本の作者','requested_formats':[{'vcodec':'vp9','acodec':'none'},{'vcodec':'none','acodec':'opus'}]}
                    return RESULT_PREFIX+json.dumps(info),'ERROR: [youtube] fixture: Requested format is not available' if self.returncode else ''
                def poll(self):return self.returncode
            with patch('frametrace.downloads.find_ffmpeg',return_value=ROOT/'tools/ffmpeg.exe'),patch('frametrace.downloads.subprocess.Popen',side_effect=Process):
                for url in ('https://youtu.be/dQw4w9WgXcQ','https://www.bilibili.com/video/BV1xx411c7mD/'):
                    response=request(owned,'POST','/api/downloads',{'url':url},202)
                    task=response['task']
                    for _ in range(200):
                        task=request(owned,'GET','/api/downloads/'+task['id'])['task']
                        if task['status'] in ('completed','failed'):break
                        time.sleep(.005)
                    assert task['status']=='completed',task
                    assert len(task['files'])==1 and '/' not in task['files'][0]
                    assert '汉字 - 日本の作者' in task['files'][0]
                    results.append({'url':task['url'],'task_id':task['id'],'status':task['status']})
                state['code']=1
                task=request(owned,'POST','/api/downloads',{'url':video()['url']},202)['task']
                for _ in range(200):
                    task=request(owned,'GET','/api/downloads/'+task['id'])['task']
                    if task['status'] in ('completed','failed'):break
                    time.sleep(.005)
                assert task['status']=='failed' and 'Requested format is not available' in task['message']
                assert owned.store.get(saved['id'])['download']['id']==results[0]['task_id']
        with serving(data) as restarted:
            tasks=request(restarted,'GET','/api/downloads')['tasks']
            assert len(tasks)==2 and all(t['status']=='completed' for t in tasks)
            assert restarted.store.get(saved['id'])['downloaded']
    assert not data.exists()
    print(json.dumps({'version':'0.10.8','mock_downloads':results,'failed_retry_preserves_success':True,
                      'restart_persistence':True,'assets_byte_verified':True,'settings_capabilities_false':True,
                      'temporary_data_removed':True,'owned_servers_closed':True,'real_download':False},ensure_ascii=False,indent=2))

if __name__=='__main__':
    sys.addaudithook(guard)
    smoke()
