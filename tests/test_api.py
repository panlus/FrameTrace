import http.client
import json
import threading
import unittest
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import quote, urlsplit

from frametrace.sources import SOURCES
from frametrace.tools import ToolError
from server import Handler, create_server
from tests.helpers import video, workspace_temp


class EntryAssetParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.assets = []

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == "link" and "stylesheet" in attrs.get("rel", "").split():
            self.assets.append((attrs.get("href", ""), "text/css"))
        elif tag == "script" and attrs.get("src"):
            self.assets.append((attrs["src"], "javascript"))


class LocalApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = workspace_temp("api-")
        ui = "legacy" if self._testMethodName == "test_v06_health_and_all_javascript_modules" else "auto"
        self.server = create_server(port=0, data_dir=Path(self.temp.name), tool_path=None, ui=ui)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.temp.cleanup()

    def request(self, method, path, body=None, headers=None, raw=False):
        request_headers = dict(headers or {})
        if body is not None and not raw:
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
            request_headers.setdefault("Content-Type", "application/json")
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            connection.request(method, path, body=body, headers=request_headers)
            response = connection.getresponse()
            content = response.read()
            content_type = response.getheader("Content-Type", "")
            payload = json.loads(content) if "application/json" in content_type and content else content
            return response.status, dict(response.getheaders()), payload
        finally:
            connection.close()

    def test_bound_only_to_loopback_and_health_is_honest(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        status, _, data = self.request("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(data["app"], "FrameTrace")
        self.assertTrue(data["source_build"])
        self.assertNotIn("youtube", data["capabilities"]["download_sources"])
        self.assertFalse(data["capabilities"]["yt_dlp"])
        self.assertFalse(data["capabilities"]["download"])
        self.assertFalse(data["capabilities"]["analysis"])

    def test_static_entrypoint_is_real_and_has_security_headers(self):
        status, headers, data = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["Content-Type"])
        self.assertIn(b"FrameTrace", data)
        self.assertIn("Content-Security-Policy", headers)
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")

    def test_entrypoint_stylesheets_and_scripts_are_served_with_correct_mime(self):
        status, _, document = self.request("GET", "/")
        self.assertEqual(status, 200)
        parser = EntryAssetParser()
        parser.feed(document.decode("utf-8"))
        self.assertTrue(any(mime == "text/css" for _, mime in parser.assets), "entrypoint must load its stylesheet")
        self.assertTrue(any(mime == "javascript" for _, mime in parser.assets), "entrypoint must load its application script")
        for source, mime in parser.assets:
            with self.subTest(asset=source):
                parsed = urlsplit(source)
                self.assertFalse(parsed.scheme or parsed.netloc, "static assets must be local; no CDN")
                path = "/" + source.lstrip("/")
                status, headers, content = self.request("GET", path)
                self.assertEqual(status, 200)
                self.assertIn(mime, headers["Content-Type"])
                self.assertGreater(len(content), 0)

    def test_missing_tool_preview_only_links_to_original(self):
        url = "https://youtu.be/dQw4w9WgXcQ"
        status, _, preview = self.request("GET", "/api/discover?q=" + quote(url) + "&source=youtube")
        self.assertEqual(status, 200)
        self.assertEqual(preview["status"], "unverified")
        self.assertEqual(len(preview["items"]), 1)
        self.assertFalse(preview["items"][0]["verified"])
        self.assertFalse(preview["can_download"])
        self.assertNotIn("尝试下载", preview["message"])
        self.assertIsNone(preview["items"][0]["thumbnail_url"])
        self.assertEqual(preview["external_url"], preview["items"][0]["url"])

    def test_download_routes_depend_on_available_tools_and_running_services(self):
        downloads = self.server.downloads
        ffmpeg = Path(self.temp.name) / "ffmpeg.exe"
        ffmpeg.touch()
        with (patch("frametrace.downloads.find_ffmpeg", return_value=ffmpeg),
              patch.object(downloads, "cobalt", SimpleNamespace(process=None)),
              patch.object(downloads, "douyin_api", SimpleNamespace(process=SimpleNamespace(poll=lambda: 1)))):
            self.assertEqual(downloads.available_sources(), set())
            ffmpeg.with_name("ffprobe.exe").touch()
            sources = downloads.available_sources()
            self.assertTrue({"x", "mana", "vimeo", "tiktok"} <= sources)
            self.assertTrue({"douyin", "bilibili", "youtube"}.isdisjoint(sources))
            with patch.object(self.server.resolver, "resolve", side_effect=ToolError("missing", "tool_missing")):
                _, _, preview = self.request("GET", "/api/discover?q=" + quote("https://x.com/user/status/1234567890"))
                self.assertTrue(preview["can_download"])
                self.assertIn("尝试下载", preview["message"])
            with patch.object(downloads, "executable", "yt-dlp"), patch.object(downloads, "cobalt", None):
                self.assertIn("tiktok", downloads.available_sources())
                self.assertNotIn("x", downloads.available_sources())

    def test_saved_retry_reports_the_same_verdict_without_removing_a_bookmark(self):
        _, _, created = self.request("POST", "/api/library", video())
        item_id = created["item"]["id"]
        original = self.server.store.get(item_id)
        for code, expected, status in (("images_only", "unavailable", 502), ("deleted", "unavailable", 502),
                                       ("restricted", "unavailable", 502), ("timed_out", "unverified", 504)):
            with self.subTest(code=code), patch.object(self.server.resolver, "resolve", side_effect=ToolError("test", code)):
                http_status, _, response = self.request("POST", f"/api/library/{item_id}/resolve", {})
                self.assertEqual(http_status, status)
                self.assertEqual(response["error"]["code"], code)
                self.assertEqual(response["discovery"]["status"], expected)
                self.assertFalse(response["discovery"]["can_download"])
                self.assertEqual(self.server.store.get(item_id), original)

    def test_discovery_rejects_keywords_without_search_or_redirect_on_all_platforms(self):
        for source in SOURCES:
            with self.subTest(source=source):
                status, headers, data = self.request("GET", f"/api/discover?q=cinema&source={source}")
                self.assertEqual(status, 400)
                self.assertEqual(data["error"]["code"], "invalid_input")
                self.assertIn("视频链接", data["error"]["message"])
                self.assertNotIn("external_url", data)
                self.assertNotIn("location", {name.lower() for name in headers})

    def test_bookmark_crud_deduplication_and_search(self):
        status, _, created = self.request("POST", "/api/library", video())
        self.assertIn(status, (200, 201))
        self.assertTrue(created["created"])
        item_id = created["item"]["id"]
        _, _, duplicate = self.request("POST", "/api/library", video("https://youtu.be/dQw4w9WgXcQ"))
        self.assertFalse(duplicate["created"])
        self.assertEqual(duplicate["item"]["id"], item_id)
        status, _, updated = self.request("PATCH", f"/api/library/{item_id}", {"notes": "低照度布光", "tags": ["收藏", "光线"]})
        self.assertEqual(status, 200)
        self.assertEqual(updated["item"]["notes"], "低照度布光")
        status, _, listing = self.request("GET", "/api/library?q=" + quote("低照度"))
        self.assertEqual(status, 200)
        self.assertEqual(listing["total"], 1)
        self.assertEqual(listing["filtered"], 1)
        status, _, result = self.request("DELETE", f"/api/library/{item_id}")
        self.assertEqual(status, 200)
        self.assertTrue(result["ok"])
        self.assertEqual(self.request("GET", "/api/library")[2]["total"], 0)

    def test_download_unavailable_does_not_add_bookmark(self):
        status, _, data = self.request("POST", "/api/downloads", {"url": video()["url"]})
        self.assertIn(status, (501, 503, 424))
        self.assertTrue(data["error"]["message"])
        self.assertEqual(self.request("GET", "/api/library")[2]["total"], 0)
        self.assertEqual(self.request("GET", "/api/downloads")[2]["tasks"], [])

    def test_analysis_is_explicitly_unimplemented(self):
        status, _, data = self.request("POST", "/api/analyze", {"url": video()["url"]})
        self.assertEqual(status, 501)
        self.assertTrue(data["error"]["message"])
        self.assertEqual(self.request("GET", "/api/library")[2]["total"], 0)

    def test_invalid_video_is_rejected_without_persistence(self):
        for url in ["file:///C:/secret", "http://127.0.0.1:8765/api/health", "https://youtube.com.evil.test/watch?v=abc"]:
            with self.subTest(url=url):
                status, _, data = self.request("POST", "/api/library", video(url))
                self.assertEqual(status, 400)
                self.assertIn("error", data)
        self.assertEqual(self.request("GET", "/api/library")[2]["total"], 0)

    def test_directory_traversal_and_private_files_are_not_served(self):
        for path in ["/../server.py", "/%2e%2e/server.py", "/%2e%2e%5cserver.py", "/data/frametrace.db", "/.git/config", "/server.py"]:
            with self.subTest(path=path):
                status, _, data = self.request("GET", path)
                self.assertIn(status, (400, 403, 404))
                self.assertNotIn(b"def create_server", data if isinstance(data, bytes) else b"")

    def test_foreign_origin_and_host_are_rejected(self):
        status, _, _ = self.request("POST", "/api/library", video(), {"Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        status, _, _ = self.request("GET", "/api/health", headers={"Host": "evil.example"})
        self.assertIn(status, (400, 403, 421))
        self.assertEqual(self.request("GET", "/api/library")[2]["total"], 0)

    def test_early_rejections_discard_a_small_body_only_once(self):
        raw = b'{"sample":1}'
        with patch.object(Handler, "_discard_body", autospec=True, side_effect=Handler._discard_body) as drain:
            status, _, result = self.request("POST", "/api/library", raw,
                                             {"Origin": "https://example.invalid"}, raw=True)
            self.assertEqual((status, result["error"]["code"]), (403, "invalid_origin"))
            self.assertEqual(drain.call_args.args[1], len(raw))
            self.assertEqual(self.request("POST", "/api/no-such-route", {})[0], 404)
            self.assertEqual(drain.call_count, 2)
            self.assertEqual(self.request("POST", "/api/library", b"{bad", {"Content-Type": "application/json"},
                                          raw=True)[0], 400)
            self.assertEqual(self.request("GET", "/api/library")[2]["total"], 0)
            self.assertEqual(drain.call_count, 2)

    def test_external_navigation_can_load_ui_but_not_read_api(self):
        headers = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate"}
        self.assertEqual(self.request("GET", "/", headers=headers)[0], 200)
        self.assertEqual(self.request("GET", "/api/library", headers=headers)[0], 403)
        self.assertEqual(self.request("POST", "/api/library", video(), headers)[0], 403)

    def test_json_errors_and_bounded_request_body(self):
        status, _, _ = self.request("POST", "/api/library", b"{not json", {"Content-Type": "application/json"}, raw=True)
        self.assertEqual(status, 400)
        status, _, _ = self.request("POST", "/api/library", b"x", {"Content-Type": "text/plain"}, raw=True)
        self.assertIn(status, (400, 415))
        status, _, _ = self.request("POST", "/api/library", b"x" * 1100000, {"Content-Type": "application/json"}, raw=True)
        self.assertEqual(status, 413)

    def test_unknown_api_and_missing_bookmark(self):
        self.assertEqual(self.request("GET", "/api/not-a-route")[0], 404)
        self.assertEqual(self.request("PATCH", "/api/library/999999", {"notes": "missing"})[0], 404)

    def test_v06_health_and_all_javascript_modules(self):
        health = self.request("GET", "/api/health")[2]
        self.assertEqual(health["version"], "1.2.1")
        self.assertTrue(health["capabilities"]["tags"])
        self.assertTrue(health["capabilities"]["folders"])
        self.assertTrue(health["capabilities"]["persistent_downloads"])
        self.assertFalse(health["capabilities"]["reports"])
        for path in ("/js/app.js", "/js/api.js", "/js/components.js", "/js/reports.js", "/js/settings.js",
                     "/js/tags.js", "/js/folder-picker.js", "/js/demo-preview.js",
                     "/beam-adapter.css", "/demo-preview.css",
                     "/styles.css", "/glow.css", "/organization.css", "/reports.css", "/settings.css"):
            with self.subTest(path=path):
                status, headers, body = self.request("GET", path)
                self.assertEqual(status, 200)
                self.assertGreater(len(body), 0)
                self.assertIn("text/", headers["Content-Type"])

    def test_tag_catalog_repeated_edit_remove_and_reopen(self):
        self.assertEqual(self.request("GET", "/api/tags")[2], {"tags": []})
        item = self.request("POST", "/api/library", video(tags=["构图", "测试"], notes="first"))[2]["item"]
        path = f"/api/library/{item['id']}"
        edits = [(["构图", "测试", "Lighting", "lighting"], "second"),
                 (["测试", "Light"], "third"), ([], ""), (["构图"], "final")]
        for tags, notes in edits:
            status, _, changed = self.request("PATCH", path, {"tags": tags, "notes": notes})
            self.assertEqual(status, 200)
            reopened = self.request("GET", path)[2]["item"]
            self.assertEqual(changed["item"], reopened)
            self.assertEqual(reopened["notes"], notes)
            self.assertEqual(reopened["id"], item["id"])
        self.assertEqual(self.request("GET", "/api/library")[2]["total"], 1)
        catalog = {tag["name"]: tag["count"] for tag in self.request("GET", "/api/tags")[2]["tags"]}
        self.assertEqual(catalog, {"构图": 1, "测试": 0, "Lighting": 0, "Light": 0})
        self.assertFalse(reopened["report_available"])

    def test_exact_tag_combines_with_folder_source_and_query(self):
        folder = self.request("POST", "/api/folders", {"name": "One"})[2]["folder"]["id"]
        self.request("POST", "/api/library", video(tags=["构图"], folder_id=folder, title="Target"))
        self.request("POST", "/api/library", video("https://vimeo.com/123456", tags=["构图"], title="Elsewhere"))
        self.request("POST", "/api/library", video("https://vimeo.com/123457", tags=["构图测试"], title="Target"))
        tag = quote("构图")
        listing = self.request("GET", f"/api/library?folder=all&tag={tag}")[2]
        self.assertEqual((listing["total"], listing["filtered"]), (3, 2))
        filtered = self.request("GET", f"/api/library?folder={folder}&source=youtube&q=Target&tag={tag}")[2]
        self.assertEqual(filtered["filtered"], 1)
        self.assertEqual(self.request("GET", f"/api/library?folder={folder}&source=vimeo&tag={tag}")[2]["filtered"], 0)
        self.assertEqual(self.request("GET", "/api/library?tag=" + quote("' OR 1=1 --"))[2]["filtered"], 0)
        self.assertEqual(self.request("GET", "/api/library?tag=" + "x" * 51)[0], 400)
        self.assertEqual(self.request("GET", f"/api/tags?folder={folder}")[2], self.request("GET", "/api/tags")[2])

    def test_folder_crud_assignment_and_delete_moves_to_unclassified(self):
        self.assertEqual(self.request("GET", "/api/folders")[2]["items"], [])
        status, _, created = self.request("POST", "/api/folders", {"name": "摄影参考"})
        self.assertEqual(status, 201)
        folder_id = created["folder"]["id"]
        status, _, saved = self.request("POST", "/api/library", video(notes="独立笔记", tags=["光线"], folder_id=folder_id))
        self.assertEqual(status, 201)
        item_id = saved["item"]["id"]
        self.assertEqual(saved["item"]["folder_id"], folder_id)
        folders = self.request("GET", "/api/folders")[2]
        self.assertEqual(folders["items"][0]["count"], 1)
        self.assertEqual(folders["unclassified"], 0)
        listing = self.request("GET", f"/api/library?folder={folder_id}&source=youtube&q=" + quote("独立"))[2]
        self.assertEqual(listing["filtered"], 1)
        self.assertEqual(self.request("GET", "/api/library?folder=unclassified")[2]["filtered"], 0)
        status, _, changed = self.request("PATCH", f"/api/folders/{folder_id}", {"name": "镜头参考"})
        self.assertEqual(status, 200)
        self.assertEqual(changed["folder"]["name"], "镜头参考")
        self.assertEqual(self.request("DELETE", f"/api/folders/{folder_id}")[0], 200)
        moved = self.request("GET", f"/api/library/{item_id}")[2]["item"]
        self.assertIsNone(moved["folder_id"])
        self.assertEqual(moved["notes"], "独立笔记")
        self.assertEqual(moved["tags"], ["光线"])
        self.assertEqual(self.request("GET", "/api/library?folder=unclassified")[2]["filtered"], 1)
        self.assertEqual(self.request("GET", "/api/folders")[2]["unclassified"], 1)

    def test_folder_editor_moves_exactly_one_folder_and_can_clear(self):
        first = self.request("POST", "/api/folders", {"name": "一"})[2]["folder"]["id"]
        second = self.request("POST", "/api/folders", {"name": "二"})[2]["folder"]["id"]
        item_id = self.request("POST", "/api/library", video(folder_id=first))[2]["item"]["id"]
        status, _, data = self.request("PATCH", f"/api/library/{item_id}", {"folder_id": second})
        self.assertEqual(status, 200)
        self.assertEqual(data["item"]["folder_id"], second)
        self.assertEqual(self.request("GET", f"/api/library?folder={first}")[2]["filtered"], 0)
        status, _, data = self.request("PATCH", f"/api/library/{item_id}", {"folder_id": None})
        self.assertEqual(status, 200)
        self.assertIsNone(data["item"]["folder_id"])

    def test_folder_invalid_names_ids_and_fields_fail_without_changes(self):
        for value in ("", "  ", None, 12, "x" * 101):
            with self.subTest(name=value):
                self.assertEqual(self.request("POST", "/api/folders", {"name": value})[0], 400)
        self.assertEqual(self.request("POST", "/api/folders", {"name": "正片", "extra": 1})[0], 400)
        for method in ("PATCH", "DELETE"):
            body = {"name": "不存在"} if method == "PATCH" else None
            for item_id in ("0", "-1", "no-id", "999999"):
                self.assertEqual(self.request(method, f"/api/folders/{item_id}", body)[0], 404)
        for folder in ("-1", "0", "NaN", "1 OR 1=1"):
            self.assertEqual(self.request("GET", "/api/library?folder=" + quote(folder))[0], 400)
        for folder_id in (True, "1", [], 999999, -1):
            self.assertEqual(self.request("POST", "/api/library", video(folder_id=folder_id))[0], 400)
        self.assertEqual(self.request("GET", "/api/folders")[2]["items"], [])
        self.assertEqual(self.request("GET", "/api/library")[2]["total"], 0)

    def test_discovery_saved_state_is_real_after_save_and_delete(self):
        path = "/api/discover?q=" + quote("https://youtu.be/dQw4w9WgXcQ")
        preview = self.request("GET", path)[2]["items"][0]
        self.assertFalse(preview["saved"])
        self.assertFalse(preview["downloaded"])
        self.assertFalse(preview["report_available"])
        item_id = self.request("POST", "/api/library", video())[2]["item"]["id"]
        saved = self.request("GET", path)[2]["items"][0]
        self.assertTrue(saved["saved"])
        self.assertEqual(saved["bookmark_id"], item_id)
        self.request("DELETE", f"/api/library/{item_id}")
        self.assertFalse(self.request("GET", path)[2]["items"][0]["saved"])

    def test_folder_attributes_create_partial_patch_and_legacy_clients(self):
        status, _, created = self.request("POST", "/api/folders", {"name": "Legacy"})
        self.assertEqual(status, 201)
        folder = created["folder"]
        self.assertEqual((folder["color"], folder["icon"]), ("blue", "folder"))
        path = f"/api/folders/{folder['id']}"
        status, _, changed = self.request("PATCH", path, {"color": "green", "icon": "lightbulb"})
        self.assertEqual(status, 200)
        self.assertEqual(changed["folder"]["name"], "Legacy")
        status, _, renamed = self.request("PATCH", path, {"name": "Renamed"})
        self.assertEqual(status, 200)
        self.assertEqual((renamed["folder"]["color"], renamed["folder"]["icon"]), ("green", "lightbulb"))
        status, _, styled = self.request("POST", "/api/folders", {"name": "Styled", "color": "purple", "icon": "layers"})
        self.assertEqual(status, 201)
        self.assertEqual((styled["folder"]["color"], styled["folder"]["icon"]), ("purple", "layers"))
        listed = self.request("GET", "/api/folders")[2]["items"]
        self.assertEqual(listed, [renamed["folder"], styled["folder"]])

    def test_folder_invalid_attributes_are_400_and_atomic(self):
        original = self.request("POST", "/api/folders", {"name": "Keep", "color": "amber", "icon": "book"})[2]["folder"]
        path = f"/api/folders/{original['id']}"
        for field in ("color", "icon"):
            for invalid in (None, True, 7, [], {}, "", "unknown", "blue; color:red"):
                with self.subTest(field=field, invalid=invalid):
                    self.assertEqual(self.request("POST", "/api/folders", {"name": "Reject", field: invalid})[0], 400)
                    self.assertEqual(self.request("PATCH", path, {"name": "Changed", field: invalid})[0], 400)
        for body in ({}, {"extra": "bad"}, {"name": "Changed", "extra": 1}):
            self.assertEqual(self.request("PATCH", path, body)[0], 400)
        self.assertEqual(self.request("POST", "/api/folders", {"color": "blue"})[0], 400)
        self.assertEqual(self.request("GET", "/api/folders")[2]["items"], [original])

    def test_sample_linked_urls_remain_real_unanalyzed_bookmarks(self):
        for url in ("https://www.youtube.com/watch?v=k2OVPycHNfA", "https://vimeo.com/20351423"):
            status, _, saved = self.request("POST", "/api/library", video(url))
            self.assertEqual(status, 201)
            self.assertFalse(saved["item"]["report_available"])
            self.assertEqual(self.request("POST", "/api/analyze", {"url": url})[0], 501)
        listing = self.request("GET", "/api/library")[2]
        self.assertEqual(listing["total"], 2)
        self.assertTrue(all(not item["report_available"] for item in listing["items"]))
        self.assertFalse(self.request("GET", "/api/health")[2]["capabilities"]["reports"])
        self.assertEqual(self.request("GET", "/api/downloads")[2]["tasks"], [])


if __name__ == "__main__":
    unittest.main()
