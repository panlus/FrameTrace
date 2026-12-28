"""Offline scope ordering, membership and one-step undo in the real HTTP API."""
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from frametrace.storage import LibraryStore
from tests.helpers import video, workspace_temp
from tests.smoke_v09 import request, serving
from tests.test_m6_search_export import _seed_full_fixture


class LibraryOrderTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(workspace_temp("library-order-")))
        self.server = self.enterContext(serving(self.root))
        self.store = self.server.store
        self.series = self.store.create_folder("Series")["id"]

    def add(self, n, folder=None):
        return self.store.save(video(f"https://youtu.be/episode{n:04d}", folder_id=folder))[0]["id"]

    def orders(self):
        return request(self.server, "GET", "/api/library")["orders"]

    def order(self, folder, previous, ids=None, status=200, **options):
        change = {"undo": True} if ids is None else {"ids": ids}
        return request(self.server, "POST", "/api/library/order",
                       {"folder": str(folder), "previous": previous, **change, **options}, status)

    def test_episode_six_independent_orders_persist_after_reopening(self):
        series = str(self.series)
        episodes = [self.add(n, self.series) for n in range(1, 6)]
        self.order(series, episodes[::-1], episodes)
        six = self.add(6, self.series)
        order = episodes + [six]
        self.assertEqual(self.order(series, [six, *episodes], order), {"ids": order, "can_undo": True})
        self.order(series, order, order)  # No change must preserve the undo snapshot.
        self.assertEqual(self.orders()["all"]["ids"], order[::-1])
        self.order("all", order[::-1], order)
        self.store.update(episodes[2], {"title": "Renamed", "tags": ["Edited"], "folder_id": self.series})
        self.assertEqual(self.orders(), LibraryStore(self.store.db_path).list()["orders"])
        self.assertEqual(self.order(series, order), {"ids": [six, *episodes], "can_undo": False})
        self.order(series, [six, *episodes], status=409)
        self.assertEqual(self.orders()["all"], {"ids": order, "can_undo": True, "revision": 1})
        self.assertEqual(self.order("all", order)["ids"], order[::-1])

    def test_move_unclassified_delete_folder_and_delete_card(self):
        a, b = self.add(1), self.add(2)
        c, d = self.add(3, self.series), self.add(4, self.series)
        self.order("unclassified", [b, a], [a, b])
        self.order("all", [d, c, b, a], [c, a, d, b])
        self.store.update(a, {"folder_id": self.series})
        orders = self.orders()
        self.assertEqual(orders[str(self.series)]["ids"], [a, d, c])
        self.assertEqual(orders["unclassified"], {"ids": [b], "can_undo": False, "revision": 1})
        self.store.delete_folder(self.series)
        orders = self.orders()
        self.assertNotIn(str(self.series), orders)
        self.assertEqual(orders["all"], {"ids": [c, a, d, b], "can_undo": True, "revision": 1})
        self.assertCountEqual(orders["unclassified"]["ids"][:-1], [a, c, d])
        self.assertEqual(orders["unclassified"]["ids"][-1], b)
        self.store.delete(d)
        self.assertEqual(self.orders()["all"], {"ids": [c, a, b], "can_undo": False, "revision": 1})
        newest = self.add(5)
        self.assertEqual(self.orders()["all"]["ids"], [newest, c, a, b])

    def test_removed_bookmark_with_report_restores_to_front_and_purges_cleanly(self):
        fixture = _seed_full_fixture(self.store)
        bookmark = fixture["bookmark"]
        another = self.add(1)
        self.store.delete(bookmark["id"])
        self.assertEqual(self.orders()["all"]["ids"], [another])
        self.store.save({"url": bookmark["url"]})
        for scope in ("all", "unclassified"):
            self.assertEqual(self.orders()[scope]["ids"], [bookmark["id"], another])
        self.store.delete(bookmark["id"])
        self.store.delete_report(fixture["report"]["id"])
        for scope in ("all", "unclassified"):
            self.assertEqual(self.orders()[scope]["ids"], [another])

    def test_restore_into_different_folder_preserves_old_folder_undo(self):
        bookmark = _seed_full_fixture(self.store)["bookmark"]
        self.store.delete(bookmark["id"])
        a, b = self.add(1), self.add(2)
        self.order("unclassified", [b, a], [a, b])
        self.store.save({"url": bookmark["url"], "folder_id": self.series})
        orders = self.orders()
        self.assertEqual(orders["unclassified"], {"ids": [a, b], "can_undo": True, "revision": 1})
        self.assertEqual(orders[str(self.series)]["ids"], [bookmark["id"]])
        self.assertEqual(orders["all"]["ids"], [bookmark["id"], b, a])

    def test_invalid_permutations_and_stale_tab_leave_order_untouched(self):
        a, b, c = self.add(1), self.add(2), self.add(3, self.series)
        before = self.orders()
        for invalid in ([a, a], [a, c], [a], [True, b], [1.0, b], [a, "2"], ["abc", {}]):
            self.order("unclassified", [b, a], invalid, 400)
        self.order("all", [a, b], [b, a], 409)
        self.order("missing", [], [], 400)
        self.order(999, [], [], 409)
        self.assertEqual(before, self.orders())
        self.order("all", [c, b, a], [a, b, c])
        conflict = self.order("all", [c, b, a], [c, a, b], 409)
        self.assertEqual(conflict["error"]["code"], "order_conflict")
        self.assertEqual(self.orders()["all"]["ids"], [a, b, c])

    def test_drag_back_rejects_late_write_without_replacing_undo(self):
        a, b = self.add(1), self.add(2)
        self.assertTrue(all(o["revision"] == 0 for o in self.orders().values()))
        self.assertEqual(self.order("all", [b, a], [a, b], revision=0),
                         {"ids": [a, b], "can_undo": True, "revision": 1})
        # The final request wins the race even though it matches the DB exactly.
        barrier = self.order("all", [a, b], [a, b], revision=1)
        self.assertEqual(barrier, {"ids": [a, b], "can_undo": True, "revision": 2})
        self.assertEqual(LibraryStore(self.store.db_path).list()["orders"]["all"], barrier)
        late = self.order("all", [a, b], [b, a], 409, revision=1)
        self.assertEqual(late["error"]["code"], "order_conflict")
        self.order("all", [a, b], status=409, revision=1)
        self.assertEqual(self.order("all", [a, b], revision=2),
                         {"ids": [b, a], "can_undo": False, "revision": 3})
        self.assertEqual(self.orders()["unclassified"]["revision"], 0)

    def test_legacy_reorder_and_undo_invalidate_old_draft_but_membership_uses_previous(self):
        a, b = self.add(1), self.add(2)
        self.order("all", [b, a], [a, b])
        self.order("all", [a, b], [a, b])
        self.assertEqual(self.orders()["all"]["revision"], 1)
        self.assertEqual(self.order("all", [a, b]), {"ids": [b, a], "can_undo": False})
        self.order("all", [b, a], [a, b], 409, revision=0)
        c = self.add(3)
        self.order("all", [b, a], [a, b], 409, revision=2)
        self.assertEqual(self.orders()["all"], {"ids": [c, b, a], "can_undo": False, "revision": 2})

    def test_invalid_revisions_are_rejected_before_writing(self):
        a, b = self.add(1), self.add(2)
        before = self.orders()
        for bad in (-1, 0.0, False, None, "0", [], {}):
            self.order("all", [b, a], [a, b], 400, revision=bad)
        self.order("all", [b, a], [a, b], 409, revision=1)
        self.assertEqual(self.orders(), before)

    def test_read_and_restart_repair_missing_wrong_and_orphan_positions(self):
        hidden = _seed_full_fixture(self.store)["bookmark"]["id"]
        self.store.delete(hidden)
        gone = str(self.store.create_folder("Gone")["id"])
        self.store.delete_folder(int(gone))
        a, b, c, d = (self.add(n, self.series) for n in range(1, 5))
        e, f = self.add(5), self.add(6)
        series = str(self.series)
        self.order("all", [f, e, d, c, b, a], [b, f, c, e, a, d])
        self.order(series, [d, c, b, a], [b, a, d, c])
        self.order("unclassified", [f, e], [e, f])

        def contents(db):
            return [db.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()
                    for table in ("bookmarks", "removed_bookmarks", "analysis_reports", "folders")]

        def slots(db):
            return db.execute("SELECT * FROM library_positions ORDER BY bookmark_id, scope").fetchall()

        with self.store._connect() as db:
            db.execute("UPDATE bookmarks SET created_at='2020-01-01' WHERE id=?", (d,))
            before = contents(db)
            db.execute("DELETE FROM library_positions WHERE scope='all' AND bookmark_id IN (?,?)", (c, d))
            db.execute("DELETE FROM library_positions WHERE scope=? AND bookmark_id=?", (series, b))
            valid = slots(db)
            db.executemany("INSERT INTO library_positions VALUES (?,?,0)",
                           [(a, gone), (e, series), (hidden, "all")])
            db.execute("INSERT INTO library_undo VALUES (?, '[]')", (gone,))
            damaged = slots(db)

        expected = {
            "all": {"ids": [b, f, e, a, c, d], "can_undo": False, "revision": 1},
            series: {"ids": [a, d, c, b], "can_undo": False, "revision": 1},
            "unclassified": {"ids": [e, f], "can_undo": True, "revision": 1},
        }
        self.assertEqual(self.orders(), expected)
        with self.store._connect() as db:
            self.assertEqual(slots(db), damaged)  # GET projects valid members without writing.
        reopened = LibraryStore(self.store.db_path)
        self.assertEqual(reopened.list()["orders"], expected)
        with reopened._connect() as db:
            repaired = slots(db)
            self.assertEqual(len(repaired), 12)
            self.assertTrue(set(valid).issubset(repaired))
            self.assertFalse(db.execute("SELECT 1 FROM library_undo WHERE scope=?", (gone,)).fetchone())
        LibraryStore(self.store.db_path)
        with reopened._connect() as db:
            self.assertEqual(slots(db), repaired)
        expected[series] = self.order(series, [a, d, c, b], [b, a, d, c], revision=1)
        self.assertEqual(LibraryStore(self.store.db_path).list()["orders"], expected)
        with reopened._connect() as db:
            self.assertEqual(contents(db), before)

    def test_upgrade_initializes_from_creation_time_once_without_touching_bookmarks(self):
        path = self.root / "v12.db"
        with patch.object(LibraryStore, "_ensure_library_order"):
            old = LibraryStore(path)
            folder = old.create_folder("Demo")["id"]
            for index in range(3):
                old.save(video(f"https://youtu.be/episode{index:04d}", folder_id=folder))
            with old._connect() as db:
                db.execute("UPDATE bookmarks SET created_at='2026-01-01T00:00:00+00:00'")
                db.execute("UPDATE bookmarks SET created_at='2026-01-02T00:00:00+00:00' WHERE id=1")
                before = db.execute("SELECT * FROM bookmarks ORDER BY id").fetchall()
        upgraded = LibraryStore(path)
        self.assertEqual(upgraded.list()["orders"][str(folder)]["ids"], [1, 3, 2])
        upgraded.set_library_order({"folder": "all", "previous": [1, 3, 2], "ids": [3, 1, 2]})
        self.assertEqual(LibraryStore(path).list()["orders"]["all"]["ids"], [3, 1, 2])
        with upgraded._connect() as db:
            self.assertEqual(before, db.execute("SELECT * FROM bookmarks ORDER BY id").fetchall())
