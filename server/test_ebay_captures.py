import unittest
from unittest.mock import patch

from ebay_listings import captured_offer


NOW = "2026-12-07T20:45:00+00:00"
CAPTURE = """Estimate this product with the figures below.
eBay listing capture
Item URL: https://www.ebay.com/itm/326768847578
Product: Three-piece mower blade kit
Condition: New
Capture date: 2026-12-08
Pack size: 3
Asking price: US $48.65
Buyer shipping: Free shipping
Buyer destination: US 30349
Buyer quantity: 1
Listing sold: 11"""


def parse(text=CAPTURE):
    return captured_offer(text, as_of=NOW)


class CapturedListingTests(unittest.TestCase):
    def test_exact_item_price_shipping_count_and_observation_date(self):
        with patch("ebay_listings.read_public", side_effect=AssertionError("A pasted capture should never fetch the listing")):
            record = parse()
        self.assertEqual(record["issues"], [])
        self.assertEqual(record["itemId"], "326768847578")
        price, shipping, sold = record["rows"]
        self.assertEqual([price["value"], shipping["value"], sold["value"]], ["USD 48.65", "USD 0.00", "11"])
        self.assertEqual(price["recordLocator"], "eBay item 326768847578 · capture line 8 · asking price")
        self.assertEqual(shipping["postalCode"], "30349")
        self.assertEqual(shipping["quantity"], 1)
        self.assertIn("listing as a whole", sold["conditions"])
        for row in record["rows"]:
            self.assertEqual(row["observationDate"], "2026-12-08")
            self.assertEqual(row["packSize"], 3)
            self.assertEqual(row["recordUrl"], record["url"])
            self.assertEqual(row["status"], "user-provided")
            self.assertFalse(row["useForCost"])
            self.assertFalse(row["actionablePrice"])

    def test_ambiguous_price_and_unscoped_shipping_leave_sold_intact(self):
        record = parse(CAPTURE.replace("Buyer destination: US 30349", "Buyer destination: US") + "\nAsking price: US $54.49")
        self.assertEqual([r["priceRole"] for r in record["rows"]], ["captured-ebay-listed-sold"])
        self.assertTrue(any("conflicting asking price" in issue for issue in record["issues"]))
        self.assertTrue(any("destination ZIP" in issue for issue in record["issues"]))

    def test_preserves_exact_variant_and_count_scope(self):
        record = parse(CAPTURE.replace("/326768847578", "/326768847578?hash=123&var=123456789012") + "\nVariant: Size 8")
        price, _, sold = record["rows"]
        self.assertEqual(price["recordUrl"], "https://www.ebay.com/itm/326768847578?var=123456789012")
        self.assertTrue(price["variant"].endswith("Size 8"))
        self.assertEqual(sold["variant"], record["name"])
        self.assertIn("units sold by variant", sold["conditions"])

    def test_other_sites_invalid_dates_and_multiple_records_cannot_generate_figures(self):
        for text in (CAPTURE.replace("www.ebay.com/", "www.ebay.com.example.org/"),
                     CAPTURE.replace("2026-12-08", "2026-12-08T14:00:00+08:00"),
                     CAPTURE + "\neBay listing capture\nItem URL: https://www.ebay.com/itm/578123456789"):
            with self.subTest(text=text):
                result = parse(text)
                self.assertFalse(result["rows"])
                self.assertTrue(result["issues"])

    def test_never_substitutes_seller_totals_or_quantities_in_stock(self):
        record = parse(CAPTURE.replace("Listing sold: 11", "Seller sold: 45,000\n11 available\nSold for: US $40.00"))
        self.assertEqual(len(record["rows"]), 2)
        self.assertFalse(any(row["priceRole"] == "captured-ebay-listed-sold" for row in record["rows"]))
        self.assertIsNone(parse("Compare eBay prices for blade kits"))

    def test_currency_and_maliciously_long_counts_are_withheld(self):
        record = parse(CAPTURE.replace("11", "111," * 4500 + "999") + "\nCurrency: CAD")
        self.assertFalse(record["rows"])
        self.assertTrue(any("exact count" in issue for issue in record["issues"]))
