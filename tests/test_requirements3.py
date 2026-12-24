"""Requirement 3: read-only progress checks, adaptive polling, guarded transitions."""
import json
import sqlite3
from contextlib import closing
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.tracking import progress
from src.tracking import scheduler
from src.tracking import timeline
import workbench as web

CODE = "CN-0000000000003A"
JOB = dict(code=CODE, title="光学算法实习生", company="示例科技", url="https://example.org/jobs/1", target_url="")


def memory_db():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE items(code TEXT PRIMARY KEY,selected INTEGER DEFAULT 1,
                  status TEXT DEFAULT '已选',stamp TEXT DEFAULT '')""")
    db.execute("CREATE TABLE preferences(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
    timeline.create_tables(db)
    scheduler.create_tables(db)
    return db


class PollingTests(unittest.TestCase):
    def test_status_machine_and_intervals(self):
        self.assertTrue(progress.allowed("已提交", "面试"))
        self.assertFalse(progress.allowed("已提交", "已提交"))
        self.assertFalse(progress.allowed("面试", "已提交"))
        self.assertEqual(progress.interval_seconds("offer"), 0)
        self.assertEqual(progress.interval_seconds("可预览"), 0)
        fresh = progress.interval_seconds("已提交")
        self.assertLess(fresh, progress.interval_seconds("已提交", stale_days=21))
        self.assertGreater(progress.interval_seconds("已提交", failures=2), fresh)
        self.assertLessEqual(progress.interval_seconds("已提交", failures=10, stale_days=99, jitter=0.15), 86400)

    def test_plan_adapts_and_disables(self):
        db = memory_db()
        seconds = progress.plan(db, CODE, "已提交", jitter=0)
        row = db.execute("SELECT * FROM watch_tasks WHERE key=?", ("progress:" + CODE,)).fetchone()
        self.assertEqual((row["interval_seconds"], row["kind"], row["code"]), (seconds, "progress", CODE))
        progress.plan(db, CODE, "offer", jitter=0)
        self.assertEqual(db.execute("SELECT enabled FROM watch_tasks WHERE key=?",
                                    ("progress:" + CODE,)).fetchone()[0], 0)

    def test_detect_and_readonly_recheck(self):
        db = memory_db()
        signals = progress.detect("示例科技 · 光学算法实习生 · 简历已被查看，后续有面试邀请")
        self.assertEqual([s["inferred_status"] for s in signals][:2], ["面试", "已查看"])
        text = "示例科技 · 光学算法实习生 · 简历已被查看，请等待后续通知。"
        with patch.object(progress, "public_url"):
            result = progress.check_site(db, CODE, JOB, fetcher=lambda url: text)
        self.assertEqual((result["status"], result["added"]), ("ok", 1))
        candidates = progress.candidates(db)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["payload"]["inferred_status"], "已查看")
        self.assertTrue(candidates[0]["needs_review"])
        with patch.object(progress, "public_url"):
            self.assertEqual(progress.check_site(db, CODE, JOB, fetcher=lambda url: text)["added"], 0)
        with patch.object(progress, "public_url"):
            blocked = progress.check_site(db, CODE, JOB,
                fetcher=lambda url: "示例科技 光学算法实习生 请登录后查看进度并输入验证码")
        self.assertEqual(blocked["status"], "needs-human")
        with patch.object(progress, "public_url"):
            unrelated = progress.check_site(db, CODE, JOB, fetcher=lambda url: "其他公司的其他岗位")
        self.assertEqual(unrelated["status"], "identity-unconfirmed")
        with patch.object(progress, "public_url", side_effect=ValueError("链接不可达")):
            self.assertEqual(progress.check_site(db, CODE, JOB)["status"], "unavailable")

    def test_confirmation_is_the_only_automatic_to_status_path(self):
        db = memory_db()
        db.execute("INSERT INTO items(code,status,stamp) VALUES(?, '已提交','2026-12-20T00:00:00')", (CODE,))
        payload = dict(code=CODE, inferred_status="面试", quote="原文片段", url=JOB["url"])
        timeline.record_event(db, "watch", "官网线索 · 面试", code=CODE, source="watch",
                              needs_review=True, dedupe_key="progress:demo", payload=payload)
        event_id = progress.candidates(db)[0]["id"]
        overview = progress.overview(db)
        self.assertEqual(overview[0]["pending"], 1)
        self.assertIn("面试", overview[0]["can_advance"])
        self.assertGreaterEqual(overview[0]["stale_days"], 0)
        with self.assertRaises(ValueError):
            progress.confirm(db, event_id, "已提交")
        self.assertEqual(progress.confirm(db, event_id, "面试"), "面试")
        self.assertEqual(db.execute("SELECT status FROM items").fetchone()[0], "面试")
        history = db.execute("SELECT from_status,to_status FROM status_history").fetchall()
        self.assertEqual([tuple(r) for r in history], [("已提交", "面试")])
        self.assertEqual(progress.candidates(db), [])
        with self.assertRaises(ValueError):
            progress.confirm(db, event_id, "offer")

    def test_reject_manual_and_handler(self):
        db = memory_db()
        db.execute("INSERT INTO items(code,status) VALUES(?, '已提交')", (CODE,))
        timeline.record_event(db, "watch", "官网线索 · 笔试", code=CODE, source="watch",
                              needs_review=True, dedupe_key="progress:reject",
                              payload=dict(code=CODE, inferred_status="笔试"))
        progress.reject(db, progress.candidates(db)[0]["id"])
        self.assertEqual(db.execute("SELECT status FROM items").fetchone()[0], "已提交")
        self.assertEqual(progress.manual(db, CODE, "笔试", "电话告知"), "笔试")
        self.assertEqual(db.execute("SELECT status FROM items").fetchone()[0], "笔试")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "state.sqlite"
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("CREATE TABLE items(code TEXT PRIMARY KEY,status TEXT DEFAULT '已选',stamp TEXT DEFAULT '')")
            conn.execute("CREATE TABLE preferences(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
            timeline.create_tables(conn)
            scheduler.create_tables(conn)
            conn.execute("INSERT INTO items(code,status) VALUES(?, '笔试')", (CODE,))
        with patch.object(progress, "check_site", return_value=dict(status="ok", added=1)) as check:
            handler = progress.make_handler(lambda: path, lambda code: JOB)
            result = handler({"code": CODE, "key": "progress:" + CODE})
            self.assertEqual(result, "ok,added=1")
            check.assert_called_once()
            self.assertEqual(handler({"code": ""}), "no-code")


class Requirement3ApiTests(unittest.TestCase):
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
        with web.state() as db:
            db.execute("INSERT INTO items(code,status,stamp) VALUES(?, '已提交','2026-12-20T00:00:00')", (CODE,))
            progress.plan(db, CODE, "已提交", jitter=0)

    def test_progress_cannot_bypass_submission_checks(self):
        for current, target in (("待核实", "需处理"), ("可预览", "投递中"), ("投递中", "已提交")):
            self.assertFalse(progress.allowed(current, target))
        self.assertIn("面试", web.BUSY)

    def test_overview_and_guarded_transitions(self):
        data = self.client.get("/api/progress").json
        self.assertEqual(data["rows"][0]["status"], "已提交")
        self.assertTrue(data["rows"][0]["next_check_at"])
        self.assertEqual(data["candidates"], [])
        self.assertEqual(self.client.post("/api/progress/manual", json={"code": CODE, "status": "面试"}).status_code, 403)
        self.assertEqual(self.client.post("/api/progress/manual", json={"code": CODE, "status": "已提交"},
                                          headers=self.headers).status_code, 400)
        result = self.client.post("/api/progress/manual", json={"code": CODE, "status": "面试", "reason": "电话通知"},
                                  headers=self.headers).json
        self.assertEqual(result["status"], "面试")
        with web.state() as db:
            self.assertEqual([tuple(r) for r in db.execute("SELECT from_status,to_status FROM status_history")],
                            [("已提交", "面试")])
        self.assertEqual(self.client.post("/api/progress/check", json={"code": "invalid"},
                                          headers=self.headers).status_code, 400)

    def test_check_confirm_reject_endpoints(self):
        text = "示例科技 · 光学算法实习生 · 简历已被查看"
        with patch.object(progress, "public_url"), patch.object(progress, "page_text", return_value=text), \
             patch.object(web, "progress_job", return_value=JOB):
            result = self.client.post("/api/progress/check", json={"code": CODE}, headers=self.headers).json
        self.assertEqual(result["added"], 1)
        candidate = self.client.get("/api/progress").json["candidates"][0]
        self.assertEqual(candidate["payload"]["inferred_status"], "已查看")
        self.assertEqual(self.client.post("/api/progress/confirm", json={"id": candidate["id"],
                                                                          "status": "可预览"},
                                          headers=self.headers).status_code, 400)
        self.client.post("/api/progress/confirm", json={"id": candidate["id"], "status": "已查看"},
                        headers=self.headers)
        self.assertEqual(self.client.get("/api/progress").json["rows"][0]["status"], "已查看")
        self.assertEqual(self.client.get("/api/progress").json["candidates"], [])


if __name__ == "__main__":
    unittest.main()
