"""Offline v0.3 browser fixture. Isolated data, bounded lifetime, explicit stop file."""
import argparse
import threading
import time
from pathlib import Path
from server import create_server
from tests.helpers import workspace_temp, video


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--seconds', type=int, default=600, choices=range(1, 901))
    args = parser.parse_args()
    stop = Path(__file__).parent / '.tmp' / 'ui-v03.stop'
    stop.unlink(missing_ok=True)
    with workspace_temp('ui-v03-') as folder:
        server = create_server(8876, Path(folder), tool_path=None)
        server.store.create_folder('构图研究')
        server.store.save(video(title='离线验收样本 A', notes='保留原有笔记 01:24', tags=['构图', '光线']))
        server.store.save(video('https://vimeo.com/12345678', title='离线验收样本 B', source='vimeo', notes='第二条独立笔记', tags=['节奏']))
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.1})
        thread.start()
        print('OFFLINE_UI_READY http://127.0.0.1:8876', flush=True)
        try:
            deadline = time.monotonic() + args.seconds
            while time.monotonic() < deadline and not stop.exists():
                time.sleep(.2)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
            stop.unlink(missing_ok=True)
    print('OFFLINE_UI_CLOSED_AND_TEMP_REMOVED', flush=True)


if __name__ == '__main__':
    main()
