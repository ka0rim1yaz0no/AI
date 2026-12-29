import os
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import factory_market_links as markets


ITEMS = {
    "amazon":"https://www.amazon.com/Product-Title/dp/B0FHN0T8KC/ref=foo?smid=SHOP1&th=1",
    "ebay":"https://www.ebay.com/itm/Fan/123456789012?var=123456789012",
    "tiktok":"https://shop.tiktok.com/us/pdp/1732512846622986670?sku_id=468666",
    "etsy":"https://www.etsy.com/listing/123456789/small-fan?variation0=515171",
    "shopify":"https://shop.app/products/1234567890123/fan?variantId=777777",
}


class FactoryMarketLinks(unittest.TestCase):
    def test_exclude_conflicting_origin_discarded_goods_and_add_ons(self):
        for phrase,title in [
            ("baby wipes","10W Baby Wipes Heater Adjustable Temperature"),
            ("baby wipes","Baby Wipes, OPENED DRIED"),
            ("packing cubes","(Not Made In China) 8 Set Packing Cubes"),
            ("FNIRSI HS-02A kit","FNIRSI HS-02A Soldering Iron Internal Heat Nut Kit")
        ]:
            with self.subTest(title=title):
                self.lookup.return_value=[{"url":ITEMS["amazon"],"title":title}]
                result=markets.discover_market("amazon",phrase,time.monotonic()+4,refresh=True)
                self.assertEqual(result["links"],[])
        self.lookup.return_value=[{"url":ITEMS["amazon"],"title":"Baby Wipes Heater Adjustable Temperature"}]
        self.assertTrue(markets.discover_market("amazon","baby wipes heater",time.monotonic()+4)["links"])

    def test_unresponsive_index_does_not_look_like_a_completed_empty_catalog(self):
        from sources import discover
        self.lookup.side_effect=discover
        with patch.dict(os.environ,{"AISSISTLY_SEARXNG_URL":"http://127.0.0.1:8888"}), \
             patch("sources.local_json",side_effect=[
                 {"results":[],"unresponsive_engines":[["yandex","timeout"]]},
                 {"results":[{"url":"https://example.org/desk-fan","title":"Desk fan"}]}]) as query, \
             patch("sources.read_public",side_effect=AssertionError("no additional sites")):
            out=markets.discover_market("ebay","desk fan",time.monotonic()+5)
        self.assertEqual(out["status"],"error")
        self.assertEqual(query.call_count,2)
        self.assertIn("engines=yandex",query.call_args_list[0].args[0])
        self.assertIn("engines=bing%2Cyahoo",query.call_args_list[1].args[0])

    def test_relaxes_search_syntax_but_never_product_or_host(self):
        self.lookup.side_effect=[[],[{"title":"Ceramic Coffee Mug","url":ITEMS["amazon"]},
                                     {"title":"Ceramic Mug Lid","url":ITEMS["etsy"]},
                                     {"title":"Ceramic Coffee Mug","url":ITEMS["etsy"]}]]
        result=markets.discover_market("etsy","ceramic coffee mug",time.monotonic()+5)
        self.assertEqual([call.args[0] for call in self.lookup.call_args_list],
                         ['site:etsy.com "ceramic coffee mug" inurl:listing','ceramic coffee mug site:etsy.com/listing/'])
        self.assertEqual(len(result["links"]),1)
        self.assertTrue(result["links"][0]["url"].startswith("https://www.etsy.com/listing/"))

    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"AISSISTLY_OFFLINE":"0"}))
        self.enterContext(patch.object(markets, "_CACHE", markets.OrderedDict()))
        self.lookup = self.enterContext(patch.object(markets, "discover", return_value=[]))

    def test_direct_links_require_specific_item_and_keep_selected_variants(self):
        for key, page in ITEMS.items():
            with self.subTest(key=key):
                out = markets.listing_url(key,page+"&tracking=private")
                self.assertTrue(out.startswith("https://"))
                self.assertEqual(out.partition("?")[2],page.partition("?")[2])
                self.assertEqual(out,markets.listing_url(key,out))
        self.assertEqual(markets.listing_url("amazon",ITEMS["amazon"]),
                         "https://www.amazon.com/dp/B0FHN0T8KC?smid=SHOP1&th=1")
        for key, url in [
                ("shopify","https://lamp.myshopify.com/products/table-lamp?variant=2627"),
                ("amazon","https://amazon.com/gp/product/B0FHN0T8KC?m=SHOP12"),
                ("tiktok","https://www.tiktok.com/shop/pdp/table-fan/1732512846622986670")]:
            self.assertTrue(markets.listing_url(key,url))

    def test_rejects_wrong_sites_collections_redirects_and_contradictory_options(self):
        for key,url in [
                ("ebay","https://www.ebay.com@bad.example/itm/123456789012"),
                ("ebay","https://www.ebay.com/itm/12345678901?var=400&var=444"),
                ("etsy","https://www.etsy.com/search?q=ceramic+mugs"),
                ("tiktok","https://shop.tiktok.com/us/k/mugs"),
                ("amazon","https://www.amazon.com/dp/B0FHN0T8KC?smid=A&m=B"),
                ("shopify","https://shop.app/products/144567/%2e%2e"),
                ("shopify","https://shop.app/products/144567/a%2Fb"),
                ("shopify","https://store.myshopify.com/cart/144567"),
                ("shopify","http://shop.app/products/144567/fan"),
                ("amazon","https://www.amazon.com.evil.example/dp/B0FHN0T8KC"),
                ("amazon",ITEMS["etsy"])]:
            self.assertEqual(markets.listing_url(key,url),"")

    def test_all_five_return_links_without_prices_or_seller_claims(self):
        for key,page in ITEMS.items():
            self.lookup.return_value = [
                {"url":page,"title":"Folding Desk Fan - $12.99 240 sold", "price":1},
                {"url":page+"&tag=affiliate","title":"Desk Fan"}]
            until = time.monotonic()+3
            with patch("sources.read_public",side_effect=AssertionError("no direct reads")):
                out = markets.discover_market(key,"desk fan",until)
            self.assertLessEqual(self.lookup.call_args.kwargs["until"],until)
            self.assertTrue(self.lookup.call_args.kwargs["accept"](page))
            self.assertEqual(out["status"],"links")
            self.assertEqual(out["links"],[{"url":markets.listing_url(key,page),"title":"Folding Desk Fan"}])
        self.assertEqual(self.lookup.call_count,5)

    def test_no_results_retains_scope_and_protects_private_text(self):
        self.lookup.return_value = [
            {"url":ITEMS["ebay"],"title":"Table lamp"},
            {"url":ITEMS["ebay"],"title":"Desk fan replacement motor"},
            {"url":ITEMS["amazon"],"title":"Desk fan"}]
        self.assertEqual(markets.discover_market("ebay","desk fan",time.monotonic()+4)["status"],"no match")
        self.assertEqual(self.lookup.call_count,2)
        self.lookup.reset_mock()
        for value in ("my account","notify buyer@example.com", "passcode A1","Desk fan invoice", "phone number 777"):
            self.assertEqual(markets.discover_market("etsy",value,time.monotonic()+4)["status"],"skipped")
        self.assertEqual(markets.discover_market("etsy","desk fan",time.monotonic()-1)["status"],"timeout")
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}):
            self.assertEqual(markets.discover_market("ebay","desk fan",time.monotonic()+5)["status"],"offline")
        self.lookup.assert_not_called()

    def test_concurrent_refresh_coalesces_and_a_failure_is_isolated(self):
        ready,finish=threading.Event(),threading.Event()
        def slow(*args,**kwargs):
            ready.set()
            finish.wait(2)
            return [{"title":"Desk fan", "url":ITEMS["etsy"]}]
        self.lookup.side_effect=slow
        until=time.monotonic()+6
        with ThreadPoolExecutor(2) as pool:
            job=pool.submit(markets.discover_market,"etsy","desk fan",until)
            self.assertTrue(ready.wait(1))
            duplicate=markets.discover_market("etsy","desk fan",time.monotonic()+.01,refresh=True)
            self.assertEqual(duplicate["status"],"timeout")
            finish.set()
            data=job.result()
        self.assertEqual(markets.discover_market("etsy","Desk Fan",until),data)
        self.lookup.assert_called_once()
        self.lookup.side_effect=markets.SourceError("internal network details")
        error=markets.discover_market("etsy","Desk Fan",until,refresh=True)
        self.assertEqual(error["status"],"error")
        self.assertNotIn("internal",error["reason"])
