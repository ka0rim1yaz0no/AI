import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import app
import tradelane_index
from test_chat_capacity import request, session


class LaneApiTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = patch.multiple(app, DB=Path(tmp.name)/"lane.sqlite3", SECRET=None, JOBS={})
        settings.start()
        self.addCleanup(settings.stop)
        self.addCleanup(app.PENDING.join)
        self.owner = session()
        self.other = session()
        self.input = {"query": "Demo display", "direction": "CN_US"}

    def post(self, cookie, **changes):
        return request(cookie, "POST", "/api/tradelane/research", {**self.input, **changes})

    def test_rollover_limit_and_private_followups(self):
        def research(payload, previous, **kwargs):
            return {"kind":"tradelane", "direction":payload["direction"], "repeated":previous is not None}
        with patch("tradelane_research.analyze", side_effect=research):
            job = self.post(self.owner)[2]["id"]
            app.PENDING.join()
            self.assertEqual(self.post(self.other, previousJobId=job)[0], 404)
            follow = self.post(self.owner, previousJobId=job)[2]["id"]
            app.PENDING.join()
            self.assertTrue(request(self.owner, "GET", "/api/jobs/"+follow)[2]["result"]["repeated"])
            for _ in range(18):
                self.assertEqual(self.post(self.owner)[0], 202)
                app.PENDING.join()
            code, headers, _ = self.post(self.owner)
            self.assertEqual(code, 429)
            self.assertGreater(int(headers["Retry-After"]), 0)
            self.assertEqual(self.post(self.other)[0], 202)
            app.PENDING.join()
            with closing(app.connect()) as db, db:
                db.execute("UPDATE tradelane_questions SET asked=0")
            self.assertEqual(self.post(self.owner)[0], 202)
            app.PENDING.join()

    def test_stop_and_private_ownership(self):
        started, release = threading.Event(), threading.Event()
        def slow(payload, prior, **kwargs):
            started.set()
            release.wait(4)
            return {"direction":"CN_US"}
        with patch("tradelane_research.analyze", side_effect=slow):
            key = self.post(self.owner)[2]["id"]
            try:
                self.assertTrue(started.wait(2))
                self.assertEqual(request(self.other, "DELETE", "/api/tradelane/jobs/"+key)[0], 404)
                self.assertEqual(request(self.owner, "DELETE", "/api/tradelane/jobs/"+key)[2]["status"], "stopped")
            finally:
                release.set()
                app.PENDING.join()
            state = request(self.owner, "GET", "/api/jobs/"+key)[2]
            self.assertEqual(state["status"], "stopped")
            self.assertNotIn("result", state)

    def test_index_and_access(self):
        counts = tradelane_index.source_counts()
        self.assertEqual(len(counts),5)
        self.assertEqual(counts["categories"],14606)
        rows = tradelane_index.select_sources("tariff duty on imports", "US_CN", 900)
        self.assertLessEqual(len(rows), 15)
        self.assertIn("cn_schedule",[r["id"] for r in rows[:5]])
        self.assertTrue(all(r["policy"] and r["url"] for r in rows))
        self.assertTrue(any(r["role"] == "Product category" for r in tradelane_index.select_sources("Pet Supplies")))
        config = request(self.owner, "GET", "/api/tradelane/config")[2]
        self.assertIsInstance(config["openaiAvailable"], bool)
        self.assertTrue(config["sourceAudit"]["checkedAt"])
        self.assertNotIn("OPENAI_API_KEY", str(config))
        self.assertEqual(self.post(self.owner, budget=-3)[0], 400)
        self.assertEqual(self.post(self.owner, allowExternalAi="yes")[0], 400)
