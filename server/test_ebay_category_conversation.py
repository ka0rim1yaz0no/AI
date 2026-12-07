import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import app
import conversation
import ebay_bestsellers as charts
import evidence
import marketplace


SCREENSHOT="check ebay the top 1 best seller when it comes to machine"
WHEN="2026-12-08T00:15:00Z"


def opened(query,url=None,offline=False):
    scope=charts.category_scope(query,url)
    place=scope.get("requestedRank",1)
    records=[]
    for i,category in enumerate(scope["categories"]):
        if i==3:continue
        path=charts.BY_CATEGORY[category][0]
        chart=charts.ORIGIN+"/t/"+path
        records.append({"category":category,"product":f"{category} model {place}A","productUrl":charts.ORIGIN+"/p/"+str(100001+i),
                        "chartUrl":chart,"recordLocator":f"Product grid > printed rank {place}" if i<2 else "Best selling module > first product",
                        "rankType":"publisher-rank" if i<2 else "module-order","rank":place if i<2 else None,"position":place,"checkedAt":WHEN,"period":None})
    return {**scope,"records":records,"attempts":[{"url":r["chartUrl"],"checkedAt":WHEN,"status":"confirmed","reason":"Opened native category."} for r in records]}


def ask(q,prev=None):
    return evidence.annotate_report(conversation.respond({"direction":"CN_US","query":q},prev))


class CategoryConversation(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}))
        self.lookup=self.enterContext(patch.object(charts,"category_rank",side_effect=opened))
        self.enterContext(patch.object(marketplace,"editorial_report",side_effect=AssertionError("Fashion and collectibles cannot support a machinery ranking")))

    def test_original_scope_and_report_record_roles(self):
        r=ask(SCREENSHOT)
        state=r["marketplace"]
        scan=state["categoryRanking"]
        self.assertEqual(state["modes"],["category-bestsellers"])
        self.assertEqual(state["entity"],"product")
        self.assertEqual(scan["scopeKind"],"broad-machinery")
        self.assertIn("no single verified",scan["scopeNote"])
        self.assertNotIn("Choose a category",scan["scopeNote"])
        self.assertIn("module position 1, unranked",r["answer"])
        for row,candidate in zip(state["highlights"],r["productCandidates"]):
            self.assertEqual(row["evidence"]["kind"],"record")
            self.assertEqual(candidate["name"],row["value"])
            self.assertEqual(candidate["recordUrl"],row["chartUrl"])
            self.assertIn("/p/",candidate["productUrl"])
        self.assertNotIn("measurement today",r["answer"])
        self.assertEqual(r["economicInputs"],{})

    def test_rank_number_category_option_recheck_and_other_types(self):
        broad=ask(SCREENSHOT)
        second=ask("#2",broad)
        state=second["marketplace"]["categoryRanking"]
        self.assertEqual(state["scope"],"Espresso & Cappuccino Machines")
        self.assertEqual(state["requestedRank"],1)
        rank_two=ask("#2",second)
        self.assertEqual(rank_two["marketplace"]["highlights"][0]["rank"],2)
        self.assertEqual(ask("check it",rank_two)["marketplace"]["highlights"][0]["rank"],2)
        self.assertEqual(ask("other types",rank_two)["marketplace"]["categoryRanking"]["scopeKind"],"broad-machinery")
        industrial=ask("what about industrial machinery on ebay, which sells best?")
        names=industrial["marketplace"]["categoryRanking"]["categories"]
        self.assertNotIn("Washing Machines",names)
        self.assertIn("Industrial Sewing Machines",names)

    def test_measure_date_and_market_restrictions(self):
        r=ask("Which sewing machine sells best on eBay by revenue today?")
        self.assertEqual(r["marketplace"]["status"],"pending")
        self.assertIn("for today is unverified",r["answer"])
        self.assertIn("revenue",r["marketplace"]["categoryRanking"]["requestedMeasure"])
        hist=ask("What about last month?",r)
        self.assertEqual(hist["marketplace"]["categoryRanking"]["requestedPeriod"],"last month")
        self.assertEqual(ask("sewing",hist)["marketplace"]["categoryRanking"]["requestedPeriod"],"last month")
        self.lookup.reset_mock()
        uk=ask("What about the UK?",r)
        self.assertFalse(uk["marketplace"]["highlights"])
        self.lookup.assert_not_called()
        self.assertIn("UK",uk["answer"])

    def test_wide_claim_does_not_repeat_category_rank_as_sitewide_or_drop_the_product(self):
        selected=ask("What about espresso machines specifically?",ask(SCREENSHOT))
        title=selected["productCandidates"][0]["name"]
        wide=ask("Is that the number one selling machine across all of eBay today?",selected)
        self.assertIn(title,wide["answer"])
        self.assertTrue(wide["marketplace"]["categoryRanking"]["wideConfirmation"])
        self.assertEqual(wide["marketplace"]["status"],"pending")
        self.assertNotIn("that machine",wide["title"])
        with patch.object(charts,"category_rank",return_value={"scopeKind":"category","categories":["Espresso & Cappuccino Machines"],"records":[],"attempts":[]}):
            rechecked=ask("check it",wide)
            self.assertIn(title,rechecked["answer"])
            self.assertEqual(rechecked["productCandidates"][0]["name"],title)
            self.assertFalse(rechecked["marketplace"]["highlights"])

    def test_seller_identity_and_blocked_sources_keep_appropriate_scope(self):
        r=ask("Which seller sells the most sewing machines on eBay?")
        self.assertEqual(r["marketplace"]["entity"],"seller")
        self.assertEqual(r["marketplace"]["category"],"Sewing Machines & Sergers")
        self.lookup.assert_not_called()
        cat="Sewing Machines & Sergers"
        with patch.object(charts,"category_rank",return_value={"scopeKind":"category","categories":[cat],"records":[],
                       "attempts":[{"url":"https://www.ebay.com/t/sewing","reason":"HTTP 403","status":"unavailable"}]}):
            r=ask("Top selling sewing machines on eBay")
        self.assertIn("403",r["answer"])
        self.assertFalse(r["productCandidates"])
        self.assertFalse(r["sources"])
        self.assertNotIn("seller period",r["answer"])

    def test_owner_scoped_queue_reload_and_legacy_recheck(self):
        with TemporaryDirectory() as d,patch.multiple(app,DB=Path(d)/"state.db",SECRET=None,JOBS={},PUBLIC=False,HOSTED=False):
            app.initialize()
            def turn(chat,i,q):
                data=json.dumps({"mode":"chat","direction":"CN_US","query":q,"chatId":chat,"turnId":str(i)}).encode()
                code,ack=app.api("POST","/api/research","test-owner",{"CONTENT_LENGTH":str(len(data)),"CONTENT_TYPE":"application/json","wsgi.input":io.BytesIO(data)})
                self.assertEqual(code,202)
                app.PENDING.join()
                result=app.api("GET","/api/jobs/"+ack["id"],"test-owner",{})[1]
                self.assertEqual(result["status"],"done")
                return result["result"]
            current=turn("category-live",1,SCREENSHOT)
            self.assertTrue(current["marketplace"]["highlights"])
            selected=turn("category-live",2,"sewing")
            self.assertEqual(selected["marketplace"]["categoryRanking"]["scope"],"Sewing Machines & Sergers")
            history=app.api("GET","/api/chats/category-live","test-owner",{})[1]
            self.assertEqual(history["turns"][-1]["result"]["marketplace"],selected["marketplace"])
            legacy={"kind":"trade","direction":"CN_US","query":SCREENSHOT,"title":"Old result","marketplace":{"platform":"eBay","modes":["sold"]},
                    "answer":"The published seller period was January–September.","sources":[],"warnings":[]}
            with patch.object(app,"respond",return_value=legacy):turn("category-old",1,SCREENSHOT)
            restored=turn("category-old",2,"check it")
            self.assertTrue(restored["marketplace"]["categoryRanking"]["records"])
            self.assertNotIn("January",restored["answer"])
