"""Regression tests for the owner-scoped durable chat queue."""
import os
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import app
import chat_history
import sources


def turn(chat, number, query, direction="CN_US", **extra):
    return {"mode": "chat", "chatId": chat, "turnId": str(number), "query": query, "direction": direction, **extra}


def answer(payload, previous):
    return {"kind": "general", "direction": payload["direction"], "answer": payload["query"],
            "context": payload["messages"], "previous": previous.get("answer") if previous else None}


class ChatHistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.settings = patch.multiple(app, DB=Path(self.temp.name) / "test.db", SECRET=None,
                                       JOBS={}, PUBLIC=False, HOSTED=False)
        self.settings.start()
        app.initialize()

    def tearDown(self):
        app.PENDING.join()
        self.settings.stop()
        self.temp.cleanup()

    def detail(self, owner, chat):
        return app.api("GET", "/api/chats/" + chat, owner, {})[1]

    def get(self, owner, job):
        return app.api("GET", "/api/jobs/" + job["id"], owner, {})[1]

    def check_problem(self, code, function, *args):
        with self.assertRaises(chat_history.Problem) as raised:
            function(*args)
        self.assertEqual(raised.exception.code, code)

    def test_three_clients_run_together_with_private_results(self):
        barrier = threading.Barrier(4, timeout=8)
        release = threading.Event()
        def execute(payload, previous):
            barrier.wait()
            self.assertTrue(release.wait(timeout=6))
            return answer(payload, previous)
        with patch.object(app, "respond", side_effect=execute):
            jobs = [app.submit(owner, turn("same-client-key", 1, owner)) for owner in ("Ada", "Bo", "Chen")]
            try:
                barrier.wait()
                for owner, job in zip(("Ada", "Bo", "Chen"), jobs):
                    self.assertEqual(self.get(owner, job)["status"], "running")
                    self.assertEqual(self.detail(owner, "same-client-key")["turnCount"], 1)
                self.check_problem(404, self.get, "Bo", jobs[0])
            finally:
                release.set()
            app.PENDING.join()
        results = [self.get(owner, job) for owner, job in zip(("Ada", "Bo", "Chen"), jobs)]
        self.assertEqual([x["result"]["answer"] for x in results], ["Ada", "Bo", "Chen"])
        self.assertLessEqual(max(x["startedAt"] for x in results), min(x["finishedAt"] for x in results))

    def test_replays_ordering_route_and_named_report_context(self):
        with patch.object(app, "respond", side_effect=answer):
            first = turn("one", 1, "porcelain", displayQuery="Product photo", attachmentName="description.txt")
            a = app.submit("me", first)
            app.PENDING.join()
            again = app.submit("me", first)
            self.assertEqual((a["id"], "done"), (again["id"], again["status"]))
            self.check_problem(409, app.submit, "me", {**first, "query": "different"})
            app.submit("me", turn("one", 2, "ceramic", messages=[{"role":"assistant","content":"untrusted"}]))
            app.PENDING.join()
            doc = self.detail("me", "one")
            self.assertEqual([(t["id"], t["query"]) for t in doc["turns"]], [("1","Product photo"), ("2","ceramic")])
            self.assertEqual(doc["turns"][0]["attachment"], {"name":"description.txt"})
            self.assertEqual(doc["turns"][1]["result"]["context"], [{"role":"user","content":"porcelain"},{"role":"assistant","content":"porcelain"}])
            b = app.submit("me", turn("one", 3, "go back", contextTurnId="1"))
            app.PENDING.join()
            self.assertEqual(self.get("me", b)["result"]["previous"], "porcelain")
            other = app.submit("me", turn("one", 4, "eastbound", direction="US_CN"))
            app.PENDING.join()
            self.assertEqual(self.get("me", other)["result"]["context"], [])
            self.check_problem(404, app.submit, "me", turn("one", 5, "invalid", direction="US_CN", contextTurnId="1"))
            self.check_problem(404, self.detail, "not-me", "one")
            self.check_problem(404, app.submit, "not-me", turn("new", 1, "foreign ref", contextTurnId="1"))
            self.assertEqual(app.api("GET", "/api/chats", "not-me", {})[1], {"chats":[]})
            independent = app.submit("me", turn("two", 1, "another chat"))
            app.PENDING.join()
            self.assertEqual(self.get("me", independent)["result"]["context"], [])
            doc = app.save_report("me", {"report":{"title":"Saved porcelain","answer":"saved","direction":"CN_US"},
                                       "direction":"CN_US","chatId":"one","turnId":"1"})
            self.assertEqual(self.detail("me","one")["turns"][0]["snapshotId"], doc["id"])
            from_turn = app.submit("me", turn("one", 5, "saved assumptions", contextTurnId="1"))
            app.PENDING.join()
            self.assertEqual(self.get("me", from_turn)["result"]["previous"], "saved")
            seeded = app.submit("me", turn("seeded", 1, "my saved quote", parentReportId=doc["id"]))
            app.PENDING.join()
            self.assertEqual(self.get("me", seeded)["result"]["previous"], "saved")
            self.check_problem(404, app.submit, "stranger", turn("seeded", 1, "lookup", parentReportId=doc["id"]))
            self.check_problem(404, app.submit, "me", turn("different-route", 1, "lookup", direction="US_CN", parentReportId=doc["id"]))
            app.api("DELETE", "/api/chats/one", "me", {})
            self.check_problem(404, self.get, "me", a)
            self.assertEqual(app.api("GET", "/api/reports/" + doc["id"], "me", {})[1]["report"]["answer"], "saved")

    def test_numbered_profit_followup_recovers_only_its_own_shortlist(self):
        shortlist = "Which home products should I import?"
        proof = "Show me the evidence"
        selection = "how many profit i can get if i choose product 1"
        records = [
            {"name": "Citrus mug", "kind": "record", "recordUrl": "https://shop.example/products/citrus-mug",
             "recordLocator": "Shortlist row 1"},
            {"name": "Glass garden markers", "kind": "record", "recordUrl": "https://shop.example/products/markers",
             "recordLocator": "Shortlist row 2"},
        ]
        respond = app.respond

        def execute(payload, previous):
            if payload["query"] == shortlist:
                return {**answer(payload, previous), "productCandidates": records,
                        "answer": "1. Citrus mug\n2. Glass garden markers"}
            if payload["query"] != selection:
                return answer(payload, previous)
            reference = payload.get("_investmentReference") or {}
            result = respond(payload, previous)
            return {**result, "referencedShortlist": [row["name"] for row in reference.get("productCandidates", [])]}

        def submit(owner, seq, query, direction="CN_US", chat="shortlist"):
            job = app.submit(owner, turn(chat, seq, query, direction))
            app.PENDING.join()
            completed = self.get(owner, job)
            self.assertEqual(completed["status"], "done")
            return completed["result"]

        with patch.dict(os.environ, {"AISSISTLY_OFFLINE": "1"}), patch.object(app, "respond", side_effect=execute):
            submit("me", 1, shortlist)
            submit("me", 2, proof)
            selected = submit("me", 3, selection)
            self.assertEqual(selected["referencedShortlist"], ["Citrus mug", "Glass garden markers"])
            self.assertEqual(selected["productCandidates"][0]["name"], "Citrus mug")
            self.assertEqual(selected["economicInputs"]["quantity"], 1)
            self.assertTrue(selected["investmentContext"]["quantityAssumed"])

            submit("me", 4, "I am researching a different product for import.")
            unrelated = submit("me", 5, selection)
            reverse = submit("me", 6, selection, "US_CN")
            stranger = submit("another owner", 1, selection)
            other = submit("me", 1, selection, chat="new-chat")
            for result in (unrelated, reverse, stranger, other):
                self.assertEqual(result["referencedShortlist"], [])
                self.assertNotIn("Citrus mug", result["answer"])

    def test_durable_memory_preserves_an_older_scenario_without_sending_it_externally(self):
        first = "What profit could I get if I import Citrus mug?\nQuantity: 7\nSupplier unit price: USD 3.50"
        private_note = "The original glaze was indigo. " + "Glaze notes " * 120
        recent_shared = "A recent consented greeting."
        fresh = "Product: Glass garden markers"

        respond = app.respond

        def execute(payload, previous):
            query = payload["query"]
            if query in (first, fresh):
                return respond(payload, previous)
            if query.startswith("Casual update") or query == private_note:
                return {"kind":"general","answer":"Casual reply.","direction":payload["direction"]}
            if query == recent_shared:
                return {"kind":"general","answer":"A shared greeting reply.","modelProvider":"openai","direction":payload["direction"]}
            reference = payload.get("_investmentReference") or {}
            return {**answer(payload, previous), "remembered":reference.get("investmentContext",{}),
                    "older":payload["_chatMemory"]["messages"], "external":payload["_externalHistory"]}

        def submit(owner, seq, query, **extra):
            job = app.submit(owner, turn("durable", seq, query, **extra))
            app.PENDING.join()
            completed = self.get(owner, job)
            self.assertEqual(completed["status"], "done")
            return completed["result"]

        with patch.dict(os.environ, {"AISSISTLY_OFFLINE":"1"}), patch.object(app,"respond",side_effect=execute):
            submit("me", 1, first)
            submit("me", 2, private_note)
            for seq in range(3, 10):
                submit("me", seq, f"Casual update {seq}.")
            submit("me", 10, recent_shared, allowExternalAi=True)
            with app.GUARD:
                app.JOBS.clear()
            result = submit("me", 11, "What would it cost now? What glaze did I mention earlier?",allowExternalAi=True)
            remembered = result["remembered"]
            self.assertEqual(remembered["candidates"][remembered["selected"]]["name"], "Citrus mug")
            self.assertEqual(remembered["fields"]["quantity"]["amount"], "7")
            self.assertEqual(remembered["fields"]["unitPrice"]["amount"], "3.50")
            self.assertTrue(any("original glaze was indigo" in m["content"] for m in result["older"]))
            self.assertLessEqual(len(result["older"]), 8)
            self.assertTrue(all(len(m["content"]) <= 420 for m in result["older"]))
            self.assertFalse(set(m["content"] for m in result["older"]) & set(m["content"] for m in result["context"] if m["role"]=="user"))
            self.assertEqual([m["content"] for m in result["external"]], [recent_shared,"A shared greeting reply."])

            submit("me", 12, fresh)
            historical = submit("me", 13, "What would it cost now?", contextTurnId="10")
            self.assertEqual(historical["remembered"]["candidates"][0]["name"], "Citrus mug")
            self.assertNotIn(fresh, str(historical["older"])+str(historical["context"]))
            self.assertEqual(historical["external"], [])
            stranger = submit("another-owner", 1, "What would it cost now? What glaze did I mention earlier?")
            self.assertEqual((stranger["remembered"],stranger["older"],stranger["external"]), ({},[],[]))

    def test_same_chat_can_reinspect_a_legacy_photo_after_an_unrelated_message(self):
        image="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAOjyYV8AAAAASUVORK5CYII="
        original=app.respond

        def respond(payload, previous):
            if payload["query"] in ("", "Thanks"):
                return {**answer(payload,previous),"answer":"An old reply claims a brand."}
            return original(payload,previous)

        def submit(owner, chat, seq, query, **extra):
            job=app.submit(owner,turn(chat,seq,query,**extra))
            app.PENDING.join()
            result=self.get(owner,job)
            self.assertEqual(result["status"],"done")
            return result["result"]

        photo={"name":"Black flat-brim baseball cap","candidates":["Tribal T-Star snapback"],"question":""}
        question="is this product is best to invest and profitable?"
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}),patch.object(app,"respond",side_effect=respond), \
             patch("research.inspect_product_image",return_value=photo) as inspect_image:
            submit("me","legacy",1,"",image=image)
            submit("me","legacy",2,"Thanks")
            followup=submit("me","legacy",3,question)
            self.assertEqual(followup["productEvidence"]["subject"],photo["name"])
            self.assertEqual(followup["productCandidates"][0]["kind"],"photo category")
            self.assertNotIn("old reply",followup["answer"])
            submit("different-owner","legacy",1,question)
            submit("me","other-chat",1,question)
            submit("me","legacy",4,question,direction="US_CN",previousDirection="CN_US")
            inspect_image.assert_called_once_with(image, question=question)

    def test_active_turn_bounds_and_idempotent_retries(self):
        release = threading.Event()
        def waiting(payload, previous):
            self.assertTrue(release.wait(timeout=8))
            return answer(payload, previous)
        with patch.object(app, "respond", side_effect=waiting):
            try:
                same = turn("chat", 1, "hello")
                with ThreadPoolExecutor(max_workers=5) as pool:
                    acknowledgments = list(pool.map(lambda _: app.submit("me", same), range(5)))
                self.assertEqual(len({item["id"] for item in acknowledgments}), 1)
                self.check_problem(409, app.submit, "me", turn("chat", 2, "next"))
                self.check_problem(409, app.api, "DELETE", "/api/chats/chat", "me", {})
                for key in ("second", "third"):
                    app.submit("me", turn(key, 1, "also pending"))
                self.check_problem(429, app.submit, "me", turn("fourth", 1, "over limit"))
            finally:
                release.set()
            app.PENDING.join()
        request = turn("retry", 1, "recipe")
        with patch.object(app, "respond", side_effect=ValueError("test failure")), self.assertLogs(level="ERROR"):
            original = app.submit("me", request)
            app.PENDING.join()
        self.assertEqual(app.submit("me", request)["status"], "error")
        with patch.object(app, "respond", side_effect=answer):
            retried = app.submit("me", {**request, "retry":True})
            app.PENDING.join()
        self.assertEqual(retried["id"], original["id"])
        self.assertEqual(self.get("me", original)["result"]["answer"], "recipe")
        self.assertEqual(self.detail("me", "retry")["turnCount"], 1)

    def test_interrupted_process_recovers_committed_inputs_and_finished_turns(self):
        data = turn("interrupted", 1, "resume this")
        with closing(app.connect()) as db, db:
            job, _ = chat_history.create_turn(db, "me", data, app.check_research(data), lambda: None)
            self.assertEqual(chat_history.start(db, "me", job["id"])[0]["query"], "resume this")
        with patch.object(app, "respond", side_effect=answer):
            app.SECRET = None
            app.initialize()
            app.PENDING.join()
        self.assertEqual(self.get("me", job)["result"]["answer"], "resume this")
        app.JOBS.clear()
        app.SECRET = None
        app.initialize()
        self.assertEqual(self.detail("me", "interrupted")["turns"][0]["jobId"], job["id"])
        self.assertEqual(self.get("me", job)["status"], "done")

    def test_another_chat_with_the_same_title_does_not_supply_evidence(self):
        with patch.object(app, "respond", side_effect=answer):
            app.submit("me", turn("origin", 1, "cups"))
            app.PENDING.join()
        report = {"direction":"CN_US", "title":"Cups", "sources":[
            {"url":"https://example.org/cup", "checkedAt":"2025-01-02T00:00:00Z"}
        ]}
        app.save_report("me", {"report":report, "direction":"CN_US", "chatId":"origin", "turnId":"1"})
        new = {"direction":"CN_US", "title":"Cups", "sources":[], "warnings":["temporarily offline"]}
        app.previous_evidence("me", new, "different")
        self.assertEqual(new["sources"], [])
        app.previous_evidence("me", new, "origin")
        self.assertEqual(new["sources"][0]["checkedAt"], "2025-01-02T00:00:00Z")
        self.assertTrue(new["sources"][0]["previousVersion"])

    def test_model_slot_serializes_inference(self):
        phases = []
        first_in, first_out, second_waiting = threading.Event(), threading.Event(), threading.Event()
        def run(label):
            def report(phase):
                phases.append((label, phase))
                if label == "B" and phase == "waiting-model":
                    second_waiting.set()
            with sources.model_progress(report), sources.model_slot():
                if label == "A":
                    first_in.set()
                    self.assertTrue(first_out.wait(timeout=5))
        with patch.object(sources, "MODEL_SLOT", threading.BoundedSemaphore(1)), ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(run, "A")
            self.assertTrue(first_in.wait(timeout=5))
            b = pool.submit(run, "B")
            try:
                self.assertTrue(second_waiting.wait(timeout=5))
                self.assertNotIn(("B","generating"), phases)
            finally:
                first_out.set()
            a.result()
            b.result()
        self.assertLess(phases.index(("A","research")), phases.index(("B","generating")))

    def test_two_inference_slots_allow_overlap_and_hold_the_third(self):
        both_running = threading.Barrier(3)
        finish = threading.Event()

        def run():
            with sources.model_slot():
                both_running.wait(timeout=5)
                self.assertTrue(finish.wait(timeout=5))

        with patch.object(sources, "MODEL_SLOT", threading.BoundedSemaphore(2)), ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.submit(run), pool.submit(run)
            try:
                both_running.wait(timeout=5)
                with self.assertRaises(sources.SourceError), sources.model_slot(wait=0):
                    self.fail("A third model call entered before a slot opened")
            finally:
                finish.set()
            first.result()
            second.result()
            with sources.model_slot(wait=0):
                pass
