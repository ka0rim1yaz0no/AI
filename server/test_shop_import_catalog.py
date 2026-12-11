import json
import time
import unittest
from unittest.mock import patch

import shop_import_catalog as sourcing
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
            return "User-agent: *\nAllow: /" if url.endswith("robots.txt") else json.dumps(record())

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
