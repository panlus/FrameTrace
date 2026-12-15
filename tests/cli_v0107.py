"""Actual bundled yt-dlp, local JSON and synthetic file:// only; no platform/network."""
import json, os, subprocess, sys
from pathlib import Path
from tests.helpers import ROOT, workspace_temp
from frametrace.downloads import MERGE_FORMAT, PROGRESSIVE_FORMAT, PROGRESS_PREFIX, RESULT_PREFIX, progress_values

def main():
    results=[]
    with workspace_temp('cli107-') as tmp:
        root=Path(tmp).resolve();env={**os.environ,'TEMP':str(root),'TMP':str(root)}
        def run(args):
            result=subprocess.run([str(ROOT/'tools/yt-dlp.exe'),'--ignore-config','--no-cache-dir',*args],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=60,env=env)
            assert result.returncode==0,(result.returncode,result.stderr)
            return result
        fixture=ROOT/'tests/fixtures/formats-v0107.json'
        for label,args,expected in [
            ('resolution_first',['--format',MERGE_FORMAT,'--format-sort','res','--format-sort-force','--merge-output-format','mp4/mkv'],'webm-2160+audio'),
            ('old_mp4_priority',['--format','bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/b'],'mp4-1080'),
            ('no_ffmpeg_progressive',['--format',PROGRESSIVE_FORMAT],'mp4-1080')]:
            result=run(['--simulate','--load-info-json',str(fixture),'--print','%(format_id)s',*args])
            assert result.stdout.strip()==expected,(label,result.stdout)
            results.append({'case':label,'selected':result.stdout.strip(),'exit':result.returncode})
        source=root/'synthetic.mp4';source.write_bytes(b'offline synthetic bytes\n'*16000)
        info={'id':'local107','title':'Synthetic offline fixture','extractor':'fixture','url':source.as_uri(),'ext':'mp4','vcodec':'h264','acodec':'aac'}
        local=root/'local.json';local.write_text(json.dumps(info),encoding='utf-8')
        output=root/'output';output.mkdir()
        result=run(['--enable-file-urls','--load-info-json',str(local),'--no-simulate','--format',PROGRESSIVE_FORMAT,
            '--progress','--newline','--progress-delta','0.5','--progress-template','download:'+PROGRESS_PREFIX+'%(progress)j',
            '--progress-template','postprocess:FRAMETRACE_POST:%(progress.status)s','--print','after_move:'+RESULT_PREFIX+'%()j',
            '--paths',str(output),'--output','fixture.%(ext)s'])
        progress=[json.loads(line[len(PROGRESS_PREFIX):]) for line in result.stdout.splitlines() if line.startswith(PROGRESS_PREFIX)]
        finals=[json.loads(line[len(RESULT_PREFIX):]) for line in result.stdout.splitlines() if line.startswith(RESULT_PREFIX)]
        assert progress and any(p['status']=='downloading' for p in progress) and progress[-1]['status']=='finished',(result.stdout,result.stderr)
        assert 'FRAMETRACE_POST:started' in result.stderr
        assert len(finals)==1 and Path(finals[0]['filepath']).read_bytes()==source.read_bytes()
        assert all(progress_values(p)['percent'] is None or 0<=progress_values(p)['percent']<=100 for p in progress)
        results.append({'case':'real_progress_template_local_file','progress_channel':'stdout','postprocess_channel':'stderr','final_channel':'stdout','statuses':[p['status'] for p in progress],
                        'progress_fields':sorted(set().union(*(p.keys() for p in progress))),'synthetic_bytes':source.stat().st_size,'exit':0})
    assert not root.exists()
    print(json.dumps({'results':results,'external_network':False,'platform_download':False,'temporary_data_removed':True},indent=2))
if __name__=='__main__':main()
