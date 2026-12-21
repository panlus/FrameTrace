"""Offline bookmark removal, report lifecycle and loopback API regressions."""
import io
import json
import sqlite3
import unittest
import zipfile
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from frametrace.storage import LibraryStore, compute_media_sha256
from tests.helpers import video, workspace_temp
from tests.smoke_v09 import request, serving
from tests.test_m6_search_export import _seed_full_fixture, _tiny_jpeg_bytes


class BookmarkRemovalTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(workspace_temp("remove-bookmark-")))
        self.server = stack.enter_context(serving(root))
        self.store = self.server.store
        self.media = self.store.download_directory / "fixture.mp4"
        self.media.parent.mkdir(exist_ok=True)
        self.media.write_bytes(b"isolated download")
        self.fx = _seed_full_fixture(self.store, media_sha256=compute_media_sha256(self.media))
        self.bm = self.fx["bookmark"]
        self.bid = self.bm["id"]
        self.rid = self.fx["report"]["id"]
        self.directory = self.store.analysis_directory / f"bookmark-{self.bid}"
        self.path = f"/api/library/{self.bid}"
        self.download = self.store.record_download(self.bm["url"], "d" * 32, [self.media.name])

    def assert_download_kept(self):
        self.assertEqual(self.media.read_bytes(), b"isolated download")
        self.assertEqual(self.store.get_download(self.bm["url"]), self.download)

    def assert_purged(self):
        self.assertFalse(self.directory.exists())
        self.assertIsNone(self.store.get(self.bid, include_removed=True))
        with self.store._connect() as db:
            for table in ("removed_bookmarks", "media_analyses", "shots", "keyframes", "segments",
                          "media_transcripts", "analysis_reports", "vision_observations", "search_docs"):
                self.assertEqual(db.execute(f"SELECT COUNT(*) FROM {table} WHERE bookmark_id=?",
                                            (self.bid,)).fetchone()[0], 0, table)
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
        self.assertEqual(self.store.search("空间")["counts"]["total"], 0)
        self.assert_download_kept()

    def test_active_last_report_keeps_inputs_then_removal_cascades(self):
        request(self.server, "DELETE", f"/api/reports/{self.rid}")
        item = self.store.get(self.bid)
        self.assertEqual(item["report_count"], 0)
        self.assertEqual(item["preprocess"]["shot_count"], 2)
        self.assertEqual(item["transcript"]["segment_count"], 2)
        self.assertTrue(self.directory.is_dir())
        request(self.server, "DELETE", self.path)
        request(self.server, "DELETE", self.path, expected=404)
        self.assert_purged()

    def test_hidden_membership_search_counts_and_restore_after_restart(self):
        folder = self.store.create_folder("Research")["id"]
        self.store.update(self.bid, {"folder_id": folder})
        self.store.save(video(tags=["Octane"]))
        self.assertTrue(self.store.delete(self.bid))
        s = LibraryStore(self.store.db_path)
        self.assertFalse(s.delete(self.bid))
        self.assertIsNone(s.get(self.bid))
        self.assertIsNone(s.bookmark_for_download(self.bm["url"]))
        self.assertIsNone(s.update(self.bid, {"title": "stale edit"}))
        self.assertEqual(s.list(q="赛博工业", tag="Octane", folder=folder),
                         {"total": 1, "filtered": 0, "items": []})
        self.assertEqual(s.list_folders()["total"], 1)
        self.assertEqual(s.list_folders()["unclassified"], 1)
        self.assertEqual(s.list_folders()["items"][0]["count"], 0)
        self.assertEqual(s.update_folder(folder, name="Renamed")["count"], 0)
        tags = {t["name"]: t["count"] for t in s.list_tags()["tags"]}
        self.assertEqual((tags["布光"], tags["Octane"]), (0, 1))
        s.rebuild_search_index()
        for term in ("赛博工业", "赛博", "空间", "工业"):
            result = s.search(term, bookmark_id=self.bid)
            self.assertEqual(result["counts"]["bookmarks"], 0)
            self.assertNotIn("bookmark", [hit["kind"] for hit in result["results"]])
            self.assertEqual(result["counts"]["total"], len(result["results"]))
            self.assertFalse(s.search(term, scope="bookmarks")["results"])
        self.assertEqual(s.search("焦散折射")["results"][0]["latest_report_id"], self.rid)
        self.assertEqual(s.search("Anamorphic")["results"][0]["report_id"], self.rid)
        self.assertEqual(s.list_reports(q="匀速推轨")[0]["id"], self.rid)
        with self.assertRaises(ValueError):
            s.save_report(self.bid, self.fx["report"])
        item, created = s.save({"url": self.bm["url"]})
        self.assertTrue(created)
        self.assertEqual(item["id"], self.bid)
        for field in ("title", "notes", "tags"):
            self.assertEqual(item[field], self.bm[field])
        self.assertEqual(item["folder_id"], folder)
        self.assertEqual(s.list_folders()["items"][0]["count"], 1)
        self.assertEqual(s.list(tag="Octane")["filtered"], 2)
        self.assertEqual(s.search("赛博工业")["counts"]["bookmarks"], 1)
        self.assertEqual(item["latest_report_id"], self.rid)
        self.assertFalse(s.get_report(self.rid)["bookmark_removed"])
        self.assertFalse(item["preprocessed"] or item["transcribed"])
        self.assertFalse(s.save({"url": self.bm["url"]})[1])
        with self.assertRaisesRegex(ValueError, "在途"):
            s.save_report(self.bid, self.fx["report"], expected_created_at=self.bm["created_at"])
        self.assert_download_kept()

    def test_removal_counts_include_inputs_from_before_relink(self):
        self.store.delete_report(self.rid)
        other = self.media.with_name("replacement.mp4")
        other.write_bytes(b"different media")
        self.store.relink_download(self.bid, other)
        item = request(self.server, "GET", self.path)["item"]
        self.assertIsNone(item["preprocess"])
        self.assertIsNone(item["transcript"])
        self.assertEqual(item["removal_counts"], {"shots": 2, "frames": 2, "segments": 2})
        request(self.server, "DELETE", self.path)
        self.assertFalse(self.directory.exists())
        self.assertEqual(other.read_bytes(), b"different media")
        self.assertEqual(self.media.read_bytes(), b"isolated download")

    def test_versions_readers_download_and_final_cleanup(self):
        second = self.store.save_report(self.bid, dict(self.fx["report"], title="Second version"))
        with ExitStack() as stack:
            cancellations = [stack.enter_context(patch.object(manager, "cancel_for_bookmark"))
                             for manager in (self.server.pipeline, self.server.analyzer,
                                             self.server.preprocess, self.server.transcribe)]
            request(self.server, "DELETE", self.path)
            for cancel in cancellations:
                cancel.assert_called_once_with(self.bid)
        request(self.server, "GET", self.path, expected=404)
        request(self.server, "PATCH", self.path, {"title": "gone"}, expected=404)
        request(self.server, "DELETE", self.path, expected=404)
        self.assertEqual(request(self.server, "GET", "/api/library")["total"], 0)
        for url in ("/api/reports", f"{self.path}/reports", f"/api/reports?bookmark_id={self.bid}"):
            self.assertEqual([r["id"] for r in request(self.server, "GET", url)["reports"]],
                             [second["id"], self.rid])
        self.assertFalse(request(self.server, "GET", self.path + "/preprocess")["preprocessed"])
        self.assertFalse(request(self.server, "GET", self.path + "/transcript")["transcribed"])
        for suffix, method in (("/thumbnail", "get"), ("/thumbnail/local", "get_local")):
            with patch.object(self.server.thumbnails, method, return_value=("image/jpeg", _tiny_jpeg_bytes())):
                self.assertEqual(request(self.server, "GET", self.path + suffix)[1], _tiny_jpeg_bytes())
        self.assert_download_kept()
        restored = request(self.server, "POST", "/api/library", {"url": "https://youtu.be/m6search001"}, expected=201)
        self.assertTrue(restored["created"])
        self.assertEqual(restored["item"]["id"], self.bid)
        self.assertEqual(restored["item"]["report_count"], 2)
        request(self.server, "DELETE", self.path)
        request(self.server, "DELETE", f"/api/reports/{second['id']}")
        self.assertEqual(self.store.search("焦散")["results"][0]["latest_report_id"], self.rid)
        url = f"/api/reports/{self.rid}"
        report = request(self.server, "GET", url)["report"]
        self.assertTrue(report["bookmark_removed"])
        self.assertTrue(self.store.list_reports()[0]["bookmark_removed"])
        self.assertEqual(report["facts"]["transcript_snapshot"]["segment_count"], 2)
        frame = report["chapters"][0]["keyframe_ids"][0]
        self.assertEqual(request(self.server, "GET", f"{self.path}/keyframes/{frame}?report={self.rid}")[1],
                         _tiny_jpeg_bytes())
        with zipfile.ZipFile(io.BytesIO(request(self.server, "GET", url + "/export?format=md_zip")[1])) as z:
            self.assertEqual(sum(n.endswith(".jpg") for n in z.namelist()), 2)
            self.assertIn("焦散折射", z.read(next(n for n in z.namelist() if n.endswith(".md"))).decode())
        request(self.server, "DELETE", url)
        request(self.server, "DELETE", url, expected=404)
        request(self.server, "GET", self.path + "/reports", expected=404)
        self.assert_purged()

    def test_v10_upgrade_preserves_report_bytes_and_failed_purge_rolls_back(self):
        with self.store._connect() as db:
            before = tuple(db.execute("SELECT * FROM analysis_reports").fetchone())
            db.execute("DROP VIEW active_bookmarks")
            db.execute("DROP TABLE removed_bookmarks")
            db.execute("PRAGMA user_version=10")
        s = LibraryStore(self.store.db_path)
        self.assertEqual(s.list()["total"], 1)
        self.assertTrue(s.delete(self.bid))
        with s._connect() as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 12)
            self.assertEqual(tuple(db.execute("SELECT * FROM analysis_reports").fetchone()), before)
            db.execute("""CREATE TRIGGER fail_purge BEFORE DELETE ON bookmarks
                          BEGIN SELECT RAISE(ABORT, 'injected failure'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "injected failure"):
            s.delete_report(self.rid)
        self.assertIsNone(s.get(self.bid))
        self.assertEqual(s.get_report(self.rid)["title"], self.fx["report"]["title"])
        self.assertTrue(self.directory.is_dir())

    def clear(self):
        return request(self.server, "POST", "/api/storage/clear-analysis", {"confirm": "clear-analysis"})

    def preview(self):
        return request(self.server, "GET", self.path + "/removal")["usage"]

    def test_global_cleanup_shares_cover_prunes_uncited_and_exports_standalone_cover(self):
        run = self.directory / ("a" * 32)
        extra = run / "shot_0003_f01.jpg"
        extra.write_bytes(_tiny_jpeg_bytes())
        unrelated = run / "other.mp4"
        unrelated.write_bytes(b"not a cache file")
        v2 = dict(self.fx["report"], chapters=self.fx["report"]["chapters"][1:])
        v2 = self.store.save_report(self.bid, v2)
        before = self.preview()
        self.assertEqual(before["images"], 2)
        self.assertEqual(before["reports"], 2)
        self.assertGreater(before["cache_bytes"], extra.stat().st_size)
        self.assertEqual(before["video_bytes"], len(b"isolated download"))
        request(self.server, "POST", "/api/storage/clear-analysis", {}, expected=400)
        with self.store.pin_preprocess_run(self.bid, "a" * 32):
            request(self.server, "POST", "/api/storage/clear-analysis", {"confirm": "clear-analysis"}, expected=400)
        self.assertTrue(extra.exists())
        usage = self.clear()["usage"]
        self.assertEqual(usage["cache_bytes"], 0)
        self.assertEqual(usage["report_bytes"], before["report_bytes"])
        self.assertFalse(extra.exists())
        self.assertTrue(unrelated.exists())
        self.assert_download_kept()
        self.store.delete_report(self.rid)
        self.media.rename(self.media.with_name("offline.mp4"))
        request(self.server, "DELETE", self.path)
        self.store.rebuild_search_index()
        rid = v2["id"]
        report = self.store.get_report(rid)
        self.assertEqual(request(self.server, "GET", report["cover_keyframe_url"])[1], _tiny_jpeg_bytes())
        self.assertEqual(self.store.list_reports(q="焦散折射")[0]["id"], rid)
        self.assertEqual(self.store.search("Panlus Lab")["results"][0]["report_id"], rid)
        with zipfile.ZipFile(io.BytesIO(request(self.server, "GET", f"/api/reports/{rid}/export?format=md_zip")[1])) as z:
            self.assertEqual(sum(n.endswith(".jpg") for n in z.namelist()), 2)
            md = z.read(next(n for n in z.namelist() if n.endswith(".md"))).decode()
            for term in ("assets/cover.jpg", "焦散折射", "01:05", self.bm["url"]):
                self.assertIn(term, md)
        self.store.delete_report(rid)
        self.assertEqual(list(run.glob("*.jpg")), [])
        self.assertTrue(unrelated.exists())

    def test_relink_missing_original_and_delete_only_confirmed_external_file(self):
        preview = self.preview()
        external = self.media.parent.parent / "外部素材.mp4"
        self.media.rename(external)
        self.assertIsNone(self.preview()["video"])
        self.assertEqual(self.preview()["cache_bytes"], preview["cache_bytes"])
        self.assertTrue(self.store.get(self.bid)["missing_download"])
        self.store.relink_download(self.bid, external)
        self.assertTrue(self.store.get(self.bid)["transcribed"])
        self.assertTrue(self.store.get(self.bid)["preprocessed"])
        request(self.server, "DELETE", self.path, {"video_token": preview["video"]["token"]}, expected=400)
        request(self.server, "DELETE", self.path, {"path": str(external)}, expected=400)
        video = self.preview()["video"]
        self.assertEqual(Path(video["path"]), external)
        with patch("frametrace.storage.recycle_media", side_effect=PermissionError):
            request(self.server, "DELETE", self.path, {"video_token": video["token"]}, expected=400)
        self.assertTrue(self.store.get(self.bid)["preprocessed"])
        self.assertTrue(external.exists())
        trash = external.with_suffix(".recycled")
        with patch("frametrace.storage.recycle_media", side_effect=lambda p: p.rename(trash)) as recycle:
            request(self.server, "DELETE", self.path, {"video_token": video["token"]})
            recycle.assert_called_once_with(external)
        self.assertTrue(trash.exists())
        self.assertFalse(external.exists())
        self.assertIsNone(self.store.get_download(self.bm["url"]))
        self.assertIsNone(self.store.get_preprocess(self.bid))
        self.assertEqual(self.store.search("焦散折射")["results"][0]["report_id"], self.rid)
        self.assertTrue(self.store.get_report(self.rid)["bookmark_removed"])

    def test_cache_failure_is_retryable_and_delete_rolls_back_on_database_error(self):
        extra = self.directory / ("a" * 32) / "shot_0042_f01.jpg"
        extra.write_bytes(_tiny_jpeg_bytes())
        with self.store._connect() as db:
            db.execute("""CREATE TRIGGER refuse BEFORE DELETE ON shots
                BEGIN SELECT RAISE(ABORT, 'injected failure'); END""")
        token = self.preview()["video"]["token"]
        with patch("frametrace.storage.recycle_media") as recycle:
            request(self.server, "DELETE", self.path, {"video_token": token}, expected=503)
            recycle.assert_not_called()
        self.assertTrue(self.store.get(self.bid)["preprocessed"])
        self.assertTrue(extra.exists())
        with self.store._connect() as db:
            db.execute("DROP TRIGGER refuse")
        with patch.object(Path, "unlink", side_effect=PermissionError):
            result = request(self.server, "DELETE", self.path)
        self.assertTrue(result["warnings"])
        self.assertEqual(request(self.server, "GET", "/api/storage")["cache_bytes"], extra.stat().st_size)
        self.assertEqual(self.clear()["usage"]["cache_bytes"], 0)
        self.assertFalse(extra.exists())
        self.assert_download_kept()

    def test_snapshot_has_stable_segment_id_and_exact_version_after_cache_clear(self):
        tr = self.fx["transcript"]
        tr["segments"] = [{"start_seconds": 0, "end_seconds": 1, "text": "相邻第一句"},
                          {"start_seconds": 1, "end_seconds": 2, "text": "相邻第二句"}]
        saved = self.store.save_transcript(self.bid, tr)
        facts = dict(self.fx["report"]["facts"])
        del facts["transcript_snapshot"]
        v2 = self.store.save_report(self.bid, dict(self.fx["report"], facts=facts))
        self.store.save_report(self.bid, self.fx["report"])
        self.clear()
        for term in ("相邻第二句", "第二"):
            hits = self.store.search(term, scope="transcripts")["results"]
            self.assertEqual([(h["report_id"], h["segment_id"], h["start_seconds"]) for h in hits],
                             [(v2["id"], saved["segments"][1]["id"], 1.0)])

    def test_long_transcript_recovered_only_from_matching_original_on_upgrade(self):
        tr = self.fx["transcript"]
        tr["segments"] = [{"start_seconds": i, "end_seconds": i+1, "text": "文" * 3800} for i in range(60)]
        tr["segments"][-1]["text"] += "长转录尾部"
        self.store.save_transcript(self.bid, tr)
        facts = dict(self.fx["report"]["facts"])
        del facts["transcript_snapshot"]
        new = self.store.save_report(self.bid, dict(self.fx["report"], facts=facts))
        facts = new["facts"]
        snap = facts["transcript_snapshot"]
        self.assertEqual(snap["segment_count"], 60)
        snap.update(segments=snap["segments"][:55], segment_count=55, truncated=True)
        with self.store._connect() as db:
            db.execute("UPDATE analysis_reports SET facts_json=? WHERE id=?", (json.dumps(facts), new["id"]))
            db.execute("PRAGMA user_version=10")
        s = LibraryStore(self.store.db_path)
        s.clear_analysis_cache()
        self.assertEqual(s.search("长转录尾部")["results"][0]["report_id"], new["id"])
        self.assertEqual(s.get_report(new["id"])["facts"]["transcript_snapshot"]["segment_count"], 60)

    def test_preview_batches_directory_validation_but_cleanup_checks_every_path(self):
        from frametrace.download_files import checked_path
        run = self.directory / ("a" * 32)
        paths = [run / f"shot_{index:04d}_f01.jpg" for index in range(3, 103)]
        for path in paths:
            path.write_bytes(_tiny_jpeg_bytes())
        with patch("frametrace.storage.checked_path", wraps=checked_path) as check:
            before = self.preview()
            usage = request(self.server, "GET", "/api/storage")
            self.assertEqual(before["cache_bytes"], usage["cache_bytes"])
            self.assertFalse(any(c.args[0] in paths for c in check.call_args_list))
            self.clear()
            self.assertTrue(set(paths).issubset({c.args[0] for c in check.call_args_list}))
        self.assertFalse(any(p.exists() for p in paths))

    def test_missing_asset_does_not_silently_export_incomplete_zip(self):
        self.clear()
        (self.directory / ("a" * 32) / "shot002_f01.jpg").unlink()
        error = request(self.server, "GET", f"/api/reports/{self.rid}/export?format=md_zip", expected=502)
        self.assertEqual(error["error"]["code"], "asset_missing")
        self.assertIsNotNone(self.store.get_report(self.rid))

    def test_no_report_no_file_option_and_download_replacement(self):
        self.store.delete_report(self.rid)
        self.media.unlink()
        preview = self.preview()
        self.assertIsNone(preview["video"])
        self.assertEqual(preview["reports"], 0)
        self.assertGreater(preview["cache_bytes"], 0)
        self.media.write_bytes(b"isolated download")
        self.store.record_download(self.bm["url"], "f" * 32, [self.media.name])
        self.assertTrue(self.store.get(self.bid)["downloaded"])
        token = self.preview()["video"]["token"]
        self.media.write_bytes(b"changed file")
        request(self.server, "DELETE", self.path, {"video_token": token}, expected=400)
        request(self.server, "DELETE", self.path)
        self.assertEqual(self.media.read_bytes(), b"changed file")
        self.assertEqual(request(self.server, "GET", "/api/storage")["cache_bytes"], 0)
