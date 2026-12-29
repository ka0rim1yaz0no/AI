"""The tests exercise the signed wire request and the normalised public response."""

import json
import os
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

import affiliate_price_search as affiliate


CONFIG = {"ALIEXPRESS_APP_KEY": "test-key", "ALIEXPRESS_APP_SECRET": "unit-test-secret",
          "ALIEXPRESS_TRACKING_ID": "test-tracking", "AISSISTLY_OFFLINE": "0"}
URL = "https://www.aliexpress.com/item/1005001234567890.html"
IMAGE = "https://ae01.alicdn.com/kf/catalog.jpg"


def offer(**changes):
    return {"product_title": "100 count cotton squares", "target_sale_price": "3.53",
            "target_sale_price_currency": "USD", "product_detail_url": URL, "product_main_image_url": IMAGE,
            "evaluate_rate": "98.2%", "lastest_volume": 0, **changes}


def page(items, page_no=1, pages=1):
    result = {"current_page_no": page_no, "total_page_no": pages, "products": {"product": items}}
    return {"aliexpress_affiliate_product_query_response": {"resp_result": {"resp_code": 200, "result": result}}}


class AffiliateSearchTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch.dict(os.environ, CONFIG).start()

    def test_published_aliexpress_business_signature(self):
        # The exact input to the worked digest in Affiliate HTTP request sample, doc 1385.
        params = {"timestamp": "1517820392000", "app_key": "123456", "sign_method": "sha256",
                  "method": "aliexpress.logistics.redefining.getonlinelogisticsinfo",
                  "access_token": "test", "aliexpress_category_id": "200135143"}
        self.assertEqual(affiliate._signed(params, "helloworld"),
                         "F7F7926B67316C9D1E8E15F7E66940ED3059B1638C497D77973F30046EFB5BBB")

    def test_signed_requests_to_the_fixed_gateway_read_three_pages_with_one_budget(self):
        responses = []
        for i in range(1, 4):
            response = Mock(status=200)
            response.read.return_value = json.dumps(page([offer()], i, 9)).encode()
            responses.append(response)
        with patch.object(affiliate.http.client, "HTTPSConnection") as connect:
            conn = connect.return_value
            conn.getresponse.side_effect = responses
            result = affiliate.search_aliexpress("cotton squares", timeout=7)
        self.assertEqual(result["status"], "results")
        self.assertEqual(len(result["rows"]), 3)
        for idx, call in enumerate(conn.request.call_args_list, 1):
            self.assertEqual(call.args, ("POST", "/sync?method=aliexpress.affiliate.product.query"))
            params = {key: values[0] for key, values in parse_qs(call.kwargs["body"].decode()).items()}
            sig = params.pop("sign")
            params["method"] = affiliate.METHOD
            self.assertEqual(sig, affiliate._signed(params, CONFIG["ALIEXPRESS_APP_SECRET"]))
            self.assertEqual(params["page_no"], str(idx))
            self.assertEqual(params["page_size"], "50")
            self.assertEqual(params["sort"], "SALE_PRICE_ASC")
            self.assertEqual((params["target_currency"], params["target_language"], params["ship_to_country"]),
                             ("USD", "EN", "US"))
            self.assertEqual(params["tracking_id"], CONFIG["ALIEXPRESS_TRACKING_ID"])
            self.assertEqual(params["keywords"], "cotton squares")
            self.assertTrue(params["timestamp"].isdigit())
            self.assertNotIn(CONFIG["ALIEXPRESS_APP_SECRET"], str(call))
        self.assertEqual([c.args for c in connect.call_args_list], [(affiliate.HOST,)] * 3)
        timeouts = [c.kwargs["timeout"] for c in connect.call_args_list]
        self.assertEqual(sorted(timeouts, reverse=True), timeouts)
        self.assertLessEqual(timeouts[0], 7)
        self.assertEqual(conn.close.call_count, 3)
        row = result["rows"][0]
        self.assertEqual((row["price"], row["currency"], row["url"], row["image"]), (3.53, "USD", URL, IMAGE))
        self.assertEqual(row["rating"], "98.2% positive feedback")
        self.assertEqual(row["recentSales"], 0)
        self.assertEqual(row["recentSalesPeriod"], "Last 30 days")
        self.assertTrue(row["checkedAt"])
        for name in ("shipping", "duty", "tax", "quantity"):
            self.assertNotIn(name, row)

    def test_prices_are_explicit_usd_item_prices_and_links_are_first_party(self):
        products = [offer(target_sale_price=None, sale_price_currency="USD", sale_price="1.09",
                          lastest_volume="lots", evaluate_rate="out of five", product_main_image_url="https://example.com/p.jpg"),
                    offer(target_sale_price="NaN"), offer(target_sale_price="Infinity"), offer(target_sale_price="0"),
                    offer(target_sale_price_currency="EUR", target_app_sale_price="0.01", target_app_sale_price_currency="USD"),
                    offer(product_detail_url="https://example.com/item/1005001234567890.html")]
        with patch.object(affiliate, "_request", return_value=page(products)) as req:
            outcome = affiliate.search_aliexpress("cotton squares")
        req.assert_called_once()
        self.assertEqual([r["price"] for r in outcome["rows"]], [1.09])
        for field in ("image", "rating", "recentSales"):
            self.assertNotIn(field, outcome["rows"][0])

    def test_missing_keys_are_named_without_leaking_other_settings_or_contacting_api(self):
        with patch.dict(os.environ, {"ALIEXPRESS_TRACKING_ID": " "}), patch.object(affiliate, "_request") as req:
            outcome = affiliate.search_aliexpress("cotton squares")
        self.assertEqual(outcome["status"], "key missing")
        self.assertIn("ALIEXPRESS_TRACKING_ID", outcome["reason"])
        self.assertIn("cotton-squares", outcome["searchUrl"])
        self.assertNotIn("unit-test-secret", str(outcome))
        req.assert_not_called()

    def test_empty_invalid_blocked_and_partial_failure_are_distinct(self):
        blocked = {"error_response": {"code": "InvalidAppKey", "msg": "extraneous private text"}}
        for payload, status in ((page([]), "no match"), ({}, "error"), (blocked, "blocked")):
            with self.subTest(payload=payload), patch.object(affiliate, "_request", return_value=payload):
                result = affiliate.search_aliexpress("LED strip light")
                self.assertEqual(result["status"], status)
                self.assertNotIn("private text", str(result))
                self.assertEqual(result["rows"], [])
        with patch.object(affiliate, "_request", side_effect=[page([offer()], 1, 2), TimeoutError()]):
            result = affiliate.search_aliexpress("LED strip light")
        self.assertEqual(result["status"], "error")
        self.assertIn("timed out", result["reason"])
        self.assertEqual(result["rows"], [])

    def test_current_iop_simplified_envelope_and_list(self):
        payload = {"code": "0", "resp_result": {"resp_code": "200", "result": {
            "current_page_no": "1", "products": [offer(sku_id="1234567890", shop_name="Example shop")],
            "total_page_no": "1"}}}
        with patch.object(affiliate, "_request", return_value=payload):
            result = affiliate.search_aliexpress("cotton squares")
        self.assertEqual(result["status"], "results")
        self.assertEqual(result["rows"][0]["sku"], "1234567890")
        self.assertEqual(result["rows"][0]["seller"], "Example shop")
        with patch.object(affiliate, "_request", return_value={"code": "IncompleteSignature"}):
            result = affiliate.search_aliexpress("cotton squares")
        self.assertEqual(result["status"], "blocked")

    def test_preserve_confirmed_matches_when_another_page_times_out(self):
        first = page([offer(), offer(product_title="Case for cotton squares")], 1, 2)
        with patch.object(affiliate, "_request", side_effect=[first, TimeoutError()]):
            result = affiliate.search_aliexpress("cotton squares")
        self.assertEqual(result["status"], "results")
        self.assertTrue(result["partial"])
        self.assertIn("timed out", result["reason"])
        self.assertEqual([row["url"] for row in result["rows"]], [URL])

    def test_missing_prices_are_rechecked_only_for_exact_feed_item_ids(self):
        product_id = "1005001234567890"
        other_id = "1005001234567891"
        other_url = URL.replace(product_id, other_id)
        first = page([offer(product_id=product_id, target_sale_price=None),
                      offer(product_id=other_id, product_title="Case for cotton squares",
                            product_detail_url=other_url, target_sale_price=None)])
        details = {"aliexpress_affiliate_productdetail_get_response": {"resp_result": {
            "resp_code":200, "result":{"products":{"product":[offer(product_id=product_id),
                      offer(product_id=other_id, product_detail_url=other_url, target_sale_price="0.10")]}}}}}
        with patch.object(affiliate, "_request", side_effect=[first, details]) as api:
            response = affiliate.search_aliexpress("cotton squares")
        self.assertEqual(api.call_count, 2)
        params = api.call_args.args[0]
        self.assertEqual((params["method"],params["product_ids"],params["country"]),
                         (affiliate.DETAIL,product_id,"US"))
        for key in ("keywords", "page_no", "ship_to_country", "sort"):
            self.assertNotIn(key, params)
        self.assertEqual([(r["listingId"],r["price"]) for r in response["rows"]], [(product_id,3.53)])

    def test_empty_matches_trigger_the_alternate_us_catalog_only(self):
        alternative = {"aliexpress_affiliate_hotproduct_query_response":
                       page([offer(), offer(product_title="Cotton Squares Dispenser")])["aliexpress_affiliate_product_query_response"]}
        with patch.object(affiliate, "_request", side_effect=[
                page([offer(product_title="Case for cotton squares")]), alternative]) as api:
            result = affiliate.search_aliexpress("cotton squares")
        params = api.call_args.args[0]
        self.assertEqual((params["method"], params["keywords"], params["ship_to_country"],
                          params["sort"]), (affiliate.HOT,"cotton squares","US","SALE_PRICE_ASC"))
        self.assertEqual([row["title"] for row in result["rows"]], ["100 count cotton squares"])
        self.assertEqual(result["status"], "results")

    def test_skip_different_country_contradictory_id_and_unusable_usd_price(self):
        for data in (offer(ship_to_days="ship to RU in 7 days"), offer(product_id="1005009999999999"),
                     offer(target_sale_price="0.001")):
            self.assertIsNone(affiliate._offer(data, "test"))
        self.assertEqual(affiliate._offer(offer(product_id=1005001234567890,
                         ship_to_days="ship to US in 5 days"), "test")["listingId"], "1005001234567890")

    def test_restricted_deals_and_conflicting_identifiers(self):
        selected = URL + "?skuId=9999"
        self.assertIsNone(affiliate._offer(offer(product_detail_url=selected,sku_id="3333"),"t"))
        self.assertEqual(affiliate._offer(offer(product_detail_url=selected),"t")["url"],selected)
        for tag in ("deposit only", "new user bonus", "app only", "welcome offer","price after coupon"):
            self.assertIsNone(affiliate._offer(offer(product_title="Item " + tag),"t"))

    def test_direct_sku_selector_is_preserved_without_tracking_or_conflicting_variants(self):
        selected = URL + "?spm=private&sku_id=12345&session=private"
        self.assertEqual(affiliate._offer(offer(product_detail_url=selected, sku_id=12345), "test")["url"],
                         URL + "?sku_id=12345")
        for data in (offer(product_detail_url=selected, sku_id=98765),
                     offer(product_detail_url=selected + "&sku_id=67890"),
                     offer(product_title="New buyers only - 10 count cotton squares"),
                     offer(product_title="Cotton squares welcome deal"),
                     offer(product_title="Cotton squares coupon required")):
            self.assertIsNone(affiliate._offer(data, "test"))

    def test_publisher_store_ids_and_regional_item_id_are_independent(self):
        regional = "https://www.aliexpress.us/item/3256801123987612.html"
        self.assertTrue({"shop_id", "shop_url"} <= set(affiliate.FIELDS.split(",")))
        data = offer(shop_id=123456, shop_url="https://www.aliexpress.com/store/123456?session=private",
                     product_id=1005001234567890, product_detail_url=regional)
        row = affiliate._offer(data, "test")
        self.assertEqual((row["url"], row["listingId"], row["shopId"]),
                         (regional, "1005001234567890", "123456"))
        self.assertNotIn("private",str(row))
        self.assertEqual(affiliate._offer(offer(shop_id="123456"),"test")["shopId"],"123456")
        for bad in ({"shop_id":"1e10"}, {"shop_id":0}, {"shop_id":True}, {"shop_id":1.5},
                    {"shop_url":"https://www.aliexpress.com/store/2468"},
                    {"shop_url":"https://www.aliexpress.com.fake/store/123456"}):
            self.assertNotIn("shopId", affiliate._offer({**data,**bad}, "test"))

    def test_offline_skips_request_and_http_access_denials_do_not_redirect(self):
        with patch.dict(os.environ, {"AISSISTLY_OFFLINE": "1"}), patch.object(affiliate, "_request") as req:
            self.assertEqual(affiliate.search_aliexpress("yoga mat")["status"], "error")
            req.assert_not_called()
        with patch.object(affiliate.http.client, "HTTPSConnection") as connect:
            conn = connect.return_value
            for code, expected in ((429, "blocked"), (403, "blocked"), (302, "error"), (503, "error")):
                with self.subTest(code=code):
                    conn.getresponse.return_value = Mock(status=code)
                    result = affiliate.search_aliexpress("yoga mat")
                    self.assertEqual(result["status"], expected)
                    self.assertIn(str(code), result["reason"])
            self.assertEqual(connect.call_count, 4)
