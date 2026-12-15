import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from frametrace.storage import LibraryStore
from tests.helpers import video, workspace_temp


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = workspace_temp("migration-")
        self.path = Path(self.temp.name) / "v01.db"

    def tearDown(self):
        self.temp.cleanup()

    def make_v01(self):
        # Exact v0.1 base tables: no folders/download records/folder_id.
        db = sqlite3.connect(self.path)
        try:
            db.executescript("""
                CREATE TABLE bookmarks (
                    id INTEGER PRIMARY KEY, url TEXT NOT NULL UNIQUE,
                    source TEXT NOT NULL, title TEXT NOT NULL, author TEXT NOT NULL DEFAULT '',
                    thumbnail_url TEXT, duration REAL, verified INTEGER NOT NULL DEFAULT 0,
                    notes TEXT NOT NULL DEFAULT '', tags TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE INDEX bookmarks_source ON bookmarks(source);
                CREATE TABLE segments (
                    id INTEGER PRIMARY KEY, bookmark_id INTEGER NOT NULL REFERENCES bookmarks(id) ON DELETE CASCADE,
                    start_seconds REAL NOT NULL CHECK(start_seconds >= 0), end_seconds REAL,
                    text TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
                    CHECK(end_seconds IS NULL OR end_seconds >= start_seconds)
                );
                PRAGMA user_version=1;
            """)
            db.execute("INSERT INTO bookmarks VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                       (17, video()["url"], "youtube", "v01 title", "author", None, 42.5, 1,
                        "preserve notes", '["original", "tag"]', "created", "updated"))
            db.execute("INSERT INTO segments VALUES(?,?,?,?,?,?)", (8, 17, 1.5, 3, "caption", "segment note"))
            db.commit()
        finally:
            db.close()

    def inspect(self, sql):
        db = sqlite3.connect(self.path)
        try:
            return db.execute(sql).fetchall()
        finally:
            db.close()

    def make_v02(self):
        """Create the v0.2/v0.3 schema without invoking the current migrator."""
        self.make_v01()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
                CREATE TABLE folders (
                    id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                ALTER TABLE bookmarks ADD COLUMN folder_id INTEGER REFERENCES folders(id) ON DELETE SET NULL;
                CREATE INDEX bookmarks_folder ON bookmarks(folder_id);
                CREATE TABLE download_records (
                    url TEXT PRIMARY KEY, task_id TEXT NOT NULL UNIQUE,
                    files TEXT NOT NULL, completed_at TEXT NOT NULL
                );
                INSERT INTO folders VALUES(9, 'Original folder', 'created folder', 'updated folder');
                UPDATE bookmarks SET folder_id=9;
                PRAGMA user_version=2;
            """)
            db.execute("INSERT INTO download_records VALUES(?,?,?,?)",
                       (video()["url"], "a" * 32, '["retained-record.mp4"]', "finished"))

    def test_v01_additive_migration_preserves_metadata_segments_and_search(self):
        self.make_v01()
        before = self.inspect("SELECT * FROM bookmarks")
        segments = self.inspect("SELECT * FROM segments")
        store = LibraryStore(self.path)
        item = store.get(17)
        self.assertEqual(self.inspect("PRAGMA user_version"), [(10,)])
        self.assertEqual(self.inspect("SELECT * FROM bookmarks")[0][:12], before[0])
        self.assertEqual(self.inspect("SELECT * FROM segments"), segments)
        self.assertIsNone(item["folder_id"])
        self.assertFalse(item["downloaded"])
        self.assertFalse(item["preprocessed"])
        self.assertIsNone(item["preprocess"])
        self.assertFalse(item["transcribed"])
        self.assertIsNone(item["transcript"])
        self.assertEqual(item["report_count"], 0)
        self.assertFalse(item["report_available"])
        self.assertEqual(store.list(q="preserve")["filtered"], 1)
        self.assertEqual(store.list_folders(), {"items": [], "total": 1, "unclassified": 1})

    def test_reopening_current_schema_does_not_downgrade_or_duplicate(self):
        self.make_v01()
        store = LibraryStore(self.path)
        folder = store.create_folder("Keep folder")
        store.update(17, {"folder_id": folder["id"]})
        for _ in range(3):
            store = LibraryStore(self.path)
        self.assertEqual(self.inspect("PRAGMA user_version"), [(10,)])
        self.assertEqual(store.list()["total"], 1)
        self.assertEqual(store.get(17)["folder_id"], folder["id"])
        self.assertEqual(len(store.list_folders()["items"]), 1)

    def test_future_schema_is_rejected_without_resetting_version_or_rows(self):
        self.make_v01()
        db = sqlite3.connect(self.path)
        db.execute("PRAGMA user_version=99")
        db.close()
        before = self.path.read_bytes()
        with self.assertRaises(ValueError):
            LibraryStore(self.path)
        self.assertEqual(self.inspect("PRAGMA user_version"), [(99,)])
        self.assertEqual(self.path.read_bytes(), before)

    def test_failed_upgrade_rolls_back_all_ddl_and_version(self):
        self.make_v01()
        with patch.object(LibraryStore, "_ensure_fts", side_effect=RuntimeError("fixture failure")):
            with self.assertRaises(RuntimeError):
                LibraryStore(self.path)
        self.assertEqual(self.inspect("PRAGMA user_version"), [(1,)])
        self.assertNotIn("folder_id", [row[1] for row in self.inspect("PRAGMA table_info(bookmarks)")])
        self.assertEqual(self.inspect("SELECT name FROM sqlite_master WHERE name='folders'"), [])
        self.assertEqual(self.inspect("SELECT COUNT(*) FROM bookmarks"), [(1,)])
        self.assertEqual(LibraryStore(self.path).list()["total"], 1)

    def test_unversioned_existing_v01_is_preserved(self):
        self.make_v01()
        db = sqlite3.connect(self.path)
        db.execute("PRAGMA user_version=0")
        db.close()
        store = LibraryStore(self.path)
        self.assertEqual(store.get(17)["notes"], "preserve notes")
        self.assertEqual(self.inspect("PRAGMA user_version"), [(10,)])

    def test_v03_folder_attributes_migration_preserves_every_existing_row(self):
        self.make_v02()
        tables = ("bookmarks", "segments", "download_records")
        before = {table: self.inspect(f"SELECT * FROM {table}") for table in tables}
        folders_before = self.inspect("SELECT * FROM folders")
        store = LibraryStore(self.path)
        self.assertEqual(self.inspect("PRAGMA user_version"), [(10,)])
        for table in tables:
            self.assertEqual([row[:len(before[table][0])] for row in self.inspect(f"SELECT * FROM {table}")], before[table])
        self.assertEqual(self.inspect("SELECT id,name,created_at,updated_at FROM folders"), folders_before)
        self.assertEqual(self.inspect("SELECT color,icon FROM folders"), [("blue", "folder")])
        self.assertEqual(store.list_folders()["items"][0]["count"], 1)
        self.assertEqual(store.list(q="preserve")["filtered"], 1)
        store.update_folder(9, color="cyan", icon="film")
        reopened = LibraryStore(self.path)
        self.assertEqual((reopened.list_folders()["items"][0]["color"],
                          reopened.list_folders()["items"][0]["icon"]), ("cyan", "film"))
        self.assertEqual([row[:13] for row in self.inspect("SELECT * FROM bookmarks")], before["bookmarks"])

    def test_v03_migration_failure_rolls_back_both_attributes_and_version(self):
        self.make_v02()
        before = self.inspect("SELECT * FROM bookmarks")
        folders = self.inspect("SELECT * FROM folders")
        with patch.object(LibraryStore, "_ensure_fts", side_effect=RuntimeError("rollback fixture")):
            with self.assertRaises(RuntimeError):
                LibraryStore(self.path)
        self.assertEqual(self.inspect("PRAGMA user_version"), [(2,)])
        self.assertEqual([row[1] for row in self.inspect("PRAGMA table_info(folders)")],
                         ["id", "name", "created_at", "updated_at"])
        self.assertEqual(self.inspect("SELECT * FROM folders"), folders)
        self.assertEqual(self.inspect("SELECT * FROM bookmarks"), before)
        self.assertEqual(LibraryStore(self.path).list_folders()["items"][0]["color"], "blue")

    def test_sql_constraints_reject_invalid_folder_attributes(self):
        self.make_v02()
        LibraryStore(self.path)
        with closing(sqlite3.connect(self.path)) as db, db:
            for column in ("color", "icon"):
                for value in (None, "invalid", "blue; color:red"):
                    with self.subTest(column=column, value=value), self.assertRaises(sqlite3.IntegrityError):
                        db.execute(f"UPDATE folders SET {column}=? WHERE id=9", (value,))
        self.assertEqual(self.inspect("SELECT color,icon FROM folders"), [("blue", "folder")])

    def make_v03(self):
        self.make_v02()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("ALTER TABLE folders ADD COLUMN color TEXT NOT NULL DEFAULT 'blue'")
            db.execute("ALTER TABLE folders ADD COLUMN icon TEXT NOT NULL DEFAULT 'folder'")
            db.execute("UPDATE folders SET color='purple',icon='layers'")
            db.execute("UPDATE bookmarks SET tags=?", (json.dumps(["构图", "测试", "Lighting", "lighting", "Straße", "STRASSE"], ensure_ascii=False),))
            db.execute("PRAGMA user_version=3")

    def test_v04_catalog_migration_preserves_all_rows_and_first_spelling(self):
        self.make_v03()
        tables = ("bookmarks", "folders", "segments", "download_records")
        before = {table: self.inspect(f"SELECT * FROM {table}") for table in tables}
        store = LibraryStore(self.path)
        expected = {"Lighting": 1, "Straße": 1, "构图": 1, "测试": 1}
        self.assertEqual({tag["name"]: tag["count"] for tag in store.list_tags()["tags"]}, expected)
        self.assertEqual(self.inspect("PRAGMA user_version"), [(10,)])
        for _ in range(2):
            self.assertEqual(LibraryStore(self.path).list_tags(), store.list_tags())
        for table in tables:
            self.assertEqual([row[:len(before[table][0])] for row in self.inspect(f"SELECT * FROM {table}")], before[table])

    def test_v04_catalog_migration_failure_rolls_back_table_seed_and_version(self):
        self.make_v03()
        before = self.inspect("SELECT * FROM bookmarks")
        with patch.object(LibraryStore, "_ensure_fts", side_effect=RuntimeError("after catalog fixture")):
            with self.assertRaises(RuntimeError):
                LibraryStore(self.path)
        self.assertEqual(self.inspect("PRAGMA user_version"), [(3,)])
        self.assertEqual(self.inspect("SELECT name FROM sqlite_master WHERE name='tag_catalog'"), [])
        self.assertEqual(self.inspect("SELECT * FROM bookmarks"), before)
        self.assertEqual(len(LibraryStore(self.path).list_tags()["tags"]), 4)

    def make_v05(self):
        self.make_v03()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE tag_catalog (tag_key TEXT PRIMARY KEY NOT NULL, name TEXT NOT NULL)")
            db.execute("INSERT INTO tag_catalog VALUES('构图','构图')")
            db.execute("ALTER TABLE bookmarks ADD COLUMN published_at TEXT")
            db.execute("ALTER TABLE bookmarks ADD COLUMN description_snippet TEXT")
            db.execute("ALTER TABLE bookmarks ADD COLUMN metadata_resolved_at TEXT")
            db.execute("PRAGMA user_version=5")

    def test_v05_preprocess_tables_migration_preserves_rows_and_rolls_back_failure(self):
        self.make_v05()
        tables = ("bookmarks", "folders", "tag_catalog", "segments", "download_records")
        before = {table: self.inspect(f"SELECT * FROM {table}") for table in tables}
        with patch.object(LibraryStore, "_ensure_fts", side_effect=RuntimeError("v6 rollback fixture")):
            with self.assertRaises(RuntimeError):
                LibraryStore(self.path)
        self.assertEqual(self.inspect("PRAGMA user_version"), [(5,)])
        for new_table in ("media_analyses", "shots", "keyframes"):
            self.assertEqual(self.inspect(f"SELECT name FROM sqlite_master WHERE name='{new_table}'"), [])
        store = LibraryStore(self.path)
        self.assertEqual(self.inspect("PRAGMA user_version"), [(10,)])
        for table in tables:
            self.assertEqual(self.inspect(f"SELECT * FROM {table}"), before[table])
        for new_table in ("media_analyses", "shots", "keyframes", "media_transcripts", "vision_observations", "analysis_reports"):
            self.assertEqual(self.inspect(f"SELECT name FROM sqlite_master WHERE name='{new_table}'"), [(new_table,)])
        self.assertIsNone(store.get_preprocess(17))
        self.assertIsNone(store.get_transcript(17))
        self.assertEqual(store.list_reports(bookmark_id=17), [])

    def test_v06_transcripts_migration_preserves_rows_and_rolls_back_failure(self):
        self.make_v05()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
                CREATE TABLE media_analyses (
                    id INTEGER PRIMARY KEY, bookmark_id INTEGER NOT NULL UNIQUE REFERENCES bookmarks(id) ON DELETE CASCADE,
                    download_task_id TEXT, media_relpath TEXT NOT NULL, media_sha256 TEXT NOT NULL,
                    duration_seconds REAL NOT NULL, width INTEGER NOT NULL, height INTEGER NOT NULL,
                    fps REAL, video_codec TEXT NOT NULL DEFAULT '', audio_codec TEXT NOT NULL DEFAULT '',
                    has_audio INTEGER NOT NULL DEFAULT 0, detector TEXT NOT NULL, detector_config TEXT NOT NULL DEFAULT '{}',
                    run_id TEXT NOT NULL, shot_count INTEGER NOT NULL, frame_count INTEGER NOT NULL,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE shots (
                    id INTEGER PRIMARY KEY, bookmark_id INTEGER NOT NULL REFERENCES bookmarks(id) ON DELETE CASCADE,
                    shot_index INTEGER NOT NULL, start_seconds REAL NOT NULL, end_seconds REAL NOT NULL,
                    start_frame INTEGER, end_frame INTEGER, UNIQUE(bookmark_id, shot_index)
                );
                CREATE TABLE keyframes (
                    id INTEGER PRIMARY KEY, bookmark_id INTEGER NOT NULL REFERENCES bookmarks(id) ON DELETE CASCADE,
                    shot_id INTEGER NOT NULL REFERENCES shots(id) ON DELETE CASCADE,
                    frame_index INTEGER NOT NULL, timestamp_seconds REAL NOT NULL, relpath TEXT NOT NULL,
                    width INTEGER NOT NULL, height INTEGER NOT NULL, bytes INTEGER NOT NULL, UNIQUE(shot_id, frame_index)
                );
                PRAGMA user_version=6;
            """)
        before_segments = self.inspect("SELECT * FROM segments")
        with patch.object(LibraryStore, "_ensure_fts", side_effect=RuntimeError("v7 rollback fixture")):
            with self.assertRaises(RuntimeError):
                LibraryStore(self.path)
        self.assertEqual(self.inspect("PRAGMA user_version"), [(6,)])
        self.assertEqual(self.inspect("SELECT name FROM sqlite_master WHERE name='media_transcripts'"), [])
        store = LibraryStore(self.path)
        self.assertEqual(self.inspect("PRAGMA user_version"), [(10,)])
        self.assertEqual(self.inspect("SELECT * FROM segments"), before_segments)
        self.assertIsNone(store.get_transcript(17))

    def test_v07_reports_migration_preserves_rows_and_rolls_back_failure(self):
        self.make_v05()
        LibraryStore(self.path)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DROP TABLE analysis_reports")
            db.execute("DROP TABLE vision_observations")
            db.execute("PRAGMA user_version=7")
        before_segments = self.inspect("SELECT * FROM segments")
        with patch.object(LibraryStore, "_ensure_fts", side_effect=RuntimeError("v8 rollback fixture")):
            with self.assertRaises(RuntimeError):
                LibraryStore(self.path)
        self.assertEqual(self.inspect("PRAGMA user_version"), [(7,)])
        self.assertEqual(self.inspect("SELECT name FROM sqlite_master WHERE name='analysis_reports'"), [])
        self.assertEqual(self.inspect("SELECT name FROM sqlite_master WHERE name='vision_observations'"), [])
        store = LibraryStore(self.path)
        self.assertEqual(self.inspect("PRAGMA user_version"), [(10,)])
        self.assertEqual(self.inspect("SELECT * FROM segments"), before_segments)
        self.assertEqual(store.list_reports(), [])

    def test_v08_search_docs_migration_preserves_rows_backfills_and_rolls_back_failure(self):
        self.make_v05()
        store = LibraryStore(self.path)
        store.save_report(17, {
            "pipeline_mode": "text_only",
            "provider_name": "MockAI",
            "model": "mock-m6",
            "title": "旧版 v8 报告标题",
            "category": "镜头语言",
            "abstract": "关于冷暖反差与镜面反射的摘要",
            "chapters": [{
                "id": "ch-1",
                "title": "开场布光分析",
                "start_seconds": 0.0,
                "end_seconds": 12.0,
                "body": "本段重点展示了逆光轮廓与 Octane 体积雾层次。",
            }],
        })
        with closing(sqlite3.connect(self.path)) as db, db:
            for trig in (
                "bookmarks_search_ai", "bookmarks_search_au", "bookmarks_search_ad",
                "segments_search_ai", "segments_search_au", "segments_search_ad",
                "search_docs_ai", "search_docs_au", "search_docs_ad",
            ):
                db.execute(f"DROP TRIGGER IF EXISTS {trig}")
            db.execute("DROP TABLE IF EXISTS search_docs_fts")
            db.execute("DROP TABLE IF EXISTS search_docs")
            db.execute("PRAGMA user_version=8")

        before_reports = self.inspect("SELECT * FROM analysis_reports")
        before_segments = self.inspect("SELECT * FROM segments")
        with patch.object(LibraryStore, "_ensure_fts", side_effect=RuntimeError("v9 rollback fixture")):
            with self.assertRaises(RuntimeError):
                LibraryStore(self.path)
        self.assertEqual(self.inspect("PRAGMA user_version"), [(8,)])
        self.assertEqual(self.inspect("SELECT name FROM sqlite_master WHERE name='search_docs'"), [])

        upgraded = LibraryStore(self.path)
        self.assertEqual(self.inspect("PRAGMA user_version"), [(10,)])
        self.assertEqual(self.inspect("SELECT * FROM analysis_reports"), before_reports)
        self.assertEqual(self.inspect("SELECT * FROM segments"), before_segments)
        self.assertEqual(len(upgraded.search("preserve", scope="bookmarks")["results"]), 1)
        self.assertEqual(len(upgraded.search("体积雾", scope="reports")["results"]), 1)
        self.assertEqual(len(upgraded.search("caption", scope="transcripts")["results"]), 1)

    def test_v9_to_v10_adds_download_links_preserving_records(self):
        store = LibraryStore(self.path)
        item, _ = store.save(video(title="Relink preserve"))
        media = store.download_directory / "kept.mp4"
        media.parent.mkdir(parents=True, exist_ok=True)
        media.write_bytes(b"video-data")
        store.record_download(item["url"], "a" * 32, ["kept.mp4"])
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DROP TABLE IF EXISTS download_links")
            db.execute("PRAGMA user_version=9")
        upgraded = LibraryStore(self.path)
        self.assertEqual(self.inspect("PRAGMA user_version"), [(10,)])
        self.assertEqual(self.inspect("SELECT name FROM sqlite_master WHERE name='download_links'"), [("download_links",)])
        dl = upgraded.get_download(item["url"])
        self.assertIsNotNone(dl)
        self.assertEqual(dl["files"], ["kept.mp4"])
