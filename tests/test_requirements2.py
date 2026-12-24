"""Requirement 2: read-only mail candidates, human confirmation and calendar export."""
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from src.tracking import calendar_sync
from src.tracking import eligibility
from src.tracking import mail_sync
from src.tracking import reminders
from src.tracking import timeline
import workbench as web

CODE = "CN-0000000000002A"


def raw_mail(subject="面试邀请", body="您好，请于 2027-01-05 下午 2:00 参加技术面试。",
             message_id="<demo@example.org>"):
    return ("From: HR <hr@example.org>\r\nTo: me@example.org\r\nSubject: " + subject +
            "\r\nMessage-ID: " + message_id + "\r\nIn-Reply-To: <sent@example.org>\r\n"
            "Date: Mon, 21 Dec 2026 10:00:00 +0800\r\n"
            "MIME-Version: 1.0\r\nContent-Type: multipart/mixed; boundary=X\r\n\r\n"
            "--X\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n" + body + "\r\n"
            "--X\r\nContent-Type: application/pdf\r\n\r\n%PDF-ATTACHMENT\r\n--X--\r\n").encode("utf-8")


def memory_db():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE items(code TEXT PRIMARY KEY,status TEXT DEFAULT '已选',company TEXT DEFAULT '',receipt TEXT DEFAULT '')")
    db.execute("CREATE TABLE preferences(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
    timeline.create_tables(db)
    eligibility.create_tables(db)
    reminders.create_tables(db)
    return db


class MailParsingTests(unittest.TestCase):
    def tearDown(self):
        mail_sync.clear()

    def test_config_is_memory_only(self):
        self.assertFalse(mail_sync.connected())
        mail_sync.configure({"host": "imap.example.org", "port": 993,
                             "user": "me@example.org", "password": "app-password"})
        self.assertTrue(mail_sync.connected())
        self.assertEqual(mail_sync.CONFIG["folder"], "INBOX")
        for bad in ({"host": "bad host!", "user": "x", "password": "y"},
                    {"host": "imap.example.org", "user": "", "password": "y"},
                    {"host": "imap.example.org", "user": "x", "password": ""},
                    {"host": "imap.example.org", "user": "x", "password": "y", "port": "abc"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                mail_sync.configure(bad)
        mail_sync.clear()
        self.assertFalse(mail_sync.connected())

    def test_parse_only_plain_text_and_headers(self):
        message = mail_sync.parse_message(raw_mail())
        self.assertEqual(message["message_id"], "<demo@example.org>")
        self.assertIn("<sent@example.org>", message["references"])
        self.assertIn("技术面试", message["body"])
        self.assertNotIn("%PDF-ATTACHMENT", message["body"])

    def test_classify_is_only_a_suggestion(self):
        found = mail_sync.classify("面试邀请", "请于 2027-01-05 下午 2:00 参加技术面试")
        self.assertEqual(found[0]["kind"], "面试")
        self.assertIn("2027-01-05", found[0]["when_text"] or "")
        self.assertTrue(found[0]["quote"])
        self.assertTrue(all(0 < item["confidence"] <= 1 for item in found))
        self.assertIn("面试", [item["kind"] for item in mail_sync.classify("面试通知", "视频面")])
        self.assertIn("拒信", [item["kind"] for item in mail_sync.classify("申请结果", "很遗憾未通过")])
        self.assertEqual(mail_sync.classify("账单", "本月费用明细"), [])

    def test_link_job_priority(self):
        items = [dict(code=CODE, company="示例科技", receipt="<sent@example.org>"),
                 dict(code="CN-0000000000002B", company="其他公司", receipt="")]
        self.assertEqual(mail_sync.link_job({"references": "<sent@example.org>"}, "", "", items)[0], CODE)
        self.assertEqual(mail_sync.link_job({}, "关于 " + CODE, "", items)[1], "岗位编号")
        self.assertEqual(mail_sync.link_job({}, "示例科技面试", "", items)[0], CODE)
        self.assertEqual(mail_sync.link_job({}, "无关联邮件", "", items)[0], "")

    def test_sync_stores_unconfirmed_candidates_idempotently(self):
        db = memory_db()
        db.execute("INSERT INTO items(code,company,receipt) VALUES(?, '示例科技','<sent@example.org>')", (CODE,))
        connector = lambda: type("Fake", (), {
            "search": lambda self, *a: ("OK", [b"1 2"]),
            "fetch": lambda self, mid, _: ("OK", [(b"1", raw_mail(message_id="<a@example.org>" if mid == b"1" else "<b@example.org>"))]),
            "close": lambda self: None, "logout": lambda self: None})()
        result = mail_sync.sync(db, [dict(r) for r in db.execute("SELECT code,company,receipt FROM items")],
                                connector=connector)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["added"], 2)
        self.assertEqual(mail_sync.sync(db, [], connector=connector)["added"], 0)
        rows = calendar_sync.candidates(db)
        self.assertEqual(len(rows), 2)
        self.assertTrue(rows[0]["needs_review"])
        self.assertEqual(rows[0]["payload"]["code"], CODE)
        self.assertEqual(rows[0]["payload"]["link_basis"], "回执 Message-ID")
        self.assertEqual(db.execute("SELECT status FROM items").fetchone()[0], "已选")


class CalendarTests(unittest.TestCase):
    def test_time_parsing_keeps_original_wording_and_utc(self):
        start, precision, matched = calendar_sync.extract_datetime("2027-01-05 下午 2:00", "+08:00")
        self.assertEqual(start, "2027-01-05T06:00:00+00:00")
        self.assertEqual(precision, "minute")
        self.assertIn("下午", matched)
        self.assertEqual(calendar_sync.extract_datetime("2027-01-05", "-05:00")[0],
                         "2027-01-05T14:00:00+00:00")  # 09:00 at UTC-5
        self.assertEqual(calendar_sync.extract_datetime("近期另行通知", "+08:00")[0], None)

    def test_confirmation_generates_ics_without_touching_status(self):
        db = memory_db()
        db.execute("INSERT INTO items(code,company) VALUES(?, '示例科技')", (CODE,))
        payload = dict(kind="面试", subject="面试邀请", quote="原文片段", when_text="2027-01-05 下午 2:00",
                       sender="hr@example.org", message_id="<a@example.org>", references="<sent@example.org>")
        timeline.record_event(db, "mail", "面试 · 面试邀请", code=CODE, source="mail",
                              needs_review=True, dedupe_key="mail:demo", payload=payload)
        event_id = calendar_sync.candidates(db)[0]["id"]
        result = calendar_sync.confirm(db, event_id, CODE, "+08:00")
        self.assertEqual(result["start_at"], "2027-01-05T06:00:00+00:00")
        self.assertEqual(calendar_sync.candidates(db), [])
        confirmed = calendar_sync.confirmed(db)
        self.assertEqual(len(confirmed), 1)
        self.assertEqual(db.execute("SELECT status FROM items").fetchone()[0], "已选")
        text = calendar_sync.event_ics(confirmed[0])
        self.assertIn("BEGIN:VCALENDAR", text)
        self.assertIn("DTSTART:20270105T060000Z", text)
        self.assertIn("TRIGGER:-PT60M", text)
        self.assertIn("UID:mail:demo@job-workbench.local", text)
        self.assertIn("原文时间", text)
        self.assertEqual(len([e for e in timeline.query_events(db, kind="calendar")]), 1)
        with self.assertRaises(ValueError):
            calendar_sync.confirm(db, event_id)
        self.assertIn("BEGIN:VCALENDAR", calendar_sync.feed(db))

    def test_reject_keeps_event_out_of_calendar(self):
        db = memory_db()
        timeline.record_event(db, "mail", "进度变更 · 通知", source="mail", needs_review=True,
                              dedupe_key="mail:reject", payload=dict(kind="进度变更"))
        event_id = calendar_sync.candidates(db)[0]["id"]
        calendar_sync.reject(db, event_id)
        self.assertEqual(calendar_sync.candidates(db), [])
        self.assertEqual(calendar_sync.confirmed(db), [])
        self.assertNotIn("BEGIN:VEVENT", calendar_sync.feed(db))


class Requirement2ApiTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        settings = patch.multiple(web, DATA=self.root, STATE=self.root / "workbench.sqlite")
        settings.start()
        self.addCleanup(settings.stop)
        self.addCleanup(mail_sync.clear)
        web.init()
        self.client = web.app.test_client()
        self.headers = {"Origin": "http://localhost", "X-Workbench": web.TOKEN}
        with web.state() as db:
            db.execute("INSERT INTO items(code,receipt) VALUES(?, '<sent@example.org>')", (CODE,))

    def test_full_flow_config_sync_confirm_ics_and_guards(self):
        self.assertEqual(self.client.get("/api/mail/config").json["configured"], False)
        self.assertEqual(self.client.post("/api/mail/config", json={"host": "x"}).status_code, 403)
        self.client.post("/api/mail/config", json={"host": "imap.example.org", "port": 993,
                                                    "user": "me@example.org", "password": "secret"}, headers=self.headers)
        config = self.client.get("/api/mail/config").json
        self.assertTrue(config["configured"])
        self.assertNotIn("password", config)
        with patch.object(mail_sync, "fetch", return_value=[mail_sync.parse_message(raw_mail())]):
            result = self.client.post("/api/mail/sync", json={}, headers=self.headers).json
        self.assertEqual(result["added"], 1)
        candidates = self.client.get("/api/candidates").json["rows"]
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["payload"]["code"], CODE)
        event_id = candidates[0]["id"]
        self.assertEqual(self.client.post("/api/mail/confirm", json={"id": event_id}).status_code, 403)
        result = self.client.post("/api/mail/confirm", json={"id": event_id, "code": CODE,
                                                            "when_text": "2027-01-05 下午 2:00"},
                                  headers=self.headers).json
        self.assertEqual(result["start_at"], "2027-01-05T06:00:00+00:00")
        self.assertEqual(self.client.get("/api/candidates").json["rows"], [])
        self.assertEqual(len(self.client.get("/api/calendar").json["rows"]), 1)
        ics = self.client.get("/api/calendar/event/" + str(event_id) + "/ics")
        self.assertEqual(ics.status_code, 200)
        self.assertIn(b"DTSTART:20270105T060000Z", ics.data)
        self.assertEqual(self.client.get("/api/calendar/event/99999/ics").status_code, 404)
        feed = self.client.get("/api/calendar/feed.ics")
        self.assertEqual(feed.status_code, 200)
        self.assertIn(b"BEGIN:VCALENDAR", feed.data)
        with web.state() as db:
            self.assertEqual(db.execute("SELECT status FROM items").fetchone()[0], "已选")

    def test_not_configured_and_reject(self):
        self.assertEqual(self.client.post("/api/mail/sync", json={}, headers=self.headers).json["status"],
                         "not-configured")
        with web.state() as db:
            timeline.record_event(db, "mail", "笔试 · 通知", source="mail", needs_review=True,
                                  dedupe_key="mail:reject", payload=dict(kind="笔试"))
        event_id = self.client.get("/api/candidates").json["rows"][0]["id"]
        self.client.post("/api/mail/reject", json={"id": event_id}, headers=self.headers)
        self.assertEqual(self.client.get("/api/calendar").json["rows"], [])
        self.client.post("/api/mail/config", json={}, headers=self.headers)
        self.assertFalse(self.client.get("/api/mail/config").json["configured"])


if __name__ == "__main__":
    unittest.main()
