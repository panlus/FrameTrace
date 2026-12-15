"""Isolated browser fixture; stop with tests/.tmp/v06-qa/ui.stop or after 90 seconds.

No production data, network extraction, real download, or OS process termination.
"""
import json
from pathlib import Path
import time

from tests.helpers import workspace_temp, video
from tests.smoke_v06 import serving


def main():
    evidence = Path(__file__).parent / '.tmp' / 'v06-qa'
    evidence.mkdir(parents=True, exist_ok=True)
    stop = evidence / 'ui.stop'
    stop.unlink(missing_ok=True)
    with workspace_temp('ui-v06-') as directory:
        data = Path(directory)
        with serving(data) as server:
            blue = server.store.create_folder('蓝色 · 镜头研究', color='blue', icon='image')
            purple = server.store.create_folder('紫色 · 空间与动态实验', color='purple', icon='layers')
            server.store.save(video('https://www.youtube.com/watch?v=k2OVPycHNfA',
                title='离线验收 A · 短标题', author='Fixture A',
                tags=['构图'], folder_id=blue['id']))
            server.store.save(video('https://vimeo.com/20351423', source='vimeo',
                title='离线验收 B · 用较长标题检查同排卡片、动作栏与底部工具的对齐',
                author='Fixture B', tags=['节奏', '镜头语言', 'Lighting'], notes='保留的笔记；可重复编辑。',
                folder_id=purple['id'], duration=212))
            server.store.save(video('https://www.bilibili.com/video/BV1xx411c7mD', source='bilibili',
                title='离线验收 C · 未分类', author='Fixture C', tags=[], notes='', duration=522))
            # Exercise actual existing-file validation using a labeled test artifact.
            artifact = data / 'downloads' / ('b' * 32) / 'qa-fixture.mp4'
            artifact.parent.mkdir(parents=True, exist_ok=True)
            artifact.write_bytes(b'isolated existing-file QA fixture; not downloaded media')
            server.store.record_download('https://vimeo.com/20351423', 'b' * 32,
                                         [('b' * 32) + '/qa-fixture.mp4'])
            details = {'port': server.server_port, 'url': f'http://127.0.0.1:{server.server_port}',
                       'stop_file': str(stop), 'production_untouched': True}
            (evidence / 'ui-server.json').write_text(json.dumps(details, indent=2), encoding='utf-8')
            print('QA_READY ' + details['url'], flush=True)
            try:
                deadline = time.monotonic() + 90
                while time.monotonic() < deadline and not stop.exists():
                    time.sleep(.2)
            finally:
                stop.unlink(missing_ok=True)
        details['stopped'] = True
        (evidence / 'ui-server.json').write_text(json.dumps(details, indent=2), encoding='utf-8')
    print('QA_STOPPED_PORT_CLOSED_AND_TEMP_REMOVED', flush=True)


if __name__ == '__main__':
    main()
