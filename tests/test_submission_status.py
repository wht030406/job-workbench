"""Offline checks for submission boundaries and manual reconciliation."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import workbench as web


class SubmissionTests(unittest.TestCase):
    code = "CN-1234567890ABCD"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        for p in (patch.multiple(web, DATA=root, STATE=root/"test.sqlite"),
                  patch.object(web.tasks,"OUTPUT",root),
                  patch.object(web.pool,"submit")):
            p.start()
            self.addCleanup(p.stop)
        web.init()
        self.client=web.app.test_client()
        self.headers={"Origin":"http://localhost","X-Workbench":web.TOKEN}
        (root/"resume.pdf").write_bytes(b"mock")
        (root/"payload.json").write_text('{"profile":{}}', encoding="utf8")
        self.version=web.tasks.digest(root/"resume.pdf")
        self.job=dict(code=self.code,active=True,deadline="",url="https://example.org",
                      channel="北森网申",recipient="",title="Test",company="Test")
        with web.state() as db:
            db.execute("""INSERT INTO items(code,folder,status,version,resume_engine,channel,target_url)
                          VALUES(?,?,'可预览',?,'Resume Matcher','北森网申',?)""",
                       (self.code,str(root),self.version,self.job["url"]))

    def read(self):
        with web.state() as db:
            return db.execute("SELECT * FROM items").fetchone()

    def enqueue(self):
        return self.client.post("/api/batch/submit",json={"items":{self.code:self.version}},
                                headers=self.headers).json["queued"]

    def resolve(self,attempt,result):
        return self.client.post("/api/queue/resolve",headers=self.headers,
                                json=dict(code=self.code,attempt=attempt,result=result))

    def run_fake(self, callback):
        self.assertEqual(self.enqueue(),1)
        with patch.object(web,"get_job",return_value=self.job), patch.object(web.tasks,"apply_site",callback):
            web.execute_one(self.code,"submit")

    def test_closed_before_submit(self):
        def close(*args,**kwargs):
            raise RuntimeError("Browser closed")
        self.run_fake(close)
        self.assertEqual(self.read()["status"],"需处理")
        self.assertEqual(self.resolve(self.read()["attempt"],"sent").status_code,409)
        web.init()
        with web.state() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0], 0)

    def test_closed_after_click(self):
        def close(*args,before_submit):
            before_submit()
            raise RuntimeError("Browser closed")
        self.run_fake(close)
        row=self.read()
        self.assertEqual(row["status"],"待核实")
        self.assertEqual(self.enqueue(),0)
        self.assertEqual(self.resolve(row["attempt"],"not_sent").json["status"],"可预览")
        self.assertEqual(web.pool.submit.call_count,1)
        self.run_fake(close)
        self.assertEqual(self.resolve(row["attempt"],"sent").status_code,409)
        self.assertEqual(self.resolve(self.read()["attempt"],"sent").json["status"],"已提交")
        self.assertEqual(self.enqueue(),0)
        with web.state() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM submission_checks").fetchone()[0],2)

    def test_recovery_and_legacy(self):
        self.enqueue()
        web.init()
        self.assertEqual(self.read()["status"],"需处理")
        self.enqueue()
        web.update(self.code,submit_phase="sending")
        web.init()
        self.assertEqual(self.read()["status"],"待核实")
        web.update(self.code,attempt="",submit_phase="",channel="招聘邮箱",selected=0)
        web.init()
        row=self.read()
        self.assertTrue(row["attempt"])
        self.assertEqual(self.resolve(row["attempt"],"sent").json["status"],"邮件已发送")
        self.assertEqual(self.resolve(row["attempt"],"not_sent").status_code,409)
        self.assertEqual(self.client.post("/api/queue/resolve",json={}).status_code,403)
        self.assertEqual(self.resolve("", "sent").status_code,400)

    def test_success(self):
        def submitted(*args,before_submit):
            before_submit()
            return "已提交","fixture receipt"
        self.run_fake(submitted)
        self.assertEqual(self.read()["receipt"],"fixture receipt")
        self.assertEqual(self.enqueue(),0)
        web.init()
        with web.state() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0], 1)

    def test_tracking_error_preserves_receipt(self):
        def submitted(*args,before_submit):
            before_submit()
            return "已提交", "fixture receipt"
        with patch.object(web.progress, "plan", side_effect=RuntimeError("tracking failure")), \
                self.assertLogs("src.api.worker", level="ERROR"):
            self.run_fake(submitted)
        self.assertEqual(self.read()["status"], "已提交")
        self.assertEqual(self.read()["receipt"], "fixture receipt")
        self.assertEqual(self.enqueue(), 0)
