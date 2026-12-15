"""Offline v0.4 HTTP smoke + immutable production invariants; no production writes.

Run from the workspace with ``python -B -m tests.smoke_v04``.
Add ``--check-production`` only for the recorded pre-launch delivery baseline.
All mutations use a disposable workspace-local database and disabled extraction.
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import sqlite3
import threading
from contextlib import closing, contextmanager
from pathlib import Path

from server import create_server
from tests.helpers import video, workspace_temp


ROOT = Path(__file__).resolve().parents[1]
DB_SHA256 = "38db26d60117fd65cbb05d13c2eb356d927cebf5a1176b64062b27a5b18a8b9e"
SETTINGS_SHA256 = "f49e610d6fe589a716d7b1218fdc420178562c1d7b0fbb5fd5542b4aada473f0"
LINKS = ("https://www.youtube.com/watch?v=k2OVPycHNfA", "https://vimeo.com/20351423")


def production_invariants():
    """Read bytes and immutable SQLite only; never construct a production store."""
    path = ROOT / "data" / "frametrace.db"
    assert not path.with_name(path.name + "-wal").exists(), "Close production before this immutable check."
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    settings_digest = hashlib.sha256((path.parent / "settings.json").read_bytes()).hexdigest()
    assert digest == DB_SHA256, "Production DB differs from the recorded pre-edit baseline."
    assert settings_digest == SETTINGS_SHA256, "Production settings differ from the pre-edit baseline."
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        rows = db.execute("SELECT * FROM bookmarks ORDER BY id").fetchall()
        identities = db.execute("SELECT id,url,folder_id FROM bookmarks ORDER BY id").fetchall()
        schema = db.execute("PRAGMA user_version").fetchone()[0]
        assert identities == [(1, LINKS[0], 1), (2, LINKS[1], None)]
        assert schema == 2, "Production migration must wait until the user launches v0.4."
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reports'").fetchone()
    return {"database_sha256": digest, "database_bytes": path.stat().st_size,
            "schema_version": schema, "bookmark_count": len(rows),
            "bookmark_records_sha256": hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest(),
            "settings_sha256": settings_digest, "real_report_count": 0}


@contextmanager
def serving(data):
    server = create_server(0, data, tool_path=None)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .01})
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        assert not thread.is_alive(), "Smoke server failed to stop."


def request(server, method, path, body=None, expected=200):
    payload = None if body is None else json.dumps(body).encode()
    headers = {} if body is None else {"Content-Type": "application/json"}
    connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    try:
        connection.request(method, path, payload, headers)
        response = connection.getresponse()
        content = response.read()
        assert response.status == expected, (method, path, response.status, content)
        if "application/json" in response.getheader("Content-Type", ""):
            return json.loads(content)
        assert content
        return response.getheader("Content-Type", ""), content
    finally:
        connection.close()


def smoke():
    checks = []
    assets = sorted(p for p in (ROOT / "frontend").rglob("*")
                    if p.is_file() and p.suffix in (".js", ".css"))
    with workspace_temp("smoke-v04-") as folder:
        data = Path(folder)
        with serving(data) as server:
            health = request(server, "GET", "/api/health")
            assert health["version"] == "0.4.0"
            assert not health["capabilities"]["analysis"] and not health["capabilities"]["reports"]
            assert "text/html" in request(server, "GET", "/")[0]
            for asset in assets:
                mime, _ = request(server, "GET", "/" + asset.relative_to(ROOT / "frontend").as_posix())
                assert ("javascript" if asset.suffix == ".js" else "text/css") in mime
            checks.append("all_local_js_css_and_entrypoint_http_200")
            first = request(server, "POST", "/api/folders", {"name": "Legacy"}, 201)["folder"]
            assert (first["color"], first["icon"]) == ("blue", "folder")
            second = request(server, "POST", "/api/folders",
                             {"name": "Study", "color": "green", "icon": "film"}, 201)["folder"]
            updated = request(server, "PATCH", f"/api/folders/{second['id']}", {"color": "cyan"})["folder"]
            assert (updated["color"], updated["icon"]) == ("cyan", "film")
            request(server, "PATCH", f"/api/folders/{second['id']}", {"color": "bad; color:red"}, 400)
            item = request(server, "POST", "/api/library",
                           video(LINKS[0], notes="Preserved note 01:24", tags=["framing"], folder_id=first["id"]), 201)["item"]
            request(server, "POST", "/api/library", video(LINKS[1]), 201)
            moved = request(server, "PATCH", f"/api/library/{item['id']}", {"folder_id": second["id"]})["item"]
            assert moved["notes"] == item["notes"] and moved["tags"] == item["tags"]
            folders = request(server, "GET", "/api/folders")
            assert [f["count"] for f in folders["items"]] == [0, 1]
            assert (folders["total"], folders["unclassified"]) == (2, 1)
            checks.append("folder_attributes_crud_and_native_move_api_counts")
            settings = request(server, "GET", "/api/settings")
            # An existing preference; all other values/defaults/capabilities remain intact.
            assert isinstance(settings["settings"]["glow_enabled"], bool)
            glow_enabled = not settings["settings"]["glow_enabled"]
            expected_settings = {**settings, "settings": {**settings["settings"], "glow_enabled": glow_enabled}}
            assert request(server, "PATCH", "/api/settings", {"glow_enabled": glow_enabled}) == expected_settings
            request(server, "POST", "/api/analyze", {"url": LINKS[0]}, 501)
            library = request(server, "GET", "/api/library")
            assert library["total"] == 2 and sum(bool(i["report_available"]) for i in library["items"]) == 0
            assert request(server, "GET", "/api/downloads")["tasks"] == []
            checks.append("analysis_501_zero_real_reports_zero_downloads")
        with serving(data) as reopened:
            moved = request(reopened, "GET", f"/api/library/{item['id']}")["item"]
            assert moved["folder_id"] == second["id"]
            assert moved["notes"] == item["notes"] and moved["tags"] == item["tags"]
            assert request(reopened, "GET", "/api/settings") == expected_settings
            folders = request(reopened, "GET", "/api/folders")
            assert [f["count"] for f in folders["items"]] == [0, 1]
            assert (folders["items"][1]["color"], folders["items"][1]["icon"]) == ("cyan", "film")
            request(reopened, "DELETE", f"/api/folders/{second['id']}")
            cleared = request(reopened, "GET", f"/api/library/{item['id']}")["item"]
            assert cleared["folder_id"] is None and cleared["notes"] == item["notes"]
            assert request(reopened, "GET", "/api/folders")["unclassified"] == 2
            checks.append("restart_persists_move_attributes_settings_and_delete_unclassifies")
    return {"checks": checks, "static_assets_checked": len(assets),
            "isolated_database_removed": not data.exists(), "test_servers_stopped": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-production", action="store_true",
                        help="Compare the immutable v0.3 production DB and settings against the delivery baseline.")
    args = parser.parse_args()
    before = production_invariants() if args.check_production else None
    result = smoke()
    after = production_invariants() if args.check_production else None
    assert after == before
    evidence = {"before": before, "after": after} if args.check_production else {}
    print(json.dumps({"status": "passed", **evidence, **result}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
