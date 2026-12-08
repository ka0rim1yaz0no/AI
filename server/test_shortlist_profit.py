import unittest

from evidence import annotate_report
from resale_economics import add_completed_resale
from shortlist_profit import build_profit_screen
from site_products import boundary
from test_import_decision import SKU, STAMP, delivered, goods, report, sale, transaction_costs


PRICE = {"amount": "35", "currency": "USD"}
TARGET = {"amount": "30", "currency": "%"}


def screened(case, **kwargs):
    return build_profit_screen(case, as_of=kwargs.pop("as_of", STAMP), **kwargs)


def completed_case(*, acquisition="50.00", purchase_tax="0.00", **fields):
    cost = delivered(acquisition)
    charges = transaction_costs()
    charges[-1] = {**charges[-1], "amount": purchase_tax, "value": f"USD {purchase_tax}"}
    case = report(cost, sale(), *charges, **fields)
    for row in cost["calculationInputs"]:
        case["sources"].append({"url": row["recordUrl"], "title": row["label"], "evidenceRole": "record"})
    case["sources"].append({"url": cost["recordUrl"], "title": cost["label"], "evidenceRole": "record"})
    return annotate_report(add_completed_resale(case), as_of=boundary(STAMP))


class ShortlistProfit(unittest.TestCase):
    def test_completed_positive_rebinds_current_acquisition_and_preserves_sale_evidence(self):
        result = screened(completed_case(target=TARGET))
        self.assertEqual(result["status"], "supported-positive")
        self.assertEqual(result["basis"], "completed-sale-model")
        self.assertEqual((result["amount"], result["currency"], result["marginPercent"]), ("41.00", "USD", "39.80"))
        purchase, sale_record, net = result["figures"]
        self.assertEqual((purchase["value"], sale_record["value"], net["value"]), ("USD 50.00", "USD 100.00", "USD 41.00"))
        self.assertIn("USD 10.00 selling fees", net["formula"])

    def test_ineligible_target_budget_and_negative_outcomes_are_not_winners(self):
        self.assertEqual(screened(completed_case(acquisition="120.00"))["status"], "supported-nonpositive")
        self.assertEqual(screened(completed_case(target={"amount": "45", "currency": "%"}))["status"], "below-target")
        budget = screened(completed_case(purchase_tax="7.00", budget={"amount": "55", "currency": "USD"}))
        self.assertEqual((budget["status"], budget["upfrontCash"]), ("over-budget", "57.00"))
        self.assertEqual(budget["figures"][-1]["value"], "USD 57.00")
        self.assertEqual(screened(completed_case(budget={"amount": "300", "currency": "CNY"}))["status"], "pending")

    def test_landed_without_sale_and_goods_only_still_offer_conservative_thresholds(self):
        acquisition = screened(report(delivered()))
        self.assertEqual(acquisition["status"], "pending")
        self.assertIn("Resale needed to recover the delivered purchase", {row["label"] for row in acquisition["figures"]})
        target = screened(report(goods(), target=TARGET))
        self.assertEqual(target["status"], "pending")
        floor = next(row for row in target["figures"] if row["label"] == "Goods-only resale floor at your target margin")
        self.assertEqual(floor["value"], "USD 27.15")
        self.assertFalse(floor["useForCost"])
        scenario = screened(report(goods(), target=TARGET, sellingPrice=PRICE))
        self.assertEqual(scenario["status"], "pending")
        allowance = next(row for row in scenario["figures"] if row["priceRole"] == "one-unit-remaining-cost-allowance")
        self.assertEqual(allowance["value"], "USD 5.50")

    def test_material_scope_stale_and_incomplete_charges_block_ranking(self):
        conflicted = completed_case()
        conflicted["evidenceConflicts"] = [{"field": "freight", "material": True}]
        self.assertEqual(screened(conflicted)["status"], "pending")
        material = screened(report(goods(materialConflict={"conditions": "Two material descriptions differ."}), target=TARGET))
        self.assertEqual(material["status"], "pending")
        self.assertIn("material description", material["blocker"])
        self.assertEqual(material["figures"][0]["value"], "USD 27.15")
        self.assertEqual(screened(completed_case(), candidate={"name": SKU, "sku": "OTHER"})["status"], "pending")
        self.assertEqual(screened(completed_case(), as_of="2026-12-10T15:00:00Z")["status"], "pending")
        incomplete = completed_case()
        incomplete["sections"][0]["items"] = [row for row in incomplete["sections"][0]["items"]
                                                if row["priceRole"] != "marketplace-sale-fulfillment"]
        self.assertEqual(screened(incomplete)["status"], "pending")
        self.assertNotIn("Projected net per order from a completed sale", {row["label"] for row in screened(incomplete)["figures"]})

    def test_user_projection_is_a_scenario_only(self):
        supplied = {"label": "Supplier cost", "value": "USD 10.00", "status": "user-provided",
                    "recordLocator": "Scenario input"}
        figures = [{"label": label, "value": value, "status": "calculated", "source": "Scenario calculation",
                    "checkedAt": STAMP, "unit": "USD", "recordLocator": label}
                   for label, value in (("Projected landed cash cost", "USD 150.00"),
                                        ("Projected order contribution", "USD 30.00"))]
        result = screened(report(supplied, *figures, quantity=10))
        self.assertEqual(result["status"], "scenario-only")
        self.assertEqual(result["basis"], "user-scenario")
        self.assertEqual(result["amount"], "30.00")


if __name__ == "__main__":
    unittest.main()
