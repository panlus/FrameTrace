"""v0.5 vocabulary and exact membership regressions; workspace temporary DBs only."""
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from frametrace.storage import LibraryStore
from tests.helpers import video, workspace_temp


class TagCatalogTests(unittest.TestCase):
    def setUp(self):
        self.temp = workspace_temp("tags-")
        self.path = Path(self.temp.name) / "tags.db"
        self.store = LibraryStore(self.path)

    def tearDown(self):
        self.temp.cleanup()

    def catalog(self):
        return {tag["name"]: tag["count"] for tag in self.store.list_tags()["tags"]}

    def test_catalog_persists_unused_terms_across_delete_and_restart(self):
        item, _ = self.store.save(video(tags=["构图", "测试", "Lighting", "LIGHTING", "Straße", "STRASSE"]))
        self.assertEqual(item["tags"], ["构图", "测试", "Lighting", "Straße"])
        self.store.update(item["id"], {"tags": ["lighting", "新标签"]})
        self.assertEqual(self.catalog(), {"Lighting": 1, "Straße": 0, "构图": 0, "测试": 0, "新标签": 1})
        self.store.delete(item["id"])
        self.store = LibraryStore(self.path)
        self.assertEqual(self.catalog(), {"Lighting": 0, "Straße": 0, "构图": 0, "测试": 0, "新标签": 0})

    def test_exact_tag_is_not_substring_or_json_syntax(self):
        first, _ = self.store.save(video(tags=["构图", "Lighting", "a,b", "a\"b", "100%_tag", "Straße"]))
        self.store.save(video("https://vimeo.com/1234", tags=["构图测试", "Light", "a", "b"]))
        for tag in ("构图", "LIGHTING", "a,b", "a\"b", "100%_tag", "STRASSE"):
            with self.subTest(tag=tag):
                listing = self.store.list(tag=tag)
                self.assertEqual((listing["total"], listing["filtered"]), (2, 1))
                self.assertEqual(listing["items"][0]["id"], first["id"])
        for tag in ("构", "Lighti", "%", "_tag", "' OR 1=1 --"):
            self.assertEqual(self.store.list(tag=tag)["filtered"], 0)

    def test_exact_tag_filter_and_counts_cover_entire_large_library(self):
        first, _ = self.store.save(video(tags=["early-match"]))
        # Batch-created isolated fixtures place the match beyond a conventional
        # 500-row UI limit, making post-truncation filtering fail this regression.
        with self.store._connect() as db:
            db.executemany("""INSERT INTO bookmarks(url,source,title,tags,created_at,updated_at)
                VALUES(?,?,?,?,?,?)""", [(f"https://vimeo.com/{100000+i}", "vimeo", "later", json.dumps(["bulk"]), "later", "later") for i in range(550)])
            self.store._register_tags(db, ["bulk"])
        listing = self.store.list(tag="early-match")
        self.assertEqual((listing["total"], listing["filtered"]), (551, 1))
        self.assertEqual(listing["items"][0]["id"], first["id"])
        self.assertEqual(self.store.list(tag="bulk")["filtered"], 550)
        self.assertEqual(self.catalog(), {"early-match": 1, "bulk": 550})

    def test_duplicate_save_and_missing_update_do_not_register_unapplied_tags(self):
        first, _ = self.store.save(video(tags=["original"], notes="keep"))
        duplicate, created = self.store.save(video(tags=["ignored"], notes="ignored"))
        self.assertFalse(created)
        self.assertEqual(duplicate["id"], first["id"])
        self.assertEqual(duplicate["notes"], "keep")
        self.assertIsNone(self.store.update(99999, {"tags": ["missing"]}))
        self.assertEqual(self.catalog(), {"original": 1})

    def test_failed_catalog_registration_rolls_back_bookmark_edit(self):
        first, _ = self.store.save(video(tags=["old"], notes="keep"))
        with patch.object(LibraryStore, "_register_tags", side_effect=RuntimeError("fixture")):
            with self.assertRaises(RuntimeError):
                self.store.update(first["id"], {"tags": ["new"], "notes": "changed"})
        self.assertEqual(self.store.get(first["id"]), first)
        self.assertEqual(self.catalog(), {"old": 1})

    def test_invalid_tags_never_partially_update_catalog(self):
        first, _ = self.store.save(video(tags=["old"]))
        for tags in (["new", "x" * 51], [True], "new", ["x"] * 31):
            with self.subTest(tags=tags), self.assertRaises(ValueError):
                self.store.update(first["id"], {"tags": tags})
        self.assertEqual(self.catalog(), {"old": 1})
