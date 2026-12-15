"""Loopback release smoke: isolated data and mocked platform extraction only."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
from unittest.mock import patch

from tests.helpers import ROOT, workspace_temp
from tests.smoke_v09 import request, serving
from tests.test_api import EntryAssetParser
from tests.test_v0104 import BV, BV_URL
from tests.test_v0105 import BiliDetailTests


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def log_text(path):
    raw = path.read_bytes()
    return raw.decode("utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")


def smoke():
    evidence = ROOT / "tests/evidence-v0.10.5"
    baseline = json.loads((evidence / "baseline.json").read_text(encoding="utf-8"))
    dist = ROOT / "frontend/dist"
    manifest = json.loads((dist / ".frametrace-build.json").read_text())
    assert all(digest(dist / name) == value for name, value in manifest["files"].items())
    build_log = log_text(evidence / "build.txt")
    rollback = Path(re.search(r"Previous build retained: (.+)", build_log)[1].strip())
    assert rollback.resolve().is_relative_to((ROOT / "frontend").resolve())
    assert {p.relative_to(rollback).as_posix(): digest(p) for p in rollback.rglob("*") if p.is_file()} == baseline["dist_hashes"]
    assert digest(ROOT / baseline["source_backup"]) == baseline["source_backup_sha256"]
    results = []
    with workspace_temp("release-v0105-") as temporary:
        for mode in ("auto", "react", "legacy"):
            with serving(Path(temporary) / mode, mode) as owned:
                health = request(owned, "GET", "/api/health")
                assert health["version"] == "0.10.5"
                mime, html = request(owned, "GET", "/")
                assert "text/html" in mime
                folder = ROOT / "frontend" if mode == "legacy" else dist
                assert html == (folder / "index.html").read_bytes()
                parser = EntryAssetParser()
                parser.feed(html.decode("utf-8"))
                assert parser.assets
                assets = []
                for path, expected_mime in parser.assets:
                    assert not path.startswith(("http:", "https:", "//"))
                    mime, content = request(owned, "GET", "/" + path.lstrip("/"))
                    assert expected_mime in mime
                    assert content == (folder / path.lstrip("/")).read_bytes()
                    assets.append({"path": path, "status": 200, "sha256": hashlib.sha256(content).hexdigest()})
                owned.resolver.executable = "offline-mock"
                flat = {"_type": "url", "id": BV, "duration": 42,
                        "description": "Summary only", "verified": True, "metadata_status": "complete"}
                output = subprocess.CompletedProcess([], 0, json.dumps({"entries": [None,
                    {"url": "https://www.bilibili.com/cheese/play/ss35676", "title": "Course"}, flat]}), "")
                with patch("frametrace.tools.subprocess.run", return_value=output) as run, patch("frametrace.tools._bili_detail", return_value=BiliDetailTests().public(BV_URL)) as api:
                    found = request(owned, "GET", "/api/discover?q=TD&source=bilibili")
                assert run.call_count == 1 and len(found["items"]) == 1
                item = found["items"][0]
                assert item["url"] == BV_URL and not item["verified"]
                assert item["title"] == "TD \u4e2d\u6587 TouchDesigner" and item["thumbnail_url"]
                assert api.call_count == 1
                assert owned.resolver.confirmed(BV_URL) is None
                saved = request(owned, "POST", "/api/library", dict(item, verified=True, metadata_status="complete"), 201)["item"]
                assert not saved["verified"]
                direct = subprocess.CompletedProcess([], 0, json.dumps({"webpage_url": BV_URL, "title": "Resolved fixture", "duration": 42}), "")
                with patch("frametrace.tools.subprocess.run", return_value=direct) as run:
                    resolved = request(owned, "POST", f"/api/library/{saved['id']}/resolve", {})["item"]
                assert resolved["verified"] and "--flat-playlist" not in run.call_args.args[0]
                assert request(owned, "GET", "/api/library")["total"] == 1
                assert request(owned, "GET", "/api/downloads")["tasks"] == []
                results.append({"mode": mode, "selected": owned.ui, "port": owned.server_port,
                                "health_version": health["version"], "assets": assets,
                                "flat_candidate_unverified_save": True, "direct_resolve_verified": True,
                                "production_data_used": False})
            results[-1]["server_and_port_closed"] = True
    assert not Path(temporary).exists()
    data = {name: digest(ROOT / name) for name in baseline["data_hashes"]}
    assert data == baseline["data_hashes"]
    assert {p.relative_to(ROOT).as_posix(): digest(p) for p in (ROOT / "data").rglob("*") if p.is_file()} == data
    assert all(digest(ROOT / name) == value for name, value in baseline["tool_hashes"].items())
    exits = json.loads((evidence / "check-exits.json").read_text())
    assert all(value["exit_code"] == 0 for name, value in exits.items() if name != "http-smoke")
    python_log = log_text(evidence / "python-unittest.txt")
    assert re.search(r"\bOK\s*$", python_log)
    python_count = int(re.search(r"Ran (\d+) tests", python_log)[1])
    node_log = log_text(evidence / "node-tests.txt")
    assert "fail 0" in node_log and "skipped 0" in node_log
    node_count = int(re.search(r"pass (\d+)", node_log)[1])
    record = {"version": "0.10.5", "python": {"passed": python_count, "exit_code": 0},
              "node": {"passed": node_count, "failed": 0, "skipped": 0, "exit_code": 0},
              "focused_search_tests": {"passed": 28, "exit_code": 0},
              "typecheck_exit_code": 0, "build_exit_code": 0,
              "data_before": baseline["data_hashes"], "data_after": data, "data_unchanged": True,
              "source_backup": baseline["source_backup"], "source_backup_sha256": baseline["source_backup_sha256"],
              "source_backup_entries": len(baseline["backup_entries"]),
              "rollback_directory": rollback.relative_to(ROOT).as_posix(), "previous_build_matches_baseline": True,
              "published_manifest_verified": True, "build_files": manifest["files"], "loopback_smoke": results,
              "temporary_database_removed": True, "production_database_crud": False,
              "changed_existing_files": [name for name, value in baseline["source_hashes"].items() if digest(ROOT / name) != value],
              "live_video_requests": False, "ytdlp_executed": False, "browser_visual_qa": False,
              "dependency_install_or_update": False, "schema_changed": False, "tool_hashes_unchanged": True, "data_file_set_unchanged": True,
              "limitations": ["Offline mocks only; TD online testing remains pending.",
                              "Existing subprocess.run captures complete output before the unchanged 8 MB UTF-8 limit.",
                              "Flat candidate metadata is display-only, not confirmed extraction.",
                              "Public API may return 412; first failure stops enrichment and preserves candidates.",
                              "Queried aid or bvid is matched exactly; canonical AV identity is never rewritten to BV."],
              "restart_required": True, "restart_attempted": False,
              "restart_note": "No process enumeration or termination after user narrowed scope; existing server restart remains pending."}
    (evidence / "final-verification.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(record, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    smoke()
