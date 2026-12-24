"""Phase 0 regression cases: append-only timeline and local dispatcher."""
import logging
import sqlite3
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from src.tracking import scheduler
from src.tracking import timeline
import workbench as web

CODE = "CN-0000000000000A"
OTHER = "CN-0000000000000B"


class TimelineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        settings = patch.multiple(web, DATA=root, STATE=root / "workbench.sqlite")
        settings.start()
        self.addCleanup(settings.stop)
        web.init()
        self.client = web.app.test_client()
        self.headers = {"Origin": "http://localhost", "X-Workbench": web.TOKEN}

    def events(self, kind=None):
        with web.state() as db:
            return timeline.query_events(db, kind=kind, limit=200)

    def add_item(self, code=CODE, status="已选", **extra):
        columns = dict(code=code, status=status, stamp="2026-01-01T09:00:00")
        columns.update(extra)
        with web.state() as db:
            db.execute("INSERT INTO items(" + ",".join(columns) + ") VALUES(" +
                       ",".join("?" for _ in columns) + ")", list(columns.values()))

    def test_fresh_database_has_schema_and_no_invented_events(self):
        with web.state() as db:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view')")}
            self.assertTrue({"events", "status_history", "watch_tasks"}.issubset(tables))
            self.assertEqual(db.execute("SELECT value FROM preferences WHERE key='schema_version'").fetchone()[0],
                             timeline.SCHEMA_VERSION)
        self.assertEqual(self.events(), [])
        self.assertEqual(self.client.get("/api/events").json, {"rows": []})
        self.assertEqual(self.client.get("/api/timeline/" + CODE).json, {"rows": []})

    def test_update_records_only_real_status_changes(self):
        self.add_item()
        web.update(CODE, note="进度更新", generation_percent=20)
        self.assertEqual(self.events("status"), [])
        web.update(CODE, status="可预览")
        web.update(CODE, status="可预览")
        rows = self.events("status")
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["payload"]["from"], rows[0]["payload"]["to"]), ("已选", "可预览"))
        with web.state() as db:
            history = db.execute("SELECT from_status,to_status FROM status_history").fetchall()
        self.assertEqual([tuple(r) for r in history], [("已选", "可预览")])

    def test_dedupe_key_is_idempotent(self):
        with web.state() as db:
            self.assertEqual(timeline.record_event(db, "manual", "人工登记",
                                                  dedupe_key="note:1", source="user"), 1)
            self.assertEqual(timeline.record_event(db, "manual", "人工登记",
                                                  dedupe_key="note:1", source="user"), 0)
        self.assertEqual(len(self.events("manual")), 1)
        with self.assertRaises(ValueError):
            with web.state() as db:
                timeline.record_event(db, "unknown", "bad")

    def test_migration_baseline_is_honest_and_repeatable(self):
        self.add_item(status="可预览", version="v1", resume_engine="Resume Matcher")
        web.init()
        rows = self.events("migration")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["occurred_at"], None)
        self.assertEqual(rows[0]["payload"]["status"], "可预览")
        self.assertEqual(rows[0]["dedupe_key"], "migration:" + CODE)
        web.init()
        self.assertEqual(len(self.events("migration")), 1)
        self.assertEqual(self.events("status"), [])

    def test_startup_repair_is_recorded(self):
        self.add_item(status="投递中", version="v1", resume_engine="Resume Matcher")
        web.init()
        with web.state() as db:
            self.assertEqual(db.execute("SELECT status FROM items WHERE code=?", (CODE,)).fetchone()[0], "待核实")
        rows = self.events("status")
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["payload"]["from"], rows[0]["payload"]["to"]), ("投递中", "待核实"))
        self.assertIn("中断", rows[0]["payload"]["reason"])

    def test_batch_queue_writes_events_in_same_transaction(self):
        self.add_item()
        with patch.object(web.batch.styles, "validate_style", side_effect=lambda v: v), \
             patch.object(web.pool, "submit") as pool:
            response = self.client.post("/api/batch/generate", json={"items": {CODE: ""}},
                                        headers=self.headers)
            self.assertEqual(response.json, {"queued": 1})
            pool.assert_called_once()
        rows = self.events("status")
        self.assertEqual([r["payload"]["to"] for r in rows], ["生成中"])

    def test_read_only_endpoints(self):
        self.add_item()
        web.update(CODE, status="投递中")
        self.assertEqual(len(self.client.get("/api/events?kind=status").json["rows"]), 1)
        self.assertEqual(len(self.client.get("/api/timeline/" + CODE).json["rows"]), 1)
        web.update(CODE, status="待核实")
        self.assertEqual(len(self.client.get("/api/events?kind=status").json["rows"]), 2)
        self.assertEqual(self.client.get("/api/events?kind=unknown").status_code, 400)
        self.assertEqual(self.client.get("/api/events?code=invalid").status_code, 404)
        self.assertEqual(self.client.get("/api/timeline/invalid").status_code, 404)
        cursor = self.client.get("/api/events?limit=1").json["rows"][0]["id"]
        remaining = self.client.get("/api/events?before_id=" + str(cursor)).json["rows"]
        self.assertTrue(remaining)
        self.assertTrue(all(r["id"] < cursor for r in remaining))


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "state.sqlite"
        self.moment = datetime(2026, 1, 1, tzinfo=timezone.utc)
        log = logging.getLogger("test.dispatcher")
        log.setLevel(logging.CRITICAL + 1)  # the deliberate failure test must not spam CI logs
        log.addHandler(logging.NullHandler())
        self.dispatcher = scheduler.Dispatcher(path, interval=30,
                                              clock=lambda: self.moment.isoformat(timespec="seconds"),
                                              logger=log)
        with self.dispatcher.connection() as db:
            scheduler.create_tables(db)

    def advance(self, seconds):
        from datetime import timedelta
        self.moment += timedelta(seconds=seconds)

    def task(self, key, *, handler=None, **columns):
        if handler is not None:
            scheduler.register(key, handler)
            self.addCleanup(scheduler.unregister, key)
        with self.dispatcher.connection() as db:
            scheduler.schedule(db, "task-" + key, key, clock=lambda: self.moment.isoformat(timespec="seconds"),
                               **columns)
        return "task-" + key

    def row(self, key):
        with self.dispatcher.connection() as db:
            return dict(db.execute("SELECT * FROM watch_tasks WHERE key=?", (key,)).fetchone())

    def test_housekeep_and_unregistered_handler(self):
        self.task("housekeep")
        self.task("future-phase")
        with patch("socket.socket", side_effect=AssertionError("network access")):
            self.dispatcher.tick()
        self.assertEqual(self.row("task-housekeep")["last_status"], "ok")
        self.assertEqual(self.row("task-future-phase")["last_status"], "no-handler")
        for key in ("task-housekeep", "task-future-phase"):
            row = self.row(key)
            self.assertIsNone(row["lease_until"])
            self.assertEqual(row["next_check_at"], self.dispatcher.plus(30))

    def test_failures_back_off_without_killing_the_loop(self):
        calls = []

        def broken(task):
            calls.append(task["key"])
            raise RuntimeError("handler failed")

        self.task("broken", handler=broken)
        self.dispatcher.tick()
        self.assertEqual(self.row("task-broken")["failures"], 1)
        self.assertEqual(self.row("task-broken")["last_status"], "error")
        self.advance(31)
        self.dispatcher.tick()
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.row("task-broken")["failures"], 2)
        self.assertEqual(self.row("task-broken")["next_check_at"], self.dispatcher.plus(60))

    def test_expired_lease_reclaimed_and_live_lease_respected(self):
        key = self.task("housekeep")
        with self.dispatcher.connection() as db:
            db.execute("UPDATE watch_tasks SET lease_until=?,last_checked_at=NULL WHERE key=?",
                       (self.dispatcher.plus(-1), key))
        self.dispatcher.tick()
        self.assertEqual(self.row(key)["last_status"], "ok")
        with self.dispatcher.connection() as db:
            db.execute("UPDATE watch_tasks SET lease_until=?,last_status='claimed' WHERE key=?",
                       (self.dispatcher.plus(120), key))
        self.advance(60)
        self.dispatcher.tick()
        self.assertEqual(self.row(key)["last_status"], "claimed")

    def test_start_and_stop(self):
        done = threading.Event()
        self.task("housekeep", handler=lambda task: done.set() or "ran", interval_seconds=1)
        self.dispatcher.start()
        try:
            self.assertTrue(done.wait(3))
        finally:
            self.dispatcher.stop()
        self.assertIsNone(self.dispatcher._thread)


if __name__ == "__main__":
    unittest.main()
