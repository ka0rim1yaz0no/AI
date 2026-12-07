import copy
import json
import os
import unittest
from unittest.mock import patch

import conversation
import evidence_prices
import manufacturer_releases
import marketplace
import research
from sources import SourceError


STAMP="2026-12-07T18:00:00+00:00"
URL="https://shop.example/products/teal-jar"


def saved():
    offer={"recordUrl":URL,"recordLocator":"Product[0].offers.price","price":"29.50","currency":"USD","sku":"TJ-42",
           "observedAt":STAMP,"validityStatus":"unknown","availabilityStatus":"reported-available","conditionalPrice":False}
    item={"name":"Teal jar","sku":"TJ-42","productUrl":URL,"pageUrls":[URL],"offers":[offer]}
    return {"direction":"CN_US","websiteScan":{"seedUrl":URL,"pages":[{"url":URL,"checkedAt":STAMP}],"products":[item],"conflicts":[]}}


class ProductHandoff(unittest.TestCase):
    def test_price_is_literal_exact_dated_offer_only(self):
        prior=saved()
        for subject in ("Teal jar","TJ-42",URL):
            rows=evidence_prices.retail_observations(prior,subject,"CN_US",400,STAMP)
            self.assertEqual(len(rows),1)
            self.assertEqual((rows[0]["value"],rows[0]["recordUrl"],rows[0]["recordLocator"]),("USD 29.50",URL,"Product[0].offers.price"))
            self.assertFalse(rows[0]["useForCost"]);self.assertFalse(rows[0]["actionablePrice"])
            self.assertNotIn("unitPrice",rows[0]);self.assertNotIn("sellingPrice",rows[0])
        self.assertEqual(evidence_prices.retail_observations(prior,"TJ-42+","CN_US",400,STAMP),[])
        self.assertEqual(evidence_prices.retail_observations(prior,"TJ-42","US_CN",400,STAMP),[])

    def test_stale_unavailable_variant_conditional_and_disagreement_are_ineligible(self):
        for changes in ({"observedAt":"2026-12-05T03:00:00+00:00"},{"observedAt":"2026-12-07T19:00:00+00:00"},
                        {"availabilityStatus":"unknown"},{"availabilityStatus":"reported-unavailable"},{"sku":"TJ-42-XL"},
                        {"conditionalPrice":True},{"validityStatus":"expired"},{"expiresAt":"2025-01-01"},
                        {"currency":"$"},{"price":"-2"},{"recordUrl":"https://shop.example/collection"}):
            prior=saved()
            prior["websiteScan"]["products"][0]["offers"][0].update(changes)
            with self.subTest(changes=changes):
                self.assertFalse(evidence_prices.site_observations(prior,"Teal jar",evidence_prices.boundary(STAMP)))
        prior=saved();offers=prior["websiteScan"]["products"][0]["offers"]
        offers.append({**offers[0],"price":"2.75"})
        self.assertFalse(evidence_prices.site_observations(prior,"Teal jar",evidence_prices.boundary(STAMP)))
        prior=saved();original=prior["websiteScan"]["products"][0]
        prior["websiteScan"]["products"].append({**copy.deepcopy(original),"sku":"TJ-42-large"})
        self.assertFalse(evidence_prices.site_observations(prior,"Teal jar",evidence_prices.boundary(STAMP)))

    def test_multiple_launches_span_window_deduplicate_editions_and_obey_requested_count(self):
        def releases(scope,links):
            rows=[]
            for day,display,isbn in [(scope["to"],"Novel · Hardcover · ISBN 1","1"),(scope["to"],"Novel · Hardcover · ISBN 2","2"),
                                     (scope["from"],"Different lamp",None),(scope["from"],"Another game",None)]:
                rows.append({"label":"Release","value":display,"isbn":isbn,"country":"USA","effectiveDate":day,"recordUrl":"https://publisher.example/product/"+display.split()[0],
                             "recordLocator":"Exact release field","checkedAt":STAMP,"excerpt":"Original release statement","status":"sourced"})
            return rows,[{"publisher":"Example","url":"https://publisher.example/releases","status":"opened"}]
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch("research.discover",return_value=[]),patch("research.releases.lookup",side_effect=releases):
            result=research.generate({"direction":"CN_US","query":"List 2 new product launches in the USA in the past 7 days."})
        self.assertTrue(result["launchResearch"]["listRequested"])
        self.assertEqual(result["launchResearch"]["shownProductCount"],2)
        self.assertEqual(result["launchResearch"]["verifiedProductCount"],3)
        self.assertEqual(len(result["productCandidates"]),2)
        self.assertIn("1. Novel",result["answer"])
        self.assertIn(result["launchResearch"]["from"],result["answer"])
        self.assertTrue(all(x["kind"]=="record" and x["recordLocator"] for x in result["productCandidates"]))
        scope=manufacturer_releases.scope_for("USA","List new toys, running shoes and books launched today.")
        self.assertEqual(set(scope["manufacturers"]),{"LEGO","Nike","Penguin Random House"})

    def test_named_product_preserves_geo_without_inheriting_seller_rank_or_price(self):
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}):
            first=conversation.respond({"direction":"CN_US","query":"whats the top 1 seller in china based on ebay"})
            second=conversation.respond({"direction":"CN_US","query":"check it"},first)
            answer=conversation.respond({"direction":"CN_US","query":"is the Huawei Mate 60 Pro the best seller today?"},second)
        s=answer["marketplace"]
        self.assertEqual((s["entity"],s["geography"],s["status"]),("product","seller-location","pending"))
        self.assertEqual(answer["productCandidates"],[{"name":"Huawei Mate 60 Pro","kind":"user-named"}])
        self.assertEqual(s["highlights"],[])
        self.assertNotIn("2023",answer["answer"])
        self.assertEqual(answer["economicInputs"],{})

    def test_public_search_uses_named_sold_items_as_navigation_only(self):
        req={"platform":"eBay","source":None,"prompt":"Is the Huawei Mate 60 Pro the best seller today?","language":"en"}
        r={"direction":"CN_US","checkedAt":STAMP,"marketplace":{"language":"en"},"sources":[]}
        with patch("ebay_listings.open_html",side_effect=SourceError("HTTP 403")) as fetched:
            out=marketplace.named_rank_report(req,r,{},'Huawei Mate 60 Pro',False)
        self.assertIn("LH_Sold=1",fetched.call_args.args[0])
        self.assertEqual(out["marketplace"]["attempts"][0]["status"],"unavailable")
        self.assertEqual(out["marketplace"]["highlights"],[])
