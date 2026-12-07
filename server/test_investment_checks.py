import os
import unittest
from unittest.mock import patch

import investment_checks as checks
from sources import SourceError


class CostChecks(unittest.TestCase):
    def test_order_charge_is_parsed_from_the_visible_record(self):
        text = "For orders $10.00 or less the per order fee is $0.30, for orders over $10.00 the per order fee is $0.40."
        with patch.object(checks,"read_public",return_value=(checks.SELLER_FEES,"<p>"+text+"</p>")):
            row, = checks.fee_schedule()
        self.assertEqual(row["value"],"$0.30 for orders up to $10.00; $0.40 above $10.00")
        self.assertFalse(row["useForCost"])
        for target,body in [(checks.SELLER_FEES,"<script>"+text+"</script>"),("https://www.ebay.com/",text)]:
            with patch.object(checks,"read_public",return_value=(target,body)),self.assertRaises(SourceError):
                checks.fee_schedule()

    def test_reference_conversion_leaves_transaction_inputs_intact(self):
        state={"goal":"landed-cost","destination":"USA","fields":{"unitPrice":{"amount":"35","currency":"CNY","text":"CNY 35 per piece"},
               "quantity":{"amount":"10"},"freight":{"amount":"8.50","currency":"USD","text":"USD 8.50 per shipment"}}}
        report={"description":"Packing cube","investmentContext":state,"answer":"Goods quote received.","economicInputs":{}}
        record={"url":checks.H10,"checkedAt":"2026-12-08T10:00:00Z","text":"1 USD = 7.0 CNY",
                "effectiveDate":"2026-12-04","publishedDate":"2026-12-07","provider":"Federal Reserve H.10"}
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch.object(checks,"now",return_value="2026-12-08T10:00:00Z"),patch.object(checks,"federal_exchange",return_value=record):
            checks.add_cost_checks(report,{"_freshSources":True})
        self.addCleanup(checks._records.clear)
        self.assertIn("USD 5.00 per unit",report["answer"])
        self.assertIn("USD 58.50 before remaining import charges",report["answer"])
        self.assertEqual(report["economicInputs"],{})
        row=report["sections"][-1]["items"][0]
        self.assertEqual(row["observationDate"],"2026-12-04")
        self.assertEqual(row["unit"],"USD per quoted unit")
        self.assertFalse(row["useForCost"])

    def test_unavailable_reference_retains_the_order(self):
        report={"description":"Linen napkins","investmentContext":{"goal":"landed-cost"},"answer":"Existing calculation"}
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch.object(checks,"lookup",return_value=([],"Publisher unavailable")):
            checks.add_cost_checks(report,{})
        self.assertEqual(report["costSourceChecks"][0]["status"],"unavailable")
        self.assertEqual(report["answer"],"Existing calculation")
