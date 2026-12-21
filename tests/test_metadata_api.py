"""Real loopback APIs; extractor mocked, all databases inside tests/.tmp."""
import json
import sqlite3
import subprocess
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote

from frametrace.storage import LibraryStore
from frametrace.sources import parse_video_url
from tests.helpers import video, workspace_temp
from tests.smoke_v09 import request, serving


URL = video()["url"]
INFO = {"webpage_url": URL, "title": "Extractor title", "uploader": "Real creator",
        "thumbnail": "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg", "duration": 42.5,
        "upload_date": "20261025", "description": "Extracted description\nwith context."}


def extraction(info=None):
    return patch("frametrace.tools.subprocess.run", return_value=subprocess.CompletedProcess(
        [], 0, json.dumps(INFO if info is None else info), ""))


class MetadataApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = workspace_temp("metadata-api-")
        self.context = serving(Path(self.temp.name))
        self.server = self.context.__enter__()

    def tearDown(self):
        self.context.__exit__(None, None, None)
        self.temp.cleanup()

    def save(self, **fields):
        return request(self.server, "POST", "/api/library", {"url": URL, **fields}, 201)["item"]

    def get(self, item):
        return request(self.server, "GET", f"/api/library/{item['id']}")["item"]

    def resolve(self, item, expected=200, body=None):
        return request(self.server, "POST", f"/api/library/{item['id']}/resolve", {} if body is None else body, expected)

    def test_reparse_placeholder_preserves_all_user_fields_and_timestamps(self):
        folder = self.server.store.create_folder("Kept folder", color="purple")
        item = self.save(notes="My notes", tags=["My tag"], folder_id=folder["id"])
        self.server.resolver.executable = "mock-yt-dlp"
        with extraction() as run:
            updated = self.resolve(item)["item"]
        for key in ("id", "url", "source", "notes", "tags", "folder_id", "created_at", "updated_at"):
            self.assertEqual(updated[key], item[key], key)
        self.assertEqual(updated["title"], INFO["title"])
        self.assertEqual(updated["published_at"], "2026-10-25")
        self.assertEqual(updated["description_snippet"], "Extracted description with context.")
        self.assertTrue(updated["metadata_resolved_at"])
        self.assertTrue(updated["verified"])
        self.assertIn("--skip-download", run.call_args.args[0])
        self.assertEqual(run.call_args.args[0][-1], URL)
        self.assertEqual(self.server.store.list(q="Extractor")["filtered"], 1)
        self.assertEqual(self.server.store.list_tags()["tags"], [{"name": "My tag", "count": 1}])
        self.assertEqual(list(Path(self.temp.name).rglob("*.mp4")), [])
        self.assertFalse(self.server.downloads.list())

    def test_custom_title_and_existing_optional_fields_survive_partial_reparse(self):
        item = self.save(title="My edited title")
        self.server.resolver.executable = "mock"
        with extraction():
            complete = self.resolve(item)["item"]
        with extraction({"webpage_url": URL, "title": "Another extracted title"}):
            response = self.resolve(item)
        self.assertEqual(response["item"]["title"], "My edited title")
        for key in ("author", "thumbnail_url", "duration", "published_at", "description_snippet"):
            self.assertEqual(response["item"][key], complete[key])
            self.assertIn(key, response["missing_fields"])

    def test_missing_tool_is_503_no_mutation_and_startup_works(self):
        item = self.save()
        response = self.resolve(item, 503)
        self.assertEqual(response["error"]["code"], "tool_missing")
        self.assertIn("setup-yt-dlp.cmd", response["error"]["message"])
        self.assertEqual(self.get(item), item)
        health = request(self.server, "GET", "/api/health")
        self.assertFalse(health["capabilities"]["metadata_resolution"])
        self.assertEqual(health["version"], "1.1.7")

    def test_timeout_and_extractor_failure_are_atomic(self):
        item = self.save(notes="keep", tags=["keep"])
        self.server.resolver.executable = "mock"
        cases = [(504, "timed_out", {"side_effect": subprocess.TimeoutExpired("mock", 40)}),
                 (502, "extraction_failed", {"return_value": subprocess.CompletedProcess([], 1, "", "failed")}),
                 (502, "extraction_failed", {"return_value": subprocess.CompletedProcess([], 0, "{}", "")})]
        for status, code, options in cases:
            with self.subTest(code=code), patch("frametrace.tools.subprocess.run", **options):
                self.assertEqual(self.resolve(item, status)["error"]["code"], code)
                self.assertEqual(self.get(item), item)

    def test_saved_url_only_rejects_body_url_and_unsupported_dummy(self):
        item = self.save()
        with patch.object(self.server.resolver, "resolve") as resolve:
            self.resolve(item, 400, {"url": "https://localhost/secret"})
            resolve.assert_not_called()
        for url in ("https://vimeo.com/demo", "https://www.youtube.com/watch?v=demo", "https://www.douyin.com/video/123"):
            bad = request(self.server, "POST", "/api/library", {"url": url}, 201)["item"]
            with patch("frametrace.tools.subprocess.run") as run:
                response = self.resolve(bad, 422)
                run.assert_not_called()
            self.assertEqual(response["error"]["code"], "unsupported_url")
            self.assertEqual(self.get(bad), bad)
        request(self.server, "POST", "/api/library/999999/resolve", {}, 404)

    def test_spoofed_verified_and_metadata_timestamp_never_mark_verified(self):
        item = self.save(verified=True, published_at="2026-01-01", description_snippet="spoof", metadata_resolved_at="spoof")
        self.assertFalse(item["verified"])
        for key in ("published_at", "description_snippet", "metadata_resolved_at"):
            self.assertIsNone(item[key])
        duplicate = request(self.server, "POST", "/api/library", {"url": URL, "verified": True, "title": "spoof"})
        self.assertFalse(duplicate["enriched"])
        self.assertEqual(duplicate["item"], item)
        request(self.server, "PATCH", f"/api/library/{item['id']}", {"verified": True}, 400)

    def test_duplicate_confirmed_metadata_enriches_without_clobbering_user_content(self):
        folder = self.server.store.create_folder("Kept")
        item = self.save(title="User title", notes="Kept notes", tags=["Kept tag"], folder_id=folder["id"])
        self.server.resolver.executable = "mock"
        with extraction():
            found = request(self.server, "GET", "/api/discover?q=" + quote(URL) + "&source=youtube")["items"][0]
        self.assertTrue(found["saved"])
        found.update(title="spoof", author="spoof", notes="overwrite", tags=["overwrite"], folder_id=None)
        with patch("frametrace.tools.subprocess.run") as run:
            response = request(self.server, "POST", "/api/library", found)
            run.assert_not_called()
        self.assertTrue(response["enriched"])
        self.assertFalse(response["created"])
        for key in ("id", "title", "notes", "tags", "folder_id", "created_at", "updated_at", "url"):
            self.assertEqual(response["item"][key], item[key], key)
        self.assertEqual(response["item"]["author"], "Real creator")
        self.assertTrue(response["item"]["verified"])
        self.assertEqual(self.server.store.list()["total"], 1)

    def test_new_verified_save_uses_server_fields_and_expired_cache_cannot_confirm(self):
        self.server.resolver.executable = "mock"
        with extraction({"webpage_url": URL, "title": "Server title"}):
            self.server.resolver.resolve(URL)
        item = self.save(verified=True, author="spoof", duration=88, thumbnail_url=INFO["thumbnail"])
        self.assertTrue(item["verified"])
        self.assertEqual(item["title"], "Server title")
        self.assertEqual(item["author"], "")
        self.assertIsNone(item["duration"])
        with patch.object(self.server.resolver, "confirmed", return_value=None):
            response = request(self.server, "POST", "/api/library", {"url": URL, "verified": True, "title": "spoof"})
        self.assertFalse(response["enriched"])
        self.assertEqual(response["item"], item)

    def test_reparse_alias_and_concurrent_title_edit_are_preserved(self):
        item = self.save()
        self.server.resolver.executable = "mock"
        def resolve(url):
            self.server.store.update(item["id"], {"title": "Edited while extracting", "notes": "New notes"})
            return {**parse_video_url(url), "verified": True, "title": "Extractor title"}
        with patch.object(self.server.resolver, "resolve", side_effect=resolve):
            updated = request(self.server, "POST", f"/api/library/{item['id']}/reparse", {})["item"]
        self.assertEqual(updated["title"], "Edited while extracting")
        self.assertEqual(updated["notes"], "New notes")


class MetadataStorageTests(unittest.TestCase):
    def test_invalid_enrichment_rolls_back_and_never_alters_user_columns(self):
        with workspace_temp("metadata-store-") as temporary:
            store = LibraryStore(Path(temporary) / "db.sqlite")
            item, _ = store.save({"url": URL, "notes": "Kept", "tags": ["Kept"]})
            with self.assertRaises(ValueError):
                store.enrich(item["id"], {"url": "https://vimeo.com/123456", "verified": True, "title": "wrong"})
            self.assertEqual(store.get(item["id"]), item)
            with self.assertRaises(ValueError):
                store.save({"url": "https://vimeo.com/99999"}, confirmed_metadata={"url": URL, "verified": True, "title": "wrong"})
            self.assertEqual(store.list()["total"], 1)

    def test_schema4_migration_preserves_rows_relations_fts_and_rolls_back_failure(self):
        # Use exact pre-change schema from the source snapshot, never production data.
        import zipfile
        from tests.helpers import ROOT
        with zipfile.ZipFile(ROOT / "snapshots/frametrace-react-v0.9.1-source.zip") as archive:
            source = archive.read("frametrace/storage.py").decode("utf-8")
        namespace = {"__name__": "frametrace.old_storage", "__package__": "frametrace"}
        exec(compile(source, "schema4_snapshot", "exec"), namespace)
        with workspace_temp("metadata-v4-") as temporary:
            path = Path(temporary) / "db.sqlite"
            old = namespace["LibraryStore"](path)
            folder = old.create_folder("Kept folder", color="purple", icon="layers")
            item, _ = old.save(video(notes="Notes", tags=["Original"], folder_id=folder["id"]))
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("INSERT INTO segments VALUES(1,?,0,1,'text','segment note')", (item["id"],))
                db.execute("INSERT INTO download_records VALUES(?,?,?,?)", (URL, "a" * 32, '["kept.mp4"]', "before"))
                tables = ("bookmarks", "folders", "tag_catalog", "segments", "download_records")
                before = {table: db.execute("SELECT * FROM " + table).fetchall() for table in tables}
                triggers = db.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger' ORDER BY name").fetchall()
            with patch.object(LibraryStore, "_ensure_fts", side_effect=RuntimeError("fail migration")):
                with self.assertRaises(RuntimeError):
                    LibraryStore(path)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 4)
                self.assertNotIn("published_at", [r[1] for r in db.execute("PRAGMA table_info(bookmarks)")])
            store = LibraryStore(path)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 12)
                for table in tables:
                    after = db.execute("SELECT * FROM " + table).fetchall()
                    self.assertEqual([r[:len(before[table][0])] for r in after], before[table])
                current_triggers = set(db.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger'").fetchall())
                self.assertTrue(set(triggers).issubset(current_triggers))
            updated = store.enrich(item["id"], {**parse_video_url(URL), "title": "Extracted", "author": "FreshAuthor", "verified": True})
            self.assertEqual(updated["title"], item["title"])
            self.assertEqual(store.list(q="FreshAuthor")["filtered"], 1)


if __name__ == "__main__":
    unittest.main()
