import json
import unittest
from unittest.mock import patch

from delivered_offers import BEFORE_DUTIES, DELIVERED, bind_delivery
from duty_paid_merchants import DFROBOT, POLICY, lookup_duty_paid_offer


ITEM = DFROBOT + "/product-2231.html"
SEARCH = DFROBOT + "/search-dfr0654-f.html"
PAGE = """<h2>USA Site Shipping Method</h2><table><tr>
<td>Partial or all products that are out of stock in US warehouse</td><td>CN warehouse</td>
<td>US Direct Line (DDP)</td><td>Pre-paid by DFRobot (No additional fees)</td><td>Contiguous U.S.</td>
<td>10-17</td><td>www.17track.net/en</td><td>&lt; 3KG</td><td>&lt; 300USD</td>
</tr></table>"""


def listing(destination="Contiguous United States", terms="DDP", rate="8.35", warehouse="CN", **changes):
    details = {"name": "US Direct Line (DDP)", "shippingTerms": terms, "orderQuantity": 1,
               "shippingDestination": {"addressCountry": "US", "name": destination},
               "shippingOrigin": {"addressCountry": warehouse},
               "shippingRate": {"currency": "USD", "value": rate}, "weight": {"value": "0.027", "unitCode": "KGM"}}
    offer = {"@type": "Offer", "url": ITEM, "priceCurrency": "USD", "price": "10.50",
             "availability": "https://schema.org/InStock", "itemCondition": "https://schema.org/NewCondition",
             "shippingDetails": details, **changes}
    product = {"@type": "Product", "sku": "DFR0654-F", "name": "FireBeetle 2 ESP32-E with Header",
               "brand": {"name": "DFRobot"}, "offers": offer}
    return '<script type="application/ld+json">' + json.dumps(product) + '</script>'


class DutyPaidMerchantTests(unittest.TestCase):
    def lookup(self, item, *, policy=PAGE, order_text="", subject="DFRobot DFR0654-F"):
        pages = {DFROBOT + "/robots.txt": "User-agent: *\nAllow: /\n", SEARCH: f'<a href="/product-2231.html">Item</a>',
                 POLICY: policy, ITEM: item}
        with patch("duty_paid_merchants.fetch_record", side_effect=lambda url, *args, **kwargs: pages[url]):
            return lookup_duty_paid_offer(subject, "CN_US", order_text=order_text)["rows"]

    def test_named_sku_combines_exact_price_freight_and_scoped_seller_prepaid_import_charges(self):
        rows = self.lookup(listing())
        results = bind_delivery(rows, "CN_US")
        landed = next(row for row in results if row["priceRole"] == DELIVERED)
        self.assertEqual(landed["amount"], "18.85")
        self.assertEqual(landed["sku"], "DFR0654-F")
        self.assertEqual(landed["destinationPostalScope"], "Contiguous United States street address")
        self.assertEqual(landed["calculationInputs"][-1]["recordUrl"], POLICY)

    def test_general_policy_alone_cannot_set_shipping_to_zero_or_recognize_a_delivery_option(self):
        rows = self.lookup(listing(shippingDetails={"weight": "0.027 kg"}))
        self.assertEqual([item["priceRole"] for item in rows], ["merchant-retail-ask", "alternate-seller-delivery-policy"])
        self.assertFalse(bind_delivery(rows, "CN_US"))
        self.assertTrue(rows[0]["displayOnly"])

    def test_rejects_unsupported_fulfillment_routes_and_market_scope(self):
        for candidate in (listing(terms="DAP"), listing(warehouse="US"), listing(destination="United States"),
                          listing(rate=None), listing(price="300"), listing(itemCondition=None)):
            with self.subTest(candidate=candidate):
                self.assertFalse(bind_delivery(self.lookup(candidate), "CN_US"))
        self.assertFalse(self.lookup(listing(), order_text="Deliver to Alaska"))
        self.assertFalse(self.lookup(listing(availability="https://schema.org/OutOfStock")))

    def test_no_duty_paid_benchmark_when_publisher_changes_terms(self):
        rows = self.lookup(listing(), policy=PAGE.replace("No additional fees", "Additional fees due"))
        self.assertEqual(len(rows), 1)
        self.assertNotIn(BEFORE_DUTIES, [item["priceRole"] for item in rows])
        self.assertFalse(bind_delivery(rows, "CN_US"))
