import unittest
from decimal import Decimal
from unittest.mock import patch

import conversation
from competitor_analysis import attach_competitor_analysis, requested_product
from delivered_offers import cash, components


STAMP = "2026-12-08T17:00:10+00:00"
PRODUCT = "Example Tool T20"


def offer(seller="Store A", amount="75.00", host="a", **changes):
    return {"priceRole":"merchant-retail-ask", "status":"sourced", "variant":PRODUCT, "seller":seller,
            "country":"US", "currency":"USD", "condition":"New", "packQuantity":1,
            "brand":"Example Tool", "mpn":"T20", "amount":amount, "recordUrl":f"https://{host}.example/item/t20",
            "recordLocator":"Offers[0].price", "checkedAt":STAMP, "observationDate":"2026-12-08", **changes}


def report(*rows, requested=True, quantity=1):
    result = {"title":PRODUCT, "direction":"CN_US", "checkedAt":STAMP, "sections":[{"items":list(rows)}],
              "competitorRequested":requested, "economicInputs":{"quantity":quantity}}
    return attach_competitor_analysis(result)


def delivered(asking, freight, *, postal="97201", tax="No general sales tax", treatment="Oregon statutory treatment"):
    item = {**asking, "priceRole":"merchant-comparable-ask", "alternativeBundle":True,
            "value":cash("USD", Decimal(asking["amount"])), "availabilityStatus":"reported-available"}
    shipping = {**item, "priceRole":"alternate-seller-shipping-rate", "recordLocator":"Shipping quote",
                "offerRecordLocator":item["recordLocator"], "postalCode":postal, "amount":freight,
                "quantity":1, "value":cash("USD", Decimal(freight))}
    tax_proof = {"recordUrl":"https://oregon.gov/dor/sales-tax", "recordLocator":"About sales tax", "checkedAt":STAMP,
                 "status":"sourced", "label":"Oregon general sales tax", "value":tax}
    tax_amount = Decimal(tax[4:]) if tax.startswith("USD ") else Decimal("0")
    total = Decimal(item["amount"]) + Decimal(freight) + tax_amount
    cost = {**shipping, "priceRole":"alternate-domestic-delivered-price", "status":"calculated",
            "recordLocator":"Checkout total", "value":cash("USD", total), "amount":str(total),
            "taxTreatment":treatment, "calculationInputs":components(item, shipping, tax_proof)}
    return item, shipping, cost


class CompetitorAnalysisTests(unittest.TestCase):
    def test_product_overview_always_includes_seller_coverage(self):
        result = {"title":PRODUCT, "productOverview":{"name":PRODUCT}, "checkedAt":STAMP, "sections":[]}
        analysis = attach_competitor_analysis(result)["competitorAnalysis"]
        self.assertEqual(analysis["subject"], PRODUCT)
        self.assertEqual(analysis["sellerCount"], 0)
        self.assertIn("No current seller offer", analysis["summary"])

    def test_named_comparison_gives_each_product_its_own_report(self):
        names = ["AeroPress Original", "iFixit Mako Driver Kit"]
        payload = {"query":"Compare " + " and ".join(names), "direction":"CN_US"}
        def lookup(_payload, previous, product, **_):
            self.assertIsNone(previous)
            return {"title":product["name"], "productOverview":product, "checkedAt":STAMP, "sections":[]}

        with patch.object(conversation, "product_look", side_effect=lookup):
            reply = conversation.respond(payload)
        self.assertEqual([report["title"] for report in reply["productReports"]], names)
        self.assertEqual([product["name"] for product in reply["investmentContext"]["candidates"]], names)
        self.assertIsNone(reply["investmentContext"]["selected"])
        self.assertIsNone(conversation.compare_named_products({**payload, "query":"Compare gross profit and markup"}))

    def test_interest_in_a_name_or_prior_choice_opens_its_metrics_automatically(self):
        names = ["AeroPress Original", "iFixit Mako Driver Kit"]
        choices = [{"name":name, "kind":"user-named"} for name in names]
        for query, selected in (("I'm interested in it.", 1), ("I'm interested in product 2.", None),
                                ("I'm interested in iFixit Mako Driver Kit.", 0)):
            with self.subTest(query=query):
                previous = {"direction":"CN_US", "investmentContext":{"candidates":choices, "selected":selected}}
                payload = {"query":query, "direction":"CN_US"}
                result = {"title":names[1], "productOverview":{"name":names[1]}}
                with patch.object(conversation, "product_look", return_value=result) as lookup:
                    self.assertIs(conversation.respond(payload, previous), result)
                self.assertEqual(lookup.call_args.args[2]["name"], names[1])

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
        self.assertEqual(requested_product("Compare sellers", PRODUCT), PRODUCT)
        self.assertEqual(requested_product(f"Compare prices across stores for {PRODUCT}"), PRODUCT)
        self.assertEqual(requested_product(f"Show me competing offers for {PRODUCT}"), PRODUCT)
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

    def test_aligns_known_model_title_tokens_and_keeps_semantic_variant_order(self):
        first = offer(variant="Example Tool T20 – red bottle and black lid")
        second = offer("Store B", "78", "b", variant="T20 (Example Tool): red bottle and black lid")
        swapped = offer("Swapped", "15", "c", variant="Example Tool T20 black bottle and red lid")
        group, different = report(first, second, swapped)["competitorAnalysis"]["currencyGroups"]
        self.assertEqual(group["bestOffer"]["seller"], "Store A")
        self.assertEqual(group["itemPriceSpread"], "USD 3.00")
        self.assertEqual(different["offerCount"], 1)

    def test_ranks_distinct_confirmed_stock_sellers_with_ties(self):
        first = offer(availabilityStatus="reported-available")
        duplicate = offer("Store A", "79", "x", availabilityStatus="in-stock")
        tied = offer("Store B", "75", "b", availabilityStatus="in-stock")
        unknown = offer("Stock unclear", "10", "c")
        backorder = offer("Later", "12", "d", availabilityStatus="backorder")
        group, = report(first, duplicate, tied, unknown, backorder)["competitorAnalysis"]["currencyGroups"]
        self.assertIsNone(group["bestOffer"])
        self.assertEqual(group["sellerCount"], 4)
        self.assertEqual(group["offerCount"], 5)
        self.assertEqual(group["itemPriceSpread"], "USD 0.00")
        self.assertEqual([row["itemPriceRank"] for row in group["offers"]], [1, 1, None, None, None])

    def test_distinct_gtin_condition_model_metadata_quantity_and_coupon_stay_safe(self):
        first = offer(gtin="012345678905", brand=None, mpn=None)
        second = offer("Store B", "77", "b", gtin="00012345678905", brand=None, mpn=None)
        bad_gtin = offer("Unproven", "1", "c", gtin="012345678904", brand=None, mpn=None)
        separate = [offer("Region", "80", "d", region="UK"), offer("Quantity", "149", "e", quantity=2),
                    offer("Coupon", "60", "f", couponConditions="New customers"),
                    offer("Other edition", "55", "g", edition="Revision B")]
        group, *others = report(first, second, bad_gtin, *separate)["competitorAnalysis"]["currencyGroups"]
        self.assertEqual(group["bestOffer"]["seller"], "Store A")
        self.assertIsNone(next(row for row in group["offers"] if row["seller"] == "Unproven")["itemPriceRank"])
        self.assertEqual(len(others), 4)
        self.assertTrue(all(row["bestOffer"] is None for row in others))

    def test_delivered_ranking_uses_checkout_scope_and_freight_and_tax_math(self):
        first = delivered(offer(), "10", tax="USD 4.00")
        second = delivered(offer("Store B", "80", "b"), "2.00", tax="USD 5.00")
        analysis = report(*first, *second)["competitorAnalysis"]
        group, = analysis["currencyGroups"]
        self.assertEqual(group["bestOffer"]["seller"], "Store A")
        self.assertEqual(group["bestDeliveredOffer"]["seller"], "Store B")
        self.assertEqual(group["deliveredPriceSpread"], "USD 2.00")
        self.assertEqual(group["deliveredSellerCount"], 2)
        self.assertEqual(group["shippingDestination"], "97201")
        self.assertIn("lowest verified delivered price", analysis["summary"])

    def test_same_gtin_can_rank_an_offer_without_inventing_the_pack_count(self):
        first = offer(gtin="012345678905", packQuantity=None)
        second = offer("Store B", "77", "b", gtin="00012345678905", packQuantity=None)
        other = offer("Store C", "50", "c", gtin="012345678905", packQuantity=2)
        group, separate = report(first, second, other)["competitorAnalysis"]["currencyGroups"]
        self.assertEqual(group["bestOffer"]["seller"], "Store A")
        self.assertIsNone(group["bestOffer"]["packQuantity"])
        self.assertIsNone(separate["bestOffer"])

    def test_withholds_delivered_ranking_for_other_destinations_or_incomplete_tax(self):
        first = delivered(offer(), "10")
        other = offer("Store B", "80", "b")
        variants = [delivered(other, "1", postal="20001"), delivered(other, "1", tax="Calculated at checkout"),
                    delivered(other, "1", treatment="Different tax treatment")]
        item, freight, wrong_total = delivered(other, "1")
        variants.append((item, freight, {**wrong_total, "amount":"18"}))
        for second in variants:
            group, = report(*first, *second)["competitorAnalysis"]["currencyGroups"]
            self.assertIsNone(group["bestDeliveredOffer"])
            self.assertTrue(all(row["deliveredPriceRank"] is None for row in group["offers"]))


if __name__ == "__main__":
    unittest.main()
