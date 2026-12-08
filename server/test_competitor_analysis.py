import unittest
from unittest.mock import patch

import conversation
from competitor_analysis import attach_competitor_analysis, requested_product


STAMP = "2026-12-08T17:00:10+00:00"
PRODUCT = "Example Tool T20"


def offer(seller="Store A", amount="75.00", host="a", **changes):
    return {"priceRole":"merchant-retail-ask", "status":"sourced", "variant":PRODUCT, "seller":seller,
            "country":"US", "currency":"USD", "condition":"New", "packQuantity":1,
            "brand":"Example Tool", "mpn":"T20", "amount":amount, "recordUrl":f"https://{host}.example/item/t20",
            "recordLocator":"Offers[0].price", "checkedAt":STAMP, "observationDate":"2026-12-08", **changes}


def report(*rows, requested=True):
    result = {"title":PRODUCT, "checkedAt":STAMP, "sections":[{"items":list(rows)}], "competitorRequested":requested}
    return attach_competitor_analysis(result)


class CompetitorAnalysisTests(unittest.TestCase):
    def test_explicit_chat_keeps_empty_comparison_and_researches_the_named_product(self):
        payload = {"query":f"Competitor analysis for {PRODUCT}", "direction":"CN_US"}
        result = {"title":PRODUCT, "checkedAt":STAMP, "sections":[]}
        with patch.object(conversation, "product_look", return_value=result) as lookup:
            reply = conversation.respond(payload)
        self.assertEqual(lookup.call_args.args[2]["name"], PRODUCT)
        self.assertTrue(reply["competitorRequested"])
        self.assertEqual(reply["competitorAnalysis"]["currencyGroups"], [])
        self.assertIn("No current seller offer", reply["competitorAnalysis"]["summary"])

    def test_routes_specific_product_and_context_without_claiming_unrelated_prompts(self):
        self.assertEqual(requested_product("Competitor analysis for Example Tool T20?"), PRODUCT)
        self.assertEqual(requested_product("Who are its competitors?", {"name":PRODUCT}), PRODUCT)
        self.assertEqual(requested_product("Compare competing sellers for the current product", PRODUCT), PRODUCT)
        self.assertEqual(requested_product("Can you do a competitive analysis?"), "")
        self.assertIsNone(requested_product("Should I compare the costs of these dealers?"))
        self.assertIsNone(requested_product("Are competitors allowed to list here?"))

    def test_verified_matching_price_group_and_zero_shipping(self):
        first = offer()
        second = offer("Store B", "70", "b")
        freight = {**second, "priceRole":"merchant-buyer-shipping", "amount":"0", "postalCode":"97201", "quantity":1,
                   "recordLocator":"Offers[0].shipping.rate", "offerRecordLocator":"Offers[0]"}
        analysis = report(first, second, freight)["competitorAnalysis"]
        group, = analysis["currencyGroups"]
        self.assertEqual(group["market"], "United States")
        self.assertEqual(group["bestOffer"]["seller"], "Store B")
        self.assertEqual(group["bestOffer"]["shipping"], "USD 0.00")
        self.assertEqual(group["bestOffer"]["shippingRecordLocator"], freight["recordLocator"])
        self.assertIsNone(group["offers"][1]["shipping"])
        self.assertIn("lowest verified item price", analysis["summary"])

    def test_reviewed_cross_page_shipping_is_linked_to_the_exact_offer(self):
        from reviewed_offer_records import openelab_standard_kit

        listing = openelab_standard_kit()
        result = report(*listing["rows"])["competitorAnalysis"]
        row, = result["currencyGroups"][0]["offers"]
        self.assertEqual(row["shipping"], "USD 0.00")
        self.assertEqual(row["shippingDestination"], "97201")
        self.assertEqual(row["shippingRecordUrl"], "https://openelab.com/pages/shipping-order")

    def test_binds_delivered_and_modeled_net_only_to_the_same_listing(self):
        from reviewed_offer_records import openelab_standard_kit
        from resale_economics import PRICE_PARITY_NET

        goods, freight, duties, delivered = openelab_standard_kit()["rows"]
        alternative = {**goods, "priceRole":"merchant-comparable-ask", "alternativeBundle":True,
                       "bundleKey":"different-bundle", "seller":"Alternate", "recordUrl":"https://alternate.example/product/iron"}
        modeled = {**delivered, "priceRole":PRICE_PARITY_NET, "amount":"-18.31", "value":"USD -18.31",
                   "acquisitionRecordUrl":delivered["recordUrl"], "acquisitionRecordLocator":delivered["recordLocator"]}
        result = {"title":"FNIRSI HS-02A kit", "direction":"CN_US", "checkedAt":STAMP,
                  "economicInputs":{"quantity":1}, "sections":[{"items":[goods, freight, duties, delivered, alternative, modeled]}]}
        analysis = attach_competitor_analysis(result)["competitorAnalysis"]
        self.assertEqual(analysis["sellerCount"], 2)
        primary, other = (group["offers"][0] for group in analysis["currencyGroups"])
        self.assertEqual(primary["landedRecord"]["value"], "USD 57.79")
        self.assertEqual(primary["netRecord"]["value"], "USD -18.31")
        self.assertNotIn("landedRecord", other)
        self.assertNotIn("netRecord", other)

    def test_incomplete_other_market_currency_condition_or_pack_cannot_rank(self):
        first = offer()
        others = [offer("Unpublished", "58", "b", country=None, market="Unknown"), offer("China Seller", "432", "c", country="CN", currency="CNY"),
                  offer("Used Seller", "55", "d", condition="Used"), offer("Pack Seller", "110", "e", packQuantity=2),
                  offer("Bundle Seller", "65", "f", bundleKey="case-battery"), offer("Unknown Seller", "40", "g", condition="Condition not stated")]
        result = report(first, *others)["competitorAnalysis"]["currencyGroups"]
        self.assertEqual(len(result), 7)
        self.assertTrue(all(group["bestOffer"] is None for group in result))
        self.assertIn("Market not published", {group["market"] for group in result})

    def test_no_lowest_named_seller_for_tied_or_missing_catalog_identity(self):
        first = offer()
        tied = offer("Store B", "75", "b")
        no_ids = offer("Store C", "20", "c", mpn=None, brand=None)
        for alternative in (tied, no_ids):
            group, = report(first, alternative)["competitorAnalysis"]["currencyGroups"]
            self.assertIsNone(group["bestOffer"])

    def test_duplicate_disagreement_and_stale_or_unattributed_records(self):
        first = offer()
        matching_decimal = {**first, "amount":"75.0"}
        alt_price = {**first, "amount":"71"}
        seller_b = offer("Store B", "80", "b")
        stale = offer("Stale Seller", "40", "c", checkedAt="2026-12-01T17:00:10+00:00")
        marketplace = offer(seller=None, amount="20", recordUrl="https://www.ebay.com/itm/123")
        analysis = report(first, matching_decimal, alt_price, seller_b, stale, marketplace)["competitorAnalysis"]
        group, = analysis["currencyGroups"]
        self.assertEqual([row["seller"] for row in group["offers"]], ["Store B"])
        self.assertEqual(analysis["conflicts"][0]["amounts"], ["USD 75.00", "USD 71.00"])
        self.assertNotIn("competitorAnalysis", report(stale, marketplace, requested=False))

    def test_same_listing_with_different_delivery_scopes_leaves_shipping_unknown(self):
        first = offer()
        charge = {**first, "priceRole":"exact-international-freight", "amount":"6.50", "postalCode":"97201", "quantity":1}
        distant = {**charge, "amount":"10.50", "postalCode":"20001"}
        wrong_model = {**charge, "amount":"0", "variant":"Example Tool T40"}
        only_wrong, = report(first, wrong_model)["competitorAnalysis"]["currencyGroups"]
        conflicted, = report(first, charge, distant)["competitorAnalysis"]["currencyGroups"]
        self.assertIsNone(only_wrong["offers"][0]["shipping"])
        self.assertIsNone(conflicted["offers"][0]["shippingAmount"])


if __name__ == "__main__":
    unittest.main()
