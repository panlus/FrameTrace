import unittest
from pathlib import Path

from frametrace.storage import LibraryStore
from tests.helpers import video, workspace_temp


class LibraryStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = workspace_temp("storage-")
        self.db_path = Path(self.temp.name) / "library.db"
        self.store = LibraryStore(self.db_path)

    def tearDown(self):
        self.temp.cleanup()

    def test_save_and_persist_metadata(self):
        item, created = self.store.save(video(notes="观察 00:42 的侧光", tags=["摄影", "lighting"]))
        self.assertTrue(created)
        self.assertGreater(item["id"], 0)
        reopened = LibraryStore(self.db_path)
        result = reopened.list()
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["title"], "镜头语言与光线研究")
        self.assertEqual(result["items"][0]["notes"], "观察 00:42 的侧光")
        self.assertEqual(result["items"][0]["tags"], ["摄影", "lighting"])
        self.assertFalse(result["items"][0]["verified"])

    def test_duplicate_normalized_url_does_not_create_second_record(self):
        first, first_created = self.store.save(video(notes="保留我的笔记", tags=["favorite"]))
        second, second_created = self.store.save(video("https://youtu.be/dQw4w9WgXcQ?si=test"))
        self.assertTrue(first_created)
        self.assertFalse(second_created)
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(self.store.list()["total"], 1)
        self.assertEqual(second["notes"], "保留我的笔记")

    def test_update_title_notes_and_tags_and_search_each_field(self):
        item, _ = self.store.save(video())
        changed = self.store.update(item["id"], {"title": "景深镜头", "notes": "逆光剪影 compositing", "tags": ["cinematography", "构图"]})
        self.assertEqual(changed["notes"], "逆光剪影 compositing")
        for query in ["景深", "逆光", "compositing", "cinematography", "Panlus", "youtube", "dQw4w9WgXcQ"]:
            with self.subTest(query=query):
                self.assertEqual(self.store.list(q=query)["filtered"], 1)
        self.assertEqual(self.store.list(q="does-not-exist")["filtered"], 0)

    def test_source_filter_and_true_total(self):
        self.store.save(video())
        self.store.save(video("https://www.bilibili.com/video/BV1xx411c7mD", source="bilibili", title="剪辑"))
        result = self.store.list(source="youtube")
        self.assertEqual(result["total"], 2)
        self.assertEqual(result["filtered"], 1)
        self.assertEqual(result["items"][0]["source"], "youtube")
        self.assertEqual(self.store.list(source="vimeo")["filtered"], 0)

    def test_search_syntax_is_data_not_sql(self):
        self.store.save(video(title="100%_frame ' quotes"))
        for query in ["' OR 1=1 --", '"', "NEAR(", "*", "["]:
            with self.subTest(query=query):
                self.assertIsInstance(self.store.list(q=query)["items"], list)
        self.assertEqual(self.store.list()["total"], 1)

    def test_delete_and_nonexistent_update(self):
        item, _ = self.store.save(video())
        self.assertTrue(self.store.delete(item["id"]))
        self.assertFalse(self.store.delete(item["id"]))
        self.assertIsNone(self.store.update(item["id"], {"notes": "missing"}))
        self.assertEqual(self.store.list()["total"], 0)


if __name__ == "__main__":
    unittest.main()
