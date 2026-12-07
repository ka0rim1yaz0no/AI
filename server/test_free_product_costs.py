import os
import unittest
from unittest.mock import patch

import conversation
import product_investment


CAPTURE="""eBay listing capture
Item URL: https://www.ebay.com/itm/326768847578
Product: New three-piece mower blade kit
Condition: New
Capture date: 2026-12-08
Pack size: 3
Asking price: USD 48.65
Listing sold: 11
Buyer shipping: USD 0.00
Buyer destination: US 30349
Buyer quantity: 1"""


class FreeProductCosts(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}))
        self.enterContext(patch.object(product_investment,"now",return_value="2026-12-08T11:00:00+00:00"))

    def ask(self, query, direction="CN_US", previous=None):
        return conversation.respond({"query":query,"direction":direction},previous)

    def test_captured_price_shipping_and_sold_are_kept_out_of_cost_inputs(self):
        report=self.ask("Estimate this listing for resale on eBay.\n"+CAPTURE)
        self.assertEqual(report["description"],"New three-piece mower blade kit")
        self.assertIn("Captured eBay listing sold count 11",report["answer"])
        for field in ("freight","sellingPrice","sellable","unitPrice"):
            self.assertNotIn(field,report["economicInputs"])
        self.assertEqual(report["referenceChecks"][0]["url"],"https://www.ebay.com/itm/326768847578")
        self.assertEqual(report["decision"]["verdict"],"Pending verification")

    def test_quantity_matched_scenario_calculates_profit_independently_of_capture(self):
        report=self.ask("Estimate this listing for resale on eBay.\nQuantity 10, supplier unit price USD 20, freight USD 40, "
                        "insurance USD 0, all entry charges USD 30, selling price USD 50, eBay fee 10%, "
                        "fulfillment USD 2 per sale, flat selling fee USD 0.40 per sale, sell all units.\n"+CAPTURE)
        self.assertEqual(report["economicInputs"]["sellingPrice"],50)
        self.assertEqual(report["economicInputs"]["freight"],40)
        self.assertEqual(report["economicInputs"]["sellable"],10)
        self.assertIn("projected order contribution is USD 156.00",report["answer"])

    def test_same_listing_capture_can_extend_an_existing_order_estimate(self):
        previous=self.ask("Estimate the cost to import https://www.ebay.com/itm/326768847578\nQuantity 10, supplier unit price USD 20.")
        refreshed=self.ask(CAPTURE,previous=previous)
        self.assertEqual(refreshed["economicInputs"]["quantity"],10)
        self.assertEqual(refreshed["economicInputs"]["unitPrice"],20)
        self.assertEqual(refreshed["investmentContext"]["goal"],"landed-cost")
        other=self.ask(CAPTURE.replace("326768847578","144229194121"),previous=previous)
        self.assertNotIn("unitPrice",other["economicInputs"])

    def test_unlabelled_sold_and_buyer_delivery_do_not_supply_freight_or_sell_through(self):
        fields=product_investment.field_matches("Buyer shipping USD 9.99, shipping to buyer is free, eBay lists 41 sold units, supplier unit price USD 12, 20 units")
        self.assertNotIn("freight",fields)
        self.assertNotIn("sellable",fields)
        self.assertEqual(fields["unitPrice"]["amount"],"12")
        self.assertEqual(fields["quantity"]["amount"],"20")

    def test_verified_postage_calculates_partial_cost_for_a_whole_order_parcel(self):
        postage={"rows":[{"label":"USPS published base postage","amount":"32.05","value":"USD 32.05",
                          "source":"https://pe.usps.com/text/dmm300/Notice123.htm#_c341",
                          "recordUrl":"https://pe.usps.com/text/dmm300/Notice123.htm#_c341","recordLocator":"Group 14, 9–16 oz",
                          "checkedAt":"2026-12-08T11:00:00+00:00","status":"sourced","displayOnly":True}],"attempts":[],"reason":"One USPS parcel"}
        with patch("postal_rates.lookup_usps",return_value=postage):
            query="What would it cost to import a steel mug into China? Quantity 10, supplier unit price USD 2."
            report=self.ask(query+" The entire order ships in one parcel.","US_CN")
            partial=self.ask(query,"US_CN")
        self.assertIn("USD 52.05 for this single-parcel order",report["answer"])
        self.assertNotIn("USD 52.05",partial["answer"])
        self.assertNotIn("freight",report["economicInputs"])
        self.assertEqual(report["decision"]["verdict"],"Pending verification")
