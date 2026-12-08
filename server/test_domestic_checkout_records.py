import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from competitor_analysis import attach_competitor_analysis
from domestic_checkout_records import CHECKOUT_DELIVERED, CHECKOUTS, LIVE_MODE, PRODUCTS, catalog_item, checkout_evidence
from resale_economics import OREGON_TAX, PORTLAND_ZIP


CHECKED = "2026-12-08T18:17:00+00:00"


def comparison(name):
    evidence = checkout_evidence(name, "CN_US", as_of=CHECKED)
    return attach_competitor_analysis({"checkedAt": CHECKED, "title": name, "direction": "CN_US",
                                       "economicInputs": {"quantity": 1},
                                       "sections": [{"items": evidence["observations"] + evidence["facts"]}]})["competitorAnalysis"]


class DomesticCheckoutTests(unittest.TestCase):
    def test_aeropress_ranks_standard_shipping_and_keeps_promotion_separate(self):
        standard, promo = comparison("AeroPress")["currencyGroups"]
        self.assertEqual(standard["deliveredSellerCount"], 4)
        self.assertEqual(standard["shippingDestination"], PORTLAND_ZIP)
        self.assertEqual(standard["bestDeliveredOffer"]["seller"], "Equator Coffees")
        self.assertEqual(standard["bestDeliveredOffer"]["landedRecord"]["value"], "USD 47.18")
        self.assertEqual(standard["offers"][0]["seller"], "Equator Coffees")
        self.assertIsNone(promo["bestDeliveredOffer"])
        self.assertEqual(promo["offers"][0]["landedRecord"]["value"], "USD 39.91")
        self.assertIn("holiday", promo["offers"][0]["couponConditions"])

    def test_ifixit_same_model_has_two_quotes_and_auditable_tax(self):
        result = comparison("iFixit Mako Driver Kit")
        group, = result["currencyGroups"]
        self.assertEqual(group["deliveredSellerCount"], 2)
        self.assertEqual(group["bestDeliveredOffer"]["seller"], "iFixit")
        self.assertEqual({row["mpn"] for row in group["offers"]}, {"IF145-299-4"})
        self.assertEqual({row["seller"]: row["landedRecord"]["value"] for row in group["offers"]},
                         {"iFixit": "USD 40.95", "Altex Computers & Electronics": "USD 56.02"})
        for row in group["offers"]:
            cost = row["landedRecord"]
            self.assertEqual(cost["priceRole"], CHECKOUT_DELIVERED)
            self.assertEqual(cost["salesTax"], "USD 0.00")
            self.assertTrue(any(component["recordUrl"] == OREGON_TAX for component in cost["calculationInputs"]))
        self.assertIn("lowest verified delivered price", result["summary"])

    def test_quotes_respect_product_direction_destination_quantity_and_age(self):
        name = "iFixit Mako Driver Kit"
        for quantity, order in ((1, "Ship to 10001"), (1, "ZIP code 10001"), (1, "Delivered to California"),
                                (1, "Ship it to Portland, Maine"), (2, "Two kits")):
            with self.subTest(quantity=quantity, order=order):
                result = checkout_evidence(name, "CN_US", as_of=CHECKED, quantity=quantity, order_text=order)
                self.assertEqual(len(result["observations"]), 2)
                self.assertEqual(result["facts"], [])
        for subject, direction, stamp in (
            (name, "US_CN", CHECKED), (name, "CN_US", "2026-12-09T09:00:00+00:00"),
            ({"name": name, "mpn": "IF145-392-5"}, "CN_US", CHECKED),
            ("AeroPress Go", "CN_US", CHECKED), ("iFixit Manta Driver Kit", "CN_US", CHECKED),
        ):
            with self.subTest(subject=subject, direction=direction, stamp=stamp):
                self.assertFalse(checkout_evidence(subject, direction, as_of=stamp)["observations"])

    def test_expired_checkout_can_refresh_only_price_and_stock_for_exact_variant(self):
        key = "aeropress-original-85a01"
        product, quote = PRODUCTS[key], CHECKOUTS[key][0]
        variant = {"id": 43833842598131, "price": 4295, "available": True, "sku": "85A01", "barcode": "085276000855"}
        wrong_variant = {**variant, "id": 43833842598132, "price": 2995}
        args = product, quote
        row = catalog_item(*args, {"variants": [wrong_variant, variant]}, CHECKED)
        self.assertEqual(row["value"], "USD 42.95")
        self.assertEqual(row["priceRole"], "merchant-retail-ask")
        self.assertNotIn("postalCode", row)
        self.assertIsNone(catalog_item(*args, {"variants": [wrong_variant]}, CHECKED))
        self.assertIsNone(catalog_item(*args, {"variants": [{**variant, "available": False}]}, CHECKED))

    def test_expired_checkout_rechecks_shipping_and_tax_and_ranks_the_new_totals(self):
        now = datetime.now(timezone.utc)
        stamp = now.isoformat()
        name = "iFixit Mako Driver Kit"
        key = "ifixit-mako-if145-299-4"
        old = [{**quote, "checkedAt": (now - timedelta(hours=13)).isoformat()} for quote in CHECKOUTS[key]]
        law = {"label": "Oregon general sales tax", "sourceName": "Oregon Department of Revenue", "status": "sourced",
               "value": "USD 0.00", "recordUrl": OREGON_TAX, "recordLocator": "About sales tax in Oregon", "checkedAt": stamp}

        def live_read(origin, listing, variant, **scope):
            endpoint = origin + "/api/ucp/mcp"
            amounts = {"44820447396057": ("39.95", "8.50", None, "48.45"),
                       "43054881046717": ("59.99", "0.00", "0.00", "59.99")}
            if variant not in amounts:
                return {"quote": None, "attempts": []}
            price, shipping, tax, total = amounts[variant]
            return {"quote": {"checkedAt": stamp, "price": price, "shipping": shipping, "tax": tax, "duty": None, "total": total,
                              "variantId": variant, "quantity": 1, "country": "US", "currency": "USD", "postalCode": PORTLAND_ZIP,
                              "priceLocator": "Cart line item", "shippingLocator": "Cart shipping detail", "shippingTerms": "Ground delivery",
                              "taxLocator": "Cart taxes" if tax is not None else None, "totalLocator": "Cart total", "recordUrl": endpoint},
                    "attempts": []}

        with (patch.dict(CHECKOUTS, {key: old}), patch.dict("os.environ", {"AISSISTLY_OFFLINE": ""}),
              patch("domestic_ucp.lookup_domestic_ucp", side_effect=live_read),
              patch("domestic_checkout_records.oregon_tax_rule", return_value=(law, {"status": "confirmed"})),
              patch("domestic_checkout_records.refresh_catalog_item", return_value=(None, {"status": "unavailable"}))):
            evidence = checkout_evidence(name, "CN_US", as_of=stamp)
        result = attach_competitor_analysis({"checkedAt": stamp, "title": name, "direction": "CN_US",
                                             "economicInputs": {"quantity": 1},
                                             "sections": [{"items": evidence["observations"] + evidence["facts"]}]})["competitorAnalysis"]
        group, = result["currencyGroups"]
        self.assertEqual(group["deliveredSellerCount"], 2)
        self.assertEqual(group["bestDeliveredOffer"]["seller"], "Coastal Tool")
        self.assertEqual(group["bestDeliveredOffer"]["landedRecord"]["value"], "USD 48.45")
        for row in group["offers"]:
            self.assertEqual(row["evidenceMode"], LIVE_MODE)
            self.assertEqual(row["landedRecord"]["checkedAt"], stamp)
            self.assertEqual(row["landedRecord"]["salesTax"], "USD 0.00")
