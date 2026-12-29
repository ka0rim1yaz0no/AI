import json
import time
import unittest
from unittest.mock import patch

import shop_import_catalog as sourcing
from catalog_scope import (bind_storefront_variant, merchant_check, storefront_currency_html,
                           storefront_variant)
from sources import SourceHTTPError


def lead(seller):
    origin = f"https://{seller}.example"
    return {"title": "Example 25mm F2 lens", "optionLabels": ["Fuji X"], "origin": origin, "seller": seller,
            "listing": origin + "/products/25mm?variant=123456789", "variantId": "123456789",
            "merchantDomain": seller + ".myshopify.com", "catalogPriceCents": 6400}


def record(**updates):
    return {"title": "Example 25mm F2 lens", "vendor": "Example", "variants": [
        {"id": 123456789, "title": "Fuji X", "price": 6400, "available": True, "requires_shipping": True, **updates},
        {"id": 123456790, "title": "Sony E", "price": 5900, "available": True, "requires_shipping": True},
    ]}


class ShopImportCatalogTests(unittest.TestCase):
    def test_percent_encoded_product_and_strict_numeric_selector(self):
        product = "https://glovoyage.com/products/glovoyage%E2%84%A2-6-piece-cube-set"
        selected = product+"?variant=46238460084395"
        self.assertEqual(storefront_variant(selected),"46238460084395")
        self.assertEqual(bind_storefront_variant(product,46238460084395),selected)
        self.assertEqual(bind_storefront_variant(selected,"46238460084395"),selected)
        self.assertEqual(bind_storefront_variant(product+"?source=shop","46238460084395"),
                         product+"?source=shop&variant=46238460084395")
        for bad in ("?variant=", "?variant=9", "?variant=7&variant=", "?variant=7&Variant=7",
                    "?variant[]=9", "?variant=7#cart", "%20", "%2Fcheckout", "%252F", "%5C", "%EF", "%00"):
            with self.subTest(bad=bad):
                self.assertIsNone(bind_storefront_variant(product+bad,7))
        for bad in ("https://example.com/cart","https://other@example.com/products/handle",
                    "http://example.com/products/handle","https://example.com/products/../orders"):
            self.assertIsNone(bind_storefront_variant(bad,7))

    def test_currency_conflicts_do_not_hide_an_unavailable_variant(self):
        checked = merchant_check(record(currency="EUR",price=2500,available=False), "123456789", 6400)
        self.assertEqual((checked["issue"], checked["orderabilityIssue"]), ("unavailable","out-of-stock"))
        self.assertEqual((checked["sellerCurrency"], checked["sellerAmount"]), ("EUR",25))
        self.assertEqual(checked["reasonCode"], "currency-differs")
        self.assertFalse(checked["priceConflict"])
        for bad in [dict(record(currency="CAD"), currency="USD"), dict(record(),currency="unknown")]:
            check = merchant_check(bad, "123456789",6400)
            self.assertTrue(check["priceConflict"])
            self.assertEqual(check["reasonCode"], "currency-conflict")
            self.assertIsNone(check["sellerCurrency"])
        self.assertEqual(merchant_check(record(quantity_rule={"min":10}),"123456789",6400)["issue"],"unavailable")

    def test_read_only_currency_distinguishes_storefront_market_and_changed_usd(self):
        for currency, expected in [("EUR","shop-catalog-price-reference"), ("USD","merchant-retail-ask"),
                                   (None,"shop-catalog-price-reference")]:
            def fetch(url, *_args, **_kw):
                if url.endswith("robots.txt"):
                    return "User-agent: *\nAllow: /"
                if url.endswith("/cart.js"):
                    return json.dumps({"currency":currency, "token":"not-a-price"})
                if url.endswith(".js"):
                    return json.dumps(record(price=5900))
                return "<html></html>"
            with self.subTest(currency=currency), \
                    patch.object(sourcing,"discover_sellers",return_value=([lead("alpha")], [])), \
                    patch.object(sourcing,"fetch_record",side_effect=fetch):
                rows,checks = sourcing.lookup("Example 25mm F2 Fuji X","Example 25mm F2 Fuji X",time.monotonic()+6)
                row, = rows
                self.assertEqual(row["priceRole"],expected)
                self.assertFalse(row["useForCost"] or row["actionablePrice"])
                self.assertEqual(row["sellerCurrency"],currency)
                self.assertNotIn("not-a-price",str((rows,checks)))
                if currency == "USD":
                    self.assertEqual((row["value"],row["catalogPrice"]),("USD 59.00",64))
                    self.assertEqual(row["calculationInputs"][1]["recordUrl"],"https://alpha.example/cart.js")
                else:
                    self.assertEqual(row["value"],"USD 64.00")
                    self.assertEqual(row["priceConflict"],currency is None)

    def test_same_number_needs_currency_for_merchant_confirmation(self):
        for currency, expected in (("USD", "merchant-retail-ask"), ("EUR", "shop-catalog-price-reference"),
                                   ("", "shop-catalog-price-reference")):
            def fetch(url, *_args, **_kw):
                if url.endswith("robots.txt"):
                    return "User-agent: *\nAllow: /"
                if url.endswith("/25mm.js"):
                    return json.dumps(record())
                return '<script>Shopify.currency = {"active":"'+currency+'"};</script>'
            with self.subTest(currency=currency), \
                    patch.object(sourcing,"discover_sellers",return_value=([lead("alpha")], [])), \
                    patch.object(sourcing,"fetch_record",side_effect=fetch):
                rows,_ = sourcing.lookup("Example 25mm F2 Fuji X","Example 25mm F2 Fuji X",time.monotonic()+6)
                row, = rows
                self.assertEqual(row["priceRole"],expected)
                self.assertEqual(row["sellerCurrency"],currency or None)
                self.assertFalse(row.get("priceConflict"))

    def test_seller_declared_local_offer_requires_same_sku_and_currency(self):
        for sku, currency, actual in [("A-25","USD",True), ("A-25B","USD",False), ("A-25","GBP",False)]:
            def fetch(url, *_args, **_kw):
                if url.endswith("robots.txt"):
                    return "User-agent: *\nDisallow: /cart"
                self.assertNotIn("/cart",url)
                local = "/en-us/" in url
                if url.endswith(".js"):
                    return json.dumps(record(price=6300 if local else 5900,sku=sku if local else "A-25"))
                market = currency if local else "EUR"
                return ('<script>Shopify.currency = {"active":"'+market+'","rate":"1.0"};</script>'
                        '<link rel="alternate" hreflang="en-US" href="/en-us/products/25mm">')
            with self.subTest(sku=sku, currency=currency), patch.object(sourcing,"fetch_record",side_effect=fetch):
                row, check = sourcing._verify(lead("alpha"),"Example 25mm F2 Fuji X",time.monotonic()+6)
                if actual:
                    self.assertEqual(row["value"],"USD 63.00")
                    self.assertEqual(row["recordUrl"],"https://alpha.example/en-us/products/25mm?variant=123456789")
                    self.assertEqual(check["originalSellerCurrency"],"EUR")
                else:
                    self.assertIsNone(row)
                    self.assertEqual(check["reasonCode"],"currency-differs")
        self.assertIsNone(storefront_currency_html('Shopify.currency = {"active":"EUR"}'))
        self.assertIsNone(storefront_currency_html(
            '<script>Shopify.currency={"active":"EUR"};Shopify.currency={"active":"USD"};</script>'))

    def test_lowest_matching_catalog_variant_is_checked_before_cap(self):
        group = [dict(lead(str(i)), catalogPriceCents=8000-i*100) for i in range(8)]
        group.append(dict(lead("0"), catalogPriceCents=5000,variantId="123456700",
                          listing="https://0.example/products/25mm?variant=123456700"))
        with patch.object(sourcing,"discover_sellers",return_value=(group,[])), \
                patch.object(sourcing,"fetch_record",side_effect=SourceHTTPError(429)):
            rows,_ = sourcing.lookup("Example 25mm F2 Fuji X","Example 25mm F2 Fuji X",time.monotonic()+6)
        self.assertEqual([r["amount"] for r in rows],["50.00","73.00","74.00","75.00","76.00"])

    def test_only_original_available_variant_with_agreeing_price(self):
        seller = lead("alpha")
        name = "Example 25mm F2 Fuji X"
        self.assertEqual(sourcing._matching_variant(seller, name, record())[-1], 6400)
        for variant in (record(price=5900), record(available=False), record(title="Sony E"),
                        record(title="Fuji X Pro"), record(title="Fuji X 2 pack")):
            with self.subTest(variant=variant):
                self.assertIsNone(sourcing._matching_variant(seller, name, variant))

    def test_general_product_title_does_not_prove_selected_mount(self):
        seller = lead("alpha")
        product = record(title="Sony E", options=["Sony E", "Black"])
        product["title"] = "Example 25mm F2 lens for Sony E or Fuji X"
        product["variants"][1]["options"] = ["Fuji X", "Black"]
        self.assertIsNone(sourcing._matching_variant(seller, "Example 25mm F2 Fuji X", product))

    def test_blocked_seller_does_not_discard_other_sellers_or_establish_landed_cost(self):
        def fetch(url, *_args, **_kwargs):
            if "alpha" in url:
                raise SourceHTTPError(403)
            return "User-agent: *\nAllow: /" if url.endswith("robots.txt") else json.dumps(dict(record(), currency="USD"))

        with patch.object(sourcing, "discover_sellers", return_value=([lead("alpha"), lead("beta")], [])) as discover, \
                patch.object(sourcing, "fetch_record", side_effect=fetch):
            rows, checks = sourcing.lookup("Example 25mm F2 Fuji X", '"Example 25mm F2 Fuji X"', time.monotonic() + 5)
        self.assertEqual(discover.call_args.kwargs, {"merchant_country": "CN", "limit": 10})
        reference, seller = rows
        self.assertEqual([(row["seller"], row["value"], row["priceRole"]) for row in rows], [
            ("alpha", "USD 64.00", "shop-catalog-price-reference"), ("beta", "USD 64.00", "merchant-retail-ask")])
        self.assertEqual(seller["calculationInputs"][0]["recordUrl"], "https://beta.example/products/25mm.js")
        self.assertEqual(seller["availabilityStatus"], "reported-orderable")
        self.assertEqual(reference["catalogAvailability"], "listed-available")
        self.assertNotIn("availabilityStatus", reference)
        self.assertIn("123456789", reference["recordLocator"])
        self.assertEqual(reference["recordUrl"], "https://alpha.example/products/25mm?variant=123456789")
        self.assertTrue(reference["displayOnly"])
        for row in rows:
            self.assertFalse(row["useForCost"])
            self.assertFalse(row["actionablePrice"])
            self.assertEqual((row["country"], row["catalogMerchantCountry"]), ("US", "CN"))
            self.assertEqual(row["catalogMerchantCountryEvidence"]["sourceName"], "Shop catalog")
            self.assertNotIn("shipsFromCountry", row)
            self.assertNotIn("shipping", row)
        self.assertIn(403, [check.get("httpStatus") for check in checks])

    def test_keeps_catalog_price_as_reference_when_seller_price_moved_and_scope_warned(self):
        def fetch(url, *_args, **_kwargs):
            return "User-agent: *\nAllow: /" if url.endswith("/robots.txt") else json.dumps(record(price=6900))

        with patch.object(sourcing, "discover_sellers", return_value=([lead("alpha")], ["Discover filter was ignored"])), \
                patch.object(sourcing, "fetch_record", side_effect=fetch):
            rows, checks = sourcing.lookup("Example 25mm F2 Fuji X", "Example 25mm F2 Fuji X", time.monotonic() + 5)
        self.assertEqual((rows[0]["priceRole"], rows[0]["value"]), ("shop-catalog-price-reference", "USD 64.00"))
        self.assertNotIn("catalogMerchantCountry", rows[0])
        self.assertIn("opened-no-match", [check["status"] for check in checks])

    def test_catalog_reference_does_not_substitute_a_pack_or_a_barcode(self):
        seller = lead("alpha")
        stamp = "2026-12-10T15:05:00Z"
        self.assertIsNone(sourcing._catalog_reference(seller, "Example 25mm F2 Fuji X 2 pack", stamp, {}))
        self.assertIsNone(sourcing._catalog_reference(seller, "6973251731389", stamp, {}))


if __name__ == "__main__":
    unittest.main()
