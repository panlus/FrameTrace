"""Offline actual-build HTTP smoke with isolated data and mocked extraction."""
import json
import io
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

from tests.helpers import ROOT, workspace_temp
from tests.smoke_v09 import request, serving
from tests.test_api import EntryAssetParser
from tests.test_metadata_api import INFO, URL, extraction


class PublicOEmbed(io.BytesIO):
    status = 200
    headers = {"Content-Type": "application/json"}

    def __init__(self):
        super().__init__(json.dumps({"provider_name": "Vimeo", "provider_url": "https://vimeo.com/",
                                    "type": "video", "video_id": 123456789, "title": "Public fixture",
                                    "author_name": "Fixture author", "duration": 42,
                                    "upload_date": "2026-10-27 00:00:00",
                                    "thumbnail_url": "https://i.vimeocdn.com/video/123.jpg"}).encode())

    def geturl(self):
        return "https://vimeo.com/api/oembed.json?url=https%3A%2F%2Fvimeo.com%2F123456789"


def smoke():
    results = []
    with workspace_temp("v0101-http-") as temporary:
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
                assert health["version"] == "0.10.1"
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
                assert health["capabilities"]["vimeo_public_metadata"] is True
                vimeo = request(owned, "POST", "/api/library", {
                    "url": "https://vimeo.com/123456789", "title": "My title", "notes": "Keep Vimeo note",
                    "tags": ["keep"], "folder_id": folder["id"]}, 201)["item"]
                owned.resolver.executable = None
                with patch("frametrace.tools.urlopen", return_value=PublicOEmbed()) as public_request:
                    enriched = request(owned, "POST", f"/api/library/{vimeo['id']}/resolve", {})["item"]
                assert public_request.call_count == 1 and enriched["verified"]
                for field in ("title", "notes", "tags", "folder_id", "created_at", "updated_at"):
                    assert enriched[field] == vimeo[field], field
                with patch("frametrace.tools.urlopen", side_effect=URLError("offline mock")):
                    failure = request(owned, "POST", f"/api/library/{vimeo['id']}/resolve", {}, 502)
                assert failure["error"]["code"] == "public_metadata_unavailable"
                assert request(owned, "GET", f"/api/library/{vimeo['id']}")["item"] == enriched
                bili = request(owned, "POST", "/api/library", {
                    "url": "https://www.bilibili.com/video/BV1xx411c7mD/", "notes": "Keep Bili note"}, 201)["item"]
                owned.resolver.executable = "offline-mock"
                bili_info = {**INFO, "webpage_url": bili["url"], "thumbnail": "http://untrusted.invalid/no.jpg",
                             "thumbnails": [{"url": "http://i0.hdslb.com/bfs/archive/cover.jpg", "width": 1280}]}
                from types import SimpleNamespace
                with patch("frametrace.tools.subprocess.run", return_value=SimpleNamespace(returncode=0, stdout=json.dumps(bili_info), stderr="")):
                    bili_updated = request(owned, "POST", f"/api/library/{bili['id']}/resolve", {})["item"]
                assert bili_updated["thumbnail_url"] == "https://i0.hdslb.com/bfs/archive/cover.jpg"
                assert bili_updated["notes"] == bili["notes"]
                cover_route = f"/api/library/{bili['id']}/thumbnail"
                cover = b"\xff\xd8\xff\xe0fixture"
                with patch("frametrace.thumbnails.fetch_thumbnail", return_value=("image/jpeg", cover)) as fetched:
                    assert request(owned, "GET", cover_route) == ("image/jpeg", cover)
                    assert request(owned, "GET", cover_route) == ("image/jpeg", cover)
                    assert fetched.call_count == 1
                request(owned, "GET", cover_route + "?url=https://untrusted.invalid/a", expected=400)
                assert request(owned, "GET", f"/api/library/{bili['id']}")["item"] == bili_updated
                request(owned, "GET", "/data/frametrace.db", expected=403)
                request(owned, "POST", "/api/analyze", {"url": URL}, 501)
                results.append({"requested": mode, "selected": owned.ui, "entry_assets": len(assets.assets),
                                "owned_port": owned.server_port, "metadata": "mocked only",
                                "missing_tool_503": True, "user_fields_preserved": True,
                                "vimeo_public_reparse_mocked": True, "failed_reparse_preserved_metadata": True,
                                "bili_candidate_normalized": True, "saved_cover_cache_mocked": True,
                                "no_download_tasks": True, "production_data_used": False})
            results[-1]["owned_port_closed"] = True
        assert not list(Path(temporary).rglob("*.mp4"))
    output = ROOT / "tests/evidence-v0.10.1/http-smoke.json"
    output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    smoke()
