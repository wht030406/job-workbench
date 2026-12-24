import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import workbench as web


class ClearQueueTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        settings = patch.multiple(web, DATA=root, STATE=root/"queue.sqlite")
        settings.start()
        self.addCleanup(settings.stop)
        web.init()
        self.client = web.app.test_client()
        self.headers = {"Origin":"http://localhost", "X-Workbench":web.TOKEN}

    def test_fresh_checkout(self):
        with patch.object(web, "FACETS", (None, None)):
            self.assertEqual(self.client.get("/api/meta").json["groups"], {})
            self.assertEqual(self.client.get("/api/jobs").json["total"], 0)
            self.assertEqual(self.client.get("/api/queue").json["rows"], [])

    def test_snapshot_and_protected_statuses(self):
        statuses = ["已选","可预览","需处理","旧稿待重做","待生成",*web.BUSY,"已选"]
        codes = [f"CN-{n:014X}" for n in range(len(statuses))]
        with web.state() as db:
            db.executemany("INSERT INTO items(code,status,version,receipt) VALUES(?,?,'v1','saved')",
                           zip(codes,statuses))
        body = {"codes":codes[:-1]}
        for expected in (5,0):
            response = self.client.post("/api/queue/clear", json=body, headers=self.headers)
            self.assertEqual(response.json, {"removed":expected})
        with web.state() as db:
            rows = db.execute("SELECT * FROM items ORDER BY code").fetchall()
        self.assertEqual([r["selected"] for r in rows], [0]*5+[1]*(len(web.BUSY)+1))
        self.assertEqual([r["status"] for r in rows], statuses)
        self.assertTrue(all(r["version"]=="v1" and r["receipt"]=="saved" for r in rows))

    def test_bad_requests(self):
        url = "/api/queue/clear"
        self.assertEqual(self.client.post(url,json={"codes":[]}).status_code,403)
        for bad in ({}, {"codes":"all"}, {"codes":[None]}, {"codes":["*"]}):
            self.assertEqual(self.client.post(url,json=bad,headers=self.headers).status_code,400)
