import unittest

from completed_sale_records import reviewed_completed_sales
from delivered_offers import DELIVERED, FREIGHT, PREPAID
from resale_economics import documented_pairs
from reviewed_offer_records import reviewed_import_offers
from site_products import boundary


STAMP = "2026-12-08T17:00:00+00:00"
PRODUCT = "TTArtisan 50mm f/2 Fujifilm X"


class ReviewedImportOfferTests(unittest.TestCase):
    def offer(self, product=PRODUCT, route="CN_US", when=STAMP, text=""):
        return reviewed_import_offers(product, route, as_of=when, order_text=text)["rows"]

    def test_portland_landed_cost_preserves_included_tax_and_explicit_free_freight(self):
        price, freight, prepaid, landed = self.offer()
        self.assertEqual((freight["priceRole"], freight["amount"]), (FREIGHT, "0.00"))
        self.assertEqual(prepaid["priceRole"], PREPAID)
        self.assertNotIn("amount", prepaid)
        self.assertEqual((landed["priceRole"], landed["amount"], landed["postalCode"]), (DELIVERED, "79.00", "97201"))
        self.assertEqual(price["observationDate"], "2026-12-08")
        self.assertTrue(all(row.get("recordLocator") and row.get("recordUrl") for row in landed["calculationInputs"]))

    def test_rejects_other_mount_postal_scope_route_and_expired_price(self):
        self.assertEqual(self.offer("TTArtisan 50mm f/2 Sony E"), [])
        self.assertEqual(self.offer({"name": PRODUCT, "condition": "used"}), [])
        for destination in ("price to ZIP 90210", "delivered to California"):
            only_price, = self.offer(text=destination)
            self.assertEqual(only_price["priceRole"], "merchant-retail-ask")
            self.assertNotIn("postalCode", only_price)
        self.assertEqual(self.offer(route="US_CN"), [])
        self.assertEqual(self.offer(when="2026-12-09T04:00:00+00:00"), [])

    def test_pairs_match_condition_and_variant_and_keep_dated_sale(self):
        landed = self.offer()[-1]
        sold = reviewed_completed_sales(PRODUCT, "CN_US", as_of=STAMP)["rows"][0]
        paired = documented_pairs([sold, landed], "CN_US", "eBay", boundary(STAMP))
        self.assertEqual([(sale["amount"], cost["amount"]) for sale, cost in paired], [("75.00", "79.00")])
        self.assertEqual(sold["observationDate"], "2026-10-18")
        for discordant in ({"condition": "used"}, {"mpn": "F5020-B-E"}, {"packQuantity": 2}):
            self.assertEqual(documented_pairs([sold, {**landed, **discordant}], "CN_US", "eBay", boundary(STAMP)), [])
        self.assertEqual(documented_pairs([sold, landed, {**landed, "amount": "89.00"}], "CN_US", "eBay", boundary(STAMP)), [])

    def test_exact_openelab_kit_uses_separate_official_shipping_and_clearance(self):
        price, freight, prepaid, landed = self.offer("FNIRSI HS-02A soldering iron")
        self.assertEqual((price["amount"], freight["amount"], landed["amount"]), ("57.79", "0.00", "57.79"))
        self.assertNotEqual(price["recordUrl"], freight["recordUrl"])
        self.assertTrue(landed["bundleKey"])
        self.assertIn("Customs & Taxes", prepaid["recordLocator"])
        self.assertEqual(self.offer("FNIRSI HS-02A 6-tip kit"), [])

    def test_exact_simplified_chinese_card_keeps_printing_condition_and_gallery_proof(self):
        product = "Nykthos, Shrine to Nyx THS #223 Simplified Chinese"
        price, freight, prepaid, landed = self.offer(product)
        self.assertEqual((price["amount"], freight["amount"], landed["amount"]), ("29.99", "10.00", "39.99"))
        self.assertEqual((landed["condition"], landed["bundleKey"], landed["postalCode"]), ("Near Mint", "mtg-CS-NF", "97201"))
        self.assertEqual(prepaid["value"], "Included in the offer")
        self.assertTrue(any(row["recordLocator"] == "Original listing · single gallery image" for row in landed["calculationInputs"]))
        self.assertEqual(self.offer(product.replace("Simplified", "Traditional")), [])
        self.assertEqual(self.offer({"name": product.replace("Simplified", "Traditional"), "mpn": landed["mpn"]}), [])
        self.assertEqual(self.offer({"name": product, "bundleKey": "mtg-CT-NF"}), [])
        self.assertEqual(self.offer({"name": product, "condition": "Lightly Played"}), [])
        self.assertEqual(self.offer(product, when="2026-12-09T04:57:00+00:00"), [])
