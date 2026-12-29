import copy
import unittest
from unittest.mock import patch

import manufacturer_search as sourcing


class ManufacturerSearchTests(unittest.TestCase):
    def test_public_sku_indexes_can_find_translated_pages_but_never_price_them(self):
        for market,code in (("Alibaba","1600123456789"),("AliExpress","12000012345678911")):
            batch=f'"{market}" ("{code}") -site:alibaba.com'
            hits=[{"title":"Model family","url":"https://maker.example/alpha-kit",
                   "excerpt":"Catalog "+code+" · DDP USD 19.00"},
                  {"title":"Série X","url":"https://seller.example/alpha_"+code},
                  {"title":"Model family","url":"https://wrong.example/unit-x","excerpt":code+"4"},
                  {"title":"Model family","url":"https://maker.example/reviews/alpha","excerpt":code},
                  {"title":"Other","url":"https://www.alibaba.com/product-detail/Alpha_"+code+".html"},
                  {"title":"Model family","url":"https://maker.example/tips-"+code,"excerpt":"Tips only"}]
            with patch.dict(sourcing.os.environ,AISSISTLY_SEARXNG_URL="http://localhost"), \
                 patch.object(sourcing,"discover",return_value=hits) as index:
                rows=sourcing.indexed_factory_pages("Alpha X-901",sourcing.time.monotonic()+4,
                                                    catalog_terms=batch,identity_only=True)
            self.assertEqual([r["url"] for r in rows],[r["url"] for r in hits[:2]])
            self.assertTrue(index.call_args.kwargs["include_excerpt"])
            self.assertTrue(all("price" not in r and "excerpt" not in r for r in rows))

    def test_store_lookup_does_not_require_delivery_words_to_be_indexed(self):
        term="Example TM-123A-B US plug"
        def index(query,*args,**kwargs):
            if query=='"Example TM-123" official store':
                return [{"title":"Example TM-123 portable device","url":"https://maker.example/products/tm-123"}]
            return []
        with patch.dict(sourcing.os.environ,AISSISTLY_SEARXNG_URL="http://localhost",AISSISTLY_OFFLINE="0"), \
             patch.object(sourcing,"discover",side_effect=index) as search, \
             patch.object(sourcing,"read_factory_page",return_value=([],[])) as reader:
            data=sourcing.search_alternatives(term,postal_code="97201",refresh=True)
        self.assertEqual(search.call_count,4)
        self.assertTrue(all("97201" not in c.args[0] for c in search.call_args_list))
        self.assertEqual(reader.call_args.args[:2],(term,"https://maker.example/products/tm-123"))
        self.assertFalse(data["delivery"]["matches"])
        self.assertFalse(data["offers"])

    def test_name_and_terms_find_structured_sku_even_when_index_has_no_ids(self):
        from test_ali_dispatch import DDP, SELECTED, refs
        from test_manufacturer_public import NAME, PAGE, MAKER
        item,sku=SELECTED.split("?sku_id=")
        card={"sourceMethod":"Omkar","comparisonOnly":True,"discoveryOnly":True,
              "listingId":item.split("/")[-1].split(".")[0],"url":item,"skus":[sku],
              "store":MAKER["name"],"postalCode":"97201","notes":"Buyer note"}
        matched,=refs(DDP,offer_changes={"url":SELECTED})
        def index(query,*args,**kwargs):
            return [{"url":PAGE,"title":"Lumen Ceramic Mug"}] if '"DDP"' in query else []
        with patch.dict(sourcing.os.environ,AISSISTLY_SEARXNG_URL="https://example.org",AISSISTLY_OFFLINE="0"), \
             patch.object(sourcing,"discover",side_effect=index) as search, \
             patch.object(sourcing,"read_factory_page",return_value=([],[],[
                 {**matched,"url":item},{**matched,"url":SELECTED+"1"},
                 {**matched,"manufacturer":"Other Store"},matched])) as reader:
            found,stats=sourcing.linked_ali_pages(NAME,[card],sourcing.time.monotonic()+4)
        self.assertEqual(found,[matched])
        self.assertTrue(stats["termsSearchCompleted"])
        self.assertEqual(reader.call_count,1)
        self.assertEqual(search.call_count,3)
        for call in search.call_args_list:
            self.assertNotIn("97201",call.args[0])
            self.assertNotIn("Buyer note",call.args[0])

    def test_unresolved_listing_search_uses_only_public_sku_and_binds_the_exact_declaration(self):
        from test_ali_dispatch import ITEM, DDP, refs
        from test_manufacturer_public import NAME, PAGE, MAKER
        sku="12000012345678901"
        item=ITEM.split("?")[0]
        card={"sourceMethod":"Omkar","comparisonOnly":True,"discoveryOnly":True,
              "listingId":item.split("/")[-1].split(".")[0],"url":item,"skus":[sku],
              "store":MAKER["name"],"postalCode":"97201","notes":"Buyer note","price":10}
        matched,=refs(DDP,offer_changes={"url":item+"?sku_id="+sku})
        bad=[{**matched,"url":item},{**matched,"url":item+"?sku_id="+sku+"2"},
             {**matched,"manufacturer":"Other Store"}]
        other="https://other.example/products/mug"
        def index(query,*args,**kwargs):
            if sku in query:
                return [{"url":other,"title":"Lumen Ceramic Mug"},
                        {"url":PAGE,"title":"Lumen Ceramic Mug"}]
            return [{"url":other,"title":"Lumen Ceramic Mug"}]
        def page(name,url,deadline):
            return ([],[],[matched,*bad] if url==PAGE else bad)
        with patch.dict(sourcing.os.environ,AISSISTLY_SEARXNG_URL="https://example.org",AISSISTLY_OFFLINE="0"), \
             patch.object(sourcing,"discover",side_effect=index) as search, \
             patch.object(sourcing,"read_factory_page",side_effect=page) as reader:
            found,stats=sourcing.linked_ali_pages(NAME,[card,card],sourcing.time.monotonic()+4)
            self.assertEqual(found,[matched])
            self.assertEqual(stats["skuIdsSearched"],1)
            self.assertEqual(stats["skuSearchesCompleted"],1)
            self.assertEqual(reader.call_count,2)
            self.assertEqual(search.call_count,2)
            self.assertEqual(search.call_args.args[0],
                f'"AliExpress" ("{sku}") -site:aliexpress.us -site:aliexpress.com')
            self.assertEqual(search.call_args.kwargs["marketplace_index"],"bing,yahoo")

    def test_variant_recovery_respects_shared_limits_and_reports_failed_extra_search(self):
        cards=[{"sourceMethod":"Omkar","comparisonOnly":True,"discoveryOnly":True,
                "listingId":f"32568012345678{i:02d}","store":f"Store {i}",
                "url":f"https://www.aliexpress.us/item/32568012345678{i:02d}.html",
                "skus":[f"120000123456789{i:02d}"]} for i in range(25)]
        def index(*args,**kwargs):
            if kwargs.get("identity_only"):
                raise sourcing.SourceError("offline")
            return [{"url":f"https://site{i}.example/products/tool"} for i in range(8)]
        with patch.dict(sourcing.os.environ,AISSISTLY_SEARXNG_URL="https://example.org",AISSISTLY_OFFLINE="0"), \
             patch.object(sourcing,"indexed_factory_pages",side_effect=index) as search, \
             patch.object(sourcing,"read_factory_page",return_value=([],[],[])) as reader:
            found,stats=sourcing.linked_ali_pages("tool",cards,sourcing.time.monotonic()+4)
            self.assertFalse(found)
            self.assertEqual(reader.call_count,6)
            self.assertEqual(search.call_count,7)
            self.assertEqual(stats["skuSearchesCompleted"],0)
            self.assertEqual(stats["skuIdsSearched"],12)
            self.assertEqual(stats["itemIdsSearched"],20)
            self.assertEqual(stats["itemSearchesCompleted"],4)

    def test_omkar_supplier_lookup_filters_sibling_skus_and_binds_published_delivery(self):
        from ali_sourcing import classify
        from test_ali_dispatch import ITEM, DDP, refs, STAMP
        from test_manufacturer_public import NAME, PAGE, MAKER

        item = ITEM.split("?")[0]
        number = item.split("/")[-1].split(".")[0]
        sku = "12000012345678901"
        card={"sourceMethod":"Omkar","comparisonOnly":True,"discoveryOnly":True,"listingId":number,
              "url":item,"skus":[sku],"store":MAKER["name"]}
        matched,=refs(DDP,offer_changes={"url":item+"?sku_id="+sku})
        wrong=[{**matched,"url":item},{**matched,"url":item+"?sku_id="+sku+"1"},
               {**matched,"url":item+"?sku_id="+sku+"&size=small"},
               {**matched,"manufacturer":"Other Store"}]
        until=sourcing.time.monotonic()+4
        with patch.dict(sourcing.os.environ,{"AISSISTLY_SEARXNG_URL":"https://example.org","AISSISTLY_OFFLINE":"0"}), \
             patch.object(sourcing,"indexed_factory_pages",return_value=[{"url":PAGE}]) as index, \
             patch.object(sourcing,"read_factory_page",return_value=([],[],[matched,*wrong])):
            # A previously checked page on this seller's site must not
            # suppress the distinct offer containing the exact SKU.
            found,stats=sourcing.linked_ali_pages(NAME,[card],until,["https://maker.example/products/other"])
            self.assertEqual(found,[matched])
            self.assertEqual(stats["itemIdsSearched"],1)
            self.assertIn(number,index.call_args.kwargs["catalog_terms"])
            self.assertNotIn(sku,str(index.call_args))
            self.assertNotIn(MAKER["name"],str(index.call_args))
            offer,=classify({},found,"97201",500,STAMP)["offers"]
            self.assertEqual((offer["total"],offer["sku"],offer["shippingPostalCode"]),(937.5,sku,"97201"))
            self.assertTrue(offer["publishedDelivery"] and offer["dutyIncluded"])
            self.assertFalse(classify({},found,"97202",500,STAMP)["offers"])
            for changes in ({"discoveryOnly":False},{"skus":[]},{"skus":[sku+"bad"]},{"store":""},
                            {"url":item+"?invalid"}):
                self.assertEqual(sourcing.linked_ali_pages(NAME,[{**card,**changes}],until)[1]["itemIdsSearched"],0)
            index.assert_called_once()

    def test_public_delivery_search_requires_real_ali_item_id_on_seller_page(self):
        card={"sourceMethod":"OneFindMe","comparisonOnly":True,"listingId":"3256812556777481",
              "url":"https://www.aliexpress.us/item/3256812556777481.html","seller":"Private note"}
        matched={"url":card["url"]+"?sku_id=12345"}
        wrong={"url":"https://www.aliexpress.us/item/3256812556777482.html"}
        page="https://supplier.example/products/keyboards"
        results=[{"url":page},{"url":card["url"]},{"url":"https://checked.example/products/keyboards"}]
        until=sourcing.time.monotonic()+4
        with patch.dict(sourcing.os.environ,{"AISSISTLY_SEARXNG_URL":"https://example.org","AISSISTLY_OFFLINE":"0"}), \
             patch.object(sourcing,"indexed_factory_pages",return_value=results) as index, \
             patch.object(sourcing,"read_factory_page",return_value=([],[],[matched,wrong])) as reader:
            refs,stats=sourcing.linked_ali_pages("mechanical keyboards",[card,card,{**card,"listingId":"bad"}],
                                               until,["https://checked.example/products/keyboards?utm_source=ad"])
            self.assertEqual(refs,[matched])
            self.assertEqual(stats,{"itemIdsSearched":1,"itemSearchesCompleted":1,"linkedPagesAttempted":1})
            self.assertIn(card["listingId"],index.call_args.kwargs["catalog_terms"])
            self.assertNotIn("Private note",str(index.call_args))
            reader.assert_called_once_with("mechanical keyboards",page,until)
            for invalid in ({**card,"url":wrong["url"]},{**card,"sourceMethod":"unknown"}):
                self.assertFalse(sourcing.linked_ali_pages("keyboards",[invalid],until)[0])
            index.assert_called_once()

    def test_linked_pages_limit_by_site_and_prefer_distinct_sellers(self):
        card={"sourceMethod":"OneFindMe","comparisonOnly":True,"listingId":"3256812556777481",
              "url":"https://www.aliexpress.us/item/3256812556777481.html"}
        a="https://a.example/products/"
        b="https://b.example/products/"
        c="https://c.example/products/"
        d="https://d.example/products/"
        urls=[a+"one",a+"one?utm_source=ad",a+"one#anchor",a+"two",a+"three",
              "https://www.a.example/products/four",b+"one",b+"two",c+"one",d+"one"]
        with patch.dict(sourcing.os.environ,{"AISSISTLY_SEARXNG_URL":"https://example.org","AISSISTLY_OFFLINE":"0"}), \
             patch.object(sourcing,"indexed_factory_pages") as index, \
             patch.object(sourcing,"read_factory_page",return_value=([],[],[])) as read:
            def check(pages,expected,visited=()):
                read.reset_mock()
                index.return_value=[{"url":url} for url in pages]
                _,stats=sourcing.linked_ali_pages("keyboards",[card],sourcing.time.monotonic()+4,visited)
                self.assertEqual(stats["linkedPagesAttempted"],len(expected))
                self.assertCountEqual([call.args[1] for call in read.call_args_list],expected)
            check(urls,[a+"one",b+"one",c+"one",d+"one"])
            check(urls[:6],[a+"one",a+"two"])
            check(urls[:6],[a+"two"],[a+"one",a+"one?utm_source=ad"])
            check(urls[:6],[],[a+"one",a+"two"])
            check(urls[:6],[],["https://www.a.example/products/prev",a+"one"])

    def test_independent_store_discovery_checks_the_catalog_not_the_search_snippet(self):
        page = "https://maker.example/products/sensor"
        target = "https://www.aliexpress.com/item/1005000000000003.html"
        def discover(query, *args, **kwargs):
            if '"AliExpress"' not in query:
                return []
            return [{"url":page,"title":"China manufacturer humidity sensor"},
                    {"url":target,"title":"China manufacturer humidity sensor"}]
        with patch.object(sourcing,"discover",side_effect=discover), \
             patch.object(sourcing,"read_factory_page",return_value=([],[],[])) as read, \
             patch.object(sourcing,"wholesale_offers",return_value=[]), \
             patch.object(sourcing,"supplier_links",return_value=[]):
            result=sourcing.search_manufacturers("humidity sensor",refresh=True)
        self.assertEqual([call.args[1] for call in read.call_args_list],[page])
        self.assertEqual(result["leads"][0]["manufacturerStatus"],"factory-unconfirmed")
        self.assertFalse(result.get("aliexpressReferences"))

    def test_filters_finished_goods_and_marketplace_hosts(self):
        self.assertTrue(sourcing.matches_finished_product("ceramic mugs", "China 12 oz Ceramic Coffee Mugs"))
        self.assertFalse(sourcing.matches_finished_product("ceramic mugs", "Ceramic Mugs Production Machine"))
        self.assertFalse(sourcing.matches_finished_product("packing cubes", "Bouillon Cubes Packing Machine"))
        self.assertFalse(sourcing.matches_finished_product("makeup wipes", "Makeup Wipes Empty Container"))
        self.assertTrue(sourcing.matches_finished_product("makeup remover wipes", "25 Count Makeup Removal Wipes"))
        self.assertFalse(sourcing.direct_product_url("https://x.en.made-in-china.com/product/A/Mugs.html"))
        self.assertFalse(sourcing.direct_product_url("https://www.alibaba.com/product/packing-cubes.html"))
        self.assertTrue(sourcing.direct_product_url("https://maker.example/catalog/ceramic-mugs"))

    def test_ranks_only_an_applicable_explicit_tier(self):
        base = {"currency":"USD","unit":"bag","packQuantity":25,"tierMaxQuantity":2000,
                "manufacturerStatus":"manufacturer-declared","url":"https://maker.example/item"}
        rows = [sourcing.single_tier({**base,"price":p,"tierMinQuantity":q}, 1000)
                for p,q in [(0.28,500),(0.20,1000),(0.11,1500)]]
        self.assertEqual([row["price"] for row in sorted(rows,key=sourcing.offer_order)], [0.20,0.28,0.11])
        self.assertEqual([row["appliesToQuantity"] for row in rows], [True,True,False])
        self.assertIsNone(sourcing.single_tier({**base,"price":"$0.14–$0.16"}, 1000))
        below_minimum = sourcing.single_tier({**base,"price":0.15,"minOrderQuantity":1500,
                                              "tierMinQuantity":500}, 1000)
        self.assertFalse(below_minimum["appliesToQuantity"])

    def test_source_failure_retains_the_exact_listing_leads(self):
        link = {"url":"https://mugs.en.made-in-china.com/product/A/Ceramic-Mugs.html",
                "title":"Ceramic Mugs", "platform":"Made-in-China"}
        with patch.object(sourcing,"indexed_factory_pages",return_value=[]), \
             patch.object(sourcing,"read_factory_page",return_value=([], [])), \
             patch.object(sourcing,"wholesale_offers",side_effect=sourcing.SourceError("unavailable")), \
             patch.object(sourcing,"supplier_links",return_value=[link]):
            outcome = sourcing.search_manufacturers("ceramic mugs",refresh=True)
        self.assertEqual(outcome["offers"], [])
        self.assertEqual(outcome["leads"], [{**link,"manufacturerStatus":"factory-unconfirmed"}])

    def test_follows_second_factory_source_when_first_has_no_price(self):
        first = {"url":"https://one.example/products/votive", "title":"Glass Votive", "platform":"one.example"}
        second = {"url":"https://two.example/products/votive", "title":"Glass Votive", "platform":"two.example"}
        quote = {**second, "supplier":"Maker Two", "price":1.21, "currency":"USD", "minOrderQuantity":10,
                 "unit":"piece", "manufacturerStatus":"manufacturer-declared"}
        with patch.object(sourcing,"indexed_factory_pages",side_effect=lambda *a, **k: [second if k else first]), \
             patch.object(sourcing,"read_factory_page",side_effect=lambda _,url,__:
                          ([quote], []) if url == second["url"] else ([], [])), \
             patch.object(sourcing,"wholesale_offers",return_value=[]), \
             patch.object(sourcing,"supplier_links",return_value=[]):
            outcome = sourcing.search_manufacturers("glass votives",quantity=10,postal_code="97201",refresh=True)
        self.assertEqual([(offer["price"], offer["appliesToQuantity"]) for offer in outcome["offers"]], [(1.21,True)])
        self.assertEqual(outcome["delivery"]["postalCode"], "97201")
        self.assertEqual(outcome["delivery"]["matches"], [])

    def test_restricted_manufacturer_is_a_variant_link_only(self):
        links = sourcing.official_references("FNIRSI HS-02A kit with 6 tips")
        only, = links
        self.assertTrue(only["url"].endswith("45192934785242"))
        self.assertEqual(only["status"], "link-only")
        self.assertNotIn("price", only)
        self.assertEqual(sourcing.official_references("FNIRSI HS-02B kit"), [])


class AlternativeManufacturerTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(sourcing.os.environ, {"AISSISTLY_OFFLINE":"0"}))
        self.enterContext(patch.object(sourcing, "CACHE", sourcing.OrderedDict()))

    def test_implicit_quantity_compares_individual_items_separately_from_factory_minimums(self):
        from test_manufacturer_public import NAME, PAGE, PRODUCT, markup

        def scan(url, name, **options):
            options["on_page"](url, markup(product))
            return {"pages":[{"url":url, "checkedAt":sourcing.now(), "kind":"product"}]}

        product = copy.deepcopy(PRODUCT)
        offer = product["offers"]
        del offer["eligibleQuantity"]
        offer["shippingDetails"] = {
            "@type":"OfferShippingDetails", "orderQuantity":1, "shippingTerms":"DDP",
            "shippingOrigin":{"addressCountry":"CN"},
            "shippingDestination":{"addressCountry":"US", "postalCode":"97201"},
            "shippingRate":{"currency":"USD", "value":"2.50"},
            "description":"All import duties, taxes and customs clearance fees are included.",
            "purchaseTax":{"currency":"USD", "value":"0"}}
        with patch.object(sourcing, "indexed_factory_pages", return_value=[{"url":PAGE, "title":"Ceramic mugs"}]), \
             patch.object(sourcing, "wholesale_offers", return_value=[]), \
             patch.object(sourcing, "supplier_links", return_value=[]), \
             patch("manufacturer_price_guides.CATALOG_SEEDS", ()), \
             patch("manufacturer_price_guides.scan_site", side_effect=scan):
            def search(**kwargs):
                return sourcing.search_manufacturers(NAME, postal_code="97201", refresh=True, **kwargs)
            result = search()
            self.assertEqual(result["delivery"]["mode"], "minimum-order")
            self.assertFalse(result["delivery"]["matches"])
            self.assertEqual(result["singleDelivery"]["lowest"]["totalAmount"], "4.35")
            self.assertFalse(result["offers"][0]["appliesToQuantity"])
            self.assertNotIn("singleDelivery", search(quantity=1))
            offer["eligibleQuantity"] = {"minValue":1, "maxValue":1000, "unitCode":"H87"}
            self.assertEqual(search()["singleDelivery"]["lowest"]["totalAmount"], "4.35")
            offer["eligibleQuantity"]["minValue"] = 500
            self.assertFalse(search()["singleDelivery"]["matches"])
            offer["shippingDetails"]["orderQuantity"] = 500
            bulk = search()
            self.assertEqual(bulk["delivery"]["lowest"]["totalAmount"], "927.50")
            self.assertFalse(bulk["singleDelivery"]["matches"])

    def test_new_queries_use_the_catalog_price_and_verify_delivery_at_requested_quantity(self):
        from test_manufacturer_public import NAME, PAGE, PRODUCT, markup

        product = copy.deepcopy(PRODUCT)
        product["offers"].update(eligibleQuantity={"value":500, "unitCode":"H87"}, minOrderQuantity=500,
            shippingDetails={"@type":"OfferShippingDetails", "orderQuantity":500, "shippingTerms":"DDP",
                             "shippingOrigin":{"addressCountry":"CN"},
                             "shippingDestination":{"addressCountry":"US", "postalCode":"97201"},
                             "shippingRate":{"currency":"USD", "value":"12.50"},
                             "description":"All import duties, taxes and customs clearance fees are included.",
                             "purchaseTax":{"currency":"USD", "value":"0"}})
        def scan(url, name, **options):
            self.assertEqual((url, name, options["max_pages"]), (PAGE, NAME, 1))
            options["on_page"](url, markup(product))
            return {"pages":[{"url":url, "checkedAt":sourcing.now(), "kind":"product"}]}

        rows = [{"title":"Ceramic mugs factory $0.01", "url":PAGE},
                {"title":"Ceramic mugs machine", "url":"https://machine.example/products/ceramic"},
                {"title":"Ceramic mugs", "url":"https://www.aliexpress.com/item/1234567891.html"}]
        with patch.object(sourcing, "discover", return_value=rows) as index, \
             patch("manufacturer_price_guides.scan_site", side_effect=scan) as reader:
            result = sourcing.search_alternatives(NAME, quantity=500, postal_code="97201")
            self.assertEqual(index.call_count, 4)
            self.assertEqual((result["searchesCompleted"], result["searchesAttempted"]), (4,4))
            self.assertTrue(all("97201" not in call.args[0] and NAME in call.args[0] for call in index.call_args_list))
            self.assertTrue(any('"AliExpress"' in call.args[0] for call in index.call_args_list))
            self.assertEqual(reader.call_count, 1)
            self.assertEqual(result["delivery"]["matches"][0]["totalAmount"], "937.50")
            self.assertEqual(result["offers"][0]["minOrderQuantity"], 500)
            self.assertEqual(result["directPricing"]["offers"][0]["priceLow"], "1.85")
            self.assertEqual(result["directPricing"]["offers"][0]["url"], PAGE)
            self.assertIs(result, sourcing.search_alternatives(NAME, quantity=500, postal_code="97201"))
            self.assertFalse(sourcing.search_alternatives(NAME, quantity=500, postal_code="10001")["delivery"]["matches"])
            one = sourcing.search_alternatives(NAME, postal_code="97201")
            self.assertFalse(one["delivery"]["matches"])
            self.assertFalse(one["directPricing"]["offers"])
            self.assertFalse(one["offers"][0]["appliesToQuantity"])
            sourcing.search_alternatives(NAME, quantity=500, postal_code="97201", refresh=True)
            self.assertEqual(reader.call_count, 4)

    def test_missing_or_unverified_pages_do_not_become_prices(self):
        def discover(query, *args, **kwargs):
            if "DDP" in query:
                raise sourcing.SourceError("timeout")
            return [{"url":"https://maker.example/products/packing-cubes", "title":"Packing Cubes $0.05"},
                    {"url":"https://machine.example/products/packing", "title":"Bouillon Cubes Packing Machine"}]
        with patch.object(sourcing, "discover", side_effect=discover), \
             patch.object(sourcing, "read_factory_page", side_effect=sourcing.SourceError("blocked")):
            outcome = sourcing.search_alternatives("packing cubes", postal_code="97201")
        self.assertEqual((outcome["searchesCompleted"], outcome["searchesAttempted"]), (3,4))
        self.assertEqual(len(outcome["leads"]), 1)
        self.assertFalse(outcome["offers"])
        self.assertFalse(outcome["delivery"]["matches"])

    def test_reads_are_bounded_and_prioritize_different_new_publishers(self):
        known = "https://old.example/products/camera"
        sourcing.CACHE[("camera",1,None)] = (sourcing.time.monotonic()+60, {"offers":[{"url":known}]})
        def discover(query, *args, **kwargs):
            host = "a" if "AliExpress" in query else "b" if "DDP" in query else "c"
            return [{"url":known, "title":"Camera"}, *[
                {"url":f"https://{host}.example/products/camera-{i}", "title":"Camera"} for i in range(4)]]
        with patch.object(sourcing, "discover", side_effect=discover), \
             patch.object(sourcing, "read_factory_page", return_value=([], [])) as read:
            result = sourcing.search_alternatives("camera")
            self.assertEqual(read.call_count, 8)
            self.assertEqual(result["pagesAttempted"], 8)
            self.assertEqual({sourcing.urlsplit(call.args[1]).hostname for call in read.call_args_list},
                             {"a.example","b.example","c.example"})

    def test_offline_and_exhausted_deadline_skip_the_network(self):
        with patch.object(sourcing, "discover") as index:
            with patch.dict(sourcing.os.environ, {"AISSISTLY_OFFLINE":"yes"}):
                self.assertEqual(sourcing.search_alternatives("packing cubes")["status"], "offline")
            self.assertEqual(sourcing.search_alternatives("packing cubes", seconds=0)["pagesAttempted"], 0)
            index.assert_not_called()

    def test_failed_searches_are_not_counted_as_successful_no_matches(self):
        with patch.dict(sourcing.os.environ, AISSISTLY_SEARXNG_URL=""), \
             patch.object(sourcing, "discover", side_effect=TimeoutError("deadline")) as index:
            outcome = sourcing.search_alternatives("packing cubes")
            self.assertEqual((outcome["searchesCompleted"], outcome["searchesAttempted"]), (0,4))
            self.assertTrue(any("low MOQ in stock" in call.args[0] for call in index.call_args_list))

    def test_outage_uses_another_free_index_and_cannot_poison_next_lookup(self):
        site = "https://maker.example/products/ceramic-mugs"
        def find(q, language, **options):
            if options.get("marketplace_index") != "bing,yahoo":
                raise TimeoutError()
            self.assertTrue(q.startswith('"ceramic mugs" '))
            return [{"title":"Ceramic mug manufacturer", "url":site}]
        with patch.dict(sourcing.os.environ, AISSISTLY_SEARXNG_URL="http://127.0.0.1:8888"), \
             patch.object(sourcing, "discover", side_effect=TimeoutError()) as index, \
             patch.object(sourcing, "read_factory_page", return_value=([], [])) as read:
            self.assertEqual(sourcing.search_alternatives("ceramic mugs")["searchesCompleted"],0)
            index.side_effect=find
            result=sourcing.search_alternatives("ceramic mugs")
            self.assertEqual((result["searchesCompleted"],result["searchesAttempted"]),(1,5))
            self.assertEqual(read.call_args.args[1],site)

    def test_hosted_expansion_keeps_product_phrase_and_ignores_unrelated_hits(self):
        hits = [{"title":"Ticket prices", "url":"https://unrelated.example/products/tickets"},
                {"title":"Packing cubes manufacturer", "url":"https://factory.example/products/packing-cubes"}]
        with patch.dict(sourcing.os.environ, {"AISSISTLY_SEARXNG_URL":"http://127.0.0.1:8888"}), \
             patch.object(sourcing,"discover",return_value=hits) as index, \
             patch.object(sourcing,"read_factory_page",return_value=([], [])):
            found=sourcing.search_alternatives("packing cubes",refresh=True)
        self.assertEqual(found["pagesAttempted"],1)
        self.assertTrue(all(c.args[0].startswith('"packing cubes" ') and c.kwargs["marketplace_index"]=="yandex"
                            for c in index.call_args_list))

    def test_matching_maker_page_can_document_a_custom_minimum_without_a_price(self):
        from manufacturer_price_guides import price_guides
        page={"url":"https://maker.example/product/packing-cubes", "kind":"product","checkedAt":sourcing.now()}
        observed=[]
        html='<h1>OEM Packing Cubes</h1><li>Customized MOQ:300 PCS</li>'
        self.assertEqual(price_guides("packing cubes",page,html,checked_catalogs=observed),[])
        self.assertEqual(observed[0]["minimumNote"],"Customized MOQ:300 PCS")
        price_guides("ceramic mugs",page,html,checked_catalogs=observed)
        self.assertEqual(len(observed),1)
        price_guides("packing cubes",page,html+"<p>MOQ: 1 piece</p>",checked_catalogs=observed)
        self.assertNotIn("minimumNote",observed[-1])

    def test_secondary_catalog_paths_still_require_the_exact_model(self):
        wanted = "https://maker.example/goods/hs02a-kit"
        rows = [{"url":wanted, "title":"FNIRSI HS-02A kit"},
                {"url":"https://maker.example/p/hs02b-kit", "title":"FNIRSI HS-02B kit"},
                {"url":"https://maker.example/goods/hs02a", "title":"FNIRSI HS-02A"}]
        with patch.object(sourcing, "discover", return_value=rows), \
             patch.object(sourcing, "read_factory_page", return_value=([], [])) as read:
            sourcing.search_alternatives("FNIRSI HS-02A kit", refresh=True)
            self.assertEqual([call.args[1] for call in read.call_args_list], [wanted])
