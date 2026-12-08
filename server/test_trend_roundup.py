"""Offline orchestration checks. Publisher names and URLs identify fixture scopes, not live claims."""
import concurrent.futures
import os
import threading
import tempfile
import unittest
from collections import Counter
from copy import deepcopy
from datetime import date, datetime
from unittest.mock import patch

import trend_roundup as trends
from sources import SourceError


CHECK="2026-05-09T16:02:00Z"  # May 10 in Shanghai
DAY="2026-05-10"
EXACT="give me the number 1 trending product in china"
OLD_PHONE="邦华N91（移动/联通版）"


def chart(key,platform,category,kind,url):
    return {"id":key,"platform":platform,"category":category,"metricType":kind,"url":url}


BOOKS=chart("fixture-books","Taobao","books","sales","https://fixture.example/taobao-books")
HOME=chart("fixture-house","JD","homeware","popularity","https://www.jd.com/rank/home")
CARE=chart("fixture-skin","JD","skincare","sales","https://www.jd.com/rank/beauty")
PHONE=chart("fixture-phone","ZOL","smartphones","attention","https://top.zol.com.cn/compositor/57/cell_phone.html")


def record(spec,name,**dates):
    return {"product":name,"chartTitle":"Fixture chart · "+spec["category"],"chartUrl":spec["url"],
            "productUrl":spec["url"]+"?product=fixture","recordLocator":"Fixture table "+spec["id"]+", printed position 1",
            "metric":spec["metricType"]+" rank","rank":1,"country":"China","checkedAt":CHECK,"period":None,"dateLocator":"Fixture publication's observation date",
            "detail":"Scope is limited to this publisher's selected category.",**dates}


class RoundupTests(unittest.TestCase):
    def test_china_calendar_evidence_after_midnight_before_utc_midnight(self):
        from datetime import datetime,timezone
        from source_quality import assess
        row={"chartTiming":"today","observationDate":"2026-12-08","period":"2026-12-08","status":"sourced"}
        ev={**row,"kind":"record","recordUrl":"https://publisher.example/chart","checkedAt":"2026-12-07T16:10:00Z"}
        as_of=datetime(2026,12,7,16,11,tzinfo=timezone.utc)
        self.assertEqual(assess(row,ev,{}, {},as_of=as_of)["status"],"dated")
        self.assertEqual(assess({**row,"observationDate":"2026-12-09"},ev,{}, {},as_of=as_of)["status"],"future")

    def setUp(self):
        self.keyword_boards=self.enterContext(patch("cn_retail_charts.catalog_for_terms",return_value=[],create=True))
        for name in ("OBSERVATIONS","IN_FLIGHT","FAILURES"):
            self.enterContext(patch.object(trends,name,{}))
        self.enterContext(patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}))
        self.enterContext(patch.object(trends,"now",return_value=CHECK))
        self.specs=[BOOKS,HOME,CARE]
        self.data={BOOKS["id"]:record(BOOKS,"Fictional river atlas",period="last 24 hours",rollingHours=24,observationDate=DAY),
                   HOME["id"]:record(HOME,"Fictional woven mat",periodEnd="2026-05-10",periodStart="2026-05-10"),
                   CARE["id"]:record(CARE,"Fictional balm",observationDate=DAY)}
        self.calls=Counter()
        self.guard=threading.Lock()
        self.enterContext(patch.object(trends,"catalog",side_effect=lambda:[(s,self.fetch) for s in self.specs]))

    def fetch(self,spec):
        with self.guard:
            self.calls[spec["id"]]+=1
        row=self.data[spec["id"]]
        if isinstance(row,Exception):raise row
        return deepcopy(row)

    def ask(self,query=EXACT,previous=None,**kwargs):
        return trends.analyze({"query":query,"direction":"CN_US",**kwargs},previous)

    def test_explicit_past_day_and_requested_week_do_not_turn_into_todays_skincare_rank(self):
        prior = self.ask("What is trending in skincare on JD?")
        for query in ("What was trending in skincare on JD on May 8, 2026?",
                      "What was trending in skincare on JD on 2026-05-08?",
                      "What about last week?", "What about yesterday?"):
            with self.subTest(query=query):
                with patch.object(trends, "check_charts", side_effect=AssertionError("must not substitute a current chart")):
                    report = self.ask(query, prior)
                scan = report["trendRoundup"]
                self.assertEqual(scan["scope"]["categories"], ["skincare"])
                self.assertEqual(scan["scope"]["platforms"], ["jd"])
                self.assertTrue(scan["requestedWindow"]["label"])
                self.assertEqual(scan["records"], [])
                self.assertNotIn("qualifying publisher record dated today", report["answer"])
                self.assertNotIn("Fictional balm", report["answer"])

    def test_explicit_china_today_is_eligible_and_recheck_after_midnight_keeps_original_date(self):
        q = "What's trending in skincare on JD on May 10, 2026?"
        old = self.ask(q)
        self.assertEqual([r["product"] for r in old["trendRoundup"]["records"]], ["Fictional balm"])
        self.assertEqual(old["trendRoundup"]["scope"]["requestedWindow"]["day"], DAY)
        with patch.object(trends, "now", return_value="2026-05-10T16:00:01Z"):
            newer = trends.analyze({"query": q, "direction": "CN_US"}, saved_scope=old["trendRoundup"]["scope"])
        self.assertEqual(newer["trendRoundup"]["records"], [])
        self.assertIn("may 10", newer["answer"].lower())

    def test_stale_observation_or_an_undated_record_locator_does_not_support_a_current_measurement(self):
        self.data[HOME["id"]]["observationDate"] = "2026-05-09T15:59:59Z"
        self.data[CARE["id"]].pop("dateLocator")
        self.data[CARE["id"]].update(periodStart=DAY, periodEnd=DAY)
        scan = self.ask()["trendRoundup"]
        self.assertEqual([r["product"] for r in scan["records"]], ["Fictional river atlas"])
        self.assertEqual(scan["excludedRecords"], 2)

    def test_excluded_books_are_not_a_positive_category_and_numbered_positions_are_preserved(self):
        scan = self.ask("What is trending in China, but not books?")["trendRoundup"]
        self.assertEqual(scan["scope"]["excludedCategories"], ["books"])
        self.assertTrue(scan["records"])
        self.assertFalse(any(r["category"] == "books" for r in scan["records"]))
        for key in ("OBSERVATIONS", "FAILURES"):
            getattr(trends, key).clear()
        spec = {**CARE, "usesSourceRank": True}
        self.specs = [spec]
        base = {**self.data[spec["id"]], "sourcePosition": 1}
        others = [{**base, "rank": n, "sourcePosition": n, "product": f"Balm {n}", "recordLocator": f"Row {n}"}
                  for n in (2, 3, 4)]
        self.data[spec["id"]] = {**base, "additionalRows": others}
        scan = self.ask("Show #1 and #2 trending in skincare on JD")["trendRoundup"]
        self.assertEqual([r["rank"] for r in scan["records"]], [1, 2])
        scan = self.ask("Top 3 skincare products on JD")["trendRoundup"]
        self.assertEqual([r["rank"] for r in scan["records"]], [1, 2, 3])

    def test_two_publishers_three_categories_scope_and_evidence_preserved(self):
        report=self.ask()
        r=report["trendRoundup"]
        self.assertEqual(r["date"],DAY)
        self.assertEqual({(row["id"],row["timing"]) for row in r["records"]},{(c["id"],"today") for c in self.specs})
        self.assertEqual({row["platform"] for row in r["records"]},{"Taobao","JD"})
        self.assertIn("unverified",r["summary"].lower())
        self.assertFalse(report.get("economicInputs"))
        for chart,section in zip(r["records"],report["sections"]):
            row,=section["items"]
            self.assertEqual((row["value"],row["recordUrl"],row["source"],row["recordLocator"],row["checkedAt"]),
                             (chart["product"],chart["chartUrl"],chart["chartUrl"],chart["recordLocator"],CHECK))
            self.assertEqual((row["unit"],row["country"],row["channel"]),("chart rank","China",chart["platform"]))
            self.assertIn(chart["metric"],row["conditions"])
            links={s["url"]:s["evidenceRole"] for s in report["sources"]}
            self.assertEqual(links[row["recordUrl"]],"record")
            self.assertNotEqual(links[chart["productUrl"]],"record")

    def test_publishers_rolling_window_has_no_invented_calendar_cutoff(self):
        self.specs=[BOOKS]
        self.data[BOOKS["id"]].pop("observationDate")
        report=self.ask()
        self.assertEqual(report["sections"],[])
        self.assertEqual(report["trendRoundup"]["excludedRecords"],1)
        self.assertNotIn("Fictional river atlas",report["answer"])
        self.assertIn("pending",report["trendRoundup"]["coverageNote"].lower())

    def test_date_classes_around_shanghai_midnight_and_scope_of_publication(self):
        today=date.fromisoformat(DAY)
        cases=[
            ({"observationDate":"2026-05-09T16:00:01Z"},"today"),
            ({"observationDate":"2026-05-09T15:59:59Z"},"recent"),
            ({"observationDate":"2026-05-03"},"recent"),
            ({"observationDate":"2026-05-02"},"historical"),
            ({"periodStart":"2026-05-10","periodEnd":"2026-05-09"},"conflicting"),
            ({"periodEnd":"2026-05-11"},"future"),
            ({"checkedAt":CHECK,"publicationDate":DAY},"undated"),
            ({"checkedAt":CHECK,"periodEnd":"2026-05-09T07:45:00"},"undated"),
            ({"rollingHours":12,"period":"last 12 hours"},"rolling"),
            ({"liveUnavailable":True,"observationDate":DAY},"previous"),
        ]
        for evidence,expected in cases:
            with self.subTest(evidence=evidence):self.assertEqual(trends.date_status(evidence,today),expected)

    def test_old_screenshot_candidate_never_promoted_by_an_undated_chart(self):
        self.specs.append(PHONE); self.data[PHONE["id"]]=record(PHONE,OLD_PHONE)
        report=self.ask(OLD_PHONE+" is the top 1 trending product in china today?")
        r=report["trendRoundup"]
        self.assertTrue(r["scope"]["candidate"])
        self.assertFalse(any(c["timing"] in ("today","recent","rolling") for c in r["records"]))
        self.assertNotIn("**"+OLD_PHONE+"**",report["answer"])
        self.assertRegex(r["summary"],r"unverified|no dated|待核实|无法核实|不能核实")

    def test_named_product_does_not_match_longer_model_with_similar_prefix(self):
        self.specs=[HOME]
        self.data[HOME["id"]]=record(HOME,"Cedar 20 Pro",observationDate=DAY)
        result=self.ask("Is Cedar 2 the number one product in China today?")
        if result is not None:
            self.assertFalse(any(r["product"]=="Cedar 20 Pro" for r in result["trendRoundup"]["records"]))

    def test_platform_category_and_sales_targeting_keep_popularity_separate(self):
        report=self.ask("Which skincare products are best-selling on JD in China?")
        self.assertEqual([c["id"] for c in report["trendRoundup"]["records"]],[CARE["id"]])
        self.assertEqual(dict(self.calls),{CARE["id"]:1})
        absent=self.ask("Which homeware items sold the most on JD in China? Which are the top sellers by sales?")
        self.assertFalse(absent["trendRoundup"]["records"])
        self.assertFalse(self.ask("What products are trending on Tmall in China today?")["trendRoundup"]["records"])
        self.assertEqual(dict(self.calls),{CARE["id"]:1})

    def test_top_reviewed_does_not_silently_return_a_bestseller(self):
        result=self.ask("What are the top reviewed books in China today?")
        if result is not None:
            self.assertFalse(any(c["metricType"]=="sales" for c in result["trendRoundup"]["records"]))

    def test_followup_keeps_source_filter_and_rising_requires_a_growth_chart(self):
        original=self.ask("What products are trending on JD in China?")
        self.assertEqual({r["platform"] for r in original["trendRoundup"]["records"]},{"JD"})
        follow=self.ask("What about skincare?",previous=original)
        self.assertEqual([r["id"] for r in follow["trendRoundup"]["records"]],[CARE["id"]])
        fast=self.ask("Which is the fastest rising product in China?")
        self.assertFalse(fast["trendRoundup"]["records"])
        self.assertEqual(self.calls[BOOKS["id"]],0)

    def test_multiple_historical_or_undated_signals_do_not_create_current_leader(self):
        self.data[BOOKS["id"]]=record(BOOKS,"Edition 2018",periodEnd="2025-08-21")
        self.data[HOME["id"]]=record(HOME,"Edition 2018",publicationDate=DAY)
        self.data[CARE["id"]]=record(CARE,"Unreleased soap",periodEnd="2026-05-11")
        result=self.ask()
        self.assertEqual(result["trendRoundup"]["records"],[])
        self.assertEqual(result["trendRoundup"]["excludedRecords"],3)
        self.assertIn("pending",result["trendRoundup"]["summary"].lower())
        self.assertNotIn("**Edition 2018**",result["answer"])
        self.assertNotIn("**Unreleased soap**",result["answer"])

    def test_partial_chunk_from_one_publisher_preserves_other_charts(self):
        import http.client
        def interrupted(spec):
            if spec["id"]==HOME["id"]:
                raise http.client.IncompleteRead(b"unfinished first row",25)
            return self.data[spec["id"]]
        with patch.object(trends,"catalog",return_value=[(s,interrupted) for s in self.specs]):
            scan=self.ask()["trendRoundup"]
        self.assertEqual({r["id"] for r in scan["records"]},{BOOKS["id"],CARE["id"]})
        self.assertIn(HOME["url"],[r["url"] for r in scan["unavailable"]])

    def test_restart_reuses_only_recent_verified_public_charts_and_can_force_refresh(self):
        from pathlib import Path
        self.enterContext(patch.object(trends,"CACHE_DB",None))
        stamp=datetime.fromisoformat(CHECK.replace("Z","+00:00")).timestamp()
        self.enterContext(patch.object(trends.time,"time",return_value=stamp+5))
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"public.sqlite"
            trends.enable_public_cache(path,warm=False)
            original=self.ask()
            self.assertTrue(original["trendRoundup"]["records"])
            calls=self.calls.copy()
            trends.OBSERVATIONS.clear()
            trends.enable_public_cache(path,warm=False)
            restored=self.ask()["trendRoundup"]["records"]
            self.assertEqual(self.calls,calls)
            self.assertTrue(all(r["cached"] and r["checkedAt"]==CHECK for r in restored))
            self.ask(_freshSources=True)
            self.assertGreater(self.calls[HOME["id"]],calls[HOME["id"]])

    def test_chat_and_report_entry_points_attach_exact_cross_category_evidence(self):
        import conversation
        import research
        from evidence import annotate_report
        initial={"query":"What's trending?","direction":"CN_US","mode":"chat","messages":[]}
        # Run the same dispatch and final evidence annotation as the HTTP worker.
        # Only chart acquisition and its clock are replaced by deterministic records.
        chat=conversation.respond(initial)
        direct=research.generate({**initial,"direction":"US_CN","mode":"research"})
        self.assertEqual((chat["direction"],direct["direction"]),("CN_US","US_CN"))
        for output in (chat,direct):
            enriched=annotate_report(output,as_of=datetime.fromisoformat(CHECK.replace("Z","+00:00")))
            self.assertEqual(enriched["kind"],"trade")
            self.assertEqual({r["category"] for r in enriched["trendRoundup"]["records"]},{"books","homeware","skincare"})
            for card,section in zip(enriched["trendRoundup"]["records"],enriched["sections"]):
                row=section["items"][0]
                self.assertEqual(row["evidence"]["kind"],"record")
                self.assertEqual(row["evidence"]["recordUrl"],card["chartUrl"])
                self.assertEqual((row["evidence"]["recordLocator"],row["quality"]["checkedAt"]),(card["recordLocator"],CHECK))
        original=deepcopy(chat)
        jd=conversation.respond({**initial,"query":"What about JD?"},chat)
        self.assertEqual({r["category"] for r in jd["trendRoundup"]["records"]},{"homeware","skincare"})
        n=self.calls.copy()
        checked=conversation.respond({**initial,"query":"Recheck sources"},jd)
        self.assertEqual({r["platform"] for r in checked["trendRoundup"]["records"]},{"JD"})
        self.assertEqual(self.calls[BOOKS["id"]],n[BOOKS["id"]])
        self.assertEqual(self.calls[HOME["id"]],n[HOME["id"]]+1)
        self.assertEqual(chat,original)

    def test_nonretail_and_out_of_scope_requests_do_not_fetch(self):
        for query in ("What's trending on Amazon in the United States?","Which movies are trending in China?",
                      "What import duty applies to the top-selling skincare in China?","https://www.jd.com/",
                      "How do I calculate which product is trending in China?","What products are trending in China?\n\nbook.csv\n"):
            with self.subTest(query=query):self.assertIsNone(self.ask(query))
        self.assertFalse(self.calls)

    def test_recheck_replaces_cache_but_preserves_prior_response(self):
        self.specs=[BOOKS]
        initial=self.ask(); original=deepcopy(initial)
        self.data[BOOKS["id"]]=record(BOOKS,"A new fixture leader",period="last 24 hours",rollingHours=24,observationDate=DAY)
        warm=self.ask(); fresh=self.ask(_freshSources=True)
        self.assertEqual(warm["trendRoundup"]["records"][0]["product"],"Fictional river atlas")
        self.assertTrue(warm["trendRoundup"]["records"][0]["cached"])
        self.assertEqual(fresh["trendRoundup"]["records"][0]["product"],"A new fixture leader")
        self.assertFalse(fresh["trendRoundup"]["records"][0].get("cached"))
        self.assertEqual(self.calls[BOOKS["id"]],2)
        self.assertEqual(initial,original)

    def test_partial_offline_and_expired_cache_do_not_manufacture_fresh_checks(self):
        self.data[CARE["id"]]=SourceError("Fixture board unavailable")
        partial=self.ask()
        self.assertEqual({r["id"] for r in partial["trendRoundup"]["records"]},{BOOKS["id"],HOME["id"]})
        self.assertEqual([r["url"] for r in partial["trendRoundup"]["unavailable"]],[CARE["url"]])
        calls=self.calls.copy()
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}):
            earlier=self.ask(_freshSources=True)["trendRoundup"]
            self.assertEqual(earlier["records"],[])
            self.assertEqual(earlier["excludedRecords"],2)
            for key,(_,row) in list(trends.OBSERVATIONS.items()):
                trends.OBSERVATIONS[key]=(trends.time.monotonic()-86401,row)
            empty=self.ask()["trendRoundup"]
            self.assertFalse(empty["records"]);self.assertEqual(len(empty["unavailable"]),3)
        self.assertEqual(calls,self.calls)

    def test_simultaneous_cold_and_forced_fetches_share_one_inflight_request(self):
        both=threading.Barrier(2)
        may_finish=threading.Event()
        def delayed(spec):
            if not may_finish.wait(4):raise TimeoutError("Fixture rendezvous timed out")
            return self.fetch(spec)
        def joined_wait(futures,timeout=None):
            both.wait(timeout=4)
            may_finish.set()
            return concurrent.futures.wait(futures,timeout=timeout)
        with patch.object(trends,"wait",side_effect=joined_wait),concurrent.futures.ThreadPoolExecutor(max_workers=2) as users:
            jobs=[users.submit(trends.check_charts,[(HOME,delayed)],force) for force in (False,True)]
            a,b=[job.result(timeout=5)[0] for job in jobs]
        self.assertEqual(self.calls[HOME["id"]],1)
        self.assertEqual(a,b)
        self.assertEqual(a[0]["product"],"Fictional woven mat")

    def test_first_rank_and_exact_chart_origin_are_checked_at_integration_boundary(self):
        for bad in ({"rank":17},{"chartUrl":"https://unrelated.example/redirect"}):
            with self.subTest(bad=bad):
                item=record(HOME,"A similarly named row",observationDate=DAY,**bad)
                observed=trends.observe(HOME,lambda _:item)
                self.assertIsNone(observed)

    def test_broad_three_market_scope_excludes_unrelated_stores_and_digital_products(self):
        for platform,digital in (("Steam",True),("BooksChina",False),("Tmall",True)):
            spec={**chart(platform,platform,"fixture","sales","https://fixture.example/"+platform),"digital":digital}
            self.specs.append(spec)
            self.data[platform]=record(spec,platform,observationDate=DAY)
        results=self.ask("What is trending in China that I can actually import from Taobao, Tmall and JD?")
        scan=results["trendRoundup"]
        self.assertEqual(scan["scope"]["platforms"],["taobao","tmall","jd"])
        self.assertFalse(scan["scope"]["categories"])
        self.assertEqual({r["marketplace"] for r in scan["records"]},{"Taobao","JD"})
        self.assertIn("Tmall",scan["coverageNote"])
        self.assertFalse(any(self.calls[p] for p in ("Steam","BooksChina","Tmall")))

    def test_drop_narrow_category_preserves_market_and_never_substitutes_a_department(self):
        base=self.ask("Which products are trending on JD?")
        narrow=self.ask("pet toys",previous=base)["trendRoundup"]
        self.assertEqual(narrow["scope"]["categories"],["pet toys"])
        self.assertEqual(narrow["scope"]["platforms"],["jd"])
        self.assertEqual(narrow["records"],[])
        self.assertIn("Pending verification",narrow["summary"])
        self.keyword_boards.assert_called()
        terms,boards=self.keyword_boards.call_args.args
        self.assertIn("pet toys",terms)
        self.assertTrue(all(s["platform"]=="JD" for s,_ in boards))
        follow=self.ask("what about Taobao?",previous={"trendRoundup":narrow})["trendRoundup"]
        self.assertEqual(follow["scope"]["categories"],["pet toys"])
        self.assertEqual(follow["scope"]["platforms"],["taobao"])
        self.assertIsNone(self.ask("explain the price",previous=base))

    def test_affiliate_merchant_must_be_identified_on_the_underlying_record(self):
        source=chart("affiliate-furniture","Example publisher","furniture","sales","https://fixture.example/furniture")
        source.update(merchantPlatforms=["Taobao"],usesSourceRank=True)
        self.specs=[source]
        self.data[source["id"]]={**record(source,"Fixture stool",observationDate=DAY),"rank":19,"sourcePosition":19,"retailer":"天猫"}
        self.assertFalse(self.ask("What products are trending on Taobao?")["trendRoundup"]["records"])
        self.data[source["id"]]["retailer"]="淘宝"
        sample=self.ask("What products are trending on Taobao?",_freshSources=True)
        row=sample["trendRoundup"]["records"][0]
        self.assertEqual((row["marketplace"],row["rank"],row["platform"]),("Taobao",19,"Example publisher"))
        self.assertIn("#19",sample["sections"][0]["items"][0]["label"])
        self.assertEqual(sample["sections"][0]["items"][0]["channel"],"Taobao")
        first=self.ask("What's the number 1 trending product on Taobao?")["trendRoundup"]
        self.assertTrue(first["scope"]["firstOnly"])
        self.assertFalse(first["records"])
        self.assertNotIn("Fixture stool",first["summary"])

    def test_current_rank_needs_publisher_dates_and_a_record_from_this_market_day(self):
        day=date.fromisoformat(DAY)
        valid={"checkedAt":CHECK,"dateLocator":"row published","observationDate":DAY}
        self.assertEqual(trends.today_proof(valid,day)["day"],DAY)
        for changes in ({"dateLocator":None},{"observationDate":"2026-05-09"},{"checkedAt":"2026-05-09T15:59:59Z"},
                        {"periodEnd":"2026-05-09"},{"observationDate":None,"publicationDate":DAY},
                        {"platform":"DiuJi","chartUpdatedAt":CHECK},{"platform":"DiuJi","rowUpdatedAt":CHECK}):
            with self.subTest(changes=changes):
                self.assertIsNone(trends.today_proof({**valid,**changes},day))

    def test_new_category_reuses_public_body_and_timestamp_but_force_reopens_it(self):
        import cn_retail_charts as provider
        from unittest.mock import Mock
        reader=Mock(side_effect=["first page","new page"])
        url="https://fixture.example/dated-chart"
        until=trends.time.monotonic()+3
        with patch.object(provider,"RECENT_DOCS",{}),patch.object(provider,"BATCH_DOCS",{}),patch.object(provider,"PUBLIC_PENDING",{}),patch.object(provider,"now",side_effect=[CHECK,"2026-05-09T16:03:00Z"]):
            first=provider.shared_document(url,until,"reuse-first",reader)
            follow=provider.shared_document(url,until,"reuse-category",reader)
            fresh=provider.shared_document(url,until,"live-recheck",reader)
        self.assertEqual(first,follow)
        self.assertEqual(first,("first page",CHECK))
        self.assertEqual(fresh,("new page","2026-05-09T16:03:00Z"))
        self.assertEqual(reader.call_count,2)


if __name__=="__main__":
    unittest.main()
