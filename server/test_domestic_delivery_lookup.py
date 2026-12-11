import time
import unittest
from unittest.mock import patch

from domestic_delivery_lookup import catalog_variant, discover_checkout, groups_to_quote, supported_name
from shop_catalog import candidates


GTIN = "820933110252"
NAME = "Blackwing 602 Pencils 12 pack"
ID = 34567890123456


def lead(number=1):
    origin = f"https://seller{number}.example"
    return {"title": "Blackwing 602 Pencils (Set of 12)", "origin": origin, "optionLabels": [], "variantId": str(ID),
            "listing": f"{origin}/products/pencils?variant={ID}", "merchantDomain": f"seller{number}.myshopify.com", "seller": f"Seller {number}"}


def listing(*, title="Blackwing 602 Pencils (Set of 12)", option="Default Title", **changes):
    return {"title": title, "vendor": "Blackwing", "variants": [{
        "id": ID, "title": option, "barcode": GTIN, "requires_shipping": True, "available": True, **changes
    }]}


class DomesticDeliveryLookupTests(unittest.TestCase):
    def test_exact_pack_binds_the_retailers_live_variant(self):
        match = catalog_variant(listing(), lead(), NAME)
        self.assertEqual(match["product"]["gtin"], "00" + GTIN)
        self.assertEqual(match["packCount"], 12)
        self.assertIsNone(catalog_variant(listing(title="Blackwing 602 Pencils", option="Single"), lead(), NAME))
        self.assertIsNone(catalog_variant(listing(title="Blackwing 602 Shorty Pencils (Set of 12)"), lead(), NAME))
        self.assertIsNone(catalog_variant(listing(quantity_rule={"min": 6}), lead(), NAME))
        self.assertIsNone(catalog_variant(listing(requires_selling_plan=True), lead(), NAME))
        self.assertIsNone(catalog_variant(listing(available=False), lead(), NAME))

    def test_web_item_with_multiple_matching_variants_stays_ambiguous(self):
        base = lead()
        base["variantId"] = ""
        base["listing"] = base["listing"].partition("?")[0]
        product = listing(option="Black")
        product["variants"].append({**product["variants"][0], "id": ID + 1, "title": "Blue"})
        self.assertIsNone(catalog_variant(product, base, NAME))
        self.assertTrue(catalog_variant(product, base, NAME + " black")["listing"].endswith(str(ID)))

    def test_conflicting_options_and_pack_counts_never_share_a_price_rank(self):
        first = catalog_variant(listing(option="Black"), lead(), NAME)
        second = catalog_variant(listing(option="Blue"), lead(2), NAME)
        self.assertEqual([len(group) for group in groups_to_quote([first, second])], [1, 1])
        second["traits"] = first["traits"]
        self.assertEqual([len(group) for group in groups_to_quote([first, second])], [2])

    def test_no_rate_from_first_sellers_continues_to_next_independent_batch(self):
        scans = [lead(number) for number in range(1, 5)]

        def verify(candidate, name, deadline):
            return catalog_variant(listing(), candidate, name), {"sourceName": candidate["seller"]}

        def quote(candidate, product, tax, deadline):
            seller = candidate["seller"]
            rows = [] if seller != "Seller 4" else [{"seller": seller, "recordUrl": candidate["listing"]}]
            return rows, [{"sourceName": seller, "status": "confirmed" if rows else "unavailable"}]

        with (patch("domestic_delivery_lookup.discover_sellers", return_value=(scans, [])),
              patch("domestic_delivery_lookup.web_sellers", return_value=[]),
              patch("domestic_delivery_lookup.oregon_tax_rule", return_value=({}, {"sourceName": "Oregon"})),
              patch("domestic_delivery_lookup.read_variant", side_effect=verify),
              patch("domestic_delivery_lookup.request_quote", side_effect=quote) as called):
            rows, attempts = discover_checkout(NAME, time.monotonic() + 5)
        self.assertEqual(called.call_count, 4)
        self.assertEqual(rows[0]["seller"], "Seller 4")
        self.assertEqual(attempts[-1]["status"], "confirmed")

    def test_trade_lane_rejects_book_bundle_before_opening_a_shipping_cart(self):
        from tradelane_identity import book_bundle_mismatch

        candidate = {**lead(),"product":{"variant":"The Empyrean Series Fourth Wing, Iron Flame and Onyx Storm"}}
        with (patch("domestic_delivery_lookup.discover_sellers",return_value=([], [])),
              patch("domestic_delivery_lookup.web_sellers",return_value=[lead()]),
              patch("domestic_delivery_lookup.oregon_tax_rule",return_value=({}, {"sourceName":"Oregon"})),
              patch("domestic_delivery_lookup.read_variant",return_value=(candidate, {"sourceName":"Book retailer"})),
              patch("domestic_delivery_lookup.request_quote") as quote):
            rows, attempts = discover_checkout("Fourth Wing",time.monotonic()+5,
                                               reject_variant=lambda title: book_bundle_mismatch("Fourth Wing",title))
        quote.assert_not_called()
        self.assertEqual(rows,[])
        self.assertIn("different product or edition",[attempt["status"] for attempt in attempts if "status" in attempt])

    def test_shop_results_require_exact_product_variant_and_canonical_merchant(self):
        result = {"id": f"gid://shopify/ProductVariant/{ID}", "url": lead()["listing"], "price": {"amount": 1340, "currency": "USD"},
                  "availability": {"available": True}, "seller": {"domain": "pencils.myshopify.com", "name": "Pencil Store"}}
        document = {"products": [{"title": NAME, "variants": [result, {**result, "url": lead()["listing"] + "9"},
                                                               {**result, "seller": {"domain": "shop.example"}}]}]}
        exact, = candidates(document)
        self.assertEqual(exact["variantId"], str(ID))

    def test_benchmark_requires_one_unit_and_excludes_other_destinations(self):
        self.assertEqual(supported_name(NAME, "CN_US", 1, ""), NAME)
        self.assertEqual(supported_name(NAME, "CN_US", 1, "ship to 10001"), "")
        self.assertEqual(supported_name(NAME, "CN_US", 2, ""), "")
        self.assertEqual(supported_name(NAME, "US_CN", 1, ""), "")
        self.assertEqual(supported_name("password example", "CN_US", 1, ""), "")
