import os
import time
import unittest
from threading import Event
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import alibaba_search as wholesale
import product_prices as prices
from sources import SourceError


class CatalogCoverage(unittest.TestCase):
    def test_every_english_category_is_searchable_without_private_extensions(self):
        from ali_seller_search import safe_catalog_label
        names = {r["label"] for r in prices.catalog_index().values()
                 if not r["id"].startswith(("se-","so-")) and len(r["label"])<=100}
        self.assertGreater(len(names),10000)
        missed = []
        for name in names:
            early = prices.initial_search({"query":name,"direction":"CN_US"}) or {}
            label = early.get("query","")
            if not label or not prices.safe_name(label) or not safe_catalog_label(label):
                missed.append(name)
        self.assertFalse(missed, sorted(missed)[:25])
        for data in ("Address Labels 123 Main St", "Zip Line Kits, zip code 97201", "Address Books, my password ABC123"):
            self.assertFalse(safe_catalog_label(data))
            self.assertIsNone(prices.initial_search({"query":data}))

    def test_product_identity_survives_routing_and_saved_turn(self):
        for prompt, expected in (
            ("12V LED strip, 5m", "12V LED strip 5m"),
            ("iPhone 15 Pro Max Case, Black", "iPhone 15 Pro Max Case Black"),
            ("wireless earbuds?", "wireless earbuds"), ("zip ties","zip ties"),
            ("zip lock bags", "zip lock bags"), ("Nitrile gloves XL","Nitrile gloves XL"),
            ("ceramic mugs on Alibaba.com", "ceramic mugs"), ("find me packing cubes on Alibaba", "packing cubes"),
            ("Search Alibaba.com for coffee grinders", "coffee grinders"),
            ("1,000ml water bottle","1000ml water bottle"), ("5,000 mAh power bank","5000 mAh power bank"),
            ("1,5L water bottle","1.5L water bottle"), ("makeup wipes, pack of 30","makeup wipes pack of 30"),
            ("USB C hub 7 in 1","USB C hub 7 in 1"), ("JBL Flip 6","JBL Flip 6"), ("socks","socks"),
            ("Owala FreeSip","Owala FreeSip"), ("USB-C to HDMI cable","USB-C to HDMI cable"),
        ):
            with self.subTest(prompt=prompt):
                early = prices.initial_search({"query":prompt,"direction":"CN_US"})
                self.assertEqual((early or {}).get("query"), expected)
                final = {"direction":"CN_US","kind":"general"}
                prices.attach_search(final,prompt)
                self.assertEqual(final["priceSearch"]["query"], expected)
        photo = {"direction":"CN_US","investmentContext":{"candidates":[{"name":"hiking boots"}],
                 "selected":0,"photoIdentification":{"searchBasis":"visual category"}}}
        prices.attach_search(photo,"")
        self.assertEqual(photo["priceSearch"]["query"],"hiking boots")
        self.assertIsNone(prices.initial_search({"image":"image","query":"hiking boots"}))

    def test_privacy_and_intent(self):
        from ali_seller_search import safe_catalog_label
        self.assertTrue(safe_catalog_label("USB-C to HDMI cable"))
        self.assertTrue(safe_catalog_label("zip ties"))
        self.assertFalse(safe_catalog_label("ship to Portland adapter"))
        self.assertFalse(safe_catalog_label("zip 97201"))
        for prompt in ("123 Main St, mug","123 Ocean Ave watch","Jane Doe, 123","API key ABC123",
                       "user token 123","tracking number A123","newest products","my account",
                       "check it","zip code 97201","compare these two","watch, customer@example.com"):
            self.assertIsNone(prices.initial_search({"query":prompt}),prompt)
        for flag in ("suppressDiscovery","trendRoundup","categoryShortlist","launchResearch"):
            report = {flag:True,"direction":"CN_US"}
            prices.attach_search(report,"coffee grinder")
            self.assertNotIn("priceSearch",report,flag)


class WholesaleDiscovery(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,AISSISTLY_SEARXNG_URL="http://test.invalid",AISSISTLY_OFFLINE="0"))
        self.enterContext(patch.object(wholesale,"_CACHE",wholesale.OrderedDict()))
        self.end = time.monotonic()+10

    def run_search(self, name, refresh=False):
        started = wholesale.start(name,refresh=refresh,deadline=self.end)
        return wholesale.finish(started,name,{},deadline=self.end)

    def test_titles_and_suppliers_are_links_only(self):
        base = "https://www.alibaba.com/product-detail/Coffee_"
        store = "https://wholesale.en.alibaba.com/"
        def search(q,*args,**opts):
            if "site:en.alibaba.com" in q:
                return [{"url":store,"title":"Company Overview - Example Supplier",
                         "excerpt":"Stainless steel electric coffee grinders. $3 MOQ 500."},
                        {"url":"https://bags.en.alibaba.com/","title":"Pouches","excerpt":"Case for coffee grinder"}]
            return [{"url":base+"123456.html?ref=123","title":"Electric coffee grinder"},
                    {"url":base+"123456.html","title":"Coffee grinder"},
                    {"url":base+"123457.html","title":"Coffee grinder replacement blades"},
                    {"url":base+"123458.html","title":"Ceramic mugs"},
                    {"url":base+"123459.html","title":"Coffee grinder USD 4.50"}]
        with patch.object(wholesale,"discover",side_effect=search) as lookup:
            data = self.run_search("coffee grinder")
            self.assertEqual(data["status"],"links")
            self.assertEqual([r["url"] for r in data["links"]],[base+"123456.html",store])
            self.assertTrue(all("price" not in r and "excerpt" not in r for r in data["links"]))
            self.assertLessEqual(lookup.call_count,3)
            self.assertEqual(parse_qs(urlsplit(data["searchUrl"]).query),{"SearchText":["coffee grinder"]})
            self.assertTrue(self.run_search("coffee grinder")["cached"])
            self.assertFalse(self.run_search("coffee grinder",True)["cached"])

    def test_family_listing_locates_a_sku_but_never_prices_it(self):
        def search(q,*args,**opts):
            if q!='"Example" "TM-123" Alibaba.com':
                return []
            return [{"url":"https://www.alibaba.com/product-detail/device_12345678.html","title":"Example TM-123 portable device"},
                    {"url":"https://www.alibaba.com/product-detail/other_12345679.html","title":"Example TM-123C"},
                    {"url":"https://www.alibaba.com/product-detail/case_12345680.html","title":"Case for Example TM-123"}]
        with patch.object(wholesale,"discover",side_effect=search):
            link,=self.run_search("Example TM-123A-B US plug")["links"]
            self.assertEqual(link["listingId"],"12345678")
            self.assertEqual(link["matchedTerm"],"Example TM-123")
            self.assertTrue(link["broader"])
            self.assertEqual(link["status"],"discovery-only")
            self.assertNotIn("price",link)

    def test_parts_disclaimer_wins_over_other_index_and_cached_lead(self):
        url="https://www.alibaba.com/product-detail/device_12345678.html"
        lead={"url":url,"title":"Example TM-123 portable device"}
        def search(q,*args,**opts):
            if "en.alibaba.com" in q:
                return []
            if opts.get("include_excerpt") and opts["marketplace_index"]=="yandex":
                return [dict(lead,excerpt="Tips only. The device is not included.")]
            return [lead]
        with patch.object(wholesale,"discover",side_effect=search):
            term="Example TM-123"
            for _ in range(2):
                data=wholesale.finish(wholesale.start(term,deadline=self.end),term,{"leads":[lead]},deadline=self.end)
                self.assertEqual(data["links"],[])
                self.assertNotIn("_excluded",data)

    def test_discovery_keeps_more_matched_ids_than_displayed_without_prices(self):
        def search(q,*args,**options):
            if "en.alibaba.com" in q:
                return []
            first=0 if options["marketplace_index"]=="yandex" else 8
            return [{"url":f"https://www.alibaba.com/product-detail/Device_{9100000+i}.html",
                     "title":"Ceramic mugs","price":.25} for i in range(first,first+12)]
        with patch.object(wholesale,"discover",side_effect=search):
            result=self.run_search("ceramic mugs")
            self.assertEqual(len(result["links"]),5)
            self.assertEqual(result["listingIds"],[str(9100000+i) for i in range(18)])
            self.assertEqual(result["discoveryChecks"]["listingsFound"],18)
            self.assertFalse(result["discoveryChecks"]["interrupted"])
            self.assertFalse(any("price" in r for r in result["links"]))
            self.assertEqual(result["listingIds"],self.run_search("ceramic mugs")["listingIds"])

    def test_partial_index_failure_preserves_independent_listing_matches(self):
        def search(q,*args,**options):
            if options["marketplace_index"]=="yandex":
                raise SourceError("interrupted")
            return [{"url":"https://www.alibaba.com/product-detail/Device_1234567.html","title":"Coffee grinder"},
                    {"url":"https://www.alibaba.com/product-detail/Device_1234568.html","title":"Coffee grinder replacement blades"}]
        with patch.object(wholesale,"discover",side_effect=search):
            result=self.run_search("coffee grinder")
        self.assertEqual(result["listingIds"],["1234567"])
        stats=result["discoveryChecks"]
        self.assertTrue(stats["interrupted"])
        self.assertEqual((stats["queriesCompleted"],stats["queriesAttempted"]),(1,3))

    def test_interrupted_model_lookup_retries_once_without_promoting_family_price(self):
        attempts=[]
        def search(q,*args,**options):
            if q!='"Example" "TM-123" Alibaba.com':
                return []
            attempts.append(q)
            if len(attempts)==1:
                raise SourceError("timed out")
            return [{"url":"https://www.alibaba.com/product-detail/Device_1234567.html",
                     "title":"Example TM-123 portable device","price":0.99}]
        with patch.object(wholesale,"discover",side_effect=search):
            result=self.run_search("Example TM-123A-B US plug")
        self.assertEqual(len(attempts),2)
        self.assertEqual(result["discoveryChecks"]["retries"],1)
        self.assertFalse(result["discoveryChecks"]["interrupted"])
        self.assertEqual(result["listingIds"],["1234567"])
        self.assertTrue(result["links"][0]["broader"])
        self.assertNotIn("price",result["links"][0])

    def test_outage_reopens_only_recent_ids_and_never_reuses_a_price(self):
        import tempfile
        import ali_reference_prices
        with tempfile.TemporaryDirectory() as tmp, patch.object(ali_reference_prices,"_IDENTITY_DB",
                os.path.join(tmp,"public.sqlite")), patch.object(wholesale.time,"time",return_value=100000) as clock:
            term="Example TM-123A-B US plug"
            url="https://www.alibaba.com/product-detail/Device_1234567.html"
            row={"url":url,"kind":"listing","title":"Example TM-123 portable device",
                 "price":1.99,"shipping":0,"dutyIncluded":True}
            wholesale._recent_links(term,{"1234567":row},False)
            self.assertEqual(wholesale._recent_links("other",{},True),0)
            self.assertEqual(wholesale._recent_links(term,{},False),0)
            found={}
            clock.return_value+=600
            self.assertEqual(wholesale._recent_links(term,found,True),1)
            self.assertEqual(found["1234567"]["url"],url)
            self.assertTrue(found["1234567"]["broader"])
            self.assertIn("previouslyIndexedAt",found["1234567"])
            self.assertFalse(found["1234567"].keys() & {"price","shipping","dutyIncluded"})
            clock.return_value=186401
            self.assertFalse(wholesale._recent_links(term,{},True))

    def test_only_known_product_paths_and_distinct_variants(self):
        for url in ("https://www.alibaba.com@fake.com/product-detail/cup_123456.html",
                    "https://store.en.alibaba.com.evil.com/","https://a.en.alibaba.com/login",
                    "https://user:pass@www.alibaba.com/product-detail/mug_123456.html",
                    "https://www.alibaba.com/trade/search?SearchText=cup","http://shop.en.alibaba.com/"):
            self.assertFalse(wholesale._link(url) or wholesale._store(url),url)
        with patch.object(wholesale,"discover",return_value=[
            {"url":"https://www.alibaba.com/product-detail/device_12345678.html","title":"Example TM-123B"},
            {"url":"https://www.alibaba.com/product-detail/device_12345679.html","title":"Case for Example TM-123A"}]):
            self.assertEqual(self.run_search("Example TM-123A")["links"],[])

    def test_supplier_catalog_scope_and_unrelated_tools(self):
        store = {"url":"https://parts.en.alibaba.com/","title":"Company Overview - Test Parts",
                 "excerpt":"Cable Ties. Plastic seal.Factory Manufacturing Pull Tite Tamper Seals, Zip Ties for Fire Extinguishers and Fire Safety Security Seal Metal Insert."}
        accessory = {"url":"https://tools.en.alibaba.com/","title":"Pliers - Test Factory",
                     "excerpt":"Sharp Precision Clipper Micro Shear Cable Zip Tie Wire Flush Cutter Plier"}
        with patch.object(wholesale,"discover",return_value=[store,accessory]):
            self.assertEqual([r["url"] for r in self.run_search("zip ties")["links"]],[store["url"]])
        lamp = {**store,"excerpt":"LED strip. Flexible lights and switches."}
        with patch.object(wholesale,"discover",return_value=[lamp]):
            result = self.run_search("12V LED strip 5m")
            self.assertEqual(len(result["links"]),1)
            self.assertTrue(result["links"][0]["broader"])
            self.assertEqual(result["links"][0]["matchedTerm"],"LED strip")
            self.assertIn("12V+LED+strip+5m",result["searchUrl"])

    def test_offline_interrupted_and_shared_work(self):
        with patch.dict(os.environ,AISSISTLY_OFFLINE="1"),patch.object(wholesale,"discover") as lookup:
            self.assertEqual(self.run_search("ceramic mugs")["status"],"search-only")
            lookup.assert_not_called()
        unblock = Event()
        def timeout(*args,**kwargs):
            unblock.wait(1)
            raise SourceError("index offline")
        with patch.object(wholesale,"discover",side_effect=timeout):
            pending = wholesale.start("ceramic mugs",deadline=self.end)
            again = wholesale.start("ceramic mugs",deadline=self.end)
            self.assertIs(pending[1],again[1])
            unblock.set()
            failed = wholesale.finish(pending,"ceramic mugs",{},deadline=self.end)
            self.assertEqual(failed["status"],"interrupted")
            self.assertEqual(failed["links"],[])
            self.assertIn("ceramic+mugs",failed["searchUrl"])
