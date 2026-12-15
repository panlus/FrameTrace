"""Offline browser QA server with a disposable copy of the real three bookmarks.

Only copied data can be edited. External thumbnails and discovery requests are
blocked; discovery returns clearly labeled copied metadata fixtures. The stop
file stops this server only. It self-expires after 30 minutes as a final bound.
"""
import json
import os
from pathlib import Path
import sqlite3
import time

import server
from tests.helpers import ROOT, workspace_temp
from tests.smoke_v08 import serving


class OfflinePreviewHandler(server.Handler):
    def end_headers(self):
        # A second policy intersects the normal app policy, blocking remote media.
        self.send_header("Content-Security-Policy", "img-src 'self' data:; connect-src 'self'; media-src 'self'")
        super().end_headers()

    def _api(self, path, query):
        if self.command in ("GET", "HEAD") and path == "/api/discover":
            count = 3 if query.get("q", [""])[0] == "3" else 1
            items = self.server.store.list()["items"][:count]
            for item in items:
                item.update(saved=True, bookmark_id=item["id"], report_available=False)
            self._json({"status": "results", "items": items, "message": "离线 UI 验收夹具：来自隔离数据库的已收藏资料，不是外部搜索结果。"})
            return
        super()._api(path, query)


def main():
    evidence = ROOT / "tests/evidence-v08"
    evidence.mkdir(exist_ok=True)
    stop = evidence / "preview.stop"
    stop.unlink(missing_ok=True)
    with workspace_temp("v08-browser-") as directory:
        data = Path(directory)
        with sqlite3.connect((ROOT / "data/frametrace.db").as_uri() + "?mode=ro", uri=True) as original:
            with sqlite3.connect(data / "frametrace.db") as copied:
                original.backup(copied)
                copied.execute("UPDATE bookmarks SET thumbnail_url=NULL")
                copied.commit()
        (data / "settings.json").write_bytes((ROOT / "data/settings.json").read_bytes())
        with serving(data, "react", OfflinePreviewHandler) as owned:
            details = {"pid": os.getpid(), "port": owned.server_port, "url": f"http://127.0.0.1:{owned.server_port}", "stop_file": str(stop), "data_dir": str(data), "production_writes": False, "network_discovery": False, "stopped": False}
            ready = evidence / "preview-server.json"
            ready.write_text(json.dumps(details, indent=2) + "\n", encoding="utf-8")
            print("QA_READY " + details["url"], flush=True)
            try:
                deadline = time.monotonic() + 1800
                while time.monotonic() < deadline and not stop.exists():
                    time.sleep(.2)
            finally:
                stop.unlink(missing_ok=True)
        details["stopped"] = True
        ready.write_text(json.dumps(details, indent=2) + "\n", encoding="utf-8")
    print("QA_STOPPED_PORT_CLOSED_AND_TEMP_REMOVED", flush=True)


if __name__ == "__main__":
    main()
