import unittest
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

from frametrace.storage import FOLDER_COLORS, FOLDER_ICONS, LibraryStore
from tests.helpers import video, workspace_temp


class FolderTests(unittest.TestCase):
    def setUp(self):
        self.temp = workspace_temp("folders-")
        self.store = LibraryStore(Path(self.temp.name) / "library.db")

    def tearDown(self):
        self.temp.cleanup()

    def test_create_rename_persist_and_duplicate_validation(self):
        first = self.store.create_folder("  Lighting  ")
        self.assertEqual(first["name"], "Lighting")
        self.assertEqual(first["count"], 0)
        renamed = self.store.update_folder(first["id"], "Composition")
        self.assertEqual(renamed["name"], "Composition")
        self.assertEqual(LibraryStore(self.store.db_path).list_folders()["items"][0]["name"], "Composition")
        with self.assertRaises(ValueError):
            self.store.create_folder("composition")
        second = self.store.create_folder("Second")
        with self.assertRaises(ValueError):
            self.store.update_folder(second["id"], "Composition")
        self.assertIsNone(self.store.update_folder(999999, "Missing"))
        self.assertFalse(self.store.delete_folder(999999))

    def test_assign_move_delete_preserves_notes_tags_and_total(self):
        first = self.store.create_folder("First")
        second = self.store.create_folder("Second")
        item, _ = self.store.save(video(notes="Keep notes", tags=["Keep tag"], folder_id=first["id"]))
        self.assertEqual(self.store.list_folders()["items"][0]["count"], 1)
        self.store.update(item["id"], {"folder_id": second["id"]})
        self.assertEqual(self.store.list(folder=first["id"])["filtered"], 0)
        self.assertEqual(self.store.list(folder=str(second["id"]))["filtered"], 1)
        self.assertTrue(self.store.delete_folder(second["id"]))
        moved = self.store.get(item["id"])
        self.assertIsNone(moved["folder_id"])
        self.assertEqual(moved["notes"], "Keep notes")
        self.assertEqual(moved["tags"], ["Keep tag"])
        self.assertEqual(self.store.list_folders()["unclassified"], 1)
        self.assertEqual(self.store.list_folders()["total"], 1)
        self.assertEqual(self.store.list(folder="unclassified")["filtered"], 1)

    def test_combined_source_query_folder_and_duplicate_save(self):
        folder = self.store.create_folder("Research")
        item, _ = self.store.save(video(title="Light", folder_id=folder["id"]))
        self.store.save(video("https://www.bilibili.com/video/BV1xx411c7mD", title="Light", folder_id=folder["id"]))
        self.store.save(video("https://www.youtube.com/watch?v=abcdefghijk", title="Light"))
        found = self.store.list(q="Light", source="youtube", folder=folder["id"])
        self.assertEqual(found["filtered"], 1)
        self.assertEqual(found["total"], 3)
        duplicate, created = self.store.save(video())
        self.assertFalse(created)
        self.assertEqual(duplicate["folder_id"], folder["id"])
        self.store.update(item["id"], {"folder_id": None})
        self.assertEqual(self.store.list_folders()["unclassified"], 2)

    def test_invalid_names_ids_and_missing_folder_do_not_mutate(self):
        item, _ = self.store.save(video())
        for name in ["", "   ", None, 5, "x" * 81, "bad\x00name"]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.store.create_folder(name)
        for folder_id in [True, False, 0, -1, "1", [], {}, 999999]:
            with self.subTest(folder_id=folder_id), self.assertRaises(ValueError):
                self.store.update(item["id"], {"folder_id": folder_id})
        for folder in ["0", "-1", "NaN", [], True, 999999]:
            with self.subTest(filter=folder), self.assertRaises(ValueError):
                self.store.list(folder=folder)
        self.assertIsNone(self.store.get(item["id"])["folder_id"])
        self.assertEqual(self.store.list_folders()["items"], [])

    def test_parallel_folder_and_bookmark_connections(self):
        def worker(index):
            folder = self.store.create_folder(f"Folder {index}")
            self.store.save(video(f"https://www.youtube.com/watch?v=abcdefghij{index}", folder_id=folder["id"]))
        with ThreadPoolExecutor(max_workers=4) as executor:
            list(executor.map(worker, range(8)))
        listing = self.store.list_folders()
        self.assertEqual(listing["total"], 8)
        self.assertEqual(sum(folder["count"] for folder in listing["items"]), 8)

    def test_attributes_persist_and_legacy_rename_preserves_them(self):
        legacy = self.store.create_folder("Legacy")
        self.assertEqual((legacy["color"], legacy["icon"]), ("blue", "folder"))
        for index, icon in enumerate(FOLDER_ICONS):
            color = FOLDER_COLORS[index % len(FOLDER_COLORS)]
            folder = self.store.create_folder(f"Styled {index}", color=color, icon=icon)
            self.assertEqual((folder["color"], folder["icon"]), (color, icon))
        changed = self.store.update_folder(legacy["id"], color="green", icon="film")
        self.assertEqual(changed["name"], "Legacy")
        changed = self.store.update_folder(legacy["id"], "Renamed")
        self.assertEqual((changed["color"], changed["icon"]), ("green", "film"))
        reopened = LibraryStore(self.store.db_path).list_folders()["items"][0]
        self.assertEqual(reopened, changed)

    def test_invalid_attributes_cannot_create_or_partially_update(self):
        folder = self.store.create_folder("Keep", color="pink", icon="star")
        for field in ("color", "icon"):
            for invalid in (None, True, 1, [], {}, "", "BLUE", "blue; background:url(https://example.org)"):
                with self.subTest(field=field, invalid=invalid):
                    with self.assertRaises(ValueError):
                        self.store.create_folder("Rejected", **{field: invalid})
                    with self.assertRaises(ValueError):
                        self.store.update_folder(folder["id"], "Changed", **{field: invalid})
        with self.assertRaises(ValueError):
            self.store.update_folder(folder["id"])
        self.assertEqual(self.store.list_folders()["items"], [folder])

    def test_folder_move_persists_after_reopen_with_metadata_and_counts(self):
        first = self.store.create_folder("First", color="cyan", icon="book")
        second = self.store.create_folder("Second", color="amber", icon="image")
        item, _ = self.store.save(video(notes="Do not lose", tags=["one", "two"], folder_id=first["id"]))
        self.store.update(item["id"], {"folder_id": second["id"]})
        reopened = LibraryStore(self.store.db_path)
        saved = reopened.get(item["id"])
        self.assertEqual(saved["folder_id"], second["id"])
        self.assertEqual(saved["notes"], item["notes"])
        self.assertEqual(saved["tags"], item["tags"])
        self.assertEqual([f["count"] for f in reopened.list_folders()["items"]], [0, 1])
        self.assertEqual(reopened.list_folders()["unclassified"], 0)
