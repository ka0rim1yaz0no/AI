import os
import threading
import time
import unittest
from unittest.mock import patch

import affiliate_price_search
import competitor_price_search
import conversation
import manufacturer_search
import product_prices as prices


def outcome(rows):
    return {"status": "results" if rows else "no match", "reason": "", "rows": rows}


def listing(title, price, index, **details):
    return {"title": title, "price": price, "currency": "USD", "url": f"https://merchant.test/item/{index}", **details}


class ProductPrices(unittest.TestCase):
    def test_secondary_search_does_not_consume_primary_slots_or_repeat_the_same_product(self):
        from concurrent.futures import ThreadPoolExecutor
        started, release = threading.Event(), threading.Event()
        def read(name, **kwargs):
            started.set()
            release.wait(3)
            return {"status":"results","orderQuantity":kwargs["quantity"]}
        with ThreadPoolExecutor(max_workers=2) as pool, \
             patch("manufacturer_search.search_alternatives",side_effect=read) as search, \
             patch.object(prices,"SEARCH_SLOTS",threading.BoundedSemaphore(0)), \
             patch.object(prices,"_FACTORY_SLOTS",threading.BoundedSemaphore(1)):
            first = pool.submit(prices.factory_alternatives,"packing cubes")
            self.assertTrue(started.wait(2))
            try:
                with prices.LOCK:
                    pending = prices._FACTORY_PENDING["packing cubes",1,"97201",False]
                waiter = threading.Event()
                call = pending.result
                def joined(**kwargs):
                    waiter.set()
                    return call(**kwargs)
                with patch.object(pending,"result",side_effect=joined):
                    second = pool.submit(prices.factory_alternatives,"packing cubes",quantity=1)
                    self.assertTrue(waiter.wait(2))
            finally:
                release.set()
            self.assertEqual(first.result(),second.result())
            self.assertEqual(search.call_count,1)
            prices.factory_alternatives("packing cubes",quantity=4)
            self.assertEqual(search.call_count,2)

    def test_expanded_manufacturer_lookup_keeps_order_scope_and_rejects_commercial_terms(self):
        with patch("manufacturer_search.search_alternatives",return_value={"status":"results"}) as expand:
            prices.factory_alternatives("packing cubes")
            expand.assert_called_once_with("packing cubes", quantity=1, postal_code="97201", refresh=False)
            prices.factory_alternatives("mechanical keyboards", quantity=4, destination="Boston 02108", refresh=True)
            expand.assert_called_with("mechanical keyboards", quantity=4, postal_code="02108", refresh=True)
            for bad in ("packing cubes under $10.50", "profit at 40% margin", None):
                with self.assertRaises(ValueError):
                    prices.factory_alternatives(bad)
            self.assertEqual(expand.call_count, 2)

    def test_same_product_targets_survive_a_followup_but_never_a_new_search(self):
        def report(name):
            return {"direction":"CN_US","investmentContext":{"selected":0,"candidates":[{"name":name}]}}
        initial="Can I resell packing cubes for $25 with 12% selling fees and $4 outbound shipping at a 30% margin?"
        expected={"query":"packing cubes","supplierOnly":False,"salePrice":25,"targetMargin":30,
                  "sellingFeePercent":12,"otherCost":4}
        self.assertEqual(prices.initial_search({"query":initial,"direction":"CN_US"}),expected)
        first=report("packing cubes")
        prices.attach_search(first,initial)
        self.assertEqual(first["priceSearch"],expected)
        second=report("packing cubes")
        ask="What if I sell it for $29 with a 10% fee?"
        prices.attach_search(second,ask,first)
        self.assertEqual(second["priceSearch"],dict(expected,salePrice=29,sellingFeePercent=10))
        self.assertEqual(set(second["carriedPlanFields"]),{"targetMargin","otherCost"})
        for topic,question in (("mechanical keyboards",ask),("packing cubes","packing cubes")):
            fresh=report(topic)
            prices.attach_search(fresh,question,first)
            self.assertNotIn("otherCost",fresh["priceSearch"])
            self.assertNotIn("targetMargin",fresh["priceSearch"])

    def test_planned_search_and_open_web_are_scoped_and_independent(self):
        name="ceramic mugs"
        plan="Can I resell ceramic mugs for $25 at a 30% margin?"
        self.assertEqual(prices.initial_search({"query":plan,"direction":"CN_US"}),
                         {"query":name,"salePrice":25,"targetMargin":30,"supplierOnly":False})
        mug=listing("Ceramic mugs 2 pcs",4,1,brand="Example")
        other=listing("Ceramic mugs 2 pcs",8,2,brand="Example")
        independent=[listing("Ceramic mugs 6 pcs",12,3,recordLocator="Public item"),
                     listing("Coffee maker",1,4),other]
        def search(source,query,*,timeout,**options):
            return outcome([other] if source=="shopify" else [])
        with patch.object(affiliate_price_search,"search_aliexpress",return_value=outcome([mug])), \
             patch.object(competitor_price_search,"search_competitor",side_effect=search), \
             patch("discovered_offers.search_web",return_value=independent) as web:
            result=prices.search_prices(plan,refresh=True)
            self.assertEqual(web.call_args.args[0],name)
            self.assertEqual([r["price"] for r in result["webOffers"]],[12])
            self.assertEqual(result["analysis"]["competitorOfferCount"],1)
            self.assertEqual(result["retailMatches"],{mug["url"]:other["url"]})
            strict=prices.search_prices(name,supplier_only=True)
            self.assertNotIn("webOffers",strict)
            self.assertNotIn("retailMatchUrl",strict["supplier"]["listings"][0])
            self.assertEqual(web.call_count,1)
            web.side_effect=TimeoutError
            self.assertEqual(prices.search_prices(name)["webOffers"],[])

    def test_retail_link_checks_keep_blocked_separate_and_drop_dead_pages(self):
        rows = [listing("Handheld fan", n, n, url=f"https://store{n}.example/products/fan") for n in range(1,5)]
        rows[3]["priceWithShipping"]=5
        def observe(url, deadline):
            return {"store1":"blocked","store2":"dead","store4":"responded"}[url.split("//")[1].split(".")[0]]
        with patch.object(prices,"retail_link_status",side_effect=observe):
            observed=prices.check_retail_leaders(rows,time.monotonic()+5)
        self.assertEqual([row["price"] for row in observed],[1,3,4])
        self.assertEqual([row.get("retailLinkStatus") for row in observed],["blocked",None,"responded"])
        self.assertNotIn("retailLinkStatus",rows[0])
        url=rows[0]["url"]
        with patch("site_crawl.pace"),patch("sources.read_public",return_value=(url,"User-agent: *\nDisallow: /")) as call:
            self.assertEqual(prices.retail_link_status(url,time.monotonic()+1),"blocked")
            call.assert_called_once()
        for status, expected in [(404,"dead"),(403,"blocked"),(200,"responded"),(302,"unconfirmed")]:
            with patch("site_crawl.pace"),patch("sources.read_public",side_effect=[
                    (url,"User-agent: *\nAllow: /"),(url,status)]) as call:
                self.assertEqual(prices.retail_link_status(url,time.monotonic()+1),expected)
                self.assertTrue(call.call_args.kwargs["head_only"])
                self.assertEqual(call.call_args.kwargs["redirects"],0)

    def test_deferred_batch_retries_when_all_slots_were_busy(self):
        row = {"url":"https://www.aliexpress.com/item/1005000000000001.html"}
        deferred = {row["url"]:{"linkStatus":"unconfirmed","linkSkipped":True}}
        done = {row["url"]:{"linkStatus":"responded"}}
        with patch.object(prices.aliexpress_offers,"check_item_links",side_effect=[deferred,done]) as check:
            self.assertEqual(prices.check_supplier_rows([row],False,time.monotonic()+5),done)
            self.assertEqual(check.call_count,2)

    def test_short_codes_and_variant_dimensions_survive_both_chat_and_lookup(self):
        self.enterContext(patch.dict(os.environ, {"AISSISTLY_OFFLINE":"1"}))
        for name in ("Moyu RS3M V5 3x3 magnetic cube", "Bambu Lab A1 mini 3D Printer",
                     "Roku Streaming Stick 4K", "UGREEN USB-C 6 in 1 hub", "MoYu RS3M V5"):
            with self.subTest(name=name):
                payload={"query":name, "direction":"CN_US", "_preferAliexpress":True}
                self.assertEqual(prices.initial_search(payload)["query"],name)
                self.assertEqual(prices.english_query(name),(name,""))
                report=conversation.respond(payload)
                prices.attach_search(report,name)
                self.assertEqual(report["priceSearch"]["query"],name)
        self.assertTrue(prices.matches("3x3 magnetic cube","Brand 3 × 3 Magnetic Cube"))
        self.assertFalse(prices.matches("3x3 magnetic cube","Brand 4x4 magnetic cube"))
        self.assertFalse(prices.matches("MoYu RS3M V5","MoYu RS3M V4"))
        for text in ("my order V3 RS3M","secret A2 B3","login code T5 Z4", "what is V2 A3"):
            self.assertIsNone(prices.initial_search({"query":text}))

    def test_only_unattempted_urls_are_rechecked_once_in_the_remaining_time(self):
        urls=[f"https://www.aliexpress.com/item/100500000000000{i}.html" for i in range(6)]
        rows=[{"url":url} for url in urls]
        first={url:{"linkStatus":state} for url,state in zip(urls,(
            "responded","unconfirmed","blocked","dead","unconfirmed","unconfirmed"))}
        first[urls[4]]["linkHttpStatus"]=302
        first[urls[5]]["linkCheckedAt"]="2026-01-01T00:00:00Z"
        first[urls[1]]["linkSkipped"]=True
        retry={urls[1]:{"linkStatus":"responded"}}
        with patch.object(prices.aliexpress_offers,"check_item_links",side_effect=[first.copy(),retry]) as check:
            result=prices.check_supplier_rows(rows,True,time.monotonic()+8)
            self.assertEqual(check.call_count,2)
            self.assertEqual(check.call_args.args[0], [urls[1]])
            self.assertEqual(result, {**first,**retry})
        with patch.object(prices.aliexpress_offers,"check_item_links",return_value=first) as check:
            prices.check_supplier_rows(rows,False,time.monotonic()+.2)
            self.assertEqual(check.call_count,1)

    def test_manufacturer_and_source_link_are_required_for_top_factory_price(self):
        rows=[listing("Desk Fan",i,i,url=f"https://www.aliexpress.com/item/100500000000000{i}.html",
                      shopId=str(500+i)) for i in range(1,9)]
        source={"status":"results","listings":rows,"links":[]}
        checks={r["url"]:{"linkStatus":"responded"} for r in rows}
        checks[rows[0]["url"]] = {"linkStatus":"dead"}
        checks[rows[1]["url"]] = {"linkStatus":"blocked"}
        def proof(n):
            return {"manufacturer":"Lumen","recordUrl":"https://maker.example/fan","countryOfOrigin":"CN",
                    "manufacturerAddressCountry":"CN","sellerDeclared":False,"shopIds":[str(501+n)],
                    "url":rows[n]["url"]}
        refs=[proof(0),proof(1),{**proof(2),"countryOfOrigin":"US"},{**proof(3),"shopIds":["123"]},
              proof(4),{**proof(4),"manufacturer":"Other factory"},{**proof(5),"url":rows[5]["url"]+"?sku_id=42"},
              proof(6),proof(7)]
        prices.apply_supplier_checks(source,checks,refs)
        self.assertEqual([r["price"] for r in source["listings"]],[2,3,4,5,6])
        self.assertEqual([r["price"] for r in source["manufacturerListings"]],[7,8])
        self.assertNotIn("manufacturerEvidence",rows[6])

    def test_link_checker_takes_down_expired_leads_without_zeroing_prices(self):
        rows=[{"url":"https://www.aliexpress.com/item/100500000001.html","price":8}]
        source={"status":"results","listings":rows,"links":rows}
        prices.apply_supplier_checks(source,{rows[0]["url"]:{"linkStatus":"dead"}},[])
        self.assertEqual((source["listings"],source["links"],source["status"]),([],[],"no match"))

    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"AISSISTLY_OFFLINE":"0"}))
        self.enterContext(patch("ali_seller_search.search_market",return_value={}))
        self.enterContext(patch.object(prices, "SUPPLIER_CACHE", prices.OrderedDict()))
        self.enterContext(patch.object(prices, "ACTIVE_SUPPLIER", {}))
        self.enterContext(patch.object(prices, "fallback_links", return_value=[]))
        self.enterContext(patch("discovered_offers.search_web",return_value=[]))
        self.enterContext(patch("factory_markets.start", return_value={}))
        self.enterContext(patch("china_stores.expand", side_effect=lambda catalog,*args:catalog))
        self.enterContext(patch.object(prices.aliexpress_offers, "check_item_links", return_value={}))
        self.enterContext(patch("tradelane_shipping.lookup_openelab", return_value=[]))
        self.enterContext(patch.object(manufacturer_search, "search_manufacturers",
                                      return_value={"status":"no matches","offers":[],"leads":[]}))

    def test_market_prompt_separates_scope_order_and_address(self):
        for query, name, only in [
            ("find me the cheapest make up wipes on AliExpress and compare competitors", "make up wipes",False),
            ("Find the cheapest FNIRSI HS-02A kit to Portland 97201","FNIRSI HS-02A kit",False),
            ("Show me the five cheapest ceramic mugs on AliExpress only","ceramic mugs",True),
            ("phone case for iPhone 15 Pro","phone case for iPhone 15 Pro",False),
            ("Check AliExpress first for packing cubes","packing cubes",False),
            ("What is the lowest price for a coffee grinder on AliExpress?","coffee grinder",False),
            ("Northmere 15 headlamp","Northmere 15 headlamp",False),
            ("Northmere 14 smartphone","Northmere 14 smartphone",False),
            ("Can Crushers","Can Crushers",False),
            ("Shipping Supplies","Shipping Supplies",False),
            ("Find the cheapest Herb Growing Kits on AliExpress and compare competitors","Herb Growing Kits",False),
            ("Biweekly Contact Lenses","Biweekly Contact Lenses",False),
            ("储物箱","储物箱",False),
        ]:
            with self.subTest(query=query):
                got = prices.initial_search({"query":query,"direction":"CN_US"})
                self.assertEqual(got["query"],name)
                self.assertEqual(got["supplierOnly"],only)
                self.assertNotIn("orderQuantity",got)
                if "97201" in query:
                    self.assertIn("97201",got["deliveryDestination"])
        for query in ("Compare Adidas Samba and Nike Air Max on AliExpress",
                      "Check AliExpress for this item", "check my AliExpress account", "show the cheapest products",
                      "please use someone@example.com", "Find the cheapest one for my address"):
            self.assertIsNone(prices.initial_search({"query":query,"direction":"CN_US"}),query)

    def test_automatic_market_comparison_handles_all_products_and_postal_scope(self):
        for product in ("ceramic mugs","yoga mat","LED strip light","packing cubes","bicycle pump","dog harness","coffee grinder"):
            def retail(source,query,*,timeout,postal_code="97201"):
                if source != "shopify":
                    return outcome([])
                self.assertEqual(postal_code,"10001")
                return outcome([listing(product,1,1),listing(product,2,2,shippingEstimate=8, shippingPostalCode=postal_code,
                    shippingLocator="Standard"),listing(product,5,3,shippingEstimate=0,shippingLocator="Economy",
                    shippingPostalCode=postal_code,priceWithShipping=999)])
            with self.subTest(product=product), patch.object(affiliate_price_search,"search_aliexpress",return_value=outcome([])), \
                    patch.object(competitor_price_search,"search_competitor",side_effect=retail):
                result=prices.search_prices(product,destination="New York 10001")
                data=result["analysis"]
                self.assertEqual(data["competitorOfferCount"],3)
                self.assertEqual(data["quotedOfferCount"],2)
                self.assertEqual(data["lowestItem"]["price"],1)
                self.assertEqual(data["lowestWithShipping"]["priceWithShipping"],5)
                self.assertFalse(data["defaultDestination"])
                self.assertEqual(data["comparableCount"],0)

    def test_export_is_a_timed_fallback_never_cached_or_preferred_to_api(self):
        rows=[listing("Travel Packing Cubes 3 pcs", 4,1,sourceMethod="Ad Center export")]
        dated = dict(outcome(rows),checkedAt="2026-01-01T00:00:00+00:00",expiresAt="2026-01-01T01:00:00+00:00")
        with patch("affiliate_export.search_export", side_effect=[dated,None]) as backup, \
             patch("affiliate_price_search.search_aliexpress",side_effect=[
                 {"status":"key missing"},{"status":"key missing"},
                 dict(outcome([listing("Packing cubes",6,3)]),partial=True),outcome([listing("Packing cubes",7,4)])]):
            app=lambda: prices.search_prices("packing cubes",supplier_only=True)["supplier"]
            exported=app()
            self.assertEqual((exported["feed"],exported["apiStatus"],exported["checkedAt"]),
                             ("export","key missing",dated["checkedAt"]))
            self.assertEqual(app()["status"],"key missing")
            self.assertTrue(app()["partial"])
            self.assertEqual(app()["listings"][0]["price"],7)
            self.assertEqual(backup.call_count,2)

    def test_product_variants_and_adjacent_categories_do_not_win(self):
        for query,bad,good in [
            ("A1 mini 3D printer","A1 mini 3D Printer User Guide 2027","A1 mini 3D Printer with user guide"),
            ("3D printer","3D printer combo with filament","3D printer with Wi-Fi"),
            ("3D printer","3D printer + LED Lamp Kit","Desktop 3D printer"),
            ("HS-02A kit","HS02A heat set insert tool soldering iron kit","HS02A soldering iron kit with stand"),
            ("make up wipes","Nail polish remover wipes UV gel glue makeup tools","Makeup remover wipes"),
            ("ceramic mugs","Ceramic mug lid","Ceramic mug with lid"),
            ("coffee grinder","Coffee grinder replacement parts","Manual coffee grinder"),
            ("coffee grinder","Imperfect coffee grinder","Electric coffee grinder"),
            ("travel mug","Travel mug - damaged","Travel mug - new"),
            ("shampoo","Shampoo - factory seconds","Shampoo for damaged hair"),
            ("FNIRSI HS-02A kit","FNIRSI HS-02A soldering kit storage box","FNIRSI HS02A soldering iron set"),
            ("Acme HS-02A kit","Acme HS-02A/B repair kit","Acme HS-02A repair kit"),
            ("Precision VG-805 kit","Precision VG-805 nut insert kit","Precision VG-805 driver kit"),
            ("FNIRSI HS-02A kit","FNIRSI HS02A 3D Hot Melt Nut Printing Specialized Soldering Iron Internal Thread Press Head Embedded Nut Insertion Kit","FNIRSI HS02A soldering iron kit"),
            ("Precision VG-805","Precision VG-805 Nut Installation Tool","Precision VG-805 driver"),
            ("phone case for iPhone 15","Phone case for iPhone 15 Pro","Case for iPhone 15"),
            ("Northmere 15 headlamp","Northmere 15 Pro headlamp","Northmere 15 headlamp"),
            ("Acme 12 Pro earbuds","Acme 12 Pro Max earbuds","Acme 12 Pro earbuds"),
            ("yoga mat","Yoga mat towel","Travel yoga mat"),
            ("bicycle pump","Bicycle pump spare parts","Bicycle pump with stand"),
            ("LED strip light","LED strip light controller","LED strip light with controller"),
            ("LED strip light","Foldable tent with LED strip light","LED strip lights RGB"),
        ]:
            with self.subTest(query=query):
                self.assertFalse(prices.matches(query,bad))
                self.assertTrue(prices.matches(query,good))
        rows=prices.listings("coffee filters",[listing("Coffee filters 2 pack",4,1),
            listing("Coffee filters 2 pieces",4,2)],"time")
        self.assertEqual({x["countBasis"] for x in rows},{"pack","piece"})
        self.assertFalse(prices.comparable(*rows))

    def test_scoped_chat_routes_product_names_and_price_question(self):
        self.enterContext(patch.dict(os.environ, {"AISSISTLY_OFFLINE":"1"}))
        for query in ("makeup wipes", "how much is makeup wipes?", "phone case", "LED strip light", "yoga mat", "手机壳"):
            with self.subTest(query=query):
                payload = {"direction": "CN_US", "query": query, "_preferAliexpress": True}
                report = conversation.respond(payload)
                prices.attach_search(report, query)
                expected = prices.price_subject(query) or query
                self.assertEqual(report.get("priceSearch"), {"query": expected, "supplierOnly": False})
        self.assertEqual(prices.price_subject("How much does a yoga mat cost?"), "yoga mat")
        self.assertFalse(prices.price_subject("how much is shipping to Portland?"))
        self.assertFalse(prices.price_subject("How much is a yoga mat on eBay?"))
        self.assertFalse(prices.catalog_name("Albert Einstein"))
        self.assertEqual(prices.initial_search({"query":"Northmere Q725"}),
                         {"query":"Northmere Q725", "supplierOnly":False})
        report = {"investmentContext": {"candidates":[{"name":"phone case"}], "selected":0}, "sourceScope":"aliexpress-only"}
        prices.attach_search(report, "check AliExpress again")
        self.assertTrue(report["priceSearch"]["supplierOnly"])

    def test_language_and_privacy(self):
        self.assertEqual(prices.english_query("手机壳")[0], "Mobile Phone Cases")
        with patch.object(prices, "local_json") as translate:
            self.assertEqual(prices.english_query("FNIRSI HS-02A kit")[0], "FNIRSI HS-02A kit")
            translate.assert_not_called()
        with patch.object(prices, "local_json", return_value={"message":{"content":'{"english":"yoga mat"}'}}):
            self.assertEqual(prices.english_query("tapis de yoga")[0], "yoga mat")
        with patch.object(prices, "local_json", return_value={"message":{"content":'{"english":"other product 5"}'}}):
            self.assertEqual(prices.english_query("型号 A9")[0], "型号 A9")
        with self.assertRaises(ValueError):
            prices.search_prices("send my order to customer@example.com")

    def test_general_factory_request_and_quantity(self):
        for prompt, product, quantity in [
            ("Find a factory for ceramic mugs for 1,000 units", "ceramic mugs", 1000),
            ("Find a factory for packing cubes for 1 set", "packing cubes", 1),
            ("Find Chinese manufacturers for packing cubes", "packing cubes", None),
            ("Find the lowest factory price for steel bottles","steel bottles",None),
            ("find the cheapest yoga mat from a manufacturer","yoga mat",None),
            ("Find a manufacturer for 200 units of bamboo cutlery","bamboo cutlery",200),
            ("Find a manufacturer for 200 yoga mats","yoga mats",200),
            ("Find a factory for 12 oz travel mugs","12 oz travel mugs",None),
            ("Find the cheapest China manufacturer for glass jars on AliExpress","glass jars",None),
            ("Find the AliExpress factory price for silicone spatulas","silicone spatulas",None),
            ("Find me kitchen tongs from Chinese manufacturers on AliExpress","kitchen tongs",None),
            ("Show me the cheapest laptop stand directly from a manufacturer in China","laptop stand",None),
            ("wireless earbuds from china factory","wireless earbuds",None),
            ("Hiking socks manufacturer","Hiking socks",None),
            ("factory direct laptop stand","laptop stand",None),
        ]:
            with self.subTest(prompt=prompt):
                self.assertEqual(prices.manufacturer_subject(prompt), (product, quantity))
                self.assertEqual(prices.initial_search({"query":prompt,"direction":"CN_US"}),
                                 prices.search_details(product, "CN_US", quantity=quantity))
        self.assertEqual(prices.manufacturer_subject("Find manufacturers for it"), ("", None))
        self.assertTrue(prices.manufacturer_followup("factory price for that product"))

    def test_name_only_factory_uses_minimum_while_explicit_one_is_forwarded(self):
        mocked = lambda key, *_: {"name":prices.NAMES[key], "status":"no match", "cached":False, "listings":[]}
        with patch.object(prices, "source_result", side_effect=mocked), \
             patch.object(manufacturer_search, "search_manufacturers", return_value={}) as factory:
            prices.search_prices("packing cubes")
            prices.search_prices("packing cubes", quantity=1, destination="Portland 97201")
        self.assertEqual([call.kwargs["quantity"] for call in factory.call_args_list], [None, 1])
        self.assertEqual([call.kwargs["postal_code"] for call in factory.call_args_list], ["97201", "97201"])

    def test_aliexpress_only_discovers_regular_options_and_rechecks_ids_without_other_markets(self):
        import ali_live_lookup as live
        import ali_reference_prices as refs
        from test_ali_live_offers import GLOBAL, TERM, detail
        self.enterContext(patch("us_customs.start",return_value=None))
        self.enterContext(patch("ali_route_policy.start",return_value=None))
        self.enterContext(patch("affiliate_export.option_directory",return_value=[]))
        self.enterContext(patch("affiliate_export.search_export",return_value=None))
        self.enterContext(patch("affiliate_price_search.search_aliexpress",return_value={"status":"key missing"}))
        for provider in ("ali_reference_prices.start","ali_reference_prices._dip_references",
                         "ali_seller_search.search_market","competitor_price_search.search_competitor",
                         "alibaba_search.start","manufacturer_search.search_manufacturers"):
            self.addCleanup(self.enterContext(patch(provider)).assert_not_called)
        self.enterContext(patch.object(refs,"_IDENTITY_DB",None))
        self.enterContext(patch.object(refs,"_SKU_LEADS",prices.OrderedDict()))
        self.enterContext(patch.object(live,"VERIFIED_IDS",prices.OrderedDict()))
        self.enterContext(patch.object(live,"SEARCH_HINTS",prices.OrderedDict()))
        self.enterContext(patch.object(live,"PAUSED",0))
        self.enterContext(patch.object(live,"_key",return_value="test-only"))
        catalog=self.enterContext(patch.object(live,"_product_search",return_value=[(GLOBAL,"exampletools")]))
        read=self.enterContext(patch.object(live,"_detail",return_value=(detail(),prices.now())))
        result=prices.search_prices("Lowest price on AliExpress only for "+TERM)
        self.assertEqual(result["query"],TERM)
        self.assertEqual(result["competitors"],[])
        self.assertTrue(result["supplier"]["supplierOnly"])
        self.assertEqual(catalog.call_args.args[0],TERM)
        row,=result["supplier"]["liveOptions"]
        self.assertEqual((row["sku"],row["price"],row["url"]),
                         (detail()["skus"][0]["id"],24.75,detail()["link"]))
        self.assertNotIn("_detailVisited",result["supplier"])
        live.VERIFIED_IDS.clear()
        live.SEARCH_HINTS.clear()
        catalog.reset_mock()
        changed=detail()
        changed["skus"][0]["pricing"]["sale_price"]=21.50
        read.return_value=changed,prices.now()
        fresh=prices.search_prices(TERM,supplier_only=True,automatic=True,refresh=True)
        self.assertEqual(fresh["supplier"]["liveOptions"][0]["price"],21.50)
        catalog.assert_not_called()
        self.assertEqual([call.args[0] for call in read.call_args_list],[GLOBAL,GLOBAL])

    def test_aliexpress_only_exhausted_detail_feed_uses_one_ali_ad_without_competitor_or_cost(self):
        url="https://www.aliexpress.us/item/3256801000000001.html"
        offer={"url":url,"title":"Ceramic mugs","listingId":"3256801000000001","store":"Shop One",
               "checkedAt":prices.now(),"sourceMethod":"OneFindMe","currency":"USD","comparisonOnly":True,"price":4.55}
        self.enterContext(patch.dict(os.environ,AISSISTLY_OFFLINE="0"))
        self.enterContext(patch("ali_live_lookup._key",return_value="test-only"))
        self.enterContext(patch("ali_live_lookup.lookup",return_value={"optionCheck":"free-limit"}))
        self.enterContext(patch("affiliate_price_search.search_aliexpress",return_value={"status":"key missing"}))
        self.enterContext(patch("affiliate_export.search_export",return_value=None))
        self.enterContext(patch("us_customs.start",return_value=None))
        self.enterContext(patch("ali_route_policy.start",return_value=None))
        self.enterContext(patch.object(prices,"check_supplier_rows",return_value={}))
        market=self.enterContext(patch("ali_seller_search.search_market",return_value={"items":[offer],"ebay":[offer]}))
        hit=prices.search_prices("ceramic mugs",supplier_only=True,refresh=True)
        self.assertTrue(market.call_args.kwargs["ali_only"])
        self.assertEqual(hit["competitors"],[])
        ad,=hit["supplier"]["marketListings"]
        self.assertEqual((ad["price"],ad["url"],ad["priceBasis"]),(4.55,url,"advertised"))
        self.assertEqual(hit["supplier"]["chinaSourcing"]["offers"],[])
        self.assertNotIn("alibaba",hit)
        prices.search_prices("ceramic mugs",supplier_only=True,refresh=True,automatic=True)
        market.assert_called_once()

    def test_aliexpress_only_public_sku_separate_from_ads_without_provider_key(self):
        self.enterContext(patch.dict(os.environ,AISSISTLY_ENABLE_OMKAR="0",AISSISTLY_OMKAR_FREE_KEY="test-key-ignored"))
        for provider in ("ali_live_lookup.lookup","ali_reference_prices.start","ali_reference_prices._dip_references",
                         "manufacturer_search.search_manufacturers","alibaba_search.start","competitor_price_search.search_competitor"):
            self.addCleanup(self.enterContext(patch(provider)).assert_not_called)
        self.enterContext(patch("affiliate_price_search.search_aliexpress",return_value={"status":"key missing"}))
        self.enterContext(patch("affiliate_export.search_export",return_value=None))
        self.enterContext(patch("affiliate_export.option_directory",return_value=[]))
        self.enterContext(patch("ali_reference_prices._previous_skus",return_value=()))
        self.enterContext(patch("ali_reference_prices.remember_leads"))
        self.enterContext(patch("us_customs.start",return_value=None))
        self.enterContext(patch("ali_route_policy.start",return_value=None))
        self.enterContext(patch.object(prices,"check_supplier_rows",return_value={}))
        ad={"url":"https://www.aliexpress.us/item/3256801000000001.html","listingId":"3256801000000001",
            "title":"Ceramic mugs","store":"Shop One","currency":"USD","price":4.55,
            "checkedAt":prices.now(),"sourceMethod":"OneFindMe","comparisonOnly":True}
        sku=dict(ad,sku="12000012345678901",variant="White",price=6.25,trackedRegular=True,sourceMethod="ChartBuy")
        tracker=self.enterContext(patch("ali_chart_catalog.lookup_regular",return_value=[sku]))
        market=self.enterContext(patch("ali_seller_search.search_market",return_value={"items":[ad],"ebay":[ad]}))
        result=prices.search_prices("ceramic mugs",supplier_only=True,refresh=True)
        self.assertTrue(market.call_args.kwargs["ali_only"])
        self.assertEqual(tracker.call_args.args[0],"ceramic mugs")
        self.assertTrue(tracker.call_args.args[2])
        supplier=result["supplier"]
        self.assertEqual(supplier["skuChecks"][0]["price"],6.25)
        self.assertEqual(supplier["marketListings"][0]["priceBasis"],"advertised")
        self.assertEqual(supplier["marketListings"][0]["price"],4.55)
        self.assertEqual(supplier["chinaSourcing"]["offers"],[])
        self.assertEqual(result["competitors"],[])
        market.side_effect=TimeoutError()
        retry=prices.search_prices("ceramic mugs",supplier_only=True,refresh=True)
        self.assertEqual(retry["supplier"]["skuChecks"][0]["price"],6.25)
        self.assertNotIn("marketListings",retry["supplier"])
        prices.search_prices("ceramic mugs",supplier_only=True,refresh=True,automatic=True)
        self.assertEqual(market.call_count,2)

    def test_aliexpress_only_never_uses_us_discovery_offline_or_in_reverse(self):
        with patch("ali_live_lookup.lookup") as lookup, patch("affiliate_price_search.search_aliexpress",
                return_value={"status":"key missing"}):
            prices.search_prices("packing cubes",supplier_only=True,direction="US_CN")
            with patch.dict(os.environ,AISSISTLY_OFFLINE="1"):
                prices.search_prices("packing cubes",supplier_only=True)
            lookup.assert_not_called()

    def test_empty_public_search_starts_one_catalog_before_collecting_sku_results(self):
        import threading
        primary_done=threading.Event()
        started=threading.Event()
        def primary(*args,**options):
            primary_done.set()
            return {"status":"no matches","offers":[],"leads":[]}
        def manufacturer(*args,**options):
            self.assertTrue(primary_done.is_set())
            started.set()
            return {"delivery":{"postalCode":"97201"},"searchesCompleted":3,"pagesAttempted":4}
        def source(key,*args):
            return {"name":prices.NAMES[key],"status":"no match","cached":False,"listings":[]}
        def collect(*args,**options):
            self.assertTrue(started.wait(2),"The factory search should overlap the public SKU search")
            return []
        self.enterContext(patch.dict(os.environ,AISSISTLY_SEARXNG_URL="https://index.example"))
        self.enterContext(patch.object(prices,"source_result",side_effect=source))
        self.enterContext(patch.object(manufacturer_search,"search_manufacturers",side_effect=primary))
        extra=self.enterContext(patch.object(prices,"factory_alternatives",side_effect=manufacturer))
        for field,empty in (("ali_reference_prices.start",[True]),("affiliate_export.option_directory",[]),
                            ("china_stores.start",None),("china_stores.finish",{}),("us_customs.start",None),
                            ("us_customs.finish",None),("ali_regular.compare",None),("free_sold.lookup_free_sales",{}),
                            ("sale_evidence.sales_for_offers",{}),("alibaba_search.start",None),
                            ("ali_reference_prices.remember_leads",None),("ali_route_policy.start",None),
                            ("ali_reference_prices.more_sellers",{"options":[],"candidates":[],"summary":{}})):
            self.enterContext(patch(field,return_value=empty))
        with patch("ali_reference_prices.finish",side_effect=collect) as finish:
            data=prices.search_prices("packing cubes",quantity=1,refresh=True)
        extra.assert_called_once()
        finish.assert_called_once()
        self.assertEqual(data["supplier"]["deliverySearch"]["catalogPagesAttempted"],4)
        self.assertFalse(data["supplier"]["deliverySearch"]["catalogInterrupted"])

    def test_scheduled_refresh_resolves_known_sku_without_new_market_or_factory_expansion(self):
        from test_ali_dispatch import DDP, ITEM, MAKER, NAME, PAGE, PRODUCT, STAMP, refs
        sku="12000000000000001"
        url=ITEM.split("?")[0]
        live={"url":url,"variant":"Blue","title":PRODUCT["name"],"store":MAKER["name"],"sku":sku,
              "price":1.85,"currency":"USD","sourceMethod":"Omkar","sellerCountry":"CN","shipsFrom":"China",
              "priceBasis":"regular","newShopper":False,"checkedAt":STAMP,"expiresAt":"2026-12-12T07:00:00+00:00"}
        def source(key,*args):
            return {"name":prices.NAMES[key],"status":"no match","cached":False,"listings":[],
                    "liveOptions":[live] if key=="aliexpress" else []}
        def page(selected):
            return [],[],refs(DDP,offer_changes={"url":url+"?sku_id="+selected})
        self.enterContext(patch.dict(os.environ,AISSISTLY_SEARXNG_URL="https://index.example"))
        self.enterContext(patch.object(prices,"source_result",side_effect=source))
        self.enterContext(patch("sources.now",return_value=STAMP))
        self.enterContext(patch("ali_sourcing.now",return_value=STAMP))
        for field,empty in (("ali_reference_prices.start",[]),("affiliate_export.option_directory",[]),
                            ("china_stores.start",None),("china_stores.finish",{}),("us_customs.start",None),
                            ("us_customs.finish",None),("ali_regular.compare",None),("free_sold.lookup_free_sales",{}),
                            ("sale_evidence.sales_for_offers",{})):
            self.enterContext(patch(field,return_value=empty))
        market=self.enterContext(patch("ali_seller_search.search_market"))
        extra=self.enterContext(patch.object(prices,"factory_alternatives"))
        lookup=self.enterContext(patch("manufacturer_search.indexed_factory_pages",return_value=[{"url":PAGE}]))
        read=self.enterContext(patch("manufacturer_search.read_factory_page",return_value=page(sku)))
        def refresh(quantity=500,destination="Portland 97201",**options):
            return prices.search_prices(NAME,automatic=True,quantity=quantity,destination=destination,**options)["supplier"]
        first=refresh()
        self.assertEqual([row.get("total") for row in first["chinaSourcing"]["offers"]],[937.5])
        self.assertFalse(first["deliverySearch"]["catalogInterrupted"])
        lookup.assert_called_once()
        terms=lookup.call_args.kwargs["catalog_terms"]
        self.assertIn(url.split("/")[-1].split(".")[0],terms)
        self.assertNotIn(sku,terms)
        self.assertNotIn("97201",terms)
        self.assertFalse(refresh(quantity=1)["chinaSourcing"]["offers"])
        self.assertFalse(refresh(destination="Portland 97202")["chinaSourcing"]["offers"])
        read.return_value=page("12000000000000002")
        self.assertFalse(refresh()["chinaSourcing"]["offers"])
        lookup.reset_mock()
        refresh(supplier_only=True)
        with patch.dict(os.environ,AISSISTLY_SEARXNG_URL=""):
            refresh()
        lookup.assert_not_called()
        market.assert_not_called()
        extra.assert_not_called()

    def test_slow_reseller_keeps_factory_and_other_price_results(self):
        from concurrent.futures import TimeoutError as FutureTimeout

        source = lambda key, *_: {"name":prices.NAMES[key], "status":"no match", "cached":False, "listings":[]}
        with patch.object(prices, "source_result", side_effect=source), \
             patch("tradelane_shipping.lookup_openelab", side_effect=FutureTimeout()):
            result = prices.search_prices("FNIRSI HS-02A kit")
        self.assertEqual(result["manufacturers"]["status"], "no matches")
        self.assertNotIn("resellerOffers", result["manufacturers"])
        self.assertEqual(result["supplier"]["name"], "AliExpress")

    def test_concurrent_search_filter_order_dedupe_five_cheapest_and_cache(self):
        six_sources = threading.Barrier(7)
        def competitor(source, query, *, timeout):
            six_sources.wait(timeout=3)
            return outcome([])
        def supplier(query, *, timeout):
            six_sources.wait(timeout=3)
            return outcome([listing("Yoga mat 1 piece", amount, amount) for amount in range(10, 1, -1)] +
                           [listing("Yoga Mat carrying strap", .1, 22), listing("Yoga Mat 1 piece", 2, 2)])
        with patch.object(affiliate_price_search, "search_aliexpress", side_effect=supplier), \
             patch.object(competitor_price_search, "search_competitor", side_effect=competitor):
            result = prices.search_prices("yoga mat")
        offers = result["supplier"]["listings"]
        self.assertEqual([o["price"] for o in offers], [2,3,4,5,6])
        self.assertEqual(offers[0]["packQuantity"], 1)
        self.assertEqual([r["name"] for r in result["competitors"]], list(prices.NAMES.values())[1:])
        self.assertFalse(result["cached"])
        with patch.object(affiliate_price_search, "search_aliexpress", return_value=outcome([])) as fresh:
            hit = prices.search_prices("yoga mat", supplier_only=True)
            self.assertTrue(hit["cached"])
            self.assertEqual(hit["supplier"]["checkedAt"], result["supplier"]["checkedAt"])
            self.assertEqual(hit["competitors"], [])
            fresh.assert_not_called()
            self.assertFalse(prices.search_prices("yoga mat", refresh=True, supplier_only=True)["supplier"]["listings"])
            fresh.assert_called_once()

    def test_quantity_and_accessories_are_verified_per_listing(self):
        raw = [listing("Makeup Wipes 25 pcs", 5, 1), listing("Makeup wipes holder", .5, 2),
               listing("Makeup wipes 10/25 pcs", 2, 3), listing("Makeup wipes (30 wipes)", 3, 4),
               listing("Makeup wipes 2 packs of 25", 6, 5), listing("Makeup Wipes", 9, 6, currency="CAD")]
        rows = prices.listings("makeup wipes", raw, "time")
        self.assertEqual([(r["price"],r["unitPrice"]) for r in rows], [(2,None),(3,.1),(5,.2),(6,None)])
        self.assertTrue(prices.matches("phone case", "iPhone Case 15"))
        self.assertFalse(prices.matches("phone case", "Phone case holder"))
        self.assertTrue(prices.matches("phone case holder", "Phone case holder"))
        self.assertTrue(prices.matches("yoga mat 3-pack", "Yoga mat", {"quantity":3}))
        self.assertFalse(prices.matches("LED strip light", "Connector for LED strip lights"))

    def test_multiple_offers_for_one_item_keep_its_lowest_matching_price(self):
        raw = [listing("Yoga mat 3-pack", 9, 1), listing("Yoga mat 3-pack", 6, 1),
               listing("Yoga mat 1-pack", 3, 1), listing("Yoga mat 3-pack", 12, 2)]
        rows = prices.listings("Yoga mat 3-pack", raw, "time")
        self.assertEqual([(row["price"], row["packQuantity"]) for row in rows], [(6, 3), (12, 3)])

    def test_late_response_cannot_restore_an_offer_after_a_refresh(self):
        started, release = threading.Event(), threading.Event()
        def lookup(query, *, timeout):
            if not started.is_set():
                started.set()
                release.wait(2)
                return outcome([listing("Yoga Mat", 1, 1)])
            return outcome([listing("Yoga Mat", 3, 1)])
        with patch.object(affiliate_price_search, "search_aliexpress", side_effect=lookup):
            early = prices.POOL.submit(prices.source_result, "aliexpress", "yoga mat", False)
            self.assertTrue(started.wait(2))
            fresh = prices.source_result("aliexpress", "yoga mat", True)
            release.set()
            self.assertEqual(early.result(timeout=2)["listings"][0]["price"], 1)
            hit = prices.source_result("aliexpress", "yoga mat", False)
            self.assertEqual(hit["listings"], fresh["listings"])
            self.assertEqual(hit["listings"][0]["price"], 3)

    def test_comparable_median_and_missing_prices(self):
        supplier = listing("Acme V8 yoga mat 2 pack", 8, 1)
        offers = [listing(supplier["title"], p, p) for p in (20,30)] + [listing("Acme V8 Yoga Mat 5 pack", 90, 3)]
        with patch.object(affiliate_price_search, "search_aliexpress", return_value=outcome([supplier])), \
             patch.object(competitor_price_search, "search_competitor", side_effect=lambda src, q, timeout:
                 outcome(offers) if src == "shopify" else {"status":"key missing", "reason":"Missing keys", "rows":[]}):
            result = prices.search_prices("yoga mat")
        shop, amazon = result["competitors"][:2]
        self.assertEqual((shop["count"], shop["lowest"], shop["median"], shop["priceGapMedian"], shop["priceGap"]), (3,20,30,25,17))
        self.assertEqual(shop["gapCount"], 2)
        self.assertIsNone(amazon["median"])
        self.assertEqual(amazon["status"], "key missing")
        self.assertNotIn("profit", shop)

    def test_failures_keep_reason_and_fallback_links(self):
        with patch.object(affiliate_price_search, "search_aliexpress", return_value={"status":"key missing", "reason":"Missing A", "rows":[]}), \
             patch.object(competitor_price_search, "search_competitor", side_effect=TimeoutError), \
             patch.object(prices, "fallback_links", return_value=[{"title":"Item", "url":"https://www.aliexpress.us/item/123456789.html"}]):
            result = prices.search_prices("phone case", refresh=True)
        self.assertEqual(result["supplier"]["status"], "key missing")
        self.assertNotIn("Missing A", result["supplier"]["reason"])
        self.assertEqual(result["supplier"]["linkStatus"], "results")
        self.assertEqual(len(result["supplier"]["links"]), 1)
        self.assertTrue(all(row["status"] == "error" and row["searchUrl"] for row in result["competitors"]))

    def test_product_discovery_starts_before_competitor_lookup_finishes(self):
        discovered = threading.Event()
        link = {"title": "Acme makeup wipes, 24 count", "url": "https://www.aliexpress.us/item/123456789.html"}

        def product_links(query, refresh):
            self.assertEqual((query, refresh), ("makeup wipes", True))
            discovered.set()
            return [link]

        def competitor(source, query, timeout):
            if source == "shopify" and discovered.wait(2):
                return outcome([listing("Acme makeup wipes, 24 count", 2, 1)])
            return outcome([])

        with patch.object(affiliate_price_search, "search_aliexpress", return_value={"status":"key missing"}), \
             patch.object(prices, "fallback_links", side_effect=product_links), \
             patch.object(competitor_price_search, "search_competitor", side_effect=competitor):
            result = prices.search_prices("makeup wipes", refresh=True)
        self.assertEqual(result["supplier"]["links"], [link])
        self.assertEqual(result["supplier"]["lowestPriceSearchUrl"],
                         "https://www.aliexpress.us/w/wholesale-makeup-wipes.html?g=y&SearchText=makeup+wipes&sortType=price_asc")
        self.assertEqual(result["supplier"]["listings"], [])
        self.assertEqual(result["competitors"][0]["lowest"], 2)
        self.assertIsNone(result["competitors"][0]["priceGap"])
        self.assertEqual(result["competitors"][0]["listings"][0]["supplierSearchUrl"],
                         "https://www.aliexpress.us/w/wholesale-Acme-makeup-wipes-24-count.html")

    def test_retail_link_uses_public_variant_and_brand_without_claiming_supplier_price(self):
        url = prices.retail_supplier_search({"title":"Yoga mat · Blue", "brand":"Acme"})
        self.assertEqual(url, "https://www.aliexpress.us/w/wholesale-Acme-Yoga-mat-Blue.html")
        self.assertIsNone(prices.retail_supplier_search({"title":"Yoga mat seller@example.com"}))
        self.assertIn("1-inch-Yoga-Mat", prices.retail_supplier_search({"title":'Solana 1" Yoga Mat'}))
        self.assertIsNone(prices.aliexpress_offers.search_url("buyer@example.com", "CN_US", lowest_first=True))

    def test_lookup_error_preserves_price_connection_state_and_shopify_results(self):
        with patch.object(affiliate_price_search, "search_aliexpress", return_value={"status":"key missing"}), \
             patch.object(prices, "fallback_links", side_effect=prices.SourceError("network")), \
             patch.object(competitor_price_search, "search_competitor", return_value=outcome([])):
            result = prices.search_prices("yoga mat", refresh=True)
        self.assertEqual(result["supplier"]["status"], "key missing")
        self.assertEqual(result["supplier"]["linkStatus"], "error")
        self.assertTrue(result["supplier"]["searchUrl"].startswith("https://www.aliexpress.us/"))
