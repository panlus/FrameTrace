"""Bounded offline browser QA; isolated data is removed on shutdown.

Run from the project root: python -B -m tests.ui_preview
Stop early by creating tests/.tmp/ui-preview.stop. Default lifetime: 120 seconds.
"""
import argparse
from pathlib import Path
import tempfile
import threading
import time

from server import WORKSPACE, create_server


def main():
    parser = argparse.ArgumentParser(description="Bounded isolated UI preview")
    parser.add_argument("--seconds", type=int, default=120, choices=range(1, 181), metavar="1..180")
    args = parser.parse_args()
    root = WORKSPACE / "tests" / ".tmp"
    root.mkdir(exist_ok=True)
    stop = root / "ui-preview.stop"
    stop.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(prefix="ui-", dir=root) as directory:
        server = create_server(port=8876, data_dir=Path(directory), tool_path=None)
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1})
        worker.start()
        try:
            deadline = time.monotonic() + args.seconds
            while time.monotonic() < deadline and not stop.exists():
                time.sleep(0.2)
        except KeyboardInterrupt:
            pass
        finally:
            server.shutdown()
            server.server_close()
            worker.join(timeout=5)
            stop.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
