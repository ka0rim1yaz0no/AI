import unittest
from unittest.mock import patch

from completed_sale_records import (CHECKED_AT, METHOD, MOTOR_CHECKED_AT, SAMBA_CHECKED_AT, reviewed_comparable_badge,
                                    reviewed_completed_sales)
from site_products import boundary


AS_OF = "2026-12-08T16:00:00+00:00"


class CompletedSaleRecordsTests(unittest.TestCase):
    def test_reviews_cover_exact_independent_categories_without_marketplace_requests(self):
        cases = (
            ("TTArtisan 50mm f/2 Fujifilm X", "75.00", "157180769165", "2026-10-18", "Photography"),
            ("OXO Good Grips Swivel Peeler", "5.99", "406911819438", "2026-09-21", "Kitchen"),
            ("Hiya Toys EBG0187", "69.99", "117490601674", "2026-11-19", "Collectibles"),
            ("xTool O1 Rigid White UV Ink 290 mL", "170.00", "287709330780", "2026-11-06", "Printing supplies"),
        )
        for name, amount, item, sold, category in cases:
            with self.subTest(name=name), patch("sources.read_public", side_effect=AssertionError("unexpected request")):
                result = reviewed_completed_sales(name, "CN_US", as_of=AS_OF)
                row, = result["rows"]
                check, = result["attempts"]
                url = "https://www.ebay.com/itm/" + item
                self.assertEqual((row["amount"], row["recordUrl"], row["observationDate"], row["category"]),
                                 (amount, url, sold, category))
                self.assertEqual((row["evidenceMode"], row["checkedAt"], row["marketplace"], row["priceBasis"]),
                                 (METHOD, CHECKED_AT, "ebay-us", "item-only"))
                self.assertEqual((row["country"], row["quantity"], row["packQuantity"]), ("US", 1, 1))
                self.assertEqual((check["checkedAt"], check["url"]), (CHECKED_AT, url))
                self.assertGreaterEqual(len(row["calculationInputs"]), 1)
                self.assertNotIn("sellerPlan", row)
                self.assertNotIn("shippingAmount", row)

    def test_alias_does_not_override_a_conflicting_variant_condition_pack_or_market(self):
        name = "TTArtisan 50mm f/2 Fujifilm X"
        for product in (
            "TTArtisan 50mm f/2 Sony E",
            "TTArtisan 50mm f/2",
            "used " + name,
            {"name": name, "kind": "photo category"},
            {"name": name, "mpn": "F5020-B-E"},
            {"name": name, "packQuantity": 2},
            {"name": name, "condition": "used"},
            {"name": "Open box lens", "mpn": "F5020-B-X"},
        ):
            self.assertEqual(reviewed_completed_sales(product, "CN_US", as_of=AS_OF)["rows"], [])
        self.assertEqual(reviewed_completed_sales(name, "US_CN", as_of=AS_OF)["rows"], [])
        self.assertEqual(reviewed_completed_sales(name, "CN_US", as_of=AS_OF, marketplace="Mercari")["rows"], [])
        self.assertTrue(reviewed_completed_sales(name, "CN_US", as_of=AS_OF, marketplace="eBay")["rows"])

    def test_review_and_sale_dates_are_not_refreshed_as_current(self):
        name = "OXO Good Grips Swivel Peeler"
        self.assertFalse(reviewed_completed_sales(name, "CN_US", as_of="2026-12-08T15:59:13Z")["rows"])
        recent, = reviewed_completed_sales(name, "CN_US", as_of="2026-12-19T00:00:00Z")["rows"]
        self.assertEqual(recent["checkedAt"], CHECKED_AT)
        self.assertFalse(reviewed_completed_sales(name, "CN_US", as_of="2026-12-20T00:00:00Z")["rows"])

    def test_exact_sale_url_and_model_number(self):
        for identity in (
            "https://www.ebay.com/itm/157180769165",
            {"url": "https://ebay.com/itm/TTArtisan-Lens/157180769165?foo=bar"},
            "F5020-B-X",
            {"name": "Photo lens", "mpn": "F5020-B-X", "brand": "TTArtisan", "condition": "new"},
            {"name": "Photo lens", "sku": "F5020-B-X"},
        ):
            row, = reviewed_completed_sales(identity, "CN_US", as_of=AS_OF)["rows"]
            self.assertEqual((row["mpn"], row["categoryId"]), ("F5020-B-X", "3323"))
            self.assertEqual((row["gtin"], row["packagedWeightLb"]), ("6973251731389", "0.725"))
            self.assertEqual(row["calculationInputs"][1]["recordLocator"], "Packaging Info · Package Weight")

    def test_motor_nuclear_dated_price_is_not_a_marketwide_count(self):
        row, = reviewed_completed_sales("Motor Nuclear MNP-XH04 Ne Zha Model Kit", "CN_US",
                                         as_of="2026-12-08T16:05:00Z")["rows"]
        self.assertEqual((row["transactionId"], row["amount"], row["observationDate"], row["checkedAt"]),
                         ("377232569465", "99.99", "2026-10-16", MOTOR_CHECKED_AT))
        self.assertEqual((row["currency"], row["categoryId"], row["quantity"]), ("USD", "262324", 1))
        self.assertNotIn("soldCount", row)

    def test_comparable_listing_badge_preserves_its_unpublished_observation_date(self):
        before = boundary("2026-12-10T17:00:59Z")
        after = boundary("2026-12-10T17:01:01Z")
        comparable, = reviewed_completed_sales("FNIRSI HS-02A kit", "CN_US", as_of=after)["rows"]
        self.assertIsNone(reviewed_comparable_badge(comparable,before))
        badge = reviewed_comparable_badge(comparable,after)
        self.assertEqual(badge["checkedAt"],"2026-12-10T17:01:00+00:00")
        self.assertEqual(comparable["checkedAt"],"2026-12-08T16:43:00+00:00")
        self.assertEqual(badge["value"],"8 sold · cumulative eBay listing badge")
        self.assertEqual(badge["recordUrl"],comparable["recordUrl"])
        self.assertIn("snapshot date are unpublished",badge["conditions"])
        self.assertTrue(badge["comparisonOnly"])
        self.assertFalse(badge["useForCost"])
        for field in ("observationDate","periodStart","periodEnd","amount","soldCount","transactionId"):
            self.assertNotIn(field,badge)

    def test_rigol_name_finds_the_used_us_sale_and_preserves_bundle_scope(self):
        as_of = "2026-12-08T17:25:00Z"
        name = "Rigol DS1054Z"
        for prompt in (name, f"Used {name}", f"{name} pre-owned"):
            row, = reviewed_completed_sales(prompt, "CN_US", as_of=as_of)["rows"]
            self.assertEqual((row["transactionId"], row["amount"], row["observationDate"], row["condition"]),
                             ("178564848266", "273.06", "2026-11-19", "used"))
            self.assertEqual(row["bundleKey"], "ds1054z-used-with-probe-leads-and-power-cable")
            self.assertNotIn("packagedWeightLb", row)
            self.assertIn("3.8 kg", row["calculationInputs"][1]["value"])
        for product in (
            f"New {name}",
            f"{name} for parts",
            {"name": name, "condition": "new"},
            {"name": name, "bundleKey": "body-only"},
        ):
            self.assertEqual(reviewed_completed_sales(product, "CN_US", as_of=as_of)["rows"], [])

    def test_evidence_is_isolated_between_requests(self):
        lookup = lambda: reviewed_completed_sales("F5020-B-X", "CN_US", as_of=AS_OF)["rows"][0]
        lookup()["calculationInputs"][0].clear()
        self.assertTrue(lookup()["calculationInputs"][0]["recordUrl"])

    def test_samba_name_returns_one_scoped_sale_and_excludes_other_sizes(self):
        for name in ("Adidas Samba", "Adidas Samba OG B75806 men's US 6.5", "Adidas Samba OG B75806 US men's 6.5"):
            row, = reviewed_completed_sales(name, "CN_US", as_of=SAMBA_CHECKED_AT)["rows"]
            self.assertEqual((row["transactionId"], row["amount"], row["observationDate"]),
                             ("206094248361", "72.00", "2026-09-25"))
            self.assertEqual((row["size"], row["sizeSystem"], row["sizeAudience"], row["condition"]),
                             ("6.5", "US", "men", "new with box"))
        for subject in ({"name":"Adidas Samba OG US 8", "mpn":"B75806"},
                        {"name":"Adidas Samba OG", "mpn":"B75806", "size":"6.5", "sizeSystem":"UK"},
                        {"name":"Adidas Samba OG", "mpn":"B75806", "size":"6.5W"},
                        {"name":"Adidas Samba OG", "mpn":"B75806", "condition":"used"}):
            self.assertEqual(reviewed_completed_sales(subject, "CN_US", as_of=SAMBA_CHECKED_AT)["rows"], [])
