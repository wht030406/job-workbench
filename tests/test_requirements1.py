"""Requirement 1: graduation windows, local application limits and deadline reminders."""
import json
import sqlite3
from contextlib import closing
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from src.tracking import eligibility
from src.tracking import reminders
from src.tracking import timeline
import workbench as web

CODE = "CN-0000000000001A"
OTHER = "CN-0000000000001B"


def memory_db():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE items(code TEXT PRIMARY KEY,status TEXT DEFAULT '已选')")
    timeline.create_tables(db)
    eligibility.create_tables(db)
    reminders.create_tables(db)
    return db


class EligibilityTests(unittest.TestCase):
    def test_profile_validation_and_offset(self):
        db = memory_db()
        eligibility.save_profile(db, {"graduation_start": "2027-06-01", "graduation_end": "2027-06-30",
                                    "utc_offset": "-05:00"})
        p = eligibility.profile(db)
        self.assertTrue(p["configured"])
        self.assertEqual(timeline.display_time("2026-12-24T13:22:06+00:00", p["utc_offset"]),
                         "2026-12-24 08:22 (UTC-05:00)")
        for bad in ({"graduation_start": "2027-01-01"}, {"graduation_start": "x", "graduation_end": "y"},
                    {"utc_offset": "Asia/Shanghai"}, {"graduation_start": "2028-01-01", "graduation_end": "2027-01-01"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                eligibility.save_profile(db, bad)

    def test_three_state_verdict_needs_confirmed_rule(self):
        db = memory_db()
        profile = {"configured": True, "graduation_start": "2027-06-01", "graduation_end": "2027-06-30"}
        rule = dict(id=1, company="示例科技", season="2027届", window_start="2026-09-01",
                    window_end="2027-08-31", confirmed=1, evidence="公告写明", source_url="",
                    observed_at="", confidence=1.0, max_attempts=0, cooldown_days=0)
        self.assertEqual(eligibility.evaluate({"graduation": "2027届"}, profile, rule)["status"], "符合")
        short = dict(rule, window_end="2027-05-31")
        self.assertEqual(eligibility.evaluate({"graduation": "2027届"}, profile, short)["status"], "不符合")
        self.assertEqual(eligibility.evaluate({"graduation": "2028届"}, profile, rule)["status"], "需人工核实")
        self.assertEqual(eligibility.evaluate({}, {"configured": False}, rule)["status"], "需人工核实")
        self.assertEqual(eligibility.evaluate({}, profile, dict(rule, confirmed=0))["status"], "需人工核实")

    def test_candidate_rule_extraction_is_unconfirmed(self):
        text = "2027届校园招聘：要求 2026年9月至2027年8月毕业 的海外及内地学生均可申请。"
        suggestion = eligibility.suggest_from_text(text)
        self.assertEqual((suggestion["window_start"], suggestion["window_end"], suggestion["season"]),
                         ("2026-09-01", "2027-08-31", "2027届"))
        self.assertFalse(suggestion["confirmed"])
        self.assertIsNone(eligibility.suggest_from_text("长期有效，随时投递"))

    def test_attempt_limit_and_cooldown(self):
        db = memory_db()
        job = {"company": "示例科技", "graduation": "2027届"}
        policy = dict(max_attempts=2, cooldown_days=30)
        self.assertTrue(eligibility.check_attempts(db, job, policy)[0])
        eligibility.record_attempt(db, job, dedupe_key="one")
        allowed, _, count = eligibility.check_attempts(db, job, policy)
        self.assertFalse(allowed)  # cooldown blocks the second attempt
        self.assertEqual(count, 1)
        eligibility.save_policy(db, {"company": "示例科技", "season": "2027届", "cooldown_days": 0,
                                    "max_attempts": 2})
        saved = eligibility.policy_for(db, "示例科技", "2027届")
        allowed, reason, _ = eligibility.check_attempts(db, job, saved)
        self.assertTrue(allowed)
        eligibility.record_attempt(db, job, dedupe_key="two")
        allowed, reason, _ = eligibility.check_attempts(db, job, saved)
        self.assertFalse(allowed)
        self.assertIn("上限", reason)
        self.assertIn("本地记录", reason)
        self.assertEqual(len(db.execute("SELECT * FROM attempts").fetchall()), 2)

    def test_seed_attempts_from_archives(self):
        db = memory_db()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name) / "投递归档" / CODE / "abc"
        folder.mkdir(parents=True)
        (folder / "投递记录.json").write_text(json.dumps(
            {"code": CODE, "company": "示例科技", "created_at": "2026-12-01T10:00:00"}), encoding="utf-8")
        self.assertEqual(eligibility.seed_attempts(db, Path(tmp.name) / "投递归档"), 1)
        self.assertEqual(eligibility.seed_attempts(db, Path(tmp.name) / "投递归档"), 0)
        self.assertEqual(eligibility.check_attempts(db, {"company": "示例科技"}, None)[2], 1)


class ReminderTests(unittest.TestCase):
    def test_deadline_ladder_change_event_and_ics(self):
        db = memory_db()
        self.assertEqual(reminders.parse_deadline("2027-01-01", "+08:00"), "2026-12-31T16:00:00+00:00")
        self.assertIsNone(reminders.parse_deadline("", "+08:00"))
        cat = sqlite3.connect(":memory:")
        cat.row_factory = sqlite3.Row
        cat.execute("CREATE TABLE jobs(code TEXT,deadline TEXT,active INTEGER)")
        cat.execute("INSERT INTO jobs VALUES(?,?,1)", (CODE, "2027-01-01"))
        self.assertEqual(reminders.sync_deadlines(db, cat, "+08:00"), 0)
        cat.execute("UPDATE jobs SET deadline='2026-12-20'")
        self.assertEqual(reminders.sync_deadlines(db, cat, "+08:00"), 1)
        change = [e for e in timeline.query_events(db, kind="watch")]
        self.assertEqual(len(change), 1)
        self.assertEqual(change[0]["code"], CODE)
        # Reminder generation is relative to now, so use a near deadline instead.
        soon = (datetime.now(timezone.utc) + timedelta(days=5)).isoformat(timespec="seconds")
        db.execute("UPDATE job_deadlines SET deadline_at=? WHERE code=?", (soon, CODE))
        self.assertEqual(reminders.generate(db), 1)
        rows = reminders.rows(db)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["level"], 7)
        self.assertEqual(reminders.generate(db), 0)  # dedupe key keeps it idempotent
        text = reminders.ics(rows[0])
        self.assertIn("BEGIN:VCALENDAR", text)
        self.assertIn("DTSTART;VALUE=DATE:", text)
        self.assertIn("TRIGGER:-P1D", text)
        self.assertIn(rows[0]["dedupe_key"] + "@job-workbench.local", text)
        self.assertEqual(reminders.dismiss(db, rows[0]["dedupe_key"]), 1)
        self.assertEqual(reminders.rows(db), [])
        # Already submitted jobs stop nagging.
        db.execute("INSERT INTO items(code,status) VALUES(?, '已提交')", (CODE,))
        db.execute("UPDATE reminders SET dismissed=0")
        self.assertEqual(reminders.generate(db), 0)


class Requirement1ApiTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        settings = patch.multiple(web, DATA=self.root, STATE=self.root / "workbench.sqlite")
        settings.start()
        self.addCleanup(settings.stop)
        web.init()
        self.client = web.app.test_client()
        self.headers = {"Origin": "http://localhost", "X-Workbench": web.TOKEN}
        self.add_job()

    def add_job(self, code=CODE, description="2027届校园招聘：要求 2026年9月至2027年8月毕业 的学生申请。"):
        with closing(sqlite3.connect(self.root / "jobs.sqlite")) as db, db:
            db.execute("""INSERT OR REPLACE INTO jobs(code,first,active,region,source,title,company,city,
                          category,kind,url,posted,deadline,observed,degree,graduation,description)
                          VALUES(?,?,1,'CN','opencli_boss','光学算法实习生','示例科技','深圳','工程研发',
                          '校招','https://example.org/jobs/1','2026-12-20','','2026-12-24','本科','2027届',?)""",
                       (code, "2026-12-24", description))

    def test_profile_policy_and_verdict_endpoints(self):
        self.assertEqual(self.client.post("/api/profile", json={}).status_code, 403)
        self.assertTrue(self.client.get("/api/jobs").json["rows"][0]["eligibility"]["status"] == "需人工核实")
        self.client.post("/api/profile", json={"graduation_start": "2027-06-01", "graduation_end": "2027-06-30",
                                               "utc_offset": "+08:00"}, headers=self.headers)
        self.assertEqual(self.client.get("/api/profile").json["configured"], True)
        suggestion = self.client.get("/api/policy/suggest/" + CODE).json["suggestion"]
        self.assertEqual(suggestion["window_end"], "2027-08-31")
        rule = dict(company="示例科技", season="2027届", window_start=suggestion["window_start"],
                    window_end=suggestion["window_end"], evidence=suggestion["evidence"], confirmed=False)
        self.client.post("/api/policy", json=rule, headers=self.headers)
        self.assertEqual(self.client.get("/api/jobs").json["rows"][0]["eligibility"]["status"], "需人工核实")
        self.client.post("/api/policy", json=dict(rule, confirmed=True), headers=self.headers)
        listing = self.client.get("/api/jobs").json
        self.assertEqual(listing["rows"][0]["eligibility"]["status"], "符合")
        self.assertEqual(self.client.get("/api/jobs?eligibility=符合").json["total"], 1)
        self.assertEqual(self.client.get("/api/jobs?eligibility=不符合").json["total"], 0)
        self.assertEqual(self.client.get("/api/jobs?eligibility=unknown").status_code, 400)
        detail = self.client.get("/api/job/" + CODE).json
        self.assertEqual(detail["eligibility"]["status"], "符合")
        self.assertIn("公司认定", detail["eligibility"]["reason"])
        self.assertEqual(self.client.get("/api/policy/suggest/invalid").status_code, 404)
        self.assertEqual(self.client.get("/api/policies").json["rows"][0]["company"], "示例科技")

    def test_reminders_and_localized_timeline(self):
        with web.state() as db:
            due = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat(timespec="seconds")
            db.execute("INSERT INTO job_deadlines(code,deadline_at,confidence) VALUES(?,?,1.0)", (CODE, due))
            reminders.generate(db)
        data = self.client.get("/api/reminders").json
        self.assertEqual(len(data["rows"]), 1)
        key = data["rows"][0]["dedupe_key"]
        ics = self.client.get("/api/reminder/" + key + ".ics")
        self.assertEqual(ics.status_code, 200)
        self.assertIn(b"BEGIN:VCALENDAR", ics.data)
        self.assertEqual(self.client.get("/api/reminder/missing.ics").status_code, 404)
        self.assertEqual(self.client.post("/api/reminder/dismiss", json={"key": key}).status_code, 403)
        self.client.post("/api/reminder/dismiss", json={"key": key}, headers=self.headers)
        self.assertEqual(self.client.get("/api/reminders").json["rows"], [])
        self.client.post("/api/profile", json={"graduation_start": "2027-06-01", "graduation_end": "2027-06-30",
                                               "utc_offset": "-05:00"}, headers=self.headers)
        with web.state() as db:
            timeline.record_event(db, "manual", "测试事件", source="user", code=CODE)
        event = self.client.get("/api/timeline/" + CODE).json["rows"][0]
        self.assertTrue(event["display_time"].endswith("(UTC-05:00)"))
        self.assertEqual(event["source_label"], "人工登记")

    def test_submission_blocked_before_archiving(self):
        folder = self.root / "material"
        folder.mkdir()
        (folder / "resume.pdf").write_bytes(b"%PDF-demo")
        (folder / "payload.json").write_text(json.dumps({"profile": {"name": "测试用户"}}), encoding="utf-8")
        version = web.tasks.digest(folder / "resume.pdf")
        with web.state() as db:
            db.execute("""INSERT OR REPLACE INTO items(code,selected,status,version,folder,channel,recipient,
                          target_url,resume_engine) VALUES(?,1,'可预览',?,?,'招聘邮箱','jobs@example.org',
                          'https://example.org/jobs/1','Resume Matcher')""", (CODE, version, str(folder)))
            eligibility.save_policy(db, {"company": "示例科技", "season": "2027届", "max_attempts": 1})
            eligibility.record_attempt(db, {"company": "示例科技", "graduation": "2027届"},
                                       dedupe_key="earlier")
            db.execute("UPDATE attempts SET submitted_at=?", ("2020-01-01T00:00:00+00:00",))
        job = dict(code=CODE, company="示例科技", graduation="2027届", active=1, deadline="",
                   channel="招聘邮箱", recipient="jobs@example.org", url="https://example.org/jobs/1",
                   title="光学算法实习生", description="测试")
        with patch.object(web, "get_job", return_value=job), \
             patch.object(web.tasks, "archive_submission", side_effect=AssertionError("不应进入归档")):
            web.execute_one(CODE, "submit")
        with web.state() as db:
            row = db.execute("SELECT status,note FROM items WHERE code=?", (CODE,)).fetchone()
        self.assertEqual(row["status"], "需处理")
        self.assertIn("上限", row["note"])


if __name__ == "__main__":
    unittest.main()
