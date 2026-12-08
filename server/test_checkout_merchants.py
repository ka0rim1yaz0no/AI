import json
import os
import unittest
from unittest.mock import patch

import checkout_merchants as merchant
from sources import SourceError, SourceHTTPError


STAMP = "2026-12-08T12:10:00+00:00"
TEST_LIFE_POLICY = """<h2>For United States customers:</h2><h3>For China direct shipments (DDP delivery - no additional tariffs):</h3>
<h4>Other products:</h4><ul><li>$0-$19.99: $6</li><li>$20+: $9</li>
<li>Note: Alaska, Hawaii, and military addresses incur a $2 surcharge</li></ul>"""
TEST_MOVE_DETAIL = """<p>Shopping from United States, prices in USD.</p><h1>Wavecrest</h1>
<p>Christmas Sale 2026 ends Fri, Dec 25</p><p>Christmas Sale price <b>$140.80</b> Was <s>$160</s></p>
<button>Add to cart · $140.80</button><p>Shipping was $28.08 now $7.95</p>
<b>Christmas Sale price · until Dec 25</b><p>Made in our partner workshop.</p>
<p>MoveArtly is the automata line from 9spaceX.</p>"""
TEST_MOVE_POLICY = """<p>Standard US shipping is $7.95 per order.</p>
<p><strong>Duties:</strong> to US addresses, import duties and customs fees are prepaid (DDP), so nothing is charged at your door.
To Canada, tax may be due on delivery.</p>"""


def catalog_record(item, cents):
    seller, host, handle, offer_id, sku, name, _ = item
    product = f"{host}/products/{handle}"
    option = {"id": offer_id, "sku": sku, "available": True, "requires_shipping": True, "price": cents}
    data = json.dumps({"available": True, "handle": handle, "title": name, "variants": [option]})
    if seller == "Life Easy Supply":
        script = json.dumps({"@type": "Product", "name": name, "offers": {
            "price": f"{cents / 100:.2f}", "priceCurrency": "USD", "availability": "https://schema.org/InStock",
            "url": product + f"?variant={offer_id}"}})
        html = '<p>Ship from China</p><script type="application/ld+json">' + script + "</script>"
        policy = {merchant.LIFE_POLICY: TEST_LIFE_POLICY,
                  merchant.LIFE_TERMS: f"<p>{merchant.LIFE_CONFLICT}</p>",
                  merchant.LIFE_ORIGIN: "<p>Warehouse &amp; Operation center: Shenzhen, China.</p>"}
    else:
        html = TEST_MOVE_DETAIL
        policy = {merchant.MOVE_POLICY: TEST_MOVE_POLICY,
                  merchant.MOVE_ORIGIN: "<p>ships under our Shipping Policy, from our partner workshops in China.</p>",
                  merchant.MOVE_TERMS: "<p>These policies are part of these terms:</p>"}
    return {product + ".js": data, product: html, host + "/robots.txt": "User-agent: *\nDisallow: /cart\n", **policy}


class MerchantOffers(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"AISSISTLY_OFFLINE": "0"}))
        self.enterContext(patch.object(merchant, "_backoff", {}))
        self.life = catalog_record(merchant.CATALOG[0], 2399)
        self.move = catalog_record(merchant.CATALOG[-1], 16000)
        self.docs = self.life | self.move
        self.fetch_patch = patch.object(merchant, "fetch_record", side_effect=lambda url, _deadline, **kw: self.docs[url])
        self.read = self.fetch_patch.start()
        self.addCleanup(self.fetch_patch.stop)

    def lookup(self, query="LES-XC-1145", date=STAMP):
        return merchant.lookup_public_merchant_offer(query, "CN_US", as_of=date)

    def test_life_current_freight_and_conflicting_coverage(self):
        price, shipping = self.lookup()["rows"]
        self.assertEqual((price["amount"], shipping["amount"], price["sku"]), ("23.99", "9.00", "LES-XC-1145"))
        self.assertEqual(shipping["offerRecordUrl"], price["recordUrl"])
        self.assertEqual(shipping["recordUrl"], merchant.LIFE_POLICY)
        self.assertEqual(shipping["importConflict"]["recordUrl"], merchant.LIFE_TERMS)
        self.assertNotIn("importCoverage", shipping)
        self.assertEqual(merchant.lookup_public_merchant_offer(
            "LES-XC-1145", "CN_US", as_of=STAMP, order_text="to Hawaii")["rows"][1]["amount"], "11.00")

    def test_move_current_eligible_promo_and_exact_variant(self):
        price, shipping = self.lookup("MoveArtly Wavecrest")["rows"]
        self.assertEqual((price["variantId"], price["amount"], shipping["amount"]), ("50419237847397", "140.80", "7.95"))
        self.assertEqual(shipping["importCoverage"]["recordUrl"], merchant.MOVE_POLICY)
        self.assertEqual(shipping["importCoverage"]["conditions"], merchant.MOVE_COVERAGE)
        self.assertEqual(price["shipsFromCountry"], "CN")
        self.assertEqual(price["country"], "US")
        self.assertEqual(self.lookup("MoveArtly Wavecrest", "2026-12-26T08:00:00+00:00")["rows"], [])
        self.assertEqual(self.lookup("MoveArtly Wavecrest to Hawaii")["rows"], [])

    def test_regular_price_can_be_used_after_promotion(self):
        product = merchant.MOVE_HOST + "/products/wavecrest-whale"
        self.docs[product] = TEST_MOVE_DETAIL.replace("Add to cart · $140.80", "Add to cart · $160.00")
        price, shipping = self.lookup("Wavecrest whale", "2026-12-26T08:00:00+00:00")["rows"]
        self.assertEqual((price["amount"], price["expiresAt"], shipping["amount"]), ("160.00", "", "7.95"))

    def test_matching_structured_price_does_not_revive_expired_promotion(self):
        self.docs.update(catalog_record(merchant.CATALOG[-1], 14080))
        price = self.lookup("MoveArtly Wavecrest")["rows"][0]
        self.assertEqual((price["amount"], price["expiresAt"]), ("140.80", "2026-12-25"))
        self.assertEqual(self.lookup("MoveArtly Wavecrest", "2026-12-26T08:00:00+00:00")["rows"], [])

    def test_direct_links_can_verify_other_exact_eligible_life_easy_parts(self):
        variant = ("Life Easy Supply", merchant.LIFE_HOST, "replacement-five-pin-control-cord", 123456789, "TEST-5",
                   "Replacement five-pin control cord", "")
        self.docs.update(catalog_record(variant, 1999))
        link = merchant.LIFE_HOST + "/products/" + variant[2]
        self.assertTrue(merchant.eligible(link, "CN_US"))
        self.assertEqual([row["amount"] for row in self.lookup(link)["rows"]], ["19.99","6.00"])
        self.assertTrue(all(row["sku"] == "TEST-5" for row in self.lookup(link)["rows"]))

    def test_wrong_item_unavailable_and_uncertain_shipping_fail_closed(self):
        self.assertIsNone(self.lookup("generic wooden ornament to the U.S."))
        self.assertFalse(merchant.eligible("LES-XC-1145", "US_CN"))
        life_product = next(url for url in self.life if url.endswith(".js"))
        self.docs[life_product] = self.docs[life_product].replace('"available": true', '"available": false')
        self.assertEqual(self.lookup()["rows"], [])
        self.docs[merchant.MOVE_POLICY] = TEST_MOVE_POLICY.replace("$7.95", "$9.95")
        self.assertEqual(self.lookup("Wavecrest whale")["rows"], [])

    def test_duplicate_and_different_variant_ids_cannot_confirm_same_price(self):
        _, host, handle, variant_id, _, _, _ = merchant.CATALOG[0]
        link = f"{host}/products/{handle}"
        self.assertIsNone(self.lookup(f"{link}?variant=123&variant={variant_id}"))
        self.assertIsNone(self.lookup(f"{link}?variant={variant_id}&Variant=123"))
        self.assertIsNone(self.lookup(f"{link}?variant=123"))
        self.assertEqual(self.lookup(f"{link}?variant={variant_id}")["rows"][0]["amount"], "23.99")
        self.docs[link] = self.docs[link].replace(f"?variant={variant_id}", "?variant=123")
        self.assertEqual(self.lookup(link)["rows"], [])

    def test_fresh_explicit_selection_cannot_use_old_item_or_variant(self):
        def lookup(**params):
            return merchant.lookup_public_merchant_offer("LES-XC-1145", "CN_US", as_of=STAMP, **params)

        self.assertFalse(lookup(variant="RemoP40LA")["rows"])
        self.assertFalse(lookup(order_text="Use SKU: TEST-5 and estimate import costs.")["rows"])
        self.assertFalse(lookup(order_text="Check the RemoP40LA instead.")["rows"])
        self.read.assert_not_called()
        self.assertEqual(lookup(variant="LES-XC-1145", order_text="Use SKU: LES-XC-1145")["rows"][0]["sku"],
                         "LES-XC-1145")

    def test_uncovered_addresses_do_not_inherit_contiguous_us_rates(self):
        for query, address in (("LES-XC-1145", "Ship to Guam"), ("LES-XC-1145", "Ship to P.O. Box 103"),
                               ("Wavecrest whale", "Ship to American Samoa")):
            result = merchant.lookup_public_merchant_offer(query, "CN_US", as_of=STAMP, order_text=address)
            self.assertEqual(result["rows"], [])

    def test_current_robots_document_is_read_before_public_records(self):
        self.docs[merchant.LIFE_HOST + "/robots.txt"] = "<!DOCTYPE html><title>Log in</title>"
        self.assertEqual(self.lookup()["rows"], [])
        self.assertEqual(self.read.call_count, 1)

    def test_merchant_limit_carries_publisher_retry_after(self):
        self.fetch_patch.stop()
        target = next(url for url in self.life if url.endswith(".js"))
        with patch.object(merchant, "read_public", side_effect=SourceHTTPError(429, "720")) as read:
            for exc in (SourceHTTPError, SourceError):
                with self.assertRaises(exc):
                    merchant.fetch_record(target, 9_999_999_999)
        read.assert_called_once()
        self.assertEqual(read.call_args.kwargs["user_agent"], "Agent/AISSISTLY")
        self.assertTrue(read.call_args.kwargs["json_data"])
        self.assertIn("text/javascript", read.call_args.kwargs["json_media_types"])
        self.assertEqual(merchant._retry_delay("720"), 720)
