import json
import os
import time
import unittest
from threading import Event
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import evidence_prices as ep
import sources
from test_site_crawl import Publisher, html


class IndependentOfferSearch(unittest.TestCase):
    def test_discovery_preserves_completed_search_when_another_provider_stalls(self):
        url = "https://independent.example/products/dewalt-dcd791"
        stalled, release, finished = Event(), Event(), Event()
        failures = []

        def find(query, _language, **_):
            if "retailer buy price" in query:
                stalled.set()
                release.wait(3)
                finished.set()
                return []
            return [url]

        with patch.object(ep, "discover", side_effect=find):
            try:
                urls = ep.discover_exact("DeWalt DCD791", sales=True, competitor=True,
                                         deadline=time.monotonic() + 0.25, on_failure=failures.append)
                self.assertTrue(stalled.is_set())
                self.assertFalse(finished.is_set())
            finally:
                release.set()

        self.assertEqual(urls, [url])
        self.assertIn("within the discovery budget", str(failures[0]))

    def test_slow_listing_preserves_completed_offer_and_other_publisher_fallback(self):
        name = "DeWalt DCD791"
        slow = "https://slow.example/products/dewalt-dcd791"
        blocked = "https://blocked.example/products/dewalt-dcd791"
        valid = "https://independent.example/products/dewalt-dcd791"
        stamp = ep.now()
        row = {"priceRole":"merchant-retail-ask", "status":"sourced", "variant":name, "value":"USD 20.00",
               "recordUrl":valid, "recordLocator":"Product.offers.price", "checkedAt":stamp}
        stalled, release, finished = Event(), Event(), Event()
        empty = {"rows":[], "attempts":[]}

        def open_listing(url, *_args, **_options):
            if url == slow:
                stalled.set()
                release.wait(3)
                finished.set()
                return []
            if url == blocked:
                raise sources.SourceHTTPError(403)
            return [row]

        with patch.dict(os.environ, {"AISSISTLY_OFFLINE":"0"}), \
                patch.multiple(ep, MERCHANT_LOOKUP_SECONDS=0.4, PRODUCT_LOOKUP_GRACE_SECONDS=0.4), \
                patch("evidence_prices.discover_exact", return_value=[slow, blocked, valid]), \
                patch("evidence_prices.merchant_record", side_effect=open_listing), \
                patch("ebay_auto.configured", return_value=False), \
                patch("auction_sale_sources.discover_auction_sales", return_value=empty), \
                patch("pango_sales.lookup_pango_sales", return_value=empty):
            try:
                report = ep.product_evidence({}, name, "CN_US", as_of=stamp)
                self.assertTrue(stalled.is_set())
                self.assertFalse(finished.is_set())
            finally:
                release.set()

        self.assertEqual(report["observations"], [row])
        self.assertTrue(any(attempt["url"] == blocked and attempt["status"] == "blocked" for attempt in report["attempts"]))
        self.assertTrue(any(attempt["url"] == slow and attempt["status"] == "unavailable" for attempt in report["attempts"]))

    def test_empty_or_interrupted_local_search_uses_public_provider(self):
        url = "https://retail.example/products/folding-laptop-stand"
        response = ("https://html.duckduckgo.com/html/", f'<a class="result__a" href="{url}">Item</a>')
        for primary in ({"results":[]}, sources.SourceError("The local service did not answer.")):
            with self.subTest(primary=primary), patch.dict(os.environ, {"AISSISTLY_SEARXNG_URL":"http://127.0.0.1:8888"}), \
                 patch("sources.local_json", side_effect=[primary, {"results":[]}]), patch("sources.public", return_value=response) as alternate:
                self.assertEqual(sources.discover("folding laptop stand", "en-US"), [url])
                alternate.assert_called_once()

    def test_empty_default_engines_switch_to_available_free_engines(self):
        offer = "https://retail.example/products/folding-laptop-stand"
        with patch.dict(os.environ, {"AISSISTLY_SEARXNG_URL":"http://127.0.0.1:8888"}), \
             patch("sources.local_json", side_effect=[{"results":[]}, {"results":[{"url":offer}]}]) as search, \
             patch("sources.public", side_effect=AssertionError("Unnecessary external request")):
            self.assertEqual(sources.discover("folding laptop stand", "en-US"), [offer])
        queries = [parse_qs(urlsplit(call.args[0]).query) for call in search.call_args_list]
        self.assertEqual([query.get("engines") for query in queries], [None, ["bing,yahoo"]])
        self.assertEqual(queries[0]["q"], queries[1]["q"])

    def test_plain_identity_fallback_opens_new_publishers_and_preserves_scope(self):
        blocked = "https://blocked.example/products/catalog-item-1187"
        alias = "https://m.blocked.example/products/catalog-item-1187"
        for name in ("OXO Good Grips Swivel Peeler","DeWalt DCD791"):
            for direction in ("CN_US","US_CN"):
                with self.subTest(name=name,direction=direction):
                    url = "https://independent.example/products/catalog-item-1187"
                    product = {"@type":"Product", "name":name, "sku":"S1187", "url":url,
                               "offers":{"@type":"Offer","price":"15.40","priceCurrency":"USD",
                                         "availability":"https://schema.org/InStock"}}
                    pages = {"https://independent.example/robots.txt":"User-agent: *\nAllow: /",
                             url:html(name, '<script>Shopify.shop = "test.myshopify.com";\nShopify.country = "US";</script>'
                                      + '<script type="application/ld+json">'+json.dumps(product)+'</script>')}
                    def search(query,lang,**options):
                        if "made-in-china" in query:
                            return []
                        if options["limit"] == 18:
                            self.assertEqual(query,name)
                            return [alias,url]
                        return [blocked]
                    def read(target,*args,**kwargs):
                        if target.startswith("https://blocked.example/"):
                            raise sources.SourceHTTPError(403)
                        self.assertNotIn("m.blocked.example",target)
                        return Publisher(pages)(target,*args,**kwargs)

                    with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}), patch("ebay_auto.configured",return_value=False), \
                         patch("evidence_prices.discover",side_effect=search), patch("site_crawl.pace"), patch("site_crawl.read_public",side_effect=read):
                        result=ep.product_evidence({}, {"name":name,"kind":"user-named"},direction)
                    offers=[r for r in result["facts"]+result["observations"] if r["priceRole"] in ("merchant-retail-ask","us-source-retail-ask")]
                    self.assertEqual([(row["variant"],row["value"],row["country"],row["recordUrl"]) for row in offers],[(name,"USD 15.40","US",url)],result["attempts"])
                    self.assertFalse(offers[0]["useForCost"])
                    self.assertTrue(any(a.get("url")==blocked and a.get("httpStatus")==403 for a in result["attempts"]))

    def test_discovery_filters_restricted_sellers_and_matching_html_path(self):
        for domain in ("oxo.com","crateandbarrel.com","kitchENkapers.com","kautschhardware.com","zanduco.com"):
            self.assertFalse(ep.merchant_url("https://www."+domain+"/products/oxo-good-grips"))
        target="https://retail.example/oxo-good-grips-swivel-peeler-20081.html"
        with patch("evidence_prices.discover", return_value=[target]) as search:
            self.assertEqual(ep.discover_exact({"name":"OXO Good Grips Swivel Peeler","kind":"user-named"},"CN_US",sales=True,plain_fallback=True),[target])
            search.assert_called_once_with("OXO Good Grips Swivel Peeler","en-US",limit=18)

    def test_china_destination_requires_market_evidence_for_the_same_offer(self):
        ask = {"priceRole":"merchant-retail-ask","currency":"CNY","variant":"Navy","sku":"NAVY-12",
               "recordUrl":"https://retailer.example/products/test-model","recordLocator":"Product.offers[0].price"}
        rate = {**ask,"status":"sourced","priceRole":"merchant-buyer-shipping","country":"CN",
                "recordLocator":"Product.offers[0].shippingDetails.shippingDestination"}
        self.assertEqual(ep.destination_observations([ask],"US_CN"),[])
        for wrong in ({**rate,"recordLocator":"Product.offers[1].shippingDetails.shippingDestination"},
                      {**rate,"country":"HK"}, {**rate,"sku":"BLUE"}, {**rate,"status":"unverified"}):
            self.assertFalse(any(r["priceRole"]=="merchant-retail-ask" for r in ep.destination_observations([ask,wrong],"US_CN")))
        matched=ep.destination_observations([ask,rate],"US_CN")[0]
        self.assertEqual((matched["country"],matched["marketRecordLocator"]),("CN",rate["recordLocator"]))
        for wrong in ({**ask,"country":"US"}, {**ask,"currency":"USD"}, {**ask,"country":"CN","currency":"HKD"}):
            self.assertFalse(any(r["priceRole"]=="merchant-retail-ask" for r in ep.destination_observations([wrong,rate],"US_CN")))
