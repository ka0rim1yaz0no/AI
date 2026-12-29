import os
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import competitor_price_search as prices
from sources import SourceHTTPError


def shop_document(*variants):
    product = {"title": "Phone Case", "variants": list(variants)}
    return {"result": {"structuredContent": {"products": [product]}}}


def shop_variant(number=123, cents=225, **extra):
    return {"id": f"gid://shopify/ProductVariant/{number}", "availability": {"available": True},
            "condition": ["new"], "price": {"currency": "USD", "amount": cents},
            "url": f"https://shop.example/products/case?variant={number}", **extra}


def shipping(*options):
    return {"type": "shipping", "availability": {"available": True}, "options": list(options)}


class CompetitorPriceSearchTests(unittest.TestCase):
    def test_deal_is_not_a_direct_quote_and_subscription_price_is_excluded(self):
        import product_prices
        product = {"title":"Example Mouse","variants":[
            shop_variant(1,99,url="https://www.pzdeals.com/products/mouse?variant=1"),
            shop_variant(2,85,description={"plain":"<b>Clip the coupon</b> and checkout with Subscribe &amp; Save!"})]}
        with patch("product_prices.retail_link_status") as check:
            raw = list(prices._shop_rows("Example Mouse",[product],None))
            rows = product_prices.listings("Example Mouse",raw,"2026-12-28")
            checked = product_prices.check_retail_leaders(rows, float("inf"))
            source = product_prices.competitor_summary({"name":"Shopify","status":"results","listings":checked},None)
        check.assert_not_called()
        ref, = source["catalogReferences"]
        self.assertEqual(ref["priceBasis"],"deal-reference")
        self.assertEqual(ref["price"],0.99)
        self.assertFalse(source["listings"])

    def test_seek_below_relevance_sample_preserves_exact_pack_and_destination(self):
        from product_prices import fetch_source
        first = shop_document(shop_variant(10, 1699, title="4 pack"))
        more = shop_document(shop_variant(11, 1050, title="4 pack"), shop_variant(12, 300, title="1 pack"))
        last = shop_document(shop_variant(13, 950, title="4 pack"))
        with patch.dict(prices.os.environ, {"AISSISTLY_OFFLINE":"0"}), patch.object(
                prices, "request_json", side_effect=[first,more,last]) as request:
            result = fetch_source("shopify","phone case 4 pack","10001")
        self.assertEqual([r["price"] for r in result["listings"]], [9.5,10.5,16.99])
        filters = [c.kwargs["body"]["params"]["arguments"]["catalog"]["filters"] for c in request.call_args_list]
        self.assertEqual([r.get("price") for r in filters], [None,{"max":1698},{"max":1049}])
        for f in filters:
            self.assertEqual(f["ships_to"]["postal_code"],"10001")
            self.assertEqual(f["condition"],["new"])
            self.assertTrue(f["available"])

    def test_lower_lookup_never_overwrites_a_conflict_or_discards_on_denial(self):
        from product_prices import fetch_source
        for second,expected in [(SourceHTTPError(429),[12]),(shop_document(shop_variant(5,500)),[])]:
            with patch.dict(prices.os.environ, {"AISSISTLY_OFFLINE":"0"}), patch.object(
                    prices,"request_json",side_effect=[shop_document(shop_variant(5,1200)),second]) as call:
                result = fetch_source("shopify","phone case")
            self.assertEqual(call.call_count,2)
            self.assertTrue(result["partial"])
            self.assertEqual([r["price"] for r in result["listings"]], expected)

    def test_selected_single_is_not_a_four_pack_and_test_stores_are_excluded(self):
        from product_prices import matches
        product = {"title":"Apple AirTag — Single or 4-Pack","variants":[
            shop_variant(1,3500,options=[{"name":"Pack quantity","label":"Single"}]),
            shop_variant(2,9900,options=[{"name":"Pack quantity","label":"4-Pack"}]),
            shop_variant(3,100,url="https://beta.example.org/products/test?variant=3")]}
        query = "Apple AirTag 4 pack"
        rows = list(prices._shop_rows(query,[product],None))
        self.assertEqual([r["quantity"] for r in rows],[1,4])
        self.assertEqual([r["price"] for r in rows if matches(query,r["title"],r)],[99])

    def test_sandisk_extreme_price_excludes_extreme_pro_even_at_same_capacity(self):
        from product_prices import matches
        base = "SanDisk Extreme 256GB microSDXC"
        pro = "SanDisk Extreme Pro 256GB microSDXC"
        options = [{"name": "Capacity", "label": "Capacity: 256GB"}]
        products = [
            {"title": "SanDisk Extreme Pro 256GB SDSQXCD-256G-GN6MA microSDXC Memory Card C10 U3 V30 A2 UHS-I",
             "variants": [shop_variant(123, 6985, options=options)]},
            {"title": "SanDisk Extreme 256GB SDSQXAV-256G-GN6MN microSDXC Memory Card C10 U3 V30 A2 UHS-I",
             "variants": [shop_variant(124, 7699, options=options)]},
        ]
        rows = list(prices._shop_rows(base, products, None))
        for query, expected in [(base, [76.99]), (pro, [69.85])]:
            self.assertEqual([r["price"] for r in rows if matches(query, r["title"], r)], expected)

    def test_multi_size_bottle_displays_bound_size_beside_color(self):
        from product_prices import matches
        query = "Hydro Flask 32 oz Wide Mouth"
        title = "Hydro Flask 32oz 40oz Wide Mouth Insulated Bottle Macaron colors"
        options = [{"name": "Color", "label": "Aurora"}, {"name": "Size", "label": "32oz"}]
        product = {"title": title, "variants": [shop_variant(123, 4599, options=options)]}
        row, = prices._shop_rows(query, [product], None)
        self.assertEqual(row["title"], title + " · Aurora, 32oz")
        self.assertEqual(row["selectedOption"], "Aurora, 32oz")
        self.assertTrue(matches(query, row["title"], row))

    def test_bind_seller_variant_even_when_attributed_url_omits_it(self):
        seller={"url":"https://baggu.com","name":"BAGGU"}
        url="https://baggu.com/products/packing-cube?_gsid=tag"
        v=shop_variant(45403154612321,url=url,seller=seller,options=[{"name":"Size","label":"OS"}])
        doc=shop_document(v,dict(v,url=url+"&variant=2"),dict(v,url="https://other.example/products/cube"))
        doc["result"]["structuredContent"]["products"][0]["title"]="Large Packing Cube Set - Polka Dot Mix"
        with patch.object(prices,"request_json",return_value=doc):
            rows=prices.search_competitor("shopify","packing cube")["rows"]
        self.assertEqual([row["url"] for row in rows],[url+"&variant=45403154612321"])
        self.assertEqual(rows[0]["selectedOption"],"OS")

    def test_multi_grade_seller_must_identify_the_condition_of_the_option(self):
        seller={"url":"https://shop.example","name":"Simple Cell Bulk"}
        with patch.object(prices,"request_json",return_value=shop_document(
                shop_variant(1,5500,seller=seller),shop_variant(2,7500,title="Defective",seller=seller),
                shop_variant(3,9800,title="Grade B",seller=seller),shop_variant(4,12000,title="Brand New",seller=seller))):
            rows=prices.search_competitor("shopify","phone case")["rows"]
        self.assertEqual([row["price"] for row in rows],[120])

    def test_selected_option_requires_the_linked_shopify_variant(self):
        options = [{"name":"Model","label":"AX-35A-B standard"}]
        selection = shop_variant(123,options=options)
        unbound = shop_variant(456,options=options,id=None)
        mismatch = shop_variant(789,options=options,url="https://shop.example/products/case?variant=101")
        with patch.object(prices, "request_json", return_value=shop_document(selection,unbound,mismatch)):
            rows = prices.search_competitor("shopify","phone case")["rows"]
        self.assertEqual([r.get("selectedOption") for r in rows], ["AX-35A-B standard",None])

    def setUp(self):
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.enterContext(patch.dict(prices._tokens, {}, clear=True))

    def configure(self, source, approved=True):
        for key in prices.REQUIRED_KEYS[source]:
            os.environ[key] = "fixture-key"
        if approved:
            os.environ[source.upper() + "_ANALYTICS_APPROVED"] = "true"

    def test_keyless_shopify_uses_global_catalog_and_minor_units(self):
        variant = {"title": "Phone Case", "price": {"currency": "USD", "amount": 395}, "seller": {"name": "Shop"},
                   "url": "https://shop.example/products/case?variant=123&_gsid=attribution",
                   "options": [{"name": "Size", "label": "iPhone 15"},
                               {"name": "Pack size", "label": "2 pieces"}], "gtin": "012345678905"}
        data = shop_document(variant, {**variant, "price": {"currency": "CAD", "amount": 100}},
                             {**variant, "availability": {"available": False}})
        with patch.object(prices, "request_json", return_value=data) as transport:
            result = prices.search_competitor("shopify", "phone case")
        self.assertEqual(result["status"], "results")
        self.assertEqual(len(result["rows"]), 1)
        row = result["rows"][0]
        self.assertEqual((row["price"], row["variant"], row["gtin"], row["url"]),
                         (3.95, "iPhone 15, 2 pieces", "012345678905", variant["url"]))
        self.assertEqual(row["quantity"], 2)
        call = transport.call_args
        self.assertEqual(call.args[0], "https://mcp.shop.com/")
        self.assertNotIn("Authorization", call.kwargs["headers"])
        self.assertEqual(call.kwargs["body"]["params"]["name"], "search_catalog")
        self.assertEqual(call.kwargs["body"]["params"]["arguments"]["catalog"]["context"]["currency"], "USD")
        self.assertEqual(call.kwargs["body"]["params"]["arguments"]["catalog"]["pagination"]["limit"], 10)

    def test_anonymous_page_cap_does_not_erase_delivery_or_override_filter_warnings(self):
        cap = {"type":"info","code":"pagination_limit_clamped","path":"$.pagination.limit"}
        doc = shop_document(shop_variant(fulfillment={"methods":[shipping(
            {"title":"Standard","total":{"currency":"USD","amount":600}})]}))
        for messages, expected in (([cap], True), ([dict(cap, type="warning")], False),
                                   ([dict(cap,path="$.filters.ships_from")],False),
                                   ([cap, {"type":"warning","code":"ignored_filter"}], False)):
            doc["result"]["structuredContent"]["messages"]=messages
            with patch.object(prices, "request_json", return_value=doc):
                rows=list(prices.shopify("phone case", float("inf"), dispatch_cn=True))
            self.assertEqual(bool(rows),expected)
            if rows:
                self.assertEqual(rows[0]["shippingEstimate"],6)

    def test_shopify_paginates_one_cursor_and_deduplicates_attribution_without_losing_links(self):
        first = shop_variant()
        doc = shop_document(first)
        doc["result"]["structuredContent"]["pagination"] = {"has_next_page": True, "cursor": "opaque+/="}
        page_two = shop_document({**first, "url": first["url"] + "&_gsid=other"}, shop_variant(456, 125))
        with patch.object(prices, "request_json", side_effect=[doc, page_two]) as request:
            result = prices.search_competitor("shopify", "phone case")
        self.assertEqual([row["price"] for row in result["rows"]], [2.25, 1.25])
        self.assertEqual(result["rows"][0]["url"], first["url"])
        one, two = [call.kwargs["body"]["params"]["arguments"]["catalog"] for call in request.call_args_list]
        self.assertNotIn("cursor", one["pagination"])
        self.assertEqual(two["pagination"]["cursor"], "opaque+/=")
        self.assertEqual(one["filters"]["ships_to"], {"country": "US", "postal_code": "97201"})
        self.assertEqual(one["filters"]["available"], True)

    def test_timeout_or_rate_limit_on_second_page_preserves_first_page(self):
        doc = shop_document(shop_variant())
        doc["result"]["structuredContent"]["pagination"] = {"has_next_page": True, "cursor": "page2"}
        for problem in (TimeoutError(), SourceHTTPError(429)):
            with patch.object(prices, "request_json", side_effect=[doc, problem]):
                result = prices.search_competitor("shopify", "phone case")
            self.assertEqual(result["status"], "results")
            self.assertIn("Partial", result["reason"])
            self.assertEqual(result["rows"][0]["price"], 2.25)

    def test_excludes_wrong_variants_unavailable_secondhand_and_same_variant_price_conflicts(self):
        doc = shop_document(shop_variant(1), shop_variant(1, 155), shop_variant(1),
                            shop_variant(2, url="https://shop.example/products/case?variant=56"),
                            shop_variant(3, condition=["secondhand"]), shop_variant(4, availability={"available": False}),
                            shop_variant(5, availability=False), shop_variant(6, price="missing"),
                            shop_variant(7, url="https://shop.example/"), shop_variant(8, 777))
        with patch.object(prices, "request_json", return_value=doc):
            result = prices.search_competitor("shopify", "phone case")
        self.assertEqual([row["price"] for row in result["rows"]], [7.77])
        self.assertIn("Conflicting", result["reason"])

    def test_shipping_is_scoped_and_never_uses_pickup_threshold_or_unavailable_methods(self):
        free = {"title": "Free", "total": {"amount": 0, "currency": "USD"}}
        paid = {"title": "Economy", "total": {"amount": 395, "currency": "USD"}}
        threshold = {**free, "free_threshold": {"amount": 10000, "currency": "USD"}}
        pickup = {**shipping(free), "type": "pickup"}
        closed = {**shipping(free), "availability": {"available": False}}
        invalid = shipping(threshold, {"total": {"amount": 0, "currency": "CAD"}}, {"total": {}}, {"total": None})
        methods = [pickup, closed, invalid, shipping({**free, "available": False}, paid)]
        doc = shop_document(shop_variant(1, 200, fulfillment={"methods": methods}),
                            shop_variant(2, 500, fulfillment={"methods": methods[:3]}),
                            shop_variant(3, 10000, fulfillment={"methods": [shipping(threshold)]}))
        with patch.object(prices, "request_json", return_value=doc) as request:
            paid_row, no_rate, free_row = prices.search_competitor("shopify", "phone case", postal_code="10001")["rows"]
            self.assertEqual(paid_row["shippingPostalCode"], "10001")
            self.assertEqual(paid_row["shippingService"], "Economy")
            self.assertEqual((paid_row["priceWithShipping"], paid_row["shippingEstimate"]), (5.95, 3.95))
            self.assertIn("methods[3].options[1].total", paid_row["shippingLocator"])
            self.assertNotIn("priceWithShipping", no_rate)
            self.assertEqual(free_row["shippingEstimate"], 0)
            self.assertEqual(free_row["priceWithShipping"], 100)
            for invalid_zip in (None, "97201 or 10001", "not US"):
                rows = prices.search_competitor("shopify", "phone case", postal_code=invalid_zip)["rows"]
                filters = request.call_args.kwargs["body"]["params"]["arguments"]["catalog"]["filters"]
                self.assertNotIn("ships_to", filters)
                self.assertTrue(all("shippingEstimate" not in r for r in rows))
            doc["result"]["structuredContent"]["messages"] = [{"type": "ignored_filter"}]
            rows = prices.search_competitor("shopify", "phone case")["rows"]
            self.assertTrue(all("shippingEstimate" not in r for r in rows))

    def test_exact_china_variant_uses_hard_destination_and_keeps_alternative_duty_service(self):
        default = {"title":"Standard", "total":{"amount":250,"currency":"USD"}}
        prepaid = {"title":"Air DDP", "total":{"amount":480,"currency":"USD"}}
        threshold = {"title":"DDP", "total":{"amount":0,"currency":"USD"},
                     "free_threshold":{"amount":3500,"currency":"USD"}}
        v = shop_variant(1, 900, sku="R1", mpn="P-1", brand={"name":"PhoneCo"},
                         fulfillment={"methods":[shipping(default, prepaid, threshold)]})
        doc = shop_document(v, dict(v,id="gid://shopify/ProductVariant/3",url="https://shop.example/products/case?variant=3"))
        report = doc["result"]["structuredContent"]
        report["messages"] = [{"type":"info","code":"not_found","content":"gid://shopify/ProductVariant/2"}]
        with patch.object(prices, "request_json", return_value=doc) as transport:
            row, = prices.lookup_cn_variants(["1","2","1"],"97201",float("inf"))
            request = transport.call_args.kwargs["body"]["params"]
            self.assertEqual(request["name"], "lookup_catalog")
            catalog = request["arguments"]["catalog"]
            self.assertEqual(catalog["ids"],["gid://shopify/ProductVariant/1","gid://shopify/ProductVariant/2"])
            self.assertEqual(catalog["filters"]["ships_from"],[{"country":"CN"}])
            self.assertEqual(catalog["filters"]["ships_to"],{"country":"US","postal_code":"97201"})
            self.assertEqual((row["sku"],row["brand"],row["mpn"],row["condition"]),("R1","PhoneCo","P-1","new"))
            self.assertEqual(row["priceWithShipping"],11.50)
            self.assertEqual(row["dutyOption"]["priceWithShipping"],13.80)
            self.assertIn("lookup_catalog",row["dutyOption"]["shippingLocator"])
            report["messages"] = [{"type":"warning","code":"ignored_filter"}]
            self.assertEqual(prices.lookup_cn_variants(["1"],"97201",float("inf")),[])
            report["messages"] = []
            for changes in ({"availability":{"available":False}}, {"condition":["secondhand"]},
                            {"condition":None}, {"url":"https://shop.example/products/case?variant=12"}):
                report["products"][0]["variants"]=[dict(v,**changes)]
                self.assertEqual(prices.lookup_cn_variants(["1"],"97201",float("inf")),[])

    def test_shopify_description_can_confirm_counts_of_the_requested_product_only(self):
        for query, description, expected in [
            ("make up wipes", "<p>Includes 30 full-sized wipes</p>", 30),
            ("makeup wipes", "<li>15 full size wipes in each pack</li>", 15),
            ("ceramic mugs", "Includes 6 mugs. 30 days to return.", 6),
            ("ceramic mugs", "Box of 4 mugs", 4),
            ("packing cubes", "4 cubes per pack", 4),
            ("packing cubes", "Contains 6 bags. 12 uses.", None),
            ("makeup wipes", "2 packs of 25 wipes per pack", None),
            ("makeup wipes", "Includes 4 wipes or 8 wipes", None),
            ("makeup wipes", "10–25 wipes per pack", None),
        ]:
            with self.subTest(query=query, description=description):
                doc = shop_document(shop_variant(description={"plain": description}))
                doc["result"]["structuredContent"]["products"][0]["title"] = query
                with patch.object(prices, "request_json", return_value=doc):
                    row = prices.search_competitor("shopify", query)["rows"][0]
                self.assertEqual(row.get("quantity"), expected)

    def test_shopify_us_catalog_fallback_does_not_claim_delivery_and_preserves_pack(self):
        missed = shop_document(shop_variant(1, title="2 pack"))
        options = [shipping({"total": {"amount": 0, "currency": "USD"}})]
        recovered = shop_document(shop_variant(2, title="3 pack", fulfillment={"methods": options}),
                                  shop_variant(3, title="2 pack", cents=50))
        with patch.object(prices, "request_json", side_effect=[missed, recovered]) as request:
            result = prices.search_competitor("shopify", "phone case 3 pack")
        self.assertEqual(result["catalogScope"], "US-market")
        self.assertEqual(request.call_count, 2)
        original, backup = [call.kwargs["body"]["params"]["arguments"]["catalog"] for call in request.call_args_list]
        self.assertEqual(original["query"], backup["query"])
        self.assertIn("ships_to", original["filters"])
        self.assertNotIn("ships_to", backup["filters"])
        self.assertEqual([row["price"] for row in result["rows"]], [2.25])
        self.assertNotIn("shippingEstimate", result["rows"][0])

    def test_shopify_no_destination_retry_on_denial_unrelated_or_ambiguous_prices(self):
        with patch.object(prices, "request_json", side_effect=SourceHTTPError(403)) as request:
            self.assertEqual(prices.search_competitor("shopify", "phone case")["status"], "blocked")
            self.assertEqual(request.call_count, 1)
        with patch.object(prices, "request_json", side_effect=[shop_document(), shop_document(shop_variant())]):
            self.assertEqual(prices.search_competitor("shopify", "lamp")["status"], "no match")
        with patch.object(prices, "request_json", return_value=shop_document(shop_variant(1), shop_variant(1, 400))) as request:
            self.assertEqual(prices.search_competitor("shopify", "phone case")["status"], "no match")
            self.assertEqual(request.call_count, 1)

    def test_shopify_links_require_the_catalog_seller_and_variant(self):
        seller = {"name": "Store", "url": "https://shop.example"}
        doc = shop_document(shop_variant(123, url="/products/case?variant=123&_gsid=abc", seller=seller),
                            shop_variant(77, url="https://elsewhere.example/products/case?variant=77", seller=seller),
                            shop_variant(88, url="https://shop.example/checkout/88", seller=seller),
                            shop_variant(99, url=None, seller=seller), shop_variant(100, url=None, seller=seller))
        doc["result"]["structuredContent"]["products"][0]["url"] = "https://shop.example/products/case?variant=99"
        with patch.object(prices, "request_json", return_value=doc):
            rows = prices.search_competitor("shopify", "phone case")["rows"]
        self.assertEqual([row["url"] for row in rows],
                         ["https://shop.example/products/case?variant=123&_gsid=abc","https://shop.example/products/case?variant=99"])

    def test_shopify_oauth_uses_app_profile_and_caches_only_credentials(self):
        os.environ.update(SHOPIFY_CATALOG_CLIENT_ID="id", SHOPIFY_CATALOG_CLIENT_SECRET="secret")
        with patch.object(prices, "request_json", side_effect=[{"access_token": "fixture-token"},
                                                              shop_document(), shop_document()]) as transport:
            for _ in range(2):
                self.assertEqual(prices.search_competitor("shopify", "phone case", postal_code=None)["status"], "no match")
        self.assertEqual(transport.call_count, 3)
        call = transport.call_args
        self.assertEqual(call.args[0], "https://catalog.shopify.com/api/ucp/mcp")
        self.assertEqual(call.kwargs["headers"]["Authorization"], "Bearer fixture-token")
        self.assertEqual(call.kwargs["body"]["params"]["arguments"]["meta"]["ucp-agent"]["profile"], prices.AGENT_PROFILE)

    def test_etsy_uses_published_price_divisor_and_excludes_downloads_and_variation_minimums(self):
        self.configure("etsy")
        listing = {"title": "Yoga Mat", "state": "active", "listing_type": "physical",
                   "url": "https://www.etsy.com/listing/123", "price": {"amount": 1250, "divisor": 100, "currency_code": "USD"}}
        data = {"results": [listing, {**listing, "listing_type": "download"}, {**listing, "has_variations": True},
                            {**listing, "url": "https://elsewhere.example/listing/123"},
                            {**listing, "listing_id": 999, "url": "https://www.etsy.com/listing/111"},
                            {**listing, "price": {"amount": 1, "divisor": 0, "currency_code": "USD"}}]}
        with patch.object(prices, "request_json", return_value=data) as transport:
            result = prices.search_competitor("etsy", "yoga mat")
        self.assertEqual([r["price"] for r in result["rows"]], [12.5])
        self.assertNotIn("quantity", result["rows"][0])
        self.assertEqual(transport.call_args.kwargs["headers"], {"x-api-key": "fixture-key:fixture-key"})
        self.assertEqual(parse_qs(urlsplit(transport.call_args.args[0]).query)["buyer_country"], ["US"])

    def test_amazon_token_and_featured_new_and_used_offers(self):
        self.configure("amazon")

        def listing(price, condition, **flags):
            return {"condition": {"value": condition}, "price": {"money": {"amount": price, "currency": "USD"}}, **flags}

        offers = [listing(19, "New"), listing(16.50, "New"), listing(11, "Used"),
                  listing(2, "New", violatesMAP=True), listing(3, "New", dealDetails={"accessType": "PRIME_EXCLUSIVE"})]
        item = {"asin": "B000000001", "itemInfo": {"title": {"displayValue": "Yoga mat"}},
                "detailPageURL": "https://www.amazon.com/dp/B000000001?tag=merchant", "offersV2": {"listings": offers}}
        with patch.object(prices, "request_json", side_effect=[
                {"access_token": "fixture-token", "expires_in": 3600}, {"searchResult": {"items": [
                    item, {**item, "detailPageURL": "https://www.amazon.com/dp/B000000002"},
                    {**item, "detailPageURL": "https://elsewhere.example/dp/B000000001"}]}}]) as transport:
            report = prices.search_competitor("amazon", "yoga mat")
        self.assertEqual([(row["price"], row["usedPrice"]) for row in report["rows"]], [(16.50, 11)])
        self.assertEqual(transport.call_args.args[0], "https://creatorsapi.amazon/catalog/v1/searchItems")
        self.assertEqual(transport.call_args.kwargs["body"]["condition"], "Any")
        self.assertEqual(transport.call_args.kwargs["headers"]["x-marketplace"], "www.amazon.com")

    def test_ebay_uses_existing_browse_client_and_fixed_price_offers(self):
        os.environ["AISSISTLY_EBAY_BROWSE_TOKEN"] = "test"
        item = {"title": "Yoga mat", "price": {"currency": "USD", "value": "21.99"}, "buyingOptions": ["FIXED_PRICE"],
                "itemWebUrl": "https://www.ebay.com/itm/123456789012"}
        doc = {"total": 3, "itemSummaries": [item, {**item, "itemGroupType": "SELLER_DEFINED_VARIATIONS"},
                                               {**item, "buyingOptions": ["AUCTION"]}]}
        with patch.object(prices.ebay_auto, "browse_record", return_value=("api", doc)) as browse:
            result = prices.search_competitor("ebay", "yoga mat")
        self.assertEqual([row["price"] for row in result["rows"]], [21.99])
        self.assertIn("deliveryCountry:US", parse_qs(browse.call_args.args[0].split("?")[1])["filter"][0])

    def test_ebay_excludes_ended_and_unrelated_links_from_current_sample(self):
        os.environ["AISSISTLY_EBAY_BROWSE_TOKEN"] = "test"
        item = {"title": "Yoga mat", "price": {"currency": "USD", "value": "21.99"}, "buyingOptions": ["FIXED_PRICE"],
                "itemWebUrl": "https://www.ebay.com/itm/123456789012"}
        doc = {"itemSummaries": [{**item, "itemEndDate": "2020-01-01T01:00:00Z"},
                                 {**item, "itemWebUrl": "https://example.org/itm/123456789011"},
                                 {**item, "conditionId": "3000"}, {**item, "itemEndDate": "not a date"}]}
        with patch.object(prices.ebay_auto, "browse_record", return_value=("api", doc)):
            self.assertEqual(prices.search_competitor("ebay", "yoga mat")["status"], "no match")

    def test_walmart_auth_and_sale_price_from_us_feed(self):
        self.configure("walmart")
        os.environ["WALMART_PRIVATE_KEY_PATH"] = "/etc/example.pem"
        item = {"itemId": 12345, "name": "Yoga Mat", "salePrice": 13.97, "msrp": 23.99, "upc": "012345678905"}
        with (patch.object(prices.time, "time_ns", return_value=1600000000000000000),
              patch.object(prices.subprocess, "run") as sign,
              patch.object(prices, "request_json", return_value={"items": [item]}) as api):
            sign.return_value.stdout = b"signature"
            report = prices.search_competitor("walmart", "yoga mat")
        self.assertEqual(sign.call_args.kwargs["input"], b"fixture-key\n1600000000000\nfixture-key\n")
        self.assertEqual(sign.call_args.args[0], ["openssl", "dgst", "-sha256", "-sign", "/etc/example.pem"])
        self.assertEqual(api.call_args.kwargs["headers"]["WM_SEC.AUTH_SIGNATURE"], "c2lnbmF0dXJl")
        self.assertIn("/affil/product/v2/search?", api.call_args.args[0])
        self.assertEqual(report["rows"][0]["price"], 13.97)
        self.assertEqual(report["rows"][0]["url"], "https://www.walmart.com/ip/12345")

    def test_missing_keys_access_restrictions_and_link_only_are_isolated(self):
        with patch.object(prices, "request_json") as transport:
            for source in ("etsy", "amazon", "walmart", "ebay"):
                with self.subTest(source=source):
                    outcome = prices.search_competitor(source, "makeup wipes & tools")
                    self.assertEqual(outcome["status"], "key missing")
                    self.assertEqual(outcome["rows"], [])
                    self.assertNotRegex(outcome["reason"], r"credentials|[A-Z]+_[A-Z]+")
                    self.assertIn("makeup%20wipes%20%26%20tools", outcome["searchUrl"])
            for source in prices.ANALYTICS_TERMS:
                self.configure(source, approved=False)
                self.assertEqual(prices.search_competitor(source, "a/b")["status"], "blocked")
            result = prices.search_competitor("tiktok", "a/b")
            self.assertEqual(result["status"], "blocked")
            self.assertIn("a%2Fb", result["searchUrl"])
            self.assertFalse(transport.called)

    def test_no_match_is_distinct_from_denial_timeout_and_bad_payload(self):
        for response, status in ((shop_document(), "no match"), ({"result": {}}, "error"),
                                  ({"error": {"message": "malformed"}}, "error"),
                                  (SourceHTTPError(429), "blocked"), (TimeoutError(), "error")):
            with self.subTest(status=status):
                args = {"side_effect": response} if isinstance(response, Exception) else {"return_value": response}
                with patch.object(prices, "request_json", **args):
                    self.assertEqual(prices.search_competitor("shopify", "yoga")["status"], status)

    def test_missing_price_does_not_become_free_and_unsafe_urls_are_excluded(self):
        for value in (None, 0, -1, "NaN", "Infinity", "hello"):
            self.assertIsNone(prices.offer("x", value, "https://example.com/product", "USD"))
        for url in ("javascript:alert(1)", "https://a@example.com/product", "https://example.com\\@other/"):
            self.assertIsNone(prices.offer("x", 3, url, "USD"))
