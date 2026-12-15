"""Task-owned browser QA fixture: random port, isolated data, explicit stop file."""
import json
import threading
import time
from pathlib import Path
from server import create_server
from tests.helpers import workspace_temp, video


def main():
    evidence = Path(__file__).parent / '.tmp' / 'v05-qa'
    evidence.mkdir(parents=True, exist_ok=True)
    stop = evidence / 'ui.stop'
    stop.unlink(missing_ok=True)
    with workspace_temp('ui-v05-') as directory:
        data = Path(directory)
        server = create_server(0, data, tool_path=None)
        first = server.store.create_folder('构图研究', color='cyan', icon='image')
        second = server.store.create_folder('节奏研究', color='purple', icon='film')
        server.store.save(video('https://www.youtube.com/watch?v=k2OVPycHNfA',
                                title='离线验收 A · 报告示例', tags=['构图', 'Cinematic'], folder_id=first['id']))
        server.store.save(video('https://vimeo.com/20351423', source='vimeo',
                                title='离线验收 B · 文件验证', tags=['节奏'], folder_id=second['id']))
        server.store.save(video('https://www.bilibili.com/video/BV1xx411c7mD', source='bilibili',
                                title='离线验收 C · 反复编辑', tags=['构图', '测试'], notes='原始测试笔记'))
        # Nonempty test artifact exercises the existing file-verification branch, not a real download.
        artifact = data / 'downloads' / ('a' * 32) / 'qa.mp4'
        artifact.parent.mkdir(parents=True, exist_ok=True)
        artifact.write_bytes(b'isolated QA file verification fixture')
        server.store.record_download('https://vimeo.com/20351423', 'a' * 32, [('a' * 32) + '/qa.mp4'])
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .1})
        thread.start()
        (evidence / 'ui-server.json').write_text(json.dumps({'port': server.server_port}), encoding='utf-8')
        print(f'QA_READY http://127.0.0.1:{server.server_port}', flush=True)
        try:
            deadline = time.monotonic() + 900
            while time.monotonic() < deadline and not stop.exists():
                time.sleep(.2)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
            assert not thread.is_alive()
            stop.unlink(missing_ok=True)
    print('QA_STOPPED_AND_TEMP_REMOVED', flush=True)


if __name__ == '__main__':
    main()
