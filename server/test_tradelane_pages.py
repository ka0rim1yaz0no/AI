import os
import time
import unittest
from datetime import date
from unittest.mock import patch

import tradelane_pages as pages
import tradelane_research as lane


STAMP = "2026-12-08T22:34:35+00:00"
URL = "https://maker.example/product/4313"


def detail_report(offers=None):
    name = "Display module 4313"
    offer = {"price":"16.95","currency":"USD","recordUrl":URL,"recordLocator":"$.offers.price",
             "checkedAt":STAMP,"availability":"InStock","availabilityStatus":"reported-available"}
    detail = {"id":"4313","name":name,"sku":"4313","pageUrls":[URL],"offers":offers if offers is not None else [offer]}
    scan = {"seedUrl":URL,"pages":[{"url":URL,"kind":"product","checkedAt":STAMP}],"products":[detail]}
    def item(field, value):
        return {"field":field,"value":value,"recordUrl":URL,"recordLocator":"$."+field}
    sections = [{"productId":"4313","items":[item("name",name),item("sku","4313")]}]
    return {"kind":"general","title":"maker.example","websiteScan":scan,"sections":sections,"sources":[],
            "checkedAt":STAMP,"direction":"US_CN"}


def chart_report():
    return {"kind":"general","title":"Physical products trending in China","checkedAt":STAMP,"sections":[],
            "sources":[],"trendRoundup":{"scope":{"retailScope":True,"physicalOnly":True,"platforms":["jd","tmall"]},
                                        "date":"2026-12-09","records":[]}}


def chart(**replace):
    return {"id":"board","rank":2,"chartUrl":"https://publisher.example/chart","checkedAt":STAMP,
            "platform":"JD","marketplace":"JD","product":"Tea infuser","category":"Kitchen","metric":"sales rank",
            "dateLocator":"header.date","observationDate":"2026-12-08","recordLocator":"entry[2]",**replace}


class ListingTests(unittest.TestCase):
    def test_seed_listing_price_identity_and_followup_context(self):
        report = detail_report()
        primary = report["websiteScan"]["products"][0]
        primary["offers"].append({**primary["offers"][0],"price":"16.95000","recordLocator":"meta itemprop=price"})
        report["websiteScan"]["products"].append({**primary,"id":"accessory","name":"Display connector",
                                                 "productUrl":"https://maker.example/product/8000"})
        pages.enrich(report, {"query":URL,"direction":"US_CN"})
        self.assertEqual(report["title"], "Display module 4313")
        self.assertEqual(lane.current_product(report)["sku"],"4313")
        self.assertEqual(lane.current_product(report)["productUrl"], URL)
        row = report["sections"][0]["items"][0]
        self.assertEqual((row["priceRole"],row["value"],row["recordUrl"]),("merchant-retail-ask","USD 16.95",URL))
        self.assertIn("USD 16.95",lane.build_sections(report,[],date(2026,12,8))[1][2]["text"])
        self.assertEqual(lane.row_citations(row,date(2026,12,8))[0]["dateKind"],"observed")

    def test_conflicts_conditional_offers_and_undeliverable_items(self):
        for update in ({"quantity":10},{"priceConflict":True},{"conditionalPrice":True},{"expiresAt":"2026-11-01"},
                       {"availabilityStatus":"reported-unavailable"},{"type":"AggregateOffer"},{"recordUrl":"https://other.example"},
                       {"currency":"$"},{"recordLocator":""},{"price":"NaN"}):
            with self.subTest(update=update):
                report = detail_report()
                report["websiteScan"]["products"][0]["offers"][0].update(update)
                pages.direct_listing(report,{"query":URL,"direction":"US_CN"})
                self.assertFalse(any(r.get("priceRole") for r in lane.figures(report)))
        report=detail_report()
        offers=report["websiteScan"]["products"][0]["offers"]
        offers.append({**offers[0],"price":"22.00"})
        pages.direct_listing(report,{"query":URL,"direction":"US_CN"})
        self.assertFalse(any(r.get("priceRole") for r in lane.figures(report)))

    def test_variant_category_and_gated_page(self):
        for target in (URL+"?variant=XL","https://maker.example/products"):
            with self.subTest(target=target):
                report = detail_report()
                scan = report["websiteScan"]
                scan.update(seedUrl=target)
                scan["pages"][0].update(url=target)
                scan["products"][0].update(pageUrls=[target],productUrl=URL)
                pages.direct_listing(report,{"query":target,"direction":"CN_US"})
                self.assertNotIn("investmentContext",report)
        report = detail_report()
        report["websiteScan"]["pages"][0]["publicOfferPriceGated"]=True
        pages.direct_listing(report,{"query":URL,"direction":"CN_US"})
        self.assertEqual(report["title"],"Display module 4313")
        self.assertFalse(any(r.get("priceRole") for r in lane.figures(report)))


class MarketDayTests(unittest.TestCase):
    def test_source_checks_describe_chart_scope_and_preserve_native_failures(self):
        report = chart_report()
        report["trendRoundup"]["unavailable"] = [
            {"id":"ok","url":URL,"platform":"DiuJi","category":"Food"},
            {"id":"unread","url":URL,"platform":"DiuJi","category":"Beauty","marketplaces":["Taobao","Tmall"]}]
        report["trendRoundup"]["records"] = [{"id":"ok--position-2"}]
        report["websiteScan"] = {"skipped":[{"url":URL,"kind":"robots","reason":"Crawl restriction."},
                                             {"url":URL,"kind":"access","httpStatus":429}]}
        report["costSourceChecks"] = [{"url":URL,"outcome":"expired","message":"Rate expired."},{"url":URL}]
        checks = lane.source_checks(report,date(2026,12,9))
        by_status = {s["status"]:s for s in checks}
        self.assertEqual(len(by_status),5)
        self.assertIn("Taobao, Tmall · Beauty",by_status["chart not returned"]["reason"])
        self.assertEqual(by_status["expired"]["reason"],"Rate expired.")
        self.assertEqual(by_status["robots"]["reason"],"Crawl restriction.")
        self.assertIn("HTTP 429",by_status["rate limited"]["reason"])
        self.assertTrue(by_status["outcome unrecorded"]["reason"])

    def check_chart(self, row, query="Best product trends"):
        report = chart_report()
        spec = {"id":"board"}
        with patch.object(pages.trends,"physical_charts",return_value=[(spec,None)]), \
             patch.dict(pages.trends.OBSERVATIONS,{"board":(time.monotonic(),row)},clear=True), \
             patch.dict(pages.trends.IN_FLIGHT,{},clear=True):
            pages.enrich(report,{"query":query,"direction":"CN_US"})
        return report

    def test_prior_period_has_separate_date_scope_without_promoting_to_today(self):
        report = self.check_chart(chart())
        row = lane.figures(report)[0]
        self.assertEqual((row["value"],row["observationDate"],row["chartTiming"]),("Tea infuser","2026-12-08","historical"))
        self.assertIn("Tmall",report["trendRoundup"]["coverageNote"])
        self.assertEqual(report["trendRoundup"]["records"],[])
        self.assertEqual(report["trendRoundup"]["priorRecords"][0]["product"],"Tea infuser")
        self.assertEqual(lane.figures(self.check_chart(chart(),"What is trending today?")),[])
        for changes in ({"observationDate":"2026-12-10"},{"dateLocator":""},{"digital":True},
                        {"observationDate":"2026-08-01"},{"platform":"DiuJi","retailer":"JD"},
                        {"periodStart":"2026-12-09","periodEnd":"2026-12-08"}):
            with self.subTest(changes=changes):
                self.assertEqual(lane.figures(self.check_chart(chart(**changes))),[])

    def test_china_calendar_day_at_midnight_through_normal_research_result(self):
        report = self.check_chart(chart(observationDate="2026-12-09"),"What is trending today?")
        self.assertEqual(report["trendRoundup"]["records"][0]["timing"],"today")
        with patch.object(lane,"local_report",return_value=report), patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}):
            result=lane.analyze({"query":"Best product trends","direction":"CN_US"})
        self.assertIn("Tea infuser",result["sections"][1]["text"])
        self.assertEqual(result["sections"][1]["citations"][0]["date"],"2026-12-09")
        scoped = {"unit":"chart rank","recordUrl":URL,"recordLocator":"row[1]","observationDate":"2026-12-08T22:00:00Z"}
        self.assertEqual(lane.citation(scoped,date(2026,12,9))["date"],"2026-12-09")
        self.assertIsNone(lane.citation(scoped,date(2026,12,8)))
