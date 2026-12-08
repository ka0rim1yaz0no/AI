import unittest

from automatic_economics import add_published_costs
from delivered_offers import BEFORE_DUTIES, DELIVERED
from evidence import annotate_report
from import_decision import build_import_decision
from product_query_scope import completed_sale_window, filter_completed_sales
from resale_economics import BENCHMARK_NET, COMPLETED_SPREAD, PROJECTED_NET, TRANSACTION_FEE, add_completed_resale
from site_products import boundary


STAMP = "2026-12-08T15:00:00+00:00"
SKU = "TEST-1"


def record(role, amount, **extra):
    return {"priceRole": role, "label": role, "amount": amount, "value": f"USD {amount}",
            "recordUrl": "https://example.test/records/" + role, "recordLocator": role,
            "currency": "USD", "country": "US", "quantity": 1, "packQuantity": 1, "variant": SKU,
            "condition": "New", "brand": "Example", "mpn": SKU, "sku": SKU,
            "checkedAt": STAMP, "observationDate": STAMP[:10], "status": "sourced",
            "conditions": "Fixture evidence for one unit.", **extra}


def goods(amount="19.00", **extra):
    url = "https://example.test/records/merchant-retail-ask"
    fields = {"country": "CN", "shipsFromCountry": "CN", "destinationCountry": "US", "offerBasis": "exact-sku",
              "purchaseVariantVerified": True, "crossBorderOffer": True, "minimumOrderQuantity": 1,
              "offerRecordUrl": url, "availabilityStatus": "reported-available"}
    return record("merchant-retail-ask", amount, **{**fields, **extra})


def delivered(amount="50.00", **extra):
    fields = {"status": "calculated", "route": "CN_US", "seller": "Example seller", "orderCostId": "order1",
              "calculationInputs": [record("Goods and freight", amount)]}
    return record(DELIVERED, amount, **{**fields, **extra})


def sale(amount="100.00", **extra):
    fields = {"marketplace": "ebay-us", "transactionId": "sale1", "saleMarketType": "consumer-resale",
              "saleState": "completed", "priceBasis": "item-only"}
    return record("marketplace-completed-sale", amount, **{**fields, **extra})


def transaction_costs():
    transaction = {"marketplace": "ebay-us", "transactionId": "sale1"}
    return [record("marketplace-sale-buyer-shipping", "3.00", **transaction),
            record("marketplace-sale-fulfillment", "2.00", **transaction),
            record(TRANSACTION_FEE, "10.00", **transaction),
            record("merchant-purchase-local-tax", "0.00", seller="Example seller", orderCostId="order1")]


def report(*rows, quantity=1, route="CN_US", goal="profit", channel=None, **fields):
    return {"kind": "trade", "direction": route, "checkedAt": STAMP, "title": SKU, "description": SKU,
            "economicInputs": {"quantity": quantity}, "sections": [{"items": list(rows)}],
            "sources": [{"url": row["recordUrl"], "title": row["label"], "evidenceRole": "record"} for row in rows
                        if row.get("recordUrl") and row.get("status") == "sourced"],
            "investmentContext": {"goal": goal, "selected": 0, "channel": channel, "fields": fields,
                                  "candidates": [{"name": SKU, "sku": SKU}]}}


class ImportDecisionTests(unittest.TestCase):
    def test_goods_only_headroom_uses_explicit_price_and_margin_after_annotation(self):
        case = report(goods(), sellingPrice={"amount": "35", "currency": "USD"}, target={"amount": "30", "currency": "%"})
        annotate_report(case, as_of=boundary(STAMP))
        result = build_import_decision(case)
        self.assertEqual(result["status"], "pending")
        price, allowance = result["figures"]
        self.assertEqual((price["value"], allowance["value"]), ("USD 19.00", "USD 5.50"))
        self.assertIn("freight, import duty, tax, clearance, selling fees, and fulfillment", allowance["conditions"])
        self.assertEqual([row["value"] for row in allowance["calculationInputs"]], ["USD 19.00", "USD 35.00", "30%"])
        self.assertEqual(case["economicInputs"], {"quantity": 1})
        self.assertFalse(allowance["useForCost"])

    def test_goods_only_shortfall_is_a_target_screen_and_zero_margin_is_break_even(self):
        price = {"amount": "24", "currency": "USD"}
        target = {"amount": "25", "currency": "%"}
        result = build_import_decision(report(goods(), sellingPrice=price, target=target))
        self.assertEqual(result["status"], "over-cost-limit")
        self.assertEqual(result["figures"][-1]["value"], "USD -1.00")
        break_even_room = build_import_decision(report(goods(), sellingPrice=price))
        self.assertEqual(break_even_room["figures"][-1]["label"], "Remaining cost allowance before break-even")
        self.assertEqual(break_even_room["figures"][-1]["value"], "USD 5.00")

    def test_unsafe_scope_never_creates_a_headroom_number(self):
        price = {"amount": "35", "currency": "USD"}
        for offer in (goods(sku="OTHER"), goods(packQuantity=2), goods(crossBorderOffer=False),
                      goods(purchaseVariantVerified=False), goods(checkedAt="2026-12-06T08:00:00Z"), goods(destinationCountry="CN")):
            with self.subTest(offer=offer):
                self.assertEqual(build_import_decision(report(offer, sellingPrice=price))["figures"], [])
        for case in (
            report(goods(), sellingPrice={"amount": "35", "currency": "CNY"}),
            report(goods(), sellingPrice=price, sellable={"amount": "0", "currency": "units"}),
            report(goods(), sellingPrice=price, unitPrice={"amount": "5", "currency": "USD"}),
            report(goods(), sellingPrice=price, freight={"amount": "9", "currency": "USD"}),
            report(goods(), sellingPrice=price, quantity=2), report(goods(), sellingPrice=price, route="US_CN"),
            report(goods(), goods("21.00"), sellingPrice=price),
        ):
            result = build_import_decision(case)
            self.assertFalse(any(row["priceRole"] == "one-unit-remaining-cost-allowance" for row in result["figures"]))

    def test_matching_completed_sale_and_full_charges_produce_a_conditional_outcome(self):
        case = report(delivered(), sale(), *transaction_costs(), channel="eBay")
        add_completed_resale(case)
        result = build_import_decision(case)
        self.assertEqual(result["status"], "modeled-profit")
        row, = result["figures"]
        self.assertEqual((row["priceRole"], row["value"]), (PROJECTED_NET, "USD 41.00"))
        self.assertGreaterEqual(len(row["calculationInputs"]), 6)
        case = report(delivered("120.00"), sale(), *transaction_costs())
        add_completed_resale(case)
        result = build_import_decision(case)
        self.assertEqual((result["status"], result["figures"][0]["value"]), ("modeled-loss", "USD -29.00"))

    def test_delivery_and_sale_spread_remain_distinct_from_net(self):
        case = report(delivered(), sale())
        add_completed_resale(case)
        result = build_import_decision(case)
        self.assertEqual(result["status"], "pending")
        self.assertEqual(result["figures"][0]["priceRole"], COMPLETED_SPREAD)
        self.assertIn("seller fee", result["nextStep"])
        case["investmentContext"]["channel"] = "Mercari"
        result = build_import_decision(case)
        self.assertEqual(result["status"], "priced-acquisition")
        self.assertEqual([row["priceRole"] for row in result["figures"]], [DELIVERED])
        decision = build_import_decision(report(sale()))
        self.assertEqual(decision["status"], "pending")
        self.assertEqual(decision["figures"][0]["priceRole"], "marketplace-completed-sale")

    def test_old_acquisition_and_variant_without_shared_identity_are_not_current(self):
        for cost in (
            delivered(observationDate="2026-12-02"),
            delivered(sku=None, mpn="DIFFERENT", variantId="unmatched"),
            delivered(validityStatus="future"),
        ):
            result = build_import_decision(report(cost, sale(observationDate="2026-11-30")))
            self.assertEqual([row["priceRole"] for row in result["figures"]], ["marketplace-completed-sale"])
            self.assertEqual(result["figures"][0]["observationDate"], "2026-11-30")

    def test_mixed_report_binds_modeled_net_to_the_current_scoped_acquisition(self):
        primary = delivered()
        matched = delivered("48.00", recordUrl="https://seller.test/kit-1", recordLocator="Kit 1 purchase")
        net = record(BENCHMARK_NET, "30.00", status="calculated", conditional=True,
                     calculationInputs=[sale()], acquisitionRecordUrl=matched["recordUrl"],
                     acquisitionRecordLocator=matched["recordLocator"],
                     marketBasis="completed sale", marketplaceName="PangoBooks")
        result = build_import_decision(report(primary, matched, net, channel="eBay"))
        self.assertEqual(result["status"], "modeled-profit")
        self.assertIn("PangoBooks", result["headline"])
        self.assertEqual(result["figures"], [matched, net])

        for unbound in ({**matched,"sku":"OTHER","mpn":"OTHER"},
                        {**matched,"recordLocator":"Other kit’s purchase"},
                        {**matched,"checkedAt":"2026-12-06T09:00:00Z"}):
            with self.subTest(unbound=unbound):
                result = build_import_decision(report(primary, unbound, net))
                self.assertNotEqual(result["status"], "modeled-profit")
                self.assertNotIn(net, result["figures"])

    def test_completed_sale_economics_cannot_switch_to_a_different_acquisition_record(self):
        case = report(delivered(), sale(), *transaction_costs(), channel="eBay")
        add_completed_resale(case)
        case["sections"][0]["items"][0] = delivered(recordUrl="https://seller.test/replacement")
        result = build_import_decision(case)
        self.assertEqual(result["status"], "priced-acquisition")
        self.assertNotIn(PROJECTED_NET, [row["priceRole"] for row in result["figures"]])
        self.assertNotIn(COMPLETED_SPREAD, [row["priceRole"] for row in result["figures"]])

    def test_previous_completed_sale_cannot_drive_profit_for_a_new_window(self):
        window = completed_sale_window("Completed sales in the last 30 days and landed cost", "CN_US", "eBay", boundary(STAMP))
        for date, expected in (("2026-11-08", "priced-acquisition"), ("2026-11-09", "modeled-profit")):
            with self.subTest(sale_day=date):
                rows = filter_completed_sales([delivered(), sale(observationDate=date), *transaction_costs()], window)
                case = report(*rows, channel="eBay")
                add_completed_resale(case)
                self.assertEqual(build_import_decision(case)["status"], expected)

    def test_delivery_evidence_reuses_the_target_floor_and_preserves_incomplete_duties(self):
        case = report(delivered(), target={"amount": "20", "currency": "%"})
        add_published_costs(case)
        result = build_import_decision(case)
        self.assertEqual(result["status"], "priced-acquisition")
        self.assertEqual([row["value"] for row in result["figures"]], ["USD 50.00", "USD 50.00", "USD 62.50"])
        partial = {**delivered(), "priceRole": BEFORE_DUTIES}
        result = build_import_decision(report(partial))
        self.assertEqual(result["status"], "pending")
        self.assertIn("duties", result["nextStep"])

    def test_user_order_contribution_supports_larger_orders_and_stops_on_annotations(self):
        supplied = {"label": "Supplier cost", "value": "USD 10.00", "status": "user-provided",
                    "recordLocator": "Scenario input"}
        figures = [{"label": label, "value": value, "status": "calculated", "source": "Scenario calculation",
                    "checkedAt": STAMP, "unit": "USD", "recordLocator": label}
                   for label, value in (("Projected landed cash cost", "USD 150.00"),
                                        ("Projected order contribution", "USD 30.00"))]
        case = report(supplied, *figures, quantity=10)
        result = build_import_decision(case)
        self.assertEqual(result["status"], "modeled-profit")
        self.assertEqual(result["figures"][0]["calculationInputs"][0]["label"], "Supplier cost")
        case["sourceQuality"] = {"excludedInputs": [{"field": "freight"}]}
        self.assertEqual(build_import_decision(case)["figures"], [])
        case["investmentContext"]["selected"] = None
        self.assertIsNone(build_import_decision(case))


if __name__ == "__main__":
    unittest.main()
