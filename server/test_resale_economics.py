import unittest

from marketplace_fee_sources import observations
from resale_economics import COMPLETED_SPREAD, PROJECTED_NET, TRANSACTION_FEE, add_completed_resale


STAMP = "2026-12-08T15:00:00+00:00"


def record(role, amount, **extra):
    return {"priceRole": role, "amount": amount, "value": "USD " + amount, "currency": "USD", "country": "US",
            "recordUrl": "https://sell.example/records/" + role, "recordLocator": "Item and charge " + role,
            "checkedAt": STAMP, "observationDate": STAMP[:10], "quantity": 1, "status": "sourced", "label": role,
            **extra}


def cost():
    return record("merchant-delivered-landed-cost", "50.00", status="calculated", route="CN_US",
                  condition="New", brand="Example", mpn="TEST12", packQuantity=1, seller="Export retail",
                  orderCostId="cart-1", calculationInputs=[record("landed-source", "50.00")])


def sale(**overrides):
    values = {"condition": "new", "brand": "Example", "mpn": "TEST12", "packQuantity": 1, "marketplace": "ebay-us",
              "transactionId": "sale-1", "saleMarketType": "consumer-resale", "saleState": "completed", "priceBasis": "item-only",
              "sellerPlan": "no-store", "categoryId": "36025", "standardFeeScopeConfirmed": True, "otherFeeBaseChargesExcluded": True}
    return record("marketplace-completed-sale", "100.00", **{**values, **overrides})


def charge(role, amount, **overrides):
    keys = {"marketplace": "ebay-us", "transactionId": "sale-1"}
    return record(role, amount, **{**keys, **overrides})


def figures(*records):
    report = {"direction": "CN_US", "checkedAt": STAMP, "economicInputs": {"quantity": 1},
              "investmentContext": {"goal": "profit"}, "sections": [{"items": list(records)}]}
    add_completed_resale(report)
    return report["sections"][1]["items"] if len(report["sections"]) > 1 else []


class ResaleEconomics(unittest.TestCase):
    def setUp(self):
        self.buyer_shipping = charge("marketplace-sale-buyer-shipping", "10.00")
        self.buyer_tax = charge("marketplace-sale-buyer-tax", "8.00")
        self.fulfillment = charge("marketplace-sale-fulfillment", "7.50")
        self.local_tax = record("merchant-purchase-local-tax", "0.00", seller="Export retail", orderCostId="cart-1")
        self.schedule = next(row for row in observations(STAMP) if row.get("categoryId") == "36025" and row.get("plan") == "no-store")

    def test_fee_schedule_uses_buyer_tax_in_the_fee_base_only(self):
        spread, net = figures(cost(), sale(), self.buyer_shipping, self.buyer_tax, self.fulfillment, self.local_tax, self.schedule)
        self.assertEqual((spread["priceRole"], spread["value"]), (COMPLETED_SPREAD, "USD 50.00"))
        self.assertEqual((net["priceRole"], net["value"]), (PROJECTED_NET, "USD 36.05"))
        self.assertIn("USD 16.45 selling fees", net["formula"])
        self.assertIn(self.schedule["recordUrl"], {row["recordUrl"] for row in net["calculationInputs"]})

    def test_actual_fee_has_priority_and_explicit_zero_is_retained(self):
        actual = charge(TRANSACTION_FEE, "11.00")
        _, net = figures(cost(), sale(), self.buyer_shipping, self.fulfillment, self.local_tax, self.schedule, actual)
        self.assertEqual(net["value"], "USD 41.50")
        self.assertIn("USD 0.00 purchase tax", net["formula"])

    def test_missing_scope_and_components_leave_only_the_item_price_spread(self):
        for records in ((self.buyer_shipping, self.fulfillment, self.schedule),
                        (self.buyer_shipping, self.buyer_tax, self.fulfillment, self.local_tax, {**self.schedule, "plan": "basic"}),
                        (self.buyer_tax, self.fulfillment, self.local_tax, self.schedule)):
            self.assertEqual([row["priceRole"] for row in figures(cost(), sale(), *records)], [COMPLETED_SPREAD])
        wrong_tax = {**self.local_tax, "orderCostId": "another cart"}
        self.assertEqual(len(figures(cost(), sale(), self.buyer_shipping, self.buyer_tax, self.fulfillment, wrong_tax, self.schedule)), 1)
        self.assertEqual(len(figures(cost(), sale(otherFeeBaseChargesExcluded=False), self.buyer_shipping, self.buyer_tax,
                                     self.fulfillment, self.local_tax, self.schedule)), 1)

    def test_incompatible_and_conflicting_completed_sales_do_not_enter_the_comparison(self):
        for mismatch in (sale(condition="used"), sale(priceBasis="hammer"), sale(saleMarketType="wholesale"),
                         sale(packQuantity=2), sale(observationDate="2026-08-15"), sale(mpn="OTHER"),
                         sale(priceRole="auction-archive-hammer"), sale(saleState="unpaid")):
            self.assertEqual(figures(cost(), mismatch), [])
        self.assertEqual(figures(cost(), sale(), {**sale(), "amount": "95.00"}), [])

    def test_historical_transaction_date_is_preserved_but_a_future_timestamp_is_rejected(self):
        completed = sale(observationDate="2026-11-29")
        spread, = figures(cost(), completed)
        self.assertEqual((spread["observationDate"], spread["checkedAt"]), ("2026-11-29", STAMP))
        self.assertEqual(figures(cost(), sale(observationDate="2026-12-08T18:00:00Z")), [])
        self.assertEqual(figures({**cost(), "observationDate": "2026-11-29"}, completed), [])

    def test_expired_fee_schedule_only_supports_spread(self):
        amounts = figures(cost(), sale(), self.buyer_shipping, self.buyer_tax, self.fulfillment, self.local_tax,
                          {**self.schedule, "expiresAt": "2026-12-01"})
        self.assertEqual([row["priceRole"] for row in amounts], [COMPLETED_SPREAD])
