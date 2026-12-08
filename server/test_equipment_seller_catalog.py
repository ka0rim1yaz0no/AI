import unittest
from datetime import timedelta

from delivered_offers import DELIVERED, FREIGHT, PREPAID, current_offer
from equipment_seller_catalog import REVIEWED_AT, eligible_equipment_sellers, lookup_equipment_sellers
from site_products import boundary


class EquipmentSellerCatalogTests(unittest.TestCase):
    def lookup(self, name="FNIRSI HS-02A soldering iron kit", direction="CN_US", *, hours=1, order_text=""):
        return lookup_equipment_sellers(name, direction, as_of=boundary(REVIEWED_AT) + timedelta(hours=hours),
                                        order_text=order_text)

    def test_product_name_checks_independent_alternative_bundles(self):
        report = self.lookup()
        offers = [row for row in report["rows"] if row["priceRole"] == "merchant-comparable-ask"]
        self.assertEqual([(r["seller"], r["amount"]) for r in offers], [("FNIRSI", "35.99"), ("PHONEFIX", "29.99"), ("FNIRSI", "55.99")])
        self.assertEqual(len({row["bundleKey"] for row in offers}), 3)
        self.assertTrue(all(row["recordUrl"] and row["recordLocator"] and row["alternativeBundle"] for row in offers))
        self.assertTrue(all(row["displayOnly"] and not row["useForCost"] and row["packQuantity"] == 1 for row in offers))
        self.assertTrue(all(row["status"] == "link-only" and "Section 12" in row["reason"] for row in report["attempts"]))

    def test_checkout_only_freight_never_becomes_zero_or_landed_cost(self):
        rows = self.lookup()["rows"]
        self.assertFalse(any(row["priceRole"] in {DELIVERED, FREIGHT, PREPAID} for row in rows))
        policies = [row for row in rows if row["priceRole"] == "alternate-seller-delivery-policy"]
        self.assertEqual(len(policies), 1)
        self.assertIn("checkout", policies[0]["value"])
        self.assertNotIn("amount", policies[0])
        self.assertIn("paid by the buyer", policies[0]["calculationInputs"][0]["value"])

    def test_observed_domestic_shipping_is_bound_to_exact_variant_and_zip(self):
        rows = self.lookup()["rows"]
        shipping = [r for r in rows if r["priceRole"] == "alternate-seller-shipping-rate"]
        delivered = [r for r in rows if r["priceRole"] == "alternate-domestic-delivered-price"]
        self.assertEqual(len(shipping), 2)
        self.assertEqual([r["amount"] for r in delivered], ["35.99", "55.99"])
        for row, total, variant_id in zip(shipping, delivered, ("45192934654170", "45192934785242")):
            self.assertEqual((row["shipsFromCountry"], row["country"], row["amount"], row["postalCode"]), ("US", "US", "0.00", "97201"))
            self.assertIn(variant_id, row["recordUrl"])
            self.assertIn("3–7 days", row["recordLocator"])
            self.assertFalse(row["useForCost"])
            self.assertEqual(row["offerRecordLocator"], total["offerRecordLocator"])
            self.assertIn("USD 0.00 freight", total["formula"])
            self.assertIn("oregon.gov", total["calculationInputs"][-1]["recordUrl"])
            self.assertFalse(total["useForCost"])
        different_zip = self.lookup(order_text="Deliver to ZIP 90210")["rows"]
        self.assertFalse(any(r["priceRole"] in {"alternate-seller-shipping-rate", "alternate-domestic-delivered-price"} for r in different_zip))

    def test_older_catalog_capture_does_not_become_current_stock(self):
        clock = boundary(REVIEWED_AT) + timedelta(hours=1)
        official, phonefix, _ = [r for r in self.lookup()["rows"] if r["priceRole"] == "merchant-comparable-ask"]
        self.assertTrue(current_offer(official, clock))
        self.assertFalse(current_offer(phonefix, clock))
        self.assertNotIn("observationDate", phonefix)
        self.assertIn("previous week", phonefix["observationDateBasis"])

    def test_scope_and_expiry_fail_closed(self):
        self.assertTrue(eligible_equipment_sellers({"name": "FNIRSI HS02A soldering iron"}, "CN_US"))
        for name in ("FNIRSI HS-02B", "FNIRSI HS-02A and HS-02B", "FNIRSI HS-02A stand only", "OXO Good Grips"):
            self.assertEqual(self.lookup(name), {"rows": [], "attempts": []})
        self.assertEqual(self.lookup(direction="US_CN"), {"rows": [], "attempts": []})
        self.assertEqual(self.lookup(hours=-1), {"rows": [], "attempts": []})
        self.assertEqual(self.lookup(hours=13)["rows"], [])
        self.assertEqual(len(self.lookup(hours=13)["attempts"]), 2)
