"""Offline actual-build HTTP smoke with isolated data and mocked extraction."""
import json
from pathlib import Path

from tests.helpers import ROOT, workspace_temp
from tests.smoke_v09 import request, serving
from tests.test_api import EntryAssetParser
from tests.test_metadata_api import INFO, URL, extraction


def smoke():
    results = []
    with workspace_temp("v010-http-") as temporary:
        for mode in ("auto", "react", "legacy"):
            with serving(Path(temporary) / mode, mode) as owned:
                assert owned.ui == ("legacy" if mode == "legacy" else "react")
                mime, document = request(owned, "GET", "/")
                assert "text/html" in mime
                assets = EntryAssetParser()
                assets.feed(document.decode("utf-8"))
                assert assets.assets
                for path, expected_mime in assets.assets:
                    assert not path.startswith(("http:", "https:", "//"))
                    asset_mime, content = request(owned, "GET", "/" + path.lstrip("/"))
                    assert expected_mime in asset_mime and content
                health = request(owned, "GET", "/api/health")
                assert health["version"] == "0.10.0"
                assert not health["capabilities"]["metadata_resolution"]
                assert "setup-yt-dlp.cmd" in health["metadata_setup"]
                request(owned, "GET", "/api/settings")
                assert not (Path(temporary) / mode / "settings.json").exists()
                folder = request(owned, "POST", "/api/folders", {"name": "Isolated purple", "color": "purple", "icon": "layers"}, 201)["folder"]
                item = request(owned, "POST", "/api/library", {"url": URL, "notes": "Keep note", "tags": ["v010"], "folder_id": folder["id"]}, 201)["item"]
                route = f"/api/library/{item['id']}/resolve"
                failure = request(owned, "POST", route, {}, 503)
                assert failure["error"]["code"] == "tool_missing"
                assert request(owned, "GET", f"/api/library/{item['id']}")["item"] == item
                owned.resolver.executable = "offline-mock"
                with extraction() as run:
                    updated = request(owned, "POST", route, {})["item"]
                assert updated["verified"] and updated["title"] == INFO["title"]
                assert updated["published_at"] == "2026-10-25"
                assert "--skip-download" in run.call_args.args[0]
                for key in ("id", "url", "notes", "tags", "folder_id", "created_at", "updated_at"):
                    assert updated[key] == item[key], key
                assert request(owned, "GET", "/api/folders")["items"][0]["color"] == "purple"
                assert request(owned, "GET", "/api/downloads")["tasks"] == []
                request(owned, "GET", "/data/frametrace.db", expected=403)
                request(owned, "POST", "/api/analyze", {"url": URL}, 501)
                results.append({"requested": mode, "selected": owned.ui, "entry_assets": len(assets.assets),
                                "owned_port": owned.server_port, "metadata": "mocked only",
                                "missing_tool_503": True, "user_fields_preserved": True,
                                "no_download_tasks": True, "production_data_used": False})
            results[-1]["owned_port_closed"] = True
        assert not list(Path(temporary).rglob("*.mp4"))
    output = ROOT / "tests/evidence-v0.10/http-smoke.json"
    output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    smoke()
