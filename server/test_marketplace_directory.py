import csv
import json
import os
import unittest
from unittest.mock import Mock, patch

import conversation
import evidence_prices
import marketplace_directory as md
import site_crawl
import sources
import woo_products as woo


SHOP = "https://merchant.example.org"
ITEM = SHOP+"/product/olive-tote"
MIC_PRODUCT = "https://merchant.en.made-in-china.com/product/XyZa1234/China-Insulated-Bottle.html"


def product(**overrides):
    return {"id":101,"name":"Olive tote bag","type":"simple","permalink":ITEM,"sku":"BAG101","is_in_stock":True,
            "is_purchasable":True,"prices":{"price":"1250","currency_minor_unit":2,"currency_code":"USD"},**overrides}


class MarketplaceDirectoryTests(unittest.TestCase):
    def test_supplied_csv_json_and_adapter_metadata(self):
        with md.FILE.with_suffix(".csv").open(encoding="utf-8-sig",newline="") as stream:
            self.assertEqual(list(csv.DictReader(stream)),md.directory()["sources"])
        catalog = md.catalog()
        self.assertEqual(len(catalog["platforms"]),42)
        self.assertEqual(sum(len(p["references"]) for p in catalog["platforms"]),101)
        self.assertEqual(len({r["id"] for r in md.directory()["sources"]}),101)
        for platform in catalog["platforms"]:
            self.assertTrue(platform["operations"]["authentication"])
            self.assertTrue(platform["operations"]["retention"])
            self.assertTrue(platform["status"])

    def test_independent_selection_follows_route_category_model_and_explicit_market(self):
        us = md.select("camera","CN_US","Compare this camera on Walmart")
        self.assertEqual(us["platforms"][0]["platform"],"Walmart")
        self.assertIn("Best Buy",[p["platform"] for p in us["platforms"]])
        cn = md.select("水杯","US_CN","在天猫比较价格")
        self.assertEqual(cn["platforms"][0]["platform"],"Tmall")
        wholesale = md.select("coffee mug","US_CN","Find a wholesaler or supplier",budget=500)
        self.assertEqual(wholesale["businessModel"],"wholesale")
        self.assertEqual(wholesale["platforms"][0]["platform"],"Thomasnet")
        self.assertIn("MOQ",wholesale["platforms"][0]["reason"])
        self.assertEqual(md.select("T-shirt","CN_US","find a dropshipping supplier")["platforms"][0]["platform"],"CJdropshipping")

    def test_access_policy_stops_discovery_scans_and_generic_requests(self):
        for url in (MIC_PRODUCT,"https://www.temu.com/products/cup","https://www.etsy.com/listing/1234",
                    "https://www.facebook.com/marketplace/item/123"):
            self.assertFalse(evidence_prices.merchant_url(url))
            with patch("site_crawl.read_public") as reader:
                stopped = site_crawl.scan_site(url)
                reader.assert_not_called()
            self.assertTrue(stopped["blocked"])
            self.assertIn("authorized",stopped["skipped"][0]["reason"])
            with patch("sources.public") as http, self.assertRaises(sources.SourceError):
                sources.open_source(url)
            http.assert_not_called()
        self.assertIsNone(md.record_restriction(md.adapters()[md.MIC][0]["url"]))
        self.assertIsNone(md.platform_for_url("https://made-in-china.com.other.example/products/2"))
        def redirect(url, *, guard):
            guard(MIC_PRODUCT)
            self.fail("A disallowed redirect was opened.")
        with patch("sources.public",side_effect=redirect), self.assertRaises(sources.SourceError):
            sources.open_source("https://independent.example/item/2")

    def test_mic_links_stay_separate_from_quotes_sales_and_training(self):
        candidates = [MIC_PRODUCT+"?token=secret",MIC_PRODUCT,MIC_PRODUCT,"https://www.made-in-china.com/",
                      "https://competitor.example/product/ABC/China-tote.html"]
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch("sources.discover",return_value=candidates) as search, \
             patch("sources.open_source") as http:
            r = conversation.respond({"query":"Find suppliers for insulated water bottles on Made-in-China","direction":"CN_US"})
        http.assert_not_called()
        self.assertEqual(search.call_count,1)
        self.assertIn("insulated water bottles",search.call_args.args[0])
        lead, = r["marketplaceResearch"]["supplierLinks"]
        self.assertEqual((lead["url"],lead["status"],lead["platform"]),(MIC_PRODUCT,"discovery-only",md.MIC))
        self.assertRegex(lead["discoveredAt"], r"^\d{4}-\d\d-\d\dT")
        self.assertEqual(r["economicInputs"],{})
        self.assertTrue(all(s["evidenceRole"]=="guidance" for s in r["sources"]))
        self.assertIn("word=insulated+water+bottles",r["sources"][0]["url"])
        with patch("sources.discover") as search,patch("site_crawl.scan_site") as crawl:
            linked = conversation.respond({"query":MIC_PRODUCT,"direction":"CN_US"})
        crawl.assert_not_called()
        search.assert_not_called()
        self.assertEqual(linked["marketplaceResearch"]["supplierLinks"][0]["status"],"user-provided-link")

    def test_failed_discovery_keeps_official_named_supplier_lookup_and_older_product(self):
        prior={"direction":"CN_US","investmentContext":{"selected":0,"candidates":[{"name":"Canvas tote bag"}]}}
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch("sources.discover",side_effect=sources.SourceHTTPError(403)):
            report=md.sourcing_request({"query":"Find suppliers for this on Made-in-China","direction":"CN_US"},prior)
        self.assertEqual(report["marketplaceResearch"]["product"],"Canvas tote bag")
        self.assertIn("403",report["costSourceChecks"][0]["reason"])
        self.assertIn("word=Canvas+tote+bag",report["sources"][0]["url"])
        self.assertFalse(report["marketplaceResearch"]["supplierLinks"])

    def test_woocommerce_can_only_open_operator_stores_and_confirm_exact_details(self):
        with patch.dict(os.environ,{"AISSISTLY_WOO_STORES":json.dumps({SHOP:"US","http://not-safe.org":"CN"})}):
            self.assertEqual(woo.stores(),{SHOP:"US"})
            with patch.object(woo,"read_record",side_effect=[[product(id=2,name="Replacement lid"),product()],product()]) as read:
                row,=woo.observations(SHOP,"Olive tote bag","US")
                self.assertEqual(read.call_count,2)
                self.assertTrue(read.call_args_list[0].args[0].endswith("?search=Olive+tote+bag&per_page=3"))
            self.assertEqual((row["amount"],row["sku"],row["recordUrl"],row["useForCost"]),("12.50","BAG101",SHOP+woo.API+"/101",False))
            with patch.object(woo,"read_record") as read:
                self.assertEqual(woo.observations("https://unknown.example","Olive tote bag","US"),[])
                self.assertEqual(woo.observations(SHOP,"Olive tote bag","CN"),[])
                read.assert_not_called()
            with patch.object(woo,"read_record",side_effect=[[product()],product(type="variable")]):
                self.assertEqual(woo.observations(SHOP,"Olive tote bag","US"),[])

    def test_woo_minor_units_conditional_offers_and_rate_limit(self):
        data=product(prices={"price":"12345","currency_code":"BHD","currency_minor_unit":3})
        row=woo.product_row(data,"BAG101",101,SHOP,"US",SHOP+woo.API+"/101")
        self.assertEqual(row["value"],"BHD 12.345")
        for changes in ({"is_on_backorder":True},{"extensions":{"name_your_price":{}}},{"is_password_protected":True},
                        {"variations":[2,3]},{"permalink":"https://other.example.org/offer"},{"is_in_stock":False}):
            self.assertIsNone(woo.product_row(product(**changes),"BAG101",101,SHOP,"US",SHOP+woo.API+"/101"))
        with patch.dict(woo.PAUSE,{},clear=True),patch.dict(os.environ,{"AISSISTLY_WOO_STORES":json.dumps({SHOP:"US"})}), \
             patch.object(woo,"read_record",side_effect=sources.SourceHTTPError(429)) as read:
            with self.assertRaises(sources.SourceHTTPError):
                woo.observations(SHOP,"BAG101","US")
            with self.assertRaisesRegex(sources.SourceError,"cooldown"):
                woo.observations(SHOP,"BAG101","US")
            read.assert_called_once()
