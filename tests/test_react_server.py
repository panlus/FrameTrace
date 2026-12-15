"""React activation and routing QA using only isolated workspace fixtures."""
import hashlib
import http.client
import json
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import server
from tests.helpers import ROOT, workspace_temp


class _ReactFixture:
    def setUp(self):
        self.temp = workspace_temp("react-selection-")
        self.root = Path(self.temp.name)
        self.frontend = self.root / "frontend"
        self.frontend.mkdir()
        (self.frontend / "index.html").write_text("<h1>Legacy fixture</h1>", encoding="utf-8")
        self.dist = self.frontend / "dist"

    def tearDown(self):
        self.temp.cleanup()

    def build(self, index=None):
        (self.dist / "assets").mkdir(parents=True, exist_ok=True)
        (self.dist / "index.html").write_text(index or '<html><script type="module" src="/assets/app.js"></script><link rel="stylesheet" href="/assets/app.css"></html>', encoding="utf-8")
        (self.dist / "assets/app.js").write_text('document.title = "React fixture";', encoding="utf-8")
        (self.dist / "assets/app.css").write_text("body { color: cyan; }", encoding="utf-8")
        self.manifest = {"version": 1, "files": {
            path.relative_to(self.dist).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in (self.dist / "index.html", self.dist / "assets/app.js", self.dist / "assets/app.css")
        }}
        self.write_marker()

    def write_marker(self):
        (self.dist / ".frametrace-build.json").write_text(json.dumps(self.manifest), encoding="utf-8")


class ReactSelectionTests(_ReactFixture, unittest.TestCase):
    def assert_legacy(self):
        self.assertEqual(server.select_static_directory(self.root), (self.frontend, "legacy"))

    def test_existing_workspace_legacy_selection(self):
        root, mode = server.select_static_directory(ROOT, "legacy")
        self.assertEqual(mode, "legacy")
        self.assertEqual(root, ROOT / "frontend")
        self.assertTrue((root / "index.html").is_file())

    def test_missing_dist_selects_legacy(self):
        self.assert_legacy()

    def test_explicit_react_fails_before_creating_data(self):
        with patch.object(server, "WORKSPACE", self.root):
            with self.assertRaisesRegex(ValueError, "React"):
                server.create_server(port=0, data_dir=self.root / "data", tool_path=None, ui="react")
        self.assertFalse((self.root / "data").exists())

    def test_index_without_marker_is_not_a_verified_build(self):
        self.build()
        (self.dist / ".frametrace-build.json").unlink()
        self.assert_legacy()

    def test_complete_build_selects_react_automatically(self):
        self.build()
        self.assertEqual(server.select_static_directory(self.root), (self.dist, "react"))
        self.assertEqual(server.select_static_directory(self.root, "react"), (self.dist, "react"))

    def test_explicit_legacy_ignores_complete_build(self):
        self.build()
        self.assertEqual(server.select_static_directory(self.root, "legacy"), (self.frontend, "legacy"))

    def test_modified_asset_deactivates_build(self):
        self.build()
        (self.dist / "assets/app.js").write_text("changed", encoding="utf-8")
        self.assert_legacy()

    def test_missing_asset_deactivates_build(self):
        self.build()
        (self.dist / "assets/app.css").unlink()
        self.assert_legacy()

    def test_modified_index_deactivates_build(self):
        self.build()
        (self.dist / "index.html").write_text("partial", encoding="utf-8")
        self.assert_legacy()

    def test_malformed_marker_deactivates_build(self):
        self.build()
        (self.dist / ".frametrace-build.json").write_text("{", encoding="utf-8")
        self.assert_legacy()

    def test_manifest_path_traversal_is_rejected(self):
        self.build()
        self.manifest["files"]["../index.html"] = hashlib.sha256((self.frontend / "index.html").read_bytes()).hexdigest()
        self.write_marker()
        self.assert_legacy()

    def test_missing_referenced_asset_is_rejected_even_if_other_assets_match(self):
        self.build('<script src="/assets/missing.js"></script>')
        self.assert_legacy()

    def test_remote_entrypoint_dependency_is_rejected(self):
        self.build('<script src="https://example.invalid/app.js"></script>')
        self.assert_legacy()

    def test_invalid_ui_is_rejected(self):
        with self.assertRaises(ValueError):
            server.select_static_directory(self.root, "unknown")


class ReactHttpTests(_ReactFixture, unittest.TestCase):
    """Every HTTP request targets a temporary DB, never production data."""

    def setUp(self):
        super().setUp()
        self.build()
        with patch.object(server, "WORKSPACE", self.root):
            self.httpd = server.create_server(port=0, data_dir=self.root / "data", tool_path=None)
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)
        self.assertFalse(self.thread.is_alive())
        super().tearDown()

    def request(self, path, method="GET", headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=3)
        try:
            connection.request(method, path, headers=headers or {})
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def test_react_index_and_assets_are_served(self):
        status, headers, body = self.request("/")
        self.assertEqual(status, 200)
        self.assertIn(b"/assets/app.js", body)
        self.assertIn("text/html", headers["Content-Type"])
        for path, mime in (("/assets/app.js", "javascript"), ("/assets/app.css", "text/css")):
            status, headers, body = self.request(path)
            self.assertEqual(status, 200)
            self.assertIn(mime, headers["Content-Type"])

    def test_legacy_cannot_serve_a_nested_unselected_dist(self):
        self.httpd.static_dir, self.httpd.ui = server.select_static_directory(self.root, "legacy")
        status, _, body = self.request("/")
        self.assertEqual(status, 200)
        self.assertIn(b"Legacy fixture", body)
        self.assertEqual(self.request("/dist/index.html")[0], 403)

    def test_head_has_no_body(self):
        status, headers, body = self.request("/", "HEAD")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"")
        self.assertGreater(int(headers["Content-Length"]), 0)

    def test_unknown_api_and_bare_api_never_return_spa(self):
        for path in ("/api", "/api/unknown", "/api/missing.js"):
            with self.subTest(path=path):
                status, headers, body = self.request(path)
                self.assertEqual(status, 404)
                self.assertIn("application/json", headers["Content-Type"])
                self.assertIn("error", json.loads(body))

    def test_missing_static_asset_never_returns_spa(self):
        for path in ("/assets/missing.js", "/library"):
            self.assertIn(self.request(path)[0], (403, 404))

    def test_traversal_private_files_and_marker_are_not_served(self):
        for path in ("/../index.html", "/%2e%2e/index.html", "/assets/%2e%2e/%2e%2e/index.html", "/data/frametrace.db", "/.frametrace-build.json", "/assets%5capp.js"):
            with self.subTest(path=path):
                self.assertEqual(self.request(path)[0], 403)

    def test_health_still_uses_real_api(self):
        status, _, body = self.request("/api/health")
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(body)["capabilities"]["analysis"])
        status, _, body = self.request("/api/library")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["items"], [])

    def test_bare_api_origin_is_guarded(self):
        self.assertEqual(self.request("/api", headers={"Origin": "https://example.invalid"})[0], 403)

    def test_script_policy_remains_strict_and_react_style_attributes_work(self):
        _, headers, _ = self.request("/")
        policy = headers["Content-Security-Policy"]
        self.assertIn("script-src 'self';", policy)
        self.assertIn("style-src-attr 'unsafe-inline';", policy)
        self.assertIn("style-src-elem 'self' 'unsafe-inline';", policy)
        self.assertNotIn("unsafe-eval", policy)


if __name__ == "__main__":
    unittest.main()
