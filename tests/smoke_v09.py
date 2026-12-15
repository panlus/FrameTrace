"""Offline HTTP smoke against real built assets and isolated database fixtures."""
from contextlib import contextmanager
import http.client
import json
from pathlib import Path
import socket
import threading

import server
from tests.helpers import ROOT, video, workspace_temp
from tests.test_api import EntryAssetParser


@contextmanager
def serving(data, ui="auto", handler=None):
    owned = server.create_server(port=0, data_dir=data, tool_path=None, ui=ui)
    if handler is not None:
        owned.RequestHandlerClass = handler
    thread = threading.Thread(target=owned.serve_forever, kwargs={"poll_interval": .01})
    thread.start()
    try:
        yield owned
    finally:
        owned.shutdown()
        owned.server_close()
        thread.join(timeout=3)
        assert not thread.is_alive(), "Owned QA listener did not stop"
        with socket.socket() as probe:
            probe.settimeout(.2)
            assert probe.connect_ex(("127.0.0.1", owned.server_port)) != 0


def request(owned, method, path, body=None, expected=200):
    conn = http.client.HTTPConnection("127.0.0.1", owned.server_port, timeout=5)
    try:
        headers = {"Content-Type": "application/json"} if body is not None else {}
        conn.request(method, path, json.dumps(body, ensure_ascii=False).encode() if body is not None else None, headers)
        response = conn.getresponse()
        content = response.read()
        assert response.status == expected, (method, path, response.status, content)
        mime = response.getheader("Content-Type", "")
        return json.loads(content) if "application/json" in mime else (mime, content)
    finally:
        conn.close()


def smoke():
    results = []
    with workspace_temp("v09-http-") as temporary:
        for mode in ("auto", "react", "legacy"):
            with serving(Path(temporary) / mode, mode) as owned:
                assert owned.ui == ("legacy" if mode == "legacy" else "react")
                mime, document = request(owned, "GET", "/")
                assert "text/html" in mime
                entries = EntryAssetParser()
                entries.feed(document.decode("utf-8"))
                assert entries.assets
                for path, expected_mime in entries.assets:
                    assert not path.startswith(("http:", "https:", "//"))
                    mime, content = request(owned, "GET", "/" + path.lstrip("/"))
                    assert expected_mime in mime and content
                assert request(owned, "GET", "/api/library")["total"] == 0
                folder = request(owned, "POST", "/api/folders", {"name": "isolated purple", "color": "purple", "icon": "layers"}, 201)["folder"]
                item = request(owned, "POST", "/api/library", video(), 201)["item"]
                request(owned, "PATCH", f"/api/library/{item['id']}", {"folder_id": folder["id"], "notes": "isolated note", "tags": ["v09"]})
                persisted = request(owned, "GET", f"/api/library/{item['id']}")["item"]
                assert persisted["folder_id"] == folder["id"] and persisted["notes"] == "isolated note" and persisted["tags"] == ["v09"]
                assert request(owned, "GET", "/api/folders")["items"][0]["color"] == "purple"
                request(owned, "POST", "/api/analyze", {"url": item["url"]}, 501)
                request(owned, "POST", "/api/downloads", {"url": item["url"]}, 503)
                request(owned, "GET", "/api/nonexistent", expected=404)
                request(owned, "GET", "/data/frametrace.db", expected=403)
                results.append({"requested": mode, "selected": owned.ui, "entry_assets": len(entries.assets), "owned_port": owned.server_port, "isolated_folder_notes_tags_persisted": True, "production_data_used": False})
            results[-1]["owned_port_closed"] = True
    evidence = ROOT / "tests/evidence-v09"
    evidence.mkdir(exist_ok=True)
    (evidence / "http-smoke.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    smoke()
