import copy
import unittest
from unittest.mock import patch

from factory_delivery import destination_zip, summarize_delivery
from manufacturer_public import _page_offers
from test_manufacturer_public import NAME, PAGE, PRODUCT, STAMP, markup


class FactoryDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("factory_delivery.now", return_value=STAMP))

    def records(self, *changes):
        product = copy.deepcopy(PRODUCT)
        item = product["offers"]
        item["eligibleQuantity"] = {"value":500, "unitCode":"H87"}
        shipment = {"@type":"OfferShippingDetails", "name":"Air parcel", "orderQuantity":500,
                    "shippingOrigin":{"addressCountry":"CN"},
                    "shippingDestination":{"addressCountry":"US", "postalCode":"97201"},
                    "shippingRate":{"currency":"USD", "value":"12.50"}, "shippingTerms":"DDP",
                    "description":"All import duties, taxes and customs clearance fees are included.",
                    "purchaseTax":{"currency":"USD", "value":"0"}}
        for update in changes:
            shipment.update(update)
        item["shippingDetails"] = shipment
        return [{**row, "appliesToQuantity":True, "manufacturerStatus":"manufacturer-declared"}
                for row in _page_offers(NAME, PAGE, markup(product), STAMP)]

    def test_binds_price_and_published_duty_paid_delivery_at_one_order_tier(self):
        rows = self.records()
        self.assertEqual(len(rows), 1)
        delivered, = summarize_delivery(rows,"97201",500)["matches"]
        self.assertEqual((delivered["goodsAmount"], delivered["shippingAmount"], delivered["purchaseTaxAmount"],
                          delivered["totalAmount"]), ("925.00", "12.50", "0", "937.50"))
        self.assertEqual(delivered["importEvidence"]["url"], PAGE)
        self.assertIn(".shippingRate.value", delivered["freightEvidence"]["locator"])

    def test_shipping_without_tax_or_duty_yields_partial_evidence(self):
        for change in ({"purchaseTax":None}, {"shippingTerms":"DAP"},
                       {"description":"Buyer pays on delivery."}, {"purchaseTax":{"currency":"CAD","value":0}}):
            with self.subTest(change=change):
                summary = summarize_delivery(self.records(change),"97201",500)
                self.assertFalse(summary["matches"])
                self.assertEqual(summary["partial"][0]["shippingAmount"], "12.50")
                self.assertNotIn("totalAmount", summary["partial"][0])

    def test_missing_route_quantity_or_factory_role_cannot_create_a_delivered_price(self):
        for change in ({"shippingOrigin":{"addressCountry":"US"}}, {"orderQuantity":1},
                       {"shippingDestination":{"addressCountry":"US"}},
                       {"orderValue":{"minValue":1000,"currency":"USD"}},
                       {"name":"Estimated DDP rate"},
                       {"shippingRate":{"currency":"USD", "maxValue":"12.50"}}):
            self.assertFalse(summarize_delivery(self.records(change),"97201",500)["matches"])
        row, = self.records()
        self.assertFalse(summarize_delivery([row],"90210",500)["matches"])
        self.assertFalse(summarize_delivery([{**row,"manufacturerStatus":"reseller-declared"}],"97201",500)["matches"])
        self.assertFalse(summarize_delivery([{**row,"appliesToQuantity":False}],"97201",500)["matches"])

    def test_comparison_uses_shared_identity_and_pack_and_surfaces_shipping_conflict(self):
        row, = self.records()
        other = "https://second.example/mug"
        second = {**row, "url":other, "price":1.95, "gtin":"0123456789012",
                  "deliveryOptions":[{**row["deliveryOptions"][0], "freightRecordUrl":other,
                                      "taxRecordUrl":other, "importRecordUrl":other}]}
        row["gtin"] = second["gtin"]
        winner, = summarize_delivery([row,second],"97201",500)["matches"]
        self.assertEqual((winner["url"],winner["comparedOffers"]), (PAGE,2))
        self.assertEqual(len(summarize_delivery([row,{**second,"packQuantity":2}],"97201",500)["matches"]),2)
        row["deliveryOptions"].append({**row["deliveryOptions"][0], "shippingAmount":"13.00"})
        self.assertFalse(summarize_delivery([row],"97201",500)["matches"])

    def test_portland_only_defaults_when_destination_is_unspecified(self):
        self.assertEqual(destination_zip(None), "97201")
        self.assertEqual(destination_zip("Portland, Oregon"), "97201")
        self.assertEqual(destination_zip("Beverly Hills CA 90210"), "90210")
        self.assertIsNone(destination_zip("Boston"))
        self.assertIsNone(destination_zip("97201 or 90210"))

    def test_minimum_order_uses_first_published_tier_before_cheaper_later_tier(self):
        first, = self.records()
        later = {**first, "price":1.25, "minQuantity":1000, "maxQuantity":1000,
                 "deliveryOptions":[{**first["deliveryOptions"][0], "quantity":1000}]}
        result = summarize_delivery([later, first], "97201", 1, at_minimum=True)
        self.assertEqual((result["mode"], result["quantity"]), ("minimum-order", None))
        self.assertEqual((result["lowest"]["quantity"], result["lowest"]["totalAmount"]), (500, "937.50"))
        minimum, = result["minimumOrders"]
        self.assertEqual((minimum["quantity"], minimum["minimumBasis"]), (500, "lowest-published-tier"))
        self.assertFalse(summarize_delivery([later, {**first,"deliveryOptions":[]}], "97201", 1, at_minimum=True)["matches"])

    def test_conflicting_prices_or_shipping_at_moq_are_never_ranked(self):
        first, = self.records()
        different_price = {**first,"price":1.75}
        different_shipping = {**first,"deliveryOptions":[{**first["deliveryOptions"][0], "shippingAmount":"2.50"}]}
        for other in (different_price, different_shipping):
            with self.subTest(other=other):
                summary = summarize_delivery([first, other], "97201", 1, at_minimum=True)
                self.assertFalse(summary["matches"])
                self.assertEqual(summary["minimumOrders"][0]["quantity"], 500)

    def test_explicit_factory_moq_and_distinct_order_sizes_keep_separate_comparisons(self):
        first, = self.records()
        first.update(gtin="0123456789012", minOrderQuantity=500)
        other = "https://second.example/mug"
        second = {**first,"url":other,"price":5,"minQuantity":100,"maxQuantity":150,"minOrderQuantity":100,
                  "deliveryOptions":[{**first["deliveryOptions"][0],"quantity":100,"freightRecordUrl":other,
                                      "taxRecordUrl":other,"importRecordUrl":other}]}
        result = summarize_delivery([first, second], "97201", 1, at_minimum=True)
        self.assertEqual([row["quantity"] for row in result["matches"]], [100,500])
        self.assertTrue(all(row["comparedOffers"] == 1 for row in result["matches"]))
        self.assertEqual(result["lowest"]["totalAmount"], "512.50")
        self.assertEqual(result["lowest"]["minimumBasis"], "merchant-minimum")
        self.assertFalse(summarize_delivery([{**first,"minOrderQuantity":300}], "97201", 1, at_minimum=True)["matches"])

    def test_guide_is_a_minimum_reference_and_cannot_create_a_quote(self):
        guide = {"title":"Ceramic Mug", "supplier":"Sample outlet", "url":PAGE, "checkedAt":STAMP, "terms":"FOB only",
                 "minOrderEvidence":{"recordLocator":"MOQs"},
                 "unit":"piece", "minOrderQuantity":200, "priceLow":1.20, "priceHigh":1.25}
        reports = [guide, {**guide,"minOrderQuantity":100}, {**guide,"minOrderQuantity":1,"manufacturerStatus":"reseller-declared"}]
        result = summarize_delivery([], "97201", 1, at_minimum=True, minimum_guides=reports)
        self.assertIsNone(result["lowest"])
        only, = result["minimumOrders"]
        self.assertEqual((only["quantity"], only["minimumBasis"]), (100,"published-guide"))
        self.assertEqual((only["terms"], only["minOrderEvidence"]), ("FOB only", guide["minOrderEvidence"]))

    def test_nested_exact_quantity_and_zip_range_support_respects_exclusions(self):
        product = copy.deepcopy(PRODUCT)
        nested = {"@type":"ShippingConditions", "numItems":{"minValue":500,"maxValue":500,"unitCode":"H87"},
                  "shippingRate":{"currency":"USD","value":"75.00"},
                  "shippingOrigin":{"addressCountry":"China"},
                  "shippingDestination":[{"addressCountry":"US", "postalCodeRange":{"postalCodeBegin":"97200","postalCodeEnd":"97220"}}],
                  "shippingTerms":"Delivered Duty Paid",
                  "description":"All import duties, taxes and customs clearance fees are included. All applicable U.S. sales tax is included."}
        service = {"@type":"ShippingService", "name":"Sea parcel", "shippingConditions":nested}
        shipping = {"@type":"OfferShippingDetails", "hasShippingService":service}
        product["offers"].update(shippingDetails=shipping)

        def rows():
            return [{**row,"manufacturerStatus":"manufacturer-declared"} for row in _page_offers(NAME,PAGE,markup(product),STAMP)]

        result = summarize_delivery(rows(), "97201", 1, at_minimum=True)
        self.assertEqual(result["lowest"]["totalAmount"], "1000.00")
        self.assertEqual(result["lowest"]["shippingName"], "Sea parcel")
        self.assertFalse(summarize_delivery(rows(), "97301", 1, at_minimum=True)["matches"])
        nested["numItems"]["unitCode"] = "XST"
        self.assertFalse(summarize_delivery(rows(), "97201", 1, at_minimum=True)["matches"])
        nested["numItems"]["unitCode"] = "H87"
        nested["orderValue"] = {"minValue":1000,"currency":"USD"}
        self.assertFalse(summarize_delivery(rows(), "97201", 1, at_minimum=True)["matches"])
        del nested["orderValue"]
        product["offers"]["shippingDetails"] = [shipping, {"@type":"OfferShippingDetails", "doesNotShip":True,
                                                           "shippingDestination":{"addressCountry":"US","postalCode":"97201"}}]
        self.assertFalse(summarize_delivery(rows(), "97201", 1, at_minimum=True)["matches"])

    def test_published_bundled_ddp_total_can_include_unitemized_freight(self):
        offer = copy.deepcopy(PRODUCT)
        shipment = {"@type":"OfferShippingDetails", "shippingOrigin":{"addressCountry":"CN"},
                    "shippingDestination":{"addressCountry":"US","postalCode":"97201"}, "orderQuantity":500,
                    "shippingTerms":"DDP", "description":"Duty-paid delivered order total: USD 1,200. Shipping is included. "
                    "All import duties, taxes and customs clearance fees are included. All applicable U.S. sales taxes are included."}
        offer["offers"]["shippingDetails"] = shipment
        rows = [{**row,"manufacturerStatus":"manufacturer-declared"} for row in _page_offers(NAME,PAGE,markup(offer),STAMP)]
        result = summarize_delivery(rows, "97201", 1, at_minimum=True)
        self.assertEqual(result["lowest"]["totalAmount"], "1200")
        self.assertTrue(result["lowest"]["shippingIncluded"])
        self.assertIsNone(result["lowest"]["shippingAmount"])
